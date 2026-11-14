"""INV-025: supported old processes cannot bypass selected or downgrade-held owners."""

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.fixtures.authority_compatibility_process import ROOT, journey, main


@pytest.fixture(scope="module")
def compatibility_wheel(tmp_path_factory):
    """Build actual current source offline; no retained local artifact prerequisite."""
    output = tmp_path_factory.mktemp("compatibility-wheel")
    uv = shutil.which("uv")
    assert uv is not None, "The locked development toolchain requires uv"
    result = subprocess.run(
        [uv, "build", "--offline", "--wheel", "--out-dir", str(output)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    (wheel,) = output.glob("*.whl")
    return wheel


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_actual_wheel_legacy_clients_and_downgrade_barriers_preserve_owned_state(
    tmp_path_factory, compatibility_wheel, prefix
):
    result = journey(tmp_path_factory.mktemp("compat") / "journey", compatibility_wheel, prefix)
    assert result["source_only"]
    assert not result["installed_acceptance"]
    assert not result["production_acceptance"]
    assert result["known_original_unchanged"]
    assert result["unknown_remains_unknown"]
    assert result["downgrade_phase"] == "downgrade_hold"
    assert result["schedules_disabled"]
    assert (
        result["wheel_sha256"] == hashlib.sha256(Path(compatibility_wheel).read_bytes()).hexdigest()
    )
    assert all(p["joined"] and not p["forced_cleanup"] for p in result["processes"])


def test_manual_drill_requires_the_exact_explicit_artifact_before_creating_state(
    tmp_path, compatibility_wheel
):
    workspace = tmp_path / "must-remain-absent"
    with pytest.raises(AssertionError):
        main(
            [
                "drill",
                "--workspace",
                str(workspace),
                "--wheel",
                str(compatibility_wheel),
                "--wheel-sha256",
                "0" * 64,
            ]
        )
    assert not workspace.exists()
