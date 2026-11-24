"""Generation-bound inventory and immutable publication evidence reads (INV-024)."""

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, cast

from hfcache.card_models import RepositoryCardRead
from hfcache.errors import CodedError, ConfigurationError, Problem, RequestError
from hfcache.identity import parse_commit_sha, parse_selector
from hfcache.models import parse_timestamp
from hfcache.read_database import ReadIndexError
from hfcache.services.context import ServiceResult
from hfcache.services.indexed_reports import archive_health
from hfcache.services.indexed_support import IndexedSlice

if TYPE_CHECKING:
    from hfcache.identity import RepositoryIdentity
    from hfcache.read_database import SQLRow, SQLValue
    from hfcache.services.indexed_support import IndexedScope, PageWindow
    from hfcache.services.queries import PublicationQuery, RepositoryQuery

InventoryMode = Literal["status", "repositories", "revisions"]
ManifestCollection = Literal["files", "dependencies"]

_MAX_SELECTORS = 100
_MAX_PAGE_SIZE = 10_000
_TREE_BASE = "archive-root/"
_HIDDEN = "Indexed evidence is withheld by the current read visibility policy"
_PLACEMENTS = (
    " FROM placements p JOIN repositories r USING(repository_key)"
    " LEFT JOIN configured_intent ci USING(catalog_generation,repository_key)"
)
_VERIFICATION = (
    " LEFT JOIN publication_verification pv ON pv.catalog_generation=cp.catalog_generation"
    " AND pv.publication_key=cp.publication_key"
    " LEFT JOIN verification_evidence v ON v.publication_key=pv.publication_key"
    " AND v.source_digest=pv.source_digest"
)
_REVISION_FIELDS = (
    "r.repository_type,r.repository_id,e.commit_sha,e.file_count,"
    "e.publication_generation,e.publication_id,"
    "json_extract(e.manifest_header_json,'$.published_at'),e.total_bytes,"
    "coalesce(v.state,'unverified')"
)
_REVISION_ORDER = "length(cp.publication_generation),cp.publication_generation,cp.commit_sha"
_REVISION_VISIBLE = (
    " index_visible(e.commit_sha) AND index_visible(e.publication_id)"
    " AND index_visible(e.publication_generation) AND index_visible(e.file_count)"
    " AND index_visible(e.total_bytes)"
    " AND index_visible(json_extract(e.manifest_header_json,'$.published_at'))"
)
_VISIBLE_MEMBERSHIP = (
    "NOT EXISTS(SELECT 1 FROM catalog_publications m INDEXED BY retained_sha"
    " JOIN publication_evidence ev ON ev.publication_key=m.publication_key"
    " WHERE m.catalog_generation=p.catalog_generation AND m.repository_key=p.repository_key"
    " AND m.target_id=p.target_id AND m.retained=1"
    " AND NOT(index_visible(m.commit_sha) AND index_visible(ev.publication_id)"
    " AND index_visible(m.publication_generation)))"
)
_SELECTED_IDENTITIES = (
    "SELECT json_extract(value,'$[0]'),json_extract(value,'$[1]') FROM json_each(?)"
)
_REFERENCE_LOCATION = (
    " FROM repositories r JOIN catalog_publications cp USING(repository_key)"
    " WHERE r.repository_type=? AND r.repository_id=? AND cp.catalog_generation=?"
    " AND cp.target_id=?"
)


def _unavailable(message: str) -> ReadIndexError:
    return ReadIndexError.single(message, code="HFAPI009")


def _missing(scope: IndexedScope) -> RequestError:
    if not scope.can_establish_absence:
        message = "Selected archive observation cannot establish publication absence"
        raise _unavailable(message)
    return RequestError(
        code="HFAPI007", status_code=404, message="Publication absent from selected observation"
    )


def _page(window: PageWindow) -> tuple[int, int]:
    if type(window.limit) is not int or not 1 <= window.limit <= _MAX_PAGE_SIZE:
        raise RequestError
    if not 0 <= window.offset <= 2**63 - 1:
        raise RequestError
    return window.limit + 1, window.offset


