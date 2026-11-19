"""Local actual FD/process joins; protected Root/source/cgroup/NFS roles substituted.

These fixtures exercise private plumbing, never qualify a normal issuer/context,
Root stage, installed artifact, physical cgroup removal or an archive mutation.
"""

import fcntl
import hashlib
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

import hfcache.storage_provider_bootstrap as bootstrap_module
import hfcache.storage_provider_broker as broker
import hfcache.storage_provider_descriptors as descriptors
import hfcache.storage_provider_executor as component
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    ProviderArchiveLease,
    ProviderBootstrapSettings,
)
from hfcache.storage_provider_cgroup import (
    PayloadCohortFence,
    PayloadCohortScope,
    ProtectedProviderCgroupParent,
    ProviderCgroupError,
    ProviderPayloadCgroup,
    _identity,
    _KernelParentOwner,
)
from hfcache.storage_provider_journal import ProviderEffectJournal, _process_start
from hfcache.storage_provider_manifest import ProtectedProviderManifestStore, ProviderManifestError
from hfcache.storage_provider_program import (
    _HELPERS,
    ProtectedProviderProgram,
    ProviderProgramSource,
    ProviderProgramSources,
)
from hfcache.storage_provider_protocol import decode_request, encode_request
from tests.unit.test_storage_provider_protocol import _message


class LocalGroup:
    """Actual gate methods with deliberately substituted physical/capability proofs."""

    def _close_gate(self):
        ProviderPayloadCgroup._close_gate(cast("ProviderPayloadCgroup", self))

    def application_gate_descriptor(self):
        return ProviderPayloadCgroup.application_gate_descriptor(
            cast("ProviderPayloadCgroup", self)
        )

    def release_application(self, *, context=None):
        ProviderPayloadCgroup.release_application(
            cast("ProviderPayloadCgroup", self), context=context
        )

    def __init__(self, parent, message, directory):
        self._parent = parent
        self._lease = SimpleNamespace(validate=lambda: None)
        self._descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        self._pid = os.getpid()
        self._gate_custody = descriptors.DescriptorCustody(self)
        self._gate_read, self._gate_write = self._gate_custody.pipe()
        self._gate_custody.blocking(self._gate_read, value=True)
        self._portable_gate = False
        self._gate_released = self._gate_aborted = self._fenced = False
        self._confined, self._token = False, object()
        self._leader: subprocess.Popen[bytes] | None = None
        self.scope = PayloadCohortScope(
            message.controller_id,
            message.operation_id,
            message.owner_id,
            message.request_digest,
            "validate",
            "/owned-substituted-cohort",
        )
        self.events = []

    def _owner(self):
        assert self._pid == os.getpid()
        self._gate_custody.require_known()

    def validate(self):
        self._owner()

    def attach_gated(self, process):
        self._leader = process
        self.events.append("attached")

    def attest_unprivileged(self):
        self._confined = True
        self.events.append("substituted-attestation")

    def fence_after_join(self):
        assert self._leader is not None
        assert self._leader.wait(timeout=0) == self._leader.returncode
        self._fenced = True
        self._parent._active = None
        self.events.append("actual-join/substituted-empty-removed")
        return PayloadCohortFence(cast("ProviderPayloadCgroup", self), self._token)


