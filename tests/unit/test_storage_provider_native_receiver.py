"""Native composition ordering with owned stand-ins for installed Root roles."""

import hashlib
import json
import os
from threading import Condition, Event, Lock, RLock, Thread
from types import SimpleNamespace
from typing import Any

import pytest

from hfcache import storage_provider_issuer_service as issuer_service
from hfcache import storage_provider_native_receiver as receiver
from hfcache.storage_provider_bootstrap import MAX_APPROVED_POLICIES, ProtectedProviderBootstrap
from hfcache.storage_provider_broker import (
    CoordinatorState,
    ProtectedProviderCoordinator,
    ProviderCoordinatorError,
)
from hfcache.storage_provider_helper_executor import ProtectedHelperPreparedExecutor
from hfcache.storage_provider_helper_manifest import ProtectedHelperLaunchProducer
from hfcache.storage_provider_helper_ordinary_mount_program import (
    ProtectedOrdinaryMountEffectProgram,
)
from hfcache.storage_provider_helper_ordinary_unmount_program import (
    ProtectedOrdinaryUnmountEffectProgram,
)
from hfcache.storage_provider_helper_program import ProtectedHelperProgram
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from hfcache.storage_provider_issuer_artifact import (
    ProtectedProviderIssuerArtifact,
    decode_issuer_artifact_approval,
)
from hfcache.storage_provider_issuer_service import (
    ProtectedNativeIssuerService,
    ProviderIssuerServiceError,
)
from hfcache.storage_provider_owner_registration import (
    _NATIVE_INITIALIZE_READY_EVIDENCE,
    _NATIVE_INITIALIZE_UNMOUNT_READY_EVIDENCE,
    _NATIVE_READY_EVIDENCE,
    _NATIVE_UNMOUNT_READY_EVIDENCE,
    ProtectedProviderOwnerListener,
    ProviderOwnerRegistration,
    _decode_initialization_policies,
    _native_readiness_message,
    _RegisteredOwnerLocks,
)
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    MAX_REPLY_BYTES,
    SAFE_VERSION_LIMIT,
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
    require_reply_scope,
)
from hfcache.storage_provider_transport import (
    _NAMESPACES,
    ProtectedProviderPeer,
    ProviderBrokerServer,
    _PeerPin,
)
from tests.fixtures.examples import (
    storage_provider_issuer_artifact_approval,
    storage_provider_systemd_issuer_artifact_approval,
)
from tests.unit.test_storage_provider_broker import message


@pytest.mark.parametrize(
    ("version", "groups", "drift", "accepted"),
    [
        (1, (), None, True),
        (1, (981,), None, False),
        (2, (981,), None, True),
        (2, (), None, False),
        (2, (982,), None, False),
        (2, (981, 982), None, False),
        (2, (981,), "unit", False),
        (2, (981,), "gid", False),
        (2, (981,), "epoch", False),
        (2, (981,), "selection", False),
    ],
)
def test_native_issuer_requires_approved_raw_groups_before_pin(
    monkeypatch, version, groups, drift, accepted
):
    class ReachedPinAllocationError(RuntimeError):
        pass

    bootstrap = object.__new__(ProtectedProviderBootstrap)
    bus = object.__new__(issuer_service.ProtectedSystemManagerBus)
    artifact = object.__new__(ProtectedProviderIssuerArtifact)
    artifact._bootstrap = bootstrap
    approval = storage_provider_issuer_artifact_approval()
    if version == 2:
        approval = storage_provider_systemd_issuer_artifact_approval()
        approval["systemd_principal"]["epoch_sha256"] = hashlib.sha256(
            b"approved epoch"
        ).hexdigest()
    artifact.approval = decode_issuer_artifact_approval(
        (json.dumps(approval, sort_keys=True, separators=(",", ":")) + "\n").encode()
    )
    monkeypatch.setattr(
        bootstrap,
        "settings",
        SimpleNamespace(service_gid=982 if drift == "gid" else 981),
        raising=False,
    )
    bootstrap.admission_epoch = lambda: b"changed epoch" if drift == "epoch" else b"approved epoch"
    expected = ProtectedProviderPeer(
        profile="native",
        qualification_digest="a" * 64,
        controller_id="11111111-1111-4111-8111-111111111111",
        selection_digest=("c" if drift == "selection" else "b") * 64,
        uid=981,
        gid=981,
        pid=2,
        start_ticks=1,
        cgroup="/system.slice/hfcache-api-test-123456789abc.service"
        if drift != "unit"
        else "/system.slice/hfcache-api.service",
        namespaces=tuple((name, 1, 1) for name in _NAMESPACES),
        groups=groups,
        security_label=b"owned-native-issuer-test",
    )

    def stop_at_pin(peer, open_pidfd, pid, flags):
        assert peer is expected
        assert open_pidfd is os.pidfd_open
        assert pid == expected.pid
        assert flags == 0
        raise ReachedPinAllocationError

    monkeypatch.setattr(
        issuer_service, "os", SimpleNamespace(getresuid=lambda: (0, 0, 0), pidfd_open=os.pidfd_open)
    )
    monkeypatch.setattr(ProtectedProviderIssuerArtifact, "require_known", lambda _self: None)
    monkeypatch.setattr(_PeerPin, "_allocate", stop_at_pin)
    outcome = ReachedPinAllocationError if accepted else ProviderIssuerServiceError
    with pytest.raises(outcome):
        ProtectedNativeIssuerService.capture(bootstrap, bus, expected, artifact)


