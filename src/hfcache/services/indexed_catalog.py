"""Generation-scoped Library and catalog reads over the local projection (INV-024)."""

# SQL substitutions are fixed clauses or closed facet identifiers. Source and
# request values are always bound independently of the SQL text.
# ruff: noqa: S608

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from hfcache.catalog_models import ModelVariant, SourceObservation
from hfcache.catalog_query_models import (
    MAX_PAGE_ENTRIES,
    CatalogCoverage,
    CatalogDetailPayload,
    CatalogEntry,
    CatalogFacetPayload,
    CatalogFacetValue,
    CatalogQuery,
    CatalogSearchPayload,
    CatalogVariantsPayload,
    Facet,
    ObservationSummary,
    QualifiedVariant,
)
from hfcache.errors import IntegrityError, Problem, RequestError
from hfcache.identity import parse_commit_sha, parse_publication_id
from hfcache.indexed_wire_models import (
    IndexedLibraryPayload,
    IndexedLibraryRow,
    IndexedLibraryStatus,
)
from hfcache.metadata import QueryLimitError
from hfcache.models import parse_timestamp
from hfcache.services.catalog_queries import MAXIMUM_PROJECTION_BYTES, MAXIMUM_SUMMARIES, _variant
from hfcache.services.context import ServiceResult
from hfcache.services.indexed_support import IndexedScope, IndexedSlice, PageWindow
from hfcache.wire_models import RepositoryPayload, RevisionPayload

if TYPE_CHECKING:
    from hfcache.identity import RepositoryIdentity
    from hfcache.read_database import SQLRow, SQLValue

_FACETS: frozenset[Facet] = frozenset({"tag", "format", "quantization_method", "quantization"})
_SEARCH_SECTION = 1
_FACET_SECTION = 2
_LIBRARY_SECTION = 3
_SCOPE = {
    "archived": "p.archive_state='archived'",
    "configured": "ci.enabled IS NOT NULL",
    "all": "(p.archive_state='archived' OR ci.enabled IS NOT NULL)",
}

_BASE = """
WITH intent AS (
    SELECT ?1 AS generation,?2 AS repo_type,?3 AS repo_id,?4 AS query_text,
           ?5 AS tags_all,?6 AS tags_any,?7 AS current_tags,?8 AS format,
           ?9 AS quantization,?10 AS quantization_method,?11 AS bits,?12 AS maximum_bytes,
           ?13 AS sha,?14 AS publication,?15 AS page_limit,?16 AS page_offset
), scoped AS MATERIALIZED (
    SELECT p.repository_key,r.repository_type,r.repository_id,r.folded_id,ci.enabled,
           p.archive_state='archived' AS archived,ts.origin,ts.observed_at AS tag_at,
           tf.repository_key IS NOT NULL AS tag_failed
    FROM intent i JOIN placements p ON p.catalog_generation=i.generation
    JOIN repositories r ON r.repository_key=p.repository_key
    LEFT JOIN configured_intent ci ON ci.catalog_generation=i.generation
        AND ci.repository_key=p.repository_key
    LEFT JOIN tag_sets ts ON ts.catalog_generation=i.generation
        AND ts.repository_key=p.repository_key
    LEFT JOIN tag_source_failures tf ON tf.catalog_generation=i.generation
        AND tf.repository_key=p.repository_key
    WHERE p.target_id='default' AND {scope} {repository} AND index_visible(r.repository_id)
), publications AS MATERIALIZED (
    SELECT cp.catalog_generation,cp.target_id,cp.publication_key,cp.repository_key,
           s.repository_type,cp.commit_sha,cp.publication_generation,
           e.publication_id,coalesce(o.coverage,'missing') AS raw_coverage,o.header_json,
           o.observed_at,
           index_visible(cp.commit_sha) AND index_visible(e.publication_id)
             AND index_visible(cp.publication_generation)
             AND (o.observed_at IS NULL OR (index_visible(o.observed_at) AND index_visible(
                replace(substr(o.observed_at,1,19),'T',' ') || CASE
                    WHEN substr(o.observed_at,20,7)='.000000' THEN ''
                    ELSE substr(o.observed_at,20,7) END || '+00:00'
             ))) AS visible,
           sf.publication_key IS NOT NULL AS technical_failed
    FROM intent i JOIN scoped s
    JOIN catalog_publications cp ON cp.catalog_generation=i.generation
        AND cp.repository_key=s.repository_key AND cp.target_id='default' AND cp.retained=1
    JOIN publication_evidence e ON e.publication_key=cp.publication_key
    LEFT JOIN publication_observations o ON o.catalog_generation=i.generation
        AND o.publication_key=cp.publication_key
    LEFT JOIN publication_source_failures sf ON sf.catalog_generation=i.generation
        AND sf.publication_key=cp.publication_key AND sf.source_kind='technical'
    WHERE {publications}
), public_tags AS NOT MATERIALIZED (
    SELECT t.repository_key,t.tag,t.folded_tag,t.origin
    FROM intent i JOIN scoped s
    JOIN tags t ON t.catalog_generation=i.generation AND t.repository_key=s.repository_key
    WHERE index_visible(t.tag)
), effective_tags AS NOT MATERIALIZED (
    SELECT t.* FROM public_tags t JOIN intent i WHERE NOT i.current_tags OR t.origin='configured'
), visible_formats AS MATERIALIZED (
    SELECT p.repository_key,d.format FROM intent i JOIN publications p
    JOIN dataset_formats d ON d.catalog_generation=i.generation
        AND d.publication_key=p.publication_key
    WHERE p.repository_type='dataset' AND p.visible AND p.raw_coverage IN ('usable','partial')
      AND index_visible(d.format) AND d.format=lower(d.format)
)
"""

