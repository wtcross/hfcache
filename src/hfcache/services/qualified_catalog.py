"""Run catalog predicates over a selected target vector in one SQL snapshot (INV-024)."""

# Reuse the indexed predicate, visibility and projection implementation. Only closed
# SQL fragments are interpolated. All values from requests and storage are parameters.
# ruff: noqa: SLF001, S608

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from hfcache.errors import RequestError
from hfcache.qualified_read_models import (
    QualifiedCatalogDetailPayload,
    QualifiedCatalogEntry,
    QualifiedCatalogSearchPayload,
    QualifiedLibraryPayload,
)
from hfcache.services import indexed_catalog as catalog
from hfcache.services import qualified_repository as repository
from hfcache.services.indexed_support import PageWindow
from hfcache.services.qualified_scope import QualifiedScope, inconsistent

if TYPE_CHECKING:
    from hfcache.catalog_query_models import CatalogFacetPayload, CatalogQuery, Facet
    from hfcache.identity import RepositoryIdentity
    from hfcache.read_database import SQLRow, SQLValue
    from hfcache.services.indexed_support import IndexedSlice


_INTENT = """WITH intent AS (
 SELECT ?1 AS selected,?2 AS repo_type,?3 AS repo_id,?4 AS query_text,
        ?5 AS tags_all,?6 AS tags_any,?7 AS current_tags,?8 AS format,
        ?9 AS quantization,?10 AS quantization_method,?11 AS bits,?12 AS maximum_bytes,
        ?13 AS sha,?14 AS publication,?15 AS page_limit,?16 AS page_offset,
        ?17 AS named,?18 AS desired
)"""
# Among unmanaged tag snapshots use one most recent observed set, breaking ties by
# stable target ID. Never union unrelated cuts into a purportedly observed tag set.
# The CROSS JOINs drive keyed evidence lookups from the selected subjects/publications.
# Otherwise SQLite may scan unrelated generations or historical Library versions (INV-024).
_CATALOG = """
, scoped AS MATERIALIZED (
    SELECT r.*,CASE WHEN r.enabled IS NOT NULL THEN 'configured'
               WHEN t.repository_key IS NOT NULL THEN 'last_observed' ELSE 'unknown' END AS origin,
        t.observed_at AS tag_at,t.catalog_generation AS tag_generation,
        tf.repository_key IS NOT NULL AS tag_failed
    FROM subjects r JOIN intent i
    LEFT JOIN tag_sets t ON t.repository_key=r.repository_key AND t.catalog_generation=(
        SELECT o.catalog_generation FROM observed o
        CROSS JOIN tag_sets candidate USING(catalog_generation,repository_key)
        WHERE r.enabled IS NULL AND o.repository_key=r.repository_key
          AND candidate.origin='last_observed'
        ORDER BY candidate.observed_at DESC,o.target_id LIMIT 1)
    LEFT JOIN tag_source_failures tf ON tf.catalog_generation=t.catalog_generation
      AND tf.repository_key=t.repository_key
    WHERE {scope} AND (i.repo_type IS NULL OR r.repository_type=i.repo_type)
      AND (i.repo_id IS NULL OR r.repository_id=i.repo_id)
), publications AS MATERIALIZED (
    SELECT cp.catalog_generation,e.target_id,cp.publication_key,s.repository_key,
        s.repository_type,e.commit_sha,
        e.publication_generation,e.publication_id,coalesce(o.coverage,'missing') AS raw_coverage,
        o.header_json,o.observed_at,
        index_visible(e.commit_sha) AND index_visible(e.publication_id)
        AND index_visible(e.publication_generation) AND (o.observed_at IS NULL OR (
            index_visible(o.observed_at) AND
            index_visible(replace(substr(o.observed_at,1,19),'T',' ')
            || CASE WHEN substr(o.observed_at,20,7)='.000000' THEN ''
                    ELSE substr(o.observed_at,20,7) END
            || '+00:00'))) AS visible,sf.publication_key IS NOT NULL AS technical_failed
    FROM observed obs CROSS JOIN scoped s ON s.repository_key=obs.repository_key JOIN intent i
    CROSS JOIN catalog_publications cp INDEXED BY {publication_index}
        ON cp.catalog_generation=obs.catalog_generation
        AND cp.repository_key=s.repository_key
    JOIN publication_evidence e ON e.publication_key=cp.publication_key
        AND e.target_id=obs.target_id AND e.repository_key=s.repository_key
    LEFT JOIN publication_observations o ON o.catalog_generation=cp.catalog_generation
       AND o.publication_key=cp.publication_key
    LEFT JOIN publication_source_failures sf ON sf.catalog_generation=cp.catalog_generation
       AND sf.publication_key=cp.publication_key AND sf.source_kind='technical'
    WHERE {publications}
), public_tags AS MATERIALIZED (
    SELECT s.repository_key,t.tag,t.folded_tag,s.origin FROM scoped s
    CROSS JOIN library_tags t ON t.repository_key=s.repository_key AND t.version=s.version
    WHERE s.enabled IS NOT NULL AND index_visible(t.tag)
    UNION ALL
    SELECT s.repository_key,t.tag,t.folded_tag,s.origin FROM scoped s
    CROSS JOIN tags t ON t.catalog_generation=s.tag_generation AND t.repository_key=s.repository_key
    WHERE s.enabled IS NULL AND index_visible(t.tag)
), effective_tags AS (
    SELECT t.* FROM public_tags t JOIN intent i WHERE NOT i.current_tags OR t.origin='configured'
), visible_formats AS MATERIALIZED (
    SELECT p.repository_key,d.format FROM publications p
    CROSS JOIN dataset_formats d ON d.catalog_generation=p.catalog_generation
      AND d.publication_key=p.publication_key
    WHERE p.repository_type='dataset' AND p.visible AND p.raw_coverage IN ('usable','partial')
      AND index_visible(d.format) AND d.format=lower(d.format)
)
"""


