"""Short SQL claims and exact authenticated worker acknowledgements (INV-025).

Only this controller borrows SQL. Process observations and typed decoding happen
outside reader leases; registry privacy guards span the actual native commit.
Leases and disconnected sockets never release an unknown archive workflow.
"""

# SQL identifiers/fragments are constants; every external value is bound.
# ruff: noqa: S608

import hashlib
import hmac
import json
import math
import threading
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from hfcache.api.intents import IntentInterlock
from hfcache.archive_scope import ArchiveScopeOwner
from hfcache.archive_scope_locks import ScopeBusyError
from hfcache.authority_fencing import TransitionGuard
from hfcache.errors import HfcacheError, OperationError
from hfcache.identity import RunId, new_run_id
from hfcache.job_attempt_schema import MAX_MESSAGE_BYTES, MAX_METADATA_BYTES
from hfcache.job_contract import ItemState, ResolvedItem
from hfcache.job_execution import LibraryMetadataSnapshot
from hfcache.job_identity import JobCommand
from hfcache.job_models import JobEvent, JobTerminalSummary, StoredJobDetail
from hfcache.job_process import observed_process_identity, stopped_identity
from hfcache.job_protocol import (
    AttemptScope,
    CheckpointPayload,
    Claimed,
    ClaimIdle,
    ClaimReply,
    ControllerBinding,
    DrainPayload,
    HeartbeatPayload,
    HelloReply,
    JobLease,
    JobProtocolError,
    OutcomePayload,
    ProgressPayload,
    ReportAck,
    ResolvedPayload,
    StartedPayload,
    TargetAttemptScope,
    TransactionPayload,
    WorkerClaim,
    WorkerControlReply,
    WorkerControlRequest,
    WorkerHello,
    WorkerReport,
    attempt_capability,
    canonical_bytes,
    capability_digest,
    decode_message,
    payload_digest,
    valid_capability,
)
from hfcache.job_recovery import (
    ArtifactDecision,
    DescendantFence,
    RecoveryCheckpoint,
    reconcile_attempt,
)
from hfcache.job_recovery_models import (
    MAX_ATTEMPTS,
    FrozenAttemptWork,
    JobAggregateItem,
    JobAggregateOutcome,
)
from hfcache.job_scoped_protocol import (
    RepositoryWait,
    ScopedClaimed,
    WorkerScopedClaim,
    WorkerScopedHello,
    prepare_repository,
)
from hfcache.job_state import _WORKER_ROW_BYTES, selected_job_usage_sql
from hfcache.job_target import TARGET_JOB_VERSION, AttemptTarget
from hfcache.job_target_execution import JobTargetGuard
from hfcache.job_target_state import materialize_job, read_target_execution_facts
from hfcache.library_state import nonsecret_guard
from hfcache.models import format_timestamp
from hfcache.read_database import ReadIndexConstraintError, Statement
from hfcache.redaction import register_secret
from hfcache.reporting import RunReport, VerificationReport
from hfcache.scoped_job_schema import SCOPED_GRANT_BYTES, SCOPED_GRANT_INSERT_SQL
from hfcache.storage_provider_schema import LEGACY_PROVIDER_HOLD_SQL, PROVIDER_ACTIVE_SQL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from hfcache.archive_handover import HandoverState
    from hfcache.archive_scope import ArchiveScopeReservation
    from hfcache.archive_scope_identity import ArchiveCustodyIdentity
    from hfcache.authority_fencing import StartupInterlock
    from hfcache.job_effect_admission import AdmittedEffect, JobEffectDispatcher
    from hfcache.job_effect_protocol import WorkerEffectClaim, WorkerEffectDecline, WorkerEffectPlan
    from hfcache.job_models import JobPrincipal
    from hfcache.job_process import PeerProcess, StoppedOwnerProof
    from hfcache.job_protocol import ProcessIdentity, WorkerIdentity, WorkerRole
    from hfcache.job_state import JobState
    from hfcache.job_target_execution import NativeJobTargets
    from hfcache.job_target_recovery import (
        ObservedRecoveryOrigin,
        RemoteInspection,
        WorkerUnitPin,
    )
    from hfcache.locking import BorrowedExclusiveLock
    from hfcache.paths import ArchiveLayout
    from hfcache.read_database import SQLRow
    from hfcache.server_config import JobConcurrencyConfig
    from hfcache.storage_provider_api_lane import SelectedNativeProviderLane

_ACTIVE = "('claimed','running','stopping','uncertain')"
_ACTIVE_STATES = frozenset(("claimed", "running", "stopping", "uncertain"))
_GLOBAL_SCOPE: tuple[str, None, None] = ("global", None, None)
_MAX_SCOPED_WORKFLOWS = 2
_MAX_REGISTERED_ROLE_PEERS = _MAX_SCOPED_WORKFLOWS + 1  # includes one idle replacement
_MAX_CANDIDATES = 100


def recovery_terminal_state(
    report: RunReport | VerificationReport | None,
    future_items: list[JobAggregateItem],
    *,
    cancellation: bool,
    command: str,
) -> Literal["succeeded", "failed", "cancelled"]:
    """Classify a reconciled terminal attempt without inventing a domain result."""
    if isinstance(report, VerificationReport):
        return "succeeded" if report.exit_code == 0 else "failed"
    if command != "sync":
        return "cancelled" if cancellation else "failed"
    if any(item.state is ItemState.FAILED for item in future_items):
        return "failed"
    if any(item.state is ItemState.CANCELLED for item in future_items) or cancellation:
        return "cancelled"
    return "succeeded"


def verification_recovery_matches(  # noqa: PLR0913, PLR0917 - closed recovery evidence tuple
    report: VerificationReport,
    decision: ArtifactDecision,
    detail: StoredJobDetail,
    attempt: dict[str, Any],
    scope: TargetAttemptScope,
    prepared: tuple[str, str] | None,
    *,
    layout: ArchiveLayout,
) -> bool:
    """Prove a completed Verify recovery against its original plan and receipt."""
    from hfcache.identity import parse_selector  # noqa: PLC0415
    from hfcache.job_effect_protocol import EffectPreparationReceipt  # noqa: PLC0415
    from hfcache.job_models import TargetVerificationIntent  # noqa: PLC0415
    from hfcache.scoped_preparation import (  # noqa: PLC0415
        ScopedVerifyPlan,
        decode_plan,
        plan_digest,
    )
    from hfcache.scoped_target_work import findings_digest  # noqa: PLC0415
    from hfcache.verification import FINDING_CODES  # noqa: PLC0415

    if (
        detail.intent.command != "verify"
        or not isinstance(detail.intent, TargetVerificationIntent)
        or decision.disposition != "complete"
        or decision.publications
        or decision.report_path
        != str(layout.archive_relative(layout.run_report(report.started_at, RunId(report.run_id))))
        or prepared is None
        or not isinstance(scope, TargetAttemptScope)
    ):
        return False
    intent = detail.intent
    request = intent.request
    revision = getattr(request, "revision", None)
    publication_id = getattr(request, "publication_id", None)
    if not isinstance(revision, str) or not isinstance(publication_id, str):
        return False
    selector = parse_selector(revision)
    if selector.commit_sha is None:
        return False
    try:
        receipt = EffectPreparationReceipt.model_validate_json(prepared[1])
        plan = decode_plan(
            receipt.verify_plan.encode() if receipt.verify_plan is not None else b"",
            expected_digest=receipt.plan_digest,
        )
    except OSError, ValueError, TypeError, JobProtocolError:
        return False
    expected_codes = tuple(sorted({FINDING_CODES[finding.kind] for finding in report.findings}))
    return not (
        not isinstance(plan, ScopedVerifyPlan)
        or prepared[0] != receipt.digest
        or canonical_bytes(receipt).decode() != prepared[1]
        or receipt.scope != scope
        or receipt.intent_digest != detail.job.intent_digest
        or receipt.plan_digest != plan_digest(plan)
        or receipt.phase != "verify"
        or receipt.publication is not None
        or receipt.publication_id != publication_id
        or receipt.transaction_id is not None
        or receipt.verify_plan is None
        or plan.scope.job_id != detail.job.job_id
        or plan.scope.run_id != attempt["domain_run_id"]
        or plan.scope.intent_digest != detail.job.intent_digest
        or plan.scope.target_id != intent.target_id
        or plan.scope.archive_id != intent.archive_id
        or plan.scope.storage_digest != intent.storage_snapshot_digest
        or plan.scope.storage_version != intent.storage_spec_version
        or plan.scope.repository_type != selector.identity.type
        or plan.scope.repository_id != selector.identity.id
        or plan.scope.commit_sha != str(selector.commit_sha)
        or plan.publication_id != publication_id
        or report.run_id != attempt["domain_run_id"]
        or report.archive_id != detail.intent.archive_id
        or report.config_fingerprint != attempt["config_fingerprint"]
        or report.command != "verify --revision"
        or report.mode != "revision"
        or report.scope.repositories != 1
        or report.scope.revisions != 1
        or report.scope.unique_bytes_read != receipt.hashed_bytes
        or report.scope.unique_objects_read != receipt.hashed_objects
        or len(report.findings) != receipt.findings_count
        or findings_digest(report.findings) != receipt.findings_digest
        or report.errors != expected_codes
        or report.exit_code != (40 if report.findings else 0)
        or report.verification_outcome != ("failed" if report.findings else "clean")
        or any(
            (
                finding.repository_type,
                finding.repository_id,
                finding.commit_sha,
                finding.publication_id,
            )
            != (
                selector.identity.type,
                selector.identity.id,
                str(selector.commit_sha),
                publication_id,
            )
            for finding in report.findings
        )
    )


_MAX_LIFECYCLE_SECONDS = 3600
_FENCE_SECONDS = 5
_MIN_SECRET_BYTES = 32
_MAX_SECRET_BYTES = 4096
_ATTEMPT_FIELDS = (
    "attempt_id",
    "job_id",
    "command",
    "attempt_number",
    "execution_id",
    "epoch",
    "controller_id",
    "controller_incarnation_id",
    "worker_incarnation_id",
    "target_id",
    "archive_id",
    "specification_digest",
    "domain_run_id",
    "config_fingerprint",
    "token_digest",
    "metadata_json",
    "metadata_digest",
    "metadata_observed_at",
    "state",
    "state_version",
    "last_sequence",
    "heartbeat_sequence",
    "heartbeat_at",
    "lease_deadline",
    "created_at",
    "claim_sealed",
)
_ATTEMPT_SELECT = ",".join("a." + field for field in _ATTEMPT_FIELDS)
_ATTEMPT_TARGET_FIELDS = (
    "schema_version",
    "storage_spec_version",
    "storage_snapshot_digest",
    "scoped",
)
_PHYSICAL = ("uid", "pid", "boot_id", "start_ticks", "session_id", "process_group")
_CHECKPOINT_FIELDS = (
    "ordinal",
    "phase",
    "commit_sha",
    "publication_id",
    "manifest_digest",
    "transaction_id",
    "retained",
)


@dataclass(frozen=True, slots=True)
class ControllerLimits:
    lease_seconds: float = 30.0
    drain_seconds: float = 5.0
    max_messages: int = 100000
    max_bytes: int = 256 * 1024 * 1024
    claim_candidates: int = 100

    def __post_init__(self) -> None:
        if (
            any(
                type(value) is not int or value < 1
                for value in (self.max_messages, self.max_bytes, self.claim_candidates)
            )
            or self.claim_candidates > _MAX_CANDIDATES
            or any(
                isinstance(value, bool)
                or not isinstance(value, int | float)
                or not math.isfinite(value)
                or not 0 < value <= _MAX_LIFECYCLE_SECONDS
                for value in (self.lease_seconds, self.drain_seconds)
            )
        ):
            message = "invalid finite controller limits"
            raise ValueError(message)


def _json(value: object) -> str:
    return canonical_bytes(value).decode("utf-8")


def _capacity() -> OperationError:
    return OperationError(
        code="HFAPI005", status_code=503, message="Execution evidence capacity is full"
    )


def _current_selection_order(scope: TargetAttemptScope) -> Statement:
    """Compare sealed request order in the transaction that acknowledges the pointer checkpoint."""
    return Statement(
        """SELECT 1 FROM jobs original
           JOIN job_items item ON item.job_id=original.job_id AND item.ordinal=?
           JOIN job_storage_scopes selected ON selected.job_id=original.job_id
           WHERE original.job_id=? AND selected.target_id=? AND selected.archive_id=?
             AND NOT EXISTS (
               SELECT 1 FROM jobs later
               JOIN job_storage_scopes storage ON storage.job_id=later.job_id
               JOIN job_items other ON other.job_id=later.job_id
               JOIN job_attempt_checkpoints recorded
                 ON recorded.job_id=later.job_id AND recorded.ordinal=other.ordinal
               WHERE later.job_number>original.job_number AND later.command='sync'
                 AND storage.target_id=selected.target_id AND storage.archive_id=selected.archive_id
                 AND other.repository_key=item.repository_key
                 AND (recorded.phase='publishing' OR (recorded.phase='reconciling'
                      AND recorded.evidence_json->>'$.phase' IN ('retained_reference','committed')))
             )""",
        (scope.item_ordinal, scope.job_id, scope.target.target_id, scope.target.archive_id),
        require_rows=True,
        conflict_if_empty=True,
    )


