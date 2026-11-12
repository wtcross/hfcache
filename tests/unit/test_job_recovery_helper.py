"""A built recovery journey cannot pass with an unjoined or forced fixture exit."""

import copy
import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/check-web-job-recovery-fixture.py"


@pytest.mark.parametrize(
    ("owner", "field", "value"),
    [
        ("fixture", "worker_exit_codes", [1]),
        ("fixture", "worker_exit_codes", [True]),
        ("fixture", "worker_exit_codes", []),
        ("fixture", "worker_exit_codes", 0),
        ("fixture", "forced_kill", True),
        ("fixture", "api_stopped", False),
        ("fixture", "control_stopped", False),
        ("fixture", "database_owner_stopped", False),
        ("fixture", "api_error", "owned failure"),
        ("browser", "closed", False),
        ("browser", "procAbsent", False),
    ],
)
def test_recovery_completion_requires_every_actual_lifecycle_fact(tmp_path, owner, field, value):
    helper = runpy.run_path(str(SCRIPT))
    with subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True) as child:
        assert child.wait(timeout=5) == 0
    server, profile = tmp_path / "server", tmp_path / "profile"
    server.mkdir()
    (profile / "browser").mkdir(parents=True)
    original = {
        "fixture": {
            "worker_exit_codes": [0, 0],
            "forced_kill": False,
            "api_stopped": True,
            "control_stopped": True,
            "database_owner_stopped": True,
            "api_error": None,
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
