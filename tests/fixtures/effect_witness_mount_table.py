"""Exercise the production mount-table reader with a private PID 1 and real Landlock."""

import errno
import os
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import create_autospec

import pytest

from hfcache import job_effect_witness as witness
from hfcache.job_protocol import JobProtocolError


def observe(channel: socket.socket, point: Path) -> None:
    host_pid = Path("/proc/1/ns/pid").stat().st_ino
    host_mount = Path("/proc/1/ns/mnt").stat().st_ino
    with witness._host_table(host_pid, host_mount) as table:
        os.unshare(os.CLONE_NEWNS)
        assert Path("/proc/self/ns/mnt").stat().st_ino != host_mount
        root = point.parent
        # This private PID 1 supplies local rule paths to the real confinement call.
        boot = create_autospec(witness._WitnessInputs, instance=True)
        boot.source = SimpleNamespace(path=root / "bootstrap")
        boot.settings = SimpleNamespace(authority_marker=root / "marker", state_directory=root)
        witness._restrict(boot, root / "witness.sock", table)
        with pytest.raises(PermissionError) as denied:
            Path("/proc/1/ns/mnt").stat()
        assert denied.value.errno == errno.EACCES
        before = witness._live_host_table(table)
        channel.sendall(b"1")
        assert channel.recv(1) == b"2"
        changed = witness._live_host_table(table)
        assert before != changed
        assert any(row.split()[4] == bytes(point) for row in changed.splitlines())
        with Path("/proc/self/mountinfo").open("rb") as private, pytest.raises(JobProtocolError):
            witness._live_host_table(private.fileno())
        channel.sendall(b"3")
        assert channel.recv(1) == b"4"
        with pytest.raises(JobProtocolError):
            witness._live_host_table(table)


def main(point: Path) -> None:
    assert os.getpid() == 1
    assert os.geteuid() == 0
    point.mkdir()
    (point.parent / "bootstrap").touch()
    (point.parent / "marker").touch()
    parent, child = socket.socketpair()
    pid = os.fork()
    if pid == 0:
        parent.close()
        with child:
            observe(child, point)
        os._exit(0)
    child.close()
    try:
        with parent:
            parent.settimeout(15)
            assert parent.recv(1) == b"1"
            subprocess.run(["mount", "-t", "tmpfs", "-o", "size=64k", "tmpfs", point], check=True)
            parent.sendall(b"2")
            assert parent.recv(1) == b"3"
            os.unshare(os.CLONE_NEWNS)
            parent.sendall(b"4")
    finally:
        _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0


if __name__ == "__main__":
    main(Path(sys.argv[1]))
