"""Owned scale fixtures preserve immutable evidence and report failed attempts."""

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest

from hfcache.catalog_query_models import CatalogQuery
from hfcache.credentials import NO_TOKEN
from hfcache.hub import HubClient
from hfcache.manifests import RevisionManifest
from hfcache.models import dump
from hfcache.read_database import ReadSnapshot
from hfcache.read_reconcile import ReadReconciler
from hfcache.server_config import InstalledPolicy
from hfcache.services.indexed_queries import IndexedQueries
from tests.indexed_benchmark_fixture import (
    ARCHIVE_ID,
    UNICODE_FILE,
    BenchmarkFixture,
    CorpusSpec,
    create_fixture,
    seed_index,
)

ROOT = Path(__file__).absolute().parents[2]
SCRIPT = ROOT / "scripts" / "benchmark-indexed-reads.py"


@pytest.fixture(scope="module")
def benchmark():
    spec = importlib.util.spec_from_file_location("indexed_benchmark_tool", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_real_corpus_exact_evidence_and_edge_categories(tmp_path):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(100, 2))
    counts = fixture.facts["counts"]
    assert counts["repositories"] == counts["placements"] == 100
    assert counts["retained_publications"] == 99 * 3
    assert counts["repair_predecessors"] == 1
    assert counts["manifest_files"] == (99 * 3 + 1) * 2
    for category in (
        "eligible_variants",
        "disabled",
        "unmanaged",
        "partial_observations",
        "unsupported_observations",
        "configured_only",
    ):
        assert counts[category] > 0
    anchor = fixture.facts["anchor"]
    manifest = RevisionManifest.model_validate(
        anchor["header"] | {"files": anchor["files"], "dependencies": []}
    )
    assert hashlib.sha256(dump(manifest)).hexdigest() == anchor["manifest_digest"]
    assert manifest.file_count == 2
    assert manifest.total_bytes == sum(entry.size for entry in manifest.files)
    assert not fixture.archive_root.exists()
    with fixture.open() as index, index.snapshot() as reader:
        assert reader.query(
            "SELECT size_bytes FROM manifest_files WHERE size_bytes=?", (str(2**63 + 17),)
        )
        assert reader.query(
            "SELECT repository_id FROM repositories GROUP BY repository_id "
            "HAVING count(DISTINCT repository_type)=2"
        )
        assert (
            reader.query(
                "SELECT count(*) FROM catalog_publications c JOIN publication_evidence p "
                "USING(publication_key) WHERE retained=0 AND p.commit_sha IN "
                "(SELECT commit_sha FROM catalog_publications WHERE retained=1)"
            )[0][0]
            == 1
        )
        with pytest.raises(ValueError, match="initially empty"):
            seed_index(index, fixture.spec)


def test_unicode_query_folding_and_stored_manifest_paths_use_real_sql(tmp_path, benchmark):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    with fixture.open() as index, benchmark.source_denial(fixture.archive_root) as denial:
        service = IndexedQueries(index, fixture.archive_root, 100, 8 * 1024**2)
        page = service.library(CatalogQuery(scope="all", q="ﬁxture", limit=25), ("tag",))
        assert page.result.data["search"]["total_matches"] == 8
        with index.snapshot() as reader:
            assert (
                reader.query("SELECT count(*) FROM manifest_files WHERE path=?", (UNICODE_FILE,))[
                    0
                ][0]
                == 3
            )
    assert denial["attempts"] == []


def test_import_pressure_uses_one_writer_without_selecting_staging(tmp_path, benchmark):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    with fixture.open() as index:
        with benchmark.ImportPressure(index, 8, maximum_units=2) as importer:
            until = time.monotonic() + 5
            while importer.units < 2 and not importer.errors and time.monotonic() < until:
                time.sleep(0.01)
        facts = importer.facts()
        assert facts["units"] == 2
        assert facts["errors"] == []
        assert facts["selected_generation_before"] == facts["selected_generation_after"] == 1
        assert not facts["selected_generation_changed"]
        with index.snapshot() as reader:
            assert reader.query(
                "SELECT state FROM catalog_generations WHERE catalog_generation>1"
            ) == (("failed",), ("failed",))
            assert (
                reader.query("SELECT count(*) FROM manifest_files")[0][0]
                == fixture.facts["counts"]["manifest_files"]
            )


