#!/usr/bin/env python3
"""Read bounded MCP discovery metadata with a provisioned protected bearer.

Requires the locked hfcache server+MCP environment. This is discovery, not a
consumer copy or integrity verification. Read current once and retain its exact
publication identity while walking both manifest collections.
No token belongs in an argument, URL, environment variable or committed config.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import math
import ssl
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NoReturn, Protocol, Self

import httpx2

from hfcache.api.auth import read_protected_token
from hfcache.client_config import ClientConfig
from hfcache.client_models import ClientIndexedRead, ClientRead, exact_version
from hfcache.client_qualified_models import ClientQualifiedRead
from hfcache.identity import RepositoryIdentity
from hfcache.indexed_wire_models import (
    IndexedManifestDependenciesPayload,
    IndexedManifestFilesPayload,
)
from hfcache.models import Reference, format_timestamp
from hfcache.qualified_read_models import PublicationLocator, QualifiedRepositoriesPayload
from hfcache.redaction import redact_text, register_secret
from hfcache.wire_models import ReferencePayload

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Iterator
    from types import TracebackType

    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAXIMUM_COUNT = 10000
MAXIMUM_SECONDS = 300
MAXIMUM_LENGTH_DIGITS = 10
FAILURE = "MCP discovery failed; check the protected credential, endpoint, policy and limits."
type ClientMetadataRead = ClientRead | ClientIndexedRead | ClientQualifiedRead


class ExampleError(Exception):
    """Only a fixed diagnostic crosses this example's public error boundary."""

    def __init__(self) -> None:
        super().__init__(FAILURE)


@dataclass(frozen=True, slots=True)
class Settings:
    endpoint: str
    token_file: Path
    ca_file: Path | None = None
    expected_archive_id: str | None = None
    page_size: int = 100
    max_pages: int = 1000
    timeout_seconds: float = 30.0
    mode: Literal["auto", "legacy"] = "auto"
    read_profile: Literal["legacy", "indexed", "target-qualified"] = "legacy"
    target_id: str | None = None
    repository_type: Literal["model", "dataset"] | None = None
    repository_id: str | None = None

    def __post_init__(self) -> None:
        try:
            # Reuse the reader's independent origin/CA/path/UUID policy. No
            # archive config, ambient credential discovery or SDK inference.
            policy = ClientConfig(
                schema_version=1,
                api_url=self.endpoint,
                read_profile=self.read_profile,
                target_id=self.target_id,
                api_token_file=self.token_file,
                ca_file=self.ca_file,
                expected_archive_id=self.expected_archive_id,
            )
            if (
                not self.endpoint.endswith("/mcp/")
                or policy.url + "/" != self.endpoint
                or type(self.page_size) is not int
                or not 1 <= self.page_size <= MAXIMUM_COUNT
                or type(self.max_pages) is not int
                or not 1 <= self.max_pages <= MAXIMUM_COUNT
                or type(self.timeout_seconds) not in {int, float}
                or not math.isfinite(self.timeout_seconds)
                or not 0 < self.timeout_seconds <= MAXIMUM_SECONDS
                or self.mode not in {"auto", "legacy"}
                or (
                    self.read_profile == "target-qualified"
                    and self.repository_id is not None
                    and self.target_id is None
                )
                or (self.repository_type is None) != (self.repository_id is None)
            ):
                raise ExampleError  # noqa: TRY301 - one fixed example boundary
            if self.repository_id is not None:
                RepositoryIdentity.of(self.repository_type, self.repository_id)
        except Exception:  # noqa: BLE001 - fixed public diagnostic, no rejected values
            raise ExampleError from None


class ToolResult(Protocol):
    @property
    def is_error(self) -> bool: ...

    @property
    def structured_content(self) -> dict[str, object] | None: ...


class ToolClient(Protocol):
    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
        /,
    ) -> None: ...

    async def call_tool(
        self, name: str, arguments: dict[str, object], *, raise_on_error: bool
    ) -> ToolResult: ...


