"""INV-025: actual FULL admission shares its native due fence, intent and cursor."""

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta

import pytest

from hfcache.job_identity import JobCommand
from hfcache.job_schedules import JobSchedules
from hfcache.job_state import JobState, job_usage_sql
from hfcache.storage_sql import has_job_storage
from tests.unit.test_job_schedule_runner import scheduled
from tests.unit.test_job_schedule_state import IDENTIFIER, NOW, save
from tests.unit.test_job_state import WRITER
from tests.unit.test_library_state import ADMIN, _edit, _rows


def _usage(index):
    with index.snapshot() as view:
        expression = job_usage_sql(storage_owned=has_job_storage(view))
        return view.query("SELECT " + expression)[0][0]


def test_latest_fire_survives_observation_restart_and_exact_queued_intent_can_coalesce(tmp_path):
    with scheduled(tmp_path) as (index, jobs, _controller, gate, state):
        state.save(IDENTIFIER, save(), ADMIN, now=NOW)
        first = state.run_due(now=NOW + timedelta(days=365, hours=3))
        assert len(first.admitted) == 1
        assert first.admitted[0].covered_from == NOW
        assert first.admitted[0].due_at == NOW + timedelta(days=365, hours=2, minutes=30)
        original = first.admitted[0].job_id
        assert state.run_due(now=NOW + timedelta(days=365, hours=3)).admitted == ()
        reconnected = JobSchedules(jobs, gate=gate, authorize=lambda _principal, _command: True)
        second = reconnected.run_due(now=NOW + timedelta(days=366, hours=3))
        assert len(second.admitted) == 1
        assert second.admitted[0].job_id == original
        assert _rows(index, "SELECT count(*) FROM jobs") == ((1,),)
        assert _rows(index, "SELECT count(*) FROM job_events") == ((1,),)
        assert _rows(index, "SELECT count(*) FROM job_bindings") == ((2,),)
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((2,),)
        # A later product edit is a new frozen firing, never scope expansion of the old job.
        jobs.library.save(_edit(jobs.library, revision="new-scheduled-revision"), ADMIN)
        third = state.run_due(now=NOW + timedelta(days=367, hours=3))
        assert len(third.admitted) == 1
        assert third.admitted[0].job_id != original
        assert _rows(index, "SELECT count(*) FROM jobs") == ((2,),)


@pytest.mark.parametrize("late_seconds", [60, 61])
def test_skip_grace_window_boundary_is_exact_and_does_not_invent_a_job(tmp_path, late_seconds):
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
        turn = state.run_due(now=NOW + timedelta(hours=2, minutes=30, seconds=late_seconds))
        expected = int(late_seconds == 60)
        assert len(turn.admitted) == expected
        assert len(turn.skipped) == 1 - expected
        assert _rows(index, "SELECT count(*) FROM jobs") == ((expected,),)
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((1,),)


def test_two_runner_objects_cannot_duplicate_one_nominal_firing(tmp_path):
    barrier = threading.Barrier(2)

    def authorize(_principal, _command):
        barrier.wait(timeout=5)
        return True

    with scheduled(tmp_path, authorize=authorize) as (index, jobs, _controller, gate, first):
        first.save(IDENTIFIER, save(), ADMIN, now=NOW)
        second = JobSchedules(jobs, gate=gate, authorize=authorize)
        with ThreadPoolExecutor(max_workers=2) as workers:
            turns = [
                workers.submit(state.run_due, now=NOW + timedelta(hours=3))
                for state in (first, second)
            ]
            results = [turn.result(timeout=10) for turn in turns]
        assert sum(bool(turn.admitted) for turn in results) >= 1
        assert _rows(index, "SELECT count(*) FROM jobs") == ((1,),)
        assert _rows(index, "SELECT count(*) FROM job_bindings") == ((1,),)
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((1,),)