@dataclass(frozen=True, slots=True, kw_only=True)
class Selection(catalog._Selection):
    qualified: QualifiedScope

    @property
    def base(self) -> str:
        # Current membership implies retained membership in the projection schema.
        # Read the shared locator fields from immutable evidence so both partial
        # membership indexes cover the lookup without loading reference JSON.
        index = "retained_sha"
        if self.exact is not None:
            predicate = "cp.retained=1 AND cp.commit_sha=i.sha AND e.publication_id=i.publication"
        elif self.query.revision_scope == "current":
            predicate = "cp.is_current=1"
            index = "current_publication"
        else:
            predicate = "cp.retained=1"
        return (
            _INTENT
            + (
                repository.REPOSITORY_CTES
                if self.identity is None
                else repository.SINGLE_REPOSITORY_CTES
            )
            + _CATALOG.format(
                scope={"archived": "r.archived", "configured": "r.enabled IS NOT NULL", "all": "1"}[
                    self.query.scope
                ],
                publications=predicate,
                publication_index=index,
            )
        )

    def parameters(self, window: PageWindow) -> tuple[SQLValue, ...]:
        params = super(Selection, self).parameters(window)
        return (
            self.qualified.generations,
            *params[1:],
            int(self.qualified.named),
            self.qualified.desired_target_id,
        )


def _selection(scope: QualifiedScope, query: CatalogQuery) -> Selection:
    return Selection(scope=scope.common, query=query, qualified=scope)


def _exact(
    scope: QualifiedScope,
    identity: RepositoryIdentity,
    revision_scope: Literal["current", "retained"],
    sha: str | None,
    publication: str | None,
) -> Selection:
    selection = catalog._exact(scope.common, identity, revision_scope, sha, publication)
    return Selection(
        scope=scope.common,
        query=selection.query,
        identity=identity,
        exact=selection.exact,
        qualified=scope,
    )


def _entries(
    selection: Selection, rows: tuple[SQLRow, ...]
) -> tuple[list[QualifiedCatalogEntry], dict[int, list[repository.Member]]]:
    attributed = []
    for kind, repo_type, repo_id, raw in rows:
        fields = json.loads(raw)
        representative, desired, key = fields[-3:]
        entry = catalog._entry(selection, (kind, repo_type, repo_id, json.dumps(fields[:-3])))
        attributed.append((key, entry, representative, desired))
    members = repository.page_members(selection.qualified, tuple(item[0] for item in attributed))
    entries = []
    for key, entry, representative, desired in attributed:
        items = members[key]
        located = next(
            (item.placement.locator for item in items if item.key == representative), None
        )
        if representative is not None and located is None:
            raise inconsistent()
        entries.append(
            QualifiedCatalogEntry(
                **entry.model_dump(),
                desired_target_id=desired,
                placements=tuple(item.placement for item in items),
                representative_locator=located,
            )
        )
    return entries, members


def _search(
    selection: Selection, window: PageWindow, requested: tuple[Facet, ...] = ()
) -> tuple[
    QualifiedCatalogSearchPayload,
    dict[int, list[repository.Member]],
    int | None,
    dict[Facet, CatalogFacetPayload],
]:
    sql = catalog._COVERAGE + selection.matches(requested) + catalog._SEARCH_CTES
    if requested:
        catalog._check_facets(requested)
        sql += catalog._FACET_CTES.format(members=catalog._facet_union(requested, selection))
    sql += (
        catalog._COVERAGE_ROW.format(
            coverage=catalog._COVERAGE_VALUES, total=",(SELECT count(*) FROM matched)"
        )
        + " UNION ALL "
        + catalog._SEARCH_PROJECTION.format(
            attribution=",m.publication_key,p.desired_target_id,p.repository_key"
        )
    )
    if requested:
        sql += " UNION ALL " + catalog._FACET_ROWS.format(predicate="f.rank<=i.page_limit")
    rows = selection.select(sql + catalog._RESULT_ORDER, window)
    values = json.loads(rows[0][3])
    coverage, total = selection.coverage(values[:-1]), values[-1]
    if window.offset > total:
        raise catalog._stale()
    matches = tuple(row for row in rows if row[0] == catalog._SEARCH_SECTION)
    entries, members = _entries(selection, matches[: window.limit])
    panels, _ = catalog._facet_payloads(
        selection,
        PageWindow(window.limit),
        requested,
        coverage,
        tuple(row for row in rows if row[0] == catalog._FACET_SECTION),
    )
    payload = QualifiedCatalogSearchPayload(
        catalog_identity=selection.scope.catalog_identity,
        coverage=coverage,
        total_matches=total,
        entries=tuple(entries),
    )
    return payload, members, window.following(len(matches)), panels


