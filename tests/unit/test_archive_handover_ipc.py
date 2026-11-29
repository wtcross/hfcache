"""The private handover socket authenticates each strictly bounded operator exchange (INV-025)."""

import array
import json
import os
import socket
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from hfcache import archive_handover_ipc as ipc
from hfcache.archive_handover import HandoverLedger, HandoverResult, HandoverState
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import JobProtocolError
from hfcache.job_target_recovery import cgroup_path
from hfcache.job_target_recovery_enroll import UnitBirth
from tests.unit.test_job_protocol import _binding

_OBSERVE: dict[str, object] = {"schema_version": 1, "action": "observe"}
_APPLY: dict[str, object] = {
    "schema_version": 1,
    "action": "apply",
    "request_id": "a" * 32,
    "approval_sha256": "b" * 64,
}


def original_state():
    binding = _binding()
    return HandoverState(
        schema_version=1,
        binding=binding,
        controller=observed_process_identity(binding.execution_id),
        controller_incarnation_id="1" * 32,
        selection_digest="2" * 64,
        qualification_digest="3" * 64,
        archive_device=4,
        archive_inode=5,
        mode="global",
        dispatch="running",
        held=False,
        revision="6" * 32,
    )


def original_unit(state):
    group = cgroup_path(state.controller.pid)
    st = group.stat()
    return UnitBirth(process=state.controller, cgroup=str(group), device=st.st_dev, inode=st.st_ino)


class RecordingLedger(HandoverLedger):
    def __init__(self):
        self.state = original_state()
        self.observations = 0
        self.applications = []

    def observe(self):
        self.observations += 1
        return self.state

    def apply(self, request_id, approval_sha256):
        self.applications.append((request_id, approval_sha256))
        return HandoverResult(
            schema_version=1,
            request_id=request_id,
            approval_sha256=approval_sha256,
            outcome="pending",
            state=None,
        )


@contextmanager
def _serving(tmp_path):
    path = tmp_path / "owner.sock"
    ledger = RecordingLedger()
    server = ipc.NativeHandoverServer(path, ledger)
    server.start()
    try:
        yield path, ledger
    finally:
        server.stop_accepting()
        server.drain()
        server.close()


def _owned_operator(peer):
    # Only the Root policy is substituted. The server still obtains and checks its kernel pidfd.
    assert (peer.credentials.pid, peer.credentials.uid, peer.credentials.gid) == (
        os.getpid(),
        os.getuid(),
        os.getgid(),
    )
    assert os.fstat(peer.pidfd)
    peer.check()


@contextmanager
def _address(path):
    parent = os.open(path.parent, os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        yield f"/proc/self/fd/{parent}/{path.name}"
    finally:
        os.close(parent)


def _raw(path, packet, rights=None):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
        client.settimeout(3)
        with _address(path) as address:
            client.connect(address)
        try:
            if rights is None:
                client.sendall(packet)
            else:
                client.sendmsg([packet], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, rights)])
            client.shutdown(socket.SHUT_WR)
            return client.recv(65536)
        except BrokenPipeError, ConnectionResetError:
            return b""


def test_original_kernel_peer_observes_and_submits_only_named_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(ipc, "_require_operator", _owned_operator)
    with _serving(tmp_path) as (path, ledger):
        assert stat.S_ISSOCK(path.stat().st_mode)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        unit = original_unit(ledger.state)
        checks = []

        def recheck():
            checks.append(unit.process.pid)

        assert ipc.exchange(path, _OBSERVE, controller=unit, gid=os.getgid(), validate=recheck) == (
            ledger.state
        )
        result = ipc.exchange(path, _APPLY, controller=unit, gid=os.getgid(), validate=recheck)
        assert isinstance(result, HandoverResult)
        assert result.outcome == "pending"
        assert result.request_id == _APPLY["request_id"]
        assert ledger.observations == 1
        assert ledger.applications == [(_APPLY["request_id"], _APPLY["approval_sha256"])]
        assert len(checks) >= 4
    assert not path.exists()


@pytest.mark.parametrize("mismatch", ["server_birth", "server_gid"])
def test_client_refuses_changed_original_before_instruction(tmp_path, monkeypatch, mismatch):
    monkeypatch.setattr(ipc, "_require_operator", _owned_operator)
    with _serving(tmp_path) as (path, ledger):
        unit = original_unit(ledger.state)
        gid = os.getgid()
        if mismatch == "server_birth":
            changed = unit.process.model_copy(update={"start_ticks": unit.process.start_ticks + 1})
            unit = replace(unit, process=changed)
        else:
            gid += 1
        with pytest.raises(JobProtocolError):
            ipc.exchange(path, _APPLY, controller=unit, gid=gid, validate=lambda: None)
        assert not ledger.applications


@pytest.mark.parametrize(
    "packet",
    [
        b'{"schema_version":1,"action":"observe","action":"observe"}',
        b'{"schema_version":true,"action":"observe"}',
        b'{"schema_version":1,"action":"apply","path":"/arbitrary"}',
        b'{"schema_version":1,"action":"observe"}x',
        b" " * (64 * 1024),
    ],
    ids=["duplicate-key", "boolean-version", "unapproved-path", "trailing-data", "oversized"],
)
def test_malformed_operator_packet_never_reaches_ledger(tmp_path, monkeypatch, packet):
    monkeypatch.setattr(ipc, "_require_operator", _owned_operator)
    with _serving(tmp_path) as (path, ledger):
        reply = _raw(path, packet)
        assert not reply or json.loads(reply)["outcome"] == "refused"
        assert ledger.observations == 0
        assert not ledger.applications


