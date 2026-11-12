"""Persist and read independent health observations through SQLite (INV-024)."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from hfcache.models import format_timestamp, parse_timestamp
from hfcache.read_database import ReadIndexError, Statement
from hfcache.read_models import ObservationTimes, ReadObservation

if TYPE_CHECKING:
    from hfcache.database_policy import ProductWitness
    from hfcache.read_database import ReadIndex, ReadSnapshot
    from hfcache.read_health_source import StorageObservation
    from hfcache.server_config import ReadIndexConfig

CollectorPhase = Literal[
    "idle", "collecting", "staging", "health", "estimate", "backoff", "blocked"
]
SourceState = Literal["initializing", "available", "unavailable", "incomplete"]
StorageKind = Literal["health", "estimate"]
_MAX_PAYLOAD_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class CollectorProgress:
    phase: CollectorPhase
    pending_domains: tuple[str, ...] = ()
    pending_repository_count: int | None = 0
    failed_attempts: int = 0
    last_attempt_at: datetime | None = None
    last_complete_scan: datetime | None = None


@dataclass(frozen=True, slots=True)
class IndexHealthView:
    observation: ReadObservation
    source_state: SourceState
    source_reason: str | None
    health_generation: int
    collector_phase: CollectorPhase
    heartbeat_generation: int
    heartbeat_at: datetime | None
    pending_domains: tuple[str, ...]
    pending_repository_count: int | None
    failed_attempts: int
    writer_queue_depth: int
    last_attempt_at: datetime | None
    last_complete_scan: datetime | None


@dataclass(frozen=True, slots=True)
class StorageView:
    kind: StorageKind
    state: Literal["available", "stale", "unavailable"]
    attempt_at: datetime
    reason: str | None
    observed_at: datetime | None
    catalog_generation: int | None
    payload: dict[str, Any] | None


def _time(value: str | None) -> datetime | None:
    return None if value is None else parse_timestamp(value)


def _optional_time(value: datetime | None) -> str | None:
    return None if value is None else format_timestamp(value)


def record_collector_progress(
    index: ReadIndex, progress: CollectorProgress, *, now: datetime | None = None
) -> None:
    """Publish a bounded heartbeat without changing any selected source rows."""
    index.submit(
        (
            Statement(
                "INSERT INTO collector_progress VALUES('default',1,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(target_id) DO UPDATE SET heartbeat_generation=heartbeat_generation+1,"
                "heartbeat_at=excluded.heartbeat_at,phase=excluded.phase,"
                "pending_domains_json=excluded.pending_domains_json,"
                "pending_repository_count=excluded.pending_repository_count,"
                "failed_attempts=excluded.failed_attempts,writer_queue_depth=excluded.writer_queue_depth,"
                "last_attempt_at=coalesce(excluded.last_attempt_at,collector_progress.last_attempt_at),"
                "last_complete_scan=coalesce(excluded.last_complete_scan,collector_progress.last_complete_scan)",
                (
                    format_timestamp(now or datetime.now(UTC)),
                    progress.phase,
                    json.dumps(progress.pending_domains, separators=(",", ":")),
                    progress.pending_repository_count,
                    progress.failed_attempts,
                    int(index.metrics()["queued_writes"]),
                    _optional_time(progress.last_attempt_at),
                    _optional_time(progress.last_complete_scan),
                ),
            ),
        )
    ).result()


def record_storage_observation(  # noqa: PLR0913 - optional SQL product witness shares the commit
    index: ReadIndex,
    kind: StorageKind,
    catalog_generation: int,
    *,
    observation: StorageObservation | None = None,
    reason: str | None = None,
    product_witness: ProductWitness | None = None,
) -> None:
    """Store an attempt while retaining a distinct last successful observation."""
    payload = None
    state = "incomplete" if reason == "source_incomplete" else "unavailable"
    if observation is not None:
        payload = json.dumps(observation.payload, separators=(",", ":"), allow_nan=False)
        if len(payload.encode()) > _MAX_PAYLOAD_BYTES:
            message = "storage observation exceeds the local response budget"
            raise ReadIndexError.single(message, code="HFAPI005")
        state, reason = "available", None
    index.submit(
        (
            *((product_witness.statement(),) if product_witness else ()),
            Statement(
                "INSERT INTO storage_observations VALUES('default',?,?,?,?,?,?,?) "
                "ON CONFLICT(target_id,kind) DO UPDATE SET attempt_at=excluded.attempt_at,"
                "state=excluded.state,reason=excluded.reason,"
                "observed_at=coalesce(excluded.observed_at,storage_observations.observed_at),"
                "catalog_generation=coalesce(excluded.catalog_generation,storage_observations.catalog_generation),"
                "payload_json=coalesce(excluded.payload_json,storage_observations.payload_json)",
                (
                    kind,
                    format_timestamp(datetime.now(UTC)),
                    state,
                    reason,
                    format_timestamp(observation.observed_at) if observation else None,
                    catalog_generation if observation else None,
                    payload,
                ),
            ),
        )
    ).result()


def _recent(observed: datetime | None, now: datetime, seconds: int) -> bool:
    return observed is not None and timedelta(0) <= now - observed <= timedelta(seconds=seconds)


def _freshness_window(config: ReadIndexConfig) -> int:
    return (
        config.reconcile_interval_seconds
        + config.collection_timeout_seconds
        + config.import_timeout_seconds
    )


def _observation_state(
    generation: int,
    source: SourceState,
    phase: CollectorPhase,
    *,
    pending: bool,
    fresh: bool,
) -> Literal["initializing", "current_as_observed", "refresh_pending", "stale", "unavailable"]:
    if generation == 0:
        return "unavailable" if source in {"unavailable", "incomplete"} else "initializing"
    if not fresh or source in {"initializing", "unavailable"} or phase in {"backoff", "blocked"}:
        return "stale"
    return "refresh_pending" if pending else "current_as_observed"


def read_health_snapshot(
    snapshot: ReadSnapshot, config: ReadIndexConfig, *, now: datetime | None = None
) -> IndexHealthView:
    """Read health and provenance within the caller's indexed transaction."""
    (
        (
            controller_id,
            archive_id,
            generation,
            ready,
            policy,
            curation,
            coverage,
            reconciled,
            inventory,
            metadata,
            reports,
            policy_at,
            health_at,
            source,
            source_reason,
            source_observed_at,
            health_generation,
            phase,
            heartbeat_generation,
            heartbeat_at,
            domains,
            repository_count,
            failed_attempts,
            queue_depth,
            last_attempt,
            last_complete,
        ),
    ) = snapshot.query(
        "SELECT c.controller_id,c.archive_id,c.projection_generation,g.state,"
        "g.policy_fingerprint,g.curation_fingerprint,g.coverage,g.reconciled_at,"
        "g.inventory_at,g.metadata_at,g.reports_at,g.policy_at,s.observed_at,"
        "coalesce(h.state,'initializing'),json_extract(h.status_json,'$.collection_reason'),"
        "h.observed_at,coalesce(h.health_generation,0),coalesce(p.phase,'idle'),"
        "coalesce(p.heartbeat_generation,0),p.heartbeat_at,coalesce(p.pending_domains_json,'[]'),"
        "p.pending_repository_count,coalesce(p.failed_attempts,0),"
        "coalesce(p.writer_queue_depth,0),p.last_attempt_at,p.last_complete_scan FROM controller c "
        "LEFT JOIN catalog_generations g ON g.catalog_generation=c.projection_generation "
        "AND g.target_id='default' LEFT JOIN target_health h ON h.target_id='default' "
        "LEFT JOIN collector_progress p ON p.target_id='default' "
        "LEFT JOIN storage_observations s ON s.target_id='default' AND s.kind='health' "
        "WHERE c.singleton=1"
    )
    if generation and ready != "ready":
        message = "selected catalog health scope is invalid"
        raise ReadIndexError.single(message, code="HFAPI023")
    instant = now or datetime.now(UTC)
    heartbeat = _time(heartbeat_at)
    inventory_time = _time(inventory)
    pending = tuple(json.loads(domains))
    failed_incomplete = source == "incomplete" and source_observed_at != reconciled
    window = _freshness_window(config)
    state = _observation_state(
        generation,
        source,
        phase,
        pending=bool(pending),
        fresh=(
            not failed_incomplete
            and _recent(inventory_time, instant, window)
            and _recent(heartbeat, instant, 15)
        ),
    )
    return IndexHealthView(
        ReadObservation(
            controller_id=controller_id,
            archive_id=archive_id,
            target_id="default",
            catalog_generation=generation or None,
            policy_fingerprint=policy,
            curation_fingerprint=curation,
            state=state,
            coverage=(
                "complete"
                if coverage == "complete" and state not in {"stale", "unavailable"}
                else "incomplete"
            ),
            last_complete_reconciliation=_time(reconciled),
            observed_at=ObservationTimes(
                inventory=inventory_time,
                metadata=_time(metadata),
                reports=_time(reports),
                health=_time(health_at),
                policy=_time(policy_at),
            ),
        ),
        source,
        source_reason,
        health_generation,
        phase,
        heartbeat_generation,
        heartbeat,
        pending,
        repository_count if pending else 0,
        failed_attempts,
        queue_depth,
        _time(last_attempt),
        _time(last_complete),
    )


