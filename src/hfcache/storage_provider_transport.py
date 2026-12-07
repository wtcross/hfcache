"""Bounded private provider IPC, independent of effects/stop proof (INV-026/177).

Python3.12 standard-library TCB, captured before import by a protected launcher.
Constructor peer facts must come from independent current deployment/profile
qualification. Neither a cgroup name nor a digest manufactures that authority.
Dispatch is short enqueue/poll work; the broker separately retains actual
manager/payload/journal custody. Socket deadlines never cancel that work.
"""

# This private package joins actual loop/receipt owners, not structural authority.
# ruff: noqa: SLF001

from __future__ import annotations

import array
import errno
import fcntl
import json
import math
import os
import queue
import re
import select
import selectors
import socket
import stat
import struct
import threading
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, _local
from hfcache.storage_provider_intake import (
    _CHECKPOINT_PREFIX,
    MAX_CHECKPOINT_INTAKE_BYTES,
    MAX_EXECUTION_INTAKE_BYTES,
    OriginalCheckpointIntake,
    ProviderExecutionIntake,
    decode_checkpoint_intake,
    decode_execution_intake,
    encode_execution_intake,
    execution_intake_payload_size,
)
from hfcache.storage_provider_original_checkpoint import (
    OriginalCheckpointReply,
    decode_original_checkpoint_reply,
    original_checkpoint_observation,
)
from hfcache.storage_provider_protocol import (
    MAX_REPLY_BYTES,
    MAX_REQUEST_BYTES,
    ProviderMessage,
    ProviderNativeReceipt,
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
    require_reply_scope,
)
from hfcache.storage_provider_received_intake import (
    ReceivedProviderIntake,
    require_receiver_custody,
)
from hfcache.storage_provider_stopped_ack import (
    STOPPED_ACK_PREFIX,
    STOPPED_COMPLETION_QUERY_PREFIX,
    decode_stopped_ack,
    decode_stopped_completion_query,
    encode_stopped_completion_query,
    require_stopped_ack,
    stopped_ack_message,
    stopped_completion_evidence,
)
from hfcache.storage_provider_stopped_outcome import (
    ProviderStoppedOutcome,
    ProviderStoppedOutcomeError,
    decode_stopped_outcome,
    supports_stopped_outcome,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from hfcache.storage_provider_broker import ProtectedProviderCoordinator
    from hfcache.storage_provider_broker import _Work as _CoordinatorWork
    from hfcache.storage_provider_failed_realization_stopped import FailedRealizationStoppedOutcome
    from hfcache.storage_provider_inventory_codec import ProviderExecutionContext
    from hfcache.storage_provider_owner_registration import (
        ProtectedProviderOwnerListener,
        ProviderOwnerRegistrationSession,
        RegisteredOriginalInspection,
    )
    from hfcache.storage_provider_stopped_ack import ProviderStoppedAcknowledgement

MAX_CONNECTIONS = 8
MAX_QUEUE = 4
MAX_REQUEST_MEMORY = 8 * 1024 * 1024
MAX_IO_SECONDS = 30
MAX_SESSION_SECONDS = 60
_RECEIVED_METADATA_BYTES = 64 * 1024
_NAMESPACES = ("cgroup", "ipc", "mnt", "net", "pid", "user", "uts")
_UCRED = struct.Struct("3i")
_HEADER = struct.Struct("!I")
_SO_PEERSEC = 31
_SO_PEERPIDFD = 77  # Linux x86_64 kernel UAPI, Python need not export this constant.
_PEER_PIDFD_INFO_BYTES = 4096
_SOCKET_MODE = 0o660
_REGISTRATION_POLL_SECONDS = 0.05
_ROOT_DIRECTORY_MODES = {0o710, 0o750}
_MAX_CLIENT_DIRECTORY_DEPTH = 128
_MAX_PROC = 65536
_MAX_RIGHTS = 32
_MAX_SECURITY_LABEL = 1024
_MIN_STAT_FIELDS = 20
_START_FIELD = 19
_UID_FIELDS = 4
_MAX_CGROUP_PATH = 4096
_NAMESPACE_FIELDS = 3
_UNIX_PATH_BYTES = 108
_MIN_JSON_BYTES = 2


class ProviderTransportError(ValueError):
    """Private fixed reason; no exception/manager output is sent to callers."""


def _need(value: object, reason: str = "transport-unverified") -> None:
    if not value:
        raise ProviderTransportError(reason)


def _timeout(value: float) -> float:
    _need(type(value) in {float, int} and math.isfinite(value) and 0 < value <= MAX_IO_SECONDS)
    return float(value)


@dataclass(frozen=True, slots=True)
class _RegistrationWait:
    deadline: float
    stopping: threading.Event | None

    def remaining(self) -> float:
        _need(
            self.stopping is None or not self.stopping.is_set(), "transport-registration-stopping"
        )
        remaining = self.deadline - time.monotonic()
        _need(remaining > 0, "transport-registration-listener-unavailable")
        return remaining

    def pause(self) -> None:
        seconds = min(self.remaining(), _REGISTRATION_POLL_SECONDS)
        if self.stopping is None:
            time.sleep(seconds)
        else:
            _need(not self.stopping.wait(seconds), "transport-registration-stopping")


def _read_proc(path: Path, maximum: int = _MAX_PROC) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        body = bytearray()
        while len(body) <= maximum:
            part = os.read(descriptor, min(65536, maximum + 1 - len(body)))
            if not part:
                break
            body.extend(part)
        _need(0 < len(body) <= maximum)
        return bytes(body)
    finally:
        os.close(descriptor)


def _start(pid: int, *, reader: Callable[..., bytes] = _read_proc) -> int:
    raw = reader(Path(f"/proc/{pid}/stat"))
    _need(raw.startswith(f"{pid} (".encode()))
    values = raw.rpartition(b") ")[2].split()
    _need(len(values) >= _MIN_STAT_FIELDS and values[_START_FIELD].isdigit())
    return int(values[_START_FIELD])


def _process(
    pid: int, *, reader: Callable[..., bytes] = _read_proc
) -> tuple[int, int, tuple[int, ...], str, tuple[tuple[str, int, int], ...]]:
    status = {}
    for line in reader(Path(f"/proc/{pid}/status")).decode("ascii").splitlines():
        key, _, value = line.partition(":")
        _need(key not in status)
        status[key] = value.split()
    uids, gids = tuple(map(int, status["Uid"])), tuple(map(int, status["Gid"]))
    _need(len(uids) == len(gids) == _UID_FIELDS and len(set(uids)) == len(set(gids)) == 1)
    _need(status["NoNewPrivs"] == ["1"])
    _need(
        all(
            len(status[key]) == 1 and int(status[key][0], 16) == 0
            for key in ("CapEff", "CapPrm", "CapInh", "CapAmb")
        )
    )
    group = reader(Path(f"/proc/{pid}/cgroup"), 4096).decode().strip()
    _need(group.startswith("0::/") and "\n" not in group)
    namespaces = []
    for name in _NAMESPACES:
        info = Path(f"/proc/{pid}/ns/{name}").stat()
        namespaces.append((name, info.st_dev, info.st_ino))
    return uids[0], gids[0], tuple(sorted(map(int, status["Groups"]))), group[3:], tuple(namespaces)


def _credentials(connection: socket.socket) -> tuple[int, int, int]:
    return _UCRED.unpack(connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _UCRED.size))


def _security(connection: socket.socket) -> bytes:
    value = connection.getsockopt(socket.SOL_SOCKET, _SO_PEERSEC, _MAX_SECURITY_LABEL).rstrip(b"\0")
    _need(bool(value))
    return value


def _live(descriptor: int) -> None:
    poller = select.poll()
    poller.register(descriptor, select.POLLIN | select.POLLHUP | select.POLLERR)
    _need(not poller.poll(0), "transport-peer-exited")


@dataclass(frozen=True, slots=True)
class ProtectedProviderPeer:
    """Exact constructor-only process/profile provenance; never a wire credential.

    Root must independently qualify the installation, service/container, source,
    hardening and complete peer process before supplying these immutable facts.
    A restarted API needs fresh qualification; no PID/cgroup discovery fallback.
    Peer namespaces may differ from the broker's qualified host view only when
    that exact private profile was independently qualified by the launcher.
    """

    profile: str
    qualification_digest: str
    controller_id: str
    selection_digest: str
    uid: int
    gid: int
    pid: int
    start_ticks: int
    cgroup: str
    namespaces: tuple[tuple[str, int, int], ...]
    groups: tuple[int, ...]
    security_label: bytes

    def __post_init__(self) -> None:
        _need(self.profile in {"native", "rootless"})
        for value in (self.qualification_digest, self.selection_digest):
            _need(type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value))
        _need(
            type(self.controller_id) is str and re.fullmatch(r"[a-f0-9-]{36}", self.controller_id)
        )
        _need(all(type(value) is int and 0 < value < 2**32 - 1 for value in (self.uid, self.gid)))
        _need(type(self.pid) is int and self.pid > 1)
        _need(type(self.start_ticks) is int and self.start_ticks > 0)
        _need(
            type(self.cgroup) is str
            and self.cgroup.startswith("/")
            and len(self.cgroup) <= _MAX_CGROUP_PATH
        )
        _need(".." not in self.cgroup.split("/") and "\n" not in self.cgroup)
        _need(
            type(self.namespaces) is tuple
            and tuple(item[0] for item in self.namespaces) == _NAMESPACES
        )
        _need(
            all(
                type(item) is tuple
                and len(item) == _NAMESPACE_FIELDS
                and type(item[1]) is int
                and item[1] >= 0
                and type(item[2]) is int
                and item[2] > 0
                for item in self.namespaces
            )
        )
        _need(type(self.groups) is tuple and tuple(sorted(set(self.groups))) == self.groups)
        _need(all(type(group) is int and 0 <= group < 2**32 - 1 for group in self.groups))
        _need(
            type(self.security_label) is bytes
            and 0 < len(self.security_label) <= _MAX_SECURITY_LABEL
        )