@pytest.mark.parametrize(
    ("protect_proc", "proc_subset", "same_invocation", "accepted"),
    [
        ("invisible", "all", True, True),
        ("default", "all", True, False),
        ("invisible", "pid", True, False),
        ("invisible", "all", False, False),
    ],
)
def test_native_issuer_reads_exact_proc_presentation_in_same_invocation(
    monkeypatch, protect_proc, proc_subset, same_invocation, accepted
):
    unit = "hfcache-api-test-123456789abc.service"
    unit_path = b"/org/freedesktop/systemd1/unit/owned_fixture"
    group = "/system.slice/" + unit
    invocation = bytes(range(16))
    epochs = iter((invocation, invocation if same_invocation else b"z" * 16))
    argv = ("/owned/bin/python3.14", "-I", "-S", "-B", "/owned/libexec/hfcache-issuer.py")
    calls = []
    bus = SimpleNamespace(_mutex=Lock(), validate=lambda: None)
    issuer: Any = object.__new__(ProtectedNativeIssuerService)
    issuer._pid = os.getpid()
    issuer._unit, issuer._bus = unit, bus
    issuer._installed = None
    issuer._peer = SimpleNamespace(
        expected=SimpleNamespace(pid=73, cgroup=group), validate=lambda: None
    )
    issuer._epoch = b"owned selection"
    issuer.bootstrap = SimpleNamespace(admission_epoch=lambda: issuer._epoch)
    unit_interface = issuer_service._UNIT
    service_interface = issuer_service._SERVICE
    properties = {
        (unit_interface, "ActiveState", "s"): "active",
        (unit_interface, "SubState", "s"): "running",
        (service_interface, "NoNewPrivileges", "b"): True,
        (service_interface, "ProtectProc", "s"): protect_proc,
        (service_interface, "ProcSubset", "s"): proc_subset,
        (service_interface, "ControlGroup", "s"): group,
        (service_interface, "MainPID", "u"): 73,
    }

    def property_read(client, path, interface, name, signature):
        assert client is bus
        assert path == unit_path
        calls.append(name)
        if name == "InvocationID":
            assert (interface, signature) == (unit_interface, "ay")
            return next(epochs)
        return properties[interface, name, signature]

    def exec_start(client, path, pid):
        assert client is bus
        assert path == unit_path
        assert pid == 73
        calls.append("ExecStartEx")
        return argv

    monkeypatch.setattr(issuer_service, "_unit_path", lambda *_args: unit_path)
    monkeypatch.setattr(issuer_service, "_property", property_read)
    monkeypatch.setattr(issuer_service, "_exec_start", exec_start)
    if accepted:
        assert issuer._observe() == issuer_service._NativeServiceFacts(
            unit, invocation, group, 73, argv
        )
    else:
        with pytest.raises(ProviderIssuerServiceError):
            issuer._observe()
    if (protect_proc, proc_subset) == ("invisible", "all"):
        assert calls[0] == calls[-1] == "InvocationID"
        assert calls[4:6] == ["ProtectProc", "ProcSubset"]
        assert calls[-2] == "ExecStartEx"
    else:
        assert "ExecStartEx" not in calls