_COVERAGE = """
, publication_states AS MATERIALIZED (
    SELECT p.publication_key,CASE WHEN p.raw_coverage='missing' THEN 'missing'
           WHEN p.raw_coverage='usable' AND (
               p.technical_failed
               OR NOT index_json_visible(json_extract(p.header_json,'$.sources'))
               OR NOT index_json_visible(json_extract(p.header_json,'$.dataset_formats'))
               OR EXISTS (SELECT 1 FROM variants v WHERE v.catalog_generation=p.catalog_generation
                   AND v.publication_key=p.publication_key
                   AND NOT index_json_visible(v.variant_json))
           ) THEN 'partial' ELSE p.raw_coverage END AS state
    FROM publications p JOIN intent i WHERE p.visible
), coverage AS (
    SELECT (SELECT count(*) FROM scoped) AS repositories,
           (SELECT count(*) FROM scoped WHERE origin='unknown') AS unknown,
           (SELECT count(*) FROM scoped WHERE origin IS NULL) AS invalid,
           (SELECT count(*) FROM scoped WHERE tag_failed) AS tag_failed,
           (SELECT count(*) FROM scoped s WHERE s.archived AND NOT EXISTS (
               SELECT 1 FROM publications p WHERE p.repository_key=s.repository_key)) AS absent,
           EXISTS(SELECT 1 FROM publications p WHERE NOT p.visible) AS withheld,
           count(*) AS publications,
           count(*) FILTER(WHERE state='usable') AS usable,
           count(*) FILTER(WHERE state='partial') AS partial,
           count(*) FILTER(WHERE state='unsupported') AS unsupported,
           count(*) FILTER(WHERE state='failed') AS failed,
           count(*) FILTER(WHERE state='missing') AS missing
    FROM publication_states
)
"""

_COVERAGE_VALUES = (
    "repositories,unknown,invalid,tag_failed,absent,withheld,publications,"
    "usable,partial,unsupported,failed,missing"
)

_MATCHES = """
, text_matches AS {text_matches}, matching_variants AS {materialized} (
    SELECT p.catalog_generation,p.target_id,p.repository_key,p.publication_key,v.variant_id,
           p.commit_sha,p.publication_id,
           p.publication_generation,v.format,
           CASE WHEN v.quantization IS NULL OR index_visible(v.quantization)
                THEN v.quantization END AS quantization,
           CASE WHEN v.quantization_method IS NULL OR index_visible(v.quantization_method)
                THEN v.quantization_method END AS quantization_method
    FROM intent i {variant_subjects}
    CROSS JOIN variants v ON v.catalog_generation=p.catalog_generation
        AND v.publication_key=p.publication_key
    WHERE p.repository_type='model' AND p.visible AND p.raw_coverage IN ('usable','partial')
      AND v.eligible=1
      {technical_filters}
      AND index_variant_eligible(v.variant_json,v.eligible)
), matched AS {matched}
"""

_TEXT_MATCHES = """MATERIALIZED (
    SELECT s.* FROM scoped s JOIN intent i
    WHERE (i.query_text IS NULL OR instr(s.folded_id,i.query_text)>0 OR EXISTS (
            SELECT 1 FROM effective_tags t WHERE t.repository_key=s.repository_key
                AND instr(t.folded_tag,i.query_text)>0))
      AND NOT EXISTS (SELECT 1 FROM json_each(i.tags_all) requested WHERE NOT EXISTS (
            SELECT 1 FROM effective_tags t WHERE t.repository_key=s.repository_key
                AND t.tag=requested.value))
      AND (i.tags_any='[]' OR EXISTS (SELECT 1 FROM effective_tags t
            JOIN json_each(i.tags_any) requested ON t.tag=requested.value
            WHERE t.repository_key=s.repository_key))
)"""