_PIN_PID = os.getpid()
_PIN_MUTEX = threading.RLock()
_PIN_OWNERS: set[_PeerPin] = set()
_MAX_PINS = 64
_UNCERTAIN_RIGHTS: list[_UnexpectedRights] = []
_CLIENT_PINS: set[_ClientPin] = set()


class ProviderPeerCustodyError(ProviderTransportError):
    """Retains the actual descriptor owner; never retry an uncertain number."""

    def __init__(self, owner: _PeerPin) -> None:
        self.owner = owner
        super().__init__("transport-peer-custody-unknown")


def _pins_known() -> None:
    _need(os.getpid() == _PIN_PID, "transport-expired")
    with _PIN_MUTEX:
        _need(not _UNCERTAIN_RIGHTS, "transport-peer-custody-unknown")
        _need(all(pin._known_slots() for pin in _CLIENT_PINS), "transport-client-custody-unknown")
        _need(all(pin._known_slots() for pin in _PIN_OWNERS), "transport-peer-custody-unknown")


class _PeerPin:
    """Actual pidfd and finite proc-read owners, registered before first metadata."""

    def __init__(self, expected: ProtectedProviderPeer, descriptor: int) -> None:
        _need(os.getpid() == _PIN_PID, "transport-expired")
        with _PIN_MUTEX:
            self._initialize(expected)
            self.descriptor = descriptor
            self._owned[descriptor] = None
            self._qualify(descriptor)

    def _initialize(self, expected: ProtectedProviderPeer) -> None:
        self.expected, self.descriptor = expected, -1
        self._pid, self._active = os.getpid(), True
        self._mutex = threading.RLock()
        self._owned: dict[int, tuple[int, ...] | None] = {}
        self._uncertain: tuple[int, ...] = ()
        self._opaque = False
        # The caller has already allocated: retain self and the slot first.
        with _PIN_MUTEX:
            _PIN_OWNERS.add(self)

    @classmethod
    def _allocate(
        cls, expected: ProtectedProviderPeer, function: Callable[..., int], *args: object
    ) -> _PeerPin:
        _pins_known()
        _need(len(_PIN_OWNERS) < _MAX_PINS, "transport-capacity")
        with _PIN_MUTEX:
            result = cls.__new__(cls)
            result._initialize(expected)  # Prospective owner before native allocation.
            try:
                descriptor = function(*args)
            except BaseException:  # noqa: BLE001 - allocation may have acquired an unknown slot
                result._opaque = True
                raise ProviderPeerCustodyError(result) from None
            result.descriptor = descriptor
            result._owned[descriptor] = None
            result._qualify(descriptor)
        return result

    def _known_slots(self) -> bool:
        return (
            not self._uncertain
            and not self._opaque
            and all(identity is not None for identity in self._owned.values())
        )

    def require_known(self) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        _pins_known()
        _need(self._known_slots(), "transport-peer-custody-unknown")

    def _lose(self, descriptor: int) -> None:
        self._owned.pop(descriptor, None)
        if descriptor not in self._uncertain:
            self._uncertain += (descriptor,)

    def _qualify(self, descriptor: int) -> None:
        try:
            self._owned[descriptor] = _stamp(os.fstat(descriptor))
        except BaseException:  # noqa: BLE001 - retained first-metadata ambiguity
            self._lose(descriptor)
            raise ProviderPeerCustodyError(self) from None

    def _matches(self, descriptor: int) -> None:
        _need(descriptor in self._owned and self._owned[descriptor] is not None)
        try:
            _need(_stamp(os.fstat(descriptor)) == self._owned[descriptor])
        except BaseException:  # noqa: BLE001 - observed slot loss forbids retry/close
            self._lose(descriptor)
            raise ProviderPeerCustodyError(self) from None

    def _read_proc(self, path: Path, maximum: int = _MAX_PROC) -> bytes:
        return _owned_read_proc(self, path, maximum)

    def _retire(self, descriptor: int) -> None:
        self._matches(descriptor)
        self._owned.pop(descriptor)
        try:
            os.close(descriptor)
        except BaseException:  # noqa: BLE001 - close may have released/reused this slot
            self._lose(descriptor)
            raise ProviderPeerCustodyError(self) from None

    @classmethod
    def capture(
        cls, connection: socket.socket, peers: tuple[ProtectedProviderPeer, ...]
    ) -> _PeerPin:
        _pins_known()
        _need(len(_PIN_OWNERS) < _MAX_PINS, "transport-capacity")
        pid, uid, gid = _credentials(connection)
        matches = [peer for peer in peers if (peer.pid, peer.uid, peer.gid) == (pid, uid, gid)]
        _need(len(matches) == 1)
        _need(_security(connection) == matches[0].security_label)
        result = cls._allocate(matches[0], os.pidfd_open, pid, 0)
        try:
            result.validate()
        except BaseException:
            result.close()
            raise
        return result

    def _live_peer(self) -> None:
        self._matches(self.descriptor)
        try:
            poller = select.poll()
            poller.register(self.descriptor, select.POLLIN | select.POLLHUP | select.POLLERR)
            events = poller.poll(0)
        except BaseException:  # noqa: BLE001 - failed pidfd poll may have observed replaced custody
            self._lose(self.descriptor)
            raise ProviderPeerCustodyError(self) from None
        self._matches(self.descriptor)
        _need(not events, "transport-peer-exited")

    def validate(self) -> None:
        self.require_known()
        with self._mutex:
            _need(self._active, "transport-expired")
            self._matches(self.descriptor)
            self._live_peer()
            peer = self.expected
            _need(_start(peer.pid, reader=self._read_proc) == peer.start_ticks)
            _need(
                _process(peer.pid, reader=self._read_proc)
                == (peer.uid, peer.gid, peer.groups, peer.cgroup, peer.namespaces)
            )
            _need(
                self._read_proc(Path(f"/proc/{peer.pid}/attr/current"), _MAX_SECURITY_LABEL)
                .strip()
                .rstrip(b"\0")
                == peer.security_label
            )
            self._matches(self.descriptor)
            self._live_peer()

    def registered_lock_name(self, path: Path) -> tuple[int, ...]:
        """Measure the actual protected name for the retained original lock description."""
        directory, _ = _directory(path.parent, self.expected.uid)
        try:
            named = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            return _stamp(named)
        finally:
            os.close(directory)

    def validate_retained(self) -> None:
        self.require_known()
        with self._mutex:
            _need(self._active, "transport-expired")
            self._matches(self.descriptor)  # Exited peer is retained provenance, never live/stop.

    def clone(self) -> _PeerPin:
        self.require_known()
        with self._mutex:
            self.validate()
            _need(len(_PIN_OWNERS) < _MAX_PINS, "transport-capacity")
            return _PeerPin._allocate(self.expected, os.dup, self.descriptor)

    def close(self) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        with self._mutex:
            if not self._active:
                _need(self._known_slots(), "transport-peer-custody-unknown")
                return
            self._active = False
            error = None
            for descriptor in tuple(self._owned):
                try:
                    if self._owned[descriptor] is None:
                        self._lose(descriptor)
                        raise ProviderPeerCustodyError(self)  # noqa: TRY301 - finite owner drain
                    self._retire(descriptor)
                except BaseException as failure:  # noqa: BLE001 - drain known siblings once
                    error = failure
            self.descriptor = -1
            if error is not None or not self._known_slots():
                raise ProviderPeerCustodyError(self) from error
            with _PIN_MUTEX:
                _PIN_OWNERS.discard(self)


class ProviderClientCustodyError(ProviderTransportError):
    """Retains the actual session/descriptor owner, not stopped-work authority."""

    def __init__(self, owner: _ClientPin) -> None:
        self.owner = owner
        super().__init__("transport-client-custody-unknown")