def read_index_health(index: ReadIndex, *, now: datetime | None = None) -> IndexHealthView:
    """Return SQL-local diagnostics without a refresh or credential capability."""
    with index.snapshot() as snapshot:
        return read_health_snapshot(snapshot, index.config, now=now)


def read_storage_observation(
    snapshot: ReadSnapshot,
    kind: StorageKind,
    health: IndexHealthView,
    config: ReadIndexConfig,
    *,
    now: datetime | None = None,
) -> StorageView | None:
    """Read one phase using catalog health from the same SQLite snapshot."""
    rows = snapshot.query(
        "SELECT state,attempt_at,reason,observed_at,catalog_generation,payload_json "
        "FROM storage_observations WHERE target_id='default' AND kind=?",
        (kind,),
    )
    if not rows:
        return None
    stored, attempt_at, reason, observed_at, observed_generation, payload = rows[0]
    state: Literal["available", "stale", "unavailable"] = "unavailable"
    observed = _time(observed_at)
    if payload is not None:
        state = (
            "available"
            if stored == "available"
            and health.observation.state in {"current_as_observed", "refresh_pending"}
            and observed_generation == health.observation.catalog_generation
            and _recent(observed, now or datetime.now(UTC), _freshness_window(config))
            else "stale"
        )
    return StorageView(
        kind,
        state,
        parse_timestamp(attempt_at),
        reason,
        observed,
        observed_generation,
        json.loads(payload) if payload else None,
    )