@pytest.fixture
def local(tmp_path, monkeypatch):  # noqa: PLR0915 - visible substituted authority/native roles
    descriptors.descriptors_known()
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    lock = tmp_path / "original.lock"
    lock.write_bytes(b"")
    lock.chmod(0o600)
    original = os.open(lock, os.O_RDWR | os.O_CLOEXEC)
    fcntl.flock(original, fcntl.LOCK_EX | fcntl.LOCK_NB)
    parent_fd = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    bootstrap.settings = cast(
        "ProviderBootstrapSettings",
        SimpleNamespace(
            archive_lock=lock,
            service_uid=os.getuid(),
            service_gid=os.getgid(),
            selection_digest="c" * 64,
            boot_id="bc66dfcb-3c19-409d-9f1f-c01a361b0092",
        ),
    )
    for name in ("validate", "validate_protected_inputs"):
        monkeypatch.setattr(ProtectedProviderBootstrap, name, lambda _self: None)
    monkeypatch.setattr(ProtectedProviderBootstrap, "authorize", lambda *_: None)
    monkeypatch.setattr(ProtectedProviderBootstrap, "admission_epoch", lambda _: b"owned-epoch")
    monkeypatch.setattr(bootstrap_module, "_local", lambda _: None)
    monkeypatch.setattr(
        bootstrap_module,
        "_directory",
        lambda path, **_: os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC),
    )
    lease = ProviderArchiveLease(
        bootstrap,
        original,
        bootstrap_module._stamp(os.fstat(original)),
        bootstrap_module._stamp(os.fstat(parent_fd))[:5],
    )
    message = decode_request(encode_request(_message()))
    journal = object.__new__(ProviderEffectJournal)
    monkeypatch.setattr(ProviderEffectJournal, "require_known", lambda _: None)
    process_id, birth = _process_start()
    record = SimpleNamespace(
        message=message,
        incomplete=False,
        context=None,
        selected_epoch=b"owned-epoch",
        process_id=process_id,
        process_start=birth,
        events=(),
    )
    monkeypatch.setattr(ProviderEffectJournal, "lookup", lambda *_: record)
    store = object.__new__(ProtectedProviderManifestStore)
    store.bootstrap, store.journal = bootstrap, journal
    store._pid, store._mutex = os.getpid(), threading.RLock()
    store._active, store._tainted = True, False
    store._used, store._reserved, store._manifests = set(), {}, []
    store._checkpoint_inputs = {}
    store._custody = descriptors.DescriptorCustody(store)
    store.path = tmp_path / "payloads"
    store.path.mkdir()
    store._descriptor = store._custody.adopt(os.open(store.path, os.O_RDONLY | os.O_DIRECTORY))
    monkeypatch.setattr(
        ProtectedProviderManifestStore, "validate", lambda self: self.require_known()
    )
    monkeypatch.setattr(ProtectedProviderManifestStore, "_capacity", lambda *_args, **_kwargs: None)
    parent = object.__new__(ProtectedProviderCgroupParent)
    parent.bootstrap, parent.path = bootstrap, tmp_path
    parent._pid, parent._closed = os.getpid(), False
    parent._descriptor = parent_fd
    parent._ancestry = (_identity(os.fstat(parent_fd)),)
    parent._kernel = _KernelParentOwner(tmp_path, (1, 1), parent._ancestry)
    (tmp_path / "cgroup.kill").write_bytes(b"")
    groups = []

    def prepare(self, accepted, *, phase, lease):
        assert phase == "validate"
        assert self._active is None
        group = LocalGroup(self, accepted, tmp_path)
        groups.append(group)
        self._active = group
        return group

    monkeypatch.setattr(ProtectedProviderCgroupParent, "prepare", prepare)
    program = object.__new__(ProtectedProviderProgram)
    program._bootstrap = bootstrap
    source_fds, sources, loan_events = [], [], []
    for name in ("stage", *_HELPERS):
        path = tmp_path / (name + ".py")
        path.write_bytes(b"# inert local source role\n")
        path.chmod(0o400)
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        source_fds.append(fd)
        sources.append(
            ProviderProgramSource(name, fd, hashlib.sha256(path.read_bytes()).hexdigest())
        )
    bundle = ProviderProgramSources(
        source_fds[0],
        sources[0].sha256,
        tuple(sources[1:]),
        "/opt/hfcache/bin/python3.14",
        ("/opt/hfcache",),
        1,
    )

    @contextmanager
    def borrow(_self):
        loan_events.append("sources-entered")
        yield bundle
        loan_events.append("sources-postchecked")

    monkeypatch.setattr(ProtectedProviderProgram, "validate", lambda _: None)
    monkeypatch.setattr(ProtectedProviderProgram, "borrow_sources", borrow)
    executor = object.__new__(component.ProtectedProviderExecutor)
    executor.bootstrap, executor.program, executor.store, executor.parent = (
        bootstrap,
        program,
        store,
        parent,
    )
    executor._pid, executor._mutex = os.getpid(), threading.RLock()
    executor._current, executor._closed = None, False
    state = SimpleNamespace(
        executor=executor,
        store=store,
        lease=lease,
        groups=groups,
        lock=lock,
        original=original,
        message=message,
        loan_events=loan_events,
    )
    try:
        yield state
    finally:
        # Explicit test-owned teardown, never a production recovery/release path.
        execution = executor._current
        if (
            execution is not None
            and execution._process is not None
            and execution._process.poll() is None
        ):
            execution._process.kill()
            execution._process.wait(timeout=5)
        owners = [store._custody]
        if execution is not None:
            owners.append(execution._custody)
        owners.extend(group._gate_custody for group in groups)
        for owner in owners:
            for fd in tuple(owner._slots):
                with suppress(OSError):
                    os.close(fd)
        for group in groups:
            os.close(group._descriptor)
        for fd in (*source_fds, original, parent_fd):
            os.close(fd)
        descriptors._HELD.clear()  # Only test-owned actors/slots are gone.