@pytest.mark.parametrize("change", ["pause", "qualification"])
def test_changed_capture_before_write_cannot_leave_orphan_admission(tmp_path, monkeypatch, change):
    entered, release = threading.Event(), threading.Event()
    with scheduled(tmp_path) as (index, _jobs, _controller, gate, state):
        state.save(IDENTIFIER, save(), ADMIN, now=NOW)
        original_submit = index.submit

        def delayed(statements, **kwargs):
            if any("INSERT INTO job_schedule_decisions" in unit.sql for unit in statements):
                entered.set()
                assert release.wait(5)
            return original_submit(statements, **kwargs)

        monkeypatch.setattr(index, "submit", delayed)
        with ThreadPoolExecutor(max_workers=1) as workers:
            pending = workers.submit(state.run_due, now=NOW + timedelta(hours=3))
            assert entered.wait(5)
            if change == "pause":
                state.save(IDENTIFIER, save(1, paused=True), ADMIN, now=NOW + timedelta(hours=1))
            else:
                gate.proof = None
                assert state.run_due(now=NOW + timedelta(hours=3)).held[0].reason == "busy"
                # Separate closed runtime owner invalidates the native qualification generation.
                JobSchedules(state.jobs).run_due(now=NOW + timedelta(hours=3))
            release.set()
            result = pending.result(timeout=10)
        assert result.admitted == ()
        assert _rows(index, "SELECT count(*) FROM jobs") == ((0,),)
        assert _rows(index, "SELECT count(*) FROM job_bindings") == ((0,),)
        assert _rows(index, "SELECT count(*) FROM job_events") == ((0,),)
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((0,),)
        assert state.get(IDENTIFIER).consumed_through == (
            NOW + timedelta(hours=1) if change == "pause" else NOW
        )


def test_pending_capacity_refusal_does_not_consume_due_and_retry_keeps_one_fence(tmp_path):
    with scheduled(tmp_path) as (index, jobs, _controller, gate, _state):
        bounded = JobState(jobs.library, limits=replace(jobs.limits, max_pending=1))
        state = JobSchedules(bounded, gate=gate, authorize=lambda _principal, _command: True)
        state.save(IDENTIFIER, save(), ADMIN, now=NOW)
        jobs.admit(JobCommand.SYNC, save().definition.request, WRITER, "other-principal")
        turn = state.run_due(now=NOW + timedelta(hours=3))
        assert turn.admitted == ()
        assert turn.held[0].reason == "HFAPI005"
        assert state.get(IDENTIFIER).consumed_through == NOW
        assert _rows(index, "SELECT count(*) FROM jobs") == ((1,),)
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((0,),)


@pytest.mark.parametrize("headroom", [0, -1])
def test_complete_global_logical_charge_is_atomic_at_exact_byte_capacity(tmp_path, headroom):
    sample = tmp_path / "sample"
    sample.mkdir()
    with scheduled(sample) as (index, _jobs, _controller, gate, state):
        state.save(IDENTIFIER, save(), ADMIN, now=NOW)
        state._qualify(gate.proof)
        before = _usage(index)
        assert len(state.run_due(now=NOW + timedelta(hours=3)).admitted) == 1
        delta = _usage(index) - before
    # The frozen target spec charges the protected root's serialized bytes too.
    # Equal-length owned roots keep the two native admissions comparable.
    bounded = tmp_path / "actual"
    bounded.mkdir()
    with scheduled(bounded) as (index, jobs, _controller, gate, state):
        state.save(IDENTIFIER, save(), ADMIN, now=NOW)
        state._qualify(gate.proof)
        initial = _usage(index)
        ceiling = initial + delta + headroom
        limited = JobState(jobs.library, limits=replace(jobs.limits, max_bytes=ceiling))
        runner = JobSchedules(limited, gate=gate, authorize=lambda _principal, _command: True)
        turn = runner.run_due(now=NOW + timedelta(hours=3))
        assert _usage(index) <= ceiling
        assert len(turn.admitted) == int(headroom == 0)
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == (
            (int(headroom == 0),),
        )
