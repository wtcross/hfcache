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
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from hfcache.api.intents import IntentInterlock
from hfcache.errors import HfcacheError, OperationError
from hfcache.identity import new_run_id
from hfcache.job_attempt_schema import MAX_MESSAGE_BYTES, MAX_METADATA_BYTES
from hfcache.job_contract import ResolvedItem
from hfcache.job_execution import LibraryMetadataSnapshot, materialize
from hfcache.job_identity import JobCommand
from hfcache.job_models import JobEvent
from hfcache.job_process import observed_process_identity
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
    TransactionPayload,
    WorkerClaim,
    WorkerHello,
    WorkerReport,
    attempt_capability,
    canonical_bytes,
    capability_digest,
    decode_message,
    payload_digest,
    valid_capability,
)
from hfcache.job_state import _USAGE, _WORKER_ROW_BYTES
from hfcache.library_state import nonsecret_guard
from hfcache.models import format_timestamp
from hfcache.read_database import Statement
from hfcache.redaction import register_secret

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from hfcache.job_models import JobDetail, JobPrincipal
    from hfcache.job_process import PeerProcess
    from hfcache.job_protocol import ProcessIdentity, WorkerIdentity, WorkerRole
    from hfcache.job_state import JobState
    from hfcache.read_database import SQLRow

