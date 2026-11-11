"""Explicit schema-2 routes over the app-owned SQLite query capability."""

from typing import TYPE_CHECKING, Literal, Protocol, cast

from fastapi import Request  # noqa: TC002 - route annotation resolution
from starlette.responses import Response  # noqa: TC002 - route annotation resolution

from hfcache.api.catalog import FILTERS, REPEATED, _arguments, _exact
from hfcache.catalog_query_models import CatalogQuery
from hfcache.errors import RequestError
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity, RunId
from hfcache.read_models import IndexedRead, ReadProfile
from hfcache.services.queries import PublicationQuery, RepositoryQuery

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

    from hfcache.api.models import PageQuery
    from hfcache.catalog_query_models import Facet
    from hfcache.services.indexed_queries import IndexedQueries, IndexedResult

PREFIX = "/api/v2"
_FACETS = frozenset({"tag", "format", "quantization_method", "quantization"})


class ExecuteIndexed(Protocol):
    async def __call__(
        self, request: Request, read: Callable[[IndexedQueries], IndexedResult]
    ) -> Response: ...


class ParsePage(Protocol):
    def __call__(self, request: Request, *, repositories: bool) -> PageQuery: ...


def _no_query(request: Request) -> None:
    if request.query_params:
        raise RequestError


def install_indexed_routes(  # noqa: PLR0915 - fixed authenticated route registrations
    app: FastAPI,
    execute: ExecuteIndexed,
    page_query: ParsePage,
    profile: Callable[[Request], Response],
) -> None:
    """Install a distinct namespace whose handlers never acquire archive readers."""

    @app.get(PREFIX + "/read-profile", response_model=ReadProfile)
    async def read_profile(request: Request) -> Response:
        _no_query(request)
        return profile(request)

    @app.get(PREFIX + "/library", response_model=IndexedRead)
    async def library(request: Request) -> Response:
        values = _arguments(request, FILTERS | {"facet"}, repeated={**REPEATED, "facet": "facets"})
        facets = values.pop("facets", [])
        if len(facets) > len(_FACETS) or len(set(facets)) != len(facets):
            raise RequestError
        if any(value not in _FACETS for value in facets):
            raise RequestError
        selected = cast("tuple[Facet, ...]", tuple(facets))
        query = CatalogQuery(**values)
        return await execute(request, lambda reads: reads.library(query, selected))

    @app.get(PREFIX + "/catalog/search", response_model=IndexedRead)
    async def search(request: Request) -> Response:
        query = CatalogQuery(**_arguments(request, FILTERS))
        return await execute(request, lambda reads: reads.search(query))

    @app.get(PREFIX + "/catalog/facets", response_model=IndexedRead)
    async def facets(request: Request) -> Response:
        values = _arguments(request, FILTERS | {"facet"})
        facet = values.pop("facet", None)
        if facet not in _FACETS:
            raise RequestError
        query = CatalogQuery(**values)
        return await execute(request, lambda reads: reads.facets(query, cast("Facet", facet)))

    @app.get(
        PREFIX + "/catalog/repositories/{repository_type}/{namespace}/{name}",
        response_model=IndexedRead,
    )
    async def detail(request: Request, repository_type: str, namespace: str, name: str) -> Response:
        identity = RepositoryIdentity.of(repository_type, f"{namespace}/{name}")
        values = _exact(request, paged=False)
        return await execute(request, lambda reads: reads.detail(identity, **values))

    @app.get(
        PREFIX + "/catalog/repositories/{repository_type}/{namespace}/{name}/variants",
        response_model=IndexedRead,
    )
    async def variants(
        request: Request, repository_type: str, namespace: str, name: str
    ) -> Response:
        identity = RepositoryIdentity.of(repository_type, f"{namespace}/{name}")
        if identity.type != "model":
            raise RequestError
        values = _exact(request, paged=True)
        return await execute(request, lambda reads: reads.variants(identity, **values))

    async def inventory(
        request: Request, mode: Literal["status", "repositories", "revisions"]
    ) -> Response:
        page = page_query(request, repositories=True)
        query = RepositoryQuery(page.selectors, page.repository_type, revisions=mode == "revisions")
        return await execute(
            request,
            lambda reads: reads.inventory(query, mode=mode, limit=page.limit, cursor=page.cursor),
        )

    @app.get(PREFIX + "/status", response_model=IndexedRead)
    async def status(request: Request) -> Response:
        return await inventory(request, "status")

    @app.get(PREFIX + "/repositories", response_model=IndexedRead)
    async def repositories(request: Request) -> Response:
        return await inventory(request, "repositories")

    @app.get(PREFIX + "/repositories/revisions", response_model=IndexedRead)
    async def revisions(request: Request) -> Response:
        return await inventory(request, "revisions")

    @app.get(PREFIX + "/health", response_model=IndexedRead)
    async def health(request: Request) -> Response:
        _no_query(request)
        return await execute(request, lambda reads: reads.health())

    @app.get(PREFIX + "/verification/estimate", response_model=IndexedRead)
    async def estimate(request: Request) -> Response:
        _no_query(request)
        return await execute(request, lambda reads: reads.estimate())

    @app.get(PREFIX + "/runs", response_model=IndexedRead)
    async def runs(request: Request) -> Response:
        page = page_query(request, repositories=False)
        return await execute(
            request, lambda reads: reads.list_reports(limit=page.limit, cursor=page.cursor)
        )

    @app.get(PREFIX + "/runs/{run_id}", response_model=IndexedRead)
    async def report(request: Request, run_id: str) -> Response:
        RunId(run_id)
        page = page_query(request, repositories=False)
        return await execute(
            request,
            lambda reads: reads.read_report(run_id, limit=page.limit, cursor=page.cursor),
        )

    @app.get(
        PREFIX + "/repositories/{repository_type}/{namespace}/{name}/references/{revision}",
        response_model=IndexedRead,
    )
    async def reference(
        request: Request, repository_type: str, namespace: str, name: str, revision: str
    ) -> Response:
        _no_query(request)
        identity = RepositoryIdentity.of(repository_type, f"{namespace}/{name}")
        sha = None if revision == "current" else CommitSha(revision)
        return await execute(request, lambda reads: reads.reference(identity, sha))

    publication_path = PREFIX + "/repositories/{repository_type}/{namespace}/{name}"

    @app.get(
        publication_path + "/manifests/{commit_sha}/{publication_id}",
        response_model=IndexedRead,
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
        _no_query(request)
        selected = _publication(repository_type, namespace, name, commit_sha, publication_id)
        return await execute(request, lambda reads: reads.manifest(selected))

    @app.get(
        publication_path + "/publications/{commit_sha}/{publication_id}/files",
        response_model=IndexedRead,
    )
    @app.get(
        publication_path + "/publications/{commit_sha}/{publication_id}/dependencies",
        response_model=IndexedRead,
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
        page = page_query(request, repositories=False)
        return await execute(
            request,
            lambda reads: reads.manifest_collection(
                selected,
                collection,
                limit=page.limit,
                cursor=page.cursor,
            ),
        )

    @app.get(
        publication_path + "/publications/{commit_sha}/{publication_id}/card",
        response_model=IndexedRead,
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
        _no_query(request)
        selected = _publication(repository_type, namespace, name, commit_sha, publication_id)
        return await execute(request, lambda reads: reads.card(selected))


def _publication(
    repository_type: str, namespace: str, name: str, commit_sha: str, publication_id: str
) -> PublicationQuery:
    return PublicationQuery(
        RepositoryIdentity.of(repository_type, f"{namespace}/{name}"),
        CommitSha(commit_sha),
        PublicationId(publication_id),
    )
