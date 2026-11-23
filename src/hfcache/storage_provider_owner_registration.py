"""Dedicated transfer of the two original selected-controller locks (INV-026)."""

# The private registration uses the existing transport's retained peer and FD ledger.
# ruff: noqa: SLF001

from __future__ import annotations

import array
import fcntl
import hashlib
import json
import os
import re
import socket
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import MAX_APPROVED_POLICIES, ProtectedProviderBootstrap
from hfcache.storage_provider_intake import OriginalCheckpointIntake, decode_checkpoint_intake
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope, _load, _text, canonical
from hfcache.storage_provider_issuer_service import ProtectedNativeIssuerService
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    _digest,
    _version,
    decode_request,
    encode_request,
)
from hfcache.storage_provider_protocol import _canonical as _wire_canonical
from hfcache.storage_provider_received_intake import ReceivedProviderIntake
from hfcache.storage_provider_transport import (
    _MAX_RIGHTS,
    _PIN_MUTEX,
    _UCRED,
    MAX_IO_SECONDS,
    ProtectedProviderPeer,
    ProviderPeerCustodyError,
    ProviderTransportError,
    _BrokerLoop,
    _Endpoint,
    _PeerPin,
    _pins_known,
    _ProviderPeerSession,
    _RegistrationWait,
    _stamp,
    _timeout,
    _UnexpectedRights,
    _Work,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.host_helper_client import HostHelperClient, OwnerRegistrationEnrollment
    from hfcache.native_issuer_fixture import HeldNativeIssuerFixtureStartup
    from hfcache.storage_provider_protocol import ProviderMessage
    from hfcache.storage_provider_rootless_issuer import ProtectedRootlessIssuerService

_MAX_PACKET_BYTES = 512
_NATIVE_IO_SECONDS = 2
_SOCKET_NAME = "owner-registration.sock"
_NATIVE_ENDPOINT = Path("/run/hfcache-storage-provider") / _SOCKET_NAME
_NATIVE_PUBLICATION_SECONDS = 300
_FDINFO_BYTES = 16384
_OWNER_RIGHTS = 2
_LOCK_MODE = 0o600
_INSPECTION_KEY = object()
_KIND = "storage-provider-owner-registration"
_READINESS_OPERATION = "0" * 32  # Generated provider operation UUIDs cannot have this value.
_UNMOUNT_READINESS_OPERATION = "0" * 16 + "f" * 16  # Also outside the generated UUIDv4 space.
_INITIALIZE_READINESS_OPERATION = "0" * 16 + "e" * 16
_INITIALIZATION_POLICIES_OPERATION = "0" * 16 + "d" * 16
_NATIVE_INITIALIZE_READY_EVIDENCE = _wire_canonical(
    {"kind": "storage-provider-native-receiver-ready", "ordinary_initialize": True}
)
_NATIVE_INITIALIZE_UNMOUNT_READY_EVIDENCE = _wire_canonical(
    {
        "kind": "storage-provider-native-receiver-ready",
        "ordinary_initialize": True,
        "ordinary_unmount": True,
    }
)
_NATIVE_READY_EVIDENCE = _wire_canonical({"kind": "storage-provider-native-receiver-ready"})
_NATIVE_UNMOUNT_READY_EVIDENCE = _wire_canonical(
    {"kind": "storage-provider-native-receiver-ready", "ordinary_unmount": True}
)
_FIELDS = {"schema_version", "kind", "controller_id", "selection_digest", "epoch_digest", "boot_id"}
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_SOURCE_LOCK = re.compile(
    rb"^lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+WRITE\s+([1-9][0-9]*)\s+"
    rb"([0-9a-fA-F]+):([0-9a-fA-F]+):([1-9][0-9]*)\s+0\s+EOF$",
    re.MULTILINE,
)


class ProviderOwnerRegistrationError(ProviderTransportError):
    """Fixed local refusal for the independent owner-registration channel."""

    def __init__(self) -> None:
        super().__init__("provider-owner-registration-unverified")


def _need(condition: object) -> None:
    if not condition:
        raise ProviderOwnerRegistrationError


@dataclass(frozen=True, slots=True)
class ProviderOwnerRegistration:
    scope: ProviderInventoryScope
    boot_id: str

    @classmethod
    def decode(cls, raw: bytes) -> ProviderOwnerRegistration:
        try:
            value = _load(raw, _MAX_PACKET_BYTES)
            _need(set(value) == _FIELDS and canonical(value) == raw)
            _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
            _need(value["kind"] == _KIND)
            return cls(
                ProviderInventoryScope(
                    value["controller_id"], value["selection_digest"], value["epoch_digest"]
                ),
                _text(value["boot_id"], _UUID),
            )
        except (ValueError, TypeError, RecursionError):
            raise ProviderOwnerRegistrationError from None

    def encode(self) -> bytes:
        raw = canonical(
            {
                "schema_version": 1,
                "kind": _KIND,
                "controller_id": self.scope.controller_id,
                "selection_digest": self.scope.selection_digest,
                "epoch_digest": self.scope.epoch_digest,
                "boot_id": self.boot_id,
            }
        )
        _need(self.decode(raw) == self)
        return raw


class ProviderOwnerRegistrationSession(_ProviderPeerSession):
    """One original-lock offer to the dedicated protected Root endpoint."""

    _fixture_startup: HeldNativeIssuerFixtureStartup | None = None

    def __init__(self, path: Path, *, timeout: float = 5) -> None:
        self._connect_registration(path, timeout=timeout)

    def _connect_registration(
        self,
        path: Path,
        *,
        timeout: float,
        wait_for_listener: float | None = None,
        bind_socket_peer: bool = False,
        _fixture: HeldNativeIssuerFixtureStartup | None = None,
        _operator_stop: threading.Event | None = None,
    ) -> None:
        """Attach only once after a caller has retained the exact session."""
        _need(not hasattr(self, "_pid"))
        _need(path.name == _SOCKET_NAME)
        self._offered = False
        self._native_send_attempted = False
        self._projected_helper: HostHelperClient | None = None
        self._offered_packet: ProviderOwnerRegistration | None = None
        self._stopping: threading.Event | None = None
        seconds = _timeout(wait_for_listener) if wait_for_listener is not None else None
        if _operator_stop is not None:
            _need(path == _NATIVE_ENDPOINT and _fixture is None and wait_for_listener is None)
            _need(bind_socket_peer and timeout == _NATIVE_IO_SECONDS)
            self._stopping = _operator_stop
            seconds = _NATIVE_PUBLICATION_SECONDS
        if _fixture is not None:
            from hfcache.native_issuer_fixture import (  # noqa: PLC0415 - optional fixture role
                HeldNativeIssuerFixtureStartup,
            )

            _need(type(_fixture) is HeldNativeIssuerFixtureStartup)
            _need(
                path == _fixture.registration_path
                and type(timeout) is int
                and timeout == _NATIVE_IO_SECONDS
                and wait_for_listener is None
                and bind_socket_peer is True
            )
            seconds, self._stopping = _fixture._registration_publication_budget(self)
            self._fixture_startup = _fixture
        wait = _RegistrationWait(time.monotonic() + seconds, self._stopping) if seconds else None
        self._prepare_connection(timeout)
        try:
            endpoint = _Endpoint(path, owner=0, gid=os.getegid(), _client=self._custody)
            self._connect_peer(
                endpoint,
                server_uid=0,
                socket_type=socket.SOCK_SEQPACKET,
                registration_wait=wait,
                bind_socket_peer=bind_socket_peer,
            )
        except BaseException:
            self.close()
            raise

    def _connect_projected(
        self,
        helper: HostHelperClient,
        *,
        enrollment: OwnerRegistrationEnrollment | None = None,
        stopping: threading.Event | None = None,
    ) -> None:
        """Open the separately approved, fixed read-only container projection once."""
        from hfcache.host_helper_client import HostHelperClient  # noqa: PLC0415
        from hfcache.host_protocol import WRITE_SECONDS  # noqa: PLC0415
        from hfcache.storage_provider_rootless_donor import (  # noqa: PLC0415
            connect_projected_registration,
        )

        _need(not hasattr(self, "_pid") and type(helper) is HostHelperClient)
        _need(helper.binding.profile == "rootless")
        self._offered = False
        self._offered_packet = None
        self._stopping = stopping
        self._projected_enrollment = enrollment
        self._projected_send_attempted = False
        self._projected_pre_send: Callable[[], None] | None = None
        self._projected_helper = helper
        self._prepare_connection(WRITE_SECONDS)
        try:
            if enrollment is None:
                _need(stopping is None)
                connect_projected_registration(self)
            else:
                _need(stopping is not None)
                helper.binding.require_owner_registration(enrollment)
                wait = _RegistrationWait(time.monotonic() + MAX_IO_SECONDS, stopping)
                connect_projected_registration(self, wait=wait)
        except BaseException:
            self.close()
            raise

    def offer(self, packet: ProviderOwnerRegistration, startup: int, sql: int) -> None:
        """Offer once. Delivery or timeout supplies no Root registration result."""
        with self.borrow_server():
            _need(not self._offered)
            _need(self._stopping is None or not self._stopping.is_set())
            self._offered = True
            self._offered_packet = packet
            if self._projected_helper is None:
                _send_registration(self._socket, packet, startup, sql, self)
            else:
                self._offer_projected(self._projected_helper, packet, startup, sql)

    def _offer_projected(
        self, helper: HostHelperClient, packet: ProviderOwnerRegistration, startup: int, sql: int
    ) -> None:
        from hfcache.host_protocol import SERVER_SECONDS, WRITE_SECONDS  # noqa: PLC0415
        from hfcache.storage_provider_rootless_donor import receive_projected_phase  # noqa: PLC0415
        from hfcache.storage_provider_rootless_rendezvous import RegistrationPhase  # noqa: PLC0415

        deadline = time.monotonic() + SERVER_SECONDS
        queued = receive_projected_phase(self, packet, RegistrationPhase.QUEUED, deadline=deadline)
        attempt = queued.attempt
        if self._projected_enrollment is None:
            status = helper._begin_registration_status(attempt, deadline=deadline)
        else:
            helper.binding.require_owner_registration(self._projected_enrollment)
            status = helper._begin_registration_status(
                attempt, deadline=deadline, enrollment=self._projected_enrollment
            )
        qualified = receive_projected_phase(
            self,
            packet,
            RegistrationPhase.QUALIFIED,
            deadline=deadline,
            expected_attempt=attempt,
            status=status,
        )
        transfer = qualified.expires_ns / 10**9
        _need(0 < transfer - time.monotonic() <= WRITE_SECONDS)
        with self.borrow_server():
            if self._projected_enrollment is not None:
                if self._projected_pre_send is None:
                    raise ProviderOwnerRegistrationError
                self._projected_pre_send()
                helper.binding.require_owner_registration(self._projected_enrollment)
                _need(self._stopping is not None and not self._stopping.is_set())

            def before_send() -> None:
                remaining = min(deadline, transfer) - time.monotonic()
                _need(remaining > 0 and not status.done())
                _need(self._stopping is None or not self._stopping.is_set())
                self._socket.settimeout(remaining)
                if self._projected_enrollment is not None:
                    self._projected_send_attempted = True

            _send_registration(self._socket, packet, startup, sql, before_send=before_send)
        # The helper keeps the original exchange until the broker releases its
        # bridge. Its ordinary response supplies no registration receipt. The
        # existing bounded client owns this worker through its completion.


def _native_readiness_message(  # noqa: PLR0913 - distinct compatible probes on the same observe frame
    registration: ProviderOwnerRegistration,
    policy: tuple[int, str],
    nonce: str,
    *,
    unmount_readiness: bool = False,
    initialize_readiness: bool = False,
    initialization_policies: bool = False,
) -> ProviderMessage:
    """Read-only nonce correlating the exact live registration and approved policy."""
    _need(sum((unmount_readiness, initialize_readiness, initialization_policies)) <= 1)
    operation = _UNMOUNT_READINESS_OPERATION if unmount_readiness else _READINESS_OPERATION
    if initialize_readiness:
        operation = _INITIALIZE_READINESS_OPERATION
    elif initialization_policies:
        operation = _INITIALIZATION_POLICIES_OPERATION
    scope = hashlib.sha256(
        canonical(
            {
                "registration_sha256": hashlib.sha256(registration.encode()).hexdigest(),
                "policy": policy,
            }
        )
    ).hexdigest()
    return decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": registration.scope.controller_id,
                "operation_id": operation,
                "owner_id": nonce,
                "request_digest": scope,
                "command": "observe",
            }
        )
    )