def _following(window: PageWindow, row_count: int) -> int | None:
    if not row_count and window.offset:
        raise RequestError(code="HFAPI007", status_code=409)
    return window.following(row_count)


def _json_object(raw: str) -> dict[str, Any]:
    try:
        payload = json.loads(raw)
    except ValueError, RecursionError:
        payload = None
    if not isinstance(payload, dict):
        message = "Indexed publication evidence is invalid"
        raise ReadIndexError.single(message, code="HFAPI023")
    return payload


def _exact_json(scope: IndexedScope, raw: str) -> dict[str, Any]:
    payload = _json_object(raw)
    if not scope.visibility.json_visible(raw):
        raise _unavailable(_HIDDEN)
    return payload


def _require_visible(scope: IndexedScope, *values: object) -> None:
    if not all(value is None or scope.visibility.visible(value) for value in values):
        raise _unavailable(_HIDDEN)


def _inventory_filter(
    scope: IndexedScope, request: RepositoryQuery
) -> tuple[str, tuple[SQLValue, ...]]:
    where = (
        " WHERE p.catalog_generation=? AND p.target_id='default' AND index_visible(r.repository_id)"
    )
    parameters: tuple[SQLValue, ...] = (scope.generation,)
    if len(request.selectors) > _MAX_SELECTORS:
        raise RequestError
    selected = sorted(
        {parse_selector(selector).identity.sort_key for selector in request.selectors}
    )
    if selected:
        identities = json.dumps(selected, separators=(",", ":"))
        if scope.snapshot.query(
            "WITH wanted(type,id) AS ("
            "SELECT json_extract(value,'$[0]'),json_extract(value,'$[1]') FROM json_each(?)) "
            "SELECT 1 FROM wanted w WHERE NOT EXISTS("
            "SELECT 1 FROM repositories r JOIN placements p USING(repository_key) "
            "WHERE r.repository_type=w.type AND r.repository_id=w.id "
            "AND p.catalog_generation=? AND p.target_id='default' "
            "AND index_visible(r.repository_id)) LIMIT 1",
            (identities, scope.generation),
        ):
            if scope.health.observation.state in {"initializing", "unavailable", "stale"}:
                message = "Selected archive observation cannot establish selector absence"
                raise _unavailable(message)
            message = "A selector names no visible configured or archived repository"
            raise ConfigurationError.single(message, code="HFARG004")
        where += " AND (r.repository_type,r.repository_id) IN (" + _SELECTED_IDENTITIES + ")"
        parameters += (identities,)
    if request.repository_type is not None:
        where += " AND r.repository_type=?"
        parameters += (request.repository_type,)
    return where, parameters


def _revision(scope: IndexedScope, row: SQLRow) -> dict[str, Any]:
    repository_type, repository_id, sha, count, generation, publication, time, size, verified = row
    _require_visible(scope, sha, count, generation, publication, time, size)
    return {
        "repository_type": repository_type,
        "repository_id": repository_id,
        "commit_sha": sha,
        "file_count": count,
        "publication_generation": int(generation),
        "publication_id": publication,
        "published_at": parse_timestamp(time).isoformat().replace("+00:00", "Z"),
        "total_bytes": int(size),
        "verification_state": verified,
    }


def _revisions(
    scope: IndexedScope, where: str, parameters: tuple[SQLValue, ...], window: PageWindow
) -> IndexedSlice:
    rows = scope.snapshot.query(
        "SELECT "
        + _REVISION_FIELDS
        + _PLACEMENTS
        + " JOIN catalog_publications cp USING(catalog_generation,repository_key,target_id)"
        " JOIN publication_evidence e USING(publication_key)"
        + _VERIFICATION
        + where
        + " AND cp.retained=1 AND "
        + _REVISION_VISIBLE
        + " ORDER BY r.repository_type,r.repository_id,"
        + _REVISION_ORDER
        + " LIMIT ? OFFSET ?",
        (*parameters, *_page(window)),
    )
    revisions = [_revision(scope, row) for row in rows[: window.limit]]
    return IndexedSlice(
        ServiceResult("list", {"revisions": revisions}), _following(window, len(rows))
    )


