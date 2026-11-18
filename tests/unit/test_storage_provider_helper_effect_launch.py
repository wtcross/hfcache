"""Actual local wire, archive OFD, journal and child-gate preparation checks."""

import os
import subprocess
import sys
import threading
from concurrent.futures import Future
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from hfcache import storage_provider_archive_lease_custody as lease_custody
from hfcache import storage_provider_protocol as protocol
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_broker import CoordinatorState
from hfcache.storage_provider_cgroup import (
    ProtectedProviderCgroupParent,
    ProviderCgroupError,
    _KernelParentOwner,
)
from hfcache.storage_provider_helper_cgroup import HelperPhase, ProviderHelperCgroup
from hfcache.storage_provider_helper_effect_launch import (
    OrdinaryMountPreparationError,
    ProtectedOrdinaryMountPreparation,
)
from hfcache.storage_provider_helper_effect_program import ProtectedHelperEffectProgram
from hfcache.storage_provider_helper_effect_stage import (
    ORDINARY_EFFECT_HELPERS,
    ORDINARY_EFFECT_STAGE,
)
from hfcache.storage_provider_helper_target import ProtectedHelperMountTarget
from hfcache.storage_provider_manager import (
    ProtectedManagerScope,
    SystemManagerMountAdapter,
    _RetainedUnit,
)
from hfcache.storage_provider_protocol import TrustedProviderScope
from tests.unit.test_storage_provider_archive_lease_custody import contender
from tests.unit.test_storage_provider_helper_effect_program import _SOURCES, _profile, _raw
from tests.unit.test_storage_provider_received_broker import read_line
from tests.unit.test_storage_provider_transport import reply

if TYPE_CHECKING:
    from hfcache.storage_provider_helper_effect_launch import OrdinaryMountPreparationLoan

pytest_plugins = [
    "tests.unit.test_storage_provider_helper_program",
    "tests.unit.test_storage_provider_helper_target",
    "tests.unit.test_storage_provider_registered_execution",
]


def _program(directory, bootstrap):
    directory.mkdir(mode=0o700)
    for name in (ORDINARY_EFFECT_STAGE, *(role + ".py" for role in ORDINARY_EFFECT_HELPERS)):
        target = directory / name
        target.write_bytes((_SOURCES / name).read_bytes())
        target.chmod(0o400)
    body = _profile(directory)
    body.update(
        controller_id=bootstrap.settings.scope.controller_id,
        selection_digest=bootstrap.settings.selection_digest,
        profile=bootstrap.settings.profile,
    )
    config = directory / "ordinary-effect-program.json"
    config.write_bytes(_raw(body))
    config.chmod(0o400)
    return ProtectedHelperEffectProgram(bootstrap, config)


def _install_fixture_actor_join(receiver, monkeypatch):
    """Join this fixture's polling thread while its held operation and OFD are intact."""
    stopping = threading.Event()
    poll, run = receiver._condition.wait, receiver._run

    class FixturePollingEndedError(Exception):
        pass

    def wait(timeout=None):
        # This condition wait is the idle boundary after _tick has returned.
        # Its enclosing condition lock also serializes the teardown notification.
        if threading.current_thread() is receiver._thread and stopping.is_set():
            raise FixturePollingEndedError
        result = poll(timeout)
        if threading.current_thread() is receiver._thread and stopping.is_set():
            raise FixturePollingEndedError
        return result

    def run_until_teardown():
        with suppress(FixturePollingEndedError):
            run()

    def join():
        with receiver._condition:
            stopping.set()
            receiver._condition.notify_all()
            thread = receiver._thread
        if thread is not None and thread.ident is not None:
            thread.join(timeout=10)
            assert not thread.is_alive()

    monkeypatch.setattr(receiver._condition, "wait", wait)
    monkeypatch.setattr(receiver, "_run", run_until_teardown)
    return join


