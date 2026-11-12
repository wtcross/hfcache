"""INV-025: real SQL claims and kernel-observed workers preserve execution ownership."""

import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

import hfcache.read_database as database
from hfcache.errors import HfcacheError
from hfcache.identity import new_run_id
from hfcache.job_attempt_schema import JOB_ATTEMPT_SCHEMA, MAX_MESSAGE_BYTES
from hfcache.job_controller import ControllerLimits, JobController
from hfcache.job_execution import ExecutionCheckpoint
from hfcache.job_identity import JobCommand
from hfcache.job_models import JobVerificationSubmission
from hfcache.job_process import PeerProcess, observed_identity
from hfcache.job_progress_schema import JOB_PROGRESS_SCHEMA
from hfcache.job_protocol import (
    MAX_RESULT_BYTES,
    CheckpointPayload,
    Claimed,
    ClaimIdle,
    DrainPayload,
    HeartbeatPayload,
    JobProtocolError,
    OutcomePayload,
    ResolvedPayload,
    StartedPayload,
    TransactionPayload,
    WorkerClaim,
    WorkerHello,
    WorkerReport,
    canonical_bytes,
    payload_digest,
)
from hfcache.job_recovery_schema import JOB_RECOVERY_SCHEMA
from hfcache.job_schedule_schema import JOB_SCHEDULE_SCHEMA
from hfcache.models import format_timestamp
from hfcache.read_database import Migration, Statement
from hfcache.redaction import register_secret
from hfcache.reporting import Envelope, EnvelopeProblem, RepositoryRunResult, VerificationScope
from tests.fixtures import examples
from tests.unit.test_job_state import WRITER, _admit, _open
from tests.unit.test_library_state import ADMIN, DATASET, MODEL, _edit, _rows

if TYPE_CHECKING:
    from hfcache.job_protocol import WorkerRole

KEY = b"owned deterministic controller key" * 2
WORKER = """
import fcntl, pathlib, sys
with pathlib.Path(sys.argv[1]).open('rb') as lease:
    fcntl.flock(lease, fcntl.LOCK_SH)
    print('ready', flush=True)
    sys.stdin.buffer.read()
"""