@pytest.fixture
def qualified(monkeypatch):
    def root_ids():
        return 0, 0, 0

    monkeypatch.setattr(receiver, "os", SimpleNamespace(getpid=os.getpid, getresuid=root_ids))
    calls = []
    bootstrap = SimpleNamespace(
        settings=SimpleNamespace(profile="native", archive_mode="manual-writer")
    )
    issuer: Any = object.__new__(ProtectedNativeIssuerService)
    issuer.bootstrap, issuer._pid = bootstrap, os.getpid()
    issuer._bus = SimpleNamespace(_mutex=RLock(), validate=lambda: None)
    issuer.require_registration_peer = lambda *_args: calls.append("issuer")
    coordinator: Any = object.__new__(ProtectedProviderCoordinator)
    coordinator.bootstrap, coordinator._thread = bootstrap, None
    coordinator._initialization_programs = None
    coordinator._accepting, coordinator._condition = True, Condition()
    coordinator._ledger, coordinator._active = SimpleNamespace(work={}), None
    coordinator._known_metadata = lambda: calls.append("known")
    coordinator.start = lambda: calls.append("coordinator-start")
    coordinator.stop_accepting = lambda: calls.append("coordinator-hold")
    coordinator.close = lambda **_options: calls.append("coordinator-close")
    listener: Any = object.__new__(ProtectedProviderOwnerListener)
    listener._bootstrap, listener._issuer = bootstrap, issuer
    listener._peer = SimpleNamespace(controller_id=message().controller_id)
    listener._packet = object()
    listener._mutex, listener._closed = Lock(), False
    listener._registration = listener._inspection = None
    listener.close = lambda: calls.append("registration-intake-close")
    registration: Any = object.__new__(_RegisteredOwnerLocks)
    registration.registration = listener._packet
    registration._peer = SimpleNamespace(expected=listener._peer, require_known=lambda: None)
    registration.validate = lambda: calls.append("registration-validation")
    offers = [None, registration]

    def observe():
        calls.append("registration-observation")
        listener._registration = offers.pop(0)
        return listener._registration

    listener.observe = observe

    def transport_start(server, selected, peers, dispatch, **callbacks):
        assert selected is bootstrap
        assert peers == (listener._peer,)
        assert callbacks["receiver"] is coordinator
        assert callbacks["original_listener"] is listener
        assert listener._registration is registration
        assert dispatch.__self__ is callbacks["receive_execution"].__self__
        server._loop = SimpleNamespace(
            _failure=None,
            _custody_known=lambda: None,
            _receipt_mutex=Lock(),
            _received_intakes={},
            _registered_inspection=None,
        )
        calls.append("transport-start")

    def transport_hold(_server, **_options):
        calls.append("transport-hold")

    def transport_close(_server, **_options):
        calls.append("transport-close")

    monkeypatch.setattr(ProviderBrokerServer, "__init__", transport_start)
    monkeypatch.setattr(ProviderBrokerServer, "stop_admission", transport_hold)
    monkeypatch.setattr(ProviderBrokerServer, "close", transport_close)
    composed = receiver.ProtectedNativeProviderReceiver(coordinator, listener)
    return SimpleNamespace(
        composed=composed,
        listener=listener,
        coordinator=coordinator,
        actual=registration,
        calls=calls,
    )


def test_receiver_opens_transport_only_after_original_registration(qualified):
    h = qualified
    assert not h.composed.poll_start()
    assert h.calls == ["known", "issuer", "registration-observation"]
    assert h.composed.poll_start()
    assert h.composed.poll_start()
    assert h.calls[-5:] == [
        "registration-observation",
        "registration-validation",
        "issuer",
        "coordinator-start",
        "transport-start",
    ]
    assert h.composed._registration is h.actual


def test_receiver_busy_drain_keeps_exact_transport_and_registration(qualified, monkeypatch):
    h = qualified
    assert not h.composed.poll_start()
    assert h.composed.poll_start()
    server = h.composed._server

    def busy(**_options):
        h.calls.append("coordinator-busy")
        raise ProviderCoordinatorError

    with monkeypatch.context() as blocked:
        blocked.setattr(h.coordinator, "close", busy)
        with pytest.raises(ProviderCoordinatorError):
            h.composed.drain()
    assert h.calls[-3:] == ["transport-hold", "coordinator-hold", "coordinator-busy"]
    assert h.composed._server is server
    assert h.listener._registration is h.actual
    h.composed.drain()
    assert h.calls[-3:] == ["coordinator-close", "transport-close", "registration-intake-close"]
    assert h.composed._registration is h.actual


