"""Real Unix peers/processes and local FD faults; no Root/SQL/NFS qualification."""

import array
import base64
import gc
import hashlib
import json
import os
import socket
import stat
import subprocess
import threading
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_bootstrap as bootstrap_module
from hfcache import storage_provider_journal as journal_module
from hfcache import storage_provider_transport as ipc
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_broker import ProtectedProviderCoordinator, _WorkLedger
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import (
    canonical,
    decode_execution_context,
    encode_execution_context,
)
from hfcache.storage_provider_journal import ProviderEffectJournal
from hfcache.storage_provider_received_intake import (
    ProviderPeerBindingError,
    ReceivedProviderIntake,
    ReceivedProviderIntakeError,
    decode_peer_binding,
)
from tests.fixtures.examples import storage_provider_context_document
from tests.unit.test_storage_provider_transport import (
    child,
    finish,
    line,
    message,
    peer,
    reply,
    send,
)

pytest_plugins = ["tests.unit.test_storage_provider_transport"]


# Concrete native class fixture, explicitly substituting protected Root/selected
# qualification. Actual receipt/kernel peer ownership below is not substituted.
def fixture_scope():
    value, request = storage_provider_context_document()
    epoch = b"owned unqualified selected epoch fixture\n"
    value["selection_digest"] = "b" * 64
    value["epoch_digest"] = hashlib.sha256(epoch).hexdigest()
    context = decode_execution_context(encode_execution_context(value))
    bootstrap = ProtectedProviderBootstrap.__new__(ProtectedProviderBootstrap)
    fixture = cast("Any", bootstrap)
    fixture.settings = SimpleNamespace(
        selection_digest="b" * 64,
        boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
    )
    fixture.admission_epoch = lambda: epoch
    fixture.authorize = lambda _message: None
    return bootstrap, request, context


def fixture_receiver(bootstrap):
    receiver = ProtectedProviderCoordinator.__new__(ProtectedProviderCoordinator)
    receiver._pid, receiver.bootstrap = os.getpid(), bootstrap
    receiver._received_key, receiver._received_intakes = object(), {}
    receiver._condition = threading.Condition(threading.RLock())
    receiver._ledger = _WorkLedger()
    journal = ProviderEffectJournal.__new__(ProviderEffectJournal)
    journal._bootstrap = bootstrap
    journal._store = cast("Any", SimpleNamespace(require_known=lambda: None))
    receiver.journal = journal  # Explicit unit qualification substitute; no effect grants.
    return receiver


def cleanup(process, loop):
    for received in loop._received_intakes.values():
        received.close()
    loop.close(timeout=3)
    if process.poll() is None:
        process.kill()
        process.wait(timeout=5)
    for stream in (process.stdin, process.stdout, process.stderr):
        if stream is not None:
            stream.close()


@pytest.mark.parametrize("mode", ["normal", "session-committed-execution"])
def test_full_context_receipt_claim_survives_sender_exit_and_disconnect(local_endpoint, mode):
    process = child(local_endpoint)
    bootstrap, request, context = fixture_scope()
    receiver, observed = fixture_receiver(bootstrap), []

    def receive(actual):
        assert type(actual) is ReceivedProviderIntake
        receiver._received_intakes[id(actual)] = actual
        actual._claim(receiver, _key=receiver._received_key)
        with actual._claimed_guard(receiver, _key=receiver._received_key):
            observed.append(actual)
        return reply(actual.message)

    loop = ipc._BrokerLoop(
        ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
        (replace(peer(process), controller_id=request.controller_id),),
        lambda _value: None,
        lambda *_args: pytest.fail("legacy execution"),
        bootstrap=bootstrap,
        receive_execution=receive,
    )
    try:
        frame = encode_execution_intake(request, context)
        send(process, mode=mode, frame=frame)
        result = ipc.decode_reply(base64.b64decode(line(process)))
        assert result == reply(request)
        finish(process)
        actual = observed[0]
        assert actual.intake == decode_execution_intake(frame)
        assert frame[4:] == actual.intake.canonical_bytes
        assert actual.context.canonical_bytes == context.canonical_bytes
        assert actual.selected_epoch == bootstrap.admission_epoch()
        assert actual.receiver_process[0] == os.getpid()
        facts = json.loads(actual.peer_binding)
        assert facts["pid"] == process.pid
        assert "pidfd" not in actual.peer_binding.decode()
        assert loop._reserved >= len(actual.intake.canonical_bytes)
        with actual.commit_guard():
            actual.validate_retained()  # Peer exit retains provenance, never a stop grant.
        with pytest.raises(ValueError, match="transport-peer-exited"):
            actual.validate()  # A dead peer cannot admit new preparation.
        assert not any(hasattr(actual, name) for name in ("release_effect", "finish_sql", "ready"))
    finally:
        cleanup(process, loop)