def _initialization_policy_evidence(
    policies: tuple[tuple[int, str], ...], *, unmount: bool
) -> bytes:
    """Protected pairs from this receiver's qualified bootstrap for this observation."""
    return _wire_canonical(
        {
            "kind": "storage-provider-native-initialization-policies",
            "approved_policies": sorted(policies),
            "ordinary_unmount": unmount,
        }
    )


def _decode_initialization_policies(raw: bytes) -> tuple[tuple[tuple[int, str], ...], bool]:
    value = _load(raw, MAX_EVIDENCE_BYTES)
    _need(set(value) == {"kind", "approved_policies", "ordinary_unmount"})
    _need(value["kind"] == "storage-provider-native-initialization-policies")
    rows, unmount = value["approved_policies"], value["ordinary_unmount"]
    _need(type(rows) is list and 1 <= len(rows) <= MAX_APPROVED_POLICIES)
    _need(type(unmount) is bool)
    pairs: list[tuple[int, str]] = []
    for pair in rows:
        _need(type(pair) is list and len(pair) == 2)  # noqa: PLR2004 - version/digest pair
        version, digest = _version(pair[0]), _digest(pair[1])
        _need(not pairs or pairs[-1][0] < version)
        pairs.append((version, digest))
    _need(raw == _wire_canonical(value))
    return tuple(pairs), unmount


