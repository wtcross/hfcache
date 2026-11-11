"""Coherent indexed services under denied archive and Hub access (INV-024)."""

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from hfcache.catalog_query_models import CatalogQuery
from hfcache.errors import RequestError
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity
from hfcache.metadata import MetadataReader
from hfcache.read_database import ReadIndexError
from hfcache.read_health import (
    CollectorProgress,
    record_collector_progress,
    record_storage_observation,
)
from hfcache.read_health_source import collect_storage_health, collect_verification_estimate
from hfcache.read_ingest import import_catalog, record_health
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import register_secret
from hfcache.services.catalog_queries import CatalogQueries
from hfcache.services.context import ServiceResult
from hfcache.services.indexed_queries import IndexedQueries, _ReadIntent
from hfcache.services.indexed_support import IndexedSlice
from hfcache.services.queries import LocalQueries, PublicationQuery, RepositoryQuery
from tests.unit import test_read_ingest as ingest

policy = ingest.policy


@pytest.fixture
def indexed(tmp_path, policy):
    manifest, _, _ = ingest._seed_adjuncts(policy)
    catalog = ingest._collect(policy)
    request = PublicationQuery(
        ingest.MODEL, CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    )
    with ingest._index(tmp_path / "index", policy) as index:
        generation = import_catalog(index, catalog)
        record_health(index, "available", observed_at=catalog.observed_at)
        record_collector_progress(
            index, CollectorProgress("idle", last_complete_scan=catalog.observed_at)
        )
        for kind, observe in (
            ("health", collect_storage_health),
            ("estimate", collect_verification_estimate),
        ):
            observation = observe(
                policy, catalog, ingest.BOUNDS, deadline=time.monotonic() + 10, require_nfs=False
            )
            record_storage_observation(index, kind, generation, observation=observation)
        yield IndexedQueries(index, policy.root, 100, 8 * 1024 * 1024), request, catalog


def _comparable(data):
    if isinstance(data, list):
        return [_comparable(item) for item in data]
    if not isinstance(data, dict):
        return data
    ignored = {"catalog_identity", "curation_fingerprint"}
    if data.get("tag_origin") == "configured":
        ignored.add("tag_observed_at")
    return {key: _comparable(value) for key, value in data.items() if key not in ignored}


def _deny_source(monkeypatch, archive):
    root = os.fspath(archive)

    def denied(*_args, **_kwargs):
        pytest.fail("indexed request attempted archive or Hub access")

    def guard(function):
        def checked(path, *args, **kwargs):
            if isinstance(path, (str, Path)):
                name = os.fspath(path)
                if name == root or name.startswith(root + os.sep):
                    denied()
            return function(path, *args, **kwargs)

        return checked

    monkeypatch.setattr(MetadataReader, "open", denied)
    monkeypatch.setattr("hfcache.hub.HubClient.of", denied)
    monkeypatch.setattr("huggingface_hub.HfApi.__init__", denied)
    for name in ("open", "stat", "lstat", "scandir", "listdir"):
        monkeypatch.setattr(os, name, guard(getattr(os, name)))


def test_complete_matrix_uses_only_sql_under_source_denial(indexed, policy, monkeypatch):
    service, request, catalog = indexed
    legacy = LocalQueries(catalog.policy.config)
    discovery = CatalogQueries(catalog.policy.config)
    query = CatalogQuery(scope="all")
    expected_search = _comparable(discovery.search(query).result.data)
    expected_facets = {
        facet: _comparable(discovery.facets(facet, query).result.data)
        for facet in ("tag", "format")
    }
    expected_repositories = legacy.list_repositories(RepositoryQuery(revisions=True)).data
    expected_status = legacy.archive_status().data["repositories"]
    expected_estimate = legacy.estimate_verification().data
    expected_reference = legacy.read_reference(request.identity).model_dump(mode="json")
    expected_manifest = legacy.read_manifest(request).model_dump(
        mode="json", exclude={"files", "dependencies"}
    )
    run_id = next(part.report.run_id for part in catalog.reports if part.kind == "run")
    verification_id = next(
        part.report.run_id for part in catalog.reports if part.kind == "verification"
    )

    policy.root.rename(policy.root.with_name("source-withheld"))
    _deny_source(monkeypatch, policy.root)
    library = service.library(query, ("tag", "format"))
    assert _comparable(library.result.data["search"]) == expected_search
    assert _comparable(library.result.data["facets"]) == expected_facets
    assert _comparable(service.search(query).result.data) == expected_search
    assert _comparable(service.facets(query, "tag").result.data) == expected_facets["tag"]
    assert library.sql_statements <= 12
    assert (
        service.library(CatalogQuery(scope="all", limit=1), ("tag", "format")).sql_statements <= 12
    )
    assert (
        service.detail(request.identity).result.data["entry"]["repository_id"]
        == request.identity.id
    )
    assert service.variants(request.identity).result.data["total_matches"] >= 1
    assert (
        service.inventory(RepositoryQuery(revisions=True), mode="repositories").result.data
        == expected_repositories
    )
    assert (
        service.inventory(RepositoryQuery(), mode="status").result.data["repositories"]
        == expected_status
    )
    assert service.inventory(RepositoryQuery(), mode="revisions").result.data["revisions"]
    assert service.reference(request.identity).result.data["reference"] == expected_reference
    assert service.manifest(request).result.data["manifest"] == expected_manifest
    assert service.manifest_collection(request, "files", limit=1).next_cursor
    assert (
        service.manifest_collection(request, "dependencies").result.data["collection"]
        == "dependencies"
    )
    assert "present" in json.dumps(service.card(request).result.data)
    assert service.list_reports(limit=1).next_cursor
    assert service.read_report(run_id).result.run_id == run_id
    assert (
        service.read_report(verification_id, verification_only=True).result.run_id
        == verification_id
    )
    assert service.health().observation.catalog_generation == library.observation.catalog_generation
    assert expected_estimate.items() <= service.estimate().result.data.items()
    assert service.version().result.data


