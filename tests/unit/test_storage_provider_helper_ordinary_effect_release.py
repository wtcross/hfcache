"""Registered actor, real effect child OMP1 and unopened writer custody."""

import base64
import hashlib
import json
import os
import socket
import stat
import subprocess
import sys
import time
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from hfcache import storage_provider_failed_realization_stage as recovery_stage
from hfcache import storage_provider_helper_effect_launch as launches
from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache import storage_provider_helper_executor as local_executor
from hfcache import storage_provider_helper_ordinary_mount_stage as stage
from hfcache import storage_provider_helper_target as helper_target
from hfcache import storage_provider_manager_mounted as mounted_module
from hfcache import storage_provider_manager_ordinary as ordinary_manager
from hfcache.storage_mounts import MountRecord
from hfcache.storage_provider_broker import CoordinatorState
from hfcache.storage_provider_cgroup import PayloadCohortFence, ProviderCgroupError
from hfcache.storage_provider_context_manifest import decode_context_manifest
from hfcache.storage_provider_executor import ProviderExecutorError, ProviderPayloadExecution
from hfcache.storage_provider_failed_realization_program import (
    ProtectedFailedRealizationCleanupProgram,
)
from hfcache.storage_provider_helper_effect_launch import (
    ORDINARY_EFFECT_POSSIBLE,
    OrdinaryMountPreparationError,
    ProtectedOrdinaryMountPreparation,
)
from hfcache.storage_provider_helper_effect_result import (
    OrdinaryMountReturned,
    OrdinaryMountReturnHeld,
)
from hfcache.storage_provider_helper_executor import HelperExecutorError
from hfcache.storage_provider_helper_ordinary_mount_program import (
    ProtectedOrdinaryMountEffectProgram,
)
from hfcache.storage_provider_helper_target import ProtectedHelperMountTarget
from hfcache.storage_provider_manager import ManagerAdapterError
from hfcache.storage_provider_protocol import decode_reply, encode_reply, encode_request
from hfcache.storage_provider_transport import _failure
from tests.unit.test_storage_provider_archive_lease_custody import contender
from tests.unit.test_storage_provider_helper_effect_program import _SOURCES, _raw
from tests.unit.test_storage_provider_helper_ordinary_executor import _await, _local_target_codec
from tests.unit.test_storage_provider_helper_ordinary_mount_stage import (
    _LOCAL_ENTRY,
    _profile_for,
)
from tests.unit.test_storage_provider_received_broker import exchange, read_line
from tests.unit.test_storage_provider_transport import reply

pytest_plugins = [
    "tests.unit.test_storage_provider_helper_ordinary_executor",
    "tests.unit.test_storage_provider_manager_ordinary",
]


@pytest.fixture
def effect_program(owned_parent, tmp_path, monkeypatch):
    wire, _program, target, _group, _lock, owner, _store = owned_parent
    bootstrap = owner.bootstrap
    directory = tmp_path / "mount-effect"
    directory.mkdir(mode=0o700)
    names = (
        stage.EFFECT_STAGE_FILENAME,
        *(
            name + ".py"
            for name in (
                *verifier.ORDINARY_EFFECT_HELPERS,
                *stage._EFFECT_ONLY_ROLES,
                stage._VERIFIER_ROLE,
            )
        ),
    )
    for name in names:
        path = directory / name
        path.write_bytes((_SOURCES / name).read_bytes())
        path.chmod(0o400)
    libc = directory / "libc.so.6"
    libc.write_bytes(b"owned fixture bytes, never loaded by the dynamic linker")
    libc.chmod(0o444)
    config = _profile_for(directory, controller_id=wire.received.message.controller_id)
    config.update(
        libc_sha256=hashlib.sha256(libc.read_bytes()).hexdigest(),
        selection_digest=bootstrap.settings.selection_digest,
        profile=bootstrap.settings.profile,
    )
    approval = directory / "effect-program.json"
    approval.write_bytes(_raw(config))
    approval.chmod(0o400)

    def resolve(server):
        assert server == target.operation.server
        return "192.0.2.12"

    monkeypatch.setattr(launches, "_resolve_ipv4", resolve)
    return ProtectedOrdinaryMountEffectProgram(bootstrap, approval), libc


