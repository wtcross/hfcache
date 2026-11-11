"""Decision 167 wire DTOs validate real SQLite pages and refuse ambiguous evidence."""

import copy
import time

import pytest
from pydantic import ValidationError

from hfcache.catalog_query_models import CatalogQuery
from hfcache.identity import CommitSha, PublicationId
from hfcache.indexed_wire_models import (
    IndexedArchiveUnobserved,
    IndexedEstimatePayload,
    IndexedHealthPayload,
    IndexedLibraryPayload,
    IndexedManifestDependenciesPayload,
    IndexedManifestFilesPayload,
    IndexedManifestHeaderPayload,
    IndexedRecoveryReportPayload,
    IndexedRunReportPayload,
    IndexedStatusPayload,
    IndexedVerificationReportPayload,
)
from hfcache.metadata import MetadataReader
from hfcache.paths import ArchiveLayout
from hfcache.read_health import (
    CollectorProgress,
    record_collector_progress,
    record_storage_observation,
)
from hfcache.read_health_source import collect_storage_health, collect_verification_estimate
from hfcache.read_ingest import import_catalog, record_health
from hfcache.reporting import RecoveryReport
from hfcache.services.indexed_queries import IndexedQueries
from hfcache.services.queries import PublicationQuery, RepositoryQuery
from tests.fixtures import examples
from tests.unit import test_read_ingest as ingest
from tests.web_functional_fixture import write_model

policy = ingest.policy
RUN = "1" * 32
VERIFICATION = "2" * 32
RECOVERY = "3" * 32


@pytest.fixture
def observed_payloads(tmp_path, policy, monkeypatch):
    evidence, _, _ = ingest._seed_adjuncts(policy)
    recovered = RecoveryReport.model_validate(
        examples.run_report().model_dump(mode="json", exclude={"repositories", "totals"})
        | {"run_id": RECOVERY, "command": "recover --apply", "remediations": []}
    )
    source = recovered.started_at.strftime("%Y%m%dT%H%M%SZ") + f"-{RECOVERY}.json"
    write_model(ArchiveLayout(policy.root).runs / source, recovered)
    catalog = ingest._collect(policy)
    request = PublicationQuery(
        ingest.MODEL, CommitSha(evidence.commit_sha), PublicationId(evidence.publication_id)
    )
    with ingest._index(tmp_path / "index", policy) as index:
        generation = import_catalog(index, catalog)
        record_health(index, "available", observed_at=catalog.observed_at)
        record_collector_progress(index, CollectorProgress("idle"))
        queries = IndexedQueries(index, policy.root, 100, 8 * 1024 * 1024)
        unobserved = queries.health().result.data
        for kind, collect in (
            ("health", collect_storage_health),
            ("estimate", collect_verification_estimate),
        ):
            observation = collect(
                policy, catalog, ingest.BOUNDS, deadline=time.monotonic() + 10, require_nfs=False
            )
            record_storage_observation(index, kind, generation, observation=observation)
        policy.root.rename(policy.root.with_name("archive-denied"))

        def deny(*_args, **_kwargs):
            pytest.fail("wire model fixture attempted archive reads after SQL import")

        monkeypatch.setattr(MetadataReader, "open", deny)
        payloads = {
            "library": queries.library(CatalogQuery(scope="all"), ("tag", "format")).result.data,
            "header": queries.manifest(request).result.data,
            "files": queries.manifest_collection(request, "files").result.data,
            "dependencies": queries.manifest_collection(request, "dependencies").result.data,
            "run": queries.read_report(RUN).result.data,
            "verification": queries.read_report(VERIFICATION).result.data,
            "recovery": queries.read_report(RECOVERY).result.data,
            "health": queries.health().result.data,
            "status": queries.inventory(RepositoryQuery(), mode="status").result.data,
            "estimate": queries.estimate().result.data,
            "unobserved": unobserved,
        }
        record_health(
            index, "unavailable", observed_at=catalog.observed_at, reason="collection_timeout"
        )
        payloads["stale_health"] = queries.health().result.data
        payloads["stale_estimate"] = queries.estimate().result.data
        yield payloads


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("library", IndexedLibraryPayload),
        ("header", IndexedManifestHeaderPayload),
        ("files", IndexedManifestFilesPayload),
        ("dependencies", IndexedManifestDependenciesPayload),
        ("run", IndexedRunReportPayload),
        ("verification", IndexedVerificationReportPayload),
        ("recovery", IndexedRecoveryReportPayload),
        ("health", IndexedHealthPayload),
        ("status", IndexedStatusPayload),
        ("estimate", IndexedEstimatePayload),
        ("unobserved", IndexedHealthPayload),
        ("stale_health", IndexedHealthPayload),
        ("stale_estimate", IndexedEstimatePayload),
    ],
)
def test_dtos_accept_real_sql_pages_with_owned_archive_denied(observed_payloads, name, model):
    original = observed_payloads[name]
    decoded = model.model_validate(original)
    assert decoded.to_payload() == original


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("files", IndexedManifestFilesPayload),
        ("dependencies", IndexedManifestDependenciesPayload),
        ("run", IndexedRunReportPayload),
        ("verification", IndexedVerificationReportPayload),
        ("recovery", IndexedRecoveryReportPayload),
    ],
)
def test_projection_flags_reject_numeric_one(observed_payloads, name, model):
    payload = copy.deepcopy(observed_payloads[name])
    payload["projection"] = 1
    with pytest.raises(ValidationError):
        model.model_validate(payload)


