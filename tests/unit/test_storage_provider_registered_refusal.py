"""A real local creator receipt, kernel flock, pipe EOF and pidfd under unit role doubles."""

import fcntl
import hashlib
import json
import os
import select
import signal
import subprocess
import sys
import threading
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease
from hfcache.storage_provider_broker import (
    ProtectedProviderCoordinator,
    ProviderCoordinatorError,
    QualifiedProviderExecutionContext,
    _Work,
    provider_workflow,
)
from hfcache.storage_provider_cgroup import (
    PayloadCohortFence,
    PayloadCohortScope,
    ProtectedProviderCgroupParent,
    ProviderPayloadCgroup,
    _KernelParentOwner,
)
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_executor import ProtectedProviderExecutor, ProviderPayloadExecution
from hfcache.storage_provider_existing_child_stopped import existing_child_retained_evidence
from hfcache.storage_provider_helper_cgroup import HelperCohortFence
from hfcache.storage_provider_initialization_mounts import PhysicalRefusedControlRelease
from hfcache.storage_provider_initialization_refusal import bind_existing_child
from hfcache.storage_provider_inventory_codec import canonical
from hfcache.storage_provider_journal import JournalEvent
from hfcache.storage_provider_manifest import ProtectedProviderManifestStore
from hfcache.storage_provider_protocol import decode_reply
from hfcache.storage_provider_registered_initialization import RegisteredInitialization
from hfcache.storage_provider_registered_refusal import RegisteredInitializationRefusal, _native
from hfcache.storage_provider_stopped_ack import stopped_result_columns
from hfcache.storage_provider_stopped_outcome import (
    ProviderStoppedOutcomeError,
    decode_stopped_outcome,
)
from tests.unit.test_storage_provider_context_sidecar import fixture_inputs
from tests.unit.test_storage_provider_existing_child_stopped import _creator, _role
from tests.unit.test_storage_provider_initialization_refusal import _receipt
from tests.unit.test_storage_provider_stopped_outcome import initialized_report

pytest_plugins = ["tests.unit.test_storage_provider_initialization_refusal"]


