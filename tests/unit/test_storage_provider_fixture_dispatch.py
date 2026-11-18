"""Real local Popen/FIFO dispatch, explicit selected/Root/cgroup substitutes.

This is not installed Root or NFS acceptance; no mount syscall is executed.
"""

import base64
import errno
import os
import select
import stat
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_cgroup as cgroup_module
from hfcache.storage_provider_cgroup import _KernelParentOwner
from hfcache.storage_provider_fixture_cgroup import (
    FixtureCohortScope,
    FixtureHelperPhase,
    OperatorFixtureHelperCgroup,
    ProtectedOperatorFixtureCgroupParent,
)
from hfcache.storage_provider_fixture_executor import FixtureExecutorError
from hfcache.storage_provider_fixture_journal import FixturePhase, FixtureProcessFacts
from hfcache.storage_provider_fixture_manifest import FrozenFixtureInput
from hfcache.storage_provider_fixture_outcome import (
    FixtureHelperPreparedAddress,
    FixtureOutcomeScope,
    encode_fixture_helper_prepared_address,
)
from hfcache.storage_provider_fixture_resource import OperatorFixtureMountResource

pytest_plugins = ["tests.unit.test_storage_provider_fixture_executor"]


def _native_group(execution, monkeypatch, *, prepare=True):
    parent = object.__new__(ProtectedOperatorFixtureCgroupParent)
    parent._pid = os.getpid()
    parent._kernel = _KernelParentOwner(Path("/unit-no-physical-cgroup"), (0, 0), ())
    group = object.__new__(OperatorFixtureHelperCgroup)
    parent._kernel.active = group
    group._pid, group._parent = os.getpid(), parent
    group._fenced = group._removed = group._gate_released = group._gate_aborted = False
    group._prepared, group._attested = True, False
    group._uncertain_descriptors = ()
    group._gate_read = group._gate_write = -1
    group._gate_identities, group._gate_flags = {}, {}
    group.scope = FixtureCohortScope(
        execution.scope.plan_id,
        execution.scope.plan_sha256,
        execution.scope.attempt_id,
        execution.scope.admission_sha256,
        0,
        FixtureHelperPhase.MOUNT_EXPORT,
        "/system.slice/hfcache-storage-provider-test-012345abcdef.service/fixture-"
        + "b" * 32
        + "-mount-export",
    )
    monkeypatch.setattr(
        cgroup_module,
        "_root_gate_info",
        lambda info: cgroup_module._need(stat.S_ISFIFO(info.st_mode)),
    )
    monkeypatch.setattr(group, "validate", lambda: None)
    monkeypatch.setattr(group, "_retained", lambda: None)
    monkeypatch.setattr(group, "request_kill", lambda: None)
    monkeypatch.setattr(group, "attest_privileged", lambda: setattr(group, "_attested", True))
    group._pin = -1
    if prepare:
        group._prepare_effect_pair()
    return group


@pytest.fixture
def local_dispatch(owned_execution, monkeypatch):
    h = owned_execution
    execution, executor = h.execution, h.executor
    monkeypatch.setattr(os, "getresuid", lambda: (0, 0, 0))
    program, producer = executor.program, executor.producer
    program._pid, program._failed, program._closed = os.getpid(), False, False
    program._uncertain_descriptors, program._owned = (), {}
    program.plan = executor.plan
    producer._pid, producer._failed, producer._closed = os.getpid(), False, False
    producer._uncertain, producer._opaque_uncertainty, producer._owned = (), False, {}
    producer.plan, producer.lease, producer._active_admission = (
        executor.plan,
        executor.lease,
        execution.admission,
    )
    producer._dispatch_reservation = lambda actual: cgroup_module._need(actual is execution)
    launch = FrozenFixtureInput(cast("Any", producer), "unit-launch", b"immutable unit launch")
    execution._launch = launch
    old = execution.scope
    execution._scope = FixtureOutcomeScope(
        old.plan_id,
        old.plan_sha256,
        old.attempt_id,
        old.admission_sha256,
        launch.digest,
        old.binding_index,
        old.phase,
    )
    for key, value in asdict(execution.scope).items():
        if key not in {"launch_sha256", "phase"}:
            setattr(execution.admission.record, key, value)
    execution.admission.record.digest = execution.scope.admission_sha256
    group = _native_group(execution, monkeypatch)
    execution._group = group
    echo_r, echo_w = os.pipe2(os.O_CLOEXEC)
    frame = encode_fixture_helper_prepared_address(
        FixtureHelperPreparedAddress(execution.scope, "192.0.2.4")
    )
    code = """import os,sys,base64,time
r,result,ready,echo=map(int,sys.argv[1:5]);os.write(result,base64.b64decode(sys.argv[5]));os.write(ready,b'R')
data=b''
while True:
 part=os.read(r,2)
 if not part:break
 data+=part
os.write(echo,data or b'0')
while True:time.sleep(30)
"""
    process = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            code,
            str(group._gate_read),
            str(execution._result_w),
            str(execution._ready_w),
            str(echo_w),
            base64.b64encode(frame).decode(),
        ],
        pass_fds=(group._gate_read, execution._result_w, execution._ready_w, echo_w),
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.close(echo_w)
    execution._process = process
    execution._pidfd = execution._own(os.pidfd_open(process.pid))
    execution._birth = execution._process_birth(process.pid)
    execution._facts = FixtureProcessFacts(
        process.pid, execution._birth, group.scope.cgroup, "1" * 64, "2" * 64, "3" * 64
    )
    execution._attached_recorded = True
    for attr in ("_ready_w", "_result_w"):
        execution._close(attr)
    resource = cast("Any", object.__new__(OperatorFixtureMountResource))
    resource._execution, resource._capture_attempted, resource._root_fd = execution, False, -1
    resource._sdk_known = resource._pin_ready = lambda **_kwargs: None
    execution._resource = resource
    h.poll_until(lambda observation: observation.prepared)
    try:
        yield SimpleNamespace(
            execution=execution,
            executor=executor,
            process=process,
            group=group,
            echo=echo_r,
            events=h.events,
            resource=resource,
        )
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=3)
        for attr in ("_gate_read", "_gate_write"):
            if getattr(group, attr) >= 0:
                group._close_owned(attr)
        os.close(echo_r)