_SEARCH_CTES = """
, page AS MATERIALIZED (
    SELECT * FROM matched ORDER BY repository_type,repository_id
    LIMIT (SELECT page_limit FROM intent) OFFSET (SELECT page_offset FROM intent)
), page_variants AS (
    SELECT m.*,count(*) OVER(PARTITION BY m.repository_key) AS variant_count,
           row_number() OVER(PARTITION BY m.repository_key ORDER BY
                length(m.publication_generation),m.publication_generation,
                m.commit_sha,m.publication_id,m.variant_id,m.target_id) AS rank
    FROM page p JOIN matching_variants m USING(repository_key)
), page_tags AS (
    SELECT t.repository_key,json_group_array(t.tag ORDER BY t.tag) AS tags
    FROM page p CROSS JOIN public_tags t USING(repository_key) GROUP BY t.repository_key
), page_formats AS (
    SELECT f.repository_key,json_group_array(DISTINCT f.format ORDER BY f.format) AS formats
    FROM page p CROSS JOIN visible_formats f USING(repository_key) GROUP BY f.repository_key
)
"""

_SEARCH_PROJECTION = """
SELECT 1,p.repository_type,p.repository_id,json_array(
       p.enabled,p.archived,p.origin,p.tag_at,json(coalesce(t.tags,'[]')),
       json(coalesce(f.formats,'[]')),coalesce(m.variant_count,0),
       m.commit_sha,m.publication_id,m.publication_generation,v.variant_json{attribution})
FROM page p JOIN intent i
LEFT JOIN page_tags t USING(repository_key)
LEFT JOIN page_formats f USING(repository_key)
LEFT JOIN page_variants m ON m.repository_key=p.repository_key AND m.rank=1
LEFT JOIN variants v ON v.catalog_generation=m.catalog_generation
    AND v.publication_key=m.publication_key AND v.variant_id=m.variant_id
"""

_SEARCH_ROWS = _SEARCH_PROJECTION.format(attribution="")

# Each page contributes at most its current and representative publication. No
# retained collection or per-repository query is materialized for the browser.
_LIBRARY_ROWS = """
SELECT 3,p.repository_type,p.repository_id,json_array(
       p.enabled,cp.commit_sha,ce.publication_id,
       json_extract(ps.status_json,'$.retained_revisions'),
       json_extract(ps.status_json,'$.last_run_status'),coalesce(cv.state,'unverified'),
       CASE WHEN ce.publication_key IS NULL THEN NULL ELSE json_array(
           ce.commit_sha,ce.file_count,ce.publication_generation,ce.publication_id,
           json_extract(ce.manifest_header_json,'$.published_at'),ce.total_bytes,
           coalesce(cv.state,'unverified')) END,
       CASE WHEN re.publication_key IS NULL THEN NULL ELSE json_array(
           re.commit_sha,re.file_count,re.publication_generation,re.publication_id,
           json_extract(re.manifest_header_json,'$.published_at'),re.total_bytes,
           coalesce(rv.state,'unverified')) END,
       NOT EXISTS(SELECT 1 FROM catalog_publications member INDEXED BY retained_sha
           JOIN publication_evidence evidence ON evidence.publication_key=member.publication_key
           WHERE member.catalog_generation=i.generation AND member.target_id='default'
             AND member.repository_key=p.repository_key AND member.retained=1
             AND NOT(index_visible(member.commit_sha) AND index_visible(evidence.publication_id)
                 AND index_visible(member.publication_generation))))
FROM page p JOIN intent i
JOIN placements ps ON ps.catalog_generation=i.generation
    AND ps.repository_key=p.repository_key AND ps.target_id='default'
LEFT JOIN catalog_publications cp ON cp.catalog_generation=i.generation
    AND cp.repository_key=p.repository_key AND cp.target_id='default' AND cp.is_current=1
LEFT JOIN publication_evidence ce ON ce.publication_key=cp.publication_key
LEFT JOIN publication_verification cverify ON cverify.catalog_generation=i.generation
    AND cverify.publication_key=ce.publication_key
LEFT JOIN verification_evidence cv ON cv.publication_key=cverify.publication_key
    AND cv.source_digest=cverify.source_digest
LEFT JOIN page_variants representative ON representative.repository_key=p.repository_key
    AND representative.rank=1
LEFT JOIN publication_evidence re ON re.publication_key=representative.publication_key
LEFT JOIN publication_verification rverify ON rverify.catalog_generation=i.generation
    AND rverify.publication_key=re.publication_key
LEFT JOIN verification_evidence rv ON rv.publication_key=rverify.publication_key
    AND rv.source_digest=rverify.source_digest
"""

