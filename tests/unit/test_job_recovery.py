"""Owned real SQLite/process stops and exact recovery decisions (INV-025)."""

import fcntl
import hashlib
import json
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest

from hfcache import locking, preflight
from hfcache.archive import initialize_archive
from hfcache.config import load_config
from hfcache.errors import HfcacheError, RequestError
from hfcache.job_action_models import JobCancellationSubmission
from hfcache.job_controller import ControllerLimits, JobController
from hfcache.job_identity import JobCommand
from hfcache.job_observation import JobObservations
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import (
    Claimed,
    DrainPayload,
    OutcomePayload,
    ResolvedPayload,
    TransactionPayload,
)
from hfcache.job_recovery import DescendantFence
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.models import format_timestamp
from hfcache.paths import ArchiveLayout
from hfcache.read_database import ReadIndex, Statement
from hfcache.reporting import RepositoryRunResult
from hfcache.server_config import ReadIndexConfig
from hfcache.storage import parse_mount_table
from tests.fixtures import examples
from tests.unit import test_database_job_process as process_fixtures
from tests.unit import test_job_controller as controller_fixtures
from tests.unit import test_job_state as state_fixtures
from tests.unit.test_job_controller import (
    KEY,
    _checkpoint,
    _claim,
    _domain_result,
    _lease,
    _report,
    _started,
    _worker,
)
from tests.unit.test_job_state import WRITER, _admit
from tests.unit.test_library_state import MODEL, _rows
from tests.unit.test_verification import nfs_line

_OWNED = {}


def test_queued_cancellation_has_truthful_aggregate_and_no_original_result(context):
    index, _library, jobs, _controller, _companion, _child, _peer = context
    admitted = _admit(jobs)
    request = JobCancellationSubmission(
        schema_version=1, namespace="jobs-v1", job_id=admitted.job.job_id
    )
    accepted = jobs.cancel(request, WRITER, "owned-queued-cancel")
    assert accepted.job.state.value == "cancelled"
    observed = JobObservations(jobs)
    outcome = observed.outcome(admitted.job.job_id)
    assert outcome.state.value == "cancelled"
    assert outcome.original_availability == "not_produced"
    assert outcome.attempts == ()
    with pytest.raises(RequestError) as missing:
        observed.result(admitted.job.job_id)
    assert missing.value.status_code == 409
    assert missing.value.problems[0].code == "HFAPI015"
    assert _rows(index, "SELECT count(*) FROM job_attempts") == ((0,),)
    assert _rows(index, "SELECT count(*) FROM job_results") == ((0,),)


def _joined_failure(context):
    _index, _library, _jobs, controller, _path, _child, peer = context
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
    row = RepositoryRunResult(
        repository_type=MODEL[0],
        repository_id=MODEL[1],
        requested_revision=lease.intent.entries[0].repository.revision,
        resolved_commit_sha=examples.SHA,
        status="failed",
        errors=("HFSYN001",),
    )
    _report(
        controller,
        peer,
        lease,
        3,
        OutcomePayload(
            kind="outcome", envelope=_domain_result(lease, repositories=(row,), failed=True)
        ),
    )
    return lease