class _ClientPin:
    """Session-local descriptor custody only; never a ProtectedProviderPeer."""

    def __init__(self, session: _ProviderPeerSession) -> None:
        _pins_known()
        _need(len(_CLIENT_PINS) < _MAX_PINS, "transport-capacity")
        self.session, self._pid = session, os.getpid()
        self._active = True
        self._owned: dict[int, tuple[int, ...] | None] = {}
        self._uncertain: tuple[int, ...] = ()
        self._opaque = False
        self._sockets: dict[int, socket.socket] = {}
        _CLIENT_PINS.add(self)  # Prospective native owner before any allocation.

    def _known_slots(self) -> bool:
        return (
            not self._uncertain
            and not self._opaque
            and all(value is not None for value in self._owned.values())
        )

    def require_known(self) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        _pins_known()
        _need(self._active and self._known_slots(), "transport-client-custody-unknown")

    def _lose(self, descriptor: int) -> None:
        self._owned.pop(descriptor, None)
        if descriptor not in self._uncertain:
            self._uncertain += (descriptor,)

    def _qualify(self, descriptor: int) -> None:
        try:
            self._owned[descriptor] = _stamp(os.fstat(descriptor))
        except BaseException:  # noqa: BLE001 - retain before initial metadata may fail
            self._lose(descriptor)
            raise ProviderClientCustodyError(self) from None

    def _adopt(self, descriptor: int) -> int:
        # An actual allocation/handoff already happened; register before checks.
        with _PIN_MUTEX:
            previous = descriptor in self._owned or descriptor in self._uncertain
            self._owned[descriptor] = None
            if previous:
                self._opaque = True
                self._lose(descriptor)
                raise ProviderClientCustodyError(self)
            self._qualify(descriptor)
        return descriptor

    def create_socket(self, socket_type: socket.SocketKind = socket.SOCK_STREAM) -> socket.socket:
        self.require_known()
        try:
            value = socket.socket(socket.AF_UNIX, socket_type | socket.SOCK_CLOEXEC)
        except BaseException:  # noqa: BLE001 - a native constructor may have acquired custody
            self._opaque = True
            raise ProviderClientCustodyError(self) from None
        descriptor = value.fileno()
        self._sockets[descriptor] = value  # Retain actual socket object before fstat.
        self._adopt(descriptor)
        return value

    def open_registration_directory(self, name: str, *, parent: int | None = None) -> int:
        """Retain each actual client ancestry slot before inspecting it."""
        return self._open_registration_path(name, parent=parent, flags=os.O_DIRECTORY, fields=5)

    def pin_registration_name(self, name: str, parent: int, identity: tuple[int, ...]) -> int:
        descriptor = self._open_registration_path(name, parent=parent, flags=0, fields=6)
        actual = self._owned[descriptor]
        if actual is None:
            raise ProviderClientCustodyError(self)
        # The held inode prevents recycling. The separately rechecked pathname
        # still has to retain its complete type, access and link metadata.
        self._owned[descriptor] = actual[:2]
        _need(actual == identity, "transport-endpoint-replaced")
        return descriptor

    def _open_registration_path(
        self, name: str, *, parent: int | None, flags: int, fields: int
    ) -> int:
        self.require_known()
        if parent is not None:
            self._matches(parent)
        try:
            descriptor = os.open(
                name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC | flags, dir_fd=parent
            )
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            raise  # Expected native refusals allocate no descriptor.
        except BaseException:  # noqa: BLE001 - interruption may have acquired a descriptor
            self._opaque = True
            raise ProviderClientCustodyError(self) from None
        self._adopt(descriptor)
        identity = self._owned[descriptor]
        if identity is None:
            raise ProviderClientCustodyError(self)
        self._owned[descriptor] = identity[:fields]
        if parent is not None:
            self._matches(parent)
        return descriptor

    def open_pidfd(self, pid: int) -> int:
        self.require_known()
        try:
            descriptor = os.pidfd_open(pid, 0)
        except BaseException:  # noqa: BLE001 - prospective owner survives native allocation ambiguity
            self._opaque = True
            raise ProviderClientCustodyError(self) from None
        return self._adopt(descriptor)

    def pin_socket_peer(self, channel: socket.socket) -> int:
        """Take a kernel pidfd for the exact peer of this retained Unix socket."""
        self.require_known()
        self._matches(channel.fileno())
        try:
            descriptor = channel.getsockopt(socket.SOL_SOCKET, _SO_PEERPIDFD)
        except OSError as error:
            if error.errno == errno.ENOPROTOOPT:
                reason = "transport-native-peer-pidfd-unavailable"
                raise ProviderTransportError(reason) from None
            self._opaque = True
            raise ProviderClientCustodyError(self) from None
        except BaseException:  # noqa: BLE001 - a prospective native descriptor remains owned
            self._opaque = True
            raise ProviderClientCustodyError(self) from None
        _need(descriptor >= 0)
        return self._adopt(descriptor)

    def require_socket_peer(self, descriptor: int, pid: int) -> None:
        """Check the acquired pidfd with ordinary reads in this caller's proc view."""
        self.live(descriptor)
        _need(fcntl.fcntl(descriptor, fcntl.F_GETFD) == fcntl.FD_CLOEXEC)
        raw = self._read_proc(Path(f"/proc/self/fdinfo/{descriptor}"), _PEER_PIDFD_INFO_BYTES)
        _need(
            [line for line in raw.splitlines() if line.startswith(b"Pid:")]
            == [f"Pid:\t{pid}".encode()]
        )
        self.live(descriptor)

    def _matches(self, descriptor: int) -> None:
        expected = self._owned.get(descriptor)
        if expected is None:
            raise ProviderClientCustodyError(self)
        try:
            _need(_stamp(os.fstat(descriptor))[: len(expected)] == expected)
        except BaseException:  # noqa: BLE001 - same-inode native failure remains retained
            self._lose(descriptor)
            raise ProviderClientCustodyError(self) from None

    def live(self, descriptor: int) -> None:
        self.require_known()
        self._matches(descriptor)
        try:
            poller = select.poll()
            poller.register(descriptor, select.POLLIN | select.POLLHUP | select.POLLERR)
            events = poller.poll(0)
        except BaseException:  # noqa: BLE001 - never follow native pidfd ambiguity with new opens
            self._lose(descriptor)
            raise ProviderClientCustodyError(self) from None
        self._matches(descriptor)
        _need(not events, "transport-peer-exited")

    def _read_proc(self, path: Path, maximum: int = _MAX_PROC) -> bytes:
        return _owned_read_proc(self, path, maximum)

    def _retire(self, descriptor: int) -> None:
        self._matches(descriptor)
        self._owned.pop(descriptor)
        try:
            if descriptor in self._sockets:
                self._sockets[descriptor].close()  # Close actual object once; no raw double-close.
            else:
                os.close(descriptor)
        except BaseException:  # noqa: BLE001 - the actual object/slot remains under custody
            self._lose(descriptor)
            raise ProviderClientCustodyError(self) from None
        self._sockets.pop(descriptor, None)

    def close(self) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        if not self._active:
            _need(self._known_slots(), "transport-client-custody-unknown")
            return
        self._active = False
        failure = None
        for descriptor in tuple(self._owned):
            if self._owned[descriptor] is None:
                self._lose(descriptor)
                continue
            try:
                self._retire(descriptor)
            except BaseException as error:  # noqa: BLE001 - drain finite known sibling roles once
                failure = error
        if failure is not None or not self._known_slots():
            raise ProviderClientCustodyError(self) from failure
        _CLIENT_PINS.discard(self)


def _custody_error(owner: _PeerPin | _ClientPin) -> ProviderTransportError:
    return (
        ProviderPeerCustodyError(owner)
        if isinstance(owner, _PeerPin)
        else ProviderClientCustodyError(owner)
    )


def _owned_read_proc(owner: _PeerPin | _ClientPin, path: Path, maximum: int) -> bytes:
    owner.require_known()
    _need(owner._active, "transport-expired")
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except BaseException:  # noqa: BLE001 - interrupted allocation may have unknown custody
        owner._opaque = True
        raise _custody_error(owner) from None
    with _PIN_MUTEX:
        owner._owned[descriptor] = None
        owner._qualify(descriptor)
    try:
        body = bytearray()
        while len(body) <= maximum:
            try:
                part = os.read(descriptor, min(65536, maximum + 1 - len(body)))
            except BaseException:  # noqa: BLE001 - read loss retains actual operated slot
                owner._lose(descriptor)
                raise _custody_error(owner) from None
            if not part:
                break
            body.extend(part)
        _need(0 < len(body) <= maximum)
        owner._matches(descriptor)
        return bytes(body)
    finally:
        if descriptor in owner._owned:
            owner._retire(descriptor)


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid, info.st_nlink


def _directory(path: Path, owner: int) -> tuple[int, tuple[tuple[int, ...], ...]]:
    _pins_known()
    _need(path.is_absolute() and ".." not in path.parts)
    _local(path)
    descriptor = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    identities = []
    try:
        for part in (None, *path.parts[1:]):
            if part is not None:
                child = os.open(
                    part,
                    os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=descriptor,
                )
                old, descriptor = descriptor, child
                os.close(old)
            info = os.fstat(descriptor)
            _need(info.st_uid in {0, owner})
            _need(not info.st_mode & 0o022 or (info.st_uid == 0 and info.st_mode & stat.S_ISVTX))
            identities.append(_stamp(info)[:5])
        return descriptor, tuple(identities)
    except BaseException:
        os.close(descriptor)
        raise