@pytest.mark.parametrize("failure", ["unclaimed", "callback", "epoch"])
def test_callback_or_epoch_failure_retains_actual_owner_and_charge(local_endpoint, failure):
    process = child(local_endpoint)
    bootstrap, request, context = fixture_scope()
    entered, holders = threading.Event(), []

    def receive(actual):
        holders.append(actual)
        entered.set()
        if failure == "callback":
            reason = "owned callback failed"
            raise RuntimeError(reason)
        return reply(actual.message)  # Unclaimed receipt never becomes healthy success.

    if failure == "epoch":
        bootstrap.admission_epoch = lambda: b"different selected epoch"
    loop = ipc._BrokerLoop(
        ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
        (replace(peer(process), controller_id=request.controller_id),),
        lambda _value: None,
        lambda *_args: pytest.fail("legacy execution"),
        bootstrap=bootstrap,
        receive_execution=receive,
    )
    try:
        send(process, frame=encode_execution_intake(request, context))
        result = ipc.decode_reply(base64.b64decode(line(process)))
        assert result.phase == "uncertain"
        finish(process)
        assert len(loop._received_intakes) == 1
        actual = next(iter(loop._received_intakes.values()))
        assert actual._peer_pin.descriptor >= 0
        assert loop._reserved > 0
        assert bool(holders) == (failure != "epoch")
    finally:
        cleanup(process, loop)


def test_normal_loop_refuses_bare_execute1_without_dispatch(local_endpoint):
    process = child(local_endpoint)
    dispatched = []
    loop = ipc._BrokerLoop(
        ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
        (peer(process),),
        lambda _value: None,
        lambda *_args: dispatched.append(True) or reply(message()),
    )
    try:
        send(process, frame=ipc.encode_request(message("execute")))
        assert line(process) == "CLOSED"
        finish(process)
        assert not dispatched
        assert not loop._received_intakes
    finally:
        cleanup(process, loop)


def test_received_owner_refuses_data_or_unrelated_construction():
    with pytest.raises(ValueError, match="provider-received-intake-unverified"):
        ReceivedProviderIntake(cast("ipc._BrokerLoop", {}), cast("ipc._Work", {}), _key=object())


