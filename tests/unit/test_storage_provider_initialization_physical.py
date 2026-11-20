"""Exercise physical custody joins with inert owners and local pipes/descriptors."""

import os
import signal
import subprocess
import sys
import threading
import time
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest

from hfcache import storage_provider_protocol as protocol
from hfcache.storage_mounts import parse_mountinfo
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_helper_executor import HelperExecutorError
from hfcache.storage_provider_initialization_kernel import _InitializationKernelExecution
from hfcache.storage_provider_initialization_kernel_result import (
    InitializationKernelScope,
    MountedKernelRoot,
    encode_prepared,
)
from hfcache.storage_provider_initialization_mounts import RegisteredInitializationMounts
from hfcache.storage_provider_initialization_physical import (
    _InitializationMountReservation,
    _require_disjoint_source,
)
from hfcache.storage_provider_manager import (
    ManagerAdapterError,
    SystemManagerMountAdapter,
    parse_manager_properties,
)
from hfcache.storage_provider_manager_mounted import _PROC_PATHS, _KernelReader, _MountedView
from hfcache.storage_provider_manager_ordinary import (
    _managed_mount,
    _MountedRootCustody,
    _root_fdinfo,
)
from hfcache.storage_provider_manager_ordinary_drain import ManagedTargetDrain, _UnmountGeometry
from tests.unit.test_storage_provider_manager import UNIT, _properties
from tests.unit.test_storage_provider_nfs4_arguments import _body, _operation


@pytest.mark.parametrize("fault", ["none", "stop-after-dispatch", "write-then-raise"])
def test_dispatch_records_once_and_retains_uncertain_delivery(monkeypatch, fault):  # noqa: PLR0915 - exercise one owned native dispatch
    step = cast("Any", _InitializationKernelExecution.__new__(_InitializationKernelExecution))
    group = step._group = SimpleNamespace()
    custody = group._gate_custody = DescriptorCustody(group)
    group._gate_read, group._gate_write = custody.pipe()
    reader = os.dup(group._gate_read)
    events = []
    item = SimpleNamespace(stop_requested=False)
    receiver = SimpleNamespace(_condition=threading.Condition(), _active=item)
    step._graph = SimpleNamespace(
        _receiver=receiver,
        _item=item,
        _before=lambda _: None,
        _record=lambda: SimpleNamespace(events=events),
    )

    def event(_, state):
        events.append(state)
        if fault == "stop-after-dispatch":
            item.stop_requested = True
        return state

    step._graph._event = event
    step._launch = group._gate_launch = SimpleNamespace(validate_metadata=lambda: None)
    step._process = group._leader = object()
    group._gate_aborted = group._gate_released = False
    group._parent = SimpleNamespace(_mutex=threading.RLock())
    group.attest_privileged = lambda: None
    group.effect_gate_descriptor = lambda: group._gate_read
    group._close_gate = lambda: custody.close_many((group._gate_write, group._gate_read))
    step._lease = SimpleNamespace(commit_guard=nullcontext)
    step._owner_current = lambda: None
    step._deadline = time.monotonic() + 5
    step._scope = InitializationKernelScope(
        "mount-control", "0" * 64, "1" * 64, "2" * 64, "3" * 64, 42, "192.0.2.1"
    )
    step._readiness = encode_prepared(step._scope)
    step._result = b""
    step._ready_eof = True
    step._released = step._result_eof = step._release_attempted = step._release_completed = False
    step._program = SimpleNamespace(validate=lambda: None)
    real_write = custody.write

    def write(fd, body):
        real_write(fd, body)
        if fault == "write-then-raise":
            raise OSError

    monkeypatch.setattr(custody, "write", write)
    try:
        if fault == "none":
            step._release()
            assert step._release_completed
            assert os.read(reader, 8) == b"H"
            assert os.read(reader, 8) == b""
        else:
            with pytest.raises((HelperExecutorError, OSError)):
                step._release()
            assert not step._release_completed
            assert group._gate_write in custody._slots
            if fault == "write-then-raise":
                assert os.read(reader, 8) == b"H"
                assert group._gate_released
            else:
                with pytest.raises(BlockingIOError):
                    os.read(reader, 8)
                assert not group._gate_released
        item.stop_requested = False
        with pytest.raises(HelperExecutorError):
            step._release()
        assert events == ["dispatch"]
    finally:
        os.close(reader)
        custody.close_many(tuple(custody._slots))