def _status_repository(scope: IndexedScope, row: SQLRow) -> dict[str, Any]:
    raw, verified, visible = row
    if not visible:
        raise _unavailable(_HIDDEN)
    payload = _json_object(raw) | {"verification_state": verified}
    _require_visible(scope, payload["current_commit_sha"])
    return cast("dict[str, Any]", scope.visibility.project(payload))


def _repository(scope: IndexedScope, row: SQLRow) -> dict[str, Any]:
    repository_type, repository_id, enabled, sha, publication, retained, visible = row
    if not visible:
        raise _unavailable(_HIDDEN)
    _require_visible(scope, sha, publication, retained)
    return {
        "repository_type": repository_type,
        "repository_id": repository_id,
        "enabled": None if enabled is None else bool(enabled),
        "managed": enabled is not None,
        "current_commit_sha": sha,
        "current_publication_id": publication,
        "retained_revisions": retained,
    }


def _grouped_revisions(
    scope: IndexedScope, repository_keys: tuple[int, ...]
) -> dict[int, list[dict[str, Any]]]:
    rows = scope.snapshot.query(
        "SELECT cp.repository_key,"  # noqa: S608 - fixed SQL fragments with bound repository keys
        + _REVISION_FIELDS
        + " FROM catalog_publications cp JOIN repositories r USING(repository_key)"
        " JOIN publication_evidence e USING(publication_key)"
        + _VERIFICATION
        + " WHERE cp.catalog_generation=? AND cp.target_id='default' AND cp.retained=1"
        " AND cp.repository_key IN (SELECT value FROM json_each(?))"
        " ORDER BY cp.repository_key," + _REVISION_ORDER,
        (scope.generation, json.dumps(repository_keys, separators=(",", ":"))),
    )
    grouped: dict[int, list[dict[str, Any]]] = {key: [] for key in repository_keys}
    for key, *row in rows:
        revision = _revision(scope, tuple(row))
        revision.pop("repository_type")
        revision.pop("repository_id")
        grouped[key].append(revision)
    return grouped


def inventory(
    scope: IndexedScope, request: RepositoryQuery, window: PageWindow, *, mode: InventoryMode
) -> IndexedSlice:
    """Page observed placements with legacy selector and ordering semantics."""
    where, parameters = _inventory_filter(scope, request)
    if mode == "revisions":
        return _revisions(scope, where, parameters, window)
    joins = (
        _PLACEMENTS
        + " LEFT JOIN catalog_publications cp ON cp.catalog_generation=p.catalog_generation"
        " AND cp.repository_key=p.repository_key AND cp.target_id=p.target_id AND cp.is_current=1"
        " LEFT JOIN publication_evidence e USING(publication_key)"
    )
    if mode == "status":
        rows = scope.snapshot.query(
            "SELECT p.status_json,coalesce(v.state,'unverified'),"
            + _VISIBLE_MEMBERSHIP
            + joins
            + _VERIFICATION
            + where
            + " ORDER BY ci.configuration_order IS NULL,ci.configuration_order,"
            " r.repository_type,r.repository_id LIMIT ? OFFSET ?",
            (*parameters, *_page(window)),
        )
        repositories = [_status_repository(scope, row) for row in rows[: window.limit]]
        data = {"archive": archive_health(scope), "repositories": repositories}
        return IndexedSlice(ServiceResult("status", data), _following(window, len(rows)))

    rows = scope.snapshot.query(
        "SELECT r.repository_key,r.repository_type,r.repository_id,ci.enabled,"
        " cp.commit_sha,e.publication_id,"
        " json_extract(p.status_json,'$.retained_revisions'),"
        + _VISIBLE_MEMBERSHIP
        + joins
        + where
        + " AND p.archive_state='archived' ORDER BY r.repository_type,r.repository_id"
        " LIMIT ? OFFSET ?",
        (*parameters, *_page(window)),
    )
    selected = rows[: window.limit]
    repositories = [_repository(scope, row[1:]) for row in selected]
    if request.revisions and selected:
        keys = tuple(row[0] for row in selected)
        grouped = _grouped_revisions(scope, keys)
        for key, repository in zip(keys, repositories, strict=True):
            revisions = grouped[key]
            if len(revisions) != repository["retained_revisions"]:
                message = "Indexed revision membership disagrees with the repository inventory"
                raise ReadIndexError.single(message, code="HFAPI023")
            repository["revisions"] = revisions
    return IndexedSlice(
        ServiceResult("list", {"repositories": repositories}), _following(window, len(rows))
    )


