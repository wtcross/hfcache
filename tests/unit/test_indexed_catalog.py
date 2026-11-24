"""Real SQLite catalog parity and pre-predicate redaction (INV-018/024)."""

from contextlib import contextmanager

import pytest

from hfcache import redaction
from hfcache.catalog_capture import extract_publication
from hfcache.catalog_extractors import SourceAccess
from hfcache.catalog_models import PublicationObservation
from hfcache.catalog_query_models import CatalogQuery
from hfcache.errors import RequestError
from hfcache.hub import HubClient
from hfcache.identity import CommitSha, PublicationId
from hfcache.metadata import MetadataReader, QueryLimitError
from hfcache.read_health import read_health_snapshot
from hfcache.read_ingest import import_catalog
from hfcache.read_visibility import ReadVisibility
from hfcache.services import indexed_catalog
from hfcache.services.catalog_queries import CatalogQueries
from hfcache.services.indexed_support import IndexedScope, PageWindow
from hfcache.services.queries import LocalQueries
from tests.unit import test_read_ingest as ingest
from tests.web_functional_fixture import seed_publication, write_model

policy = ingest.policy


def _capture(policy, queries, manifest):
    repository = queries.layout.repository(manifest.identity)
    sha, publication = CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    path = repository.manifest(sha, publication)
    result = extract_publication(SourceAccess(queries.layout, manifest))
    record = PublicationObservation(
        archive_id=policy.archive_id,
        repository_type=manifest.repository_type,
        repository_id=manifest.repository_id,
        commit_sha=sha,
        publication_id=publication,
        publication_generation=manifest.publication_generation,
        manifest_path=str(queries.layout.archive_relative(path)),
        manifest_digest=ingest._digest(path),
        observed_at=ingest.FIXTURE_TIME,
        status=result.status,
        sources=result.sources,
        variants=result.variants,
        dataset_formats=result.dataset_formats,
        diagnostics=result.diagnostics,
    )
    write_model(repository.observation(sha, publication), record)
    return record


@pytest.fixture
def populated(tmp_path, policy):
    older, _, _ = ingest._seed_adjuncts(policy)
    queries = LocalQueries(policy.snapshot().config)
    current = seed_publication(
        queries,
        ingest.MODEL.type,
        ingest.MODEL.id,
        13,
        generation=3,
        readme=True,
        technical_variants=True,
    )
    dataset = seed_publication(
        queries, ingest.UNMANAGED.type, ingest.UNMANAGED.id, 32, generation=2
    )
    record = _capture(policy, queries, current)
    _capture(policy, queries, dataset)
    with ingest._index(tmp_path / "index", policy) as index:
        generation = import_catalog(index, ingest._collect(policy))
        yield index, generation, CatalogQueries(policy.snapshot().config), older, record


@contextmanager
def _scope(populated):
    index, generation, legacy, _, _ = populated
    visible = ReadVisibility.capture()
    with index.snapshot(visibility=visible) as snapshot:
        yield IndexedScope(
            snapshot,
            read_health_snapshot(snapshot, index.config),
            index.config,
            generation,
            str(legacy.config.storage.archive_root),
            "a" * 64,
            visible,
        )


def _semantic(data):
    return {key: value for key, value in data.items() if key != "catalog_identity"}


@pytest.mark.parametrize(
    "query",
    [
        CatalogQuery(scope="all"),
        CatalogQuery(scope="configured", revision_scope="retained"),
        CatalogQuery(scope="all", q="ﬁXTURE/"),
        CatalogQuery(scope="all", q="%"),
        CatalogQuery(scope="all", tags_all=("owned-prior-curation",)),
        CatalogQuery(scope="all", tags_any=("functional", "owned-prior-curation")),
        CatalogQuery(scope="all", q="owned-prior-curation", tag_source="current_only"),
        CatalogQuery(scope="all", format="gguf", quantization_method="ggml"),
        CatalogQuery(scope="all", format="safetensors", quantization_method="awq", bits=8),
        CatalogQuery(scope="all", format="json"),
    ],
)
def test_search_predicates_and_entire_scope_coverage_match_legacy(populated, query):
    with _scope(populated) as scope:
        page = indexed_catalog.search(scope, query, PageWindow(100))
    legacy = populated[2].search(query)
    assert _semantic(page.result.data) == _semantic(legacy.result.data)


def test_technical_predicates_cannot_be_satisfied_by_different_variants(populated):
    with _scope(populated) as scope:
        for query, expected in (
            (CatalogQuery(scope="all", format="gguf"), 1),
            (CatalogQuery(scope="all", bits=8), 1),
            (CatalogQuery(scope="all", format="gguf", bits=8), 0),
        ):
            page = indexed_catalog.search(scope, query, PageWindow(10))
            assert page.result.data["total_matches"] == expected