def _packet_socket(connection: socket.socket) -> None:
    _need(connection.family == socket.AF_UNIX)
    _need(connection.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) == socket.SOCK_SEQPACKET)
    timeout = connection.gettimeout()
    _need(timeout is not None and 0 <= timeout <= MAX_IO_SECONDS)


def _send_registration(  # noqa: PLR0913 - native and projected donor checks precede the same sendmsg
    connection: socket.socket,
    packet: ProviderOwnerRegistration,
    startup: int,
    sql: int,
    native: ProviderOwnerRegistrationSession | None = None,
    *,
    before_send: Callable[[], None] | None = None,
) -> None:
    """Send the exact loaned descriptors once on the separate registration socket."""
    _packet_socket(connection)
    raw = packet.encode()
    rights = array.array("i", (startup, sql))
    if native is not None:
        _need(native._stopping is None or not native._stopping.is_set())
        _need(native._socket is connection and not native._native_send_attempted)
        native._native_send_attempted = True
    if before_send is not None:
        before_send()
    _need(connection.sendmsg([raw], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, rights)]) == len(raw))


def _retain_rights(peer: _PeerPin, rights: list[int]) -> None:
    # Both kernel slots are retained before the first observation of either.
    with _PIN_MUTEX:
        collisions = set(rights) & peer._owned.keys()
        peer._owned.update(dict.fromkeys(rights))
        if collisions:
            for descriptor in collisions:
                peer._lose(descriptor)
            raise ProviderPeerCustodyError(peer)
        for descriptor in rights:
            peer._qualify(descriptor)


