"""Restored gaps cannot turn missing permanent history into safe fresh absence."""

import pytest

from hfcache.database_policy import DatabasePolicy
from hfcache.errors import OperationError
from hfcache.job_controller import JobController
from hfcache.job_schedules import JobSchedules
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.server_config import InstalledPolicy, validate_server_config_mapping
from tests.unit.test_database_restore import restored_case
from tests.unit.test_database_restore_schema import actual_migrations, selected
from tests.unit.test_job_controller import _claim, _worker
from tests.unit.test_job_state import WRITER

_FIXTURES = actual_migrations, selected


def held(work):
    with pytest.raises(OperationError) as caught:
        work()
    assert [problem.code for problem in caught.value.problems] == ["HFAPI023"]
    assert caught.value.status_code == 503


@pytest.mark.parametrize("gap", [False, True])
def test_preserved_evidence_survives_but_missing_history_never_looks_fresh(selected, tmp_path, gap):
    bootstrap = selected[1].library.bootstrap
    server = validate_server_config_mapping(
        {
            "schema_version": 1,
            "archive_config": str(tmp_path / "legacy.toml"),
            "credentials": {"writer": {"systemd_name": "owned-api-writer"}},
        }
    )
    installed = InstalledPolicy.open(server)
    with restored_case(selected, tmp_path, gap=gap) as (
        index,
        _restore,
        _receipt,
        _identity,
        admitted,
        _live,
    ):
        assert admitted is not None
        jobs = JobState(LibraryState(index, bootstrap))
        known = jobs.lookup(WRITER, "preserved-original-key")
        assert known.job_id == admitted.job.job_id
        assert jobs.get(known.job_id).job == known
        for work in (
            lambda: jobs.lookup(WRITER, "newer-permanent-key"),
            lambda: jobs.get("0" * 32),
            lambda: jobs.action_lookup("cancel", WRITER, "lost-original-action"),
            lambda: jobs.action_lookup("retry", WRITER, "lost-original-action"),
            lambda: JobSchedules(jobs).get("0" * 32),
        ):
            held(work)

        # Construction validates structure without presenting incomplete intent.
        policy = DatabasePolicy(jobs.library, installed)
        if gap:
            held(jobs.list)
            held(JobSchedules(jobs).list)
            held(policy.snapshot)
            held(policy.capture)
        else:
            assert [job.job_id for job in jobs.list().jobs] == [known.job_id]
            assert not JobSchedules(jobs).list().schedules
            assert policy.snapshot().config.repositories == bootstrap.repositories

        companion = tmp_path / "restored-worker-companion.lock"
        companion.touch(mode=0o600)
        controller = JobController(
            jobs,
            worker_secret=b"owned-restore-boundary-worker-key",
            intent_lock_path=companion,
            authorize=lambda _principal, _command: True,
        )
        try:
            held(controller.resume)
            with _worker(companion) as (_child, peer):
                held(lambda: _claim(controller, peer))
        finally:
            controller.close()