def test_seed_diagnostic_counts_have_short_snapshots_and_indexed_file_ranges(tmp_path, monkeypatch):
    original = ReadSnapshot.query
    count_readers, file_ranges, unmanaged = [], [], []

    def bounded(reader, sql, parameters=()):
        if sql.startswith("SELECT count(*)"):
            assert all(reader is not previous for previous in count_readers)
            count_readers.append(reader)
            if "FROM manifest_files" in sql:
                assert "WHERE publication_key>=? AND publication_key<?" in sql
                assert len(parameters) == 2
                lower, upper = parameters
                assert upper - lower == 256
                file_ranges.append((lower, upper))
            if "FROM placements p" in sql:
                assert "p.catalog_generation=1" in sql
                assert "c.catalog_generation=p.catalog_generation" in sql
                unmanaged.append(sql)
        return original(reader, sql, parameters)

    monkeypatch.setattr(ReadSnapshot, "query", bounded)
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(100, 2))
    assert fixture.facts["counts"]["manifest_files"] == (99 * 3 + 1) * 2
    assert file_ranges[0][0] == 0
    assert file_ranges[-1][1] > 100 * 10 + 4
    assert len(unmanaged) == 1
    with fixture.open() as index, index.snapshot() as reader:
        plan = reader.query("EXPLAIN QUERY PLAN " + unmanaged[0])
    assert any("SEARCH c" in row[3] and "catalog_generation=?" in row[3] for row in plan)


def test_app_owned_seed_can_preserve_actual_collector_health(tmp_path):
    workspace = tmp_path / "app-owned"
    workspace.mkdir()
    fixture = BenchmarkFixture(workspace, CorpusSpec(8, 2), {})
    with fixture.open() as index:
        with index.snapshot() as reader:
            before = reader.query("SELECT * FROM target_health")
        seed_index(index, fixture.spec, mark_available=False)
        with index.snapshot() as reader:
            assert reader.query("SELECT * FROM target_health") == before
            assert (
                reader.query("SELECT projection_generation FROM controller WHERE singleton=1")[0][0]
                == 1
            )


def test_fixture_defers_only_actual_supervisor_scheduling(tmp_path, monkeypatch, benchmark):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    reached = threading.Event()
    monkeypatch.setattr(ReadReconciler, "_run", lambda _self: reached.set())
    policy = InstalledPolicy(tmp_path / "not-loaded.toml", fixture.archive_root, ARCHIVE_ID)
    with fixture.open() as index, benchmark.DeferredReconciliation() as deferred:
        reconciler = ReadReconciler(index, policy)
        try:
            other = threading.Event()
            thread = threading.Thread(target=other.set, name="ordinary-owned-thread")
            thread.start()
            thread.join(timeout=1)
            assert other.is_set()
            assert deferred.thread is not None
            assert not reached.is_set()
            deferred.release()
            assert reached.wait(1)
            deferred.release()
        finally:
            deferred.release()
            reconciler.close()


def test_owned_kernel_residency_probe_records_limits_without_changing_database(tmp_path, benchmark):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    database = fixture.directory / "read-index.sqlite"
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    result = benchmark.advisory_cold(fixture)
    entry = result["files"][database.name]
    assert "after" in entry or "unperformed" in entry
    if "after" in entry:
        assert 0 <= entry["after"]["resident_pages"] <= entry["after"]["pages"]
    assert result["physical_cache_cold_proven"] is False
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_measured_and_warmup_failures_are_never_discarded(benchmark):
    def fail():
        message = "owned expected failure"
        raise RuntimeError(message)

    result = benchmark.concurrent_measure(fail, samples=7, readers=3, warmup=2)
    assert result["latency"]["count"] == result["error_count"] == 7
    assert len(result["warmup_errors"]) == 2
    assert result["success_latency"]["count"] == result["returned_bytes"] == 0
    assert sorted(row["ordinal"] for row in result["records"]) == list(range(7))
    assert benchmark.distribution([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])["p95_ms"] == 10


