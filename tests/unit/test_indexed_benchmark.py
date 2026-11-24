"""Owned scale fixtures preserve immutable evidence and report failed attempts."""

import gc
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import weakref
from contextlib import contextmanager
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any

import pytest

from hfcache.catalog_query_models import CatalogQuery
from hfcache.credentials import NO_TOKEN
from hfcache.hub import HubClient
from hfcache.manifests import RevisionManifest
from hfcache.models import dump
from hfcache.read_database import _HEALTH_SQL, ReadSnapshot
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
from tests.unit.test_server_bootstrap import isolate_logging  # noqa: F401 - autouse fixture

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


def test_completed_service_history_is_sealed_after_actual_importer_exit(
    tmp_path, benchmark, monkeypatch
):
    fixture = create_fixture(tmp_path / "sealed-history", CorpusSpec(8, 34))
    original_importer = benchmark.ImportPressure
    active = 0
    completed = []

    @contextmanager
    def tracked_importer(*args, **kwargs):
        nonlocal active
        active += 1
        try:
            with original_importer(*args, **kwargs) as importer:
                yield importer
        finally:
            active -= 1

    def checkpoint(results):
        assert active == 0
        for row in results.values():
            if "records" not in row:
                continue
            history = row["records"]
            assert not isinstance(history, list)
            assert row["record_storage"]["state"] == "packed"
            assert row["record_storage"]["quiescence_proven"] is True
            assert len(history) == row["completed_samples"] == 2
            snapshot = history.snapshot()
            assert sorted(record["ordinal"] for record in snapshot) == [0, 1]
        completed.append(tuple(results))

    monkeypatch.setattr(benchmark, "ImportPressure", tracked_importer)
    results = benchmark.service_load(
        fixture, samples=2, readers=2, warmup=0, denied=False, checkpoint=checkpoint
    )
    assert len(completed) == 4
    assert all(not results[name]["importer"]["errors"] for name in benchmark.WORKLOAD_NAMES)


def test_completed_records_are_lossless_immutable_and_explicitly_detached(tmp_path, benchmark):
    records: list[dict[str, Any]] = [
        {
            "ordinal": 2,
            "started_ns": 9007199254740993,
            "ended_ns": 9007199254740994,
            "latency_ms": -0.0,
            "bytes": 0,
            "error": "owned failure\n\ud800",
            "facts": {"unicode": "雪\u0000", "nested": [None, True, 1.25e-200, {"x": "y"}]},
        },
        {
            "ordinal": 0,
            "started_ns": 1,
            "ended_ns": 2,
            "latency_ms": 0.125,
            "bytes": 9,
            "facts": {},
            "error": None,
        },
    ]
    original = deepcopy(records)
    history = benchmark._CompletedRecords(records)
    assert len(history) == 2
    assert history.snapshot() == original
    with pytest.raises(TypeError):
        iter(history)
    with pytest.raises(TypeError):
        history[0]
    with pytest.raises(AttributeError):
        history.append({})
    with pytest.raises(AttributeError):
        history._count = 99
    with pytest.raises(AttributeError):
        del history._encoded
    detached = history.snapshot()
    detached[0]["facts"]["nested"].append("detached")
    records[0]["facts"]["nested"].append("old alias")
    assert history.snapshot() == original
    artifact = {
        "records": history,
        "same_history": history,
        "empty": benchmark._CompletedRecords([]),
    }
    expected = {"records": original, "same_history": original, "empty": []}
    benchmark._write_artifact(tmp_path, artifact)
    assert (tmp_path / "results.json").read_text() == json.dumps(
        expected, indent=2, sort_keys=True
    ) + "\n"


def test_completed_history_drops_tracked_record_graph_without_collect_or_policy_change(benchmark):
    class Record(dict):
        pass

    records = [Record(ordinal=i, facts={"nested": [i, None]}, error=None) for i in range(5000)]
    references = [weakref.ref(record) for record in records]
    assert all(gc.is_tracked(record) for record in records)
    enabled, threshold = gc.isenabled(), gc.get_threshold()
    result: dict[str, Any] = {"records": records}
    del records
    benchmark._pack_completed_records(result)
    assert all(reference() is None for reference in references)
    history = result["records"]
    assert len(history) == 5000
    assert isinstance(history._encoded, bytes)
    assert not gc.is_tracked(history._encoded)
    assert gc.isenabled() is enabled
    assert gc.get_threshold() == threshold
    assert history.snapshot()[4999] == {
        "ordinal": 4999,
        "facts": {"nested": [4999, None]},
        "error": None,
    }


def test_artifact_writer_never_decodes_completed_classes(tmp_path, benchmark, monkeypatch):
    artifact = {
        str(i): {"records": benchmark._CompletedRecords([{"ordinal": i, "facts": {}}])}
        for i in range(8)
    }

    def refuse(*_args, **_kwargs):
        message = "artifact writer decoded completed history"
        raise AssertionError(message)

    # These are the two original routes from the default codec to mutable rows.
    with monkeypatch.context() as patch:
        patch.setattr(benchmark._CompletedRecords, "snapshot", refuse)
        patch.setattr(benchmark.json, "loads", refuse)
        benchmark._write_artifact(tmp_path, artifact)
    assert json.loads((tmp_path / "results.json").read_text()) == {
        str(i): {"records": [{"ordinal": i, "facts": {}}]} for i in range(8)
    }


def test_decoder_free_whole_artifact_matches_original_stdlib_bytes(tmp_path, benchmark):
    shared = {"nested": [None, True, False, -0.0, 1.25e-200, "雪\n\ud800\u0000"]}
    records = [
        {"ordinal": 9, "started_ns": 9007199254740993, "facts": shared, "error": None},
        {"ordinal": 0, "ended_ns": 9007199254740995, "facts": shared, "error": "HFAPI005"},
    ]
    history = benchmark._CompletedRecords(records)
    artifact = {
        "configuration": {"samples": 2, "warmup": 20, "readers": 20},
        "service": {
            "baseline": {"files": {"records": history, "error_count": 1}},
            "source_blocked": {"files": {"records": history, "latency": {"p95_ms": 2.5}}},
        },
        "http": {"live_records": records, "empty": benchmark._CompletedRecords([])},
        "aliases": (shared, shared),
        "error": {"code": "HFAPI005", "details": ["original failure", None]},
    }
    expected = (
        json.dumps(artifact, indent=2, sort_keys=True, default=benchmark._completed_records_json)
        + "\n"
    )
    benchmark._write_artifact(tmp_path, artifact)
    actual = (tmp_path / "results.json").read_text()
    assert actual == expected
    assert json.loads(actual) == json.loads(expected)
    assert artifact["service"]["baseline"]["files"]["records"] is history
    assert records[0]["facts"] is records[1]["facts"] is shared