@pytest.mark.parametrize("proof_kind", ["joined_retry", "reconciled_retry"])
def test_inactive_cancel_uses_exact_stopped_safe_proof_without_new_original(
    context, monkeypatch, proof_kind
):
    index, _library, jobs, controller, _companion, child, _peer = context
    if proof_kind == "joined_retry":
        lease = _joined_failure(context)
        assert child.poll() is None  # Completed operation, idle original daemon.
    else:
        _storage(context, monkeypatch)
        lease = _lease(context)
        _started(context, lease)
        _stop(child)
        controller._fencing = _fence
        assert controller.recover_stopped() == "retry_ready"
        controller._fencing = None  # Classification uses the saved proven stop.
    request = JobCancellationSubmission(
        schema_version=1, namespace="jobs-v1", job_id=lease.scope.job_id
    )
    accepted = jobs.cancel(request, WRITER, "inactive-cancel")
    assert accepted.job.state.value == "needs_attention"
    source = _rows(index, "SELECT proof_kind,source_digest FROM job_cancel_sources")[0]
    assert source[0] == proof_kind
    for kind, digest in (
        ("reconciled_retry" if proof_kind == "joined_retry" else "joined_retry", source[1]),
        (proof_kind, "f" * 64),
    ):
        with pytest.raises(HfcacheError):
            index.submit(
                (
                    Statement(
                        "INSERT INTO job_cancel_completions VALUES(?,?,?,?,?,?)",
                        (
                            lease.scope.job_id,
                            lease.scope.attempt_id,
                            accepted.action_id,
                            kind,
                            digest,
                            format_timestamp(datetime.now(UTC)),
                        ),
                    ),
                )
            ).result()
    before_capacity = _rows(
        index, "SELECT event_sequence FROM jobs WHERE job_id=?", (lease.scope.job_id,)
    )
    controller.limits = ControllerLimits(max_bytes=1)
    assert controller.reconcile_cancellations() == 0
    assert _rows(index, "SELECT count(*) FROM job_cancel_completions") == ((0,),)
    assert (
        _rows(index, "SELECT event_sequence FROM jobs WHERE job_id=?", (lease.scope.job_id,))
        == before_capacity
    )
    controller.limits = ControllerLimits()
    assert controller.reconcile_cancellations() == 1
    outcome = JobObservations(jobs).outcome(lease.scope.job_id)
    assert outcome.state.value == "cancelled"
    assert outcome.items[0].source == "no_publication"
    assert outcome.items[0].state.value == "cancelled"
    assert outcome.attempts[0].state.value == "stopped"
    assert outcome.original_availability == (
        "partial_only" if proof_kind == "joined_retry" else "not_produced"
    )
    terminal = jobs.get(lease.scope.job_id).job.terminal
    assert terminal.domain_run_id is None
    assert terminal.exit_code is None
    assert terminal.result_digest is None
    assert terminal.reconciliation_digest is not None
    before = _rows(index, "SELECT event_sequence FROM jobs WHERE job_id=?", (lease.scope.job_id,))
    assert controller.reconcile_cancellations() == 0
    assert jobs.cancel(request, WRITER, "inactive-cancel").action_id == accepted.action_id
    assert (
        _rows(index, "SELECT event_sequence FROM jobs WHERE job_id=?", (lease.scope.job_id,))
        == before
    )
    with pytest.raises(HfcacheError):
        index.submit(
            (Statement("UPDATE job_cancel_completions SET source_digest=?", ("e" * 64,)),)
        ).result()
    with pytest.raises(RequestError) as missing:
        JobObservations(jobs).result(lease.scope.job_id)
    assert missing.value.status_code == 409


def test_inactive_cancel_cannot_finish_during_another_active_archive_attempt(context):
    index, _library, jobs, controller, _companion, _child, peer = context
    lease = _joined_failure(context)
    other = _admit(jobs, key="other-active-archive-job", command=JobCommand.PLAN)
    controller._authorize = lambda _principal, command: command is JobCommand.PLAN
    assert _claim(controller, peer).lease.scope.job_id == other.job.job_id
    jobs.cancel(
        JobCancellationSubmission(schema_version=1, namespace="jobs-v1", job_id=lease.scope.job_id),
        WRITER,
        "inactive-with-active-owner",
    )
    assert controller.reconcile_cancellations() == 0
    assert jobs.get(lease.scope.job_id).job.state.value == "needs_attention"
    assert _rows(index, "SELECT count(*) FROM job_cancel_completions") == ((0,),)


@pytest.fixture(autouse=True)
def owned_fencing_registry():
    _OWNED.clear()
    yield
    _OWNED.clear()


def _register_owned(child, *, domain_worker=False):
    identity = observed_process_identity("0" * 32, child.pid)
    profile = (
        (Path(process_fixtures.__file__).parents[1] / "fixtures/job_process_worker.py").read_bytes()
        if domain_worker
        else controller_fixtures.WORKER.encode()
    )
    _OWNED[child.pid] = (child, identity, hashlib.sha256(profile).hexdigest())