class _BoundedStream(httpx2.AsyncByteStream):
    def __init__(self, stream: httpx2.AsyncByteStream, deadline: float) -> None:
        self.stream = stream
        self.deadline = deadline

    async def __aiter__(self) -> AsyncIterator[bytes]:
        size = 0
        async for chunk in self.stream:
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES or time.monotonic() >= self.deadline:
                raise ExampleError
            yield chunk

    async def aclose(self) -> None:
        await self.stream.aclose()


def make_client(settings: Settings, token: str) -> Client[StreamableHttpTransport]:
    """Explicit HTTP only; the inspectable factory cannot inherit SDK redirects."""
    try:
        register_secret(token)
        if redact_text(settings.endpoint) != settings.endpoint:
            raise ExampleError  # noqa: TRY301 - fixed public diagnostic
        return _make_client(settings, token)
    except Exception:  # noqa: BLE001 - CA/SDK errors can contain untrusted values
        raise ExampleError from None


def _make_client(settings: Settings, token: str) -> Client[StreamableHttpTransport]:
    from fastmcp import Client  # noqa: PLC0415 - defer SDK environment discovery past --help
    from fastmcp.client.transports import StreamableHttpTransport  # noqa: PLC0415

    deadline = time.monotonic() + settings.timeout_seconds
    context = ssl.create_default_context()
    if settings.ca_file is not None:
        context.load_verify_locations(settings.ca_file)

    async def bounded(response: httpx2.Response) -> None:
        encoding = response.headers.get("content-encoding", "identity").lower()
        size = response.headers.get("content-length")
        if (
            encoding != "identity"
            or response.is_redirect
            or (size is not None and (not size.isdecimal() or len(size) > MAXIMUM_LENGTH_DIGITS))
            or (size is not None and int(size) > MAX_RESPONSE_BYTES)
            or (
                response.status_code == httpx2.codes.OK
                and response.headers.get("content-type", "").split(";", 1)[0].lower()
                != "application/json"
            )
        ):
            raise ExampleError
        if not isinstance(response.stream, httpx2.AsyncByteStream):
            raise ExampleError
        response.stream = _BoundedStream(response.stream, deadline)

    def factory(
        headers: dict[str, str] | None = None,
        timeout: httpx2.Timeout | None = None,
        auth: httpx2.Auth | None = None,
        *,
        follow_redirects: bool = False,
    ) -> httpx2.AsyncClient:
        # FastMCP 4.1.1 passes follow_redirects=True. Consume it deliberately;
        # never combine it with **kwargs or delegate a bearer across a redirect.
        del follow_redirects, timeout
        return httpx2.AsyncClient(
            headers=(headers or {})
            | {"Accept-Encoding": "identity"}
            | ({"Hfcache-Read-Schema": "3"} if settings.read_profile == "target-qualified" else {}),
            auth=auth,
            verify=context,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx2.Timeout(settings.timeout_seconds),
            event_hooks={"response": [bounded]},
        )

    transport = StreamableHttpTransport(settings.endpoint, auth=token, httpx_client_factory=factory)
    return Client(
        transport,
        mode=settings.mode,
        timeout=settings.timeout_seconds,
        init_timeout=settings.timeout_seconds,
        cache=False,
        extensions=[],
    )


