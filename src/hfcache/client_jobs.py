"""Typed jobs-v1 reads and one-POST admission (INV-006/025, decision 168)."""

import hashlib
import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

import httpx
from pydantic import BaseModel, TypeAdapter

from hfcache.client_errors import (
    ClientConnectionError,
    ClientMetadataError,
    ClientProtocolError,
    UncertainSubmission,
)
from hfcache.client_models import ClientRead
from hfcache.errors import ExitCode, HfcacheError
from hfcache.identity import parse_run_id
from hfcache.job_action_models import (
    JobCancellationAcceptance,
    JobCancellationSubmission,
    JobRetrySubmission,
)
from hfcache.job_contract import ATTEMPT_TRANSITIONS, AttemptState
from hfcache.job_identity import specification_digest
from hfcache.job_models import (
    MAX_JOB_ITEMS,
    JobAcceptance,
    JobDetail,
    JobEvent,
    JobHeader,
    JobHistory,
    JobLookup,
    JobPage,
    JobSubmission,
    JobVerificationSubmission,
)
from hfcache.job_observation_models import JobEventCursor, JobEventPage, JobProgressSnapshot
from hfcache.job_recovery_models import JobAggregateAttempt, JobAggregateOutcome
from hfcache.job_schedule_models import (
    JobSchedule,
    JobSchedulePage,
    SaveSchedule,
    ScheduleDecisionPage,
)
from hfcache.models import ArchivePath, parse_timestamp
from hfcache.redaction import is_sanitized_json, redact_text, stable_registry
from hfcache.reporting import Envelope, RunReport, VerificationReport
from hfcache.url_paths import uri_path
from hfcache.wire_models import PlanPayload

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.client import ApiClient

_ROOT = "/api/v2/jobs"
_SUBMISSIONS = {
    "sync": _ROOT + "/syncs",
    "plan": _ROOT + "/plans",
    "verify": _ROOT + "/verifications",
}
_KEY = re.compile(r"[A-Za-z0-9._~+-]{1,128}")
_MAX_REMEMBERED = 128
_SAFE_SEQUENCE = 9007199254740991
_MAX_EVENT_PAGE = 100
_MAX_SCHEDULE_DECISIONS = 100
_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
_IDENTITY_FIELDS = (
    "command",
    "principal",
    "created_at",
    "intent_digest",
    "policy_version",
    "item_count",
)


@dataclass(frozen=True, slots=True)
class JobRead[DataT]:
    response: ClientRead
    data: DataT


@dataclass(frozen=True, slots=True)
class DurableSubmission:
    key: str
    acceptance: JobAcceptance


@dataclass(frozen=True, slots=True)
class DurableCancellation:
    key: str
    read: JobRead[JobCancellationAcceptance]


@dataclass(frozen=True, slots=True)
class JobTerminalObservation:
    """Aggregate evidence is separate from an optional exact whole-job original."""

    outcome: JobRead[JobAggregateOutcome]
    original: JobRead[Envelope] | None


@dataclass(frozen=True, slots=True)
class _Callbacks:
    snapshot: Callable[[JobProgressSnapshot], None] | None
    event: Callable[[JobEvent], None] | None
    resync: Callable[[JobEventPage], None] | None


def _retain_job(error: HfcacheError, identifier: str) -> HfcacheError:
    # A later credential registration can invalidate even a previously safe handle.
    safe = identifier if redact_text(identifier) == identifier else None
    for name, value in (("job_id", safe), ("route", _ROOT + "/" + safe if safe else None)):
        setattr(error, name, value)
    return error


def _reachable_attempt(previous: str, current: str) -> bool:
    """Observation can miss intermediate committed states, never reverse them."""
    target = AttemptState(current)
    pending, seen = [AttemptState(previous)], set()
    while pending:
        state = pending.pop()
        if state == target:
            return True
        if state not in seen:
            seen.add(state)
            pending.extend(ATTEMPT_TRANSITIONS[state] - seen)
    return False


def _key(value: str) -> str:
    if not isinstance(value, str) or _KEY.fullmatch(value) is None or redact_text(value) != value:
        raise ClientProtocolError
    return value


def _identifier(value: str) -> str:
    try:
        identity = parse_run_id(value)
    except ValueError, HfcacheError:
        raise ClientProtocolError from None
    if redact_text(identity) != identity:
        raise ClientProtocolError
    return identity


def _decode[DataT: BaseModel](model: type[DataT], value: object) -> DataT:
    # JSON mode retains strict scalar checks while accepting JSON enum strings;
    # strict=False would also admit coercions that the wire contract forbids.
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        return model.model_validate_json(encoded)
    except ValueError, TypeError, UnicodeError, RecursionError, HfcacheError:
        raise ClientProtocolError from None