class _Endpoint:
    """Private owned-UID endpoint mechanics; public constructors always require root."""

    def __init__(
        self, path: Path, *, owner: int, gid: int, _client: _ClientPin | None = None
    ) -> None:
        _need(len(os.fsencode(path)) < _UNIX_PATH_BYTES or _client is not None)
        self.path, self.owner, self.gid = path, owner, gid
        self._client = _client
        self.parent, self.ancestry = self._capture_parent()
        self.listener: socket.socket | None = None
        self.identity: tuple[int, ...] | None = None
        self._identity_fd: int | None = None

    def _capture_parent(self) -> tuple[int, tuple[tuple[int, ...], ...]]:
        custody = self._client
        if custody is None:
            return _directory(self.path.parent, self.owner)
        custody.require_known()
        path = self.path.parent
        _need(
            path.is_absolute()
            and ".." not in path.parts
            and len(path.parts) <= _MAX_CLIENT_DIRECTORY_DEPTH
        )
        self._check_client_mount(path)
        descriptor = custody.open_registration_directory("/")
        identities = []
        for name in (None, *path.parts[1:]):
            if name is not None:
                child = custody.open_registration_directory(name, parent=descriptor)
                custody._retire(descriptor)
                descriptor = child
            info = custody._owned[descriptor]
            if info is None:
                raise ProviderClientCustodyError(custody)
            _need(info[3] in {0, self.owner} and stat.S_ISDIR(info[2]))
            _need(not info[2] & 0o022 or (info[3] == 0 and info[2] & stat.S_ISVTX))
            identities.append(info[:5])
        _need(info[4] == self.gid and stat.S_IMODE(info[2]) in _ROOT_DIRECTORY_MODES)
        return descriptor, tuple(identities)

    def _check_client_mount(self, path: Path) -> None:
        _local(path)

    @contextmanager
    def _named_parent(self) -> Generator[int]:
        _need(self.parent >= 0, "transport-expired")
        if self._client is not None and self._identity_fd is not None:
            self._client._matches(self._identity_fd)
        fresh, ancestry = self._capture_parent()
        try:
            _need(ancestry == self.ancestry and _stamp(os.fstat(self.parent))[:5] == ancestry[-1])
            yield fresh
        finally:
            if self._client is None:
                os.close(fresh)
            else:
                self._client._retire(fresh)

    def validate(self) -> None:
        with self._named_parent() as fresh:
            info = os.stat(self.path.name, dir_fd=fresh, follow_symlinks=False)
            _need(
                stat.S_ISSOCK(info.st_mode)
                and info.st_uid == self.owner
                and info.st_gid == self.gid
            )
            _need(stat.S_IMODE(info.st_mode) == _SOCKET_MODE and info.st_nlink == 1)
            _need(
                self.identity is None or _stamp(info) == self.identity,
                "transport-endpoint-replaced",
            )

    def bind(self, socket_type: socket.SocketKind = socket.SOCK_STREAM) -> socket.socket:
        info = os.fstat(self.parent)
        modes = _ROOT_DIRECTORY_MODES if self.owner == 0 else _ROOT_DIRECTORY_MODES | {0o700}
        _need(
            info.st_uid == self.owner
            and info.st_gid == self.gid
            and stat.S_IMODE(info.st_mode) in modes
        )
        listener = socket.socket(socket.AF_UNIX, socket_type | socket.SOCK_CLOEXEC)
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
            listener.bind(f"/proc/self/fd/{self.parent}/{self.path.name}")
            os.chown(self.path.name, -1, self.gid, dir_fd=self.parent, follow_symlinks=False)
            os.chmod(self.path.name, _SOCKET_MODE, dir_fd=self.parent, follow_symlinks=False)
            self.identity = _stamp(
                os.stat(self.path.name, dir_fd=self.parent, follow_symlinks=False)
            )
            self.validate()
            listener.listen(MAX_CONNECTIONS)
            listener.settimeout(0.0)
        except BaseException:
            listener.close()
            parent, self.parent = self.parent, -1
            os.close(parent)
            raise
        self.listener = listener
        return listener

    def close(self) -> None:
        if self.parent < 0:
            return
        try:
            if self.listener is not None:
                self.validate()
                os.unlink(self.path.name, dir_fd=self.parent)
        finally:
            parent, self.parent = self.parent, -1
            if self.listener is not None:
                self.listener.close()
            os.close(parent)


class UnexpectedRightsCustodyError(ProviderTransportError):
    def __init__(self, owner: _UnexpectedRights) -> None:
        self.owner = owner
        super().__init__("transport-unexpected-rights-custody-unknown")


class _UnexpectedRights:
    """Quarantine rejected SCM_RIGHTS slots; no peer/Root/effect authority."""

    def __init__(self, descriptors: tuple[int, ...]) -> None:
        self._pid = os.getpid()
        self._owned: dict[int, tuple[int, ...] | None] = dict.fromkeys(descriptors)
        self._uncertain: tuple[int, ...] = ()
        _UNCERTAIN_RIGHTS.append(self)  # All received slots BEFORE either first fstat.
        # These are exact just-received kernel allocations, with no intervening
        # metadata. Do not getattr an arbitrary remote FD merely to reject it.
        for descriptor in descriptors:
            self._owned.pop(descriptor)
            try:
                os.close(descriptor)
            except BaseException:  # noqa: BLE001 - first close may have released/reused this slot
                self._uncertain += (descriptor,)
        if self._uncertain:
            raise UnexpectedRightsCustodyError(self)
        _UNCERTAIN_RIGHTS.remove(self)


def _recv(connection: socket.socket, count: int, expected: tuple[int, int, int]) -> bytes:
    _pins_known()
    data, ancillary, flags, _ = connection.recvmsg(
        count,
        socket.CMSG_SPACE(_UCRED.size) + socket.CMSG_SPACE(_MAX_RIGHTS * array.array("i").itemsize),
        socket.MSG_CMSG_CLOEXEC,
    )
    credentials = []
    other = False
    passed = []
    for level, kind, body in ancillary:
        if (
            level == socket.SOL_SOCKET
            and kind == socket.SCM_CREDENTIALS
            and len(body) == _UCRED.size
        ):
            credentials.append(_UCRED.unpack(body))
        else:
            other = True
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                descriptors = array.array("i")
                descriptors.frombytes(body[: len(body) - len(body) % descriptors.itemsize])
                passed.extend(descriptors)
    if passed:
        _UnexpectedRights(tuple(passed))
    _need(not other and not flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC) and bool(data))
    _need(credentials == [expected], "transport-sender-refused")
    return data


def _failure(message: ProviderMessage, phase: str, code: str) -> bytes:
    return encode_reply(
        {
            "schema_version": 1,
            "controller_id": message.controller_id,
            "operation_id": message.operation_id,
            "owner_id": message.owner_id,
            "request_digest": message.request_digest,
            "command": message.command,
            "phase": phase,
            "observed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "error_code": code,
        }
    )


@dataclass(slots=True)
class _Connection:
    identifier: int
    socket: socket.socket
    peer: _PeerPin
    deadline: float
    created: float
    body: bytearray = field(default_factory=bytearray)
    expected: int | None = None
    reserved: int = 0
    output: bytes = b""
    waiting: bool = False
    execution_digest: str | None = None


@dataclass(frozen=True, slots=True)
class _Work:
    connection: _Connection
    message: ProviderMessage
    peer: _PeerPin
    reserved: int
    intake: ProviderExecutionIntake | None = None
    checkpoint: OriginalCheckpointIntake | None = None
    acknowledgement: ProviderStoppedAcknowledgement | None = None
    completion_query: ProviderStoppedAcknowledgement | None = None