def test_cold_protocol_evicts_after_startup_before_query_on_same_idle_owner(
    tmp_path, monkeypatch, benchmark
):
    events = []

    class Owner:
        def __enter__(self):
            events.append("startup")
            return self

        def __exit__(self, *_args):
            events.append("close")

        def metrics(self):
            return {"active_readers": 0, "queued_writes": 0}

    owner = Owner()

    class Fixture:
        directory = tmp_path
        archive_root = tmp_path / "absent"

        def open(self):
            return owner

    def evict(_directory):
        events.append("evict")
        return {"files": {"db": {"after": {"resident_pages": 0}}}, "kernel_cold_verified": True}

    def query(fixture):
        events.append("query")
        with fixture.open() as selected:
            assert selected is owner
        return {"operations": {"library": {}, "library_technical": {}}}

    monkeypatch.setattr(benchmark, "_evict_owned_files", evict)
    monkeypatch.setattr(benchmark, "early_measure", query)
    result = benchmark.advisory_cold(Fixture())
    assert events == ["evict", "startup", "evict", "query", "close"]
    assert result["cold_start"]["kernel_cold_verified"]
    assert result["cold_query"]["kernel_cold_verified"]
    assert result["cold_query"]["owner_already_started"]
    operations = result["cold_query"]["probe"]["operations"]
    assert "first request after verified kernel eviction" in operations["library"]["cache_scope"]
    assert "warmed by earlier requests" in operations["library_technical"]["cache_scope"]


def test_partial_scale_configuration_and_fatal_failure_cannot_claim_pass(benchmark):
    artifact = {
        "corpus": {"counts": {"repositories": 10000, "manifest_files": 1000000}},
        "configuration": {"samples_per_class": 1000, "readers": 20},
        "service": {},
        "http": {},
        "fatal_error": {"type": "RuntimeError", "diagnostic": "owned expected failure"},
    }
    result = benchmark.assessment(artifact)
    assert not result["full_scale_measured"]
    assert not result["measured_checks_passed"]


def _measurement_artifact():
    group = {"path": "/owned-unit-cgroup", "memory.max": "8589934592", "cpu.max": "400000 100000"}
    artifact: dict[str, Any] = {
        "corpus": {"counts": {"repositories": 8, "manifest_files": 100}},
        "configuration": {"samples_per_class": 4, "readers": 2, "warmup_per_class": 2},
        "advisory_cold": {
            "cold_start": {"kernel_cold_verified": True},
            "cold_query": {"kernel_cold_verified": True},
        },
        "runner": {"cgroup_before": group},
    }
    for boundary in ("service", "http"):
        artifact[boundary] = {}
        for phase in ("baseline", "source_blocked"):
            health = "available" if phase == "baseline" else "unavailable"
            artifact[boundary][phase] = {
                name: {
                    "latency": {"count": 4, "p95_ms": 1},
                    "server_latency": {"count": 4, "p95_ms": 1},
                    "driver_source_denial": {"enabled": True, "attempts": []},
                    "error_count": 0,
                    "warmup_requests": 2,
                    "warmup_errors": [],
                    "readers": 2,
                    "started_worker_threads": 2,
                    "maximum_simultaneous_calls": 2,
                    "driver_process_id": 10,
                    "server_process_id": 20,
                    "driver_cgroup": group,
                    "server_cgroup": group,
                    "source_health": {"before": health, "after": health, "expected": health},
                    "importer": {"errors": [], "selected_generation_changed": False, "units": 1},
                }
                for name in ("library", "library_technical", "detail", "files")
            }
            artifact[boundary][phase]["source_denial"] = {"enabled": True, "attempts": []}
        artifact[boundary]["source_control"] = {"source_denial": {"enabled": True, "attempts": []}}
    artifact["http"]["normal_server_limits"] = {"metadata_workers": 4}
    artifact["http"]["normal_read_index_config"] = {"readers": 8}
    artifact["http"]["production_defaults"] = {
        "server_limits": {"metadata_workers": 4},
        "read_index": {"readers": 8},
    }
    return artifact


