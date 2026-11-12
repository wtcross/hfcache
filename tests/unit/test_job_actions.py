"""Real native cancellation capacity, concurrent latching and atomic rollback."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from hfcache.errors import HfcacheError
from hfcache.job_action_models import JobCancellationSubmission
from hfcache.job_identity import JobCommand
from hfcache.read_database import Statement
from tests.unit.test_job_state import REQUEST, WRITER, _admit, _open


def cancellation(job_id):
    return JobCancellationSubmission(schema_version=1, namespace="jobs-v1", job_id=job_id)


def actions(index):
    with index.snapshot() as view:
        return view.query("SELECT * FROM job_action_bindings ORDER BY action_id")


@pytest.mark.parametrize("capacity", ["bindings", "bytes"])
def test_cancellation_capacity_refuses_without_evidence_and_bound_key_still_observes(
    tmp_path, capacity
):
    with _open(tmp_path) as (index, _library, jobs):
        first = _admit(jobs).job.job_id
        second = jobs.admit(JobCommand.PLAN, REQUEST, WRITER, "owned-plan").job.job_id
        accepted = jobs.cancel(cancellation(first), WRITER, "owned-first-cancel")
        before = jobs.get(second)
        retained = actions(index)
        jobs.limits = replace(
            jobs.limits,
            **({"max_bindings": 1} if capacity == "bindings" else {"max_bytes": 1}),
        )
        with pytest.raises(HfcacheError) as caught:
            jobs.cancel(cancellation(second), WRITER, "owned-full-cancel")
        assert [problem.code for problem in caught.value.problems] == ["HFAPI005"]
        assert jobs.get(second) == before
        assert actions(index) == retained
        assert jobs.cancel(cancellation(first), WRITER, "owned-first-cancel") == accepted


def test_concurrent_cancel_keys_keep_one_state_transition_and_both_permanent_bindings(tmp_path):
    with _open(tmp_path) as (index, _library, jobs):
        job_id = _admit(jobs).job.job_id
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = tuple(
                pool.map(
                    lambda key: jobs.cancel(cancellation(job_id), WRITER, key),
                    ("owned-a", "owned-b"),
                )
            )
        assert len({reply.action_id for reply in replies}) == 2
        assert len(actions(index)) == 2
        assert jobs.get(job_id).job.state.value == "cancelled"
        events = jobs.history(job_id).events
        assert [event.kind for event in events] == ["admitted", "cancellation"]
        assert events[-1].sequence == 2


def test_late_native_failure_rolls_back_action_latch_items_and_event(tmp_path, monkeypatch):
    with _open(tmp_path) as (index, _library, jobs):
        job_id = _admit(jobs).job.job_id
        before = jobs.get(job_id), jobs.history(job_id), actions(index)
        original = index.submit

        def fail_before_commit(units, **kwargs):
            return original((*units, Statement("SELECT 1 WHERE 0", require_rows=True)), **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(index, "submit", fail_before_commit)
            with pytest.raises(HfcacheError):
                jobs.cancel(cancellation(job_id), WRITER, "owned-rollback-cancel")
        assert (jobs.get(job_id), jobs.history(job_id), actions(index)) == before
        result = jobs.cancel(cancellation(job_id), WRITER, "owned-rollback-cancel")
        assert result.job.state.value == "cancelled"
        assert len(actions(index)) == 1
