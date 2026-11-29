"""Bounded local coalescing preserves counters and serialized phase/ACK order."""

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

import pytest

from hfcache.identity import new_run_id
from hfcache.job_execution import ExecutionCheckpoint, ExecutionControlLost, ExecutionProgress
from hfcache.job_ipc import JobClientAttempt
from hfcache.job_measurements import MAX_BYTE_COUNTER, MetricKind
from hfcache.job_protocol import AttemptScope, JobLease, JobProtocolError, WorkerIdentity
from hfcache.job_recovery_models import FrozenAttemptWork
from hfcache.job_worker import _WorkerAttempt
from tests.unit import test_database_job_process as process_fixtures
from tests.unit import test_job_worker as worker_fixtures
from tests.unit.test_job_worker import (
    ARCHIVE_ID,
    DATASET,
    MODEL,
    Controller,
    intent_for,
)

owned = worker_fixtures.owned


def setup_worker(owned, monkeypatch, command: Literal["sync", "plan", "verify"] = "sync"):
    config = owned[0]
    intent = intent_for(owned, command)
    controller = Controller(config, intent, owned[3])
    identity = WorkerIdentity(
        instance_id=new_run_id(),
        boot_id=ARCHIVE_ID,
        pid=42,
        start_ticks=5,
        session_id=42,
        process_group=42,
        uid=os.geteuid(),
    )
    lease = JobLease(
        schema_version=1,
        scope=AttemptScope(
            **controller.binding.model_dump(),
            job_id=new_run_id(),
            attempt_id=new_run_id(),
            epoch=1,
            worker_incarnation_id=identity.instance_id,
        ),
        capability="a" * 64,
        attempt_state="claimed",
        last_sequence=0,
        domain_run_id=new_run_id(),
        config_fingerprint=config.fingerprint(),
        intent=intent,
        work=FrozenAttemptWork(
            schema_version=1,
            command=command,
            selected_ordinals=tuple(range(len(intent.entries))) if command == "sync" else None,
        ),
        resolved=(),
        metadata=None if command == "verify" else owned[3],
        lease_deadline=1_000_000_000.0,
    )
    attempt = _WorkerAttempt(
        JobClientAttempt(lease, lambda *_: pytest.fail("unexpected IPC"), lambda *_: None),
        None,
        threading.Event(),
        heartbeat_seconds=1,
        report_attempts=3,
        retry_seconds=0,
    )
    reports = []
    monkeypatch.setattr(attempt, "_read_control", lambda: None)
    monkeypatch.setattr(attempt, "_report", lambda payload, **_: reports.append(payload))
    return attempt, attempt.hooks, reports


def event(identity=MODEL, metric: MetricKind = "transferred_bytes", delta=1, total=None):
    return ExecutionProgress(identity.type, identity.id, metric, delta, total)


def prepared():
    return ExecutionCheckpoint(
        phase="prepared",
        repository_type=MODEL.type,
        repository_id=MODEL.id,
        commit_sha="1" * 40,
        transaction_id="2" * 32,
        publication_id="3" * 32,
        publication_generation=1,
        manifest_sha256="4" * 64,
        manifest_path="manifests/owned.json",
        tree_path="models/owned/tree",
        revision_ref_path="refs/revision.json",
        current_ref_path="refs/current.json",
    )


def test_concurrent_producers_coalesce_without_ipc_and_replace_redundant_heartbeat(
    owned, monkeypatch
):
    worker, hooks, reports = setup_worker(owned, monkeypatch)

    def producing(identity):
        for _ in range(2000):
            hooks.record_progress(event(identity, delta=7))
            hooks.record_progress(event(identity, metric="verification_read_bytes", delta=11))
        hooks.record_progress(
            event(identity, metric="verification_read_bytes", delta=0, total=22000)
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(producing, [MODEL, DATASET]))
    assert reports == []
    assert len(worker._measurements) == 4
    worker._progress_tick()
    assert [report.kind for report in reports] == ["progress"]
    assert [row.value for row in reports[0].measurements] == ["14000", "22000"] * 2
    assert [row.item_ordinal for row in reports[0].measurements] == [0, 0, 1, 1]
    worker._progress_tick()
    assert [report.kind for report in reports] == ["progress", "heartbeat"]


