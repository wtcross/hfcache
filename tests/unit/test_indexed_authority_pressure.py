"""Real native progress/CAS writes overlap SQL reads without archive access (INV-024/025)."""

import hashlib
import importlib.util
import json
import subprocess
import sys
import time
from contextlib import ExitStack
from functools import partial
from pathlib import Path

import pytest

from hfcache.catalog_query_models import CatalogQuery
from hfcache.services.indexed_queries import IndexedQueries
from tests.indexed_authority_pressure import PressureOptions, pressure_checks, pressure_owner
from tests.indexed_benchmark_fixture import CorpusSpec, create_fixture
from tests.unit.test_server_bootstrap import isolate_logging  # noqa: F401 - autouse fixture


@pytest.fixture
def benchmark():
    path = Path(__file__).parents[2] / "scripts/benchmark-indexed-reads.py"
    spec = importlib.util.spec_from_file_location("native_benchmark_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _assert_empty_pressure_window(facts):
    assert facts["measured_overlap_seconds"] == 0
    assert facts["new_progress_sql_commits"] == facts["progress_acks"] == facts["cas_commits"] == 0


def test_actual_ipc_progress_and_cas_share_read_owner_and_preserve_partial_truth(
    tmp_path, benchmark
):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    options = PressureOptions(progress_interval=0.002, cas_interval=0.002)
    with pressure_owner(fixture, readers=20, options=options) as pressure:
        service = IndexedQueries(pressure.index, fixture.archive_root, 100, 8 * 1024**2)
        with benchmark.source_denial(fixture.archive_root) as denial, pressure.window():
            measured = benchmark.concurrent_measure(
                lambda: benchmark._serialized_page(
                    service.library(CatalogQuery(scope="all", limit=25), ("tag",))
                ),
                samples=1200,
                readers=4,
                warmup=2,
            )
        facts = pressure.window_facts(measured["measured_window"])
        assert measured["error_count"] == 0
        assert denial["attempts"] == []
        assert facts["new_progress_sql_commits"] >= 3
        assert facts["cas_commits"] >= 3
        assert pressure_checks(facts, minimum_seconds=0, minimum_progress=3, minimum_cas=3)
        assert (
            len({row["message_id"] for row in facts["native_commits"]})
            == facts["new_progress_sql_commits"]
        )
        pressure.close()
        final = pressure.facts()
        assert final["closed"]
        assert final["producer_exit_code"] == 0
        assert final["native_progress_rows"] == final["observed_new_progress_commits"]
        assert final["cas_commits"] == final["resource_version_delta"] == final["audit_delta"]
        assert final["frozen_intent_unchanged"]
        assert final["actual_owned_byte_proof"]
        assert final["no_invented_terminal_outcome"]
        assert final["state"] == "needs_attention"
        ready = next(row for row in final["events"] if row["kind"] == "ready")
        assert ready["forbidden_modules"] == []
        assert all(str(fixture.directory) not in value for value in ready["initial_fds"].values())
        assert "HF_TOKEN" not in ready["environment_keys"]
        bootstrap = (pressure.owned / "producer.json").read_text()
        assert str(fixture.directory) not in bootstrap
        assert str(pressure.index.path) not in bootstrap
        assert "denied" not in json.loads(bootstrap)
        assert pressure.index.metrics()["active_readers"] == 0
        (tmp_path / "measured-native-result.json").write_text(
            json.dumps({"measurement": measured, "pressure": facts, "lifecycle": final}, indent=2)
            + "\n"
        )


def test_real_http_load_borrows_same_native_owner_and_keeps_source_denial(
    tmp_path, monkeypatch, benchmark
):
    workspace = benchmark.prepare_workspace(None)
    (tmp_path / "benchmark-workspace.txt").write_text(str(workspace) + "\n")
    fixture = create_fixture(workspace / "corpus", CorpusSpec(8, 2))
    original = type(fixture).settings
    monkeypatch.setattr(
        type(fixture),
        "settings",
        lambda value: original(value).model_copy(update={"collection_timeout_seconds": 1}),
    )
    with pressure_owner(fixture, readers=8) as pressure:
        result = benchmark.api_load(fixture, samples=40, readers=4, warmup=1, pressure=pressure)
        assert result["normal_read_index_config"]["readers"] == 8
        assert result["normal_server_limits"]["metadata_workers"] == 4
        for phase in ("baseline", "source_blocked"):
            for name in ("library", "library_technical", "detail", "files"):
                row = result[phase][name]
                assert row["error_count"] == 0, (phase, name, row["errors"])
                assert row["authority_pressure"]["same_database_owner"]
                assert row["authority_pressure"]["errors"] == []
                assert row["warmup_order"] == "after_native_ready_before_progress_and_CAS"
                assert row["declared_warmup"]["driver_warmup_only"] is True
                assert row["declared_warmup"]["completed_samples"] == 0
                assert row["declared_warmup"]["warmup_requests"] == 1
                assert row["declared_warmup"]["driver_process_id"] not in (
                    row["driver_process_id"],
                    row["server_process_id"],
                )
                assert row["declared_warmup"]["server_process_id"] == row["server_process_id"]
                assert row["declared_warmup"]["driver_source_denial"]["attempts"] == []
                assert row["warmup_authority_pressure"]["new_progress_sql_commits"] == 0
                assert row["warmup_authority_pressure"]["cas_commits"] == 0
                assert row["warmup_window"]["ended_ns"] <= row["measured_window"]["started_ns"]
        assert result["source_control"]["source_denial"]["attempts"] == []
        pressure.close()
        facts = pressure.facts()
        assert facts["native_progress_rows"] > 0
        assert facts["cas_commits"] > 0
        assert facts["actual_owned_byte_proof"]
        assert facts["frozen_intent_unchanged"]
        assert facts["producer_exit_code"] == 0
        assert facts["state"] == "needs_attention"
        (tmp_path / "measured-http-result.json").write_text(
            json.dumps(
                {"http": result, "lifecycle": facts},
                indent=2,
                default=benchmark._completed_records_json,
            )
            + "\n"
        )


def test_service_warmup_uses_ready_owner_before_exact_native_window(tmp_path, benchmark):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    options = PressureOptions(progress_interval=0.002, cas_interval=0.002)
    with pressure_owner(fixture, readers=4, control_headroom=4, options=options) as pressure:
        ready = next(row for row in pressure.events if row["kind"] == "ready")
        result = benchmark.service_load(
            fixture, samples=1000, readers=4, warmup=2, denied=False, pressure=pressure
        )
        (tmp_path / "declared-warmup-service-result.json").write_text(
            json.dumps(result, indent=2, default=benchmark._completed_records_json) + "\n"
        )
        for name in ("library", "library_technical", "detail", "files"):
            row = result[name]
            assert row["warmup_requests"] == 2
            assert row["warmup_errors"] == []
            assert row["declared_warmup"]["completed_samples"] == 0
            assert ready["at_ns"] <= row["warmup_window"]["started_ns"]
            assert row["warmup_window"]["ended_ns"] <= row["measured_window"]["started_ns"]
            assert row["warmup_authority_pressure"]["new_progress_sql_commits"] == 0
            assert row["warmup_authority_pressure"]["cas_commits"] == 0
            assert row["authority_pressure"]["new_progress_sql_commits"] > 0
            assert row["authority_pressure"]["cas_commits"] > 0
            assert row["completed_samples"] == 1000
            assert row["error_count"] == 0
        assert result["source_denial"]["attempts"] == []
        pressure.close()
        assert pressure.facts()["actual_owned_byte_proof"]


def test_closed_worker_capability_denies_real_sqlite_file_without_sql_path_handoff(tmp_path):
    script = r"""
import json, pathlib, sqlite3, sys
from tests.fixtures.indexed_progress_worker import closed_audit
root = pathlib.Path(sys.argv[1])
# This independent audit probe creates its own SQLite file before the guard;
# it is not a workflow worker and receives no SQL filename in its arguments.
database = root / "ordinary-content.bin"
with sqlite3.connect(database) as connection:
    connection.execute("CREATE TABLE evidence(value TEXT)")
    connection.execute("INSERT INTO evidence VALUES('owned')")
connection.close()
source, companion, endpoint = root / "source", root / "companion", root / "socket"
source.write_bytes(b"allowed measured bytes")
companion.touch()
sys.addaudithook(closed_audit(source=source, companion=companion, endpoint=endpoint))
assert source.read_bytes() == b"allowed measured bytes"
denied = []
for name, action in [("open", database.read_bytes), ("sqlite", lambda: sqlite3.connect(database))]:
    try:
        action()
    except RuntimeError:
        denied.append(name)
    else:
        raise AssertionError("actual SQL access escaped the closed capability")
print(json.dumps({"denied": denied}))
"""
    completed = subprocess.run(
        [sys.executable, "-B", "-c", script, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    assert json.loads(completed.stdout) == {"denied": ["open", "sqlite"]}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("new_progress_sql_commits", 149),
        ("cas_commits", 74),
        ("measured_overlap_seconds", 9.9),
        ("same_database_owner", False),
        ("unknown_measurement_total", False),
        ("errors", ["producer refused"]),
    ],
)
def test_native_acceptance_cannot_use_duplicate_acks_or_missing_pressure(field, value):
    facts = {
        "new_progress_sql_commits": 150,
        "progress_acks": 9999,
        "cas_commits": 75,
        "measured_overlap_seconds": 10,
        "same_database_owner": True,
        "unknown_measurement_total": True,
        "errors": [],
    }
    assert pressure_checks(facts)
    facts[field] = value
    assert not pressure_checks(facts)


def test_finite_progress_ceiling_is_preserved_as_failure_not_silent_light_load(tmp_path):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    with pressure_owner(
        fixture, readers=20, options=PressureOptions(maximum_progress=1, progress_interval=0.001)
    ) as pressure:
        with pressure.window():
            until = time.monotonic() + 3
            while not pressure.errors and time.monotonic() < until:
                time.sleep(0.01)
        assert "native progress ceiling reached before window ended" in pressure.errors
        pressure.close()
        assert pressure.facts()["producer_exit_code"] == 0


@pytest.mark.parametrize("losses", [1, 3])
def test_actual_native_report_ack_loss_retries_same_frame_with_default_budget(
    tmp_path, monkeypatch, losses
):
    from hfcache.job_controller import JobController  # noqa: PLC0415
    from hfcache.job_protocol import JobProtocolError  # noqa: PLC0415
    from hfcache.job_worker import JobWorker  # noqa: PLC0415
    from tests.fixtures.indexed_progress_worker import (  # noqa: PLC0415
        REPORT_ATTEMPTS,
        REPORT_RETRY_SECONDS,
    )

    defaults = JobWorker.__init__.__kwdefaults__
    assert defaults is not None
    assert REPORT_ATTEMPTS == defaults["report_attempts"] == 3
    assert REPORT_RETRY_SECONDS == defaults["retry_seconds"] == 0.1
    actual = JobController.report
    seen = []

    def lose(self, report, peer, *, role):
        ack = actual(self, report, peer, role=role)
        if report.payload.kind == "progress":
            seen.append(hashlib.sha256(report.model_dump_json().encode()).hexdigest())
            if len(seen) <= losses:
                raise JobProtocolError
        return ack

    monkeypatch.setattr(JobController, "report", lose)
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    with pressure_owner(
        fixture,
        readers=20,
        control_headroom=4,
        options=PressureOptions(progress_interval=1, cas_interval=1),
    ) as pressure:
        with pressure.window():
            until = time.monotonic() + 5
            while time.monotonic() < until:
                if losses == 1 and any(e["kind"] == "progress_ack" for e in pressure.events):
                    break
                if losses == 3 and pressure.failed.is_set():
                    break
                time.sleep(0.01)
            else:
                pytest.fail("native default retry did not reach its bounded observation")
        pressure.close()
        facts = pressure.facts()
        assert len(set(seen)) == 1
        assert len(seen) == (2 if losses == 1 else 3)
        assert facts["native_progress_rows"] == facts["observed_new_progress_commits"] == 1
        assert facts["no_invented_terminal_outcome"]
        if losses == 1:
            assert not facts["errors"]
            assert facts["actual_owned_byte_proof"]
            assert facts["producer_exit_code"] == 0
        else:
            assert facts["errors"]
            assert facts["producer_exit_code"] != 0
            assert not facts["actual_owned_byte_proof"]
        refusals = [e for e in facts["events"] if e["kind"] == "report_refused"]
        assert len(refusals) == losses
        assert len({e["sequence"] for e in refusals}) == 1


@pytest.mark.parametrize("losses", [1, 3])
def test_report_pending_retry_order_matches_real_worker_default_wait_schedule(monkeypatch, losses):
    import threading  # noqa: PLC0415

    from hfcache.job_ipc import JobClientAttempt  # noqa: PLC0415
    from hfcache.job_protocol import JobProtocolError, ReportAck, payload_digest  # noqa: PLC0415
    from hfcache.job_worker import _WorkerAttempt  # noqa: PLC0415
    from tests.fixtures.indexed_progress_worker import report_with_retry  # noqa: PLC0415
    from tests.unit.test_job_progress_schema import progress  # noqa: PLC0415
    from tests.unit.test_job_protocol import _lease  # noqa: PLC0415

    traces = []
    for use_production in (True, False):
        trace: list[tuple[str, int | float | None, str | None]] = []
        sends: list[str] = []

        def exchange(message, _authority, *, sends=sends, trace=trace):
            digest = hashlib.sha256(message.model_dump_json().encode()).hexdigest()
            sends.append(digest)
            trace.append(("send", message.sequence, digest))
            if len(sends) <= losses:
                raise JobProtocolError
            return ReportAck(
                schema_version=1,
                scope=message.scope,
                sequence=message.sequence,
                payload_digest=payload_digest(message.payload),
                control="continue",
            )

        def sleep(delay, *, trace=trace):
            trace.append(("wait", delay, None))

        def event_wait(_event, timeout=None, *, trace=trace):
            trace.append(("wait", timeout, None))
            return False

        transport = JobClientAttempt(_lease(), exchange, lambda *_: None)
        attempt = _WorkerAttempt(
            transport,
            None,
            threading.Event(),
            heartbeat_seconds=1,
            report_attempts=3,
            retry_seconds=0.1,
        )
        operation = (
            partial(attempt._report, progress("4096"))
            if use_production
            else partial(report_with_retry, transport, progress("4096"))
        )
        with monkeypatch.context() as patch:
            patch.setattr(time, "sleep", sleep)
            patch.setattr(threading.Event, "wait", event_wait)
            if losses == 3:
                with pytest.raises(JobProtocolError):
                    operation()
                assert transport.pending is not None
            else:
                operation()
        assert len(set(sends)) == 1
        traces.append(trace)
    expected = ["send", "send"] if losses == 1 else ["send", "send", "wait", "send"]
    assert [row[0] for row in traces[0]] == expected
    assert traces[1] == traces[0]


@pytest.mark.parametrize("failure", ["transient", "permanent", "after_commit", "conflict"])
def test_cas_refusals_preserve_same_expected_version_and_count_only_native_proof(
    tmp_path, monkeypatch, failure
):
    from hfcache.library_state import LibraryState  # noqa: PLC0415
    from hfcache.read_database import ReadIndexError  # noqa: PLC0415

    actual = LibraryState.save
    calls = []

    def refuse(self, request, principal):
        calls.append(request)
        if failure in {"after_commit", "conflict"}:
            actual(self, request, principal)
        if failure != "transient" or len(calls) == 1:
            message = "owned typed CAS refusal"
            raise ReadIndexError.single(
                message,
                code="HFAPI007" if failure == "conflict" else "HFAPI009",
            )
        return actual(self, request, principal)

    monkeypatch.setattr(LibraryState, "save", refuse)
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    with pressure_owner(
        fixture, readers=20, control_headroom=4, options=PressureOptions(cas_interval=1)
    ) as pressure:
        with pressure.window():
            until = time.monotonic() + 5
            while time.monotonic() < until:
                if pressure.failed.is_set() or pressure.saves:
                    break
                time.sleep(0.01)
            else:
                pytest.fail("CAS refusal did not produce its bounded native observation")
        pressure.close()
        facts = pressure.facts()
        assert len({r.model_dump_json() for r in calls}) == 1
        assert (
            len(calls)
            == {"transient": 2, "permanent": 3, "after_commit": 1, "conflict": 1}[failure]
        )
        expected = int(failure != "permanent")
        assert (
            facts["cas_commits"]
            == facts["resource_version_delta"]
            == facts["audit_delta"]
            == expected
        )
        assert bool(facts["errors"]) == (failure != "transient")
        code = "HFAPI007" if failure == "conflict" else "HFAPI009"
        assert any(
            row["stage"] == "cas_save" and row["codes"] == [code] for row in facts["refusals"]
        )
        assert (pressure.owned / "refusals.jsonl").is_file()


def test_actual_producer_exit_keeps_aborted_read_sample_truthful(tmp_path, benchmark):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    with pressure_owner(fixture, readers=20, control_headroom=4) as pressure:
        with pressure.window():
            pressure.child.kill()
            assert pressure.child.wait(timeout=5) != 0
            result = benchmark.concurrent_measure(
                lambda: (b"never", {}),
                samples=6000,
                readers=20,
                warmup=0,
                check_healthy=pressure.check_healthy,
            )
        assert result["aborted"]
        assert result["completed_samples"] == result["latency"]["count"] == 0
        assert result["requested_samples"] == 6000
        assert result["records"] == []
        assert result["abort_reason"]
        assert pressure.index.config.readers == 24
        assert pressure.diagnostic_read_calls == 20
        assert pressure.control_read_headroom == 4


def test_twenty_held_read_slots_leave_only_explicit_control_headroom(tmp_path):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    with pressure_owner(
        fixture,
        readers=20,
        control_headroom=4,
        options=PressureOptions(progress_interval=0.01, cas_interval=0.01),
    ) as pressure:
        # Warm one additional SQLite connection per round so cold setup for later
        # readers cannot consume the first measured snapshot's query budget.
        for count in range(1, pressure.diagnostic_read_calls + 1):
            with ExitStack() as warm:
                for _ in range(count):
                    warm.enter_context(pressure.index.snapshot())
        with ExitStack() as held:
            for _ in range(20):
                snapshot = held.enter_context(pressure.index.snapshot())
                snapshot.query("SELECT COUNT(*) FROM configuration_audit")
            assert pressure.index.metrics()["active_readers"] == 20
            with pressure.window():
                until = time.monotonic() + 3
                while len(pressure.commits) < 3 or len(pressure.saves) < 3:
                    pressure.check_healthy()
                    assert time.monotonic() < until
                    time.sleep(0.01)
            assert pressure.index.config.readers == 24
            assert pressure.index.metrics()["active_readers"] == 20
        pressure.close()
        facts = pressure.facts()
        assert not facts["errors"]
        assert facts["cas_commits"] == facts["resource_version_delta"] == facts["audit_delta"]
        assert facts["native_progress_rows"] == facts["observed_new_progress_commits"]


def test_native_warmup_commits_are_not_attributed_to_zero_measured_reads(tmp_path, benchmark):
    fixture = create_fixture(tmp_path / "corpus", CorpusSpec(8, 2))
    options = PressureOptions(
        progress_interval=0.005, cas_interval=0.005, maximum_progress=100, maximum_cas=100
    )
    with pressure_owner(fixture, readers=20, control_headroom=4, options=options) as pressure:
        service = IndexedQueries(pressure.index, fixture.archive_root, 100, 8 * 1024**2)
        warmup_reads = []

        def operation():
            page = service.library(CatalogQuery(scope="all", limit=25), ("tag",))
            _body, facts = benchmark._serialized_page(page)
            warmup_reads.append(facts)
            until = time.monotonic() + 3
            while (
                sum(e["kind"] == "progress_ack" for e in pressure.events) < 4
                or len(pressure.saves) < 4
            ):
                pressure.check_healthy()
                assert time.monotonic() < until
                time.sleep(0.005)
            message = "owned failure after a real SQL warmup"
            raise RuntimeError(message)

        def healthy():
            pressure.check_healthy()
            if warmup_reads:
                message = "owned warmup-only diagnostic abort"
                raise RuntimeError(message)

        with benchmark.source_denial(fixture.archive_root) as denial, pressure.window():
            result = benchmark.concurrent_measure(
                operation, samples=6000, readers=20, warmup=20, check_healthy=healthy
            )
        measured = pressure.window_facts(result["measured_window"])
        _assert_empty_pressure_window(measured)
        warmup = pressure.window_facts(result["warmup_window"])
        whole_run = pressure.window_facts(result["run_window"])
        assert result["aborted"]
        assert result["completed_samples"] == result["latency"]["count"] == 0
        assert result["requested_samples"] == 6000
        assert result["warmup_requests"] == len(result["warmup_errors"]) == len(warmup_reads) == 1
        assert warmup_reads[0]["sql_statements"] > 0
        assert result["requested_warmup"] == 20
        point = result["warmup_window"]["ended_ns"]
        assert result["measured_window"] == {"started_ns": point, "ended_ns": point}
        assert not pressure_checks(measured)
        assert warmup["measured_overlap_seconds"] > 0
        assert warmup["new_progress_sql_commits"] > 0
        assert warmup["progress_acks"] > 0
        assert warmup["cas_commits"] > 0
        ack_point = warmup["acks"][0]["at_ns"]
        _assert_empty_pressure_window(
            pressure.window_facts({"started_ns": ack_point, "ended_ns": ack_point})
        )
        assert whole_run["new_progress_sql_commits"] >= warmup["new_progress_sql_commits"]
        assert whole_run["cas_commits"] >= warmup["cas_commits"]
        assert denial["attempts"] == []
        pressure.close()
        lifecycle = pressure.facts()
        assert all(
            lifecycle[key]
            for key in (
                "actual_owned_byte_proof",
                "frozen_intent_unchanged",
                "no_invented_terminal_outcome",
            )
        )
        assert lifecycle["native_progress_rows"] == lifecycle["observed_new_progress_commits"]
        assert (
            lifecycle["cas_commits"]
            == lifecycle["resource_version_delta"]
            == lifecycle["audit_delta"]
        )