def _receive_registration(
    connection: socket.socket,
    peer: _PeerPin,
    *,
    adopt: Callable[[tuple[int, int]], None] | None = None,
    deadline: float | None = None,
) -> tuple[ProviderOwnerRegistration, tuple[int, int]]:
    """Bind ancillary rights to one complete packet and the actual kernel peer."""
    _packet_socket(connection)
    _need(connection.getsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED) == 1)
    peer.validate()
    integers = array.array("i").itemsize
    if deadline is not None:
        remaining = deadline - time.monotonic()
        _need(remaining > 0)
        connection.settimeout(remaining)
    try:
        raw, ancillary, flags, _ = connection.recvmsg(
            _MAX_PACKET_BYTES + 1,
            socket.CMSG_SPACE(_UCRED.size) + socket.CMSG_SPACE(_MAX_RIGHTS * integers),
            socket.MSG_CMSG_CLOEXEC,
        )
    except (BlockingIOError, TimeoutError):
        raise
    except BaseException:  # noqa: BLE001 - interrupted descriptor receiving may be ambiguous
        peer._opaque = True
        raise ProviderPeerCustodyError(peer) from None
    credentials: list[tuple[int, int, int]] = []
    rights: list[int] = []
    rights_records = 0
    unexpected = False
    for level, kind, body in ancillary:
        if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
            descriptors = array.array("i")
            trailing = len(body) % integers
            descriptors.frombytes(body[: len(body) - trailing])
            rights.extend(descriptors)
            rights_records += 1
            unexpected |= bool(trailing)
        elif level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS:
            if len(body) == _UCRED.size:
                credentials.append(_UCRED.unpack(body))
            else:
                unexpected = True
        else:
            unexpected = True
    expected = peer.expected
    complete_body = not flags & socket.MSG_TRUNC and 0 < len(raw) <= _MAX_PACKET_BYTES
    if (
        credentials != [(expected.pid, expected.uid, expected.gid)]
        or unexpected
        or flags & socket.MSG_CTRUNC
        or rights_records != 1
        or len(rights) != _OWNER_RIGHTS
        or (adopt is None and not complete_body)
    ):
        if rights:
            _UnexpectedRights(tuple(rights))
        raise ProviderOwnerRegistrationError
    _retain_rights(peer, rights)
    first, second = rights
    if adopt is not None:
        # ADR177 keeps the authenticated pair even when its application packet is unusable.
        adopt((first, second))
        _need(complete_body)
    return ProviderOwnerRegistration.decode(raw), (first, second)