@contextmanager
def _worker(companion):
    child = subprocess.Popen(
        [sys.executable, "-I", "-c", WORKER, str(companion)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    peer = None
    try:
        assert child.stdout is not None
        assert child.stdout.readline() == b"ready\n"
        identity = observed_identity(new_run_id(), pid=child.pid)
        peer = PeerProcess(identity, os.pidfd_open(child.pid))
        yield child, peer
    finally:
        if child.stdin is not None:
            child.stdin.close()
            child.stdin = None
        child.communicate(timeout=10)
        if peer is not None:
            peer.close()


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setattr(
        database,
        "MIGRATIONS",
        (
            *database.MIGRATIONS[:6],
            Migration(JOB_ATTEMPT_SCHEMA),
            Migration(JOB_PROGRESS_SCHEMA),
            Migration(JOB_RECOVERY_SCHEMA),
            Migration(JOB_SCHEDULE_SCHEMA),
        ),
    )
    companion = tmp_path / "companion"
    companion.touch(mode=0o600)
    with _open(tmp_path) as (index, library, jobs):
        controller = JobController(
            jobs,
            worker_secret=KEY,
            intent_lock_path=companion,
            authorize=lambda _principal, _command: True,
            limits=ControllerLimits(drain_seconds=0.05),
        )
        try:
            with _worker(companion) as (child, peer):
                yield index, library, jobs, controller, companion, child, peer
        finally:
            controller.close()


def _claim(controller, peer, *, role: WorkerRole = "writer"):
    return controller.claim(
        WorkerClaim(
            schema_version=1,
            action="claim",
            progress_version=1,
            recovery_version=1,
            role=role,
            worker=peer.identity,
            binding=controller.binding,
        ),
        peer,
    )


def _lease(context, *, command=JobCommand.SYNC):
    _index, _library, jobs, controller, _path, _child, peer = context
    admission = _admit(jobs, command=command)
    controller.resume()
    reply = _claim(controller, peer)
    assert isinstance(reply, Claimed)
    assert reply.lease.scope.job_id == admission.job.job_id
    return reply.lease


def _report(  # noqa: PLR0913 - independent owned protocol fixture dimensions
    controller, peer, lease, sequence, payload, *, ordinal=None, role="writer"
):
    message = WorkerReport(
        schema_version=1,
        action="report",
        scope=lease.scope.model_copy(update={"item_ordinal": ordinal}),
        capability=lease.capability,
        sequence=sequence,
        payload=payload,
    )
    return message, controller.report(message, peer, role=role)


def _started(context, lease):
    _index, _library, _jobs, controller, companion, _child, peer = context
    identity = companion.stat()
    return _report(
        controller,
        peer,
        lease,
        1,
        StartedPayload(
            kind="started", companion_device=identity.st_dev, companion_inode=identity.st_ino
        ),
    )


def _attempt(index):
    return _rows(
        index, "SELECT state,last_sequence,heartbeat_sequence,claim_sealed FROM job_attempts"
    )


def _preflight(lease, *, command="sync", run_id=None):
    now = format_timestamp(datetime.now(UTC))
    return Envelope(
        command=command,
        started_at=now,
        completed_at=now,
        run_id=lease.domain_run_id if run_id is None else run_id,
        exit_code=30,
        outcome="failed",
        data={},
        errors=(EnvelopeProblem(code="HFSYN001", message="owned preflight refusal"),),
    )


def _checkpoint(phase, *, repository=MODEL, transaction=None):
    values = {
        "phase": phase,
        "repository_type": repository[0],
        "repository_id": repository[1],
        "commit_sha": examples.SHA,
    }
    if phase != "transferring":
        values.update(
            transaction_id=transaction,
            publication_id=examples.PUBLICATION,
            publication_generation=1,
            manifest_sha256=examples.MANIFEST_DIGEST,
            manifest_path="manifests/owned.json",
            tree_path="trees/owned",
            revision_ref_path="refs/owned.json",
            current_ref_path="refs/current.json",
        )
    return CheckpointPayload(
        kind="checkpoint", checkpoint=ExecutionCheckpoint.model_validate(values)
    )


def _domain_result(lease, *, repositories=None, failed=False, verify=False):
    moment = datetime.now(UTC)
    now = format_timestamp(moment)
    values = {
        "command": "verify --revision" if verify else "sync",
        "run_id": lease.domain_run_id,
        "config_fingerprint": lease.config_fingerprint,
        "archive_id": lease.intent.archive_id,
        "started_at": moment,
        "completed_at": moment,
        "exit_code": 30 if failed else 0,
        "outcome": "failed" if failed else "success",
        "errors": ("HFSYN001",) if failed else (),
    }
    if verify:
        report = examples.verification_report().model_copy(
            update=values
            | {
                "mode": "revision",
                "findings": (),
                "scope": VerificationScope(repositories=1, revisions=1),
                "verification_outcome": "clean",
            }
        )
    else:
        report = examples.run_report().model_copy(
            update=values | {"repositories": repositories or ()}
        )
    return Envelope(
        command=values["command"],
        run_id=lease.domain_run_id,
        started_at=now,
        completed_at=now,
        exit_code=30 if failed else 0,
        outcome="failed" if failed else "success",
        errors=(EnvelopeProblem(code="HFSYN001", message="owned failure"),) if failed else (),
        data=report.to_payload() | {"report": "runs/owned-report.json"},
    )


def test_controller_starts_paused_claim_is_one_atomic_frozen_complete_unit(context):
    index, library, jobs, controller, _path, _child, peer = context
    admitted = _admit(jobs)
    paused = _claim(controller, peer)
    assert isinstance(paused, ClaimIdle)
    assert paused.reason == "paused"
    assert jobs.get(admitted.job.job_id).job.state == "queued"
    controller.resume()
    reply = _claim(controller, peer)
    assert isinstance(reply, Claimed)
    lease = reply.lease
    assert lease.metadata is not None
    assert lease.metadata == library.metadata_snapshot().model_copy(
        update={"observed_at": lease.metadata.observed_at}
    )
    assert lease.attempt_state == "claimed"
    assert lease.last_sequence == 0
    assert lease.intent == jobs.get(admitted.job.job_id).intent
    assert jobs.get(admitted.job.job_id).job.state == "running"
    assert _attempt(index) == (("claimed", 0, 0, 1),)
    history = jobs.history(admitted.job.job_id)
    assert [event.kind for event in history.events] == ["admitted", "attempt"]
    assert history.events[-1].data.action == "claimed"
    rows = _rows(index, "SELECT metadata_json,metadata_digest,token_digest FROM job_attempts")
    assert hashlib.sha256(rows[0][0].encode()).hexdigest() == rows[0][1]
    assert lease.capability != rows[0][2]
    assert lease.capability not in repr(rows)


def test_same_claim_returns_same_capability_domain_run_and_captured_metadata_after_edits(context):
    _index, library, jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    library.save(_edit(library, tags=("later",)), ADMIN)
    reply = _claim(controller, peer)
    assert isinstance(reply, Claimed)
    assert reply.lease == lease
    assert jobs.get(lease.scope.job_id).intent == lease.intent
    assert reply.lease.metadata is not None
    frozen = next(
        entry
        for entry in reply.lease.metadata.entries
        if (entry.repository_type, entry.repository_id) == MODEL
    )
    current = next(
        entry
        for entry in library.metadata_snapshot().entries
        if (entry.repository_type, entry.repository_id) == MODEL
    )
    assert frozen.tags != current.tags


def test_reopening_controller_reuses_physical_registry_and_preserves_logical_attempt(context):
    index, _library, jobs, controller, companion, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    original_binding = controller.binding
    controller.close()
    replacement = JobController(
        jobs,
        worker_secret=KEY,
        intent_lock_path=companion,
        authorize=lambda _principal, _command: True,
    )
    try:
        assert replacement.binding == original_binding
        assert replacement.controller_incarnation_id == controller.controller_incarnation_id
        assert _rows(
            index, "SELECT COUNT(*) FROM execution_incarnations WHERE role='controller'"
        ) == ((1,),)
        resumed = _claim(replacement, peer)
        assert isinstance(resumed, Claimed)
        assert resumed.lease.attempt_state == "running"
        assert resumed.lease.last_sequence == 1
        assert resumed.lease.capability == lease.capability
        assert resumed.lease.metadata == lease.metadata
        assert resumed.lease.domain_run_id == lease.domain_run_id
        assert _rows(index, "SELECT mode FROM execution_control") == (("paused",),)
    finally:
        replacement.close()


def test_racing_workers_get_one_global_workflow_including_verifier_role(context):
    index, _library, jobs, controller, companion, _child, peer = context
    _admit(jobs)
    controller.resume()
    with _worker(companion) as (_other_child, other):
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda candidate: _claim(controller, candidate), (peer, other)))
        assert sum(isinstance(reply, Claimed) for reply in replies) == 1
        assert [reply.reason for reply in replies if isinstance(reply, ClaimIdle)] == ["busy"]
        with _worker(companion) as (_verifier_child, verifier):
            assert _claim(controller, verifier, role="verifier").reason == "busy"
    assert _rows(index, "SELECT COUNT(*) FROM job_attempts") == ((1,),)
    assert _rows(index, "SELECT claim_epoch FROM execution_control") == ((1,),)


