"""Run the indexed read matrix in short, local SQLite snapshots (INV-024)."""

import base64
import hmac
import json
import re
import secrets
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal, Self, cast

from hfcache.errors import RequestError
from hfcache.identity import parse_selector
from hfcache.json_encoding import JsonLimitError, bounded_json_size
from hfcache.read_database import ReadIndexError
from hfcache.read_health import read_health_snapshot
from hfcache.read_visibility import ReadVisibility
from hfcache.services import indexed_catalog, indexed_reports, indexed_repository
from hfcache.services.indexed_cache import IndexedCache
from hfcache.services.indexed_support import IndexedScope, IndexedSlice, PageWindow

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from hfcache.catalog_query_models import CatalogQuery, Facet
    from hfcache.identity import RepositoryIdentity
    from hfcache.read_database import ReadIndex
    from hfcache.read_models import ReadObservation
    from hfcache.redaction import RedactionSnapshot
    from hfcache.services.context import ServiceResult
    from hfcache.services.indexed_support import CursorPosition
    from hfcache.services.queries import PublicationQuery, RepositoryQuery

_CURSOR_FORMAT = 1
_CURSOR_BYTES = 256
_CURSOR_MAC_BYTES = 16
_ASCII_POSITION = re.compile(r"[A-Za-z0-9_.-]{1,80}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_MAX_PAGE_SIZE = 10_000
_MAX_AUTHORITY_LENGTH = 256
_MAX_SELECTORS = 64
_MAX_FACETS = 4
_CACHED_ROUTES = frozenset(
    {"library", "search", "facets", "detail", "variants", "manifest", "files", "dependencies"}
)


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def _position(value: object) -> bool:
    return (type(value) is int and 0 <= value < 2**63) or (
        type(value) is str and _ASCII_POSITION.fullmatch(value) is not None
    )


def _stale_cursor() -> RequestError:
    return RequestError(
        code="HFAPI007", status_code=409, message="Indexed continuation is obsolete"
    )


@dataclass(frozen=True, slots=True)
class _ReadIntent:
    route: str
    filters: object = None
    limit: int | None = None
    cursor: str | None = None


@dataclass(frozen=True, slots=True)
class IndexedResult:
    result: ServiceResult
    observation: ReadObservation
    next_cursor: str | None
    sql_statements: int
    sql_rows: int
    sql_bytes: int
    cache_hit: bool = False
    payload_ascii_bytes: int | None = None
    payload_redaction: RedactionSnapshot | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class IndexedQueries:
    """A transport-neutral local reader, scoped by the authenticated caller."""

    index: ReadIndex
    archive_root: Path
    max_page_size: int
    max_response_bytes: int
    authority: str = "archive-metadata"
    _cursor_key: bytes = field(default_factory=lambda: secrets.token_bytes(32), repr=False)
    _version: IndexedSlice = field(default_factory=indexed_reports.version, repr=False)
    _catalog_cache: IndexedCache = field(default_factory=IndexedCache, repr=False, compare=False)

    def for_authority(self, authority: str) -> Self:
        """Bind an existing authenticated role/subject without credential material."""
        if type(authority) is not str or not 1 <= len(authority) <= _MAX_AUTHORITY_LENGTH:
            raise RequestError
        return replace(self, authority=authority)

    def _mac(self, message: bytes) -> bytes:
        # The streaming SHA-256 HMAC avoids releasing the interpreter lock for
        # short read bindings and cursors on CPython's OpenSSL path.
        return hmac.new(self._cursor_key, message, "sha256").digest()

    def _digest(self, value: object) -> str:
        return self._mac(_canonical(value)).hex()

    def _page_limit(self, requested: int | None) -> int:
        ceiling = min(_MAX_PAGE_SIZE, self.max_page_size)
        limit = min(100, ceiling) if requested is None else requested
        if type(limit) is not int or not 1 <= limit <= ceiling:
            raise RequestError
        return limit

    def _window(self, cursor: str | None, identity: str, limit: int) -> PageWindow:
        if cursor is None:
            return PageWindow(limit)
        if (
            not isinstance(cursor, str)
            or not 1 <= len(cursor) <= _CURSOR_BYTES
            or not cursor.isascii()
        ):
            raise RequestError
        try:
            encoded = cursor.replace(".", "_")
            raw = base64.b64decode(
                encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True
            )
            canonical = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
            if cursor not in {canonical, canonical.replace("_", ".")}:
                raise ValueError  # noqa: TRY301 - fixed cursor refusal
            body, signature = raw[:-_CURSOR_MAC_BYTES], raw[-_CURSOR_MAC_BYTES:]
            version, held, position = json.loads(body)
            if (
                type(version) is not int
                or version != _CURSOR_FORMAT
                or type(held) is not str
                or _DIGEST.fullmatch(held) is None
                or not _position(position)
            ):
                raise ValueError  # noqa: TRY301 - fixed cursor refusal
        except ValueError, TypeError, RecursionError:
            raise RequestError from None
        expected = self._mac(body)[:_CURSOR_MAC_BYTES]
        if not hmac.compare_digest(signature, expected) or not hmac.compare_digest(held, identity):
            raise _stale_cursor()
        return PageWindow(limit, position)

    def _next(
        self, identity: str, position: CursorPosition | None, visibility: ReadVisibility
    ) -> str | None:
        if position is None:
            return None
        if not _position(position) or not visibility.visible(position):
            message = "indexed continuation position is unavailable"
            raise ReadIndexError.single(message, code="HFAPI009")
        body = _canonical((_CURSOR_FORMAT, identity, position))
        mac = self._mac(body)[:_CURSOR_MAC_BYTES]
        # INV-002/024: random MAC bytes must not create a credential-shaped hf_ token.
        # Both complete alphabets decode canonically; mixed aliases never do.
        token = base64.urlsafe_b64encode(body + mac).decode("ascii").rstrip("=").replace("_", ".")
        if len(token) > _CURSOR_BYTES:
            message = "indexed continuation exceeds its bound"
            raise ReadIndexError.single(message, code="HFAPI005")
        return token

    def _bounded_response(self, value: object, *, additional_bytes: int = 0) -> None:
        # Reserve room for the fixed transport envelope, request ID and clocks.
        remaining = self.max_response_bytes - 1024 - additional_bytes
        try:
            bounded_json_size(value, limit=max(0, remaining))
        except JsonLimitError:
            message = "indexed response exceeds its byte budget"
            raise ReadIndexError.single(message, code="HFAPI005") from None

    def _read(
        self, intent: _ReadIntent, operation: Callable[[IndexedScope, PageWindow], IndexedSlice]
    ) -> IndexedResult:
        limit = self._page_limit(intent.limit)
        visibility = ReadVisibility.capture()
        with self.index.snapshot(visibility=visibility) as snapshot:
            health = read_health_snapshot(snapshot, self.index.config)
            observation = health.observation
            generation = observation.catalog_generation
            if generation is None:
                message = f"local read index is {observation.state}"
                raise ReadIndexError.single(
                    message,
                    code="HFAPI024" if observation.state == "initializing" else "HFAPI009",
                )
            cohort = self._digest(("visibility", self.authority, visibility.literals))
            scope_identity = self._digest(
                ("catalog", observation.controller_id, generation, cohort)
            )
            observation = observation.model_copy(
                update={
                    "policy_fingerprint": self._digest(
                        ("policy", cohort, observation.policy_fingerprint)
                    ),
                    "curation_fingerprint": self._digest(
                        ("curation", cohort, observation.curation_fingerprint)
                    ),
                }
            )
            if not visibility.json_visible(observation.model_dump_json()):
                message = "indexed observation contains withheld provenance"
                raise ReadIndexError.single(message, code="HFAPI009")
            health = replace(health, observation=observation)
            scope = IndexedScope(
                snapshot,
                health,
                self.index.config,
                generation,
                str(self.archive_root),
                scope_identity,
                visibility,
            )
            binding = self._digest(
                (
                    scope_identity,
                    intent.route,
                    intent.filters,
                    limit,
                )
            )
            window = self._window(intent.cursor, binding, limit)
            cache_key = (
                self._digest(("catalog-page", binding, window.position))
                if intent.route in _CACHED_ROUTES
                else None
            )
            cache_epoch = self._catalog_cache.epoch
            cached = (
                self._catalog_cache.get_with_proof(cache_key) if cache_key is not None else None
            )
            cache_hit = cached is not None
            payload_bytes = 0
            payload_redaction = None
            if cached is None:
                page = operation(scope, window)
            else:
                page, payload_bytes, payload_redaction = cached
            statistics = snapshot.statements, snapshot.rows, snapshot.bytes
        cursor = self._next(binding, page.next_position, visibility)
        # Cached slices are already projected for this exact frozen visibility
        # cohort. Their immutable payload and encoded size remain valid together.
        if cache_hit:
            data = None
            result = page.result
        else:
            data = cast("dict[str, Any]", visibility.project(page.result.data))
            result = replace(page.result, payload=data)
        self._bounded_response(
            (
                observation.model_dump(mode="json"),
                cursor,
                page.result.command,
                data,
                tuple(problem.as_envelope_entry() for problem in page.result.warnings),
                tuple(problem.as_envelope_entry() for problem in page.result.errors),
            ),
            additional_bytes=payload_bytes - 4 if cache_hit else 0,
        )
        if not visibility.current():
            message = "indexed authorization visibility changed during the request"
            raise ReadIndexError.single(message, code="HFAPI009")
        if cache_key is not None and not cache_hit:
            self._catalog_cache.put(
                cache_key, IndexedSlice(result, page.next_position), epoch=cache_epoch
            )
        return IndexedResult(
            result,
            observation,
            cursor,
            *statistics,
            cache_hit,
            payload_bytes if cache_hit else None,
            payload_redaction,
        )

    def search(self, query: CatalogQuery) -> IndexedResult:
        return self._read(
            _ReadIntent("search", query.canonical_filters(), query.limit, query.cursor),
            lambda scope, window: indexed_catalog.search(scope, query, window),
        )

    def facets(self, query: CatalogQuery, facet: Facet) -> IndexedResult:
        return self._read(
            _ReadIntent("facets", (query.canonical_filters(), facet), query.limit, query.cursor),
            lambda scope, window: indexed_catalog.facets(scope, query, window, facet),
        )

    def library(self, query: CatalogQuery, facets: tuple[Facet, ...] = ()) -> IndexedResult:
        if len(facets) > _MAX_FACETS:
            raise RequestError
        return self._read(
            _ReadIntent("library", (query.canonical_filters(), facets), query.limit, query.cursor),
            lambda scope, window: indexed_catalog.library(scope, query, window, facets),
        )

    def detail(
        self,
        identity: RepositoryIdentity,
        *,
        revision_scope: Literal["current", "retained"] = "current",
        commit_sha: str | None = None,
        publication_id: str | None = None,
    ) -> IndexedResult:
        return self._read(
            _ReadIntent("detail", (identity.selector, revision_scope, commit_sha, publication_id)),
            lambda scope, _window: indexed_catalog.detail(
                scope,
                identity,
                revision_scope=revision_scope,
                commit_sha=commit_sha,
                publication_id=publication_id,
            ),
        )

    def variants(  # noqa: PLR0913 - exact publication and bounded continuation parameters
        self,
        identity: RepositoryIdentity,
        *,
        revision_scope: Literal["current", "retained"] = "current",
        commit_sha: str | None = None,
        publication_id: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> IndexedResult:
        return self._read(
            _ReadIntent(
                "variants",
                (identity.selector, revision_scope, commit_sha, publication_id),
                limit,
                cursor,
            ),
            lambda scope, window: indexed_catalog.variants(
                scope,
                identity,
                window,
                revision_scope=revision_scope,
                commit_sha=commit_sha,
                publication_id=publication_id,
            ),
        )

    def inventory(
        self,
        request: RepositoryQuery,
        *,
        mode: Literal["status", "repositories", "revisions"],
        limit: int | None = None,
        cursor: str | None = None,
    ) -> IndexedResult:
        if len(request.selectors) > _MAX_SELECTORS:
            raise RequestError
        selectors = tuple(
            sorted({parse_selector(item).identity.selector for item in request.selectors})
        )
        return self._read(
            _ReadIntent(
                mode, (selectors, request.repository_type, request.revisions), limit, cursor
            ),
            lambda scope, window: indexed_repository.inventory(scope, request, window, mode=mode),
        )

    def reference(
        self, identity: RepositoryIdentity, commit_sha: str | None = None
    ) -> IndexedResult:
        return self._read(
            _ReadIntent("reference", (identity.selector, commit_sha)),
            lambda scope, _window: indexed_repository.reference(scope, identity, commit_sha),
        )

    def manifest(self, request: PublicationQuery) -> IndexedResult:
        return self._read(
            _ReadIntent("manifest", _publication(request)),
            lambda scope, _window: indexed_repository.manifest(scope, request),
        )

    def manifest_collection(
        self,
        request: PublicationQuery,
        collection: Literal["files", "dependencies"],
        *,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> IndexedResult:
        return self._read(
            _ReadIntent(collection, _publication(request), limit, cursor),
            lambda scope, window: indexed_repository.manifest_collection(
                scope, request, window, collection
            ),
        )

    def card(self, request: PublicationQuery) -> IndexedResult:
        return self._read(
            _ReadIntent("card", _publication(request)),
            lambda scope, _window: indexed_repository.card(scope, request),
        )

    def list_reports(self, *, limit: int | None = None, cursor: str | None = None) -> IndexedResult:
        return self._read(
            _ReadIntent("reports", limit=limit, cursor=cursor), indexed_reports.list_reports
        )

    def read_report(
        self,
        run_id: str,
        *,
        verification_only: bool = False,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> IndexedResult:
        return self._read(
            _ReadIntent("report", (run_id, verification_only), limit, cursor),
            lambda scope, window: indexed_reports.read_report(
                scope, run_id, window, verification_only=verification_only
            ),
        )

    def health(self) -> IndexedResult:
        return self._read(
            _ReadIntent("health"), lambda scope, _window: indexed_reports.health(scope)
        )

    def estimate(self) -> IndexedResult:
        return self._read(
            _ReadIntent("estimate"), lambda scope, _window: indexed_reports.estimate(scope)
        )

    def version(self) -> IndexedResult:
        return self._read(_ReadIntent("version"), lambda _scope, _window: self._version)


def _publication(request: PublicationQuery) -> tuple[str, str, str]:
    return request.identity.selector, request.commit_sha, request.publication_id
