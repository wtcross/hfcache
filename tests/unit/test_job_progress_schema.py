"""INV-025: exact native measurement evidence cannot change ownership or outcomes."""

# ruff: noqa: F811 - pytest imports the shared process fixture by parameter name

import json

import pytest

from hfcache.errors import HfcacheError
from hfcache.identity import new_run_id
from hfcache.job_identity import JobCommand
from hfcache.job_measurements import JobMeasurement, MetricKind
from hfcache.job_models import JobVerificationSubmission
from hfcache.job_observation import JobObservations
from hfcache.job_protocol import (
    ProgressPayload,
    ResolvedPayload,
    StartedPayload,
    TransactionPayload,
)
from hfcache.read_database import Statement
from tests.fixtures import examples
from tests.unit.test_job_controller import (
    MODEL,
    WRITER,
    _checkpoint,
    _claim,
    _lease,
    _report,
    _rows,
    _started,
    _worker,
    context,  # noqa: F401 - shared owned SQLite/process fixture
)


def progress(value="0", *, metric: MetricKind = "transferred_bytes", total=None, ordinal=0):
    return ProgressPayload(
        kind="progress",
        measurements=(
            JobMeasurement(
                item_ordinal=ordinal,
                metric=metric,
                value=value,
                total=total,
            ),
        ),
    )


def ready(context):
    lease = _lease(context)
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
    return lease