class JobController:
    """Trusted lifecycle methods and one SQL-authoritative pull-worker lane."""

    def __init__(  # noqa: PLR0913 - protected binding and finite controller policy
        self,
        jobs: JobState,
        *,
        worker_secret: bytes,
        intent_lock_path: Path,
        authorize: Callable[[JobPrincipal, JobCommand], bool],
        limits: ControllerLimits | None = None,
        clock: Callable[[], datetime] | None = None,
        fencing: Callable[[WorkerIdentity], DescendantFence | None] | None = None,
        authorize_scheduled: Callable[[str], bool] | None = None,
        native_targets: NativeJobTargets | None = None,
        recovery_qualification: Path | None = None,
        concurrency: JobConcurrencyConfig | None = None,
    ) -> None:
        if (
            type(worker_secret) is not bytes
            or not _MIN_SECRET_BYTES <= len(worker_secret) <= _MAX_SECRET_BYTES
            or not callable(authorize)
            or not intent_lock_path.is_absolute()
            or intent_lock_path.is_relative_to(jobs.library.bootstrap.storage.archive_root)
        ):
            raise JobProtocolError
        self.jobs, self.index = jobs, jobs.index
        # The validated schema is fixed for this owner's lifetime; amounts are
        # evaluated afresh inside each write transaction (INV-025/026).
        with self.index.snapshot() as view:
            self._usage_sql = selected_job_usage_sql(view)
            self._has_provider_schema = bool(
                view.query("SELECT 1 FROM sqlite_master WHERE name='storage_provider_requests'")
            )
            self._has_capacity_schema = bool(
                view.query("SELECT 1 FROM sqlite_master WHERE name='job_capacity_allocations'")
            )
            self._has_scope_schema = bool(
                view.query("SELECT 1 FROM sqlite_master WHERE name='archive_execution_mode'")
            )
        self.limits = limits if limits is not None else ControllerLimits()
        self._secret, self._authorize = worker_secret, authorize
        self._fencing, self._authorize_scheduled = fencing, authorize_scheduled
        try:
            textual_secret = worker_secret.decode("utf-8")
        except UnicodeDecodeError:
            textual_secret = None
        if textual_secret:
            register_secret(textual_secret)
        self._clock = clock if clock is not None else lambda: datetime.now(UTC)
        self._interlock = IntentInterlock(intent_lock_path)
        self._mutex = threading.RLock()
        self._dispatch = threading.RLock()
        self._scope_owner: ArchiveScopeOwner | None = None
        self._reservations: dict[str, ArchiveScopeReservation] = {}
        self._peers: dict[str, PeerProcess] = {}
        self.native_targets = native_targets
        self._target_provider: SelectedNativeProviderLane | None = None
        self.recovery_qualification = recovery_qualification
        self._effects: JobEffectDispatcher | None = None
        if concurrency is not None:
            from hfcache.job_effect_admission import JobEffectDispatcher  # noqa: PLC0415

            if native_targets is None or recovery_qualification is None:
                raise JobProtocolError
            self._effects = JobEffectDispatcher(self, concurrency)
        self._origin_pins: dict[str, WorkerUnitPin] = {}
        self._target_peers: dict[tuple[WorkerRole, str], tuple[PeerProcess, int]] = {}
        self._closed = False
        self.authority_digest = jobs.library.bootstrap_digest
        controller_id = self.index.runtime["controller_id"]
        if not isinstance(controller_id, str):
            raise JobProtocolError
        self.controller_id = controller_id
        self._physical = observed_process_identity(new_run_id())
        self.controller_incarnation_id = self._register(self._physical, "controller")
        # Opening a controller is never an implicit operator resume.
        self._write(
            (
                Statement(
                    "UPDATE execution_control SET current_incarnation_id=?,mode='paused' "
                    "WHERE singleton=1",
                    (self.controller_incarnation_id,),
                ),
            )
        )

    def _now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise JobProtocolError
        return value.astimezone(UTC)

    def _query(self, sql: str, parameters: tuple = ()) -> tuple[SQLRow, ...]:
        with self.index.snapshot() as view:
            return view.query(sql, parameters)

    def _provider_dispatch_idle(self) -> bool:
        provider = self._target_provider
        return provider is None or provider.worker_dispatch_idle()

    def _provider_owns_slot(self) -> bool:
        return not self._provider_dispatch_idle() or (
            self._has_provider_schema
            and bool(
                self._query(
                    "SELECT 1 WHERE EXISTS(SELECT 1 FROM storage_provider_operations o "
                    "JOIN storage_provider_requests r USING(operation_id) "
                    f"WHERE o.state IN {PROVIDER_ACTIVE_SQL}) OR {LEGACY_PROVIDER_HOLD_SQL}"
                )
            )
        )

    def _write(
        self,
        units: tuple[Statement, ...],
        *,
        before_commit: Callable[[], bool] | None = None,
        reservation: ArchiveScopeReservation | None = None,
    ) -> tuple[SQLRow, ...]:
        # Prefix validation precedes COMMIT. A failed or future event cannot be
        # discarded merely to admit another report (INV-025).
        from hfcache.job_observation import JobObservations  # noqa: PLC0415 - DAO cycle

        retained: list[Statement] = []
        for unit in units:
            retained.append(unit)
            if unit.sql.startswith("INSERT INTO job_events("):
                body = unit.parameters[4]
                if not isinstance(body, str):
                    raise JobProtocolError
                retained.extend(JobObservations(self.jobs).retention_units(body))
        units = tuple(retained)
        parameters = [unit.parameters for unit in units]

        @contextmanager
        def commit_guard() -> Iterator[None]:
            with ExitStack() as guards:
                if reservation is not None:
                    guards.enter_context(reservation.commit_guard())
                guards.enter_context(nonsecret_guard(parameters))
                yield

        return self.index.submit(units, guard=commit_guard, before_commit=before_commit).result()

    def _control(self) -> tuple[str, int, str]:
        rows = self._query(
            "SELECT execution_id,claim_epoch,mode FROM execution_control WHERE singleton=1"
        )
        if len(rows) != 1:
            raise JobProtocolError
        return rows[0]

    def _scope_mode(self) -> tuple[str, str | None, str | None]:
        if not self._has_scope_schema:
            return _GLOBAL_SCOPE
        rows = self._query(
            "SELECT mode,execution_id,controller_incarnation_id FROM archive_execution_mode "
            "WHERE singleton=1"
        )
        if len(rows) != 1:
            raise JobProtocolError
        return rows[0]

    def scope_interlock(self) -> StartupInterlock | None:
        """Private loan for a separately qualified maintenance transition on the same OFD."""
        with self._dispatch:
            return None if self._scope_owner is None else self._scope_owner.transition_interlock()

    def require_global_handover_settled(self) -> None:
        """Retain the live operator and reporting routes until scoped custody is surrendered."""
        with self._dispatch:
            if (
                self._scope_owner is not None
                or self._reservations
                or self._scope_mode() != _GLOBAL_SCOPE
                or self._handover_held()
            ):
                raise JobProtocolError

    def handover_state(self, revision: str, qualification_digest: str) -> HandoverState:
        """Observe the selected owner's actual SQL, physical process and scoped lock custody."""
        from hfcache.archive_handover import HandoverState  # noqa: PLC0415 - opt-in operator

        with self._dispatch:
            native = self.native_targets
            if (
                native is None
                or self._closed
                or not self._has_scope_schema
                or not self.target_registration_current()
                or observed_process_identity(self._physical.instance_id) != self._physical
            ):
                raise JobProtocolError
            native.validate()
            rows = self._query(
                "SELECT c.execution_id,c.mode,h.held,m.mode,m.execution_id,"
                "m.controller_incarnation_id FROM execution_control c "
                "JOIN archive_handover_hold h USING(singleton) "
                "JOIN archive_execution_mode m USING(singleton) "
                "WHERE c.singleton=1 AND c.current_incarnation_id=?",
                (self.controller_incarnation_id,),
            )
            if len(rows) != 1:
                raise JobProtocolError
            execution, dispatch, held, mode, scoped_execution, incarnation = rows[0]
            if self._scope_owner is None:
                if (mode, scoped_execution, incarnation) != _GLOBAL_SCOPE:
                    raise JobProtocolError
            else:
                self._scope_owner.revalidate()
                if (mode, scoped_execution, incarnation) != (
                    "scoped",
                    execution,
                    self.controller_incarnation_id,
                ):
                    raise JobProtocolError
            return HandoverState.model_validate(
                {
                    "binding": self.binding,
                    "controller": self._physical,
                    "controller_incarnation_id": self.controller_incarnation_id,
                    "selection_digest": native.settings.selection_digest,
                    "qualification_digest": qualification_digest,
                    "archive_device": native.lock_inode[0],
                    "archive_inode": native.lock_inode[1],
                    "mode": mode,
                    "dispatch": dispatch,
                    "held": bool(held),
                    "revision": revision,
                }
            )

    def pending_handover_delivery(self) -> str | None:
        if not self._has_scope_schema:
            return None
        rows = self._query("SELECT delivery_digest FROM archive_handover_hold WHERE singleton=1")
        if len(rows) != 1:
            raise JobProtocolError
        return rows[0][0]

    def finish_handover_delivery(self, digest: str, final: HandoverState) -> None:
        """Release only the receipt fence. Dispatch still needs a separate protected resume."""
        with self._dispatch:
            native = self.native_targets
            if (
                native is None
                or self._closed
                or final.binding != self.binding
                or final.selection_digest != native.settings.selection_digest
                or native.lock_inode != (final.archive_device, final.archive_inode)
                or self._scope_mode()[0] != final.mode
                or self._control()[2] not in {"paused", "draining"}
            ):
                raise JobProtocolError
            native.validate()
            self._write(
                (
                    Statement(
                        "UPDATE archive_handover_hold SET delivery_digest=NULL WHERE singleton=1 "
                        "AND held=0 AND delivery_digest=? RETURNING held",
                        (digest,),
                        require_rows=True,
                    ),
                )
            )

    def begin_scope_handover(
        self,
        *,
        validate_source: Callable[[], None] | None = None,
        delivery_digest: str | None = None,
    ) -> None:
        """Stop new admissions first. Reports, lookup and stopped recovery remain available."""
        if self._closed or not self._has_scope_schema or self.native_targets is None:
            raise JobProtocolError
        with self._dispatch:
            if validate_source is not None:
                validate_source()
                if self._provider_owns_slot():
                    raise JobProtocolError
            if self._effects is not None:
                self._effects.invalidate_tickets()
            self._write(
                (
                    Statement(
                        "UPDATE execution_control SET mode='draining' "
                        "WHERE singleton=1 AND current_incarnation_id=? RETURNING mode",
                        (self.controller_incarnation_id,),
                        require_rows=True,
                    ),
                    Statement(
                        "UPDATE archive_handover_hold SET held=1,delivery_digest=? "
                        "WHERE singleton=1 AND delivery_digest IS NULL "
                        "AND (? IS NULL OR held=0) RETURNING held",
                        (delivery_digest, delivery_digest),
                        require_rows=True,
                    ),
                )
            )

    def select_scope_mode(
        self,
        mode: Literal["global", "scoped"],
        live: TransitionGuard,
        *,
        delivery_digest: str | None = None,
    ) -> None:
        from hfcache.database_restore import assert_no_restore_holds  # noqa: PLC0415 - DAO cycle

        native = self.native_targets
        if native is None or self._closed or mode not in {"scoped", "global"}:
            raise JobProtocolError
        operation = "scope_enter" if mode == "scoped" else "scope_leave"
        if (
            type(live) is not TransitionGuard
            or live.request.operation != operation
            or live.request.identity_digest != native.settings.selection_digest
        ):
            raise JobProtocolError
        enrolled = [(g.device, g.inode) for g in live.request.interlocks if g.role == "archive"]
        if enrolled != [native.lock_inode]:
            raise JobProtocolError

        def drained(expected_hold: int = 1) -> None:
            assert_no_restore_holds(self.index)
            if (
                not self.target_registration_current()
                or self._scope_mode()[0] not in {"global", "scoped"}
                or self._control()[2] not in {"paused", "draining"}
                or self._query(
                    "SELECT held,delivery_digest FROM archive_handover_hold WHERE singleton=1"
                )
                != ((expected_hold, delivery_digest),)
                or self._planning_work()
                or self._attempts()
                or self._reservations
                or self._origin_pins
                or self._provider_owns_slot()
            ):
                raise JobProtocolError

        with self._dispatch:
            drained()
            live.validate()
            selection = (mode, self.binding.execution_id, self.controller_incarnation_id)
            previous = self._scope_mode()
            owner = self._scope_owner
            if mode == "scoped":
                if previous != _GLOBAL_SCOPE or owner is not None:
                    raise JobProtocolError
                owner = ArchiveScopeOwner.acquire(
                    live, execution_id=self.binding.execution_id, check_drained=drained
                )
                # Preserve custody even if the SQL acknowledgement is lost.
                self._scope_owner = owner
            elif owner is not None:
                owner.fallback(live, check_drained=drained)
            elif previous != _GLOBAL_SCOPE:
                # A replacement may retire an empty old mode only with fresh proof that
                # its original controller is in the protected stopped cohort.
                original = previous[2]
                matched = [m for m in live.request.members if m.instance_id == original]
                if original == self.controller_incarnation_id or len(matched) != 1:
                    raise JobProtocolError
                if self._query(
                    "SELECT uid,pid,boot_id,start_ticks,session_id,process_group "
                    "FROM execution_incarnations WHERE incarnation_id=? AND role='controller'",
                    (original,),
                ) != (tuple(getattr(matched[0], name) for name in _PHYSICAL),):
                    raise JobProtocolError

            proof = live.validate()
            selected = selection if mode == "scoped" else _GLOBAL_SCOPE
            change = Statement(
                "UPDATE archive_execution_mode SET mode=?,execution_id=?,"
                "controller_incarnation_id=? "
                "WHERE singleton=1 AND mode=? AND execution_id IS ? "
                "AND controller_incarnation_id IS ? RETURNING mode",
                (*selected, *previous),
                require_rows=True,
            )
            release = Statement(
                "UPDATE archive_handover_hold SET held=0 WHERE singleton=1 AND held=1 "
                "AND delivery_digest IS ? RETURNING held",
                (delivery_digest,),
                require_rows=True,
            )
            if self.index.submit(
                (change, release),
                guard=lambda: live.commit_guard(proof),
                before_commit=self._provider_dispatch_idle,
            ).result() != ((mode,), (0,)):
                raise JobProtocolError
            if self._scope_mode() != selected:
                raise JobProtocolError
            if mode == "global" and owner is not None:
                owner.close(live, check_drained=lambda: drained(0))
                self._scope_owner = None

    @property
    def binding(self) -> ControllerBinding:
        execution_id, _, _ = self._control()
        return ControllerBinding(
            controller_id=self.controller_id,
            execution_id=execution_id,
            target_id="default",
            archive_id=self.jobs.library.bootstrap.storage.archive_id,
        )

    def _register(self, identity: ProcessIdentity, role: str) -> str:
        physical = tuple(getattr(identity, name) for name in _PHYSICAL)
        where = "role=? AND " + " AND ".join(name + "=?" for name in _PHYSICAL)
        # The original incarnation rows are immutable. Repeated authenticated progress and
        # capacity checks need no write transaction. Concurrent first registrations still
        # converge on the one selected writer below.
        existing = self._query(
            "SELECT incarnation_id FROM execution_incarnations WHERE " + where, (role, *physical)
        )
        if len(existing) == 1:
            return existing[0][0]
        rows = self._write(
            (
                Statement(
                    (
                        "INSERT INTO "
                        "execution_incarnations(incarnation_id,controller_id,role,uid"
                        ",pid,boot_id,start_ticks,session_id,process_group,registered"
                        "_at) SELECT ?,?,?,?,?,?,?,?,?,? WHERE NOT EXISTS(SELECT 1 FR"
                        "OM execution_incarnations WHERE "
                    )
                    + where
                    + ") AND "
                    + self._usage_sql
                    + "+1024<=?",
                    (
                        identity.instance_id,
                        self.controller_id,
                        role,
                        *physical,
                        format_timestamp(self._now()),
                        role,
                        *physical,
                        min(self.limits.max_bytes, self.jobs.limits.max_bytes),
                    ),
                ),
                Statement(
                    "SELECT incarnation_id FROM execution_incarnations WHERE " + where,
                    (role, *physical),
                ),
            )
        )
        if len(rows) != 1:
            raise _capacity()
        return rows[0][0]

    def _peer(self, identity: WorkerIdentity, peer: PeerProcess, role: WorkerRole) -> None:
        if self._closed or role not in {"writer", "verifier"}:
            raise JobProtocolError
        peer.check()
        if peer.identity != identity or self._register(identity, role) != identity.instance_id:
            raise JobProtocolError

    def hello(self, request: WorkerHello, peer: PeerProcess) -> HelloReply:
        request = decode_message(WorkerHello, request)
        self._peer(request.worker, peer, request.role)
        if (
            request.archive_id != self.binding.archive_id
            or request.authority_digest != self.authority_digest
        ):
            raise JobProtocolError
        return HelloReply(schema_version=1, binding=self.binding)

    def resume(self) -> None:
        from hfcache.database_restore import assert_no_restore_holds  # noqa: PLC0415 - SQL only

        if self._closed:
            raise JobProtocolError
        assert_no_restore_holds(self.index)
        with self._dispatch:
            self._check_dispatch_mode()
            self._write(
                (
                    Statement(
                        "UPDATE execution_control SET mode='running' "
                        "WHERE current_incarnation_id=?",
                        (self.controller_incarnation_id,),
                    ),
                )
            )

    def _handover_held(self) -> bool:
        return self._has_scope_schema and self._query(
            "SELECT held OR delivery_digest IS NOT NULL "
            "FROM archive_handover_hold WHERE singleton=1"
        ) != ((0,),)

    def _check_dispatch_mode(self) -> bool:
        selected = self._scope_mode()
        if self._handover_held():
            raise JobProtocolError
        if self._scope_owner is None:
            if selected != _GLOBAL_SCOPE:
                raise JobProtocolError
            return False
        self._scope_owner.revalidate()
        if selected != ("scoped", self.binding.execution_id, self.controller_incarnation_id):
            raise JobProtocolError
        return True

    def drain_dispatch(self, current: Callable[[], None]) -> None:
        """Compare with the observed owner under the same exclusion as worker claims."""
        with self._dispatch:
            current()
            self._check_dispatch_mode()
            self.stop_accepting()

    def resume_dispatch(self, live: TransitionGuard, current: Callable[[], None]) -> None:
        """Resume this mode only with its original interlocks and no unfinished effects."""
        from hfcache.database_restore import assert_no_restore_holds  # noqa: PLC0415

        native = self.native_targets
        if (
            native is None
            or type(live) is not TransitionGuard
            or live.request.operation != "runtime_start"
            or live.request.identity_digest != native.settings.selection_digest
            or [(g.device, g.inode) for g in live.request.interlocks if g.role == "archive"]
            != [native.lock_inode]
        ):
            raise JobProtocolError
        with self._dispatch:
            current()
            self._check_dispatch_mode()
            assert_no_restore_holds(self.index)
            if (
                self._closed
                or self._attempts()
                or self._origin_pins
                or self._reservations
                or self._provider_owns_slot()
            ):
                raise JobProtocolError
            proof = live.validate()
            statement = Statement(
                "UPDATE execution_control SET mode='running' WHERE singleton=1 "
                "AND mode IN ('paused','draining') AND current_incarnation_id=? "
                "AND execution_id=? RETURNING mode",
                (self.controller_incarnation_id, self.binding.execution_id),
                require_rows=True,
            )
            if self.index.submit(
                (statement,),
                guard=lambda: live.commit_guard(proof),
                before_commit=self._provider_dispatch_idle,
            ).result() != (("running",),):
                raise JobProtocolError

    def stop_accepting(self) -> None:
        with self._dispatch:
            if self._effects is not None:
                self._effects.invalidate_tickets()
            self._write(
                (
                    Statement(
                        "UPDATE execution_control SET mode='draining' "
                        "WHERE current_incarnation_id=?",
                        (self.controller_incarnation_id,),
                    ),
                )
            )

    def _attempts(self, identifier: str | None = None) -> list[dict[str, Any]]:
        """Fetch an exact attempt, or every holder including unresolved stopped effects."""
        rows = self._query(
            "SELECT "
            + _ATTEMPT_SELECT
            + ",i.schema_version,i.specification->>'$.storage_spec_version',"
            "i.specification->>'$.storage_snapshot_digest',"
            + (
                "EXISTS(SELECT 1 FROM job_scoped_grants g WHERE g.attempt_id=a.attempt_id)"
                if self._has_scope_schema
                else "0"
            )
            + " FROM job_attempts a "
            "JOIN job_specifications i ON i.job_id=a.job_id WHERE "
            + ("a.attempt_id=?" if identifier is not None else "a.state IN " + _ACTIVE)
            + " ORDER BY a.epoch",
            (identifier,) if identifier is not None else (),
        )
        fields = (*_ATTEMPT_FIELDS, *_ATTEMPT_TARGET_FIELDS)
        return [dict(zip(fields, row, strict=True)) for row in rows]

    def _attempt(self, identifier: str) -> dict[str, Any] | None:
        attempts = self._attempts(identifier)
        if not attempts:
            return None
        if len(attempts) != 1:
            raise JobProtocolError
        return attempts[0]

    def _retain(self, attempt_id: str, peer: PeerProcess) -> None:
        with self._mutex:
            if attempt_id not in self._peers:
                self._peers[attempt_id] = peer.retain()

    def bind_target_provider(self, provider: SelectedNativeProviderLane) -> None:
        from hfcache.storage_provider_api_lane import SelectedNativeProviderLane  # noqa: PLC0415

        if (
            type(provider) is not SelectedNativeProviderLane
            or self._target_provider is not None
            or self.native_targets is None
            or provider.state.index is not self.index
            or provider.state.targets.policy != self.native_targets.policy
            or provider._driver._runtime.controller is not self  # noqa: SLF001
        ):
            raise JobProtocolError
        self._target_provider = provider

    def _target_owner_current(self) -> bool:
        provider = self._target_provider
        if provider is None or not provider.can_admit(provider.state):
            return False
        return self.target_registration_current()

    def target_registration_current(self) -> bool:
        """Retain original custody through reconciliation while holding admission interlocks."""
        provider = self._target_provider
        if provider is None or not provider.can_observe(provider.state):
            return False
        driver = provider._driver  # noqa: SLF001 - exact bound registration and SQL capability
        try:
            if not driver._has_enrolled_registration():  # noqa: SLF001
                return False
            driver._current()  # noqa: SLF001 - validates actual barrier, SQL owner and broker pidfd
        except OSError, ValueError, RuntimeError, HfcacheError:
            return False
        return True

    def _register_target_peer(
        self,
        request: WorkerClaim
        | WorkerScopedHello
        | WorkerEffectPlan
        | WorkerEffectClaim
        | WorkerEffectDecline,
        peer: PeerProcess,
    ) -> bool:
        native = self.native_targets
        profile = request.target_profile
        role = request.role
        if (
            native is None
            or not self._target_owner_current()
            or profile is None
            or (profile.policy_digest, profile.selection_digest)
            != (native.policy.digest, native.settings.selection_digest)
        ):
            return False
        try:
            namespace = native.private_view(peer.identity.pid)
            peer.check()
            if namespace != profile.mount_namespace:
                return False
        except OSError, HfcacheError:
            return False
        return self._remember_target_peer(role, peer, namespace)

    def _remember_target_peer(self, role: WorkerRole, peer: PeerProcess, namespace: int) -> bool:
        key = role, peer.identity.instance_id
        with self._mutex:
            if self._closed:
                return False
            if previous := self._target_peers.get(key):
                return previous[0].identity == peer.identity and previous[1] == namespace
            # Role discovery has its own bounded pidfd references. Evicting a dead
            # registration never touches any attempt's independently pinned origin.
            registered = [k for k in self._target_peers if k[0] == role]
            if len(registered) >= _MAX_REGISTERED_ROLE_PEERS:
                for candidate in registered:
                    if self._target_peers[candidate][0].original_exited():
                        self._target_peers.pop(candidate)[0].close()
                        break
                else:
                    return False
            self._target_peers[key] = peer.retain(), namespace
        return True

    def target_execution_available(self, command: JobCommand) -> bool:
        """Check each original role registration until a live qualified peer is found."""
        native = self.native_targets
        if (
            command not in {JobCommand.PLAN, JobCommand.SYNC, JobCommand.VERIFY}
            or self._closed
            or native is None
            or not self._target_owner_current()
        ):
            return False
        role: WorkerRole = "verifier" if command == JobCommand.VERIFY else "writer"
        with self._mutex:
            for (registered_role, _), (peer, namespace) in self._target_peers.items():
                if role != registered_role:
                    continue
                try:
                    peer.check()
                    valid = native.private_view(peer.identity.pid) == namespace
                    peer.check()
                except OSError, HfcacheError:
                    continue
                if valid:
                    return True
        return False

    def _scope(
        self, attempt: dict, detail: StoredJobDetail | None = None
    ) -> TargetAttemptScope | AttemptScope:
        # Existing capabilities keep the accepted original control binding and bytes.
        common: dict[str, Any] = {
            "controller_id": attempt["controller_id"],
            "execution_id": attempt["execution_id"],
            "target_id": "default",
            "archive_id": self.jobs.library.bootstrap.storage.archive_id,
            "job_id": attempt["job_id"],
            "attempt_id": attempt["attempt_id"],
            "epoch": attempt["epoch"],
            "worker_incarnation_id": attempt["worker_incarnation_id"],
            "item_ordinal": None,
        }
        if detail is not None:
            intent = detail.intent
            if (attempt["target_id"], attempt["archive_id"]) != (
                intent.target_id,
                intent.archive_id,
            ):
                raise JobProtocolError
            if intent.schema_version == 1:
                return AttemptScope(**common)
            version, digest = intent.storage_spec_version, intent.storage_snapshot_digest
        elif attempt["schema_version"] == 1:
            return AttemptScope(**common)
        else:
            version, digest = attempt["storage_spec_version"], attempt["storage_snapshot_digest"]
        return TargetAttemptScope(
            **common,
            target=AttemptTarget(
                target_id=attempt["target_id"],
                archive_id=attempt["archive_id"],
                spec_version=version,
                snapshot_digest=digest,
            ),
        )

    def _lease(self, attempt: dict, detail: StoredJobDetail | None = None) -> JobLease:
        detail = self.jobs.get(attempt["job_id"]) if detail is None else detail
        scope = self._scope(attempt, detail)
        if (
            scope.binding() != self.binding
            or detail.job.intent_digest != attempt["specification_digest"]
        ):
            raise JobProtocolError
        metadata = None
        if attempt["metadata_json"] is not None:
            body = attempt["metadata_json"]
            if hashlib.sha256(body.encode()).hexdigest() != attempt["metadata_digest"]:
                raise JobProtocolError
            metadata = LibraryMetadataSnapshot.model_validate_json(body)
        config = materialize_job(
            self.index, detail.job.job_id, detail.intent, self.jobs.library.bootstrap
        )
        if config.fingerprint() != attempt["config_fingerprint"]:
            raise JobProtocolError
        capability = attempt_capability(self._secret, scope)
        register_secret(capability)
        if not valid_capability(attempt["token_digest"], capability):
            raise JobProtocolError
        storage = (
            read_target_execution_facts(self.index, detail.job.job_id)
            if detail.intent.schema_version == TARGET_JOB_VERSION
            else None
        )
        if storage is not None and self.native_targets is not None:
            self.native_targets.require_policy(storage.policy)
        lease = JobLease(
            schema_version=detail.intent.schema_version,
            storage=storage,
            scope=scope,
            capability=capability,
            attempt_state=attempt["state"],
            last_sequence=attempt["last_sequence"],
            domain_run_id=attempt["domain_run_id"],
            config_fingerprint=attempt["config_fingerprint"],
            intent=detail.intent,
            work=self._work(attempt, detail),
            metadata=metadata,
            resolved=tuple(
                ResolvedItem(
                    job_id=detail.job.job_id,
                    ordinal=item.ordinal,
                    configuration=item.configuration,
                    commit_sha=item.commit_sha,
                )
                for item in detail.items
                if item.commit_sha is not None
            ),
            lease_deadline=datetime.fromisoformat(
                attempt["lease_deadline"].replace("Z", "+00:00")
            ).timestamp(),
        )
        canonical_bytes(Claimed(schema_version=1, outcome="claimed", lease=lease))
        with nonsecret_guard(lease.model_dump(mode="json", exclude={"capability"}), reading=True):
            return lease

    def _work(self, attempt: dict, detail: StoredJobDetail) -> FrozenAttemptWork:
        if "work_json" in attempt:
            return FrozenAttemptWork.model_validate_json(attempt["work_json"])
        rows = self._query(
            "SELECT work_json,work_digest FROM job_attempt_work WHERE attempt_id=?",
            (attempt["attempt_id"],),
        )
        if len(rows) != 1:
            raise JobProtocolError
        work = FrozenAttemptWork.model_validate_json(rows[0][0])
        if rows[0][1] is None:
            expected = tuple(range(len(detail.items))) if detail.intent.command == "sync" else None
            if attempt["attempt_number"] != 1 or work.selected_ordinals != expected:
                raise JobProtocolError
        elif hashlib.sha256(rows[0][0].encode()).hexdigest() != rows[0][1]:
            raise JobProtocolError
        return work

    def control(
        self, request: WorkerControlRequest, peer: PeerProcess, *, role: WorkerRole
    ) -> WorkerControlReply:
        request = decode_message(WorkerControlRequest, request)
        self._peer(peer.identity, peer, role)
        scope = request.scope
        attempt = self._attempt(scope.attempt_id)
        if (
            attempt is None
            or scope.item_ordinal is not None
            or scope.binding() != self.binding
            or scope.worker_incarnation_id != peer.identity.instance_id
            or self._scope(attempt) != scope
            or (attempt["command"] == "verify") != (role == "verifier")
            or not valid_capability(attempt["token_digest"], request.capability)
            or not hmac.compare_digest(attempt_capability(self._secret, scope), request.capability)
            or attempt["state"] not in {"claimed", "running", "stopping", "uncertain"}
        ):
            raise JobProtocolError
        if attempt["scoped"]:
            if attempt["state"] not in {"claimed", "running"}:
                raise JobProtocolError
            self._check_scoped_attempt(scope, peer)
        rows = self._query(
            "SELECT cancellation_requested FROM jobs WHERE job_id=?", (scope.job_id,)
        )
        if len(rows) != 1:
            raise JobProtocolError
        return WorkerControlReply(
            schema_version=request.schema_version,
            scope=scope,
            cancel_requested=bool(rows[0][0]),
            control=self._report_control(scope.attempt_id, self._control()[2]),
        )

    def _report_control(self, attempt_id: str, mode: str) -> Literal["continue", "drain"]:
        if mode == "running" or (
            mode == "draining"
            and self._effects is not None
            and self._effects.may_finish_during_drain(attempt_id)
        ):
            return "continue"
        return "drain"

    def claim(self, request: WorkerClaim, peer: PeerProcess) -> ClaimReply:
        request = decode_message(WorkerClaim, request)
        with self._dispatch:
            held = self._handover_held()
            if held or self._check_dispatch_mode():
                self._peer(request.worker, peer, request.role)
                if request.binding != self.binding:
                    raise JobProtocolError
                return ClaimIdle(
                    schema_version=1, outcome="idle", reason="draining" if held else "busy"
                )
            return self._pull(request, peer)

    @property
    def effect_dispatch(self) -> JobEffectDispatcher:
        if self._effects is None:
            raise JobProtocolError
        return self._effects

    def scoped_owner(self, request: WorkerScopedHello, peer: PeerProcess) -> ArchiveCustodyIdentity:
        request = decode_message(WorkerScopedHello, request)
        self._peer(request.worker, peer, request.role)
        with self._dispatch:
            if (
                request.binding != self.binding
                or self._scope_owner is None
                or not self._check_dispatch_mode()
                or not self._register_target_peer(request, peer)
            ):
                raise JobProtocolError
            return self._scope_owner.identity

    def claim_scoped(
        self, request: WorkerScopedClaim, peer: PeerProcess
    ) -> ScopedClaimed | ClaimIdle | RepositoryWait:
        request = decode_message(WorkerScopedClaim, request)
        with self._dispatch:
            owner = self._scope_owner
            if owner is None or request.owner != owner.identity or request.binding != self.binding:
                raise JobProtocolError
            if self._handover_held():
                self._peer(request.worker, peer, request.role)
                return ClaimIdle(schema_version=1, outcome="idle", reason="draining")
            if not self._check_dispatch_mode():
                raise JobProtocolError
            if self._effects is not None:
                self._peer(request.worker, peer, request.role)
                return ClaimIdle(schema_version=1, outcome="idle", reason="authorization")
            negotiated = WorkerClaim(
                schema_version=TARGET_JOB_VERSION,
                action="claim",
                role=request.role,
                binding=request.binding,
                worker=request.worker,
                target_profile=request.target_profile,
                progress_version=request.progress_version,
                recovery_version=request.recovery_version,
            )
            reply = self._pull(negotiated, peer, scoped=request)
            if isinstance(reply, ClaimIdle):
                if reply.reason == "busy" and self._queued_repo_conflict(request.role):
                    return RepositoryWait(
                        schema_version=3, outcome="idle", reason="repository_busy"
                    )
                return reply
            self._check_scoped_attempt(reply.lease.scope, peer)
            return ScopedClaimed.for_lease(reply.lease, request)

    def _queued_repo_conflict(self, role: WorkerRole) -> bool:
        rows = self._query(
            "SELECT EXISTS(SELECT 1 FROM active_scoped_job_grants g "
            "WHERE g.target_id=c.target_id AND g.archive_id=c.archive_id "
            "AND g.repository_type=c.repository_type AND g.repository_id=c.repository_id) "
            "FROM jobs j JOIN scoped_job_candidates c USING(job_id) "
            "WHERE j.command=? AND j.state='queued' AND j.admission_sealed=1 "
            "AND j.cancellation_requested=0 AND j.history_expired=0 ORDER BY j.job_number LIMIT 1",
            ("verify" if role == "verifier" else "sync",),
        )
        return rows == ((1,),)

    def _pull(  # noqa: PLR0911, PLR0912, PLR0915 - finite admission and replay guards
        self, request: WorkerClaim, peer: PeerProcess, *, scoped: WorkerScopedClaim | None = None
    ) -> ClaimReply:
        from hfcache.database_restore import (  # noqa: PLC0415 - before replay
            assert_no_restore_holds,
        )

        if self._closed:
            raise JobProtocolError
        assert_no_restore_holds(self.index)
        self._peer(request.worker, peer, request.role)
        if request.binding != self.binding:
            raise JobProtocolError
        target_capable = (
            request.schema_version == TARGET_JOB_VERSION
            and self._register_target_peer(request, peer)
        )
        if scoped is not None and not target_capable:
            return ClaimIdle(schema_version=2, outcome="idle", reason="target_unavailable")
        self.reconcile_cancellations()
        holders = self._attempts()
        if scoped is not None:
            if any(a["attempt_id"] not in self._reservations for a in holders):
                return ClaimIdle(schema_version=1, outcome="idle", reason="busy")
            incumbents = [
                a for a in holders if a["worker_incarnation_id"] == request.worker.instance_id
            ]
        else:
            incumbents = holders
        if len(incumbents) > 1:
            raise JobProtocolError
        if incumbents:
            active = incumbents[0]
            if active["worker_incarnation_id"] != request.worker.instance_id or (
                active["command"] == "verify"
            ) != (request.role == "verifier"):
                return ClaimIdle(schema_version=1, outcome="idle", reason="busy")
            if scoped is not None and active["state"] not in {"claimed", "running"}:
                return ClaimIdle(schema_version=1, outcome="idle", reason="busy")
            if not target_capable and active["schema_version"] == TARGET_JOB_VERSION:
                return ClaimIdle(schema_version=1, outcome="idle", reason="authorization")
            try:
                lease = self._lease(active)
            except HfcacheError as error:
                if target_capable and any(
                    problem.code in {"HFMNT016", "HFMNT017"} for problem in error.problems
                ):
                    return ClaimIdle(schema_version=2, outcome="idle", reason="target_unavailable")
                raise
            if lease.attempt_state == "claimed" and self._control()[2] != "running":
                mode = self._control()[2]
                return ClaimIdle(
                    schema_version=1,
                    outcome="idle",
                    reason="draining" if mode == "draining" else "paused",
                )
            if lease.attempt_state == "claimed" and (
                not self._scheduled_allowed(active["job_id"])
                or not self._recovery_allowed(
                    active["job_id"], before=active["attempt_number"], peer=peer
                )
                or self._authorize(
                    self.jobs.get(active["job_id"]).job.principal, JobCommand(active["command"])
                )
                is not True
            ):
                return ClaimIdle(schema_version=1, outcome="idle", reason="authorization")
            self._retain(active["attempt_id"], peer)
            return Claimed(schema_version=1, outcome="claimed", lease=lease)
        _, _, mode = self._control()
        if mode != "running":
            return ClaimIdle(
                schema_version=1,
                outcome="idle",
                reason="draining" if mode == "draining" else "paused",
            )
        if self._provider_owns_slot():
            return ClaimIdle(schema_version=1, outcome="idle", reason="busy")
        if scoped is not None and len(holders) >= _MAX_SCOPED_WORKFLOWS:
            return ClaimIdle(schema_version=1, outcome="idle", reason="busy")
        commands = "('verify')" if request.role == "verifier" else "('sync','plan')"
        rows = self._query(
            (
                "SELECT job_id FROM jobs WHERE state IN "
                "('queued','needs_attention') AND admission_sealed=1 AND "
                "cancellation_requested=0 AND history_expired=0 AND command "
                "IN "
            )
            + commands
            + (
                ""
                if target_capable
                else " AND EXISTS(SELECT 1 FROM job_specifications i WHERE i.job_id=jobs.job_id "
                "AND i.specification->>'$.schema_version'=1)"
            )
            + (
                " AND EXISTS(SELECT 1 FROM scoped_job_candidates c WHERE c.job_id=jobs.job_id "
                "AND NOT EXISTS(SELECT 1 FROM active_scoped_job_grants g WHERE "
                "g.target_id=c.target_id AND g.archive_id=c.archive_id "
                "AND g.repository_type=c.repository_type AND g.repository_id=c.repository_id))"
                if scoped is not None
                else ""
            )
            + " AND ((SELECT count(*) FROM job_attempts a WHERE a.job_id=jobs.job_id)=0 "
            "OR EXISTS(SELECT 1 FROM job_attempts a WHERE a.job_id=jobs.job_id "
            "AND a.state='stopped' AND a.attempt_number<3 "
            "AND (EXISTS(SELECT 1 FROM job_recovery_records r WHERE r.attempt_id=a.attempt_id "
            "AND r.disposition='retry_ready') OR EXISTS(SELECT 1 FROM job_joined_retries r "
            "WHERE r.attempt_id=a.attempt_id)) "
            "AND a.attempt_number=(SELECT max(attempt_number) FROM job_attempts "
            "WHERE job_id=jobs.job_id))) ORDER BY job_number LIMIT ?",
            (self.limits.claim_candidates,),
        )
        refused = False
        target_unavailable = False
        provider_busy = False

        def provider_released() -> bool:
            # Called by the sole SQLite writer after the attempt is staged.
            # SQL excludes active providers; the local driver retains the slot
            # through its broker's authenticated post-ACK closure observation.
            nonlocal provider_busy
            provider_busy = not self._provider_dispatch_idle()
            return not provider_busy

        for (job_id,) in rows:
            detail = self.jobs.get(job_id)
            if not self._scheduled_allowed(job_id):
                refused = True
                continue
            if not self._recovery_allowed(job_id, peer=peer):
                refused = True
                continue
            if self._authorize(detail.job.principal, detail.job.command) is not True:
                refused = True
                continue
            try:
                metadata = (
                    self.jobs.library.metadata_snapshot() if request.role == "writer" else None
                )
                reply = self._claim(
                    detail,
                    scoped or request,
                    metadata,
                    peer=peer,
                    before_commit=provider_released,
                )
            except ReadIndexConstraintError:
                # The provider can take the single SQL slot after the candidate read.
                if provider_busy or self._provider_owns_slot():
                    return ClaimIdle(schema_version=1, outcome="idle", reason="busy")
                raise
            except ScopeBusyError:
                return ClaimIdle(schema_version=1, outcome="idle", reason="busy")
            except ValueError, JobProtocolError:
                if scoped is not None:
                    raise
                return ClaimIdle(schema_version=1, outcome="idle", reason="metadata_capacity")
            except HfcacheError as error:
                if target_capable and any(
                    problem.code in {"HFMNT016", "HFMNT017"} for problem in error.problems
                ):
                    target_unavailable = True
                    continue
                if any(problem.code in {"HFAPI005", "HFAPI006"} for problem in error.problems):
                    return ClaimIdle(schema_version=1, outcome="idle", reason="metadata_capacity")
                raise
            if reply is not None:
                self._retain(reply.lease.scope.attempt_id, peer)
                return reply
            return ClaimIdle(
                schema_version=1,
                outcome="idle",
                reason="busy" if self._attempts() else "metadata_capacity",
            )
        if target_unavailable:
            return ClaimIdle(schema_version=2, outcome="idle", reason="target_unavailable")
        if scoped is not None and holders and not rows:
            return ClaimIdle(schema_version=1, outcome="idle", reason="busy")
        return ClaimIdle(
            schema_version=1, outcome="idle", reason="authorization" if refused else "no_work"
        )

    def _scheduled_allowed(self, job_id: str) -> bool:
        installed = self._query(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_schedule_decisions'"
        )
        linked = installed and self._query(
            "SELECT 1 FROM job_schedule_decisions WHERE job_id=? AND kind='admitted' LIMIT 1",
            (job_id,),
        )
        manual = linked and self._query(
            "SELECT 1 FROM job_bindings b WHERE b.job_id=? AND NOT EXISTS("
            "SELECT 1 FROM job_schedule_decisions d WHERE d.job_id=b.job_id "
            "AND d.kind='admitted' AND d.key_digest=b.key_digest) LIMIT 1",
            (job_id,),
        )
        if manual:
            return True
        return not linked or (
            self._authorize_scheduled is not None and self._authorize_scheduled(job_id) is True
        )

    def _recovery_allowed(
        self, job_id: str, *, before: int = MAX_ATTEMPTS + 1, peer: PeerProcess | None = None
    ) -> bool:
        rows = self._query(
            "SELECT a.attempt_id,json_extract(r.proof_json,'$.stopped_target_grant'),"
            "r.controller_incarnation_id FROM job_attempts a "
            "JOIN job_recovery_records r USING(attempt_id) WHERE a.job_id=? "
            "AND a.attempt_number<? AND r.disposition='retry_ready' "
            "ORDER BY a.attempt_number DESC LIMIT 1",
            (job_id, before),
        )
        if not rows:
            return True
        attempt = self._attempt(rows[0][0])
        if attempt is None:
            raise JobProtocolError
        worker = self._worker_identity(attempt)
        if (grant_reference := rows[0][1]) is not None:
            from hfcache.job_target_recovery import (  # noqa: PLC0415
                GrantWitness,
                RecoveryGrantReference,
            )

            if (
                peer is None
                or rows[0][2] != self.controller_incarnation_id
                or self.native_targets is None
                or self.recovery_qualification is None
                or not self._target_owner_current()
            ):
                return False
            try:
                reference = RecoveryGrantReference.model_validate_json(grant_reference)
                witness = GrantWitness(
                    self.native_targets,
                    attempt["attempt_id"],
                    self.recovery_qualification,
                    worker,
                    observer_pid=reference.observer_pid,
                    observer_start=reference.observer_start_ticks,
                )
                return (
                    witness.digest == reference.sha256
                    and witness.provider.qualification_digest == reference.qualification_digest
                    and witness.grant.execution_id == attempt["execution_id"]
                    and witness.replacement(peer)
                )
            except OSError, ValueError, HfcacheError:
                return False
        if self._fencing is None or stopped_identity(worker) is None:
            return False
        fence = self._fencing(worker)
        return (
            isinstance(fence, DescendantFence)
            and fence.worker == worker
            and 0 <= (self._now() - fence.observed_at).total_seconds() <= _FENCE_SECONDS
        )

    def _event(self, detail: StoredJobDetail, kind: str, data: dict, now: datetime) -> str:
        body = _json(
            JobEvent.model_validate_json(
                _json(
                    {
                        "schema_version": 1,
                        "job_id": detail.job.job_id,
                        "sequence": detail.job.event_sequence + 1,
                        "kind": kind,
                        "at": format_timestamp(now),
                        "data": data,
                    }
                )
            )
        )
        if len(body.encode()) > self.jobs.limits.max_event_bytes:
            raise _capacity()
        return body

    def _event_unit(  # noqa: PLR0913, PLR0917 - event scope and native atomic marker are explicit
        self,
        detail: StoredJobDetail,
        kind: str,
        data: dict,
        now: datetime,
        guard: str,
        parameters: tuple,
    ) -> Statement:
        body = self._event(detail, kind, data, now)
        return Statement(
            (
                "INSERT INTO "
                "job_events(job_id,sequence,schema_version,kind,occurred_at,e"
                "vent) SELECT ?,?,1,?,?,? WHERE "
            )
            + guard,
            (
                detail.job.job_id,
                detail.job.event_sequence + 1,
                kind,
                format_timestamp(now),
                body,
                *parameters,
            ),
        )

    def _attempt_data(self, attempt: dict, action: str) -> dict:
        return {
            "attempt_id": attempt["attempt_id"],
            "epoch": attempt["epoch"],
            "worker_role": "verifier" if attempt["command"] == "verify" else "writer",
            "domain_run_id": attempt["domain_run_id"],
            "action": action,
        }

    def _claim(  # noqa: PLR0913 - charge physical admission with its leased attempt
        self,
        detail: StoredJobDetail,
        request: WorkerClaim | WorkerScopedClaim,
        metadata: LibraryMetadataSnapshot | None,
        *,
        peer: PeerProcess | None = None,
        before_commit: Callable[[], bool] | None = None,
        effect: AdmittedEffect | None = None,
    ) -> Claimed | None:
        now = self._now()
        execution_id, epoch, mode = self._control()
        if mode != "running" or detail.intent.authority_digest != self.authority_digest:
            return None
        body = None if metadata is None else _json(metadata)
        if body is not None and len(body.encode()) > MAX_METADATA_BYTES:
            raise JobProtocolError
        number = (
            self._query("SELECT count(*) FROM job_attempts WHERE job_id=?", (detail.job.job_id,))[
                0
            ][0]
            + 1
        )
        if number > MAX_ATTEMPTS:
            return None
        work = FrozenAttemptWork(
            schema_version=1,
            command=detail.intent.command,
            selected_ordinals=tuple(
                item.ordinal
                for item in detail.items
                if item.state.value not in {"succeeded", "failed", "cancelled"}
            )
            if detail.intent.command == "sync"
            else None,
        )
        work_body = _json(work)
        attempt: dict[str, Any] = {
            "attempt_id": new_run_id(),
            "job_id": detail.job.job_id,
            "command": detail.job.command.value,
            "attempt_number": number,
            "execution_id": execution_id,
            "epoch": epoch + 1,
            "controller_id": self.controller_id,
            "controller_incarnation_id": self.controller_incarnation_id,
            "worker_incarnation_id": request.worker.instance_id,
            "target_id": detail.intent.target_id,
            "archive_id": detail.intent.archive_id,
            "specification_digest": detail.job.intent_digest,
            "domain_run_id": new_run_id() if effect is None else effect.ticket.domain_run_id,
            "config_fingerprint": materialize_job(
                self.index, detail.job.job_id, detail.intent, self.jobs.library.bootstrap
            ).fingerprint(),
            "metadata_json": body,
            "metadata_digest": None if body is None else hashlib.sha256(body.encode()).hexdigest(),
            "metadata_observed_at": None
            if metadata is None
            else format_timestamp(metadata.observed_at),
            "state": "claimed",
            "state_version": 1,
            "last_sequence": 0,
            "heartbeat_sequence": 0,
            "heartbeat_at": format_timestamp(now),
            "lease_deadline": format_timestamp(now + timedelta(seconds=self.limits.lease_seconds)),
            "created_at": format_timestamp(now),
            "claim_sealed": 0,
        }
        attempt["token_digest"] = capability_digest(
            attempt_capability(self._secret, self._scope(attempt, detail))
        )
        # Validate the whole actual reply before any claim can be committed.
        attempt["work_json"] = work_body
        lease = self._lease(attempt, detail)
        del attempt["work_json"]
        guard = "EXISTS(SELECT 1 FROM job_attempts WHERE attempt_id=? AND claim_sealed=0)"
        identifier = (attempt["attempt_id"],)
        fields = tuple(attempt)
        size = (0 if body is None else len(body.encode())) + 8192
        scope_units: tuple[Statement, ...] = ()
        exclusion = "AND NOT EXISTS(SELECT 1 FROM job_attempts WHERE state IN " + _ACTIVE + ") "
        scoped = request if isinstance(request, WorkerScopedClaim) else None
        if scoped is not None:
            if peer is None or self.recovery_qualification is None or self.native_targets is None:
                raise JobProtocolError
            scope_units = (Statement(SCOPED_GRANT_INSERT_SQL, identifier),)
            size += SCOPED_GRANT_BYTES
            if self._has_capacity_schema:
                from hfcache.job_capacity_schema import (  # noqa: PLC0415
                    CAPACITY_ROW_BYTES,
                    CONTROL_ROW_BYTES,
                )

                size += CONTROL_ROW_BYTES if effect is None else CAPACITY_ROW_BYTES
            if effect is not None:
                effect.reply(lease)
                scope_units += effect.units(lease.scope.attempt_id)
            # The schema checks the exact sealed grant for each incumbent and the
            # candidate in the same transaction. The owner already holds its local guards.
            exclusion = (
                "AND EXISTS(SELECT 1 FROM archive_execution_mode m JOIN execution_control c "
                "ON c.execution_id=m.execution_id AND "
                "c.current_incarnation_id=m.controller_incarnation_id WHERE m.mode='scoped') "
            )
        proof_parameters: tuple[str, ...] = ()
        if effect is not None:
            from hfcache.job_effect_admission import LATEST_VALIDATION  # noqa: PLC0415

            exclusion += "AND (" + LATEST_VALIDATION + ")=? "
            proof_parameters = (effect.ticket.intent.target_id, effect.validation_operation)
        units = (
            Statement(
                "INSERT INTO job_attempts("
                + ",".join(fields)
                + ") SELECT "
                + ",".join("?" for _ in fields)
                + " WHERE EXISTS(SELECT 1 FROM execution_control "
                "WHERE execution_id=? AND claim_epoch=? AND mode='running' "
                "AND current_incarnation_id=?) "
                + exclusion
                + "AND (SELECT count(*) FROM job_attempts WHERE job_id=?)=? "
                + (
                    "AND EXISTS(SELECT 1 FROM jobs WHERE job_id=? AND state IN "
                    "('queued','needs_attention') "
                )
                + ("AND admission_sealed=1 AND cancellation_requested=0 AND history_expired=0 ")
                + "AND intent_digest=? AND event_sequence=?) "
                "AND " + self._usage_sql + "+?<=?",
                (
                    *attempt.values(),
                    execution_id,
                    epoch,
                    self.controller_incarnation_id,
                    *proof_parameters,
                    detail.job.job_id,
                    number - 1,
                    detail.job.job_id,
                    detail.job.intent_digest,
                    detail.job.event_sequence,
                    size,
                    min(self.limits.max_bytes, self.jobs.limits.max_bytes),
                ),
            ),
            Statement(
                "INSERT INTO job_attempt_work SELECT ?,?,? WHERE " + guard,
                (
                    *identifier,
                    work_body,
                    hashlib.sha256(work_body.encode()).hexdigest(),
                    *identifier,
                ),
            ),
            Statement(
                "UPDATE execution_control SET claim_epoch=claim_epoch+1 WHERE " + guard, identifier
            ),
            *scope_units,
            Statement(
                (
                    "UPDATE jobs SET "
                    "state='running',state_version=state_version+1 WHERE "
                    "job_id=? AND "
                )
                + guard,
                (detail.job.job_id, *identifier),
            ),
            self._event_unit(
                detail, "attempt", self._attempt_data(attempt, "claimed"), now, guard, identifier
            ),
            Statement(
                "INSERT INTO job_attempt_seals SELECT ?,1 WHERE " + guard,
                (*identifier, *identifier),
            ),
            Statement(
                ("SELECT attempt_id FROM job_attempts WHERE attempt_id=? AND claim_sealed=1"),
                identifier,
            ),
        )
        if not self._seal_claim(lease, units, peer, scoped, before_commit):
            return None
        if detail.intent.schema_version == TARGET_JOB_VERSION:
            # A provider may have completed between the speculative read and this claim.
            # The sealed global slot now excludes further physical inventory changes.
            lease = self._lease(attempt, detail)
        return Claimed(schema_version=1, outcome="claimed", lease=lease)

    def _seal_claim(
        self,
        lease: JobLease,
        units: tuple[Statement, ...],
        peer: PeerProcess | None,
        request: WorkerScopedClaim | None,
        before_commit: Callable[[], bool] | None,
    ) -> bool:
        scope = lease.scope
        identifier = scope.attempt_id
        if not isinstance(scope, TargetAttemptScope) or self.recovery_qualification is None:
            return self._write(units, before_commit=before_commit) == ((identifier,),)
        from hfcache.job_target_recovery import WorkerUnitPin  # noqa: PLC0415 - native targets

        if self.native_targets is None or peer is None:
            raise JobProtocolError
        pin = WorkerUnitPin(
            self.native_targets,
            self.recovery_qualification,
            peer,
            attempt=identifier,
            execution=scope.execution_id,
            controller_start=self._physical.start_ticks,
        )
        try:
            grant = None if request is None else self._reserve_scoped(lease, request)
        except BaseException:
            pin.close()
            raise
        with self._mutex:
            self._origin_pins[identifier] = pin

        def current() -> bool:
            return (before_commit is None or before_commit()) and (grant is None or grant.current())

        def rolled_back() -> None:
            self._abandon_unissued(identifier)
            with self._mutex:
                self._origin_pins.pop(identifier).close()

        if grant is not None:
            try:
                grant.attach_producer(peer, pin)
            except BaseException:
                rolled_back()
                raise
        # Keep both originals on an ambiguous commit or a lost response.
        try:
            sealed = self._write(units, before_commit=current, reservation=grant) == (
                (identifier,),
            )
        except ReadIndexConstraintError:
            rolled_back()
            raise
        if not sealed:
            rolled_back()
            return False
        if grant is not None:
            grant.issue()
        return True

    def _reserve_scoped(
        self, lease: JobLease, request: WorkerScopedClaim
    ) -> ArchiveScopeReservation:
        owner = self._scope_owner
        scope, storage = lease.scope, lease.storage
        if (
            owner is None
            or request.owner != owner.identity
            or not isinstance(scope, TargetAttemptScope)
            or storage is None
        ):
            raise JobProtocolError
        # Validate the actual negotiated reply, including its serialized size, before SQL.
        canonical_bytes(ScopedClaimed.for_lease(lease, request))
        repo, ordinal = prepare_repository(lease)

        def target_current() -> None:
            native = self.native_targets
            if (
                native is None
                or not self.target_registration_current()
                or native.private_view(request.worker.pid) != request.target_profile.mount_namespace
                or read_target_execution_facts(self.index, scope.job_id) != storage
            ):
                raise JobProtocolError

        def claim_current() -> None:
            if scope.binding() != self.binding or self._scope_mode() != (
                "scoped",
                scope.execution_id,
                self.controller_incarnation_id,
            ):
                raise JobProtocolError
            if scope.attempt_id in self._reservations:
                expected = (
                    scope.job_id,
                    scope.execution_id,
                    scope.epoch,
                    self.controller_incarnation_id,
                    scope.worker_incarnation_id,
                    scope.target.target_id,
                    scope.target.archive_id,
                    scope.target.spec_version,
                    scope.target.snapshot_digest,
                    repo.type,
                    repo.id.lower(),
                    ordinal,
                )
                if self._query(
                    "SELECT job_id,execution_id,epoch,controller_incarnation_id,"
                    "worker_incarnation_id,target_id,archive_id,spec_version,snapshot_digest,"
                    "repository_type,repository_id,item_ordinal "
                    "FROM active_scoped_job_grants WHERE attempt_id=?",
                    (scope.attempt_id,),
                ) != (expected,):
                    raise JobProtocolError

        grant = owner.reserve(scope, repo, check_target=target_current, check_claim=claim_current)
        self._reservations[scope.attempt_id] = grant
        return grant

    def _abandon_unissued(self, attempt_id: str) -> None:
        grant = self._reservations.get(attempt_id)
        if grant is None:
            return

        def rolled_back() -> None:
            if self._attempt(attempt_id) is not None or self._query(
                "SELECT 1 FROM job_scoped_grants WHERE attempt_id=?", (attempt_id,)
            ):
                raise JobProtocolError

        grant.abandon_unissued(rolled_back)
        del self._reservations[attempt_id]

    def _check_scoped_attempt(
        self, scope: AttemptScope, peer: PeerProcess
    ) -> ArchiveScopeReservation:
        with self._mutex:
            grant = self._reservations.get(scope.attempt_id)
            pin = self._origin_pins.get(scope.attempt_id)
            if grant is None or pin is None or pin.origin.worker != peer.identity:
                raise JobProtocolError
            if grant.scope != scope.model_copy(update={"item_ordinal": None}):
                raise JobProtocolError
        grant.require_producer(peer)
        return grant

    def recovery_origin(self, attempt_id: str) -> ObservedRecoveryOrigin:
        """Return only the selected owner's original kernel capture for this active attempt."""
        if not self.target_registration_current():
            raise JobProtocolError
        with self._mutex:
            active = self._attempt(attempt_id)
            pinned = self._origin_pins.get(attempt_id)
            if active is None or active["state"] not in _ACTIVE_STATES or pinned is None:
                raise JobProtocolError
            pinned.require_retired()
            return pinned.origin

    def release_origin(
        self, attempt_id: str, *, joined_observer: RemoteInspection | None = None
    ) -> None:
        with self._mutex:
            if grant := self._reservations.get(attempt_id):

                def reconciled() -> None:
                    if self._query(
                        "SELECT 1 FROM job_recovery_records r "
                        "JOIN job_attempts a USING(attempt_id) "
                        "JOIN job_stop_evidence s USING(attempt_id) WHERE a.attempt_id=? AND "
                        "a.state='stopped' AND r.stop_proof_digest=s.proof_digest AND "
                        "r.controller_incarnation_id=? AND r.disposition IN "
                        "('adopted','cancelled','retry_ready')",
                        (attempt_id, self.controller_incarnation_id),
                    ) != ((1,),):
                        raise JobProtocolError

                    if self._has_capacity_schema:
                        from hfcache.job_capacity import read_allocation  # noqa: PLC0415

                        if joined_observer is not None and joined_observer.recovery is not None:
                            original = joined_observer.recovery
                            if (
                                original.observer is not joined_observer
                                or original.reservation is not grant
                                or original.controller is not self
                            ):
                                raise JobProtocolError
                            original.retire()
                        elif read_allocation(self.index, attempt_id) is not None:
                            raise JobProtocolError

                grant.retire(reconciled, observer=joined_observer)
                del self._reservations[attempt_id]
                if self._effects is not None:
                    self._effects.forget_reconciled(attempt_id)
            if pin := self._origin_pins.pop(attempt_id, None):
                pin.close()
            if peer := self._peers.pop(attempt_id, None):
                peer.close()

    def _ack(self, report: WorkerReport, digest: str, body: str) -> ReportAck | None:
        rows = self._query(
            "SELECT payload_digest,payload_json,ack_json,item_ordinal,kind "
            "FROM job_worker_messages "
            "WHERE attempt_id=? AND sequence=?",
            (report.scope.attempt_id, report.sequence),
        )
        if not rows:
            return None
        if (
            len(rows) != 1
            or rows[0][:2] != (digest, body)
            or rows[0][3:] != (report.scope.item_ordinal, report.payload.kind)
        ):
            raise JobProtocolError
        ack = ReportAck.model_validate_json(rows[0][2])
        if (
            ack.scope != report.scope
            or ack.sequence != report.sequence
            or ack.payload_digest != digest
        ):
            raise JobProtocolError
        if isinstance(report.payload, OutcomePayload):
            self.release_origin(report.scope.attempt_id)
        return ack

    def _report_reservation(
        self, attempt: dict, report: WorkerReport, peer: PeerProcess
    ) -> ArchiveScopeReservation | None:
        if not attempt["scoped"]:
            return None
        if not isinstance(report.payload, StartedPayload | HeartbeatPayload | DrainPayload):
            if self._effects is None:
                raise JobProtocolError
            self._effects.require_report(report, peer)
        if attempt["state"] not in {"claimed", "running"} and not isinstance(
            report.payload, DrainPayload
        ):
            raise JobProtocolError
        return self._check_scoped_attempt(report.scope, peer)

    def report(self, report: WorkerReport, peer: PeerProcess, *, role: WorkerRole) -> ReportAck:
        report = decode_message(WorkerReport, report)
        self._peer(peer.identity, peer, role)
        scope = report.scope
        if (
            scope.binding() != self.binding
            or scope.worker_incarnation_id != peer.identity.instance_id
        ):
            raise JobProtocolError
        attempt = self._attempt(scope.attempt_id)
        if attempt is None or self._scope(attempt).model_dump(
            exclude={"item_ordinal"}
        ) != scope.model_dump(exclude={"item_ordinal"}):
            raise JobProtocolError
        if (
            (attempt["command"] == "verify") != (role == "verifier")
            or not valid_capability(attempt["token_digest"], report.capability)
            or not hmac.compare_digest(attempt_capability(self._secret, scope), report.capability)
        ):
            raise JobProtocolError
        reservation = self._report_reservation(attempt, report, peer)
        detail = self.jobs.get(attempt["job_id"])
        self._validate_payload(report, peer, detail)
        body, digest = _json(report.persisted_payload()), payload_digest(report.payload)
        if len(body.encode()) > MAX_MESSAGE_BYTES:
            raise _capacity()
        if (ack := self._ack(report, digest, body)) is not None:
            if (
                reservation is not None
                and ack.control == "continue"
                and self._report_control(scope.attempt_id, self._control()[2]) != "continue"
            ):
                raise JobProtocolError
            return ack
        if (isinstance(report.payload, StartedPayload) and attempt["state"] != "claimed") or (
            isinstance(
                report.payload,
                ResolvedPayload
                | CheckpointPayload
                | TransactionPayload
                | OutcomePayload
                | ProgressPayload,
            )
            and attempt["state"] == "claimed"
        ):
            raise JobProtocolError
        if (
            attempt["state"] not in {"claimed", "running", "stopping", "uncertain"}
            or report.sequence != attempt["last_sequence"] + 1
        ):
            raise JobProtocolError
        self._retain(attempt["attempt_id"], peer)
        now = self._now()
        marker = new_run_id()
        _, _, mode = self._control()
        ack = ReportAck(
            schema_version=report.schema_version,
            scope=scope,
            sequence=report.sequence,
            payload_digest=digest,
            control="drain"
            if isinstance(report.payload, DrainPayload)
            else self._report_control(scope.attempt_id, mode),
        )
        encoded_ack = _json(ack)
        guard, parameters = (
            "EXISTS(SELECT 1 FROM job_worker_messages WHERE message_id=?)",
            (marker,),
        )
        extra, transitions = self._transitions(
            report, attempt, detail, marker, now, guard, parameters
        )
        size = len(body.encode()) + len(encoded_ack.encode()) + extra + 4096
        phase_guard = ""
        phase_parameters = ()
        if reservation is not None:
            # Stop, handover or replacement can race the physical preflight. Check
            # the original phase and selected incarnation again in the write itself.
            phase_guard = (
                "AND EXISTS(SELECT 1 FROM active_scoped_job_grants g "
                "JOIN job_attempts a USING(attempt_id) JOIN execution_control c "
                "ON c.execution_id=g.execution_id WHERE g.attempt_id=? "
                "AND a.state=? AND c.mode=?) "
            )
            phase_parameters = (scope.attempt_id, attempt["state"], mode)
            if mode == "draining" and ack.control == "continue":
                # Beginning a protected handover can leave the dispatch mode 'draining'.
                # Recheck its independent hold and cancellation in the same transaction.
                phase_guard += (
                    "AND EXISTS(SELECT 1 FROM archive_handover_hold WHERE singleton=1 "
                    "AND held=0 AND delivery_digest IS NULL) AND EXISTS(SELECT 1 FROM jobs "
                    "WHERE job_id=? AND cancellation_requested=0) "
                )
                phase_parameters += (scope.job_id,)
        units = (
            Statement(
                "INSERT INTO job_worker_messages(message_id,attempt_id,sequence,job_id,"
                "execution_id,epoch,worker_incarnation_id,target_id,archive_id,item_ordinal,"
                "kind,payload_digest,payload_json,ack_json,received_at) "
                "SELECT ?,?,?,?,?,?,?,?,?,?,?,?,?,?,? WHERE EXISTS(SELECT 1 "
                "FROM execution_control WHERE execution_id=?) "
                + phase_guard
                + "AND (SELECT COUNT(*) FROM job_worker_messages WHERE attempt_id=?)<? AND "
                + self._usage_sql
                + "+?<=?",
                (
                    marker,
                    scope.attempt_id,
                    report.sequence,
                    scope.job_id,
                    scope.execution_id,
                    scope.epoch,
                    scope.worker_incarnation_id,
                    attempt["target_id"],
                    attempt["archive_id"],
                    scope.item_ordinal,
                    report.payload.kind,
                    digest,
                    body,
                    encoded_ack,
                    format_timestamp(now),
                    scope.execution_id,
                    *phase_parameters,
                    scope.attempt_id,
                    self.limits.max_messages,
                    size,
                    min(self.limits.max_bytes, self.jobs.limits.max_bytes),
                ),
            ),
            Statement(
                (
                    "UPDATE job_attempts SET "
                    "heartbeat_sequence=?,heartbeat_at=?,lease_deadline=? WHERE "
                    "attempt_id=? AND "
                )
                + guard,
                (
                    report.sequence,
                    format_timestamp(now),
                    format_timestamp(now + timedelta(seconds=self.limits.lease_seconds)),
                    scope.attempt_id,
                    *parameters,
                ),
            ),
            *transitions,
        )
        self._write(
            units,
            before_commit=reservation.current if reservation is not None else None,
            reservation=reservation,
        )
        if scope.binding() != self.binding:
            raise JobProtocolError
        accepted = self._ack(report, digest, body)
        if accepted is None:
            raise _capacity()
        return accepted

    def _validate_payload(  # noqa: PLR0912 - finite role/phase payload grammar
        self, report: WorkerReport, peer: PeerProcess, detail: StoredJobDetail
    ) -> None:
        ordinal, payload = report.scope.item_ordinal, report.payload
        if isinstance(payload, ProgressPayload):
            if ordinal is not None or detail.intent.command == "plan":
                raise JobProtocolError
            return  # Native guards bind every row to the exact executing scope.
        if isinstance(payload, StartedPayload):
            if isinstance(report.scope, TargetAttemptScope) and not self._target_owner_current():
                raise JobProtocolError
            if ordinal is not None or (payload.companion_device, payload.companion_inode) != (
                self._interlock.identity.device,
                self._interlock.identity.inode,
            ):
                raise JobProtocolError
            peer.require_companion(payload.companion_device, payload.companion_inode)
        elif isinstance(payload, ResolvedPayload | CheckpointPayload):
            if detail.intent.command == "sync":
                if ordinal is None or ordinal >= len(detail.intent.entries):
                    raise JobProtocolError
                repository = detail.intent.entries[ordinal].repository
                actual = payload if isinstance(payload, ResolvedPayload) else payload.checkpoint
                if (actual.repository_type, actual.repository_id) != repository.key:
                    raise JobProtocolError
                if detail.items[ordinal].commit_sha not in {None, actual.commit_sha}:
                    raise JobProtocolError
            elif detail.intent.command == "verify" and isinstance(payload, CheckpointPayload):
                event = payload.checkpoint
                if (
                    ordinal is not None
                    or event.phase != "verifying"
                    or (
                        detail.intent.schema_version == TARGET_JOB_VERSION
                        and event.publication_id != detail.intent.request.publication_id
                    )
                    or (
                        f"{event.repository_type}:{event.repository_id}@{event.commit_sha}"
                        != detail.intent.request.revision
                    )
                ):
                    raise JobProtocolError
            else:
                raise JobProtocolError
        elif ordinal is not None or (
            isinstance(payload, TransactionPayload) and detail.intent.command != "sync"
        ):
            raise JobProtocolError

    def _checkpoint_unit(  # noqa: PLR0913 - normalized artifact evidence is explicit
        self,
        report: WorkerReport,
        marker: str,
        phase: str,
        evidence: dict,
        *,
        commit_sha: str | None,
        publication_id: str | None = None,
        manifest_digest: str | None = None,
        transaction_id: str | None = None,
        retained: bool = False,
    ) -> Statement:
        scope = report.scope
        return Statement(
            (
                "INSERT INTO "
                "job_attempt_checkpoints(checkpoint_id,message_id,attempt_id,"
                "sequence,job_id,ordinal,phase,commit_sha,publication_id,mani"
                "fest_digest,transaction_id,retained,evidence_json) SELECT ?,"
                "?,?,?,?,?,?,?,?,?,?,?,? WHERE EXISTS(SELECT 1 FROM job_worke"
                "r_messages WHERE message_id=?)"
            ),
            (
                new_run_id(),
                marker,
                scope.attempt_id,
                report.sequence,
                scope.job_id,
                scope.item_ordinal,
                phase,
                commit_sha,
                publication_id,
                manifest_digest,
                transaction_id,
                int(retained),
                _json(evidence),
                marker,
            ),
        )

    def _transitions(  # noqa: PLR0913, PLR0917, PLR0911 - closed typed worker message union
        self,
        report: WorkerReport,
        attempt: dict,
        detail: StoredJobDetail,
        marker: str,
        now: datetime,
        guard: str,
        parameters: tuple,
    ) -> tuple[int, tuple[Statement, ...]]:
        payload, scope = report.payload, report.scope
        if isinstance(payload, StartedPayload):
            return 2048, (
                Statement(
                    (
                        "UPDATE job_attempts SET "
                        "state='running',state_version=state_version+1 WHERE "
                        "attempt_id=? AND state='claimed' AND "
                    )
                    + guard,
                    (scope.attempt_id, *parameters),
                ),
                self._event_unit(
                    detail,
                    "attempt",
                    self._attempt_data(attempt, "started"),
                    now,
                    guard,
                    parameters,
                ),
            )
        if isinstance(payload, TransactionPayload):
            return 1024, (
                Statement(
                    "INSERT INTO job_attempt_transactions SELECT ?,? WHERE "
                    + guard
                    + " AND NOT EXISTS(SELECT 1 FROM job_attempt_transactions "
                    "WHERE attempt_id=? AND transaction_id=?)",
                    (
                        scope.attempt_id,
                        payload.transaction_id,
                        *parameters,
                        scope.attempt_id,
                        payload.transaction_id,
                    ),
                ),
            )
        if isinstance(payload, ResolvedPayload):
            phase = "resolving"
            units = (
                Statement(
                    "UPDATE job_items SET commit_sha=?,state='resolving' "
                    "WHERE job_id=? AND ordinal=? AND " + guard,
                    (payload.commit_sha, scope.job_id, scope.item_ordinal, *parameters),
                ),
                self._checkpoint_unit(
                    report,
                    marker,
                    phase,
                    payload.model_dump(mode="json"),
                    commit_sha=payload.commit_sha,
                ),
            )
            event = {
                "attempt_id": scope.attempt_id,
                "epoch": scope.epoch,
                "item_ordinal": scope.item_ordinal,
                "phase": phase,
                "commit_sha": payload.commit_sha,
                "publication_id": None,
            }
            return 4096, (*units, self._event_unit(detail, "phase", event, now, guard, parameters))
        if isinstance(payload, CheckpointPayload):
            checkpoint = payload.checkpoint
            phase = (
                "reconciling"
                if checkpoint.phase in {"committed", "retained_reference"}
                else checkpoint.phase
            )
            unit = self._checkpoint_unit(
                report,
                marker,
                phase,
                checkpoint.model_dump(mode="json"),
                commit_sha=checkpoint.commit_sha,
                publication_id=checkpoint.publication_id,
                manifest_digest=checkpoint.manifest_sha256,
                transaction_id=checkpoint.transaction_id,
                retained=checkpoint.phase == "retained_reference",
            )
            event = {
                "attempt_id": scope.attempt_id,
                "epoch": scope.epoch,
                "item_ordinal": scope.item_ordinal,
                "phase": phase,
                "commit_sha": checkpoint.commit_sha,
                "publication_id": checkpoint.publication_id,
            }
            units = [unit]
            if detail.intent.command == "sync":
                if isinstance(scope, TargetAttemptScope) and checkpoint.phase in {
                    "publishing",
                    "retained_reference",
                    "committed",
                }:
                    units.insert(0, _current_selection_order(scope))
                units.append(
                    Statement(
                        "UPDATE job_items SET state=? WHERE job_id=? AND ordinal=? AND " + guard,
                        (phase, scope.job_id, scope.item_ordinal, *parameters),
                    )
                )
            units.append(self._event_unit(detail, "phase", event, now, guard, parameters))
            return len(_json(checkpoint).encode()) + 4096, tuple(units)
        if isinstance(payload, DrainPayload):
            return 2048, self._attention(attempt, detail, "control_lost", now, guard, parameters)
        if isinstance(payload, ProgressPayload):
            data = {
                "attempt_id": scope.attempt_id,
                "epoch": scope.epoch,
                "measurements": [value.model_dump(mode="json") for value in payload.measurements],
            }
            return 4096 + len(payload.measurements) * 1024, (
                self._event_unit(detail, "progress", data, now, guard, parameters),
            )
        if isinstance(payload, OutcomePayload):
            return self._outcome(report, attempt, detail, marker, now, guard, parameters)
        return 0, ()

    def _attention(  # noqa: PLR0913, PLR0917 - exact observed attempt and atomic marker
        self,
        attempt: dict,
        detail: StoredJobDetail,
        reason: str,
        now: datetime,
        guard: str,
        parameters: tuple,
        *,
        budget: bool = False,
    ) -> tuple[Statement, ...]:
        event = self._event_unit(
            detail,
            "attention",
            {"attempt_id": attempt["attempt_id"], "epoch": attempt["epoch"], "reason": reason},
            now,
            guard,
            parameters,
        )
        if budget:
            body = event.parameters[4]
            if not isinstance(body, str):
                raise JobProtocolError
            event = Statement(
                event.sql + " AND " + self._usage_sql + "+?<=?",
                (
                    *event.parameters,
                    len(body.encode()) + _WORKER_ROW_BYTES,
                    min(self.limits.max_bytes, self.jobs.limits.max_bytes),
                ),
            )
            # Only the inserted immutable event gates the remaining changes.
            # Re-evaluating a byte budget after insertion could split the unit.
            guard = "EXISTS(SELECT 1 FROM job_events WHERE job_id=? AND sequence=? AND event=?)"
            parameters = (detail.job.job_id, detail.job.event_sequence + 1, body)
        return (
            event,
            Statement(
                "UPDATE jobs SET state='needs_attention',state_version=state_version+1 "
                "WHERE job_id=? "
                "AND state IN ('running','cancel_requested') AND " + guard,
                (detail.job.job_id, *parameters),
            ),
            Statement(
                "UPDATE job_attempts SET state='uncertain',state_version=state_version+1 "
                "WHERE attempt_id=? AND state<>'uncertain' AND " + guard,
                (attempt["attempt_id"], *parameters),
            ),
        )

    def _outcome(  # noqa: PLR0913, PLR0917 - original result with exact atomic attempt scope
        self,
        report: WorkerReport,
        attempt: dict,
        detail: StoredJobDetail,
        marker: str,
        now: datetime,
        guard: str,
        parameters: tuple,
    ) -> tuple[int, tuple[Statement, ...]]:
        # The pure outcome classifier is supplied with the original result and
        # captured evidence; it never opens SQL or repairs artifact observations.
        from hfcache.job_outcome import (  # noqa: PLC0415 - separately reviewed pure domain boundary
            OutcomeCheckpoint,
            OutcomeError,
            classify_outcome,
        )

        payload = report.payload
        if not isinstance(payload, OutcomePayload):
            raise JobProtocolError
        rows = self._query(
            "SELECT "
            + ",".join(_CHECKPOINT_FIELDS)
            + ",evidence_json"
            + (" FROM job_attempt_checkpoints WHERE attempt_id=? ORDER BY sequence,checkpoint_id"),
            (attempt["attempt_id"],),
        )
        checkpoints = tuple(
            OutcomeCheckpoint(
                ordinal=row[0],
                phase=row[1],
                commit_sha=row[2],
                publication_id=row[3],
                manifest_digest=row[4],
                transaction_id=row[5],
                retained=bool(row[6]),
                evidence=json.loads(row[7]),
            )
            for row in rows
        )
        transactions = tuple(
            row[0]
            for row in self._query(
                "SELECT transaction_id FROM job_attempt_transactions "
                "WHERE attempt_id=? ORDER BY transaction_id",
                (attempt["attempt_id"],),
            )
        )
        try:
            decision = classify_outcome(
                detail,
                payload.envelope,
                domain_run_id=attempt["domain_run_id"],
                config_fingerprint=attempt["config_fingerprint"],
                checkpoints=checkpoints,
                transaction_ids=transactions,
                selected_ordinals=self._work(attempt, detail).selected_ordinals,
            )
        except OutcomeError:
            raise JobProtocolError from None
        result = decision.result_json
        failed = tuple(item for item in decision.items if item.state == "failed")
        automatic_retry = (
            decision.summary is not None
            and decision.summary.state == "failed"
            and attempt["command"] == "sync"
            and attempt["attempt_number"] < MAX_ATTEMPTS
            and bool(failed)
            and all(item.commit_sha is not None for item in failed)
            and not any(
                p.ordinal in {i.ordinal for i in failed}
                and p.phase in ("prepared", "publishing", "reconciling", "succeeded")
                for p in checkpoints
            )
            and bool(
                self._query(
                    "SELECT 1 FROM jobs WHERE job_id=? AND cancellation_requested=0",
                    (detail.job.job_id,),
                )
            )
        )
        units = [
            Statement(
                "INSERT INTO job_attempt_results(attempt_id,result,digest,byte_count,"
                "domain_run_id,exit_code) "
                "SELECT ?,?,?,?,?,? WHERE " + guard,
                (
                    attempt["attempt_id"],
                    result,
                    decision.result_digest,
                    len(result.encode()),
                    attempt["domain_run_id"],
                    payload.envelope.exit_code,
                    *parameters,
                ),
            )
        ]
        units.append(
            Statement(
                "INSERT INTO job_operation_stops SELECT ?,?,?,? WHERE " + guard,
                (
                    attempt["attempt_id"],
                    marker,
                    decision.result_digest,
                    format_timestamp(now),
                    *parameters,
                ),
            )
        )
        for item in decision.items:
            item_report = report.model_copy(
                update={"scope": report.scope.model_copy(update={"item_ordinal": item.ordinal})}
            )
            units.append(
                self._checkpoint_unit(
                    item_report,
                    marker,
                    item.state,
                    item.evidence,
                    commit_sha=item.commit_sha,
                    publication_id=item.publication_id,
                    manifest_digest=item.manifest_digest,
                    transaction_id=item.transaction_id,
                    retained=item.retained,
                )
            )
            if not (automatic_retry and item.state == "failed"):
                units.append(
                    Statement(
                        (
                            "INSERT INTO job_item_evidence SELECT "
                            "?,?,?,NULL,?,'original_attempt',?,?,?,? WHERE "
                        )
                        + guard,
                        (
                            detail.job.job_id,
                            item.ordinal,
                            attempt["attempt_id"],
                            item.state,
                            item.commit_sha,
                            item.publication_id,
                            hashlib.sha256(_json(item.evidence).encode()).hexdigest(),
                            _json(item.evidence),
                            *parameters,
                        ),
                    )
                )
            units.append(
                Statement(
                    "UPDATE job_items SET state=? WHERE job_id=? AND ordinal=? AND " + guard,
                    (
                        "needs_attention"
                        if automatic_retry and item.state == "failed"
                        else item.state,
                        detail.job.job_id,
                        item.ordinal,
                        *parameters,
                    ),
                )
            )
        item_bytes = sum(
            2 * (len(_json(item.evidence).encode()) + _WORKER_ROW_BYTES) for item in decision.items
        )
        if automatic_retry:
            units.extend(
                (
                    Statement(
                        "INSERT INTO job_joined_retries SELECT ?,?,?,? WHERE " + guard,
                        (
                            attempt["attempt_id"],
                            _json([i.ordinal for i in failed]),
                            decision.result_digest,
                            format_timestamp(now),
                            *parameters,
                        ),
                    ),
                    Statement(
                        "UPDATE jobs SET state='needs_attention',state_version=s"
                        "tate_version+1 WHERE job_id=? AND state IN ('running','"
                        "cancel_requested') AND " + guard,
                        (detail.job.job_id, *parameters),
                    ),
                    Statement(
                        "UPDATE job_attempts SET state='stopped',state_version=s"
                        "tate_version+1 WHERE attempt_id=? AND " + guard,
                        (attempt["attempt_id"], *parameters),
                    ),
                    self._event_unit(
                        detail,
                        "recovery",
                        {
                            "attempt_id": attempt["attempt_id"],
                            "epoch": attempt["epoch"],
                            "action": "retry_ready",
                            "evidence_digest": decision.result_digest,
                        },
                        now,
                        guard,
                        parameters,
                    ),
                )
            )
            return len(result.encode()) + item_bytes + 16384, tuple(units)
        if decision.attention_reason is not None:
            units.extend(
                self._attention(attempt, detail, decision.attention_reason, now, guard, parameters)
            )
            return len(result.encode()) + item_bytes + _WORKER_ROW_BYTES + 8192, tuple(units)
        summary = decision.summary
        if summary is None:
            raise JobProtocolError
        work = self._work(attempt, detail)
        if work.selected_ordinals is not None and work.selected_ordinals != tuple(
            range(len(detail.items))
        ):
            from hfcache.job_observation import JobObservations  # noqa: PLC0415 - DAO cycle

            aggregate = JobObservations(self.jobs).outcome(detail.job.job_id)
            by_item = {item.ordinal: item for item in decision.items}
            final = JobAggregateOutcome.model_validate_json(
                _json(
                    {
                        **aggregate.model_dump(mode="json"),
                        "state": summary.state,
                        "completed_at": format_timestamp(summary.completed_at),
                        "original_availability": "partial_only",
                        "items": [
                            JobAggregateItem(
                                ordinal=item.ordinal,
                                state=ItemState(by_item[item.ordinal].state),
                                commit_sha=item.commit_sha,
                                publication_id=by_item[item.ordinal].publication_id,
                                attempt_id=attempt["attempt_id"],
                                source="original_attempt",
                                evidence_digest=hashlib.sha256(
                                    _json(by_item[item.ordinal].evidence).encode()
                                ).hexdigest(),
                            ).model_dump(mode="json")
                            if item.ordinal in by_item
                            else item.model_dump(mode="json")
                            for item in aggregate.items
                        ],
                        "attempts": [
                            {
                                **a.model_dump(mode="json"),
                                "state": summary.state,
                                "original_result_digest": decision.result_digest,
                                "report": decision.report,
                            }
                            if a.attempt_id == attempt["attempt_id"]
                            else a.model_dump(mode="json")
                            for a in aggregate.attempts
                        ],
                    }
                )
            )
            body = _json(final)
            digest = hashlib.sha256(body.encode()).hexdigest()
            summary = JobTerminalSummary(
                state=summary.state,
                completed_at=summary.completed_at,
                domain_run_id=None,
                exit_code=None,
                result_digest=None,
                reconciliation_digest=digest,
            )
            units.append(
                Statement(
                    "INSERT INTO job_aggregate_results SELECT ?,?,?,? WHERE " + guard,
                    (detail.job.job_id, body, digest, len(body.encode()), *parameters),
                )
            )
            result_unit = ()
        else:
            result_unit = (
                Statement(
                    "INSERT INTO job_results SELECT ?,?,?,? WHERE " + guard,
                    (
                        detail.job.job_id,
                        result,
                        decision.result_digest,
                        len(result.encode()),
                        *parameters,
                    ),
                ),
            )
        units.extend(
            (
                *result_unit,
                Statement(
                    "UPDATE jobs SET state=?,state_version=state_version+1,"
                    "terminal_at=?,terminal_summary=? "
                    "WHERE job_id=? AND " + guard,
                    (
                        summary.state,
                        format_timestamp(summary.completed_at),
                        _json(summary),
                        detail.job.job_id,
                        *parameters,
                    ),
                ),
                Statement(
                    "UPDATE job_attempts SET state=?,state_version=state_version+1 "
                    "WHERE attempt_id=? AND " + guard,
                    (summary.state, attempt["attempt_id"], *parameters),
                ),
                self._event_unit(
                    detail,
                    "outcome",
                    {
                        "attempt_id": attempt["attempt_id"],
                        "epoch": attempt["epoch"],
                        "summary": summary.model_dump(mode="json"),
                    },
                    now,
                    guard,
                    parameters,
                ),
            )
        )
        return (
            len(result.encode()) * 2
            + item_bytes
            + _WORKER_ROW_BYTES
            + len(_json(summary).encode()) * 2
            + 8192
        ), tuple(units)

    def mark_suspect(self) -> int:
        return sum(self._mark_suspect(attempt) for attempt in self._attempts())

    def _mark_suspect(self, attempt: dict) -> int:
        if attempt["state"] == "uncertain" or attempt["lease_deadline"] >= format_timestamp(
            self._now()
        ):
            return 0
        detail = self.jobs.get(attempt["job_id"])
        guard = (
            "EXISTS(SELECT 1 FROM job_attempts WHERE attempt_id=? AND last_sequence=? "
            "AND lease_deadline=? AND state IN ('claimed','running','stopping'))"
        )
        parameters = (attempt["attempt_id"], attempt["last_sequence"], attempt["lease_deadline"])
        self._write(
            self._attention(
                attempt, detail, "lease_suspect", self._now(), guard, parameters, budget=True
            )
        )
        observed = self._attempt(attempt["attempt_id"])
        if (
            observed is not None
            and observed["state"] in {"claimed", "running", "stopping"}
            and (observed["last_sequence"], observed["lease_deadline"])
            == (attempt["last_sequence"], attempt["lease_deadline"])
        ):
            raise _capacity()
        return int(observed is not None and observed["state"] == "uncertain")

    def observe_stopped(self) -> bool:
        """Record each independent stop even if another producer is still running."""
        stopped = True
        for attempt in self._attempts():
            if not self._observe_stopped(attempt):
                stopped = False
        return stopped

    def _observe_stopped(self, attempt: dict) -> bool:
        if attempt["scoped"]:
            # A child can leave its parent's session while retaining the same
            # registered unit. A stop for that original process alone is insufficient.
            with self._mutex:
                pin = self._origin_pins.get(attempt["attempt_id"])
                if pin is None:
                    return False
                try:
                    pin.require_retired()
                except OSError, JobProtocolError:
                    return False
        if self._query(
            "SELECT 1 FROM job_stop_evidence WHERE attempt_id=?", (attempt["attempt_id"],)
        ):
            return True
        with self._mutex:
            peer = self._peers.get(attempt["attempt_id"])
        proof = (
            stopped_identity(self._worker_identity(attempt)) if peer is None else peer.stop_proof()
        )
        if proof is None:
            return False
        return self._record_stopped(attempt, proof)

    def _record_stopped(self, attempt: dict, proof: StoppedOwnerProof) -> bool:
        if self._worker_identity(attempt) != proof.worker:
            raise JobProtocolError
        if self._query(
            "SELECT 1 FROM job_stop_evidence WHERE attempt_id=?", (attempt["attempt_id"],)
        ):
            return True
        detail = self.jobs.get(attempt["job_id"])
        body = _json(proof)
        guard = "EXISTS(SELECT 1 FROM job_stop_evidence WHERE attempt_id=?)"
        parameters = (attempt["attempt_id"],)
        stopped_event = self._event_unit(
            detail,
            "attempt",
            self._attempt_data(attempt, "stopped"),
            self._now(),
            guard,
            parameters,
        )
        event_body = stopped_event.parameters[4]
        if not isinstance(event_body, str):
            raise JobProtocolError
        cost = len(body.encode()) + _WORKER_ROW_BYTES + len(event_body.encode())
        units = (
            Statement(
                "INSERT INTO job_stop_evidence SELECT ?,?,?,?,?,?,1 "
                "WHERE NOT EXISTS(SELECT 1 FROM job_stop_evidence WHERE attempt_id=?) "
                "AND " + self._usage_sql + "+?<=?",
                (
                    attempt["attempt_id"],
                    attempt["worker_incarnation_id"],
                    self.controller_incarnation_id,
                    format_timestamp(proof.observed_at),
                    hashlib.sha256(body.encode()).hexdigest(),
                    body,
                    attempt["attempt_id"],
                    cost,
                    min(self.limits.max_bytes, self.jobs.limits.max_bytes),
                ),
            ),
            Statement(
                "UPDATE jobs SET state='needs_attention',state_version=state_version+1 "
                "WHERE job_id=? AND state IN ('running','cancel_requested') AND " + guard,
                (detail.job.job_id, *parameters),
            ),
            stopped_event,
            # Kernel exit cannot reconcile publication effects (INV-025).
            # Keep the global slot until the separate reconciliation barrier.
            Statement(
                "UPDATE job_attempts SET state='uncertain',state_version=state_version+1 "
                "WHERE attempt_id=? AND state<>'uncertain' AND " + guard,
                (*parameters, *parameters),
            ),
            Statement("SELECT 1 FROM job_stop_evidence WHERE attempt_id=?", parameters),
        )
        if self._write(units) != ((1,),):
            raise _capacity()
        return True

    def reconcile_cancellations(self) -> int:
        """Finish a latched cancellation whose prior safe operation already stopped.

        Neither an attention label nor process absence opens this path. The
        native view requires exact joined-retry or reconciled-retry evidence and
        no active archive owner. No filesystem work or original result is made.
        """
        from hfcache.job_observation import JobObservations  # noqa: PLC0415 - detached DAO
        from hfcache.job_process import StoppedOwnerProof  # noqa: PLC0415 - stored proof validation

        if self._attempts():
            return 0
        candidates = self._query(
            "SELECT source.job_id,source.attempt_id,source.proof_kind,source.source_digest,"
            "action.action_id FROM job_cancel_sources source JOIN job_action_bindings action "
            "ON action.job_id=source.job_id AND action.action='cancel' "
            "ORDER BY action.created_at,action.action_id LIMIT 1"
        )
        if not candidates:
            return 0
        job_id, attempt_id, kind, source_digest, action_id = candidates[0]
        detail = self.jobs.get(job_id)
        attempt = self._attempt(attempt_id)
        if attempt is None:
            raise JobProtocolError
        aggregate = JobObservations(self.jobs).outcome(job_id)
        if kind == "joined_retry":
            if not any(
                a.attempt_id == attempt_id and a.original_result_digest == source_digest
                for a in aggregate.attempts
            ):
                raise JobProtocolError
        else:
            proofs = self._query(
                "SELECT r.proof_json,r.fencing_json,r.fencing_digest,s.proof_json,s.proof_digest "
                "FROM job_recovery_records r JOIN job_stop_evidence s USING(attempt_id) "
                "WHERE r.attempt_id=? AND r.proof_digest=? AND r.stop_proof_digest=s.proof_digest",
                (attempt_id, source_digest),
            )
            if len(proofs) != 1:
                raise JobProtocolError
            proof, fencing, fencing_digest, stopped, stop_digest = proofs[0]
            worker = self._worker_identity(attempt)
            if (
                hashlib.sha256(proof.encode()).hexdigest() != source_digest
                or hashlib.sha256(fencing.encode()).hexdigest() != fencing_digest
                or hashlib.sha256(stopped.encode()).hexdigest() != stop_digest
                or DescendantFence.model_validate_json(fencing).worker != worker
                or StoppedOwnerProof.model_validate_json(stopped).worker != worker
            ):
                raise JobProtocolError
        now = self._now()
        timestamp = format_timestamp(now)
        future = []
        evidence_units = []
        guard = (
            "EXISTS(SELECT 1 FROM job_cancel_completions WHERE job_id=? AND attempt_id=? "
            "AND action_id=? AND proof_kind=? AND source_digest=? AND completed_at=?)"
        )
        captured = (job_id, attempt_id, action_id, kind, source_digest, timestamp)
        for item in aggregate.items:
            if item.state in (ItemState.SUCCEEDED, ItemState.FAILED, ItemState.CANCELLED):
                future.append(item)
                continue
            evidence = {
                "schema_version": 1,
                "source": "inactive_cancellation",
                "ordinal": item.ordinal,
                "action_id": action_id,
                "proof_kind": kind,
                "source_digest": source_digest,
            }
            body = _json(evidence)
            digest = hashlib.sha256(body.encode()).hexdigest()
            future.append(
                JobAggregateItem(
                    ordinal=item.ordinal,
                    state=ItemState.CANCELLED,
                    commit_sha=item.commit_sha,
                    publication_id=None,
                    attempt_id=attempt_id,
                    source="no_publication",
                    evidence_digest=digest,
                )
            )
            evidence_units.extend(
                (
                    Statement(
                        "INSERT INTO job_item_evidence SELECT ?,?,?,NULL,'cancelled',"
                        "'no_publication',?,NULL,?,? WHERE " + guard,
                        (
                            job_id,
                            item.ordinal,
                            attempt_id,
                            item.commit_sha,
                            digest,
                            body,
                            *captured,
                        ),
                    ),
                    Statement(
                        "UPDATE job_items SET state='cancelled' WHERE job_id=? AND ordinal=? AND "
                        + guard,
                        (job_id, item.ordinal, *captured),
                    ),
                )
            )
        final = JobAggregateOutcome.model_validate_json(
            _json(
                {
                    **aggregate.model_dump(mode="json"),
                    "state": "cancelled",
                    "completed_at": timestamp,
                    "items": [item.model_dump(mode="json") for item in future],
                }
            )
        )
        body = _json(final)
        digest = hashlib.sha256(body.encode()).hexdigest()
        summary = JobTerminalSummary(
            state="cancelled",
            completed_at=now,
            domain_run_id=None,
            exit_code=None,
            result_digest=None,
            reconciliation_digest=digest,
        )
        event = self._event_unit(
            detail,
            "recovery",
            {
                "attempt_id": attempt_id,
                "epoch": attempt["epoch"],
                "action": "cancelled",
                "evidence_digest": source_digest,
            },
            now,
            guard,
            captured,
        )
        cost = (
            len(body.encode())
            + len(_json(summary).encode())
            + 16384
            + sum(unit.size_bytes + _WORKER_ROW_BYTES for unit in evidence_units)
        )
        units = (
            Statement(
                "INSERT INTO job_cancel_completions SELECT ?,?,?,?,?,? WHERE "
                "EXISTS(SELECT 1 FROM job_cancel_sources source JOIN jobs j USING(job_id) "
                "WHERE source.job_id=? AND source.attempt_id=? AND source.proof_kind=? "
                "AND source.source_digest=? AND j.event_sequence=?) "
                "AND NOT EXISTS(SELECT 1 FROM job_cancel_completions WHERE job_id=?) "
                "AND " + self._usage_sql + "+?<=?",
                (
                    job_id,
                    attempt_id,
                    action_id,
                    kind,
                    source_digest,
                    timestamp,
                    job_id,
                    attempt_id,
                    kind,
                    source_digest,
                    detail.job.event_sequence,
                    job_id,
                    cost,
                    min(self.limits.max_bytes, self.jobs.limits.max_bytes),
                ),
            ),
            *evidence_units,
            Statement(
                "INSERT INTO job_aggregate_results SELECT ?,?,?,? WHERE " + guard,
                (job_id, body, digest, len(body.encode()), *captured),
            ),
            Statement(
                "UPDATE jobs SET state='cancelled',state_version=state_version+1,"
                "terminal_at=?,terminal_summary=? WHERE job_id=? AND " + guard,
                (timestamp, _json(summary), job_id, *captured),
            ),
            event,
            Statement(
                "SELECT 1 FROM job_cancel_completions WHERE job_id=? AND completed_at=?",
                (job_id, timestamp),
            ),
        )
        return int(self._write(units) == ((1,),))

    def _worker_identity(self, attempt: dict) -> WorkerIdentity:
        from hfcache.job_protocol import WorkerIdentity  # noqa: PLC0415 - runtime validation

        rows = self._query(
            (
                "SELECT uid,pid,boot_id,start_ticks,session_id,process_group FROM "
                "execution_incarnations WHERE incarnation_id=?"
            ),
            (attempt["worker_incarnation_id"],),
        )
        if len(rows) != 1:
            raise JobProtocolError
        return WorkerIdentity(
            instance_id=attempt["worker_incarnation_id"],
            **dict(zip(_PHYSICAL, rows[0], strict=True)),
        )

    def recover_stopped(  # noqa: PLR0911, PLR0912, PLR0915 - closed stopped-owner recovery matrix
        self,
        *,
        archive_lock: BorrowedExclusiveLock | None = None,
        remote: RemoteInspection | None = None,
        attempt_id: str | None = None,
    ) -> str:
        """Recover only with fresh protected fencing and the original global slot.

        The caller cannot release a claim to run this adapter. Kernel stop,
        protected descendant qualification and archive observations happen before
        one guarded SQL unit records their durable decision.
        """
        from hfcache.job_effect_recovery import RecoveryRecord  # noqa: PLC0415
        from hfcache.job_execution import ExecutionCheckpoint  # noqa: PLC0415
        from hfcache.job_observation import JobObservations  # noqa: PLC0415
        from hfcache.paths import ArchiveLayout  # noqa: PLC0415
        from hfcache.preflight import guarded  # noqa: PLC0415

        if remote is not None:
            original = remote.witness.grant.attempt_id
            if attempt_id is not None and original != attempt_id:
                return "hold"
            attempt_id = original
        attempts = self._attempts(attempt_id)
        if not attempts:
            if attempt_id is not None:
                return "hold"
            return "cancelled" if self.reconcile_cancellations() else "idle"
        if len(attempts) != 1 or attempts[0]["state"] not in _ACTIVE_STATES:
            return "hold"
        attempt = attempts[0]
        if attempt["scoped"] and (
            self._scope_owner is None or attempt["attempt_id"] not in self._reservations
        ):
            return "hold"
        inspection = None
        if attempt["scoped"] and self._has_capacity_schema:
            from hfcache.job_effect_recovery import physical_inspection  # noqa: PLC0415

            inspection = physical_inspection(self.index, attempt["attempt_id"])
            if inspection is not None and remote is None:
                return "hold"
        worker = self._worker_identity(attempt)
        if remote is None:
            if self._fencing is None or not self._observe_stopped(attempt):
                return "hold"
            fence = self._fencing(worker)
        else:
            if (attempt["attempt_id"], attempt["execution_id"], worker) != (
                remote.witness.grant.attempt_id,
                remote.witness.grant.execution_id,
                remote.witness.worker,
            ) or attempt["controller_incarnation_id"] != self.controller_incarnation_id:
                return "hold"
            fence = remote.witness.fence()
        if (
            not isinstance(fence, DescendantFence)
            or fence.worker != worker
            or not 0 <= (self._now() - fence.observed_at).total_seconds() <= _FENCE_SECONDS
        ):
            return "hold"
        detail = self.jobs.get(attempt["job_id"])
        target = None
        if detail.intent.schema_version == TARGET_JOB_VERSION:
            if self.native_targets is None:
                return "hold"
            try:
                target = JobTargetGuard(
                    self.native_targets, read_target_execution_facts(self.index, detail.job.job_id)
                )
                self.native_targets.validate()
            except HfcacheError, ValueError, OSError:
                return "hold"
        config = materialize_job(
            self.index, detail.job.job_id, detail.intent, self.jobs.library.bootstrap
        )
        if config.fingerprint() != attempt["config_fingerprint"]:
            raise JobProtocolError
        rows = self._query(
            (
                "SELECT ordinal,evidence_json FROM job_attempt_checkpoints WHERE "
                "attempt_id=? AND phase IN "
                "('transferring','prepared','publishing','reconciling') ORDER BY sequence"
            ),
            (attempt["attempt_id"],),
        )
        checkpoints = tuple(
            RecoveryCheckpoint(row[0], ExecutionCheckpoint.model_validate_json(row[1]))
            for row in rows
        )
        transactions = tuple(
            row[0]
            for row in self._query(
                (
                    "SELECT transaction_id FROM job_attempt_transactions WHERE "
                    "attempt_id=? ORDER BY transaction_id"
                ),
                (attempt["attempt_id"],),
            )
        )
        with ExitStack() as custody:
            requested = bool(
                self._query(
                    "SELECT 1 FROM jobs WHERE job_id=? AND cancellation_requested=1",
                    (detail.job.job_id,),
                )
            )
            if remote is not None:
                from hfcache.job_target_recovery import (  # noqa: PLC0415
                    EvidenceCheckpoint,
                    Inspection,
                )

                scope = self._scope(attempt, detail)
                if target is None or not isinstance(scope, TargetAttemptScope):
                    return "hold"
                if archive_lock is None:
                    from hfcache.job_slot_recovery import StoppedSlotGuard  # noqa: PLC0415

                    if inspection is None or type(remote.transition) is not StoppedSlotGuard:
                        return "hold"
                    remote.transition.require_attempt(self, scope)
                proof, decision = remote.inspect(
                    Inspection(
                        challenge=new_run_id(),
                        grant_digest=remote.witness.digest,
                        worker=worker,
                        scope=scope,
                        storage=target.facts,
                        domain_run_id=attempt["domain_run_id"],
                        config_fingerprint=attempt["config_fingerprint"],
                        transactions=transactions,
                        checkpoints=tuple(
                            EvidenceCheckpoint(ordinal=c.ordinal, checkpoint=c.checkpoint)
                            for c in checkpoints
                        ),
                        cancellation_requested=requested,
                        effect=inspection,
                    )
                )
                if inspection is not None:
                    from hfcache.job_effect_recovery import qualify_stopped_effect  # noqa: PLC0415

                    decision = qualify_stopped_effect(self, scope, remote, decision, inspection)
                if not self._record_stopped(attempt, proof):
                    return "hold"
                # Recording the original stop advances its durable event sequence.
                detail = self.jobs.get(attempt["job_id"])
            else:
                try:
                    custody.enter_context(
                        guarded(
                            ArchiveLayout(config.storage.archive_root),
                            storage=config.storage,
                            command="job recovery",
                            lock_wait_seconds=0,
                            borrowed_lock=archive_lock,
                            target=target,
                        )
                    )
                except OSError, HfcacheError, ValueError:
                    if target is not None:
                        return "hold"
                    raise
                decision = reconcile_attempt(
                    ArchiveLayout(config.storage.archive_root),
                    archive_id=detail.intent.archive_id,
                    domain_run_id=attempt["domain_run_id"],
                    config_fingerprint=attempt["config_fingerprint"],
                    transactions=transactions,
                    checkpoints=checkpoints,
                    cancellation_requested=requested,
                )
            if decision.report is not None:
                report = decision.report
                if isinstance(report, RunReport):
                    selected = self._work(attempt, detail).selected_ordinals or ()
                    expected = {
                        detail.items[i].configuration.repository.key: detail.items[i]
                        for i in selected
                    }
                    if any(
                        (r.repository_type, r.repository_id) not in expected
                        or r.requested_revision
                        != expected[
                            (r.repository_type, r.repository_id)
                        ].configuration.repository.revision
                        or r.resolved_commit_sha
                        not in (None, expected[(r.repository_type, r.repository_id)].commit_sha)
                        for r in report.repositories
                    ):
                        return "hold"
                    reported = {(r.repository_type, r.repository_id) for r in report.repositories}
                    if any(
                        (c.checkpoint.repository_type, c.checkpoint.repository_id) not in reported
                        for c in decision.publications
                    ):
                        return "hold"
                elif isinstance(report, VerificationReport):
                    from hfcache.job_capacity import read_prepared  # noqa: PLC0415

                    scope = self._scope(attempt, detail)
                    if not isinstance(scope, TargetAttemptScope):
                        return "hold"
                    prepared = read_prepared(self.index, attempt["attempt_id"])
                    if not verification_recovery_matches(
                        report,
                        decision,
                        detail,
                        attempt,
                        scope,
                        prepared,
                        layout=ArchiveLayout(config.storage.archive_root),
                    ):
                        return "hold"
                else:
                    return "hold"
            if decision.disposition == "hold":
                return "hold"
            # Recheck the fresh constructor-owned provider while the same global
            # lock is held. A persisted old qualification never grants permission.
            current = (
                remote.witness.fence()
                if remote is not None
                else self._fencing(worker)
                if self._fencing is not None
                else None
            )
            if (
                not isinstance(current, DescendantFence)
                or current.worker != worker
                or current.profile_digest != fence.profile_digest
                or current.cohort_id != fence.cohort_id
                or not 0 <= (self._now() - current.observed_at).total_seconds() <= _FENCE_SECONDS
            ):
                return "hold"
            fence = current
            original = self._query(
                "SELECT proof_digest FROM job_stop_evidence WHERE attempt_id=?",
                (attempt["attempt_id"],),
            )
            if len(original) != 1:
                raise JobProtocolError
            now = self._now()
            recovery_id = new_run_id()
            proof = _json(decision.evidence)
            proof_digest = hashlib.sha256(proof.encode()).hexdigest()
            cancellation = detail.job.state.value == "cancel_requested" or bool(
                self._query(
                    "SELECT 1 FROM jobs WHERE job_id=? AND cancellation_requested=1",
                    (detail.job.job_id,),
                )
            )
            retry = (
                decision.disposition == "retry_ready"
                and not cancellation
                and attempt["attempt_number"] < MAX_ATTEMPTS
            )
            disposition = (
                "retry_ready"
                if retry
                else "cancelled"
                if cancellation and decision.disposition != "complete"
                else "adopted"
            )
            guard = "EXISTS(SELECT 1 FROM job_recovery_records WHERE recovery_id=?)"
            parameters = (recovery_id,)
            fence_body = _json(fence)
            cost = len(proof.encode()) + len(fence_body.encode()) + 8192 + len(detail.items) * 8192
            record = RecoveryRecord(
                recovery_id,
                detail.job.job_id,
                attempt["attempt_id"],
                self.controller_incarnation_id,
                disposition,
                original[0][0],
                hashlib.sha256(fence_body.encode()).hexdigest(),
                fence_body,
                proof_digest,
                proof,
                format_timestamp(now),
            )
            units = [
                Statement(
                    (
                        "INSERT INTO job_recovery_records SELECT "
                        "?,?,?,?,?,?,?,?,?,?,? WHERE EXISTS(SELECT 1 FROM "
                        "job_attempts WHERE attempt_id=? AND state='uncertain' AND "
                        "last_sequence=?) AND "
                    )
                    + self._usage_sql
                    + "+?<=?",
                    (
                        *record,
                        attempt["attempt_id"],
                        attempt["last_sequence"],
                        cost,
                        min(self.limits.max_bytes, self.jobs.limits.max_bytes),
                    ),
                )
            ]
            aggregate = JobObservations(self.jobs).outcome(detail.job.job_id)
            work = self._work(attempt, detail)
            selected = work.selected_ordinals or ()
            future_items = list(aggregate.items)
            for ordinal in selected:
                item = detail.items[ordinal]
                if item.state in (ItemState.SUCCEEDED, ItemState.FAILED, ItemState.CANCELLED):
                    continue
                if retry:
                    if item.state is not ItemState.QUEUED:
                        units.append(
                            Statement(
                                (
                                    "UPDATE job_items SET state='needs_attention' WHERE job_id=? "
                                    "AND ordinal=? AND "
                                )
                                + guard,
                                (detail.job.job_id, ordinal, *parameters),
                            )
                        )
                    continue
                row = (
                    None
                    if not isinstance(decision.report, RunReport)
                    else next(
                        (
                            r
                            for r in decision.report.repositories
                            if (r.repository_type, r.repository_id)
                            == item.configuration.repository.key
                        ),
                        None,
                    )
                )
                if (
                    isinstance(decision.report, RunReport)
                    and row is not None
                    and row.status != "failed"
                ):
                    if (
                        row.resolved_commit_sha != item.commit_sha
                        or row.requested_revision != item.configuration.repository.revision
                    ):
                        return "hold"
                    state, source, pub = "succeeded", "exact_publication", row.publication_id
                elif isinstance(decision.report, RunReport) and (
                    row is None or row.status == "failed"
                ):
                    if decision.report.exit_code == 0 or (
                        row is not None and row.resolved_commit_sha not in (None, item.commit_sha)
                    ):
                        return "hold"
                    state, source, pub = "failed", "no_publication", None
                else:
                    state, source, pub = (
                        ("cancelled" if cancellation else "failed"),
                        "no_publication",
                        None,
                    )
                evidence = {
                    "schema_version": 1,
                    "recovery_id": recovery_id,
                    "proof_digest": proof_digest,
                    "ordinal": ordinal,
                    "source": source,
                }
                body = _json(evidence)
                evidence_digest = hashlib.sha256(body.encode()).hexdigest()
                units.append(
                    Statement(
                        "INSERT INTO job_item_evidence SELECT ?,?,?,?,?,?,?,?,?,? WHERE " + guard,
                        (
                            detail.job.job_id,
                            ordinal,
                            attempt["attempt_id"],
                            recovery_id,
                            state,
                            source,
                            item.commit_sha,
                            pub,
                            evidence_digest,
                            body,
                            *parameters,
                        ),
                    )
                )
                units.append(
                    Statement(
                        "UPDATE job_items SET state=? WHERE job_id=? AND ordinal=? AND " + guard,
                        (state, detail.job.job_id, ordinal, *parameters),
                    )
                )
                future_items[ordinal] = JobAggregateItem(
                    ordinal=ordinal,
                    state=ItemState(state),
                    commit_sha=item.commit_sha,
                    publication_id=pub,
                    attempt_id=attempt["attempt_id"],
                    source=source,
                    evidence_digest=evidence_digest,
                )
            units.append(
                Statement(
                    (
                        "UPDATE job_attempts SET "
                        "state='stopped',state_version=state_version+1 WHERE "
                        "attempt_id=? AND state='uncertain' AND "
                    )
                    + guard,
                    (attempt["attempt_id"], *parameters),
                )
            )
            if not retry:
                state = recovery_terminal_state(
                    decision.report,
                    future_items,
                    cancellation=cancellation,
                    command=detail.intent.command,
                )
                final = JobAggregateOutcome.model_validate_json(
                    _json(
                        {
                            **aggregate.model_dump(mode="json"),
                            "state": state,
                            "completed_at": format_timestamp(now),
                            "items": [i.model_dump(mode="json") for i in future_items],
                            "attempts": [
                                {**a.model_dump(mode="json"), "state": "stopped"}
                                if a.attempt_id == attempt["attempt_id"]
                                else a.model_dump(mode="json")
                                for a in aggregate.attempts
                            ],
                        }
                    )
                )
                body = _json(final)
                digest = hashlib.sha256(body.encode()).hexdigest()
                summary = JobTerminalSummary(
                    state=state,
                    completed_at=now,
                    domain_run_id=None,
                    exit_code=None,
                    result_digest=None,
                    reconciliation_digest=digest,
                )
                units.extend(
                    (
                        Statement(
                            "INSERT INTO job_aggregate_results SELECT ?,?,?,? WHERE " + guard,
                            (detail.job.job_id, body, digest, len(body.encode()), *parameters),
                        ),
                        Statement(
                            (
                                "UPDATE jobs SET "
                                "state=?,state_version=state_version+1,terminal_at=?,terminal"
                                "_summary=? "
                                "WHERE job_id=? AND "
                            )
                            + guard,
                            (
                                state,
                                format_timestamp(now),
                                _json(summary),
                                detail.job.job_id,
                                *parameters,
                            ),
                        ),
                    )
                )
            units.append(
                self._event_unit(
                    detail,
                    "recovery",
                    {
                        "attempt_id": attempt["attempt_id"],
                        "epoch": attempt["epoch"],
                        "action": disposition,
                        "evidence_digest": proof_digest,
                    },
                    now,
                    guard,
                    parameters,
                )
            )
            units.append(
                Statement(
                    "SELECT disposition FROM job_recovery_records WHERE recovery_id=?", parameters
                )
            )
            if remote is not None and inspection is not None:
                from hfcache.job_capacity import read_allocation  # noqa: PLC0415
                from hfcache.job_effect_recovery import PhysicalRecovery  # noqa: PLC0415

                reservation = self._reservations.get(attempt["attempt_id"])
                peer = self._peers.get(attempt["attempt_id"])
                pin = self._origin_pins.get(attempt["attempt_id"])
                allocation = read_allocation(self.index, attempt["attempt_id"])
                stopped_digest = decision.evidence.get("effect_stop_digest")
                if (
                    reservation is None
                    or allocation is None
                    or allocation.released
                    or allocation.plan_digest != inspection.proposal.plan_digest
                    or peer is None
                    or pin is None
                    or not isinstance(stopped_digest, str)
                    or remote.recovery is not None
                ):
                    raise JobProtocolError
                remote.recovery = PhysicalRecovery(
                    self, reservation, remote, peer, pin, allocation, record, stopped_digest
                )
            if remote is not None:
                remote.recheck()
            elif target is not None:
                target.revalidate()
            if remote is not None and remote.recovery is not None:
                if not remote.recovery.commit(tuple(units)):
                    raise _capacity()
            elif self._write(tuple(units)) != ((disposition,),):
                raise _capacity()
            if remote is None and disposition in {"adopted", "cancelled", "retry_ready"}:
                self.release_origin(attempt["attempt_id"])
            return disposition

    def _planning_work(self) -> bool:
        return self._effects is not None and bool(self._effects.planning_jobs())

    def drain(self) -> None:
        self.stop_accepting()
        deadline = time.monotonic() + self.limits.drain_seconds
        while self._attempts() or self._reservations or self._planning_work():
            if (
                self.observe_stopped()
                and not self._reservations
                and not self._planning_work()
                and not any(attempt["scoped"] for attempt in self._attempts())
            ):
                return
            if time.monotonic() >= deadline:
                raise JobProtocolError
            threading.Event().wait(min(0.05, max(0.0, deadline - time.monotonic())))

    def close(self) -> None:
        if self._closed:
            return
        self.stop_accepting()
        if self._scope_owner is not None or self._reservations:
            # Surrender of the original archive OFD requires the protected global handover.
            raise JobProtocolError
        self._closed = True
        with self._mutex:
            peers = (*self._peers.values(), *(peer for peer, _ in self._target_peers.values()))
            self._peers.clear()
            self._target_peers.clear()
            for pin in self._origin_pins.values():
                pin.close()
            self._origin_pins.clear()
        for peer in peers:
            peer.close()
