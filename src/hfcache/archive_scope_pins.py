"""Passively retain an original effect grant through the last qualified producer (decision 184)."""

from __future__ import annotations

import array
import ctypes
import errno
import fcntl
import mmap
import os
import platform
import socket
import stat
import time
from pathlib import Path
from typing import TYPE_CHECKING, Self

from hfcache import archive_scope_locks as locks
from hfcache.job_protocol import (
    JobProtocolError,
    WorkerControlReply,
    WorkerControlRequest,
    decode_message,
)
from hfcache.storage_provider_bootstrap import MAX_FDINFO_BYTES, _require_flock

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.job_effect_protocol import (
        EffectClaimed,
        EffectPhase,
        WorkerEffectLeaf,
        WorkerEffectPins,
    )
    from hfcache.job_scoped_peer import ScopedCustodianPeer
    from hfcache.job_scoped_protocol import ScopedPreparationGrant
    from hfcache.job_target_execution import NativeJobTargets

_ISSUER = object()
_POINTER_BYTES = 8
_LOCK_MODE = 0o600
_PIN_COUNT = 3
_RIGHTS = array.array("i").itemsize
_DUPFD_QUERY = 1027
_MSEAL = 462


def _seal(descriptor: int) -> None:
    # mseal(2) preserves the VMA and its vm_file reference until exec or exit.
    # Qualified launch forbids exec and the selected host ABI is independently checked.
    if platform.machine() != "x86_64" or ctypes.sizeof(ctypes.c_void_p) != _POINTER_BYTES:
        raise JobProtocolError
    lib = ctypes.CDLL(None, use_errno=True)
    lib.mmap.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_long,
    ]
    lib.mmap.restype = ctypes.c_void_p
    page = ctypes.c_size_t(mmap.PAGESIZE)
    address = lib.mmap(None, page, 0, mmap.MAP_PRIVATE, descriptor, 0)
    if address in (None, ctypes.c_void_p(-1).value):
        raise JobProtocolError
    pointer = ctypes.c_void_p(address)
    if lib.syscall(ctypes.c_long(_MSEAL), pointer, page, ctypes.c_ulong(0)) != 0:
        lib.munmap(pointer, page)
        raise JobProtocolError
    if lib.mprotect(pointer, page, mmap.PROT_READ) != -1 or ctypes.get_errno() != errno.EPERM:
        raise JobProtocolError


def _identities(descriptors: list[int], grant: ScopedPreparationGrant) -> None:
    owner = grant.owner
    for descriptor in descriptors:
        info = os.fstat(descriptor)
        if (
            (info.st_dev, info.st_ino) != (owner.archive_device, owner.archive_inode)
            or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != _LOCK_MODE
            or info.st_uid != owner.process.uid
            or os.get_inheritable(descriptor)
        ):
            raise JobProtocolError
    if any(
        fcntl.fcntl(first, _DUPFD_QUERY, second) != 0
        for index, first in enumerate(descriptors)
        for second in descriptors[index + 1 :]
    ):
        raise JobProtocolError
    archive, incumbent, attempt = descriptors
    with Path(f"/proc/self/fdinfo/{archive}").open("rb") as stream:
        body = stream.read(MAX_FDINFO_BYTES + 1)
    _require_flock(body, os.fstat(archive), owner.process.pid)
    locks.require_ranges(incumbent, {locks.OWNER: fcntl.F_WRLCK})
    from hfcache.identity import RepositoryIdentity  # noqa: PLC0415

    repo = RepositoryIdentity.of(grant.repository_type, grant.repository_id)
    target = grant.scope.target
    locks.require_ranges(
        attempt,
        {
            locks.GLOBAL: fcntl.F_RDLCK,
            locks.target_range(target): fcntl.F_RDLCK,
            locks.repository_range(target, repo): fcntl.F_WRLCK,
        },
    )


def _no_alias(device: int, inode: int) -> None:
    for entry in Path("/proc/self/fd").iterdir():
        try:
            observed = os.fstat(int(entry.name))
        except OSError as error:
            if error.errno == errno.EBADF:
                continue
            raise
        if (observed.st_dev, observed.st_ino) == (device, inode):
            raise JobProtocolError


def receive_passive_pins(connection: socket.socket, grant: ScopedPreparationGrant) -> None:
    """Consume one SCM_RIGHTS message, leaving only sealed inaccessible mappings."""
    data, ancillary, flags, _ = connection.recvmsg(
        1, socket.CMSG_SPACE(_RIGHTS * _PIN_COUNT), socket.MSG_CMSG_CLOEXEC
    )
    descriptors: list[int] = []
    valid = True
    try:
        for level, kind, body in ancillary:
            if (level, kind) != (socket.SOL_SOCKET, socket.SCM_RIGHTS):
                valid = False
                continue
            rights = array.array("i")
            rights.frombytes(body[: len(body) - len(body) % _RIGHTS])
            descriptors.extend(rights)
            valid &= len(body) % _RIGHTS == 0
        if (
            not valid
            or data != b"P"
            or len(ancillary) != 1
            or len(descriptors) != _PIN_COUNT
            or flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC)
        ):
            raise JobProtocolError
        _identities(descriptors, grant)
        for descriptor in descriptors:
            _seal(descriptor)
    finally:
        for descriptor in descriptors:
            os.close(descriptor)
    _no_alias(grant.owner.archive_device, grant.owner.archive_inode)


