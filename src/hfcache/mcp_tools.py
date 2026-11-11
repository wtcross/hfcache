"""Nine explicit metadata adapters; this module receives read methods only.

No ASGI request, SDK context, command service, Hub client, credential resolver or
writable storage object is passed to a tool function. Annotations are hints;
the named read port and the installed boundary enforce the capability.
"""

import re
from typing import TYPE_CHECKING, Annotated, Literal, Protocol

from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from hfcache.errors import CodedError, HfcacheError, SafetyError
from hfcache.read_models import IndexedRead
from hfcache.services.mcp_queries import MetadataRead

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastmcp import FastMCP

METADATA_TOOL_NAMES = frozenset(
    {
        "get_archive_status",
        "list_repositories",
        "list_revisions",
        "get_current_reference",
        "get_revision_manifest",
        "list_run_reports",
        "get_run_report",
        "get_verification_report",
        "estimate_verification",
    }
)

CATALOG_TOOL_NAMES = frozenset(
    {
        "search_models",
        "search_datasets",
        "get_catalog_entry",
        "list_model_variants",
        "get_catalog_facets",
    }
)
TOOL_NAMES = METADATA_TOOL_NAMES | CATALOG_TOOL_NAMES

RepositoryType = Literal["model", "dataset"]
ManifestCollection = Literal["files", "dependencies"]
Identifier = Annotated[str, Field(min_length=1, max_length=256)]
Selectors = Annotated[list[Identifier], Field(max_length=64)]
Cursor = Annotated[str, Field(min_length=1, max_length=256)]
_CODE = re.compile(r"HF(?:CFG|ARG|API|MNT|TXN|HUB|SYN|VER|RET|WRN|DEP)[0-9]{3}")

type ToolRead = MetadataRead | IndexedRead
type ReadOutputModel = type[MetadataRead] | type[IndexedRead]


class MetadataReadPort(Protocol):
    """Only nine async reads, with no generic dispatch or execution authority."""

    async def get_archive_status(
        self,
        selectors: list[str] | None = None,
        repository_type: RepositoryType | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> ToolRead: ...

    async def list_repositories(
        self,
        selectors: list[str] | None = None,
        repository_type: RepositoryType | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> ToolRead: ...

    async def list_revisions(
        self,
        selectors: list[str] | None = None,
        repository_type: RepositoryType | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> ToolRead: ...

    async def get_current_reference(
        self,
        repository_type: RepositoryType,
        repository_id: str,
    ) -> ToolRead: ...

    async def get_revision_manifest(  # noqa: PLR0913, PLR0917 - exact publication and page fields
        self,
        repository_type: RepositoryType,
        repository_id: str,
        commit_sha: str,
        publication_id: str,
        collection: ManifestCollection = "files",
        limit: int | None = None,
        cursor: str | None = None,
    ) -> ToolRead: ...

    async def list_run_reports(
        self,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> ToolRead: ...

    async def get_run_report(
        self,
        run_id: str,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> ToolRead: ...

    async def get_verification_report(
        self,
        run_id: str,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> ToolRead: ...

    async def estimate_verification(self) -> ToolRead: ...


async def read_metadata(
    work: Awaitable[ToolRead] | Callable[[], Awaitable[ToolRead]],
    *,
    output_model: ReadOutputModel | None = None,
) -> ToolRead:
    try:
        result = await (work() if callable(work) else work)
        if output_model is not None and type(result) is not output_model:
            message = "MCP metadata read profile disagrees with its output schema"
            raise SafetyError.single(message, code="HFAPI009")
    except CodedError as error:
        code = error.code if _CODE.fullmatch(error.code) else "HFAPI008"
        message = code + ": metadata query failed"
        raise ToolError(message) from None
    except HfcacheError as error:
        codes = dict.fromkeys(
            problem.code for problem in error.problems if _CODE.fullmatch(problem.code)
        )
        message = ",".join(codes or {"HFAPI008": None}) + ": metadata query failed"
        raise ToolError(message) from None
    return result


def install_read_tools(
    server: FastMCP,
    reads: MetadataReadPort,
    *,
    max_page_size: int,
    output_model: ReadOutputModel = MetadataRead,
) -> None:
    """Register a closed allowlist with strict schemas and explicit safe hints."""
    hints = ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    )
    output_schema = output_model.model_json_schema()

    async def read(work: Awaitable[ToolRead] | Callable[[], Awaitable[ToolRead]]) -> ToolRead:
        return await read_metadata(work, output_model=output_model)

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_archive_status(
        selectors: Selectors | None = None,
        repository_type: RepositoryType | None = None,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
    ) -> ToolRead:
        """Read archive state and a bounded repository page; unknown confidence stays unknown."""
        return await read(reads.get_archive_status(selectors, repository_type, limit, cursor))

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def list_repositories(
        selectors: Selectors | None = None,
        repository_type: RepositoryType | None = None,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
    ) -> ToolRead:
        """List a canonical published inventory page, including unmanaged repositories."""
        return await read(reads.list_repositories(selectors, repository_type, limit, cursor))

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def list_revisions(
        selectors: Selectors | None = None,
        repository_type: RepositoryType | None = None,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
    ) -> ToolRead:
        """List a bounded canonical page of exact retained publication identities and confidence."""
        return await read(reads.list_revisions(selectors, repository_type, limit, cursor))

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_current_reference(
        repository_type: RepositoryType,
        repository_id: Identifier,
    ) -> ToolRead:
        """Read and pin the current exact publication; locators are relative to published/."""
        return await read(reads.get_current_reference(repository_type, repository_id))

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_revision_manifest(  # noqa: PLR0913, PLR0917 - exact publication and page fields
        repository_type: RepositoryType,
        repository_id: Identifier,
        commit_sha: Identifier,
        publication_id: Identifier,
        collection: ManifestCollection = "files",
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
    ) -> ToolRead:
        """Read a pinned manifest header and file/dependency page; never substitute an instance."""
        return await read(
            reads.get_revision_manifest(
                repository_type,
                repository_id,
                commit_sha,
                publication_id,
                collection,
                limit,
                cursor,
            )
        )

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def list_run_reports(
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
    ) -> ToolRead:
        """List a bounded page of existing report IDs; no run is executed or evidence rebuilt."""
        return await read(reads.list_run_reports(limit, cursor))

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_run_report(
        run_id: Identifier,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
    ) -> ToolRead:
        """Read an existing run, recovery or verification report header and primary records page."""
        return await read(reads.get_run_report(run_id, limit, cursor))

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def get_verification_report(
        run_id: Identifier,
        limit: Annotated[int, Field(ge=1, le=max_page_size)] | None = None,
        cursor: Cursor | None = None,
    ) -> ToolRead:
        """Read verification evidence by run ID; never hash files or persist verification."""
        return await read(reads.get_verification_report(run_id, limit, cursor))

    @server.tool(annotations=hints, task=False, output_schema=output_schema)
    async def estimate_verification() -> ToolRead:
        """Estimate verification cost from metadata/stat reads; no hashing, Hub or writes."""
        return await read(reads.estimate_verification())