@pytest.mark.parametrize("fault", [None, "missing-eof", "wrong-mount", "other-child"])
def test_joined_creator_retains_original_flock_and_running_receipt(registered, monkeypatch, fault):  # noqa: PLR0915 - explicit real process/FD custody and substituted mounted role
    _, root, inputs, guard, _ = registered
    leaf = root / "owned/child"
    leaf.write_bytes(b"pre-existing")
    original = leaf.stat()
    receipt = _receipt(registered)
    message = inputs.message
    assert receipt.evidence_bytes is not None
    facts = bind_existing_child(message, receipt.evidence_bytes)
    raw = receipt.canonical_bytes
    packet = len(raw).to_bytes(4, "big") + raw
    # Production attests this scope on the actual confined creator. Here the
    # local worker supplied the real inspected leaf and this child supplies
    # only an independent process join, inherited OFD and the three pipe EOFs.
    lock = guard._descriptors[1]
    with subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            "import os,sys; os.fstat(int(sys.argv[1])); os.write(1,sys.stdin.buffer.read())",
            str(lock),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        pass_fds=(lock,),
    ) as process:
        pidfd = os.pidfd_open(process.pid)
        try:
            data, errors = process.communicate(packet, timeout=5)
            poll = select.poll()
            poll.register(pidfd, select.POLLIN)
            assert poll.poll(0)
            assert process.returncode == 0
            assert not errors
        finally:
            os.close(pidfd)
    actual = decode_reply(data)
    store = object.__new__(ProtectedProviderManifestStore)
    store._mutex = threading.RLock()
    monkeypatch.setattr(store, "require_known", lambda: None)
    parent = object.__new__(ProtectedProviderCgroupParent)
    parent._kernel = _KernelParentOwner(root, (0, 0), ())
    owner = object.__new__(ProtectedProviderExecutor)
    owner._pid, owner._mutex, owner.store, owner.parent = (
        os.getpid(),
        threading.RLock(),
        store,
        parent,
    )
    lease = object.__new__(ProviderArchiveLease)
    monkeypatch.setattr(lease, "retained_metadata_guard", nullcontext)
    monkeypatch.setattr(lease, "validate_retained", guard.validate)
    execution = ProviderPayloadExecution(owner, message, lease, -1, 30, phase="initialize-parent")
    execution._pin = execution._custody.dup(lock)
    owner._current = execution
    group = object.__new__(ProviderPayloadCgroup)
    group._gate_custody = DescriptorCustody(group)
    group._parent, group._lease, group._leader = parent, lease, process
    group._token = object()
    group._fenced = group._gate_released = group._confined = True
    group.scope = PayloadCohortScope(
        message.controller_id,
        message.operation_id,
        message.owner_id,
        message.request_digest,
        "initialize-parent",
        "/unit/creator",
    )
    execution._process, execution._group = process, group
    execution._fence = PayloadCohortFence(group, group._token)
    execution._errors_eof = execution._ready_eof = True
    execution._output_eof = fault != "missing-eof"
    execution._prepared_inputs = execution._manifest = Mock()
    execution._receipt, execution._output, execution._released = actual, bytearray(data), True
    journal = Mock()
    prior = SimpleNamespace(
        receipt=SimpleNamespace(message="initialization-mount-control-returned")
    )
    record = SimpleNamespace(message=message, events=[prior], incomplete=False)
    journal.lookup.return_value = record

    def append(value, *, expected_sequence):
        assert expected_sequence == len(record.events)
        event = SimpleNamespace(receipt=value, sequence=len(record.events) + 1)
        record.events.append(event)
        return event

    journal.append_native.side_effect = append
    coordinator = object.__new__(ProtectedProviderCoordinator)
    coordinator.executor, coordinator.journal = owner, journal
    coordinator.bootstrap = object.__new__(ProtectedProviderBootstrap)
    coordinator._context_key = object()
    monkeypatch.setattr(coordinator, "_current_journal", lambda _: record)
    actor = object.__new__(RegisteredInitialization)
    actor._coordinator, actor._lease = coordinator, lease
    actor._creator = actor._initializer = actor._grant = None
    actor._item = _Work(message, (), None, 0, provider_workflow(message))
    actor._item.execution = execution
    actor._item.qualification = object.__new__(QualifiedProviderExecutionContext)
    monkeypatch.setattr(actor, "_require_current", guard.validate)
    monkeypatch.setattr(actor, "require_group", Mock())
    if fault == "other-child":
        group._leader = None
    refusal = actor._refusal = RegisteredInitializationRefusal.__new__(
        RegisteredInitializationRefusal
    )
    contender = os.open(f"/proc/self/fd/{lock}", os.O_RDONLY | os.O_CLOEXEC)
    try:
        if fault:
            with pytest.raises(ProviderCoordinatorError):
                refusal.__init__(
                    actor,
                    execution,
                    key=coordinator._context_key,
                    mount_id=facts.host_mount_id + (fault == "wrong-mount"),
                )
            assert owner._current is execution
            journal.append_native.assert_not_called()
        else:
            refusal.__init__(
                actor, execution, key=coordinator._context_key, mount_id=facts.host_mount_id
            )
            refusal.validate()
            assert execution._detached
            assert owner._current is None
            assert refusal.event is not None
            assert refusal.event.receipt.phase == "running"
            assert refusal.event.receipt.message == "initialization-existing-child-retained"
            assert refusal.receipt == actual
            assert refusal.sequence == 2
            with pytest.raises(ProviderCoordinatorError):
                refusal.retire_inputs()
            record.events.pop()
            with pytest.raises(ProviderCoordinatorError):
                refusal.validate()
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert leaf.stat() == original
    finally:
        os.close(contender)
        if not execution._detached:
            execution._custody.close(execution._pin)


def _joined_creator_execution(message, group):
    creator = Mock(spec=subprocess.Popen, pid=3002, returncode=0)
    execution = object.__new__(ProviderPayloadExecution)
    execution._process = creator
    creator_group = execution._group = object.__new__(ProviderPayloadCgroup)
    creator_group._leader, creator_group._start_ticks = creator, 200
    creator_group.scope = PayloadCohortScope(
        message.controller_id,
        message.operation_id,
        message.owner_id,
        message.request_digest,
        "initialize-parent",
        group + f"payload-{message.operation_id}-initialize-parent",
    )
    return execution


