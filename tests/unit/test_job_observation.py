"""INV-025: real SQLite replay, result and retention preserve authoritative facts."""

# ruff: noqa: F811 - pytest imports the shared process fixture by parameter name

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from hfcache.errors import HfcacheError
from hfcache.job_identity import JobCommand
from hfcache.job_models import JobEvent
from hfcache.job_observation import JobObservations
from hfcache.job_protocol import OutcomePayload, ResolvedPayload
from hfcache.read_database import ReadSnapshot, Statement
from hfcache.reporting import Envelope, RepositoryRunResult
from tests.fixtures import examples
from tests.unit.test_job_controller import (
    MODEL,
    _checkpoint,
    _claim,
    _domain_result,
    _lease,
    _preflight,
    _report,
    _rows,
    _started,
    context,  # noqa: F401 - shared owned SQLite/process fixture
)
from tests.unit.test_job_outcome import plan_result
from tests.unit.test_job_progress_schema import progress, ready
from tests.unit.test_job_state import WRITER, _admit, _open, _terminal


def fail_after_progress(context, lease, sequence):
    row = RepositoryRunResult(
        repository_type=MODEL[0],
        repository_id=MODEL[1],
        requested_revision=lease.intent.entries[0].repository.revision,
        resolved_commit_sha=examples.SHA,
        status="failed",
        errors=("HFSYN001",),
    )
    envelope = _domain_result(lease, repositories=(row,), failed=True)
    _report(
        context[3], context[6], lease, sequence, OutcomePayload(kind="outcome", envelope=envelope)
    )
    for _number in (2, 3):
        lease = _claim(context[3], context[6]).lease
        _started(context, lease)
        _report(
            context[3],
            context[6],
            lease,
            2,
            ResolvedPayload(
                kind="resolved",
                repository_type=MODEL[0],
                repository_id=MODEL[1],
                commit_sha=examples.SHA,
            ),
            ordinal=0,
        )
        envelope = _domain_result(lease, repositories=(row,), failed=True)
        _report(context[3], context[6], lease, 3, OutcomePayload(kind="outcome", envelope=envelope))
    return envelope


