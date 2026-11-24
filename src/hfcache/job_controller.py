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
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from hfcache.api.intents import IntentInterlock
from hfcache.errors import HfcacheError, OperationError
from hfcache.identity import new_run_id
from hfcache.job_attempt_schema import MAX_MESSAGE_BYTES, MAX_METADATA_BYTES
from hfcache.job_contract import ItemState, ResolvedItem
from hfcache.job_execution import LibraryMetadataSnapshot
from hfcache.job_identity import JobCommand
from hfcache.job_models import JobEvent, JobTerminalSummary
from hfcache.job_process import observed_process_identity, stopped_identity
from hfcache.job_protocol import (
    AttemptScope,
    CheckpointPayload,
    Claimed,
    ClaimIdle,
    ClaimReply,
    ControllerBinding,
    DrainPayload,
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
from hfcache.job_recovery import DescendantFence, RecoveryCheckpoint, reconcile_attempt
from hfcache.job_recovery_models import (
    MAX_ATTEMPTS,
    FrozenAttemptWork,
    JobAggregateItem,
    JobAggregateOutcome,
)
from hfcache.job_state import _WORKER_ROW_BYTES, selected_job_usage_sql
from hfcache.job_target import TARGET_JOB_VERSION, AttemptTarget
from hfcache.job_target_execution import JobTargetGuard
from hfcache.job_target_state import materialize_job, read_target_execution_facts
from hfcache.library_state import nonsecret_guard
from hfcache.models import format_timestamp
from hfcache.read_database import ReadIndexConstraintError, Statement
from hfcache.redaction import register_secret
from hfcache.storage_provider_schema import LEGACY_PROVIDER_HOLD_SQL, PROVIDER_ACTIVE_SQL

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from hfcache.job_models import JobPrincipal, StoredJobDetail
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
    from hfcache.read_database import SQLRow
    from hfcache.storage_provider_api_lane import SelectedNativeProviderLane

_ACTIVE = "('claimed','running','stopping','uncertain')"
_MAX_CANDIDATES = 100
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
_ATTEMPT_TARGET_FIELDS = ("schema_version", "storage_spec_version", "storage_snapshot_digest")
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
        self._peers: dict[str, PeerProcess] = {}
        self.native_targets = native_targets
        self._target_provider: SelectedNativeProviderLane | None = None
        self.recovery_qualification = recovery_qualification
        self._origin_pins: dict[str, WorkerUnitPin] = {}
        self._target_peers: dict[WorkerRole, tuple[PeerProcess, int]] = {}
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
        self, units: tuple[Statement, ...], *, before_commit: Callable[[], bool] | None = None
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
        return self.index.submit(
            units, guard=lambda: nonsecret_guard(parameters), before_commit=before_commit
        ).result()

    def _control(self) -> tuple[str, int, str]:
        rows = self._query(
            "SELECT execution_id,claim_epoch,mode FROM execution_control WHERE singleton=1"
        )
        if len(rows) != 1:
            raise JobProtocolError
        return rows[0]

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
        self._write(
            (
                Statement(
                    ("UPDATE execution_control SET mode='running' WHERE current_incarnation_id=?"),
                    (self.controller_incarnation_id,),
                ),
            )
        )

    def stop_accepting(self) -> None:
        self._write(
            (
                Statement(
                    ("UPDATE execution_control SET mode='draining' WHERE current_incarnation_id=?"),
                    (self.controller_incarnation_id,),
                ),
            )
        )

    def _attempt(self, identifier: str | None = None) -> dict[str, Any] | None:
        rows = self._query(
            "SELECT "
            + _ATTEMPT_SELECT
            + ",i.schema_version,i.specification->>'$.storage_spec_version',"
            "i.specification->>'$.storage_snapshot_digest' FROM job_attempts a "
            "JOIN job_specifications i ON i.job_id=a.job_id WHERE "
            + ("a.attempt_id=?" if identifier is not None else "a.state IN " + _ACTIVE),
            (identifier,) if identifier is not None else (),
        )
        if not rows:
            return None
        if len(rows) != 1:
            raise JobProtocolError
        return dict(zip((*_ATTEMPT_FIELDS, *_ATTEMPT_TARGET_FIELDS), rows[0], strict=True))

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

    def _register_target_peer(self, request: WorkerClaim, peer: PeerProcess) -> bool:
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
        with self._mutex:
            previous = self._target_peers.get(role)
            if (
                previous is None
                or previous[0].identity != peer.identity
                or previous[1] != namespace
            ):
                self._target_peers[role] = peer.retain(), namespace
                if previous is not None:
                    previous[0].close()
        return True

    def target_execution_available(self, command: JobCommand) -> bool:
        """Fresh live protected peer for the role. Physical eligibility is checked per attempt."""
        if command not in {JobCommand.PLAN, JobCommand.SYNC, JobCommand.VERIFY}:
            return False
        role: WorkerRole = "verifier" if command == JobCommand.VERIFY else "writer"
        with self._mutex:
            entry = self._target_peers.get(role)
            if (
                self._closed
                or entry is None
                or self.native_targets is None
                or not self._target_owner_current()
            ):
                return False
            peer, namespace = entry
            try:
                peer.check()
                valid = self.native_targets.private_view(peer.identity.pid) == namespace
                peer.check()
            except OSError, HfcacheError:
                return False
            return valid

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
        rows = self._query(
            "SELECT cancellation_requested FROM jobs WHERE job_id=?", (scope.job_id,)
        )
        if len(rows) != 1:
            raise JobProtocolError
        return WorkerControlReply(
            schema_version=request.schema_version,
            scope=scope,
            cancel_requested=bool(rows[0][0]),
            control="continue" if self._control()[2] == "running" else "drain",
        )

    def claim(self, request: WorkerClaim, peer: PeerProcess) -> ClaimReply:  # noqa: PLR0911, PLR0912, PLR0915 - explicit finite admission/replay guards
        from hfcache.database_restore import (  # noqa: PLC0415 - before replay
            assert_no_restore_holds,
        )

        if self._closed:
            raise JobProtocolError
        assert_no_restore_holds(self.index)
        request = decode_message(WorkerClaim, request)
        self._peer(request.worker, peer, request.role)
        if request.binding != self.binding:
            raise JobProtocolError
        target_capable = (
            request.schema_version == TARGET_JOB_VERSION
            and self._register_target_peer(request, peer)
        )
        self.reconcile_cancellations()
        if (active := self._attempt()) is not None:
            if active["worker_incarnation_id"] != request.worker.instance_id or (
                active["command"] == "verify"
            ) != (request.role == "verifier"):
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
                    detail, request, metadata, peer=peer, before_commit=provider_released
                )
            except ReadIndexConstraintError:
                # The provider can take the single SQL slot after the candidate read.
                if provider_busy or self._provider_owns_slot():
                    return ClaimIdle(schema_version=1, outcome="idle", reason="busy")
                raise
            except ValueError, JobProtocolError:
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
                reason="busy" if self._attempt() is not None else "metadata_capacity",
            )
        if target_unavailable:
            return ClaimIdle(schema_version=2, outcome="idle", reason="target_unavailable")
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

    def _claim(
        self,
        detail: StoredJobDetail,
        request: WorkerClaim,
        metadata: LibraryMetadataSnapshot | None,
        *,
        peer: PeerProcess | None = None,
        before_commit: Callable[[], bool] | None = None,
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
            "domain_run_id": new_run_id(),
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
        units = (
            Statement(
                "INSERT INTO job_attempts("
                + ",".join(fields)
                + ") SELECT "
                + ",".join("?" for _ in fields)
                + " WHERE EXISTS(SELECT 1 FROM execution_control "
                "WHERE execution_id=? AND claim_epoch=? AND mode='running' "
                "AND current_incarnation_id=?) AND NOT EXISTS(SELECT 1 FROM job_attempts "
                "WHERE state IN "
                + _ACTIVE
                + ") AND (SELECT count(*) FROM job_attempts WHERE job_id=?)=? "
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
        if (
            detail.intent.schema_version == TARGET_JOB_VERSION
            and self.recovery_qualification is not None
        ):
            from hfcache.job_target_recovery import WorkerUnitPin  # noqa: PLC0415

            if self.native_targets is None or peer is None:
                raise JobProtocolError
            pin = WorkerUnitPin(
                self.native_targets,
                self.recovery_qualification,
                peer,
                attempt=identifier[0],
                execution=execution_id,
                controller_start=self._physical.start_ticks,
            )
            # Never discard the actual original on an ambiguous SQL acknowledgement.
            with self._mutex:
                self._origin_pins[identifier[0]] = pin
                try:
                    sealed = self._write(units, before_commit=before_commit) == (identifier,)
                except ReadIndexConstraintError:
                    self._origin_pins.pop(identifier[0]).close()
                    raise
                if not sealed:
                    self._origin_pins.pop(identifier[0]).close()
                    return None
                for previous in set(self._origin_pins) - {identifier[0]}:
                    self._origin_pins.pop(previous).close()
        elif self._write(units, before_commit=before_commit) != (identifier,):
            return None
        if detail.intent.schema_version == TARGET_JOB_VERSION:
            # A provider may have completed between the speculative read and this claim.
            # The sealed global slot now excludes further physical inventory changes.
            lease = self._lease(attempt, detail)
        return Claimed(schema_version=1, outcome="claimed", lease=lease)

    def recovery_origin(self, attempt_id: str) -> ObservedRecoveryOrigin:
        """Return only the selected owner's original kernel capture for this active attempt."""
        if not self.target_registration_current():
            raise JobProtocolError
        with self._mutex:
            active = self._attempt()
            pinned = self._origin_pins.get(attempt_id)
            if active is None or active["attempt_id"] != attempt_id or pinned is None:
                raise JobProtocolError
            pinned.require_retired()
            return pinned.origin

    def release_origin(self, attempt_id: str) -> None:
        with self._mutex:
            if pin := self._origin_pins.pop(attempt_id, None):
                pin.close()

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
        detail = self.jobs.get(attempt["job_id"])
        self._validate_payload(report, peer, detail)
        self._retain(attempt["attempt_id"], peer)
        body, digest = _json(report.persisted_payload()), payload_digest(report.payload)
        if len(body.encode()) > MAX_MESSAGE_BYTES:
            raise _capacity()
        if (ack := self._ack(report, digest, body)) is not None:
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
        now = self._now()
        marker = new_run_id()
        _, _, mode = self._control()
        ack = ReportAck(
            schema_version=report.schema_version,
            scope=scope,
            sequence=report.sequence,
            payload_digest=digest,
            control="drain"
            if mode != "running" or isinstance(report.payload, DrainPayload)
            else "continue",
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
        units = (
            Statement(
                "INSERT INTO job_worker_messages(message_id,attempt_id,sequence,job_id,"
                "execution_id,epoch,worker_incarnation_id,target_id,archive_id,item_ordinal,"
                "kind,payload_digest,payload_json,ack_json,received_at) "
                "SELECT ?,?,?,?,?,?,?,?,?,?,?,?,?,?,? WHERE EXISTS(SELECT 1 "
                "FROM execution_control WHERE execution_id=?) "
                "AND (SELECT COUNT(*) FROM job_worker_messages WHERE attempt_id=?)<? AND "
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
        self._write(units)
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
        attempt = self._attempt()
        if (
            attempt is None
            or attempt["state"] == "uncertain"
            or attempt["lease_deadline"] >= format_timestamp(self._now())
        ):
            return 0
        detail = self.jobs.get(attempt["job_id"])
        guard = (
            "EXISTS(SELECT 1 FROM job_attempts WHERE attempt_id=? AND last_sequence=? "
            "AND lease_deadline=? AND state<>'uncertain')"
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
            and observed["state"] != "uncertain"
            and (observed["last_sequence"], observed["lease_deadline"])
            == (attempt["last_sequence"], attempt["lease_deadline"])
        ):
            raise _capacity()
        return int(observed is not None and observed["state"] == "uncertain")

    def observe_stopped(self) -> bool:
        attempt = self._attempt()
        if attempt is None:
            return True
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

        if self._attempt() is not None:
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
    ) -> str:
        """Recover only with fresh protected fencing and the original global slot.

        The caller cannot release a claim to run this adapter. Kernel stop,
        protected descendant qualification and archive observations happen before
        one guarded SQL unit records their durable decision.
        """
        from hfcache.job_execution import ExecutionCheckpoint  # noqa: PLC0415
        from hfcache.job_observation import JobObservations  # noqa: PLC0415
        from hfcache.paths import ArchiveLayout  # noqa: PLC0415
        from hfcache.preflight import guarded  # noqa: PLC0415

        attempt = self._attempt()
        if attempt is None:
            return "cancelled" if self.reconcile_cancellations() else "idle"
        worker = self._worker_identity(attempt)
        if remote is None:
            if self._fencing is None or not self.observe_stopped():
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
                if (
                    target is None
                    or not isinstance(scope, TargetAttemptScope)
                    or archive_lock is None
                ):
                    return "hold"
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
                    )
                )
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
                selected = self._work(attempt, detail).selected_ordinals or ()
                expected = {
                    detail.items[i].configuration.repository.key: detail.items[i] for i in selected
                }
                if any(
                    (r.repository_type, r.repository_id) not in expected
                    or r.requested_revision
                    != expected[
                        (r.repository_type, r.repository_id)
                    ].configuration.repository.revision
                    or r.resolved_commit_sha
                    not in (None, expected[(r.repository_type, r.repository_id)].commit_sha)
                    for r in decision.report.repositories
                ):
                    return "hold"
                reported = {
                    (r.repository_type, r.repository_id) for r in decision.report.repositories
                }
                if any(
                    (c.checkpoint.repository_type, c.checkpoint.repository_id) not in reported
                    for c in decision.publications
                ):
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
                    if decision.report is None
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
                if decision.report is not None and row is not None and row.status != "failed":
                    if (
                        row.resolved_commit_sha != item.commit_sha
                        or row.requested_revision != item.configuration.repository.revision
                    ):
                        return "hold"
                    state, source, pub = "succeeded", "exact_publication", row.publication_id
                elif decision.report is not None and (row is None or row.status == "failed"):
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
                state = (
                    "failed"
                    if any(i.state is ItemState.FAILED for i in future_items)
                    else "cancelled"
                    if any(i.state is ItemState.CANCELLED for i in future_items) or cancellation
                    else "succeeded"
                )
                if detail.intent.command != "sync":
                    state = "cancelled" if cancellation else "failed"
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
            if remote is not None:
                remote.recheck()
            elif target is not None:
                target.revalidate()
            if self._write(tuple(units)) != ((disposition,),):
                raise _capacity()
            return disposition

    def drain(self) -> None:
        self.stop_accepting()
        deadline = time.monotonic() + self.limits.drain_seconds
        while self._attempt() is not None:
            if self.observe_stopped():
                return
            if time.monotonic() >= deadline:
                raise JobProtocolError
            threading.Event().wait(min(0.05, max(0.0, deadline - time.monotonic())))

    def close(self) -> None:
        if self._closed:
            return
        self.stop_accepting()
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
