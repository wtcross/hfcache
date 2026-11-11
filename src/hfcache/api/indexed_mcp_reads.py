"""Fourteen named indexed MCP reads with no request or mutation capability."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity
from hfcache.services.queries import PublicationQuery, RepositoryQuery

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from hfcache.catalog_query_models import CatalogQuery, Facet
    from hfcache.mcp_tools import ManifestCollection, RepositoryType
    from hfcache.read_models import IndexedRead
    from hfcache.services.indexed_queries import IndexedQueries, IndexedResult

    type ExecuteIndexed = Callable[
        [Callable[[IndexedQueries], IndexedResult]], Awaitable[IndexedRead]
    ]


class IndexedMetadataReadAdapter:
    """Expose the existing nine metadata names through a bounded SQL reader."""

    __slots__ = ("_execute",)

    def __init__(self, execute: ExecuteIndexed) -> None:
        self._execute = execute

    async def get_archive_status(
        self,
        selectors: list[str] | None = None,
        repository_type: RepositoryType | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> IndexedRead:
        return await self._execute(
            lambda reads: reads.inventory(
                RepositoryQuery(tuple(selectors or ()), repository_type),
                mode="status",
                limit=limit,
                cursor=cursor,
            )
        )

    async def list_repositories(
        self,
        selectors: list[str] | None = None,
        repository_type: RepositoryType | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> IndexedRead:
        return await self._execute(
            lambda reads: reads.inventory(
                RepositoryQuery(tuple(selectors or ()), repository_type),
                mode="repositories",
                limit=limit,
                cursor=cursor,
            )
        )

    async def list_revisions(
        self,
        selectors: list[str] | None = None,
        repository_type: RepositoryType | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> IndexedRead:
        return await self._execute(
            lambda reads: reads.inventory(
                RepositoryQuery(tuple(selectors or ()), repository_type, revisions=True),
                mode="revisions",
                limit=limit,
                cursor=cursor,
            )
        )

    async def get_current_reference(
        self, repository_type: RepositoryType, repository_id: str
    ) -> IndexedRead:
        return await self._execute(
            lambda reads: reads.reference(RepositoryIdentity.of(repository_type, repository_id))
        )

    async def get_revision_manifest(  # noqa: PLR0913, PLR0917 - existing exact publication tool
        self,
        repository_type: RepositoryType,
        repository_id: str,
        commit_sha: str,
        publication_id: str,
        collection: ManifestCollection = "files",
        limit: int | None = None,
        cursor: str | None = None,
    ) -> IndexedRead:
        return await self._execute(
            lambda reads: reads.manifest_collection(
                PublicationQuery(
                    RepositoryIdentity.of(repository_type, repository_id),
                    CommitSha(commit_sha),
                    PublicationId(publication_id),
                ),
                collection,
                limit=limit,
                cursor=cursor,
            )
        )

    async def list_run_reports(
        self, limit: int | None = None, cursor: str | None = None
    ) -> IndexedRead:
        return await self._execute(lambda reads: reads.list_reports(limit=limit, cursor=cursor))

    async def get_run_report(
        self, run_id: str, limit: int | None = None, cursor: str | None = None
    ) -> IndexedRead:
        return await self._execute(
            lambda reads: reads.read_report(run_id, limit=limit, cursor=cursor)
        )

    async def get_verification_report(
        self, run_id: str, limit: int | None = None, cursor: str | None = None
    ) -> IndexedRead:
        return await self._execute(
            lambda reads: reads.read_report(
                run_id, verification_only=True, limit=limit, cursor=cursor
            )
        )

    async def estimate_verification(self) -> IndexedRead:
        return await self._execute(lambda reads: reads.estimate())


class IndexedCatalogReadAdapter:
    """Preserve the five catalog tool envelopes while using indexed query methods."""

    __slots__ = ("_execute",)

    def __init__(self, execute: ExecuteIndexed) -> None:
        self._execute = execute

    async def _read(
        self, command: str, operation: Callable[[IndexedQueries], IndexedResult]
    ) -> IndexedRead:
        frame = await self._execute(operation)
        return frame.model_copy(
            update={"envelope": frame.envelope.model_copy(update={"command": command})}
        )

    async def search_models(self, query: CatalogQuery) -> IndexedRead:
        return await self._read("search_models", lambda reads: reads.search(query))

    async def search_datasets(self, query: CatalogQuery) -> IndexedRead:
        return await self._read("search_datasets", lambda reads: reads.search(query))

    async def get_catalog_entry(
        self,
        identity: RepositoryIdentity,
        revision_scope: Literal["current", "retained"],
        commit_sha: str | None,
        publication_id: str | None,
    ) -> IndexedRead:
        return await self._read(
            "get_catalog_entry",
            lambda reads: reads.detail(
                identity,
                revision_scope=revision_scope,
                commit_sha=commit_sha,
                publication_id=publication_id,
            ),
        )

    async def list_model_variants(  # noqa: PLR0913, PLR0917 - existing exact publication tool
        self,
        identity: RepositoryIdentity,
        revision_scope: Literal["current", "retained"],
        commit_sha: str | None,
        publication_id: str | None,
        limit: int | None,
        cursor: str | None,
    ) -> IndexedRead:
        return await self._read(
            "list_model_variants",
            lambda reads: reads.variants(
                identity,
                revision_scope=revision_scope,
                commit_sha=commit_sha,
                publication_id=publication_id,
                limit=limit,
                cursor=cursor,
            ),
        )

    async def get_catalog_facets(self, facet: Facet, query: CatalogQuery) -> IndexedRead:
        return await self._read("get_catalog_facets", lambda reads: reads.facets(query, facet))