@pytest.fixture
def ordinary_preparation(  # noqa: PLR0913 - combine independent protected role fixtures
    *, registered_wire, local_bootstrap, owned_inputs, owned, monkeypatch, tmp_path
):
    # The existing readonly-source and target fixtures substitute installed
    # Root UID/namespace checks. They never perform a mount or manager operation.
    assert owned_inputs
    w = registered_wire
    received = w.received
    original_fixture, archive_lock = local_bootstrap
    bootstrap = w.harness.bootstrap
    receiver = w.harness.coordinator
    w.join_fixture_actor = _install_fixture_actor_join(receiver, monkeypatch)
    message, request = received.message, received.message.request
    assert request is not None
    assert Path(request.managed_mount_base) == owned.base
    original = next(owner for owner in received.context.owners if owner.original)
    scope = TrustedProviderScope(
        message.controller_id,
        str(tmp_path / "existing-original"),
        original.archive_id,
        ((request.provider_policy_version, request.provider_policy_digest),),
    )
    bootstrap.settings = replace(
        original_fixture.settings,
        scope=scope,
        boot_id=received.boot_id,
        selection_digest=received.selection_digest,
    )
    bootstrap._file = original_fixture._file
    monkeypatch.setattr(
        bootstrap, "authorize", ProtectedProviderBootstrap.authorize.__get__(bootstrap)
    )
    monkeypatch.setattr(
        lease_custody._OriginalArchiveLeaseCustody,
        "_require_policy",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(w.issuer, "require_registration_peer", lambda *_args: None)
    manager = SystemManagerMountAdapter(
        ProtectedManagerScope(protocol, scope, "native"), bootstrap=bootstrap
    )
    receiver.archive_manager = manager

    def forbidden(*_args, **_kwargs):
        pytest.fail("ordinary source preparation attempted a manager command")

    monkeypatch.setattr(manager, "_run", forbidden)
    program = _program(tmp_path / "effect-source", bootstrap)
    context = ProtectedProviderBootstrap.mutation_lock(bootstrap)
    with context as lease:
        item = receiver._ledger.work[message.operation_id]
        item.lease, item.lease_context = lease, context
        target = ProtectedHelperMountTarget(bootstrap, message, HelperPhase.MOUNT_ARCHIVE, lease)
        parent = object.__new__(ProtectedProviderCgroupParent)
        parent.bootstrap, parent._pid = bootstrap, os.getpid()
        parent.path = tmp_path / "hfcache-storage-provider.service"
        parent._kernel = _KernelParentOwner(parent.path, (1, 1), ())
        receiver.executor.parent = parent
        group = ProviderHelperCgroup(
            parent,
            message,
            HelperPhase.MOUNT_ARCHIVE,
            "helper-" + message.operation_id + "-mount-archive",
            lease,
        )
        parent._active = group
        # Actual pipe and archive OFD. The kernel cgroup is not delegated to
        # this local test user, so current cgroup validation is substituted.
        monkeypatch.setattr(group, "validate", lambda: None)
        try:
            with lease.borrow_descriptor(bootstrap=bootstrap) as holder:
                group._pin = os.dup(holder)
            group._prepare_effect_gate()
            yield w, program, target, group, manager, archive_lock
        finally:
            w.join_fixture_actor()
            if not group._gate_released:
                group.abort_effect()
            if group._pin >= 0:
                os.close(group._pin)
            target.close()
    lease._require_known_close()


@pytest.mark.parametrize("registered_wire", ["ordinary-effect"], indirect=True)
def test_fixture_joins_polling_actor_before_closing_its_owned_lease(
    ordinary_preparation, monkeypatch
):
    wire, _program, _target, _group, _manager, path = ordinary_preparation
    receiver = wire.harness.coordinator
    item = receiver._ledger.work[wire.received.message.operation_id]
    lease = item.lease
    assert lease is not None
    entered, leave, requested = threading.Event(), threading.Event(), threading.Event()

    def inspect(_item):
        with lease.borrow_descriptor(bootstrap=receiver.bootstrap):
            entered.set()
            assert leave.wait(timeout=10)

    notify = receiver._condition.notify_all

    def wake():
        if threading.current_thread() is teardown:
            requested.set()
        notify()

    teardown = threading.Thread(target=wire.join_fixture_actor)
    monkeypatch.setattr(receiver, "_begin", inspect)
    monkeypatch.setattr(receiver._condition, "notify_all", wake)
    receiver.start()
    try:
        assert entered.wait(timeout=5)
        teardown.start()
        assert requested.wait(timeout=5)
        assert teardown.is_alive()
        assert not contender(path)
    finally:
        leave.set()
        if teardown.ident is not None:
            teardown.join(timeout=10)
    assert not teardown.is_alive()
    assert receiver._thread is not None
    assert not receiver._thread.is_alive()
    assert receiver._active is item
    assert item.lease is lease
    assert not contender(path)


_LOCAL_WAIT = """
import fcntl, os, stat, sys
reader, pin = map(int, sys.argv[1:])
assert stat.S_ISFIFO(os.fstat(reader).st_mode)
assert fcntl.fcntl(reader, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
with open(f"/proc/self/fdinfo/{pin}", "rb") as info:
    assert b"FLOCK" in info.read()
print("WAIT", flush=True)
assert os.read(reader, 1) == b""
"""


def _verify_blocked_local_child(loan: OrdinaryMountPreparationLoan):
    # The real ordinary entry is inert. The owned local child only witnesses
    # the inherited FIFO reader and original OFD, then waits for abort EOF.
    refused = subprocess.run(
        loan.argv, pass_fds=loan.pass_fds, check=False, capture_output=True, timeout=5
    )
    assert refused.returncode == 70
    assert refused.stdout == refused.stderr == b""
    child = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            _LOCAL_WAIT,
            str(loan.effect_reader),
            str(loan.pin),
        ],
        pass_fds=loan.pass_fds,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert read_line(child) == "WAIT"
        assert child.poll() is None
    except BaseException:
        child.kill()
        child.wait(timeout=5)
        assert child.stdout is not None
        assert child.stderr is not None
        child.stdout.close()
        child.stderr.close()
        raise
    else:
        return child