_ROOT_CHILD = """
import os, sys
fd = os.open(sys.argv[1], os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
print(fd, flush=True)
sys.stdin.buffer.read(1)
"""


def _capture_observations(point, mount_id, substitute):
    underlay, mounted = parse_mountinfo(
        f"1 1 0:1 / / rw - xfs /dev/root rw\n"
        f"{mount_id} 1 0:22 / {point} rw - nfs4 nas.example.test:/test rw\n".encode()
    )
    view = _MountedView(mounted, (mounted, underlay))
    geometry = _UnmountGeometry(str(point), mounted, (underlay,), "192.0.2.1")
    fsid = "nfs4:0000000000000000:0000000000000001"
    properties = {
        "ActiveState": "active",
        "SubState": "mounted",
        "Job": "",
        "ControlPID": "0",
        "ControlGroup": "",
        "Transient": "no",
        "What": mounted.source,
        "Where": str(point),
        "Type": "nfs4",
    }
    first = parse_manager_properties(_properties(**properties), UNIT)
    second = parse_manager_properties(
        _properties(**properties, Description="changed" if substitute == "manager" else ""), UNIT
    )
    # Independent observations have distinct capture times even for identical manager state.
    first = replace(first, observed_at="2026-01-01T00:00:00.000001Z")
    second = replace(second, observed_at="2026-01-01T00:00:00.000002Z")
    return Mock(
        side_effect=[
            (first, view, geometry, fsid),
            (
                second,
                replace(view, lineage=(mounted,)) if substitute == "mount-view" else view,
                replace(geometry, underlay=()) if substitute == "underlay" else geometry,
                "nfs4:0000000000000000:0000000000000002" if substitute == "filesystem" else fsid,
            ),
        ]
    )


@pytest.mark.parametrize(
    "substitute",
    ["none", "mount-id", "root-inode", "manager", "mount-view", "underlay", "filesystem"],
)
def test_capture_requires_returned_root_to_match_actual_original_worker(tmp_path, substitute):
    resource = cast("Any", _InitializationMountReservation.__new__(_InitializationMountReservation))
    step = cast("Any", _InitializationKernelExecution.__new__(_InitializationKernelExecution))
    step._resource = resource
    step.address, step.role = "192.0.2.1", "mount-control"
    resource._graph = SimpleNamespace(_control=resource)
    resource._handle = SimpleNamespace(mountpoint=str(tmp_path))
    resource._root = _MountedRootCustody(resource)
    resource._capture_attempted = False
    resource._native = None
    with subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", _ROOT_CHILD, str(tmp_path)],
        close_fds=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        assert process.stdout is not None
        try:
            number = int(process.stdout.readline())
            fdinfo = _root_fdinfo(f"/proc/{process.pid}", number)
            event = object()
            step.prove_returned = lambda: (process.pid, event)
            actual = MountedKernelRoot(fdinfo.mount_id, fdinfo.inode, 0x1234)
            step._mounted_root = actual
            if substitute == "mount-id":
                step._mounted_root = replace(actual, mount_id=actual.mount_id + 1)
            elif substitute == "root-inode":
                step._mounted_root = replace(actual, inode=actual.inode + 1)
            resource._mounted = _capture_observations(tmp_path, fdinfo.mount_id, substitute)
            if substitute == "none":
                resource.capture(step)
                assert resource._native is not None
                assert resource._native.execution is step
                assert resource._native.inode == actual.inode
                assert resource._native.legacy_filesystem_id == "0x1234"
            else:
                with pytest.raises(ManagerAdapterError):
                    resource.capture(step)
                assert resource._native is None
                with pytest.raises(ManagerAdapterError):
                    resource.capture(step)
            assert resource._root._root >= 0
        finally:
            if resource._root._root >= 0:
                resource._close_attempted = False
                resource.close_root()
            process.kill()
            assert process.wait(timeout=5) == -signal.SIGKILL