class _BrokerLoop:
    """One selector plus one short-dispatch actor; no per-connection actor/process."""

    def __init__(  # noqa: PLR0913 - exact independent control/execution/binding roles
        self,
        endpoint: _Endpoint,
        peers: tuple[ProtectedProviderPeer, ...],
        authorize: Callable[[ProviderMessage], object],
        dispatch: Callable[[ProviderMessage, ProtectedProviderPeer], ProviderNativeReceipt],
        *,
        timeout: float = 5.0,
        bootstrap: ProtectedProviderBootstrap | None = None,
        receive_execution: Callable[[ReceivedProviderIntake], ProviderNativeReceipt] | None = None,
        receiver: ProtectedProviderCoordinator | None = None,
        original_listener: ProtectedProviderOwnerListener | None = None,
    ) -> None:
        self._pid = os.getpid()
        self.receiver = receiver
        self.bootstrap, self.receive_execution = bootstrap, receive_execution
        self._original_listener = original_listener
        self._receipt_key = object()
        self._active_work: _Work | None = None
        self._receipt_mutex = threading.RLock()
        self._received_intakes: dict[int, ReceivedProviderIntake] = {}
        self._registered_inspection: RegisteredOriginalInspection | None = None
        self._retained_charges: dict[int, _Work] = {}
        self._released_charge = 0
        self.endpoint, self.peers, self.authorize, self.dispatch = (
            endpoint,
            peers,
            authorize,
            dispatch,
        )
        self.timeout = _timeout(timeout)
        self._custody_known()
        self.listener = endpoint.bind()
        self._selector = selectors.DefaultSelector()
        self._wake_read, self._wake_write = socket.socketpair()
        self._wake_read.settimeout(0.0)
        self._wake_write.settimeout(0.0)
        self._selector.register(self.listener, selectors.EVENT_READ, None)
        self._selector.register(self._wake_read, selectors.EVENT_READ, "wake")
        self._queue: queue.Queue[_Work | None] = queue.Queue(MAX_QUEUE)
        self._done: queue.Queue[tuple[_Work, bytes]] = queue.Queue(MAX_QUEUE + 1)
        self._admission_mutex = threading.Lock()
        self._admitting = True
        self._connections: dict[int, _Connection] = {}
        self._reserved, self._inflight, self._next = 0, 0, 0
        self._closing = threading.Event()
        self._closed = threading.Event()
        self._failure: BaseException | None = None
        self._pid = os.getpid()
        self._actor = threading.Thread(target=self._dispatch, name="provider-dispatch")
        self._io = threading.Thread(target=self._run, name="provider-transport")
        self._actor.start()
        self._io.start()

    def _custody_known(self) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        _pins_known()
        if self.receiver is not None:
            _need(self.bootstrap is not None)
            if self.bootstrap is None:
                reason = "transport-receiver-unverified"
                raise ProviderTransportError(reason)
            require_receiver_custody(self.receiver, bootstrap=self.bootstrap)
        with self._receipt_mutex:
            for received in tuple(self._received_intakes.values()):
                received._custody_known()  # Closed receipts can still have known FD custody.
            if self._registered_inspection is not None:
                self._registered_inspection.require_known()

    def _wake(self) -> None:
        with suppress(BlockingIOError, OSError):
            self._wake_write.send(b"x")

    def _authorize_dispatch(self, work: _Work) -> None:
        self._custody_known()  # All actual associated owners precede new metadata.
        self.endpoint.validate()
        work.peer.validate()
        self.authorize(work.message)
        if self.receiver is not None and (work.intake is not None or work.checkpoint is not None):
            self.receiver._require_open_receipt_admission(self, work, _key=self._receipt_key)

    def _dispatch(self) -> None:
        while (work := self._queue.get()) is not None:
            self._active_work = work
            try:
                if work.intake is not None or work.checkpoint is not None:
                    reply = self._dispatch_admission(work)
                else:
                    reply = self._dispatch_control(work)
                require_reply_scope(work.message, reply)
                frame = encode_reply(reply)
            except BaseException:  # noqa: BLE001 - callbacks/receipt publication may own native custody
                frame = _failure(work.message, "uncertain", "HFMNT010")
            finally:
                self._active_work = None
                # A partially constructed or claimed received owner retains this
                # exact pin. Neither callback failure nor disconnect closes it.
                owned = any(value._work is work for value in tuple(self._received_intakes.values()))
                if not owned and not self._inspection_owns(work):
                    try:
                        work.peer.close()
                    except BaseException as error:  # noqa: BLE001 - retain actual peer owner
                        self._failure = error
                        frame = _failure(work.message, "uncertain", "HFMNT010")
            self._done.put((work, frame))
            self._wake()

    def _dispatch_admission(self, work: _Work) -> ProviderNativeReceipt:
        with self._admission_mutex:
            _need(self._admitting, "transport-admission-held")
            self._authorize_dispatch(work)
            if work.checkpoint is not None:
                return self._dispatch_original(work)
            callback = self.receive_execution
            if callback is None:
                reason = "transport-execution-unavailable"
                raise ProviderTransportError(reason)
            _need(len(self._received_intakes) < MAX_QUEUE, "transport-capacity")
            received = ReceivedProviderIntake(self, work, _key=self._receipt_key)
            reply = callback(received)
            received._require_transferred()
            return reply

    def _dispatch_control(self, work: _Work) -> ProviderNativeReceipt:
        self._authorize_dispatch(work)
        if work.completion_query is not None or work.acknowledgement is not None:
            return self._dispatch_stopped_control(work)
        _need(work.message.command != "execute", "transport-execute-intake-required")
        stopped = None
        if self.receiver is not None:
            abort = self.receiver._prelaunch_control(self, work, _key=self._receipt_key)
            if abort is not None:
                return abort
        if self.receiver is not None and work.message.command == "observe":
            stopped = self.receiver._stopped_observation(
                self, work, _key=self._receipt_key
            ) or self.receiver._original_observation(self, work, _key=self._receipt_key)
        return stopped or self.dispatch(work.message, work.peer.expected)

    def _dispatch_stopped_control(self, work: _Work) -> ProviderNativeReceipt:
        receiver = self.receiver
        if receiver is None:
            reason = "transport-stopped-ack-unavailable"
            raise ProviderTransportError(reason)
        if work.completion_query is not None:
            return receiver._stopped_completion(self, work, _key=self._receipt_key)
        return receiver._receive_stopped_ack(self, work, _key=self._receipt_key)

    def _dispatch_original(self, work: _Work) -> ProviderNativeReceipt:
        listener, receiver = self._original_listener, self.receiver
        if listener is None or receiver is None:
            reason = "transport-original-inspection-unavailable"
            raise ProviderTransportError(reason)
        inspection = listener._retain_original_inspection(self, work, _key=self._receipt_key)
        with self._receipt_mutex:
            self._registered_inspection = inspection
        return receiver.submit_original_inspection(inspection)

    def _retire_stopped_receipts(
        self, receiver: ProtectedProviderCoordinator, item: _CoordinatorWork, *, _key: object
    ) -> None:
        """Revoke operation-specific pins and preserve the live service registration."""
        from hfcache.storage_provider_broker import CoordinatorState  # noqa: PLC0415

        _need(self.receiver is receiver and self.bootstrap is receiver.bootstrap)
        _need(_key is receiver._received_key and threading.get_ident() == receiver._actor_identity)
        original, listener, primary = item.original, self._original_listener, item.received
        _need(listener is not None and primary is not None)
        if primary is None or listener is None:
            raise ProviderTransportError
        with receiver._condition:
            _need(
                receiver._active is item
                and item.state == CoordinatorState.FINALIZING
                and item.intakes_retiring
                and not item.intakes_retired
            )
        with listener._mutex:
            registration = listener._registration
        if original is None:
            listener.require_registered_execution(primary)
        else:
            _need(original._listener is listener and original._work.checkpoint is original.packet)
            _need(original.packet.message == item.message)
        with self._receipt_mutex, receiver._condition, listener._mutex:
            _need(
                receiver._active is item
                and item.state == CoordinatorState.FINALIZING
                and item.intakes_retiring
                and not item.intakes_retired
            )
            _need(listener._registration is registration and item.original is original)
            if original is not None:
                _need(self._registered_inspection is original and listener._inspection is original)
                _need(registration is original._registration)
                original.require_known()
            _need(item.received is primary and primary in item.aliases)
            _need(item.stopped_ack_proof is not None)
            for received in item.aliases:
                _need(received._loop is self and received.message == item.message)
                _need(received._receiver is receiver and received._receiver_key is _key)
                _need(receiver._received_intakes.get(id(received)) is received)
                _need(self._received_intakes.get(id(received)) is received)
                received.require_known()
            for received in item.aliases:
                received.close()
            if original is not None:
                original._peer.close()
            # Any uncertain close leaves every native owner strongly retained.
            for received in item.aliases:
                del self._received_intakes[id(received)]
                del receiver._received_intakes[id(received)]
                self._release_receipt_charge(received._work)
            if original is not None:
                self._release_receipt_charge(original._work)
                self._registered_inspection = listener._inspection = item.original = None
            item.intakes_retired = True
        self._wake()

    def _release_receipt_charge(self, work: _Work) -> None:
        # Completion may arrive after retirement. In that order, the selector
        # sees the missing receipt and subtracts the charge itself.
        if self._retained_charges.pop(id(work), None) is work:
            self._released_charge += work.reserved

    def _inspection_owns(self, work: _Work) -> bool:
        listener = self._original_listener
        # Consult actual registered ownership also if dispatch was interrupted
        # before the successful return stored its alias on the loop.
        inspection = None if listener is None else listener._inspection
        return inspection is not None and inspection._peer is work.peer

    def _drop(self, connection: _Connection) -> None:
        if self._connections.get(connection.identifier) is not connection:
            return
        self._connections.pop(connection.identifier, None)
        self._reserved -= connection.reserved
        connection.reserved = 0
        with suppress(KeyError):
            self._selector.unregister(connection.socket)
        connection.socket.close()
        try:
            connection.peer.close()
        except BaseException as error:  # noqa: BLE001 - actual unresolved pin remains retained
            self._failure = error

    def _accept(self) -> None:
        self._custody_known()
        connection, _ = self.listener.accept()
        pin = None
        try:
            _need(not self._closing.is_set() and len(self._connections) < MAX_CONNECTIONS)
            self._custody_known()
            self.endpoint.validate()
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
            pin = _PeerPin.capture(connection, self.peers)
            connection.settimeout(0.0)
            now = time.monotonic()
            self._next += 1
            item = _Connection(self._next, connection, pin, now + self.timeout, now)
            self._connections[item.identifier] = item
            self._selector.register(connection, selectors.EVENT_READ, item)
        except (OSError, ValueError, KeyError):
            connection.close()
            if pin is not None:
                pin.close()

    def _read(self, connection: _Connection) -> None:
        self._custody_known()
        count = _HEADER.size if connection.expected is None else _HEADER.size + connection.expected
        peer = connection.peer.expected
        connection.body.extend(
            _recv(
                connection.socket,
                min(65536, count - len(connection.body)),
                (peer.pid, peer.uid, peer.gid),
            )
        )
        if connection.expected is None and len(connection.body) == _HEADER.size:
            size = _HEADER.unpack(connection.body)[0]
            _need(_MIN_JSON_BYTES <= size <= MAX_EXECUTION_INTAKE_BYTES)
            execution_intake_payload_size(bytes(connection.body))
            # Reserve raw/framed, decoded inner and derived inventory byte roles
            # plus bounded peer facts BEFORE allocating/parsing a complete frame.
            charge = 4 * size + _RECEIVED_METADATA_BYTES
            _need(self._reserved + charge <= MAX_REQUEST_MEMORY, "transport-capacity")
            connection.expected, connection.reserved = size, charge
            self._reserved += charge
        if (
            connection.expected is None
            or len(connection.body) != _HEADER.size + connection.expected
        ):
            return
        work = self._decode_work(connection, bytes(connection.body))
        try:
            self._queue.put_nowait(work)
        except queue.Full:
            work.peer.close()
            self._reserved -= connection.reserved
            connection.reserved = 0
            connection.output = _failure(work.message, "refused", "HFMNT010")
            self._selector.modify(connection.socket, selectors.EVENT_WRITE, connection)
        else:
            connection.reserved = 0  # Work retains bytes/custody until its callback returns.
            connection.waiting = True
            self._inflight += 1
            self._selector.unregister(connection.socket)
        connection.body.clear()

    def _decode_work(self, connection: _Connection, frame: bytes) -> _Work:
        size = len(frame) - _HEADER.size
        intake = None
        checkpoint = None
        acknowledgement = None
        completion_query = None
        if frame.startswith(b'{"context_json":', _HEADER.size):
            intake = decode_execution_intake(frame)  # Flat scan precedes JSON allocation.
            _need(
                connection.execution_digest in {None, intake.digest},
                "transport-context-replacement",
            )
            connection.execution_digest = intake.digest
            message = intake.message
        elif frame.startswith(_CHECKPOINT_PREFIX, _HEADER.size):
            _need(self._original_listener is not None)
            _need(size <= MAX_CHECKPOINT_INTAKE_BYTES)
            checkpoint = decode_checkpoint_intake(frame)
            _need(connection.execution_digest in {None, checkpoint.digest})
            connection.execution_digest = checkpoint.digest
            message = checkpoint.message
        elif frame.startswith(STOPPED_ACK_PREFIX, _HEADER.size):
            _need(self.receiver is not None)
            acknowledgement = decode_stopped_ack(frame)
            message = stopped_ack_message(acknowledgement)
        elif frame.startswith(STOPPED_COMPLETION_QUERY_PREFIX, _HEADER.size):
            _need(self.receiver is not None)
            completion_query = decode_stopped_completion_query(frame)
            message = stopped_ack_message(completion_query)
        else:
            _need(size <= MAX_REQUEST_BYTES)
            message = decode_request(frame)
            _need(message.command != "execute", "transport-execute-intake-required")
        connection.peer.validate()
        self.authorize(message)
        return _Work(
            connection,
            message,
            connection.peer.clone(),
            connection.reserved,
            intake,
            checkpoint,
            acknowledgement,
            completion_query,
        )

    def _write(self, connection: _Connection) -> None:
        sent = connection.socket.send(connection.output)
        _need(sent > 0)
        connection.output = connection.output[sent:]
        if not connection.output:
            connection.expected = None
            connection.waiting = False
            connection.deadline = time.monotonic() + self.timeout
            self._selector.modify(connection.socket, selectors.EVENT_READ, connection)

    def _completions(self) -> None:
        with self._receipt_mutex:
            self._reserved -= self._released_charge
            self._released_charge = 0
        while True:
            try:
                work, frame = self._done.get_nowait()
            except queue.Empty:
                return
            self._inflight -= 1
            with self._receipt_mutex:
                if self._inspection_owns(work) or any(
                    value._work is work for value in tuple(self._received_intakes.values())
                ):
                    self._retained_charges[id(work)] = work
                else:
                    self._reserved -= work.reserved
            current = self._connections.get(work.connection.identifier)
            if current is work.connection:
                current.output = frame
                self._selector.register(current.socket, selectors.EVENT_WRITE, current)

    def _run(self) -> None:  # noqa: PLR0912 - one bounded transport shutdown state machine
        try:
            while True:
                self._completions()
                now = time.monotonic()
                for connection in tuple(self._connections.values()):
                    if now >= min(
                        connection.deadline, connection.created + MAX_SESSION_SECONDS
                    ) or (self._closing.is_set() and not connection.waiting):
                        self._drop(connection)
                if self._closing.is_set() and not self._inflight:
                    break
                for key, mask in self._selector.select(0.05):
                    if key.data == "wake":
                        self._wake_read.recv(4096)
                    elif key.data is None:
                        self._accept()
                    else:
                        connection = key.data
                        try:
                            if mask & selectors.EVENT_READ:
                                self._read(connection)
                            if mask & selectors.EVENT_WRITE:
                                self._write(connection)
                        except BlockingIOError:
                            continue
                        except (OSError, ValueError, KeyError):
                            self._drop(connection)
        except BaseException as error:  # noqa: BLE001 - preserve unknown in-flight callback ownership
            self._failure = error
            # Never close the owner while an accepted callback remains unresolved.
            while self._inflight:
                self._completions()
                time.sleep(0.05)
        finally:
            self._queue.put(None)
            self._actor.join()
            for connection in tuple(self._connections.values()):
                self._drop(connection)
            self._selector.close()
            self._wake_read.close()
            self._wake_write.close()
            try:
                self._custody_known()
                self.endpoint.close()
            except BaseException as error:  # noqa: BLE001 - retain endpoint replacement failure
                self._failure = error
            self._closed.set()

    def close(self, *, timeout: float = 5.0) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        self._closing.set()
        self._wake()
        _need(self._closed.wait(_timeout(timeout)), "transport-busy")
        self._io.join()
        _need(self._failure is None, "transport-unverified")

    def stop_admission(self, *, timeout: float) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        maximum = _timeout(timeout)
        self._admitting = False
        _need(self._admission_mutex.acquire(timeout=maximum), "transport-busy")
        self._admission_mutex.release()