def test_joined_pinned_failure_stops_only_completed_operation_while_daemon_lives(context):
    index, _library, jobs, controller, companion, child, peer = context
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
    row = RepositoryRunResult(
        repository_type=MODEL[0],
        repository_id=MODEL[1],
        requested_revision=lease.intent.entries[0].repository.revision,
        resolved_commit_sha=examples.SHA,
        status="failed",
        errors=("HFSYN001",),
    )
    _report(
        controller,
        peer,
        lease,
        3,
        OutcomePayload(
            kind="outcome", envelope=_domain_result(lease, repositories=(row,), failed=True)
        ),
    )
    assert child.poll() is None
    assert jobs.get(lease.scope.job_id).job.state == "needs_attention"
    assert _rows(index, "SELECT state FROM job_attempts") == (("stopped",),)
    assert _rows(index, "SELECT count(*) FROM job_stop_evidence") == ((0,),)
    with _worker(companion) as (_next, next_peer):
        assert _claim(controller, next_peer).lease.scope.job_id == lease.scope.job_id


@pytest.mark.parametrize(
    ("boundary", "expected"),
    [
        ("first-transfer", "hold"),
        ("prepared", "hold"),
        ("publishing", "hold"),
        ("committed", "hold"),
        ("before-outcome", "adopted"),
    ],
)
def test_actual_publication_crash_reopens_same_job_and_distinguishes_full_bookkeeping(  # noqa: PLR0915 - complete original crash lifetime
    tmp_path, monkeypatch, boundary, expected
):
    h = process_fixtures.Harness(tmp_path, "/management")
    try:
        h.start_controller(initialize=True)
        (h.runtime / "controls" / "allow-sync").touch()
        job = h.submit("sync", [process_fixtures.FIRST])
        child = h.worker("crashing", barrier=boundary, retry_seconds=0.05)
        h.barrier("crashing", boundary)
        _register_owned(child, domain_worker=True)
        child.kill()
        child.wait(timeout=5)
        h.stop.touch()
        assert h.controller is not None
        assert h.controller.wait(timeout=8) == 0, (h.runtime / "controller.log").read_text()
        config = load_config(h.config)
        settings = ReadIndexConfig.model_validate(
            {"profile": "indexed", "directory": str(h.database)}
        )
        monkeypatch.setattr(locking, "LOCK_DIRECTORY", h.runtime / "command-lock")
        table = parse_mount_table(h.mount.read_text())
        monkeypatch.setattr(preflight, "guarded", partial(preflight.guarded, table=table))
        with ReadIndex(
            settings, archive_root=h.root, archive_id=config.storage.archive_id
        ) as index:
            jobs = JobState(LibraryState(index, config))
            controller = JobController(
                jobs,
                worker_secret=h.secret.read_bytes(),
                intent_lock_path=h.companion,
                authorize=lambda _p, _c: True,
                fencing=_fence,
            )
            try:
                retained = {
                    str(p.relative_to(h.root)): p.read_bytes()
                    for p in h.root.rglob("*")
                    if p.is_file()
                }
                assert controller.recover_stopped() == expected
                detail = jobs.get(job)
                observed = JobObservations(jobs)
                outcome = observed.outcome(job)
                assert outcome.original_availability == "not_produced"
                assert _rows(index, "SELECT count(*) FROM job_attempt_results") == ((0,),)
                assert _rows(index, "SELECT count(*) FROM job_results") == ((0,),)
                if expected == "hold":
                    assert detail.job.state == "needs_attention"
                    assert outcome.attempts[0].state == "uncertain"
                    assert detail.job.terminal is None
                    assert retained == {
                        str(p.relative_to(h.root)): p.read_bytes()
                        for p in h.root.rglob("*")
                        if p.is_file()
                    }
                else:
                    assert detail.job.state == "succeeded"
                    assert outcome.items[0].source == "exact_publication"
                    assert detail.job.terminal.domain_run_id is None
                    assert detail.job.terminal.reconciliation_digest is not None
                    with pytest.raises(RequestError) as caught:
                        observed.result(job)
                    assert caught.value.status_code == 409
                    stored = _rows(index, "SELECT * FROM job_item_evidence")[0]
                    changed = (*stored[:7], "e" * 32, *stored[8:])
                    with pytest.raises(HfcacheError):
                        index.submit(
                            (
                                Statement("DROP TRIGGER preserve_job_item_evidence_DELETE"),
                                Statement("DELETE FROM job_item_evidence"),
                                Statement(
                                    "INSERT INTO job_item_evidence VALUES("
                                    + ",".join("?" for _ in changed)
                                    + ")",
                                    changed,
                                ),
                            )
                        ).result()
                    assert _rows(index, "SELECT * FROM job_item_evidence") == (stored,)
            finally:
                controller.close()
    finally:
        h.close()


