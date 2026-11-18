"""Actual local processes/pidfds/FIFOs; Root/cgroup/source roles substituted.

No mount/unmount, native old-controller freeze, installed profile or Root recovery
qualification is claimed by these source-lifetime vectors.
"""

import fcntl
import json
import os
import select
import signal
import stat
import subprocess
import threading
import time
import warnings
from contextlib import contextmanager, suppress
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_recovery_cgroup as cg
from hfcache import storage_provider_fixture_recovery_executor as module
from hfcache import storage_provider_fixture_recovery_program as program_module
from hfcache.storage_mounts import MountRecord
from hfcache.storage_provider_cgroup import ProviderCgroupError, _KernelParentOwner, _poll
from hfcache.storage_provider_fixture_outcome import FixtureOutcomeScope
from hfcache.storage_provider_fixture_recovery import RecoveryExecutionScope
from hfcache.storage_provider_fixture_recovery_stage import encode_recovery_prepared

GOLDEN = (
    Path(__file__).parents[1]
    / "fixtures/schemas/private/storage-provider-fixture-recovery-launch.json"
)


@pytest.fixture
def local_execution(tmp_path, monkeypatch):  # noqa: PLR0915 - explicit retained native process/role fixture
    """Actual native slots/processes, explicit non-authority source/Root substitutes."""
    trace: list[Any] = []
    state = SimpleNamespace(
        loan=False, source=False, postchecks=0, prepared=False, dispatching=False
    )
    executor = object.__new__(module.ProtectedFixtureRecoveryExecutor)
    executor._pid, executor._mutex, executor._owner_key = os.getpid(), threading.RLock(), object()
    executor._closed, executor._current = False, None
    executor._executions = []
    owner = SimpleNamespace(prepared_ipv4="192.0.2.10")
    executor.owner = cast("Any", owner)
    execution = module.FixtureRecoveryExecution(executor, 30)
    executor._current = execution
    executor._executions.append(execution)
    row = json.loads(GOLDEN.read_bytes())
    old = row["scope"]["old_scope"]
    execution._scope = RecoveryExecutionScope(
        FixtureOutcomeScope(**old), row["scope"]["recovery_id"], execution.execution_id, 2
    )
    owner.old_admission_json = row["old_admission_json"].encode()
    execution._launch_sha256 = "a" * 64

    def retained(actual):
        assert actual is execution
        actual._known_metadata()
        if state.loan:
            assert state.loan is execution

    def current(actual):
        retained(actual)
        assert not state.loan
        assert not state.source

    @contextmanager
    def effect_guard(dispatch):
        assert dispatch is execution._dispatch
        current(execution)
        trace.append("effect-guard")
        yield
        execution._known_metadata()

    owner.validate_retained = retained
    owner.validate_before_effect = current
    owner.effect_guard = effect_guard
    owner._record_prepared = lambda actual, **_kwargs: trace.append(("prepared", actual))
    owner._record_dispatching = lambda dispatch, **_kwargs: trace.append(("dispatching", dispatch))
    owner._record_returned = lambda actual, **_kwargs: trace.append(("returned", actual._outcome))
    owner._record_fenced = lambda actual, fence, **_kwargs: trace.append(
        ("fenced", actual._process.returncode, fence)
    )
    executor.program = cast(
        "Any",
        SimpleNamespace(
            validate=lambda: current(execution),
            _pid=os.getpid(),
            _mutex=threading.RLock(),
            _owned={},
            _uncertain_descriptors=(),
            _failed=False,
            _closed=False,
        ),
    )
    parent = object.__new__(cg.ProtectedFixtureRecoveryCgroupParent)
    parent.owner, parent._pid, parent._closed = cast("Any", owner), os.getpid(), False
    parent._kernel_owner = _KernelParentOwner(tmp_path, (0, 0), ())
    parent._descriptor = -1
    parent._uncertain = ()
    parent._path = tmp_path
    executor.parent = parent
    group = object.__new__(cg.FixtureRecoveryCohort)
    parent._kernel.active = group
    execution._group = group
    group._parent, group.execution, group._pid = parent, execution, os.getpid()
    group._token = object()
    group.scope, group.cgroup = execution.scope, "/unit-source-substitute/recovery"
    group._fenced = group._removed = group._gate_released = group._gate_aborted = False
    group._prepared, group._attested = True, False
    group._uncertain_descriptors = ()
    group._gate_read = group._gate_write = group._pidfd = -1
    group._original_pin = group._recovery_pin = -1
    group._gate_identities, group._gate_flags, group._owned = {}, {}, {}
    group._pin_provenance = {}
    group._leader = None
    group._parent_identity = group._cohort_identity = (0, 0, stat.S_IFDIR | 0o755, 0, 0)
    monkeypatch.setattr(cg, "_root_gate_info", lambda info: cg._need(stat.S_ISFIFO(info.st_mode)))
    monkeypatch.setattr(group, "_retained", group._owner)
    monkeypatch.setattr(group, "validate", lambda: retained(execution))
    monkeypatch.setattr(group, "request_kill", lambda: trace.append("cgroup-kill-request"))
    monkeypatch.setattr(group, "attest_privileged", lambda: setattr(group, "_attested", True))
    monkeypatch.setattr(group, "attach_gated", lambda actual: cg._need(actual is group._leader))
    group._prepare_effect_pair()
    execution._pipe("_ready_r", "_ready_w", parent_reads=True)
    execution._pipe("_result_r", "_result_w", parent_reads=True)
    execution._pipe("_attachment_r", "_attachment_w", parent_reads=False)
    processes = []

    def start(*, exit_after_result=False, ready=b"R"):

        frame = encode_recovery_prepared(
            asdict(execution.scope), execution._launch_sha256, owner.prepared_ipv4
        )
        code = """import os,sys,time,base64,json,hashlib
r,result,ready=map(int,sys.argv[1:4]);frame=bytes.fromhex(sys.argv[4]);mark=bytes.fromhex(sys.argv[5]);exits=sys.argv[6]=='1'
os.write(result,frame);os.write(ready,mark)
value=b''
while True:
 part=os.read(r,2)
 if not part:break
 value+=part
if value==b'H':
 prepared=json.loads(frame[4:]);raw=json.dumps({'schema_version':1,'kind':'operator-fixture-recovery-outcome','scope':prepared['scope'],'launch_sha256':prepared['launch_sha256'],'status':'returned-ok','errno':None},sort_keys=True,separators=(',',':')).encode()+b'\\n'
 os.write(result,len(raw).to_bytes(4,'big')+raw)
 if exits:sys.exit(0)
while True:time.sleep(30)
"""
        process = subprocess.Popen(
            [
                "/usr/bin/python3.12",
                "-I",
                "-S",
                "-B",
                "-c",
                code,
                str(group._gate_read),
                str(execution._result_w),
                str(execution._ready_w),
                frame.hex(),
                ready.hex(),
                "1" if exit_after_result else "0",
            ],
            pass_fds=(group._gate_read, execution._result_w, execution._ready_w),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        processes.append(process)
        execution._process = process
        execution._pidfd = execution._own(os.pidfd_open(process.pid, 0))
        execution._birth = execution._process_birth(process.pid)
        group.retain_gated(process)
        for attribute in ("_ready_w", "_result_w", "_attachment_r"):
            execution._close(attribute)
        return process

    def poll_until(predicate):
        deadline = time.monotonic() + 3
        observed = execution.observe()
        while not predicate(observed) and time.monotonic() < deadline:
            time.sleep(0.005)
            observed = execution.observe()
        assert predicate(observed), observed
        return observed

    def local_fence():
        # Actual process proof; physical cgroup empty/removal is the explicit fake.
        process = execution._process
        assert process is not None
        assert group._leader is process
        assert process.poll() is not None
        assert _poll(group._pidfd)
        assert type(process.wait(timeout=0)) is int
        for descriptor in tuple(group._owned):
            group._close_descriptor(descriptor)
        for attribute in ("_gate_write", "_gate_read"):
            group._close_owned(attribute)
        group._fenced = True
        parent._kernel.active = None
        return cg.FixtureRecoveryFence(group, group._token)

    monkeypatch.setattr(group, "fence_after_join", local_fence)
    try:
        yield SimpleNamespace(
            execution=execution,
            executor=executor,
            group=group,
            parent=parent,
            owner=owner,
            trace=trace,
            state=state,
            start=start,
            poll_until=poll_until,
        )
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=3)
        for descriptor, identity in tuple(execution._owned.items()):
            if identity is not None:
                with suppress(OSError):
                    os.close(descriptor)
        for descriptor, identity in tuple(group._owned.items()):
            if identity is not None:
                with suppress(OSError):
                    os.close(descriptor)
        for descriptor, identity in tuple(group._gate_identities.items()):
            if identity is not None:
                with suppress(OSError):
                    os.close(descriptor)


