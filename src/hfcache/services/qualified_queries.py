"""Transport-neutral read-schema-3 access to one bounded metadata snapshot (INV-024/026)."""

# Both read profiles use the same bounded page and signed-cursor implementation.
# ruff: noqa: SLF001

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal, Self, cast

from pydantic import TypeAdapter, ValidationError

from hfcache.errors import RequestError
from hfcache.identity import CommitSha, PublicationId, parse_selector
from hfcache.qualified_read_models import (
    PublicationLocator,
    QualifiedObservation,
    QualifiedReadProfile,
)
from hfcache.read_models import READ_CAPABILITIES
from hfcache.read_visibility import ReadVisibility
from hfcache.services import (
    indexed_reports,
    indexed_repository,
    qualified_catalog,
    qualified_repository,
)
from hfcache.services.context import ServiceResult
from hfcache.services.indexed_queries import IndexedQueries, _ReadIntent
from hfcache.services.indexed_support import IndexedSlice
from hfcache.services.qualified_scope import (
    QualifiedScope,
    absent,
    inconsistent,
    locator,
    select_scope,
    unavailable,
)
from hfcache.services.queries import PublicationQuery
from hfcache.target_identity import TargetId

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.catalog_query_models import CatalogQuery, Facet
    from hfcache.identity import RepositoryIdentity
    from hfcache.read_database import SQLRow
    from hfcache.redaction import RedactionSnapshot
    from hfcache.services.indexed_repository import InventoryMode, ManifestCollection
    from hfcache.services.indexed_support import PageWindow
    from hfcache.services.queries import RepositoryQuery

_TARGET = TypeAdapter(TargetId)
_GROUPS = {"library", "search", "detail", "repositories", "status"}
_LIBRARY_INTENT = _GROUPS | {"revisions", "facets", "variants"}
_CACHED_CATALOG_ROUTES = {"library", "search", "facets"}
_CACHED_EXACT_ROUTES = {"files", "detail"}


@dataclass(frozen=True, slots=True)
class QualifiedResult:
    result: ServiceResult
    observation: QualifiedObservation
    publication: PublicationLocator | None
    next_cursor: str | None
    sql_statements: int
    sql_rows: int
    sql_bytes: int
    payload_ascii_bytes: int | None = None
    payload_redaction: RedactionSnapshot | None = field(default=None, repr=False)
    payload_json: bytes | None = field(default=None, repr=False)