def test_current_item_flush_precedes_prepared_without_joining_prefetch(owned, monkeypatch):
    worker, hooks, reports = setup_worker(owned, monkeypatch)
    hooks.record_progress(event(MODEL, delta=5))
    hooks.record_progress(event(DATASET, delta=7))
    entered, release = threading.Event(), threading.Event()

    def reporting(payload, **_):
        reports.append(payload)
        if payload.kind == "progress":
            entered.set()
            assert release.wait(3)

    monkeypatch.setattr(worker, "_report", reporting)
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(hooks.checkpoint, prepared())
        assert entered.wait(3)
        hooks.record_progress(event(DATASET, delta=13))  # Producer can run while A waits on IPC.
        release.set()
        waiting.result(timeout=3)
    assert [report.kind for report in reports] == ["progress", "checkpoint"]
    assert [row.item_ordinal for row in reports[0].measurements] == [0]
    worker._progress_tick()
    assert reports[-1].measurements[0].item_ordinal == 1
    assert reports[-1].measurements[0].value == "20"


def test_acknowledging_old_snapshot_keeps_new_counter_dirty(owned, monkeypatch):
    worker, hooks, reports = setup_worker(owned, monkeypatch)
    hooks.record_progress(event(delta=3))

    def reporting(payload, **_):
        reports.append(payload)
        if len(reports) == 1:
            hooks.record_progress(event(delta=8))

    monkeypatch.setattr(worker, "_report", reporting)
    worker._progress_tick()
    worker._progress_tick()
    assert [report.measurements[0].value for report in reports] == ["3", "11"]


def test_full_u64_is_exact_and_overflow_latches_control_without_ipc(owned, monkeypatch):
    worker, hooks, reports = setup_worker(owned, monkeypatch)
    hooks.record_progress(event(delta=MAX_BYTE_COUNTER))
    worker._progress_tick()
    assert reports[0].measurements[0].value == "18446744073709551615"
    with pytest.raises(ExecutionControlLost):
        hooks.record_progress(event(delta=1))
    with pytest.raises(ExecutionControlLost):
        hooks.require_control()


@pytest.mark.parametrize("command", ["plan", "verify"])
def test_closed_command_scope_rejects_transfer_telemetry(owned, monkeypatch, command):
    _, hooks, reports = setup_worker(owned, monkeypatch, command=command)
    with pytest.raises(ExecutionControlLost):
        hooks.record_progress(event())
    assert reports == []


def test_known_total_closes_one_read_metric_and_refuses_later_bytes(owned, monkeypatch):
    _, hooks, _ = setup_worker(owned, monkeypatch)
    hooks.record_progress(event(metric="verification_read_bytes", delta=9))
    hooks.record_progress(event(metric="verification_read_bytes", delta=0, total=9))
    with pytest.raises(ExecutionControlLost):
        hooks.record_progress(event(metric="verification_read_bytes", delta=1))


def test_accumulator_cannot_exceed_two_metrics_per_hundred_items(owned, monkeypatch):
    worker, _, _ = setup_worker(owned, monkeypatch)
    for ordinal in range(100):
        worker._measure(ordinal, event(delta=0))
        worker._measure(ordinal, event(metric="verification_read_bytes", delta=0))
    assert len(worker._measurements) == 200
    with pytest.raises(JobProtocolError):
        worker._measure(100, event())


def test_seal_joins_inflight_progress_and_old_callbacks_cannot_change_next_attempt(
    owned, monkeypatch
):
    original, old_hooks, old_reports = setup_worker(owned, monkeypatch)
    current, current_hooks, current_reports = setup_worker(owned, monkeypatch)
    entered, release, closing = threading.Event(), threading.Event(), threading.Event()
    measure = original._measure

    def blocked_measure(ordinal, update):
        entered.set()
        assert release.wait(3)
        measure(ordinal, update)

    def close():
        closing.set()
        original.close_callbacks()

    monkeypatch.setattr(original, "_measure", blocked_measure)
    with ThreadPoolExecutor(max_workers=2) as pool:
        callback = pool.submit(old_hooks.record_progress, event(delta=3))
        assert entered.wait(3)
        closing_attempt = pool.submit(close)
        try:
            assert closing.wait(3)
            assert not closing_attempt.done()
        finally:
            release.set()
        callback.result(timeout=3)
        closing_attempt.result(timeout=3)

    old_hooks.record_progress(event(delta=MAX_BYTE_COUNTER + 1))
    assert old_hooks.progress is not None
    old_hooks.progress(event(delta=400))
    with pytest.raises(ExecutionControlLost):
        old_hooks.checkpoint(prepared())
    original._flush_progress(all_items=True)
    old_hooks.require_control()
    current_hooks.record_progress(event(delta=7))
    current._flush_progress(all_items=True)
    assert [str(report.measurements[0].value) for report in old_reports] == ["3"]
    assert [str(report.measurements[0].value) for report in current_reports] == ["7"]