@pytest.mark.parametrize(
    "facts",
    [
        {2: "two", 10: "ten"},
        {2: "numeric", "1": "string"},
        {1: "numeric overwritten", "1": "last value", None: "none", "null": "last null"},
        {"nested": ({2: "two", 10: "ten"}, [None, True, -0.0])},
        {float("nan"): "numeric nan", "NaN": "last nan", "value": float("nan")},
        {True: "true", None: "none", 1.5: "fraction", "deep": {False: "false"}},
    ],
)
def test_completed_marker_preserves_source9_json_roundtrip_semantics(tmp_path, benchmark, facts):
    records = [{"ordinal": 0, "facts": facts, "error": None}]
    # Source9 stores this compact JSON and its final writer normalizes it by
    # decoding before the final sort. In particular, normalized duplicate keys
    # keep the last value; sorting original heterogeneous keys is incorrect.
    source9_records = json.loads(json.dumps(records, separators=(",", ":")))
    history = benchmark._CompletedRecords(records)
    artifact = {"service": {"files": {"records": history}}, "same_history": history}
    expected = (
        json.dumps(
            {"service": {"files": {"records": source9_records}}, "same_history": source9_records},
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    benchmark._write_artifact(tmp_path, artifact)
    actual = (tmp_path / "results.json").read_text()
    assert actual == expected
    assert json.dumps(json.loads(actual), indent=2, sort_keys=True) + "\n" == expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        False,
        "unicode 雪\n\udfff\u0000",
        -0.0,
        10**100,
        float("nan"),
        float("inf"),
        float("-inf"),
        {None: "none"},
        {True: "true", False: "false"},
        {-2: "negative", 0: "zero", 9007199254740993: "large"},
        {-0.0: "zero", 1.5: "fraction"},
        {float("nan"): "nan"},
        {float("inf"): "infinity"},
        ({"tuple": (1, [2, ()], {})},),
    ],
)
def test_decoder_free_writer_preserves_stdlib_scalar_key_tuple_semantics(
    tmp_path, benchmark, value
):
    artifact = {"payload": value}
    expected = json.dumps(artifact, indent=2, sort_keys=True) + "\n"
    benchmark._write_artifact(tmp_path, artifact)
    assert (tmp_path / "results.json").read_text() == expected


@pytest.mark.parametrize(
    "failure", ["unknown", "bad_key", "mixed_keys", "list_cycle", "dict_cycle", "tuple_cycle"]
)
def test_decoder_free_encoding_failure_preserves_prior_artifact(tmp_path, benchmark, failure):
    artifact: dict[str, Any] = {"records": benchmark._CompletedRecords([{"ordinal": 0}])}
    if failure == "unknown":
        artifact["invalid"] = object()
    elif failure == "bad_key":
        artifact["invalid"] = {(1,): "value"}
    elif failure == "mixed_keys":
        artifact["invalid"] = {"a": 1, 2: "b"}
    elif failure == "list_cycle":
        cyclic_list: list[Any] = []
        cyclic_list.append(cyclic_list)
        artifact["invalid"] = cyclic_list
    elif failure == "dict_cycle":
        artifact["invalid"] = artifact
    else:
        bridge: list[Any] = []
        cyclic_tuple = (bridge,)
        bridge.append(cyclic_tuple)
        artifact["invalid"] = cyclic_tuple
    previous = b"prior immutable evidence\n"
    target = tmp_path / "results.json"
    target.write_bytes(previous)
    with pytest.raises((TypeError, ValueError)) as original:
        json.dumps(artifact, indent=2, sort_keys=True, default=benchmark._completed_records_json)
    with pytest.raises(type(original.value)) as candidate:
        benchmark._write_artifact(tmp_path, artifact)
    assert str(candidate.value) == str(original.value)
    assert target.read_bytes() == previous


def test_failed_history_encoding_keeps_original_attempts_and_errors(benchmark):
    records = [{"ordinal": 0, "facts": {"invalid_json": object()}, "error": "original"}]
    result = {"records": records, "error_count": 1}
    with pytest.raises(TypeError):
        benchmark._pack_completed_records(result)
    assert result["records"] is records
    assert result["records"][0]["error"] == "original"
    assert result["error_count"] == 1


def test_completed_history_pack_boundary_and_decoder_free_paused_warmup(
    tmp_path, benchmark, monkeypatch
):
    fixture = create_fixture(tmp_path / "history-boundary", CorpusSpec(8, 34))
    original_importer = benchmark.ImportPressure
    original_pack = benchmark._pack_completed_records
    original_snapshot = benchmark._CompletedRecords.snapshot
    active_importer, active_native = False, False
    packed = []
    decoded = []
    warmup_checks = []

    class Decoded(list):
        pass

    def snapshot(history):
        value = Decoded(original_snapshot(history))
        decoded.append(weakref.ref(value))
        return value

    @contextmanager
    def importer(*args, **kwargs):
        nonlocal active_importer
        active_importer = True
        try:
            with original_importer(*args, **kwargs) as actual:
                yield actual
        finally:
            active_importer = False

    def pack(row):
        assert not active_importer
        assert not active_native
        original_pack(row)
        packed.append(row["records"])

    def checkpoint(results):
        assert not active_native
        if active_importer:
            warmup_checks.append(True)
        benchmark._write_artifact(tmp_path, {"service": results})
        assert all(reference() is None for reference in decoded)

    monkeypatch.setattr(benchmark, "ImportPressure", importer)
    monkeypatch.setattr(benchmark, "_pack_completed_records", pack)
    monkeypatch.setattr(benchmark._CompletedRecords, "snapshot", snapshot)

    with fixture.open() as index:

        class PausedPressure:
            def __init__(self):
                self.index = index
                self.paused = threading.Event()
                self.paused.set()
                self.cas = SimpleNamespace(is_alive=lambda: active_native)

            def check_healthy(self):
                pass

            @contextmanager
            def window(self):
                nonlocal active_native
                assert all(reference() is None for reference in decoded)
                active_native = True
                self.paused.clear()
                try:
                    yield
                finally:
                    active_native = False
                    self.paused.set()

            def window_facts(self, _window):
                return {"new_progress_sql_commits": 0, "cas_commits": 0}

        result = benchmark.service_load(
            fixture,
            samples=2,
            readers=2,
            warmup=1,
            denied=False,
            pressure=PausedPressure(),
            checkpoint=checkpoint,
        )
    assert len(packed) == len(warmup_checks) == 4
    assert decoded == []
    assert all(not result[name]["importer"]["errors"] for name in benchmark.WORKLOAD_NAMES)


