"""SQL product resources preserve protected bootstrap grants (INV-025, ADR168)."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from fastapi import Request  # noqa: TC002 - FastAPI resolves annotations
from starlette.responses import Response  # noqa: TC002 - FastAPI resolves annotations

from hfcache.api.auth import AdminCapability, require_admin_capability
from hfcache.api.commands import _no_query, offload_command
from hfcache.api.models import ReadResponse
from hfcache.errors import HfcacheError, OperationError, RequestError
from hfcache.identity import RepositoryIdentity, parse_selector
from hfcache.library_models import (
    LibraryInterchange,
    LibraryPage,
    RemoveLibraryEntry,
    SaveLibraryEntry,
    SaveProductPolicy,
)
from hfcache.library_state import nonsecret_guard
from hfcache.redaction import RedactionSnapshot
from hfcache.services.context import ServiceResult

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

    from hfcache.api.commands import Render
    from hfcache.library_state import LibraryState
    from hfcache.server_config import ServerConfig

ROOT = "/api/v2/library"
_MAX_LIMIT_DIGITS = 5
_MAX_PAGE = 100
MUTATIONS = frozenset(
    {ROOT + "/entries/save", ROOT + "/entries/remove", ROOT + "/policy", ROOT + "/import"}
)


@dataclass(frozen=True, slots=True)
class _PreparedResource:
    response: Response
    redaction: RedactionSnapshot


async def _publish_resource(request: Request, work: Callable[[], _PreparedResource]) -> Response:
    prepared = await offload_command(request, work)
    if not prepared.redaction.current():
        raise OperationError(
            code="HFAPI009", status_code=503, message="Library presentation became unavailable"
        )
    return prepared.response


def _state(request: Request, *, write: bool = False) -> LibraryState:
    require_admin_capability(
        request.state.principal,
        AdminCapability.CONFIG_WRITE if write else AdminCapability.CONFIG_READ,
    )
    state = getattr(request.app.state, "library_state", None)
    if state is None:
        raise OperationError(
            code="HFAPI009", status_code=503, message="Database Library authority is not selected"
        )
    runtime = getattr(request.app.state, "authority_runtime", None)
    if write and runtime is not None:
        runtime.require_writable()
    return cast("LibraryState", state)


def refuse_legacy_configuration(request: Request) -> None:
    if getattr(request.app.state, "library_state", None) is not None:
        raise RequestError(
            code="HFAPI007",
            status_code=409,
            message="Use database Library resources; TOML installation is frozen",
        )


def _complete_authority(state: LibraryState) -> None:
    from hfcache.database_restore import (  # noqa: PLC0415 - selected read-only completeness guard
        assert_complete_restored_authority,
    )

    assert_complete_restored_authority(state.index)


def install_library_routes(  # noqa: PLR0915 - closed resource route registration
    app: FastAPI, render: Render, server: ServerConfig
) -> None:
    app.state.command_routes = frozenset(getattr(app.state, "command_routes", ())) | MUTATIONS

    def render_resource(request: Request, result: ServiceResult) -> _PreparedResource:
        with nonsecret_guard(result.data, reading=True):
            redaction = RedactionSnapshot.capture()
            return _PreparedResource(render(request, result), redaction)

    @app.post(ROOT + "/entries/save", response_model=ReadResponse)
    async def save_entry(request: Request, body: SaveLibraryEntry) -> Response:
        _no_query(request)
        state = _state(request, write=True)

        def work() -> _PreparedResource:
            entry = state.save(body, request.state.principal)
            return render_resource(
                request, ServiceResult("library save", entry.model_dump(mode="json"))
            )

        return await _publish_resource(request, work)

    @app.post(ROOT + "/entries/remove", response_model=ReadResponse)
    async def remove_entry(request: Request, body: RemoveLibraryEntry) -> Response:
        _no_query(request)
        state = _state(request, write=True)

        def work() -> _PreparedResource:
            entry = state.remove(body, request.state.principal)
            return render_resource(
                request, ServiceResult("library remove", entry.model_dump(mode="json"))
            )

        return await _publish_resource(request, work)

    @app.get(ROOT + "/entries", response_model=ReadResponse)
    async def list_entries(request: Request) -> Response:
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
        if not 1 <= limit <= min(server.limits.max_page_size, _MAX_PAGE):
            raise RequestError
        after = None
        if cursor := request.query_params.get("after"):
            try:
                parsed = parse_selector(cursor)
                if parsed.commit_sha is not None:
                    raise RequestError
                after = (parsed.identity.type, parsed.identity.id)
            except HfcacheError:
                raise RequestError from None

        def work() -> _PreparedResource:
            _complete_authority(state)
            entries = state.list_entries(limit=limit + 1, after=after)
            next_cursor = entries[limit - 1].repository.selector if len(entries) > limit else None
            page = LibraryPage(entries=entries[:limit], next_cursor=next_cursor)
            return render_resource(
                request, ServiceResult("library entries", page.model_dump(mode="json"))
            )

        return await _publish_resource(request, work)

    @app.get(ROOT + "/entry", response_model=ReadResponse)
    async def get_entry(request: Request) -> Response:
        state = _state(request)
        if set(request.query_params) != {"type", "id"} or any(
            len(request.query_params.getlist(key)) != 1 for key in request.query_params
        ):
            raise RequestError

        try:
            identity = RepositoryIdentity.of(
                request.query_params["type"], request.query_params["id"]
            )
        except HfcacheError:
            raise RequestError from None

        def work() -> _PreparedResource:
            _complete_authority(state)
            entry = state.get(identity.type, identity.id)
            return render_resource(
                request, ServiceResult("library entry", entry.model_dump(mode="json"))
            )

        return await _publish_resource(request, work)

    @app.get(ROOT + "/policy", response_model=ReadResponse)
    async def get_policy(request: Request) -> Response:
        _no_query(request)
        state = _state(request)

        def work() -> _PreparedResource:
            _complete_authority(state)
            return render_resource(
                request, ServiceResult("library policy", state.policy().model_dump(mode="json"))
            )

        return await _publish_resource(request, work)

    @app.post(ROOT + "/policy", response_model=ReadResponse)
    async def save_policy(request: Request, body: SaveProductPolicy) -> Response:
        _no_query(request)
        state = _state(request, write=True)

        def work() -> _PreparedResource:
            policy = state.save_policy(body, request.state.principal)
            return render_resource(
                request, ServiceResult("library policy save", policy.model_dump(mode="json"))
            )

        return await _publish_resource(request, work)

    @app.get(ROOT + "/export", response_model=ReadResponse)
    async def export_configuration(request: Request) -> Response:
        _no_query(request)
        state = _state(request)

        def work() -> _PreparedResource:
            _complete_authority(state)
            data = state.export().model_dump(mode="json")
            return render_resource(request, ServiceResult("library export", data))

        return await _publish_resource(request, work)

    @app.post(ROOT + "/import", response_model=ReadResponse)
    async def import_configuration(request: Request, body: LibraryInterchange) -> Response:
        _no_query(request)
        state = _state(request, write=True)

        def work() -> _PreparedResource:
            state.initialize(request.state.principal, body)
            return render_resource(
                request, ServiceResult("library import", state.export().model_dump(mode="json"))
            )

        return await _publish_resource(request, work)