_COVERAGE_ROW = """
SELECT 0 AS section,'' AS repo_type,'' AS repo_id,
       json_array({coverage}{total}) AS data FROM coverage
"""

_RESULT_ORDER = " ORDER BY section,repo_type,repo_id"

_TECHNICAL_PREDICATES = (
    ("format", "v.format=i.format"),
    ("quantization", "v.quantization=i.quantization AND index_visible(v.quantization)"),
    (
        "quantization_method",
        "v.quantization_method=i.quantization_method AND index_visible(v.quantization_method)",
    ),
    ("bits", "v.bits=i.bits AND index_visible(v.bits)"),
    ("max_variant_bytes", "v.total_bytes<=i.maximum_bytes AND index_visible(v.total_bytes)"),
)

_TECHNICAL_MATCH = """
(t.repository_type='model' AND EXISTS (
     SELECT 1 FROM matching_variants v WHERE v.repository_key=t.repository_key))
OR (t.repository_type='dataset' AND EXISTS (
     SELECT 1 FROM visible_formats d WHERE d.repository_key=t.repository_key AND d.format=i.format))
"""


def _invalid() -> IntegrityError:
    return IntegrityError.single("Indexed catalog evidence is inconsistent", code="HFVER008")


def _limit() -> QueryLimitError:
    return QueryLimitError.single("Indexed catalog query budget exceeded", code="HFAPI005")


def _absent(scope: IndexedScope) -> RequestError:
    if not scope.can_establish_absence:
        return RequestError(
            code="HFAPI009", status_code=503, message="Selected catalog cannot establish absence"
        )
    return RequestError(code="HFAPI007", status_code=404, message="Catalog entry absent")


def _stale() -> RequestError:
    return RequestError(code="HFAPI007", status_code=409, message="Catalog continuation is stale")


def _check_window(window: PageWindow) -> None:
    if type(window.limit) is not int or not 1 <= window.limit <= MAX_PAGE_ENTRIES:
        raise RequestError
    if not 0 <= window.offset <= 2**63 - 1:
        raise RequestError


@dataclass(frozen=True, slots=True)
class _Selection:
    scope: IndexedScope
    query: CatalogQuery
    identity: RepositoryIdentity | None = None
    exact: tuple[str, str] | None = None

    @property
    def base(self) -> str:
        repository = ""
        if self.identity is not None or self.query.repository_type is not None:
            repository += "AND r.repository_type=i.repo_type "
        if self.identity is not None:
            repository += "AND r.repository_id=i.repo_id"
        publication = (
            "cp.commit_sha=i.sha AND e.publication_id=i.publication"
            if self.exact is not None
            else "cp.is_current=1"
            if self.query.revision_scope == "current"
            else "1"
        )
        return _BASE.format(
            scope=_SCOPE[self.query.scope], repository=repository, publications=publication
        )

    @property
    def text_filtered(self) -> bool:
        return bool(self.query.q or self.query.tags_all or self.query.tags_any)

    def matches(self, facets: tuple[Facet, ...] = ()) -> str:
        filters = " ".join(
            f"AND {sql}"
            for field, sql in _TECHNICAL_PREDICATES
            if getattr(self.query, field) is not None
        )
        shared_variants = self.query.technical_required or any(facet != "tag" for facet in facets)
        # Unfiltered subjects are the shared scoped relation. Copying it for both
        # text and technical matching builds full-catalog tables and indexes twice.
        return _MATCHES.format(
            text_matches=(
                _TEXT_MATCHES if self.text_filtered else "NOT MATERIALIZED (SELECT * FROM scoped)"
            ),
            materialized="MATERIALIZED" if shared_variants else "NOT MATERIALIZED",
            variant_subjects=(
                "CROSS JOIN text_matches t ON t.repository_type='model' "
                "CROSS JOIN publications p ON p.repository_key=t.repository_key"
                if self.text_filtered
                else "CROSS JOIN publications p"
            ),
            technical_filters=filters,
            matched=(
                "MATERIALIZED (SELECT t.* FROM text_matches t JOIN intent i WHERE "
                + _TECHNICAL_MATCH
                + ")"
                if self.query.technical_required
                else "NOT MATERIALIZED (SELECT * FROM text_matches)"
            ),
        )

    def select(self, sql: str, window: PageWindow) -> tuple[SQLRow, ...]:
        return self.scope.snapshot.query(self.base + sql, self.parameters(window))

    def parameters(self, window: PageWindow) -> tuple[SQLValue, ...]:
        _check_window(window)
        identity, query = self.identity, self.query
        sha, publication = self.exact or (None, None)
        parameters: tuple[SQLValue, ...] = (
            self.scope.generation,
            identity.type if identity else query.repository_type,
            identity.id if identity else None,
            query.q,
            json.dumps(query.tags_all, separators=(",", ":")),
            json.dumps(query.tags_any, separators=(",", ":")),
            int(query.tag_source == "current_only"),
            query.format,
            query.quantization,
            query.quantization_method,
            query.bits,
            query.max_variant_bytes,
            sha,
            publication,
            window.limit + 1,
            window.offset,
        )
        return parameters

    def coverage(self, values: list[int]) -> CatalogCoverage:
        (
            repositories,
            unknown,
            invalid,
            tag_failed,
            absent,
            withheld,
            publications,
            usable,
            partial,
            unsupported,
            failed,
            missing,
        ) = values
        if invalid or (absent and self.exact is None and self.query.revision_scope == "current"):
            raise _invalid()
        return CatalogCoverage(
            repositories=repositories,
            tags_known=repositories - unknown,
            tags_unknown=unknown,
            publications=publications,
            usable=usable,
            partial=partial,
            unsupported=unsupported,
            failed=failed,
            missing=missing,
            technical_required=self.query.technical_required,
            incomplete=bool(unknown or tag_failed or withheld or usable != publications),
        )