def _child_subprocess(group, libc, *, simulated=None):
    def spawn(argv, **kwargs):
        # The local substitute runs the stage under the test login.
        assert kwargs.pop("group") == 0
        assert kwargs.pop("extra_groups") == ()
        assert argv[:4] == ["/usr/bin/python3.12", "-I", "-S", "-B"]
        assert tuple(argv[5::2]) == stage._FLAGS
        flags = dict(zip(argv[5::2], argv[6::2], strict=True))
        assert argv[4] == f"/proc/self/fd/{flags['--stage-fd']}"
        inherited = kwargs["pass_fds"]
        assert len(inherited) == len(set(inherited)) == 23
        assert group._gate_write not in inherited
        assert group._gate_custody._anchors[group._gate_write] not in inherited
        if simulated is not None:
            kwargs["env"] = dict(kwargs["env"], HFCACHE_TEST_ORDINARY_FFI=simulated)
        return subprocess.Popen(
            [*argv[:4], "-c", _LOCAL_ENTRY, flags["--stage-fd"], str(libc), *argv[5:]],
            **kwargs,
        )

    return SimpleNamespace(Popen=spawn, DEVNULL=subprocess.DEVNULL)


def _run_child(  # noqa: PLR0913 - actual helper, native stage seam, and selected observation limit
    owner, preparation, libc, monkeypatch, *, simulated=None, observation_seconds=30
):
    with monkeypatch.context() as shim:
        shim.setattr(
            local_executor,
            "subprocess",
            _child_subprocess(preparation._group, libc, simulated=simulated),
        )
        return owner.start_ordinary_prepared(preparation, observation_seconds=observation_seconds)


def _claim(boundary, execution, group, wire, reservation):
    if boundary == "recheck-collision":
        with pytest.raises(ManagerAdapterError, match="unit-collision"):
            execution._claim_ordinary_effect()
        assert reservation._facts is None
    elif boundary == "recheck-stop":
        with pytest.raises(OrdinaryMountPreparationError):
            execution._claim_ordinary_effect()
        assert reservation._facts is None
    elif boundary == "stop":
        wire.harness.coordinator.request_stop(wire.received.message.operation_id)
        with pytest.raises(HelperExecutorError):
            execution._claim_ordinary_effect()
    elif boundary == "elapsed-301":
        with pytest.raises(HelperExecutorError):
            execution._claim_ordinary_effect()
    elif boundary == "journal":
        wire.journal.append_native(reply(wire.received.message), expected_sequence=0)
        with pytest.raises(HelperExecutorError):
            execution._claim_ordinary_effect()
    else:
        execution._claim_ordinary_effect()
        assert group._ordinary_release is execution
        with pytest.raises(HelperExecutorError):
            execution._claim_ordinary_effect()
        return
    assert group._ordinary_release is None


def _abort_without_dispatch(execution, owner, group, lock):
    assert not group._gate_released
    assert not contender(lock)
    execution.abort()  # Original writer and private alias close, no effect byte.
    stopped = _await(execution, lambda row: row.cohort_fenced)
    assert stopped.process_exited
    assert execution._result_eof
    execution.finish_aborted()
    assert owner._current is None
    assert not contender(lock)