CHILD = """
import os,sys
first,second,ready=map(int,sys.argv[1:4])
assert os.read(first,1)==b'1'
os.write(ready,b'R')
assert os.read(second,1)==b'2'
os.close(ready)
os.write(1,bytes.fromhex(sys.argv[4]))
"""


def launch_local(state, monkeypatch, *, opaque=False):
    real_popen = subprocess.Popen
    children = []

    def actor(arguments, **kwargs):
        def number(flag):
            return arguments[arguments.index(flag) + 1]

        # No actual protected stage/profile/cgroup is executed by this actor.
        assert state.loan_events == ["sources-entered"]
        child = real_popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                CHILD,
                number("--first-gate-fd"),
                number("--second-gate-fd"),
                number("--ready-fd"),
                "",
            ],
            **kwargs,
        )
        children.append(child)
        if opaque:
            reason = "constructor interrupted after actual owned child"
            raise KeyboardInterrupt(reason)
        return child

    monkeypatch.setattr(component.subprocess, "Popen", actor)
    return children


def test_legacy_two_gate_order_actual_join_eof_and_retained_original_pin(local, monkeypatch):
    launch_local(local, monkeypatch)
    execution = local.executor.start_validation(local.message, lease=local.lease, inventory=())
    assert local.loan_events == ["sources-entered", "sources-postchecked"]
    assert execution._process.stdout is None
    assert execution._process.stderr is None
    deadline = time.monotonic() + 5
    while True:
        observed = execution.observe()
        if observed.receipt is not None:
            break
        assert time.monotonic() < deadline
        time.sleep(0.001)
    # Empty local child output is truthfully refused only after actual join+EOF.
    assert observed.process_exited
    assert observed.cohort_fenced
    assert observed.receipt.phase == "refused"
    assert execution._ready_eof
    assert execution._output_eof
    assert execution._errors_eof
    contender = os.open(local.lock, os.O_RDWR)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(contender)


def test_prepared_context_observation_never_releases_second_gate(local, monkeypatch):
    inputs = local.store.create_validation(local.message, lease=local.lease, inventory=())
    launch_local(local, monkeypatch)
    execution = local.executor._start_prepared(inputs)
    deadline = time.monotonic() + 5
    while bytes(execution._readiness) != b"R":
        execution.observe()
        assert time.monotonic() < deadline
        time.sleep(0.001)
    for _ in range(3):
        execution.observe()
        assert not execution._released
        assert execution._process.poll() is None
    # Neither the prepared manifest nor the live readiness can represent the
    # exact selected coordinator's authority at the second gate.
    with pytest.raises(component.ProviderExecutorError):
        execution._release_prepared(
            context=cast("broker.QualifiedProviderExecutionContext", inputs)
        )
    assert not execution._released


def test_withdrawn_portable_approval_closes_unspent_native_gate(local, monkeypatch):
    # The selected-original tests exercise the protected receipt. Here the
    # controlled refusal reaches the real stage's second pipe after seal.
    inputs = local.store.create_validation(local.message, lease=local.lease, inventory=())
    launch_local(local, monkeypatch)
    execution = local.executor._start_prepared(inputs)
    deadline = time.monotonic() + 5
    while bytes(execution._readiness) != b"R":
        execution.observe()
        assert time.monotonic() < deadline
        time.sleep(0.001)
    group = local.groups[0]
    group._portable_gate = True
    group.attest_unprivileged()
    with pytest.raises(ProviderCgroupError):
        group.release_application()
    assert not group._gate_released
    context = object.__new__(broker.QualifiedProviderExecutionContext)
    context._lease = local.lease
    context._item = broker._Work(
        local.message, (), None, 0, broker.provider_workflow(local.message)
    )
    context._item.execution = execution
    monkeypatch.setattr(context, "validate", lambda: None)

    def withdrawn(actual):
        assert actual is group
        raise component.PortableReleaseRefusedError

    monkeypatch.setattr(context, "_check_portable_release", withdrawn)
    execution._release_prepared(context=context)
    assert execution._failure == "provider-launch-unavailable"
    assert not execution._released
    assert group._gate_aborted
    assert not group._gate_released
    assert execution._process.wait(timeout=5) != 0
    observed = execution.observe()
    assert observed.cohort_fenced
    assert observed.receipt.phase == "refused"