def _target(value: str | None, *, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise RequestError
        return None
    try:
        return _TARGET.validate_python(value)
    except ValidationError:
        raise RequestError from None


@dataclass(frozen=True, slots=True)
class QualifiedQueries:
    indexed: IndexedQueries

    def for_authority(self, authority: str) -> Self:
        return replace(self, indexed=self.indexed.for_authority(authority))

    def profile(self) -> QualifiedReadProfile:
        with self.indexed.index.snapshot() as snapshot:
            rows = snapshot.query(
                "SELECT c.controller_id,c.archive_id FROM controller c JOIN storage_targets t "
                "ON t.target_id='default' AND t.original=1 AND t.archive_id=c.archive_id "
                "WHERE c.singleton=1"
            )
        if len(rows) != 1:
            raise absent()
        profile = QualifiedReadProfile(
            schema_version=3,
            profile="target-qualified",
            read_schema_version=3,
            controller_id=rows[0][0],
            original_archive_id=rows[0][1],
            original_target_id="default",
            capabilities=READ_CAPABILITIES,
        )
        if not ReadVisibility.capture().json_visible(profile.model_dump_json()):
            raise unavailable()
        return profile

    def _read(  # noqa: PLR0913 - target scope and existing paging intent
        self,
        intent: _ReadIntent,
        target_id: str | None,
        desired_target_id: str | None,
        operation: Callable[[QualifiedScope, PageWindow], IndexedSlice],
        *,
        required: bool = False,
        exact: PublicationQuery | None = None,
        reference: tuple[RepositoryIdentity, str | None] | None = None,
    ) -> QualifiedResult:
        target_id = _target(target_id, required=required)
        desired_target_id = _target(desired_target_id)
        limit = self.indexed._page_limit(intent.limit)
        if intent.route in _GROUPS and limit > qualified_repository.MAX_GROUPS:
            raise RequestError
        visibility = ReadVisibility.capture()
        pinned = exact if intent.route in _CACHED_EXACT_ROUTES else None
        with self.indexed.index.snapshot(visibility=visibility) as snapshot:
            scope, locator_rows = select_scope(
                snapshot,
                visibility,
                self.indexed.index.config,
                self.indexed._digest,
                authority=self.indexed.authority,
                target_id=target_id,
                desired_target_id=desired_target_id,
                library_intent=intent.route in _LIBRARY_INTENT,
                pinned=pinned,
                require_retained=intent.route == "detail",
            )
            binding = self.indexed._digest(
                (scope.observation.catalog_identity, intent.route, intent.filters, limit)
            )
            window = self.indexed._window(intent.cursor, binding, limit)
            observation = scope.observation.model_dump(mode="json")
            cache = self.indexed._catalog_cache
            cache_key = None
            cached = None
            cache_epoch = cache.epoch
            if intent.route in _CACHED_CATALOG_ROUTES or pinned is not None:
                # The cursor may survive a refresh that preserves membership.
                # Placement times and availability in a cached page may not.
                cache_key = self.indexed._digest(
                    (
                        "qualified-catalog-page",
                        binding,
                        window.position,
                        observation,
                        sorted(scope.provider_unavailable),
                        [(key, item.health.source_state) for key, item in scope.targets.items()],
                    )
                )
                cached = cache.get_with_proof(cache_key, include_json=True)
            if cached is None:
                page = operation(scope, window)
                payload_bytes, payload_redaction, payload_json = None, None, None
            else:
                page, payload_bytes, payload_redaction, payload_json = cached
            membership = None
            if reference is not None:
                selected = page.result.data["reference"]
                identity, requested_sha = reference
                if requested_sha is not None and selected["commit_sha"] != requested_sha:
                    raise inconsistent()
                membership = "current" if requested_sha is None else "retained"
                exact = PublicationQuery(
                    identity,
                    CommitSha(selected["commit_sha"]),
                    PublicationId(selected["publication_id"]),
                )
            publication = _publication(scope, exact, membership, locator_rows)
            if reference is not None and publication is not None:
                selected = page.result.data["reference"]
                if any(
                    selected[name] != getattr(publication, name)
                    for name in (
                        "tree",
                        "manifest",
                        "repository_type",
                        "repository_id",
                        "publication_generation",
                    )
                ):
                    raise inconsistent()
            statistics = snapshot.statements, snapshot.rows, snapshot.bytes
        cursor = self.indexed._next(binding, page.next_position, visibility)
        if cached is None:
            data = cast("dict[str,Any]", visibility.project(page.result.data))
            result = replace(page.result, payload=data)
        else:
            data = None
            result = page.result
        self.indexed._bounded_response(
            (
                observation,
                cursor,
                publication.model_dump(mode="json") if publication else None,
                result.command,
                data,
                tuple(problem.as_envelope_entry() for problem in result.warnings),
                tuple(problem.as_envelope_entry() for problem in result.errors),
            ),
            additional_bytes=payload_bytes - 4 if payload_bytes is not None else 0,
        )
        if not visibility.current():
            raise unavailable()
        if cache_key is not None and cached is None:
            cache.put(
                cache_key,
                IndexedSlice(result, page.next_position),
                epoch=cache_epoch,
                retain_json=intent.route == "library" or pinned is not None,
            )
        return QualifiedResult(
            result,
            scope.observation,
            publication,
            cursor,
            *statistics,
            payload_bytes,
            payload_redaction,
            payload_json,
        )

    def search(
        self,
        query: CatalogQuery,
        *,
        target_id: str | None = None,
        desired_target_id: str | None = None,
    ) -> QualifiedResult:
        return self._read(
            _ReadIntent("search", query.canonical_filters(), query.limit, query.cursor),
            target_id,
            desired_target_id,
            lambda scope, window: qualified_catalog.search(scope, query, window),
        )

    def facets(
        self,
        query: CatalogQuery,
        facet: Facet,
        *,
        target_id: str | None = None,
        desired_target_id: str | None = None,
    ) -> QualifiedResult:
        return self._read(
            _ReadIntent("facets", (query.canonical_filters(), facet), query.limit, query.cursor),
            target_id,
            desired_target_id,
            lambda scope, window: qualified_catalog.facets(scope, query, window, facet),
        )

    def library(
        self,
        query: CatalogQuery,
        facets: tuple[Facet, ...] = (),
        *,
        target_id: str | None = None,
        desired_target_id: str | None = None,
    ) -> QualifiedResult:
        if len(facets) > 4:  # noqa: PLR2004 - bounded panel selection
            raise RequestError
        return self._read(
            _ReadIntent("library", (query.canonical_filters(), facets), query.limit, query.cursor),
            target_id,
            desired_target_id,
            lambda scope, window: qualified_catalog.library(scope, query, window, facets),
        )

    def detail(  # noqa: PLR0913 - target scope and existing paging intent
        self,
        identity: RepositoryIdentity,
        *,
        revision_scope: Literal["current", "retained"] = "current",
        commit_sha: str | None = None,
        publication_id: str | None = None,
        target_id: str | None = None,
        desired_target_id: str | None = None,
    ) -> QualifiedResult:
        exact = _exact(identity, commit_sha, publication_id)
        return self._read(
            _ReadIntent("detail", (identity.selector, revision_scope, commit_sha, publication_id)),
            target_id,
            desired_target_id,
            lambda scope, _: qualified_catalog.detail(
                scope, identity, revision_scope, commit_sha, publication_id
            ),
            required=exact is not None,
            exact=exact,
        )

    def variants(  # noqa: PLR0913 - target scope and existing paging intent
        self,
        identity: RepositoryIdentity,
        *,
        revision_scope: Literal["current", "retained"] = "current",
        commit_sha: str | None = None,
        publication_id: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
        target_id: str,
    ) -> QualifiedResult:
        exact = _exact(identity, commit_sha, publication_id)
        return self._read(
            _ReadIntent(
                "variants",
                (identity.selector, revision_scope, commit_sha, publication_id),
                limit,
                cursor,
            ),
            target_id,
            None,
            lambda scope, window: qualified_catalog.variants(
                scope, identity, window, revision_scope, commit_sha, publication_id
            ),
            required=True,
            exact=exact,
        )

    def inventory(  # noqa: PLR0913 - target scope and existing paging intent
        self,
        request: RepositoryQuery,
        *,
        mode: InventoryMode,
        limit: int | None = None,
        cursor: str | None = None,
        target_id: str | None = None,
        desired_target_id: str | None = None,
    ) -> QualifiedResult:
        if len(request.selectors) > 64:  # noqa: PLR2004 - selector limit
            raise RequestError
        selectors = sorted({parse_selector(item).identity.selector for item in request.selectors})
        return self._read(
            _ReadIntent(
                mode, (selectors, request.repository_type, request.revisions), limit, cursor
            ),
            target_id,
            desired_target_id,
            lambda scope, window: qualified_repository.inventory(scope, request, window, mode),
        )

    def reference(
        self, identity: RepositoryIdentity, commit_sha: str | None = None, *, target_id: str
    ) -> QualifiedResult:
        return self._read(
            _ReadIntent("reference", (identity.selector, commit_sha)),
            target_id,
            None,
            lambda scope, _: indexed_repository.reference(scope.common, identity, commit_sha),
            required=True,
            reference=(identity, commit_sha),
        )

    def manifest(self, request: PublicationQuery, *, target_id: str) -> QualifiedResult:
        return self._read(
            _ReadIntent("manifest", _key(request)),
            target_id,
            None,
            lambda scope, _: indexed_repository.manifest(scope.common, request),
            required=True,
            exact=request,
        )

    def manifest_collection(
        self,
        request: PublicationQuery,
        collection: ManifestCollection,
        *,
        limit: int | None = None,
        cursor: str | None = None,
        target_id: str,
    ) -> QualifiedResult:
        return self._read(
            _ReadIntent(collection, _key(request), limit, cursor),
            target_id,
            None,
            lambda scope, window: indexed_repository.manifest_collection(
                scope.common, request, window, collection
            ),
            required=True,
            exact=request,
        )

    def card(self, request: PublicationQuery, *, target_id: str) -> QualifiedResult:
        return self._read(
            _ReadIntent("card", _key(request)),
            target_id,
            None,
            lambda scope, _: indexed_repository.card(scope.common, request),
            required=True,
            exact=request,
        )

    def list_reports(
        self, *, limit: int | None = None, cursor: str | None = None, target_id: str | None = None
    ) -> QualifiedResult:
        return self._read(_ReadIntent("runs", None, limit, cursor), target_id, None, _reports)

    def read_report(
        self,
        run_id: str,
        *,
        verification_only: bool = False,
        limit: int | None = None,
        cursor: str | None = None,
        target_id: str,
    ) -> QualifiedResult:
        return self._read(
            _ReadIntent("report", (run_id, verification_only), limit, cursor),
            target_id,
            None,
            lambda scope, window: indexed_reports.read_report(
                scope.common, run_id, window, verification_only=verification_only
            ),
            required=True,
        )

    def health(self, *, target_id: str) -> QualifiedResult:
        return self._read(
            _ReadIntent("health"),
            target_id,
            None,
            lambda scope, _: indexed_reports.health(scope.common),
            required=True,
        )

    def estimate(self, *, target_id: str) -> QualifiedResult:
        return self._read(
            _ReadIntent("estimate"),
            target_id,
            None,
            lambda scope, _: indexed_reports.estimate(scope.common),
            required=True,
        )


def _publication(
    scope: QualifiedScope,
    exact: PublicationQuery | None,
    membership: str | None,
    locator_rows: tuple[SQLRow, ...] | None,
) -> PublicationLocator | None:
    if exact is None:
        return None
    if locator_rows is None:
        return qualified_repository.exact_locator(scope, exact, reference_membership=membership)
    if not locator_rows:
        raise scope.missing()
    return locator(scope, locator_rows[0])


def _key(request: PublicationQuery) -> tuple[str, str, str]:
    return request.identity.selector, request.commit_sha, request.publication_id


def _exact(
    identity: RepositoryIdentity, sha: str | None, publication: str | None
) -> PublicationQuery | None:
    if (sha is None) != (publication is None):
        raise RequestError
    return (
        PublicationQuery(identity, CommitSha(sha), PublicationId(publication))
        if sha is not None and publication is not None
        else None
    )


def _reports(scope: QualifiedScope, window: PageWindow) -> IndexedSlice:
    if not any(item.observed_at.reports for item in scope.observation.targets):
        raise unavailable()
    targets = tuple(scope.targets)
    name, boundary = "~", ""
    if window.position != 0:
        if not isinstance(window.position, str):
            raise RequestError
        name, _, ordinal = window.position.rpartition(".")
        if (
            not indexed_reports._REPORT_NAME.fullmatch(name)
            or not ordinal.isdecimal()
            or int(ordinal) >= len(targets)
        ):
            raise RequestError
        boundary = targets[int(ordinal)]
    rows = scope.common.snapshot.query(
        "SELECT target_id,run_id,source_name FROM catalog_reports "
        "WHERE catalog_generation IN (SELECT value FROM json_each(?1)) "
        "AND (source_name<?2 OR (source_name=?2 AND target_id>?3)) "
        "AND index_visible(run_id) AND index_visible(source_name) "
        "ORDER BY source_name DESC,target_id LIMIT ?4",
        (scope.generations, name, boundary, window.limit + 1),
    )
    page = rows[: window.limit]
    following = f"{page[-1][2]}.{targets.index(page[-1][0])}" if len(rows) > window.limit else None
    return IndexedSlice(
        ServiceResult(
            "runs",
            {
                "runs": [
                    {"target_id": target, "run_id": run, "source_name": source}
                    for target, run, source in page
                ]
            },
        ),
        following,
    )