@pytest.mark.parametrize("boundary", ["first-stat", "close"])
def test_peer_slot_loss_retains_actual_replacement_and_refuses_new_opens(
    tmp_path, monkeypatch, boundary
):
    native_stat, native_close = os.fstat, os.close
    descriptor = os.pidfd_open(os.getpid(), 0)
    canary = tmp_path / "owned-canary"
    replacement, owner = -1, None

    def replace(number):
        nonlocal replacement
        native_close(number)
        replacement = os.open(canary, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        assert replacement == number
        reason = "injected owned slot reused before native error"
        raise OSError(reason)

    try:
        if boundary == "first-stat":

            def stat(number):
                return (
                    replace(number)
                    if number == descriptor and replacement < 0
                    else native_stat(number)
                )

            monkeypatch.setattr(ipc.os, "fstat", stat)
            with pytest.raises(ipc.ProviderPeerCustodyError) as error:
                ipc._PeerPin(cast("ipc.ProtectedProviderPeer", SimpleNamespace()), descriptor)
            owner = error.value.owner
        else:
            owner = ipc._PeerPin(cast("ipc.ProtectedProviderPeer", SimpleNamespace()), descriptor)

            def close(number):
                return (
                    replace(number)
                    if number == descriptor and replacement < 0
                    else native_close(number)
                )

            monkeypatch.setattr(ipc.os, "close", close)
            with pytest.raises(ipc.ProviderPeerCustodyError):
                owner.close()
        assert owner is not None
        assert descriptor in owner._uncertain
        assert native_stat(replacement).st_ino == canary.stat().st_ino
        monkeypatch.setattr(ipc.os, "fstat", native_stat)
        monkeypatch.setattr(ipc.os, "close", native_close)
        with pytest.raises(ipc.ProviderTransportError):
            owner._read_proc(Path("/proc/self/stat"))
        with pytest.raises(ipc.ProviderTransportError):
            owner.close()
        assert native_stat(replacement).st_ino == canary.stat().st_ino
    finally:
        monkeypatch.setattr(ipc.os, "fstat", native_stat)
        monkeypatch.setattr(ipc.os, "close", native_close)
        if owner is not None:
            ipc._PIN_OWNERS.discard(owner)  # Test alone owns/quarantines replacement cleanup.
        if replacement >= 0:
            native_close(replacement)
        elif owner is not None:
            owner.close()


def test_received_claim_rejects_arbitrary_receiver_and_wrong_registry(local_endpoint):
    process = child(local_endpoint)
    bootstrap, request, context = fixture_scope()
    observed = []

    def receive(actual):
        observed.append(actual)
        with pytest.raises(ReceivedProviderIntakeError):
            actual._claim(cast("ProtectedProviderCoordinator", SimpleNamespace()), _key=object())
        other = fixture_receiver(bootstrap)
        with pytest.raises(ReceivedProviderIntakeError):
            actual._claim(other, _key=other._received_key)
        return reply(actual.message)

    loop = ipc._BrokerLoop(
        ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
        (replace(peer(process), controller_id=request.controller_id),),
        lambda _value: None,
        lambda *_args: pytest.fail("legacy execution"),
        bootstrap=bootstrap,
        receive_execution=receive,
    )
    try:
        send(process, frame=encode_execution_intake(request, context))
        assert ipc.decode_reply(base64.b64decode(line(process))).phase == "uncertain"
        finish(process)
        assert observed
        assert not observed[0].claimed
    finally:
        cleanup(process, loop)


@pytest.mark.parametrize(
    "mode",
    ["session-execution", "session-replace", "inherited", "split-inherited", "rights", "slow"],
)
def test_execute2_real_sessions_sender_chunks_and_rights(local_endpoint, mode):
    process = child(local_endpoint)
    bootstrap, request, context = fixture_scope()
    receiver, observed = fixture_receiver(bootstrap), []

    def receive(actual):
        receiver._received_intakes[id(actual)] = actual
        actual._claim(receiver, _key=receiver._received_key)
        observed.append(actual)
        return reply(actual.message)

    loop = ipc._BrokerLoop(
        ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
        (replace(peer(process), controller_id=request.controller_id),),
        lambda _value: None,
        lambda value, _peer: reply(value),
        bootstrap=bootstrap,
        receive_execution=receive,
        timeout=0.3,
    )
    try:
        send(process, mode=mode, frame=encode_execution_intake(request, context))
        first = line(process)
        if mode.startswith("session"):
            assert ipc.decode_reply(base64.b64decode(first)) == reply(request)
            if mode == "session-replace":
                assert line(process) == "POISONED"
            assert len(observed) == 1
        else:
            assert first in {"CLOSED", "DONE"}
            assert not observed
        finish(process)
    finally:
        cleanup(process, loop)


def peer_binding_document() -> dict[str, Any]:
    names = ("cgroup", "ipc", "mnt", "net", "pid", "user", "uts")
    return {
        "profile": "native",
        "qualification_digest": "a" * 64,
        "controller_id": "11111111-1111-4111-8111-111111111111",
        "selection_digest": "b" * 64,
        "epoch_digest": "c" * 64,
        "boot_id": "22222222-2222-4222-8222-222222222222",
        "pid": 111,
        "start_ticks": 1,
        "uid": 1000,
        "gid": 1000,
        "groups": [1000],
        "cgroup": "/example.service",
        "namespaces": [[name, 1, index + 1] for index, name in enumerate(names)],
        "security_label_base64": base64.b64encode(b"test_u:test_r:test_t:s0").decode(),
        "endpoint_identity": [1, 2, 0o140660, 0, 1000, 1],
        "receiver_process": [222, 2],
        "receiver_namespaces": [[name, 2, index + 1] for index, name in enumerate(names)],
    }


@pytest.mark.parametrize(
    "change",
    [
        "extra",
        "missing",
        "uuid",
        "digest",
        "label",
        "pid",
        "socket",
        "namespace",
        "receiver",
        "empty-namespace",
        "nonarray-namespace",
    ],
)
def test_peer_binding_is_closed_inert_data(change):
    value = peer_binding_document()
    raw = canonical(value)
    assert decode_peer_binding(raw) == value
    if change == "extra":
        value["unknown"] = None
    elif change == "missing":
        del value["profile"]
    elif change == "uuid":
        value["boot_id"] = "bad"
    elif change == "digest":
        value["epoch_digest"] = "c" * 63
    elif change == "label":
        value["security_label_base64"] = "%%%"
    elif change == "pid":
        value["pid"] = True
    elif change == "socket":
        value["endpoint_identity"][2] = 0o100660
    elif change == "namespace":
        value["namespaces"][0][2] = True
    elif change == "receiver":
        value["receiver_namespaces"][0][0] = "other"
    elif change == "empty-namespace":
        value["namespaces"][0] = []
    elif change == "nonarray-namespace":
        value["namespaces"][0] = "mnt"
    with pytest.raises(ProviderPeerBindingError):
        decode_peer_binding(canonical(value))


def test_intake_capacity_refuses_before_decoder_or_callback(local_endpoint, monkeypatch):
    process = child(local_endpoint)
    bootstrap, request, context = fixture_scope()
    frame = encode_execution_intake(request, context)
    monkeypatch.setattr(
        ipc, "MAX_REQUEST_MEMORY", 4 * (len(frame) - 4) + ipc._RECEIVED_METADATA_BYTES - 1
    )

    def refused(_frame):
        pytest.fail("decoder ran beyond reserved budget")

    monkeypatch.setattr(ipc, "decode_execution_intake", refused)
    loop = ipc._BrokerLoop(
        ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
        (replace(peer(process), controller_id=request.controller_id),),
        lambda _value: None,
        lambda *_args: pytest.fail("callback ran beyond budget"),
        bootstrap=bootstrap,
    )
    try:
        send(process, frame=frame)
        assert line(process) == "CLOSED"
        finish(process)
        assert not loop._received_intakes
        assert loop._reserved == 0
    finally:
        cleanup(process, loop)


def test_rejected_rights_ambiguous_close_retains_replacement(tmp_path, monkeypatch):
    reader, writer = socket.socketpair()
    reader.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    original = os.open(tmp_path / "owned", os.O_CREAT | os.O_RDWR | os.O_EXCL, 0o600)
    native_stat, native_close = os.fstat, os.close
    replacement, held = -1, None

    def fail(number):
        nonlocal replacement
        if (
            number != original
            and replacement < 0
            and Path(f"/proc/self/fd/{number}").readlink() == tmp_path / "owned"
        ):
            native_close(number)
            replacement = os.open(tmp_path / "owned", os.O_RDWR | os.O_CLOEXEC)
            assert replacement == number
            reason = "injected received-rights close ambiguity"
            raise OSError(reason)
        return native_close(number)

    try:
        writer.sendmsg(
            [b"x"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [original]))]
        )
        monkeypatch.setattr(ipc.os, "close", fail)
        with pytest.raises(ipc.UnexpectedRightsCustodyError) as error:
            ipc._recv(reader, 1, (os.getpid(), os.getuid(), os.getgid()))
        held = error.value.owner
        monkeypatch.setattr(ipc.os, "close", native_close)
        assert replacement in held._uncertain
        assert native_stat(replacement).st_ino == native_stat(original).st_ino
        with pytest.raises(ipc.ProviderTransportError):
            ipc._pins_known()
    finally:
        monkeypatch.setattr(ipc.os, "close", native_close)
        if held is not None:
            ipc._UNCERTAIN_RIGHTS.remove(held)  # Only test owns explicit replacement cleanup.
        for number in (replacement, original):
            if number >= 0:
                native_close(number)
        reader.close()
        writer.close()


