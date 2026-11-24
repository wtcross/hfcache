"""Explicit target-qualified schema-3 routes over the app-owned SQLite query capability."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol, cast

from fastapi import Request
from starlette.datastructures import QueryParams
from starlette.responses import Response  # noqa: TC002 - route annotation resolution

from hfcache.api.catalog import FILTERS, REPEATED, _arguments, _exact
from hfcache.api.indexed_reads import _FACETS, ParsePage, _no_query, _publication
from hfcache.catalog_query_models import CatalogQuery
from hfcache.errors import RequestError
from hfcache.identity import CommitSha, RepositoryIdentity, RunId
from hfcache.qualified_read_models import QualifiedRead, QualifiedReadProfile
from hfcache.qualified_selection import target_argument
from hfcache.services.queries import RepositoryQuery

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

    from hfcache.catalog_query_models import Facet
    from hfcache.services.qualified_queries import QualifiedQueries, QualifiedResult

PREFIX = "/api/v3/reads"


class ExecuteQualified(Protocol):
    async def __call__(
        self, request: Request, read: Callable[[QualifiedQueries], QualifiedResult]
    ) -> Response: ...


@dataclass(frozen=True, slots=True)
class _Scope:
    target: str | None
    desired: str | None
    verification: bool
    parameters: Request

    def require_target(self) -> str:
        if self.target is None:
            raise RequestError
        return self.target


def _scope(request: Request, *, desired: bool = False, report: bool = False) -> _Scope:
    """Remove only reviewed scope arguments before applying the ordinary query grammar."""
    params = request.query_params
    names = {"target_id"}
    if desired:
        names.add("desired_target_id")
    if report:
        names.add("report_type")
    if any(len(params.getlist(key)) > 1 for key in names):
        raise RequestError
    kind = params.get("report_type") if report else None
    if kind not in {None, "verification"}:
        raise RequestError
    remaining = QueryParams([(k, v) for k, v in params.multi_items() if k not in names])
    # This read-only view is for parsing only. Dispatch and auth keep the original request.
    view = Request({**request.scope, "query_string": str(remaining).encode("ascii")})
    return _Scope(
        target_argument(params.get("target_id")),
        target_argument(params.get("desired_target_id")) if desired else None,
        kind == "verification",
        view,
    )


def install_qualified_routes(  # noqa: PLR0915 - fixed authenticated route registrations
    app: FastAPI,
    execute: ExecuteQualified,
    page_query: ParsePage,
    profile: Callable[[Request], Response],
) -> None:
    """Install a distinct namespace whose handlers never acquire archive readers."""

    @app.get(PREFIX + "/profile", response_model=QualifiedReadProfile)
    async def read_profile(request: Request) -> Response:
        _no_query(request)
        return profile(request)

    @app.get(PREFIX + "/library", response_model=QualifiedRead)
    async def library(request: Request) -> Response:
        selection = _scope(request, desired=True)
        values = _arguments(
            selection.parameters, FILTERS | {"facet"}, repeated={**REPEATED, "facet": "facets"}
        )
        facets = values.pop("facets", [])
        if len(facets) > len(_FACETS) or len(set(facets)) != len(facets):
            raise RequestError
        if any(value not in _FACETS for value in facets):
            raise RequestError
        selected = cast("tuple[Facet, ...]", tuple(facets))
        query = CatalogQuery(**values)
        return await execute(
            request,
            lambda reads: reads.library(
                query, selected, target_id=selection.target, desired_target_id=selection.desired
            ),
        )

    @app.get(PREFIX + "/catalog/search", response_model=QualifiedRead)
    async def search(request: Request) -> Response:
        selection = _scope(request, desired=True)
        query = CatalogQuery(**_arguments(selection.parameters, FILTERS))
        return await execute(
            request,
            lambda reads: reads.search(
                query, target_id=selection.target, desired_target_id=selection.desired
            ),
        )

    @app.get(PREFIX + "/catalog/facets", response_model=QualifiedRead)
    async def facets(request: Request) -> Response:
        selection = _scope(request, desired=True)
        values = _arguments(selection.parameters, FILTERS | {"facet"})
        facet = values.pop("facet", None)
        if facet not in _FACETS:
            raise RequestError
        query = CatalogQuery(**values)
        return await execute(
            request,
            lambda reads: reads.facets(
                query,
                cast("Facet", facet),
                target_id=selection.target,
                desired_target_id=selection.desired,
            ),
        )

    @app.get(
        PREFIX + "/catalog/repositories/{repository_type}/{namespace}/{name}",
        response_model=QualifiedRead,
    )
    async def detail(request: Request, repository_type: str, namespace: str, name: str) -> Response:
        identity = RepositoryIdentity.of(repository_type, f"{namespace}/{name}")
        selection = _scope(request, desired=True)
        values = _exact(selection.parameters, paged=False)
        if values.get("commit_sha") is not None:
            selection.require_target()
        return await execute(
            request,
            lambda reads: reads.detail(
                identity, target_id=selection.target, desired_target_id=selection.desired, **values
            ),
        )

    @app.get(
        PREFIX + "/catalog/repositories/{repository_type}/{namespace}/{name}/variants",
        response_model=QualifiedRead,
    )
    async def variants(
        request: Request, repository_type: str, namespace: str, name: str
    ) -> Response:
        identity = RepositoryIdentity.of(repository_type, f"{namespace}/{name}")
        if identity.type != "model":
            raise RequestError
        selection = _scope(request)
        target = selection.require_target()
        values = _exact(selection.parameters, paged=True)
        return await execute(
            request, lambda reads: reads.variants(identity, target_id=target, **values)
        )

    async def inventory(
        request: Request, mode: Literal["status", "repositories", "revisions"]
    ) -> Response:
        selection = _scope(request, desired=True)
        page = page_query(selection.parameters, repositories=True)
        query = RepositoryQuery(page.selectors, page.repository_type, revisions=mode == "revisions")
        return await execute(
            request,
            lambda reads: reads.inventory(
                query,
                mode=mode,
                limit=page.limit,
                cursor=page.cursor,
                target_id=selection.target,
                desired_target_id=selection.desired,
            ),
        )

    @app.get(PREFIX + "/status", response_model=QualifiedRead)
    async def status(request: Request) -> Response:
        return await inventory(request, "status")

    @app.get(PREFIX + "/repositories", response_model=QualifiedRead)
    async def repositories(request: Request) -> Response:
        return await inventory(request, "repositories")

    @app.get(PREFIX + "/repositories/revisions", response_model=QualifiedRead)
    async def revisions(request: Request) -> Response:
        return await inventory(request, "revisions")

    @app.get(PREFIX + "/health", response_model=QualifiedRead)
    async def health(request: Request) -> Response:
        selection = _scope(request)
        target = selection.require_target()
        _no_query(selection.parameters)
        return await execute(request, lambda reads: reads.health(target_id=target))

    @app.get(PREFIX + "/verification/estimate", response_model=QualifiedRead)
    async def estimate(request: Request) -> Response:
        selection = _scope(request)
        target = selection.require_target()
        _no_query(selection.parameters)
        return await execute(request, lambda reads: reads.estimate(target_id=target))

    @app.get(PREFIX + "/runs", response_model=QualifiedRead)
    async def runs(request: Request) -> Response:
        selection = _scope(request)
        page = page_query(selection.parameters, repositories=False)
        return await execute(
            request,
            lambda reads: reads.list_reports(
                limit=page.limit, cursor=page.cursor, target_id=selection.target
            ),
        )

    @app.get(PREFIX + "/runs/{run_id}", response_model=QualifiedRead)
    async def report(request: Request, run_id: str) -> Response:
        RunId(run_id)
        selection = _scope(request, report=True)
        target = selection.require_target()
        page = page_query(selection.parameters, repositories=False)
        return await execute(
            request,
            lambda reads: reads.read_report(
                run_id,
                limit=page.limit,
                cursor=page.cursor,
                verification_only=selection.verification,
                target_id=target,
            ),
        )

    @app.get(
        PREFIX + "/repositories/{repository_type}/{namespace}/{name}/references/{revision}",
        response_model=QualifiedRead,
    )
    async def reference(
        request: Request, repository_type: str, namespace: str, name: str, revision: str
    ) -> Response:
        selection = _scope(request)
        target = selection.require_target()
        _no_query(selection.parameters)
        identity = RepositoryIdentity.of(repository_type, f"{namespace}/{name}")
        sha = None if revision == "current" else CommitSha(revision)
        return await execute(
            request, lambda reads: reads.reference(identity, sha, target_id=target)
        )

    publication_path = PREFIX + "/repositories/{repository_type}/{namespace}/{name}"

    @app.get(
        publication_path + "/manifests/{commit_sha}/{publication_id}",
        response_model=QualifiedRead,
    )
    async def manifest(  # noqa: PLR0913 - exact immutable path components
        request: Request,
        *,
        repository_type: str,
        namespace: str,
        name: str,
        commit_sha: str,
        publication_id: str,
    ) -> Response:
        selection = _scope(request)
        target = selection.require_target()
        _no_query(selection.parameters)
        selected = _publication(repository_type, namespace, name, commit_sha, publication_id)
        return await execute(request, lambda reads: reads.manifest(selected, target_id=target))

    @app.get(
        publication_path + "/publications/{commit_sha}/{publication_id}/files",
        response_model=QualifiedRead,
    )
    @app.get(
        publication_path + "/publications/{commit_sha}/{publication_id}/dependencies",
        response_model=QualifiedRead,
    )
    async def publication_collection(  # noqa: PLR0913 - exact immutable path components
        request: Request,
        *,
        repository_type: str,
        namespace: str,
        name: str,
        commit_sha: str,
        publication_id: str,
    ) -> Response:
        selected = _publication(repository_type, namespace, name, commit_sha, publication_id)
        collection = cast("Literal['files', 'dependencies']", request.url.path.rsplit("/", 1)[-1])
        selection = _scope(request)
        target = selection.require_target()
        page = page_query(selection.parameters, repositories=False)
        return await execute(
            request,
            lambda reads: reads.manifest_collection(
                selected,
                collection,
                target_id=target,
                limit=page.limit,
                cursor=page.cursor,
            ),
        )

    @app.get(
        publication_path + "/publications/{commit_sha}/{publication_id}/card",
        response_model=QualifiedRead,
    )
    async def card(  # noqa: PLR0913 - exact immutable path components
        request: Request,
        *,
        repository_type: str,
        namespace: str,
        name: str,
        commit_sha: str,
        publication_id: str,
    ) -> Response:
        selection = _scope(request)
        target = selection.require_target()
        _no_query(selection.parameters)
        selected = _publication(repository_type, namespace, name, commit_sha, publication_id)
        return await execute(request, lambda reads: reads.card(selected, target_id=target))