class ScopedProducerPins:
    """Process-local single-use entry issued after the same custodian's final pin ACK."""

    def __init__(
        self,
        request: WorkerEffectPins | WorkerEffectLeaf,
        current: Callable[[], None],
        *,
        _issuer: object,
    ) -> None:
        if _issuer is not _ISSUER:
            raise JobProtocolError
        self._pid = os.getpid()
        self._request, self._current = request, current
        self._used = False

    @classmethod
    def receive(
        cls, peer: ScopedCustodianPeer, claim: EffectClaimed, request: WorkerEffectPins
    ) -> Self:
        from hfcache.job_effect_protocol import EffectPinReceipt  # noqa: PLC0415
        from hfcache.job_ipc import receive_message, send_message  # noqa: PLC0415
        from hfcache.job_scoped_peer import ScopedCustodianPeer  # noqa: PLC0415
        from hfcache.verification_protocol import connect_private  # noqa: PLC0415

        if type(peer) is not ScopedCustodianPeer:
            raise JobProtocolError
        peer.require_effect_claim(claim)
        if len(tuple(Path("/proc/self/task").iterdir())) != 1:
            raise JobProtocolError
        if (
            request.scope != claim.lease.scope
            or request.capability != claim.lease.capability
            or request.role != claim.grant.role
            or request.plan_digest != claim.proposal.plan_digest
            or request.intent_digest != claim.proposal.intent_digest
            or (request.phase == "verify") != (claim.grant.role == "verifier")
        ):
            raise JobProtocolError
        client = peer.client
        with connect_private(
            client.path,
            expected_uid=client.expected_uid,
            expected_socket_owner_uid=client.expected_socket_owner_uid,
            timeout_seconds=client.timeout_seconds,
        ) as connection:
            peer.authenticate_owner(connection)
            send_message(connection, request, maximum=client.max_frame_bytes)
            receive_passive_pins(connection, claim.grant)
            peer.authenticate_owner(connection)
            sealed = EffectPinReceipt(
                **request.model_dump(exclude={"action", "role", "capability"}), state="sealed"
            )
            send_message(connection, sealed, maximum=client.max_frame_bytes)
            result = decode_message(
                EffectPinReceipt,
                receive_message(
                    connection,
                    maximum=client.max_frame_bytes,
                    deadline=time.monotonic() + client.timeout_seconds,
                ),
            )
            if result != sealed.model_copy(update={"state": "confirmed"}):
                raise JobProtocolError
            peer.authenticate_owner(connection)

        def current() -> None:
            reply = peer.exchange_effect(
                WorkerControlRequest(
                    schema_version=claim.lease.schema_version,
                    action="control",
                    capability=request.capability,
                    scope=request.scope,
                ),
                WorkerControlReply,
            )
            if not isinstance(reply, WorkerControlReply) or (
                reply.scope != request.scope
                or reply.control != "continue"
                or reply.cancel_requested
            ):
                raise JobProtocolError

        return cls(request, current, _issuer=_ISSUER)

    def current_request(
        self, claim: EffectClaimed, phase: EffectPhase, intent_digest: str, plan_digest: str
    ) -> WorkerEffectPins:
        from hfcache.job_effect_protocol import WorkerEffectPins  # noqa: PLC0415

        request = self._request
        if (
            not isinstance(request, WorkerEffectPins)
            or self._used
            or os.getpid() != self._pid
            or claim.grant.scope != request.scope
            or claim.lease.capability != request.capability
            or (request.phase, request.intent_digest, request.plan_digest)
            != (phase, intent_digest, plan_digest)
        ):
            raise JobProtocolError
        self._current()
        return request

    @classmethod
    def receive_leaf(
        cls,
        connection: socket.socket,
        grant: ScopedPreparationGrant,
        request: WorkerEffectLeaf,
        native: NativeJobTargets,
        timeout: float,
    ) -> Self:
        from hfcache.job_effect_protocol import EffectLeafAck  # noqa: PLC0415
        from hfcache.job_ipc import receive_message, send_message  # noqa: PLC0415
        from hfcache.job_process import observed_identity  # noqa: PLC0415

        if (
            grant.scope != request.scope
            or grant.worker != request.parent
            or grant.role != request.role
            or request.child != observed_identity(request.child.instance_id)
        ):
            raise JobProtocolError
        from hfcache.job_scoped_peer import authenticate_custodian  # noqa: PLC0415
        from hfcache.job_target_execution import NativeJobTargets  # noqa: PLC0415

        if type(native) is not NativeJobTargets:
            raise JobProtocolError

        from hfcache.job_effect_enrollment import read_effect_enrollment  # noqa: PLC0415

        enrollment = read_effect_enrollment(native, request.parent, role_view=True)

        def authenticate() -> None:
            authenticate_custodian(
                connection,
                native,
                grant.target_profile,
                grant.scope.binding(),
                grant.owner,
                grant.owner.process.uid,
                enrollment,
            )

        authenticate()
        send_message(connection, request)
        receive_passive_pins(connection, grant)
        authenticate()
        sealed = EffectLeafAck(schema_version=4, leaf=request, state="sealed")
        send_message(connection, sealed)
        reply = decode_message(
            EffectLeafAck, receive_message(connection, deadline=time.monotonic() + timeout)
        )
        if reply != sealed.model_copy(update={"state": "confirmed"}):
            raise JobProtocolError
        authenticate()
        # The bootstrap closes its sole setup channel before the kernel-confined domain entry.
        return cls(request, lambda: None, _issuer=_ISSUER)

    def begin(self, *, phase: EffectPhase, intent_digest: str, plan_digest: str) -> None:
        """Enter before irreversible helper confinement, on the original bootstrap thread."""
        if (
            self._used
            or self._pid != os.getpid()
            or (phase, intent_digest, plan_digest)
            != (self._request.phase, self._request.intent_digest, self._request.plan_digest)
        ):
            raise JobProtocolError
        self._used = True
        self._current()