def _qualified(
    raw: str, sha: str, publication: str, generation: str, *, supported: bool
) -> QualifiedVariant:
    try:
        clean = _variant(ModelVariant.model_validate_json(raw), supported=supported)
        if clean is not None:
            return QualifiedVariant(
                commit_sha=sha,
                publication_id=publication,
                publication_generation=int(generation),
                variant=clean,
            )
    except ValueError:
        raise _invalid() from None
    raise _invalid()


def _entry(selection: _Selection, row: SQLRow) -> CatalogEntry:
    _, repository_type, repository_id, raw = row
    (
        enabled,
        archived,
        origin,
        tag_at,
        tags,
        formats,
        count,
        sha,
        publication,
        generation,
        variant,
    ) = json.loads(raw)
    try:
        return CatalogEntry(
            repository_type=repository_type,
            repository_id=repository_id,
            tags=tags,
            tag_origin=origin,
            tag_observed_at=(
                tag_at
                if origin == "last_observed"
                and tag_at is not None
                and selection.scope.visibility.visible(tag_at)
                and selection.scope.visibility.visible(parse_timestamp(tag_at))
                else None
            ),
            curation_fingerprint=None,
            configured=enabled is not None,
            enabled=None if enabled is None else bool(enabled),
            archived=bool(archived),
            matching_variant_count=count,
            representative_variant=_qualified(variant, sha, publication, generation, supported=True)
            if variant is not None
            else None,
            dataset_formats=formats if repository_type == "dataset" else (),
        )
    except ValueError:
        raise _invalid() from None


def _search(selection: _Selection, window: PageWindow) -> tuple[CatalogSearchPayload, int | None]:
    rows = selection.select(
        _COVERAGE
        + selection.matches()
        + _SEARCH_CTES
        + _COVERAGE_ROW.format(coverage=_COVERAGE_VALUES, total=",(SELECT count(*) FROM matched)")
        + " UNION ALL "
        + _SEARCH_ROWS
        + _RESULT_ORDER,
        window,
    )
    values = json.loads(rows[0][3])
    coverage, total = selection.coverage(values[:-1]), values[-1]
    return _search_payload(selection, window, coverage, total, rows[1:])


def _search_payload(
    selection: _Selection,
    window: PageWindow,
    coverage: CatalogCoverage,
    total: int,
    rows: tuple[SQLRow, ...],
) -> tuple[CatalogSearchPayload, int | None]:
    if window.offset > total:
        raise _stale()
    return (
        CatalogSearchPayload(
            catalog_identity=selection.scope.catalog_identity,
            coverage=coverage,
            total_matches=total,
            entries=tuple(_entry(selection, row) for row in rows[: window.limit]),
        ),
        window.following(len(rows)),
    )


def _result(
    scope: IndexedScope,
    route: str,
    data: dict[str, Any],
    coverage: CatalogCoverage,
    following: int | None = None,
) -> IndexedSlice:
    if len(json.dumps(data, separators=(",", ":"), ensure_ascii=True)) > min(
        scope.config.max_result_bytes, MAXIMUM_PROJECTION_BYTES
    ):
        raise _limit()
    warnings = (
        (Problem("HFWRN011", "Catalog coverage is incomplete"),) if coverage.incomplete else ()
    )
    return IndexedSlice(ServiceResult(route, data, warnings), following)


def search(scope: IndexedScope, query: CatalogQuery, window: PageWindow) -> IndexedSlice:
    payload, following = _search(_Selection(scope, query), window)
    return _result(
        scope, "catalog.search", payload.model_dump(mode="json"), payload.coverage, following
    )


