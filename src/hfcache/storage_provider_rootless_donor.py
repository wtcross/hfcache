"""The keep-id API's kernel-authenticated, read-only registration projection."""

# This private donor uses the existing session-local descriptor custodian.
# ruff: noqa: SLF001
from __future__ import annotations

import array
import os
import select
import socket
import time
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.host_protocol import SCM_PIDFD
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES
from hfcache.storage_provider_rootless_projection import (
    PROJECTED_LABEL_BYTES,
    ROOTLESS_PROVIDER_PARENT,
    ROOTLESS_PROVIDER_SOCKET,
    ROOTLESS_SERVICE_ID,
    ROOTLESS_UNMAPPED_ID,
    _visible,
    stock_writer_level,
)
from hfcache.storage_provider_rootless_rendezvous import (
    REGISTRATION_FRAME_BYTES,
    RegistrationPhase,
    check_registration_frame,
)
from hfcache.storage_provider_transport import (
    _MAX_RIGHTS,
    _PIN_MUTEX,
    _UCRED,
    ProviderClientCustodyError,
    ProviderTransportError,
    _credentials,
    _Endpoint,
    _security,
    _stamp,
)

if TYPE_CHECKING:
    from concurrent.futures import Future

    from hfcache.storage_provider_owner_registration import (
        ProviderOwnerRegistration,
        ProviderOwnerRegistrationSession,
    )
    from hfcache.storage_provider_rootless_rendezvous import RegistrationNotice
    from hfcache.storage_provider_transport import (
        _ClientPin,
        _ProviderPeerSession,
        _RegistrationWait,
    )

_PROJECTED_CREDENTIALS = (0, ROOTLESS_UNMAPPED_ID, ROOTLESS_UNMAPPED_ID)
_BROKER = b"system_u:system_r:hfcache_storage_provider_broker_t:"
_SO_PASSPIDFD = 76
_FD_INFO_BYTES = 16384
_FRAME_CONTROL = socket.CMSG_SPACE(_UCRED.size) + socket.CMSG_SPACE(
    (_MAX_RIGHTS + 1) * array.array("i").itemsize
)


def _need(value: object) -> None:
    if not value:
        reason = "storage-provider-rootless-donor-unverified"
        raise ProviderTransportError(reason)


class _ProjectedEndpoint(_Endpoint):
    """Only the fixed read-only directory may sit below an overlay image root."""

    def __init__(self, custody: _ClientPin) -> None:
        self._mount_proof = None
        self._socket_ctime: int | None = None
        super().__init__(
            Path(ROOTLESS_PROVIDER_PARENT) / ROOTLESS_PROVIDER_SOCKET,
            owner=ROOTLESS_UNMAPPED_ID,
            gid=ROOTLESS_SERVICE_ID,
            _client=custody,
        )

    def _check_client_mount(self, path: Path) -> None:
        custody = self._client
        if custody is None:
            raise AssertionError
        _need(path == ROOTLESS_PROVIDER_PARENT)
        raw = custody._read_proc(Path("/proc/self/mountinfo"), MAX_MOUNTINFO_BYTES)
        row = _visible(ROOTLESS_PROVIDER_PARENT, raw, require_local_ancestry=False)
        _need(row.mount_point == ROOTLESS_PROVIDER_PARENT and "ro" in row.options)
        _need("rw" not in row.options)
        if self._mount_proof is None:
            self._mount_proof = row
        _need(row == self._mount_proof)

    def _capture_parent(self) -> tuple[int, tuple[tuple[int, ...], ...]]:
        descriptor, ancestry = super()._capture_parent()
        custody, row = self._client, self._mount_proof
        if custody is None or row is None:
            raise AssertionError
        _need(all(info[3] == 0 for info in ancestry[:-1]))
        _need(ancestry[-1][3] == ROOTLESS_UNMAPPED_ID)
        raw = custody._read_proc(Path(f"/proc/self/fdinfo/{descriptor}"), _FD_INFO_BYTES)
        _need(
            [line for line in raw.splitlines() if line.startswith(b"mnt_id:")]
            == [f"mnt_id:\t{row.mount_id}".encode()]
        )
        device = ancestry[-1][0]
        _need((os.major(device), os.minor(device)) == row.device)
        return descriptor, ancestry

    def validate(self) -> None:
        super().validate()
        info = os.stat(self.path.name, dir_fd=self.parent, follow_symlinks=False)
        _need(info.st_dev == os.fstat(self.parent).st_dev)
        if self._socket_ctime is None:
            self._socket_ctime = info.st_ctime_ns
        _need(info.st_ctime_ns == self._socket_ctime)

    def pin_name(self) -> int:
        custody = self._client
        if custody is None:
            raise AssertionError
        self.validate()
        _need(self._identity_fd is None)
        named = os.stat(self.path.name, dir_fd=self.parent, follow_symlinks=False)
        _need(named.st_ctime_ns == self._socket_ctime)
        self.identity = _stamp(named)
        descriptor = custody.pin_registration_name(self.path.name, self.parent, self.identity)
        self._identity_fd = descriptor
        _need(os.fstat(descriptor).st_ctime_ns == self._socket_ctime)
        self.validate()
        return descriptor


def _local_projected_label(custody: _ClientPin) -> bytes:
    # SELinux copies the client's MLS range to the server's accepted socket.
    # Obtain that range independently in the caller's own kernel process view.
    current = custody._read_proc(Path("/proc/self/attr/current"), PROJECTED_LABEL_BYTES)
    level = stock_writer_level(current)
    if level is None:
        reason = "storage-provider-rootless-donor-unverified"
        raise ProviderTransportError(reason)
    return _BROKER + level