@pytest.mark.parametrize("registered_wire", ["ordinary-effect"], indirect=True)
@pytest.mark.parametrize(
    "boundary",
    [
        "clean",
        "elapsed-31",
        "elapsed-301",
        "recheck-collision",
        "recheck-stop",
        "stop",
        "journal",
        "no-manager",
    ],
)
def test_registered_ordinary_effect_reserves_one_actual_unopened_writer(
    owned_parent, effect_program, local_commands, monkeypatch, boundary
):
    wire, _old_program, target, group, lock, owner, store = owned_parent
    program, libc = effect_program
    configure, manager_children, _held_writers, _scopes = local_commands
    configure(boundary)
    receiver = wire.harness.coordinator
    finished: Future[None] = Future()

    def begin(item):
        receiver._state(item, CoordinatorState.CHECKING)
        prep = ProtectedOrdinaryMountPreparation(
            receiver,
            item,
            program=program,
            target=target,
            group=group,
            _key=receiver._context_key,
        )
        if boundary == "no-manager":
            with pytest.raises(OrdinaryMountPreparationError):
                owner.start_ordinary_prepared(prep)
            assert owner._current is None
            assert group._leader is None
            assert group._ordinary_release is None
            assert not store._manifests
            return
        reservation = prep._reserve_manager(timeout=3)
        budget = 300 if boundary in {"elapsed-31", "elapsed-301"} else 30
        execution = _run_child(owner, prep, libc, monkeypatch, observation_seconds=budget)
        observed = _await(execution, lambda row: row.prepared or row.failure is not None)
        assert observed.prepared, (observed, execution._errors)
        assert execution._ready_eof
        assert execution._readiness.startswith(b"OMP1")
        assert not execution._result_eof
        writer = group._gate_write
        custody = group._gate_custody
        assert custody is not None
        custody.prove(writer)
        with pytest.raises(ProviderCgroupError):
            group._retain_ordinary_release(prep, execution, manager_check=object())
        # Advance only the lifetime of this real prepared helper at the release boundary.
        if boundary in {"elapsed-31", "elapsed-301"}:
            execution._deadline -= 31 if boundary == "elapsed-31" else 301
        _claim(boundary, execution, group, wire, reservation)
        refreshed = boundary in {"clean", "elapsed-31", "recheck-collision", "recheck-stop"}
        assert len(manager_children) == (4 if refreshed else 2)
        _abort_without_dispatch(execution, owner, group, lock)

    def actor(item):
        try:
            begin(item)
        except BaseException as exc:  # noqa: BLE001 - carry exact actor error to test runner
            finished.set_exception(exc)
        else:
            receiver._state(item, CoordinatorState.REQUIRES_MANAGER)
            finished.set_result(None)

    monkeypatch.setattr(receiver, "_begin", actor)
    receiver.start()
    finished.result(timeout=10)


def _returned(execution):
    until = time.monotonic() + 5
    while time.monotonic() < until:
        row = execution._observe_ordinary_effect()
        if not isinstance(row, OrdinaryMountReturnHeld) or row.reason != "awaiting-result-eof":
            return row
        time.sleep(0.002)
    pytest.fail("Owned local effect result did not reach a bounded observation")


def _dispatch_verified(boundary, execution, group, wire, monkeypatch):
    custody = group._gate_custody
    assert custody is not None
    write, writer = custody.write, group._gate_write
    dispatched = []

    def check_record(fd, body):
        assert not dispatched
        assert fd == writer
        assert body == b"H"
        record = wire.journal.lookup(execution.message.operation_id)
        assert record.events[-1] == execution._dispatch_event
        assert record.events[-1].receipt.message == ORDINARY_EFFECT_POSSIBLE
        assert group._gate_released
        assert execution._effect_possible
        dispatched.append(writer)
        write(fd, body)
        if boundary == "ambiguous":
            message = "owned local write-then-raise"
            raise OSError(message)

    monkeypatch.setattr(custody, "write", check_record)
    if boundary == "ambiguous":
        with pytest.raises(ProviderCgroupError, match="provider-helper-release-unknown"):
            execution._dispatch_ordinary_effect()
    else:
        execution._dispatch_ordinary_effect()
    with pytest.raises(HelperExecutorError):
        execution._dispatch_ordinary_effect()
    assert dispatched == [writer]
    assert group._gate_write == group._gate_read == -1


@pytest.mark.parametrize("registered_wire", ["ordinary-effect"], indirect=True)
@pytest.mark.parametrize("boundary", ["ok", "errno", "unknown", "held", "ambiguous"])
def test_real_gate_and_child_hold_with_owned_inert_ffi(
    owned_parent, effect_program, local_commands, monkeypatch, boundary
):
    wire, _previous, target, group, lock, owner, _store = owned_parent
    program, libc = effect_program
    local_commands[0]("clean")
    receiver = wire.harness.coordinator
    finished: Future[None] = Future()

    def actor(item):
        try:
            receiver._state(item, CoordinatorState.CHECKING)
            preparation = ProtectedOrdinaryMountPreparation(
                receiver,
                item,
                program=program,
                target=target,
                group=group,
                _key=receiver._context_key,
            )
            preparation._reserve_manager(timeout=3)
            simulation = "ok" if boundary == "ambiguous" else boundary
            execution = _run_child(owner, preparation, libc, monkeypatch, simulated=simulation)
            ready = _await(execution, lambda row: row.prepared or row.failure is not None)
            assert ready.prepared, (ready, execution._errors)
            _dispatch_verified(boundary, execution, group, wire, monkeypatch)
            if boundary == "held":
                execution._deadline = time.monotonic() - 1
            result = _returned(execution)
            _assert_still_held(execution, result, lock, boundary)
        except BaseException as exc:  # noqa: BLE001 - exact error from owned actor
            finished.set_exception(exc)
        else:
            receiver._state(item, CoordinatorState.REQUIRES_MANAGER)
            finished.set_result(None)

    monkeypatch.setattr(receiver, "_begin", actor)
    receiver.start()
    finished.result(timeout=12)