def _facet_union(facets: tuple[Facet, ...], selection: _Selection) -> str:
    # Tags and dataset formats already belong to scoped subjects. Intersect them
    # with matched repositories only when a text or technical predicate is active.
    filtered = selection.text_filtered or selection.query.technical_required
    join = "JOIN matched m USING(repository_key)" if filtered else ""
    queries = []
    for facet in facets:
        if facet == "tag":
            queries.append(
                "SELECT 'tag' AS facet,t.repository_key,t.tag AS value "
                f"FROM effective_tags t {join}"
            )
        else:
            queries.append(
                # Each matching model variant already passed every text and technical predicate.
                f"SELECT '{facet}' AS facet,v.repository_key,v.{facet} AS value "
                f"FROM matching_variants v WHERE v.{facet} IS NOT NULL"
            )
    if "format" in facets:
        queries.append(
            "SELECT 'format' AS facet,f.repository_key,f.format AS value "
            f"FROM visible_formats f {join} JOIN intent i "
            "WHERE i.format IS NULL OR f.format=i.format"
        )
    return " UNION ALL ".join(queries)


_FACET_CTES = """
, facet_members AS ({members}), facet_counts AS (
    SELECT facet,value,count(DISTINCT repository_key) AS repository_count
    FROM facet_members GROUP BY facet,value
), facet_order AS (
    SELECT facet,value,repository_count,
           row_number() OVER(PARTITION BY facet ORDER BY value) AS rank,
           count(*) OVER(PARTITION BY facet) AS total
    FROM facet_counts
)
"""

_FACET_ROWS = """
SELECT 2,f.facet,f.value,json_array(f.repository_count,f.total)
FROM facet_order f JOIN intent i WHERE {predicate}
"""
_FACET_OFFSET = "(f.rank>i.page_offset AND f.rank-i.page_offset<=i.page_limit) OR f.rank=1"


def _check_facets(requested: tuple[Facet, ...]) -> None:
    if not requested or len(requested) != len(set(requested)) or not set(requested) <= _FACETS:
        raise RequestError


def _facets(
    selection: _Selection, window: PageWindow, requested: tuple[Facet, ...]
) -> tuple[dict[Facet, CatalogFacetPayload], int | None]:
    _check_facets(requested)
    rows = selection.select(
        _COVERAGE
        + selection.matches(requested)
        + _FACET_CTES.format(members=_facet_union(requested, selection))
        + _COVERAGE_ROW.format(coverage=_COVERAGE_VALUES, total="")
        + " UNION ALL "
        + _FACET_ROWS.format(predicate=_FACET_OFFSET)
        + _RESULT_ORDER,
        window,
    )
    coverage = selection.coverage(json.loads(rows[0][3]))
    return _facet_payloads(selection, window, requested, coverage, rows[1:])


def _facet_payloads(
    selection: _Selection,
    window: PageWindow,
    requested: tuple[Facet, ...],
    coverage: CatalogCoverage,
    rows: tuple[SQLRow, ...],
) -> tuple[dict[Facet, CatalogFacetPayload], int | None]:
    values: dict[Facet, list[CatalogFacetValue]] = {facet: [] for facet in requested}
    totals = dict.fromkeys(requested, 0)
    for _, facet, value, raw in rows:
        count, total = json.loads(raw)
        totals[facet] = total
        values[facet].append(CatalogFacetValue(value=value, repository_count=count))
    payloads = {}
    following = None
    for facet in requested:
        if window.offset > totals[facet]:
            raise _stale()
        page = values[facet][int(window.offset != 0) :]
        end = window.offset + window.limit
        following = end if end < totals[facet] else None
        payloads[facet] = CatalogFacetPayload(
            catalog_identity=selection.scope.catalog_identity,
            coverage=coverage,
            facet=facet,
            total_matches=totals[facet],
            entries=tuple(page[: window.limit]),
        )
    return payloads, following


def facets(
    scope: IndexedScope, query: CatalogQuery, window: PageWindow, facet: Facet
) -> IndexedSlice:
    payloads, following = _facets(_Selection(scope, query), window, (facet,))
    payload = payloads[facet]
    return _result(
        scope, "catalog.facets", payload.model_dump(mode="json"), payload.coverage, following
    )


def _library_revision(
    scope: IndexedScope, identity: dict[str, Any], values: list[Any] | None
) -> RevisionPayload | None:
    if values is None or not all(scope.visibility.visible(value) for value in values):
        return None
    sha, count, generation, publication, published, size, verified = values
    published_at = parse_timestamp(published).isoformat().replace("+00:00", "Z")
    if not scope.visibility.visible(published_at):
        return None
    return RevisionPayload(
        **identity,
        commit_sha=sha,
        file_count=count,
        publication_generation=int(generation),
        publication_id=publication,
        published_at=published_at,
        total_bytes=int(size),
        verification_state=verified,
    )


