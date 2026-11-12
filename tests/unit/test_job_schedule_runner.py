"""INV-025: finite scheduler turns use current protected authority, never desired bits."""

import threading
from contextlib import contextmanager
from datetime import timedelta

import pytest

import hfcache.job_schedules as scheduler
from hfcache.errors import HfcacheError
from hfcache.job_controller import ControllerLimits, JobController
from hfcache.job_schedules import JobSchedules, SchedulerQualification
from tests.unit.test_job_schedule_state import IDENTIFIER, NOW, save
from tests.unit.test_job_state import _open
from tests.unit.test_library_state import ADMIN, _rows


class Gate:
    def __init__(self, proof):
        self.proof = proof

    def snapshot(self):
        return self.proof


@contextmanager
def scheduled(root, *, authorize=None, initialize=True):
    with _open(root, initialize=initialize) as (index, library, jobs):
        companion = root / "companion"
        companion.touch(mode=0o600)
        controller = JobController(
            jobs,
            worker_secret=b"owned scheduled worker key" * 2,
            intent_lock_path=companion,
            authorize=lambda _principal, _command: True,
            limits=ControllerLimits(drain_seconds=0.05),
        )
        try:
            controller.resume()
            gate = Gate(
                SchedulerQualification(
                    "e" * 32, controller.binding.execution_id, library.bootstrap_digest, "d" * 64
                )
            )
            state = JobSchedules(
                jobs,
                gate=gate,
                authorize=authorize
                or (lambda principal, _command: principal.subject == ADMIN.subject),
            )
            yield index, jobs, controller, gate, state
        finally:
            controller.close()


def test_skip_consumes_one_covered_interval_once_and_backwards_clock_never_rewinds(tmp_path):
    with scheduled(tmp_path) as (index, _jobs, _controller, _gate, state):
        request = save()
        definition = request.definition.model_copy(
            update={
                "calendar": request.definition.calendar.model_copy(
                    update={"misfire_policy": "skip"}
                )
            }
        )
        state.save(
            IDENTIFIER, request.model_copy(update={"definition": definition}), ADMIN, now=NOW
        )
        first = state.run_due(now=NOW + timedelta(hours=4))
        assert first.admitted == ()
        assert len(first.skipped) == 1
        assert first.skipped[0].covered_from == NOW
        assert first.skipped[0].covered_through == NOW + timedelta(hours=4)
        assert first.skipped[0].job_id is None
        assert state.run_due(now=NOW + timedelta(hours=4)).skipped == ()
        assert state.run_due(now=NOW + timedelta(hours=3)).held[0].reason == "clock_regressed"
        assert _rows(index, "SELECT count(*) FROM jobs") == ((0,),)
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((1,),)


def test_fresh_role_denial_keeps_due_unconsumed_and_real_subject_has_no_invented_grant(tmp_path):
    seen = []

    def deny(principal, _command):
        seen.append(principal)
        return False

    with scheduled(tmp_path, authorize=deny) as (index, _jobs, _controller, _gate, state):
        state.save(IDENTIFIER, save(), ADMIN, now=NOW)
        result = state.run_due(now=NOW + timedelta(hours=3))
        assert result.held[0].reason == "authorization"
        assert seen[0].subject == ADMIN.subject
        assert seen[0].admin_capabilities == frozenset()
        assert state.get(IDENTIFIER).consumed_through == NOW
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((0,),)


def test_runtime_timezone_removal_is_a_hold_and_does_not_make_stored_intent_unreadable(
    tmp_path, monkeypatch
):
    with scheduled(tmp_path) as (index, _jobs, _controller, _gate, state):
        original = state.save(IDENTIFIER, save(), ADMIN, now=NOW)

        def unavailable(_key):
            raise scheduler.ZoneInfoNotFoundError

        monkeypatch.setattr(scheduler, "ZoneInfo", unavailable)
        assert state.get(IDENTIFIER) == original
        result = state.run_due(now=NOW + timedelta(hours=3))
        assert result.held[0].reason == "HFAPI009"
        assert _rows(index, "SELECT count(*) FROM jobs") == ((0,),)
        with pytest.raises(HfcacheError):
            state.save("2" * 32, save(), ADMIN, now=NOW)


def test_pause_and_resume_edits_anchor_future_without_backlog(tmp_path):
    with scheduled(tmp_path) as (index, _jobs, _controller, _gate, state):
        state.save(IDENTIFIER, save(paused=True), ADMIN, now=NOW)
        assert state.run_due(now=NOW + timedelta(days=30)).admitted == ()
        resumed = state.save(IDENTIFIER, save(1), ADMIN, now=NOW + timedelta(days=30))
        assert resumed.consumed_through == NOW + timedelta(days=30)
        assert state.run_due(now=NOW + timedelta(days=30, hours=1)).admitted == ()
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((0,),)


def test_turn_admission_budget_is_eight_and_next_turn_makes_fair_progress(tmp_path):
    with scheduled(tmp_path) as (index, _jobs, _controller, _gate, state):
        for ordinal in range(10):
            state.save(f"{ordinal:032x}", save(), ADMIN, now=NOW)
        first = state.run_due(now=NOW + timedelta(hours=3))
        assert len(first.admitted) == 8
        assert first.examined == 8
        second = state.run_due(now=NOW + timedelta(hours=3))
        assert len(second.admitted) == 2
        assert _rows(index, "SELECT count(*) FROM jobs") == ((1,),)
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((10,),)


def test_turn_start_budget_stops_more_work_and_next_turn_does_not_starve_resources(tmp_path):
    with scheduled(tmp_path, authorize=lambda _principal, _command: False) as (
        _index,
        _jobs,
        _controller,
        _gate,
        state,
    ):
        for ordinal in range(20):
            state.save(f"{ordinal:032x}", save(), ADMIN, now=NOW)
        ticks = iter((0.0, 0.0, 0.75, 1.5, 2.5))
        state.clock = lambda: next(ticks, 2.5)
        first = state.run_due(now=NOW + timedelta(hours=3))
        assert first.examined == 3
        second = state.run_due(now=NOW + timedelta(hours=3))
        assert second.examined == 16
        assert second.held[0].schedule_id == f"{3:032x}"


def test_explicit_runner_stops_and_joins_without_opening_default_closed_gate(tmp_path):
    seen, stop = threading.Event(), threading.Event()

    class ClosedGate:
        def snapshot(self):
            seen.set()

    with _open(tmp_path) as (index, _library, jobs):
        state = JobSchedules(jobs, gate=ClosedGate())
        owner = threading.Thread(target=state.run, args=(stop,))
        owner.start()
        try:
            assert seen.wait(5)
        finally:
            stop.set()
            owner.join(timeout=5)
        assert not owner.is_alive()
        assert _rows(index, "SELECT count(*) FROM jobs") == ((0,),)
        assert _rows(index, "SELECT ready FROM job_scheduler_qualification") == ((0,),)