def _echo(h):
    assert select.select([h.echo], [], [], 2)[0]
    return os.read(h.echo, 8)


def test_exact_dispatched_endpoint_is_durable_before_single_h_and_eof(local_dispatch, monkeypatch):
    h = local_dispatch
    gate = h.group._gate_write
    native = os.write
    observed = []

    def write(fd, raw):
        if fd == gate and raw == b"H":
            assert h.execution._effect_attempted
            assert h.execution.accepted_dispatch is h.execution._dispatch
            facts = h.events[-1][0][1]
            assert facts.phase is FixturePhase.DISPATCHING
            assert facts.address == "192.0.2.4"
            observed.append(raw)
            h.execution.target.validate_before_effect = lambda: pytest.fail(
                "covered target checked after H"
            )
        return native(fd, raw)

    monkeypatch.setattr(os, "write", write)
    dispatch = h.execution.dispatch()
    assert dispatch is h.execution.accepted_dispatch
    assert _echo(h) == b"H"
    assert observed == [b"H"]
    assert not h.execution.observe().prepared
    with pytest.raises(FixtureExecutorError):
        h.execution.dispatch()
    assert observed == [b"H"]


def test_journal_unknown_before_dispatch_cannot_write_h(local_dispatch):
    h = local_dispatch

    def append(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "unit journal publication")

    h.executor.journal.append = append
    with pytest.raises(FixtureExecutorError):
        h.execution.dispatch()
    assert not h.execution._effect_attempted
    with pytest.raises(FixtureExecutorError):
        _ = h.execution.accepted_dispatch
    assert _echo(h) == b"0"


@pytest.mark.parametrize("defect", ["source", "binding", "resource", "pidfd", "ready"])
def test_late_native_scope_failure_refuses_h(local_dispatch, defect):
    h = local_dispatch
    if defect == "source":
        h.executor.program._uncertain_descriptors = (999,)
    elif defect == "binding":
        h.execution.admission.record.binding_index = 1
    elif defect == "resource":
        h.resource._sdk_known = lambda **_kwargs: (_ for _ in ()).throw(FixtureExecutorError())
    elif defect == "pidfd":
        h.execution._birth += 1
    else:
        h.execution._ready_buffer += b"X"
    with pytest.raises(FixtureExecutorError):
        h.execution.dispatch()
    assert not h.execution._effect_attempted
    assert _echo(h) == b"0"


def test_write_error_retains_actual_dispatch_and_never_retries_h(local_dispatch, monkeypatch):
    h = local_dispatch
    native = os.write
    gate = h.group._gate_write

    def write(fd, raw):
        if fd == gate and raw == b"H":
            raise BrokenPipeError
        return native(fd, raw)

    monkeypatch.setattr(os, "write", write)
    with pytest.raises(FixtureExecutorError) as failure:
        h.execution.dispatch()
    assert failure.value.retained is h.execution
    dispatch = h.execution.accepted_dispatch
    assert dispatch.scope == h.execution.scope
    assert h.group._gate_released
    assert _echo(h) == b"0"
    with pytest.raises(FixtureExecutorError):
        h.execution.dispatch()
    assert h.execution.accepted_dispatch is dispatch


def test_h_then_uncertain_writer_close_retains_reused_fd_and_closes_known_reader(
    local_dispatch, monkeypatch, tmp_path
):
    h = local_dispatch
    writer, reader = h.group._gate_write, h.group._gate_read
    native_close, native_open = os.close, os.open
    replacement = tmp_path / "owned-replacement"
    replacement.write_bytes(b"owned")
    reused = []

    def close(fd):
        if fd == writer and not reused:
            native_close(fd)
            reused.append(native_open(replacement, os.O_RDONLY | os.O_CLOEXEC))
            assert reused[0] == fd
            raise RuntimeError
        return native_close(fd)

    monkeypatch.setattr(os, "close", close)
    try:
        with pytest.raises(FixtureExecutorError):
            h.execution.dispatch()
        assert _echo(h) == b"H"
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino
        with pytest.raises(OSError, match="Bad file descriptor"):
            os.fstat(reader)
        assert h.group._parent._kernel.failed
        assert h.execution.accepted_dispatch is h.execution._dispatch
        with pytest.raises(FixtureExecutorError):
            h.execution.dispatch()
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        if reused:
            native_close(reused[0])