@pytest.fixture
def context(tmp_path, monkeypatch):
    bootstrap = state_fixtures._bootstrap

    def owned_bootstrap(root):
        config = bootstrap(root)
        return config.model_copy(
            update={
                "storage": config.storage.model_copy(
                    update={"minimum_free_space_gib": 0, "minimum_free_space_percent": 0}
                )
            }
        )

    monkeypatch.setattr(state_fixtures, "_bootstrap", owned_bootstrap)
    yield from controller_fixtures.context._get_wrapped_function()(tmp_path)


def _storage(context, monkeypatch):
    _index, library, _jobs, _controller, companion, _child, _peer = context
    layout = ArchiveLayout(library.bootstrap.storage.archive_root)
    layout.root.mkdir()
    table = parse_mount_table(nfs_line(str(layout.root)))
    initialize_archive(layout, archive_id=examples.ARCHIVE_ID, table=table)
    monkeypatch.setattr(locking, "LOCK_DIRECTORY", companion.parent / "global-lock")
    monkeypatch.setattr(preflight, "guarded", partial(preflight.guarded, table=table))
    return layout


def _stop(child):
    _register_owned(child)
    assert child.stdin is not None
    child.stdin.close()
    child.stdin = None
    child.communicate(timeout=10)


def _fence(worker):
    # This exact owned fixture creates a single isolated process and no children.
    # Its successful wait joins that complete cohort; it claims no deployment
    # confinement or escaped-process protection for a real worker profile.
    owned = _OWNED.get(worker.pid)
    if owned is None:
        return None
    child, identity, profile_digest = owned
    if child.poll() is None or child.wait(timeout=0) is None:
        return None
    if identity.model_dump(exclude={"instance_id"}) != worker.model_dump(exclude={"instance_id"}):
        return None
    return DescendantFence(
        schema_version=1,
        worker=worker,
        coverage="protected-descendant-cohort",
        profile_digest=profile_digest,
        cohort_id=worker.instance_id,
        qualification="owned-process-fixture",
        descendants_stopped=True,
        observed_at=datetime.now(UTC),
    )


