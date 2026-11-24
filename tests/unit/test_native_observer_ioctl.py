"""The native observer keeps its timed private socket while other ioctls are denied."""

import fcntl
import os
import platform
import subprocess
import sys
import termios
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts/restrict-native-observer-ioctl.py"
_HOST_PYTHON = Path("/usr/bin/python3.12")
_SETPRIV = Path("/usr/bin/setpriv")
_PROBE = """
import errno, fcntl, os, socket, struct, sys, termios, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from hfcache.verification_protocol import connect_private
from hfcache.job_ipc import receive_message, send_message
from hfcache.job_target_recovery import Recheck
directory = Path(sys.argv[2])
endpoint = directory / "controller.sock"
request = Recheck(action="recheck", challenge="a"*32)
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
    parent = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
    try:
        listener.bind(f"/proc/self/fd/{parent}/{endpoint.name}")
    finally:
        os.close(parent)
    endpoint.chmod(0o600)
    listener.listen(1)
    with connect_private(endpoint, expected_uid=os.geteuid(), timeout_seconds=2) as observer:
        with listener.accept()[0] as peer:
            send_message(peer, request)
            assert receive_message(observer, deadline=time.monotonic()+2) == request.model_dump()
            send_message(observer, request)
            assert receive_message(peer, deadline=time.monotonic()+2) == request.model_dump()
with (directory / "canary").open("rb") as original:
    flags = fcntl.fcntl(original, fcntl.F_GETFD)
    fcntl.fcntl(original, fcntl.F_SETFD, flags & ~fcntl.FD_CLOEXEC)
    fcntl.ioctl(original, termios.FIOCLEX)
    assert fcntl.fcntl(original, fcntl.F_GETFD) & fcntl.FD_CLOEXEC
    for command in (termios.FIONREAD, termios.FIONCLEX, 0x80086601):
        try:
            fcntl.ioctl(original, command, struct.pack("Q", 0))
        except OSError as error:
            assert error.errno == errno.EPERM
        else:
            raise AssertionError("another ioctl reached the file")
"""


@pytest.mark.skipif(
    not (
        _HOST_PYTHON.exists() and _SETPRIV.exists() and Path("/usr/lib64/libseccomp.so.2").exists()
    )
    or platform.machine() != "x86_64"
    or os.geteuid() == 0,
    reason="native CentOS unprivileged x86-64 observer prerequisites unavailable",
)
def test_native_observer_preserves_actual_timed_ipc_and_denies_other_ioctls(tmp_path):
    (tmp_path / "canary").write_bytes(b"original")
    with (tmp_path / "canary").open("rb") as original:
        assert fcntl.ioctl(original, termios.FIONREAD, b"0000") == (8).to_bytes(4, sys.byteorder)
    probe = tmp_path / "observer-entry.py"
    probe.write_text(_PROBE)
    launcher = [
        str(_SETPRIV),
        "--no-new-privs",
        str(_HOST_PYTHON),
        "-I",
        "-S",
        "-B",
        str(_SCRIPT),
        str(_SETPRIV),
        "--no-new-privs",
        sys.executable,
        "-IB",
    ]
    run = subprocess.run(
        [*launcher, str(probe), str(_SCRIPT.parents[1] / "src"), str(tmp_path)],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert run.returncode == 0, run.stderr
    module = subprocess.run(
        [*launcher, "-m", "hfcache.job_target_recovery_runner", "--help"],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert module.returncode == 0, module.stderr
    assert "--controller-socket" in module.stdout
    assert (tmp_path / "canary").read_bytes() == b"original"


def test_helper_refuses_an_unenrolled_next_launcher(tmp_path):
    effect = tmp_path / "ran"
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(_SCRIPT),
            sys.executable,
            "-IB",
            "-c",
            "from pathlib import Path; import sys; Path(sys.argv[1]).touch()",
            str(effect),
        ],
        check=False,
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 20
    assert not effect.exists()