def test_cursor_obsoletes_after_atomic_promotion_and_keeps_health_independent(indexed, policy):
    service, _, catalog = indexed
    query = CatalogQuery(scope="all", limit=1)
    initial = service.search(query)
    assert initial.next_cursor is not None
    page = replace(query, cursor=initial.next_cursor)
    record_health(
        service.index, "unavailable", reason="collection_timeout", observed_at=catalog.observed_at
    )
    assert (
        service.search(page).observation.catalog_generation
        == initial.observation.catalog_generation
    )
    assert service.search(page).observation.state == "stale"
    with pytest.raises(RequestError) as cross_scope:
        service.for_authority("different-reader").search(page)
    assert cross_scope.value.status_code == 409
    with pytest.raises(RequestError) as cross_route:
        service.facets(page, "tag")
    assert cross_route.value.status_code == 409

    with policy.path.open("a", encoding="utf-8") as stream:
        stream.write('\n[[repositories]]\ntype="model"\nid="fixture/fresh"\n')
    candidate = ingest._collect(policy)
    staged, release = threading.Event(), threading.Event()

    def checkpoint(name, _ordinal):
        if name == "before_promote":
            staged.set()
            assert release.wait(5)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(import_catalog, service.index, candidate, checkpoint=checkpoint)
        try:
            assert staged.wait(5)
            assert (
                service.search(page).observation.catalog_generation
                == initial.observation.catalog_generation
            )
        finally:
            release.set()
        generation = pending.result(timeout=5)
    with pytest.raises(RequestError) as expired:
        service.search(page)
    assert expired.value.status_code == 409
    restarted = service.search(CatalogQuery(scope="all"))
    assert restarted.observation.catalog_generation == generation
    assert "fixture/fresh" in {entry["repository_id"] for entry in restarted.result.data["entries"]}


def test_cached_catalog_still_reads_current_health_and_fences_scope_and_budgets(indexed):
    service, _, catalog = indexed
    query = CatalogQuery(scope="all")
    first = service.library(query, ("tag", "format"))
    assert not first.cache_hit
    assert first.payload_ascii_bytes is None
    assert first.observation.state == "current_as_observed"
    cached = service.library(query, ("tag", "format"))
    assert cached.cache_hit
    assert cached.sql_statements == 1
    assert cached.result.data == first.result.data
    assert cached.payload_ascii_bytes == len(
        json.dumps(
            cached.result.data, ensure_ascii=True, allow_nan=False, separators=(",", ":")
        ).encode("ascii")
    )
    changed = cached.result.data
    changed["search"]["entries"].clear()
    assert service.library(query, ("tag", "format")).result.data == first.result.data

    record_health(
        service.index, "unavailable", reason="collection_timeout", observed_at=catalog.observed_at
    )
    stale = service.library(query, ("tag", "format"))
    assert stale.cache_hit
    assert stale.observation.state == "stale"
    assert stale.result.data == first.result.data
    assert not service.for_authority("another-reader").library(query, ("tag", "format")).cache_hit
    with pytest.raises(ReadIndexError) as bounded:
        replace(service, max_response_bytes=1024).library(query, ("tag", "format"))
    assert bounded.value.problems[0].code == "HFAPI005"
    register_secret(ingest.MODEL.id.upper())
    hidden = service.library(query, ("tag", "format"))
    assert not hidden.cache_hit
    assert ingest.MODEL.id not in json.dumps(hidden.result.data)