def test_real_success_result_exit_and_actual_fence_without_stop_request(local_execution):
    h = local_execution
    process = h.start(exit_after_result=True)
    h.poll_until(lambda row: row.prepared)
    dispatch = h.execution.dispatch()
    assert dispatch is h.execution.accepted_dispatch
    assert process.wait(timeout=3) == 0
    h.poll_until(
        lambda row: row.outcome is not None and h.execution._ready_eof and h.execution._result_eof
    )
    assert h.execution._outcome["status"] == "returned-ok"
    fence = h.execution.finish_held()
    fence.validate()
    assert not h.execution._aborted
    assert "cgroup-kill-request" not in h.trace
    assert h.trace[-1][0:2] == ("fenced", 0)
    assert h.executor._current is None


def test_real_success_result_hold_requires_actual_stop_join_not_deadline(local_execution):
    h = local_execution
    process = h.start()
    h.poll_until(lambda row: row.prepared)
    h.execution._deadline = 0
    h.execution.dispatch()
    h.poll_until(lambda row: row.outcome is not None)
    assert process.poll() is None
    with pytest.raises(ProviderCgroupError, match="provider-cohort-busy"):
        h.execution.finish_held()
    h.execution.request_stop()
    assert process.wait(timeout=3) == -signal.SIGKILL
    h.poll_until(lambda _row: h.execution._ready_eof and h.execution._result_eof)
    h.execution.finish_held()
    assert h.execution._outcome["status"] == "returned-ok"
    assert h.trace[-1][0:2] == ("fenced", -signal.SIGKILL)


