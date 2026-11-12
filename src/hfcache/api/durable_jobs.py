"""Typed jobs-v1 admission and observation; no runner or legacy receipt lane."""

import asyncio
import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from fastapi import Request  # noqa: TC002 - FastAPI resolves route annotations
from starlette.responses import Response

from hfcache.api.auth import Capability, require_capability
from hfcache.api.commands import _key, _no_query, offload_command
from hfcache.api.job_streams import (
    JobStreamResponse,
    JobStreams,
    PreparedJobRound,
    prepare_job_round,
)
from hfcache.api.models import ReadResponse
from hfcache.errors import OperationError, RequestError
from hfcache.job_action_models import (
    JobCancellationAcceptance,
    JobCancellationSubmission,
    JobRetrySubmission,
)
from hfcache.job_identity import JobCommand
from hfcache.job_models import (
    MAX_JOB_ITEMS,
    GuardedJobSubmission,
    JobAcceptance,
    JobLinks,
    JobLookup,
    JobSubmission,
    JobVerificationSubmission,
)
from hfcache.job_observation_models import JobEventCursor
from hfcache.library_state import nonsecret_guard
from hfcache.redaction import RedactionSnapshot
from hfcache.services.context import ServiceResult
from hfcache.url_paths import uri_path

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

    from hfcache.api.commands import Render
    from hfcache.job_observation import StoredJobResult
    from hfcache.job_state import Admission, JobState
    from hfcache.server_config import ServerConfig

ROOT = "/api/v2/jobs"
SYNC = ROOT + "/syncs"
PLAN = ROOT + "/plans"
VERIFY = ROOT + "/verifications"
CANCEL = ROOT + "/cancellations"
RETRY = ROOT + "/retries"
MUTATIONS = frozenset({SYNC, PLAN, VERIFY, CANCEL, RETRY})
WRITER_MUTATIONS = frozenset({SYNC, VERIFY, CANCEL, RETRY})
_MAX_LIMIT_DIGITS = 5
_SEQUENCE = re.compile(r"0|[1-9][0-9]{0,15}")
_SAFE_INTEGER = 9007199254740991


@dataclass(frozen=True, slots=True)
class _PreparedJob:
    response: Response
    redaction: RedactionSnapshot


async def _publish(request: Request, work: Callable[[], _PreparedJob]) -> Response:
    prepared = await offload_command(request, work)
    if not prepared.redaction.current():
        raise OperationError(
            code="HFAPI009", status_code=503, message="Job presentation became unavailable"
        )
    return prepared.response


async def _short_read[ValueT](request: Request, work: Callable[[], ValueT]) -> ValueT:
    """A page's capacity follows its real worker, independently of stream lifetime."""
    pool = getattr(request.app.state, "pool", None)
    if pool is None or pool.closed:
        raise OperationError(code="HFAPI009", status_code=503, message="Job reads unavailable")
    lease = pool.submit(work)
    try:
        return await asyncio.shield(lease.future)
    finally:
        lease.finish_request()


def _event_query(request: Request, maximum: int) -> tuple[int, int, str | None]:
    if set(request.query_params) - {"after", "limit", "epoch"} or any(
        len(request.query_params.getlist(key)) != 1 for key in request.query_params
    ):
        raise RequestError
    after = request.query_params.get("after", "0")
    limit = request.query_params.get("limit", str(min(100, maximum)))
    if (
        _SEQUENCE.fullmatch(after) is None
        or int(after) > _SAFE_INTEGER
        or not limit.isascii()
        or not limit.isdecimal()
        or len(limit) > _MAX_LIMIT_DIGITS
        or not 1 <= int(limit) <= min(100, maximum)
    ):
        raise RequestError
    epoch = request.query_params.get("epoch")
    if epoch is not None and epoch != "unclaimed" and re.fullmatch(r"[0-9a-f]{32}", epoch) is None:
        raise RequestError
    return int(after), int(limit), epoch