class DurableJobClient:
    """Borrow one configured ApiClient; no transport or retry authority is added."""

    def __init__(self, api: ApiClient) -> None:
        # This first-party adapter borrows only the existing owner transport.
        # It never reads server policy, archive state or credential sources.
        self._exchange = api._exchange  # noqa: SLF001 - shared client transport ownership
        self._encode = api._encode_body  # noqa: SLF001 - existing pre-send byte/depth bounds
        self._url = api._url  # noqa: SLF001 - existing endpoint/path/privacy validation
        self._identity = api._identity  # noqa: SLF001 - same archive authority as legacy reads
        self._prefix = httpx.URL(api.config.url).path.rstrip("/")
        self._headers: dict[str, JobHeader] = {}
        self._snapshots: dict[str, JobProgressSnapshot] = {}
        self._rebases: dict[str, str | None] = {}
        self._cancellations: dict[str, tuple[str, str]] = {}
        self._retries: dict[str, str] = {}
        self._lineage: dict[str, str | None] = {}
        self._outcomes: dict[str, JobAggregateOutcome] = {}
        self._deadline = api.observation_deadline
        self._clock, self._sleep = api.monotonic, api.sleep
        self._poll_seconds, self._max_pages = api.config.poll_interval, api.config.max_pages

    def _remember(self, header: JobHeader) -> None:
        old = self._headers.get(header.job_id)
        if old is not None and (
            any(getattr(old, name) != getattr(header, name) for name in _IDENTITY_FIELDS)
            or header.event_sequence < old.event_sequence
            or (old.history_expired and not header.history_expired)
            or (
                old.state in _TERMINAL
                and (header.state != old.state or header.terminal != old.terminal)
            )
        ):
            raise ClientProtocolError
        self._headers[header.job_id] = header
        if len(self._headers) > _MAX_REMEMBERED:
            self._headers.pop(next(iter(self._headers)))

    def submit(
        self,
        command: Literal["sync", "plan", "verify"],
        body: JobSubmission | JobVerificationSubmission,
        *,
        key: str | None = None,
        on_key: Callable[[str], None] | None = None,
    ) -> DurableSubmission:
        if (
            not isinstance(command, str)
            or command not in _SUBMISSIONS
            or not isinstance(
                body, JobVerificationSubmission if command == "verify" else JobSubmission
            )
        ):
            raise ClientProtocolError
        route = _SUBMISSIONS[command]
        try:
            request = (
                _decode(JobVerificationSubmission, body.model_dump(mode="json", warnings="error"))
                if command == "verify"
                else _decode(JobSubmission, body.model_dump(mode="json", warnings="error"))
            )
        except ValueError, HfcacheError:
            raise ClientProtocolError from None
        return self._submit_request(route, command, request, key=key, on_key=on_key)

    def _submit_request(
        self,
        route: str,
        command: Literal["sync", "plan", "verify"],
        request: JobSubmission | JobVerificationSubmission | JobRetrySubmission,
        *,
        key: str | None,
        on_key: Callable[[str], None] | None,
    ) -> DurableSubmission:
        retained = _key(uuid4().hex if key is None else key)
        with stable_registry():
            payload = request.model_dump(mode="json")
            if not is_sanitized_json(payload):
                raise ClientProtocolError
            content = self._encode(payload)
            self._url(route)
        if on_key is not None:
            on_key(retained)
        payload, headers = self._exchange("POST", route, body=content, key=retained)
        try:
            with stable_registry():
                if not is_sanitized_json(payload):
                    raise ClientProtocolError
                accepted = _decode(JobAcceptance, payload)
                expected = self._prefix + _ROOT + "/" + accepted.job.job_id
                parse_run_id(accepted.request_id)
                if (
                    accepted.job.command.value != command
                    or accepted.job.principal.authentication_method != "bearer"
                    or (
                        command in {"sync", "verify"}
                        and accepted.job.principal.credential_class != "rest-writer"
                    )
                    or (command == "sync" and accepted.job.item_count < 1)
                    or (command in {"plan", "verify"} and accepted.job.item_count != 0)
                    or (
                        isinstance(request, JobSubmission)
                        and request.selectors
                        and command == "sync"
                        and accepted.job.item_count != len(request.selectors)
                    )
                    or ((accepted.created or accepted.coalesced) and accepted.job.state != "queued")
                    or (
                        accepted.created
                        and (accepted.job.event_sequence != 1 or accepted.job.history_expired)
                    )
                    or accepted.links.status != expected
                    or accepted.links.history != expected + "/history"
                    or headers.get_list("location") != [uri_path(expected)]
                ):
                    raise ClientProtocolError
                self._identity(accepted.archive_id)
                self._remember(accepted.job)
                if isinstance(request, JobRetrySubmission) or accepted.created:
                    self._remember_lineage(
                        accepted.job.job_id,
                        request.source_job_id if isinstance(request, JobRetrySubmission) else None,
                    )
        except ValueError, HfcacheError:
            raise UncertainSubmission(retained, route) from None
        if isinstance(request, JobRetrySubmission) and accepted.job.job_id == request.source_job_id:
            raise UncertainSubmission(retained, route)
        return DurableSubmission(retained, accepted)

    def retry_failed(
        self,
        source_job_id: str,
        *,
        key: str | None = None,
        on_key: Callable[[str], None] | None = None,
    ) -> DurableSubmission:
        request = JobRetrySubmission(
            schema_version=1, namespace="jobs-v1", source_job_id=_identifier(source_job_id)
        )
        submitted = self._submit_request(
            _ROOT + "/retries", "sync", request, key=key, on_key=on_key
        )
        try:
            self._remember_retry(submitted.key, submitted.acceptance.job)
        except ClientProtocolError:
            raise UncertainSubmission(submitted.key, _ROOT + "/retries") from None
        return submitted

    def cancel(
        self,
        job_id: str,
        *,
        key: str | None = None,
        on_key: Callable[[str], None] | None = None,
    ) -> DurableCancellation:
        identifier = _identifier(job_id)
        retained = _key(uuid4().hex if key is None else key)
        request = JobCancellationSubmission(
            schema_version=1, namespace="jobs-v1", job_id=identifier
        )
        route = _ROOT + "/cancellations"
        with stable_registry():
            payload = request.model_dump(mode="json")
            if not is_sanitized_json(payload):
                raise ClientProtocolError
            content = self._encode(payload)
            self._url(route)
        if on_key is not None:
            on_key(retained)
        payload, _ = self._exchange("POST", route, body=content, key=retained, expected_status=200)
        try:
            read = self._decode_read(payload, "jobs cancel", JobCancellationAcceptance)
            if read.data.job.job_id != identifier:
                raise ClientProtocolError
            self._remember_cancellation(retained, read.data)
        except ValueError, HfcacheError:
            raise UncertainSubmission(retained, route) from None
        return DurableCancellation(retained, read)

    def _remember_cancellation(self, key: str, value: JobCancellationAcceptance) -> None:
        identity = (value.action_id, value.job.job_id)
        previous = self._cancellations.get(key)
        if previous is not None and previous != identity:
            raise ClientProtocolError
        self._remember(value.job)
        self._cancellations[key] = identity
        if len(self._cancellations) > _MAX_REMEMBERED:
            self._cancellations.pop(next(iter(self._cancellations)))

    def cancellation_by_key(self, key: str) -> JobRead[JobCancellationAcceptance]:
        retained = _key(key)
        read = self._read(
            _ROOT + "/cancellations/keys",
            "jobs cancellation lookup",
            JobCancellationAcceptance,
            key=retained,
        )
        self._remember_cancellation(retained, read.data)
        return read

    def _remember_lineage(self, identifier: str, source: str | None) -> None:
        if identifier in self._lineage and self._lineage[identifier] != source:
            raise ClientProtocolError
        self._lineage[identifier] = source
        if len(self._lineage) > _MAX_REMEMBERED:
            self._lineage.pop(next(iter(self._lineage)))

    def _remember_retry(self, key: str, header: JobHeader) -> None:
        if (
            header.command.value != "sync"
            or header.item_count < 1
            or header.principal.authentication_method != "bearer"
            or header.principal.credential_class != "rest-writer"
            or (key in self._retries and self._retries[key] != header.job_id)
        ):
            raise ClientProtocolError
        self._remember(header)
        self._retries[key] = header.job_id
        if len(self._retries) > _MAX_REMEMBERED:
            self._retries.pop(next(iter(self._retries)))

    def retry_by_key(self, key: str) -> JobRead[JobHeader]:
        retained = _key(key)
        read = self._read(_ROOT + "/retries/keys", "jobs retry lookup", JobLookup, key=retained)
        self._remember_retry(retained, read.data.job)
        return JobRead(read.response, read.data.job)

    def _read[DataT: BaseModel](  # noqa: PLR0913 - one trusted read context, key and deadline
        self,
        path: str,
        command: str,
        model: type[DataT],
        *,
        params: dict[str, str | int] | None = None,
        key: str | None = None,
        deadline: float | None = None,
    ) -> JobRead[DataT]:
        payload, _ = self._exchange("GET", path, params=params, key=key, deadline=deadline)
        return self._decode_read(payload, command, model)

    def _decode_read[DataT: BaseModel](
        self, payload: object, command: str, model: type[DataT]
    ) -> JobRead[DataT]:
        with stable_registry():
            if not is_sanitized_json(payload):
                raise ClientProtocolError
            response = _decode(ClientRead, payload)
            if (
                response.archive_id is None
                or response.next_cursor is not None
                or response.envelope.command != command
            ):
                raise ClientProtocolError
            self._identity(response.archive_id)
            if response.envelope.exit_code != 0:
                raise ClientMetadataError(response.envelope)
            data = response.envelope.data
            result = _decode(model, data)
            return JobRead(response, result)

    def list(self, *, limit: int | None = None, after: str | None = None) -> JobRead[JobPage]:
        if limit is not None and (type(limit) is not int or not 1 <= limit <= MAX_JOB_ITEMS):
            raise ClientProtocolError
        params: dict[str, str | int] = {}
        if limit is not None:
            params["limit"] = limit
        if after is not None:
            params["after"] = _identifier(after)
        read = self._read(_ROOT, "jobs list", JobPage, params=params or None)
        headers = read.data.jobs
        if (
            len({header.job_id for header in headers}) != len(headers)
            or (limit is not None and len(headers) > limit)
            or (after is not None and any(header.job_id == after for header in headers))
            or (
                read.data.next_cursor is not None
                and (not headers or read.data.next_cursor != headers[-1].job_id)
            )
        ):
            raise ClientProtocolError
        for header in headers:
            self._remember(header)
        return read

    def detail(self, job_id: str, *, _deadline: float | None = None) -> JobRead[JobDetail]:
        identifier = _identifier(job_id)
        read = self._read(_ROOT + "/" + identifier, "jobs show", JobDetail, deadline=_deadline)
        detail = read.data
        try:
            digest = specification_digest(detail.intent.model_dump(mode="json"))
        except HfcacheError:
            raise ClientProtocolError from None
        if (
            detail.job.job_id != identifier
            or detail.intent.archive_id != read.response.archive_id
            or detail.job.intent_digest != digest
        ):
            raise ClientProtocolError
        self._remember(detail.job)
        return read

    @staticmethod
    def _attempt_identity(previous: JobProgressSnapshot, current: JobProgressSnapshot) -> None:
        if previous.attempt is None:
            return
        old_attempt, new_attempt = previous.attempt, current.attempt
        same_execution = previous.execution_id == current.execution_id
        if same_execution and new_attempt is None:
            raise ClientProtocolError
        if new_attempt is not None:
            if new_attempt.attempt_id == old_attempt.attempt_id:
                identity = (
                    "execution_id",
                    "epoch",
                    "worker_role",
                    "domain_run_id",
                    "config_fingerprint",
                )
                if any(
                    getattr(new_attempt, name) != getattr(old_attempt, name) for name in identity
                ):
                    raise ClientProtocolError
                if not _reachable_attempt(old_attempt.state, new_attempt.state):
                    raise ClientProtocolError
            elif same_execution and new_attempt.epoch <= old_attempt.epoch:
                raise ClientProtocolError

    def progress(
        self, job_id: str, *, _deadline: float | None = None
    ) -> JobRead[JobProgressSnapshot]:
        identifier = _identifier(job_id)
        read = self._read(
            _ROOT + "/" + identifier + "/progress",
            "jobs progress",
            JobProgressSnapshot,
            deadline=_deadline,
        )
        current = read.data
        if current.job.job_id != identifier or current.archive_id != read.response.archive_id:
            raise ClientProtocolError
        previous = self._snapshots.get(identifier)
        if (
            previous is not None
            and previous.execution_id != current.execution_id
            and current.job.event_sequence < previous.job.event_sequence
        ):
            if (
                identifier not in self._rebases
                or self._rebases[identifier] != current.execution_id
                or previous.job.state in _TERMINAL
                or current.job.state in _TERMINAL
                or any(
                    getattr(previous.job, key) != getattr(current.job, key)
                    for key in _IDENTITY_FIELDS
                )
            ):
                raise ClientProtocolError
            self._headers.pop(identifier, None)
            self._rebases.pop(identifier, None)
        if previous is not None:
            if len(previous.items) != len(current.items) or any(
                (old.ordinal, old.repository_type, old.repository_id, old.configuration_version)
                != (new.ordinal, new.repository_type, new.repository_id, new.configuration_version)
                or (old.commit_sha is not None and new.commit_sha != old.commit_sha)
                for old, new in zip(previous.items, current.items, strict=True)
            ):
                raise ClientProtocolError
            self._attempt_identity(previous, current)
        if (
            previous is not None
            and previous.execution_id == current.execution_id
            and previous.attempt is not None
            and current.attempt is not None
            and (previous.attempt.attempt_id, previous.attempt.epoch)
            == (current.attempt.attempt_id, current.attempt.epoch)
        ):
            old = {(value.item_ordinal, value.metric): value for value in previous.measurements}
            new = {(value.item_ordinal, value.metric): value for value in current.measurements}
            if any(
                key not in new
                or int(new[key].value) < int(value.value)
                or (value.total is not None and new[key].total != value.total)
                for key, value in old.items()
            ) or (
                current.attempt.last_sequence < previous.attempt.last_sequence
                or current.attempt.heartbeat_at < previous.attempt.heartbeat_at
                or current.pruned_through < previous.pruned_through
            ):
                raise ClientProtocolError
        self._remember(current.job)
        self._snapshots[identifier] = current
        self._rebases.pop(identifier, None)
        if len(self._snapshots) > _MAX_REMEMBERED:
            self._snapshots.pop(next(iter(self._snapshots)))
        return read

    def events(
        self,
        job_id: str,
        after: int = 0,
        limit: int | None = None,
        epoch: str | None = None,
        *,
        _deadline: float | None = None,
    ) -> JobRead[JobEventPage]:
        identifier = _identifier(job_id)
        if (
            type(after) is not int
            or not 0 <= after <= _SAFE_SEQUENCE
            or (limit is not None and (type(limit) is not int or not 1 <= limit <= _MAX_EVENT_PAGE))
        ):
            raise ClientProtocolError
        if epoch is not None and epoch != "unclaimed":
            _identifier(epoch)
        params: dict[str, str | int] = {"after": after}
        if limit is not None:
            params["limit"] = limit
        if epoch is not None:
            params["epoch"] = epoch
        read = self._read(
            _ROOT + "/" + identifier + "/events",
            "jobs events",
            JobEventPage,
            params=params,
            deadline=_deadline,
        )
        page = read.data
        expected = None if epoch == "unclaimed" else epoch
        if (
            page.job_id != identifier
            or page.after != after
            or len(page.events) > (_MAX_EVENT_PAGE if limit is None else limit)
            or (page.resync is None and epoch is not None and page.execution_id != expected)
            or (
                page.resync == "retention_gap"
                and (page.history_expired or after >= page.pruned_through)
            )
            or (page.resync == "history_expired" and not page.history_expired)
            or (page.resync == "epoch_changed" and (epoch is None or page.execution_id == expected))
        ):
            raise ClientProtocolError
        if page.resync == "epoch_changed":
            self._rebases[identifier] = page.execution_id
            if len(self._rebases) > _MAX_REMEMBERED:
                self._rebases.pop(next(iter(self._rebases)))
        return read

    def outcome(
        self, job_id: str, *, _deadline: float | None = None
    ) -> JobRead[JobAggregateOutcome]:
        identifier = _identifier(job_id)
        snapshot = self._snapshots.get(identifier)
        if snapshot is None:
            snapshot = self.progress(identifier, _deadline=_deadline).data
        read = self._read(
            _ROOT + "/" + identifier + "/outcome",
            "jobs outcome",
            JobAggregateOutcome,
            deadline=_deadline,
        )
        value = read.data
        if (value.state.value in _TERMINAL and snapshot.job.state.value not in _TERMINAL) or (
            value.attempts
            and (
                snapshot.attempt is None
                or value.attempts[-1].attempt_id != snapshot.attempt.attempt_id
            )
        ):
            snapshot = self.progress(identifier, _deadline=_deadline).data
        self._bind_outcome(snapshot, read)
        self._remember_lineage(identifier, value.retry_of)
        old = self._outcomes.get(identifier)
        if old is not None:
            if value.retry_of != old.retry_of:
                raise ClientProtocolError
            if old.state.value in _TERMINAL and (
                value.state != old.state
                or value.completed_at != old.completed_at
                or value.reconciliation_digest != old.reconciliation_digest
                or len(value.attempts) != len(old.attempts)
                or value.items != old.items
            ):
                raise ClientProtocolError
            if old.original_availability == "whole_job" and value.original_availability not in {
                "whole_job",
                "expired",
            }:
                raise ClientProtocolError
            for previous, current in zip(old.attempts, value.attempts, strict=False):
                if any(
                    getattr(previous, name) != getattr(current, name)
                    for name in (
                        "attempt_id",
                        "attempt_number",
                        "execution_id",
                        "epoch",
                        "domain_run_id",
                        "config_fingerprint",
                        "work",
                    )
                ) or not _reachable_attempt(previous.state, current.state):
                    raise ClientProtocolError
                if (
                    previous.original_result_digest is not None
                    and previous.original_result_digest != current.original_result_digest
                ):
                    raise ClientProtocolError
                if previous.report is not None and previous.report != current.report:
                    raise ClientProtocolError
        self._outcomes[identifier] = value
        if len(self._outcomes) > _MAX_REMEMBERED:
            self._outcomes.pop(next(iter(self._outcomes)))
        return read

    @staticmethod
    def _bind_outcome(snapshot: JobProgressSnapshot, read: JobRead[JobAggregateOutcome]) -> None:
        value = read.data
        if (
            read.response.archive_id != snapshot.archive_id
            or value.job_id != snapshot.job.job_id
            or value.command != snapshot.job.command
            or len(value.items) != len(snapshot.items)
            or (
                snapshot.job.state.value in _TERMINAL
                and (
                    value.state != snapshot.job.state
                    or snapshot.job.terminal is None
                    or value.completed_at != snapshot.job.terminal.completed_at
                    or value.reconciliation_digest != snapshot.job.terminal.reconciliation_digest
                )
            )
            or any(
                old.ordinal != current.ordinal
                or (old.commit_sha is not None and current.commit_sha != old.commit_sha)
                for old, current in zip(snapshot.items, value.items, strict=True)
            )
        ):
            raise ClientProtocolError
        if snapshot.attempt is not None:
            if not value.attempts:
                raise ClientProtocolError
            current = value.attempts[-1]
            if any(
                getattr(snapshot.attempt, name) != getattr(current, name)
                for name in (
                    "attempt_id",
                    "execution_id",
                    "epoch",
                    "domain_run_id",
                    "config_fingerprint",
                )
            ) or not _reachable_attempt(snapshot.attempt.state, current.state):
                raise ClientProtocolError
        if value.original_availability == "whole_job":
            terminal = snapshot.job.terminal
            if terminal is None or not any(
                attempt.domain_run_id == terminal.domain_run_id
                and attempt.original_result_digest == terminal.result_digest
                and attempt.report == terminal.report
                and (
                    attempt.work.selected_ordinals == tuple(range(len(value.items)))
                    if value.command.value == "sync"
                    else attempt.work.selected_ordinals is None
                )
                for attempt in value.attempts
            ):
                raise ClientProtocolError

    def attempt_result(
        self, job_id: str, attempt_id: str, *, _deadline: float | None = None
    ) -> JobRead[Envelope]:
        identifier, selected = _identifier(job_id), _identifier(attempt_id)
        aggregate = self.outcome(identifier, _deadline=_deadline)
        detail = self.detail(identifier, _deadline=_deadline).data
        payload, _ = self._exchange(
            "GET",
            _ROOT + "/" + identifier + "/attempts/" + selected + "/result",
            deadline=_deadline,
        )
        with stable_registry():
            if not is_sanitized_json(payload):
                raise ClientProtocolError
            response = _decode(ClientRead, payload)
            self._identity(response.archive_id)
            attempt = next(
                (value for value in aggregate.data.attempts if value.attempt_id == selected), None
            )
            envelope = response.envelope
            canonical = json.dumps(
                envelope.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            )
            if (
                attempt is None
                or response.next_cursor is not None
                or response.archive_id != aggregate.response.archive_id
                or response.config_fingerprint != attempt.config_fingerprint
                or envelope.run_id != attempt.domain_run_id
                or envelope.command
                != (
                    "verify --revision"
                    if detail.job.command.value == "verify"
                    else detail.job.command.value
                )
                or hashlib.sha256(canonical.encode()).hexdigest() != attempt.original_result_digest
            ):
                raise ClientProtocolError
            self._attempt_payload(detail, attempt, envelope)
            return JobRead(response, envelope)

    @staticmethod
    def _attempt_payload(  # noqa: PLR0912 - three fixed original commands and frozen attempt scope
        detail: JobDetail, attempt: JobAggregateAttempt, envelope: Envelope
    ) -> None:
        report = envelope.data.get("report")
        if report is not None:
            TypeAdapter(ArchivePath).validate_json(json.dumps(report))
        if report != attempt.report:
            raise ClientProtocolError
        data = {key: value for key, value in envelope.data.items() if key != "report"}
        if not data and envelope.exit_code != 0:
            return
        command = detail.job.command.value
        if command == "plan":
            planned = _decode(PlanPayload, data)
            expected = {
                entry.repository.key: entry.repository.revision for entry in detail.intent.entries
            }
            actual = {
                (row.repository_type, row.repository_id): row.requested_revision
                for row in planned.repositories
            }
            if actual != expected or len(actual) != len(planned.repositories):
                raise ClientProtocolError
            return
        original = (
            _decode(RunReport, data) if command == "sync" else _decode(VerificationReport, data)
        )
        if (
            original.archive_id != detail.intent.archive_id
            or original.config_fingerprint != attempt.config_fingerprint
            or original.run_id != attempt.domain_run_id
            or original.command != envelope.command
            or original.exit_code != envelope.exit_code
            or (original.exit_code == 0 and original.errors)
            or original.started_at != parse_timestamp(envelope.started_at)
            or original.completed_at > parse_timestamp(envelope.completed_at)
        ):
            raise ClientProtocolError
        if command == "sync":
            if not isinstance(original, RunReport) or attempt.work.selected_ordinals is None:
                raise ClientProtocolError
            expected = {
                detail.items[ordinal].configuration.repository.key: detail.items[ordinal]
                for ordinal in attempt.work.selected_ordinals
            }
            actual = {
                (row.repository_type, row.repository_id): row for row in original.repositories
            }
            if (
                len(actual) != len(original.repositories)
                or set(actual) - set(expected)
                or (envelope.exit_code == 0 and set(actual) != set(expected))
            ):
                raise ClientProtocolError
            for identity, row in actual.items():
                item = expected[identity]
                if (
                    row.requested_revision != item.configuration.repository.revision
                    or row.resolved_commit_sha not in {None, item.commit_sha}
                    or (row.status != "failed" and row.resolved_commit_sha != item.commit_sha)
                ):
                    raise ClientProtocolError
        else:
            from hfcache.identity import parse_selector  # noqa: PLC0415 - closed revision scope

            if not isinstance(original, VerificationReport) or detail.intent.command != "verify":
                raise ClientProtocolError
            revision = parse_selector(detail.intent.request.revision)
            if (
                original.mode != "revision"
                or original.exit_code
                != (ExitCode.INTEGRITY if original.findings else ExitCode.SUCCESS)
                or (
                    (original.scope.repositories != 1 or original.scope.revisions != 1)
                    if original.exit_code == 0
                    else (original.scope.repositories > 1 or original.scope.revisions > 1)
                )
                or any(
                    finding.repository_type != revision.identity.type
                    or finding.repository_id != revision.identity.id
                    or finding.commit_sha not in {None, revision.commit_sha}
                    for finding in original.findings
                )
            ):
                raise ClientProtocolError

    def result(self, job_id: str, *, _deadline: float | None = None) -> JobRead[Envelope]:
        identifier = _identifier(job_id)
        snapshot = self.progress(identifier, _deadline=_deadline).data
        payload, _ = self._exchange("GET", _ROOT + "/" + identifier + "/result", deadline=_deadline)
        if snapshot.job.terminal is None:
            # This network refresh must not retain the credential registry lock.
            snapshot = self.progress(identifier, _deadline=_deadline).data
        with stable_registry():
            if not is_sanitized_json(payload):
                raise ClientProtocolError
            response = _decode(ClientRead, payload)
            self._identity(response.archive_id)
            envelope = response.envelope
            terminal, attempt = snapshot.job.terminal, snapshot.attempt
            expected_command = {"sync": "sync", "plan": "plan", "verify": "verify --revision"}.get(
                snapshot.job.command.value
            )
            canonical = json.dumps(
                envelope.model_dump(mode="json"),
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            if (
                terminal is None
                or attempt is None
                or response.next_cursor is not None
                or response.archive_id != snapshot.archive_id
                or response.config_fingerprint != attempt.config_fingerprint
                or envelope.command != expected_command
                or envelope.run_id != terminal.domain_run_id
                or envelope.run_id != attempt.domain_run_id
                or envelope.exit_code != terminal.exit_code
                or parse_timestamp(envelope.completed_at) != terminal.completed_at
                or hashlib.sha256(canonical.encode()).hexdigest() != terminal.result_digest
            ):
                raise ClientProtocolError
            self._result_payload(snapshot, envelope)
            return JobRead(response, envelope)

    @staticmethod
    def _result_payload(snapshot: JobProgressSnapshot, envelope: Envelope) -> None:
        """Decode only the closed original command payload, never a generic result union."""
        data = {key: value for key, value in envelope.data.items() if key != "report"}
        try:
            report = envelope.data.get("report")
            if report is not None:
                TypeAdapter(ArchivePath).validate_json(json.dumps(report))
            if snapshot.job.terminal is None or report != snapshot.job.terminal.report:
                raise ClientProtocolError
            if not data and envelope.exit_code != 0:
                return
            if snapshot.job.command.value == "plan":
                _decode(PlanPayload, data)
                return
            original = (
                _decode(RunReport, data)
                if snapshot.job.command.value == "sync"
                else _decode(VerificationReport, data)
            )
            if snapshot.attempt is None or (
                original.archive_id != snapshot.archive_id
                or original.config_fingerprint != snapshot.attempt.config_fingerprint
                or original.run_id != envelope.run_id
                or original.command != envelope.command
                or original.exit_code != envelope.exit_code
                or original.started_at != parse_timestamp(envelope.started_at)
                or original.completed_at > parse_timestamp(envelope.completed_at)
                or (original.exit_code == 0 and original.errors)
            ):
                raise ClientProtocolError
        except ValueError, TypeError, HfcacheError:
            raise ClientProtocolError from None

    def observe(  # noqa: PLR0913 - public finite observation callbacks and explicit cursor
        self,
        job_id: str,
        *,
        timeout: float | None = None,
        on_snapshot: Callable[[JobProgressSnapshot], None] | None = None,
        on_event: Callable[[JobEvent], None] | None = None,
        on_resync: Callable[[JobEventPage], None] | None = None,
        after: JobEventCursor | None = None,
    ) -> JobRead[Envelope]:
        """Follow authenticated state and events under one deadline; never submit."""
        identifier = _identifier(job_id)
        if after is not None and (
            not isinstance(after, JobEventCursor) or after.job_id != identifier
        ):
            raise ClientProtocolError
        cursor = after
        old = self._snapshots.get(identifier)
        if cursor is None and old is not None:
            cursor = JobEventCursor(identifier, old.execution_id, old.job.event_sequence)
        callbacks = _Callbacks(on_snapshot, on_event, on_resync)
        try:
            return self._observe(identifier, self._deadline(timeout), cursor, callbacks)
        except KeyboardInterrupt:
            raise _retain_job(ClientConnectionError(), identifier) from None
        except HfcacheError as error:
            _retain_job(error, identifier)
            raise

    def observe_terminal(  # noqa: PLR0913 - shared finite observer with explicit callbacks
        self,
        job_id: str,
        *,
        timeout: float | None = None,
        on_snapshot: Callable[[JobProgressSnapshot], None] | None = None,
        on_event: Callable[[JobEvent], None] | None = None,
        on_resync: Callable[[JobEventPage], None] | None = None,
        on_outcome: Callable[[JobAggregateOutcome], None] | None = None,
        after: JobEventCursor | None = None,
    ) -> JobTerminalObservation:
        identifier = _identifier(job_id)
        if after is not None and (
            not isinstance(after, JobEventCursor) or after.job_id != identifier
        ):
            raise ClientProtocolError
        cursor = after
        old = self._snapshots.get(identifier)
        if cursor is None and old is not None:
            cursor = JobEventCursor(identifier, old.execution_id, old.job.event_sequence)
        callbacks = _Callbacks(on_snapshot, on_event, on_resync)

        def finish(job: str, end: float) -> JobTerminalObservation:
            outcome = self.outcome(job, _deadline=end)
            if outcome.data.state.value not in _TERMINAL:
                raise ClientProtocolError
            if on_outcome is not None:
                on_outcome(outcome.data)
            original = (
                self.result(job, _deadline=end)
                if outcome.data.original_availability == "whole_job"
                else None
            )
            return JobTerminalObservation(outcome, original)

        try:
            return self._follow(identifier, self._deadline(timeout), cursor, callbacks, finish)
        except KeyboardInterrupt:
            raise _retain_job(ClientConnectionError(), identifier) from None
        except HfcacheError as error:
            _retain_job(error, identifier)
            raise

    def _drain_events(
        self, identifier: str, cursor: JobEventCursor, deadline: float, callbacks: _Callbacks
    ) -> JobEventCursor | None:
        for _ in range(self._max_pages):
            page = self.events(
                identifier,
                cursor.sequence,
                epoch=cursor.execution_id or "unclaimed",
                _deadline=deadline,
            ).data
            if page.resync is not None:
                if callbacks.resync is not None:
                    callbacks.resync(page)
                return None
            for event in page.events:
                if callbacks.event is not None:
                    callbacks.event(event)
                cursor = JobEventCursor(identifier, page.execution_id, event.sequence)
            if page.next_after is None:
                return cursor
        raise ClientProtocolError

    def _observe(
        self, identifier: str, deadline: float, cursor: JobEventCursor | None, callbacks: _Callbacks
    ) -> JobRead[Envelope]:
        return self._follow(
            identifier,
            deadline,
            cursor,
            callbacks,
            lambda job, end: self.result(job, _deadline=end),
        )

    def _follow[CompletionT](
        self,
        identifier: str,
        deadline: float,
        cursor: JobEventCursor | None,
        callbacks: _Callbacks,
        finish: Callable[[str, float], CompletionT],
    ) -> CompletionT:
        while True:
            if self._clock() >= deadline:
                raise ClientConnectionError
            if cursor is not None:
                cursor = self._drain_events(identifier, cursor, deadline, callbacks)
            snapshot = self.progress(identifier, _deadline=deadline).data
            if callbacks.snapshot is not None:
                callbacks.snapshot(snapshot)
            if cursor is None:
                cursor = JobEventCursor(
                    identifier, snapshot.execution_id, snapshot.job.event_sequence
                )
            elif cursor.execution_id != snapshot.execution_id:
                # A branch change requires a typed server resync, not a numeric guess.
                page = self.events(
                    identifier,
                    cursor.sequence,
                    epoch=cursor.execution_id or "unclaimed",
                    _deadline=deadline,
                ).data
                if page.resync != "epoch_changed":
                    raise ClientProtocolError
                if callbacks.resync is not None:
                    callbacks.resync(page)
                cursor = None
                continue
            if snapshot.job.state in _TERMINAL:
                if cursor.sequence < snapshot.job.event_sequence:
                    continue
                return finish(identifier, deadline)
            remaining = deadline - self._clock()
            if remaining <= 0:
                raise ClientConnectionError
            self._sleep(min(self._poll_seconds, remaining))

    def schedules(self, *, include_deleted: bool = False) -> JobRead[JobSchedulePage]:
        if type(include_deleted) is not bool:
            raise ClientProtocolError
        return self._read(
            "/api/v2/schedules",
            "schedules list",
            JobSchedulePage,
            params={"include_deleted": "true" if include_deleted else "false"},
        )

    def schedule(self, schedule_id: str) -> JobRead[JobSchedule]:
        identifier = _identifier(schedule_id)
        read = self._read("/api/v2/schedules/" + identifier, "schedules show", JobSchedule)
        if read.data.schedule_id != identifier:
            raise ClientProtocolError
        return read

    def schedule_decisions(
        self, schedule_id: str, *, limit: int = 100
    ) -> JobRead[ScheduleDecisionPage]:
        identifier = _identifier(schedule_id)
        if type(limit) is not int or not 1 <= limit <= _MAX_SCHEDULE_DECISIONS:
            raise ClientProtocolError
        read = self._read(
            "/api/v2/schedules/" + identifier + "/decisions",
            "schedules decisions",
            ScheduleDecisionPage,
            params={"limit": limit},
        )
        if any(row.schedule_id != identifier for row in read.data.decisions):
            raise ClientProtocolError
        return read

    def save_schedule(self, schedule_id: str, request: SaveSchedule) -> JobRead[JobSchedule]:
        identifier = _identifier(schedule_id)
        body = _decode(SaveSchedule, request.model_dump(mode="json"))
        return self._schedule_write(identifier, body.expected_version, "PUT", body)

    def delete_schedule(self, schedule_id: str, *, expected_version: int) -> JobRead[JobSchedule]:
        identifier = _identifier(schedule_id)
        if type(expected_version) is not int or not 1 <= expected_version <= _SAFE_SEQUENCE:
            raise ClientProtocolError
        return self._schedule_write(identifier, expected_version, "DELETE", None)

    def _schedule_write(
        self,
        identifier: str,
        version: int,
        method: Literal["PUT", "DELETE"],
        body: SaveSchedule | None,
    ) -> JobRead[JobSchedule]:
        # CAS resource/version are the recovery handles. This bearer transport
        # does not gain administrative grants and never replays a mutation.
        path = "/api/v2/schedules/" + identifier
        content = self._encode(body.model_dump(mode="json")) if body is not None else None
        self._url(path)
        try:
            payload, _ = self._exchange(
                method,
                path,
                body=content,
                params={"expected_version": version} if method == "DELETE" else None,
            )
            read = self._decode_read(
                payload, "schedules save" if method == "PUT" else "schedules delete", JobSchedule
            )
            if (
                read.data.schedule_id != identifier
                or read.data.version != version + 1
                or (
                    body is not None
                    and (read.data.deleted or read.data.definition != body.definition)
                )
                or (method == "DELETE" and not read.data.deleted)
            ):
                raise ClientProtocolError  # noqa: TRY301 - post-transmission CAS uncertainty
        except (ClientProtocolError, ClientConnectionError) as error:
            if redact_text(identifier) == identifier:
                for name, value in (
                    ("schedule_id", identifier),
                    ("expected_version", version),
                    ("route", path),
                ):
                    setattr(error, name, value)
            raise
        else:
            return read

    def history(self, job_id: str) -> JobRead[JobHistory]:
        identifier = _identifier(job_id)
        read = self._read(_ROOT + "/" + identifier + "/history", "jobs history", JobHistory)
        if read.data.job_id != identifier:
            raise ClientProtocolError
        old = self._headers.get(identifier)
        if old is not None and old.terminal is not None and read.data.summary != old.terminal:
            raise ClientProtocolError
        return read

    def lookup(self, key: str) -> JobRead[JobHeader]:
        read = self._read(_ROOT + "/lookup", "jobs lookup", JobLookup, key=_key(key))
        header = read.data.job
        if header.principal.authentication_method != "bearer":
            raise ClientProtocolError
        self._remember(header)
        return JobRead(read.response, header)
