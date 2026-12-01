"""SQL-owned admission and observation, without execution callbacks (INV-025)."""

# SQL fragments and identifiers below are constants. Values are bound parameters.
# ruff: noqa: S608

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, overload

from pydantic import TypeAdapter, ValidationError

from hfcache.api.auth import Capability, require_capability
from hfcache.database_restore_schema import RESTORE_USAGE
from hfcache.errors import HfcacheError, OperationError, RequestError
from hfcache.identity import new_run_id, parse_run_id
from hfcache.job_capacity_schema import CAPACITY_USAGE_SQL, FAIR_JOB_BYTES
from hfcache.job_contract import ItemState
from hfcache.job_contract import JobState as Lifecycle
from hfcache.job_identity import (
    JobCommand,
    key_digest,
    principal_values,
    request_digest,
    specification_digest,
)
from hfcache.job_models import (
    MAX_JOB_EVENTS_PAGE,
    MAX_JOB_ITEMS,
    AdmissionEventData,
    FrozenLibraryIntent,
    FrozenVerificationIntent,
    GuardedJobSubmission,
    GuardedTargetJobSubmission,
    JobDetail,
    JobEvent,
    JobHeader,
    JobHistory,
    JobItem,
    JobPage,
    JobPrincipal,
    JobRequest,
    JobSubmission,
    JobTerminalSummary,
    JobVerificationSubmission,
    StoredJobDetail,
    StoredJobIntent,
    TargetJobDetail,
    TargetJobSubmission,
    TargetLibraryIntent,
    TargetVerificationIntent,
    TargetVerificationSubmission,
)
from hfcache.job_recovery_schema import RECOVERY_USAGE
from hfcache.job_schedule_models import ScheduledAdmission
from hfcache.library_state import nonsecret_guard
from hfcache.models import format_timestamp
from hfcache.read_database import Statement
from hfcache.scoped_job_schema import SCOPED_USAGE_SQL
from hfcache.storage_sql import (
    has_capacity_jobs,
    has_job_storage,
    has_realization_absences,
    has_scoped_jobs,
    has_storage_provider,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.api.auth import Principal
    from hfcache.job_action_models import (
        JobCancellationAcceptance,
        JobCancellationSubmission,
        JobRetrySubmission,
    )
    from hfcache.job_admission import RetryAdmission
    from hfcache.job_observation import JobObservations, StoredJobResult
    from hfcache.job_observation_models import JobEventPage, JobProgressSnapshot
    from hfcache.job_recovery_models import JobAggregateOutcome
    from hfcache.library_state import LibraryState
    from hfcache.read_database import ReadIndex, ReadSnapshot, SQLRow, SQLValue

_MIB = 1024 * 1024
_BINDING_BYTES = 1024
_HEADER_BYTES = 4096
_SUMMARY_BYTES = 65536
_WORKER_ROW_BYTES = 1024
_SAFE_INTEGER = 9007199254740991
_HEADER_WIDTH = 13
_SUPPORTED = frozenset({JobCommand.SYNC, JobCommand.PLAN, JobCommand.VERIFY})
_INTENT = TypeAdapter(StoredJobIntent)
_TERMINAL = "('succeeded','failed','cancelled')"
_HEADER = """j.job_id,j.command,j.state,j.principal_method,j.principal_class,
    j.principal_subject,j.created_at,j.intent_digest,j.policy_version,j.item_count,
    j.event_sequence,j.history_expired,j.terminal_summary"""
_BINDING = """b.namespace='jobs-v1' AND b.principal_method=? AND b.principal_class=?
    AND b.principal_subject=? AND b.key_digest=?"""
_USAGE = f"""(
    (SELECT COALESCE(SUM(CASE WHEN state NOT IN {_TERMINAL} THEN reserved_bytes
        ELSE specification_bytes+{_HEADER_BYTES}+
            COALESCE(length(CAST(terminal_summary AS BLOB)),0) END),0) FROM jobs)
    +(SELECT COUNT(*)*{_BINDING_BYTES} FROM job_bindings)
    +(SELECT COALESCE(SUM(length(CAST(event AS BLOB))),0) FROM job_events)
    +(SELECT COALESCE(SUM(r.byte_count),0) FROM job_results r
        JOIN jobs j USING(job_id) WHERE j.state IN {_TERMINAL})
    +(SELECT COUNT(*)*{_WORKER_ROW_BYTES} FROM execution_incarnations)
    +(SELECT COUNT(*)*{_WORKER_ROW_BYTES} FROM execution_epochs)
    +(SELECT COUNT(*)*{_WORKER_ROW_BYTES} FROM execution_control)
    +(SELECT COALESCE(SUM({_HEADER_BYTES}
        +COALESCE(length(CAST(metadata_json AS BLOB)),0)),0) FROM job_attempts)
    +(SELECT COUNT(*)*{_WORKER_ROW_BYTES} FROM job_attempt_seals)
    +(SELECT COALESCE(SUM({_WORKER_ROW_BYTES}+length(CAST(payload_json AS BLOB))
        +length(CAST(ack_json AS BLOB))),0) FROM job_worker_messages)
    +(SELECT COALESCE(SUM({_WORKER_ROW_BYTES}+length(CAST(proof_json AS BLOB))),0)
        FROM job_stop_evidence)
    +(SELECT COALESCE(SUM({_WORKER_ROW_BYTES}+byte_count),0) FROM job_attempt_results)
    +(SELECT COUNT(*)*{_WORKER_ROW_BYTES} FROM job_attempt_transactions)
    +(SELECT COALESCE(SUM({_WORKER_ROW_BYTES}+length(CAST(evidence_json AS BLOB))),0)
        FROM job_attempt_checkpoints)
    +(SELECT COUNT(*)*{_WORKER_ROW_BYTES} FROM job_progress_current)
    +(SELECT COUNT(*)*{_WORKER_ROW_BYTES} FROM job_event_retention)
    {RECOVERY_USAGE}
    +(SELECT COALESCE(SUM({_WORKER_ROW_BYTES}
        +COALESCE(length(CAST(definition_json AS BLOB)),0)
        +COALESCE(length(CAST(import_json AS BLOB)),0)),0) FROM job_schedule_versions)
    +(SELECT COUNT(*)*{_WORKER_ROW_BYTES} FROM job_schedule_heads)
    +(SELECT COUNT(*)*{_WORKER_ROW_BYTES} FROM job_schedule_progress)
    +(SELECT COUNT(*)*{_WORKER_ROW_BYTES} FROM job_schedule_decisions)
    +(SELECT COUNT(*)*{_WORKER_ROW_BYTES} FROM job_scheduler_qualification)
    +{RESTORE_USAGE}
)"""
_POLICY_CAPTURE = """EXISTS(SELECT 1 FROM configuration_owner o WHERE o.singleton=1
        AND o.bootstrap_digest=? AND o.policy_version=?)
    AND EXISTS(SELECT 1 FROM targets WHERE target_id='default' AND archive_id=? AND enabled=1)"""
_CAPTURE = (
    _POLICY_CAPTURE
    + """
    AND NOT EXISTS(
        SELECT 1 FROM json_each(?) captured
        LEFT JOIN repositories r ON r.repository_type=captured.value->>'$.repository.type'
            AND r.repository_id=captured.value->>'$.repository.id'
        LEFT JOIN library_heads h USING(repository_key)
        LEFT JOIN library_versions v ON v.repository_key=h.repository_key
            AND v.version=h.current_version
        WHERE r.repository_key IS NULL OR h.repository_key IS NULL OR v.version IS NULL
            OR h.current_version<>captured.value->>'$.version'
            OR v.enabled<>1 OR v.removed<>0
            OR v.desired_revision<>captured.value->>'$.repository.revision'
            OR (SELECT json_group_array(tag) FROM (SELECT tag FROM library_tags t
                WHERE t.repository_key=r.repository_key AND t.version=v.version ORDER BY tag))
                <>json(captured.value->'$.repository.tags')
            OR (SELECT json_group_array(dependency_id) FROM
                (SELECT dependency_id FROM library_dependencies d
                 WHERE d.repository_key=r.repository_key AND d.version=v.version ORDER BY ordinal))
                <>json(captured.value->'$.repository.declared_dependencies'))
    AND (?=0 OR (SELECT COUNT(*) FROM library_heads h JOIN library_versions v
        ON v.repository_key=h.repository_key AND v.version=h.current_version
        WHERE v.enabled=1 AND v.removed=0)=?)
    AND (SELECT json_group_array(repository_id) FROM
        (SELECT DISTINCT r.repository_id FROM library_heads h JOIN library_versions v
         ON v.repository_key=h.repository_key AND v.version=h.current_version
         JOIN repositories r USING(repository_key) WHERE v.removed=0 ORDER BY r.repository_id))
        =json(?)"""
)
_COALESCE = """SELECT j.job_id FROM jobs j JOIN job_specifications s USING(job_id)
    WHERE ?=1 AND j.principal_method=? AND j.principal_class=? AND j.principal_subject=?
        AND j.command=? AND j.intent_digest=? AND j.state='queued'
        AND j.cancellation_requested=0 AND j.admission_sealed=1
        AND NOT EXISTS(SELECT 1 FROM job_items pinned
            WHERE pinned.job_id=j.job_id AND pinned.commit_sha IS NOT NULL)
        AND s.schema_version=? AND s.command=j.command AND s.intent_digest=j.intent_digest
        AND s.specification=? ORDER BY j.job_number LIMIT 1"""


def job_usage_sql(
    *,
    storage_owned: bool,
    provider_owned: bool = False,
    absences: bool = False,
    scoped: bool = False,
    capacity: bool = False,
) -> str:
    """One fixed operational budget expression for current or historical SQL.

    The caller obtains the schema witness from its existing validated owner or
    snapshot. Historical schema12/14 expressions remain unchanged; schema15
    includes both actual provider bytes and accepted future evidence reservations.
    Schema16 also charges the retained compound report and its fixed row overhead.
    """
    usage = _USAGE
    if storage_owned:
        usage = (
            "(" + _USAGE + "+(SELECT COALESCE(SUM(1024+length(CAST(snapshot_json AS BLOB))),0) "
            "FROM job_storage_scopes))"
        )
    if capacity:
        usage = f"({usage}+{CAPACITY_USAGE_SQL})"
    if scoped:
        usage = f"({usage}+{SCOPED_USAGE_SQL})"
    if provider_owned:
        from hfcache.storage_provider_schema import (  # noqa: PLC0415 - schema15-only budget
            provider_usage_sql,
        )

        return "(" + usage + "+" + provider_usage_sql(qualified=False, absences=absences) + ")"
    return usage


def selected_job_usage_sql(snapshot: ReadSnapshot) -> str:
    """Choose the immutable accounting expression for this actual SQL owner."""
    return job_usage_sql(
        storage_owned=has_job_storage(snapshot),
        provider_owned=has_storage_provider(snapshot),
        absences=has_realization_absences(snapshot),
        scoped=has_scoped_jobs(snapshot),
        capacity=has_capacity_jobs(snapshot),
    )


def _json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def _unsafe() -> OperationError:
    return OperationError(
        code="HFAPI023", status_code=503, message="Database job authority is unavailable or unsafe"
    )


def _capacity() -> OperationError:
    return OperationError(
        code="HFAPI005", status_code=503, message="Job admission capacity is full"
    )


def _conflict() -> RequestError:
    return RequestError(code="HFAPI012", status_code=409, message="Job request key conflicts")


def _snapshot_conflict() -> RequestError:
    return RequestError(
        code="HFAPI007", status_code=409, message="Library changed before job admission; retry"
    )


def _missing(index: ReadIndex | None = None, *, view: ReadSnapshot | None = None) -> RequestError:
    from hfcache.database_restore import (  # noqa: PLC0415 - pure read backstop; avoid DAO cycle
        assert_no_restore_holds,
        assert_no_restore_holds_view,
    )

    if view is not None:
        assert_no_restore_holds_view(view)
    elif index is not None:
        assert_no_restore_holds(index)
    return RequestError(code="HFAPI013", status_code=404, message="Job history was not found")


def _identifier(value: str) -> str:
    try:
        return parse_run_id(value)
    except HfcacheError, ValueError, TypeError:
        raise RequestError(code="HFAPI006", status_code=422) from None


@dataclass(frozen=True, slots=True)
class JobLimits:
    max_pending: int = 16
    max_jobs: int = 10000
    max_bindings: int = 100000
    max_bytes: int = 256 * _MIB
    max_specification_bytes: int = _MIB
    max_result_bytes: int = 4 * _MIB
    max_event_bytes: int = 65536
    history_days: int = 30

    def __post_init__(self) -> None:
        values = (
            self.max_pending,
            self.max_jobs,
            self.max_bindings,
            self.max_bytes,
            self.max_specification_bytes,
            self.max_result_bytes,
            self.max_event_bytes,
            self.history_days,
        )
        if any(type(value) is not int or value < 1 for value in values) or (
            self.max_specification_bytes > 8 * _MIB
            or self.max_result_bytes > 4 * _MIB
            or self.max_pending > self.max_jobs
        ):
            message = "invalid finite job limits"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class Admission:
    job: JobHeader
    created: bool
    coalesced: bool


def _header(row: SQLRow) -> JobHeader:
    if len(row) != _HEADER_WIDTH or type(row[11]) is not int or row[11] not in {0, 1}:
        raise _unsafe()
    try:
        return JobHeader(
            job_id=row[0],
            command=JobCommand(row[1]),
            state=Lifecycle(row[2]),
            principal=JobPrincipal(
                authentication_method=row[3], credential_class=row[4], subject=row[5]
            ),
            created_at=row[6],
            intent_digest=row[7],
            policy_version=row[8],
            item_count=row[9],
            event_sequence=row[10],
            history_expired=bool(row[11]),
            terminal=JobTerminalSummary.model_validate_json(row[12])
            if row[12] is not None
            else None,
        )
    except ValidationError, ValueError, TypeError:
        raise _unsafe() from None


class JobState:
    """Borrow the one controller write owner; runnable state lives only in SQL."""

    def __init__(self, library: LibraryState, *, limits: JobLimits | None = None) -> None:
        self.library = library
        self.index = library.index
        self.limits = limits if limits is not None else JobLimits()
        with self.index.snapshot() as snapshot:
            rows = snapshot.query(
                "SELECT bootstrap_digest FROM configuration_owner WHERE singleton=1"
            )
            if rows != ((library.bootstrap_digest,),):
                raise _unsafe()

    def _binding(self, principal: Principal, digest: str) -> tuple[str, JobHeader] | None:
        with self.index.snapshot() as snapshot:
            rows = snapshot.query(
                "SELECT b.request_digest," + _HEADER + " FROM job_bindings b JOIN jobs j "
                "USING(job_id) WHERE " + _BINDING + " AND j.admission_sealed=1",
                (*principal_values(principal), digest),
            )
        if not rows:
            return None
        if len(rows) != 1:
            raise _unsafe()
        return rows[0][0], _header(rows[0][1:])

    def lookup(self, principal: Principal, key: str) -> JobHeader:
        require_capability(principal, Capability.READ)
        found = self._binding(principal, key_digest(principal, key))
        if found is None:
            raise _missing(self.index)
        return found[1]

    def admit(
        self,
        command: JobCommand,
        request: JobRequest,
        principal: Principal,
        key: str,
        *,
        target_execution_available: Callable[[JobCommand], bool] | None = None,
    ) -> Admission:
        if not isinstance(command, JobCommand) or command not in _SUPPORTED:
            raise RequestError(code="HFAPI006", status_code=422, message="Unsupported job command")
        require_capability(
            principal, Capability.READ if command is JobCommand.PLAN else Capability.WRITE
        )
        try:
            request = (
                TargetVerificationSubmission.model_validate_json(request.model_dump_json())
                if command is JobCommand.VERIFY
                and isinstance(request, TargetVerificationSubmission)
                else JobVerificationSubmission.model_validate_json(request.model_dump_json())
                if command is JobCommand.VERIFY
                else GuardedTargetJobSubmission.model_validate_json(request.model_dump_json())
                if isinstance(request, GuardedTargetJobSubmission)
                else TargetJobSubmission.model_validate_json(request.model_dump_json())
                if isinstance(request, TargetJobSubmission)
                else GuardedJobSubmission.model_validate_json(request.model_dump_json())
                if command is JobCommand.SYNC and isinstance(request, GuardedJobSubmission)
                else JobSubmission.model_validate_json(request.model_dump_json())
            )
        except ValidationError, ValueError, TypeError, AttributeError:
            raise RequestError(code="HFAPI006", status_code=422) from None
        digest = key_digest(principal, key)
        body = request.model_dump(mode="json")
        requested = request_digest(command, body)
        if found := self._binding(principal, digest):
            if found[0] != requested:
                raise _conflict()
            return Admission(found[1], created=False, coalesced=False)
        try:
            with nonsecret_guard((key, body)):
                pass
            if isinstance(request, (TargetJobSubmission, TargetVerificationSubmission)):
                self.require_target_executor(command, target_execution_available)
            intent = self._capture_intent(command, request)
            specification = _json(intent.model_dump(mode="json"))
            if len(specification.encode()) > self.limits.max_specification_bytes:
                raise RequestError(code="HFAPI006", status_code=413)
            for _ in range(3):
                admitted = self._commit(
                    command=command,
                    request=request,
                    intent=intent,
                    specification=specification,
                    principal=principal,
                    key=key,
                    digest=digest,
                    requested=requested,
                )
                if admitted is not None:
                    return admitted
            raise OperationError(
                code="HFAPI009", status_code=503, message="Job identity unavailable"
            )
        except HfcacheError:
            # A binding may have committed while this caller captured/validated
            # current state or waited for the write lane. Observation wins.
            if found := self._binding(principal, digest):
                if found[0] != requested:
                    raise _conflict() from None
                return Admission(found[1], created=False, coalesced=False)
            raise

    def _scheduled_existing(
        self, capture: ScheduledAdmission, principal: Principal, digest: str, requested: str
    ) -> Admission | None:
        with self.index.snapshot() as view:
            rows = view.query(
                "SELECT " + _HEADER + " FROM job_schedule_decisions d "
                "JOIN job_bindings b ON b.job_id=d.job_id AND b.key_digest=d.key_digest "
                "JOIN jobs j ON j.job_id=d.job_id WHERE d.schedule_id=? AND d.version=? "
                "AND d.due_at=? AND d.kind='admitted' AND b.namespace='jobs-v1' "
                "AND b.principal_method=? AND b.principal_class=? AND b.principal_subject=? "
                "AND b.key_digest=? AND b.request_digest=?",
                (
                    capture.schedule_id,
                    capture.version,
                    format_timestamp(capture.due_at),
                    *principal_values(principal),
                    digest,
                    requested,
                ),
            )
        if not rows:
            return None
        if len(rows) != 1:
            raise _unsafe()
        return Admission(_header(rows[0]), created=False, coalesced=False)

    def admit_scheduled(
        self, request: JobSubmission, principal: Principal, capture: ScheduledAdmission
    ) -> Admission:
        """Trusted runner admission; due identity and acceptance share one commit."""
        require_capability(principal, Capability.WRITE)
        try:
            request = JobSubmission.model_validate_json(request.model_dump_json())
            if (
                type(capture) is not ScheduledAdmission
                or type(capture.version) is not int
                or not 1 <= capture.version <= _SAFE_INTEGER
                or any(
                    type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None
                    for value in (
                        capture.due_at,
                        capture.expected_consumed_through,
                        capture.consume_through,
                    )
                )
                or not capture.expected_consumed_through < capture.due_at <= capture.consume_through
            ):
                raise ValueError  # noqa: TRY301 - classify invalid trusted capture uniformly
            for value in (
                capture.schedule_id,
                capture.qualification_generation,
                capture.execution_id,
            ):
                _identifier(value)
        except ValidationError, ValueError, TypeError, AttributeError:
            raise RequestError(code="HFAPI006", status_code=422) from None
        digest_builder = hashlib.sha256(b"hfcache\0schedule-firing\0v1\0")
        for value in (
            *principal_values(principal),
            capture.schedule_id,
            format_timestamp(capture.due_at),
        ):
            encoded = value.encode("utf-8")
            digest_builder.update(len(encoded).to_bytes(4, "big"))
            digest_builder.update(encoded)
        digest = digest_builder.hexdigest()
        body = request.model_dump(mode="json")
        requested = request_digest(JobCommand.SYNC, body)
        if observed := self._scheduled_existing(capture, principal, digest, requested):
            return observed
        try:
            with nonsecret_guard((body, capture.schedule_id)):
                pass
            intent = self._capture_intent(JobCommand.SYNC, request)
            specification = _json(intent.model_dump(mode="json"))
            if len(specification.encode()) > self.limits.max_specification_bytes:
                raise RequestError(code="HFAPI006", status_code=413)
            for _ in range(3):
                admitted = self._commit(
                    command=JobCommand.SYNC,
                    request=request,
                    intent=intent,
                    specification=specification,
                    principal=principal,
                    key="scheduled-" + capture.schedule_id,
                    digest=digest,
                    requested=requested,
                    scheduled=capture,
                )
                if admitted is not None:
                    return admitted
            raise OperationError(code="HFAPI009", status_code=503)
        except HfcacheError:
            if observed := self._scheduled_existing(capture, principal, digest, requested):
                return observed
            raise

    @staticmethod
    def require_target_executor(
        command: JobCommand, availability: Callable[[JobCommand], bool] | None
    ) -> None:
        if availability is None or not availability(command):
            raise OperationError(
                code="HFAPI023", status_code=503, message="Target-aware job executor unavailable"
            )

    def _capture_target_intent(
        self, command: JobCommand, request: TargetJobSubmission | TargetVerificationSubmission
    ) -> TargetLibraryIntent | TargetVerificationIntent:
        from hfcache.storage_job_scope import (  # noqa: PLC0415
            capture_job_storage_scope,
            library_job_target,
        )

        if isinstance(request, TargetVerificationSubmission):
            policy = self.library.policy()
            scope = capture_job_storage_scope(
                self.index, target_id=request.target_id, require_bound=True
            )
            return TargetVerificationIntent(
                schema_version=2,
                namespace="jobs-v2",
                command="verify",
                request=request,
                target_id=scope.target_id,
                archive_id=scope.archive_id,
                storage_spec_version=scope.spec_version,
                storage_snapshot_digest=scope.snapshot_digest,
                authority_digest=self.library.bootstrap_digest,
                policy_version=policy.version,
                policy=policy.policy,
            )
        capture = self.library.capture(request.selectors, maximum=MAX_JOB_ITEMS, target_aware=True)
        target = library_job_target(self.index, capture.entries)
        scope = capture_job_storage_scope(self.index, target_id=target, require_bound=True)
        if isinstance(request, GuardedTargetJobSubmission):
            versions = {entry.repository.selector: entry.version for entry in capture.entries}
            if (target, scope.archive_id, scope.spec_version, scope.snapshot_digest) != (
                request.expected_target_id,
                request.expected_archive_id,
                request.expected_spec_version,
                request.expected_spec_digest,
            ) or any(
                versions.get(entry.selector) != entry.version for entry in request.expected_entries
            ):
                raise _snapshot_conflict()
            request = TargetJobSubmission(
                schema_version=2, namespace="jobs-v2", selectors=request.selectors
            )
        return TargetLibraryIntent(
            schema_version=2,
            namespace="jobs-v2",
            command="sync" if command is JobCommand.SYNC else "plan",
            request=request,
            target_id=scope.target_id,
            archive_id=scope.archive_id,
            storage_spec_version=scope.spec_version,
            storage_snapshot_digest=scope.snapshot_digest,
            authority_digest=self.library.bootstrap_digest,
            policy_version=capture.policy.version,
            policy=capture.policy.policy,
            entries=capture.entries,
            managed_repositories=capture.managed_repositories,
        )

    def _capture_intent(
        self,
        command: JobCommand,
        request: JobRequest,
    ) -> StoredJobIntent:
        try:
            if isinstance(request, (TargetJobSubmission, TargetVerificationSubmission)):
                return self._capture_target_intent(command, request)
            if isinstance(request, JobVerificationSubmission):
                policy = self.library.policy()
                return FrozenVerificationIntent(
                    schema_version=1,
                    namespace="jobs-v1",
                    command="verify",
                    request=request,
                    target_id="default",
                    archive_id=self.library.bootstrap.storage.archive_id,
                    authority_digest=self.library.bootstrap_digest,
                    policy_version=policy.version,
                    policy=policy.policy,
                )
            capture = self.library.capture(request.selectors, maximum=MAX_JOB_ITEMS)
            if isinstance(request, GuardedJobSubmission):
                versions = {entry.repository.selector: entry.version for entry in capture.entries}
                if (
                    request.expected_policy_version is not None
                    and request.expected_policy_version != capture.policy.version
                ) or any(
                    versions.get(entry.selector) != entry.version
                    for entry in request.expected_entries
                ):
                    raise _snapshot_conflict()
                request = JobSubmission(
                    schema_version=1, namespace="jobs-v1", selectors=request.selectors
                )
            intent = FrozenLibraryIntent(
                schema_version=1,
                namespace="jobs-v1",
                command="sync" if command is JobCommand.SYNC else "plan",
                request=request,
                target_id="default",
                archive_id=capture.archive_id,
                authority_digest=self.library.bootstrap_digest,
                policy_version=capture.policy.version,
                policy=capture.policy.policy,
                entries=capture.entries,
                managed_repositories=capture.managed_repositories,
            )
            return FrozenLibraryIntent.model_validate_json(intent.model_dump_json())
        except ValidationError, ValueError, TypeError:
            raise _unsafe() from None

    def _commit(  # noqa: PLR0912, PLR0913, PLR0915 - keep sealed atomic admission in one unit
        self,
        *,
        command: JobCommand,
        request: JobRequest,
        intent: StoredJobIntent,
        specification: str,
        principal: Principal,
        key: str,
        digest: str,
        requested: str,
        scheduled: ScheduledAdmission | None = None,
        retry: RetryAdmission | None = None,
    ) -> Admission | None:
        if scheduled is not None and retry is not None:
            raise _unsafe()
        job_id, now = new_run_id(), datetime.now(UTC)
        timestamp = format_timestamp(now)
        owner = principal_values(principal)
        intent_body = intent.model_dump(mode="json")
        intent_digest = specification_digest(intent_body)
        item_count = len(intent.entries) if command is JobCommand.SYNC else 0
        size = len(specification.encode())
        extra_bytes = (
            _WORKER_ROW_BYTES * (len(retry.items) + 2)
            if retry is not None
            else (_WORKER_ROW_BYTES if scheduled is not None else 0)
        )
        final_binding_bytes = _BINDING_BYTES + (
            _WORKER_ROW_BYTES if retry is not None or scheduled is not None else 0
        )
        reserved = (
            size
            + self.limits.max_result_bytes
            + self.limits.max_event_bytes
            + _SUMMARY_BYTES
            + _HEADER_BYTES
        )
        captured: tuple[SQLValue, ...] = (
            intent.authority_digest,
            intent.policy_version,
            self.library.bootstrap.storage.archive_id,
        )
        capture_sql = _POLICY_CAPTURE
        if isinstance(intent, (FrozenLibraryIntent, TargetLibraryIntent)):
            capture_sql = _CAPTURE
            captured += (
                _json([entry.model_dump(mode="json") for entry in intent.entries]),
                int(not intent.request.selectors),
                len(intent.entries),
                _json(intent.managed_repositories),
            )
        if scheduled is not None:
            from hfcache.job_admission_sql import schedule_capture  # noqa: PLC0415

            predicate, parameters = schedule_capture(scheduled, principal)
            capture_sql += " AND " + predicate
            captured += parameters
        if retry is not None:
            from hfcache.job_admission_sql import retry_capture  # noqa: PLC0415

            capture_sql, captured = retry_capture(
                retry,
                principal,
                intent.authority_digest,
                intent.archive_id,
                negotiated=intent.namespace == "jobs-v2",
            )
        # Schema1 request/intent bytes stay original-target pinned. The native
        # schema14 insertion trigger seals an exact immutable storage sidecar
        # in this same transaction, before admission can be acknowledged.
        with self.index.snapshot() as snapshot:
            storage_owned = has_job_storage(snapshot)
            provider_owned = has_storage_provider(snapshot)
            absences = has_realization_absences(snapshot)
            scoped = has_scoped_jobs(snapshot)
            capacity = has_capacity_jobs(snapshot)
        if capacity:
            extra_bytes += FAIR_JOB_BYTES
        storage_capture = None
        coalesce_sql = _COALESCE
        usage_sql = job_usage_sql(
            storage_owned=storage_owned,
            provider_owned=provider_owned,
            absences=absences,
            scoped=scoped,
            capacity=capacity,
        )
        if storage_owned:
            from hfcache.storage_job_scope import (  # noqa: PLC0415 - historical schema12 seam
                capture_job_storage_scope,
            )

            storage_capture = capture_job_storage_scope(
                self.index,
                retry_source_job_id=None if retry is None else retry.source_job_id,
                target_id=intent.target_id,
                require_bound=intent.namespace == "jobs-v2",
            )
            if (
                storage_capture.target_id != intent.target_id
                or storage_capture.archive_id != intent.archive_id
            ):
                raise _unsafe()
            if isinstance(intent, (TargetLibraryIntent, TargetVerificationIntent)) and (
                storage_capture.spec_version != intent.storage_spec_version
                or storage_capture.snapshot_digest != intent.storage_snapshot_digest
            ):
                raise _snapshot_conflict()
            capture_sql += " AND (" + storage_capture.guard_sql + ")"
            captured += storage_capture.guard_parameters
            extra_bytes += storage_capture.byte_count
            coalesce_sql = _COALESCE.replace(
                " ORDER BY j.job_number LIMIT 1",
                " AND j.retry_source_job_id IS NULL "
                "AND EXISTS(SELECT 1 FROM job_storage_scopes scope "
                "WHERE scope.job_id=j.job_id AND scope.snapshot_digest=?) "
                "ORDER BY j.job_number LIMIT 1",
            )
        coalesce = (
            int(retry is None),
            *owner,
            command.value,
            intent_digest,
            intent.schema_version,
            specification,
        )
        if storage_capture is not None:
            coalesce += (storage_capture.snapshot_digest,)
        binding = (*owner, digest)
        event = JobEvent(
            schema_version=1,
            job_id=job_id,
            sequence=1,
            kind="admitted",
            at=now,
            data=AdmissionEventData(
                command=command,
                item_count=item_count,
                selected_repositories=len(intent.entries),
                policy_version=intent.policy_version,
            ),
        )
        event_body = event.model_dump(mode="json")
        event_json = _json(event_body)
        if len(event_json.encode()) > self.limits.max_event_bytes:
            raise _capacity()
        missing_binding = "NOT EXISTS(SELECT 1 FROM job_bindings b WHERE " + _BINDING + ")"
        new_job = "EXISTS(SELECT 1 FROM jobs WHERE job_id=? AND admission_sealed=0)"
        retry_column = ",retry_source_job_id" if retry is not None else ""
        retry_value = ",?" if retry is not None else ""
        action_capacity = (
            " AND (SELECT COUNT(*) FROM job_action_bindings)<?" if retry is not None else ""
        )
        pin = (
            "(SELECT commit_sha FROM job_retry_items source "
            "WHERE source.job_id=? AND source.ordinal=e.key)"
            if retry is not None
            else "NULL"
        )
        units = (
            Statement(
                "INSERT INTO jobs(job_id,command,state,principal_method,principal_class,"
                "principal_subject,authority_digest,target_id,policy_version,intent_digest,"
                "created_at,item_count,specification_bytes,reserved_bytes"
                + retry_column
                + ") SELECT ?,?,'queued',?,?,?,?,?,?,?,?,?,?,?"
                + retry_value
                + " WHERE "
                + missing_binding
                + " AND NOT EXISTS("
                + coalesce_sql
                + ") AND "
                + capture_sql
                + f" AND (SELECT COUNT(*) FROM jobs WHERE state NOT IN {_TERMINAL})<?"
                " AND (SELECT COUNT(*) FROM jobs)<? AND (SELECT COUNT(*) FROM job_bindings)<?"
                + " AND "
                + usage_sql
                + "+?+?+?+?<=? AND NOT EXISTS(SELECT 1 FROM jobs WHERE job_id=?)"
                + action_capacity
                + " RETURNING 'created',job_id",
                (
                    job_id,
                    command.value,
                    *owner,
                    intent.authority_digest,
                    intent.target_id,
                    intent.policy_version,
                    intent_digest,
                    timestamp,
                    item_count,
                    size,
                    reserved,
                    *((retry.source_job_id,) if retry is not None else ()),
                    *binding,
                    *coalesce,
                    *captured,
                    self.limits.max_pending,
                    self.limits.max_jobs,
                    self.limits.max_bindings,
                    reserved + extra_bytes,
                    _BINDING_BYTES,
                    len(event_json.encode("utf-8")),
                    _WORKER_ROW_BYTES,
                    self.limits.max_bytes,
                    job_id,
                    *((self.limits.max_bindings,) if retry is not None else ()),
                ),
            ),
            Statement(
                "INSERT INTO job_specifications(job_id,command,intent_digest,"
                "schema_version,specification) "
                "SELECT ?,?,?,?,? WHERE " + new_job,
                (
                    job_id,
                    command.value,
                    intent_digest,
                    intent.schema_version,
                    specification,
                    job_id,
                ),
            ),
            Statement(
                "INSERT INTO job_items(job_id,ordinal,repository_key,configuration_version,"
                "desired_revision,state,commit_sha) SELECT ?,e.key,r.repository_key,"
                "e.value->>'version',e.value->>'$.repository.revision','queued',"
                + pin
                + " FROM json_each(?) e "
                "JOIN repositories r ON r.repository_type=e.value->>'$.repository.type' "
                "AND r.repository_id=e.value->>'$.repository.id' "
                "WHERE ?='sync' AND " + new_job,
                (
                    job_id,
                    *((job_id,) if retry is not None else ()),
                    _json([entry.model_dump(mode="json") for entry in intent.entries]),
                    command.value,
                    job_id,
                ),
            ),
            Statement(
                "INSERT INTO job_bindings(principal_method,principal_class,principal_subject,"
                "key_digest,request_digest,command,job_id,created_at,namespace) "
                "SELECT ?,?,?,?,?,?,COALESCE((SELECT job_id FROM jobs WHERE job_id=? "
                "AND admission_sealed=0),("
                + coalesce_sql
                + ")),?,'jobs-v1' WHERE "
                + missing_binding
                + " AND "
                + capture_sql
                + " AND (SELECT COUNT(*) FROM job_bindings)<? AND "
                + usage_sql
                + "+?<=?"
                + " AND ("
                + new_job
                + " OR EXISTS("
                + coalesce_sql
                + ")) RETURNING 'bound',job_id",
                (
                    *owner,
                    digest,
                    requested,
                    command.value,
                    job_id,
                    *coalesce,
                    timestamp,
                    *binding,
                    *captured,
                    self.limits.max_bindings,
                    final_binding_bytes,
                    self.limits.max_bytes,
                    job_id,
                    *coalesce,
                ),
            ),
            Statement(
                "INSERT INTO job_events(job_id,sequence,schema_version,kind,occurred_at,event) "
                "SELECT ?,1,1,'admitted',?,? WHERE " + new_job,
                (job_id, timestamp, event_json, job_id),
            ),
            Statement(
                "SELECT 'observed',b.request_digest,"
                + _HEADER
                + " FROM job_bindings b JOIN jobs j USING(job_id) WHERE "
                + _BINDING
                + " AND j.admission_sealed=1",
                binding,
            ),
            Statement(
                "SELECT 'status',(" + capture_sql + "),EXISTS(SELECT 1 FROM jobs WHERE job_id=?)",
                (*captured, job_id),
            ),
        )
        if retry is not None:
            from hfcache.job_admission_sql import (  # noqa: PLC0415
                retry_action_units,
                retry_source_units,
            )

            actions = retry_action_units(retry, principal, job_id, timestamp, digest)
            units = (
                *units[:2],
                *retry_source_units(retry, job_id, timestamp),
                *units[2:4],
                *actions[:1],
                units[4],
                *actions[1:],
                *units[5:],
            )
        if scheduled is not None:
            from hfcache.job_admission_sql import scheduled_decision_units  # noqa: PLC0415

            units = (
                *units[:5],
                *scheduled_decision_units(
                    scheduled,
                    principal,
                    key_digest=digest,
                    request_digest=requested,
                    intent_digest=intent_digest,
                    specification=specification,
                ),
                *units[5:],
            )
        payload = (
            key,
            request.model_dump(mode="json"),
            intent_body,
            event_body,
            None if storage_capture is None else storage_capture.snapshot_json,
            [statement.parameters for statement in units],
        )
        rows = self.index.submit(units, guard=lambda: nonsecret_guard(payload)).result()
        observed = [row for row in rows if row[0] == "observed"]
        if observed:
            if len(observed) != 1 or observed[0][1] != requested:
                raise _conflict()
            header = _header(observed[0][2:])
            if retry is not None and ("retried", header.job_id) not in rows:
                raise _unsafe()
            if scheduled is not None and ("scheduled", header.job_id) not in rows:
                raise _unsafe()
            created = any(row == ("created", header.job_id) for row in rows)
            coalesced = not created and any(row == ("bound", header.job_id) for row in rows)
            return Admission(header, created=created, coalesced=coalesced)
        status = [row for row in rows if row[0] == "status"]
        if len(status) != 1:
            raise _unsafe()
        if not status[0][1]:
            raise _snapshot_conflict()
        if status[0][2]:
            return None
        raise _capacity()

    def _job_row(self, snapshot: ReadSnapshot, job_id: str) -> SQLRow:
        rows = snapshot.query(
            "SELECT " + _HEADER + " FROM jobs j WHERE j.job_id=? AND j.admission_sealed=1",
            (_identifier(job_id),),
        )
        if not rows:
            raise _missing(view=snapshot)
        return rows[0]

    def _read_detail(
        self, snapshot: ReadSnapshot, job_id: str
    ) -> tuple[SQLRow, tuple[SQLRow, ...], tuple[SQLRow, ...]]:
        header_row = self._job_row(snapshot, job_id)
        specifications = snapshot.query(
            "SELECT schema_version,command,intent_digest,specification FROM job_specifications "
            "WHERE job_id=?",
            (job_id,),
        )
        rows = snapshot.query(
            "SELECT i.ordinal,r.repository_type,r.repository_id,i.configuration_version,"
            "i.desired_revision,i.state,i.commit_sha FROM job_items i JOIN repositories r "
            "USING(repository_key) WHERE i.job_id=? ORDER BY i.ordinal",
            (job_id,),
        )
        return header_row, specifications, rows

    def _decode_detail(
        self, header_row: SQLRow, specifications: tuple[SQLRow, ...], rows: tuple[SQLRow, ...]
    ) -> StoredJobDetail:
        header = _header(header_row)
        try:
            if len(specifications) != 1:
                raise _unsafe()
            spec = specifications[0]
            intent = _INTENT.validate_json(spec[3])
            if (
                spec[:3] != (intent.schema_version, header.command.value, header.intent_digest)
                or specification_digest(intent.model_dump(mode="json")) != header.intent_digest
                or (
                    intent.namespace == "jobs-v1"
                    and intent.archive_id != self.library.bootstrap.storage.archive_id
                )
                or intent.authority_digest != self.library.bootstrap_digest
            ):
                raise _unsafe()
            if isinstance(intent, (TargetLibraryIntent, TargetVerificationIntent)):
                from hfcache.storage_job_scope import job_storage_scope_view  # noqa: PLC0415

                scope = job_storage_scope_view(self.index, header.job_id)
                if not scope.bound or (
                    scope.target_id,
                    scope.archive_id,
                    scope.spec_version,
                    scope.snapshot_digest,
                ) != (
                    intent.target_id,
                    intent.archive_id,
                    intent.storage_spec_version,
                    intent.storage_snapshot_digest,
                ):
                    raise _unsafe()
            items = []
            for row in rows:
                entry = intent.entries[row[0]]
                if row[1:5] != (*entry.repository.key, entry.version, entry.repository.revision):
                    raise _unsafe()
                items.append(
                    JobItem(
                        ordinal=row[0],
                        configuration=entry,
                        state=ItemState(row[5]),
                        commit_sha=row[6],
                    )
                )
            if isinstance(intent, (TargetLibraryIntent, TargetVerificationIntent)):
                return TargetJobDetail(job=header, intent=intent, items=tuple(items))
            return JobDetail(job=header, intent=intent, items=tuple(items))
        except ValidationError, ValueError, TypeError, IndexError:
            raise _unsafe() from None

    def get(self, job_id: str) -> StoredJobDetail:
        with self.index.snapshot() as snapshot:
            detail_rows = self._read_detail(snapshot, job_id)
        return self._decode_detail(*detail_rows)

    def require_legacy_job(self, job_id: str) -> None:
        """A legacy representation is available only for an original-format job."""
        with self.index.snapshot() as view:
            rows = view.query(
                "SELECT s.schema_version FROM jobs j JOIN job_specifications s USING(job_id) "
                "WHERE j.job_id=? AND j.admission_sealed=1",
                (_identifier(job_id),),
            )
            if not rows:
                raise _missing(view=view)
        if rows != ((1,),):
            raise RequestError(
                code="HFAPI007", status_code=409, message="Use the target-aware job resource"
            )

    def list(
        self, *, limit: int = 100, after: str | None = None, legacy_only: bool = False
    ) -> JobPage:
        from hfcache.database_restore import (  # noqa: PLC0415 - existing snapshot, no nested lease
            assert_complete_restored_authority_view,
        )

        if type(limit) is not int or not 1 <= limit <= MAX_JOB_ITEMS:
            raise RequestError(code="HFAPI006", status_code=422)
        with self.index.snapshot() as snapshot:
            assert_complete_restored_authority_view(snapshot)
            number = None
            scope = (
                " AND EXISTS(SELECT 1 FROM job_specifications s WHERE s.job_id=j.job_id "
                "AND s.schema_version=1)"
                if legacy_only
                else ""
            )
            if after is not None:
                anchors = snapshot.query(
                    "SELECT j.job_number FROM jobs j WHERE j.job_id=? AND j.admission_sealed=1"
                    + scope,
                    (_identifier(after),),
                )
                if not anchors:
                    raise _snapshot_conflict()
                number = anchors[0][0]
            rows = snapshot.query(
                "SELECT "
                + _HEADER
                + " FROM jobs j WHERE j.admission_sealed=1 "
                + scope
                + " AND (? IS NULL OR j.job_number<?) ORDER BY j.job_number DESC LIMIT ?",
                (number, number, limit + 1),
            )
        jobs = tuple(_header(row) for row in rows[:limit])
        return JobPage(jobs=jobs, next_cursor=jobs[-1].job_id if len(rows) > limit else None)

    def history(self, job_id: str) -> JobHistory:
        with self.index.snapshot() as snapshot:
            header_row = self._job_row(snapshot, job_id)
            rows = snapshot.query(
                "SELECT event FROM job_events WHERE job_id=? ORDER BY sequence DESC LIMIT ?",
                (job_id, MAX_JOB_EVENTS_PAGE),
            )
        header = _header(header_row)
        try:
            events = tuple(JobEvent.model_validate_json(row[0]) for row in reversed(rows))
            return JobHistory(
                job_id=header.job_id,
                events=events,
                expired=header.history_expired,
                summary=header.terminal,
            )
        except ValidationError, ValueError, TypeError:
            raise _unsafe() from None

    @property
    def observations(self) -> JobObservations:
        from hfcache.job_observation import JobObservations  # noqa: PLC0415 - shared write owner

        return JobObservations(self)

    def progress_snapshot(self, job_id: str) -> JobProgressSnapshot:
        return self.observations.snapshot(job_id)

    def events_after(
        self,
        job_id: str,
        *,
        after: int = 0,
        limit: int = MAX_JOB_EVENTS_PAGE,
        epoch: str | None = None,
    ) -> JobEventPage:
        return self.observations.events(job_id, after=after, limit=limit, epoch=epoch)

    def result(self, job_id: str) -> StoredJobResult:
        return self.observations.result(job_id)

    def outcome(self, job_id: str) -> JobAggregateOutcome:
        return self.observations.outcome(job_id)

    def attempt_result(self, job_id: str, attempt_id: str) -> StoredJobResult:
        return self.observations.attempt_result(job_id, attempt_id)

    def cancel(
        self,
        request: JobCancellationSubmission,
        principal: Principal,
        key: str,
        *,
        legacy_only: bool = False,
    ) -> JobCancellationAcceptance:
        from hfcache.job_actions import JobActions  # noqa: PLC0415 - DAO forwarding cycle

        return JobActions(self).cancel(request, principal, key, legacy_only=legacy_only)

    def retry_failed(
        self,
        request: JobRetrySubmission,
        principal: Principal,
        key: str,
        *,
        legacy_only: bool = False,
        target_execution_available: Callable[[JobCommand], bool] | None = None,
    ) -> Admission:
        from hfcache.job_actions import JobActions  # noqa: PLC0415 - DAO forwarding cycle

        return JobActions(self).retry_failed(
            request,
            principal,
            key,
            target_execution_available=target_execution_available,
            legacy_only=legacy_only,
        )

    @overload
    def action_lookup(
        self, action: Literal["cancel"], principal: Principal, key: str
    ) -> JobCancellationAcceptance: ...

    @overload
    def action_lookup(
        self, action: Literal["retry"], principal: Principal, key: str
    ) -> Admission: ...

    def action_lookup(
        self, action: Literal["cancel", "retry"], principal: Principal, key: str
    ) -> JobCancellationAcceptance | Admission:
        from hfcache.job_actions import JobActions  # noqa: PLC0415 - DAO forwarding cycle

        return JobActions(self).lookup(action, principal, key)

    def expire_history(self, *, now: datetime | None = None) -> int:
        return self.observations.expire_history(now)