def _assert_still_held(execution, result, lock, boundary):
    if boundary in {"ok", "errno"}:
        assert type(result) is OrdinaryMountReturned
        assert result.result.status == ("returned-ok" if boundary == "ok" else "returned-error")
        assert execution._result_eof
    else:
        assert type(result) is OrdinaryMountReturnHeld
        assert (
            result.reason
            == {
                "ambiguous": "release-unverified",
                "held": "observation-overdue",
                "unknown": "syscall-return-unknown",
            }[boundary]
        )
    group = execution._group
    assert execution._owner._current is execution
    assert group._parent._active is group
    assert execution._process.poll() is None
    assert not contender(lock)
    execution.abort()
    with pytest.raises(HelperExecutorError):
        execution.request_stop()
    with pytest.raises(HelperExecutorError):
        execution.finish_aborted()


@contextmanager
def _fixture_installed_owners(wire, target, lease, group, monkeypatch):
    """Retain actual local owners while substituting installed bootstrap/creation."""
    receiver = wire.harness.coordinator
    staged = []

    @contextmanager
    def acquire():
        assert not contender(receiver.bootstrap.settings.archive_lock)
        yield lease

    targets = []
    native_init = ProtectedHelperMountTarget.__init__

    def target_init(self, bootstrap, message, phase, active_lease):
        assert bootstrap is receiver.bootstrap
        assert message == target.operation.message
        assert phase is target.phase
        assert active_lease is lease
        native_init(self, bootstrap, message, phase, active_lease)
        targets.append(self)
        _local_target_codec(self, monkeypatch)

    def prepare_group(message, *, phase, lease):
        assert message == group.message
        assert phase is group.scope.phase
        assert lease is group._lease
        return group

    monkeypatch.setattr(receiver.bootstrap, "mutation_lock", acquire)
    monkeypatch.setattr(ProtectedHelperMountTarget, "__init__", target_init)
    monkeypatch.setattr(group._parent, "prepare_helper", prepare_group)
    try:
        yield staged
    finally:
        wire.join_fixture_actor()
        for inputs in staged:
            inputs.close()
        for held in targets:
            held.close()


def _fixture_mount_tables(target, monkeypatch, present):
    underlay = target.validate_before_effect().host_mount
    operation = target.operation
    ancestors = helper_target._lineage(helper_target._mount_tables()[0], Path(operation.mountpoint))
    assert ancestors[-1] == underlay
    sample = MountRecord(
        underlay.mount_id + 1000000,
        underlay.mount_id,
        (0, 511),
        PurePosixPath("/"),
        PurePosixPath(operation.mountpoint),
        "nfs4",
        f"{operation.server}:{operation.export}",
        ("rw", "nosuid", "nodev", "noexec"),
        ("rw", "hard", "vers=4.2", "proto=tcp", "addr=192.0.2.12"),
        (),
    )

    def table(_reader, path):
        assert path in {"/proc/1/mountinfo", "/proc/self/mountinfo"}
        # Owned local data. No NAS, host-manager or mount operation occurs.
        return (*ancestors, sample) if present else ancestors

    monkeypatch.setattr(mounted_module._KernelReader, "_table", table)
    return sample


