"""Group selected observations by repository and join exact immutable evidence (INV-026)."""

# Only fixed SQL clauses are composed. Both profiles share the indexed evidence
# predicates and field conversions. All data and selectors use bound parameters.
# ruff: noqa: S608, SLF001

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from hfcache.errors import ConfigurationError, RequestError
from hfcache.identity import parse_selector
from hfcache.qualified_read_models import PublicationLocator, QualifiedPlacement
from hfcache.read_database import LOCATOR_FIELDS
from hfcache.services import indexed_reports, indexed_repository
from hfcache.services.context import ServiceResult
from hfcache.services.indexed_support import IndexedSlice
from hfcache.services.qualified_scope import QualifiedScope, locator

if TYPE_CHECKING:
    from hfcache.read_database import SQLRow
    from hfcache.services.indexed_repository import InventoryMode
    from hfcache.services.indexed_support import PageWindow
    from hfcache.services.queries import PublicationQuery, RepositoryQuery

MAX_GROUPS = 100
MAX_PLACEMENTS = 1024

# Shared by catalog matching and inventory. Only an archived observation establishes
# membership on a named target. A removed Library version contributes no desired intent.
_REPOSITORY_CTES = """
, observed AS MATERIALIZED (
    SELECT g.catalog_generation,p.repository_key,g.target_id
    FROM intent i JOIN json_each(i.selected) cut
    JOIN catalog_generations g ON g.catalog_generation=cut.value
    CROSS JOIN placements p INDEXED BY placement_scope
      ON p.catalog_generation=g.catalog_generation AND p.archive_state='archived'{observed_key}
), desired AS MATERIALIZED (
    SELECT v.repository_key,v.enabled,v.version,d.target_id,v.desired_revision
    FROM library_heads h CROSS JOIN library_versions v ON v.repository_key=h.repository_key
        AND v.version=h.current_version AND v.removed=0{desired_key}
    JOIN library_destinations d ON d.repository_key=v.repository_key AND d.library_version=v.version
), repo_keys AS (
    SELECT repository_key,max(archived) AS archived FROM (
        SELECT repository_key,1 AS archived FROM observed
        UNION ALL SELECT d.repository_key,0 FROM desired d JOIN intent i WHERE i.named=0
    ) GROUP BY repository_key
), subjects AS NOT MATERIALIZED (
    SELECT k.repository_key,r.repository_type,r.repository_id,r.folded_id,d.enabled,
        d.version,d.target_id AS desired_target_id,d.desired_revision,
        k.archived
    FROM repo_keys k CROSS JOIN repositories r USING(repository_key)
    LEFT JOIN desired d USING(repository_key) JOIN intent i
    WHERE (i.desired IS NULL OR d.target_id=i.desired) AND index_visible(r.repository_id)
)
"""
REPOSITORY_CTES = _REPOSITORY_CTES.format(observed_key="", desired_key="")
# A catalog detail or variants request binds the type and ID in ?2 and ?3. Restrict both
# membership sources before materializing them, including configured-only
# entries that have no observed placement in the selected generations.
_IDENTITY_KEY = (
    "(SELECT repository_key FROM repositories WHERE repository_type=?2 AND repository_id=?3)"
)
SINGLE_REPOSITORY_CTES = _REPOSITORY_CTES.format(
    observed_key=f" AND p.repository_key={_IDENTITY_KEY}",
    desired_key=f" AND h.repository_key={_IDENTITY_KEY}",
)
_PUBLICATION_JOINS = (
    """
 JOIN publication_evidence e
    USING(publication_key,target_id,repository_key)
 JOIN repositories r USING(repository_key)
"""
    + indexed_repository._VERIFICATION
)


def too_many() -> RequestError:
    return RequestError(
        code="HFAPI006", status_code=413, message="Repository page exceeds placement limit"
    )


@dataclass(frozen=True, slots=True)
class Member:
    key: int
    placement: QualifiedPlacement
    revision: dict[str, Any]