@pytest.mark.parametrize("boundary", ["dup", "poll"])
def test_peer_native_ambiguity_blocks_fresh_work_without_closing_replacement(
    tmp_path, monkeypatch, boundary
):
    descriptor = os.pidfd_open(os.getpid(), 0)
    pin = ipc._PeerPin(cast("ipc.ProtectedProviderPeer", SimpleNamespace()), descriptor)
    native_dup, native_close = os.dup, os.close
    actual, held = -1, None

    def duplicated(_number):
        nonlocal actual
        actual = native_dup(descriptor)
        reason = "native duplicate returned unknown ownership"
        raise OSError(reason)

    class Poll:
        def register(self, number, _flags):
            assert number == descriptor

        def poll(self, _timeout):
            nonlocal actual
            native_close(descriptor)
            actual = os.pidfd_open(os.getpid(), 0)
            assert actual == descriptor
            reason = "pidfd poll lost its actual descriptor boundary"
            raise OSError(reason)

    try:
        if boundary == "dup":
            monkeypatch.setattr(ipc.os, "dup", duplicated)
            with pytest.raises(ipc.ProviderPeerCustodyError) as error:
                ipc._PeerPin._allocate(pin.expected, ipc.os.dup, descriptor)
            held = error.value.owner
            assert held._opaque
        else:
            monkeypatch.setattr(ipc.select, "poll", Poll)
            with pytest.raises(ipc.ProviderPeerCustodyError) as error:
                pin._live_peer()
            held = error.value.owner
            assert descriptor in held._uncertain
        assert os.fstat(actual)
        with pytest.raises(ipc.ProviderTransportError):
            pin._read_proc(Path("/proc/self/stat"))
    finally:
        monkeypatch.setattr(ipc.os, "dup", native_dup)
        if held is not None:
            ipc._PIN_OWNERS.discard(held)
        ipc._PIN_OWNERS.discard(pin)
        if actual >= 0:
            native_close(actual)
        if boundary == "dup":
            pin.close()