@pytest.mark.parametrize("registered_wire", ["ordinary-effect"], indirect=True)
@pytest.mark.parametrize(
    "mounted", ["mounted-root", "mounted-root-terminal", "missing-root", "missing-manager"]
)
def test_coordinator_normal_route_retains_raw_and_native_projection(  # noqa: PLR0913, PLR0917
    owned_parent, effect_program, local_commands, monkeypatch, capsys, mounted
):
    wire, _previous, target, group, lock, owner, _store = owned_parent
    program, libc = effect_program
    configure, children, _writers, _scopes = local_commands
    configure("native-observed")
    receiver = wire.harness.coordinator
    receiver._ordinary_runtime = owner, program
    message = wire.received.message
    item = receiver._ledger.work[message.operation_id]
    lease = item.lease
    item.lease = item.lease_context = None
    manager_present = mounted != "missing-manager"
    root_present = mounted.startswith("mounted-root")
    sample = _fixture_mount_tables(target, monkeypatch, manager_present)
    if root_present:
        _fixture_root_view(item, sample, target.validate_before_effect().host_mount, monkeypatch)

        def hold_before_unprivileged_launch(inputs):
            staged.append(inputs)
            assert inputs._lease is lease
            manifest = decode_context_manifest(inputs._raw)
            assert manifest.mounted_id == sample.mount_id
            assert manifest.intake == wire.received.intake
            if mounted == "mounted-root-terminal":
                _require_detached_terminal_tail(receiver, item, lease, wire)
            raise ProviderExecutorError  # No installed program or payload cohort fixture.

        monkeypatch.setattr(receiver.executor, "_start_prepared", hold_before_unprivileged_launch)
        store = receiver.executor.store
        capacity = store._capacity

        def qualify_capacity(additional, *, files=1):
            if files == 1:
                return capacity(additional)
            return _owned_manifest_capacity(store, additional, files=files)

        monkeypatch.setattr(store, "_capacity", qualify_capacity)
    simulation = "mounted" if root_present else "ok"
    monkeypatch.setattr(
        local_executor, "subprocess", _child_subprocess(group, libc, simulated=simulation)
    )
    reason = (
        "ordinary-validation-launch-unverified"
        if root_present
        else "ordinary-native-mount-unverified"
    )
    with _fixture_installed_owners(wire, target, lease, group, monkeypatch) as staged:
        receiver.start()
        state = _await_reason(receiver, message.operation_id, reason)
        _assert_actor_result(state, item, sample, owner, children, mounted=mounted)
        assert len(staged) == int(root_present)
    if root_present:
        diagnostic = capsys.readouterr().err
        assert (
            f"Native managed validation launch held operation={message.operation_id}" in diagnostic
        )
        assert "reason=unverified source=broker line=" in diagnostic
    assert group._gate_released
    assert not contender(lock)


def _require_detached_terminal_tail(receiver, item, lease, wire):
    # The isolated mount fixture has genuine helper ownership and a journal.
    # Supply typed stand-ins for the separate unavailable payload cohort.
    payload = ProviderPayloadExecution(receiver.executor, item.message, lease, -1, 5)
    body = {
        "schema_version": 1,
        "controller_id": item.message.controller_id,
        "operation_id": item.message.operation_id,
        "owner_id": item.message.owner_id,
        "request_digest": item.message.request_digest,
        "command": "execute",
        "phase": "refused",
        "observed_at": "2026-11-17T00:00:00Z",
        "error_code": "HFMNT018",
    }
    receipt = decode_reply(encode_reply(body))
    wire.journal.append_native(receipt, expected_sequence=1)
    payload._receipt, payload._detached = receipt, True
    payload._fence = object.__new__(PayloadCohortFence)
    item.execution = payload
    try:
        with item.qualification._ordinary_guard() as current:
            assert current.root._root >= 0
        wrong = decode_reply(encode_reply(body | {"error_code": "HFMNT016"}))
        payload._receipt = wrong
        with (
            pytest.raises(OrdinaryMountPreparationError),
            item.qualification._ordinary_guard(),
        ):
            pytest.fail("a different terminal receipt acquired mounted custody")
    finally:
        item.execution = None


def _owned_manifest_capacity(store, additional, *, files):
    # The controller's capacity gate requires Root. Preserve actual local
    # owner/mode/input custody and bounded count for this login-UID fixture.
    store.require_known()
    store._custody.prove(store._descriptor)
    entries = tuple(path.stat(follow_symlinks=False) for path in store.path.iterdir())
    assert len(entries) == 1
    assert files == 2
    assert 0 < additional < 2**24
    assert stat.S_IMODE(entries[0].st_mode) == 0o400
    assert entries[0].st_uid == os.geteuid()
    assert entries[0].st_nlink == 1


