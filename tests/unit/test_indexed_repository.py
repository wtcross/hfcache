"""INV-024: indexed exact repository evidence over a real, owned SQLite index."""

from contextlib import contextmanager

import pytest
from huggingface_hub import HfApi

from hfcache.errors import ConfigurationError, RequestError
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity
from hfcache.metadata import MetadataReader
from hfcache.paths import ArchiveLayout
from hfcache.read_database import ReadIndexError
from hfcache.read_health import CollectorProgress, read_health_snapshot, record_collector_progress
from hfcache.read_ingest import import_catalog, record_health
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import register_secret
from hfcache.services.indexed_repository import (
    InventoryMode,
    card,
    inventory,
    manifest,
    manifest_collection,
    reference,
)
from hfcache.services.indexed_support import IndexedScope, PageWindow
from hfcache.services.queries import LocalQueries, PublicationQuery, RepositoryQuery
from tests.fixtures import examples
from tests.unit import test_read_ingest as ingest
from tests.web_functional_fixture import write_model

policy = ingest.policy
MODEL = ingest.MODEL


def _adopt(index, policy):
    catalog = ingest._collect(policy)
    generation = import_catalog(index, catalog)
    complete = (
        catalog.metadata_complete and catalog.reports_complete and catalog.verification_complete
    )
    record_health(
        index,
        "available" if complete else "incomplete",
        observed_at=catalog.observed_at,
        reason=None if complete else "source_incomplete",
    )
    record_collector_progress(index, CollectorProgress("idle"))
    return generation


@contextmanager
def _scope(index, policy):
    visibility = ReadVisibility.capture()
    with index.snapshot(visibility=visibility) as sql:
        health = read_health_snapshot(sql, index.config)
        yield IndexedScope(
            sql,
            health,
            index.config,
            sql.require_generation(),
            str(policy.root),
            "1" * 64,
            visibility,
        )


def _publication(evidence):
    return PublicationQuery(
        evidence.identity, CommitSha(evidence.commit_sha), PublicationId(evidence.publication_id)
    )


def _deny_source(*_args, **_kwargs):
    pytest.fail("indexed query attempted an archive or Hub operation")


def test_indexed_inventory_matches_legacy_with_archive_and_hub_denied(
    tmp_path, policy, monkeypatch
):
    ingest._seed_adjuncts(policy)
    legacy = LocalQueries(policy.snapshot().config)
    legacy_list = legacy.list_repositories(RepositoryQuery(revisions=True)).data["repositories"]
    expected = {
        "repositories": [
            {key: value for key, value in row.items() if key != "revisions"} for row in legacy_list
        ],
        "status": legacy.archive_status().data["repositories"],
        "revisions": [
            {
                "repository_type": row["repository_type"],
                "repository_id": row["repository_id"],
                **revision,
            }
            for row in legacy_list
            for revision in row["revisions"]
        ],
    }
    with ingest._index(tmp_path / "index", policy) as index:
        _adopt(index, policy)
        policy.root.rename(policy.root.with_name("archive-denied"))
        monkeypatch.setattr(MetadataReader, "open", _deny_source)
        monkeypatch.setattr(HfApi, "__init__", _deny_source)
        with _scope(index, policy) as scope:
            modes: tuple[InventoryMode, ...] = ("repositories", "status", "revisions")
            for mode in modes:
                values = expected[mode]
                field = "revisions" if mode == "revisions" else "repositories"
                first = inventory(scope, RepositoryQuery(), PageWindow(2), mode=mode)
                assert first.next_position == 2
                second = inventory(scope, RepositoryQuery(), PageWindow(2, 2), mode=mode)
                assert second.next_position is None
                assert first.result.data[field] + second.result.data[field] == values
            before = scope.snapshot.statements
            grouped = inventory(
                scope, RepositoryQuery(revisions=True), PageWindow(2), mode="repositories"
            )
            assert grouped.next_position == 2
            assert grouped.result.data["repositories"] == legacy_list[:2]
            assert scope.snapshot.statements == before + 2
            configured = RepositoryQuery(("model:fixture/unpublished",))
            assert inventory(scope, configured, PageWindow(1), mode="repositories").result.data == {
                "repositories": []
            }
            assert (
                inventory(scope, configured, PageWindow(1), mode="status").result.data[
                    "repositories"
                ][0]["repository_id"]
                == "fixture/unpublished"
            )
            with pytest.raises(ConfigurationError) as missing:
                inventory(
                    scope,
                    RepositoryQuery(("model:fixture/missing",)),
                    PageWindow(1),
                    mode="repositories",
                )
            assert missing.value.problems[0].code == "HFARG004"


