"""Local proc/pidfd and unsafe-file refusals; actual Root cgroup proof is separate."""

import os
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_cgroup import (
    ProtectedProviderCgroupParent,
    ProviderCgroupError,
    _at,
    _directory,
    _pidfd_identity,
    _poll,
    _read,
    _start,
)


def test_unqualified_bootstrap_is_refused_before_any_kernel_effect():
    with pytest.raises(ProviderCgroupError):
        ProtectedProviderCgroupParent(
            cast("ProtectedProviderBootstrap", object()), unit="anything.service"
        )


def test_login_user_cannot_turn_decoded_settings_into_root_custody():
    if os.geteuid() == 0:
        pytest.skip("This refusal requires an actual unprivileged caller")
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    with pytest.raises(ProviderCgroupError):
        ProtectedProviderCgroupParent(bootstrap, unit="hfcache-storage-provider.service")


def test_retained_pidfd_pins_live_process_and_observes_actual_join():
    process = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", "import time; time.sleep(30)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    descriptor = -1
    try:
        descriptor = os.pidfd_open(process.pid)
        _pidfd_identity(descriptor, process.pid)
        assert _start(process.pid) > 0
        assert not _poll(descriptor)
        with pytest.raises(ProviderCgroupError):
            _pidfd_identity(descriptor, os.getpid())
        process.terminate()
        assert process.wait(timeout=5) < 0
        assert _poll(descriptor)
        # Once reaped, the descriptor does not authorize a later reused PID.
        with pytest.raises(ProviderCgroupError):
            _pidfd_identity(descriptor, process.pid)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        if descriptor >= 0:
            os.close(descriptor)


def test_regular_descriptor_cannot_substitute_for_a_pidfd(tmp_path):
    path = tmp_path / "ordinary-file"
    path.write_bytes(b"Pid:\t" + str(os.getpid()).encode())
    with path.open("rb") as stream, pytest.raises(ProviderCgroupError):
        _pidfd_identity(stream.fileno(), os.getpid())


def test_bounded_local_read_closes_its_descriptor_after_refusal(tmp_path):
    path = tmp_path / "oversize"
    path.write_bytes(b"x" * 20)
    before = set(Path("/proc/self/fd").iterdir())
    with pytest.raises(ProviderCgroupError):
        _read(path, maximum=8)
    assert set(Path("/proc/self/fd").iterdir()) == before


@pytest.mark.parametrize("kind", ["writable", "fifo", "symlink"])
def test_migration_control_refuses_unsafe_inode_without_following(tmp_path, kind):
    path = tmp_path / "cgroup.procs"
    if kind == "fifo":
        os.mkfifo(path, 0o600)
    elif kind == "symlink":
        path.symlink_to("/proc/self/status")
    else:
        path.write_bytes(b"")
        path.chmod(0o622)
    directory = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY)
    try:
        with pytest.raises((OSError, ProviderCgroupError)):
            _at(directory, path.name)
    finally:
        os.close(directory)


def test_directory_walk_rejects_symlink_without_following_proc_self():
    with pytest.raises(NotADirectoryError):
        _directory(Path("/proc/self"))
