"""Real owned Unix/pidfd bridge tests with explicit protected role substitutions."""

import array
import fcntl
import importlib.util
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import host_peer, host_policy
from hfcache import host_protocol as protocol

F_DUPFD_QUERY = 1027


@pytest.fixture
def fixed_bridge(tmp_path, monkeypatch):
    address = str(tmp_path / "custody.sock")
    monkeypatch.setattr(protocol, "_CUSTODY_ADDRESS", address)

    def owned_root_role(credentials):
        assert credentials.uid == os.getuid()
        assert credentials.gid == os.getgid()

    monkeypatch.setattr(protocol, "_require_custody_root", owned_root_role)
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        protocol.configure_rootless_custody_listener(listener)
        listener.settimeout(3)
        listener.bind(address)
        listener.listen(1)
        yield listener


@contextmanager
def bridge(listener):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
        client.settimeout(3)
        client.connect(listener.getsockname())
        with listener.accept()[0] as helper:
            yield client, helper


@contextmanager
def original_exchange(context):
    helper, api = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    with helper, api:
        protocol.configure_listener(helper)
        request = protocol.HostRequest("a" * 32, "status")
        protocol.send_frame(api, request.wire(), deadline=time.monotonic() + 1)
        api.shutdown(socket.SHUT_WR)
        with protocol.receive_exchange(helper, lambda _peer, _seconds: context) as exchange:
            yield exchange


def expected(channel):
    observed = protocol.PeerCredentials.from_socket(channel)
    proc = Path(f"/proc/{observed.pid}")
    birth = int((proc / "stat").read_bytes().rpartition(b") ")[2].split()[19])
    group = (proc / "cgroup").read_text().removeprefix("0::").rstrip("\n")
    label = channel.getsockopt(socket.SOL_SOCKET, 31, 1024).rstrip(b"\0")
    return protocol.RootlessCustodyPeer(observed.pid, birth, group, label)


def retained(exchange):
    return exchange.retain_rootless_custody(
        exchange.context, observation_deadline_ns=time.monotonic_ns() + 3_000_000_000
    )


def test_actual_descriptor_loan_is_original_ofd_and_one_use(fixed_bridge):
    api, provider = socket.socketpair()
    with api, provider, original_exchange(object()) as exchange, ThreadPoolExecutor(1) as workers:
        candidate = retained(exchange)
        target = protocol.LivePeer(provider)
        try:
            with bridge(fixed_bridge) as (client, helper):
                deadline = time.monotonic() + 2
                send = workers.submit(candidate.export, helper, expected(helper), deadline=deadline)
                received = protocol.request_rootless_custody(
                    client, expected(client), target, deadline=deadline
                )
                send.result(3)
            try:
                with received.borrow() as descriptor:
                    assert fcntl.fcntl(descriptor, F_DUPFD_QUERY, exchange.peer.pidfd) == 1
                    assert fcntl.fcntl(descriptor, F_DUPFD_QUERY, target.pidfd) == 0
                    assert fcntl.fcntl(descriptor, fcntl.F_GETFD) == fcntl.FD_CLOEXEC
                    with pytest.raises(protocol.HostProtocolError):
                        received.close()
                with bridge(fixed_bridge) as (_, helper), pytest.raises(protocol.HostProtocolError):
                    candidate.export(helper, expected(helper), deadline=time.monotonic() + 1)
            finally:
                received.close()
        finally:
            target.close()


@pytest.mark.parametrize("mode", ["wrong-challenge", "missing-fd", "unexpected-fd", "wrong-op"])
def test_actual_packet_refuses_bad_or_extra_controls(fixed_bridge, mode):
    left, right = socket.socketpair()
    deadline = time.monotonic() + 2
    with (
        left,
        right,
        bridge(fixed_bridge) as (client, helper),
        original_exchange(object()) as exchange,
    ):
        candidate = retained(exchange)
        target = protocol.LivePeer(right)
        try:
            if mode in {"unexpected-fd", "wrong-op"}:
                _bad_request(candidate, (client, helper), exchange.peer.pidfd, deadline, mode)
            else:
                with ThreadPoolExecutor(1) as workers:
                    offered = workers.submit(_bad_response, helper, exchange.peer.pidfd, mode)
                    with pytest.raises(protocol.HostProtocolError):
                        protocol.request_rootless_custody(
                            client, expected(client), target, deadline=deadline
                        )
                    offered.result(3)
        finally:
            target.close()


