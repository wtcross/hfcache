"""Atomic principal-scoped actions on existing durable jobs (INV-025)."""

# SQL structure is fixed; all external data is passed as bound parameters.
# ruff: noqa: S608

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from pydantic import ValidationError

from hfcache.api.auth import Capability, require_capability
from hfcache.errors import HfcacheError, OperationError, RequestError
from hfcache.identity import new_run_id
from hfcache.job_action_models import (
    JobCancellationAcceptance,
    JobCancellationSubmission,
    JobRetrySubmission,
)
from hfcache.job_admission import RetryAdmission, RetryItemSource
from hfcache.job_contract import ItemState
from hfcache.job_identity import JobCommand, key_digest, principal_values
from hfcache.job_models import (
    FrozenLibraryIntent,
    JobEvent,
    JobTerminalSummary,
    TargetLibraryIntent,
)
from hfcache.job_state import (
    _BINDING_BYTES,
    _HEADER,
    _HEADER_WIDTH,
    _capacity,
    _conflict,
    _header,
    _identifier,
    _json,
    _missing,
    _unsafe,
    selected_job_usage_sql,
)
from hfcache.library_state import nonsecret_guard
from hfcache.models import format_timestamp
from hfcache.read_database import Statement

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.api.auth import Principal
    from hfcache.job_models import JobHeader
    from hfcache.job_state import Admission, JobState

Action = Literal["cancel", "retry"]
_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
_ACTION_IDENTITY = (
    "principal_method=? AND principal_class=? AND principal_subject=? AND action=? AND key_digest=?"
)


@dataclass(frozen=True, slots=True)
class _Binding:
    action_id: str
    request_digest: str
    job_id: str
    result_job_id: str | None


@dataclass(frozen=True, slots=True)
class _RetrySource:
    intent: FrozenLibraryIntent | TargetLibraryIntent
    original_specification: str
    source_intent_digest: str
    items: tuple[RetryItemSource, ...]


def action_request_digest(action: Action, body: object) -> str:
    return hashlib.sha256(
        b"hfcache\0job-action\0request\0v1\0" + _json({"action": action, "request": body}).encode()
    ).hexdigest()


