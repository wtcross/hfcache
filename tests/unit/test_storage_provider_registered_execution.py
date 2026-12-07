"""Local regular-target receipt qualification with a real registered peer and flocks."""

import fcntl
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import storage_provider_archive_lease_custody as lease_custody
from hfcache import storage_provider_owner_registration as registration
from hfcache import storage_provider_transport as ipc
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_broker import CoordinatorState
from hfcache.storage_provider_intake import encode_execution_intake
from hfcache.storage_provider_inventory_codec import (
    decode_execution_context,
    encode_execution_context,
)
from hfcache.storage_provider_issuer_service import ProtectedNativeIssuerService
from hfcache.storage_provider_journal import ProviderEffectJournal, _canonical, _JournalStore
from hfcache.storage_provider_protocol import (
    decode_provider_request,
    decode_request,
    encode_request,
)
from tests.unit.test_storage_provider_archive_lease_custody import contender
from tests.unit.test_storage_provider_broker import wait_state
from tests.unit.test_storage_provider_context_sidecar import fixture_inputs
from tests.unit.test_storage_provider_owner_registration import _ensure_locks_released, _peer
from tests.unit.test_storage_provider_protocol import _rehash
from tests.unit.test_storage_provider_received_broker import SENDER, exchange, read_line
from tests.unit.test_storage_provider_stopped_intakes import SHARE_LOCKS
from tests.unit.test_storage_provider_transport import reply

if TYPE_CHECKING:
    from hfcache.storage_provider_bootstrap import ProviderBootstrapSettings

pytest_plugins = [
    "tests.unit.test_storage_provider_archive_lease_custody",
    "tests.unit.test_storage_provider_broker",
    "tests.unit.test_storage_provider_transport",
]


def _ordinary_mount_input(message, context, base, *, effect=False):
    envelope = json.loads(message.canonical_bytes)
    body = envelope["request"]
    body["action"] = "realize"
    body["policy"]["managed_mount_base"] = str(base)
    if effect:
        binding_id = body["spec"]["binding_id"]
        options = sorted({*body["spec"]["snapshot"]["binding"]["mount_options"], "vers=4.2"})
        body["spec"]["snapshot"]["binding"]["mount_options"] = options
        for binding in body["policy"]["bindings"]:
            if binding["binding_id"] == binding_id:
                binding["nfs"]["mount_options"] = options
    request = decode_provider_request(_canonical(_rehash(body)))
    envelope["request"] = json.loads(request.canonical_bytes)
    envelope["request_digest"] = request.digest
    context["request_digest"] = request.digest
    target = next(row for row in context["owners"] if row["target_id"] == request.target_id)
    target["spec_digest"] = request.spec_digest
    if effect:
        target.update(possibly_realized=False, identity=None)
    return decode_request(encode_request(envelope))


