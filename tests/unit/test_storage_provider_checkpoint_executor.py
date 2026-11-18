"""Owned local FD/process components; Root/cgroup/source/NFS roles are substituted.

These tests never run the Root stage, read an archive, qualify a peer/artifact or
mint an issuer/claim. The child emits explicitly inert identity fixture bytes.
Actual pipes, pidfds, Popen joins and original local flock custody are exercised.
"""

# Test fixtures intentionally inspect the retained actual component owners.

import fcntl
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

import hfcache.storage_provider_bootstrap as bootstrap_module
import hfcache.storage_provider_checkpoint_executor as component
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    ProviderArchiveLease,
    ProviderBootstrapSettings,
)
from hfcache.storage_provider_broker import QualifiedProviderExecutionContext
from hfcache.storage_provider_cgroup import (
    PayloadCohortFence,
    PayloadCohortScope,
    ProtectedProviderCgroupParent,
    ProviderPayloadCgroup,
    _identity,
    _KernelParentOwner,
    _start,
)
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_executor import ProtectedProviderExecutor, ProviderExecutorError
from hfcache.storage_provider_intake import decode_checkpoint_intake, encode_checkpoint_intake
from hfcache.storage_provider_inventory_codec import canonical
from hfcache.storage_provider_journal import ProviderEffectJournal
from hfcache.storage_provider_manifest import ProtectedProviderManifestStore
from hfcache.storage_provider_owner_registration import ProtectedProviderOwnerListener
from hfcache.storage_provider_program import (
    _CONTEXT_HELPERS,
    ProtectedProviderProgram,
    ProviderProgramSource,
    ProviderProgramSources,
)
from tests.fixtures.examples import (
    storage_provider_original_checkpoint_input,
    storage_provider_original_checkpoint_launch,
)
from tests.unit.test_storage_provider_original_checkpoint import checkpoint_document


def close_known(owner):
    """Test-owned teardown, not a production release/stop capability."""
    for descriptor in tuple(owner._owned):
        owner._close(descriptor)


def test_first_metadata_loss_preserves_actual_reused_fd_without_numeric_close(
    tmp_path, monkeypatch
):
    owner = component._Descriptors()
    path = tmp_path / "owned"
    path.write_bytes(b"owned")
    original = os.fstat
    replacement = -1

    def lost(descriptor):
        nonlocal replacement
        os.close(descriptor)
        replacement = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        if replacement != descriptor:
            os.dup2(replacement, descriptor)
            os.close(replacement)
            replacement = descriptor
        reason = "owned first metadata interrupted after native reuse"
        raise RuntimeError(reason)

    descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    owner._register(descriptor)
    with monkeypatch.context() as fault:
        fault.setattr(os, "fstat", lost)
        with pytest.raises(RuntimeError):
            owner._qualify(descriptor)
    try:
        assert original(replacement).st_ino == path.stat().st_ino
        assert descriptor in owner._uncertain
        assert descriptor not in owner._owned
        with pytest.raises(component.OriginalCheckpointExecutorError):
            owner._pidfd_open(os.getpid())
        with pytest.raises(component.OriginalCheckpointExecutorError):
            owner._close(descriptor)
        assert original(replacement).st_ino == path.stat().st_ino
    finally:
        os.close(replacement)


def test_pipe_pair_is_registered_before_either_first_metadata(monkeypatch):
    owner = component._Descriptors()
    original = os.fstat
    snapshots = []

    def inspect(descriptor):
        snapshots.append(dict(owner._owned))
        return original(descriptor)

    with monkeypatch.context() as observed:
        observed.setattr(os, "fstat", inspect)
        owner._pipe()
    try:
        assert len(snapshots[0]) == 2
        assert all(value is None for value in snapshots[0].values())
    finally:
        close_known(owner)


def test_close_then_raise_retains_once_and_never_closes_replacement(tmp_path, monkeypatch):
    owner = component._Descriptors()
    path = tmp_path / "owned"
    path.write_bytes(b"owned")
    descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    owner._register(descriptor)
    owner._qualify(descriptor)
    original = os.close
    replacement = -1

    def interrupted(number):
        nonlocal replacement
        original(number)
        replacement = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        assert replacement == number
        raise KeyboardInterrupt

    with monkeypatch.context() as fault:
        fault.setattr(os, "close", interrupted)
        with pytest.raises(KeyboardInterrupt):
            owner._close(descriptor)
    try:
        with pytest.raises(component.OriginalCheckpointExecutorError):
            owner._close(descriptor)
        assert os.fstat(replacement).st_ino == path.stat().st_ino
    finally:
        original(replacement)