def test_exact_u64_monotone_current_snapshot_and_duplicate_ack(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = ready(context)
    payload = progress("9007199254740993")
    report, ack = _report(controller, peer, lease, 3, payload)
    assert controller.report(report, peer, role="writer") == ack
    snapshot = JobObservations(jobs).snapshot(lease.scope.job_id)
    assert snapshot.measurements == payload.measurements
    assert snapshot.measurements[0].value == "9007199254740993"
    assert snapshot.job.state == "running"
    before = _rows(index, "SELECT * FROM job_progress_current")
    with pytest.raises(HfcacheError):
        _report(controller, peer, lease, 4, progress("9007199254740992"))
    assert _rows(index, "SELECT * FROM job_progress_current") == before
    _report(controller, peer, lease, 4, progress("18446744073709551615"))
    assert (
        JobObservations(jobs).snapshot(lease.scope.job_id).measurements[0].value
        == "18446744073709551615"
    )


def test_known_content_total_is_complete_and_permanent_before_prepared(context):
    index, _library, _jobs, controller, _path, _child, peer = context
    lease = ready(context)
    _report(controller, peer, lease, 3, progress("8", metric="verification_read_bytes"))
    _report(
        controller, peer, lease, 4, progress("10", metric="verification_read_bytes", total="10")
    )
    for payload in (
        progress("11", metric="verification_read_bytes"),
        progress("10", metric="verification_read_bytes"),
    ):
        with pytest.raises(HfcacheError):
            _report(controller, peer, lease, 5, payload)
    assert _rows(index, "SELECT value,total FROM job_progress_current") == (("10", "10"),)
    _report(controller, peer, lease, 5, _checkpoint("transferring"), ordinal=0)
    _report(
        controller,
        peer,
        lease,
        6,
        TransactionPayload(kind="transaction", transaction_id=examples.TRANSACTION),
    )
    _report(
        controller,
        peer,
        lease,
        7,
        _checkpoint("prepared", transaction=examples.TRANSACTION),
        ordinal=0,
    )
    with pytest.raises(HfcacheError):
        _report(controller, peer, lease, 8, progress("10"))


@pytest.mark.parametrize(
    "change",
    [
        {"value": "01"},
        {"value": "18446744073709551616"},
        {"value": 1},
        {"value": True},
        {"value": "-1"},
        {"total": "2"},
        {"item_ordinal": None},
        {"metric": "made_up"},
        {"drop": "total"},
        {"drop": "item_ordinal"},
    ],
)
def test_direct_sql_malformed_measurement_rolls_back_entire_inbox_unit(context, change):
    index, _library, _jobs, controller, _path, _child, peer = context
    lease = ready(context)
    _report(controller, peer, lease, 3, progress("1"))
    row = {"item_ordinal": 0, "metric": "transferred_bytes", "value": "2", "total": None}
    if "drop" in change:
        del row[change["drop"]]
        row["unrecognized"] = None
    else:
        row.update(change)
    payload = json.dumps({"kind": "progress", "measurements": [row]})
    before = _rows(index, "SELECT * FROM job_progress_current")
    with pytest.raises(HfcacheError):
        index.submit(
            (
                Statement(
                    "INSERT INTO job_worker_messages SELECT "
                    "?,attempt_id,4,job_id,execution_id,epoch,"
                    "worker_incarnation_id,target_id,archive_id,NULL,'progress',"
                    "payload_digest,?,ack_json,received_at "
                    "FROM job_worker_messages WHERE attempt_id=? AND sequence=3",
                    (new_run_id(), payload, lease.scope.attempt_id),
                ),
            )
        ).result()
    assert _rows(index, "SELECT * FROM job_progress_current") == before
    assert _rows(index, "SELECT last_sequence FROM job_attempts") == ((3,),)


def test_progress_needs_resolved_execution_and_cannot_replace_current_row(context):
    index, _library, _jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    with pytest.raises(HfcacheError):
        _report(controller, peer, lease, 2, progress("1"))
    _report(
        controller,
        peer,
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
    _report(controller, peer, lease, 3, progress("1"))
    for sql in (
        "DELETE FROM job_progress_current",
        "UPDATE job_progress_current SET value='2'",
        "INSERT OR REPLACE INTO job_progress_current SELECT * FROM job_progress_current",
    ):
        with pytest.raises(HfcacheError):
            index.submit((Statement(sql),)).result()


@pytest.mark.parametrize("shape", ["empty", "duplicate", "unordered", "oversized"])
def test_direct_sql_batch_count_and_order_are_native_not_only_dto_guards(context, shape):
    index, _library, _jobs, controller, _path, _child, peer = context
    lease = ready(context)
    _report(controller, peer, lease, 3, progress("1"))
    transferred = {"item_ordinal": 0, "metric": "transferred_bytes", "value": "2", "total": None}
    verified = transferred | {"metric": "verification_read_bytes"}
    values = {
        "empty": [],
        "duplicate": [transferred, transferred],
        "unordered": [verified, transferred],
        "oversized": [transferred] * 201,
    }[shape]
    with pytest.raises(HfcacheError):
        index.submit(
            (
                Statement(
                    "INSERT INTO job_worker_messages SELECT ?,attempt_id,4,job_id,"
                    "execution_id,epoch,"
                    "worker_incarnation_id,target_id,archive_id,NULL,'progress',payload_digest,?,ack_json,"
                    "received_at FROM job_worker_messages WHERE attempt_id=? AND sequence=3",
                    (
                        new_run_id(),
                        json.dumps({"kind": "progress", "measurements": values}),
                        lease.scope.attempt_id,
                    ),
                ),
            )
        ).result()
    assert _rows(index, "SELECT last_sequence FROM job_attempts") == ((3,),)


def test_verifier_measurements_require_actual_before_hash_checkpoint(context):
    _index, _library, jobs, controller, companion, _child, _peer = context
    admitted = jobs.admit(
        JobCommand.VERIFY,
        JobVerificationSubmission(
            schema_version=1,
            namespace="jobs-v1",
            mode="revision",
            revision=f"{MODEL[0]}:{MODEL[1]}@{examples.SHA}",
        ),
        WRITER,
        "owned-verification-progress",
    )
    controller.resume()
    with _worker(companion) as (_verifier_child, peer):
        lease = _claim(controller, peer, role="verifier").lease
        identity = companion.stat()
        _report(
            controller,
            peer,
            lease,
            1,
            StartedPayload(
                kind="started", companion_device=identity.st_dev, companion_inode=identity.st_ino
            ),
            role="verifier",
        )
        payload = progress("1", metric="verification_read_bytes", ordinal=None)
        with pytest.raises(HfcacheError):
            _report(controller, peer, lease, 2, payload, role="verifier")
        _report(controller, peer, lease, 2, _checkpoint("verifying"), role="verifier")
        _report(controller, peer, lease, 3, payload, role="verifier")
        _report(
            controller,
            peer,
            lease,
            4,
            progress("2", metric="verification_read_bytes", ordinal=None, total="2"),
            role="verifier",
        )
    snapshot = JobObservations(jobs).snapshot(admitted.job.job_id)
    assert snapshot.measurements[0].item_ordinal is None
    assert snapshot.measurements[0].total == "2"
    assert snapshot.job.state == "running"