def test_snapshot_result_and_pages_are_detached_same_owner_observations(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = ready(context)
    _report(controller, peer, lease, 3, progress("9007199254740993"))
    observations = JobObservations(jobs)
    snapshot = observations.snapshot(lease.scope.job_id)
    assert index.metrics()["active_readers"] == 0
    assert snapshot.execution_id == controller.binding.execution_id
    assert snapshot.attempt is not None
    assert snapshot.attempt.attempt_id == lease.scope.attempt_id
    assert snapshot.measurements[0].value == "9007199254740993"
    page = observations.events(lease.scope.job_id, after=0, limit=2, epoch=snapshot.execution_id)
    assert [event.sequence for event in page.events] == [1, 2]
    assert page.next_after == 2
    assert page.latest_sequence == snapshot.job.event_sequence
    assert observations.events(lease.scope.job_id, epoch="unclaimed").resync == "epoch_changed"
    with pytest.raises(HfcacheError) as ahead:
        observations.events(
            lease.scope.job_id, after=snapshot.job.event_sequence + 1, epoch=snapshot.execution_id
        )
    assert ahead.value.problems[0].code == "HFAPI006"
    assert (
        observations.events(
            lease.scope.job_id, after=snapshot.job.event_sequence + 1, epoch="unclaimed"
        ).resync
        == "epoch_changed"
    )
    with pytest.raises(HfcacheError) as pending:
        observations.result(lease.scope.job_id)
    assert pending.value.problems[0].code == "HFAPI015"
    envelope = fail_after_progress(context, lease, 4)
    result = observations.result(lease.scope.job_id)
    assert result.envelope == envelope
    assert result.archive_id == examples.ARCHIVE_ID
    assert result.config_fingerprint == lease.config_fingerprint
    assert index.metrics()["active_readers"] == 0


def test_aggregate_keeps_item_state_and_evidence_in_one_sql_snapshot(context, monkeypatch):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = ready(context)
    job_id = lease.scope.job_id
    _report(controller, peer, lease, 3, progress("4"))
    before = jobs.get(job_id)
    query = ReadSnapshot.query
    committed = False

    def finish_during_read(snapshot, sql, parameters=()):
        nonlocal committed
        if sql.startswith("SELECT retry_source_job_id FROM jobs") and not committed:
            committed = True
            fail_after_progress(context, lease, 4)
        return query(snapshot, sql, parameters)

    monkeypatch.setattr(ReadSnapshot, "query", finish_during_read)
    prior = jobs.outcome(job_id)
    assert committed
    assert prior.state == before.job.state
    assert tuple(item.state for item in prior.items) == tuple(item.state for item in before.items)
    assert prior.original_availability == "not_produced"
    terminal = jobs.outcome(job_id)
    assert terminal.state == "failed"
    assert terminal.items[0].state == "failed"
    assert terminal.original_availability == "whole_job"
    assert index.metrics()["active_readers"] == 0


def test_ordinary_progress_prunes_validated_prefix_and_expiry_handles_over_100_events(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = ready(context)
    for sequence in range(3, 273):
        _report(controller, peer, lease, sequence, progress(str(sequence)))
    envelope = fail_after_progress(context, lease, 273)
    observations = JobObservations(jobs)
    snapshot = observations.snapshot(lease.scope.job_id)
    assert snapshot.pruned_through > 0
    assert _rows(index, "SELECT count(*) FROM job_events") == ((256,),)
    assert (
        observations.events(lease.scope.job_id, epoch=snapshot.execution_id).resync
        == "retention_gap"
    )
    after = snapshot.pruned_through
    seen = []
    while True:
        page = observations.events(
            lease.scope.job_id, after=after, limit=100, epoch=snapshot.execution_id
        )
        seen.extend(page.events)
        if page.next_after is None:
            break
        after = page.next_after
    assert len(seen) == 256
    assert seen[-1].kind == "outcome"
    assert observations.result(lease.scope.job_id).envelope == envelope
    assert observations.expire_history(datetime.now(UTC) + timedelta(days=31)) == 1
    expired = observations.snapshot(lease.scope.job_id)
    assert expired.job.history_expired
    assert expired.pruned_through == expired.job.event_sequence
    assert (
        observations.events(lease.scope.job_id, epoch=expired.execution_id).resync
        == "history_expired"
    )
    with pytest.raises(HfcacheError) as missing:
        observations.result(lease.scope.job_id)
    assert missing.value.problems[0].code == "HFAPI025"
    assert _rows(index, "SELECT count(*) FROM job_bindings") == ((1,),)
    assert _rows(index, "SELECT count(*) FROM job_attempt_results") == ((3,),)
    assert _rows(index, "SELECT count(*) FROM job_worker_messages") == ((279,),)


def test_unknown_event_prefix_refuses_report_before_ack_and_is_never_evicted(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = ready(context)
    event = {
        "schema_version": 1,
        "job_id": lease.scope.job_id,
        "sequence": jobs.get(lease.scope.job_id).job.event_sequence + 1,
        "kind": "recovery",
        "at": "2026-11-12T00:00:00.000000Z",
        "data": {"future": True},
    }
    index.submit(
        (
            Statement(
                "INSERT INTO job_events VALUES(?,?,1,'recovery',?,?)",
                (lease.scope.job_id, event["sequence"], event["at"], json.dumps(event)),
            ),
        )
    ).result()
    before = _rows(index, "SELECT count(*) FROM job_worker_messages")
    with pytest.raises(HfcacheError):
        _report(controller, peer, lease, 3, progress("1"))
    assert _rows(index, "SELECT count(*) FROM job_worker_messages") == before
    with pytest.raises(HfcacheError):
        JobObservations(jobs).prune(lease.scope.job_id, keep_count=1)
    assert _rows(index, "SELECT pruned_through FROM job_event_retention") == ((0,),)


def test_retained_prefix_uses_private_schema_parser_and_preserves_original_rows(
    context, monkeypatch
):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = ready(context)
    _report(controller, peer, lease, 3, progress("4096"))
    expected = _rows(index, "SELECT sequence,event FROM job_events ORDER BY sequence")

    def public_parser_must_not_revalidate_retained_rows(*_args, **_kwargs):
        message = "retained rows used the eight-branch public union"
        raise RuntimeError(message)

    monkeypatch.setattr(
        JobEvent, "model_validate_json", public_parser_must_not_revalidate_retained_rows
    )
    _raw, floor, rows, cutoff = JobObservations(jobs)._retained(lease.scope.job_id)
    assert tuple(rows) == expected
    assert floor == cutoff == 0
    assert all(type(sequence) is int and type(body) is str for sequence, body in rows)


@pytest.mark.parametrize("damage", ["future-event", "missing-event", "floor"])
def test_private_retained_parser_never_hides_current_prefix_corruption(context, damage):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = ready(context)
    _report(controller, peer, lease, 3, progress("1"))
    _report(controller, peer, lease, 4, progress("2"))
    if damage == "future-event":
        units = (
            Statement("DROP TRIGGER immutable_job_events"),
            Statement("UPDATE job_events SET event=json_set(event,'$.future_extension',1)"),
        )
    elif damage == "missing-event":
        units = (
            Statement("DROP TRIGGER retain_job_events"),
            Statement(
                "DELETE FROM job_events WHERE sequence=("
                "SELECT min(sequence) FROM job_events WHERE kind='progress')"
            ),
        )
    else:
        units = (
            Statement("DROP TRIGGER event_retention_forward"),
            Statement("UPDATE job_event_retention SET pruned_through=999999"),
        )
    # Owned offline damage bypasses one named native guard, not runtime policy.
    index.submit(units).result(timeout=5)
    tables = (
        "jobs",
        "job_events",
        "job_event_retention",
        "job_attempts",
        "job_worker_messages",
        "job_progress_current",
    )
    before = {table: _rows(index, "SELECT * FROM " + table) for table in tables}
    with pytest.raises(HfcacheError) as append:
        _report(controller, peer, lease, 5, progress("3"))
    assert append.value.problems[0].code == "HFAPI023"
    with pytest.raises(HfcacheError) as prune:
        JobObservations(jobs).prune(lease.scope.job_id, keep_count=1)
    assert prune.value.problems[0].code == "HFAPI023"
    assert {table: _rows(index, "SELECT * FROM " + table) for table in tables} == before


def test_floor_native_guards_and_concurrent_reads_do_not_hold_writer(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = ready(context)
    observations = JobObservations(jobs)

    def reading():
        positions = []
        for _ in range(25):
            snapshot = observations.snapshot(lease.scope.job_id)
            page = observations.events(
                lease.scope.job_id, after=snapshot.job.event_sequence, epoch=snapshot.execution_id
            )
            assert page.latest_sequence >= snapshot.job.event_sequence
            positions.append(snapshot.job.event_sequence)
        return positions

    with ThreadPoolExecutor(max_workers=2) as pool:
        reader = pool.submit(reading)
        for sequence in range(3, 28):
            _report(controller, peer, lease, sequence, progress(str(sequence)))
        assert reader.result() == sorted(reader.result())
    assert index.metrics()["active_readers"] == 0
    assert observations.prune(lease.scope.job_id, keep_count=2) > 0
    floor = observations.snapshot(lease.scope.job_id).pruned_through
    for statement in (
        Statement("UPDATE job_event_retention SET pruned_through=0"),
        Statement("DELETE FROM job_event_retention"),
        Statement("DELETE FROM job_events WHERE sequence>?", (floor,)),
        Statement("UPDATE job_event_retention SET pruned_through=999999"),
    ):
        with pytest.raises(HfcacheError):
            index.submit((statement,)).result()


def test_preflight_terminal_result_uses_original_not_a_reclassified_terminal_item(context):
    _index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    original = _preflight(lease)
    _report(controller, peer, lease, 2, OutcomePayload(kind="outcome", envelope=original))
    assert JobObservations(jobs).result(lease.scope.job_id).envelope == original


def test_successful_retained_result_is_read_without_reclassifying_succeeded_item(context):
    _index, _library, jobs, controller, _path, _child, peer = context
    lease = ready(context)
    _report(controller, peer, lease, 3, _checkpoint("retained_reference"), ordinal=0)
    row = RepositoryRunResult(
        repository_type=MODEL[0],
        repository_id=MODEL[1],
        requested_revision=lease.intent.entries[0].repository.revision,
        resolved_commit_sha=examples.SHA,
        publication_id=examples.PUBLICATION,
        status="skipped",
    )
    envelope = _domain_result(lease, repositories=(row,))
    _report(controller, peer, lease, 4, OutcomePayload(kind="outcome", envelope=envelope))
    assert jobs.get(lease.scope.job_id).items[0].state == "succeeded"
    assert JobObservations(jobs).result(lease.scope.job_id).envelope == envelope


def test_corrupt_terminal_original_preserves_events_and_refuses_expiration(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    _report(controller, peer, lease, 2, OutcomePayload(kind="outcome", envelope=_preflight(lease)))
    before = _rows(index, "SELECT count(*) FROM job_events")
    index.submit(
        (
            Statement("DROP TRIGGER immutable_job_results"),
            Statement("UPDATE job_results SET digest=?", ("0" * 64,)),
        )
    ).result()
    observations = JobObservations(jobs)
    with pytest.raises(HfcacheError) as unsafe:
        observations.result(lease.scope.job_id)
    assert unsafe.value.problems[0].code == "HFAPI023"
    with pytest.raises(HfcacheError):
        observations.expire_history(datetime.now(UTC) + timedelta(days=31))
    assert _rows(index, "SELECT count(*) FROM job_events") == before
    assert _rows(index, "SELECT history_expired FROM jobs") == ((0,),)


def test_saved_plan_result_keeps_real_selection_without_transfer_items(context):
    _index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context, command=JobCommand.PLAN)
    _started(context, lease)
    original = _preflight(lease, command="plan").model_dump(mode="json")
    original.update(
        exit_code=0,
        outcome="success",
        errors=[],
        data=plan_result(jobs.get(lease.scope.job_id)).data,
    )
    envelope = Envelope.model_validate_json(json.dumps(original))
    _report(controller, peer, lease, 2, OutcomePayload(kind="outcome", envelope=envelope))
    result = JobObservations(jobs).result(lease.scope.job_id)
    assert result.envelope == envelope
    assert jobs.get(lease.scope.job_id).items == ()


def test_small_byte_window_can_drop_an_older_large_event_but_keeps_latest(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = ready(context)
    _report(controller, peer, lease, 3, progress("1"))
    body = _rows(index, "SELECT event FROM job_events ORDER BY sequence DESC LIMIT 1")[0][0]
    assert _rows(index, "SELECT max(length(CAST(event AS BLOB))) FROM job_events")[0][0] > len(
        body.encode()
    )
    assert (
        JobObservations(jobs).prune(lease.scope.job_id, keep_count=1, keep_bytes=len(body.encode()))
        > 0
    )
    assert _rows(index, "SELECT event FROM job_events") == ((body,),)


def test_event_page_encodes_a_contiguous_prefix_within_256_kib_after_read_lease(context):
    index, _library, jobs, controller, _path, _child, _peer = context
    lease = ready(context)
    before = jobs.get(lease.scope.job_id).job.event_sequence
    # Owned public wire corpus. Native worker-scope tests independently reject
    # measurements outside the selected items; these rows grant no execution.
    measurements = [
        {"item_ordinal": ordinal, "metric": metric, "value": "18446744073709551615", "total": None}
        for ordinal in range(100)
        for metric in ("transferred_bytes", "verification_read_bytes")
    ]
    units = []
    for sequence in range(before + 1, before + 21):
        event = JobEvent.model_validate_json(
            json.dumps(
                {
                    "schema_version": 1,
                    "job_id": lease.scope.job_id,
                    "sequence": sequence,
                    "kind": "progress",
                    "at": "2026-11-12T00:00:00.000000Z",
                    "data": {
                        "attempt_id": lease.scope.attempt_id,
                        "epoch": lease.scope.epoch,
                        "measurements": measurements,
                    },
                }
            )
        )
        units.append(
            Statement(
                "INSERT INTO job_events VALUES(?,?,1,'progress',?,?)",
                (event.job_id, sequence, "2026-11-12T00:00:00.000000Z", event.model_dump_json()),
            )
        )
    index.submit(tuple(units)).result()
    observations = JobObservations(jobs)
    after, seen = before, []
    while True:
        page = observations.events(
            lease.scope.job_id, after=after, epoch=controller.binding.execution_id
        )
        assert len(page.model_dump_json().encode()) <= 256 * 1024
        assert index.metrics()["active_readers"] == 0
        seen.extend(event.sequence for event in page.events)
        if page.next_after is None:
            break
        after = page.next_after
    assert seen == list(range(before + 1, before + 21))


@pytest.mark.parametrize("cancelled", [False, True])
def test_legacy_retention_remains_valid_without_promoting_public_result(tmp_path, cancelled):
    with _open(tmp_path) as (index, _library, jobs):
        accepted = _admit(jobs, command=JobCommand.PLAN)
        completed = _terminal(index, jobs, accepted.job.job_id, cancelled=cancelled)
        observations = JobObservations(jobs)
        with pytest.raises(HfcacheError) as unproved:
            observations.result(accepted.job.job_id)
        assert unproved.value.problems[0].code == "HFAPI023"
        assert observations.expire_history(completed + timedelta(days=31)) == 1
        assert jobs.lookup(WRITER, "owned-admission").job_id == accepted.job.job_id
        assert observations.snapshot(accepted.job.job_id).job.history_expired


def test_retention_prevalidates_native_and_later_corrupt_legacy_before_any_deletion(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    _report(controller, peer, lease, 2, OutcomePayload(kind="outcome", envelope=_preflight(lease)))
    damaged = _admit(jobs, "damaged-legacy", command=JobCommand.PLAN)
    completed = _terminal(index, jobs, damaged.job.job_id)
    index.submit(
        (
            Statement("DROP TRIGGER immutable_job_results"),
            Statement(
                "UPDATE job_results SET digest=? WHERE job_id=?", ("0" * 64, damaged.job.job_id)
            ),
        )
    ).result()
    tables = ("jobs", "job_events", "job_results", "job_event_retention", "job_attempt_results")
    before = {table: _rows(index, "SELECT * FROM " + table) for table in tables}
    with pytest.raises(HfcacheError):
        JobObservations(jobs).expire_history(completed + timedelta(days=31))
    assert {table: _rows(index, "SELECT * FROM " + table) for table in tables} == before


def test_one_expiration_transaction_closes_multiple_approved_native_and_cancelled_jobs(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    _report(controller, peer, lease, 2, OutcomePayload(kind="outcome", envelope=_preflight(lease)))
    cancelled = _admit(jobs, "cancelled-legacy", command=JobCommand.PLAN)
    completed = _terminal(index, jobs, cancelled.job.job_id, cancelled=True)
    assert JobObservations(jobs).expire_history(completed + timedelta(days=31)) == 2
    assert _rows(index, "SELECT history_expired FROM jobs") == ((1,), (1,))
    assert _rows(index, "SELECT count(*) FROM job_events") == ((0,),)
    assert _rows(index, "SELECT count(*) FROM job_results") == ((0,),)
    assert _rows(index, "SELECT count(*) FROM job_attempt_results") == ((1,),)


def test_expiration_cas_keeps_whole_batch_when_one_approved_history_advances(tmp_path, monkeypatch):
    with _open(tmp_path) as (index, _library, jobs):
        healthy = _admit(jobs, "batch-healthy", command=JobCommand.PLAN)
        completed = _terminal(index, jobs, healthy.job.job_id)
        victim = _admit(jobs, "batch-extended", command=JobCommand.PLAN)
        _terminal(index, jobs, victim.job.job_id)
        approved, release = threading.Event(), threading.Event()
        native = index.submit

        def paused(units, **kwargs):
            if units[0].sql.startswith("UPDATE jobs SET history_expired=1"):
                approved.set()
                assert release.wait(5)
            return native(units, **kwargs)

        monkeypatch.setattr(index, "submit", paused)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                JobObservations(jobs).expire_history, completed + timedelta(days=31)
            )
            try:
                assert approved.wait(5)
                event = jobs.history(victim.job.job_id).events[0].model_dump(mode="json")
                event.update(sequence=2, kind="recovery")
                native(
                    (
                        Statement(
                            "INSERT INTO job_events VALUES(?,2,1,'recovery',?,?)",
                            (victim.job.job_id, event["at"], json.dumps(event)),
                        ),
                    )
                ).result()
                tables = ("jobs", "job_events", "job_results", "job_event_retention")
                before = {table: _rows(index, "SELECT * FROM " + table) for table in tables}
            finally:
                release.set()
            assert pending.result(timeout=5) == 0
        assert {table: _rows(index, "SELECT * FROM " + table) for table in tables} == before
