"""Within-query format reuse preserves visibility and bounded SQL work (INV-024)."""

from contextlib import contextmanager

import pytest

from hfcache.catalog_query_models import CatalogQuery
from hfcache.read_health import read_health_snapshot
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import register_secret
from hfcache.services import indexed_catalog
from hfcache.services.indexed_support import IndexedScope, PageWindow
from tests.indexed_benchmark_fixture import CorpusSpec, create_fixture


@pytest.fixture(scope="module")
def format_corpus(tmp_path_factory):
    return create_fixture(tmp_path_factory.mktemp("format-plan") / "corpus", CorpusSpec(128, 2))


@contextmanager
def _scope(fixture):
    with fixture.open() as index:
        visibility = ReadVisibility.capture()
        with index.snapshot(visibility=visibility) as snapshot:
            generation = snapshot.require_generation()
            yield IndexedScope(
                snapshot,
                read_health_snapshot(snapshot, index.config),
                index.config,
                generation,
                str(fixture.archive_root),
                "a" * 64,
                visibility,
            )


@pytest.mark.parametrize("page_size", [1, 16, 64])
@pytest.mark.parametrize("revision_scope", ["current", "retained"])
def test_format_visibility_work_is_bounded_by_generation_formats(
    format_corpus, monkeypatch, page_size, revision_scope
):
    """A larger page must not repeat a generation-wide format scan per row."""
    with _scope(format_corpus) as scope:
        actual_formats = scope.snapshot.query(
            "SELECT count(*) FROM dataset_formats WHERE catalog_generation=?",
            (scope.generation,),
        )[0][0]
        assert actual_formats > 1
        connection = scope.snapshot._connection
        assert connection is not None
        calls = []

        def count_format(value):
            calls.append(None)
            return scope.visibility.visible(value)

        connection.create_function("count_format_visible", 1, count_format, deterministic=True)
        original = scope.snapshot.query
        statements = []

        def record(sql, parameters=()):
            sql = sql.replace("index_visible(d.format)", "count_format_visible(d.format)")
            statements.append((sql, parameters))
            return original(sql, parameters)

        monkeypatch.setattr(scope.snapshot, "query", record)
        result = indexed_catalog.library(
            scope,
            CatalogQuery(scope="all", revision_scope=revision_scope),
            PageWindow(page_size),
            ("tag", "format", "quantization", "quantization_method"),
        )
        assert result.result.data["facets"]["format"]["entries"]
        assert len(statements) == 1
        assert 0 < len(calls) <= actual_formats
        sql, parameters = statements[0]
        plan = original("EXPLAIN QUERY PLAN " + sql, parameters)
        assert sum(detail == "MATERIALIZE visible_formats" for _, _, _, detail in plan) == 1
        assert any(
            "SEARCH f USING AUTOMATIC" in detail and "repository_key=?" in detail
            for _, _, _, detail in plan
        )


@pytest.mark.parametrize(
    "query",
    [
        CatalogQuery(scope="all"),
        CatalogQuery(scope="all", revision_scope="retained"),
        CatalogQuery(scope="all", repository_type="dataset", format="parquet"),
        CatalogQuery(scope="configured", repository_type="model"),
        CatalogQuery(scope="all", q="ﬁXTURE-"),
        CatalogQuery(scope="all", q="absent-query"),
        CatalogQuery(scope="all", repository_type="model", format="parquet"),
    ],
)
@pytest.mark.parametrize("facets", [(), ("format",), ("tag", "format", "quantization_method")])
def test_materialized_format_results_and_cursors_match_prior_sql(
    format_corpus, monkeypatch, query, facets
):
    original_base = indexed_catalog._BASE
    prior_base = original_base.replace(
        "), visible_formats AS MATERIALIZED (", "), visible_formats AS NOT MATERIALIZED ("
    )
    with _scope(format_corpus) as scope:
        current = indexed_catalog.library(scope, query, PageWindow(3), facets)
    with monkeypatch.context() as prior:
        prior.setattr(indexed_catalog, "_BASE", prior_base)
        with _scope(format_corpus) as scope:
            previous = indexed_catalog.library(scope, query, PageWindow(3), facets)
    assert current.result == previous.result
    assert current.next_position == previous.next_position
    if current.next_position is not None:
        with _scope(format_corpus) as scope:
            following = indexed_catalog.library(
                scope, query, PageWindow(3, current.next_position), facets
            )
        assert following.result.data["facets"] == current.result.data["facets"]
        assert (
            following.result.data["search"]["coverage"] == current.result.data["search"]["coverage"]
        )
    if query.q == "absent-query":
        assert current.result.data["search"]["total_matches"] == 0
        assert current.result.data["search"]["coverage"]["repositories"] == 128


@pytest.mark.parametrize("literal", ["parquet", "PARQUET", "quet", "gptq", "ﬁXTURE"])
def test_materialized_formats_keep_registered_literal_privacy(format_corpus, monkeypatch, literal):
    register_secret(literal)
    query = CatalogQuery(scope="all", revision_scope="retained")
    original_base = indexed_catalog._BASE
    with _scope(format_corpus) as scope:
        current = indexed_catalog.library(scope, query, PageWindow(64), ("format", "tag"))
    with monkeypatch.context() as prior:
        prior.setattr(
            indexed_catalog,
            "_BASE",
            original_base.replace(
                "), visible_formats AS MATERIALIZED (",
                "), visible_formats AS NOT MATERIALIZED (",
            ),
        )
        with _scope(format_corpus) as scope:
            previous = indexed_catalog.library(scope, query, PageWindow(64), ("format", "tag"))
    assert current.result == previous.result
    if literal.casefold() in {"parquet", "quet"}:
        assert all(
            value["value"] != "parquet"
            for value in current.result.data["facets"]["format"]["entries"]
        )
