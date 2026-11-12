"""Owned functional acceptance must reject forced or unproved cleanup."""

import copy
import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/check-web-job-observation-fixture.py"


@pytest.mark.parametrize(
    ("ignore_term", "expected_termination", "graceful", "killed"),
    [(False, True, True, False), (False, False, False, False), (True, True, False, True)],
)
@pytest.mark.parametrize(
    "script_name", ["check-web-job-observation-fixture.py", "check-web-job-recovery-fixture.py"]
)
def test_actual_process_exit_distinguishes_intentional_stop_from_fallback(
    ignore_term, expected_termination, graceful, killed, script_name
):
    helper = runpy.run_path(str(SCRIPT.with_name(script_name)))
    stop = helper["stop"]
    stop.__globals__["TERM_WAIT_SECONDS"] = 0.1
    handler = "signal.SIG_IGN" if ignore_term else "lambda *_: sys.exit(0)"
    code = (
        "import signal,sys,time; signal.signal(signal.SIGTERM,"
        + handler
        + "); print('ready',flush=True); time.sleep(30)"
    )
    with subprocess.Popen(
        [sys.executable, "-c", code], stdout=subprocess.PIPE, start_new_session=True
    ) as child:
        try:
            assert child.stdout is not None
            assert child.stdout.readline() == b"ready\n"
            result = stop(child, expected_termination=expected_termination)
            assert result["graceful"] is graceful
            assert result["kill_sent"] is killed
            assert result["termination_sent"] is True
            assert result["exited"] is True
        finally:
            if child.poll() is None:
                stop(child)


@pytest.mark.parametrize(
    ("owner", "field", "value"),
    [
        ("fixture", "worker_exit_code", 1),
        ("fixture", "worker_exit_code", False),
        ("fixture", "api_stopped", False),
        ("fixture", "control_stopped", False),
        ("fixture", "database_owner_stopped", False),
        ("fixture", "api_error", "owned failure"),
        ("fixture", "sync_post_count", 2),
        ("fixture", "sync_post_count", True),
        ("fixture", "api_post_count", True),
        ("browser", "closed", False),
        ("browser", "procAbsent", False),
    ],
)
def test_completion_acceptance_refuses_each_missing_or_contradictory_fact(
    tmp_path, owner, field, value
):
    helper = runpy.run_path(str(SCRIPT))
    with subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True) as child:
        assert child.wait(timeout=5) == 0
    server, profile = tmp_path / "server", tmp_path / "profile"
    server.mkdir()
    (profile / "browser").mkdir(parents=True)
    original = {
        "fixture": {
            "worker_exit_code": 0,
            "api_stopped": True,
            "control_stopped": True,
            "database_owner_stopped": True,
            "api_error": None,
            "sync_post_count": 1,
            "api_post_count": 1,
        },
        "browser": {"pid": child.pid, "startTicks": "1", "closed": True, "procAbsent": True},
    }

    def write(values):
        (server / "closed.json").write_text(json.dumps(values["fixture"]))
        (profile / "browser/owned-browser.json").write_text(json.dumps(values["browser"]))

    write(original)
    assert helper["completion_proof"](server, profile)["valid"] is True
    changed = copy.deepcopy(original)
    changed[owner][field] = value
    write(changed)
    assert helper["completion_proof"](server, profile)["valid"] is False