def _state(request: Request, *, write: bool = False) -> JobState:
    require_capability(request.state.principal, Capability.WRITE if write else Capability.READ)
    state = getattr(request.app.state, "job_state", None)
    if state is None:
        raise OperationError(
            code="HFAPI009", status_code=503, message="Job authority is not selected"
        )
    return cast("JobState", state)


def _accepted(request: Request, admitted: Admission, server: ServerConfig) -> _PreparedJob:
    state = _state(request)
    location = (
        request.scope.get("root_path", server.listener.root_path) + ROOT + "/" + admitted.job.job_id
    )
    acceptance = JobAcceptance(
        schema_version=1,
        namespace="jobs-v1",
        request_id=request.state.execution_context.request_id or "",
        archive_id=state.library.bootstrap.storage.archive_id,
        job=admitted.job,
        created=admitted.created,
        coalesced=admitted.coalesced,
        links=JobLinks(status=location, history=location + "/history"),
    ).model_dump(mode="json")
    with nonsecret_guard(acceptance, reading=True):
        redaction = RedactionSnapshot.capture()
        body = json.dumps(acceptance, ensure_ascii=True, separators=(",", ":")).encode()
        if len(body) > server.limits.max_response_bytes:
            raise RequestError(status_code=413)
        return _PreparedJob(
            Response(
                body,
                status_code=202,
                media_type="application/json",
                headers={"Location": uri_path(location)},
            ),
            redaction,
        )