def reference(
    scope: IndexedScope, identity: RepositoryIdentity, commit_sha: str | None = None
) -> IndexedSlice:
    """Read the selected current or retained reference with its own observed timestamp."""
    parameters: tuple[SQLValue, ...] = (
        identity.type,
        identity.id,
        scope.generation,
        scope.health.observation.target_id,
    )
    if commit_sha is None:
        statement = (
            "SELECT cp.current_reference_json" + _REFERENCE_LOCATION + " AND cp.is_current=1"
        )
    else:
        try:
            sha = parse_commit_sha(commit_sha, code="HFARG001")
        except CodedError as error:
            raise RequestError(code=error.code) from None
        statement = (
            "SELECT cp.reference_json"
            + _REFERENCE_LOCATION
            + " AND cp.retained=1 AND cp.commit_sha=?"
        )
        parameters += (sha,)
    _require_visible(scope, identity.id, commit_sha)
    rows = scope.snapshot.query(statement, parameters)
    if not rows:
        raise _missing(scope)
    return IndexedSlice(
        ServiceResult(
            "reference read",
            {"locator_base": "published/", "reference": _exact_json(scope, rows[0][0])},
        )
    )


@dataclass(frozen=True, slots=True)
class _Publication:
    key: int
    publication_generation: int
    path: str
    digest: str
    header_json: str
    files: int
    dependencies: int


def _publication(
    scope: IndexedScope, request: PublicationQuery, *, retained: bool = False
) -> _Publication:
    identity = request.identity
    _require_visible(scope, identity.id, request.commit_sha, request.publication_id)
    rows = scope.snapshot.query(
        "SELECT e.publication_key,e.publication_generation,e.manifest_path,e.manifest_digest,"
        " e.manifest_header_json,e.file_count,e.dependency_count"
        " FROM repositories r JOIN publication_evidence e USING(repository_key)"
        " JOIN catalog_publications cp USING(publication_key,target_id,repository_key)"
        " WHERE r.repository_type=? AND r.repository_id=? AND e.target_id=?"
        " AND e.commit_sha=? AND e.publication_id=? AND cp.catalog_generation=?"
        " AND (?=0 OR cp.retained=1)",
        (
            identity.type,
            identity.id,
            scope.health.observation.target_id,
            request.commit_sha,
            request.publication_id,
            scope.generation,
            int(retained),
        ),
    )
    if not rows:
        raise _missing(scope)
    key, generation, path, digest, header, files, dependencies = rows[0]
    _require_visible(scope, path, digest)
    return _Publication(key, int(generation), path, digest, header, files, dependencies)


def _manifest_data(scope: IndexedScope, evidence: _Publication) -> dict[str, Any]:
    return {
        "manifest": _exact_json(scope, evidence.header_json),
        "source_digest": evidence.digest,
        "tree_base": _TREE_BASE,
    }


def manifest(scope: IndexedScope, request: PublicationQuery) -> IndexedSlice:
    """Read the exact immutable manifest header, including validated repair grace evidence."""
    data = _manifest_data(scope, _publication(scope, request))
    return IndexedSlice(ServiceResult("manifest read", data | {"projection": "header"}))