def test_read_failure_quarantines_operated_slot_before_any_post_metadata(monkeypatch):
    owner = component._Descriptors()
    reader, writer = owner._pipe()
    original = os.read

    def failed(descriptor, maximum):
        reason = "owned read failure"
        raise OSError(reason)

    with monkeypatch.context() as fault:
        fault.setattr(os, "read", failed)
        with pytest.raises(OSError, match="owned read failure"):
            owner._drain(reader, bytearray(), 5)
    assert reader in owner._uncertain
    os.read = original
    os.close(reader)
    owner._close(writer)


def test_direction_changed_on_same_pipe_inode_is_refused_before_read(monkeypatch):
    owner = component._Descriptors()
    reader, writer = owner._pipe()
    os.dup2(writer, reader)
    try:
        monkeypatch.setattr(os, "read", lambda *_: pytest.fail("read attempted"))
        with pytest.raises(component.OriginalCheckpointExecutorError):
            owner._drain(reader, bytearray(), 5)
        assert reader in owner._uncertain
    finally:
        os.close(reader)
        owner._close(writer)


class LocalGroup:
    """Native cgroup and Root attestation deliberately substituted, never qualified."""

    def __init__(self, parent, message, directory):
        self.parent = parent
        self._descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        self._ancestry = (_identity(os.fstat(self._descriptor)),)
        self._leader = None
        self._start_ticks = 0
        self._fenced = False
        self._token = object()
        self.gate, self.writer = os.pipe2(os.O_CLOEXEC)
        self.scope = PayloadCohortScope(
            message.controller_id,
            message.operation_id,
            message.owner_id,
            message.request_digest,
            "original-checkpoint",
            "/system.slice/hfcache-storage-provider.service/payload-"
            + message.operation_id
            + "-original-checkpoint",
        )
        self.events = []

    def application_gate_descriptor(self):
        return self.gate

    def attach_gated(self, process):
        self._leader = process
        self._start_ticks = _start(process.pid)
        self.events.append("attached")

    def attest_unprivileged(self):
        self.events.append("substituted-attestation")

    def release_application(self):
        self.events.append("released")
        os.write(self.writer, b"2")
        os.close(self.writer)
        self.writer = -1

    def abort_application(self):
        if self.writer >= 0:
            os.close(self.writer)
            self.writer = -1

    def fence_after_join(self):
        assert self._leader is not None
        assert self._leader.wait(timeout=0) == self._leader.returncode
        self.events.append("joined/substituted-empty-removed")
        self._fenced = True
        self.parent._active = None
        # Only this native proof is substituted. The actual process/pidfd and
        # output binding around it remain real component tests, never acceptance.
        return PayloadCohortFence(cast("ProviderPayloadCgroup", self), self._token)

    def cleanup(self):
        for descriptor in (self._descriptor, self.gate, self.writer):
            if descriptor >= 0:
                os.close(descriptor)