@pytest.mark.parametrize("stop_first", [False, True])
def test_stop_and_possible_release_choose_under_the_same_condition(local, stop_first):
    # Test the decision after native attestation. These owned local components
    # do not confer a selected source, manager, cgroup or NFS grant.
    inputs = local.store.create_validation(local.message, lease=local.lease, inventory=())
    execution = component.ProviderPayloadExecution(
        local.executor, local.message, local.lease, -1, 1
    )
    group = object.__new__(ProviderPayloadCgroup)
    group._lease, group._gate_released = local.lease, False
    execution._group = group
    execution._prepared_inputs = execution._manifest = inputs
    execution._readiness.extend(b"R")
    local.executor._current = execution
    item = broker._Work(local.message, (), None, 0, broker.provider_workflow(local.message))
    item.state, item.lease, item.execution = (
        broker.CoordinatorState.EXECUTING,
        local.lease,
        execution,
    )
    receiver = object.__new__(broker.ProtectedProviderCoordinator)
    receiver._pid, receiver._actor_identity = os.getpid(), threading.get_ident()
    receiver.executor, receiver._active = local.executor, item
    receiver._condition, receiver._context_key = threading.Condition(), object()
    context = broker.QualifiedProviderExecutionContext(receiver, item, _key=receiver._context_key)
    item.qualification = context
    if stop_first:
        with receiver._condition:
            item.stop_requested = True
        with pytest.raises(broker.ProviderCoordinatorError):
            context._commit_application_gate(group)
        assert not execution._released
        assert not group._gate_released
    else:
        context._commit_application_gate(group)
        with receiver._condition:
            item.stop_requested = True
        assert execution._released
        assert group._gate_released
        with pytest.raises(broker.ProviderCoordinatorError):
            context._commit_application_gate(group)


def test_spawn_constructor_unknown_retains_real_child_pin_and_blocks_fresh_metadata(
    local, monkeypatch
):
    children = launch_local(local, monkeypatch, opaque=True)
    execution = local.executor.start_validation(local.message, lease=local.lease, inventory=())
    try:
        assert len(children) == 1
        assert execution._process is None
        assert execution._custody._opaque
        assert local.executor._current is execution
        monkeypatch.setattr(
            ProviderArchiveLease, "validate_retained", lambda _: pytest.fail("fresh lease I/O")
        )
        with pytest.raises(descriptors.DescriptorCustodyError):
            execution.observe()
        assert execution._fence is None
        assert execution._pin in execution._custody._slots
    finally:
        child = children[0]
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)


def test_actual_execution_registered_before_duplicate_constructor_failure(local, monkeypatch):
    real_dup = os.dup
    leaked = []

    def interrupted(fd):
        assert local.executor._current is not None
        leaked.append(real_dup(fd))
        reason = "original OFD duplicate allocated before interruption"
        raise RuntimeError(reason)

    monkeypatch.setattr(os, "dup", interrupted)
    execution = local.executor.start_validation(local.message, lease=local.lease, inventory=())
    try:
        assert local.executor._current is execution
        assert execution._custody._opaque
        assert execution._process is None
        assert len(leaked) == 1
        assert os.fstat(leaked[0]).st_ino == local.lock.stat().st_ino
    finally:
        for fd in leaked:
            os.close(fd)


def test_publish_write_failure_never_closes_reused_same_inode_slot(local, monkeypatch):
    real_write, real_close = os.write, os.close
    replacement = []

    def broken(fd, body):
        real_close(fd)
        new = os.open(local.store.path / "owned.json", os.O_RDONLY | os.O_CLOEXEC)
        assert new == fd
        replacement.append(fd)
        reason = "write interrupted after actual same-inode OFD replacement"
        raise OSError(reason)

    monkeypatch.setattr(os, "write", broken)
    try:
        with pytest.raises(descriptors.DescriptorCustodyError):
            local.store._publish("owned.json", b"owned")
        assert replacement
        assert os.fstat(replacement[0])
        assert local.store._tainted
        assert "owned.json" in local.store._used
        monkeypatch.setattr(os, "write", real_write)
        with pytest.raises(descriptors.DescriptorCustodyError):
            local.store._publish("new.json", b"new")
        assert not (local.store.path / "new.json").exists()
    finally:
        for fd in replacement:
            real_close(fd)


def test_store_close_refuses_live_manifest_custody(local):
    inputs = local.store.create_validation(local.message, lease=local.lease, inventory=())
    with pytest.raises(ProviderManifestError):
        local.store.close()
    assert inputs._active
    assert os.fstat(local.store._descriptor)


def test_normal_public_entry_stays_prepublication_refusal(local):
    with pytest.raises(ProviderManifestError):
        local.store.create_received_validation(object())
    assert not local.store._used
    assert not local.store._manifests