def member(scope: QualifiedScope, row: SQLRow) -> Member:
    subject = locator(scope, row[2:11])
    selected = scope.targets[subject.target_id]
    revision = indexed_repository._revision(selected, row[12:])
    health = selected.health
    return Member(
        row[0],
        QualifiedPlacement(
            locator=subject,
            membership="current" if row[11] else "retained",
            verification_state=revision["verification_state"],
            observed_at=health.observation.last_complete_reconciliation,
            availability="unavailable"
            if (
                subject.target_id in scope.provider_unavailable
                or health.source_state == "unavailable"
            )
            else "last_observed",
        ),
        revision,
    )


_MEMBER_FIELDS = (
    "cp.publication_key,cp.repository_key,"
    + LOCATOR_FIELDS
    + ",cp.is_current,"
    + indexed_repository._REVISION_FIELDS
)


def page_members(scope: QualifiedScope, keys: tuple[int, ...]) -> dict[int, list[Member]]:
    if len(keys) > MAX_GROUPS:
        raise too_many()
    result: dict[int, list[Member]] = {key: [] for key in keys}
    if not keys:
        return result
    rows = scope.common.snapshot.query(
        "SELECT "
        + _MEMBER_FIELDS
        + " FROM catalog_publications cp INDEXED BY retained_sha"
        + _PUBLICATION_JOINS
        + " WHERE cp.catalog_generation IN (SELECT value FROM json_each(?))"
        " AND cp.repository_key IN (SELECT value FROM json_each(?)) AND cp.retained=1"
        " ORDER BY cp.repository_key,cp.target_id,cp.commit_sha,e.publication_id LIMIT ?",
        (scope.generations, json.dumps(keys), MAX_PLACEMENTS + 1),
    )
    if len(rows) > MAX_PLACEMENTS:
        raise too_many()
    for row in rows:
        result[row[1]].append(member(scope, row))
    return result


def exact_locator(
    scope: QualifiedScope, request: PublicationQuery, *, reference_membership: str | None = None
) -> PublicationLocator:
    selected = scope.common
    rows = selected.snapshot._exact_locator_query(
        generation=selected.generation,
        target_id=selected.health.observation.target_id,
        repository_type=request.identity.type,
        repository_id=request.identity.id,
        commit_sha=request.commit_sha,
        publication_id=request.publication_id,
        reference_membership=reference_membership,
    )
    if not rows:
        raise scope.missing()
    return locator(scope, rows[0])


def grouped_status(
    scope: QualifiedScope, keys: tuple[int, ...]
) -> dict[tuple[int, str], dict[str, Any]]:
    if not keys:
        return {}
    rows = scope.common.snapshot.query(
        "SELECT p.repository_key,p.target_id,p.status_json,coalesce(v.state,'unverified'),"
        + indexed_repository._VISIBLE_MEMBERSHIP
        + " FROM placements p LEFT JOIN catalog_publications cp"
        " ON cp.catalog_generation=p.catalog_generation"
        " AND cp.repository_key=p.repository_key AND cp.is_current=1"
        + indexed_repository._VERIFICATION
        + " WHERE p.catalog_generation IN (SELECT value FROM json_each(?))"
        " AND p.repository_key IN (SELECT value FROM json_each(?)) AND p.archive_state='archived'"
        " ORDER BY p.repository_key,p.target_id LIMIT ?",
        (scope.generations, json.dumps(keys), MAX_PLACEMENTS + 1),
    )
    if len(rows) > MAX_PLACEMENTS:
        raise too_many()
    return {
        (key, target): indexed_repository._status_repository(
            scope.targets[target], (raw, verified, visible)
        )
        for key, target, raw, verified, visible in rows
    }


def inventories(items: list[Member], *, enabled: bool | None) -> dict[str, dict[str, Any]]:
    targets: dict[str, dict[str, Any]] = {}
    for item in items:
        source = item.placement.locator
        value = targets.setdefault(
            source.target_id,
            {
                "repository_type": source.repository_type,
                "repository_id": source.repository_id,
                "managed": enabled is not None,
                "enabled": enabled,
                "current_commit_sha": None,
                "current_publication_id": None,
                "retained_revisions": 0,
            },
        )
        value["retained_revisions"] += 1
        if item.placement.membership == "current":
            value.update(
                current_commit_sha=source.commit_sha, current_publication_id=source.publication_id
            )
    return targets