def _stock_lock_label(address: int | str) -> None:
    _need(
        os.getxattr(address, "security.selinux").removesuffix(b"\0")
        == b"system_u:object_r:hfcache_stock_rootless_lock_t:s0"
    )


def _require_lock_description(
    peer: _PeerPin, descriptor: int, *, stock: bool = False
) -> tuple[int, ...]:
    peer._matches(descriptor)
    try:
        identity = peer._owned[descriptor]
        if identity is None:
            raise ProviderOwnerRegistrationError
        device, inode, mode, uid, gid, links = identity
        _need(stat.S_ISREG(mode) and stat.S_IMODE(mode) == _LOCK_MODE)
        _need(uid == peer.expected.uid and links == 1)
        _need(fcntl.fcntl(descriptor, fcntl.F_GETFD) == fcntl.FD_CLOEXEC)
        flags = fcntl.fcntl(descriptor, fcntl.F_GETFL)
        _need(flags & os.O_ACCMODE == os.O_RDWR and not flags & os.O_PATH)
        fdinfo = peer._read_proc(Path(f"/proc/self/fdinfo/{descriptor}"), _FDINFO_BYTES)
        if stock:
            _need(gid == peer.expected.gid)
            _stock_lock_label(descriptor)
            _need(sum(line.startswith(b"lock:") for line in fdinfo.splitlines()) == 1)
        match = _SOURCE_LOCK.findall(fdinfo)
        _need(
            len(match) == 1
            and (int(match[0][0]), int(match[0][1], 16), int(match[0][2], 16), int(match[0][3]))
            == (peer.expected.pid, os.major(device), os.minor(device), inode)
        )
    except OSError:
        peer._lose(descriptor)
        raise ProviderPeerCustodyError(peer) from None
    peer._matches(descriptor)
    return identity


def _require_lock(
    peer: _PeerPin, descriptor: int, path: Path, *, stock: bool = False
) -> tuple[int, ...]:
    identity = _require_lock_description(peer, descriptor, stock=stock)
    # Verify the protected local name without opening the lock itself or
    # dropping any OFD. The configured paths never come from the peer packet.
    _need(peer.registered_lock_name(path) == identity)
    peer._matches(descriptor)
    return identity


class _RegisteredOwnerLocks:
    """Retain actual lock custody and live peer provenance; no issuer/effect grant."""

    def __init__(  # noqa: PLR0913 - actual pair, fixed names and optional enforcing stock role
        self,
        peer: _PeerPin,
        descriptors: tuple[int, int],
        registration: ProviderOwnerRegistration,
        paths: tuple[Path, Path],
        sql_inode: int,
        *,
        stock: bool = False,
    ) -> None:
        self._peer = peer
        self._descriptors = descriptors
        self._paths = paths
        self._sql_inode = sql_inode
        self._stock = stock
        self.registration = registration

    def validate(self) -> None:
        self._peer.validate()
        first, second = (
            _require_lock(self._peer, descriptor, path, stock=self._stock)
            for descriptor, path in zip(self._descriptors, self._paths, strict=True)
        )
        _need(first[:2] != second[:2] and second[1] == self._sql_inode)
        self._peer.validate()

    def close(self) -> None:
        self._peer.close()