def _fixture_root_view(item, sample, underlay, monkeypatch):
    fdinfo = ordinary_manager._root_fdinfo

    def matches_mounted_fixture(proc, descriptor):
        facts = fdinfo(proc, descriptor)
        link = Path(f"{proc}/fd/{descriptor}").readlink()
        original_in_child = proc != "/proc/self" and descriptor == item.ordinary_target._target_fd
        if (
            not original_in_child
            and link == sample.mount_point
            and facts.mount_id == underlay.mount_id
        ):
            return replace(facts, mount_id=sample.mount_id)
        return facts

    # The fdinfo stream, process identity and magiclink are actual. Replace
    # only the owned fixture mount ID to match the synthetic NFS projection.
    monkeypatch.setattr(ordinary_manager, "_root_fdinfo", matches_mounted_fixture)


def _await_reason(receiver, operation, reason):
    # The complete route can consume the configured helper observation window.
    # Only the actual reason satisfies this wait, including on a busy offline builder.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        state = receiver.snapshot(operation)
        if state.reason == reason:
            return state
        time.sleep(0.01)
    pytest.fail(f"Owned actor did not observe {reason!r}: {state!r}")


def _assert_actor_result(state, item, sample, owner, children, *, mounted):  # noqa: PLR0913
    assert state.native_receipt is None
    assert type(item.ordinary_result) is OrdinaryMountReturned
    assert item.ordinary_mount is not None
    reservation = item.ordinary_mount._manager_reservation
    assert reservation is not None
    assert reservation._native_attempted
    if mounted.startswith("mounted-root"):
        assert state.state is CoordinatorState.UNCERTAIN, state
        native = reservation._native
        assert native.view.mount == sample
        assert native.execution._process.poll() is not None
        assert native.execution._group._fenced
        assert native.execution._group._removed
        assert item.ordinary_helper_fence is native.execution._fence
        assert owner._current is None
        assert len(children) >= 8
        native.root._require_root(mountpoint=str(sample.mount_point), mount_id=sample.mount_id)
        native.root.close(native.root._root)  # Owned fixture teardown only.
    else:
        assert state.state is CoordinatorState.ORDINARY_EFFECT, state
        assert reservation._native is None
        assert owner._current._process.poll() is None
        assert item.ordinary_helper_fence is None
        assert len(children) == (6 if mounted == "missing-root" else 4)


@pytest.fixture
def cleanup_approval(owned_parent, effect_program, tmp_path):
    owner = owned_parent[5]
    mount_program, libc = effect_program
    directory = tmp_path / "cleanup-approval"
    directory.mkdir(mode=0o700)
    names = (
        *verifier.ORDINARY_EFFECT_HELPERS,
        *recovery_stage._EFFECT_ONLY_ROLES,
        recovery_stage._VERIFIER_ROLE,
    )

    def capture(filename):
        path = directory / filename
        body = (_SOURCES / filename).read_bytes()
        path.write_bytes(body)
        path.chmod(0o400)
        return {"path": str(path), "sha256": hashlib.sha256(body).hexdigest()}

    profile = json.loads(mount_program._configuration.body)
    profile.update(
        kind=recovery_stage.EFFECT_PROGRAM_KIND,
        phase=recovery_stage.PHASE,
        stage=capture(recovery_stage.EFFECT_STAGE_FILENAME),
        helpers={name: capture(name + ".py") for name in names},
    )
    path = directory / "program.json"
    path.write_bytes(_raw(profile))
    path.chmod(0o400)
    program = ProtectedFailedRealizationCleanupProgram(owner.bootstrap, path)
    return program, path, profile, mount_program, libc


