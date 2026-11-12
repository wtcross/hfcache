"""Typed jobs-v1 admission and observation; no runner or legacy receipt lane."""

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from fastapi import Request  # noqa: TC002 - FastAPI resolves route annotations
from starlette.responses import Response

from hfcache.api.auth import Capability, require_capability
from hfcache.api.commands import _key, _no_query, offload_command
from hfcache.api.models import ReadResponse
from hfcache.errors import OperationError, RequestError
from hfcache.job_identity import JobCommand
from hfcache.job_models import (
    MAX_JOB_ITEMS,
    JobAcceptance,
    JobLinks,
    JobLookup,
    JobSubmission,
    JobVerificationSubmission,
)
from hfcache.library_state import nonsecret_guard
from hfcache.redaction import RedactionSnapshot
from hfcache.services.context import ServiceResult
from hfcache.url_paths import uri_path

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

    from hfcache.api.commands import Render
    from hfcache.job_state import Admission, JobState
    from hfcache.server_config import ServerConfig

ROOT = "/api/v2/jobs"
SYNC = ROOT + "/syncs"
PLAN = ROOT + "/plans"
VERIFY = ROOT + "/verifications"
MUTATIONS = frozenset({SYNC, PLAN, VERIFY})
WRITER_MUTATIONS = frozenset({SYNC, VERIFY})
_MAX_LIMIT_DIGITS = 5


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


def install_job_routes(app: FastAPI, render: Render, server: ServerConfig) -> None:
    app.state.command_routes = frozenset(getattr(app.state, "command_routes", ())) | MUTATIONS
    app.state.writer_routes = frozenset(getattr(app.state, "writer_routes", ())) | WRITER_MUTATIONS

    def rendered(request: Request, result: ServiceResult) -> _PreparedJob:
        with nonsecret_guard(result.data, reading=True):
            redaction = RedactionSnapshot.capture()
            return _PreparedJob(render(request, result), redaction)

    @app.post(SYNC, response_model=JobAcceptance, status_code=202)
    async def sync(request: Request, body: JobSubmission) -> Response:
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