def _library_row(scope: IndexedScope, row: SQLRow) -> IndexedLibraryRow:
    _, kind, repository, raw = row
    enabled, sha, publication, retained, last_run, verified, current, representative, visible = (
        json.loads(raw)
    )
    identity = {"repository_type": kind, "repository_id": repository}
    inventory = None
    status = None
    if visible and all(
        scope.visibility.visible(value)
        for value in (sha, publication, retained)
        if value is not None
    ):
        inventory = RepositoryPayload(
            **identity,
            enabled=None if enabled is None else bool(enabled),
            managed=enabled is not None,
            current_commit_sha=sha,
            current_publication_id=publication,
            retained_revisions=retained,
        )
        if scope.visibility.visible(verified):
            status = IndexedLibraryStatus(
                last_run_status=last_run
                if last_run is None or scope.visibility.visible(last_run)
                else None,
                verification_state=verified,
            )
    return IndexedLibraryRow(
        **identity,
        inventory=inventory,
        status=status,
        current_revision=_library_revision(scope, identity, current)
        if inventory is not None
        else None,
        representative_revision=_library_revision(scope, identity, representative),
    )


def library(
    scope: IndexedScope, query: CatalogQuery, window: PageWindow, facets: tuple[Facet, ...]
) -> IndexedSlice:
    selection = _Selection(scope, query)
    if facets:
        _check_facets(facets)
    statement = _COVERAGE + selection.matches(facets) + _SEARCH_CTES
    if facets:
        statement += _FACET_CTES.format(members=_facet_union(facets, selection))
    statement += (
        _COVERAGE_ROW.format(coverage=_COVERAGE_VALUES, total=",(SELECT count(*) FROM matched)")
        + " UNION ALL "
        + _SEARCH_ROWS
        + " UNION ALL "
        + _LIBRARY_ROWS
    )
    if facets:
        statement += " UNION ALL " + _FACET_ROWS.format(predicate="f.rank<=i.page_limit")
    rows = selection.select(statement + _RESULT_ORDER, window)
    values = json.loads(rows[0][3])
    coverage, total = selection.coverage(values[:-1]), values[-1]
    main, following = _search_payload(
        selection,
        window,
        coverage,
        total,
        tuple(row for row in rows[1:] if row[0] == _SEARCH_SECTION),
    )
    panels, _ = (
        _facet_payloads(
            selection,
            PageWindow(window.limit),
            facets,
            coverage,
            tuple(row for row in rows[1:] if row[0] == _FACET_SECTION),
        )
        if facets
        else ({}, {})
    )
    payload = IndexedLibraryPayload(
        search=main,
        facets=panels,
        rows=tuple(
            _library_row(scope, row)
            for row in tuple(row for row in rows if row[0] == _LIBRARY_SECTION)[: window.limit]
        ),
    )
    return _result(
        scope, "catalog.library", payload.model_dump(mode="json"), main.coverage, following
    )


def _exact(
    scope: IndexedScope,
    identity: RepositoryIdentity,
    revision_scope: Literal["current", "retained"],
    commit_sha: str | None,
    publication_id: str | None,
) -> _Selection:
    if not scope.visibility.visible(identity.id):
        raise _absent(scope)
    if (commit_sha is None) != (publication_id is None):
        raise RequestError
    exact = None
    if commit_sha is not None and publication_id is not None:
        if not all(scope.visibility.visible(value) for value in (commit_sha, publication_id)):
            raise RequestError
        try:
            exact = (parse_commit_sha(commit_sha), parse_publication_id(publication_id))
        except ValueError:
            raise RequestError from None
    return _Selection(
        scope, CatalogQuery(scope="all", revision_scope=revision_scope), identity, exact
    )


_OBSERVATIONS = """
SELECT p.commit_sha,p.publication_id,p.publication_generation,p.header_json,s.state
FROM publications p JOIN publication_states s USING(publication_key)
WHERE p.visible AND p.header_json IS NOT NULL
ORDER BY length(p.publication_generation),p.publication_generation,p.commit_sha,p.publication_id
LIMIT (SELECT page_limit FROM intent)
"""