@pytest.mark.parametrize("registered_wire", ["ordinary-effect"], indirect=True)
@pytest.mark.parametrize(
    "boundary", ["before-launch", "partial-launch", "changed-registration", "legacy-approval"]
)
def test_registered_prelaunch_abort_or_partial_executor_hold(  # noqa: PLR0915 - one registered peer through mount, abort and lost reply
    owned_parent, cleanup_approval, local_commands, monkeypatch, boundary
):
    wire, _, target, group, lock, helper, store = owned_parent
    _, path, profile, mount_program, libc = cleanup_approval
    path.chmod(0o600)
    path.write_bytes(_raw(profile | {"schema_version": 1 if boundary == "legacy-approval" else 2}))
    path.chmod(0o400)
    receiver = wire.harness.coordinator
    receiver._failed_realization_program = ProtectedFailedRealizationCleanupProgram(
        helper.bootstrap, path
    )
    receiver._ordinary_runtime = helper, mount_program
    message = wire.received.message
    item = receiver._ledger.work[message.operation_id]
    lease = item.lease
    item.lease = item.lease_context = None
    local_commands[0]("native-observed")
    sample = _fixture_mount_tables(target, monkeypatch, present=True)
    _fixture_root_view(item, sample, target.validate_before_effect().host_mount, monkeypatch)
    capacity = store._capacity

    def owned_capacity(additional, *, files=1):
        if files == 3:
            assert 0 < additional < 2**24
            assert store._descriptor >= 0
        elif files == 2:
            _owned_manifest_capacity(store, additional, files=files)
        else:
            capacity(additional)

    monkeypatch.setattr(store, "_capacity", owned_capacity)
    monkeypatch.setattr(
        local_executor, "subprocess", _child_subprocess(group, libc, simulated="mounted")
    )
    children = []

    def fail_preparation(_context):
        raise ProviderExecutorError

    def fail_partial(inputs):
        # A child and its actual owner survive failure before returning the handle.
        payload = ProviderPayloadExecution(receiver.executor, message, lease, -1, 5)
        receiver.executor._current = payload
        child = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"], stdin=subprocess.PIPE
        )
        payload._process = child
        children.append((child, inputs))
        raise ProviderExecutorError

    if boundary == "partial-launch":
        monkeypatch.setattr(receiver.executor, "_start_prepared", fail_partial)
    else:
        monkeypatch.setattr(store, "_seal_qualified_validation", fail_preparation)
    command = json.loads(message.canonical_bytes)
    del command["request"]
    drain = encode_request(command | {"command": "drain"})
    loop = wire.received._loop
    monkeypatch.setattr(
        loop, "dispatch", lambda msg, _peer: decode_reply(_failure(msg, "refused", "HFMNT010"))
    )
    try:
        with _fixture_installed_owners(wire, target, lease, group, monkeypatch):
            receiver.start()
            reason = (
                "ordinary-validation-launch-unverified"
                if boundary in {"partial-launch", "legacy-approval"}
                else "ordinary-validation-not-started"
            )
            _await_reason(receiver, message.operation_id, reason)
            assert not contender(lock)
            assert item.ordinary_helper_fence is not None
            assert group._removed
            if boundary in {"partial-launch", "legacy-approval"}:
                if children:
                    assert children[0][0].poll() is None
                assert exchange(wire.process, drain).phase != "accepted"
                assert item.prelaunch_event is None
                return
            offer = exchange(wire.process, encode_request(command | {"command": "observe"}))
            assert offer.evidence_bytes is not None
            assert json.loads(offer.evidence_bytes)["kind"] == "ordinary-prelaunch-abort-offer"
            wrong = encode_request(command | {"command": "drain", "owner_id": "e" * 32})
            assert exchange(wire.process, wrong).phase != "accepted"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as foreign:
                foreign.settimeout(2)
                foreign.connect(str(loop.endpoint.path))
                try:
                    foreign.sendall(drain)
                    assert not foreign.recv(1)
                except BrokenPipeError, ConnectionResetError:
                    pass
            assert receiver.snapshot(message.operation_id).state == CoordinatorState.AWAITING_ABORT
            if boundary == "changed-registration":
                # Change the real registered SQL-owner lock description after
                # observing the offer. Operation and wire peer still match.
                import fcntl  # noqa: PLC0415

                fcntl.flock(wire.locks._descriptors[1], fcntl.LOCK_UN)
                exchange(wire.process, drain)
                _await_reason(receiver, message.operation_id, "prelaunch-withdrawal-unverified")
                assert item.prelaunch_event is None
                assert not contender(lock)
                return
            # The authenticated controller disconnects before it reads the reply.
            wire.process.stdin.write(b"drop " + base64.b64encode(drain) + b"\n")
            wire.process.stdin.flush()
            assert read_line(wire.process) == "CLOSED"
            # This login-UID fixture admits only its mount helper. Withdrawal
            # cannot acquire its own cohort. The retained journal survives.
            _await_reason(receiver, message.operation_id, "failed-realization-cleanup-held")
            assert item.prelaunch_event is not None
            assert (
                json.loads(item.prelaunch_event.receipt.evidence_bytes)["kind"]
                == "ordinary-validation-not-started"
            )
            events = wire.journal.lookup(message.operation_id).events
            assert events[-1].receipt.message == "ordinary-failed-realization-cleanup-retained"
            assert exchange(wire.process, drain).phase != "accepted"
            assert wire.journal.lookup(message.operation_id).events == events
            assert not contender(lock)
            assert item.stopped_ack is None
    finally:
        for child, inputs in children:
            child.communicate(timeout=5)
            inputs.close()
        preparation = item.ordinary_mount
        if preparation is not None and preparation._manager_reservation._native is not None:
            root = preparation._manager_reservation._native.root
            root.close_many(tuple(root._slots))