@pytest.mark.parametrize("defect", ["denial", "phase", "import", "samples", "readers", "observed"])
def test_acceptance_refuses_hidden_or_missing_measurement_evidence(benchmark, defect):
    artifact = _measurement_artifact()
    assert benchmark.assessment(artifact)["measured_checks_passed"]
    broken = deepcopy(artifact)
    result = broken["service"]["baseline"]["library"]
    if defect == "denial":
        broken["http"]["source_control"]["source_denial"]["attempts"] = ["caught forbidden probe"]
    elif defect == "phase":
        result["source_health"]["before"] = "unavailable"
    elif defect == "import":
        result["importer"]["units"] = 0
    elif defect == "samples":
        result["latency"]["count"] = 3
    elif defect == "readers":
        result["started_worker_threads"] = 1
    else:
        broken["configuration"]["readers"] = 20
        for boundary in ("service", "http"):
            for phase in ("baseline", "source_blocked"):
                for entry in broken[boundary][phase].values():
                    if "latency" in entry:
                        entry["readers"] = entry["started_worker_threads"] = 20
                        entry["maximum_simultaneous_calls"] = 20
        result["maximum_simultaneous_calls"] = 1
    assert not benchmark.assessment(broken)["measured_checks_passed"]
    if defect == "phase":
        check = benchmark.assessment(broken)["checks"]["service.outage_regression.library"]
        assert not check["phase_valid"]
        assert not check["passed"]


def test_http_target_uses_all_server_timings_and_reports_roundtrip_separately(benchmark):
    artifact = _measurement_artifact()
    item = artifact["http"]["baseline"]["library"]
    item["latency"]["p95_ms"] = 5000
    assert benchmark.assessment(artifact)["measured_checks_passed"]
    item["server_latency"]["count"] = 3
    assert not benchmark.assessment(artifact)["measured_checks_passed"]


def test_warmup_failures_remain_diagnostic_and_measured_errors_fail(benchmark):
    artifact = _measurement_artifact()
    item = artifact["http"]["baseline"]["library_technical"]
    item["warmup_errors"] = ["RuntimeError: HTTP503:HFAPI005"]
    assessment = benchmark.assessment(artifact)
    assert assessment["measured_checks_passed"]
    warmup = assessment["diagnostics"]["warmup"]["workloads"]["http.baseline.library_technical"]
    assert warmup == {
        "attempts": 2,
        "error_count": 1,
        "errors": ["RuntimeError: HTTP503:HFAPI005"],
    }
    item["error_count"] = 1
    assert not benchmark.assessment(artifact)["measured_checks_passed"]


def test_declared_warmup_attempt_count_is_required(benchmark):
    artifact = _measurement_artifact()
    artifact["http"]["baseline"]["files"]["warmup_requests"] = 1
    assert not benchmark.assessment(artifact)["measured_checks_passed"]


def test_cold_budget_refusals_are_explicit_diagnostics_without_new_latency_target(benchmark):
    artifact = _measurement_artifact()
    failure = {"type": "ReadIndexError", "diagnostic": "HFAPI005: bounded refusal"}
    artifact["advisory_cold"]["cold_query"]["probe"] = {
        "operations": {"library": {"wall_ms": 1003, "error": failure}}
    }
    assessment = benchmark.assessment(artifact)
    assert assessment["measured_checks_passed"]
    cold = assessment["diagnostics"]["cold"]["post_startup_query_outcomes"]
    assert cold["library"] == {
        "wall_ms": 1003,
        "cache_scope": None,
        "outcome": "failed",
        "error": failure,
    }


def test_assessment_requires_both_cold_start_and_post_startup_cold_query(benchmark):
    artifact = _measurement_artifact()
    artifact["advisory_cold"]["kernel_cold_verified"] = True
    artifact["advisory_cold"]["cold_query"]["kernel_cold_verified"] = False
    assert not benchmark.assessment(artifact)["checks"]["owned_kernel_cold"]["passed"]
    assert not benchmark.assessment(artifact)["measured_checks_passed"]