@pytest.fixture
def registered_wire(tmp_path, local_endpoint, fake_coordinator, monkeypatch, request):  # noqa: PLR0915 - actual registration and execution transports
    h = fake_coordinator
    intake, _, _, selected = fixture_inputs()
    message = intake.message
    assert message.request is not None
    assert message.request.target_id != "default"
    context_body = json.loads(intake.context.canonical_bytes)
    role = getattr(request, "param", None)
    if role in {"ordinary-mount", "ordinary-effect"}:
        message = _ordinary_mount_input(
            message, context_body, tmp_path / "managed", effect=role == "ordinary-effect"
        )
    paths = tmp_path / "api.lock", tmp_path / ".owner.lock"
    for path in paths:
        path.touch(mode=0o600)
    sql_inode = paths[1].stat().st_ino
    selected_body = json.loads(selected)
    selected_body["selection"]["lock_inode"] = str(sql_inode)
    selected = json.dumps(selected_body).encode()
    selection = hashlib.sha256(_canonical(selected_body["selection"])).hexdigest()
    context = decode_execution_context(
        encode_execution_context(
            context_body
            | {"selection_digest": selection, "epoch_digest": hashlib.sha256(selected).hexdigest()}
        )
    )
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    current_epoch = [selected]
    h.bootstrap.settings = cast(
        "ProviderBootstrapSettings", SimpleNamespace(selection_digest=selection, boot_id=boot)
    )
    monkeypatch.setattr(h.bootstrap, "admission_epoch", lambda: current_epoch[0])
    monkeypatch.setattr(h.bootstrap, "validate_protected_inputs", lambda: None)
    directory = tmp_path / "journal"
    directory.mkdir(mode=0o700)
    journal = _JournalStore(directory, owner_uid=os.getuid())
    h.journal._store, h.journal._bootstrap = journal, h.bootstrap
    monkeypatch.setattr(
        h.journal, "lookup", lambda key: ProviderEffectJournal.lookup(h.journal, key)
    )
    monkeypatch.setattr(h.journal, "require_known", journal.require_known)
    packet = registration.ProviderOwnerRegistration(context.scope, boot)
    endpoint = local_endpoint.with_name("owner.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as registration_socket:
        registration_socket.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        registration_socket.bind(str(endpoint))
        registration_socket.listen(1)
        registration_socket.settimeout(5)
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                SHARE_LOCKS + SENDER,
                str(local_endpoint),
                str(endpoint),
                *map(str, paths),
                packet.encode().hex(),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        locks = None
        try:
            assert read_line(process) == "READY"
            peer = _peer(process.pid, packet)
            connection, _ = registration_socket.accept()
            with connection:
                connection.settimeout(3)
                locks = registration._receive_owner_locks(
                    connection, peer, packet, paths=paths, sql_inode=sql_inode
                )
            # Substitute only installed Root/bootstrap/issuer qualification.
            # Both transports, their peer pins and the two lock OFDs are real.
            listener = object.__new__(registration.ProtectedProviderOwnerListener)
            issuer = object.__new__(ProtectedNativeIssuerService)
            listener._bootstrap, listener._peer, listener._epoch = h.bootstrap, peer, selected
            listener._paths, listener._sql_inode, listener._packet = paths, sql_inode, packet
            listener._pid, listener._mutex = os.getpid(), threading.Lock()
            listener._issuer, listener._registration, listener._inspection = issuer, locks, None

            def receive(received):
                h.coordinator.submit_received(received)
                return reply(received.message)

            loop = ipc._BrokerLoop(
                ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
                (peer,),
                lambda _message: None,
                lambda *_args: pytest.fail("legacy execution"),
                bootstrap=h.bootstrap,
                receive_execution=receive,
                receiver=h.coordinator,
                original_listener=listener,
            )
            try:
                assert (
                    exchange(process, encode_execution_intake(message, context)).phase == "running"
                )
                (received,) = loop._received_intakes.values()
                yield SimpleNamespace(
                    process=process,
                    harness=h,
                    listener=listener,
                    issuer=issuer,
                    current_epoch=current_epoch,
                    locks=locks,
                    received=received,
                    journal=journal,
                    peer=peer,
                )
            finally:
                for received in loop._received_intakes.values():
                    received.close()
                loop.close(timeout=3)
        finally:
            if locks is not None:
                locks.close()
            assert process.stdin is not None
            process.stdin.close()
            process.wait(timeout=5)
            assert process.stderr is not None
            assert process.returncode == 0, process.stderr.read().decode()
            assert process.stdout is not None
            process.stdout.close()
            process.stderr.close()
            journal.close()
            _ensure_locks_released(paths)


@pytest.mark.parametrize("change", ["live", "sql-unlocked", "epoch-changed"])
def test_regular_retained_execution_requires_the_current_registered_issuer(
    registered_wire,
    monkeypatch,
    change,
):
    w = registered_wire
    broker = w.harness.coordinator
    attempts = []

    def witness(bootstrap, expected):
        assert bootstrap is w.harness.bootstrap
        assert expected is w.peer
        attempts.append(expected)
        if change == "sql-unlocked":
            fcntl.flock(w.locks._descriptors[1], fcntl.LOCK_UN)
        elif change == "epoch-changed":
            w.current_epoch[0] = b"owned changed selection"

    monkeypatch.setattr(w.issuer, "require_registration_peer", witness)
    with pytest.raises(registration.ProviderOwnerRegistrationError):
        w.listener.require_registered_execution(w.received)
    assert not attempts
    broker.start()
    operation = w.received.message.operation_id
    if change == "live":
        snapshot = wait_state(broker, operation, CoordinatorState.REQUIRES_MANAGER)
        assert snapshot.reason == "managed-creation-witness-unavailable"
        assert broker._active is not None
        assert broker._active.lease is None
        assert broker._active.lease_context is None
        w.locks.validate()
    else:
        wait_state(broker, operation, CoordinatorState.UNCERTAIN)
    assert attempts == [w.peer]
    assert not w.harness.starts
    assert not w.harness.contexts
    assert w.listener._registration is w.locks
    assert w.journal.lookup(operation).context is not None


@pytest.mark.parametrize("moved", [False, True])
def test_managed_hold_joins_the_current_real_original_lease_without_manager_effect(
    registered_wire,
    local_bootstrap,
    monkeypatch,
    moved,
):
    w = registered_wire
    fixture, path = local_bootstrap
    h = w.harness
    h.bootstrap.settings = replace(
        fixture.settings,
        boot_id=w.received.boot_id,
        selection_digest=w.received.selection_digest,
    )
    # Substitute installed protected bootstrap inputs. The archive OFD acquire,
    # original name/namespace-independent local-file walk and release are real.
    monkeypatch.setattr(
        lease_custody._OriginalArchiveLeaseCustody, "_require_policy", lambda *_args, **_kw: None
    )
    calls = []
    monkeypatch.setattr(w.issuer, "require_registration_peer", lambda *args: calls.append(args))
    manager_calls = []
    for method in ("create", "prove_mounted", "stop"):
        monkeypatch.setattr(
            h.coordinator.archive_manager, method, lambda *_args, **_kw: manager_calls.append(True)
        )
    operation = w.received.message.operation_id
    item = h.coordinator._ledger.work[operation]
    context = ProtectedProviderBootstrap.mutation_lock(h.bootstrap)
    with context as lease:
        item.lease, item.lease_context = lease, context
        retained = path
        if moved:
            retained = path.with_name("retained-original.lock")
            path.rename(retained)
            path.touch(mode=0o600)
        h.coordinator.start()
        expected = CoordinatorState.UNCERTAIN if moved else CoordinatorState.REQUIRES_MANAGER
        wait_state(h.coordinator, operation, expected)
        assert calls == [(h.bootstrap, w.peer)]
        assert not manager_calls
        assert not contender(retained)
        assert h.coordinator._active is item
        assert item.lease is lease
        assert item.lease_context is context
    lease._require_known_close()
    assert contender(retained)