def test_real_joined_partial_retries_keep_successful_sibling_and_original_scopes(tmp_path):  # noqa: PLR0915 - full original partial retry and expiry proof
    h = process_fixtures.Harness(tmp_path, "/management")
    try:
        h.start_controller(initialize=True)
        (h.runtime / "controls" / "allow-sync").touch()
        job = h.submit("sync", [process_fixtures.FIRST, process_fixtures.SECOND])
        first = h.worker(
            "first-failed",
            mode="fail-transfer",
            fail_repository="organization/first-model",
            barrier="after-outcome",
            retry_seconds=0.05,
        )
        marker = h.barrier("first-failed", "after-outcome")
        assert first.poll() is None  # Original operation joined; daemon still alive.
        detail = h.detail(job)
        assert detail["job"]["state"] == "needs_attention"
        assert [i["state"] for i in detail["items"]] == ["needs_attention", "succeeded"]
        original_intent = detail["intent"]
        h.head.write_text(process_fixtures.SHA_B)
        for number in (2, 3):
            child = h.worker(
                f"retry-{number}",
                mode="fail-transfer",
                fail_repository="organization/first-model",
                retry_seconds=0.05,
            )
            h.finished(child, f"retry-{number}")
        detail = h.terminal(job)
        assert detail["intent"] == original_intent
        assert detail["job"]["state"] == "failed"
        assert detail["job"]["terminal"]["domain_run_id"] is None
        assert detail["job"]["terminal"]["reconciliation_digest"] is not None
        assert (
            h.request("GET", process_fixtures.JOBS + "/" + job + "/result", reader=True).status_code
            == 409
        )
        attempts = h.sql(
            "SELECT a.attempt_id,a.attempt_number,a.config_fingerpri"
            "nt,w.work_json,ar.result FROM job_attempts a JOIN job_a"
            "ttempt_work w USING(attempt_id) JOIN job_attempt_result"
            "s ar USING(attempt_id) WHERE a.job_id=? ORDER BY a.atte"
            "mpt_number",
            (job,),
        )
        assert len(attempts) == 3
        assert len({a["config_fingerprint"] for a in attempts}) == 1
        assert [
            __import__("json").loads(a["work_json"])["selected_ordinals"] for a in attempts
        ] == [[0, 1], [0], [0]]
        assert [
            len(__import__("json").loads(a["result"])["data"]["repositories"]) for a in attempts
        ] == [2, 1, 1]
        for number in (2, 3):
            facts = [r for r in h.observations(f"retry-{number}") if r["kind"] == "facts"]
            assert facts
            assert all(
                r["sha"] == process_fixtures.SHA_A and r["repository"] == process_fixtures.FIRST
                for r in facts
            )
        marker.with_name(marker.name + ".release").touch()
        h.finished(first, "first-failed")
        h.stop.touch()
        assert h.controller is not None
        assert h.controller.wait(timeout=8) == 0
        config = load_config(h.config)
        settings = ReadIndexConfig.model_validate(
            {"profile": "indexed", "directory": str(h.database)}
        )
        with ReadIndex(
            settings, archive_root=h.root, archive_id=config.storage.archive_id
        ) as index:
            observed = JobObservations(JobState(LibraryState(index, config)))
            before = observed.outcome(job)
            assert before.original_availability == "partial_only"
            for attempt in attempts:
                original = observed.attempt_result(job, attempt["attempt_id"])
                assert original.envelope.model_dump(mode="json") == json.loads(attempt["result"])
            assert observed.expire_history(datetime.now(UTC) + timedelta(days=31)) == 1
            expired = observed.outcome(job)
            assert expired.original_availability == "expired"
            assert expired.items == before.items
            assert expired.attempts == before.attempts
            with pytest.raises(RequestError) as caught:
                observed.attempt_result(job, attempts[0]["attempt_id"])
            assert caught.value.status_code == 410
    finally:
        h.close()


def test_live_owner_and_default_closed_fence_cannot_release_global_slot(context, monkeypatch):
    index, _library, _jobs, controller, _companion, child, _peer = context
    _storage(context, monkeypatch)
    lease = _lease(context)
    _started(context, lease)
    controller._fencing = _fence
    assert controller.recover_stopped() == "hold"
    _stop(child)
    controller._fencing = None
    assert controller.recover_stopped() == "hold"
    assert _rows(index, "SELECT state FROM job_attempts") == (("running",),)
    assert _rows(index, "SELECT count(*) FROM job_recovery_records") == ((0,),)


def test_original_stopped_unpublished_attempt_retries_same_job_pin_and_full_config(
    context, monkeypatch
):
    index, _library, jobs, controller, companion, child, peer = context
    _storage(context, monkeypatch)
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
    _stop(child)
    controller._fencing = _fence
    assert controller.recover_stopped() == "retry_ready"
    with _worker(companion) as (_next_child, next_peer):
        reply = _claim(controller, next_peer)
        assert isinstance(reply, Claimed)
        assert reply.lease.scope.job_id == lease.scope.job_id
        assert reply.lease.scope.attempt_id != lease.scope.attempt_id
        assert reply.lease.domain_run_id != lease.domain_run_id
        assert reply.lease.config_fingerprint == lease.config_fingerprint
        assert reply.lease.intent == lease.intent
        assert reply.lease.resolved[0].commit_sha == examples.SHA
        assert reply.lease.work.selected_ordinals == (0,)
    assert _rows(
        index, "SELECT attempt_number,state FROM job_attempts ORDER BY attempt_number"
    ) == ((1, "stopped"), (2, "claimed"))
    assert jobs.get(lease.scope.job_id).job.state == "running"