def _summary(scope: IndexedScope, row: SQLRow) -> ObservationSummary:
    sha, publication, generation, raw, state = row
    header = json.loads(raw)
    visible = scope.visibility.visible
    try:
        sources = tuple(
            SourceObservation.model_validate(
                value
                | {
                    "values": [item for item in value["values"] if visible(item)],
                }
            )
            for value in header["sources"]
            if all(visible(value[field]) for field in ("path", "sha256", "field", "evidence"))
        )
        return ObservationSummary(
            commit_sha=sha,
            publication_id=publication,
            publication_generation=int(generation),
            extractor_version=header["extractor_version"]
            if visible(header["extractor_version"])
            else "unknown",
            observed_at=header["observed_at"],
            status="complete" if state == "usable" else state,
            sources=sources,
            dataset_formats=tuple(
                value
                for value in header["dataset_formats"]
                if visible(value) and value == value.lower()
            )
            if state in {"usable", "partial"}
            else (),
            diagnostics=tuple(value for value in header["diagnostics"] if visible(value)),
        )
    except KeyError, ValueError, TypeError:
        raise _invalid() from None


def detail(
    scope: IndexedScope,
    identity: RepositoryIdentity,
    *,
    revision_scope: Literal["current", "retained"] = "current",
    commit_sha: str | None = None,
    publication_id: str | None = None,
) -> IndexedSlice:
    selection = _exact(scope, identity, revision_scope, commit_sha, publication_id)
    main, _ = _search(selection, PageWindow(1))
    if not main.entries or (selection.exact is not None and not main.coverage.publications):
        raise _absent(scope)
    rows = selection.select(_COVERAGE + _OBSERVATIONS, PageWindow(MAXIMUM_SUMMARIES))
    if len(rows) > MAXIMUM_SUMMARIES:
        raise _limit()
    payload = CatalogDetailPayload(
        catalog_identity=scope.catalog_identity,
        coverage=main.coverage,
        entry=main.entries[0],
        observations=tuple(_summary(scope, row) for row in rows),
    )
    return _result(scope, "catalog.detail", payload.model_dump(mode="json"), main.coverage)


_VARIANT_PAGE = """
, visible_variants AS MATERIALIZED (
    SELECT p.catalog_generation,p.publication_key,p.commit_sha,p.publication_id,
           p.publication_generation,
           p.raw_coverage,v.variant_id
    FROM publications p JOIN intent i
    JOIN variants v ON v.catalog_generation=p.catalog_generation
       AND v.publication_key=p.publication_key
    WHERE p.visible AND index_variant_visible(v.variant_json)
), page AS (
    SELECT * FROM visible_variants ORDER BY
        length(publication_generation),publication_generation,commit_sha,publication_id,variant_id
    LIMIT (SELECT page_limit FROM intent) OFFSET (SELECT page_offset FROM intent)
)
SELECT 0 AS section,0 AS ordinal,
       json_array({coverage},(SELECT count(*) FROM visible_variants)) AS data FROM coverage
UNION ALL
SELECT 1,row_number() OVER(ORDER BY length(p.publication_generation),p.publication_generation,
                                  p.commit_sha,p.publication_id,p.variant_id),
       json_array(p.commit_sha,p.publication_id,p.publication_generation,p.raw_coverage,v.variant_json)
FROM page p JOIN intent i JOIN variants v ON v.catalog_generation=p.catalog_generation
    AND v.publication_key=p.publication_key AND v.variant_id=p.variant_id
ORDER BY section,ordinal
"""


def variants(  # noqa: PLR0913 - exact publication selectors and paging are independent
    scope: IndexedScope,
    identity: RepositoryIdentity,
    window: PageWindow,
    *,
    revision_scope: Literal["current", "retained"] = "current",
    commit_sha: str | None = None,
    publication_id: str | None = None,
) -> IndexedSlice:
    if identity.type != "model":
        raise RequestError
    selection = _exact(scope, identity, revision_scope, commit_sha, publication_id)
    return variant_page(selection, window)


def variant_page(selection: _Selection, window: PageWindow) -> IndexedSlice:
    scope = selection.scope
    rows = selection.select(_COVERAGE + _VARIANT_PAGE.format(coverage=_COVERAGE_VALUES), window)
    values = json.loads(rows[0][2])
    coverage, total = selection.coverage(values[:-1]), values[-1]
    if not coverage.repositories or (selection.exact is not None and not coverage.publications):
        raise _absent(scope)
    if window.offset > total:
        raise _stale()
    entries = []
    for _, _, value in rows[1 : window.limit + 1]:
        sha, publication, generation, status, raw = json.loads(value)
        entries.append(
            _qualified(raw, sha, publication, generation, supported=status in {"usable", "partial"})
        )
    payload = CatalogVariantsPayload(
        catalog_identity=scope.catalog_identity,
        coverage=coverage,
        total_matches=total,
        entries=tuple(entries),
    )
    return _result(
        scope,
        "catalog.variants",
        payload.model_dump(mode="json"),
        coverage,
        window.following(len(rows) - 1),
    )