def test_receiver_poll_drain_keeps_pending_ack_until_same_actor_is_idle(qualified):
    h = qualified
    assert not h.composed.poll_start()
    assert h.composed.poll_start()
    server = h.composed._server
    item = SimpleNamespace(state=CoordinatorState.AWAITING_SQL)
    h.coordinator._active = item
    h.coordinator._ledger.work["owned"] = item
    h.coordinator._ledger.pending = []
    h.coordinator._received_intakes = {"owned": object()}
    assert not h.composed.poll_drain()
    assert h.calls[-3:] == ["transport-hold", "coordinator-hold", "known"]
    assert h.composed._server is server
    assert h.listener._registration is h.actual
    assert not h.composed._drained

    item.state = CoordinatorState.COMPLETED
    h.coordinator._active = None
    h.coordinator._received_intakes.clear()
    assert h.composed.poll_drain()
    assert h.composed.poll_drain()
    assert h.calls[-3:] == ["coordinator-close", "transport-close", "registration-intake-close"]
    assert h.listener._registration is h.actual


def test_native_control_only_observes_the_exact_frozen_claim(qualified, monkeypatch):
    h = qualified
    monkeypatch.setattr(h.listener._issuer, "manager_epoch_current", lambda: False)
    assert not h.composed.poll_start()
    assert h.composed.poll_start()
    original = message()
    body = json.loads(original.canonical_bytes)
    del body["request"]
    snapshot = SimpleNamespace(
        state=CoordinatorState.WAITING_LOCK,
        owner_id=original.owner_id,
        request_digest=original.request_digest,
    )
    monkeypatch.setattr(h.coordinator, "snapshot", lambda _operation_id: snapshot)
    observe = decode_request(encode_request(body | {"command": "observe"}))
    assert h.composed._control(observe, h.listener._peer).phase == "running"
    snapshot.state = CoordinatorState.ORDINARY_UNMOUNT
    assert h.composed._control(observe, h.listener._peer).phase == "running"
    snapshot.state = CoordinatorState.FAILED_REALIZATION_CLEANUP
    assert h.composed._control(observe, h.listener._peer).phase == "running"
    snapshot.state = CoordinatorState.UNCERTAIN
    assert h.composed._control(observe, h.listener._peer).phase == "uncertain"
    drain = decode_request(encode_request(body | {"command": "drain"}))
    assert h.composed._control(drain, h.listener._peer).phase == "refused"
    assert h.composed._control(observe, object()).phase == "refused"