@pytest.mark.parametrize("fail_transfer", [False, True])
def test_real_sql_worker_persists_measured_work_before_original_outcome(tmp_path, fail_transfer):
    h = process_fixtures.Harness(tmp_path, "/management")
    try:
        h.start_controller(initialize=True)
        (h.runtime / "controls" / "allow-sync").touch()
        job = h.submit("sync", [process_fixtures.FIRST])
        worker = h.worker(
            "measured",
            mode="fail-transfer" if fail_transfer else "run",
            barrier="first-transfer",
            retry_seconds=0.05,
        )
        marker = h.barrier("measured", "first-transfer")
        first = json.loads(marker.read_text())
        assert first["delta"] > 0

        def transferred():
            rows = h.sql(
                "SELECT value,total FROM job_progress_current WHERE job_id=? "
                "AND metric='transferred_bytes'",
                (job,),
            )
            return rows[0] if rows else None

        measured = process_fixtures.wait_for(transferred)
        assert measured == {"value": str(first["delta"]), "total": None}
        assert worker.poll() is None
        assert h.detail(job)["job"]["terminal"] is None
        marker.with_name(marker.name + ".release").touch()
        records = h.finished(worker, "measured")
        assert [record for record in records if record["kind"] == "terminal-report"] == [
            {
                "kind": "terminal-report",
                "payload": "outcome",
                "companion_held": True,
                "producers": [],
            }
        ]
        first_attempt = h.sql(
            "SELECT attempt_id FROM job_attempts WHERE job_id=? ORDER BY attempt_number", (job,)
        )[0]["attempt_id"]
        if fail_transfer:
            assert h.detail(job)["job"]["state"] == "needs_attention"
            for number in (2, 3):
                retry = h.worker(f"measured-{number}", mode="fail-transfer", retry_seconds=0.05)
                h.finished(retry, f"measured-{number}")
        detail = h.terminal(job)
        assert detail["job"]["state"] == ("failed" if fail_transfer else "succeeded")
        final = h.sql(
            "SELECT metric,value,total FROM job_progress_current WHE"
            "RE job_id=? AND attempt_id=? ORDER BY metric",
            (job, first_attempt),
        )
        if fail_transfer:
            assert detail["job"]["terminal"]["exit_code"] == 30
            assert final == [
                {"metric": "transferred_bytes", "value": str(first["delta"]), "total": None}
            ]
        else:
            manifest = process_fixtures.assert_publication(h, detail, process_fixtures.SHA_A)
            expected = str(sum(file["size"] for file in manifest["files"]))
            assert final == [
                {"metric": "transferred_bytes", "value": expected, "total": None},
                {"metric": "verification_read_bytes", "value": expected, "total": expected},
            ]
        messages = h.sql(
            "SELECT kind,payload_json FROM job_worker_messages WHERE"
            " job_id=? AND attempt_id=? ORDER BY sequence",
            (job, first_attempt),
        )
        assert sum(message["kind"] == "started" for message in messages) == 1
        if not fail_transfer:
            prepared = next(
                index
                for index, message in enumerate(messages)
                if message["kind"] == "checkpoint"
                and json.loads(message["payload_json"])["checkpoint"]["phase"] == "prepared"
            )
            closed = next(
                index
                for index, message in enumerate(messages)
                if message["kind"] == "progress"
                and any(
                    value["metric"] == "verification_read_bytes" and value["total"] is not None
                    for value in json.loads(message["payload_json"])["measurements"]
                )
            )
            assert closed < prepared
        assert messages[-1]["kind"] == "outcome"
    finally:
        h.close()
