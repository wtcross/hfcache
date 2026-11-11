"""INV-024: page exact report evidence and qualify cached optional storage reads."""

import time
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest

from hfcache.errors import RequestError
from hfcache.identity import RunId
from hfcache.metadata import MetadataReader
from hfcache.paths import ArchiveLayout
from hfcache.read_health import (
    CollectorProgress,
    read_health_snapshot,
    record_collector_progress,
    record_storage_observation,
)
from hfcache.read_health_source import (
    StorageObservation,
    collect_storage_health,
    collect_verification_estimate,
)
from hfcache.read_ingest import import_catalog, record_health
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import REDACTED, register_secret
from hfcache.reporting import VerificationReport
from hfcache.services.bootstrap import query_version
from hfcache.services.indexed_reports import (
    archive_health,
    estimate,
    health,
    list_reports,
    read_report,
    version,
)
from hfcache.services.indexed_support import IndexedScope, PageWindow
from hfcache.services.queries import LocalQueries
from tests.fixtures import examples
from tests.unit.test_read_ingest import BOUNDS, _collect, _digest, _index
from tests.unit.test_read_ingest import policy as policy  # noqa: PLC0414 - pytest fixture export
from tests.web_functional_fixture import write_model

RUN = "1" * 32
VERIFICATION_RUN = "2" * 32
LATER_RUN = "0" * 32
MISSING_RUN = "f" * 32
DIAGNOSTIC = "owned report credential"


@contextmanager
def _scope(index, policy):
    visibility = ReadVisibility.capture()
    with index.snapshot(visibility=visibility) as sql:
        health_view = read_health_snapshot(sql, index.config)
        generation = health_view.observation.catalog_generation or 0
        yield IndexedScope(
            sql, health_view, index.config, generation, str(policy.root), "test", visibility
        )


def _import(index, catalog):
    generation = import_catalog(index, catalog)
    now = datetime.now(UTC)
    complete = (
        catalog.metadata_complete and catalog.reports_complete and catalog.verification_complete
    )
    record_health(
        index,
        "available" if complete else "incomplete",
        observed_at=catalog.observed_at,
    )
    record_collector_progress(
        index, CollectorProgress("idle", last_complete_scan=now if complete else None), now=now
    )
    return generation


def _later_report(layout):
    example = examples.verification_report()
    findings = [
        example.findings[0].model_dump(mode="json") | {"path": path}
        for path in ("a.safetensors", "z.safetensors")
    ]
    report = VerificationReport.model_validate(
        example.model_dump(mode="json")
        | {
            "run_id": LATER_RUN,
            "started_at": "2026-07-25T01:00:00Z",
            "completed_at": "2026-07-25T01:01:00Z",
            "errors": [DIAGNOSTIC],
            "findings": findings,
        }
    )
    path = layout.run_report(report.started_at, RunId(report.run_id))
    write_model(path, report)
    return path, report


def _deny_archive(*_args, **_kwargs):
    pytest.fail("indexed SQL attempted to open the source archive")


def test_report_keyset_and_exact_pages_match_legacy_without_archive(tmp_path, policy, monkeypatch):
    legacy = LocalQueries(policy.snapshot().config)
    source_path, report = _later_report(legacy.layout)
    expected_ids = list(legacy.list_reports())
    expected_digest = _digest(source_path)
    expected_report = legacy.read_report(report.run_id).model_dump(mode="json")
    expected_entries = expected_report.pop("findings")

    with _index(tmp_path / "index", policy) as index:
        _import(index, _collect(policy))
        policy.root.rename(tmp_path / "offline")
        monkeypatch.setattr(MetadataReader, "open", _deny_archive)
        with _scope(index, policy) as scope:
            first = list_reports(scope, PageWindow(1))
            assert isinstance(first.next_position, str)
            assert first.next_position == source_path.name
            second = list_reports(scope, PageWindow(1, first.next_position))
            assert isinstance(second.next_position, str)
            last = list_reports(scope, PageWindow(1, second.next_position))
            assert last.next_position is None
            assert (
                [page.result.data["runs"][0] for page in (first, second, last)]
                == expected_ids
                == [LATER_RUN, VERIFICATION_RUN, RUN]
            )
            first = read_report(scope, LATER_RUN, PageWindow(1), verification_only=True)
            assert first.next_position == 1
            last = read_report(scope, LATER_RUN, PageWindow(1, first.next_position))
            assert first.result.run_id == LATER_RUN
            assert first.result.data == {
                "projection": True,
                "report_type": "verification",
                "report": expected_report,
                "collection": "findings",
                "entries": expected_entries[:1],
                "total_entries": 2,
                "source_name": source_path.name,
                "source_digest": expected_digest,
            }
            assert last.result.data == first.result.data | {"entries": expected_entries[1:]}
            assert last.next_position is None
            with pytest.raises(RequestError) as invalid_cursor:
                read_report(scope, LATER_RUN, PageWindow(1, 2))
            assert invalid_cursor.value.status_code == 409
            with pytest.raises(RequestError) as invalid_run:
                read_report(scope, "malformed", PageWindow(1))
            assert invalid_run.value.problems[0].code == "HFARG001"
            with pytest.raises(RequestError) as missing:
                read_report(scope, MISSING_RUN, PageWindow(1))
            assert missing.value.status_code == 404
            with pytest.raises(RequestError) as wrong_kind:
                read_report(scope, RUN, PageWindow(1), verification_only=True)
            assert wrong_kind.value.status_code == 404