@pytest.mark.parametrize("fault", ["importer_alive", "cas_alive", "pause_unconfirmed"])
def test_unproven_drain_keeps_original_completed_records_without_waiting(
    tmp_path, benchmark, monkeypatch, fault
):
    fixture = create_fixture(tmp_path / "unproven-drain", CorpusSpec(8, 34))
    original_importer = benchmark.ImportPressure
    original_operations = benchmark._operations
    monkeypatch.setattr(
        benchmark, "_operations", lambda service: {"files": original_operations(service)["files"]}
    )

    @contextmanager
    def importer(*args, **kwargs):
        with original_importer(*args, **kwargs) as actual:
            yield actual
        if fault == "importer_alive":
            # The real importer drained; expose the same public failed-drain
            # flag without leaving a test thread running or adding a wait.
            actual.thread = SimpleNamespace(is_alive=lambda: True)
            actual.errors.append("bounded importer did not drain")

    monkeypatch.setattr(benchmark, "ImportPressure", importer)
    with fixture.open() as index:

        class Pressure:
            def __init__(self):
                self.index = index
                self.cas = SimpleNamespace(is_alive=lambda: fault == "cas_alive")
                self.paused = threading.Event()
                if fault != "pause_unconfirmed":
                    self.paused.set()

            def check_healthy(self):
                pass

            @contextmanager
            def window(self):
                yield

            def window_facts(self, _window):
                return (
                    {"errors": ["pressure window did not drain"]}
                    if fault != "importer_alive"
                    else {}
                )

        result = benchmark.service_load(
            fixture,
            samples=2,
            readers=2,
            warmup=0,
            denied=False,
            pressure=Pressure(),
        )
    row = result["files"]
    assert isinstance(row["records"], list)
    assert row["record_storage"]["state"] == "retained_unpacked_unproven_drain"
    assert row["record_storage"]["quiescence_proven"] is False
    assert len(row["records"]) == row["completed_samples"] == 2
    assert sorted(record["ordinal"] for record in row["records"]) == [0, 1]
    if fault == "importer_alive":
        assert row["importer"]["errors"] == ["bounded importer did not drain"]
    else:
        assert row["authority_pressure"]["errors"] == ["pressure window did not drain"]


def test_completed_storage_metadata_does_not_change_any_existing_measurement(benchmark):
    result = benchmark.concurrent_measure(
        lambda: (b"body", {"sql_statements": 1, "cache_hit": True}),
        samples=5,
        readers=2,
        warmup=1,
    )
    original = deepcopy(result)
    importer = SimpleNamespace(thread=SimpleNamespace(is_alive=lambda: False))
    benchmark._complete_record_history(result, importer, None)
    metadata = result["record_storage"]
    assert metadata == {
        "policy": "immutable_completed_json_bytes_v1",
        "state": "packed",
        "boundary": "final_class_checkpoint_after_context_exit",
        "quiescence_proven": True,
        "encoded_bytes": len(result["records"]._encoded),
    }
    expected = original | {"record_storage": metadata}
    assert json.dumps(
        result, indent=2, sort_keys=True, default=benchmark._completed_records_json
    ) == json.dumps(expected, indent=2, sort_keys=True)


def test_early_trace_retains_the_fixed_health_statement_and_its_plan(tmp_path, benchmark):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 34))
    result = benchmark.early_measure(fixture)
    for row in result["operations"].values():
        assert "error" not in row
        assert len(row["statements"]) == row["sql_statements"]
        health = row["statements"][0]
        assert health["sql"] == _HEALTH_SQL
        assert health["parameters"] == ()
        assert health["rows"] == 1
        assert health["elapsed_ms"] >= 0
        assert health["explain_query_plan"]
        assert "explain_error" not in health


@pytest.mark.parametrize(
    "arguments",
    [
        ["--workload-samples", "detail"],
        ["--workload-samples", "detail=7=8"],
        ["--workload-samples", "unknown=7"],
        ["--workload-samples", "detail=7", "--workload-samples", "detail=8"],
        ["--workload-samples", "detail=1.5"],
        ["--workload-samples", "detail=+7"],
        ["--workload-samples", "detail=0"],
        ["--workload-samples", "detail=100001"],
        ["--authority-pressure", "--samples", "6000", "--workload-samples", "files=5999"],
        ["--authority-pressure", "--samples", "1000", "--workload-samples", "files=6000"],
    ],
)
def test_workload_sample_rejection_precedes_workspace_and_runtime(
    benchmark, monkeypatch, arguments
):
    touched = []

    def refuse(*_args, **_kwargs):
        touched.append(True)
        message = "invalid counts reached workspace or runtime"
        raise AssertionError(message)

    for name in ("prepare_workspace", "_repository_imports", "_seed_fixture"):
        monkeypatch.setattr(benchmark, name, refuse)
    with pytest.raises(SystemExit) as failure:
        benchmark.main(arguments)
    assert failure.value.code == 2
    assert touched == []