def _terminal_item(owner, release, state, append, monkeypatch):
    message = owner.message
    item = _Work(message, (), None, 0, provider_workflow(message))
    actor = owner._actor = object.__new__(RegisteredInitialization)
    actor._mounts, actor._refused_release, actor._item = release._graph, release, item
    monkeypatch.setattr(actor, "_require_helper_groups", Mock())
    actor._coordinator = object.__new__(ProtectedProviderCoordinator)
    monkeypatch.setattr(actor._coordinator, "_current_journal", lambda _item, **_kw: state)
    actor._coordinator.journal = Mock()
    actor._coordinator.journal.append_native.side_effect = append
    return item


@pytest.mark.parametrize(
    "unit", ["hfcache-storage-provider", "hfcache-storage-provider-test-abcdef012345"]
)
@pytest.mark.parametrize("wrong_peer", [False, True])
def test_terminal_owner_joins_all_six_events_before_offering_sql(unit, wrong_peer, monkeypatch):
    """Both cold manager observations and process triples are local test doubles."""
    _, context, message, _ = initialized_report()
    _, peer, _, _ = fixture_inputs()
    base = "/system.slice/" + unit + ".service"
    parts = json.loads(peer)
    parts["cgroup"] = (
        "/system.slice/hfcache-api-test-fedcba987654.service"
        if wrong_peer
        else base.replace("hfcache-storage-provider", "hfcache-api")
    )
    group = base + "/"
    state = SimpleNamespace(
        boot_id="b661571b-12e5-4617-8306-abca3490cccb",
        digest="3" * 64,
        process_id=os.getpid(),
        events=[],
        context=SimpleNamespace(context=context, peer_binding=canonical(parts)),
    )

    def append(native, *, expected_sequence):
        assert expected_sequence == len(state.events)
        sequence = len(state.events) + 1
        event = JournalEvent(sequence, hashlib.sha256(native.canonical_bytes).hexdigest(), native)
        state.events.append(event)
        return event

    def role(name, claim, original, previous=None):
        return append(
            _role(
                message,
                name,
                admission=state.digest,
                claim=claim,
                original=original,
                previous=previous,
            ),
            expected_sequence=len(state.events),
        )

    claim = {"admission_digest": state.digest}
    first = role("mount-control", claim, 8)
    second = role("mount-control", claim, 8, first.digest)
    owner = object.__new__(RegisteredInitializationRefusal)
    owner.message = message
    owner.facts, owner.receipt = _creator(message)
    owner.event = append(
        _native(message, existing_child_retained_evidence(owner.receipt), terminal=False),
        expected_sequence=2,
    )
    cleanup = {"mounted_event_digest": second.digest, "creator_event_digest": owner.event.digest}
    fourth = role("unmount-control", cleanup, 71)
    fifth = role("unmount-control", cleanup, 71, fourth.digest)
    helper = SimpleNamespace(pid=3003, returncode=-signal.SIGKILL)
    owner._execution = _joined_creator_execution(message, group)
    release = object.__new__(PhysicalRefusedControlRelease)
    release.creator, release.mount_id = owner, 71
    release.unmount_fence = object.__new__(HelperCohortFence)
    release.mount_dispatch_event, release.mount_return_event = first, second
    release.unmount_dispatch_event, release.unmount_return_event = fourth, fifth
    physical = release._graph = Mock()
    physical._joined.return_value = SimpleNamespace(
        _process=helper,
        _group=SimpleNamespace(
            _leader=helper,
            _start_ticks=201,
            scope=SimpleNamespace(cgroup=group + f"helper-{message.operation_id}-unmount-control"),
        ),
        _fence=release.unmount_fence,
        _result_eof=True,
        _release_completed=True,
    )
    monkeypatch.setattr(owner, "validate", Mock())
    monkeypatch.setattr(release, "validate", Mock())
    item = _terminal_item(owner, release, state, append, monkeypatch)
    if wrong_peer:
        with pytest.raises(ProviderStoppedOutcomeError):
            owner.stopped(release)
        assert item.stopped_outcome is None
        return
    terminal, raw = owner.stopped(release)
    outcome = decode_stopped_outcome(raw, context=context, message=message)
    assert terminal == state.events[5].receipt
    assert owner.receipt != terminal
    assert stopped_result_columns(outcome)[-2:] == (
        "HFMNT014",
        "Initialization child already exists",
    )
    assert outcome.initialization_refusal is not None
    assert outcome.initialization_refusal.creator_event_digest == owner.event.digest
    assert outcome.initialization_refusal.unmount_return_digest == fifth.digest
    assert item.stopped_outcome is None  # Only the scope/phase-owning caller may publish.