def _validate_paths(paths: tuple[Path, Path]) -> None:
    _need(paths[0] != paths[1])
    _need(all(path.is_absolute() and ".." not in path.parts for path in paths))
    _need(paths[1].name == ".owner.lock")


def _receive_owner_locks(
    connection: socket.socket,
    peer: ProtectedProviderPeer,
    registration: ProviderOwnerRegistration,
    *,
    paths: tuple[Path, Path],
    sql_inode: int,
) -> _RegisteredOwnerLocks:
    """Receive custody for an independently selected peer and fixed local paths."""
    _validate_paths(paths)
    _need(type(sql_inode) is int and 0 < sql_inode < 2**64)
    _need(
        (registration.scope.controller_id, registration.scope.selection_digest)
        == (peer.controller_id, peer.selection_digest)
    )
    pin = _PeerPin.capture(connection, (peer,))
    try:
        result = _receive_pinned_owner_locks(connection, pin, registration, paths, sql_inode)
    except ProviderPeerCustodyError:
        raise
    except BaseException:
        pin.close()
        raise
    return result


def _receive_pinned_owner_locks(
    connection: socket.socket,
    pin: _PeerPin,
    registration: ProviderOwnerRegistration,
    paths: tuple[Path, Path],
    sql_inode: int,
) -> _RegisteredOwnerLocks:
    packet, descriptors = _receive_registration(connection, pin)
    _need(packet == registration)
    result = _RegisteredOwnerLocks(pin, descriptors, packet, paths, sql_inode)
    result.validate()
    return result