def _bad_request(candidate, channels, original, deadline, mode):
    client, helper = channels
    tag = protocol._CUSTODY_REQUEST_TAG if mode == "unexpected-fd" else b"HFX1"
    controls = []
    if mode == "unexpected-fd":
        controls.append((socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [original])))
    raw = protocol._CUSTODY_REQUEST.pack(tag, b"x" * 32)
    before = len(list(Path("/proc/self/fd").iterdir()))
    assert client.sendmsg([raw], controls) == len(raw)
    with pytest.raises(protocol.HostProtocolError):
        candidate.export(helper, expected(helper), deadline=deadline)
    assert not candidate._spent
    assert len(list(Path("/proc/self/fd").iterdir())) == before


def _bad_response(helper, original, mode):
    helper.settimeout(2)
    _, challenge = protocol._CUSTODY_REQUEST.unpack(helper.recv(protocol._CUSTODY_REQUEST.size))
    controls = []
    if mode == "wrong-challenge":
        challenge = bytes([challenge[0] ^ 1]) + challenge[1:]
        controls.append((socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [original])))
    raw = protocol._CUSTODY_REPLY.pack(
        protocol._CUSTODY_REPLY_TAG, challenge, time.monotonic_ns() + 1_000_000_000
    )
    assert helper.sendmsg([raw], controls) == len(raw)


@pytest.mark.parametrize("drift", ["pid", "birth", "group", "selinux"])
def test_protected_bridge_peer_is_exact_before_first_request(fixed_bridge, drift):
    left, right = socket.socketpair()
    with left, right, bridge(fixed_bridge) as (client, helper):
        target = protocol.LivePeer(right)
        value = expected(client)
        substitutes = {
            "pid": replace(value, pid=value.pid + 1),
            "birth": replace(value, start_ticks=value.start_ticks + 1),
            "group": replace(value, cgroup=value.cgroup + "/foreign"),
            "selinux": replace(value, security_label=b"foreign_label"),
        }
        try:
            with pytest.raises(protocol.HostProtocolError):
                protocol.request_rootless_custody(
                    client, substitutes[drift], target, deadline=time.monotonic() + 1
                )
            helper.settimeout(0)
            with pytest.raises(BlockingIOError):
                helper.recv(1)
        finally:
            target.close()


def test_pidfd_for_a_different_actual_api_process_is_rejected(fixed_bridge, tmp_path):
    address = str(tmp_path / "api.sock")
    child_code = """import socket, sys
with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as s:
    s.connect(sys.argv[1]); sys.stdin.readline()
"""
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        listener.settimeout(3)
        listener.bind(address)
        listener.listen(1)
        with subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", "-c", child_code, address], stdin=subprocess.PIPE
        ) as child:
            try:
                _reject_different_process(fixed_bridge, listener)
            finally:
                if child.poll() is None:
                    child.terminate()


def _reject_different_process(fixed_bridge, listener):
    with listener.accept()[0] as actual, original_exchange(object()) as exchange:
        target = protocol.LivePeer(actual)
        try:
            with bridge(fixed_bridge) as (client, helper), ThreadPoolExecutor(1) as workers:
                candidate = retained(exchange)
                deadline = time.monotonic() + 2
                send = workers.submit(candidate.export, helper, expected(helper), deadline=deadline)
                with pytest.raises(protocol.HostProtocolError):
                    protocol.request_rootless_custody(
                        client, expected(client), target, deadline=deadline
                    )
                send.result(3)
        finally:
            target.close()