def manifest_collection(
    scope: IndexedScope,
    request: PublicationQuery,
    window: PageWindow,
    collection: ManifestCollection,
) -> IndexedSlice:
    """Page one immutable collection by its manifest-defined order."""
    evidence = _publication(scope, request)
    if collection == "files":
        statement = (
            "SELECT entry_json FROM manifest_files WHERE publication_key=?"
            " ORDER BY path LIMIT ? OFFSET ?"
        )
        count = evidence.files
    elif collection == "dependencies":
        statement = (
            "SELECT entry_json FROM manifest_dependencies WHERE publication_key=?"
            " ORDER BY ordinal LIMIT ? OFFSET ?"
        )
        count = evidence.dependencies
    else:
        raise RequestError
    rows = scope.snapshot.query(statement, (evidence.key, *_page(window)))
    if len(rows) != min(window.limit + 1, max(0, count - window.offset)):
        message = "Indexed publication collection membership disagrees with the manifest"
        raise ReadIndexError.single(message, code="HFAPI023")
    data = _manifest_data(scope, evidence) | {
        "projection": True,
        "collection": collection,
        "entries": [_exact_json(scope, raw) for (raw,) in rows[: window.limit]],
        "total_entries": count,
    }
    return IndexedSlice(ServiceResult("manifest read", data), _following(window, len(rows)))


def card(scope: IndexedScope, request: PublicationQuery) -> IndexedSlice:
    """Read inert presentation for the exact observed retained member (ADR142)."""
    evidence = _publication(scope, request, retained=True)
    rows = scope.snapshot.query(
        "SELECT c.card_json,f.sha256,x.source_kind IS NOT NULL FROM card_observations o"
        " LEFT JOIN card_evidence c USING(publication_key,source_digest)"
        " LEFT JOIN manifest_files f ON f.publication_key=o.publication_key AND f.path='README.md'"
        " LEFT JOIN publication_source_failures x ON x.catalog_generation=o.catalog_generation"
        " AND x.publication_key=o.publication_key AND x.source_kind='card'"
        " WHERE o.catalog_generation=? AND o.publication_key=?",
        (scope.generation, evidence.key),
    )
    if not rows:
        message = "Indexed retained publication lacks card observation coverage"
        raise ReadIndexError.single(message, code="HFAPI023")
    raw, readme_sha, failed = rows[0]
    if raw is None:
        if failed:
            message = "No prior card capture is available for the incomplete observation"
            raise _unavailable(message)
        payload = {
            "schema_version": 1,
            "kind": "repository_card",
            "archive_id": scope.health.observation.archive_id,
            "repository_type": request.identity.type,
            "repository_id": request.identity.id,
            "commit_sha": request.commit_sha,
            "publication_id": request.publication_id,
            "publication_generation": evidence.publication_generation,
            "manifest_path": evidence.path,
            "manifest_digest": evidence.digest,
            "source_path": "README.md" if readme_sha is not None else None,
            "expected_source_sha256": readme_sha,
            "captured_at": None,
            "presentation_version": None,
            "state": "not_captured",
            "markdown": None,
            "presentation_sha256": None,
            "diagnostics": [],
        }
    else:
        payload = _json_object(raw)
        if payload["markdown"] is not None and not scope.visibility.visible(payload["markdown"]):
            payload |= {
                "state": "unsafe",
                "markdown": None,
                "presentation_sha256": None,
                "diagnostics": sorted({*payload["diagnostics"], "secret_suppressed"}),
            }
    result = RepositoryCardRead.model_validate(payload).to_payload()
    if not scope.visibility.json_visible(json.dumps(result)):
        raise _unavailable(_HIDDEN)
    warnings = (
        (Problem("HFWRN011", "Card capture is from a prior successful observation"),)
        if failed
        else ()
    )
    return IndexedSlice(ServiceResult("card read", result, warnings=warnings))
