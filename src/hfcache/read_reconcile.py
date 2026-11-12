"""Schedule bounded source observations outside request and command workers (INV-024)."""

import logging
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Literal

from hfcache.database_policy import DatabasePolicy, FrozenDatabasePolicy
from hfcache.errors import IntegrityError
from hfcache.metadata import QueryBounds, QueryLimitError
from hfcache.read_collection import collect_archive
from hfcache.read_database import ReadIndexError
from hfcache.read_health import (
    CollectorProgress,
    record_collector_progress,
    record_storage_observation,
)
from hfcache.read_health_source import collect_storage_health, collect_verification_estimate
from hfcache.read_hints import MAX_HINT_REPOSITORIES, RefreshHint
from hfcache.read_ingest import import_catalog, record_health

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.read_collection import CollectedCatalog
    from hfcache.read_database import ReadIndex
    from hfcache.read_health import CollectorPhase, SourceState, StorageKind
    from hfcache.server_config import InstalledPolicy

_LOGGER = logging.getLogger(__name__)
_STARTUP_GRACE_SECONDS = 0.1
_HEARTBEAT_SECONDS = 5.0
_HEALTH_SECONDS = 2.0
_ESTIMATE_SECONDS = 3.0
# A syscall can outlive its lifespan. Never start another source worker while held.
_SOURCE_SLOT = threading.Lock()

type _SourceReason = Literal["source_incomplete", "source_unavailable", "collection_timeout"]
type _HealthReason = Literal["initializing", "import_failed"] | _SourceReason


@dataclass(frozen=True, slots=True)
class _SourceFailure:
    reason: _SourceReason


type _Completion[T] = tuple[float, T | _SourceFailure]


def _read_source[T](
    observe: Callable[[], T], completed: Future[_Completion[T]], wake: threading.Condition
) -> None:
    """Report an observation from a daemon with no database or write capability."""
    value: T | _SourceFailure
    try:
        value = observe()
    except IntegrityError, QueryLimitError:
        value = _SourceFailure("source_incomplete")
    except BaseException:  # noqa: BLE001 - release the slot with a fixed diagnosis
        value = _SourceFailure("source_unavailable")
    finished = time.monotonic()
    with wake:
        _SOURCE_SLOT.release()
        completed.set_result((finished, value))
        wake.notify_all()


def _coalesce(old: RefreshHint | None, new: RefreshHint | None) -> RefreshHint | None:
    if old is None or new is None:
        return old or new
    repositories = None
    if old.repositories is not None and new.repositories is not None:
        exact = old.repositories | new.repositories
        if len(exact) <= MAX_HINT_REPOSITORIES:
            repositories = exact
    return RefreshHint(old.domains | new.domains, repositories)


def _retry_interval(period: int, failures: int) -> int:
    return max(period, min(300, period * (2 ** min(max(0, failures - 1), 6))))