def test_restart_reobserves_exact_original_but_requires_new_protected_qualification(
    context, monkeypatch
):
    index, _library, jobs, controller, companion, child, _peer = context
    _storage(context, monkeypatch)
    lease = _lease(context)
    _started(context, lease)
    _stop(child)
    controller.close()
    replacement = JobController(
        jobs, worker_secret=KEY, intent_lock_path=companion, authorize=lambda _p, _c: True
    )
    try:
        assert replacement.recover_stopped() == "hold"
        replacement._fencing = _fence
        assert replacement.recover_stopped() == "retry_ready"
        assert _rows(index, "SELECT count(*) FROM job_recovery_records") == ((1,),)
        outcome = JobObservations(jobs).outcome(lease.scope.job_id)
        assert outcome.original_availability == "not_produced"
        assert outcome.attempts[0].state == "stopped"
    finally:
        replacement.close()


def test_attempt_bound_three_stops_without_invented_original_result(context, monkeypatch):
    index, _library, jobs, controller, companion, child, _peer = context
    _storage(context, monkeypatch)
    lease = _lease(context)
    _started(context, lease)
    _stop(child)
    controller._fencing = _fence
    assert controller.recover_stopped() == "retry_ready"
    for number in (2, 3):
        with _worker(companion) as (next_child, next_peer):
            lease = _claim(controller, next_peer).lease
            _stop(next_child)
            assert controller.recover_stopped() == ("retry_ready" if number == 2 else "adopted")
    detail = jobs.get(lease.scope.job_id)
    assert detail.job.state == "failed"
    assert detail.job.terminal.reconciliation_digest is not None
    assert detail.job.terminal.domain_run_id is None
    assert detail.job.terminal.exit_code is None
    assert detail.job.terminal.result_digest is None
    observed = JobObservations(jobs)
    outcome = observed.outcome(lease.scope.job_id)
    assert len(outcome.attempts) == 3
    assert outcome.original_availability == "not_produced"
    assert outcome.items[0].source == "no_publication"
    with pytest.raises(RequestError) as caught:
        observed.result(lease.scope.job_id)
    assert caught.value.status_code == 409
    assert _rows(index, "SELECT count(*) FROM job_results") == ((0,),)


def test_restart_cannot_reuse_old_recovery_qualification_to_dispatch(context, monkeypatch):
    index, _library, jobs, controller, companion, child, _peer = context
    _storage(context, monkeypatch)
    lease = _lease(context)
    _started(context, lease)
    _stop(child)
    controller._fencing = _fence
    assert controller.recover_stopped() == "retry_ready"
    controller.close()
    replacement = JobController(
        jobs, worker_secret=KEY, intent_lock_path=companion, authorize=lambda _p, _c: True
    )
    try:
        replacement.resume()
        with _worker(companion) as (_next, peer):
            assert _claim(replacement, peer).reason == "authorization"
            assert _rows(index, "SELECT count(*) FROM job_attempts") == ((1,),)
            replacement._fencing = _fence
            assert _claim(replacement, peer).lease.scope.job_id == lease.scope.job_id
    finally:
        replacement.close()