def test_positive_variant_eligibility_already_enforces_required_visibility(populated):
    with _scope(populated) as scope:
        variants = scope.snapshot.query("SELECT variant_json,eligible FROM variants")
    for literals in ((), ("gguf",), ("safetensors",), ("4",), ("fixture",)):
        visibility = ReadVisibility(literals)
        for raw, eligible in variants:
            accepted = visibility.variant_eligible(raw, eligible)
            assert (visibility.variant_visible(raw) and accepted) == accepted


def test_direct_facet_continuation_uses_exact_distinct_value_total(populated):
    query = CatalogQuery(scope="all")
    expected = populated[2].facets("tag", query).result.data
    assert expected["total_matches"] > 2
    with _scope(populated) as scope:
        for offset, value in enumerate(expected["entries"]):
            page = indexed_catalog.facets(scope, query, PageWindow(1, offset), "tag")
            assert page.result.data["total_matches"] == expected["total_matches"]
            assert page.result.data["entries"] == [value]
            assert page.next_position == (
                offset + 1 if offset + 1 < expected["total_matches"] else None
            )


def test_library_shares_one_match_plan_and_facets_count_distinct_repositories(
    populated, monkeypatch
):
    query = CatalogQuery(scope="all", revision_scope="retained", limit=2)
    requested = ("tag", "format", "quantization", "quantization_method")
    with _scope(populated) as scope:
        statements = []
        original = scope.snapshot.query

        def record(sql, parameters=()):
            statements.append((sql, parameters))
            return original(sql, parameters)

        monkeypatch.setattr(scope.snapshot, "query", record)
        library = indexed_catalog.library(scope, query, PageWindow(2), requested)
        assert len(statements) == 1
        sql, parameters = statements[0]
        plan = original("EXPLAIN QUERY PLAN " + sql, parameters)
        # With no text or technical filters the scoped relation is the match set.
        assert sum(detail == "MATERIALIZE scoped" for _, _, _, detail in plan) == 1
        assert not any(
            detail in {"MATERIALIZE matched", "MATERIALIZE text_matches"}
            for _, _, _, detail in plan
        )
        assert any(detail == "MATERIALIZE publication_states" for _, _, _, detail in plan)
        assert sum(detail == "MATERIALIZE visible_formats" for _, _, _, detail in plan) == 1
        variants_plan = next(
            node for node, _, _, detail in plan if detail == "MATERIALIZE matching_variants"
        )
        variant_joins = [detail for _, parent, _, detail in plan if parent == variants_plan]
        # The variant lookup follows its repository/publication. A generation-wide
        # variant scan before a type-only repository join becomes quadratic.
        assert any(
            "SEARCH v USING PRIMARY KEY (catalog_generation=? AND publication_key=?)" in detail
            for detail in variant_joins
        )
        assert not any(detail == "SCAN v" for detail in variant_joins)
        assert any("SEARCH cp USING" in detail for _, _, _, detail in plan)
        assert any("SEARCH v USING" in detail for _, _, _, detail in plan)
        assert library.next_position == 2
        continuation = indexed_catalog.library(scope, query, PageWindow(2, 2), requested)
        assert continuation.next_position is None
        assert continuation.result.data["facets"] == library.result.data["facets"]
    legacy = populated[2]
    assert _semantic(library.result.data["search"]) == _semantic(legacy.search(query).result.data)
    for facet in requested:
        panel = library.result.data["facets"][facet]
        assert _semantic(panel) == _semantic(legacy.facets(facet, query).result.data)
        assert all(row["repository_count"] == 1 for row in panel["entries"])


def test_exact_detail_and_variant_pages_survive_loss_of_archive_and_hub(populated, monkeypatch):
    index, _, legacy, older, _ = populated
    expected_detail = legacy.detail(
        ingest.MODEL,
        commit_sha=older.commit_sha,
        publication_id=older.publication_id,
    ).result.data
    expected_variants = legacy.variants(ingest.MODEL, revision_scope="retained").result.data

    def deny(*_args, **_kwargs):
        pytest.fail("indexed catalog accessed the archive or Hub")

    monkeypatch.setattr(MetadataReader, "open", deny)
    monkeypatch.setattr(MetadataReader, "entries", deny)
    monkeypatch.setattr(HubClient, "of", deny)
    with _scope(populated) as scope:
        exact = indexed_catalog.detail(
            scope,
            ingest.MODEL,
            commit_sha=older.commit_sha,
            publication_id=older.publication_id,
        )
        assert _semantic(exact.result.data) == _semantic(expected_detail)
        entries = []
        position = 0
        while position is not None:
            page = indexed_catalog.variants(
                scope,
                ingest.MODEL,
                PageWindow(1, position),
                revision_scope="retained",
            )
            entries.extend(page.result.data["entries"])
            assert page.result.data["total_matches"] == expected_variants["total_matches"]
            position = page.next_position
        assert entries == expected_variants["entries"]
        with pytest.raises(RequestError) as caught:
            indexed_catalog.variants(scope, ingest.MODEL, PageWindow(1, len(entries) + 1))
        assert caught.value.status_code == 409
    assert index.runtime["schema_version"] >= 4