def install_job_routes(app: FastAPI, render: Render, server: ServerConfig) -> None:  # noqa: PLR0915 - fixed authenticated route registration
    app.state.command_routes = frozenset(getattr(app.state, "command_routes", ())) | MUTATIONS
    app.state.writer_routes = frozenset(getattr(app.state, "writer_routes", ())) | WRITER_MUTATIONS

    def rendered(request: Request, result: ServiceResult) -> _PreparedJob:
        with nonsecret_guard(result.data, reading=True):
            redaction = RedactionSnapshot.capture()
            return _PreparedJob(render(request, result), redaction)

    @app.post(SYNC, response_model=JobAcceptance, status_code=202)
    async def sync(request: Request, body: JobSubmission | GuardedJobSubmission) -> Response:
        _no_query(request)
        state, key = _state(request, write=True), _key(request)

        def work() -> _PreparedJob:
            admitted = state.admit(JobCommand.SYNC, body, request.state.principal, key)
            return _accepted(request, admitted, server)

        return await _publish(request, work)

    @app.post(PLAN, response_model=JobAcceptance, status_code=202)
    async def plan(request: Request, body: JobSubmission) -> Response:
        _no_query(request)
        state, key = _state(request), _key(request)

        def work() -> _PreparedJob:
            admitted = state.admit(JobCommand.PLAN, body, request.state.principal, key)
            return _accepted(request, admitted, server)

        return await _publish(request, work)

    @app.post(VERIFY, response_model=JobAcceptance, status_code=202)
    async def verify(request: Request, body: JobVerificationSubmission) -> Response:
        _no_query(request)
        state, key = _state(request, write=True), _key(request)

        def work() -> _PreparedJob:
            admitted = state.admit(JobCommand.VERIFY, body, request.state.principal, key)
            return _accepted(request, admitted, server)

        return await _publish(request, work)

    @app.post(CANCEL, response_model=ReadResponse)
    async def cancel(request: Request, body: JobCancellationSubmission) -> Response:
        _no_query(request)
        state, key = _state(request, write=True), _key(request)

        def work() -> _PreparedJob:
            accepted = state.cancel(body, request.state.principal, key)
            return rendered(request, ServiceResult("jobs cancel", accepted.model_dump(mode="json")))

        return await _publish(request, work)

    @app.post(RETRY, response_model=JobAcceptance, status_code=202)
    async def retry(request: Request, body: JobRetrySubmission) -> Response:
        _no_query(request)
        state, key = _state(request, write=True), _key(request)

        def work() -> _PreparedJob:
            admitted = state.retry_failed(body, request.state.principal, key)
            return _accepted(request, admitted, server)

        return await _publish(request, work)

    @app.get(CANCEL + "/keys", response_model=ReadResponse)
    async def cancellation_lookup(request: Request) -> Response:
        _no_query(request)
        state, key = _state(request), _key(request)

        def work() -> _PreparedJob:
            accepted = state.action_lookup("cancel", request.state.principal, key)
            if not isinstance(accepted, JobCancellationAcceptance):
                raise OperationError(
                    code="HFAPI023", status_code=503, message="Job action evidence is unsafe"
                )
            return rendered(
                request, ServiceResult("jobs cancellation lookup", accepted.model_dump(mode="json"))
            )

        return await _publish(request, work)

    @app.get(RETRY + "/keys", response_model=ReadResponse)
    async def retry_lookup(request: Request) -> Response:
        _no_query(request)
        state, key = _state(request), _key(request)

        def work() -> _PreparedJob:
            admitted = state.action_lookup("retry", request.state.principal, key)
            return rendered(
                request,
                ServiceResult(
                    "jobs retry lookup", JobLookup(job=admitted.job).model_dump(mode="json")
                ),
            )

        return await _publish(request, work)

    @app.get(ROOT, response_model=ReadResponse)
    async def listing(request: Request) -> Response:
        state = _state(request)
        if set(request.query_params) - {"limit", "after"} or any(
            len(request.query_params.getlist(key)) != 1 for key in request.query_params
        ):
            raise RequestError
        raw_limit = request.query_params.get("limit", "100")
        if (
            not raw_limit.isascii()
            or not raw_limit.isdecimal()
            or len(raw_limit) > _MAX_LIMIT_DIGITS
        ):
            raise RequestError
        limit = int(raw_limit)
        if not 1 <= limit <= min(server.limits.max_page_size, MAX_JOB_ITEMS):
            raise RequestError
        after = request.query_params.get("after")
        if after == "":
            raise RequestError

        def work() -> _PreparedJob:
            data = state.list(limit=limit, after=after).model_dump(mode="json")
            return rendered(request, ServiceResult("jobs list", data))

        return await _publish(request, work)

    @app.get(ROOT + "/lookup", response_model=ReadResponse)
    async def lookup(request: Request) -> Response:
        _no_query(request)
        state, key = _state(request), _key(request)

        def work() -> _PreparedJob:
            job = state.lookup(request.state.principal, key)
            return rendered(
                request, ServiceResult("jobs lookup", JobLookup(job=job).model_dump(mode="json"))
            )

        return await _publish(request, work)

    @app.get(ROOT + "/{job_id}", response_model=ReadResponse)
    async def detail(request: Request, job_id: str) -> Response:
        _no_query(request)
        state = _state(request)

        def work() -> _PreparedJob:
            return rendered(
                request, ServiceResult("jobs show", state.get(job_id).model_dump(mode="json"))
            )

        return await _publish(request, work)

    @app.get(ROOT + "/{job_id}/history", response_model=ReadResponse)
    async def history(request: Request, job_id: str) -> Response:
        _no_query(request)
        state = _state(request)

        def work() -> _PreparedJob:
            return rendered(
                request,
                ServiceResult("jobs history", state.history(job_id).model_dump(mode="json")),
            )

        return await _publish(request, work)

    @app.get(ROOT + "/{job_id}/progress", response_model=ReadResponse)
    async def progress(request: Request, job_id: str) -> Response:
        _no_query(request)
        state = _state(request)

        def work() -> _PreparedJob:
            data = state.progress_snapshot(job_id).model_dump(mode="json")
            return rendered(request, ServiceResult("jobs progress", data))

        return await _publish(request, work)

    @app.get(ROOT + "/{job_id}/events", response_model=ReadResponse)
    async def events(request: Request, job_id: str) -> Response:
        state = _state(request)
        after, limit, epoch = _event_query(request, server.limits.max_page_size)

        def work() -> _PreparedJob:
            data = state.events_after(job_id, after=after, limit=limit, epoch=epoch)
            return rendered(request, ServiceResult("jobs events", data.model_dump(mode="json")))

        return await _publish(request, work)

    @app.get(ROOT + "/{job_id}/outcome", response_model=ReadResponse)
    async def outcome(request: Request, job_id: str) -> Response:
        _no_query(request)
        state = _state(request)

        def work() -> _PreparedJob:
            return rendered(
                request,
                ServiceResult("jobs outcome", state.outcome(job_id).model_dump(mode="json")),
            )

        return await _publish(request, work)

    @app.get(ROOT + "/{job_id}/attempts/{attempt_id}/result", response_model=ReadResponse)
    async def attempt_result(request: Request, job_id: str, attempt_id: str) -> Response:
        _no_query(request)
        state = _state(request)
        return await _publish(
            request, lambda: original(request, state.attempt_result(job_id, attempt_id))
        )

    def original(request: Request, stored: StoredJobResult) -> _PreparedJob:
        body = ReadResponse(
            request_id=request.state.execution_context.request_id or "",
            archive_id=stored.archive_id,
            config_fingerprint=stored.config_fingerprint,
            envelope=stored.envelope.to_payload(),
            next_cursor=None,
        ).model_dump(mode="json")
        with nonsecret_guard(body, reading=True):
            privacy = RedactionSnapshot.capture()
            encoded = json.dumps(
                body, ensure_ascii=True, allow_nan=False, separators=(",", ":")
            ).encode("ascii")
            if len(encoded) > server.limits.max_response_bytes:
                raise RequestError(status_code=413)
            return _PreparedJob(Response(encoded, media_type="application/json"), privacy)

    @app.get(ROOT + "/{job_id}/result", response_model=ReadResponse)
    async def result(request: Request, job_id: str) -> Response:
        _no_query(request)
        state = _state(request)

        def work() -> _PreparedJob:
            return original(request, state.result(job_id))

        return await _publish(request, work)

    @app.get(
        ROOT + "/{job_id}/events/stream",
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def stream(request: Request, job_id: str) -> Response:
        state = _state(request)
        after, limit, epoch = _event_query(request, server.limits.max_page_size)
        explicit_after = after if "after" in request.query_params else None
        headers = request.headers.getlist("last-event-id")
        if len(headers) > 1 or (headers and set(request.query_params) & {"after", "epoch"}):
            raise RequestError
        try:
            cursor = JobEventCursor.parse(headers[0]) if headers else None
        except ValueError:
            raise RequestError from None
        if cursor is not None and cursor.job_id != job_id:
            raise RequestError
        owner = getattr(request.app.state, "job_streams", None)
        if not isinstance(owner, JobStreams):
            raise OperationError(code="HFAPI009", status_code=503, message="Job stream unavailable")

        async def load(previous: JobEventCursor | None) -> PreparedJobRound:
            def work() -> PreparedJobRound:
                snapshot = state.progress_snapshot(job_id)
                selected_epoch = (
                    snapshot.execution_id
                    if epoch is None
                    else None
                    if epoch == "unclaimed"
                    else epoch
                )
                scoped = previous or JobEventCursor(
                    job_id,
                    selected_epoch,
                    snapshot.job.event_sequence if explicit_after is None else explicit_after,
                )
                page = state.events_after(
                    job_id,
                    after=scoped.sequence,
                    limit=min(owner.limits.page_events, limit),
                    epoch=scoped.execution_id or "unclaimed",
                )
                return prepare_job_round(snapshot, page, scoped, owner.limits)

            return await _short_read(request, work)

        return JobStreamResponse(owner, load, cursor)
