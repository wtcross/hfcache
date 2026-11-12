"""Typed jobs-v1 reads and one-POST admission (INV-006/025, decision 168)."""

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

import httpx
from pydantic import BaseModel

from hfcache.client_errors import (
    ClientMetadataError,
    ClientProtocolError,
    UncertainSubmission,
)
from hfcache.client_models import ClientRead
from hfcache.errors import HfcacheError
from hfcache.identity import parse_run_id
from hfcache.job_identity import specification_digest
from hfcache.job_models import (
    MAX_JOB_ITEMS,
    JobAcceptance,
    JobDetail,
    JobHeader,
    JobHistory,
    JobLookup,
    JobPage,
    JobSubmission,
    JobVerificationSubmission,
)
from hfcache.redaction import is_sanitized_json, redact_text, stable_registry
from hfcache.url_paths import uri_path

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
        retained = _key(uuid4().hex if key is None else key)
        try:
            request = (
                _decode(JobVerificationSubmission, body.model_dump(mode="json", warnings="error"))
                if command == "verify"
                else _decode(JobSubmission, body.model_dump(mode="json", warnings="error"))
            )
        except ValueError, HfcacheError:
            raise ClientProtocolError from None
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
        except ValueError, HfcacheError:
            raise UncertainSubmission(retained, route) from None
        return DurableSubmission(retained, accepted)

    def _read[DataT: BaseModel](
        self,
        path: str,
        command: str,
        model: type[DataT],
        *,
        params: dict[str, str | int] | None = None,
        key: str | None = None,
    ) -> JobRead[DataT]:
        payload, _ = self._exchange("GET", path, params=params, key=key)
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

    def detail(self, job_id: str) -> JobRead[JobDetail]:
        identifier = _identifier(job_id)
        read = self._read(_ROOT + "/" + identifier, "jobs show", JobDetail)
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
