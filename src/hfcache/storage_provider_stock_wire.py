"""Fixed stock manager channels for one original rootless registration (INV-026)."""

from __future__ import annotations

import array
import json
import os
import pwd
import re
import select
import socket
import stat
import struct
import time
from pathlib import Path

from hfcache.host_peer import _Budget, _command
from hfcache.host_protocol import SCM_PIDFD, LivePeer
from hfcache.storage_provider_bootstrap import _directory, _local
from hfcache.storage_provider_transport import ProtectedProviderPeer, _read_proc

DIRECTORY = Path("/run/hfcache-storage-provider/stock")
STARTUP = Path("/run/hfcache/api.lock")
SQL = Path("/var/lib/hfcache/read-index/.owner.lock")
SO_PASSPIDFD = 76
_UCRED = struct.Struct("=3i")
_ITEM = array.array("i").itemsize
_MAX_RIGHTS = 4
_MAX_BYTES = 32768
_WAIT = 60.0
_REFUSAL_SECONDS = 5
_DOMAINS = {
    "broker": "hfcache_storage_provider_broker_t",
    "manager": "hfcache_storage_provider_manager_t",
    "observer": "hfcache_storage_provider_witness_t",
}


class StockRegistrationError(ValueError):
    def __init__(self) -> None:
        super().__init__("stock-registration-unverified")


def require(condition: object) -> None:
    if not condition:
        raise StockRegistrationError


def encode(body: object) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def encode_peer(peer: ProtectedProviderPeer) -> dict:
    return {
        "profile": peer.profile,
        "qualification": peer.qualification_digest,
        "controller": peer.controller_id,
        "selection": peer.selection_digest,
        "uid": peer.uid,
        "gid": peer.gid,
        "pid": peer.pid,
        "start_ticks": peer.start_ticks,
        "cgroup": peer.cgroup,
        "namespaces": [list(row) for row in peer.namespaces],
        "groups": list(peer.groups),
        "label": peer.security_label.decode("ascii"),
    }


def decode_peer(body: dict) -> ProtectedProviderPeer:
    require(type(body) is dict and body.get("profile") == "rootless")
    peer = ProtectedProviderPeer(
        body["profile"],
        body["qualification"],
        body["controller"],
        body["selection"],
        body["uid"],
        body["gid"],
        body["pid"],
        body["start_ticks"],
        body["cgroup"],
        tuple(tuple(row) for row in body["namespaces"]),
        tuple(body["groups"]),
        body["label"].encode("ascii"),
    )
    require(encode(encode_peer(peer)) == encode(body))
    return peer


def configure(sock: socket.socket) -> None:
    """Also apply to both listeners before accepting an already queued first packet."""
    require(sock.family == socket.AF_UNIX and sock.type == socket.SOCK_SEQPACKET)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    sock.setsockopt(socket.SOL_SOCKET, SO_PASSPIDFD, 1)


def _in_unit(pid: int, role: str) -> bool:
    if role in {"broker", "observer"}:
        pattern = (
            rb"0::/system\.slice/hfcache-stock-rootless-"
            + role.encode()
            + rb"@[1-9][0-9]{0,9}\.service\n"
        )
    else:
        pattern = rb"0::/system\.slice/hfcache-stock-rootless-" + role.encode() + rb"\.service\n"
    return re.fullmatch(pattern, _read_proc(Path(f"/proc/{pid}/cgroup"), 4096)) is not None


def _manager_invocation(pid: int) -> str:
    unit = "hfcache-stock-rootless-manager.service"
    output = _command(
        [
            "/usr/bin/systemctl",
            "--system",
            "show",
            unit,
            "--no-pager",
            "--property=Id,MainPID,InvocationID,ControlGroup,LoadState,ActiveState",
        ],
        _Budget(time.monotonic() + 2.0, 2, 4096),
        uid=os.getuid(),
    )
    fields: dict[str, str] = {}
    for line in output.decode("ascii").splitlines():
        name, eq, value = line.partition("=")
        require(eq and name not in fields)
        fields[name] = value
    invocation = fields.pop("InvocationID", "")
    require(re.fullmatch("[0-9a-f]{32}", invocation) and int(invocation, 16) > 0)
    require(
        fields
        == {
            "Id": unit,
            "MainPID": str(pid),
            "ControlGroup": f"/system.slice/{unit}",
            "LoadState": "loaded",
            "ActiveState": "active",
        }
    )
    return invocation


def refusal_limit(expires_boottime_ns: int) -> float:
    """Absolute end of the terminal-only grace, measured from the original grant."""
    left = (expires_boottime_ns - time.clock_gettime_ns(time.CLOCK_BOOTTIME)) / 1e9
    return time.monotonic() + left + _REFUSAL_SECONDS


def require_refusal_window(expires_boottime_ns: int) -> None:
    # CLOCK_MONOTONIC stops while suspended. No final release may outlive the grant's grace.
    require(
        time.clock_gettime_ns(time.CLOCK_BOOTTIME) < expires_boottime_ns + _REFUSAL_SECONDS * 10**9
    )


def refusal_deadline(expires_boottime_ns: int) -> float:
    return min(refusal_limit(expires_boottime_ns), time.monotonic() + _REFUSAL_SECONDS)


def _timeout(deadline: float | None) -> float:
    seconds = _WAIT if deadline is None else deadline - time.monotonic()
    require(seconds > 0)
    return min(seconds, _WAIT)