def inventory(
    scope: QualifiedScope, request: RepositoryQuery, window: PageWindow, mode: InventoryMode
) -> IndexedSlice:
    selectors = tuple(sorted({parse_selector(s).identity.sort_key for s in request.selectors}))
    base = """WITH intent(selected,named,desired) AS (VALUES(?1,?2,?3))""" + REPOSITORY_CTES
    args = (scope.generations, int(scope.named), scope.desired_target_id)
    selected = "SELECT json_extract(value,'$[0]'),json_extract(value,'$[1]') FROM json_each(?4)"
    if selectors and scope.common.snapshot.query(
        base
        + " SELECT * FROM ("
        + selected
        + ") EXCEPT SELECT repository_type,repository_id FROM subjects LIMIT 1",
        (*args, json.dumps(selectors)),
    ):
        failure = scope.missing()
        if isinstance(failure, RequestError):
            message = "No visible repository matches a selector"
            raise ConfigurationError.single(message, code="HFARG004")
        raise failure
    where = (
        " WHERE (?4='[]' OR (s.repository_type,s.repository_id) IN (" + selected + "))"
        " AND (?5 IS NULL OR s.repository_type=?5)"
    )
    parameters = (
        *args,
        json.dumps(selectors),
        request.repository_type,
        window.limit + 1,
        window.offset,
    )
    if mode == "revisions":
        rows = scope.common.snapshot.query(
            base
            + " SELECT "
            + _MEMBER_FIELDS
            + " FROM catalog_publications cp"
            + _PUBLICATION_JOINS
            + " JOIN subjects s ON s.repository_key=cp.repository_key"
            + where
            + " AND cp.retained=1 AND cp.catalog_generation IN (SELECT value FROM json_each(?1))"
            " AND "
            + indexed_repository._REVISION_VISIBLE
            + " ORDER BY s.repository_type,s.repository_id,cp.target_id,"
            + indexed_repository._REVISION_ORDER
            + " LIMIT ?6 OFFSET ?7",
            parameters,
        )
        revisions = []
        for row in rows[: window.limit]:
            found = member(scope, row)
            revisions.append(
                {
                    "locator": found.placement.locator.model_dump(mode="json"),
                    "revision": found.revision,
                    "membership": found.placement.membership,
                }
            )
        return IndexedSlice(
            ServiceResult("list", {"revisions": revisions}), window.following(len(rows))
        )
    if mode not in {"repositories", "status"}:
        raise RequestError
    rows = scope.common.snapshot.query(
        base + " SELECT s.repository_key,s.repository_type,s.repository_id,"
        "s.desired_target_id,s.enabled,s.desired_revision FROM subjects s"
        + where
        + (" AND s.archived" if mode == "repositories" else "")
        + " ORDER BY s.repository_type,s.repository_id LIMIT ?6 OFFSET ?7",
        parameters,
    )
    page = rows[: window.limit]
    keys = tuple(row[0] for row in page)
    grouped = page_members(scope, keys)
    statuses = grouped_status(scope, keys) if mode == "status" else {}
    repositories = []
    for key, kind, repository, desired, enabled, revision in page:
        inventory_by_target = inventories(
            grouped[key], enabled=None if enabled is None else bool(enabled)
        )
        members = []
        for target, value in inventory_by_target.items():
            if mode == "status":
                status = statuses[(key, target)] | {
                    "managed": enabled is not None,
                    "enabled": value["enabled"],
                    "requested_revision": revision,
                }
                members.append({"target_id": target, "status": status})
            else:
                members.append({"target_id": target, "inventory": value})
        repositories.append(
            {
                "repository_type": kind,
                "repository_id": repository,
                "desired_target_id": desired,
                "members": members,
            }
        )
    data: dict[str, Any] = {"repositories": repositories}
    if mode == "status":
        data["archives"] = [
            {"target_id": target, "archive": indexed_reports.archive_health(item)}
            for target, item in scope.targets.items()
        ]
    return IndexedSlice(
        ServiceResult("status" if mode == "status" else "list", data), window.following(len(rows))
    )