def test_every_effective_native_count_can_override_a_low_unused_fallback(benchmark, monkeypatch):
    def stop_before_mutation(_workspace):
        message = "resolved before workspace mutation"
        raise RuntimeError(message)

    monkeypatch.setattr(benchmark, "prepare_workspace", stop_before_mutation)
    arguments = ["--authority-pressure", "--samples", "1"]
    for name in benchmark.WORKLOAD_NAMES:
        arguments.extend(("--workload-samples", name + "=6000"))
    with pytest.raises(RuntimeError, match="resolved before workspace"):
        benchmark.main(arguments)


def test_declared_workload_counts_use_fallback_and_copy_programmatic_overrides(benchmark):
    expected = {"library": 7, "library_technical": 7, "detail": 11, "files": 13}
    assert benchmark._resolve_sample_counts(7, ["detail=11", "files=13"]) == expected
    overrides = {"detail": 11, "files": 13}
    counts = benchmark._workload_sample_counts(7, overrides)
    overrides["detail"] = 99
    assert counts == expected


@pytest.mark.parametrize("boundary", ["service", "http"])
@pytest.mark.parametrize(
    "overrides",
    [
        ["detail"],
        ["detail=7=8"],
        ["unknown=7"],
        ["detail=7", "detail=8"],
        ["detail=1.5"],
        ["detail=+7"],
        ["detail=0"],
        ["detail=100001"],
        ["detail=\uff16\uff10\uff10\uff10"],
    ],
)
def test_boundary_count_rejection_precedes_workspace_and_runtime(
    benchmark, monkeypatch, boundary, overrides
):
    touched = []

    def refuse(*_args, **_kwargs):
        touched.append(True)
        message = "invalid boundary counts reached workspace or runtime"
        raise AssertionError(message)

    for name in ("prepare_workspace", "_repository_imports", "_seed_fixture"):
        monkeypatch.setattr(benchmark, name, refuse)
    arguments = []
    for override in overrides:
        arguments.extend((f"--{boundary}-workload-samples", override))
    with pytest.raises(SystemExit) as failure:
        benchmark.main(arguments)
    assert failure.value.code == 2
    assert touched == []


@pytest.mark.parametrize("boundary", ["service", "http"])
def test_boundary_native_floor_rejection_precedes_workspace(benchmark, monkeypatch, boundary):
    def refuse(*_args, **_kwargs):
        message = "invalid native boundary floor reached workspace"
        raise AssertionError(message)

    monkeypatch.setattr(benchmark, "prepare_workspace", refuse)
    with pytest.raises(SystemExit) as failure:
        benchmark.main(
            [
                "--authority-pressure",
                "--samples",
                "6000",
                f"--{boundary}-workload-samples",
                "detail=5999",
            ]
        )
    assert failure.value.code == 2


def test_effective_boundary_maps_override_unused_low_fallback_before_workspace(
    benchmark, monkeypatch
):
    def stop_before_mutation(_workspace):
        message = "both resolved before workspace mutation"
        raise RuntimeError(message)

    monkeypatch.setattr(benchmark, "prepare_workspace", stop_before_mutation)
    arguments = ["--authority-pressure", "--samples", "1"]
    for boundary in benchmark.BOUNDARY_NAMES:
        for name in benchmark.WORKLOAD_NAMES:
            arguments.extend((f"--{boundary}-workload-samples", name + "=6000"))
    with pytest.raises(RuntimeError, match="both resolved before workspace"):
        benchmark.main(arguments)


def test_boundary_overrides_copy_common_geometry_and_leave_other_boundary_independent(benchmark):
    common, counts = benchmark._resolve_boundary_sample_counts(
        5, ["library=7", "detail=9"], ["detail=11", "files=13"], ["library=17", "detail=19"]
    )
    assert common == {"library": 7, "library_technical": 5, "detail": 9, "files": 5}
    assert counts == {
        "service": {"library": 7, "library_technical": 5, "detail": 11, "files": 13},
        "http": {"library": 17, "library_technical": 5, "detail": 19, "files": 5},
    }
    common["detail"] = 99
    counts["http"]["files"] = 99
    assert counts["service"]["detail"] == 11
    assert counts["service"]["files"] == 13


def test_main_records_and_routes_both_complete_boundary_maps(tmp_path, benchmark, monkeypatch):
    calls = []
    artifacts = []
    settings = SimpleNamespace(query_timeout_ms=1000, model_dump=lambda **_kwargs: {})
    fixture = SimpleNamespace(settings=lambda: settings, facts={"counts": {}})

    def service(_fixture, **options):
        calls.append(("service", options["denied"], options["sample_counts"].copy()))
        return {}

    def http(_fixture, **options):
        calls.append(("http", None, options["sample_counts"].copy()))
        return {}

    replacements = {
        "prepare_workspace": lambda _value: tmp_path,
        "_repository_imports": lambda: None,
        "_seed_fixture": lambda _workspace, _args: (fixture, {"cgroup_before_seed": {}}),
        "_source_facts": dict,
        "cgroup_facts": dict,
        "early_measure": lambda _fixture: {"operations": {}},
        "advisory_cold": lambda _fixture: {},
        "_archive_sources": lambda *_args: None,
        "_write_artifact": lambda _workspace, value: artifacts.append(deepcopy(value)),
        "assessment": lambda _artifact: {"measured_checks_passed": True},
        "service_load": service,
        "api_load": http,
    }
    for name, replacement in replacements.items():
        monkeypatch.setattr(benchmark, name, replacement)
    assert (
        benchmark.main(
            [
                "--samples",
                "5",
                "--workload-samples",
                "detail=9",
                "--service-workload-samples",
                "detail=11",
                "--http-workload-samples",
                "detail=13",
            ]
        )
        == 0
    )
    configuration = artifacts[-1]["configuration"]
    common = dict.fromkeys(benchmark.WORKLOAD_NAMES, 5) | {"detail": 9}
    service_counts, http_counts = common | {"detail": 11}, common | {"detail": 13}
    assert configuration["samples_per_class"] == 5
    assert configuration["samples_by_workload"] == common
    assert configuration["samples_by_boundary"] == {"service": service_counts, "http": http_counts}
    assert configuration["requested_workload_samples"] == ["detail=9"]
    assert configuration["requested_service_workload_samples"] == ["detail=11"]
    assert configuration["requested_http_workload_samples"] == ["detail=13"]
    assert calls == [
        ("service", False, service_counts),
        ("service", True, service_counts),
        ("http", None, http_counts),
    ]