def test_unexpected_rights_close_and_do_not_notify_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(ipc, "_require_operator", _owned_operator)
    marker = tmp_path / "marker"
    marker.touch()
    target = marker.stat()
    with _serving(tmp_path) as (path, ledger):
        with marker.open("rb") as original:
            reply = _raw(path, json.dumps(_APPLY).encode(), array.array("i", [original.fileno()]))
            assert not reply or json.loads(reply)["outcome"] == "refused"
        assert not ledger.applications
    for fd in Path("/proc/self/fd").iterdir():
        try:
            remaining = fd.stat()
        except FileNotFoundError:
            continue
        assert not os.path.samestat(target, remaining)


def test_default_server_refuses_unprivileged_operator_before_apply(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("the peer must have a non-root UID")
    with _serving(tmp_path) as (path, ledger):
        reply = _raw(path, json.dumps(_APPLY).encode())
        assert not reply or json.loads(reply)["outcome"] == "refused"
        assert not ledger.applications


def test_lost_apply_reply_is_uncertain_and_client_sends_once(tmp_path):
    path = tmp_path / "silent.sock"
    state = original_state()
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        with _address(path) as address:
            listener.bind(address)
        path.chmod(0o600)
        listener.settimeout(3)
        listener.listen(2)

        def accept_one():
            channel, _ = listener.accept()
            with channel:
                channel.settimeout(3)
                packet = json.loads(channel.recv(16384))
                assert channel.recv(1) == b""
                return packet

        with ThreadPoolExecutor(max_workers=1) as pool:
            received = pool.submit(accept_one)
            with pytest.raises(ipc.HandoverReplyLostError):
                ipc.exchange(
                    path,
                    _APPLY,
                    controller=original_unit(state),
                    gid=os.getgid(),
                    validate=lambda: None,
                )
            assert received.result(timeout=3) == _APPLY
        listener.settimeout(0.0)
        with pytest.raises(BlockingIOError):
            listener.accept()


def test_missing_original_pidfd_never_reaches_apply(tmp_path, monkeypatch):
    original = socket.socket.getsockopt

    def no_peer_pidfd(channel, level, option, *args):
        if level == socket.SOL_SOCKET and option == getattr(socket, "SO_PEERPIDFD", 77):
            message = "owned fixture kernel without socket-derived pidfds"
            raise OSError(message)
        return original(channel, level, option, *args)

    monkeypatch.setattr(ipc, "_require_operator", _owned_operator)
    monkeypatch.setattr(socket.socket, "getsockopt", no_peer_pidfd)
    with _serving(tmp_path) as (path, ledger):
        reply = _raw(path, json.dumps(_APPLY).encode())
        assert not reply or json.loads(reply)["outcome"] == "refused"
        assert not ledger.applications


def test_kernel_per_message_credential_must_match_original_peer(tmp_path, monkeypatch):
    receive = ipc._receive

    def different_original(channel, maximum, deadline, credentials):
        changed = ipc.PeerCredentials(credentials.pid + 1, credentials.uid, credentials.gid)
        return receive(channel, maximum, deadline, changed)

    monkeypatch.setattr(ipc, "_require_operator", _owned_operator)
    monkeypatch.setattr(ipc, "_receive", different_original)
    with _serving(tmp_path) as (path, ledger):
        assert not _raw(path, json.dumps(_APPLY).encode())
        assert not ledger.applications


@pytest.mark.parametrize("second", [b"", b"extra"])
def test_unsolicited_packet_including_empty_frame_refused_before_apply(
    tmp_path, monkeypatch, second
):
    monkeypatch.setattr(ipc, "_require_operator", _owned_operator)
    with _serving(tmp_path) as (path, ledger):
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
            client.settimeout(3)
            with _address(path) as address:
                client.connect(address)
            client.sendall(json.dumps(_APPLY).encode())
            assert client.send(second) == len(second)
            client.shutdown(socket.SHUT_WR)
            assert client.recv(1) == b""
        assert not ledger.applications


def test_close_preserves_unrelated_replacement_at_socket_path(tmp_path):
    path = tmp_path / "handover.sock"
    server = ipc.NativeHandoverServer(path, RecordingLedger())
    server.start()
    try:
        path.rename(tmp_path / "original.sock")
        path.write_bytes(b"external replacement")
        identity = path.stat()
        with pytest.raises(JobProtocolError):
            server.close()
        assert os.path.samestat(identity, path.stat())
        assert path.read_bytes() == b"external replacement"
    finally:
        server.close()


def test_definitive_original_refusal_can_be_distinguished_from_lost_reply(tmp_path, monkeypatch):
    monkeypatch.setattr(ipc, "_require_operator", _owned_operator)
    with _serving(tmp_path) as (path, ledger):

        def refuse_before_draining(_request, _digest):
            raise JobProtocolError

        monkeypatch.setattr(ledger, "apply", refuse_before_draining)
        unit = original_unit(ledger.state)
        with pytest.raises(JobProtocolError):
            ipc.exchange(path, _APPLY, controller=unit, gid=os.getegid(), validate=lambda: None)
        assert not ledger.applications
        assert (
            ipc.exchange(path, _OBSERVE, controller=unit, gid=os.getegid(), validate=lambda: None)
            == ledger.state
        )


def test_final_validator_error_after_apply_is_unconfirmed(tmp_path, monkeypatch):
    monkeypatch.setattr(ipc, "_require_operator", _owned_operator)
    with _serving(tmp_path) as (path, ledger):

        def validate():
            if ledger.applications:
                message = "original enrollment validation no longer available"
                raise RuntimeError(message)

        with pytest.raises(ipc.HandoverReplyLostError):
            ipc.exchange(
                path,
                _APPLY,
                controller=original_unit(ledger.state),
                gid=os.getegid(),
                validate=validate,
            )
        assert ledger.applications == [(_APPLY["request_id"], _APPLY["approval_sha256"])]