@pytest.fixture
def local_components(tmp_path, monkeypatch):  # noqa: PLR0915 - explicit substituted roles and finite actual FD custody
    # Root protected bootstrap/store/program/cgroup qualification is substituted
    # only for owned local primitive tests. No Root constructor is executed.
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    lock = tmp_path / "original.lock"
    lock.write_bytes(b"")
    lock.chmod(0o600)
    descriptor = os.open(lock, os.O_RDWR | os.O_CLOEXEC)
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    directory = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY)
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
    monkeypatch.setattr(ProtectedProviderBootstrap, "authorize", lambda _self, _message: None)
    monkeypatch.setattr(ProtectedProviderBootstrap, "admission_epoch", lambda _self: b"owned-epoch")
    monkeypatch.setattr(bootstrap_module, "_local", lambda _path: None)
    monkeypatch.setattr(
        bootstrap_module,
        "_directory",
        lambda path, **_kwargs: os.open(
            path, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        ),
    )
    lease = ProviderArchiveLease(
        bootstrap,
        descriptor,
        bootstrap_module._stamp(os.fstat(descriptor)),
        bootstrap_module._stamp(os.fstat(directory))[:5],
    )
    journal = object.__new__(ProviderEffectJournal)
    monkeypatch.setattr(ProviderEffectJournal, "require_known", lambda _self: None)
    monkeypatch.setattr(
        ProviderEffectJournal, "lookup", lambda *_: pytest.fail("mutation admission upgraded")
    )
    store = object.__new__(ProtectedProviderManifestStore)
    store.bootstrap, store.journal = bootstrap, journal
    store._pid, store._mutex = os.getpid(), threading.RLock()
    store._active, store._tainted = True, False
    store._used, store._reserved, store._checkpoint_inputs = set(), {}, {}
    store._custody, store._manifests = DescriptorCustody(store), []
    payloads = tmp_path / "payloads"
    payloads.mkdir()
    store.path = payloads
    store._descriptor = store._custody.adopt(os.open(payloads, os.O_RDONLY | os.O_DIRECTORY))
    store._ancestry = (_identity(os.fstat(store._descriptor)),)
    monkeypatch.setattr(
        ProtectedProviderManifestStore,
        "validate",
        lambda self: component._need(not self._tainted, self),
    )
    monkeypatch.setattr(ProtectedProviderManifestStore, "_capacity", lambda *_args, **_kwargs: None)
    parent = object.__new__(ProtectedProviderCgroupParent)
    parent.bootstrap, parent.path = bootstrap, tmp_path
    parent._pid, parent._closed = os.getpid(), False
    parent._descriptor, parent._ancestry = directory, (_identity(os.fstat(directory)),)
    parent._kernel = _KernelParentOwner(tmp_path, (1, 1), parent._ancestry)
    groups = []
    state_lease = lease

    def prepare(self, message, *, phase, lease):
        assert phase == "original-checkpoint"
        assert self._active is None
        assert lease is state_lease
        group = LocalGroup(self, message, tmp_path)
        groups.append(group)
        self._active = group
        return group

    monkeypatch.setattr(ProtectedProviderCgroupParent, "prepare", prepare)
    program = object.__new__(ProtectedProviderProgram)
    program._bootstrap = bootstrap
    source_fds = []
    sources = []
    for name in ("stage", *_CONTEXT_HELPERS):
        path = tmp_path / (name + ".py")
        path.write_bytes(b"# owned inert source\n")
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
        2,
    )

    @contextmanager
    def borrow(self):
        yield bundle

    monkeypatch.setattr(ProtectedProviderProgram, "validate", lambda _self: None)
    monkeypatch.setattr(ProtectedProviderProgram, "borrow_sources", borrow)
    executor = object.__new__(ProtectedProviderExecutor)
    executor.bootstrap, executor.program, executor.store, executor.parent = (
        bootstrap,
        program,
        store,
        parent,
    )
    executor._pid, executor._mutex = os.getpid(), threading.RLock()
    executor._current, executor._closed = None, False
    try:
        yield SimpleNamespace(executor=executor, store=store, lease=lease, groups=groups, lock=lock)
    finally:
        execution = executor._current
        if execution is not None:
            if execution._process is not None and execution._process.poll() is None:
                execution._process.kill()
                execution._process.wait(timeout=5)
            close_known(execution)
        for inputs in store._checkpoint_inputs.values():
            close_known(inputs)
        for group in groups:
            group.cleanup()
        store._custody.close(store._descriptor)
        for fd in (*source_fds, descriptor, directory):
            os.close(fd)


def test_input_is_separate_retained_and_launch4_only(local_components):
    state = local_components
    _, message = checkpoint_document()
    inputs = component._seal_original_checkpoint(state.store, message, lease=state.lease)
    document = json.loads(inputs._raw)
    assert set(document) == {
        "schema_version",
        "kind",
        "message_json",
        "selection_digest",
        "epoch_digest",
        "parent",
        "child",
        "lock",
    }
    assert "inventory" not in document
    assert "creation" not in document
    assert state.store._checkpoint_inputs[inputs.name] is inputs
    assert state.store._reserved[inputs.name] == 16384
    assert os.fstat(inputs._descriptor).st_mode & 0o777 == 0o400
    with inputs.borrow(), state.executor.program.borrow_sources() as sources:
        inputs.create_launch(sources)
    launch = json.loads(inputs._launch_raw)
    assert launch["schema_version"] == 4
    assert launch["manifest_fd"] == inputs._descriptor
    assert set(launch["helpers"]) == set(_CONTEXT_HELPERS)
    with pytest.raises(component.OriginalCheckpointExecutorError):
        component._seal_original_checkpoint(state.store, message, lease=state.lease)