@pytest.mark.parametrize("boundary", ["service", "http"])
def test_real_boundaries_keep_declared_mixed_counts_in_both_source_phases(
    tmp_path, monkeypatch, benchmark, boundary
):
    workspace = benchmark.prepare_workspace(None) if boundary == "http" else tmp_path
    if boundary == "http":
        (tmp_path / "benchmark-workspace.txt").write_text(str(workspace) + "\n")
    fixture = create_fixture(workspace / "corpus", CorpusSpec(8, 2))
    original = type(fixture).settings
    monkeypatch.setattr(
        type(fixture),
        "settings",
        lambda value: original(value).model_copy(update={"collection_timeout_seconds": 1}),
    )
    _common, maps = benchmark._resolve_boundary_sample_counts(
        4,
        ["library=7", "library_technical=9", "detail=11", "files=13"],
        [],
        ["library=17", "library_technical=19", "detail=23", "files=29"],
    )
    counts = maps[boundary]
    options = {"samples": 4, "sample_counts": counts, "readers": 2, "warmup": 1}
    if boundary == "http":
        results = benchmark.api_load(fixture, **options)
    else:
        results = {
            phase: benchmark.service_load(fixture, denied=phase == "source_blocked", **options)
            for phase in ("baseline", "source_blocked")
        }
    # Preserve both completed phases before a single failed assertion ends the process.
    benchmark._write_artifact(tmp_path, {boundary: results})
    for phase in ("baseline", "source_blocked"):
        for name, count in counts.items():
            row = results[phase][name]
            assert row["requested_samples"] == row["completed_samples"] == count
            assert row["latency"]["count"] == len(row["records"]) == count
            assert sorted(item["ordinal"] for item in row["records"].snapshot()) == list(
                range(count)
            )
            assert row["error_count"] == 0, (phase, name, row["errors"], tmp_path / "results.json")
            if boundary == "http":
                assert row["server_latency"]["count"] == count
                assert row["driver_source_denial"]["attempts"] == []
        if boundary == "service":
            assert results[phase]["source_denial"]["attempts"] == []
    if boundary == "http":
        assert results["source_control"]["source_denial"]["attempts"] == []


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


def test_declared_warmup_merge_keeps_every_measured_attempt_and_error(benchmark):
    def warm_failure():
        message = "owned warmup failure"
        raise RuntimeError(message)

    warmed = benchmark.concurrent_measure(warm_failure, samples=0, readers=2, warmup=2)
    measured = benchmark.concurrent_measure(warm_failure, samples=5, readers=2, warmup=0)
    records = measured["records"]
    window = measured["measured_window"].copy()
    result = benchmark._with_declared_warmup(measured, warmed)
    assert result["records"] is records
    assert result["measured_window"] == window
    assert result["completed_samples"] == result["error_count"] == 5
    assert result["warmup_requests"] == 2
    assert len(result["warmup_errors"]) == 2
    assert result["warmup_window"]["ended_ns"] <= window["started_ns"]
    assert result["declared_warmup"]["completed_samples"] == 0
    assert result["warmup_cpu_user_seconds"] >= 0
    with pytest.raises(ValueError, match="no measured requests"):
        benchmark._with_declared_warmup(result, measured)


def test_completed_http_warmup_is_checkpointed_before_producer_entry_failure(
    tmp_path, monkeypatch, benchmark
):
    warmed = benchmark.concurrent_measure(lambda: (b"ok", {}), samples=0, readers=2, warmup=2)
    warmed["warmup_errors"] = ["RuntimeError: retained final warmup failure"]
    monkeypatch.setattr(benchmark, "_spawn_http_load", lambda *_args, **_kwargs: warmed)

    class Pressure:
        def check_healthy(self):
            pass

        @contextmanager
        def window(self):
            message = "producer failed before measurement"
            raise RuntimeError(message)
            yield  # pragma: no cover - contextmanager entry fails

    retained = []
    with pytest.raises(RuntimeError, match="before measurement"):
        benchmark._native_http_measure(
            {"source_archive": str(tmp_path), "samples": 5},
            Pressure(),
            warmup_checkpoint=retained.append,
        )
    assert retained == [warmed]
    assert retained[0]["warmup_requests"] == 2
    assert retained[0]["warmup_errors"] == ["RuntimeError: retained final warmup failure"]
    assert retained[0]["completed_samples"] == 0


@pytest.mark.parametrize("complete_before_failure", [0, 5])
def test_native_health_guard_retains_only_actual_partial_read_records(
    benchmark, complete_before_failure
):
    lock = threading.Lock()
    actual_calls = 0

    def healthy():
        with lock:
            if actual_calls >= complete_before_failure:
                message = "owned producer has stopped"
                raise RuntimeError(message)

    def operation():
        nonlocal actual_calls
        with lock:
            actual_calls += 1
        return b"actual", {}

    result = benchmark.concurrent_measure(
        operation, samples=6000, readers=20, warmup=0, check_healthy=healthy
    )
    assert result["aborted"]
    assert result["completed_samples"] == result["latency"]["count"] == actual_calls
    assert complete_before_failure <= actual_calls < 6000
    assert result["requested_samples"] == 6000
    assert len(result["records"]) == actual_calls
    assert result["returned_bytes"] == actual_calls * len(b"actual")
    assert result["abort_reason"]
    assert result["run_window"]["started_ns"] <= result["warmup_window"]["started_ns"]
    assert result["warmup_window"]["ended_ns"] <= result["measured_window"]["started_ns"]
    assert result["abort_window"]["ended_ns"] == result["run_window"]["ended_ns"]
    if actual_calls == 0:
        assert result["measured_window"]["started_ns"] == result["measured_window"]["ended_ns"]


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