def test_actual_cancel_joins_transfer_preserves_staging_and_does_not_claim_original(  # noqa: PLR0915 - full cancellation/join/cleanup lifetime
    tmp_path, monkeypatch
):
    h = process_fixtures.Harness(tmp_path, "/management")
    try:
        h.start_controller(initialize=True)
        (h.runtime / "controls" / "allow-sync").touch()
        job = h.submit("sync", [process_fixtures.FIRST])
        child = h.worker("cancelled", barrier="first-transfer", retry_seconds=0.05)
        marker = h.barrier("cancelled", "first-transfer")
        transfer_tid = json.loads(marker.read_bytes())["producer_tid"]
        transfer_task = Path(f"/proc/{child.pid}/task/{transfer_tid}")
        _register_owned(child, domain_worker=True)
        # This fixture writes the same durable latch owned by the public action
        # service; the real worker learns it only through authenticated control.
        (h.runtime / "controls" / "cancel-request.json").write_text(
            json.dumps({"schema_version": 1, "namespace": "jobs-v1", "job_id": job})
        )
        accepted = process_fixtures.wait_for(
            lambda: (
                json.loads((h.runtime / "controls" / "cancel-accepted.json").read_text())
                if (h.runtime / "controls" / "cancel-accepted.json").exists()
                else None
            )
        )
        assert accepted["job"]["state"] == "cancel_requested"
        accepted_sequence = h.sql(
            "SELECT heartbeat_sequence FROM job_attempts WHERE job_id=?", (job,)
        )[0]["heartbeat_sequence"]
        process_fixtures.wait_for(
            lambda: (
                h.sql("SELECT heartbeat_sequence FROM job_attempts WHERE job_id=?", (job,))[0][
                    "heartbeat_sequence"
                ]
                >= accepted_sequence + 2
            )
        )
        assert transfer_tid != child.pid
        assert transfer_task.is_dir()
        for path in (h.companion, h.runtime / "command-lock" / locking.LOCK_NAME):
            with path.open("rb+") as stream, pytest.raises(BlockingIOError):
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        marker.with_name(marker.name + ".release").touch()
        observed = h.finished(child, "cancelled")
        assert [record for record in observed if record["kind"] == "terminal-report"] == [
            {"kind": "terminal-report", "payload": "drain", "companion_held": True, "producers": []}
        ]
        assert not transfer_task.exists()
        assert h.detail(job)["job"]["state"] == "needs_attention"
        h.stop.touch()
        assert h.controller is not None
        assert h.controller.wait(timeout=8) == 0
        before = {
            str(p.relative_to(h.root)): p.read_bytes() for p in h.root.rglob("*") if p.is_file()
        }
        config = load_config(h.config)
        settings = ReadIndexConfig.model_validate(
            {"profile": "indexed", "directory": str(h.database)}
        )
        monkeypatch.setattr(locking, "LOCK_DIRECTORY", h.runtime / "command-lock")
        table = parse_mount_table(h.mount.read_text())
        monkeypatch.setattr(preflight, "guarded", partial(preflight.guarded, table=table))
        with ReadIndex(
            settings, archive_root=h.root, archive_id=config.storage.archive_id
        ) as index:
            jobs = JobState(LibraryState(index, config))
            controller = JobController(
                jobs,
                worker_secret=h.secret.read_bytes(),
                intent_lock_path=h.companion,
                authorize=lambda _p, _c: True,
                fencing=_fence,
            )
            try:
                assert controller.recover_stopped() == "cancelled"
                outcome = JobObservations(jobs).outcome(job)
                assert outcome.state.value == "cancelled"
                assert outcome.items[0].source == "no_publication"
                assert outcome.original_availability == "not_produced"
                proof = json.loads(
                    _rows(index, "SELECT proof_json FROM job_recovery_records")[0][0]
                )
                assert proof["cleanup_needed"] is True
                assert proof["preserved_staging"]
            finally:
                controller.close()
        assert before == {
            str(p.relative_to(h.root)): p.read_bytes() for p in h.root.rglob("*") if p.is_file()
        }
        h.start_controller(initialize=False)
        nextjob = h.submit("sync", [process_fixtures.SECOND])
        nextworker = h.worker("after-cancel", retry_seconds=0.05)
        h.finished(nextworker, "after-cancel")
        assert h.terminal(nextjob)["job"]["state"] == "succeeded"
        for relative, body in before.items():
            if relative.startswith(".store/staging/"):
                assert (h.root / relative).read_bytes() == body
    finally:
        h.close()


def test_actual_committed_publication_wins_later_cancellation_with_original_success(tmp_path):
    h = process_fixtures.Harness(tmp_path, "/management")
    try:
        h.start_controller(initialize=True)
        (h.runtime / "controls" / "allow-sync").touch()
        job = h.submit("sync", [process_fixtures.FIRST])
        child = h.worker("publication-wins", barrier="committed", retry_seconds=0.05)
        marker = h.barrier("publication-wins", "committed")
        (h.runtime / "controls" / "cancel-request.json").write_text(
            json.dumps({"schema_version": 1, "namespace": "jobs-v1", "job_id": job})
        )
        acceptance = h.runtime / "controls" / "cancel-accepted.json"
        accepted = process_fixtures.wait_for(
            lambda: json.loads(acceptance.read_text()) if acceptance.exists() else None
        )
        assert accepted["job"]["state"] == "cancel_requested"
        assert child.poll() is None
        marker.with_name(marker.name + ".release").touch()
        h.finished(child, "publication-wins")
        detail = h.terminal(job)
        assert detail["job"]["state"] == "succeeded"
        assert detail["job"]["terminal"]["exit_code"] == 0
        assert detail["job"]["terminal"]["domain_run_id"] is not None
        assert detail["job"]["terminal"]["reconciliation_digest"] is None
        assert (
            h.request("GET", process_fixtures.JOBS + "/" + job + "/result", reader=True).status_code
            == 200
        )
        process_fixtures.assert_publication(h, detail, process_fixtures.SHA_A)
        assert h.sql("SELECT count(*) AS n FROM job_recovery_records WHERE job_id=?", (job,)) == [
            {"n": 0}
        ]
    finally:
        h.close()