CHILD = """
import json,os,sys
first,second,ready,manifest=map(int,sys.argv[1:5])
assert os.read(first,1)==b'1'
os.write(ready,b'R')
assert os.read(second,1)==b'2'
os.close(ready)
raw=bytes.fromhex(sys.argv[5])
os.write(1,len(raw).to_bytes(4,'big')+raw)
"""


def local_inspection(state, message, monkeypatch, *, refuse_second=False):
    """Substitute service and registration identity for the owned local process case."""
    owner = object.__new__(component.RegisteredOriginalInspection)
    listener = object.__new__(ProtectedProviderOwnerListener)
    listener._bootstrap = state.executor.bootstrap
    owner._listener = listener
    owner.packet = decode_checkpoint_intake(encode_checkpoint_intake(message))
    validations = []

    def known(candidate):
        assert candidate is owner

    def validate(candidate):
        known(candidate)
        validations.append(candidate)
        if refuse_second and len(validations) > 1:
            raise ValueError

    monkeypatch.setattr(component.RegisteredOriginalInspection, "require_known", known)
    monkeypatch.setattr(component.RegisteredOriginalInspection, "validate", validate)
    return owner, validations


def test_actual_local_two_gate_child_bound_after_join_eofs_and_native_role_substitute(
    local_components, monkeypatch
):
    state = local_components
    document, message = checkpoint_document()
    inputs = component._seal_original_checkpoint(state.store, message, lease=state.lease)
    real_popen = subprocess.Popen

    def child(arguments, **kwargs):
        def number(flag):
            return int(arguments[arguments.index(flag) + 1])

        launch = json.loads(os.pread(inputs._launch_fd, 16384, 0))
        raw = canonical(
            {
                "schema_version": 1,
                "input_sha256": hashlib.sha256(inputs._raw).hexdigest(),
                "observed_at": document["observed_at"],
                "identity": document["identity"],
            }
        )
        # The captured Root stage is NOT executed. This owned unprivileged actor
        # substitutes that/native profile role while exercising real FD custody.
        return real_popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                CHILD,
                str(number("--first-gate-fd")),
                str(number("--second-gate-fd")),
                str(number("--ready-fd")),
                str(launch["manifest_fd"]),
                raw.hex(),
            ],
            **kwargs,
        )

    monkeypatch.setattr(component.subprocess, "Popen", child)
    inspection, validations = local_inspection(state, message, monkeypatch)
    execution = component._start_original_checkpoint(
        state.executor, inputs, inspection=inspection, observation_seconds=0.001
    )
    assert state.executor._current is execution
    assert execution._process is not None
    assert execution._evidence is None
    with pytest.raises(ProviderExecutorError):
        state.executor.start_validation(message, lease=state.lease, inventory=())
    deadline = time.monotonic() + 5
    while True:
        observed = execution.observe()
        if observed.evidence is not None:
            break
        assert observed.failure is None
        assert time.monotonic() < deadline
        time.sleep(0.001)
    assert validations == [inspection, inspection]
    assert observed.process_exited
    assert observed.cohort_fenced
    assert message.request is not None
    assert observed.evidence.message == message
    assert observed.evidence.physical_core == (
        message.request.archive_id,
        "192.0.2.4",
        "0x22",
        "10",
    )
    assert execution._ready_eof
    assert execution._output_eof
    assert execution._errors_eof
    assert execution._pin in execution._owned
    contender = os.open(state.lock, os.O_RDWR)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(contender)
    assert state.groups[0].events == [
        "attached",
        "substituted-attestation",
        "released",
        "joined/substituted-empty-removed",
    ]


def test_no_public_bare_packet_or_data_route_exists():
    assert not hasattr(ProtectedProviderExecutor, "start_original_checkpoint")
    assert not hasattr(ProtectedProviderManifestStore, "create_original_checkpoint")


def test_input_and_launch_goldens_remain_closed_inert_bytes():
    base = Path("tests/fixtures/schemas/private")
    expected = component.encode_original_checkpoint_input(
        storage_provider_original_checkpoint_input()
    )
    assert (base / "storage-provider-original-checkpoint-input.json").read_bytes() == expected
    value = storage_provider_original_checkpoint_launch()
    raw = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
    assert (base / "storage-provider-original-checkpoint-launch.json").read_bytes() == raw
    assert component.decode_launch(raw)["schema_version"] == 4