def test_readiness_reports_only_the_requested_current_registered_capabilities(qualified):  # noqa: PLR0915 - three compatible read-only probes
    h = qualified
    coordinator, listener = h.coordinator, h.listener
    bootstrap = coordinator.bootstrap
    policy = (1, "1" * 64)
    bootstrap.settings.scope = SimpleNamespace(approved_policies=(policy,))
    listener._epoch = b"exact selected epoch"
    bootstrap.admission_epoch = lambda: listener._epoch
    packet = ProviderOwnerRegistration(
        ProviderInventoryScope(listener._peer.controller_id, "2" * 64, "3" * 64),
        "12345678-1234-4234-8234-123456789abc",
    )
    listener._packet = h.actual.registration = packet
    h.composed.poll_start()
    assert h.composed.poll_start()
    h.composed._server._loop._admitting = True
    coordinator.lifecycle = lambda: SimpleNamespace(
        actor_alive=True, accepting=True, active_operation_id=None, pending=0
    )
    coordinator._initialization_programs = None
    coordinator._ordinary_runtime = coordinator._ordinary_unmount_program = None
    coordinator.executor = SimpleNamespace(parent=object(), store=object())
    normal = _native_readiness_message(packet, policy, "4" * 32)
    optional = _native_readiness_message(packet, policy, "5" * 32, unmount_readiness=True)
    assert h.composed._control(normal, listener._peer).evidence_bytes == _NATIVE_READY_EVIDENCE
    assert h.composed._control(optional, listener._peer).evidence_bytes == _NATIVE_READY_EVIDENCE

    helper: Any = object.__new__(ProtectedHelperPreparedExecutor)
    helper.bootstrap, helper.parent = bootstrap, coordinator.executor.parent
    helper._closed, helper._current = False, None
    helper.producer = SimpleNamespace(store=coordinator.executor.store)
    mount: Any = object.__new__(ProtectedOrdinaryMountEffectProgram)
    mount._bootstrap, mount._mutex = bootstrap, RLock()
    mount.validate = lambda: h.calls.append("current ordinary runtime")
    coordinator._ordinary_runtime = (helper, mount)
    unmount: Any = object.__new__(ProtectedOrdinaryUnmountEffectProgram)
    unmount._bootstrap, unmount._mutex = bootstrap, RLock()
    unmount.validate = lambda: h.calls.append("current unmount program")
    coordinator._ordinary_unmount_program = unmount

    assert h.composed._control(normal, listener._peer).evidence_bytes == _NATIVE_READY_EVIDENCE
    assert "current unmount program" not in h.calls
    reply = h.composed._control(optional, listener._peer)
    assert reply.owner_id == optional.owner_id
    assert reply.request_digest == optional.request_digest
    assert reply.evidence_bytes == _NATIVE_UNMOUNT_READY_EVIDENCE
    assert h.calls[-2:] == ["current ordinary runtime", "current unmount program"]
    newest = _native_readiness_message(packet, policy, "6" * 32, initialize_readiness=True)
    assert (
        h.composed._control(newest, listener._peer).evidence_bytes == _NATIVE_UNMOUNT_READY_EVIDENCE
    )
    # Optional inputs arriving after startup cannot qualify this registration.
    coordinator.ordinary_initialization_ready = lambda: True
    assert (
        h.composed._control(newest, listener._peer).evidence_bytes == _NATIVE_UNMOUNT_READY_EVIDENCE
    )
    assert (
        h.composed._control(optional, listener._peer).evidence_bytes
        == _NATIVE_UNMOUNT_READY_EVIDENCE
    )
    assert h.composed._control(newest, object()).phase == "refused"
    helper._current = object()
    assert h.composed._control(optional, listener._peer).evidence_bytes == _NATIVE_READY_EVIDENCE
    helper._current = None
    unmount._bootstrap = object()
    assert h.composed._control(optional, listener._peer).evidence_bytes == _NATIVE_READY_EVIDENCE
    wrong = _native_readiness_message(packet, (2, "1" * 64), "5" * 32, unmount_readiness=True)
    with pytest.raises(receiver.NativeProviderReceiverError):
        h.composed._control(wrong, listener._peer)
    assert h.composed._control(optional, object()).phase == "refused"