class ProtectedProviderOwnerListener:
    """One Root-owned intake for a separately qualified selected service peer."""

    def __init__(
        self,
        bootstrap: ProtectedProviderBootstrap,
        peer: ProtectedProviderPeer,
        *,
        startup_lock: Path,
        sql_lock: Path,
        issuer: ProtectedNativeIssuerService | ProtectedRootlessIssuerService,
    ) -> None:
        _need(type(bootstrap) is ProtectedProviderBootstrap and os.getresuid() == (0, 0, 0))
        _need(type(peer) is ProtectedProviderPeer)
        _pins_known()
        settings = bootstrap.settings
        endpoint_parent = settings.runtime_directory
        if settings.profile == "rootless":
            from hfcache.storage_provider_rootless_issuer import (  # noqa: PLC0415 - separate protected TCB
                ProtectedRootlessIssuerService,
            )

            _need(settings.archive_mode == "manual-writer")
            if type(issuer) is not ProtectedRootlessIssuerService:
                raise ProviderOwnerRegistrationError
            endpoint_parent = issuer.registration_parent(bootstrap, peer)
        else:
            _need(settings.profile == "native" and type(issuer) is ProtectedNativeIssuerService)
        _need(
            (peer.profile, peer.uid, peer.gid, peer.controller_id, peer.selection_digest)
            == (
                settings.profile,
                settings.service_uid,
                settings.service_gid,
                settings.scope.controller_id,
                settings.selection_digest,
            )
        )
        paths = startup_lock, sql_lock
        _validate_paths(paths)
        epoch = bootstrap.admission_epoch()
        scope = ProviderInventoryScope(
            settings.scope.controller_id,
            settings.selection_digest,
            hashlib.sha256(epoch).hexdigest(),
        )
        self._packet = ProviderOwnerRegistration(scope, settings.boot_id)
        self._paths = paths
        self._sql_inode = int(json.loads(epoch)["selection"]["lock_inode"])
        self._bootstrap, self._peer, self._epoch = bootstrap, peer, epoch
        self._issuer = issuer
        self._pid, self._mutex = os.getpid(), threading.Lock()
        self._closed = False
        self._registration: _RegisteredOwnerLocks | None = None
        self._unverified_pin: _PeerPin | None = None
        self._inspection: RegisteredOriginalInspection | None = None
        issuer.require_registration_peer(bootstrap, peer)
        self._endpoint = _Endpoint(
            endpoint_parent / _SOCKET_NAME, owner=0, gid=settings.service_gid
        )
        self._listener = self._endpoint.bind(socket.SOCK_SEQPACKET)

    def observe(self) -> _RegisteredOwnerLocks | None:
        """Observe one offer, retaining its pin even if selection then changes."""
        _need(os.getpid() == self._pid)
        with self._mutex:
            _need(not self._closed and self._registration is None and self._unverified_pin is None)
            _pins_known()
            _need(self._bootstrap.admission_epoch() == self._epoch)
            self._endpoint.validate()
            try:
                connection, _ = self._listener.accept()
            except BlockingIOError:
                return None
            pending: _RegisteredOwnerLocks | None = None
            with connection:
                rootless_deadline = None
                if self._bootstrap.settings.profile == "rootless":
                    # ADR 182 keeps the helper protocol outside the native broker closure.
                    from hfcache.host_protocol import SERVER_SECONDS  # noqa: PLC0415

                    rootless_deadline = time.monotonic() + SERVER_SECONDS
                connection.settimeout(_NATIVE_IO_SECONDS)
                connection.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
                if rootless_deadline is not None:
                    from hfcache.storage_provider_rootless_issuer import (  # noqa: PLC0415 - separate protected TCB
                        ProtectedRootlessIssuerService,
                    )

                    issuer = self._issuer
                    if type(issuer) is not ProtectedRootlessIssuerService:
                        raise ProviderOwnerRegistrationError
                    with issuer.registration_pin(
                        self._endpoint, connection, self._packet, deadline=rootless_deadline
                    ) as pin:
                        rootless_deadline = pin.deadline

                        def retain(_descriptors: tuple[int, int]) -> None:
                            # The pin already owns both qualified kernel slots. Keep it through a
                            # malformed packet or failed current proof without admitting an owner.
                            self._unverified_pin = pin
                            pin.registered = True

                        packet, descriptors = _receive_registration(
                            connection, pin, adopt=retain, deadline=pin.deadline
                        )
                        _need(packet == self._packet)
                        pending = _RegisteredOwnerLocks(
                            pin,
                            descriptors,
                            packet,
                            self._paths,
                            self._sql_inode,
                            stock=issuer._manager_pins is not None
                            and issuer._manager_pins.inputs.stock_phase is not None,
                        )
                        pending.validate()
                    if issuer._manager_pins is not None:
                        _need(
                            tuple(_stamp(os.fstat(fd)) for fd in pending._descriptors)
                            == issuer._manager_pins.locks
                        )
                else:
                    self._registration = _receive_owner_locks(
                        connection,
                        self._peer,
                        self._packet,
                        paths=self._paths,
                        sql_inode=self._sql_inode,
                    )
            self._issuer.require_registration_peer(self._bootstrap, self._peer)
            _need(self._bootstrap.admission_epoch() == self._epoch)
            _need(rootless_deadline is None or time.monotonic() < rootless_deadline)
            if pending is not None:
                # Until this return the listener owns the refused-offer retirement path.
                self._registration = pending
                self._unverified_pin = None
            return self._registration

    def close(self) -> None:
        """Close intake separately. The caller still owns the registered locks."""
        _need(os.getpid() == self._pid)
        with self._mutex:
            if not self._closed:
                self._closed = True
                self._endpoint.close()

    @property
    def rootless_offer_possible(self) -> bool:
        """Whether the closed listener could have authorized the original donor's send."""
        from hfcache.storage_provider_rootless_issuer import (  # noqa: PLC0415
            ProtectedRootlessIssuerService,
        )

        with self._mutex:
            _need(os.getpid() == self._pid and self._closed)
            _pins_known()
            issuer = self._issuer
            if type(issuer) is not ProtectedRootlessIssuerService:
                raise ProviderOwnerRegistrationError
            return issuer._qualified_attempted

    def retire_refused_rootless_offer(self) -> None:
        """Explicitly retire known refused custody after intake closes."""
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))
        with self._mutex:
            _need(
                self._closed
                and self._registration is None
                and self._bootstrap.settings.profile == "rootless"
            )
            pin = self._unverified_pin
            if pin is None:
                raise ProviderOwnerRegistrationError
            pin.require_known()
            pin.close()
            self._unverified_pin = None

    def require_registered_execution(self, received: ReceivedProviderIntake) -> None:
        """Recheck current issuer and original locks for a retained execution."""
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))
        _need(type(received) is ReceivedProviderIntake)
        received.require_known()
        loop, receiver = received._loop, received._receiver
        _need(type(loop) is _BrokerLoop and loop._original_listener is self)
        _need(loop.bootstrap is received.bootstrap is self._bootstrap)
        _need(receiver is not None and loop.receiver is receiver)
        if receiver is None:
            raise ProviderOwnerRegistrationError
        _need(threading.current_thread() is receiver._thread)
        _need(threading.get_ident() == receiver._actor_identity)
        with self._mutex:
            registration = self._registration
        if type(registration) is not _RegisteredOwnerLocks:
            raise ProviderOwnerRegistrationError
        _need(type(self._issuer) is ProtectedNativeIssuerService)
        _need(registration.registration == self._packet)
        _need(registration._paths == self._paths and registration._sql_inode == self._sql_inode)
        _need(registration._peer.expected == self._peer == received.peer)
        _need(registration._peer is not received._peer_pin)
        _need(
            received.context.scope == self._packet.scope
            and received.boot_id == self._packet.boot_id
        )
        _need(received.selected_epoch == self._epoch)

        received._require_transferred()
        received.validate()
        registration.validate()
        self._issuer.require_registration_peer(self._bootstrap, self._peer)
        registration.validate()
        received.validate()
        with self._mutex:
            _need(self._registration is registration)

    def _retain_original_inspection(
        self, loop: _BrokerLoop, work: _Work, *, _key: object
    ) -> RegisteredOriginalInspection:
        """Join the actual active transport work to this live registration."""
        _need(os.getpid() == self._pid)
        _need(type(loop) is _BrokerLoop and type(work) is _Work)
        # Rootless receipt can stage original OFDs. Further protected work
        # needs a refreshed observer actor and independently qualified broker.
        _need(type(self._issuer) is ProtectedNativeIssuerService)
        _need(loop._original_listener is self and loop.bootstrap is self._bootstrap)
        _need(loop._active_work is work and loop._receipt_key is _key)
        _need(threading.current_thread() is loop._actor)
        peer, packet = work.peer, work.checkpoint
        _need(type(peer) is _PeerPin and type(packet) is OriginalCheckpointIntake)
        if packet is None:
            raise ProviderOwnerRegistrationError
        _need(work.message == packet.message and peer is not work.connection.peer)
        with self._mutex:
            _pins_known()
            registration = self._registration
            if registration is None:
                raise ProviderOwnerRegistrationError
            _need(peer.expected == self._peer)
            _need(packet.message.controller_id == self._packet.scope.controller_id)
            _need(
                decode_checkpoint_intake(
                    len(packet.canonical_bytes).to_bytes(4, "big") + packet.canonical_bytes
                )
                == packet
            )
            self._bootstrap.authorize(packet.message)
            _need(self._bootstrap.admission_epoch() == self._epoch)
            peer.validate()
            registration.validate()
            previous = self._inspection
            if previous is not None:
                _need(previous.packet == packet)
                previous.require_known()
                return previous
            inspection = RegisteredOriginalInspection(
                self, registration, work, _key=_INSPECTION_KEY
            )
            self._inspection = inspection
            return inspection


