"""Persist and read independent health observations through SQLite (INV-024)."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from hfcache.models import format_timestamp, parse_timestamp
from hfcache.read_database import ReadIndexError, Statement
from hfcache.read_models import ObservationTimes, ReadObservation
from hfcache.read_target import SELECTED

if TYPE_CHECKING:
    from hfcache.database_policy import ProductWitness
    from hfcache.read_database import ReadIndex, ReadSnapshot, SQLRow
    from hfcache.read_health_source import StorageObservation
    from hfcache.read_target import ManagedReadTarget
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
    index: ReadIndex,
    progress: CollectorProgress,
    *,
    now: datetime | None = None,
    target_id: str = "default",
    heartbeat_waiting: bool = False,
) -> None:
    """Publish a bounded heartbeat without changing any selected source rows."""
    when = format_timestamp(now or datetime.now(UTC))
    index.submit(
        (
            Statement(
                "INSERT INTO collector_progress VALUES(?,1,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(target_id) DO UPDATE SET heartbeat_generation=heartbeat_generation+1,"
                "heartbeat_at=excluded.heartbeat_at,phase=excluded.phase,"
                "pending_domains_json=excluded.pending_domains_json,"
                "pending_repository_count=excluded.pending_repository_count,"
                "failed_attempts=excluded.failed_attempts,writer_queue_depth=excluded.writer_queue_depth,"
                "last_attempt_at=coalesce(excluded.last_attempt_at,collector_progress.last_attempt_at),"
                "last_complete_scan=coalesce(excluded.last_complete_scan,collector_progress.last_complete_scan)",
                (
                    target_id,
                    when,
                    progress.phase,
                    json.dumps(progress.pending_domains, separators=(",", ":")),
                    progress.pending_repository_count,
                    progress.failed_attempts,
                    int(index.metrics()["queued_writes"]),
                    _optional_time(progress.last_attempt_at),
                    _optional_time(progress.last_complete_scan),
                ),
            ),
            *(
                (
                    Statement(
                        "UPDATE collector_progress SET heartbeat_at=?,"
                        "heartbeat_generation=heartbeat_generation+1 "
                        "WHERE target_id<>?",
                        (when, target_id),
                    ),
                )
                if heartbeat_waiting
                else ()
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
    managed: ManagedReadTarget | None = None,
    target_id: str = "default",
) -> None:
    """Store an attempt while retaining a distinct last successful observation."""
    payload = None
    state = "incomplete" if reason == "source_incomplete" else "unavailable"
    if observation is not None:
        if target_id != "default" and (
            managed is None or managed.spec.target_id != target_id or product_witness is None
        ):
            message = "managed observation requires the captured target and product witnesses"
            raise ReadIndexError.single(message, code="HFAPI005")
        payload = json.dumps(observation.payload, separators=(",", ":"), allow_nan=False)
        if len(payload.encode()) > _MAX_PAYLOAD_BYTES:
            message = "storage observation exceeds the local response budget"
            raise ReadIndexError.single(message, code="HFAPI005")
        state, reason = "available", None
    index.submit(
        (
            *(w.statement() for w in (product_witness, managed) if w is not None),
            *(
                (
                    Statement(
                        "SELECT 1 WHERE " + SELECTED + "=?2",
                        (target_id, catalog_generation),
                        require_rows=True,
                    ),
                )
                if observation is not None
                else ()
            ),
            Statement(
                "INSERT INTO storage_observations VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(target_id,kind) DO UPDATE SET attempt_at=excluded.attempt_at,"
                "state=excluded.state,reason=excluded.reason,"
                "observed_at=coalesce(excluded.observed_at,storage_observations.observed_at),"
                "catalog_generation=coalesce(excluded.catalog_generation,storage_observations.catalog_generation),"
                "payload_json=coalesce(excluded.payload_json,storage_observations.payload_json)",
                (
                    target_id,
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
    (row,) = snapshot._health_query()  # noqa: SLF001 - fixed owner SQL has no general bypass flag
    return health_from_row(row, config, now=now)


def health_from_row(
    row: SQLRow,
    config: ReadIndexConfig,
    *,
    now: datetime | None = None,
    target_id: str = "default",
    observation_type: type[ReadObservation] = ReadObservation,
) -> IndexHealthView:
    """Interpret a selected target's provenance from the caller's SQLite snapshot."""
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
    ) = row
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
        observation_type(
            controller_id=controller_id,
            archive_id=archive_id,
            target_id=target_id,  # pyrefly: ignore[bad-argument-type]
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
        "FROM storage_observations WHERE target_id=? AND kind=?",
        (health.observation.target_id, kind),
    )
    if not rows:
        return None
    return storage_from_row(rows[0], kind, health, config, now=now)


def storage_from_row(
    row: SQLRow,
    kind: StorageKind,
    health: IndexHealthView,
    config: ReadIndexConfig,
    *,
    now: datetime | None = None,
) -> StorageView:
    """Apply the same per-domain freshness rule to bulk and exact reads."""
    stored, attempt_at, reason, observed_at, observed_generation, payload = row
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
