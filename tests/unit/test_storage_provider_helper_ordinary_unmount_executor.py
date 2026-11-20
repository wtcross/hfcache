"""Real pipe and journal ordering for the ordinary-unmount executor."""

import os
import threading
from types import SimpleNamespace

import pytest

from hfcache.storage_provider_bootstrap import ProviderArchiveLease
from hfcache.storage_provider_broker import CoordinatorState
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_helper_cgroup import (
    HelperCohortScope,
    HelperPhase,
    ProviderHelperCgroup,
)
from hfcache.storage_provider_helper_executor import HelperExecutorError
from hfcache.storage_provider_helper_manifest import FrozenHelperLaunch
from hfcache.storage_provider_helper_ordinary_unmount_executor import (
    ORDINARY_UNMOUNT_POSSIBLE,
    _OrdinaryUnmountExecution,
)
from hfcache.storage_provider_manager_ordinary_drain import _accept_managed_drain

pytest_plugins = ["tests.unit.test_storage_provider_manager_ordinary_drain"]


@pytest.fixture
def owned_native(selected_drain, monkeypatch):
    held, store, _context, _target, _tables = selected_drain
    drain = _accept_managed_drain(held)
    receiver, item = held._receiver, held._item
    group = object.__new__(ProviderHelperCgroup)
    execution = object.__new__(_OrdinaryUnmountExecution)
    launch = object.__new__(FrozenHelperLaunch)
    launch._managed_unmount = drain
    launch._raw = b"immutable owned test launch"
    lease = object.__new__(ProviderArchiveLease)
    held._lease = item.lease = execution._lease = lease
    execution._group, execution._launch, execution._drain = group, launch, drain
    drain._unmount_execution = execution
    group._gate_launch = launch
    process = SimpleNamespace(pid=1991, poll=lambda: None)
    group.scope = HelperCohortScope(
        item.message.controller_id,
        item.message.operation_id,
        item.message.owner_id,
        item.message.request_digest,
        HelperPhase.UNMOUNT_ARCHIVE,
        f"/system.slice/hfcache-storage-provider.service/helper-{item.message.operation_id}"
        "-unmount-archive",
    )
    group._start_ticks = 1006
    monkeypatch.setattr(group, "_leader", process, raising=False)
    monkeypatch.setattr(execution, "_process", process, raising=False)
    monkeypatch.setattr(
        group, "_parent", SimpleNamespace(_active=group, _mutex=threading.RLock()), raising=False
    )
    monkeypatch.setattr(
        execution,
        "_owner",
        SimpleNamespace(_pid=os.getpid(), _mutex=threading.RLock(), _current=execution),
        raising=False,
    )
    execution.message = item.message
    execution._dispatch_event = None
    execution._effect_possible = group._gate_released = False
    execution._prepared, execution._deadline = True, float("inf")
    custody = group._gate_custody = DescriptorCustody(group)
    group._gate_read, group._gate_write = custody.pipe()
    child = os.dup(group._gate_read)
    checks = []

    # Host scope and the actual mounted executor were qualified earlier. In this
    # owned local fault drill substitute those unavailable witnesses only.
    monkeypatch.setattr(execution, "_validate_retained", lambda: None)
    monkeypatch.setattr(
        execution, "_unmount_program", SimpleNamespace(validate=lambda: None), raising=False
    )
    monkeypatch.setattr(execution, "observe", lambda: SimpleNamespace(prepared=True))
    monkeypatch.setattr(launch, "validate_metadata", lambda: None)
    monkeypatch.setattr(group, "attest_privileged", lambda: checks.append("privileged"))
    monkeypatch.setattr(group, "effect_gate_descriptor", lambda: group._gate_read)
    monkeypatch.setattr(drain, "_refresh_before_launch", checks.append)
    try:
        with monkeypatch.context() as actor:
            actor.setattr(receiver, "_thread", threading.current_thread())
            actor.setattr(receiver, "_actor_identity", threading.get_ident())
            yield execution, child, group, store, checks
    finally:
        os.close(child)
        custody.close_many(tuple(custody._slots))