def test_newly_registered_secret_cannot_affect_search_facets_or_exact_lookup(populated):
    _, _, legacy, _, record = populated
    assert record.variants
    sensitive_member = record.variants[0].members[0].path
    with redaction._registry_lock:
        prior = tuple(redaction._registered)
    try:
        redaction.register_secret("owned-prior-curation")
        redaction.register_secret(sensitive_member)
        with _scope(populated) as scope:
            query = CatalogQuery(scope="all", q="owned-prior-curation")
            page = indexed_catalog.search(scope, query, PageWindow(10))
            assert page.result.data["total_matches"] == 0
            query = CatalogQuery(scope="all")
            panel = indexed_catalog.facets(scope, query, PageWindow(10), "format")
            assert _semantic(panel.result.data) == _semantic(
                legacy.facets("format", query).result.data
            )
            assert panel.result.data["coverage"]["partial"] > 0
        redaction.register_secret(record.publication_id)
        with _scope(populated) as scope:
            before = scope.snapshot.statements
            with pytest.raises(RequestError):
                indexed_catalog.detail(
                    scope,
                    ingest.MODEL,
                    commit_sha=record.commit_sha,
                    publication_id=record.publication_id,
                )
            assert scope.snapshot.statements == before
    finally:
        redaction.clear_registered_secrets()
        for secret in prior:
            redaction.register_secret(secret)


def test_library_response_budget_refuses_without_truncating(populated):
    from dataclasses import replace  # noqa: PLC0415 - a deliberately reduced fixture limit

    with _scope(populated) as scope:
        tiny = replace(scope, config=scope.config.model_copy(update={"max_result_bytes": 1024}))
        with pytest.raises(QueryLimitError) as caught:
            indexed_catalog.library(tiny, CatalogQuery(scope="all"), PageWindow(10), ("tag",))
        assert caught.value.problems[0].code == "HFAPI005"


def test_composed_library_enrichment_is_one_bounded_exact_page_statement(populated, monkeypatch):
    monkeypatch.setattr(MetadataReader, "open", lambda *_a, **_k: pytest.fail("archive read"))
    monkeypatch.setattr(HubClient, "__init__", lambda *_a, **_k: pytest.fail("Hub read"))
    with _scope(populated) as scope:
        before = scope.snapshot.statements
        page = indexed_catalog.library(
            scope,
            CatalogQuery(scope="all", revision_scope="retained", format="gguf"),
            PageWindow(1),
            ("tag", "format"),
        )
        assert scope.snapshot.statements - before == 1
        payload = page.result.data
        assert len(payload["rows"]) == len(payload["search"]["entries"]) == 1
        row, entry = payload["rows"][0], payload["search"]["entries"][0]
        assert (row["repository_type"], row["repository_id"]) == (
            entry["repository_type"],
            entry["repository_id"],
        )
        assert row["inventory"]["retained_revisions"] == 3
        assert (
            row["current_revision"]["publication_id"] == row["inventory"]["current_publication_id"]
        )
        representative = entry["representative_variant"]
        assert representative["publication_id"] != row["current_revision"]["publication_id"]
        assert row["representative_revision"]["publication_id"] == representative["publication_id"]
        assert (
            row["representative_revision"]["publication_generation"]
            == representative["publication_generation"]
        )
        assert set(row["status"]) == {"last_run_status", "verification_state"}
        assert "retained_generations" not in row["status"]
        assert "revisions" not in row["inventory"]


def test_composed_library_configured_only_fact_is_zero_retained_not_missing(populated):
    with _scope(populated) as scope:
        payload = indexed_catalog.library(
            scope, CatalogQuery(scope="configured"), PageWindow(100), ()
        ).result.data
    for row, entry in zip(payload["rows"], payload["search"]["entries"], strict=True):
        assert row["inventory"]["managed"] is entry["configured"]
        if not entry["archived"]:
            assert row["inventory"]["retained_revisions"] == 0
            assert row["current_revision"] is None
            assert row["representative_revision"] is None