def test_post_ack_promotion_needs_original_archive_and_exact_control_retirement():
    resource = cast("Any", _InitializationMountReservation.__new__(_InitializationMountReservation))
    message, ack, proof = object(), object(), SimpleNamespace(acknowledgement=None)
    proof.acknowledgement = ack
    item = SimpleNamespace(message=message, stopped_ack=ack, stopped_ack_proof=proof)
    record = SimpleNamespace(message=message, stopped_ack=proof)
    step = SimpleNamespace(_detached=True)
    resource._graph = RegisteredInitializationMounts.__new__(RegisteredInitializationMounts)
    graph = cast("Any", resource._graph)
    graph._archive = resource
    graph._control = SimpleNamespace(_retired=False)
    graph._receiver, graph._item = object(), item
    graph._ack_attempted = True
    graph._steps = {"mount-created-archive": step}
    resource._native = SimpleNamespace(execution=step)
    resource._target = SimpleNamespace(_closed=True, _owned=[], _uncertain=())
    resource._close_attempted = True
    resource._root = SimpleNamespace(_root=-1, _slots={})
    resource._promoted = None
    resource.owned = lambda: None
    with pytest.raises(ManagerAdapterError):
        resource.promote(graph._receiver, item, record)
    graph.control._retired = True
    with pytest.raises(ManagerAdapterError):
        resource.promote(
            graph._receiver, item, SimpleNamespace(message=message, stopped_ack=object())
        )
    resource.promote(graph._receiver, item, record)
    assert resource.was_promoted(item)
    assert not resource.was_promoted(SimpleNamespace(stopped_ack=ack))
    with pytest.raises(ManagerAdapterError):
        resource.promote(graph._receiver, item, record)


@pytest.mark.parametrize(
    ("owners", "legacy", "expected"),
    [
        ((), None, "nfs4:0000000000000000:0000000000000001"),
        (("0x4321",), "0x1234", "0x1234"),
        (("0x00001234",), "0x1234", None),
        (("0x00001234",), None, None),
        (("nfs4:0000000000000000:0000000000000001",), "0x1234", None),
        (("0x4321", "nfs4:0000000000000000:0000000000000002"), "0x1234", None),
    ],
)
def test_physical_return_uses_selected_inventory_identity_scheme(owners, legacy, expected):
    graph = cast("Any", RegisteredInitializationMounts.__new__(RegisteredInitializationMounts))
    graph._item = SimpleNamespace(
        inventory=tuple(SimpleNamespace(filesystem_id=row) for row in owners)
    )
    root = SimpleNamespace(
        filesystem_id="nfs4:0000000000000000:0000000000000001", legacy_filesystem_id=legacy
    )
    if expected is None:
        with pytest.raises(ValueError, match="registered-initialization-mount-custody-unproved"):
            graph._inventory_filesystem(root)
    else:
        assert graph._inventory_filesystem(root) == expected