def test_exact_repair_grace_manifest_preserves_identity_without_inheriting_card_or_ref(
    tmp_path, policy, monkeypatch
):
    original, repaired = ingest._seed_repair_grace(policy)
    old, new = _publication(original), _publication(repaired)
    repository = ArchiveLayout(policy.root).repository(MODEL)
    original_digest = ingest._digest(repository.manifest(old.commit_sha, old.publication_id))
    current = LocalQueries(policy.snapshot().config).read_reference(MODEL).to_payload()
    with ingest._index(tmp_path / "index", policy) as index:
        _adopt(index, policy)
        policy.root.rename(policy.root.with_name("archive-denied"))
        monkeypatch.setattr(MetadataReader, "open", _deny_source)
        monkeypatch.setattr(HfApi, "__init__", _deny_source)
        with _scope(index, policy) as scope:
            assert reference(scope, MODEL).result.data["reference"] == current
            assert reference(scope, MODEL, old.commit_sha).result.data["reference"] == current
            old_header = manifest(scope, old).result.data
            assert old_header["source_digest"] == original_digest
            assert old_header["projection"] == "header"
            assert old_header["manifest"]["publication_id"] == original.publication_id
            assert "files" not in old_header["manifest"]
            files = manifest_collection(scope, old, PageWindow(2), "files").result.data
            assert files["entries"] == original.to_payload()["files"]
            assert files["source_digest"] == original_digest
            assert (
                manifest(scope, new).result.data["manifest"]["publication_id"]
                == repaired.publication_id
            )
            with pytest.raises(RequestError) as retired:
                card(scope, old)
            assert retired.value.status_code == 404
            assert card(scope, new).result.data["state"] == "not_captured"
            assert (
                inventory(
                    scope, RepositoryQuery((MODEL.selector,)), PageWindow(2), mode="revisions"
                ).result.data["revisions"][0]["publication_id"]
                == new.publication_id
            )
        record_health(
            index, "unavailable", observed_at=ingest.FIXTURE_TIME, reason="collection_timeout"
        )
        with _scope(index, policy) as scope:
            assert scope.health.observation.state == "stale"
            with pytest.raises(ReadIndexError) as unavailable:
                card(scope, old)
            assert unavailable.value.problems[0].code == "HFAPI009"