def test_actual_joined_partial_job_can_cancel_between_attempts_with_daemon_alive(tmp_path):
    h = process_fixtures.Harness(tmp_path, "/management")
    try:
        h.start_controller(initialize=True)
        (h.runtime / "controls" / "allow-sync").touch()
        job = h.submit("sync", [process_fixtures.FIRST, process_fixtures.SECOND])
        child = h.worker(
            "inactive-cancel",
            mode="fail-transfer",
            fail_repository="organization/first-model",
            barrier="after-outcome",
            retry_seconds=0.05,
        )
        marker = h.barrier("inactive-cancel", "after-outcome")
        before = h.detail(job)
        assert before["job"]["state"] == "needs_attention"
        assert [i["state"] for i in before["items"]] == ["needs_attention", "succeeded"]
        assert child.poll() is None
        original = h.sql("SELECT result,digest FROM job_attempt_results")[0]
        (h.runtime / "controls" / "cancel-request.json").write_text(
            json.dumps({"schema_version": 1, "namespace": "jobs-v1", "job_id": job})
        )
        accepted = h.runtime / "controls" / "cancel-accepted.json"
        process_fixtures.wait_for(accepted.exists)
        (h.runtime / "controls" / "reconcile-cancellations").touch()
        detail = process_fixtures.wait_for(
            lambda: found if (found := h.detail(job))["job"]["state"] == "cancelled" else None
        )
        assert child.poll() is None
        assert [i["state"] for i in detail["items"]] == ["cancelled", "succeeded"]
        assert detail["job"]["terminal"]["domain_run_id"] is None
        assert detail["job"]["terminal"]["result_digest"] is None
        assert detail["job"]["terminal"]["reconciliation_digest"] is not None
        assert h.sql("SELECT result,digest FROM job_attempt_results") == [original]
        assert h.sql("SELECT proof_kind FROM job_cancel_completions") == [
            {"proof_kind": "joined_retry"}
        ]
        assert (
            h.request("GET", process_fixtures.JOBS + "/" + job + "/result", reader=True).status_code
            == 409
        )
        marker.with_name(marker.name + ".release").touch()
        h.finished(child, "inactive-cancel")
    finally:
        h.close()


def test_cancellation_with_stopped_but_critical_unknown_effects_retains_global_hold(context):
    index, _library, jobs, controller, _path, child, peer = context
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
    _report(controller, peer, lease, 3, _checkpoint("transferring"), ordinal=0)
    _report(
        controller,
        peer,
        lease,
        4,
        TransactionPayload(kind="transaction", transaction_id=examples.TRANSACTION),
    )
    _report(
        controller,
        peer,
        lease,
        5,
        _checkpoint("prepared", transaction=examples.TRANSACTION),
        ordinal=0,
    )
    _report(controller, peer, lease, 6, DrainPayload(kind="drain"))
    jobs.cancel(
        JobCancellationSubmission(schema_version=1, namespace="jobs-v1", job_id=lease.scope.job_id),
        WRITER,
        "critical-unknown-cancel",
    )
    _stop(child)
    assert controller.observe_stopped() is True
    assert controller.reconcile_cancellations() == 0
    assert controller.recover_stopped() == "hold"
    detail = jobs.get(lease.scope.job_id)
    assert detail.job.state.value == "needs_attention"
    assert detail.job.terminal is None
    assert detail.items[0].state.value == "prepared"
    assert _rows(index, "SELECT count(*) FROM job_cancel_sources") == ((0,),)
    assert _rows(index, "SELECT count(*) FROM job_cancel_completions") == ((0,),)