def _artifact_with_workload_counts(counts):
    artifact = _measurement_artifact()
    artifact["configuration"]["samples_by_workload"] = counts.copy()
    for boundary in ("service", "http"):
        for phase in ("baseline", "source_blocked"):
            for name, count in counts.items():
                row = artifact[boundary][phase][name]
                row["requested_samples"] = row["completed_samples"] = count
                row["latency"]["count"] = row["server_latency"]["count"] = count
    return artifact


def _artifact_with_boundary_counts(maps):
    artifact = _artifact_with_workload_counts(dict.fromkeys(maps["service"], 4))
    artifact["configuration"]["samples_by_boundary"] = deepcopy(maps)
    for boundary, counts in maps.items():
        for phase in ("baseline", "source_blocked"):
            for name, count in counts.items():
                row = artifact[boundary][phase][name]
                row["requested_samples"] = row["completed_samples"] = count
                row["latency"]["count"] = row["server_latency"]["count"] = count
    return artifact


def _different_boundary_counts(benchmark):
    return {
        "service": {"library": 7, "library_technical": 9, "detail": 11, "files": 13},
        "http": dict.fromkeys(benchmark.WORKLOAD_NAMES, 5),
    }


def test_distinct_boundary_maps_and_both_legacy_result_shapes_remain_qualified(benchmark):
    maps = _different_boundary_counts(benchmark)
    artifact = _artifact_with_boundary_counts(maps)
    assert benchmark.assessment(artifact)["measured_checks_passed"]
    for boundary, counts in maps.items():
        for name, count in counts.items():
            assert (
                benchmark._configured_samples(artifact["configuration"], name, boundary=boundary)
                == count
            )
    assert benchmark.assessment(_measurement_artifact())["measured_checks_passed"]
    assert benchmark.assessment(_artifact_with_workload_counts(maps["service"]))[
        "measured_checks_passed"
    ]


@pytest.mark.parametrize(
    ("boundary", "field"),
    [
        ("service", "latency"),
        ("service", "requested_samples"),
        ("service", "completed_samples"),
        ("http", "latency"),
        ("http", "server_latency"),
        ("http", "requested_samples"),
        ("http", "completed_samples"),
    ],
)
@pytest.mark.parametrize("phase", ["baseline", "source_blocked"])
def test_boundary_count_mismatch_never_uses_common_or_scalar_fallback(
    benchmark, boundary, phase, field
):
    artifact = _artifact_with_boundary_counts(_different_boundary_counts(benchmark))
    row = artifact[boundary][phase]["files"]
    if field in {"latency", "server_latency"}:
        row[field]["count"] = 4
    else:
        row[field] = 4
    assert not benchmark.assessment(artifact)["measured_checks_passed"]


@pytest.mark.parametrize("boundary", ["service", "http"])
@pytest.mark.parametrize("field", ["requested_samples", "completed_samples"])
def test_boundary_maps_require_explicit_request_and_completion_counts(benchmark, boundary, field):
    artifact = _artifact_with_boundary_counts(_different_boundary_counts(benchmark))
    artifact["configuration"].pop("samples_by_workload")
    artifact[boundary]["baseline"]["detail"].pop(field)
    assert not benchmark.assessment(artifact)["measured_checks_passed"]


@pytest.mark.parametrize(
    "defect",
    [
        "null",
        "list",
        "missing_boundary",
        "unknown_boundary",
        "missing_workload",
        "unknown_workload",
        "bool",
        "zero",
        "large",
        "string",
        "float",
    ],
)
def test_present_malformed_boundary_map_fails_even_when_common_and_scalar_match(benchmark, defect):
    artifact = _artifact_with_workload_counts(dict.fromkeys(benchmark.WORKLOAD_NAMES, 4))
    maps: dict[str, Any] = {
        name: dict.fromkeys(benchmark.WORKLOAD_NAMES, 4) for name in benchmark.BOUNDARY_NAMES
    }
    if defect == "null":
        value = None
    elif defect == "list":
        value = []
    else:
        value = maps
        if defect == "missing_boundary":
            maps.pop("http")
        elif defect == "unknown_boundary":
            maps["unknown"] = maps["http"].copy()
        elif defect == "missing_workload":
            maps["http"].pop("detail")
        elif defect == "unknown_workload":
            maps["http"]["unknown"] = 4
        else:
            maps["http"]["detail"] = {
                "bool": True,
                "zero": 0,
                "large": 100001,
                "string": "4",
                "float": 4.0,
            }[defect]
    artifact["configuration"]["samples_by_boundary"] = value
    result = benchmark.assessment(artifact)
    assert not result["measured_checks_passed"]
    assert not result["full_scale_measured"]
    assert (
        benchmark._configured_samples(artifact["configuration"], "library", boundary="service")
        is None
    )


def test_invalid_present_common_map_cannot_hide_behind_valid_boundary_maps(benchmark):
    artifact = _artifact_with_boundary_counts(_different_boundary_counts(benchmark))
    artifact["configuration"]["samples_by_workload"] = None
    assert not benchmark.assessment(artifact)["measured_checks_passed"]


@pytest.mark.parametrize("boundary", ["service", "http"])
@pytest.mark.parametrize("workload", ["library", "library_technical", "detail", "files"])
def test_scale_and_pressure_floors_check_each_boundary_effective_count(
    benchmark, boundary, workload
):
    maps = {
        name: dict.fromkeys(benchmark.WORKLOAD_NAMES, 6000) for name in benchmark.BOUNDARY_NAMES
    }
    maps["service"]["detail"] = 100000
    artifact = _artifact_with_boundary_counts(maps)
    artifact["configuration"].update(samples_per_class=1, readers=20, authority_pressure=True)
    artifact["configuration"]["samples_by_workload"] = dict.fromkeys(benchmark.WORKLOAD_NAMES, 1)
    artifact["corpus"]["counts"] = {"repositories": 10000, "manifest_files": 1000000}
    for name in benchmark.BOUNDARY_NAMES:
        for phase in ("baseline", "source_blocked"):
            for row in artifact[name][phase].values():
                if "latency" in row:
                    row["readers"] = row["started_worker_threads"] = row[
                        "maximum_simultaneous_calls"
                    ] = 20
    result = benchmark.assessment(artifact)
    assert result["full_scale_measured"]
    assert result["checks"]["native_pressure_sample_floor"]["passed"]
    for count in (5999, 999):
        artifact["configuration"]["samples_by_boundary"][boundary][workload] = count
        for phase in ("baseline", "source_blocked"):
            row = artifact[boundary][phase][workload]
            row["requested_samples"] = row["completed_samples"] = count
            row["latency"]["count"] = row["server_latency"]["count"] = count
        result = benchmark.assessment(artifact)
        assert not result["checks"]["native_pressure_sample_floor"]["passed"]
        assert result["full_scale_measured"] == (count >= 1000)