def test_report_visibility_applies_before_paging_and_protects_exact_evidence(tmp_path, policy):
    layout = ArchiveLayout(policy.root)
    source_path, _ = _later_report(layout)
    expected_digest = _digest(source_path)
    with _index(tmp_path / "index", policy) as index:
        _import(index, _collect(policy))
        register_secret(DIAGNOSTIC)
        register_secret(VERIFICATION_RUN)
        with _scope(index, policy) as scope:
            first = list_reports(scope, PageWindow(1))
            assert isinstance(first.next_position, str)
            assert first.next_position == source_path.name
            last = list_reports(scope, PageWindow(1, first.next_position))
            assert first.result.data["runs"] == [LATER_RUN]
            assert last.result.data["runs"] == [RUN]
            assert last.next_position is None
            report = read_report(scope, LATER_RUN, PageWindow(2)).result.data
            assert report["report"]["errors"] == [REDACTED]
            assert report["source_digest"] == expected_digest
            with pytest.raises(RequestError) as hidden:
                read_report(scope, VERIFICATION_RUN, PageWindow(1))
            assert hidden.value.status_code == 404

        register_secret("a.safetensors")
        with _scope(index, policy) as scope, pytest.raises(RequestError) as withheld:
            read_report(scope, LATER_RUN, PageWindow(1))
        assert withheld.value.status_code == 503


def test_incomplete_report_collection_never_confirms_absence(tmp_path, policy):
    layout = ArchiveLayout(policy.root)
    source_path, _ = _later_report(layout)
    original = source_path.read_bytes()
    source_path.write_bytes(b"{")
    with _index(tmp_path / "index", policy) as index:
        _import(index, _collect(policy))
        with _scope(index, policy) as scope, pytest.raises(RequestError) as unobserved:
            list_reports(scope, PageWindow(10))
        assert unobserved.value.status_code == 503

        source_path.write_bytes(original)
        _import(index, _collect(policy))
        source_path.write_bytes(b"{")
        _import(index, _collect(policy))
        with _scope(index, policy) as scope:
            assert scope.health.observation.coverage == "incomplete"
            assert list_reports(scope, PageWindow(10)).result.data["runs"][0] == LATER_RUN
            assert read_report(scope, LATER_RUN, PageWindow(1)).result.data["total_entries"] == 2
            with pytest.raises(RequestError) as uncertain:
                read_report(scope, MISSING_RUN, PageWindow(1))
            assert uncertain.value.status_code == 503


def test_cached_health_and_estimate_match_legacy_and_keep_stale_provenance(
    tmp_path, policy, monkeypatch
):
    legacy = LocalQueries(policy.snapshot().config)
    expected_estimate = legacy.estimate_verification().data
    catalog = _collect(policy)
    deadline = time.monotonic() + 10
    measured = collect_storage_health(policy, catalog, BOUNDS, deadline=deadline, require_nfs=False)
    estimated = collect_verification_estimate(
        policy, catalog, BOUNDS, deadline=deadline, require_nfs=False
    )
    with _index(tmp_path / "index", policy) as index:
        with _scope(index, policy) as scope:
            assert health(scope).result.data["archive"]["reachable"] is None
            assert archive_health(scope)["storage_observation"]["state"] == "unavailable"
            with pytest.raises(RequestError) as unobserved:
                estimate(scope)
            assert unobserved.value.status_code == 503
            assert version().result.data == query_version().data
        generation = _import(index, catalog)
        record_storage_observation(index, "health", generation, observation=measured)
        record_storage_observation(index, "estimate", generation, observation=estimated)
        with _scope(index, policy) as scope:
            archive = archive_health(scope)
            assert archive["reachable"] is True
            assert archive["storage_observation"]["state"] == "available"
            assert {key: archive[key] for key in measured.payload} == measured.payload
            data = estimate(scope).result.data
            observation = data.pop("storage_observation")
            assert data == expected_estimate
            assert observation["state"] == "available"
            assert observation["catalog_generation"] == generation

        exact_bytes = 2**60 + 17
        observation = StorageObservation(
            estimated.observed_at, estimated.payload | {"unique_bytes": exact_bytes}
        )
        record_storage_observation(index, "estimate", generation, observation=observation)
        policy.root.rename(tmp_path / "offline")
        monkeypatch.setattr(MetadataReader, "open", _deny_archive)
        record_health(
            index, "unavailable", observed_at=datetime.now(UTC), reason="source_unavailable"
        )
        record_storage_observation(index, "health", generation, reason="source_unavailable")
        with _scope(index, policy) as scope:
            response = health(scope).result.data
            assert response["collector"]["state"] == "unavailable"
            assert response["archive"]["reachable"] is None
            assert response["archive"]["storage_observation"]["state"] == "stale"
            assert response["archive"]["storage_observation"]["reason"] == "source_unavailable"
            assert response["archive"]["total_bytes"] == measured.payload["total_bytes"]
            data = estimate(scope).result.data
            assert data["unique_bytes"] == exact_bytes
            assert data["storage_observation"]["state"] == "stale"
            assert data["storage_observation"]["catalog_generation"] == generation
            assert version().result.data == query_version().data
