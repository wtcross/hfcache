"""INV-025: actual schema10 claims require fresh scheduled authority before dispatch."""

from contextlib import contextmanager
from datetime import timedelta

import pytest

from hfcache.job_controller import ControllerLimits, JobController
from hfcache.job_identity import JobCommand
from hfcache.job_protocol import Claimed, ClaimIdle, WorkerClaim
from hfcache.job_schedules import JobSchedules, SchedulerQualification
from tests.unit.test_job_controller import KEY, _worker
from tests.unit.test_job_schedule_runner import Gate
from tests.unit.test_job_schedule_state import IDENTIFIER, NOW, save
from tests.unit.test_job_state import WRITER, _open
from tests.unit.test_library_state import ADMIN, _rows


def _claim(controller, peer):
    return controller.claim(
        WorkerClaim(
            schema_version=1,
            action="claim",
            progress_version=1,
            recovery_version=1,
            role="writer",
            worker=peer.identity,
            binding=controller.binding,
        ),
        peer,
    )


@contextmanager
def execution(root, *, callback, manual_first=False):
    with _open(root) as (index, library, jobs):
        companion = root / "execution-companion"
        companion.touch(mode=0o600)
        holder = {}

        def check(job_id: str) -> bool:
            return holder["state"].authorize_execution(job_id)

        controller = JobController(
            jobs,
            worker_secret=KEY,
            intent_lock_path=companion,
            authorize=lambda _principal, _command: True,
            authorize_scheduled=check if callback else None,
            limits=ControllerLimits(drain_seconds=0.05),
        )
        try:
            controller.resume()
            gate = Gate(
                SchedulerQualification(
                    "c" * 32, controller.binding.execution_id, library.bootstrap_digest, "b" * 64
                )
            )
            state = JobSchedules(jobs, gate=gate, authorize=lambda _principal, _command: True)
            holder["state"] = state
            if manual_first:
                jobs.admit(JobCommand.SYNC, save().definition.request, ADMIN, "earlier-manual")
            state.save(IDENTIFIER, save(), ADMIN, now=NOW)
            due = state.run_due(now=NOW + timedelta(hours=3)).admitted[0]
            yield index, jobs, controller, companion, gate, state, due
        finally:
            controller.close()


def test_default_callback_denies_linked_schedule_but_does_not_change_manual_permission(tmp_path):
    with (
        execution(tmp_path, callback=False) as (
            index,
            jobs,
            controller,
            companion,
            _gate,
            _state,
            due,
        ),
        _worker(companion) as (_child, peer),
    ):
        assert isinstance(_claim(controller, peer), ClaimIdle)
        assert _rows(index, "SELECT count(*) FROM job_attempts") == ((0,),)
        manual = jobs.admit(JobCommand.SYNC, save().definition.request, WRITER, "manual-unlinked")
        granted = _claim(controller, peer)
        assert isinstance(granted, Claimed)
        assert granted.lease.scope.job_id == manual.job.job_id
        assert granted.lease.scope.job_id != due.job_id


@pytest.mark.parametrize("revocation", ["gate", "current_role"])
def test_lost_claim_reply_cannot_replay_a_grant_after_protected_authority_revocation(
    tmp_path, revocation
):
    with (
        execution(tmp_path, callback=True) as (
            index,
            _jobs,
            controller,
            companion,
            gate,
            state,
            due,
        ),
        _worker(companion) as (_child, peer),
    ):
        original = _claim(controller, peer)
        assert isinstance(original, Claimed)
        assert original.lease.scope.job_id == due.job_id
        proof = gate.proof
        if revocation == "gate":
            gate.proof = None
        else:
            state.authorize = lambda _principal, _command: False
        withheld = _claim(controller, peer)
        assert isinstance(withheld, ClaimIdle)
        assert withheld.reason == "authorization"
        assert _rows(index, "SELECT state,last_sequence FROM job_attempts") == (("claimed", 0),)
        gate.proof = proof
        state.authorize = lambda _principal, _command: True
        replay = _claim(controller, peer)
        assert isinstance(replay, Claimed)
        assert replay.lease.scope.attempt_id == original.lease.scope.attempt_id
        assert replay.lease.scope.epoch == original.lease.scope.epoch
        assert _rows(index, "SELECT count(*) FROM job_attempts") == ((1,),)


@pytest.mark.parametrize("manual_first", [True, False])
def test_independent_manual_binding_survives_either_coalescing_order_and_closed_gate(
    tmp_path, manual_first
):
    with execution(tmp_path, callback=False, manual_first=manual_first) as (
        index,
        jobs,
        controller,
        companion,
        gate,
        state,
        due,
    ):
        if not manual_first:
            manual = jobs.admit(JobCommand.SYNC, save().definition.request, ADMIN, "later-manual")
            assert manual.job.job_id == due.job_id
        gate.proof = None
        assert due.job_id is not None
        assert state.authorize_execution(due.job_id)
        with _worker(companion) as (_child, peer):
            granted = _claim(controller, peer)
            assert isinstance(granted, Claimed)
            assert granted.lease.scope.job_id == due.job_id
        assert _rows(index, "SELECT count(*) FROM jobs") == ((1,),)
        assert _rows(index, "SELECT count(*) FROM job_bindings") == ((2,),)


def test_independent_manual_acceptance_preserves_claimed_zero_replay_after_gate_revocation(
    tmp_path,
):
    with execution(tmp_path, callback=False, manual_first=True) as (
        index,
        _jobs,
        controller,
        companion,
        gate,
        _state,
        due,
    ):
        with _worker(companion) as (_child, peer):
            first = _claim(controller, peer)
            assert isinstance(first, Claimed)
            gate.proof = None
            replay = _claim(controller, peer)
            assert isinstance(replay, Claimed)
            assert replay.lease.scope.job_id == due.job_id
            assert replay.lease.scope.attempt_id == first.lease.scope.attempt_id
        assert _rows(index, "SELECT state,last_sequence FROM job_attempts") == (("claimed", 0),)