def test_effective_workload_map_and_legacy_scalar_artifacts_are_both_qualified(benchmark):
    assert benchmark.assessment(_measurement_artifact())["measured_checks_passed"]
    counts = {"library": 7, "library_technical": 9, "detail": 11, "files": 13}
    artifact = _artifact_with_workload_counts(counts)
    assert benchmark.assessment(artifact)["measured_checks_passed"]
    assert artifact["configuration"]["samples_per_class"] == 4


@pytest.mark.parametrize(
    ("boundary", "field"),
    [
        ("service", "latency"),
        ("service", "requested_samples"),
        ("service", "completed_samples"),
        ("http", "latency"),
        ("http", "server_latency"),
        ("http", "requested_samples"),
        ("http", "completed_samples"),
    ],
)
def test_workload_count_mismatch_cannot_use_the_scalar_fallback(benchmark, boundary, field):
    counts = {"library": 7, "library_technical": 9, "detail": 11, "files": 13}
    artifact = _artifact_with_workload_counts(counts)
    row = artifact[boundary]["source_blocked"]["files"]
    if field in {"latency", "server_latency"}:
        row[field]["count"] = 4
    else:
        row[field] = 4
    assert not benchmark.assessment(artifact)["measured_checks_passed"]


@pytest.mark.parametrize("boundary", ["service", "http"])
@pytest.mark.parametrize("field", ["requested_samples", "completed_samples"])
def test_new_workload_maps_require_explicit_recorded_sample_counts(benchmark, boundary, field):
    counts = {"library": 7, "library_technical": 9, "detail": 11, "files": 13}
    artifact = _artifact_with_workload_counts(counts)
    artifact[boundary]["baseline"]["files"].pop(field)
    assert not benchmark.assessment(artifact)["measured_checks_passed"]


@pytest.mark.parametrize("defect", ["missing", "unknown", "bool", "zero", "large", "null"])
def test_present_malformed_workload_map_never_falls_back_to_scalar(benchmark, defect):
    artifact = _measurement_artifact()
    counts = dict.fromkeys(benchmark.WORKLOAD_NAMES, 4)
    if defect == "missing":
        counts.pop("detail")
    elif defect == "unknown":
        counts["unknown"] = 4
    elif defect == "bool":
        counts["detail"] = True
    elif defect == "zero":
        counts["detail"] = 0
    elif defect == "large":
        counts["detail"] = 100001
    artifact["configuration"]["samples_by_workload"] = None if defect == "null" else counts
    result = benchmark.assessment(artifact)
    assert not result["measured_checks_passed"]
    assert not result["full_scale_measured"]


@pytest.mark.parametrize("workload", ["library", "library_technical", "detail", "files"])
def test_scale_and_native_floors_check_every_effective_workload(benchmark, workload):
    counts = dict.fromkeys(benchmark.WORKLOAD_NAMES, 6000)
    artifact = _artifact_with_workload_counts(counts)
    artifact["configuration"].update(samples_per_class=1, readers=20, authority_pressure=True)
    artifact["corpus"]["counts"] = {"repositories": 10000, "manifest_files": 1000000}
    for boundary in ("service", "http"):
        for phase in ("baseline", "source_blocked"):
            for name in benchmark.WORKLOAD_NAMES:
                row = artifact[boundary][phase][name]
                row["readers"] = row["started_worker_threads"] = 20
                row["maximum_simultaneous_calls"] = 20
    result = benchmark.assessment(artifact)
    assert result["full_scale_measured"]
    assert result["checks"]["native_pressure_sample_floor"]["passed"]
    for count in (5999, 999):
        artifact["configuration"]["samples_by_workload"][workload] = count
        for boundary in ("service", "http"):
            for phase in ("baseline", "source_blocked"):
                row = artifact[boundary][phase][workload]
                row["requested_samples"] = row["completed_samples"] = count
                row["latency"]["count"] = row["server_latency"]["count"] = count
        result = benchmark.assessment(artifact)
        assert not result["checks"]["native_pressure_sample_floor"]["passed"]
        assert result["full_scale_measured"] == (count >= 1000)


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


@pytest.mark.parametrize("fatal", [False, True])
@pytest.mark.parametrize("phase", ["baseline", "source_blocked"])
@pytest.mark.parametrize("boundary", ["service", "http"])
@pytest.mark.parametrize("stage", ["warmup", "missing", "source_health", "importer", "timing"])
def test_full_scale_warmup_only_checkpoint_is_reported_as_incomplete(
    benchmark, boundary, phase, fatal, stage
):
    artifact = _measurement_artifact()
    artifact["corpus"]["counts"] = {"repositories": 10000, "manifest_files": 1000000}
    artifact["configuration"].update(samples_per_class=10000, readers=20)
    for selected in ("service", "http"):
        for source_phase in ("baseline", "source_blocked"):
            for row in artifact[selected][source_phase].values():
                if "latency" in row:
                    row["latency"]["count"] = row["server_latency"]["count"] = 10000
                    row["readers"] = row["started_worker_threads"] = 20
                    row["maximum_simultaneous_calls"] = 20
    complete = benchmark.assessment(artifact)
    assert complete["full_scale_measured"]
    assert complete["measured_checks_passed"]
    row = artifact[boundary][phase]["library"]
    row["warmup_errors"] = ["RuntimeError: retained warmup failure"]
    if stage == "warmup":
        artifact[boundary][phase]["library"] = {
            "stage": "warmup_completed_before_native_measurement",
            "declared_warmup": {
                "warmup_requests": 2,
                "warmup_errors": row["warmup_errors"],
                "completed_samples": 0,
            },
        }
    elif stage == "missing":
        artifact[boundary][phase].pop("library")
    else:
        field = (
            ("server_latency" if boundary == "http" else "latency") if stage == "timing" else stage
        )
        row.pop(field)
    if fatal:
        artifact["fatal_error"] = {"type": "RuntimeError", "diagnostic": "producer stopped"}
    result = benchmark.assessment(artifact)
    assert not result["full_scale_measured"]
    assert not result["measured_checks_passed"]
    key = f"{boundary}.{phase}.library"
    assert not result["checks"][key]["passed"]
    assert result["diagnostics"]["warmup"]["workloads"][key] == {
        "attempts": 0 if stage == "missing" else 2,
        "error_count": 0 if stage == "missing" else 1,
        "errors": [] if stage == "missing" else ["RuntimeError: retained warmup failure"],
    }