_ACTIVE = "('claimed','running','stopping','uncertain')"
_MAX_CANDIDATES = 100
_MAX_LIFECYCLE_SECONDS = 3600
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
_ATTEMPT_SELECT = ",".join(_ATTEMPT_FIELDS)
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
        self.limits = limits if limits is not None else ControllerLimits()
        self._secret, self._authorize = worker_secret, authorize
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

    def _write(self, units: tuple[Statement, ...]) -> tuple[SQLRow, ...]:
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
        return self.index.submit(units, guard=lambda: nonsecret_guard(parameters)).result()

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
                    "INSERT INTO execution_incarnations(incarnation_id,controller_id,role,uid,pid,"
                    "boot_id,start_ticks,session_id,process_group,registered_at) "
                    "SELECT ?,?,?,?,?,?,?,?,?,? WHERE NOT EXISTS("
                    "SELECT 1 FROM execution_incarnations WHERE "
                    + where
                    + ") AND "
                    + _USAGE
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
        if self._closed:
            raise JobProtocolError
        self._write(
            (
                Statement(
                    "UPDATE execution_control SET mode='running' WHERE current_incarnation_id=?",
                    (self.controller_incarnation_id,),
                ),
            )
        )

    def stop_accepting(self) -> None:
        self._write(
            (
                Statement(
                    "UPDATE execution_control SET mode='draining' WHERE current_incarnation_id=?",
                    (self.controller_incarnation_id,),
                ),
            )
        )

    def _attempt(self, identifier: str | None = None) -> dict[str, Any] | None:
        rows = self._query(
            "SELECT "
            + _ATTEMPT_SELECT
            + " FROM job_attempts WHERE "
            + ("attempt_id=?" if identifier is not None else "state IN " + _ACTIVE),
            (identifier,) if identifier is not None else (),
        )
        if not rows:
            return None
        if len(rows) != 1:
            raise JobProtocolError
        return dict(zip(_ATTEMPT_FIELDS, rows[0], strict=True))

    def _retain(self, attempt_id: str, peer: PeerProcess) -> None:
        with self._mutex:
            if attempt_id not in self._peers:
                self._peers[attempt_id] = peer.retain()

    def _scope(self, attempt: dict) -> AttemptScope:
        return AttemptScope(
            controller_id=attempt["controller_id"],
            execution_id=attempt["execution_id"],
            target_id=attempt["target_id"],
            archive_id=attempt["archive_id"],
            job_id=attempt["job_id"],
            attempt_id=attempt["attempt_id"],
            epoch=attempt["epoch"],
            worker_incarnation_id=attempt["worker_incarnation_id"],
            item_ordinal=None,
        )

    def _lease(self, attempt: dict, detail: JobDetail | None = None) -> JobLease:
        detail = self.jobs.get(attempt["job_id"]) if detail is None else detail
        scope = self._scope(attempt)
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
        config = materialize(detail.intent, self.jobs.library.bootstrap)
        if config.fingerprint() != attempt["config_fingerprint"]:
            raise JobProtocolError
        capability = attempt_capability(self._secret, scope)
        register_secret(capability)
        if not valid_capability(attempt["token_digest"], capability):
            raise JobProtocolError
        lease = JobLease(
            schema_version=1,
            scope=scope,
            capability=capability,
            attempt_state=attempt["state"],
            last_sequence=attempt["last_sequence"],
            domain_run_id=attempt["domain_run_id"],
            config_fingerprint=attempt["config_fingerprint"],
            intent=detail.intent,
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

    def claim(self, request: WorkerClaim, peer: PeerProcess) -> ClaimReply:  # noqa: PLR0911 - explicit finite idle reasons
        request = decode_message(WorkerClaim, request)
        self._peer(request.worker, peer, request.role)
        if request.binding != self.binding:
            raise JobProtocolError
        if (active := self._attempt()) is not None:
            if active["worker_incarnation_id"] != request.worker.instance_id or (
                active["command"] == "verify"
            ) != (request.role == "verifier"):
                return ClaimIdle(schema_version=1, outcome="idle", reason="busy")
            lease = self._lease(active)
            if (
                lease.attempt_state == "claimed"
                and self._authorize(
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
        commands = "('verify')" if request.role == "verifier" else "('sync','plan')"
        rows = self._query(
            "SELECT job_id FROM jobs WHERE state='queued' AND admission_sealed=1 "
            "AND cancellation_requested=0 AND history_expired=0 AND command IN "
            + commands
            + " AND NOT EXISTS(SELECT 1 FROM job_attempts a WHERE a.job_id=jobs.job_id) "
            "ORDER BY job_number LIMIT ?",
            (self.limits.claim_candidates,),
        )
        refused = False
        for (job_id,) in rows:
            detail = self.jobs.get(job_id)
            if self._authorize(detail.job.principal, detail.job.command) is not True:
                refused = True
                continue
            try:
                metadata = (
                    self.jobs.library.metadata_snapshot() if request.role == "writer" else None
                )
                reply = self._claim(detail, request, metadata)
            except ValueError, JobProtocolError:
                return ClaimIdle(schema_version=1, outcome="idle", reason="metadata_capacity")
            except HfcacheError as error:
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
        return ClaimIdle(
            schema_version=1, outcome="idle", reason="authorization" if refused else "no_work"
        )

    def _event(self, detail: JobDetail, kind: str, data: dict, now: datetime) -> str:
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
        self, detail: JobDetail, kind: str, data: dict, now: datetime, guard: str, parameters: tuple
    ) -> Statement:
        body = self._event(detail, kind, data, now)
        return Statement(
            "INSERT INTO job_events(job_id,sequence,schema_version,kind,occurred_at,event) "
            "SELECT ?,?,1,?,?,? WHERE " + guard,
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
        self, detail: JobDetail, request: WorkerClaim, metadata: LibraryMetadataSnapshot | None
    ) -> Claimed | None:
        now = self._now()
        execution_id, epoch, mode = self._control()
        if mode != "running" or detail.intent.authority_digest != self.authority_digest:
            return None
        body = None if metadata is None else _json(metadata)
        if body is not None and len(body.encode()) > MAX_METADATA_BYTES:
            raise JobProtocolError
        attempt: dict[str, Any] = {
            "attempt_id": new_run_id(),
            "job_id": detail.job.job_id,
            "command": detail.job.command.value,
            "attempt_number": 1,
            "execution_id": execution_id,
            "epoch": epoch + 1,
            "controller_id": self.controller_id,
            "controller_incarnation_id": self.controller_incarnation_id,
            "worker_incarnation_id": request.worker.instance_id,
            "target_id": "default",
            "archive_id": detail.intent.archive_id,
            "specification_digest": detail.job.intent_digest,
            "domain_run_id": new_run_id(),
            "config_fingerprint": materialize(
                detail.intent, self.jobs.library.bootstrap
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
            attempt_capability(self._secret, self._scope(attempt))
        )
        # Validate the whole actual reply before any claim can be committed.
        lease = self._lease(attempt, detail)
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
                + ") AND NOT EXISTS(SELECT 1 FROM job_attempts WHERE job_id=?) "
                "AND EXISTS(SELECT 1 FROM jobs WHERE job_id=? AND state='queued' "
                "AND admission_sealed=1 AND cancellation_requested=0 AND history_expired=0 "
                "AND intent_digest=? AND event_sequence=?) "
                "AND " + _USAGE + "+?<=?",
                (
                    *attempt.values(),
                    execution_id,
                    epoch,
                    self.controller_incarnation_id,
                    detail.job.job_id,
                    detail.job.job_id,
                    detail.job.intent_digest,
                    detail.job.event_sequence,
                    size,
                    min(self.limits.max_bytes, self.jobs.limits.max_bytes),
                ),
            ),
            Statement(
                "UPDATE execution_control SET claim_epoch=claim_epoch+1 WHERE " + guard, identifier
            ),
            Statement(
                "UPDATE jobs SET state='running',state_version=state_version+1 WHERE job_id=? AND "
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
                "SELECT attempt_id FROM job_attempts WHERE attempt_id=? AND claim_sealed=1",
                identifier,
            ),
        )
        if self._write(units) != (identifier,):
            return None
        return Claimed(schema_version=1, outcome="claimed", lease=lease)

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
            schema_version=1,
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
                + _USAGE
                + "+?<=?",
                (
                    marker,
                    scope.attempt_id,
                    report.sequence,
                    scope.job_id,
                    scope.execution_id,
                    scope.epoch,
                    scope.worker_incarnation_id,
                    scope.target_id,
                    scope.archive_id,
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
                "UPDATE job_attempts SET heartbeat_sequence=?,heartbeat_at=?,lease_deadline=? "
                "WHERE attempt_id=? AND " + guard,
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

    def _validate_payload(self, report: WorkerReport, peer: PeerProcess, detail: JobDetail) -> None:  # noqa: PLR0912 - finite role/phase payload grammar
        ordinal, payload = report.scope.item_ordinal, report.payload
        if isinstance(payload, ProgressPayload):
            if ordinal is not None or detail.intent.command == "plan":
                raise JobProtocolError
            return  # Native guards bind every row to the exact executing scope.
        if isinstance(payload, StartedPayload):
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
            "INSERT INTO job_attempt_checkpoints(checkpoint_id,message_id,attempt_id,sequence,"
            "job_id,ordinal,phase,commit_sha,publication_id,manifest_digest,transaction_id,"
            "retained,evidence_json) SELECT ?,?,?,?,?,?,?,?,?,?,?,?,? "
            "WHERE EXISTS(SELECT 1 FROM job_worker_messages WHERE message_id=?)",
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
        detail: JobDetail,
        marker: str,
        now: datetime,
        guard: str,
        parameters: tuple,
    ) -> tuple[int, tuple[Statement, ...]]:
        payload, scope = report.payload, report.scope
        if isinstance(payload, StartedPayload):
            return 2048, (
                Statement(
                    "UPDATE job_attempts SET state='running',state_version=state_version+1 "
                    "WHERE attempt_id=? AND state='claimed' AND " + guard,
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
        detail: JobDetail,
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
                event.sql + " AND " + _USAGE + "+?<=?",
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
        detail: JobDetail,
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
            + " FROM job_attempt_checkpoints WHERE attempt_id=? ORDER BY sequence,checkpoint_id",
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
            )
        except OutcomeError:
            raise JobProtocolError from None
        result = decision.result_json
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
            units.append(
                Statement(
                    "UPDATE job_items SET state=? WHERE job_id=? AND ordinal=? AND " + guard,
                    (item.state, detail.job.job_id, item.ordinal, *parameters),
                )
            )
        item_bytes = sum(
            len(_json(item.evidence).encode()) + _WORKER_ROW_BYTES for item in decision.items
        )
        if decision.attention_reason is not None:
            units.extend(
                self._attention(attempt, detail, decision.attention_reason, now, guard, parameters)
            )
            return len(result.encode()) + item_bytes + _WORKER_ROW_BYTES + 8192, tuple(units)
        summary = decision.summary
        if summary is None:
            raise JobProtocolError
        units.extend(
            (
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
        if peer is None or (proof := peer.stop_proof()) is None:
            return False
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
                "AND " + _USAGE + "+?<=?",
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
            peers, self._peers = tuple(self._peers.values()), {}
        for peer in peers:
            peer.close()
