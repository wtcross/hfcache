"""INV-025: real killed SQLite scheduler owners do not duplicate consumed firings."""

import json
import os
import selectors
import signal
import sqlite3
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from hfcache.job_schedules import JobSchedules
from tests.unit.test_job_schedule_runner import scheduled
from tests.unit.test_job_schedule_state import IDENTIFIER, NOW, save
from tests.unit.test_job_state import _open
from tests.unit.test_library_state import ADMIN, _rows


def child(directory, phase):
    root = Path(__file__).resolve().parents[2]
    return subprocess.Popen(
        [sys.executable, "-B", "-m", "tests.fixtures.job_schedule_process", str(directory), phase],
        cwd=root,
        env={
            "PATH": os.environ.get("PATH", ""),
            "LANG": "C.UTF-8",
            "PYTHONPATH": str(root / "src"),
            "PYTHONNOUSERSITE": "1",
            "HF_HOME": str(directory / "unavailable-hf-home"),
            "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
        },
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
        close_fds=True,
    )


@pytest.mark.parametrize("phase", ["before-commit", "after-commit"])
def test_killed_owner_rolls_back_or_retains_exact_due_admission_and_restart_is_closed(
    tmp_path, phase
):
    with _open(tmp_path) as (_index, _library, jobs):
        JobSchedules(jobs).save(IDENTIFIER, save(), ADMIN, now=NOW)
    process = child(tmp_path, phase)
    try:
        assert process.stdout is not None
        with selectors.DefaultSelector() as reader:
            reader.register(process.stdout, selectors.EVENT_READ)
            assert reader.select(timeout=12), "owned child failed to reach source boundary"
            line = process.stdout.readline()
        assert line, process.stderr.read() if process.stderr else ""
        boundary = json.loads(line)
        assert boundary["phase"] == phase
        assert (
            Path(boundary["source"])
            .resolve()
            .is_relative_to(Path(__file__).resolve().parents[2] / "src")
        )
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate(timeout=5)
        assert process.returncode == -signal.SIGKILL
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)
    with _open(tmp_path, initialize=False) as (index, _library, jobs):
        expected = 0 if phase == "before-commit" else 1
        assert _rows(index, "SELECT count(*) FROM jobs") == ((expected,),)
        assert _rows(index, "SELECT count(*) FROM job_bindings") == ((expected,),)
        assert _rows(index, "SELECT count(*) FROM job_events") == ((expected,),)
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((expected,),)
        original = tuple(value.job_id for value in jobs.list().jobs)
        cursor = JobSchedules(jobs).get(IDENTIFIER).consumed_through
        assert cursor == (NOW if expected == 0 else NOW + timedelta(hours=3))
    observer = child(tmp_path, "observe")
    stdout, stderr = observer.communicate(timeout=12)
    assert observer.returncode == 0, stderr
    observed = json.loads(stdout)
    assert observed["held"] == ["transition_required"]
    assert tuple(observed["jobs"]) == original
    with scheduled(tmp_path, initialize=False) as (index, _jobs, _controller, _gate, state):
        result = state.run_due(now=NOW + timedelta(hours=3))
        assert len(result.admitted) == (1 if expected == 0 else 0)
        assert _rows(index, "SELECT count(*) FROM jobs") == ((1,),)
        assert _rows(index, "SELECT count(*) FROM job_schedule_decisions") == ((1,),)
        assert state.get(IDENTIFIER).consumed_through == NOW + timedelta(hours=3)
    assert index._thread is None or not index._thread.is_alive()
    (tmp_path / "crash-proof.json").write_text(
        json.dumps(
            {
                "boundary": boundary,
                "killed_exit": process.returncode,
                "reopened_job_ids": original,
                "default_closed_observation": observed,
                "observer_exit": observer.returncode,
                "final_jobs": 1,
                "final_decisions": 1,
                "database_owner_stopped": True,
                "python": sys.version,
                "sqlite": sqlite3.sqlite_version,
            },
            indent=2,
        )
        + "\n"
    )