def test_cursor_and_query_visibility_follow_current_registration(indexed):
    service, _, _ = indexed
    query = CatalogQuery(scope="all", limit=1)
    first = service.search(query)
    assert first.next_cursor
    hidden = "fixture/unmanaged"
    register_secret(hidden.upper())
    with pytest.raises(RequestError) as expired:
        service.search(replace(query, cursor=first.next_cursor))
    assert expired.value.status_code == 409
    updated = service.library(CatalogQuery(scope="all"), ("tag", "format"))
    assert updated.result.data["search"]["total_matches"] == first.result.data["total_matches"] - 1
    assert hidden not in json.dumps(updated.result.data)
    assert "owned-prior-curation" not in json.dumps(updated.result.data)

    def change_registry(_scope, _window):
        register_secret("just-registered-sensitive-value")
        return IndexedSlice(ServiceResult("version", {"value": "just-registered-sensitive-value"}))

    with pytest.raises(ReadIndexError) as held:
        service._read(_ReadIntent("test"), change_registry)
    assert held.value.problems[0].code == "HFAPI009"


def test_cursor_normalizes_intent_and_rejects_tampering_and_restart(indexed):
    service, _, _ = indexed
    first = service.search(CatalogQuery(scope="all", q="FIXTURE", limit=1))
    token = first.next_cursor
    assert token is not None
    assert 1 <= len(token) <= 256
    following = CatalogQuery(scope="all", q="fixture", limit=1, cursor=token)
    assert service.search(following).result.data["entries"]
    modified = token[:-8] + ("A" if token[-8] != "A" else "B") + token[-7:]
    with pytest.raises(RequestError) as tampered:
        service.search(replace(following, cursor=modified))
    assert tampered.value.status_code == 409
    reopened = IndexedQueries(service.index, service.archive_root, 100, 8 * 1024 * 1024)
    with pytest.raises(RequestError) as restarted:
        reopened.search(following)
    assert restarted.value.status_code == 409


def test_json_visibility_checks_escaped_literals_and_sensitive_fields():
    register_secret("FIXTURE/STRASSE")
    visibility = ReadVisibility.capture()
    assert not visibility.json_visible(json.dumps({"path": "fixture/Straße"}))
    assert not visibility.json_visible('{"diagnostic_token":"known-shaped"}')
    assert visibility.json_visible('{"path":"fixture/ordinary","size":123}')


def test_withheld_labels_cannot_alias_cursor_scopes_or_leak_observation_identity(indexed, policy):
    service, _, _ = indexed
    register_secret("scope")
    page = service.search(CatalogQuery(scope="all", limit=1))
    assert page.next_cursor is not None
    with pytest.raises(RequestError) as aliased:
        service.search(CatalogQuery(scope="configured", limit=1, cursor=page.next_cursor))
    assert aliased.value.status_code == 409
    register_secret(policy.archive_id)
    with pytest.raises(ReadIndexError) as withheld:
        service.list_reports()
    assert withheld.value.problems[0].code == "HFAPI009"


def test_stale_catalog_refuses_unproved_absence(indexed):
    service, _, catalog = indexed
    unknown = RepositoryIdentity.of("model", "fixture/never-observed")
    record_health(
        service.index, "unavailable", reason="collection_timeout", observed_at=catalog.observed_at
    )
    for lookup in (service.detail, service.variants):
        with pytest.raises(RequestError) as missing:
            lookup(unknown)
        assert missing.value.status_code == 503
        assert missing.value.problems[0].code == "HFAPI009"


def test_hidden_publication_is_excluded_from_visible_counts_and_pages(indexed):
    service, request, _ = indexed
    query = CatalogQuery(scope="all")
    before = service.search(query).result.data["coverage"]["publications"]
    register_secret(request.publication_id)
    visible = service.search(query).result.data["coverage"]
    assert visible["publications"] == before - 1
    assert visible["incomplete"] is True
    revisions = service.inventory(RepositoryQuery(), mode="revisions").result.data["revisions"]
    assert request.publication_id not in {row["publication_id"] for row in revisions}
    with pytest.raises(ReadIndexError) as withheld:
        service.inventory(RepositoryQuery(), mode="repositories")
    assert withheld.value.problems[0].code == "HFAPI009"


def test_initializing_and_budget_refusal_have_no_legacy_fallback(
    indexed, tmp_path, policy, monkeypatch
):
    service, _, _ = indexed
    _deny_source(monkeypatch, policy.root)
    with pytest.raises(ReadIndexError) as bounded:
        replace(service, max_response_bytes=1024).library(CatalogQuery(scope="all"), ("tag",))
    assert bounded.value.problems[0].code == "HFAPI005"
    with ingest._index(tmp_path / "empty-index", policy) as empty:
        with pytest.raises(ReadIndexError) as initializing:
            replace(service, index=empty).search(CatalogQuery(scope="all"))
        assert initializing.value.problems[0].code == "HFAPI024"
