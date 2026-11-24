"""Fourteen closed tool schemas for explicitly negotiated, target-qualified reads."""

# ruff: noqa: TC001, PLR0913 - public FastMCP schemas require runtime annotations.
from typing import TYPE_CHECKING, Annotated

from mcp.types import ToolAnnotations
from pydantic import Field

from hfcache.catalog_query_models import CatalogQuery
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity
from hfcache.mcp_catalog_tools import (
    Bits,
    Facet,
    Filter,
    QueryText,
    RevisionScope,
    Scope,
    Tags,
    TagSource,
    VariantBytes,
)
from hfcache.mcp_tools import (
    Cursor,
    Identifier,
    ManifestCollection,
    RepositoryType,
    Selectors,
    read_metadata,
)
from hfcache.qualified_read_models import QualifiedRead
from hfcache.services.queries import PublicationQuery, RepositoryQuery
from hfcache.target_identity import TargetId

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastmcp import FastMCP

    from hfcache.services.qualified_queries import QualifiedQueries, QualifiedResult

    type ExecuteQualified = Callable[
        [Callable[[QualifiedQueries], QualifiedResult]], Awaitable[QualifiedRead]
    ]


def install_qualified_tools(
    server: FastMCP, execute: ExecuteQualified, *, max_page_size: int
) -> None:
    """Register only the reviewed read operations against the shared metadata admission pool."""
    hints = ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    )
    output_schema = QualifiedRead.model_json_schema()

    async def read(
        operation: Callable[[QualifiedQueries], QualifiedResult], command: str | None = None
    ) -> QualifiedRead:
        result = await read_metadata(execute(operation), output_model=QualifiedRead)
        if command is None:
            return result
        return result.model_copy(
            update={"envelope": result.envelope.model_copy(update={"command": command})}
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_archive_status(
        selectors: Selectors | None = None,
        repository_type: RepositoryType | None = None,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
        *,
        target_id: TargetId | None = None,
        desired_target_id: TargetId | None = None,
    ) -> QualifiedRead:
        """Read archive state and a bounded repository page; unknown confidence stays unknown."""
        query = RepositoryQuery(tuple(selectors or ()), repository_type, revisions=False)
        return await read(
            lambda reads: reads.inventory(
                query,
                mode="status",
                limit=limit,
                cursor=cursor,
                target_id=target_id,
                desired_target_id=desired_target_id,
            )
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def list_repositories(
        selectors: Selectors | None = None,
        repository_type: RepositoryType | None = None,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
        *,
        target_id: TargetId | None = None,
        desired_target_id: TargetId | None = None,
    ) -> QualifiedRead:
        """List a canonical published inventory page, including unmanaged repositories."""
        query = RepositoryQuery(tuple(selectors or ()), repository_type, revisions=False)
        return await read(
            lambda reads: reads.inventory(
                query,
                mode="repositories",
                limit=limit,
                cursor=cursor,
                target_id=target_id,
                desired_target_id=desired_target_id,
            )
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def list_revisions(
        selectors: Selectors | None = None,
        repository_type: RepositoryType | None = None,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
        *,
        target_id: TargetId | None = None,
        desired_target_id: TargetId | None = None,
    ) -> QualifiedRead:
        """List a bounded canonical page of exact retained publication identities and confidence."""
        query = RepositoryQuery(tuple(selectors or ()), repository_type, revisions=True)
        return await read(
            lambda reads: reads.inventory(
                query,
                mode="revisions",
                limit=limit,
                cursor=cursor,
                target_id=target_id,
                desired_target_id=desired_target_id,
            )
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_current_reference(
        repository_type: RepositoryType,
        repository_id: Identifier,
        *,
        target_id: TargetId,
    ) -> QualifiedRead:
        """Read and pin the current exact publication; locators are relative to published/."""
        return await read(
            lambda reads: reads.reference(
                RepositoryIdentity.of(repository_type, repository_id), target_id=target_id
            )
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_revision_manifest(  # noqa: PLR0917 - exact publication and page fields
        repository_type: RepositoryType,
        repository_id: Identifier,
        commit_sha: Identifier,
        publication_id: Identifier,
        collection: ManifestCollection = "files",
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
        *,
        target_id: TargetId,
    ) -> QualifiedRead:
        """Read a pinned manifest header and file/dependency page; never substitute an instance."""
        return await read(
            lambda reads: reads.manifest_collection(
                PublicationQuery(
                    RepositoryIdentity.of(repository_type, repository_id),
                    CommitSha(commit_sha),
                    PublicationId(publication_id),
                ),
                collection,
                limit=limit,
                cursor=cursor,
                target_id=target_id,
            )
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def list_run_reports(
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
        *,
        target_id: TargetId | None = None,
    ) -> QualifiedRead:
        """List a bounded page of existing report IDs; no run is executed or evidence rebuilt."""
        return await read(
            lambda reads: reads.list_reports(limit=limit, cursor=cursor, target_id=target_id)
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_run_report(
        run_id: Identifier,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
        *,
        target_id: TargetId,
    ) -> QualifiedRead:
        """Read an existing run, recovery or verification report header and primary records page."""
        return await read(
            lambda reads: reads.read_report(
                run_id, verification_only=False, limit=limit, cursor=cursor, target_id=target_id
            )
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_verification_report(
        run_id: Identifier,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
        *,
        target_id: TargetId,
    ) -> QualifiedRead:
        """Read verification evidence by run ID; never hash files or persist verification."""
        return await read(
            lambda reads: reads.read_report(
                run_id, verification_only=True, limit=limit, cursor=cursor, target_id=target_id
            )
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def estimate_verification(*, target_id: TargetId) -> QualifiedRead:
        """Estimate verification cost from metadata/stat reads; no hashing, Hub or writes."""
        return await read(lambda reads: reads.estimate(target_id=target_id))

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def search_models(
        *,
        target_id: TargetId | None = None,
        desired_target_id: TargetId | None = None,
        q: QueryText = "",
        tags_all: Tags | None = None,
        tags_any: Tags | None = None,
        tag_source: TagSource = "current_or_last_observed",
        scope: Scope = "archived",
        revision_scope: RevisionScope = "current",
        format: Filter | None = None,  # noqa: A002 - public catalog field
        quantization: Filter | None = None,
        quantization_method: Filter | None = None,
        bits: Bits | None = None,
        max_variant_bytes: VariantBytes | None = None,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
    ) -> QualifiedRead:
        """Search local labels and one complete model variant; coverage stays explicit."""
        return await read(
            lambda reads: reads.search(
                CatalogQuery(
                    repository_type="model",
                    q=q,
                    tags_all=tuple(tags_all or ()),
                    tags_any=tuple(tags_any or ()),
                    tag_source=tag_source,
                    scope=scope,
                    revision_scope=revision_scope,
                    format=format,
                    quantization=quantization,
                    quantization_method=quantization_method,
                    bits=bits,
                    max_variant_bytes=max_variant_bytes,
                    limit=limit,
                    cursor=cursor,
                ),
                target_id=target_id,
                desired_target_id=desired_target_id,
            ),
            "search_models",
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def search_datasets(
        *,
        target_id: TargetId | None = None,
        desired_target_id: TargetId | None = None,
        q: QueryText = "",
        tags_all: Tags | None = None,
        tags_any: Tags | None = None,
        tag_source: TagSource = "current_or_last_observed",
        scope: Scope = "archived",
        revision_scope: RevisionScope = "current",
        format: Filter | None = None,  # noqa: A002 - public catalog field
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
    ) -> QualifiedRead:
        """Search local dataset labels and attributed static formats; never execute a loader."""
        return await read(
            lambda reads: reads.search(
                CatalogQuery(
                    repository_type="dataset",
                    q=q,
                    tags_all=tuple(tags_all or ()),
                    tags_any=tuple(tags_any or ()),
                    tag_source=tag_source,
                    scope=scope,
                    revision_scope=revision_scope,
                    format=format,
                    limit=limit,
                    cursor=cursor,
                ),
                target_id=target_id,
                desired_target_id=desired_target_id,
            ),
            "search_datasets",
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_catalog_entry(
        repository_type: RepositoryType,
        repository_id: Identifier,
        *,
        target_id: TargetId | None = None,
        desired_target_id: TargetId | None = None,
        revision_scope: RevisionScope = "current",
        commit_sha: Identifier | None = None,
        publication_id: Identifier | None = None,
    ) -> QualifiedRead:
        """Read catalog provenance and coverage for one repository or exact paired publication."""
        return await read(
            lambda reads: reads.detail(
                RepositoryIdentity.of(repository_type, repository_id),
                revision_scope=revision_scope,
                commit_sha=commit_sha,
                publication_id=publication_id,
                target_id=target_id,
                desired_target_id=desired_target_id,
            ),
            "get_catalog_entry",
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def list_model_variants(
        repository_id: Identifier,
        *,
        target_id: TargetId,
        revision_scope: RevisionScope = "current",
        commit_sha: Identifier | None = None,
        publication_id: Identifier | None = None,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
    ) -> QualifiedRead:
        """List exact model variants with completeness and provenance; never read payloads."""
        return await read(
            lambda reads: reads.variants(
                RepositoryIdentity.of("model", repository_id),
                revision_scope=revision_scope,
                commit_sha=commit_sha,
                publication_id=publication_id,
                limit=limit,
                cursor=cursor,
                target_id=target_id,
            ),
            "list_model_variants",
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_catalog_facets(
        facet: Facet,
        *,
        target_id: TargetId | None = None,
        desired_target_id: TargetId | None = None,
        repository_type: RepositoryType | None = None,
        q: QueryText = "",
        tags_all: Tags | None = None,
        tags_any: Tags | None = None,
        tag_source: TagSource = "current_or_last_observed",
        scope: Scope = "archived",
        revision_scope: RevisionScope = "current",
        format: Filter | None = None,  # noqa: A002 - public catalog field
        quantization: Filter | None = None,
        quantization_method: Filter | None = None,
        bits: Bits | None = None,
        max_variant_bytes: VariantBytes | None = None,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
    ) -> QualifiedRead:
        """Count distinct matching repositories by facet, preserving incomplete coverage."""
        return await read(
            lambda reads: reads.facets(
                CatalogQuery(
                    repository_type=repository_type,
                    q=q,
                    tags_all=tuple(tags_all or ()),
                    tags_any=tuple(tags_any or ()),
                    tag_source=tag_source,
                    scope=scope,
                    revision_scope=revision_scope,
                    format=format,
                    quantization=quantization,
                    quantization_method=quantization_method,
                    bits=bits,
                    max_variant_bytes=max_variant_bytes,
                    limit=limit,
                    cursor=cursor,
                ),
                facet,
                target_id=target_id,
                desired_target_id=desired_target_id,
            ),
            "get_catalog_facets",
        )