class ProviderBrokerServer:
    """Protected root listener. Transport drain is never actual broker-work drain."""

    def __init__(  # noqa: PLR0913 - independent protected transport and receipt owners
        self,
        bootstrap: ProtectedProviderBootstrap,
        peers: tuple[ProtectedProviderPeer, ...],
        dispatch: Callable[[ProviderMessage, ProtectedProviderPeer], ProviderNativeReceipt],
        *,
        receive_execution: Callable[[ReceivedProviderIntake], ProviderNativeReceipt] | None = None,
        receiver: ProtectedProviderCoordinator | None = None,
        original_listener: ProtectedProviderOwnerListener | None = None,
    ) -> None:
        _need(type(bootstrap) is ProtectedProviderBootstrap and os.getresuid() == (0, 0, 0))
        _need(receiver is not None, "transport-receiver-required")
        if receiver is None:
            reason = "transport-receiver-required"
            raise ProviderTransportError(reason)
        require_receiver_custody(receiver, bootstrap=bootstrap)
        if original_listener is not None:
            from hfcache.storage_provider_owner_registration import (  # noqa: PLC0415 - private Root route
                ProtectedProviderOwnerListener,
            )

            _need(type(original_listener) is ProtectedProviderOwnerListener)
            _need(original_listener._bootstrap is bootstrap)
        bootstrap.validate_protected_inputs()
        _need(type(peers) is tuple and 1 <= len(peers) <= MAX_CONNECTIONS)
        settings = bootstrap.settings
        for peer in peers:
            _need(type(peer) is ProtectedProviderPeer)
            peer.__post_init__()
            _need(
                (peer.profile, peer.controller_id, peer.selection_digest, peer.uid, peer.gid)
                == (
                    settings.profile,
                    settings.scope.controller_id,
                    settings.selection_digest,
                    settings.service_uid,
                    settings.service_gid,
                )
            )
        _need(len({peer.pid for peer in peers}) == len(peers))

        def authorize(message: ProviderMessage) -> None:
            bootstrap.validate_protected_inputs()
            _need(message.controller_id == settings.scope.controller_id)
            if message.command == "execute":
                bootstrap.authorize(message)

        # Keep partial native startup on this same prospective server owner.
        self._loop = _BrokerLoop.__new__(_BrokerLoop)
        self._loop.__init__(
            _Endpoint(
                settings.runtime_directory / "provider.sock", owner=0, gid=settings.service_gid
            ),
            peers,
            authorize,
            dispatch,
            bootstrap=bootstrap,
            receive_execution=receive_execution,
            receiver=receiver,
            original_listener=original_listener,
        )

    def close(self, *, timeout: float = 5.0) -> None:
        self._loop.close(timeout=timeout)

    def stop_admission(self, *, timeout: float = 5.0) -> None:
        """Hold new intakes and keep scoped observations and stopped ACKs usable."""
        self._loop.stop_admission(timeout=timeout)