def test_fork_pid_refusal_precedes_inherited_metadata_or_mutex():
    owner = component._Descriptors()
    owner._pid += 1
    with pytest.raises(component.OriginalCheckpointExecutorError):
        owner.require_known()


@pytest.mark.parametrize("scope", [{"original": False}, {"action": "realize"}])
def test_other_scope_refuses_before_input_publication(local_components, scope):
    state = local_components
    _, message = checkpoint_document(**scope)
    before = set(state.store._used)
    with pytest.raises(ValueError, match="provider-original-checkpoint"):
        component._seal_original_checkpoint(state.store, message, lease=state.lease)
    assert set(state.store._used) == before
    assert not state.store._checkpoint_inputs


def test_both_input_and_future_launch_reserved_before_any_publication(
    local_components, monkeypatch
):
    state = local_components
    _, message = checkpoint_document()
    calls = []

    def refuse(_store, additional, *, files=1, consume=None):
        calls.append((additional, files, consume))
        raise component.OriginalCheckpointExecutorError(state.store)

    monkeypatch.setattr(ProtectedProviderManifestStore, "_capacity", refuse)
    native_open = os.open

    def only_process_birth(path, flags, *args, **kwargs):
        assert path == "/proc/self/stat"
        assert flags == os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        return native_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(component.os, "open", only_process_birth)

    # The actual lease validates through an already captured local parent in
    # this component fixture; avoid opening that proof while testing reservation.
    @contextmanager
    def held(_lease, **_kwargs):
        yield state.lease._descriptor

    monkeypatch.setattr(ProviderArchiveLease, "borrow_descriptor", held)
    monkeypatch.setattr(ProviderArchiveLease, "validate", lambda *_: None)
    with pytest.raises(component.OriginalCheckpointExecutorError):
        component._seal_original_checkpoint(state.store, message, lease=state.lease)
    assert len(calls) == 1
    assert calls[0][1:] == (2, None)
    assert calls[0][0] > 16384
    assert not state.store._checkpoint_inputs


def local_actor(  # noqa: PLR0913 - independent local fault insertion points
    state, monkeypatch, *, output=None, linger=False, opaque=False, refuse_second=False
):
    document, message = checkpoint_document()
    inputs = component._seal_original_checkpoint(state.store, message, lease=state.lease)
    raw = canonical(
        {
            "schema_version": 1,
            "input_sha256": hashlib.sha256(inputs._raw).hexdigest(),
            "observed_at": document["observed_at"],
            "identity": document["identity"],
        }
    )
    if output is not None:
        raw = output(raw)
    real_popen, actors = subprocess.Popen, []

    def child(arguments, **kwargs):
        def value(name):
            return arguments[arguments.index(name) + 1]

        launch = json.loads(os.pread(inputs._launch_fd, 16384, 0))
        script = CHILD + ("\nimport time;time.sleep(3600)\n" if linger else "")
        actor = real_popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                script,
                value("--first-gate-fd"),
                value("--second-gate-fd"),
                value("--ready-fd"),
                str(launch["manifest_fd"]),
                raw.hex(),
            ],
            **kwargs,
        )
        actors.append(actor)
        if opaque:
            reason = "owned Popen interrupted after actual spawn"
            raise RuntimeError(reason)
        return actor

    monkeypatch.setattr(component.subprocess, "Popen", child)
    inspection, _ = local_inspection(state, message, monkeypatch, refuse_second=refuse_second)
    execution = component._start_original_checkpoint(
        state.executor, inputs, inspection=inspection, observation_seconds=0.001
    )
    return execution, actors


def settled(execution):
    deadline = time.monotonic() + 5
    while True:
        observed = execution.observe()
        if observed.cohort_fenced and execution._output_eof and execution._errors_eof:
            return observed
        assert time.monotonic() < deadline
        time.sleep(0.001)


def test_lost_issuer_at_second_gate_keeps_live_pin_and_rejects_result(
    local_components, monkeypatch
):
    execution, _ = local_actor(local_components, monkeypatch, refuse_second=True)
    observed = settled(execution)
    assert observed.evidence is None
    assert observed.failure is not None
    assert not execution._released
    assert execution._pin in execution._owned
    assert local_components.executor._current is execution


