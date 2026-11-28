"""INV-026 qualified reads keep observation, Library intent and immutable copies distinct."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from hfcache import read_database
from hfcache.catalog_query_models import CatalogQuery
from hfcache.client import ApiClient
from hfcache.client_config import ClientConfig
from hfcache.client_errors import ClientProtocolError
from hfcache.client_indexed import merge_read
from hfcache.client_qualified_models import ClientQualifiedRead
from hfcache.errors import RequestError
from hfcache.identity import CommitSha, PublicationId
from hfcache.indexed_wire_models import IndexedManifestFilesPayload, IndexedRunReportPayload
from hfcache.library_state import LibraryState
from hfcache.qualified_read_models import (
    QualifiedCatalogDetailPayload,
    QualifiedCatalogSearchPayload,
    QualifiedLibraryPayload,
    QualifiedRead,
    QualifiedRepositoriesPayload,
    QualifiedRevisionsPayload,
    QualifiedRunsPayload,
    QualifiedStatusPayload,
    validate_qualified_binding,
)
from hfcache.read_database import ReadIndexError, ReadSnapshot, Statement
from hfcache.read_health import CollectorProgress, record_collector_progress
from hfcache.read_ingest import import_catalog, record_health
from hfcache.read_target import capture_managed
from hfcache.read_visibility import ReadVisibility
from hfcache.services.context import ExecutionContext
from hfcache.services.indexed_queries import IndexedQueries
from hfcache.services.qualified_queries import QualifiedQueries
from hfcache.services.queries import LocalQueries, PublicationQuery, RepositoryQuery
from hfcache.storage_models import SavePlacementLibraryEntry
from hfcache.storage_state import TargetState
from hfcache.wire_models import ReferencePayload
from tests.fixtures import storage_examples
from tests.unit.test_indexed_catalog import _capture
from tests.unit.test_indexed_queries import indexed as indexed  # noqa: PLC0414
from tests.unit.test_library_state import ADMIN
from tests.unit.test_managed_read_ingest import _collect
from tests.unit.test_managed_read_ingest import two_sources as two_sources  # noqa: PLC0414
from tests.unit.test_read_ingest import MODEL
from tests.unit.test_read_ingest import policy as policy  # noqa: PLC0414
from tests.unit.test_storage_state import choose, create
from tests.web_functional_fixture import seed_publication


@pytest.fixture
def qualified(indexed, policy):
    service, request, catalog = indexed
    config = policy.snapshot().config
    LibraryState(service.index, config).initialize(ADMIN)
    storage = TargetState(service.index, config, storage_examples.policy())
    new = create(storage)
    choose(storage, new)
    return QualifiedQueries(service), request, catalog, new


def test_library_page_seeks_retained_members_by_generation_and_repository(qualified, monkeypatch):
    service, _, _, _ = qualified
    queries = {}
    original = ReadSnapshot.query

    def record(snapshot, sql, parameters=()):
        rows = original(snapshot, sql, parameters)
        for alias, column in (
            ("cp", "cp.publication_key,cp.repository_key"),
            ("m", "p.status_json"),
        ):
            if column not in sql or "INDEXED BY retained_sha" not in sql:
                continue
            plan = original(snapshot, "EXPLAIN QUERY PLAN " + sql, parameters)
            assert any(
                line.startswith(f"SEARCH {alias} USING INDEX retained_sha ")
                and "catalog_generation=? AND repository_key=?" in line
                for _, _, _, line in plan
            )
            assert rows == original(
                snapshot, sql.replace(" INDEXED BY retained_sha", ""), parameters
            )
            queries[alias] = len(rows)
        return rows

    monkeypatch.setattr(ReadSnapshot, "query", record)
    page = service.library(CatalogQuery(scope="all", limit=25), ("tag", "format"))
    assert page.result.data["rows"]
    assert queries.keys() == {"cp", "m"}
    assert all(queries.values())


@pytest.mark.parametrize(
    ("revision_scope", "index"), [("current", "current_publication"), ("retained", "retained_sha")]
)
def test_catalog_coverage_reads_only_scoped_publications_and_formats(
    qualified, monkeypatch, revision_scope, index
):
    service, _, _, _ = qualified
    original = ReadSnapshot.query
    plans = []

    def record(snapshot, sql, parameters=()):
        if "MATERIALIZE" in sql and "dataset_formats d" in sql:
            plans.append(original(snapshot, "EXPLAIN QUERY PLAN " + sql, parameters))
        return original(snapshot, sql, parameters)

    monkeypatch.setattr(ReadSnapshot, "query", record)
    result = service.library(
        CatalogQuery(scope="all", revision_scope=revision_scope), ("tag", "format")
    )
    assert result.result.data["search"]["coverage"]["publications"]
    assert len(plans) == 1
    details = [detail for _, _, _, detail in plans[0]]
    assert any(
        f"COVERING INDEX {index} (catalog_generation=? AND repository_key=?)" in d for d in details
    )
    assert any(
        "COVERING INDEX placement_scope (catalog_generation=? AND archive_state=?)" in d
        for d in details
    )
    assert any(
        "SEARCH d USING PRIMARY KEY (catalog_generation=? AND publication_key=?)" in d
        for d in details
    )
    assert any("SEARCH t USING PRIMARY KEY (repository_key=? AND version=?)" in d for d in details)
    assert any(
        "SEARCH t USING PRIMARY KEY (catalog_generation=? AND repository_key=?)" in d
        for d in details
    )


def test_catalog_detail_seeks_one_repository_in_both_membership_sources(qualified, monkeypatch):
    service, request, _, _ = qualified
    query = ReadSnapshot.query
    plans = []

    def record(snapshot, sql, parameters=()):
        if "MATERIALIZED" in sql and "dataset_formats d" in sql:
            plans.append(query(snapshot, "EXPLAIN QUERY PLAN " + sql, parameters))
        return query(snapshot, sql, parameters)

    monkeypatch.setattr(ReadSnapshot, "query", record)
    result = service.detail(
        MODEL,
        target_id="default",
        commit_sha=request.commit_sha,
        publication_id=request.publication_id,
    )
    assert result.publication is not None
    assert len(plans) == 2  # Search/coverage and observation summaries use the same selection.
    for plan in plans:
        steps = [description for _, _, _, description in plan]
        assert any(
            "placement_scope (catalog_generation=? AND archive_state=? AND repository_key=?)"
            in step
            for step in steps
        )
        assert any("SEARCH h USING INTEGER PRIMARY KEY (rowid=?)" in step for step in steps)


def test_missing_target_keeps_healthy_library_and_pins_original(qualified):
    service, request, _, new = qualified
    assert service.profile().original_target_id == "default"
    query = CatalogQuery(scope="all")
    page = service.library(query, ("tag", "format"))
    data = QualifiedLibraryPayload.model_validate(page.result.data)
    by_identity = {row.repository_id: row for row in data.rows}
    assert by_identity["fixture/unpublished"].desired_target_id == "default"
    assert not by_identity["fixture/unpublished"].placements
    assert all(row.locator.target_id == "default" for row in by_identity[MODEL.id].placements)
    assert {target.target_id for target in page.observation.targets} == {"default", new.target_id}
    assert (
        next(t for t in page.observation.targets if t.target_id == new.target_id).catalog_generation
        is None
    )
    assert service.search(query, desired_target_id=new.target_id).result.data["entries"] == []
    assert QualifiedCatalogSearchPayload.model_validate(service.search(query).result.data).entries
    assert (
        QualifiedCatalogDetailPayload.model_validate(
            service.detail(MODEL).result.data
        ).entry.repository_id
        == MODEL.id
    )
    assert QualifiedRunsPayload.model_validate(service.list_reports().result.data).runs
    assert service.variants(MODEL, target_id="default").result.command == "catalog.variants"
    for method in (service.manifest, service.card):
        frame = method(request, target_id="default")
        assert frame.publication.publication_id == request.publication_id
        assert frame.publication.target_id == "default"
    for collection in ("files", "dependencies"):
        data = service.manifest_collection(request, collection, target_id="default")
        assert data.result.data["source_digest"] == data.publication.manifest_digest
    assert (
        service.reference(MODEL, target_id="default").publication.commit_sha == request.commit_sha
    )
    assert service.health(target_id="default").result.data["archive"]["root"] is None
    assert service.estimate(target_id="default").result.data["storage_observation"]
    for mode, model in (
        ("repositories", QualifiedRepositoriesPayload),
        ("status", QualifiedStatusPayload),
        ("revisions", QualifiedRevisionsPayload),
    ):
        assert model.model_validate(service.inventory(RepositoryQuery(), mode=mode).result.data)
    with pytest.raises(ReadIndexError) as error:
        service.manifest(request, target_id=new.target_id)
    assert error.value.problems[0].code == "HFAPI024"
    first = service.search(CatalogQuery(scope="all", limit=1))
    with pytest.raises(RequestError) as error:
        service.search(
            CatalogQuery(scope="all", limit=1, cursor=first.next_cursor), target_id="default"
        )
    assert error.value.status_code == 409


def _frame(page):
    context = ExecutionContext.new_request()
    assert context.request_id is not None
    return QualifiedRead(
        schema_version=3,
        request_id=context.request_id,
        publication=page.publication,
        observation=page.observation,
        next_cursor=page.next_cursor,
        envelope=page.result.envelope(context),
    )


def test_client_refuses_to_merge_placements_from_different_reconciliation_times(qualified):
    reader, _, catalog, _ = qualified
    query = CatalogQuery(scope="all", limit=1)
    first = reader.search(query, target_id="default")
    assert first.next_cursor is not None
    later_catalog = replace(catalog, observed_at=catalog.observed_at + timedelta(seconds=1))
    import_catalog(reader.indexed.index, later_catalog)
    second = reader.search(replace(query, cursor=first.next_cursor), target_id="default")
    before, after = (
        ClientQualifiedRead.model_validate(_frame(page).model_dump(mode="json"))
        for page in (first, second)
    )
    old, new = before.observation.targets[0], after.observation.targets[0]
    assert old.catalog_generation == new.catalog_generation
    assert old.last_complete_reconciliation != new.last_complete_reconciliation
    with pytest.raises(ClientProtocolError):
        merge_read(before, after)


def test_qualified_library_cache_rechecks_placement_health_and_reconciliation(qualified):
    service, _, catalog, _ = qualified
    index = service.indexed.index
    cache = service.indexed._catalog_cache
    query = CatalogQuery(scope="archived")

    def read(reader=service):
        return reader.library(query, ("format",), target_id="default")

    first = read()
    again = read()
    assert again.result.data == first.result.data
    assert 0 < again.sql_statements < first.sql_statements
    assert cache.stats()["hits"] == 1
    other = read(service.for_authority("another-reader"))
    assert other.observation.catalog_identity != first.observation.catalog_identity
    assert other.sql_statements == first.sql_statements

    refreshed_at = catalog.observed_at + timedelta(seconds=1)
    import_catalog(index, replace(catalog, observed_at=refreshed_at))
    newer = read()
    assert newer.sql_statements == first.sql_statements
    assert newer.observation.catalog_identity == first.observation.catalog_identity
    old, new = (p.result.data["rows"][0]["placements"][0] for p in (first, newer))
    assert new["locator"] == old["locator"]
    assert new["observed_at"] != old["observed_at"]

    record_health(index, "unavailable", observed_at=refreshed_at, reason="source_unavailable")
    outage = read()
    assert outage.sql_statements == first.sql_statements
    last_known = outage.result.data["rows"][0]["placements"][0]
    assert last_known["locator"] == new["locator"]
    assert last_known["availability"] == "unavailable"
    assert new["availability"] == "last_observed"


def test_joined_exact_lookup_preserves_both_projections_and_their_budgets(qualified):
    service, request, _, _ = qualified
    index = service.indexed.index
    kwargs = {
        "target_id": "default",
        "repository_type": request.identity.type,
        "repository_id": request.identity.id,
        "commit_sha": request.commit_sha,
        "publication_id": request.publication_id,
    }
    with index.snapshot(visibility=ReadVisibility.capture()) as view:
        health = view._qualified_health_query(
            target_id="default", desired_target_id=None, library_intent=False
        )
        locator = view._exact_locator_query(
            generation=health[0][4], reference_membership=None, **kwargs
        )
        assert locator
        charge = view.bytes
        assert view.rows == 2
        assert view._qualified_exact_query(
            desired_target_id=None, library_intent=False, **kwargs
        ) == (health, locator)
        assert (view.statements, view.rows, view.bytes) == (3, 4, charge * 2)
        kwargs["publication_id"] = "f" * 32
        assert view._qualified_exact_query(
            desired_target_id=None, library_intent=False, **kwargs
        ) == (health, ())
        kwargs["target_id"] = "unknown"
        assert view._qualified_exact_query(
            desired_target_id=None, library_intent=False, **kwargs
        ) == ((), ())
        assert view.rows == 5
        plan = view.query(
            "EXPLAIN QUERY PLAN " + read_database._QUALIFIED_EXACT_SQL,
            (
                "default",
                False,
                None,
                request.identity.type,
                request.identity.id,
                request.commit_sha,
                request.publication_id,
                False,
            ),
        )
        steps = [step for _, _, _, step in plan]
        for point in (
            "SEARCH t USING PRIMARY KEY (target_id=?)",
            "SEARCH cp USING PRIMARY KEY (catalog_generation=? AND publication_key=?)",
            "(repository_type=? AND repository_id=?)",
            "(target_id=? AND repository_key=? AND commit_sha=? AND publication_id=?)",
        ):
            assert any(point in step for step in steps)
    kwargs.update(target_id="default", publication_id=request.publication_id)
    for field, limit, cost in (
        ("rows", index.config.max_result_rows, 2),
        ("bytes", index.config.max_result_bytes, charge),
    ):
        with index.snapshot(visibility=ReadVisibility.capture()) as view:
            # Leave one row or byte less than the two separately charged projections.
            setattr(view, field, limit - cost + 1)
            with pytest.raises(ReadIndexError) as refused:
                view._qualified_exact_query(desired_target_id=None, library_intent=False, **kwargs)
            assert refused.value.problems[0].code == "HFAPI005"


@pytest.mark.parametrize("outage", [False, True])
def test_warm_files_requires_current_membership_even_with_immutable_evidence(qualified, outage):
    service, request, catalog, _ = qualified
    index = service.indexed.index
    if outage:
        record_health(
            index, "unavailable", observed_at=catalog.observed_at, reason="source_unavailable"
        )

    def files():
        return service.manifest_collection(request, "files", target_id="default")

    cold = files()
    assert files().payload_ascii_bytes is not None
    assert cold.publication.publication_id == request.publication_id
    generation = cold.observation.targets[0].catalog_generation
    index.submit(
        (Statement("DELETE FROM catalog_publications WHERE catalog_generation=?", (generation,)),)
    ).result(5)
    with index.snapshot() as view:
        assert view.query(
            "SELECT 1 FROM publication_evidence WHERE target_id=? AND publication_id=?",
            ("default", request.publication_id),
        ) == ((1,),)
    if outage:
        with pytest.raises(ReadIndexError) as stale:
            files()
        assert stale.value.problems[0].code == "HFAPI009"
    else:
        with pytest.raises(RequestError) as missing:
            files()
        assert missing.value.problems[0].code == "HFAPI007"
        assert missing.value.status_code == 404


@pytest.mark.parametrize("outage", [False, True])
def test_pinned_detail_requires_retention_while_files_still_serves_repair_grace(qualified, outage):
    service, request, catalog, _ = qualified
    index = service.indexed.index
    if outage:
        record_health(
            index, "unavailable", observed_at=catalog.observed_at, reason="source_unavailable"
        )

    def detail(revision_scope):
        return service.detail(
            MODEL,
            revision_scope=revision_scope,
            target_id="default",
            commit_sha=request.commit_sha,
            publication_id=request.publication_id,
        )

    def files():
        return service.manifest_collection(request, "files", target_id="default")

    # Both explicit revision scopes accept the pinned retained publication even
    # after it ceases to be current. Capture their separate admitted cache keys.
    first = files()
    generation = first.observation.targets[0].catalog_generation
    index.submit(
        (
            Statement(
                "UPDATE catalog_publications SET is_current=0,current_reference_json=NULL "
                "WHERE catalog_generation=?",
                (generation,),
            ),
        )
    ).result(5)
    for revision_scope in ("current", "retained"):
        cold = detail(revision_scope)
        assert cold.publication == first.publication
        warm = detail(revision_scope)
        assert warm.payload_json is not None
        assert (warm.sql_statements, warm.sql_rows) == (1, 2)
    index.submit(
        (
            Statement(
                "UPDATE catalog_publications SET retained=0,reference_json=NULL "
                "WHERE catalog_generation=?",
                (generation,),
            ),
        )
    ).result(5)
    assert files().publication == first.publication
    for revision_scope in ("current", "retained"):
        if outage:
            with pytest.raises(ReadIndexError) as stale:
                detail(revision_scope)
            assert stale.value.problems[0].code == "HFAPI009"
        else:
            with pytest.raises(RequestError) as missing:
                detail(revision_scope)
            assert missing.value.status_code == 404
            assert missing.value.problems[0].code == "HFAPI007"


@pytest.mark.parametrize("route", ["files", "detail"])
def test_pinned_page_hit_checks_fresh_locator_health_and_response_budget(qualified, route):
    service, request, catalog, _ = qualified

    def read(reader):
        if route == "files":
            return reader.manifest_collection(request, "files", target_id="default")
        return reader.detail(
            MODEL,
            target_id="default",
            commit_sha=request.commit_sha,
            publication_id=request.publication_id,
        )

    cold = read(service)
    warm = read(service)
    assert cold.payload_ascii_bytes is None
    assert warm.payload_ascii_bytes is not None
    assert warm.result.data == cold.result.data
    assert cold.payload_json is None
    assert warm.payload_json == json.dumps(cold.result.data, separators=(",", ":")).encode("ascii")
    assert warm.sql_statements == 1
    assert warm.sql_rows == 2  # Health and the independently selected locator are both charged.
    assert warm.publication == cold.publication
    assert warm.publication is not None
    assert warm.publication.target_id == "default"
    assert read(service.for_authority("another-reader")).payload_ascii_bytes is None
    with pytest.raises(ReadIndexError) as bounded:
        read(QualifiedQueries(replace(service.indexed, max_response_bytes=1024)))
    assert bounded.value.problems[0].code == "HFAPI005"

    record_health(
        service.indexed.index,
        "unavailable",
        observed_at=catalog.observed_at,
        reason="source_unavailable",
    )
    stale = read(service)
    assert stale.observation.targets[0].state == "stale"
    assert stale.publication == cold.publication
    assert stale.payload_ascii_bytes is None
    if route == "detail":
        assert cold.result.data["entry"]["placements"][0]["availability"] == "last_observed"
        assert stale.result.data["entry"]["placements"][0]["availability"] == "unavailable"
    else:
        assert stale.result.data == cold.result.data
    assert read(service).payload_ascii_bytes is not None


def _paged_run_ids(service, tmp_path):
    token = tmp_path / "reader-token"
    token.write_text("fixture-reader-" + "R" * 40)
    token.chmod(0o600)

    def respond(request):
        if request.url.path == "/api/v3/reads/profile":
            return httpx.Response(200, json=service.profile().model_dump(mode="json"))
        assert request.url.path == "/api/v3/reads/runs"
        page = service.list_reports(limit=1, cursor=request.url.params.get("cursor"))
        frame = _frame(page)
        return httpx.Response(
            200, json=frame.model_dump(mode="json"), headers={"X-Request-ID": frame.request_id}
        )

    config = ClientConfig(schema_version=1, read_profile="target-qualified", api_token_file=token)
    with ApiClient(config, transport=httpx.MockTransport(respond)) as client:
        return [
            (row["target_id"], row["run_id"])
            for page in client.iter_pages("/api/v1/runs", "runs", {"limit": 1})
            for row in page.envelope.data["runs"]
        ]


def test_colliding_publications_and_runs_survive_one_source_outage(two_sources, tmp_path):
    index, database, targets, other, _ = two_sources
    instant = datetime.now(UTC)
    for target, source in (
        ("default", database.capture()),
        (other, capture_managed(database, other, targets.policy)),
    ):
        import_catalog(index, _collect(source))
        record_health(index, "available", observed_at=instant, target_id=target)
        record_collector_progress(index, CollectorProgress("idle"), target_id=target)
    service = QualifiedQueries(IndexedQueries(index, database.root, 100, 8 * 1024 * 1024))
    request = PublicationQuery(MODEL, CommitSha(f"{11:040x}"), PublicationId(f"{11:032x}"))
    catalog = service.library(
        CatalogQuery(repository_type="model", scope="archived"), ("tag", "format")
    )
    result = QualifiedLibraryPayload.model_validate(catalog.result.data)
    validate_qualified_binding(_frame(catalog), result)
    assert len(result.rows) == 1
    placements = {p.locator.target_id: p for p in result.search.entries[0].placements}
    assert placements["default"].verification_state == "verified"
    assert placements[other].verification_state == "failed"
    assert len({p.locator.manifest_digest for p in placements.values()}) == 2
    _assert_exact_collisions(service, request, placements, other)
    ids = _paged_run_ids(service, tmp_path)
    assert [target for target, run in ids if run == "1" * 32] == sorted(["default", other])
    first = service.list_reports(limit=1)
    choose(targets, targets.get(other))
    assert (
        service.reference(MODEL, target_id="default").publication == placements["default"].locator
    )
    record_health(
        index, "unavailable", observed_at=instant, reason="source_unavailable", target_id=other
    )
    after = service.library(CatalogQuery(repository_type="model", scope="archived"))
    assert [t.state for t in after.observation.targets if t.target_id == other] == ["stale"]
    assert [t.state for t in after.observation.targets if t.target_id == "default"] == [
        "current_as_observed"
    ]
    assert {
        p["locator"]["target_id"]: p["availability"]
        for p in after.result.data["search"]["entries"][0]["placements"]
    } == {"default": "last_observed", other: "unavailable"}
    assert service.manifest(request, target_id=other).publication == placements[other].locator
    assert service.list_reports(limit=1, cursor=first.next_cursor).result.data["runs"]
    missing = PublicationQuery(MODEL, CommitSha("f" * 40), PublicationId("f" * 32))
    with pytest.raises(ReadIndexError) as held:
        service.manifest(missing, target_id=other)
    assert held.value.problems[0].code == "HFAPI009"


def _assert_exact_collisions(service, request, placements, other):
    exact = {}
    reports = {}
    for target in ("default", other):
        reference = service.reference(MODEL, target_id=target)
        validate_qualified_binding(
            _frame(reference), ReferencePayload.model_validate(reference.result.data)
        )
        files = service.manifest_collection(request, "files", target_id=target)
        warm = service.manifest_collection(request, "files", target_id=target)
        assert (warm.sql_statements, warm.sql_rows) == (1, 2)
        assert warm.publication == files.publication
        assert warm.result.data == files.result.data
        exact[target] = IndexedManifestFilesPayload.model_validate(files.result.data)
        validate_qualified_binding(_frame(files), exact[target])
        assert files.publication == placements[target].locator
        assert [
            item.locator.target_id
            for item in QualifiedCatalogDetailPayload.model_validate(
                service.detail(MODEL, target_id=target).result.data
            ).entry.placements
        ] == [target]
        run = service.read_report("1" * 32, target_id=target)
        reports[target] = IndexedRunReportPayload.model_validate(run.result.data)
        validate_qualified_binding(_frame(run), reports[target])
    assert exact["default"].entries != exact[other].entries
    assert reports["default"].source_digest != reports[other].source_digest
    with pytest.raises(ValueError, match="Qualified read identity"):
        validate_qualified_binding(
            _frame(service.manifest_collection(request, "files", target_id=other)), exact["default"]
        )
    with pytest.raises(ValueError, match="Qualified read identity"):
        validate_qualified_binding(
            _frame(service.read_report("1" * 32, target_id=other)), reports["default"]
        )


def test_facets_count_one_repository_and_filters_bind_one_variant(two_sources):
    index, database, targets, managed, _ = two_sources
    for target, source in (
        ("default", database.capture()),
        (managed, capture_managed(database, managed, targets.policy)),
    ):
        queries = LocalQueries(source.policy.config)
        new = seed_publication(
            queries,
            "model",
            MODEL.id,
            13,
            generation=2,
            readme=True,
            technical_variants=target == managed,
        )
        _capture(source, queries, new)
        import_catalog(index, _collect(source))
    service = QualifiedQueries(IndexedQueries(index, database.root, 100, 8 * 1024 * 1024))
    facets = service.facets(CatalogQuery(repository_type="model"), "format").result.data["entries"]
    assert {"value": "gguf", "repository_count": 1} in facets
    query = CatalogQuery(format="safetensors", quantization_method="gptq")
    result = service.search(query).result.data
    assert result["total_matches"] == 1
    assert result["entries"][0]["representative_locator"]["target_id"] == managed
    assert service.search(query, target_id="default").result.data["total_matches"] == 0
    assert (
        service.search(CatalogQuery(format="gguf", quantization_method="gptq")).result.data[
            "total_matches"
        ]
        == 0
    )
    detail = service.detail(MODEL).result.data
    assert {item["locator"]["target_id"] for item in detail["observations"]} == {managed, "default"}
    subset = service.detail(
        MODEL, commit_sha=new.commit_sha, publication_id=new.publication_id, target_id=managed
    )
    assert subset.publication is not None
    assert {item["locator"]["manifest_digest"] for item in subset.result.data["observations"]} == {
        subset.publication.manifest_digest
    }
    page = service.library(query, ("format",))
    assert page.sql_statements <= 5
    assert len(page.result.data["rows"][0]["members"]) == 2


def test_live_placement_edits_invalidate_cursors_and_leave_observed_copies(qualified, policy):
    reader, _, _, other = qualified
    library = LibraryState(reader.indexed.index, policy.snapshot().config)
    first = reader.search(CatalogQuery(scope="all", limit=1))
    old = library.get_placement(MODEL.type, MODEL.id)
    library.save_placement(
        SavePlacementLibraryEntry(
            expected_version=old.version,
            repository=old.repository,
            desired_target_id=other.target_id,
            expected_target_version=other.version,
        ),
        ADMIN,
    )
    result = reader.search(CatalogQuery(scope="all"), desired_target_id=other.target_id)
    assert [
        (entry["repository_id"], entry["desired_target_id"])
        for entry in result.result.data["entries"]
    ] == [(MODEL.id, other.target_id)]
    assert {
        item["locator"]["target_id"] for item in result.result.data["entries"][0]["placements"]
    } == {"default"}
    with pytest.raises(RequestError) as stale:
        reader.search(CatalogQuery(scope="all", limit=1, cursor=first.next_cursor))
    assert stale.value.status_code == 409