def test_fresh_authorization_refusal_preserves_queue_and_claimed_dispatch(context):
    index, _library, jobs, controller, _path, _child, peer = context
    admission = _admit(jobs)
    controller.resume()
    controller._authorize = lambda _principal, _command: False
    assert _claim(controller, peer).reason == "authorization"
    assert jobs.get(admission.job.job_id).job.state == "queued"
    assert _rows(index, "SELECT COUNT(*) FROM job_attempts") == ((0,),)
    controller._authorize = lambda _principal, _command: True
    lease = _claim(controller, peer).lease
    controller._authorize = lambda _principal, _command: False
    assert _claim(controller, peer).reason == "authorization"
    assert _attempt(index) == (("claimed", 0, 0, 1),)
    assert lease.last_sequence == 0


@pytest.mark.parametrize("mode", ["paused", "draining"])
def test_claimed_grant_replay_cannot_dispatch_while_current_control_is_stopped(context, mode):
    index, _library, _jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    index.submit((Statement("UPDATE execution_control SET mode=?", (mode,)),)).result()
    reply = _claim(controller, peer)
    assert isinstance(reply, ClaimIdle)
    assert reply.reason == mode
    assert _attempt(index) == (("claimed", 0, 0, 1),)
    assert _rows(index, "SELECT attempt_id,domain_run_id FROM job_attempts") == (
        (lease.scope.attempt_id, lease.domain_run_id),
    )


def test_evidence_capacity_refusal_cannot_commit_a_partial_claim(context):
    index, _library, jobs, controller, _path, _child, peer = context
    admission = _admit(jobs)
    assert _claim(controller, peer).reason == "paused"
    controller.resume()
    controller.limits = ControllerLimits(max_bytes=1)
    assert _claim(controller, peer).reason == "metadata_capacity"
    assert jobs.get(admission.job.job_id).job.state == "queued"
    assert _rows(index, "SELECT claim_epoch FROM execution_control") == ((0,),)
    assert _rows(index, "SELECT COUNT(*) FROM job_attempts") == ((0,),)


def test_started_requires_real_shared_companion_lease_and_exact_inode(context):
    index, _library, _jobs, controller, companion, _child, peer = context
    lease = _lease(context)
    stat = companion.stat()
    with pytest.raises(JobProtocolError):
        _report(
            controller,
            peer,
            lease,
            1,
            StartedPayload(
                kind="started", companion_device=stat.st_dev, companion_inode=stat.st_ino + 1
            ),
        )
    assert _attempt(index) == (("claimed", 0, 0, 1),)
    message, ack = _started(context, lease)
    assert ack.sequence == 1
    assert ack.payload_digest == payload_digest(message.payload)
    assert _attempt(index) == (("running", 1, 1, 1),)


