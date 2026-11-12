"""Versioned schedule intent never qualifies a deployment gate (INV-025)."""

import re
from typing import TYPE_CHECKING

from fastapi import Request  # noqa: TC002 - FastAPI resolves annotations
from starlette.responses import Response  # noqa: TC002 - FastAPI resolves annotations

from hfcache.api.auth import AdminCapability, require_admin_capability
from hfcache.api.commands import _no_query
from hfcache.api.durable_jobs import _PreparedJob, _publish
from hfcache.errors import OperationError, RequestError
from hfcache.job_schedule_models import SaveSchedule  # noqa: TC001 - FastAPI resolves fields
from hfcache.library_state import nonsecret_guard
from hfcache.redaction import RedactionSnapshot
from hfcache.services.context import ServiceResult

if TYPE_CHECKING:
    from fastapi import FastAPI

    from hfcache.api.commands import Render
    from hfcache.job_schedules import JobSchedules
    from hfcache.server_config import ServerConfig

ROOT = "/api/v2/schedules"
_RESOURCE = re.compile(re.escape(ROOT) + r"/[0-9a-f]{32}")
_INTEGER = re.compile(r"[1-9][0-9]{0,15}")
_MAX_INTEGER = 9007199254740991
_MAX_DECISIONS = 100


def is_schedule_mutation(method: str, path: str) -> bool:
    """Recognize only the fixed canonical resource spelling before body decoding."""
    return method in {"PUT", "DELETE"} and _RESOURCE.fullmatch(path) is not None


def _state(request: Request, *, write: bool = False) -> JobSchedules:
    require_admin_capability(
        request.state.principal,
        AdminCapability.CONFIG_WRITE if write else AdminCapability.CONFIG_READ,
    )
    jobs = getattr(request.app.state, "job_state", None)
    if jobs is None:
        raise OperationError(
            code="HFAPI009", status_code=503, message="Job schedule authority is not selected"
        )
    runtime = getattr(request.app.state, "authority_runtime", None)
    if write and runtime is not None:
        runtime.require_writable()
    from hfcache.job_schedules import JobSchedules  # noqa: PLC0415, I001 - borrow selected owner only

    return JobSchedules(jobs)


def _query(request: Request, allowed: set[str]) -> None:
    if set(request.query_params) - allowed or any(
        len(request.query_params.getlist(key)) != 1 for key in request.query_params
    ):
        raise RequestError


def install_schedule_routes(app: FastAPI, render: Render, server: ServerConfig) -> None:
    del server  # Response encoding uses the existing bounded render/Boundary owner.

    def rendered(request: Request, command: str, data: dict) -> _PreparedJob:
        with nonsecret_guard(data, reading=True):
            privacy = RedactionSnapshot.capture()
            return _PreparedJob(render(request, ServiceResult(command, data)), privacy)

    @app.get(ROOT)
    async def listing(request: Request) -> Response:
        state = _state(request)
        _query(request, {"include_deleted"})
        deleted = request.query_params.get("include_deleted", "false")
        if deleted not in {"false", "true"}:
            raise RequestError
        return await _publish(
            request,
            lambda: rendered(
                request,
                "schedules list",
                state.list(include_deleted=deleted == "true").model_dump(mode="json"),
            ),
        )

    @app.get(ROOT + "/{schedule_id}")
    async def get(request: Request, schedule_id: str) -> Response:
        _no_query(request)
        state = _state(request)
        return await _publish(
            request,
            lambda: rendered(
                request, "schedules show", state.get(schedule_id).model_dump(mode="json")
            ),
        )

    @app.put(ROOT + "/{schedule_id}")
    async def save(request: Request, schedule_id: str, body: SaveSchedule) -> Response:
        _no_query(request)
        state = _state(request, write=True)
        return await _publish(
            request,
            lambda: rendered(
                request,
                "schedules save",
                state.save(schedule_id, body, request.state.principal).model_dump(mode="json"),
            ),
        )

    @app.delete(ROOT + "/{schedule_id}")
    async def delete(request: Request, schedule_id: str) -> Response:
        state = _state(request, write=True)
        _query(request, {"expected_version"})
        version = request.query_params.get("expected_version", "")
        if _INTEGER.fullmatch(version) is None or int(version) > _MAX_INTEGER:
            raise RequestError
        return await _publish(
            request,
            lambda: rendered(
                request,
                "schedules delete",
                state.delete(
                    schedule_id, expected_version=int(version), principal=request.state.principal
                ).model_dump(mode="json"),
            ),
        )

    @app.get(ROOT + "/{schedule_id}/decisions")
    async def decisions(request: Request, schedule_id: str) -> Response:
        state = _state(request)
        _query(request, {"limit"})
        limit = request.query_params.get("limit", "100")
        if _INTEGER.fullmatch(limit) is None or not 1 <= int(limit) <= _MAX_DECISIONS:
            raise RequestError
        return await _publish(
            request,
            lambda: rendered(
                request,
                "schedules decisions",
                state.decisions(schedule_id, limit=int(limit)).model_dump(mode="json"),
            ),
        )