def test_accepted_dispatch_retained_after_h_close_uncertainty_and_never_replayed(
    local_execution, tmp_path, monkeypatch
):
    h = local_execution
    h.start()
    h.poll_until(lambda row: row.prepared)
    original = os.close
    writer = h.group._gate_write
    calls = []
    replacement = []

    def close(number):
        calls.append(number)
        original(number)
        if number == writer:
            replacement.append(os.open(tmp_path / "replacement", os.O_CREAT | os.O_RDWR, 0o600))
            message = "close completed, callback refused"
            raise RuntimeError(message)

    monkeypatch.setattr(cg.os, "close", close)
    with pytest.raises(module.FixtureRecoveryExecutorError):
        h.execution.dispatch()
    monkeypatch.setattr(cg.os, "close", original)
    assert h.execution.accepted_dispatch is h.execution._dispatch
    assert calls.count(writer) == 1
    assert replacement == [writer]
    assert os.fstat(writer).st_size == 0
    assert h.parent._kernel.failed
    assert h.group._gate_read < 0
    with pytest.raises((ValueError, RuntimeError)):
        h.execution.dispatch()
    assert calls.count(writer) == 1
    original(writer)


def test_bad_prepared_byte_never_opens_effect_gate(local_execution):
    h = local_execution
    process = h.start(ready=b"FC")
    h.poll_until(lambda row: row.held)
    with pytest.raises(ProviderCgroupError):
        h.execution.dispatch()
    assert not h.execution._effect_attempted
    assert process.poll() is None
    assert not h.group._gate_released


def test_owned_first_fstat_loss_keeps_actual_replacement_not_numeric_close(
    local_execution, tmp_path, monkeypatch
):
    h = local_execution
    fd = os.open(tmp_path / "original", os.O_CREAT | os.O_RDWR, 0o600)
    native_stat, native_close = os.fstat, os.close
    replacements = []

    def fail(number):
        if number == fd:
            native_close(number)
            replacements.append(os.open(tmp_path / "replacement", os.O_CREAT | os.O_RDWR, 0o600))
            message = "first metadata lost after reused allocation"
            raise RuntimeError(message)
        return native_stat(number)

    monkeypatch.setattr(module.os, "fstat", fail)
    with pytest.raises(module.FixtureRecoveryExecutorError):
        h.execution._own(fd)
    monkeypatch.setattr(module.os, "fstat", native_stat)
    assert replacements == [fd]
    assert fd in h.execution._uncertain
    assert native_stat(fd).st_size == 0
    with pytest.raises(ProviderCgroupError):
        h.execution._fresh_metadata()
    native_close(fd)


def test_exact_matching_active_loan_allows_fresh_process_metadata_not_h(local_execution):
    h = local_execution
    h.state.loan = h.execution
    h.execution._fresh_metadata()
    with pytest.raises(AssertionError):
        h.owner.validate_before_effect(h.execution)
    h.state.loan = False
    h.owner.validate_before_effect(h.execution)


