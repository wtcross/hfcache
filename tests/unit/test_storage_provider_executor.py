"""Actual bounded nonblocking pipe behavior and login refusal; no Root/NFS proof."""

import errno
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache.storage_provider_executor import (
    ProtectedProviderExecutor,
    ProviderExecutorError,
    ProviderPayloadExecution,
    _control_pipes,
    _drain,
)

if TYPE_CHECKING:
    from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
    from hfcache.storage_provider_cgroup import ProtectedProviderCgroupParent
    from hfcache.storage_provider_manifest import ProtectedProviderManifestStore
    from hfcache.storage_provider_program import ProtectedProviderProgram


def test_empty_nonblocking_observation_does_not_wait_for_a_writer():
    reader, writer = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
    buffer = bytearray()
    try:
        assert _drain(reader, buffer, 10) == (False, False)
        assert not buffer
        os.close(writer)
        writer = -1
        assert _drain(reader, buffer, 10) == (True, False)
    finally:
        os.close(reader)
        if writer >= 0:
            os.close(writer)


def test_blocking_descriptor_is_refused_before_any_pipe_read():
    reader, writer = os.pipe2(os.O_CLOEXEC)
    try:
        with pytest.raises(ProviderExecutorError):
            _drain(reader, bytearray(), 10)
    finally:
        os.close(reader)
        os.close(writer)


def test_second_control_pipe_failure_closes_the_actual_first_pipe(monkeypatch):
    original = os.pipe2
    calls = 0

    def failed_second(flags):
        nonlocal calls
        calls += 1
        if calls == 2:
            message = "owned fixture descriptor limit"
            raise OSError(errno.EMFILE, message)
        return original(flags)

    before = set(Path("/proc/self/fd").iterdir())
    monkeypatch.setattr(os, "pipe2", failed_second)
    with pytest.raises(OSError, match="owned fixture descriptor limit"):
        _control_pipes()
    assert calls == 2
    assert set(Path("/proc/self/fd").iterdir()) == before


@pytest.mark.parametrize("method", ["observe", "request_stop", "retire_completed"])
def test_fork_copy_refuses_before_accessing_an_inherited_mutex(method):
    execution = object.__new__(ProviderPayloadExecution)
    # This object has no Root authority or usable descriptors. A foreign PID
    # must refuse even before accessing the deliberately absent inherited mutex.
    execution._owner = cast("ProtectedProviderExecutor", SimpleNamespace(_pid=os.getpid() + 1))
    with pytest.raises(ProviderExecutorError):
        getattr(execution, method)()


@pytest.mark.parametrize(("emitted", "maximum"), [(65540, 65540), (100000, 4096)])
def test_actual_producer_is_drained_to_eof_with_bounded_retention(emitted, maximum):
    process = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            (
                "import os,sys; remaining=int(sys.argv[1]); "
                "\nwhile remaining: remaining-=os.write(1,b'x'*min(4096,remaining))"
            ),
            str(emitted),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    assert process.stdout is not None
    os.set_blocking(process.stdout.fileno(), False)
    buffer, exceeded = bytearray(), False
    deadline = time.monotonic() + 5
    try:
        while True:
            ended, overflow = _drain(process.stdout.fileno(), buffer, maximum)
            exceeded |= overflow
            assert len(buffer) <= maximum
            if ended:
                break
            assert time.monotonic() < deadline
            time.sleep(0.001)
        assert process.wait(timeout=5) == 0
        assert buffer == b"x" * min(emitted, maximum)
        assert exceeded == (emitted > maximum)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        process.stdout.close()


def test_login_identity_cannot_manufacture_protected_executor():
    if os.geteuid() == 0:
        pytest.skip("Actual non-Root refusal requires a login caller")
    with pytest.raises(ProviderExecutorError):
        ProtectedProviderExecutor(
            cast("ProtectedProviderBootstrap", object()),
            program=cast("ProtectedProviderProgram", object()),
            store=cast("ProtectedProviderManifestStore", object()),
            parent=cast("ProtectedProviderCgroupParent", object()),
        )