class ReadReconciler:
    """Own one local import supervisor and at most one archive source slot."""

    def __init__(self, index: ReadIndex, policy: InstalledPolicy | DatabasePolicy) -> None:
        self._index = index
        self._policy = policy
        self._config = index.config
        self._bounds = QueryBounds(
            maximum_entries=self._config.collection_max_entries,
            maximum_artifact_bytes=self._config.collection_max_artifact_bytes,
            maximum_total_bytes=self._config.collection_max_total_bytes,
        )
        self._stop = threading.Event()
        self._wake = threading.Condition()
        self._pending: RefreshHint | None = None
        self._active: RefreshHint | None = None
        self._failed_attempts = 0
        self._storage_failures: dict[StorageKind, tuple[int, float]] = {}
        self._last_attempt: datetime | None = None
        self._last_complete: datetime | None = None
        self._supervisor = threading.Thread(target=self._run, name="hfcache-index-reconcile")
        self._supervisor.start()

    def hint(self, hint: RefreshHint) -> None:
        """Coalesce a post-command signal in memory without filesystem or SQL work."""
        with self._wake:
            if not self._stop.is_set():
                merged = _coalesce(self._pending, hint)
                if merged != self._pending:
                    self._pending = merged
                    self._wake.notify_all()

    def close(self) -> None:
        """Cancel between local SQL units and join the supervisor."""
        with self._wake:
            self._stop.set()
            self._wake.notify_all()
        self._supervisor.join()

    def _progress(self, phase: CollectorPhase) -> None:
        if self._stop.is_set():
            return
        with self._wake:
            held = _coalesce(self._active, self._pending)
        try:
            record_collector_progress(
                self._index,
                CollectorProgress(
                    phase=phase,
                    pending_domains=tuple(sorted(held.domains)) if held else (),
                    pending_repository_count=(
                        0
                        if held is None
                        else (None if held.repositories is None else len(held.repositories))
                    ),
                    failed_attempts=self._failed_attempts,
                    last_attempt_at=self._last_attempt,
                    last_complete_scan=self._last_complete,
                ),
            )
        except Exception:  # noqa: BLE001 - local health refusal must not strand collection
            _LOGGER.warning("read_index_progress_write_failed")

    def _health(
        self,
        state: SourceState,
        *,
        reason: _HealthReason | None = None,
        observed_at: datetime | None = None,
    ) -> None:
        if self._stop.is_set():
            return
        try:
            record_health(
                self._index, state, observed_at=observed_at or datetime.now(UTC), reason=reason
            )
        except Exception:  # noqa: BLE001 - a local index refusal cannot strand the scheduler
            _LOGGER.warning("read_index_health_write_failed")

    def _mark_initializing(self) -> None:
        try:
            with self._index.snapshot() as snapshot:
                initializing = snapshot.query("SELECT projection_generation FROM controller") == (
                    (0,),
                )
        except ReadIndexError:
            return
        if initializing:
            self._health("initializing", reason="initializing")

    def _wait_for_attempt(self, periodic: float, earliest_hint: float) -> bool:
        phase: CollectorPhase = "backoff" if self._failed_attempts else "idle"
        heartbeat = 0.0
        while not self._stop.is_set():
            if time.monotonic() >= heartbeat:
                self._progress(phase)
                heartbeat = time.monotonic() + _HEARTBEAT_SECONDS
            with self._wake:
                now = time.monotonic()
                due = min(periodic, earliest_hint) if self._pending is not None else periodic
                if now >= due:
                    self._active, self._pending = self._pending, None
                    return True
                self._wake.wait(max(0.0, min(heartbeat, due) - now))
        return False

    def _run(self) -> None:
        if self._stop.wait(_STARTUP_GRACE_SECONDS):
            return
        self._mark_initializing()
        periodic = earliest_hint = time.monotonic()
        while self._wait_for_attempt(periodic, earliest_hint):
            started = time.monotonic()
            self._last_attempt = datetime.now(UTC)
            collected = self._reconcile()
            self._active = None
            if collected is None:
                self._failed_attempts = min(64, self._failed_attempts + 1)
                periodic = earliest_hint = time.monotonic() + _retry_interval(
                    self._config.reconcile_interval_seconds, self._failed_attempts
                )
                continue
            self._failed_attempts = 0
            catalog, generation = collected
            self._observe_storage(catalog, generation)
            earliest_hint = time.monotonic()
            periodic = started + self._config.reconcile_interval_seconds

    def _launch_source[T](
        self, observe: Callable[[], T], completed: Future[_Completion[T]]
    ) -> _SourceReason | None:
        with self._wake:
            if self._stop.is_set():
                return None
            if not _SOURCE_SLOT.acquire(blocking=False):
                return "collection_timeout"
            try:
                threading.Thread(
                    target=_read_source,
                    args=(observe, completed, self._wake),
                    name="hfcache-index-source",
                    daemon=True,
                ).start()
            except RuntimeError:
                _SOURCE_SLOT.release()
                return "source_unavailable"
        return None

    def _await_source[T](
        self, completed: Future[_Completion[T]], phase: CollectorPhase, deadline: float | None
    ) -> None:
        while not self._stop.is_set() and not completed.done():
            remaining = _HEARTBEAT_SECONDS if deadline is None else deadline - time.monotonic()
            if remaining <= 0:
                return
            with self._wake:
                self._wake.wait_for(
                    lambda: completed.done() or self._stop.is_set(),
                    min(remaining, _HEARTBEAT_SECONDS),
                )
            if not completed.done():
                self._progress(phase)

    def _observe[T](
        self,
        observe: Callable[[], T],
        phase: CollectorPhase,
        deadline: float,
        on_failure: Callable[[_SourceReason], None],
    ) -> T | None:
        self._progress(phase)
        completed: Future[_Completion[T]] = Future()
        if reason := self._launch_source(observe, completed):
            on_failure(reason)
            return None
        self._await_source(completed, phase, deadline)
        if self._stop.is_set():
            return None
        if not completed.done() or completed.result()[0] >= deadline:
            on_failure("collection_timeout")
            self._progress("blocked")
            # Never promote a late result or take a replacement slot.
            self._await_source(completed, "blocked", None)
            return None
        _, value = completed.result()
        if isinstance(value, _SourceFailure):
            on_failure(value.reason)
            return None
        return value

    def _source_failed(self, reason: _SourceReason) -> None:
        self._health(
            "incomplete" if reason == "source_incomplete" else "unavailable", reason=reason
        )

    def _reconcile(self) -> tuple[CollectedCatalog, int] | None:
        deadline = time.monotonic() + self._config.collection_timeout_seconds
        try:
            source_policy = (
                self._policy.capture() if isinstance(self._policy, DatabasePolicy) else self._policy
            )
        except Exception:  # noqa: BLE001 - changed/refused SQL product state is not an empty archive
            self._source_failed("source_unavailable")
            return None
        catalog = self._observe(
            partial(collect_archive, source_policy, self._bounds, deadline=deadline),
            "collecting",
            deadline,
            self._source_failed,
        )
        if catalog is None or self._stop.is_set():
            return None
        self._progress("staging")
        heartbeat = time.monotonic() + _HEARTBEAT_SECONDS

        def staging_checkpoint(_name: str, _ordinal: int) -> None:
            nonlocal heartbeat
            if time.monotonic() >= heartbeat:
                self._progress("staging")
                heartbeat = time.monotonic() + _HEARTBEAT_SECONDS

        try:
            generation = import_catalog(
                self._index,
                catalog,
                checkpoint=staging_checkpoint,
                cancelled=self._stop.is_set,
                deadline=time.monotonic() + self._config.import_timeout_seconds,
            )
        except Exception:  # noqa: BLE001 - a failed import leaves the selected catalog intact
            self._health("incomplete", reason="import_failed")
            return None
        complete = (
            catalog.metadata_complete and catalog.reports_complete and catalog.verification_complete
        )
        if complete:
            self._last_complete = catalog.observed_at
        self._health(
            "available" if complete else "incomplete",
            reason=None if complete else "source_incomplete",
            observed_at=catalog.observed_at,
        )
        return catalog, generation

    def _storage_failed(self, kind: StorageKind, generation: int, reason: _SourceReason) -> None:
        if self._stop.is_set():
            return
        streak = min(64, self._storage_failures.get(kind, (0, 0.0))[0] + 1)
        self._storage_failures[kind] = (
            streak,
            time.monotonic() + _retry_interval(self._config.reconcile_interval_seconds, streak),
        )
        try:
            record_storage_observation(
                self._index,
                kind,
                generation,
                reason=reason,
            )
        except Exception:  # noqa: BLE001 - preserve previous evidence
            _LOGGER.warning("read_index_storage_observation_write_failed")

    def _observe_storage(self, catalog: CollectedCatalog, generation: int) -> None:
        if isinstance(self._policy, DatabasePolicy):
            if catalog.product_witness is None:
                self._storage_failed("health", generation, "source_incomplete")
                self._storage_failed("estimate", generation, "source_incomplete")
                return
            source_policy = FrozenDatabasePolicy(
                self._policy.root,
                self._policy.archive_id,
                catalog.policy,
                catalog.product_witness,
            )
        else:
            source_policy = self._policy
        for kind, seconds, collect in (
            ("health", _HEALTH_SECONDS, collect_storage_health),
            ("estimate", _ESTIMATE_SECONDS, collect_verification_estimate),
        ):
            with self._wake:
                if self._pending is not None or self._stop.is_set():
                    return
            if time.monotonic() < self._storage_failures.get(kind, (0, 0.0))[1]:
                continue
            deadline = time.monotonic() + seconds
            observation = self._observe(
                partial(collect, source_policy, catalog, self._bounds, deadline=deadline),
                kind,
                deadline,
                partial(self._storage_failed, kind, generation),
            )
            if observation is not None and not self._stop.is_set():
                try:
                    record_storage_observation(
                        self._index,
                        kind,
                        generation,
                        observation=observation,
                        product_witness=catalog.product_witness,
                    )
                except Exception:  # noqa: BLE001 - preserve previous evidence
                    self._storage_failed(kind, generation, "source_incomplete")
                else:
                    self._storage_failures.pop(kind, None)