def test_exact_context_retires_joined_inputs_while_original_lease_stays_held(
    local_components, monkeypatch
):
    state = local_components
    execution, _ = local_actor(state, monkeypatch)
    result = settled(execution)
    proof = execution.publication_facts()
    assert proof.facts == result.evidence
    inputs = execution._inputs
    files = {
        name: (state.store.path / name).read_bytes() for name in (inputs.name, inputs._launch_name)
    }
    context = object.__new__(QualifiedProviderExecutionContext)
    context._execution, context._lease = execution, None
    with pytest.raises(component.OriginalCheckpointExecutorError):
        execution._retire_for_context(context)
    assert state.executor._current is execution

    def verify(candidate):
        assert candidate is context
        assert candidate._lease is state.lease

    context._lease = state.lease
    monkeypatch.setattr(QualifiedProviderExecutionContext, "validate", verify)
    execution._retire_for_context(context)
    assert state.executor._current is None
    assert execution._proof_for_context(context) == proof
    assert not execution._owned
    assert not inputs._owned
    assert {name: (state.store.path / name).read_bytes() for name in files} == files
    contender = os.open(state.executor.bootstrap.settings.archive_lock, os.O_RDWR | os.O_CLOEXEC)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(contender)


@pytest.mark.parametrize(
    "transform",
    [
        lambda raw: canonical(json.loads(raw) | {"input_sha256": "f" * 64}),
        lambda raw: raw + b" ",
        lambda _raw: b"x" * (component.MAX_ORIGINAL_CHECKPOINT_BYTES + 1),
    ],
)
def test_bad_result_holds_pin_and_never_becomes_mutation_receipt(
    local_components, monkeypatch, transform
):
    execution, _ = local_actor(local_components, monkeypatch, output=transform)
    observed = settled(execution)
    assert observed.evidence is None
    assert observed.failure is not None
    assert execution._pin in execution._owned
    assert not hasattr(execution, "_receipt")
    assert local_components.executor._current is execution


def test_overdue_actual_actor_is_alive_and_pin_retained_until_requested_stop(
    local_components, monkeypatch
):
    execution, actors = local_actor(local_components, monkeypatch, linger=True)
    deadline = time.monotonic() + 5
    while not execution._released:
        observed = execution.observe()
        assert time.monotonic() < deadline
        time.sleep(0.001)
    observed = execution.observe()
    assert observed.observation_overdue
    assert not observed.process_exited
    assert observed.evidence is None
    assert actors[0].poll() is None
    execution.request_stop()
    observed = settled(execution)
    assert observed.evidence is None
    assert execution._pin in execution._owned


def test_opaque_constructor_retains_actual_slot_and_refuses_fresh_metadata(
    local_components, monkeypatch
):
    execution, actors = local_actor(local_components, monkeypatch, opaque=True)
    try:
        assert execution._opaque
        assert execution._process is None
        assert local_components.executor._current is execution
        assert execution._pin in execution._owned
        monkeypatch.setattr(
            ProviderArchiveLease,
            "validate_retained",
            lambda *_: pytest.fail("fresh lease metadata"),
        )
        with pytest.raises(component.OriginalCheckpointExecutorError):
            execution.observe()
    finally:
        for process in actors:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)


def test_source_postcheck_failure_keeps_actual_attached_child_and_pin(
    local_components, monkeypatch
):
    state = local_components
    original = state.executor.program.borrow_sources

    @contextmanager
    def changed(_program):
        with original() as sources:
            yield sources
        reason = "owned source changed after actual Popen"
        raise RuntimeError(reason)

    monkeypatch.setattr(ProtectedProviderProgram, "borrow_sources", changed)
    execution, actors = local_actor(state, monkeypatch)
    assert execution._process is actors[0]
    assert state.groups[0]._leader is actors[0]
    assert execution._failure is not None
    observed = settled(execution)
    assert observed.evidence is None
    assert execution._pin in execution._owned
    assert "released" not in state.groups[0].events