class StockChannel:
    """One authenticated process generation, including per-packet kernel sender verification."""

    def __init__(
        self, connection: socket.socket, role: str, *, uid: int, gid: int, pid: int | None
    ) -> None:
        self.connection = connection
        self.role = role
        configure(connection)
        self.peer = LivePeer(connection)
        try:
            account = self.peer.credentials
            require(role in _DOMAINS and (account.uid, account.gid) == (uid, gid))
            require((pid is None and role == "manager") or account.pid == pid)
            label = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERSEC, 1024)
            require(label.rstrip(b"\0") == f"system_u:system_r:{_DOMAINS[role]}:s0".encode())
            require(_in_unit(account.pid, role))
            self.manager_invocation = (
                _manager_invocation(account.pid) if role == "manager" else None
            )
            self.peer.check()
        except BaseException:
            self.peer.close()
            raise

    def __enter__(self) -> StockChannel:
        return self

    def __exit__(self, *_exc: object) -> None:
        try:
            self.peer.close()
        finally:
            self.connection.close()

    def send(self, body: dict, fds: tuple[int, ...] = (), *, deadline: float | None = None) -> None:
        self.peer.check()
        raw = encode({"version": 1, "body": body})
        require(0 < len(raw) <= _MAX_BYTES and len(fds) <= _MAX_RIGHTS)
        controls = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", fds))] if fds else []
        self.connection.settimeout(_timeout(deadline))
        require(self.connection.sendmsg([raw], controls) == len(raw))

    def receive(
        self, rights: int = 0, *, deadline: float | None = None
    ) -> tuple[dict, tuple[int, ...]]:
        require(type(rights) is int and 0 <= rights <= _MAX_RIGHTS)
        self.peer.check()
        self.connection.settimeout(_timeout(deadline))
        room = sum(socket.CMSG_SPACE(size) for size in (_UCRED.size, _ITEM, _MAX_RIGHTS * _ITEM))
        raw, ancillary, flags, _ = self.connection.recvmsg(
            _MAX_BYTES + 1, room, socket.MSG_CMSG_CLOEXEC
        )
        received: list[int] = []
        senders: list[int] = []
        credentials = []
        valid = True
        records = 0
        try:
            for level, kind, value in ancillary:
                if level == socket.SOL_SOCKET and kind in {SCM_PIDFD, socket.SCM_RIGHTS}:
                    slots = array.array("i")
                    slots.frombytes(value[: len(value) - len(value) % _ITEM])
                    # Linux can report a dead sender as a negative pidfd result.
                    # Only nonnegative slots were installed in this process.
                    (senders if kind == SCM_PIDFD else received).extend(
                        fd for fd in slots if fd >= 0
                    )
                    valid &= all(fd >= 0 for fd in slots)
                    valid &= len(value) % _ITEM == 0
                    records += int(kind == socket.SCM_RIGHTS)
                elif (
                    level == socket.SOL_SOCKET
                    and kind == socket.SCM_CREDENTIALS
                    and len(value) == _UCRED.size
                ):
                    credentials.append(_UCRED.unpack(value))
                else:
                    valid = False
            who = self.peer.credentials
            require(valid and credentials == [(who.pid, who.uid, who.gid)])
            require(
                not flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC) and 0 < len(raw) <= _MAX_BYTES
            )
            require(records == int(rights > 0) and len(received) == rights and len(senders) == 1)
            require(os.path.samestat(os.fstat(senders[0]), os.fstat(self.peer.pidfd)))
            self.peer.check()
            packet = json.loads(raw)
            require(type(packet) is dict and set(packet) == {"version", "body"})
            require(type(packet["version"]) is int and packet["version"] == 1)
            require(type(packet["body"]) is dict and encode(packet) == raw)
            result = tuple(received)
            received.clear()
            return packet["body"], result
        finally:
            for fd in (*senders, *received):
                os.close(fd)

    def expect(self, body: dict, *, deadline: float) -> None:
        """Authenticate a zero-rights reply with exact JSON field types."""
        response, _ = self.receive(rights=0, deadline=deadline)
        require(encode(response) == encode(body))

    def finish_writing(self) -> None:
        self.connection.shutdown(socket.SHUT_WR)

    def wait_for_write_shutdown(self, *, deadline: float | None = None) -> None:
        """Keep the last authenticated sender live while its peer verifies that packet."""
        poller = select.poll()
        poller.register(self.connection, select.POLLIN | select.POLLRDHUP)
        events = poller.poll(5000 if deadline is None else int(_timeout(deadline) * 1000))
        require(len(events) == 1 and events[0][0] == self.connection.fileno())
        flags = events[0][1]
        require(flags & select.POLLRDHUP and not flags & (select.POLLERR | select.POLLNVAL))
        require(self.connection.recv(1, socket.MSG_DONTWAIT) == b"")


def connect_manager(role: str) -> StockChannel:
    require(role in {"broker", "observer"} and _in_unit(os.getpid(), role))
    path = DIRECTORY / (role + ".sock")
    _local(path)
    parent = _directory(DIRECTORY, owner_uid=0, search_only=True)
    try:
        group = pwd.getpwnam("hfcache").pw_gid
        directory = os.fstat(parent)
        require(
            directory.st_uid == 0
            and directory.st_gid == group
            and stat.S_IMODE(directory.st_mode) in {0o710, 0o750}
        )
        facts = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        require(stat.S_ISSOCK(facts.st_mode) and facts.st_uid == 0 and facts.st_nlink == 1)
        require(
            (facts.st_gid, stat.S_IMODE(facts.st_mode))
            == ((0, 0o600) if role == "broker" else (group, 0o660))
        )
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            configure(connection)
            connection.settimeout(_WAIT)
            connection.connect(f"/proc/self/fd/{parent}/{path.name}")
            require(
                os.path.samestat(os.stat(path.name, dir_fd=parent, follow_symlinks=False), facts)
            )
            return StockChannel(connection, "manager", uid=0, gid=0, pid=None)
        except BaseException:
            connection.close()
            raise
    finally:
        os.close(parent)