@pytest.fixture
def initialization_receiver(qualified):
    h = qualified
    coordinator, listener = h.coordinator, h.listener
    bootstrap = coordinator.bootstrap
    policy = (1, "1" * 64)
    bootstrap.settings.scope = SimpleNamespace(approved_policies=(policy,))
    listener._epoch = b"current selected epoch"
    bootstrap.admission_epoch = lambda: listener._epoch
    packet = ProviderOwnerRegistration(
        ProviderInventoryScope(listener._peer.controller_id, "2" * 64, "3" * 64),
        "12345678-1234-4234-8234-123456789abc",
    )
    listener._packet = h.actual.registration = packet

    def role(name):
        return SimpleNamespace(_mutex=RLock(), validate=lambda: h.calls.append(name))

    artifact = object.__new__(ProtectedProviderIssuerArtifact)
    artifact._mutex = RLock()
    artifact.require_known = lambda: h.calls.append("known artifact")
    artifact.validate = lambda: h.calls.append("full artifact")
    listener._issuer._artifact = artifact
    programs = SimpleNamespace(
        artifact=artifact, bootstrap=bootstrap, _roles=tuple(role(f"kernel {i}") for i in range(3))
    )
    coordinator._initialization_programs = programs
    coordinator._initialization_listener = listener
    coordinator._initialization_kernel_group = lambda: "/system.slice/qualified"
    coordinator._require_initialization_graph = lambda _programs: artifact.validate()
    coordinator.executor = SimpleNamespace(
        parent=SimpleNamespace(_kernel=SimpleNamespace(mutex=RLock())),
        store=SimpleNamespace(
            _mutex=RLock(), _active=True, _tainted=False, require_known=lambda: None
        ),
        program=role("payload"),
        _closed=False,
    )
    coordinator.control_manager, coordinator.archive_manager = (
        SimpleNamespace(
            _scope=SimpleNamespace(purpose=purpose), _protected_inputs=lambda: bootstrap
        )
        for purpose in ("initialize-control", "archive")
    )
    helper = object.__new__(ProtectedHelperPreparedExecutor)
    helper.bootstrap, helper.parent = bootstrap, coordinator.executor.parent
    helper._closed, helper._current = False, None
    helper.producer = object.__new__(ProtectedHelperLaunchProducer)
    helper.producer.store = coordinator.executor.store
    helper.program = object.__new__(ProtectedHelperProgram)
    helper.program._mutex = RLock()
    helper.program.validate = lambda: h.calls.append("helper")
    mount = object.__new__(ProtectedOrdinaryMountEffectProgram)
    mount._bootstrap, mount._mutex = bootstrap, RLock()
    mount.validate = lambda: h.calls.append("mount")
    unmount = object.__new__(ProtectedOrdinaryUnmountEffectProgram)
    unmount._bootstrap, unmount._mutex = bootstrap, RLock()
    unmount.validate = lambda: h.calls.append("unmount")
    coordinator._ordinary_runtime = (helper, mount)
    coordinator._ordinary_unmount_program = unmount
    coordinator._failed_realization_program = role("cleanup")
    life = SimpleNamespace(actor_alive=True, accepting=True, active_operation_id=None, pending=0)
    coordinator.lifecycle = lambda: life
    assert not h.composed.poll_start()
    assert h.composed.poll_start()
    assert h.calls.index("full artifact") < h.calls.index("transport-start")
    h.composed._server._loop._admitting = True
    h.calls.clear()
    msg = _native_readiness_message(packet, policy, "6" * 32, initialize_readiness=True)
    h.probe = lambda: h.composed._control(msg, listener._peer).evidence_bytes
    h.artifact, h.programs, h.life = artifact, programs, life
    return h


def test_all_readiness_probes_require_original_manager_epoch(initialization_receiver):
    h = initialization_receiver
    listener = h.listener
    packet = listener._packet
    policy = h.coordinator.bootstrap.settings.scope.approved_policies[0]
    bus = listener._issuer._bus
    calls = []

    def lost_epoch():
        calls.append("original manager")
        raise issuer_service.ProviderIssuerServiceError

    bus.validate = lost_epoch
    bus._mutex = Lock()
    for variant in (
        {},
        {"unmount_readiness": True},
        {"initialize_readiness": True},
        {"initialization_policies": True},
    ):
        probe = _native_readiness_message(packet, policy, "f" * 32, **variant)
        with bus._mutex:
            busy = h.composed._control(probe, listener._peer)
        lost = h.composed._control(probe, listener._peer)
        for reply in (busy, lost):
            require_reply_scope(probe, reply)
            assert reply.phase == "refused"
            assert reply.error_code == "HFMNT010"
            assert reply.evidence_bytes is reply.observation_bytes is None
    assert calls == ["original manager"] * 4
    assert h.composed._registration is h.actual


def test_negotiated_initialization_policies_fit_the_full_native_frame(initialization_receiver):
    h = initialization_receiver
    listener = h.listener
    policies = tuple((SAFE_VERSION_LIMIT - i, f"{i:064x}") for i in range(MAX_APPROVED_POLICIES))
    h.coordinator.bootstrap.settings.scope.approved_policies = policies
    packet = listener._packet
    probe = _native_readiness_message(packet, policies[0], "e" * 32, initialization_policies=True)
    reply = h.composed._control(probe, listener._peer)
    frame = encode_reply(reply)
    evidence = reply.evidence_bytes
    assert evidence is not None
    assert len(evidence) <= MAX_EVIDENCE_BYTES
    assert len(frame) - 4 <= MAX_REPLY_BYTES
    require_reply_scope(probe, decode_reply(frame))
    assert _decode_initialization_policies(evidence) == (tuple(sorted(policies)), True)
    earlier = _native_readiness_message(packet, policies[0], "e" * 32, initialize_readiness=True)
    assert (
        h.composed._control(earlier, listener._peer).evidence_bytes
        == _NATIVE_INITIALIZE_UNMOUNT_READY_EVIDENCE
    )
    with pytest.raises(ValueError, match="scope-mismatch"):
        require_reply_scope(earlier, reply)
    assert h.composed._control(probe, object()).phase == "refused"
    unknown = _native_readiness_message(
        packet, (1, "a" * 64), "f" * 32, initialization_policies=True
    )
    with pytest.raises(receiver.NativeProviderReceiverError):
        h.composed._control(unknown, listener._peer)
    h.life.accepting = False
    assert h.composed._control(probe, listener._peer).phase == "refused"