def test_exact_native_possible_event_precedes_actual_h_and_writer_eof(owned_native, monkeypatch):
    execution, child, group, store, checks = owned_native
    actual_write = group._gate_custody.write
    original = execution._drain._event

    def inspect(before, body):
        record = store.lookup(execution.message.operation_id)
        assert record.events[-2:] == (original, execution._dispatch_event)
        assert record.events[-1].receipt.message == ORDINARY_UNMOUNT_POSSIBLE
        assert execution._effect_possible
        assert group._gate_released
        actual_write(before, body)

    monkeypatch.setattr(group._gate_custody, "write", inspect)
    execution._release_effect()
    assert os.read(child, 2) == b"H"
    assert os.read(child, 2) == b""
    assert group in checks
    assert checks.count("privileged") == 2
    assert group._gate_write == group._gate_read == -1
    with pytest.raises(HelperExecutorError):
        execution._release_effect()
    assert len(store.lookup(execution.message.operation_id).events) == 2


def test_stop_after_durable_possible_event_leaves_gate_closed(owned_native, monkeypatch):
    execution, child, group, store, _checks = owned_native
    held = execution._drain._mounted
    journal, item = held._receiver.journal, held._item
    original = journal.append_native

    def stop_after_sync(receipt, *, expected_sequence):
        event = original(receipt, expected_sequence=expected_sequence)
        item.stop_requested = True
        return event

    monkeypatch.setattr(journal, "append_native", stop_after_sync)
    with pytest.raises(HelperExecutorError):
        execution._release_effect()
    assert not execution._effect_possible
    assert not group._gate_released
    assert group._gate_write >= 0
    assert group._gate_read >= 0
    assert len(store.lookup(execution.message.operation_id).events) == 2
    os.set_blocking(child, False)
    with pytest.raises(BlockingIOError):
        os.read(child, 1)


@pytest.mark.parametrize("boundary", ["prepared", "before-dispatch", "after-sync", "gate-check"])
def test_expiry_keeps_original_gate_and_exact_journal_boundary(owned_native, monkeypatch, boundary):
    execution, child, group, store, _ = owned_native
    receiver = execution._drain._mounted._receiver
    item = execution._drain._mounted._item
    item.state = CoordinatorState.ORDINARY_UNMOUNT
    lease, revision = item.lease, item.revision
    initial = store.lookup(item.message.operation_id).events

    def expire():
        execution._deadline = 0

    if boundary == "before-dispatch":
        monkeypatch.setattr(execution._launch, "validate_metadata", expire)
    elif boundary == "after-sync":
        append = receiver.journal.append_native

        def expire_after_sync(*args, **kwargs):
            event = append(*args, **kwargs)
            expire()
            return event

        monkeypatch.setattr(receiver.journal, "append_native", expire_after_sync)
    elif boundary == "gate-check":

        def expire_in_gate_check():
            expire()
            return group._gate_read

        monkeypatch.setattr(group, "effect_gate_descriptor", expire_in_gate_check)

    receiver._observe_prepared_unmount(item, execution, overdue=boundary == "prepared")
    recorded = store.lookup(item.message.operation_id).events
    if boundary in {"prepared", "before-dispatch"}:
        assert execution._dispatch_event is None
        assert recorded == initial
        assert item.state is CoordinatorState.ORDINARY_UNMOUNT
        assert item.reason == "unmount-helper-preparation-overdue"
        receiver._observe_prepared_unmount(item, execution, overdue=True)
        assert item.revision == revision + 1
    else:
        assert execution._dispatch_event is not None
        assert recorded == (*initial, execution._dispatch_event)
        assert item.state is CoordinatorState.UNCERTAIN
        assert item.reason == "unmount-helper-release-overdue"
        with pytest.raises(HelperExecutorError):
            execution._release_effect()
        assert store.lookup(item.message.operation_id).events == recorded
    assert execution._owner._current is execution
    assert item.lease is lease is execution._lease
    assert item.stopped_outcome is None
    assert not execution._effect_possible
    assert not group._gate_released
    assert group._gate_write >= 0
    assert group._gate_read >= 0
    os.set_blocking(child, False)
    with pytest.raises(BlockingIOError):
        os.read(child, 1)
