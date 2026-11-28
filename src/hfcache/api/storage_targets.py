"""SQL-only versioned storage and placement resources (INV-026, ADR173).

Registration and provider admission save approved intent. No handler owns mount,
Hub or archive initialization capability; selected provider work runs separately.
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from fastapi import Request  # noqa: TC002 - FastAPI resolves annotations
from starlette.responses import Response  # noqa: TC002 - FastAPI resolves annotations

from hfcache.api.auth import (
    AdminCapability,
    Capability,
    require_admin_capability,
    require_capability,
)
from hfcache.api.commands import _key, _no_query, offload_command
from hfcache.api.durable_jobs import TARGET_ROOT as JOBS_ROOT
from hfcache.api.durable_jobs import target_job_executor
from hfcache.api.models import ReadResponse
from hfcache.errors import HfcacheError, OperationError, RequestError
from hfcache.identity import RepositoryIdentity, parse_run_id, parse_selector
from hfcache.job_identity import JobCommand
from hfcache.library_models import RemoveLibraryEntry  # noqa: TC001 - FastAPI body annotation
from hfcache.library_state import nonsecret_guard
from hfcache.redaction import RedactionSnapshot
from hfcache.services.context import ServiceResult
from hfcache.storage_models import (
    BindStorageTarget,
    EditStorageTarget,
    PlacementLibraryPage,
    RegisterStorageTarget,
    SavePlacementLibraryEntry,
    SelectDefaultStorageTarget,
    StorageResourceProfileView,
    StorageTargetActions,
)
from hfcache.storage_provider_contract import (
    StorageProviderSubmission,  # noqa: TC001 - FastAPI resolves the request body annotation
)
from hfcache.url_paths import uri_path

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

    from hfcache.api.commands import Render
    from hfcache.library_state import LibraryState
    from hfcache.server_config import ServerConfig
    from hfcache.storage_provider_api_lane import SelectedNativeProviderLane
    from hfcache.storage_provider_state import StorageProviderState
    from hfcache.storage_state import TargetState

ROOT = "/api/v3/storage-targets"
PROVIDER_ROOT = "/api/v3/storage-operations"
LIBRARY_ROOT = "/api/v3/library"
LIBRARY_MUTATIONS = frozenset({LIBRARY_ROOT + "/entries/save", LIBRARY_ROOT + "/entries/remove"})
MUTATIONS = frozenset({ROOT, ROOT + "/default"}) | LIBRARY_MUTATIONS
_TARGET = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
# Authorize with the router's single-segment grammar before receiving a body.
# The handler's _target validator enforces the strict resource ID separately.
_TARGET_MUTATION = re.compile(re.escape(ROOT) + r"/[^/]+/(?:edit|bind|operations)\Z")
_CANONICAL_TARGET_MUTATION = re.compile(
    re.escape(ROOT) + r"/[a-z0-9][a-z0-9-]{0,63}/(?:edit|bind|operations)\Z"
)


def is_storage_mutation(method: str, path: str) -> bool:
    """Closed dynamic routes participate in authorization before receiving a body."""
    # Starlette's terminal $ also matches immediately before one final LF.
    authorized_path = path.removesuffix("\n")
    return method == "POST" and (
        authorized_path in MUTATIONS or _TARGET_MUTATION.fullmatch(authorized_path) is not None
    )


def validate_storage_mutation_path(path: str) -> None:
    """After authorization, reject malformed aliases before receiving a body."""
    if path not in MUTATIONS and _CANONICAL_TARGET_MUTATION.fullmatch(path) is None:
        raise RequestError


@dataclass(frozen=True, slots=True)
class _PreparedStorage:
    response: Response
    redaction: RedactionSnapshot


async def _publish(request: Request, work: Callable[[], _PreparedStorage]) -> Response:
    prepared = await offload_command(request, work)
    if not prepared.redaction.current():
        raise OperationError(
            code="HFAPI009", status_code=503, message="Storage presentation became unavailable"
        )
    return prepared.response


def _state(request: Request, *, write: bool = False) -> TargetState:
    require_admin_capability(
        request.state.principal,
        AdminCapability.CONFIG_WRITE if write else AdminCapability.CONFIG_READ,
    )
    state = getattr(request.app.state, "storage_state", None)
    if state is None:
        raise OperationError(
            code="HFAPI009", status_code=503, message="Storage resource authority is not selected"
        )
    runtime = getattr(request.app.state, "authority_runtime", None)
    if write and runtime is not None:
        runtime.require_writable()
    return cast("TargetState", state)


def _library(request: Request, *, write: bool = False) -> LibraryState:
    _state(request, write=write)
    state = getattr(request.app.state, "library_state", None)
    if state is None:
        raise OperationError(code="HFAPI009", status_code=503)
    return cast("LibraryState", state)


def _provider_lane(request: Request) -> SelectedNativeProviderLane | None:
    runtime = getattr(request.app.state, "authority_runtime", None)
    if runtime is not None:
        return runtime.storage_provider_lane
    return getattr(request.app.state, "storage_provider_lane", None)


def _provider_available(request: Request, targets: TargetState) -> bool:
    lane = _provider_lane(request)
    return lane is not None and lane.state.targets is targets and lane.can_admit(lane.state)


def _target_execution_available(request: Request, targets: TargetState) -> bool:
    jobs = getattr(request.app.state, "job_state", None)
    if jobs is None or jobs.index is not targets.index:
        return False
    available = target_job_executor(request, jobs)
    return available is not None and available(JobCommand.SYNC) and available(JobCommand.VERIFY)


def _provider(
    request: Request, *, write: bool = False
) -> tuple[StorageProviderState, SelectedNativeProviderLane]:
    targets = _state(request, write=write)
    lane = _provider_lane(request)
    if lane is None or lane.state.targets is not targets or not lane.can_observe(lane.state):
        raise OperationError(
            code="HFAPI023", status_code=503, message="Storage provider authority is not selected"
        )
    return lane.state, lane


def _complete(state: TargetState) -> None:
    from hfcache.database_restore import (  # noqa: PLC0415 - selected completeness guard
        assert_complete_restored_authority,
    )

    assert_complete_restored_authority(state.index)


def _target(value: str) -> str:
    if _TARGET.fullmatch(value) is None:
        raise RequestError
    return value


def _identity_query(request: Request) -> RepositoryIdentity:
    if set(request.query_params) != {"type", "id"} or any(
        len(request.query_params.getlist(key)) != 1 for key in request.query_params
    ):
        raise RequestError
    try:
        return RepositoryIdentity.of(request.query_params["type"], request.query_params["id"])
    except HfcacheError:
        raise RequestError from None


def _page(request: Request, maximum: int) -> tuple[int, tuple[str, str] | None]:
    if set(request.query_params) - {"limit", "after"} or any(
        len(request.query_params.getlist(key)) != 1 for key in request.query_params
    ):
        raise RequestError
    raw = request.query_params.get("limit", str(min(100, maximum)))
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 3:  # noqa: PLR2004
        raise RequestError
    limit = int(raw)
    if not 1 <= limit <= min(100, maximum):
        raise RequestError
    after = None
    if "after" in request.query_params:
        try:
            parsed = parse_selector(request.query_params["after"])
            if parsed.commit_sha is not None:
                raise RequestError
            after = (parsed.identity.type, parsed.identity.id)
        except HfcacheError:
            raise RequestError from None
    return limit, after


def install_storage_routes(  # noqa: PLR0915 - closed versioned SQL resource registrations
    app: FastAPI, render: Render, server: ServerConfig
) -> None:
    app.state.command_routes = frozenset(getattr(app.state, "command_routes", ())) | MUTATIONS

    def rendered(request: Request, command: str, data: dict[str, object]) -> _PreparedStorage:
        with nonsecret_guard(data, reading=True):
            privacy = RedactionSnapshot.capture()
            return _PreparedStorage(render(request, ServiceResult(command, data)), privacy)

    @app.get(ROOT + "/profile", response_model=ReadResponse)
    async def profile(request: Request) -> Response:
        _no_query(request)
        state = _state(request)

        def work() -> _PreparedStorage:
            _complete(state)
            with state.index.snapshot() as snapshot:
                ((controller_id, archive_id),) = snapshot.query(
                    "SELECT controller_id,archive_id FROM controller WHERE singleton=1"
                )
            policy = getattr(app.state, "storage_provider_policy", None)
            value = StorageResourceProfileView(
                schema_version=1,
                profile="storage-targets-v1",
                controller_id=controller_id,
                original_archive_id=archive_id,
                original_target_id="default",
                registration_available=policy is not None,
                library_destinations_available=True,
                provider_operations_available=_provider_available(request, state),
                target_aware_execution_available=_target_execution_available(request, state),
                provider_policy_version=policy.version if policy is not None else None,
            )
            return rendered(request, "storage profile", value.model_dump(mode="json"))

        return await _publish(request, work)

    @app.get(ROOT, response_model=ReadResponse)
    async def listing(request: Request) -> Response:
        _no_query(request)
        state = _state(request)

        def work() -> _PreparedStorage:
            _complete(state)
            return rendered(request, "storage targets", state.list().model_dump(mode="json"))

        return await _publish(request, work)

    @app.post(ROOT, response_model=ReadResponse)
    async def register(request: Request, body: RegisterStorageTarget) -> Response:
        _no_query(request)
        state = _state(request, write=True)
        return await _publish(
            request,
            lambda: rendered(
                request,
                "storage register",
                state.create(body, request.state.principal).model_dump(mode="json"),
            ),
        )

    @app.post(ROOT + "/default", response_model=ReadResponse)
    async def select_default(request: Request, body: SelectDefaultStorageTarget) -> Response:
        _no_query(request)
        state = _state(request, write=True)
        return await _publish(
            request,
            lambda: rendered(
                request,
                "storage default",
                state.set_default(body, request.state.principal).model_dump(mode="json"),
            ),
        )

    @app.get(ROOT + "/{target_id}", response_model=ReadResponse)
    async def detail(request: Request, target_id: str) -> Response:
        _no_query(request)
        state, identifier = _state(request), _target(target_id)

        def work() -> _PreparedStorage:
            _complete(state)
            return rendered(
                request, "storage target", state.get(identifier).model_dump(mode="json")
            )

        return await _publish(request, work)

    @app.get(ROOT + "/{target_id}/spec-identity", response_model=ReadResponse)
    async def spec_identity(request: Request, target_id: str) -> Response:
        _no_query(request)
        state, identifier = _state(request), _target(target_id)

        def work() -> _PreparedStorage:
            _complete(state)
            return rendered(
                request,
                "storage spec identity",
                state.spec_identity(identifier).model_dump(mode="json"),
            )

        return await _publish(request, work)

    @app.get(ROOT + "/{target_id}/actions", response_model=ReadResponse)
    async def actions(request: Request, target_id: str) -> Response:
        _no_query(request)
        state, identifier = _state(request), _target(target_id)

        def work() -> _PreparedStorage:
            _complete(state)
            target = state.spec_identity(identifier)
            lane = _provider_lane(request)
            initialize = False
            if lane is not None and lane.state.targets is state and identifier != "default":
                approved = lane.initialization_policies(lane.state)
                initialize = lane.state.may_initialize(target, approved)
            value = StorageTargetActions(**target.model_dump(), initialize_available=initialize)
            return rendered(request, "storage target actions", value.model_dump(mode="json"))

        return await _publish(request, work)

    @app.post(ROOT + "/{target_id}/edit", response_model=ReadResponse)
    async def edit(request: Request, target_id: str, body: EditStorageTarget) -> Response:
        _no_query(request)
        state, identifier = _state(request, write=True), _target(target_id)
        return await _publish(
            request,
            lambda: rendered(
                request,
                "storage edit",
                state.edit(identifier, body, request.state.principal).model_dump(mode="json"),
            ),
        )

    @app.post(ROOT + "/{target_id}/bind", response_model=ReadResponse)
    async def bind(request: Request, target_id: str, body: BindStorageTarget) -> Response:
        _no_query(request)
        state, identifier = _state(request, write=True), _target(target_id)
        return await _publish(
            request,
            lambda: rendered(
                request,
                "storage bind",
                state.bind(identifier, body, request.state.principal).model_dump(mode="json"),
            ),
        )

    @app.post(ROOT + "/{target_id}/operations", response_model=ReadResponse, status_code=202)
    async def provider_submit(
        request: Request, target_id: str, body: StorageProviderSubmission
    ) -> Response:
        _no_query(request)
        provider, lane = _provider(request, write=True)
        identifier, key = _target(target_id), _key(request)

        def work() -> _PreparedStorage:
            _complete(provider.targets)
            value = lane.submit(provider, identifier, body, request.state.principal, key)
            prepared = rendered(request, "storage provider admit", value.model_dump(mode="json"))
            prepared.response.status_code = 202
            prefix = request.scope.get("root_path", "")
            prepared.response.headers["Location"] = uri_path(
                prefix + PROVIDER_ROOT + "/" + value.operation_id
            )
            return prepared

        return await _publish(request, work)

    @app.get(PROVIDER_ROOT + "/{operation_id}", response_model=ReadResponse)
    async def provider_observe(request: Request, operation_id: str) -> Response:
        _no_query(request)
        provider, _ = _provider(request)
        try:
            identifier = parse_run_id(operation_id)
        except HfcacheError:
            raise RequestError from None

        def work() -> _PreparedStorage:
            _complete(provider.targets)
            return rendered(
                request,
                "storage provider operation",
                provider.get(identifier).model_dump(mode="json"),
            )

        return await _publish(request, work)

    @app.get(LIBRARY_ROOT + "/entries", response_model=ReadResponse)
    async def library_listing(request: Request) -> Response:
        state, library = _state(request), _library(request)
        limit, after = _page(request, server.limits.max_page_size)

        def work() -> _PreparedStorage:
            _complete(state)
            entries = library.list_placements(limit=limit + 1, after=after)
            cursor = entries[limit - 1].repository.selector if len(entries) > limit else None
            value = PlacementLibraryPage(entries=entries[:limit], next_cursor=cursor)
            return rendered(request, "placement library entries", value.model_dump(mode="json"))

        return await _publish(request, work)

    @app.get(LIBRARY_ROOT + "/entry", response_model=ReadResponse)
    async def library_detail(request: Request) -> Response:
        state, library = _state(request), _library(request)
        identity = _identity_query(request)

        def work() -> _PreparedStorage:
            _complete(state)
            value = library.get_placement(identity.type, identity.id)
            return rendered(request, "placement library entry", value.model_dump(mode="json"))

        return await _publish(request, work)

    @app.post(LIBRARY_ROOT + "/entries/save", response_model=ReadResponse)
    async def library_save(request: Request, body: SavePlacementLibraryEntry) -> Response:
        _no_query(request)
        library = _library(request, write=True)
        return await _publish(
            request,
            lambda: rendered(
                request,
                "placement library save",
                library.save_placement(body, request.state.principal).model_dump(mode="json"),
            ),
        )

    @app.post(LIBRARY_ROOT + "/entries/remove", response_model=ReadResponse)
    async def library_remove(request: Request, body: RemoveLibraryEntry) -> Response:
        _no_query(request)
        library = _library(request, write=True)
        return await _publish(
            request,
            lambda: rendered(
                request,
                "placement library remove",
                library.remove_placement(body, request.state.principal).model_dump(mode="json"),
            ),
        )

    @app.get(JOBS_ROOT + "/{job_id}/storage", response_model=ReadResponse)
    async def job_storage(request: Request, job_id: str) -> Response:
        _no_query(request)
        require_capability(request.state.principal, Capability.READ)
        try:
            identifier = parse_run_id(job_id)
        except HfcacheError:
            raise RequestError from None
        library = getattr(request.app.state, "library_state", None)
        storage = getattr(request.app.state, "storage_state", None)
        if storage is None or library is None:
            raise OperationError(code="HFAPI009", status_code=503)

        def work() -> _PreparedStorage:
            from hfcache.storage_job_scope import (  # noqa: PLC0415 - SQL scope observation only
                job_storage_scope_view,
            )

            _complete(storage)
            value = job_storage_scope_view(library.index, identifier)
            return rendered(request, "jobs storage", value.model_dump(mode="json"))

        return await _publish(request, work)
