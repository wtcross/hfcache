"""Native composition ordering with owned stand-ins for installed Root roles."""

import json
import os
from threading import Condition, Lock
from types import SimpleNamespace
from typing import Any

import pytest

from hfcache import storage_provider_native_receiver as receiver
from hfcache.storage_provider_broker import (
    CoordinatorState,
    ProtectedProviderCoordinator,
    ProviderCoordinatorError,
)
from hfcache.storage_provider_helper_executor import ProtectedHelperPreparedExecutor
from hfcache.storage_provider_helper_ordinary_mount_program import (
    ProtectedOrdinaryMountEffectProgram,
)
from hfcache.storage_provider_helper_ordinary_unmount_program import (
    ProtectedOrdinaryUnmountEffectProgram,
)
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from hfcache.storage_provider_issuer_service import ProtectedNativeIssuerService
from hfcache.storage_provider_owner_registration import (
    _NATIVE_READY_EVIDENCE,
    _NATIVE_UNMOUNT_READY_EVIDENCE,
    ProtectedProviderOwnerListener,
    ProviderOwnerRegistration,
    _native_readiness_message,
    _RegisteredOwnerLocks,
)
from hfcache.storage_provider_protocol import decode_request, encode_request
from hfcache.storage_provider_transport import ProviderBrokerServer
from tests.unit.test_storage_provider_broker import message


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
    issuer.bootstrap = bootstrap
    issuer.require_registration_peer = lambda *_args: calls.append("issuer")
    coordinator: Any = object.__new__(ProtectedProviderCoordinator)
    coordinator.bootstrap, coordinator._thread = bootstrap, None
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


def test_native_control_only_observes_the_exact_frozen_claim(qualified, monkeypatch):
    h = qualified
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
    snapshot.state = CoordinatorState.UNCERTAIN
    assert h.composed._control(observe, h.listener._peer).phase == "uncertain"
    drain = decode_request(encode_request(body | {"command": "drain"}))
    assert h.composed._control(drain, h.listener._peer).phase == "refused"
    assert h.composed._control(observe, object()).phase == "refused"


def test_exact_root_readiness_only_adds_unmount_for_the_current_native_program(qualified):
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
    coordinator.lifecycle = lambda: SimpleNamespace(actor_alive=True, accepting=True)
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
    mount._bootstrap = bootstrap
    mount.validate = lambda: h.calls.append("current ordinary runtime")
    coordinator._ordinary_runtime = (helper, mount)
    unmount: Any = object.__new__(ProtectedOrdinaryUnmountEffectProgram)
    unmount._bootstrap = bootstrap
    unmount.validate = lambda: h.calls.append("current unmount program")
    coordinator._ordinary_unmount_program = unmount

    assert h.composed._control(normal, listener._peer).evidence_bytes == _NATIVE_READY_EVIDENCE
    assert "current unmount program" not in h.calls
    reply = h.composed._control(optional, listener._peer)
    assert reply.owner_id == optional.owner_id
    assert reply.request_digest == optional.request_digest
    assert reply.evidence_bytes == _NATIVE_UNMOUNT_READY_EVIDENCE
    assert h.calls[-2:] == ["current ordinary runtime", "current unmount program"]
    helper._current = object()
    assert h.composed._control(optional, listener._peer).evidence_bytes == _NATIVE_READY_EVIDENCE
    helper._current = None
    unmount._bootstrap = object()
    assert h.composed._control(optional, listener._peer).evidence_bytes == _NATIVE_READY_EVIDENCE
    wrong = _native_readiness_message(packet, (2, "1" * 64), "5" * 32, unmount_readiness=True)
    with pytest.raises(receiver.NativeProviderReceiverError):
        h.composed._control(wrong, listener._peer)
    assert h.composed._control(optional, object()).phase == "refused"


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