def test_detected_input_loss_gates_every_store_path_before_new_lease_io(
    local_components, monkeypatch, tmp_path
):
    state = local_components
    _, message = checkpoint_document()
    inputs = component._seal_original_checkpoint(state.store, message, lease=state.lease)
    other = tmp_path / "replacement-owned"
    other.write_bytes(b"owned")
    descriptor = os.open(other, os.O_RDONLY)
    os.dup2(descriptor, inputs._descriptor)
    os.close(descriptor)
    try:
        with pytest.raises(component.OriginalCheckpointExecutorError):
            inputs.validate_metadata()
        monkeypatch.setattr(
            ProviderArchiveLease,
            "borrow_descriptor",
            lambda *_a, **_k: pytest.fail("fresh lease after input loss"),
        )
        with pytest.raises(component.OriginalCheckpointExecutorError):
            state.store.create_validation(message, lease=state.lease, inventory=())
    finally:
        # Separate fixture teardown owns the deliberate replacement, never the
        # production component's quarantined unknown numeric slot.
        os.close(inputs._descriptor)


def test_detected_cohort_loss_blocks_new_metadata_but_keeps_exact_pidfd_stop(
    local_components, monkeypatch, tmp_path
):
    execution, _ = local_actor(local_components, monkeypatch, linger=True)
    group = local_components.groups[0]
    saved = os.dup(group._descriptor)
    replacement = tmp_path / "other-owned-file"
    replacement.write_bytes(b"owned")
    other = os.open(replacement, os.O_RDONLY)
    os.dup2(other, group._descriptor)
    os.close(other)
    try:
        monkeypatch.setattr(
            ProviderArchiveLease,
            "validate",
            lambda *_: pytest.fail("new metadata after detected loss"),
        )
        observed = execution.observe()
        assert observed.evidence is None
        assert execution._opaque
        assert local_components.executor.parent._kernel.failed
        execution.request_stop()  # Actual retained pidfd, no fresh proc or source reads.
        assert execution._process is not None
        execution._process.wait(timeout=5)
        assert execution._fence is None
    finally:
        os.dup2(saved, group._descriptor)
        os.close(saved)


def test_no_global_gate_metadata_after_observed_source_hold(local_components, monkeypatch):
    execution, _ = local_actor(local_components, monkeypatch, linger=True)

    def held():
        raise component.OriginalCheckpointExecutorError(execution)

    with monkeypatch.context() as fault:
        fault.setattr(component, "_capture_known", held)
        fault.setattr(os, "fstat", lambda *_: pytest.fail("metadata after source hold"))
        with pytest.raises(component.OriginalCheckpointExecutorError):
            execution.observe()


@pytest.mark.filterwarnings("ignore:This process.*:DeprecationWarning")
def test_actual_fork_refuses_before_mutex_held_by_another_parent_thread():
    owner = object.__new__(ProtectedProviderExecutor)
    owner._pid, owner._mutex = os.getpid(), threading.RLock()
    execution = object.__new__(component.OriginalCheckpointExecution)
    execution._pid, execution._owner = os.getpid(), owner
    held, release = threading.Event(), threading.Event()

    def holder():
        with owner._mutex:
            held.set()
            release.wait(5)

    thread = threading.Thread(target=holder)
    thread.start()
    assert held.wait(5)
    reader, writer = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
    child = os.fork()
    if child == 0:
        os.close(reader)
        try:
            execution.observe()
        except component.OriginalCheckpointExecutorError:
            os.write(writer, b"refused")
            os._exit(0)
        os._exit(1)
    os.close(writer)
    try:
        deadline = time.monotonic() + 3
        while True:
            observed, status = os.waitpid(child, os.WNOHANG)
            if observed:
                assert status == 0
                assert os.read(reader, 32) == b"refused"
                child = -1
                break
            assert time.monotonic() < deadline
            time.sleep(0.001)
    finally:
        release.set()
        thread.join(5)
        os.close(reader)
        if child >= 0:
            os.kill(child, 9)
            os.waitpid(child, 0)


def test_actual_python312_root_namespace_import_is_stdlib_only():
    code = """
import importlib,json,sys,types
from pathlib import Path
package=types.ModuleType('hfcache');package.__path__=[sys.argv[1]]
sys.modules['hfcache']=package
module=importlib.import_module('hfcache.storage_provider_checkpoint_executor')
assert not {'pydantic','sqlite3','hfcache.read_database'} & set(sys.modules)
assert not hasattr(module.ProtectedProviderExecutor,'start_original_checkpoint')
names=sorted(name for name in sys.modules if name.startswith('hfcache.'))
print(json.dumps({'stdlib_only':True,'root_execution':False,'modules':names}))
"""
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            code,
            str(Path(__file__).parents[2] / "src/hfcache"),
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["stdlib_only"]