def test_manifest_collections_keep_order_and_exact_large_bytes(tmp_path, policy):
    publication = ingest._add_publication(policy)
    requested = _publication(publication)
    repository = ArchiveLayout(policy.root).repository(MODEL)
    path = repository.manifest(requested.commit_sha, requested.publication_id)
    large = 2**63 + 37
    files = (publication.files[0].model_copy(update={"size": large}), *publication.files[1:])
    amended = publication.model_copy(
        update={
            "files": files,
            "total_bytes": sum(entry.size for entry in files),
            "dependencies": examples.manifest().dependencies,
        }
    )
    write_model(path, amended)
    with ingest._index(tmp_path / "index", policy) as index:
        _adopt(index, policy)
        with _scope(index, policy) as scope:
            first = manifest_collection(scope, requested, PageWindow(1), "files")
            assert first.next_position == 1
            assert first.result.data["entries"][0]["size"] == large
            second = manifest_collection(scope, requested, PageWindow(1, 1), "files")
            assert second.next_position is None
            assert (
                first.result.data["entries"] + second.result.data["entries"]
                == amended.to_payload()["files"]
            )
            dependencies = manifest_collection(scope, requested, PageWindow(1), "dependencies")
            assert dependencies.next_position is None
            assert dependencies.result.data["entries"] == amended.to_payload()["dependencies"]
            rows = inventory(
                scope, RepositoryQuery((MODEL.selector,)), PageWindow(10), mode="revisions"
            )
            assert rows.result.data["revisions"][-1]["total_bytes"] == amended.total_bytes
            with pytest.raises(RequestError) as outdated:
                manifest_collection(scope, requested, PageWindow(1, 2), "files")
            assert outdated.value.status_code == 409
        register_secret(amended.files[0].path)
        with _scope(index, policy) as scope, pytest.raises(ReadIndexError) as hidden:
            manifest_collection(scope, requested, PageWindow(1), "files")
        assert hidden.value.problems[0].code == "HFAPI009"
        register_secret(requested.publication_id)
        with _scope(index, policy) as scope:
            before = scope.snapshot.statements
            with pytest.raises(ReadIndexError) as hidden_identity:
                manifest(scope, requested)
            assert hidden_identity.value.problems[0].code == "HFAPI009"
            assert scope.snapshot.statements == before


def test_card_distinguishes_failed_capture_and_hides_newly_sensitive_markdown(tmp_path, policy):
    evidence, _, captured = ingest._seed_adjuncts(policy)
    requested = _publication(evidence)
    local = LocalQueries(policy.snapshot().config)
    dataset = RepositoryIdentity.of("dataset", "fixture/data")
    known = local.read_reference(dataset)
    missing = PublicationQuery(
        dataset, CommitSha(known.commit_sha), PublicationId(known.publication_id)
    )
    with ingest._index(tmp_path / "index", policy) as index:
        _adopt(index, policy)
        with _scope(index, policy) as scope:
            assert card(scope, requested).result.data == captured.to_payload()
            assert card(scope, missing).result.data["state"] == "not_captured"
        for request in (requested, missing):
            repository = local.layout.repository(request.identity)
            path = repository.card(request.commit_sha, request.publication_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"invalid owned card evidence")
        _adopt(index, policy)
        with _scope(index, policy) as scope:
            retained = card(scope, requested).result
            assert retained.data == captured.to_payload()
            assert [warning.code for warning in retained.warnings] == ["HFWRN011"]
            with pytest.raises(ReadIndexError) as failed:
                card(scope, missing)
            assert failed.value.problems[0].code == "HFAPI009"
        register_secret("Owned inert card fixture")
        with _scope(index, policy) as scope:
            withheld = card(scope, requested).result.data
            assert withheld["state"] == "unsafe"
            assert withheld["diagnostics"] == ["secret_suppressed"]
            assert withheld["markdown"] is None
            assert withheld["presentation_sha256"] is None


def test_exact_file_page_uses_two_indexed_queries(tmp_path, policy, monkeypatch):
    requested = _publication(ingest._add_publication(policy))
    with ingest._index(tmp_path / "index", policy) as index:
        _adopt(index, policy)
        with _scope(index, policy) as scope:
            query = scope.snapshot.query
            observed = []

            def record(sql, parameters=()):
                observed.append((sql, parameters))
                return query(sql, parameters)

            monkeypatch.setattr(scope.snapshot, "query", record)
            result = manifest_collection(scope, requested, PageWindow(2), "files")
            assert len(result.result.data["entries"]) == 2
            assert len(observed) == 2
            plans = [
                [row[-1] for row in query("EXPLAIN QUERY PLAN " + sql, parameters)]
                for sql, parameters in observed
            ]
            assert any("SEARCH e USING INDEX" in part for part in plans[0])
            assert any("SEARCH manifest_files USING PRIMARY KEY" in part for part in plans[1])
            assert all("USE TEMP B-TREE" not in part for plan in plans for part in plan)