@pytest.mark.parametrize("changed", [False, True])
def test_exact_post_ack_transfer_preserves_reservations_if_final_geometry_changes(changed):
    graph = cast("Any", RegisteredInitializationMounts.__new__(RegisteredInitializationMounts))
    events = []
    ack = object()
    proof = SimpleNamespace(acknowledgement=ack, report=b"acknowledged outcome")
    graph._item = SimpleNamespace(
        stopped_outcome=proof.report, stopped_ack_proof=proof, stopped_ack=ack
    )
    graph._receiver = object()
    graph._ack_attempted = False
    record = SimpleNamespace(stopped_ack=proof)
    graph._record = lambda: record
    graph.require_stopped = lambda: events.append("stopped")

    def resource(area):
        return SimpleNamespace(
            _adapter=SimpleNamespace(_lock=threading.RLock()),
            _target=SimpleNamespace(close=lambda: events.append("close-" + area)),
        )

    graph._lease = SimpleNamespace(commit_guard=nullcontext)
    control, archive = (resource(area) for area in ("control", "archive"))
    graph._control, graph._archive = control, archive
    graph._refused_release = None
    original = object()

    def observed(*, root):
        assert not root
        return nullcontext(original)

    def absent(*, successor):
        assert successor is original
        events.append("absent")
        if changed and "close-control" in events:
            reason = "mount-binding-unproved"
            raise ManagerAdapterError(reason)

    control.absent = absent
    control.retire = lambda: events.append("release-control")
    archive.mounted = observed
    archive.close_root = lambda: events.append("close-root")

    def promote(receiver, item, registered):
        assert receiver is graph._receiver
        assert item is graph._item
        assert registered is record
        events.append("promote")

    archive.promote = promote
    if changed:
        with pytest.raises(ManagerAdapterError):
            graph.retire_after_ack()
        assert "release-control" not in events
        assert "promote" not in events
        with pytest.raises(ValueError, match="registered-initialization-mount-custody-unproved"):
            graph.retire_after_ack()
    else:
        graph.retire_after_ack()
        assert events == [
            "stopped",
            "close-root",
            "absent",
            "close-archive",
            "close-control",
            "absent",
            "release-control",
            "promote",
        ]


@pytest.mark.parametrize("action", ["validate", "unmount"])
def test_next_managed_use_consumes_only_the_acknowledged_initialized_predecessor(action):
    initialized = _body(action="initialize")
    created = _operation(initialized)
    assert created.message.request is not None
    previous = SimpleNamespace(message=created.message, stopped_ack=object())
    body = initialized | {"action": action}
    del body["initialize_confirmation"]
    requested = _operation(body)
    trusted = protocol.TrustedProviderScope(
        created.message.controller_id,
        "/owned",
        created.message.controller_id,
        (
            (
                created.message.request.provider_policy_version,
                created.message.request.provider_policy_digest,
            ),
        ),
    )
    adapter = cast("Any", SystemManagerMountAdapter.__new__(SystemManagerMountAdapter))
    adapter._lock = threading.RLock()
    adapter._scope = SimpleNamespace(purpose="archive", protocol=protocol, provider_scope=trusted)
    _, original = adapter._operation(created)
    item = SimpleNamespace(
        message=requested.message, original=None, stop_requested=False, execution=None
    )
    receiver = SimpleNamespace(
        archive_manager=adapter,
        _condition=threading.Condition(),
        _active=item,
        bootstrap=SimpleNamespace(
            authorize=lambda msg: protocol.authorize_provider_message(msg, trusted)
        ),
        executor=SimpleNamespace(_current=None, parent=SimpleNamespace(_active=None)),
        _ordinary_runtime=(SimpleNamespace(_current=None), object()),
    )
    target = SimpleNamespace(
        _closed=True, _owned={}, _uncertain=(), _base_fd=-1, _target_fd=-1, _loan_active=False
    )
    group = SimpleNamespace(_fenced=True, _removed=True)
    execution = SimpleNamespace(
        message=created.message, _group=group, _detached=True, _result_eof=True, address="192.0.2.1"
    )
    resource = cast("Any", _InitializationMountReservation.__new__(_InitializationMountReservation))
    resource.owned = lambda: None
    resource._handle, resource._target, resource._target_facts = original, target, object()
    graph = cast("Any", RegisteredInitializationMounts.__new__(RegisteredInitializationMounts))
    graph._archive, graph._receiver, graph._item = resource, receiver, previous
    resource._graph = graph
    native = SimpleNamespace(execution=execution)
    resource._native = native
    resource._promoted = None
    adapter._retained = {original.unit: SimpleNamespace(ordinary_reservation=resource)}
    with pytest.raises(ManagerAdapterError):
        _managed_mount(cast("Any", receiver), cast("Any", item))
    resource._promoted = SimpleNamespace(
        stopped_ack=SimpleNamespace(acknowledgement=previous.stopped_ack)
    )
    assert _managed_mount(cast("Any", receiver), cast("Any", item)) is resource
    held = item.managed_mount = SimpleNamespace(
        _reservation=resource, _receiver=receiver, _item=item
    )
    drain = cast("Any", ManagedTargetDrain.__new__(ManagedTargetDrain))
    drain._mounted, drain._unmount_execution = held, None
    drain._require_idle(native)
    group._removed = False
    with pytest.raises(ManagerAdapterError, match="manager-not-drained"):
        drain._require_idle(native)