def test_actual_fork_refuses_peer_mutex_before_waiting():
    source = r"""
import os,select,sys,threading,types
pkg=types.ModuleType('hfcache');pkg.__path__=sys.argv[1:];sys.modules['hfcache']=pkg
from hfcache import storage_provider_transport as module
pin=module._PeerPin(types.SimpleNamespace(),os.pidfd_open(os.getpid(),0))
entered,release=threading.Event(),threading.Event()
def hold():
 with pin._mutex:entered.set();release.wait(5)
thread=threading.Thread(target=hold);thread.start();assert entered.wait(2)
r,w=os.pipe();pid=os.fork()
if pid==0:
 try:
  pin.validate()
 except module.ProviderTransportError:os.write(w,b'R');os._exit(0)
 os._exit(2)
try:
 assert select.select([r],[],[],2)[0], 'fork waited for inherited mutex'
 assert os.read(r,1)==b'R'
 assert os.waitpid(pid,0)[1]==0
finally:
 release.set();thread.join(2);pin.close();os.close(r);os.close(w)
"""
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            source,
            str(Path(ipc.__file__).parent),
            str(Path(bootstrap_module.__file__).parent),
        ],
        capture_output=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode()


@pytest.mark.parametrize("boundary", ["first-stat", "close", "changed-slot", "proc-first-stat"])
def test_client_session_known_close_and_initial_metadata_retain_replacement(  # noqa: PLR0915 - four actual transitions share bounded cleanup
    tmp_path, monkeypatch, boundary
):
    # The concrete client class is explicit unit setup; descriptors/slot reuse
    # are real. No Root endpoint or stopped/effect authority is substituted.
    session = ipc.ProviderBrokerSession.__new__(ipc.ProviderBrokerSession)
    session._pid, session._active, session._peerfd = os.getpid(), True, -1
    session._mutex = threading.RLock()
    session._endpoint = cast("Any", SimpleNamespace(parent=-1))
    custody = ipc._ClientPin(session)
    session._custody = custody
    native_stat, native_close, native_pidfd = os.fstat, os.close, os.pidfd_open
    descriptor, replacement = -1, -1
    canary = tmp_path / "client-canary"

    def fault(number):
        nonlocal replacement
        native_close(number)
        if boundary == "proc-first-stat":
            replacement = os.open("/proc/self/stat", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        else:
            replacement = os.open(canary, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        assert replacement == number
        reason = "client native slot changed before failure"
        raise OSError(reason)

    def remember(pid, flags):
        nonlocal descriptor
        descriptor = native_pidfd(pid, flags)
        return descriptor

    try:
        if boundary == "first-stat":
            monkeypatch.setattr(ipc.os, "pidfd_open", remember)

            def stat(number):
                return (
                    fault(number)
                    if number == descriptor and replacement < 0
                    else native_stat(number)
                )

            monkeypatch.setattr(ipc.os, "fstat", stat)
            with pytest.raises(ipc.ProviderClientCustodyError) as error:
                custody.open_pidfd(os.getpid())
            assert error.value.owner is custody
        else:
            descriptor = custody.open_pidfd(os.getpid())
            session._peerfd = descriptor
            if boundary == "proc-first-stat":

                def stat(number):
                    if number != descriptor and replacement < 0:
                        return fault(number)
                    return native_stat(number)

                monkeypatch.setattr(ipc.os, "fstat", stat)
                with pytest.raises(ipc.ProviderClientCustodyError):
                    custody._read_proc(Path("/proc/self/stat"))
            else:
                if boundary == "close":

                    def close(number):
                        return (
                            fault(number)
                            if number == descriptor and replacement < 0
                            else native_close(number)
                        )

                    monkeypatch.setattr(ipc.os, "close", close)
                else:
                    native_close(descriptor)
                    replacement = os.open(canary, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
                    assert replacement == descriptor
                with pytest.raises(ipc.ProviderClientCustodyError):
                    session.close()
        monkeypatch.setattr(ipc.os, "fstat", native_stat)
        monkeypatch.setattr(ipc.os, "close", native_close)
        monkeypatch.setattr(ipc.os, "pidfd_open", native_pidfd)
        assert replacement in custody._uncertain
        assert native_stat(replacement)
        with pytest.raises(ipc.ProviderTransportError):
            custody._read_proc(Path("/proc/self/stat"))
        with pytest.raises(ipc.ProviderTransportError):
            session.close()
        with pytest.raises(ipc.ProviderTransportError):
            session.close()
        assert native_stat(replacement)
    finally:
        monkeypatch.setattr(ipc.os, "fstat", native_stat)
        monkeypatch.setattr(ipc.os, "close", native_close)
        monkeypatch.setattr(ipc.os, "pidfd_open", native_pidfd)
        ipc._CLIENT_PINS.discard(custody)  # Test owns explicit quarantined-slot cleanup.
        if replacement >= 0:
            native_close(replacement)
        for number in tuple(custody._owned):
            native_close(number)


@pytest.mark.parametrize("action", ["close", "evict"])
def test_callback_cannot_return_healthy_receipt_after_losing_native_transfer(
    local_endpoint, action
):
    process = child(local_endpoint)
    bootstrap, request, context = fixture_scope()
    receiver = fixture_receiver(bootstrap)

    def receive(actual):
        receiver._received_intakes[id(actual)] = actual
        actual._claim(receiver, _key=receiver._received_key)
        if action == "close":
            actual.close()
        else:
            receiver._received_intakes.pop(id(actual))
        return reply(actual.message)

    loop = ipc._BrokerLoop(
        ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
        (replace(peer(process), controller_id=request.controller_id),),
        lambda _value: None,
        lambda *_args: pytest.fail("legacy execution"),
        bootstrap=bootstrap,
        receive_execution=receive,
    )
    try:
        send(process, frame=encode_execution_intake(request, context))
        assert ipc.decode_reply(base64.b64decode(line(process))).phase == "uncertain"
        finish(process)
        assert len(loop._received_intakes) == 1
        assert loop._reserved > 0
    finally:
        cleanup(process, loop)


def test_client_initial_socket_identity_loss_retains_actual_socket_object(tmp_path, monkeypatch):
    session = ipc.ProviderBrokerSession.__new__(ipc.ProviderBrokerSession)
    custody = ipc._ClientPin(session)
    native_stat, native_close = os.fstat, os.close
    replacement = -1
    canary = tmp_path / "socket-replacement"

    def fail(number):
        nonlocal replacement
        info = native_stat(number)
        if replacement < 0 and stat.S_ISSOCK(info.st_mode):
            native_close(number)
            replacement = os.open(canary, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            assert replacement == number
            reason = "socket object lost initial metadata after FD reuse"
            raise OSError(reason)
        return info

    try:
        monkeypatch.setattr(ipc.os, "fstat", fail)
        with pytest.raises(ipc.ProviderClientCustodyError) as error:
            custody.create_socket()
        assert error.value.owner is custody
        monkeypatch.setattr(ipc.os, "fstat", native_stat)
        assert replacement in custody._uncertain
        assert replacement in custody._sockets
        with pytest.raises(ipc.ProviderClientCustodyError):
            custody.close()
        gc.collect()
        assert native_stat(replacement).st_ino == canary.stat().st_ino
    finally:
        monkeypatch.setattr(ipc.os, "fstat", native_stat)
        # The fixture owns the replacement, and explicitly prevents the retained
        # old socket object destructor from numerically closing that replacement.
        for value in custody._sockets.values():
            value.detach()
        ipc._CLIENT_PINS.discard(custody)
        if replacement >= 0:
            native_close(replacement)


def test_public_server_requires_actual_receiver_before_protected_metadata(
    local_endpoint, monkeypatch
):
    bootstrap, _, _ = fixture_scope()
    opened = []

    def forbidden():
        opened.append(True)

    cast("Any", bootstrap).validate_protected_inputs = forbidden
    monkeypatch.setattr(ipc.os, "getresuid", lambda: (0, 0, 0))  # Unit qualification only.
    with pytest.raises(ipc.ProviderTransportError, match="transport-receiver-required"):
        ipc.ProviderBrokerServer(bootstrap, (), lambda *_args: reply(message()))
    assert not opened
    assert not local_endpoint.exists()


@contextmanager
def lost_owned_journal_slot(tmp_path, monkeypatch):
    # Actual local allocation, close and replacement. No Root/NFS qualification.
    original, replacement = tmp_path / "owned-journal-slot", tmp_path / "slot-replacement"
    slot = journal_module._JournalSlot(original, os.O_CREAT | os.O_EXCL | os.O_RDWR)
    number = slot.descriptor
    native_close = os.close
    actual = -1

    def lose(descriptor):
        nonlocal actual
        if descriptor == number:
            native_close(descriptor)
            actual = os.open(replacement, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            assert actual == number
            reason = "owned journal close ambiguity after FD reuse"
            raise OSError(reason)
        return native_close(descriptor)

    try:
        with monkeypatch.context() as change:
            change.setattr(journal_module.os, "close", lose)
            with pytest.raises(journal_module.ProviderJournalCustodyError):
                slot.close()
        assert journal_module._FD_UNCERTAIN[number] is slot
        yield slot
    finally:
        journal_module._FD_UNCERTAIN.pop(number, None)  # Only this fixture owns recovery cleanup.
        if actual >= 0:
            native_close(actual)


def test_registered_journal_loss_refuses_before_first_endpoint_bind(
    local_endpoint, tmp_path, monkeypatch
):
    bootstrap, _, _ = fixture_scope()
    receiver = fixture_receiver(bootstrap)
    path = tmp_path / "actual-journal"
    path.mkdir(mode=0o700)
    store = journal_module._JournalStore(path, owner_uid=os.getuid())
    receiver.journal._store = store
    endpoint = ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid())
    native_open, opened = os.open, []

    def observe(*args, **kwargs):
        opened.append(args[0])
        return native_open(*args, **kwargs)

    try:
        with lost_owned_journal_slot(tmp_path, monkeypatch):
            with monkeypatch.context() as change:
                change.setattr(ipc.os, "open", observe)
                with pytest.raises(
                    journal_module.ProviderJournalError, match="descriptor-uncertain"
                ):
                    ipc._BrokerLoop(
                        endpoint,
                        (),
                        lambda _value: None,
                        lambda *_args: reply(message()),
                        bootstrap=bootstrap,
                        receiver=receiver,
                    )
            assert not opened
            assert not local_endpoint.exists()
    finally:
        endpoint.close()
        store.close()


def test_known_business_hold_and_closed_receipt_do_not_fake_descriptor_loss(
    local_endpoint, tmp_path
):
    process = child(local_endpoint)
    bootstrap, request, context = fixture_scope()
    receiver = fixture_receiver(bootstrap)
    path = tmp_path / "known-held-journal"
    path.mkdir(mode=0o700)
    store = journal_module._JournalStore(path, owner_uid=os.getuid())
    receiver.journal._store = store
    observed = []

    def receive(actual):
        receiver._received_intakes[id(actual)] = actual
        actual._claim(receiver, _key=receiver._received_key)
        observed.append(actual)
        return reply(actual.message)

    loop = ipc._BrokerLoop(
        ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
        (replace(peer(process), controller_id=request.controller_id),),
        lambda _value: None,
        lambda *_args: pytest.fail("legacy execution"),
        bootstrap=bootstrap,
        receive_execution=receive,
        receiver=receiver,
    )
    try:
        send(process, frame=encode_execution_intake(request, context))
        assert ipc.decode_reply(base64.b64decode(line(process))) == reply(request)
        finish(process)
        store._tainted = True  # Logical incomplete history; actual descriptor/OFD remains known.
        receiver._accepting = False
        observed[0]._failed = True
        loop._custody_known()  # No current permission, live peer, effect or stopped inference.
        observed[0].close()
        loop._custody_known()  # Healthy retirement is distinct from numeric uncertainty.
    finally:
        cleanup(process, loop)
        store.close()


def test_registered_receiver_cannot_be_substituted_by_same_bootstrap_peer(local_endpoint):
    process = child(local_endpoint)
    bootstrap, request, context = fixture_scope()
    original, other = fixture_receiver(bootstrap), fixture_receiver(bootstrap)

    def receive(actual):
        other._received_intakes[id(actual)] = actual
        with pytest.raises(ReceivedProviderIntakeError):
            actual._claim(other, _key=other._received_key)
        return reply(actual.message)

    loop = ipc._BrokerLoop(
        ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
        (replace(peer(process), controller_id=request.controller_id),),
        lambda _value: None,
        lambda *_args: pytest.fail("legacy execution"),
        bootstrap=bootstrap,
        receive_execution=receive,
        receiver=original,
    )
    try:
        send(process, frame=encode_execution_intake(request, context))
        assert ipc.decode_reply(base64.b64decode(line(process))).phase == "uncertain"
        finish(process)
        assert all(not value.claimed for value in loop._received_intakes.values())
    finally:
        cleanup(process, loop)