def _exercise_prepared_child(preparation, wire, target, group, lock):
    child = None
    try:
        with preparation.borrow() as loan:
            assert loan.intake_bytes == wire.received.intake.canonical_bytes
            assert (
                loan.admission_digest
                == wire.journal.lookup(wire.received.message.operation_id).digest
            )
            assert loan.effect_reader == group._gate_read
            assert group._gate_custody is not None
            assert group._gate_write not in loan.pass_fds
            assert group._gate_custody._anchors[group._gate_write] not in loan.pass_fds
            assert loan.target.facts.mountpoint == target.operation.mountpoint
            child = _verify_blocked_local_child(loan)
            assert not contender(lock)
        with pytest.raises(OrdinaryMountPreparationError), preparation.borrow():
            pytest.fail("same active work borrowed the gate twice")
        with pytest.raises(ProviderCgroupError, match="provider-helper-program-unavailable"):
            group.release_effect()
        group.abort_effect()
        assert child.wait(timeout=5) == 0
    finally:
        if child is not None:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            assert child.stdout is not None
            assert child.stderr is not None
            child.stdout.close()
            child.stderr.close()


@pytest.mark.parametrize("registered_wire", ["ordinary-mount"], indirect=True)
@pytest.mark.parametrize("boundary", ["clean", "manager", "stop", "journal", "pin"])
def test_ordinary_actor_reserves_exact_gated_inputs(ordinary_preparation, monkeypatch, boundary):  # noqa: PLR0915 - same selected actor and separate refusal boundaries
    w, program, target, group, manager, lock = ordinary_preparation
    receiver, message = w.harness.coordinator, w.received.message
    finished: Future[None] = Future()

    def borrow(item):
        receiver._state(item, CoordinatorState.CHECKING)
        if boundary == "manager":
            _, handle = manager._operation(target.operation)
            manager._retained[handle.unit] = _RetainedUnit(handle)
            with pytest.raises(OrdinaryMountPreparationError):
                ProtectedOrdinaryMountPreparation(
                    receiver,
                    item,
                    program=program,
                    target=target,
                    group=group,
                    _key=receiver._context_key,
                )
            assert item.ordinary_mount is not None
            assert item.ordinary_mount._inputs is None
            assert group._gate_launch is None
            return

        preparation = ProtectedOrdinaryMountPreparation(
            receiver, item, program=program, target=target, group=group, _key=receiver._context_key
        )
        if boundary == "pin":
            inherited = group._pin
            reopened = os.open(lock, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                assert os.fstat(reopened) == os.fstat(inherited)
                group._pin = reopened
                with pytest.raises(OrdinaryMountPreparationError), preparation.borrow():
                    pytest.fail("same-inode reopen supplied the original OFD")
                assert group._gate_launch is None
            finally:
                group._pin = inherited
                os.close(reopened)
            return
        if boundary in {"stop", "journal"}:

            def interruption():
                if boundary == "stop":
                    receiver.request_stop(item.message.operation_id)
                else:
                    w.journal.append_native(reply(message), expected_sequence=0)

            with pytest.raises(OrdinaryMountPreparationError), preparation.borrow():
                interruption()
            assert group._gate_launch is preparation
            assert group._leader is None
            return

        _exercise_prepared_child(preparation, w, target, group, lock)

    def act(item):
        try:
            borrow(item)
        except BaseException as error:  # noqa: BLE001 - propagate assertions from the actual actor
            finished.set_exception(error)
        else:
            receiver._state(item, CoordinatorState.REQUIRES_MANAGER)
            finished.set_result(None)

    monkeypatch.setattr(receiver, "_begin", act)
    receiver.start()
    finished.result(timeout=10)
    assert receiver.snapshot(message.operation_id).state is CoordinatorState.REQUIRES_MANAGER
    assert receiver._active is not None
    assert receiver._active.ordinary_mount is not None
    assert not group._gate_released
    assert not contender(lock)