def search(scope: QualifiedScope, query: CatalogQuery, window: PageWindow) -> IndexedSlice:
    payload, _, following, _ = _search(_selection(scope, query), window)
    return catalog._result(
        scope.common, "catalog.search", payload.model_dump(mode="json"), payload.coverage, following
    )


def facets(
    scope: QualifiedScope, query: CatalogQuery, window: PageWindow, facet: Facet
) -> IndexedSlice:
    panels, following = catalog._facets(_selection(scope, query), window, (facet,))
    payload = panels[facet]
    return catalog._result(
        scope.common, "catalog.facets", payload.model_dump(mode="json"), payload.coverage, following
    )


def library(
    scope: QualifiedScope, query: CatalogQuery, window: PageWindow, facets: tuple[Facet, ...]
) -> IndexedSlice:
    selection = _selection(scope, query)
    payload, members, following, panels = _search(selection, window, facets)
    statuses = repository.grouped_status(scope, tuple(members))
    rows = []
    for (key, items), entry in zip(members.items(), payload.entries, strict=True):
        row = {"repository_type": entry.repository_type, "repository_id": entry.repository_id}
        members_for_row = []
        for target, inventory in repository.inventories(items, enabled=entry.enabled).items():
            own = [item for item in items if item.placement.locator.target_id == target]
            current = next(
                (item.revision for item in own if item.placement.membership == "current"), None
            )
            representative = next(
                (
                    item.revision
                    for item in own
                    if item.placement.locator == entry.representative_locator
                ),
                None,
            )
            status = statuses[key, target]
            members_for_row.append(
                row
                | {
                    "target_id": target,
                    "inventory": inventory,
                    "status": {
                        name: status[name] for name in ("last_run_status", "verification_state")
                    },
                    "current_revision": current,
                    "representative_revision": representative,
                }
            )
        rows.append(
            row
            | {
                "desired_target_id": entry.desired_target_id,
                "placements": entry.placements,
                "members": members_for_row,
            }
        )
    combined = QualifiedLibraryPayload.model_validate(
        {"search": payload, "facets": panels, "rows": rows}
    )
    return catalog._result(
        scope.common,
        "catalog.library",
        combined.model_dump(mode="json"),
        payload.coverage,
        following,
    )


def detail(
    scope: QualifiedScope,
    identity: RepositoryIdentity,
    revision_scope: Literal["current", "retained"],
    sha: str | None,
    publication: str | None,
) -> IndexedSlice:
    selection = _exact(scope, identity, revision_scope, sha, publication)
    main, members, _, _ = _search(selection, PageWindow(1))
    if not main.entries or (selection.exact is not None and not main.coverage.publications):
        raise scope.missing()
    observations = selection.select(
        catalog._COVERAGE
        + """
        SELECT p.publication_key,p.commit_sha,p.publication_id,p.publication_generation,
               p.header_json,s.state
        FROM publications p JOIN publication_states s USING(publication_key)
        WHERE p.visible AND p.header_json IS NOT NULL
        ORDER BY p.target_id,length(p.publication_generation),p.publication_generation,
                 p.commit_sha,p.publication_id
        LIMIT (SELECT page_limit FROM intent)
    """,
        PageWindow(catalog.MAXIMUM_SUMMARIES),
    )
    if len(observations) > catalog.MAXIMUM_SUMMARIES:
        raise catalog._limit()
    by_key = {item.key: item.placement.locator for items in members.values() for item in items}
    payload = QualifiedCatalogDetailPayload.model_validate(
        {
            "catalog_identity": scope.common.catalog_identity,
            "coverage": main.coverage,
            "entry": main.entries[0],
            "observations": [
                {"locator": by_key[row[0]], "observation": catalog._summary(scope.common, row[1:])}
                for row in observations
            ],
        }
    )
    return catalog._result(
        scope.common, "catalog.detail", payload.model_dump(mode="json"), payload.coverage
    )


def variants(  # noqa: PLR0913, PLR0917 - scoped publication and bounds
    scope: QualifiedScope,
    identity: RepositoryIdentity,
    window: PageWindow,
    revision_scope: Literal["current", "retained"],
    sha: str | None,
    publication: str | None,
) -> IndexedSlice:
    if identity.type != "model":
        raise RequestError
    return catalog.variant_page(_exact(scope, identity, revision_scope, sha, publication), window)