def test_http_target_uses_all_server_timings_and_reports_roundtrip_separately(benchmark):
    artifact = _measurement_artifact()
    item = artifact["http"]["baseline"]["library"]
    item["latency"]["p95_ms"] = 5000
    assert benchmark.assessment(artifact)["measured_checks_passed"]
    item["server_latency"]["count"] = 3
    assert not benchmark.assessment(artifact)["measured_checks_passed"]


@pytest.mark.parametrize(
    "defect", ["denial", "missing_pid", "cgroup", "unlimited", "warm_write", "overlap", "abort"]
)
def test_declared_http_warmup_requires_its_own_boundary_evidence(benchmark, defect):
    artifact = _measurement_artifact()
    row = artifact["http"]["baseline"]["library"]
    group = row["server_cgroup"]
    row.update(
        warmup_order="after_native_ready_before_progress_and_CAS",
        measured_window={"started_ns": 30, "ended_ns": 50},
        warmup_authority_pressure={"new_progress_sql_commits": 0, "cas_commits": 0},
        declared_warmup={
            "requested_samples": 0,
            "completed_samples": 0,
            "requested_warmup": 2,
            "warmup_requests": 2,
            "aborted": False,
            "warmup_window": {"started_ns": 10, "ended_ns": 20},
            "driver_warmup_only": True,
            "driver_source_denial": {"enabled": True, "attempts": []},
            "driver_process_id": 30,
            "server_process_id": row["server_process_id"],
            "driver_cgroup": group.copy(),
            "server_cgroup": group.copy(),
        },
    )
    assert benchmark._declared_warmup_valid(row, artifact["configuration"], "http")
    warm = row["declared_warmup"]
    if defect == "denial":
        warm["driver_source_denial"]["attempts"] = ["caught forbidden access"]
    elif defect == "missing_pid":
        warm.pop("driver_process_id")
    elif defect == "cgroup":
        warm["server_cgroup"]["path"] = "/wrong"
    elif defect == "unlimited":
        warm["driver_cgroup"]["memory.max"] = "max"
    elif defect == "warm_write":
        row["warmup_authority_pressure"]["cas_commits"] = 1
    elif defect == "overlap":
        warm["warmup_window"]["ended_ns"] = 31
    else:
        warm["aborted"] = True
    assert not benchmark._declared_warmup_valid(row, artifact["configuration"], "http")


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


def test_opt_in_native_pressure_requires_actual_commit_and_lifecycle_evidence(benchmark):
    artifact = _measurement_artifact()
    assert benchmark.assessment(artifact)["measured_checks_passed"]
    artifact["configuration"]["authority_pressure"] = True
    checks = benchmark.assessment(artifact)["checks"]
    assert not checks["service.baseline.library.native_pressure"]["passed"]
    assert not checks["http.native_lifecycle"]["passed"]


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


@pytest.mark.parametrize("abort", [False, True])
@pytest.mark.parametrize("warmup_only", [False, True])
def test_http_load_generator_is_independent_and_keeps_source_guards(
    tmp_path, benchmark, abort, warmup_only
):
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

            def healthy():
                if abort:
                    message = "owned native producer stopped"
                    raise RuntimeError(message)

            result = benchmark._spawn_http_load(
                {
                    "address": server.server_address[:2],
                    "path": "/api/v2/library",
                    "token": "owned-driver-unit-token-" + "R" * 32,
                    "archive_root": str(fixture.archive_root),
                    "archive_id": ARCHIVE_ID,
                    "generation": 1,
                    "controller_id": controller,
                    "samples": 0 if warmup_only else 5,
                    "readers": 2,
                    "warmup": 1,
                    "warmup_only": warmup_only,
                    "source_archive": directory,
                    "abort_marker": str(Path(directory) / "abort-pressure"),
                },
                check_healthy=healthy,
            )
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
        assert result["error_count"] == 0
        count = 0 if abort or warmup_only else 5
        assert result["latency"]["count"] == count
        assert result["returned_bytes"] == count * len(payload)
        assert result["aborted"] == abort
        assert result["completed_samples"] == count
        assert result["requested_samples"] == (0 if warmup_only else 5)
        assert result["driver_warmup_only"] is warmup_only
        assert result["warmup_requests"] == (0 if abort else 1)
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


def test_http_abort_capability_cannot_target_an_owned_database_file(benchmark):
    scratch = ROOT / ".scratch"
    scratch.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(prefix="abort-leaf-", dir=scratch) as directory:
        database = Path(directory) / "read-index.sqlite"
        database.write_bytes(b"owned unchanged database evidence")
        with pytest.raises(ValueError, match="new fixed owned leaf"):
            benchmark._spawn_http_load(
                {
                    "samples": 1,
                    "readers": 1,
                    "warmup": 0,
                    "source_archive": directory,
                    "abort_marker": str(database),
                },
                check_healthy=lambda: None,
            )
        assert database.read_bytes() == b"owned unchanged database evidence"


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
    assert "--workload-samples" in result.stdout
    assert "--service-workload-samples" in result.stdout
    assert "--http-workload-samples" in result.stdout