class _ProviderPeerSession:
    """Retain the protected endpoint, connected socket and native peer."""

    def __init__(
        self,
        endpoint: _Endpoint,
        *,
        server_uid: int,
        timeout: float,
        socket_type: socket.SocketKind = socket.SOCK_STREAM,
        bind_socket_peer: bool = False,
    ) -> None:
        self._prepare_connection(timeout)
        try:
            self._connect_peer(
                endpoint,
                server_uid=server_uid,
                socket_type=socket_type,
                bind_socket_peer=bind_socket_peer,
            )
        except BaseException:
            self.close()
            raise

    def _prepare_connection(self, timeout: float) -> None:
        self._pid, self._active = os.getpid(), False
        self._mutex = threading.RLock()
        self._timeout = _timeout(timeout)
        self._endpoint: _Endpoint | None = None
        self._peerfd = -1
        self._start: int | None = None
        self._custody = _ClientPin(self)

    def _connect_peer(
        self,
        endpoint: _Endpoint,
        *,
        server_uid: int,
        socket_type: socket.SocketKind,
        registration_wait: _RegistrationWait | None = None,
        bind_socket_peer: bool = False,
    ) -> None:
        self._endpoint = endpoint
        if endpoint._client is None:
            self._custody._adopt(endpoint.parent)
        else:
            _need(endpoint._client is self._custody)
        if registration_wait is None:
            endpoint.validate()
        else:
            self._await_registration_name(endpoint, registration_wait)
        self._socket = self._custody.create_socket(socket_type)
        if endpoint.identity is None:
            endpoint.identity = _stamp(
                os.stat(endpoint.path.name, dir_fd=endpoint.parent, follow_symlinks=False)
            )
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        self._socket.settimeout(self._timeout)
        if registration_wait is None:
            destination = (
                str(endpoint.path)
                if endpoint._client is None
                else f"/proc/self/fd/{endpoint.parent}/{endpoint.path.name}"
            )
            self._socket.connect(destination)
        else:
            _need(endpoint._identity_fd is not None)
            destination = f"/proc/self/fd/{endpoint._identity_fd}"
            self._connect_registration_listener(endpoint, destination, registration_wait)
            self._socket.settimeout(self._timeout)
        self._credentials = _credentials(self._socket)
        _need(self._credentials[1] == server_uid and self._credentials[0] > 1)
        if bind_socket_peer:
            _need(socket_type in {socket.SOCK_STREAM, socket.SOCK_SEQPACKET})
            self._peerfd = self._custody.pin_socket_peer(self._socket)
            self._custody.require_socket_peer(self._peerfd, self._credentials[0])
        else:
            self._peerfd = self._custody.open_pidfd(self._credentials[0])
            self._start = _start(self._credentials[0], reader=self._custody._read_proc)
        endpoint.validate()
        self._custody.live(self._peerfd)
        self._active = True

    def _await_registration_name(self, endpoint: _Endpoint, wait: _RegistrationWait) -> None:
        """Observe only the fixed socket name while Root publishes its listener."""
        while True:
            wait.remaining()
            self._custody._matches(endpoint.parent)
            with endpoint._named_parent() as parent:
                try:
                    info = os.stat(endpoint.path.name, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    _need(stat.S_ISSOCK(info.st_mode) and info.st_uid == endpoint.owner)
                    _need(info.st_nlink == 1)
                    if info.st_gid == endpoint.gid and stat.S_IMODE(info.st_mode) == _SOCKET_MODE:
                        endpoint.identity = _stamp(info)
                        endpoint._identity_fd = self._custody.pin_registration_name(
                            endpoint.path.name, parent, endpoint.identity
                        )
                        return
            wait.pause()

    def _connect_registration_listener(
        self, endpoint: _Endpoint, destination: str, wait: _RegistrationWait
    ) -> None:
        while True:
            endpoint.validate()
            self._socket.settimeout(min(wait.remaining(), self._timeout))
            wait.remaining()
            try:
                self._socket.connect(destination)
            except OSError as error:
                if error.errno != errno.ECONNREFUSED:
                    raise
                # This connect never established a peer. The retained name must
                # still denote the exact same socket before attempting again.
                wait.pause()
            else:
                return

    @contextmanager
    def borrow_server(self) -> Generator[tuple[tuple[int, int, int], int]]:
        _need(os.getpid() == self._pid, "transport-expired")
        with self._mutex:
            endpoint = self._endpoint
            if not self._active or endpoint is None:
                reason = "transport-expired"
                raise ProviderTransportError(reason)
            self._custody.require_known()
            self._custody._matches(self._socket.fileno())
            self._custody._matches(endpoint.parent)
            endpoint.validate()
            _need(_credentials(self._socket) == self._credentials)
            if self._start is None:
                self._custody.require_socket_peer(self._peerfd, self._credentials[0])
            else:
                self._custody.live(self._peerfd)
                _need(_start(self._credentials[0], reader=self._custody._read_proc) == self._start)
            yield self._credentials, self._peerfd

    def close(self) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        with self._mutex:
            self._active = False
            self._peerfd = -1
            if self._endpoint is not None:
                self._endpoint.parent = -1
            if custody := getattr(self, "_custody", None):
                custody.close()  # Repeated uncertain close remains an owned refusal.


class ProviderBrokerSession(_ProviderPeerSession):
    """Owned live execute/control peer. Native replies are observations."""

    def __init__(
        self, endpoint: _Endpoint, *, server_uid: int, timeout: float, _native_peer: bool = False
    ) -> None:
        super().__init__(
            endpoint, server_uid=server_uid, timeout=timeout, bind_socket_peer=_native_peer
        )
        self._native_registration: ProviderOwnerRegistrationSession | None = None
        self._checkpoint_key = object()
        self._checkpoint_publication: OriginalCheckpointPublication | None = None
        self._outcome_key = object()
        self._observed_compound: FailedRealizationStoppedOutcome | None = None
        self._outcome_publication: StoppedOutcomePublication | None = None
        self._bare_uncertain_outcome = False
        self._prelaunch_abort: ProviderMessage | None = None

    def exchange(self, message: ProviderMessage) -> ProviderNativeReceipt:
        return self._exchange_frame(message, encode_request(message))

    def exchange_execution(
        self, message: ProviderMessage, context: ProviderExecutionContext
    ) -> ProviderNativeReceipt:
        return self._exchange_frame(message, encode_execution_intake(message, context))

    def exchange_committed_execution(self, committed_frame: bytes) -> ProviderNativeReceipt:
        """Send the exact prepared frame without reconstructing the selected SQL context."""
        intake = decode_execution_intake(committed_frame)
        return self._exchange_frame(intake.message, committed_frame)

    def exchange_original_checkpoint(self, committed_frame: bytes) -> ProviderNativeReceipt:
        """Observe the Root receiver for the exact selected owner's committed frame."""
        checkpoint = decode_checkpoint_intake(committed_frame)
        return self._exchange_frame(checkpoint.message, committed_frame)

    def observe_original_checkpoint(
        self, committed_frame: bytes, *, read_only: bool = False
    ) -> OriginalCheckpointPublication | None:
        """Retain the exact observed publication on its live privileged channel."""
        _need(os.getpid() == self._pid, "transport-expired")
        checkpoint = decode_checkpoint_intake(committed_frame)
        message, frame = checkpoint.message, committed_frame
        if read_only:
            message = original_checkpoint_observation(message)
            frame = encode_request(message)
        with self._mutex:
            _need(self._checkpoint_publication is None)
            receipt = self._exchange_frame(message, frame)
            if receipt.phase in {"accepted", "running"} or (
                read_only and receipt.phase == "uncertain"
            ):
                return None
            facts = decode_original_checkpoint_reply(receipt, message=checkpoint.message)
            with self.borrow_server() as (credentials, _):
                _need(credentials[1] == 0)
                publication = OriginalCheckpointPublication(self, facts, _key=self._checkpoint_key)
                self._checkpoint_publication = publication
                return publication

    def observe_stopped_outcome(self, committed_frame: bytes) -> StoppedOutcomePublication | None:
        """Retain a scoped stopped report from the authenticated provider session."""
        _need(os.getpid() == self._pid, "transport-expired")
        intake = decode_execution_intake(committed_frame)
        message = intake.message
        _need(supports_stopped_outcome(message))
        observe_body = json.loads(message.canonical_bytes)
        del observe_body["request"]
        observe_body["command"] = "observe"
        frame = encode_request(observe_body)
        with self._mutex:
            _need(self._outcome_publication is None)
            self._prelaunch_abort = None
            reply = self._exchange_frame(decode_request(frame), frame)
            self._bare_uncertain_outcome = (
                reply.phase == "uncertain"
                and reply.observation_bytes is None
                and reply.evidence_bytes is None
                and reply.error_code is None
                and reply.message is None
            )
            if reply.phase == "running" and reply.evidence_bytes is not None:
                from hfcache.storage_provider_failed_realization_stopped import (  # noqa: PLC0415
                    PRELAUNCH_ABORT_OFFER,
                )

                if reply.evidence_bytes == PRELAUNCH_ABORT_OFFER:
                    _need(
                        message.request is not None
                        and message.request.action == "realize"
                        and message.request.target_id != "default"
                    )
                    _need(reply.observation_bytes is reply.message is reply.error_code is None)
                    self._prelaunch_abort = decode_request(
                        encode_request(observe_body | {"command": "drain"})
                    )
            if reply.phase in {"accepted", "running", "uncertain"}:
                return None
            _need(reply.phase == "observed" and reply.evidence_bytes is not None)
            if reply.evidence_bytes is None:
                reason = "transport-stopped-outcome-missing"
                raise ProviderTransportError(reason)
            with self.borrow_server() as (credentials, _):
                _need(credentials[1] == 0)
                evidence = reply.evidence_bytes
                try:
                    outcome = decode_stopped_outcome(
                        evidence, context=intake.context, message=message
                    )
                except ProviderStoppedOutcomeError:
                    from hfcache.storage_provider_failed_realization_stopped import (  # noqa: PLC0415
                        decode_failed_realization_stopped_outcome,
                    )

                    compound = decode_failed_realization_stopped_outcome(
                        evidence, context=intake.context, message=message
                    )
                    _need(
                        reply.observation_bytes is None
                        and reply.error_code is None
                        and reply.message is None
                    )
                    self._observed_compound = compound
                    outcome = compound
                try:
                    publication = StoppedOutcomePublication(
                        self, intake, outcome, _key=self._outcome_key
                    )
                except BaseException:
                    self._observed_compound = None
                    raise
                self._outcome_publication = publication
                return publication

    def offer_stopped_ack(self, publication: StoppedOutcomePublication) -> ProviderNativeReceipt:
        """Offer the acknowledgement only after the exact selected SQL read-back."""
        _need(type(publication) is StoppedOutcomePublication and publication._session is self)
        frame = publication.committed_acknowledgement()
        return self._exchange_frame(stopped_ack_message(decode_stopped_ack(frame)), frame)

    def observe_stopped_completion(self, committed_ack: bytes) -> bool:
        """Read the authenticated final disposition without offering an ACK again."""
        ack = decode_stopped_ack(committed_ack)
        frame = encode_stopped_completion_query(committed_ack)
        reply = self._exchange_frame(stopped_ack_message(ack), frame)
        if reply.phase in {"running", "uncertain"}:
            return False
        _need(
            reply.phase == "observed"
            and reply.evidence_bytes == stopped_completion_evidence(ack)
            and reply.observation_bytes is None
            and reply.error_code is None
            and reply.message is None
        )
        return True

    def _exchange_frame(self, message: ProviderMessage, frame: bytes) -> ProviderNativeReceipt:
        with self.borrow_server():
            try:
                deadline = time.monotonic() + self._timeout
                self._socket.settimeout(max(0.001, deadline - time.monotonic()))
                self._socket.sendall(frame)
                header = self._read(_HEADER.size, deadline)
                size = _HEADER.unpack(header)[0]
                _need(_MIN_JSON_BYTES <= size <= MAX_REPLY_BYTES)
                reply = decode_reply(header + self._read(size, deadline))
                require_reply_scope(message, reply)
            except BaseException:
                # A partial/timed-out frame cannot be reused as a later reply.
                # Closing this observation channel never cancels broker work.
                self.close()
                raise
            else:
                return reply

    def _read(self, size: int, deadline: float) -> bytes:
        data = bytearray()
        while len(data) < size:
            remaining = deadline - time.monotonic()
            _need(remaining > 0, "transport-timeout")
            self._socket.settimeout(remaining)
            data.extend(_recv(self._socket, min(65536, size - len(data)), self._credentials))
        return bytes(data)


class OriginalCheckpointPublication:
    """Current selected-process receipt of one historical Root checkpoint."""

    def __init__(
        self, session: ProviderBrokerSession, proof: OriginalCheckpointReply, *, _key: object
    ) -> None:
        _need(type(session) is ProviderBrokerSession and session._checkpoint_key is _key)
        _need(type(proof) is OriginalCheckpointReply)
        self._session, self._proof, self._pid, self._key = session, proof, os.getpid(), _key
        self._recorded = False

    @property
    def proof(self) -> OriginalCheckpointReply:
        return self._proof

    def _require_current(self) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        session = self._session
        session._custody.require_known()
        _need(session._active and session._checkpoint_publication is self)
        _need(session._checkpoint_key is self._key and not self._recorded)

    def validate(self) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        with self._session.borrow_server() as (credentials, _):
            _need(credentials[1] == 0)
            self._require_current()

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        """Local retained state only while SQL owns a transaction."""
        _need(os.getpid() == self._pid, "transport-expired")
        with self._session._mutex:
            self._require_current()
            yield
            self._require_current()

    def _record_complete(self) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        with self._session._mutex:
            self._require_current()
            self._recorded = True


class StoppedOutcomePublication:
    """One actual session's report for the selected controller's terminal write."""

    def __init__(
        self,
        session: ProviderBrokerSession,
        intake: ProviderExecutionIntake,
        outcome: ProviderStoppedOutcome,
        *,
        _key: object,
    ) -> None:
        _need(type(session) is ProviderBrokerSession and session._outcome_key is _key)
        _need(type(intake) is ProviderExecutionIntake)
        _need(
            type(outcome) is ProviderStoppedOutcome
            or (outcome is not None and getattr(session, "_observed_compound", None) is outcome)
        )
        self._session, self._pid, self._key = session, os.getpid(), _key
        self._intake, self._outcome = intake, outcome
        self._acknowledgement: bytes | None = None

    @property
    def intake(self) -> ProviderExecutionIntake:
        return self._intake

    @property
    def outcome(self) -> ProviderStoppedOutcome:
        return self._outcome

    @property
    def operation_id(self) -> str:
        return self._intake.message.operation_id

    @property
    def owner_id(self) -> str:
        return self._intake.message.owner_id

    @property
    def request_digest(self) -> str:
        return self._intake.message.request_digest

    @property
    def evidence_digest(self) -> str:
        return self._outcome.digest

    def _require_session(self) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        session = self._session
        session._custody.require_known()
        _need(session._active and session._outcome_publication is self)
        _need(session._outcome_key is self._key)
        observed = getattr(session, "_observed_compound", None)
        if observed is not None or type(self._outcome) is not ProviderStoppedOutcome:
            _need(observed is not None and observed is self._outcome)

    def _require_current(self) -> None:
        self._require_session()
        _need(self._acknowledgement is None)

    def validate(self) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        with self._session.borrow_server() as (credentials, _):
            _need(credentials[1] == 0)
            self._require_current()

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        _need(os.getpid() == self._pid, "transport-expired")
        with self._session._mutex:
            self._require_current()
            yield
            self._require_current()

    def _record_complete(self, acknowledgement: bytes) -> None:
        _need(os.getpid() == self._pid, "transport-expired")
        require_stopped_ack(decode_stopped_ack(acknowledgement), self._outcome)
        with self._session._mutex:
            self._require_current()
            self._acknowledgement = acknowledgement

    def committed_acknowledgement(self) -> bytes:
        _need(os.getpid() == self._pid, "transport-expired")
        with self._session._mutex:
            self._require_session()
            raw = self._acknowledgement
            if raw is None:
                reason = "transport-stopped-outcome-uncommitted"
                raise ProviderTransportError(reason)
            return raw


class ProviderBrokerClient:
    """Unprivileged typed host-view client; endpoint comes from protected configuration.

    Private container UID/PID translations need separately qualified integration;
    this initial client never weakens root-peer checks to accept an unmapped peer.
    """

    def __init__(self, endpoint: Path) -> None:
        self._path = endpoint

    def session(
        self,
        *,
        timeout: float = 5.0,
        _native_registration: ProviderOwnerRegistrationSession | None = None,
    ) -> ProviderBrokerSession:
        if _native_registration is not None:
            return self._registered_native_session(_native_registration, timeout=timeout)
        return ProviderBrokerSession(
            _Endpoint(self._path, owner=0, gid=os.getegid()), server_uid=0, timeout=timeout
        )

    def _registered_native_session(
        self, registration: ProviderOwnerRegistrationSession, *, timeout: float
    ) -> ProviderBrokerSession:
        from hfcache.storage_provider_owner_registration import (  # noqa: PLC0415 - native only
            ProviderOwnerRegistrationSession,
        )

        _need(type(registration) is ProviderOwnerRegistrationSession)
        with registration.borrow_server() as (original, pidfd):
            endpoint = registration._endpoint
            if endpoint is None:
                raise ProviderTransportError
            _need(original[1] == 0 and registration._start is None)
            _need(registration._offered and registration._offered_packet is not None)
            _need(self._path == endpoint.path.with_name("provider.sock"))
            current = ProviderBrokerSession(
                _Endpoint(self._path, owner=0, gid=os.getegid()),
                server_uid=0,
                timeout=timeout,
                _native_peer=True,
            )
            try:
                with current.borrow_server() as (peer, _):
                    _need(peer == original)
                    registration._custody.require_socket_peer(pidfd, original[0])
                    current._native_registration = registration
            except BaseException:
                current.close()
                raise
            return current

    def exchange(self, message: ProviderMessage, *, timeout: float = 5.0) -> ProviderNativeReceipt:
        session = self.session(timeout=timeout)
        try:
            return session.exchange(message)
        finally:
            session.close()

    def exchange_execution(
        self, message: ProviderMessage, context: ProviderExecutionContext, *, timeout: float = 5.0
    ) -> ProviderNativeReceipt:
        session = self.session(timeout=timeout)
        try:
            return session.exchange_execution(message, context)
        finally:
            session.close()