@pytest.mark.parametrize("registered_wire", ["ordinary-effect"], indirect=True)
@pytest.mark.parametrize("withdraw_at_sync", [True, False])
def test_first_mount_rechecks_captured_cleanup_approval_after_dispatch_sync(  # noqa: PLR0915 - one real helper and the two fsync dispositions
    owned_parent, cleanup_approval, local_commands, monkeypatch, withdraw_at_sync
):
    wire, _old, target, group, lock, owner, store = owned_parent
    program, path, profile, mount_program, libc = cleanup_approval
    receiver = wire.harness.coordinator
    receiver._failed_realization_program = program
    local_commands[0]("clean")
    original_capacity = store._capacity

    def owned_capacity(additional, *, files=1):
        if files == 3:
            records = [entry.stat(follow_symlinks=False) for entry in store.path.iterdir()]
            assert all(
                row.st_uid == os.getuid() and stat.S_IMODE(row.st_mode) == 0o400 for row in records
            )
            assert len(records) + files <= 128
            assert 0 < additional < 16 * 1024 * 1024
        else:
            original_capacity(additional)

    monkeypatch.setattr(store, "_capacity", owned_capacity)
    finished: Future[None] = Future()

    def issued(item):
        try:
            receiver._state(item, CoordinatorState.CHECKING)
            prep = ProtectedOrdinaryMountPreparation(
                receiver,
                item,
                program=mount_program,
                target=target,
                group=group,
                _key=receiver._context_key,
            )
            assert prep._cleanup_program is program
            prep._reserve_manager(timeout=3)
            execution = _run_child(owner, prep, libc, monkeypatch, simulated="ok")
            assert _await(execution, lambda row: row.prepared or row.failure is not None).prepared
            original_append = receiver.journal.append_native

            def append(receipt, *, expected_sequence):
                event = original_append(receipt, expected_sequence=expected_sequence)
                if withdraw_at_sync:
                    path.rename(path.with_name("withdrawn-program.json"))
                return event

            monkeypatch.setattr(receiver.journal, "append_native", append)
            if withdraw_at_sync:
                with pytest.raises((OSError, ValueError)):
                    execution._dispatch_ordinary_effect()
                assert execution._dispatch_event is not None
                assert not group._gate_released
                assert not execution._effect_possible
                assert group._gate_write >= 0
                assert not contender(lock)
            else:
                execution._dispatch_ordinary_effect()
                assert group._gate_released
                assert execution._effect_possible
            event = wire.journal.lookup(item.message.operation_id).events[-1]
            assert (
                json.loads(event.receipt.evidence_bytes)["cleanup_program_digest"]
                == hashlib.sha256(_raw(profile)).hexdigest()
            )
        except BaseException as error:  # noqa: BLE001 - expose the exact actor failure in the test thread
            finished.set_exception(error)
        else:
            receiver._state(item, CoordinatorState.REQUIRES_MANAGER)
            finished.set_result(None)

    monkeypatch.setattr(receiver, "_begin", issued)
    receiver.start()
    finished.result(timeout=20)