def test_original_ofd_duplicate_retains_actual_local_flock_until_close(tmp_path, local_execution):
    h = local_execution
    pins = []
    for name in ("original.lock", "recovery.lock"):
        fd = os.open(tmp_path / name, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pins.append(fd)
    duplicate = h.group._remember(os.dup(pins[0]))
    assert os.fstat(duplicate).st_ino == os.fstat(pins[0]).st_ino
    os.close(pins[0])
    contender = os.open(tmp_path / "original.lock", os.O_RDWR)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        h.group._close_descriptor(duplicate)
        fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(contender)
        os.close(pins[1])


def test_cohort_pin_initial_metadata_loss_retains_replacement_and_shared_slot(
    local_execution, tmp_path, monkeypatch
):
    h = local_execution
    fd = os.open(tmp_path / "original-pin", os.O_CREAT | os.O_RDWR, 0o600)
    native_stat, native_close = os.fstat, os.close
    replacements = []

    def fail(number):
        if number == fd:
            native_close(number)
            replacements.append(
                os.open(tmp_path / "replacement-pin", os.O_CREAT | os.O_RDWR, 0o600)
            )
            message = "cohort first identity lost"
            raise RuntimeError(message)
        return native_stat(number)

    monkeypatch.setattr(cg.os, "fstat", fail)
    with pytest.raises(RuntimeError, match="first identity lost"):
        h.group._remember(fd)
    monkeypatch.setattr(cg.os, "fstat", native_stat)
    assert replacements == [fd]
    assert fd in h.group._uncertain_descriptors
    assert h.parent._kernel.active is h.group
    assert h.parent._kernel.failed
    assert native_stat(fd).st_size == 0
    native_close(fd)


def test_same_inode_replacement_ofd_is_quarantined_without_closing_replacement(
    local_execution, tmp_path
):
    h = local_execution
    path = tmp_path / "same-inode.lock"
    donor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(donor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    pin = h.group._remember(os.dup(donor))
    h.group._pin_provenance[pin] = cg._pin_facts(Path(f"/proc/self/fdinfo/{pin}").read_bytes())
    os.close(pin)
    replacement = os.open(path, os.O_RDWR)
    try:
        assert replacement == pin
        with pytest.raises(ProviderCgroupError):
            h.group._close_descriptor(pin)
        assert pin in h.group._uncertain_descriptors
        assert os.fstat(replacement).st_ino == os.fstat(donor).st_ino
        with pytest.raises(BlockingIOError):
            fcntl.flock(replacement, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(replacement)
        os.close(donor)


@contextmanager
def start_with_local_source_roles(h, tmp_path, monkeypatch):  # noqa: PLR0915 - explicit local source/process lifetime vector
    """Owned files/process; protected publisher/native freeze roles are substitutes."""

    row = json.loads(GOLDEN.read_bytes())
    fds = []
    children = []
    for attribute in (
        "_ready_r",
        "_ready_w",
        "_result_r",
        "_result_w",
        "_attachment_r",
        "_attachment_w",
    ):
        h.execution._close(attribute)

    def source(name, raw):
        path = tmp_path / name
        path.write_bytes(raw)
        descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        fds.append(descriptor)
        return descriptor

    script = b"""import argparse,os,time
p=argparse.ArgumentParser()
for n in ('launch-fd','stage-fd','attachment-fd','effect-fd',
          'ready-fd','result-fd'):p.add_argument('--'+n,type=int)
a=p.parse_args()
os.read(a.attachment_fd,1)
while True:time.sleep(1)
"""
    stage = source("stage.py", script)
    approval = source("approval.json", b"approval source role")
    plan = source("plan.json", b"plan source role")
    profile = source("program.json", b"profile source role")
    helpers = tuple(
        SimpleNamespace(
            name=name, descriptor=source(name + ".py", b"# local source role\n"), sha256="b" * 64
        )
        for name in row["helpers"]
    )
    pins = []
    for name in ("original.pin", "recovery.pin"):
        descriptor = os.open(tmp_path / name, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fds.append(descriptor)
        pins.append(h.group._remember(os.dup(descriptor)))
    h.group._original_pin, h.group._recovery_pin = pins
    underlay = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    old_pidfd = os.pidfd_open(os.getpid(), 0)
    supervisor_pidfd = os.pidfd_open(os.getpid(), 0)
    inputdir = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    fds.extend((underlay, old_pidfd, supervisor_pidfd, inputdir))
    h.group.cgroup = (
        row["old_owner"]["parent_cgroup"]
        + "/recovery-"
        + h.execution.scope.recovery_id
        + "-"
        + h.execution.execution_id
    )
    value = dict(row)
    value.update(
        scope=asdict(h.execution.scope),
        approval_fd=approval,
        plan_fd=plan,
        program_fd=profile,
        original_pin_fd=pins[0],
        recovery_pin_fd=pins[1],
        old_owner_pidfd=old_pidfd,
        cgroup=h.group.cgroup,
    )
    value["helpers"] = {
        item.name: {"fd": item.descriptor, "sha256": item.sha256} for item in helpers
    }
    value["target"] = {"fd": underlay, "facts": row["target"]["facts"]}
    value["supervisor"] = {**row["supervisor"], "pidfd": supervisor_pidfd}
    mount: dict[str, Any] = {
        **row["mount"],
        "root": Path(row["mount"]["root"]),
        "mount_point": Path(row["mount"]["mount_point"]),
        "device": tuple(row["mount"]["device"]),
        "options": tuple(row["mount"]["options"]),
        "super_options": tuple(row["mount"]["super_options"]),
        "optional_fields": tuple(row["mount"]["optional_fields"]),
    }
    loan = SimpleNamespace(
        mount=MountRecord(**mount),
        old_owner_pidfd=old_pidfd,
        supervisor_pidfd=supervisor_pidfd,
        underlay_fd=underlay,
        inputs_directory_fd=inputdir,
    )
    sources = SimpleNamespace(
        approval_fd=approval,
        plan_fd=plan,
        configuration_fd=profile,
        stage_fd=stage,
        helpers=helpers,
        interpreter="/usr/bin/python3.12",
    )
    sources.validate = lambda actual: cg._need(actual is h.executor.program and h.state.source)

    @contextmanager
    def native_loan(actual):
        assert actual is h.execution
        assert not h.state.loan
        h.state.loan = actual
        try:
            yield loan
            assert actual._process is not None
            assert h.group._leader is actual._process
            h.state.postchecks += 1
        finally:
            h.state.loan = False

    @contextmanager
    def source_loan():
        assert not h.state.source
        h.state.source = True
        try:
            yield sources
            assert h.execution._process is not None
            assert h.group._leader is h.execution._process
            h.state.postchecks += 1
        finally:
            h.state.source = False

    def publish(raw, directory):
        assert directory == inputdir
        path = tmp_path / "captured.launch"
        path.write_bytes(raw)
        h.execution._launch_fd = h.execution._own(os.open(path, os.O_RDONLY | os.O_CLOEXEC))
        return h.execution._launch_fd

    monkeypatch.setattr(
        h.parent, "prepare", lambda actual: h.group if actual is h.execution else None
    )
    h.owner.borrow_unmount_inputs = native_loan
    h.executor.program.borrow_sources = source_loan
    monkeypatch.setattr(h.execution, "_launch_value", lambda *_: value)
    monkeypatch.setattr(h.execution, "_publish_launch", publish)
    try:
        yield children
    finally:
        process = h.execution._process
        if process is not None:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=3)
        for descriptor in fds:
            with suppress(OSError):
                os.close(descriptor)


def test_actual_start_retains_process_and_group_before_both_loan_postchecks(
    local_execution, tmp_path, monkeypatch
):
    h = local_execution
    with start_with_local_source_roles(h, tmp_path, monkeypatch):
        h.execution._start()
        process = h.execution._process
        assert process is not None
        assert process.poll() is None
        assert h.group._leader is process
        assert h.state.postchecks == 2
        assert not h.state.loan
        assert not h.state.source
        assert h.execution._attachment_w < 0
        assert not h.execution._effect_attempted
        h.execution.request_stop()
        assert process.wait(timeout=3) == -signal.SIGKILL


def test_first_post_popen_pidfd_metadata_failure_keeps_actual_process_and_pin_custody(
    local_execution, tmp_path, monkeypatch
):
    h = local_execution
    with start_with_local_source_roles(h, tmp_path, monkeypatch):
        native_stat, native_close, native_pidfd = os.fstat, os.close, os.pidfd_open
        pending, replacement = [], []

        def pidfd(pid, flags=0):
            descriptor = native_pidfd(pid, flags)
            pending.append(descriptor)
            return descriptor

        def fail(number):
            if pending and number == pending[0]:
                native_close(number)
                replacement.append(
                    os.open(tmp_path / "reused-pidfd-slot", os.O_CREAT | os.O_RDWR, 0o600)
                )
                message = "actual postPopen first pidfd metadata lost"
                raise RuntimeError(message)
            return native_stat(number)

        monkeypatch.setattr(module.os, "pidfd_open", pidfd)
        monkeypatch.setattr(module.os, "fstat", fail)
        with pytest.raises(module.FixtureRecoveryExecutorError):
            h.execution._start()
        monkeypatch.setattr(module.os, "pidfd_open", native_pidfd)
        monkeypatch.setattr(module.os, "fstat", native_stat)
        process = h.execution._process
        assert process is not None
        assert process.poll() is None
        assert replacement == pending
        assert replacement[0] in h.execution._uncertain
        assert native_stat(replacement[0]).st_size == 0
        assert h.parent._kernel.active is h.group
        assert h.group._original_pin >= 0
        assert h.group._recovery_pin >= 0
        assert not h.execution._effect_attempted
        with pytest.raises(ProviderCgroupError):
            h.execution.dispatch()
        native_close(replacement[0])


@pytest.mark.parametrize(
    "method",
    [
        "abort_effect",
        "effect_gate_descriptor",
        "inherited_pin_descriptors",
        "request_kill",
        "fence_after_join",
    ],
)
def test_actual_fork_refuses_before_inherited_physical_mutex(local_execution, method):
    h = local_execution
    reader, writer = os.pipe()
    held, release = threading.Event(), threading.Event()

    def locker():
        with h.parent._mutex:
            held.set()
            release.wait(5)

    thread = threading.Thread(target=locker)
    thread.start()
    assert held.wait(3)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        child = os.fork()
    if child == 0:
        os.close(reader)
        try:
            getattr(cg.FixtureRecoveryCohort, method)(h.group)
        except ProviderCgroupError:
            os.write(writer, b"R")
        finally:
            os._exit(0)
    os.close(writer)
    try:
        ready, _, _ = select.select([reader], [], [], 2)
        assert ready, "fork child blocked on inherited physical mutex"
        assert os.read(reader, 1) == b"R"
    finally:
        with suppress(ProcessLookupError):
            os.kill(child, signal.SIGKILL)
        os.waitpid(child, 0)
        os.close(reader)
        release.set()
        thread.join(timeout=3)
    assert not thread.is_alive()
    assert h.parent._kernel.active is h.group


def test_parent_known_close_is_terminal_idempotent_and_uses_retained_kernel(
    local_execution, tmp_path
):
    h = local_execution
    h.parent._kernel.active = None
    descriptor = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    h.parent._descriptor = descriptor
    h.parent.close()
    assert h.parent._closed
    assert h.parent._descriptor == -1
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(descriptor)
    h.parent.close()


def test_parent_close_uncertainty_poison_survives_closed_wrapper_without_numeric_retry(
    local_execution, tmp_path, monkeypatch
):
    h = local_execution
    h.parent._kernel.active = None
    descriptor = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    h.parent._descriptor = descriptor
    native_close = os.close
    replacement, calls = [], []

    def close(number):
        calls.append(number)
        native_close(number)
        if number == descriptor:
            replacement.append(
                os.open(tmp_path / "parent-close-replacement", os.O_CREAT | os.O_RDWR, 0o600)
            )
            message = "parent close completed then signal callback raised"
            raise RuntimeError(message)

    monkeypatch.setattr(cg.os, "close", close)
    with pytest.raises(RuntimeError, match="parent close completed"):
        h.parent.close()
    monkeypatch.setattr(cg.os, "close", native_close)
    assert replacement == [descriptor]
    assert descriptor in h.parent._uncertain
    assert h.parent._kernel_owner.failed
    with pytest.raises(ProviderCgroupError):
        h.parent.close()
    assert calls.count(descriptor) == 1
    assert os.fstat(descriptor).st_size == 0
    native_close(descriptor)


@pytest.mark.parametrize("phase", ["fstat", "read", "blocking_read"])
def test_lost_output_slot_quarantines_before_any_more_owner_io(
    local_execution, tmp_path, monkeypatch, phase
):
    h = local_execution
    reader = h.execution._ready_r
    native_stat, native_read, native_close = os.fstat, os.read, os.close
    replacements = []

    def lose(number):
        native_close(number)
        replacements.append(
            os.open(tmp_path / "lost-channel-replacement", os.O_CREAT | os.O_RDWR, 0o600)
        )

    def stat(number):
        if phase == "fstat" and number == reader:
            lose(number)
            message = "channel first current identity lost"
            raise RuntimeError(message)
        return native_stat(number)

    def read(number, count):
        if phase != "fstat" and number == reader:
            lose(number)
            if phase == "blocking_read":
                raise BlockingIOError
            message = "channel read failed after actual reuse"
            raise RuntimeError(message)
        return native_read(number, count)

    monkeypatch.setattr(module.os, "fstat", stat)
    monkeypatch.setattr(module.os, "read", read)
    with pytest.raises(module.FixtureRecoveryExecutorError):
        h.execution._read_channel("_ready_r", b"", 3)
    monkeypatch.setattr(module.os, "fstat", native_stat)
    monkeypatch.setattr(module.os, "read", native_read)
    assert replacements == [reader]
    assert reader in h.execution._uncertain
    assert native_stat(reader).st_size == 0
    h.owner.validate_retained = lambda *_: pytest.fail(
        "lost channel allowed fresh native owner I/O"
    )
    with pytest.raises(ProviderCgroupError):
        h.execution._fresh_metadata()
    h.execution.request_stop()  # Retained stop requests remain available, with no fresh owner I/O.
    native_close(reader)


@pytest.mark.parametrize("phase", ["close", "first_identity"])
def test_actual_program_slot_uncertainty_blocks_owner_opens_and_retains_custody(
    local_execution, tmp_path, monkeypatch, phase
):

    h = local_execution
    fd = os.open(tmp_path / "program-source", os.O_CREAT | os.O_RDWR, 0o600)
    program = object.__new__(program_module.ProtectedFixtureRecoveryProgram)
    program._pid, program._mutex, program._token = os.getpid(), threading.RLock(), object()
    program._failed = program._closed = False
    program._uncertain_descriptors = ()
    program._owned = (
        {} if phase == "first_identity" else {fd: program_module._identity(os.fstat(fd))}
    )
    native_stat, native_close = os.fstat, os.close
    replacements = []

    def lose(number):
        native_close(number)
        replacements.append(
            os.open(tmp_path / "program-slot-replacement", os.O_CREAT | os.O_RDWR, 0o600)
        )
        message = "program metadata/close failed after actual reuse"
        raise RuntimeError(message)

    if phase == "close":
        monkeypatch.setattr(program_module.os, "close", lose)
        with pytest.raises(program_module.FixtureRecoveryProgramCustodyError) as error:
            program._retire([fd])
    else:
        monkeypatch.setattr(program_module.os, "fstat", lose)
        with pytest.raises(program_module.FixtureRecoveryProgramCustodyError) as error:
            program._register(fd)
    monkeypatch.setattr(program_module.os, "close", native_close)
    monkeypatch.setattr(program_module.os, "fstat", native_stat)
    assert error.value.owner is program
    assert replacements == [fd]
    h.executor.program = program
    h.owner.validate_retained = lambda *_: pytest.fail(
        "unknown source slot allowed fresh owner I/O"
    )
    with pytest.raises(ProviderCgroupError):
        h.execution._fresh_metadata()
    assert native_stat(fd).st_size == 0
    h.execution.request_stop()
    native_close(fd)


def test_cohort_unknown_first_identity_blocks_fresh_owner_io_and_retains_stop(
    local_execution, tmp_path, monkeypatch
):
    h = local_execution
    descriptor = os.open(tmp_path / "unknown-cohort-source", os.O_CREAT | os.O_RDWR, 0o600)
    native_stat, native_close = os.fstat, os.close
    replacement = []

    def fail(number):
        if number == descriptor:
            native_close(number)
            replacement.append(
                os.open(tmp_path / "unknown-cohort-replacement", os.O_CREAT | os.O_RDWR, 0o600)
            )
            message = "cohort allocation lost first identity"
            raise RuntimeError(message)
        return native_stat(number)

    monkeypatch.setattr(cg.os, "fstat", fail)
    with pytest.raises(RuntimeError, match="first identity"):
        h.group._remember(descriptor)
    monkeypatch.setattr(cg.os, "fstat", native_stat)
    assert replacement == [descriptor]
    assert h.parent._kernel.failed
    assert descriptor in h.group._uncertain_descriptors
    h.owner.validate_retained = lambda *_: pytest.fail(
        "unknown cohort allowed fresh native owner I/O"
    )
    with pytest.raises(ProviderCgroupError):
        h.execution._fresh_metadata()
    h.execution.request_stop()
    assert native_stat(descriptor).st_size == 0
    native_close(descriptor)


@pytest.mark.parametrize(
    "slot",
    [
        "parent_uncertain",
        "cold_parent",
        "kernel_pending",
        "kernel_uncertain",
        "group_pending",
        "gate_pending",
        "cold_registry_pending",
        "cold_registry_uncertain",
    ],
)
def test_all_actual_parent_cohort_pending_custody_refuses_before_owner_opens(
    local_execution, monkeypatch, slot
):
    h = local_execution
    if slot == "parent_uncertain":
        h.parent._uncertain = (123456,)
    elif slot == "cold_parent":
        h.parent._kernel_owner = None
        h.parent._descriptor = 123456
    elif slot == "kernel_pending":
        h.parent._kernel.pending_descriptors = (123456,)
    elif slot == "kernel_uncertain":
        h.parent._kernel.uncertain_descriptors = (123456,)
    elif slot == "group_pending":
        h.group._owned[123456] = None
    elif slot == "gate_pending":
        h.group._gate_identities[123456] = None
    elif slot == "cold_registry_pending":
        monkeypatch.setattr(module.shared_cgroup, "_REGISTRY_PENDING_DESCRIPTORS", (123456,))
    else:
        monkeypatch.setattr(module.shared_cgroup, "_REGISTRY_UNCERTAIN_DESCRIPTORS", (123456,))
    h.owner.validate_retained = lambda *_: pytest.fail(
        "pending/unknown parent slot allowed native owner I/O"
    )
    with pytest.raises(ProviderCgroupError):
        h.execution._fresh_metadata()


def test_known_business_failed_kernel_is_separate_from_unknown_descriptor_custody(local_execution):
    h = local_execution
    h.parent._kernel.failed = True
    # Known metadata remains observable; no new H or fence is granted.
    h.execution._fresh_metadata()
    h.execution.request_stop()
    assert "cgroup-kill-request" in h.trace


@pytest.mark.parametrize("role", ["control", "kill", "parent", "cohort"])
def test_detected_control_or_directory_replacement_quarantines_and_blocks_actual_proc_open(  # noqa: PLR0915 - actual FD replacement matrix
    local_execution, tmp_path, monkeypatch, role
):
    h = local_execution
    old, new = tmp_path / "owned-old", tmp_path / "owned-replacement"
    if role in {"parent", "cohort"}:
        old.mkdir()
        new.mkdir()
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
    else:
        old.write_bytes(b"domain\n")
        new.write_bytes(b"preserved\n")
        flags = os.O_RDWR | os.O_CLOEXEC
    descriptor, replacement = os.open(old, flags), os.open(new, flags)
    expected = cg._identity(os.fstat(descriptor))
    saved = os.dup(descriptor)
    other = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    kill = os.open(tmp_path / "known-kill-writer", os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
    h.group._kill, h.group._kill_identity = kill, cg._identity(os.fstat(kill))
    h.group._owned[kill] = h.group._kill_identity
    opened = []

    def owner_io(actual):
        assert actual is h.execution
        fd = os.open("/proc/self/stat", os.O_RDONLY | os.O_CLOEXEC)
        opened.append(fd)
        os.close(fd)

    h.owner.validate_retained = owner_io
    monkeypatch.setattr(cg.os, "getresuid", lambda: (0, 0, 0))
    h.group._owned[descriptor] = expected
    if role == "control":
        h.group._controls = {"cgroup.type": (descriptor, expected)}

        def action():
            return cg.FixtureRecoveryCohort._control(h.group, "cgroup.type")
    elif role == "kill":
        h.group._kill, h.group._kill_identity = descriptor, expected

        def action():
            return cg.FixtureRecoveryCohort.request_kill(h.group)
    else:
        h.parent._descriptor = descriptor if role == "parent" else other
        h.group._descriptor = descriptor if role == "cohort" else other
        h.group._parent_identity = cg._identity(os.fstat(h.parent._descriptor))
        h.group._cohort_identity = cg._identity(os.fstat(h.group._descriptor))
        h.group._owned[h.group._descriptor] = h.group._cohort_identity

        def action():
            return cg.FixtureRecoveryCohort._retained(h.group)

    try:
        os.dup2(replacement, descriptor, inheritable=False)
        with pytest.raises(ProviderCgroupError):
            action()
        assert h.parent._kernel.failed
        if role == "parent":
            assert descriptor in h.parent._uncertain
        else:
            assert descriptor in h.group._uncertain_descriptors
        with pytest.raises(ProviderCgroupError):
            h.execution._fresh_metadata()
        assert not opened
        if role != "kill":
            cg.FixtureRecoveryCohort.request_kill(h.group)
            assert (
                os.pread(kill, 2, 0) == b"1"
            )  # Local file substitutes only the actual cgroup effect.
        else:
            with pytest.raises(ProviderCgroupError):
                cg.FixtureRecoveryCohort.request_kill(h.group)
            assert os.pread(descriptor, 16, 0) == b"preserved\n"
    finally:
        os.dup2(saved, descriptor, inheritable=False)
        for number in (descriptor, other, kill):
            h.group._owned.pop(number, None)
        for number in (descriptor, replacement, saved, other, kill):
            os.close(number)


@pytest.mark.parametrize("role", ["control-read", "kill-write"])
def test_later_control_io_reuse_quarantines_without_retry(
    local_execution, tmp_path, monkeypatch, role
):
    h = local_execution
    original, new = tmp_path / "io-old", tmp_path / "io-new"
    original.write_bytes(b"domain\n")
    new.write_bytes(b"preserved\n")
    descriptor, replacement = os.open(original, os.O_RDWR), os.open(new, os.O_RDWR)
    saved = os.dup(descriptor)
    expected = cg._identity(os.fstat(descriptor))
    h.group._owned[descriptor] = expected
    h.group._controls = {"cgroup.type": (descriptor, expected)}
    h.group._kill, h.group._kill_identity = descriptor, expected
    native_read, native_write = os.pread, os.write
    monkeypatch.setattr(cg.os, "getresuid", lambda: (0, 0, 0))
    calls = []

    def fail(number, *args):
        if number == descriptor:
            calls.append(number)
            os.dup2(replacement, descriptor, inheritable=False)
            message = "control I/O lost actual slot"
            raise RuntimeError(message)
        return native_read(number, *args) if role == "control-read" else native_write(number, *args)

    monkeypatch.setattr(cg.os, "pread" if role == "control-read" else "write", fail)
    try:

        def action():
            if role == "control-read":
                return h.group._control("cgroup.type")
            return cg.FixtureRecoveryCohort.request_kill(h.group)

        with pytest.raises(ProviderCgroupError):
            action()
        assert descriptor in h.group._uncertain_descriptors
        h.owner.validate_retained = lambda *_: pytest.fail(
            "control I/O uncertainty allowed fresh proc work"
        )
        with pytest.raises(ProviderCgroupError):
            h.execution._fresh_metadata()
        with pytest.raises(ProviderCgroupError):
            action()
        assert calls == [descriptor]
        assert native_read(descriptor, 16, 0) == b"preserved\n"
    finally:
        monkeypatch.setattr(cg.os, "pread", native_read)
        monkeypatch.setattr(cg.os, "write", native_write)
        os.dup2(saved, descriptor, inheritable=False)
        h.group._owned.pop(descriptor, None)
        for number in (descriptor, replacement, saved):
            os.close(number)


def test_known_closed_fenced_parent_keeps_pure_retained_metadata_observable(local_execution):
    h = local_execution
    h.parent._closed = True
    h.parent._descriptor = -1
    h.parent._kernel_owner.active = None
    h.group._fenced = True
    h.group._owned = {}
    h.executor._current = None
    h.execution._known_metadata()  # Pure health only; these flags cannot mint a fence/absence.
    h.execution._fresh_metadata()


def test_constructor_failure_after_actual_spawn_is_opaque_and_never_reopens_owner(
    local_execution, tmp_path, monkeypatch
):
    h = local_execution
    spawned, opened = [], []
    native = module.subprocess.Popen

    def spawn(*args, **kwargs):
        spawned.append(native(*args, **kwargs))
        message = "owned child exists but constructor boundary raised"
        raise RuntimeError(message)

    def owner_io(actual):
        assert actual is h.execution
        fd = os.open("/proc/self/stat", os.O_RDONLY | os.O_CLOEXEC)
        opened.append(fd)
        os.close(fd)

    with start_with_local_source_roles(h, tmp_path, monkeypatch):
        monkeypatch.setattr(module.subprocess, "Popen", spawn)
        try:
            with pytest.raises(module.FixtureRecoveryExecutorError) as error:
                h.execution._start()
            assert error.value.owner is h.execution
            assert spawned[0].poll() is None
            assert h.execution._process is None
            assert h.execution._opaque_ownership
            assert h.group._original_pin >= 0
            assert h.group._recovery_pin >= 0
            h.owner.validate_retained = owner_io
            with pytest.raises(ProviderCgroupError):
                h.execution._fresh_metadata()
            assert not opened
            h.execution.abort()  # Known owned writers may abort, never a child fence.
            assert h.execution._attachment_w < 0
            assert h.group._gate_write < 0
            with pytest.raises(ProviderCgroupError):
                h.execution.finish_held()
            assert h.parent._kernel.active is h.group
            assert h.execution._fence is None
        finally:
            monkeypatch.setattr(module.subprocess, "Popen", native)
            for process in spawned:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=3)


def test_known_pre_popen_source_refusal_is_not_an_invented_unknown_spawn(
    local_execution, tmp_path, monkeypatch
):
    h = local_execution
    with start_with_local_source_roles(h, tmp_path, monkeypatch):

        def refused(*_args):
            message = "known source refusal before Popen invocation"
            raise RuntimeError(message)

        monkeypatch.setattr(h.execution, "_publish_launch", refused)
        with pytest.raises(RuntimeError, match="before Popen"):
            h.execution._start()
        assert h.execution._process is None
        assert not h.execution._opaque_ownership
        assert not h.execution._effect_attempted