@pytest.mark.parametrize(
    "defect", ["shared_pid", "different_cgroup", "unlimited", "enlarged_defaults"]
)
def test_http_assessment_refuses_invalid_process_or_resource_protocol(benchmark, defect):
    artifact = _measurement_artifact()
    result = artifact["http"]["baseline"]["library"]
    if defect == "shared_pid":
        result["driver_process_id"] = result["server_process_id"]
    elif defect == "different_cgroup":
        result["driver_cgroup"] = result["driver_cgroup"] | {"path": "/different-owned-cgroup"}
    elif defect == "unlimited":
        result["driver_cgroup"] = result["driver_cgroup"] | {"memory.max": "max"}
    else:
        artifact["http"]["normal_server_limits"]["metadata_workers"] = 20
    assert not benchmark.assessment(artifact)["measured_checks_passed"]


def test_http_load_generator_is_independent_and_keeps_source_guards(tmp_path, benchmark):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    with fixture.open() as index:
        service = IndexedQueries(index, fixture.archive_root, 100, 8 * 1024**2)
        page = service.library(CatalogQuery(scope="all", limit=25), ("tag",))
        payload, _ = benchmark._serialized_page(page)
        controller = str(page.observation.controller_id)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args, **_kwargs):
            pass

    scratch = ROOT / ".scratch"
    scratch.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(prefix="http-driver-unit-", dir=scratch) as directory:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            result = benchmark._spawn_http_load(
                {
                    "address": server.server_address[:2],
                    "path": "/api/v2/library",
                    "token": "owned-driver-unit-token-" + "R" * 32,
                    "archive_root": str(fixture.archive_root),
                    "archive_id": ARCHIVE_ID,
                    "generation": 1,
                    "controller_id": controller,
                    "samples": 5,
                    "readers": 2,
                    "warmup": 1,
                    "source_archive": directory,
                }
            )
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
        assert result["error_count"] == 0
        assert result["latency"]["count"] == 5
        assert result["returned_bytes"] == 5 * len(payload)
        assert result["driver_process_id"] != os.getpid()
        assert result["driver_source_denial"]["attempts"] == []
        assert result["driver_cgroup"]["path"] == benchmark.cgroup_facts()["path"]
        assert (Path(directory) / "loaded-sources" / "manifest.json").is_file()


def test_source_denial_rejects_archive_and_hub_access(tmp_path, benchmark):
    source = tmp_path / "absent-source"
    with benchmark.source_denial(source) as facts:
        with pytest.raises(RuntimeError, match="denied archive or Hub"):
            source.stat()
        with pytest.raises(RuntimeError, match="denied archive or Hub"):
            HubClient.of(NO_TOKEN, endpoint="https://huggingface.co")
    assert len(facts["attempts"]) == 2


def test_workspace_is_new_owned_scratch_leaf_only(tmp_path, monkeypatch, benchmark):
    monkeypatch.setattr(benchmark, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="scratch descendant"):
        benchmark.prepare_workspace(str(tmp_path / "elsewhere"))
    workspace = benchmark.prepare_workspace(".scratch/owned")
    assert json.loads((workspace / "benchmark-owner.json").read_text())["schema_version"] == 1
    with pytest.raises(FileExistsError):
        benchmark.prepare_workspace(str(workspace))
    (tmp_path / ".scratch" / "linked").symlink_to(workspace, target_is_directory=True)
    with pytest.raises(ValueError, match="owned directories"):
        benchmark.prepare_workspace(".scratch/linked/child")


def test_help_precedes_runtime_imports_and_workspace_access():
    code = (
        "import importlib.abc,runpy,sys;from pathlib import Path\n"
        "class Refuse(importlib.abc.MetaPathFinder):\n"
        " def find_spec(self,fullname,path=None,target=None):\n"
        "  if fullname.split('.')[0] in "
        "{'hfcache','fastapi','uvicorn','huggingface_hub','sqlite3','dotenv'}:"
        " raise AssertionError('runtime import before help: '+fullname)\n"
        "sys.meta_path.insert(0,Refuse());sys.argv=[sys.argv[1],'--help'];"
        "runpy.run_path(sys.argv[0],run_name='__main__')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(SCRIPT)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert "--repositories" in result.stdout