def test_closed_original_exchange_cannot_export(fixed_bridge):
    with original_exchange(object()) as exchange:
        candidate = retained(exchange)
    with bridge(fixed_bridge) as (client, helper):
        raw = protocol._CUSTODY_REQUEST.pack(protocol._CUSTODY_REQUEST_TAG, b"x" * 32)
        assert client.send(raw) == len(raw)
        with pytest.raises(protocol.HostProtocolError):
            candidate.export(helper, expected(helper), deadline=time.monotonic() + 1)
        assert not candidate._spent


def test_same_real_api_process_owns_both_inputs_until_child_exit(fixed_bridge, tmp_path):
    helper_path, api_path = tmp_path / "helper.sock", tmp_path / "api.sock"
    request = protocol.encode_object(protocol.HostRequest("a" * 32, "status").wire()).hex()
    code = """import socket, sys
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as h:
    h.connect(sys.argv[1])
    body = bytes.fromhex(sys.argv[3])
    h.sendall(len(body).to_bytes(4, 'big') + body)
    h.shutdown(socket.SHUT_WR)
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as a:
        a.connect(sys.argv[2])
        sys.stdin.readline()
"""
    with (
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as helper,
        socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as api,
    ):
        protocol.configure_listener(helper)
        for listener, name in ((helper, helper_path), (api, api_path)):
            listener.settimeout(3)
            listener.bind(str(name))
            listener.listen(1)
        with subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                code,
                str(helper_path),
                str(api_path),
                request,
            ],
            stdin=subprocess.PIPE,
        ) as child:
            try:
                _capture_owned_child(helper, api, fixed_bridge, child)
            finally:
                if child.poll() is None:
                    child.terminate()


def _capture_owned_child(helper, api, fixed_bridge, child):
    with (
        helper.accept()[0] as original,
        api.accept()[0] as accepted,
        protocol.receive_exchange(original, lambda _peer, _deadline: object()) as exchange,
        ThreadPoolExecutor(1) as workers,
    ):
        target = protocol.LivePeer(accepted)
        try:
            assert exchange.peer.credentials.pid == child.pid
            assert target.credentials.pid == child.pid
            with bridge(fixed_bridge) as (client, bridge_peer):
                candidate = retained(exchange)
                deadline = time.monotonic() + 2
                send = workers.submit(
                    candidate.export, bridge_peer, expected(bridge_peer), deadline=deadline
                )
                receipt = protocol.request_rootless_custody(
                    client, expected(client), target, deadline=deadline
                )
                send.result(3)
            try:
                with receipt.borrow() as descriptor:
                    assert fcntl.fcntl(descriptor, F_DUPFD_QUERY, exchange.peer.pidfd) == 1
                child.stdin.write(b"exit\n")
                child.stdin.flush()
                assert child.wait(3) == 0
                with pytest.raises(protocol.HostProtocolError), receipt.borrow():
                    pytest.fail("expired actual API pidfd was borrowed")
            finally:
                receipt.close()
        finally:
            target.close()


def test_expired_observation_is_not_an_export_attempt(fixed_bridge):
    with original_exchange(object()) as exchange, bridge(fixed_bridge) as (client, helper):
        candidate = retained(exchange)
        candidate._inspection_deadline = time.monotonic() - 1
        raw = protocol._CUSTODY_REQUEST.pack(protocol._CUSTODY_REQUEST_TAG, b"x" * 32)
        assert client.send(raw) == len(raw)
        with pytest.raises(protocol.HostProtocolError):
            candidate.export(helper, expected(helper), deadline=time.monotonic() + 1)
        assert not candidate._spent


def test_received_right_is_retired_if_bridge_pin_close_is_ambiguous(fixed_bridge, monkeypatch):
    left, right = socket.socketpair()
    with (
        left,
        right,
        original_exchange(object()) as exchange,
        bridge(fixed_bridge) as (client, helper),
        ThreadPoolExecutor(1) as workers,
    ):
        target = protocol.LivePeer(right)
        native_close = protocol._CustodyChannel.close
        closed = []

        def close(link):
            native_close(link)
            if link.channel is client:
                closed.append(link)
                reason = "owned client pin close interrupted after actual close"
                raise OSError(reason)

        monkeypatch.setattr(protocol._CustodyChannel, "close", close)
        try:
            candidate = retained(exchange)
            deadline = time.monotonic() + 2
            count = len(list(Path("/proc/self/fd").iterdir()))
            send = workers.submit(candidate.export, helper, expected(helper), deadline=deadline)
            with pytest.raises(OSError, match="close interrupted"):
                protocol.request_rootless_custody(
                    client, expected(client), target, deadline=deadline
                )
            send.result(3)
            assert len(closed) == 1
            assert len(list(Path("/proc/self/fd").iterdir())) == count
        finally:
            target.close()


