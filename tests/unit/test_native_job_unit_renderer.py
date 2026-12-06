"""Offline native job fragments must match the packaged entry points and role boundaries."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from hfcache.job_worker_bootstrap import _arguments
from tests.unit.test_storage_policy import policy_payload

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts/render-native-job-unit.py"
_CAPSULE = "a" * 64
_SERVER = """schema_version = 1
[credentials.writer]
file = "/site/private/http"
[read_index]
profile = "indexed"
directory = "/var/lib/hfcache/read-index"
[authority]
profile = "database"
execution_mode = "running"
[authority.jobs]
worker_secret = {file = "/site/private/job-key"}
qualification_file = "/etc/hfcache/fence.json"
writer_socket = "/run/hfcache/job-writer.sock"
verifier_socket = "/run/hfcache/job-verifier.sock"
companion_lock = "/run/hfcache/companion.lock"
instance_lock_directory = "/run/hfcache/instances"
writer_uid = 1234
verifier_uid = 1234
[storage_targets]
profile = "database"
provider = "native"
execution = "native"
policy_file = "/etc/hfcache/storage-policy.json"
"""


def invoke(tmp_path, role, *options):
    server = tmp_path / "server.toml"
    server.write_text(_SERVER)
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps(policy_payload()))
    return subprocess.run(
        [
            sys.executable,
            str(_SCRIPT),
            role,
            _CAPSULE,
            "--server-copy",
            str(server),
            "--policy-copy",
            str(policy),
            *options,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("role", ["writer", "verifier", "observer"])
def test_rendered_roles_match_real_module_and_confinement(tmp_path, role):
    guard = "/opt/hfcache/releases/0.3.13/scripts/restrict-native-observer-ioctl.py"
    options = (
        ["--observer-guard", guard]
        if role == "observer"
        else ["--cohort-slice", "hfcachejobs.slice"]
    )
    if role == "writer":
        options += ["--hub-credential", "/etc/credstore.encrypted/hf-token"]
    result = invoke(tmp_path, role, *options, "--mask", "/site/backups")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert "InaccessiblePaths=/site/backups" in lines
    assert "InaccessiblePaths=/site/private/job-key" in lines
    assert "InaccessiblePaths=/site/private/http" in lines
    assert "InaccessiblePaths=/var/lib/hfcache/read-index" in lines
    assert "ProtectSystem=strict" in lines
    assert "CapabilityBoundingSet=" in lines
    assert not any(line.startswith("ReadWritePaths=/srv") for line in lines)
    assert not any(line.startswith("ReadWritePaths=/var/lib") for line in lines)
    assert "[Install]" not in lines
    (launch,) = (line.removeprefix("ExecStart=") for line in lines if line.startswith("ExecStart="))
    args = shlex.split(launch)
    assert args[:2] == ["/usr/bin/setpriv", "--no-new-privs"]
    interpreter = f"/opt/hfcache/storage-provider/issuer-artifacts/{_CAPSULE}/bin/python3.14"
    command = args[args.index(interpreter) + 1 :]
    assert command[:2] == ["-IB", "-m"]
    assert ("PrivateNetwork=yes" in lines) == (role != "writer")
    assert any(line.startswith("LoadCredentialEncrypted=") for line in lines) == (role == "writer")
    assert ("UMask=0027" in lines) == (role != "observer")
    assert ("RestrictSUIDSGID=no" in lines) == (role != "observer")
    denied = {
        call
        for line in lines
        if line.startswith("SystemCallFilter=~")
        for call in line.removeprefix("SystemCallFilter=~").split()
    }
    metadata = {"@chown", "@aio", "fchmodat2", "utimensat", "setxattrat", "removexattrat"}
    if role == "observer":
        assert metadata <= denied
    else:
        assert denied.isdisjoint(metadata)

    other = "writer" if role == "verifier" else "verifier"
    assert f"InaccessiblePaths=/run/hfcache/job-{other}.sock" in lines
    if role == "observer":
        assert args[2:8] == ["/usr/bin/python3.12", "-I", "-S", "-B", guard, "/usr/bin/setpriv"]
        assert "ioctl" not in denied
        assert "Slice=system.slice" in lines
        assert not any(line.startswith("ReadWritePaths=") for line in lines)
        assert "path-beneath:read-file:/srv/hfcache" in args
        assert command[2:] == [
            "hfcache.job_target_recovery_runner",
            "--attempt",
            "%i",
            "--config",
            "/etc/hfcache/config.toml",
            "--storage-policy",
            "/etc/hfcache/storage-policy.json",
            "--controller-socket",
            "/run/hfcache/job-writer.sock",
            "--lock-directory",
            "/run/hfcache",
        ]
    else:
        assert command[2] == "hfcache.job_worker_bootstrap"
        parsed = _arguments(command[3:])
        assert parsed.role == role
        assert parsed.controller_socket == Path(f"/run/hfcache/job-{role}.sock")
        assert parsed.instance_lock == Path(f"/run/hfcache/instances/{role}.lock")
        assert bool(parsed.hub_token_file) == (role == "writer")
        assert parsed.expected_controller_uid == parsed.expected_socket_owner_uid == 1234


@pytest.mark.parametrize(
    ("role", "options"),
    [
        ("writer", ["--cohort-slice", "system.slice"]),
        ("writer", ["--cohort-slice", "good.slice", "--mask", "/site/%n"]),
        ("writer", ["--cohort-slice", "good.slice", "--mask", "/srv"]),
        ("writer", ["--cohort-slice", "good.slice", "--mask", "/run/hfcache/job-writer.sock"]),
        ("writer", ["--cohort-slice", "good.slice", "--hub-credential", "/site/private/job-key"]),
        ("observer", []),
        (
            "observer",
            ["--observer-guard", "/opt/hfcache/current/scripts/restrict-native-observer-ioctl.py"],
        ),
        ("observer", ["--hub-credential", "/site/token"]),
    ],
)
def test_refuses_invalid_or_conflicting_inputs_without_output(tmp_path, role, options):
    result = invoke(tmp_path, role, *options)
    assert result.returncode != 0
    assert not result.stdout


@pytest.mark.parametrize("role", ["writer", "verifier"])
@pytest.mark.parametrize("unit", [None, "supervisor", "trusted-role-slot-1.service"])
def test_effect_unit_projects_only_public_receipts_and_private_socket_directory(
    tmp_path, role, unit
):
    launcher = "/opt/hfcache/releases/0.3.13/scripts/launch-native-effect-cohort.py"
    result = invoke(
        tmp_path,
        role,
        "--cohort-slice",
        "hfcachejobs.slice",
        "--effect-launcher",
        launcher,
        "--effect-slots",
        "2",
        *(["--effect-unit", unit] if unit else []),
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    public = "/etc/hfcache/storage-provider/effect-role-enrollments"
    assert "InaccessiblePaths=/var/lib/hfcache-storage-provider" in lines
    assert (
        f"BindReadOnlyPaths=/var/lib/hfcache-storage-provider/effect-role-enrollments:{public}"
        in lines
    )
    assert "InaccessiblePaths=/var/lib/hfcache/read-index" in lines
    (raw,) = (line.removeprefix("ExecStart=") for line in lines if line.startswith("ExecStart="))
    args = shlex.split(raw)
    assert args[:6] == [
        "/usr/bin/setpriv",
        "--no-new-privs",
        "/usr/bin/python3.12",
        "-ISB",
        launcher,
        "/usr/bin/setpriv",
    ]
    assert f"path-beneath:read-file:{public}" in args
    assert "path-beneath:read-file:/proc/locks" in args
    assert "path-beneath:read-file:/var/lib/hfcache-storage-provider" not in args
    directory = "/run/hfcache/instances/effect-owner"
    assert (f"path-beneath:read-file,make-sock,remove-file:{directory}" in args) == (
        role == "writer" and unit in {None, "supervisor"}
    )
    assert (f"ReadWritePaths={directory}" in lines) == (
        role == "writer" and unit in {None, "supervisor"}
    )
    if unit:
        assert args[args.index("--effect-unit") + 1] == unit