@pytest.mark.parametrize("view", _PROC_PATHS)
@pytest.mark.parametrize(
    ("filesystem", "source", "overlap"),
    [
        ("nfs4", "nas.example.test:/archive-test-1/readonly", True),
        ("nfs4", "nas.example.test:/archive-test-1", True),
        ("nfs", "nas.example.test:/", True),
        ("nfs4", "nas.example.test:/archive-test-11", False),
        ("nfs4", "nas.example.test:/archive-test-2/owned", False),
        ("nfs4", "other.example.test:/archive-test-1/owned", False),
        ("fuse", "nas.example.test:/archive-test-1/owned", False),
    ],
)
def test_prospective_control_checks_source_aliases_in_both_views(
    monkeypatch, view, filesystem, source, overlap
):
    operation = _operation(_body(action="initialize"), control=True)
    root = b"1 1 0:1 / / rw - xfs /dev/root rw\n"
    other = f"850 1 0:70 / /reader ro - {filesystem} {source} ro\n".encode()
    tables = {
        path: parse_mountinfo(root + (other if path == view else b"")) for path in _PROC_PATHS
    }
    monkeypatch.setattr(_KernelReader, "_table", lambda _reader, path: tables[path])
    adapter = object.__new__(SystemManagerMountAdapter)
    if overlap:
        with pytest.raises(ManagerAdapterError, match="kernel-mounted"):
            _require_disjoint_source(adapter, operation)
    else:
        _require_disjoint_source(adapter, operation)


def test_new_source_conflict_between_preparation_and_dispatch_rechecks_both_views(monkeypatch):
    def table(_reader, path):
        rows = b"1 1 0:1 / / rw - xfs /dev/root rw\n"
        if visible and path == _PROC_PATHS[-1]:
            rows += b"850 1 0:70 / /reader ro - nfs4 nas.example.test:/archive-test-1/readonly ro\n"
        return parse_mountinfo(rows)

    monkeypatch.setattr(_KernelReader, "_table", table)
    operation = _operation(_body(action="initialize"), control=True)
    graph = object.__new__(RegisteredInitializationMounts)
    graph._prepared = True
    graph._item, graph._archive, graph._control = Mock(stop_requested=False), Mock(), Mock()
    graph._programs = Mock()
    step = object.__new__(_InitializationKernelExecution)
    step._dispatch, step._predecessors, step._claim = None, (), {}
    step.role, step._program = "mount-control", graph._programs.for_role.return_value
    graph._steps = {step.role: step}
    resource = step._resource = object.__new__(_InitializationMountReservation)
    resource._adapter, resource._operation = object.__new__(SystemManagerMountAdapter), operation
    resource._target = Mock()
    resource._target_facts = resource._target.validate_before_effect.return_value
    monkeypatch.setattr(graph, "_scope", lambda: None)
    monkeypatch.setattr(graph, "_record", lambda: SimpleNamespace(events=()))
    monkeypatch.setattr(graph, "_claim", lambda _step: {})
    visible = False
    graph._before(step)
    visible = True
    with pytest.raises(ManagerAdapterError, match="kernel-mounted"):
        graph._before(step)
    assert step._dispatch is None
    step._program.validate.assert_called_once_with()