def test_ambiguous_send_spends_original_export_once(fixed_bridge, monkeypatch):
    real_send = socket.socket.sendmsg

    def interrupted(channel, *args):
        real_send(channel, *args)
        reason = "owned test interruption reported after successful kernel send"
        raise OSError(reason)

    monkeypatch.setattr(socket.socket, "sendmsg", interrupted)
    left, right = socket.socketpair()
    with left, right, original_exchange(object()) as exchange, ThreadPoolExecutor(1) as workers:
        candidate = retained(exchange)
        target = protocol.LivePeer(right)
        try:
            with bridge(fixed_bridge) as (client, helper):
                deadline = time.monotonic() + 2
                send = workers.submit(candidate.export, helper, expected(helper), deadline=deadline)
                receipt = protocol.request_rootless_custody(
                    client, expected(client), target, deadline=deadline
                )
                receipt.close()
                with pytest.raises(OSError, match="interruption"):
                    send.result(3)
            with bridge(fixed_bridge) as (_, helper), pytest.raises(protocol.HostProtocolError):
                candidate.export(helper, expected(helper), deadline=time.monotonic() + 1)
        finally:
            target.close()


@pytest.mark.parametrize("mode", ["manual-writer", "guarded-readonly", "native"])
def test_protected_daemon_reauthenticates_actual_exchange_before_retaining(monkeypatch, mode):
    script = Path(__file__).parents[2] / "scripts/host-helper.py"
    spec = importlib.util.spec_from_file_location("owned_daemon_proof", script)
    assert spec is not None
    assert spec.loader is not None
    daemon = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(daemon)
    owner = object.__new__(daemon.HostDaemon)
    owner.protocol, owner.policy, owner.peers = protocol, host_policy, host_peer
    owner.deployment_sha256 = "e" * 64
    observed: list[object] = []
    monkeypatch.setattr(
        daemon, "verify_bootstrap", lambda snapshot, hashes: observed.append((snapshot, hashes))
    )
    owner.hashes = {"actual-captured-source": "f" * 64}
    monkeypatch.setattr(host_policy, "revalidate", observed.append)
    snapshot = _snapshot(mode)
    first = host_peer.PeerProof("e" * 64, snapshot.profile, os.getpid(), 1, b"retained")
    with original_exchange(snapshot) as exchange:

        def revalidate(proof, context, peer, *, remaining_seconds):
            assert proof is first
            assert context is snapshot
            assert peer is exchange.peer
            assert remaining_seconds > 0
            observed.append(peer)

        monkeypatch.setattr(host_peer, "revalidate", revalidate)
        if mode == "manual-writer":
            receipt = owner.retain_rootless_provider_peer(exchange, snapshot, first)
            assert receipt._original is exchange.peer
            assert observed[-1] is exchange.peer
            with pytest.raises(protocol.HostProtocolError):
                owner.retain_rootless_provider_peer(exchange, snapshot, first)
        else:
            with pytest.raises(ValueError, match="refused"):
                owner.retain_rootless_provider_peer(exchange, snapshot, first)
            assert not observed


def _snapshot(mode):
    inspect = SimpleNamespace(capture=SimpleNamespace(budget=host_policy.InspectionBudget()))
    deploy = protocol.encode_object({"profile_evidence": {"archive_mode": mode}})
    return host_policy.AuthoritySnapshot(
        "native" if mode == "native" else "rootless",
        Path("/owned-review"),
        "e" * 64,
        "f" * 64,
        (os.getuid(), os.getgid()),
        "owned",
        "base",
        deploy,
        b"{}",
        inspect,
    )