@pytest.mark.parametrize(
    ("name", "model", "field"),
    [
        ("header", IndexedManifestHeaderPayload, "manifest"),
        ("files", IndexedManifestFilesPayload, "manifest"),
        ("dependencies", IndexedManifestDependenciesPayload, "manifest"),
        ("run", IndexedRunReportPayload, "report"),
        ("verification", IndexedVerificationReportPayload, "report"),
        ("recovery", IndexedRecoveryReportPayload, "report"),
    ],
)
def test_nested_original_evidence_requires_explicit_schema(observed_payloads, name, model, field):
    payload = copy.deepcopy(observed_payloads[name])
    payload[field].pop("schema_version")
    with pytest.raises(ValidationError):
        model.model_validate(payload)


def test_unknown_capacity_cannot_claim_available_storage(observed_payloads):
    archive = copy.deepcopy(observed_payloads["unobserved"]["archive"])
    archive["storage_observation"] = observed_payloads["health"]["archive"]["storage_observation"]
    with pytest.raises(ValidationError):
        IndexedArchiveUnobserved.model_validate(archive)


def test_file_page_refuses_cross_platform_member_collision(observed_payloads):
    page = copy.deepcopy(observed_payloads["files"])
    assert len(page["entries"]) == 2
    page["entries"][0]["path"] = "same.txt"
    page["entries"][1]["path"] = "SAME.txt"
    page["entries"].sort(key=lambda entry: entry["path"])
    with pytest.raises(ValidationError):
        IndexedManifestFilesPayload.model_validate(page)


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("header", IndexedManifestHeaderPayload),
        ("files", IndexedManifestFilesPayload),
        ("run", IndexedRunReportPayload),
        ("health", IndexedHealthPayload),
        ("library", IndexedLibraryPayload),
    ],
)
def test_projection_payloads_reject_unknown_fields(observed_payloads, name, model):
    payload = copy.deepcopy(observed_payloads[name])
    payload["unknown"] = "invalid"
    with pytest.raises(ValidationError):
        model.model_validate(payload)


@pytest.mark.parametrize("change", ["keys", "current", "intent", "representative", "missing"])
def test_composed_library_enrichment_binds_page_and_exact_publications(observed_payloads, change):
    payload = copy.deepcopy(observed_payloads["library"])
    row = next(row for row in payload["rows"] if row["current_revision"] is not None)
    if change == "keys":
        row["repository_id"] = "different/repository"
    elif change == "current":
        row["current_revision"]["publication_id"] = "f" * 32
    elif change == "intent":
        row["inventory"]["enabled"] = not bool(row["inventory"]["enabled"])
    elif change == "representative":
        row["representative_revision"] = copy.deepcopy(row["current_revision"])
        row["representative_revision"]["publication_id"] = "f" * 32
    else:
        payload.pop("rows")
    with pytest.raises(ValidationError):
        IndexedLibraryPayload.model_validate(payload)