class JobActions:
    def __init__(self, jobs: JobState) -> None:
        self.jobs, self.index = jobs, jobs.index
        # Cache schema choice, never current usage; the SQL owner cannot upgrade
        # beneath a live service (INV-025/026).
        with self.index.snapshot() as view:
            self._usage_sql = selected_job_usage_sql(view)

    def _binding(self, action: Action, principal: Principal, digest: str) -> _Binding | None:
        with self.index.snapshot() as view:
            rows = view.query(
                "SELECT action_id,request_digest,job_id,result_job_id FROM job_action_bindings "
                "WHERE " + _ACTION_IDENTITY,
                (*principal_values(principal), action, digest),
            )
        if not rows:
            return None
        if len(rows) != 1 or any(not isinstance(value, str) for value in rows[0][:3]):
            raise _unsafe()
        action_id, requested, job_id, result_job_id = rows[0]
        if not (
            isinstance(action_id, str)
            and isinstance(requested, str)
            and isinstance(job_id, str)
            and (result_job_id is None or isinstance(result_job_id, str))
        ):
            raise _unsafe()
        return _Binding(action_id, requested, job_id, result_job_id)

    def _job_header(self, job_id: str) -> JobHeader:
        with self.index.snapshot() as view:
            rows = view.query(
                "SELECT " + _HEADER + " FROM jobs j WHERE job_id=? AND admission_sealed=1",
                (job_id,),
            )
        if not rows:
            raise _missing(self.index)
        if len(rows) != 1:
            raise _unsafe()
        return _header(rows[0])

    def lookup(
        self, action: Action, principal: Principal, key: str
    ) -> JobCancellationAcceptance | Admission:
        require_capability(principal, Capability.READ)
        if action not in {"cancel", "retry"}:
            raise RequestError(code="HFAPI006", status_code=422)
        found = self._binding(action, principal, key_digest(principal, key))
        if found is None:
            raise _missing(self.index)
        if action == "cancel":
            if found.result_job_id is not None:
                raise _unsafe()
            return JobCancellationAcceptance(
                schema_version=1, action_id=found.action_id, job=self._job_header(found.job_id)
            )
        if found.result_job_id is None:
            raise _unsafe()
        from hfcache.job_state import Admission  # noqa: PLC0415 - DAO forwarding cycle

        return Admission(self._job_header(found.result_job_id), created=False, coalesced=False)

    def cancel(
        self,
        request: JobCancellationSubmission,
        principal: Principal,
        key: str,
        *,
        legacy_only: bool = False,
    ) -> JobCancellationAcceptance:
        require_capability(principal, Capability.WRITE)
        try:
            request = JobCancellationSubmission.model_validate_json(request.model_dump_json())
        except ValidationError, ValueError, TypeError, AttributeError:
            raise RequestError(code="HFAPI006", status_code=422) from None
        digest = key_digest(principal, key)
        body = request.model_dump(mode="json")
        requested = action_request_digest("cancel", body)
        found = self._binding("cancel", principal, digest)
        if found is not None and found.request_digest != requested:
            raise _conflict()
        if legacy_only:
            self.jobs.require_legacy_job(request.job_id)
        if found is not None:
            result = self.lookup("cancel", principal, key)
            if not isinstance(result, JobCancellationAcceptance):
                raise _unsafe()
            return result
        with nonsecret_guard((key, body)):
            pass
        job_id = _identifier(request.job_id)
        for _ in range(3):
            try:
                self._cancel_once(job_id, principal, key, digest, requested)
            except HfcacheError:
                if found := self._binding("cancel", principal, digest):
                    if found.request_digest != requested:
                        raise _conflict() from None
                else:
                    raise
            if found := self._binding("cancel", principal, digest):
                if found.request_digest != requested:
                    raise _conflict()
                return JobCancellationAcceptance(
                    schema_version=1, action_id=found.action_id, job=self._job_header(found.job_id)
                )
        raise OperationError(code="HFAPI009", status_code=503)

    def retry_failed(
        self,
        request: JobRetrySubmission,
        principal: Principal,
        key: str,
        *,
        legacy_only: bool = False,
        target_execution_available: Callable[[JobCommand], bool] | None = None,
    ) -> Admission:
        """Derive a new failed-item job from saved history, never current heads."""
        require_capability(principal, Capability.WRITE)
        try:
            request = JobRetrySubmission.model_validate_json(request.model_dump_json())
        except ValidationError, ValueError, TypeError, AttributeError:
            raise RequestError(code="HFAPI006", status_code=422) from None
        digest = key_digest(principal, key)
        body = request.model_dump(mode="json")
        requested = action_request_digest("retry", body)
        found = self._binding("retry", principal, digest)
        if found is not None and found.request_digest != requested:
            raise _conflict()
        if legacy_only:
            self.jobs.require_legacy_job(request.source_job_id)
        if found is not None:
            result = self.lookup("retry", principal, key)
            from hfcache.job_state import Admission  # noqa: PLC0415 - DAO forwarding cycle

            if not isinstance(result, Admission):
                raise _unsafe()
            return result
        with nonsecret_guard((key, body)):
            pass
        source = self._retry_source(request.source_job_id)
        child_intent = source.intent
        child_request = child_intent.request
        specification = _json(child_intent.model_dump(mode="json"))
        capture = RetryAdmission(
            action_id=new_run_id(),
            source_job_id=request.source_job_id,
            source_intent_digest=source.source_intent_digest,
            source_specification=source.original_specification,
            action_key_digest=digest,
            action_request_digest=requested,
            items=source.items,
        )
        # This domain cannot be claimed by a caller's ordinary Sync key or by
        # a cancellation key, while matching retry requests observe one child.
        internal_digest = hashlib.sha256(
            b"hfcache\0retry-admission\0v1\0" + digest.encode("ascii")
        ).hexdigest()
        try:
            if isinstance(child_intent, TargetLibraryIntent):
                self.jobs.require_target_executor(JobCommand.SYNC, target_execution_available)
            for _ in range(3):
                admitted = self.jobs._commit(  # noqa: SLF001 - shared owned atomic builder
                    command=JobCommand.SYNC,
                    request=child_request,
                    intent=child_intent,
                    specification=specification,
                    principal=principal,
                    key=key,
                    digest=internal_digest,
                    requested=requested,
                    retry=capture,
                )
                if admitted is not None:
                    return admitted
            raise OperationError(code="HFAPI009", status_code=503)
        except HfcacheError:
            if found := self._binding("retry", principal, digest):
                if found.request_digest != requested:
                    raise _conflict() from None
                if found.result_job_id is None:
                    raise _unsafe() from None
                from hfcache.job_state import Admission  # noqa: PLC0415 - DAO forwarding cycle

                return Admission(
                    self._job_header(found.result_job_id), created=False, coalesced=False
                )
            raise

    def _retry_source(self, source_job_id: str) -> _RetrySource:
        source = self.jobs.get(source_job_id)
        if source.job.state.value != "failed" or not isinstance(
            source.intent, (FrozenLibraryIntent, TargetLibraryIntent)
        ):
            raise RequestError(
                code="HFAPI015", status_code=409, message="Job has no safe failed-item retry"
            )
        if source.intent.command != "sync":
            raise RequestError(
                code="HFAPI015", status_code=409, message="Job has no safe failed-item retry"
            )
        outcome = self.jobs.outcome(source.job.job_id)
        if (
            outcome.job_id != source.job.job_id
            or outcome.command is not JobCommand.SYNC
            or outcome.state != source.job.state
            or len(outcome.items) != len(source.items)
        ):
            raise _unsafe()
        selected = tuple(item for item in source.items if item.state is ItemState.FAILED)
        if not selected or any(
            item.commit_sha is None
            or outcome.items[item.ordinal].state is not ItemState.FAILED
            or outcome.items[item.ordinal].commit_sha != item.commit_sha
            or outcome.items[item.ordinal].source != "original_attempt"
            or outcome.items[item.ordinal].evidence_digest is None
            for item in selected
        ):
            raise RequestError(
                code="HFAPI015",
                status_code=409,
                message="Failed items lack proven original outcomes and resolved revisions",
            )
        with self.index.snapshot() as view:
            specifications = view.query(
                "SELECT specification FROM job_specifications WHERE job_id=?",
                (source.job.job_id,),
            )
            rows = view.query(
                "SELECT ordinal,repository_key,configuration_version,commit_sha FROM job_items "
                "WHERE job_id=? ORDER BY ordinal",
                (source.job.job_id,),
            )
        if len(specifications) != 1 or not isinstance(specifications[0][0], str):
            raise _unsafe()
        original = specifications[0][0]
        if original != _json(source.intent.model_dump(mode="json")) or len(rows) != len(
            source.items
        ):
            raise _unsafe()
        try:
            originals = tuple(
                RetryItemSource(
                    source_ordinal=item.ordinal,
                    repository_key=rows[item.ordinal][1],
                    configuration_version=rows[item.ordinal][2],
                    commit_sha=rows[item.ordinal][3],
                )
                for item in selected
            )
        except ValueError, TypeError, IndexError:
            raise _unsafe() from None
        child_body = source.intent.model_dump(mode="json")
        child_body["request"]["selectors"] = [
            item.configuration.repository.selector for item in selected
        ]
        child_body["entries"] = [item.configuration.model_dump(mode="json") for item in selected]
        child_intent = type(source.intent).model_validate_json(_json(child_body))
        specification = _json(child_intent.model_dump(mode="json"))
        if len(specification.encode()) > self.jobs.limits.max_specification_bytes:
            raise RequestError(code="HFAPI006", status_code=413)
        return _RetrySource(child_intent, original, source.job.intent_digest, originals)

    def _cancel_once(
        self, job_id: str, principal: Principal, key: str, digest: str, requested: str
    ) -> None:
        with self.index.snapshot() as view:
            rows = view.query(
                "SELECT " + _HEADER + ",j.state_version,j.cancellation_requested "
                "FROM jobs j WHERE job_id=? AND admission_sealed=1",
                (job_id,),
            )
        if not rows:
            raise _missing(self.index)
        if len(rows) != 1:
            raise _unsafe()
        header = _header(rows[0][:_HEADER_WIDTH])
        state_version, latched = rows[0][_HEADER_WIDTH:]
        if type(state_version) is not int or state_version < 1 or latched not in {0, 1}:
            raise _unsafe()
        action_id, now = new_run_id(), datetime.now(UTC)
        timestamp = format_timestamp(now)
        event_json = None
        terminal = header.state.value in _TERMINAL
        if not terminal and not latched:
            event_json = JobEvent.model_validate_json(
                _json(
                    {
                        "schema_version": 1,
                        "job_id": job_id,
                        "sequence": header.event_sequence + 1,
                        "kind": "cancellation",
                        "at": timestamp,
                        "data": {
                            "action_id": action_id,
                            "state": "cancelled"
                            if header.state.value == "queued"
                            else "cancel_requested",
                        },
                    }
                )
            ).model_dump_json()
            if len(event_json.encode()) > self.jobs.limits.max_event_bytes:
                raise _capacity()
        owner = principal_values(principal)
        source = (
            "j.job_id=? AND j.admission_sealed=1 AND j.state=? AND j.state_version=? "
            "AND j.event_sequence=? AND j.cancellation_requested=?"
        )
        captured = (job_id, header.state.value, state_version, header.event_sequence, latched)
        accepted = "EXISTS(SELECT 1 FROM job_action_bindings WHERE action_id=?)"
        units: list[Statement] = [
            Statement(
                "INSERT INTO job_action_bindings(action_id,principal_method,principal_class,"
                "principal_subject,action,key_digest,request_digest,job_id,result_job_id,"
                "created_at) "
                "SELECT ?,?,?,?,'cancel',?,?,?,NULL,? WHERE EXISTS(SELECT 1 FROM jobs j WHERE "
                + source
                + ") AND NOT EXISTS(SELECT 1 FROM job_action_bindings WHERE "
                + _ACTION_IDENTITY
                + ") AND (SELECT count(*) FROM job_action_bindings)<? AND "
                + self._usage_sql
                + "+?+?<=?",
                (
                    action_id,
                    *owner,
                    digest,
                    requested,
                    job_id,
                    timestamp,
                    *captured,
                    *owner,
                    "cancel",
                    digest,
                    self.jobs.limits.max_bindings,
                    _BINDING_BYTES,
                    len(event_json.encode()) if event_json else 0,
                    self.jobs.limits.max_bytes,
                ),
            )
        ]
        if event_json is not None:
            units.append(
                Statement(
                    "UPDATE jobs SET cancellation_requested=1 WHERE job_id=? AND " + accepted,
                    (job_id, action_id),
                )
            )
            if header.state.value == "queued":
                summary = JobTerminalSummary(
                    state="cancelled",
                    completed_at=now,
                    domain_run_id=None,
                    exit_code=None,
                    result_digest=None,
                ).model_dump_json()
                units.extend(
                    (
                        Statement(
                            "UPDATE job_items SET state='cancelled' WHERE job_id=? "
                            "AND state='queued' AND " + accepted,
                            (job_id, action_id),
                        ),
                        Statement(
                            "UPDATE jobs SET state='cancelled',state_version=state_version+1,"
                            "terminal_at=?,terminal_summary=? WHERE job_id=? AND " + accepted,
                            (timestamp, summary, job_id, action_id),
                        ),
                    )
                )
            elif header.state.value == "running":
                units.append(
                    Statement(
                        "UPDATE jobs SET state='cancel_requested',state_version=state_version+1 "
                        "WHERE job_id=? AND " + accepted,
                        (job_id, action_id),
                    )
                )
            units.append(
                Statement(
                    "INSERT INTO job_events(job_id,sequence,schema_version,kind,occurred_at,event) "
                    "SELECT ?,?,1,'cancellation',?,? WHERE " + accepted,
                    (job_id, header.event_sequence + 1, timestamp, event_json, action_id),
                )
            )
            units.extend(self.jobs.observations.retention_units(event_json))
        units.append(
            Statement(
                "SELECT 'cancelled',action_id FROM job_action_bindings WHERE action_id=? "
                "UNION ALL SELECT 'changed',NULL WHERE EXISTS(SELECT 1 FROM jobs j WHERE job_id=? "
                "AND NOT (" + source + ")) UNION ALL SELECT 'capacity',NULL "
                "WHERE EXISTS(SELECT 1 FROM jobs j WHERE " + source + ") "
                "AND NOT " + accepted + " AND ((SELECT count(*) FROM job_action_bindings)>=? "
                "OR " + self._usage_sql + "+?+?>?)",
                (
                    action_id,
                    job_id,
                    *captured,
                    *captured,
                    action_id,
                    self.jobs.limits.max_bindings,
                    _BINDING_BYTES,
                    len(event_json.encode()) if event_json else 0,
                    self.jobs.limits.max_bytes,
                ),
                require_rows=True,
            )
        )
        rows = self.index.submit(
            tuple(units),
            guard=lambda: nonsecret_guard((key, [unit.parameters for unit in units])),
        ).result()
        if ("capacity", None) in rows:
            raise _capacity()