@contextlib.contextmanager
def _quiet_diagnostics() -> Iterator[None]:
    # This standalone example cannot safely print arbitrary server/SDK errors.
    # Restore embedding callers' logger state rather than configure root logging.
    names = ("fastmcp", "mcp", "httpx2", "httpcore2")
    loggers = [logging.getLogger(name) for name in names]
    saved = [(logger, logger.disabled) for logger in loggers]

    class SafeOnly(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            return not any(
                record.name == name or record.name.startswith(name + ".") for name in names
            )

    # Logger.disabled does not apply to propagated descendant records. Filter
    # receiving handlers as well, without formatting an untrusted SDK record.
    handlers = set(logging.getLogger().handlers)
    for logger in logging.Logger.manager.loggerDict.values():
        if isinstance(logger, logging.Logger):
            handlers.update(logger.handlers)
    if logging.lastResort is not None:
        handlers.add(logging.lastResort)
    guard = SafeOnly()
    try:
        for handler in handlers:
            handler.addFilter(guard)
        for logger in loggers:
            logger.disabled = True
        yield
    finally:
        for handler in handlers:
            handler.removeFilter(guard)
        for logger, disabled in saved:
            logger.disabled = disabled


async def run(
    settings: Settings,
    *,
    client_factory: Callable[[Settings, str], ToolClient] = make_client,
    on_page: Callable[[str, ClientMetadataRead], None] | None = None,
) -> dict[str, int | str]:
    """Walk repositories and optionally one exact publication; retain counts only."""
    try:
        with _quiet_diagnostics():
            async with asyncio.timeout(settings.timeout_seconds):
                token = read_protected_token(settings.token_file)
                if redact_text(settings.endpoint) != settings.endpoint:
                    raise ExampleError  # noqa: TRY301 - fixed public diagnostic
                async with client_factory(settings, token) as client:
                    return await _walk(client, settings, on_page)
    except Exception:  # noqa: BLE001 - never disclose arbitrary SDK/server errors
        raise ExampleError from None


def _qualified_page(
    settings: Settings,
    name: str,
    arguments: dict[str, object],
    frame: ClientQualifiedRead,
    pinned_publication: PublicationLocator | None,
) -> tuple[tuple[object, ...], PublicationLocator | None]:
    from hfcache.qualified_read_models import validate_qualified_binding  # noqa: PLC0415

    subjects = frame.observation.targets
    if settings.target_id is not None and [s.target_id for s in subjects] != [settings.target_id]:
        raise ExampleError
    current = (
        frame.archive_id,
        frame.observation.controller_id,
        tuple(
            (
                s.target_id,
                s.archive_id,
                s.catalog_generation,
                s.policy_fingerprint,
                s.curation_fingerprint,
            )
            for s in subjects
        ),
    )
    if name == "list_repositories":
        validate_qualified_binding(
            frame, QualifiedRepositoriesPayload.model_validate(frame.envelope.data)
        )
        if frame.publication is not None:
            raise ExampleError
    else:
        located = frame.publication
        if (
            located is None
            or located.target_id != settings.target_id
            or located.repository_id != settings.repository_id
            or located.repository_type != settings.repository_type
        ):
            raise ExampleError
        if name == "get_current_reference":
            validate_qualified_binding(frame, ReferencePayload.model_validate(frame.envelope.data))
            pinned_publication = located
        else:
            model = (
                IndexedManifestFilesPayload
                if arguments["collection"] == "files"
                else IndexedManifestDependenciesPayload
            )
            validate_qualified_binding(frame, model.model_validate(frame.envelope.data))
            if located != pinned_publication:
                raise ExampleError
    return current, pinned_publication


async def _walk(  # noqa: PLR0915 - one bounded demonstration, not a client framework
    client: ToolClient,
    settings: Settings,
    on_page: Callable[[str, ClientMetadataRead], None] | None,
) -> dict[str, int | str]:
    identity: tuple[object, ...] | None = None
    pages = 0
    observation_state = "current_as_observed"
    observation_incomplete = False
    last_reconciliation: str | None = None
    catalog_generation: int | None = None

    pinned_publication = None

    async def read(name: str, arguments: dict[str, object]) -> ClientMetadataRead:
        nonlocal identity, pages, observation_state, observation_incomplete, pinned_publication
        nonlocal last_reconciliation, catalog_generation
        pages += 1
        if pages > settings.max_pages:
            raise ExampleError
        if settings.target_id is not None:
            arguments = arguments | {"target_id": settings.target_id}
        result = await client.call_tool(name, arguments, raise_on_error=False)
        if result.is_error or result.structured_content is None:
            raise ExampleError
        if settings.read_profile == "target-qualified":
            frame = ClientQualifiedRead.model_validate(result.structured_content)
            current, pinned_publication = _qualified_page(
                settings, name, arguments, frame, pinned_publication
            )
            subjects = frame.observation.targets
            observation_incomplete |= any(s.coverage == "incomplete" for s in subjects)
        elif settings.read_profile == "indexed":
            frame = ClientIndexedRead.model_validate(result.structured_content)
            observed = frame.observation
            current = (
                frame.archive_id,
                frame.config_fingerprint,
                observed.controller_id,
                observed.catalog_generation,
                observed.curation_fingerprint,
            )
            severity = {
                "current_as_observed": 0,
                "refresh_pending": 1,
                "stale": 2,
                "unavailable": 3,
            }
            if severity[observed.state] > severity[observation_state]:
                observation_state = observed.state
            observation_incomplete |= observed.coverage == "incomplete"
            catalog_generation = observed.catalog_generation
            if observed.last_complete_reconciliation is not None:
                last_reconciliation = format_timestamp(observed.last_complete_reconciliation)
        else:
            frame = ClientRead.model_validate(result.structured_content)
            current = (frame.archive_id, frame.config_fingerprint)
        if (
            frame.archive_id is None
            or frame.config_fingerprint is None
            or frame.envelope.exit_code != 0
            or frame.envelope.command
            != {
                "list_repositories": "list",
                "get_current_reference": "reference read",
                "get_revision_manifest": "manifest read",
            }[name]
            or (identity is not None and current != identity)
            or (
                settings.expected_archive_id is not None
                and frame.archive_id != settings.expected_archive_id
            )
        ):
            raise ExampleError
        identity = current
        if on_page is not None:
            on_page(name, frame)
        return frame

    async def collection(
        name: str, arguments: dict[str, object], field: str
    ) -> tuple[int, dict[str, object]]:
        count = 0
        seen: set[str] = set()
        cursor: str | None = None
        header: dict[str, object] | None = None
        previous_row: tuple[str, ...] | None = None
        catalog_identity = None
        while True:
            frame = await read(name, arguments | {"limit": settings.page_size, "cursor": cursor})
            if isinstance(frame, ClientQualifiedRead):
                if (
                    catalog_identity is not None
                    and frame.observation.catalog_identity != catalog_identity
                ):
                    raise ExampleError
                catalog_identity = frame.observation.catalog_identity
            data = frame.envelope.data
            entries = data.get(field)
            if not isinstance(entries, list) or len(entries) > settings.page_size:
                raise ExampleError
            for entry in entries:
                fields = (
                    ("repository_type", "repository_id")
                    if name == "list_repositories"
                    else (
                        ("path",)
                        if arguments.get("collection") == "files"
                        else ("source_file", "source_field", "detected_id")
                    )
                )
                if not isinstance(entry, dict) or any(
                    not isinstance(entry.get(key), str) for key in fields
                ):
                    raise ExampleError
                row = tuple(entry[key] for key in fields)
                duplicate_allowed = arguments.get("collection") == "dependencies"
                if previous_row is not None and (
                    row < previous_row or (row == previous_row and not duplicate_allowed)
                ):
                    raise ExampleError
                previous_row = row
            if name == "get_revision_manifest":
                stable = {key: value for key, value in data.items() if key != "entries"}
                if header is not None and stable != header:
                    raise ExampleError
                header = stable
            count += len(entries)
            cursor = frame.next_cursor
            if cursor is None:
                return count, header or {}
            if cursor in seen or redact_text(cursor) != cursor or not entries:
                raise ExampleError
            seen.add(cursor)

    repositories, _ = await collection("list_repositories", {}, "repositories")
    summary: dict[str, int | str] = {"repository_count": repositories}
    if settings.repository_id is not None:
        scope: dict[str, object] = {
            "repository_type": settings.repository_type,
            "repository_id": settings.repository_id,
        }
        current = await read("get_current_reference", scope)
        if (
            current.next_cursor is not None
            or current.envelope.data.get("locator_base") != "published/"
        ):
            raise ExampleError
        reference = current.envelope.data.get("reference")
        if not isinstance(reference, dict):
            raise ExampleError
        exact_version(reference.get("schema_version"))
        validated = Reference.model_validate(reference)
        if (
            validated.repository_type != settings.repository_type
            or validated.repository_id != settings.repository_id
        ):
            raise ExampleError
        exact = scope | {
            "commit_sha": validated.commit_sha,
            "publication_id": validated.publication_id,
        }
        files, file_header = await collection(
            "get_revision_manifest", exact | {"collection": "files"}, "entries"
        )
        dependencies, dependency_header = await collection(
            "get_revision_manifest", exact | {"collection": "dependencies"}, "entries"
        )
        manifest = file_header.get("manifest")
        if isinstance(manifest, dict):
            exact_version(manifest.get("schema_version"))
        if (
            not isinstance(manifest, dict)
            or manifest != dependency_header.get("manifest")
            or manifest.get("commit_sha") != exact["commit_sha"]
            or manifest.get("publication_id") != exact["publication_id"]
            or manifest.get("repository_type") != settings.repository_type
            or manifest.get("repository_id") != settings.repository_id
            or manifest.get("publication_generation") != validated.publication_generation
            or type(manifest.get("publication_generation")) is not int
            or manifest.get("file_count") != files
            or type(manifest.get("file_count")) is not int
            or type(manifest.get("total_bytes")) is not int
            or manifest["total_bytes"] < 0
            or manifest.get("tree") != "published/" + validated.tree
            or file_header.get("projection") is not True
            or dependency_header.get("projection") is not True
            or file_header.get("collection") != "files"
            or dependency_header.get("collection") != "dependencies"
            or file_header.get("tree_base") != "archive-root/"
            or dependency_header.get("tree_base") != "archive-root/"
            or file_header.get("total_entries") != files
            or dependency_header.get("total_entries") != dependencies
            or type(file_header.get("total_entries")) is not int
            or type(dependency_header.get("total_entries")) is not int
        ):
            raise ExampleError
        summary |= {"manifest_files": files, "manifest_dependencies": dependencies}
    summary["metadata_pages"] = pages
    if settings.read_profile == "indexed":
        if catalog_generation is None or last_reconciliation is None:
            raise ExampleError
        summary |= {
            "read_profile": "indexed",
            "read_schema_version": 2,
            "catalog_generation": catalog_generation,
            "observation_state": observation_state,
            "coverage": "incomplete" if observation_incomplete else "complete",
            "last_complete_reconciliation": last_reconciliation,
        }
    if settings.read_profile == "target-qualified":
        summary |= {
            "read_profile": "target-qualified",
            "read_schema_version": 3,
            "coverage": "incomplete" if observation_incomplete else "complete",
        }
        if settings.target_id is not None:
            summary["target_id"] = settings.target_id
        if pinned_publication is not None:
            summary["published_archive_id"] = pinned_publication.export.archive_id
            summary["manifest_digest"] = pinned_publication.manifest_digest
    return summary


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message
        raise ExampleError


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description=__doc__)
    parser.add_argument(
        "--url", required=True, help="Canonical /mcp/ HTTPS endpoint, including any public prefix."
    )
    parser.add_argument(
        "--token-file",
        type=Path,
        required=True,
        help="Absolute protected MCP-reader token pathname; never a literal token.",
    )
    parser.add_argument(
        "--ca-file", type=Path, help="CA certificate file; system trust is used when omitted."
    )
    parser.add_argument("--expected-archive-id", help="Expected canonical archive UUID.")
    parser.add_argument(
        "--page-size",
        type=int,
        default=100,
        help="Entries per page (default: 100; server maximum applies).",
    )
    parser.add_argument(
        "--max-pages", type=int, default=1000, help="Total metadata-call budget (default: 1000)."
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Overall deadline in seconds (default: 30; at most 300).",
    )
    parser.add_argument(
        "--mode",
        choices=("auto", "legacy"),
        default="auto",
        help="Negotiation mode: modern auto or explicit legacy initialize.",
    )
    parser.add_argument(
        "--read-profile",
        choices=("legacy", "indexed", "target-qualified"),
        default="legacy",
        help="Application metadata schema to require (default: legacy).",
    )
    parser.add_argument("--target-id", help="Observed storage target for qualified reads.")
    parser.add_argument(
        "--type",
        choices=("model", "dataset"),
        dest="repository_type",
        help="Repository type; requires --repository.",
    )
    parser.add_argument(
        "--repository",
        dest="repository_id",
        help="Repository ID for exact publication discovery; requires --type.",
    )
    try:
        args = vars(parser.parse_args(argv))
        args["endpoint"] = args.pop("url")
        args["timeout_seconds"] = args.pop("timeout")
        summary = asyncio.run(run(Settings(**args)))
    except Exception, KeyboardInterrupt:  # noqa: BLE001 - command line fixed diagnostic
        print(FAILURE, file=sys.stderr)
        return 1
    print(json.dumps({"kind": "discovery_summary", **summary}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