def test_exact_duplicate_race_preserves_original_ack_and_one_event(context):
    index, _library, jobs, controller, companion, _child, peer = context
    lease = _lease(context)
    stat = companion.stat()
    report = WorkerReport(
        schema_version=1,
        action="report",
        scope=lease.scope,
        capability=lease.capability,
        sequence=1,
        payload=StartedPayload(
            kind="started", companion_device=stat.st_dev, companion_inode=stat.st_ino
        ),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        acks = list(pool.map(lambda _n: controller.report(report, peer, role="writer"), range(2)))
    assert acks[0] == acks[1]
    controller.stop_accepting()
    assert controller.report(report, peer, role="writer") == acks[0]
    assert acks[0].control == "continue"
    assert _attempt(index) == (("running", 1, 1, 1),)
    assert _rows(index, "SELECT COUNT(*) FROM job_worker_messages") == ((1,),)
    assert len(jobs.history(lease.scope.job_id).events) == 3


@pytest.mark.parametrize("change", ["capability", "epoch", "sequence", "role", "ordinal"])
def test_invalid_report_never_advances_sql_or_gets_duplicate_ack(context, change):
    index, _library, _jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    original, _ack = _started(context, lease)
    data = original.model_dump(mode="json")
    role = "writer"
    if change == "capability":
        data["capability"] = "0" * 64
    elif change == "epoch":
        data["scope"]["epoch"] += 1
    elif change == "sequence":
        data["sequence"] = 3
    elif change == "role":
        role = "verifier"
    else:
        data["scope"]["item_ordinal"] = 0
    with pytest.raises(HfcacheError):
        controller.report(WorkerReport.model_validate_json(json.dumps(data)), peer, role=role)
    assert _attempt(index) == (("running", 1, 1, 1),)
    assert _rows(index, "SELECT COUNT(*) FROM job_worker_messages") == ((1,),)


def test_conflicting_duplicate_and_gap_refuse_without_poisoning_sql_owner(context):
    index, _library, _jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    with pytest.raises(JobProtocolError):
        _report(controller, peer, lease, 1, HeartbeatPayload(kind="heartbeat"))
    with pytest.raises(JobProtocolError):
        _report(controller, peer, lease, 3, HeartbeatPayload(kind="heartbeat"))
    _, ack = _report(controller, peer, lease, 2, HeartbeatPayload(kind="heartbeat"))
    assert ack.sequence == 2
    assert _attempt(index) == (("running", 2, 2, 1),)


def test_resolved_sha_is_committed_before_transfer_and_never_retargeted(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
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
    item = jobs.get(lease.scope.job_id).items[0]
    assert item.state == "resolving"
    assert item.commit_sha == examples.SHA
    _report(
        controller,
        peer,
        lease,
        3,
        CheckpointPayload(
            kind="checkpoint",
            checkpoint=ExecutionCheckpoint(
                phase="transferring",
                repository_type=MODEL[0],
                repository_id=MODEL[1],
                commit_sha=examples.SHA,
            ),
        ),
        ordinal=0,
    )
    with pytest.raises(JobProtocolError):
        _report(
            controller,
            peer,
            lease,
            4,
            ResolvedPayload(
                kind="resolved",
                repository_type=MODEL[0],
                repository_id=MODEL[1],
                commit_sha=examples.OTHER_SHA,
            ),
            ordinal=0,
        )
    assert jobs.get(lease.scope.job_id).items[0].commit_sha == examples.SHA
    assert _rows(index, "SELECT phase FROM job_attempt_checkpoints ORDER BY sequence") == (
        ("resolving",),
        ("transferring",),
    )
    reply = _claim(controller, peer)
    assert reply.lease.resolved[0].commit_sha == examples.SHA


def test_original_preflight_failure_is_atomic_terminal_without_fake_sha_or_transfer(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    envelope = _preflight(lease)
    message, ack = _report(
        controller, peer, lease, 2, OutcomePayload(kind="outcome", envelope=envelope)
    )
    detail = jobs.get(lease.scope.job_id)
    assert detail.job.state == "failed"
    assert detail.items[0].state == "failed"
    assert detail.items[0].commit_sha is None
    assert _attempt(index) == (("failed", 2, 2, 1),)
    assert _rows(index, "SELECT phase,commit_sha FROM job_attempt_checkpoints") == (
        ("failed", None),
    )
    stored = _rows(index, "SELECT result,digest FROM job_results")[0]
    assert json.loads(stored[0]) == envelope.model_dump(mode="json")
    assert hashlib.sha256(stored[0].encode()).hexdigest() == stored[1]
    assert detail.job.terminal.result_digest == stored[1]
    assert controller.report(message, peer, role="writer") == ack


def test_foreign_domain_result_is_refused_without_ack_or_rewritten_outcome(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    with pytest.raises(JobProtocolError):
        _report(
            controller,
            peer,
            lease,
            2,
            OutcomePayload(kind="outcome", envelope=_preflight(lease, run_id=new_run_id())),
        )
    assert _attempt(index) == (("running", 1, 1, 1),)
    assert jobs.get(lease.scope.job_id).job.state == "running"
    assert _rows(index, "SELECT COUNT(*) FROM job_attempt_results") == ((0,),)


def test_suspicion_and_drain_keep_global_slot_and_accept_reports(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    future = datetime.now(UTC) + timedelta(hours=1)
    controller._clock = lambda: future
    assert controller.mark_suspect() == 1
    assert controller.mark_suspect() == 0
    assert _attempt(index)[0][0] == "uncertain"
    assert jobs.get(lease.scope.job_id).job.state == "needs_attention"
    with pytest.raises(JobProtocolError):
        controller.drain()
    _, ack = _report(controller, peer, lease, 2, HeartbeatPayload(kind="heartbeat"))
    assert ack.control == "drain"
    assert _attempt(index)[0][0] == "uncertain"
    assert _rows(index, "SELECT COUNT(*) FROM job_attempts") == ((1,),)


def test_worker_drain_records_attention_instead_of_fabricating_cancellation(context):
    _index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    _, ack = _report(controller, peer, lease, 2, DrainPayload(kind="drain"))
    assert ack.control == "drain"
    detail = jobs.get(lease.scope.job_id)
    assert detail.job.state == "needs_attention"
    assert detail.job.terminal is None
    assert detail.items[0].state == "queued"


def test_only_real_exited_process_and_empty_group_produce_stopped_fact(context):
    index, _library, jobs, controller, _path, child, _peer = context
    lease = _lease(context)
    _started(context, lease)
    assert controller.observe_stopped() is False
    assert _rows(index, "SELECT COUNT(*) FROM job_stop_evidence") == ((0,),)
    assert child.stdin is not None
    child.stdin.close()
    child.stdin = None
    child.communicate(timeout=10)
    assert controller.observe_stopped() is True
    assert _attempt(index)[0][0] == "uncertain"
    assert jobs.get(lease.scope.job_id).job.state == "needs_attention"
    assert _rows(index, "SELECT descendants_stopped FROM job_stop_evidence") == ((1,),)
    event_count = len(jobs.history(lease.scope.job_id).events)
    assert controller.observe_stopped() is True
    assert len(jobs.history(lease.scope.job_id).events) == event_count
    second = _admit(jobs, "owned-second-after-stop")
    controller.resume()
    with _worker(_path) as (_next_child, next_peer):
        reply = _claim(controller, next_peer)
        assert isinstance(reply, ClaimIdle)
        assert reply.reason == "busy"
    assert jobs.get(second.job.job_id).job.state == "queued"


def test_hello_binds_actual_worker_bootstrap_and_archive(context):
    _index, _library, _jobs, controller, _path, _child, peer = context
    hello = WorkerHello(
        schema_version=1,
        action="hello",
        progress_version=1,
        recovery_version=1,
        role="writer",
        worker=peer.identity,
        archive_id=controller.binding.archive_id,
        authority_digest=controller.authority_digest,
    )
    assert controller.hello(hello, peer).binding == controller.binding
    with pytest.raises(JobProtocolError):
        controller.hello(hello.model_copy(update={"authority_digest": "0" * 64}), peer)


def test_frozen_logic_restore_fence_rejects_previously_accepted_ack(context):
    index, _library, _jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    report, _ack = _started(context, lease)
    # Owned corruption fixture simulates a future selected generation; this
    # proves protocol fencing, not an operational restore transition.
    identifier = new_run_id()
    index.submit(
        (
            Statement("DROP TRIGGER execution_control_owner"),
            Statement(
                "INSERT INTO execution_epochs VALUES(?,?,?,'restore')",
                (identifier, controller.controller_id, format_timestamp(datetime.now(UTC))),
            ),
            Statement("UPDATE execution_control SET execution_id=?", (identifier,)),
        )
    ).result()
    with pytest.raises(JobProtocolError):
        controller.report(report, peer, role="writer")
    assert _attempt(index) == (("running", 1, 1, 1),)


def test_plan_has_no_fake_execution_items_and_closes_only_actual_original_result(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context, command=JobCommand.PLAN)
    _started(context, lease)
    assert jobs.get(lease.scope.job_id).items == ()
    _report(
        controller,
        peer,
        lease,
        2,
        OutcomePayload(kind="outcome", envelope=_preflight(lease, command="plan")),
    )
    assert jobs.get(lease.scope.job_id).job.state == "failed"
    assert _rows(index, "SELECT COUNT(*) FROM job_attempt_checkpoints") == ((0,),)
    assert canonical_bytes(jobs.get(lease.scope.job_id).intent) == canonical_bytes(lease.intent)


def test_retained_sync_success_has_no_transfer_and_preserves_original_terminal_result(context):
    index, _library, jobs, controller, _path, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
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
    detail = jobs.get(lease.scope.job_id)
    assert detail.job.state == "succeeded"
    assert detail.items[0].state == "succeeded"
    assert detail.job.terminal.report == "runs/owned-report.json"
    assert _rows(index, "SELECT phase,retained FROM job_attempt_checkpoints ORDER BY sequence") == (
        ("resolving", 0),
        ("reconciling", 1),
        ("succeeded", 1),
    )
    assert json.loads(_rows(index, "SELECT result FROM job_results")[0][0]) == envelope.model_dump(
        mode="json"
    )


def test_prepared_failure_keeps_uncertain_slot_but_preserves_successful_sibling(context):
    index, library, jobs, controller, _path, _child, peer = context
    library.save(_edit(library, identity=DATASET, enabled=True), ADMIN)
    lease = _lease(context)
    _started(context, lease)
    entries = lease.intent.entries
    sequence = 2
    for ordinal, entry in enumerate(entries):
        repository = entry.repository.key
        _report(
            controller,
            peer,
            lease,
            sequence,
            ResolvedPayload(
                kind="resolved",
                repository_type=entry.repository.type,
                repository_id=repository[1],
                commit_sha=examples.SHA,
            ),
            ordinal=ordinal,
        )
        sequence += 1
        if ordinal == 0:
            _report(
                controller,
                peer,
                lease,
                sequence,
                _checkpoint("retained_reference", repository=repository),
                ordinal=ordinal,
            )
            sequence += 1
        else:
            _report(
                controller,
                peer,
                lease,
                sequence,
                _checkpoint("transferring", repository=repository),
                ordinal=ordinal,
            )
            sequence += 1
            _report(
                controller,
                peer,
                lease,
                sequence,
                TransactionPayload(kind="transaction", transaction_id=examples.TRANSACTION),
            )
            sequence += 1
            _report(
                controller,
                peer,
                lease,
                sequence,
                _checkpoint("prepared", repository=repository, transaction=examples.TRANSACTION),
                ordinal=ordinal,
            )
            sequence += 1
    rows = tuple(
        sorted(
            (
                RepositoryRunResult(
                    repository_type=entry.repository.type,
                    repository_id=entry.repository.id,
                    requested_revision=entry.repository.revision,
                    resolved_commit_sha=examples.SHA,
                    publication_id=examples.PUBLICATION if ordinal == 0 else None,
                    status="skipped" if ordinal == 0 else "failed",
                    errors=() if ordinal == 0 else ("HFSYN001",),
                )
                for ordinal, entry in enumerate(entries)
            ),
            key=lambda row: (row.repository_type, row.repository_id),
        )
    )
    envelope = _domain_result(lease, repositories=rows, failed=True)
    _report(controller, peer, lease, sequence, OutcomePayload(kind="outcome", envelope=envelope))
    detail = jobs.get(lease.scope.job_id)
    assert detail.job.state == "needs_attention"
    assert [item.state for item in detail.items] == ["succeeded", "prepared"]
    assert detail.job.terminal is None
    assert _attempt(index)[0][0] == "uncertain"
    assert _rows(index, "SELECT COUNT(*) FROM job_results") == ((0,),)
    assert json.loads(
        _rows(index, "SELECT result FROM job_attempt_results")[0][0]
    ) == envelope.model_dump(mode="json")
    assert _rows(index, "SELECT transaction_id FROM job_attempt_transactions") == (
        (examples.TRANSACTION,),
    )


@pytest.mark.parametrize(
    ("has_findings", "exit_code", "error_evidence", "state"),
    [
        (False, 0, False, "succeeded"),
        (True, 40, False, "failed"),
        (True, 0, False, "needs_attention"),
        (False, 40, False, "needs_attention"),
        (False, 0, True, "needs_attention"),
    ],
)
def test_revision_verify_claim_has_no_items_and_classifies_matching_evidence(
    context, has_findings, exit_code, error_evidence, state
):
    index, _library, jobs, controller, companion, _child, _peer = context
    request = JobVerificationSubmission(
        schema_version=1,
        namespace="jobs-v1",
        mode="revision",
        revision=f"{MODEL[0]}:{MODEL[1]}@{examples.SHA}",
    )
    admission = jobs.admit(JobCommand.VERIFY, request, WRITER, "owned-verify")
    controller.resume()
    with _worker(companion) as (_verifier_child, peer):
        reply = _claim(controller, peer, role="verifier")
        assert isinstance(reply, Claimed)
        lease = reply.lease
        assert lease.metadata is None
        assert lease.intent.entries == ()
        assert jobs.get(admission.job.job_id).items == ()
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
        _report(controller, peer, lease, 2, _checkpoint("verifying"), role="verifier")
        envelope = _domain_result(lease, verify=True)
        body = envelope.model_dump(mode="json")
        finding = examples.verification_report().findings[0].model_dump(mode="json")
        finding.update(repository_type=MODEL[0], repository_id=MODEL[1])
        body["data"].update(
            findings=[finding] if has_findings else [],
            verification_outcome="failed" if has_findings else "clean",
            exit_code=exit_code,
            outcome="failed" if exit_code else "success",
            errors=["HFVER004"] if exit_code or error_evidence else [],
        )
        body.update(
            exit_code=exit_code,
            outcome="failed" if exit_code else "success",
            errors=[{"code": "HFVER004", "message": "owned verification failure"}]
            if exit_code or error_evidence
            else [],
        )
        envelope = Envelope.model_validate_json(json.dumps(body))
        _report(
            controller,
            peer,
            lease,
            3,
            OutcomePayload(kind="outcome", envelope=envelope),
            role="verifier",
        )
    detail = jobs.get(admission.job.job_id)
    assert detail.job.state == state
    assert (detail.job.terminal is None) == (state == "needs_attention")
    assert json.loads(_rows(index, "SELECT result FROM job_attempt_results")[0][0]) == (
        envelope.model_dump(mode="json")
    )
    assert _rows(index, "SELECT COUNT(*) FROM job_results") == (
        (0 if state == "needs_attention" else 1,),
    )
    assert _rows(index, "SELECT ordinal,phase FROM job_attempt_checkpoints") == (
        (None, "verifying"),
    )


def test_restarted_report_without_claim_retains_real_peer_for_later_stop_proof(context):
    index, _library, jobs, controller, companion, child, peer = context
    lease = _lease(context)
    _started(context, lease)
    controller.close()
    replacement = JobController(
        jobs,
        worker_secret=KEY,
        intent_lock_path=companion,
        authorize=lambda _principal, _command: True,
    )
    try:
        _report(replacement, peer, lease, 2, HeartbeatPayload(kind="heartbeat"))
        assert replacement.observe_stopped() is False
        assert child.stdin is not None
        child.stdin.close()
        child.stdin = None
        child.communicate(timeout=10)
        assert replacement.observe_stopped() is True
        assert _rows(index, "SELECT COUNT(*) FROM job_stop_evidence") == ((1,),)
    finally:
        replacement.close()


def test_late_credential_collision_refuses_captured_metadata_without_rewriting_lease(context):
    index, library, _jobs, controller, _companion, _child, peer = context
    label = "owned-metadata-collision-" + new_run_id()
    library.save(_edit(library, identity=DATASET, tags=(label,)), ADMIN)
    lease = _lease(context)
    before = _rows(index, "SELECT metadata_json,metadata_digest FROM job_attempts")
    register_secret(label)
    with pytest.raises(HfcacheError) as refused:
        _claim(controller, peer)
    assert refused.value.problems[0].code == "HFAPI009"
    assert _rows(index, "SELECT metadata_json,metadata_digest FROM job_attempts") == before
    assert lease.metadata is not None
    assert any(label in entry.tags for entry in lease.metadata.entries)


def test_reports_before_started_and_fresh_second_started_never_create_execution_evidence(context):
    index, _library, _jobs, controller, companion, _child, peer = context
    lease = _lease(context)
    with pytest.raises(JobProtocolError):
        _report(
            controller,
            peer,
            lease,
            1,
            ResolvedPayload(
                kind="resolved",
                repository_type=MODEL[0],
                repository_id=MODEL[1],
                commit_sha=examples.SHA,
            ),
            ordinal=0,
        )
    _started(context, lease)
    identity = companion.stat()
    with pytest.raises(JobProtocolError):
        _report(
            controller,
            peer,
            lease,
            2,
            StartedPayload(
                kind="started", companion_device=identity.st_dev, companion_inode=identity.st_ino
            ),
        )
    assert _attempt(index) == (("running", 1, 1, 1),)
    assert _rows(index, "SELECT COUNT(*) FROM job_attempt_checkpoints") == ((0,),)


def test_message_backpressure_preserves_exact_ack_and_never_evicts_or_advances(context):
    index, _library, _jobs, controller, _companion, _child, peer = context
    lease = _lease(context)
    message, ack = _started(context, lease)
    controller.limits = ControllerLimits(max_messages=1)
    assert controller.report(message, peer, role="writer") == ack
    with pytest.raises(HfcacheError) as refused:
        _report(controller, peer, lease, 2, HeartbeatPayload(kind="heartbeat"))
    assert refused.value.problems[0].code == "HFAPI005"
    assert _attempt(index) == (("running", 1, 1, 1),)
    assert _rows(index, "SELECT COUNT(*) FROM job_worker_messages") == ((1,),)
    controller.limits = ControllerLimits()
    _, accepted = _report(controller, peer, lease, 2, HeartbeatPayload(kind="heartbeat"))
    assert accepted.sequence == 2


def test_fresh_authorization_runs_without_sql_lease_and_observes_stable_admitted_principal(context):
    index, _library, jobs, controller, _companion, _child, peer = context
    admission = _admit(jobs)
    observed = []

    def authorize(principal, command):
        assert index.metrics()["active_readers"] == 0
        assert jobs.get(admission.job.job_id).job.principal == principal
        observed.append((principal, command))
        return True

    controller._authorize = authorize
    controller.resume()
    assert isinstance(_claim(controller, peer), Claimed)
    assert len(observed) == 1
    assert observed[0][1] is JobCommand.SYNC


def test_raw_capability_and_worker_key_cannot_be_persisted_in_original_outcome(context):
    index, _library, _jobs, controller, _companion, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    for raw in (lease.capability, KEY.decode()):
        envelope = _preflight(lease).model_copy(update={"data": {"unsafe": raw}})
        with pytest.raises(HfcacheError) as refused:
            _report(controller, peer, lease, 2, OutcomePayload(kind="outcome", envelope=envelope))
        assert refused.value.problems[0].code == "HFAPI006"
        assert _attempt(index) == (("running", 1, 1, 1),)
        assert _rows(index, "SELECT COUNT(*) FROM job_attempt_results") == ((0,),)


def test_exact_four_mib_original_envelope_fits_only_fixed_outcome_wrapper_allowance(context):
    index, _library, jobs, controller, _companion, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    empty = _preflight(lease).model_copy(
        update={"errors": (EnvelopeProblem(code="HFSYN001", message=""),)}
    )
    padding = MAX_RESULT_BYTES - len(canonical_bytes(empty))
    envelope = empty.model_copy(
        update={"errors": (EnvelopeProblem(code="HFSYN001", message="x" * padding),)}
    )
    original = canonical_bytes(envelope)
    assert len(original) == MAX_RESULT_BYTES
    payload = OutcomePayload(kind="outcome", envelope=envelope)
    body = canonical_bytes(payload)
    assert 0 < len(body) - len(original) <= 64
    assert MAX_MESSAGE_BYTES == MAX_RESULT_BYTES + 64
    _report(controller, peer, lease, 2, payload)
    observed = _rows(index, "SELECT payload_json FROM job_worker_messages WHERE sequence=2")[0][0]
    assert observed.encode() == body
    result = _rows(index, "SELECT result FROM job_results")[0][0]
    assert result.encode() == original
    assert jobs.get(lease.scope.job_id).job.state == "failed"


@pytest.mark.parametrize(
    "mutation",
    ["heartbeat", "resolved", "checkpoint", "transaction", "outcome", "drain", "suspicion", "stop"],
)
def test_global_byte_budget_blocks_every_evidence_unit_atomically_without_eviction(
    context, mutation
):
    index, _library, jobs, controller, _companion, child, peer = context
    lease = _lease(context)
    started, ack = _started(context, lease)
    sequence = 2
    if mutation == "checkpoint":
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
        sequence = 3
    if mutation == "stop":
        assert child.stdin is not None
        child.stdin.close()
        child.stdin = None
        child.communicate(timeout=10)
    before = {
        table: _rows(index, "SELECT COUNT(*) FROM " + table)
        for table in (
            "job_worker_messages",
            "job_attempt_checkpoints",
            "job_attempt_transactions",
            "job_attempt_results",
            "job_results",
            "job_stop_evidence",
            "job_events",
        )
    }
    state = _attempt(index)
    detail = jobs.get(lease.scope.job_id)
    controller.limits = ControllerLimits(max_bytes=1)
    if mutation != "stop":
        assert controller.report(started, peer, role="writer") == ack
    with pytest.raises(HfcacheError) as refused:  # noqa: PT012 - one selected mutation per case
        if mutation == "suspicion":
            controller._clock = lambda: datetime.now(UTC) + timedelta(hours=1)
            controller.mark_suspect()
        elif mutation == "stop":
            controller.observe_stopped()
        else:
            payload = {
                "heartbeat": HeartbeatPayload(kind="heartbeat"),
                "resolved": ResolvedPayload(
                    kind="resolved",
                    repository_type=MODEL[0],
                    repository_id=MODEL[1],
                    commit_sha=examples.SHA,
                ),
                "checkpoint": _checkpoint("transferring"),
                "transaction": TransactionPayload(
                    kind="transaction", transaction_id=examples.TRANSACTION
                ),
                "outcome": OutcomePayload(kind="outcome", envelope=_preflight(lease)),
                "drain": DrainPayload(kind="drain"),
            }[mutation]
            _report(
                controller,
                peer,
                lease,
                sequence,
                payload,
                ordinal=0 if mutation in {"resolved", "checkpoint"} else None,
            )
    assert refused.value.problems[0].code == "HFAPI005"
    assert _attempt(index) == state
    assert jobs.get(lease.scope.job_id) == detail
    assert {table: _rows(index, "SELECT COUNT(*) FROM " + table) for table in before} == before


def test_native_payload_above_fixed_wrapper_allowance_cannot_reach_controller_sql(context):
    _index, _library, _jobs, _controller, _companion, _child, _peer = context
    lease = _lease(context)
    empty = _preflight(lease).model_copy(
        update={"errors": (EnvelopeProblem(code="HFSYN001", message=""),)}
    )
    padding = MAX_RESULT_BYTES - len(canonical_bytes(empty)) + 65
    envelope = empty.model_copy(
        update={"errors": (EnvelopeProblem(code="HFSYN001", message="x" * padding),)}
    )
    with pytest.raises(ValueError, match="job outcome exceeds its result byte limit"):
        OutcomePayload(kind="outcome", envelope=envelope)


def test_large_original_repository_error_uses_compact_bound_classification_without_rewriting(
    context,
):
    index, _library, jobs, controller, _companion, _child, peer = context
    lease = _lease(context)
    _started(context, lease)
    message = "owned failure evidence " + "x" * (128 * 1024)
    row = RepositoryRunResult(
        repository_type=MODEL[0],
        repository_id=MODEL[1],
        requested_revision=lease.intent.entries[0].repository.revision,
        status="failed",
        errors=(message,),
    )
    envelope = _domain_result(lease, repositories=(row,), failed=True)
    original = canonical_bytes(envelope)
    assert len(original) < MAX_RESULT_BYTES
    _report(controller, peer, lease, 2, OutcomePayload(kind="outcome", envelope=envelope))
    assert jobs.get(lease.scope.job_id).job.state == "failed"
    stored = _rows(index, "SELECT result FROM job_attempt_results")[0][0]
    assert stored.encode() == original
    assert json.loads(stored)["data"]["repositories"][0]["errors"] == [message]
    evidence = _rows(index, "SELECT evidence_json FROM job_attempt_checkpoints")[0][0]
    assert len(evidence.encode()) < 2048
    fact = json.loads(evidence)
    assert fact["schema_version"] == 1
    assert fact["source"] == "validated_repository_result"
    assert (
        fact["row_digest"]
        == hashlib.sha256(canonical_bytes(row.model_dump(mode="json"))).hexdigest()
    )
    assert message not in evidence