def connect_projected_registration(
    session: _ProviderPeerSession, *, wait: _RegistrationWait | None = None
) -> None:
    custody = session._custody
    _need(os.getpid() == 1 and os.getresuid() == (ROOTLESS_SERVICE_ID,) * 3)
    _need(os.getresgid() == (ROOTLESS_SERVICE_ID,) * 3)
    label = _local_projected_label(custody)
    endpoint = _ProjectedEndpoint(custody)
    session._endpoint = endpoint
    if wait is None:
        name = endpoint.pin_name()
    else:
        session._await_registration_name(endpoint, wait)
        name = endpoint._identity_fd
        if name is None:
            reason = "storage-provider-rootless-donor-unverified"
            raise ProviderTransportError(reason)
        endpoint.validate()
    sock = custody.create_socket(socket.SOCK_SEQPACKET)
    session._socket = sock
    sock.settimeout(session._timeout)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    sock.setsockopt(socket.SOL_SOCKET, _SO_PASSPIDFD, 1)
    destination = f"/proc/self/fd/{name}"
    if wait is None:
        sock.connect(destination)
    else:
        session._connect_registration_listener(endpoint, destination, wait)
        sock.settimeout(session._timeout)
    session._credentials = _credentials(sock)
    _need(session._credentials == _PROJECTED_CREDENTIALS and _security(sock) == label)
    session._peerfd = custody.pin_socket_peer(sock)
    custody.require_socket_peer(session._peerfd, 0)
    endpoint.validate()
    session._active = True


def _retain(custody: _ClientPin, descriptors: list[int]) -> None:
    with _PIN_MUTEX:
        previous = set(descriptors) & (custody._owned.keys() | set(custody._uncertain))
        custody._owned.update(dict.fromkeys(descriptors))
        if previous:
            custody._opaque = True
            for fd in previous:
                custody._lose(fd)
            raise ProviderClientCustodyError(custody)
        for fd in descriptors:
            custody._qualify(fd)


def _wait_for_notice(
    session: ProviderOwnerRegistrationSession,
    deadline: float,
    status: Future[dict[str, object]] | None,
) -> None:
    # No recvmsg (and thus no allocated rights) until the original peer has a
    # packet. Cancellation or a finished status worker withdraws the offer.
    while True:
        _need(session._stopping is None or not session._stopping.is_set())
        _need(status is None or not status.done())
        remaining = deadline - time.monotonic()
        _need(remaining > 0)
        if select.select([session._socket], [], [], min(remaining, 0.05))[0]:
            remaining = deadline - time.monotonic()
            _need(remaining > 0)
            session._socket.settimeout(remaining)
            return


def receive_projected_phase(  # noqa: PLR0913 - bind the record, original attempt and active status
    session: ProviderOwnerRegistrationSession,
    registration: ProviderOwnerRegistration,
    phase: RegistrationPhase,
    *,
    deadline: float,
    expected_attempt: bytes | None = None,
    status: Future[dict[str, object]] | None = None,
) -> RegistrationNotice:
    custody, channel = session._custody, session._socket
    with session.borrow_server() as (credentials, original):
        _need(credentials == _PROJECTED_CREDENTIALS)
        label = _local_projected_label(custody)
        _need(_security(channel) == label)
        _wait_for_notice(session, deadline, status)
        try:
            body, controls, flags, _ = channel.recvmsg(
                REGISTRATION_FRAME_BYTES, _FRAME_CONTROL, socket.MSG_CMSG_CLOEXEC
            )
        except (TimeoutError, BlockingIOError):
            raise
        except BaseException:  # noqa: BLE001 - native allocating receipt may be ambiguous
            custody._opaque = True
            raise ProviderClientCustodyError(custody) from None
        descriptors, senders, signed = [], [], []
        unexpected = False
        for level, kind, data in controls:
            if level == socket.SOL_SOCKET and kind in (SCM_PIDFD, socket.SCM_RIGHTS):
                slots = array.array("i")
                trailing = len(data) % slots.itemsize
                slots.frombytes(data[: len(data) - trailing])
                descriptors.extend(slots)
                if kind == SCM_PIDFD:
                    senders.extend(slots)
                unexpected |= kind != SCM_PIDFD or bool(trailing) or len(slots) != 1
            elif level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS:
                if len(data) == _UCRED.size:
                    signed.append(_UCRED.unpack(data))
                else:
                    unexpected = True
            else:
                unexpected = True
        _retain(custody, descriptors)
        try:
            _need(not unexpected and not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC))
            _need(len(senders) == 1 and signed == [credentials])
            custody.require_socket_peer(senders[0], 0)
            sender, peer = os.fstat(senders[0]), os.fstat(original)
            _need((sender.st_dev, sender.st_ino) == (peer.st_dev, peer.st_ino))
            custody.require_socket_peer(original, 0)
            _need(_security(channel) == label and time.monotonic() < deadline)
            try:
                return check_registration_frame(
                    body, registration, phase, expected_attempt=expected_attempt
                )
            except ValueError:
                reason = "storage-provider-rootless-rendezvous-unverified"
                raise ProviderTransportError(reason) from None
        finally:
            for descriptor in descriptors:
                custody._retire(descriptor)