class RegisteredOriginalInspection:
    """Actual first-use and retained peer custody for one original inspection."""

    def __init__(
        self,
        listener: ProtectedProviderOwnerListener,
        registration: _RegisteredOwnerLocks,
        work: _Work,
        *,
        _key: object,
    ) -> None:
        _need(_key is _INSPECTION_KEY and type(listener) is ProtectedProviderOwnerListener)
        packet = work.checkpoint
        if packet is None:
            raise ProviderOwnerRegistrationError
        self._listener = listener
        self._registration = registration
        self._work, self._peer = work, work.peer
        self.packet = packet

    @property
    def registration(self) -> ProviderOwnerRegistration:
        return self._registration.registration

    def require_known(self) -> None:
        listener = self._listener
        _need(os.getpid() == listener._pid)
        _pins_known()
        _need(listener._inspection is self and listener._registration is self._registration)
        _need(self._peer.expected == listener._peer)

    def validate(self) -> None:
        """Recheck this current registered owner without reconstructing a capability."""
        self.require_known()
        listener = self._listener
        self._peer.validate()
        self._registration.validate()
        listener._issuer.require_registration_peer(listener._bootstrap, self._peer.expected)
        _need(listener._bootstrap.admission_epoch() == listener._epoch)
        listener._bootstrap.authorize(self.packet.message)