def test_initialization_readiness_requires_original_qualified_epoch_registration_and_roles(
    initialization_receiver, monkeypatch
):
    h = initialization_receiver
    assert h.probe() == _NATIVE_INITIALIZE_UNMOUNT_READY_EVIDENCE
    assert "full artifact" not in h.calls
    for name in (
        "payload",
        "helper",
        "mount",
        "unmount",
        "cleanup",
        *(f"kernel {i}" for i in range(3)),
    ):
        assert name in h.calls
    with monkeypatch.context() as changed:
        changed.setattr(h.programs, "_roles", tuple(reversed(h.programs._roles)))
        assert h.probe() == _NATIVE_UNMOUNT_READY_EVIDENCE

    def changed_input():
        raise ValueError

    with monkeypatch.context() as changed:
        changed.setattr(h.programs._roles[1], "validate", changed_input)
        assert h.probe() == _NATIVE_UNMOUNT_READY_EVIDENCE
    with monkeypatch.context() as changed:
        changed.setattr(h.listener, "_epoch", b"substituted selected epoch")
        assert h.probe() == _NATIVE_UNMOUNT_READY_EVIDENCE
    with monkeypatch.context() as changed:
        changed.setattr(h.listener, "_registration", object())
        with pytest.raises(receiver.NativeProviderReceiverError):
            h.probe()
    assert h.probe() == _NATIVE_INITIALIZE_UNMOUNT_READY_EVIDENCE
    assert "full artifact" not in h.calls
    # An actual effect still takes the full qualification route.
    assert h.coordinator.ordinary_initialization_ready()
    assert h.calls[-1] == "full artifact"
    with monkeypatch.context() as changed:
        changed.setattr(h.composed, "_ordinary_unmount_ready", lambda: False)
        assert h.probe() == _NATIVE_INITIALIZE_READY_EVIDENCE


@pytest.mark.parametrize("busy", ["artifact", "initialization-role", "mount", "unmount"])
def test_probe_remains_available_during_materialization(initialization_receiver, busy):
    h = initialization_receiver
    lock = {
        "artifact": h.artifact._mutex,
        "initialization-role": h.programs._roles[0]._mutex,
        "mount": h.coordinator._ordinary_runtime[1]._mutex,
        "unmount": h.coordinator._ordinary_unmount_program._mutex,
    }[busy]
    acquired, release = Event(), Event()

    def materialize():
        with lock:
            acquired.set()
            release.wait(5)

    worker = Thread(target=materialize)
    worker.start()
    try:
        assert acquired.wait(2)
        expected = (
            _NATIVE_UNMOUNT_READY_EVIDENCE
            if busy in {"artifact", "initialization-role"}
            else _NATIVE_READY_EVIDENCE
        )
        assert h.probe() == expected
        assert worker.is_alive()
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive()
    assert "full artifact" not in h.calls
    h.life.active_operation_id = "unrelated executing operation"
    assert h.probe() == _NATIVE_INITIALIZE_UNMOUNT_READY_EVIDENCE
    h.life.active_operation_id = None
    assert h.probe() == _NATIVE_INITIALIZE_UNMOUNT_READY_EVIDENCE


def test_failed_start_retains_prospective_transport_and_registration(qualified, monkeypatch):
    h = qualified
    loop = object()

    def fail(server, *_args, **_roles):
        server._loop = loop
        reason = "owned native start interrupted"
        raise OSError(reason)

    monkeypatch.setattr(ProviderBrokerServer, "__init__", fail)
    assert not h.composed.poll_start()
    with pytest.raises(OSError, match="owned native start interrupted"):
        h.composed.poll_start()
    assert h.composed._server._loop is loop
    assert h.composed._registration is h.actual
    assert h.listener._registration is h.actual
    with pytest.raises(receiver.NativeProviderReceiverError):
        h.composed.poll_start()
    with pytest.raises(receiver.NativeProviderReceiverError):
        h.composed.drain()
    assert "transport-close" not in h.calls