def test_gate_same_inode_alias_direction_change_is_held_and_writer_not_retried(local):
    group = LocalGroup(local.executor.parent, local.message, local.executor.parent.path)
    local.groups.append(group)
    writer = group._gate_write
    os.dup2(group._gate_read, writer)
    with pytest.raises(descriptors.DescriptorCustodyError):
        group.application_gate_descriptor()
    with pytest.raises(descriptors.DescriptorCustodyError):
        group._close_gate()
    assert os.fstat(writer)
    assert writer in group._gate_custody._uncertain
    os.close(writer)


def test_manifest_close_ambiguity_drains_known_pidfd_and_blocks_later_lease_io(local, monkeypatch):
    inputs = local.store.create_validation(local.message, lease=local.lease, inventory=())
    descriptor, pidfd, real_close = inputs._descriptor, inputs._pidfd, os.close
    replacement = []

    def interrupted(fd):
        if fd == descriptor:
            real_close(fd)
            new = os.open(local.store.path / inputs.name, os.O_RDONLY | os.O_CLOEXEC)
            assert new == fd
            replacement.append(fd)
            reason = "native readonly close interrupted after same-inode replacement"
            raise RuntimeError(reason)
        return real_close(fd)

    with monkeypatch.context() as fault:
        fault.setattr(os, "close", interrupted)
        with pytest.raises(RuntimeError, match="native readonly close"):
            inputs.close()
    try:
        assert inputs._active
        assert os.fstat(descriptor)
        with pytest.raises(OSError, match="Bad file descriptor"):
            os.fstat(pidfd)
        monkeypatch.setattr(
            ProviderArchiveLease, "validate_retained", lambda _: pytest.fail("fresh lease I/O")
        )
        with pytest.raises(descriptors.DescriptorCustodyError):
            inputs.validate_metadata()
    finally:
        for fd in replacement:
            real_close(fd)


def test_gate_writer_close_unknown_still_drains_known_reader_once(local, monkeypatch):
    group = LocalGroup(local.executor.parent, local.message, local.executor.parent.path)
    local.groups.append(group)
    reader, writer, real_close = group._gate_read, group._gate_write, os.close
    replacement = []

    def interrupted(fd):
        if fd == writer:
            real_close(fd)
            new = os.open(local.lock, os.O_RDWR | os.O_CLOEXEC)
            assert new == fd
            replacement.append(fd)
            raise KeyboardInterrupt
        return real_close(fd)

    with monkeypatch.context() as fault:
        fault.setattr(os, "close", interrupted)
        with pytest.raises(KeyboardInterrupt):
            group._close_gate()
    try:
        assert local.executor.parent._kernel.failed
        assert os.fstat(writer)
        with pytest.raises(OSError, match="Bad file descriptor"):
            os.fstat(reader)
        assert writer in group._gate_custody._uncertain
    finally:
        for fd in replacement:
            real_close(fd)


def test_retained_stop_needs_no_new_open_after_unrelated_output_slot_loss(local, monkeypatch):
    launch_local(local, monkeypatch)
    execution = local.executor.start_validation(local.message, lease=local.lease, inventory=())
    descriptor = execution._output_fd
    os.close(descriptor)
    replacement = os.open(local.lock, os.O_RDONLY | os.O_CLOEXEC)
    if replacement != descriptor:
        os.dup2(replacement, descriptor)
        os.close(replacement)
        replacement = descriptor
    assert replacement == descriptor
    try:
        with pytest.raises(descriptors.DescriptorCustodyError):
            execution._custody.prove(descriptor)
        with monkeypatch.context() as no_new_io:
            no_new_io.setattr(os, "open", lambda *_args, **_kw: pytest.fail("new open"))
            no_new_io.setattr(os, "pidfd_open", lambda *_args: pytest.fail("new pidfd"))
            no_new_io.setattr(
                ProviderArchiveLease, "validate_retained", lambda _: pytest.fail("new lease I/O")
            )
            execution.request_stop()
        assert execution._process.wait(timeout=5) != 0
        assert execution._fence is None
        assert execution._pin in execution._custody._slots
        assert execution._owner._current is execution
    finally:
        os.close(replacement)


def test_isolated_runtime_sources_are_the_tested_candidates():
    directory = Path(__file__).parents[2] / "src/hfcache"
    assert Path(component.__file__).resolve() == directory / "storage_provider_executor.py"
    assert Path(descriptors.__file__).resolve() == directory / "storage_provider_descriptors.py"


def test_seal_preserves_exact_readonly_mode_under_restrictive_umask(local):
    original = os.umask(0o777)
    try:
        inputs = local.store.create_validation(local.message, lease=local.lease, inventory=())
    finally:
        os.umask(original)
    assert os.fstat(inputs._descriptor).st_mode & 0o777 == 0o400
    inputs.validate_metadata()
