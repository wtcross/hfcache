"""Scoped fixed helper frames for registered initialization (ADR175, ADR180).

Each frame binds the role, request, admission, sealed launch and predecessor
claim. The parent separately owns release, native resource and actual stop.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from ipaddress import IPv4Address

from hfcache.storage_provider_nfs4_syscall import RawNfs4Result

_ROLE = {
    "mount-control": b"C",
    "unmount-control": b"U",
    "mount-created-archive": b"M",
}
_DIGEST_BYTES = 32
_ID_BYTES = 8
_ADDRESS_BYTES = 4
_ERRNO_BYTES = 2
_UNKNOWN = 65535
_MAX_ERRNO = 4095
MAX_INIT_PREPARED_BYTES = 5 + 4 * _DIGEST_BYTES + _ID_BYTES + _ADDRESS_BYTES
MAX_INIT_RETURN_BYTES = MAX_INIT_PREPARED_BYTES + _ERRNO_BYTES + 3 * _ID_BYTES


class InitializationKernelResultError(ValueError):
    """Malformed or mismatched private claim."""


def _need(value: object) -> None:
    if not value:
        raise InitializationKernelResultError


@dataclass(frozen=True, slots=True)
class InitializationKernelScope:
    role: str
    request_digest: str
    admission_digest: str
    launch_digest: str
    claim_digest: str
    original_mount_id: int
    approved_ipv4: str

    def __post_init__(self) -> None:
        _need(type(self.role) is str and self.role in _ROLE)
        for digest in (
            self.request_digest,
            self.admission_digest,
            self.launch_digest,
            self.claim_digest,
        ):
            _need(type(digest) is str and re.fullmatch(r"[a-f0-9]{64}", digest))
        _need(type(self.original_mount_id) is int and 0 < self.original_mount_id < 2**64)
        _need(type(self.approved_ipv4) is str)
        address = IPv4Address(self.approved_ipv4)
        _need(str(address) == self.approved_ipv4 and int(address) != 0)


def _prefix(scope: InitializationKernelScope, marker: bytes) -> bytes:
    _need(type(scope) is InitializationKernelScope)
    return b"".join(
        (
            marker,
            _ROLE[scope.role],
            bytes.fromhex(scope.request_digest),
            bytes.fromhex(scope.admission_digest),
            bytes.fromhex(scope.launch_digest),
            bytes.fromhex(scope.claim_digest),
            scope.original_mount_id.to_bytes(_ID_BYTES, "big"),
            IPv4Address(scope.approved_ipv4).packed,
        )
    )


def encode_prepared(scope: InitializationKernelScope) -> bytes:
    return _prefix(scope, b"IKP1")


def require_prepared(
    scope: InitializationKernelScope, body: bytes, *, eof: bool, overflow: bool
) -> None:
    _need(
        type(body) is bytes and eof is True and overflow is False and body == encode_prepared(scope)
    )


@dataclass(frozen=True, slots=True)
class MountedKernelRoot:
    mount_id: int
    inode: int
    statfs_id: int

    def __post_init__(self) -> None:
        for field in (self.mount_id, self.inode):
            _need(type(field) is int and 0 < field < 2**64)
        _need(type(self.statfs_id) is int and 0 <= self.statfs_id < 2**64)


def encode_return(
    scope: InitializationKernelScope, returned: RawNfs4Result, root: MountedKernelRoot | None
) -> bytes:
    _need(type(returned) is RawNfs4Result)
    mounted = (
        scope.role in {"mount-control", "mount-created-archive"}
        and returned.status == "returned-ok"
    )
    _need(type(root) is MountedKernelRoot if mounted else root is None)
    value = _UNKNOWN if returned.status == "unknown" else (returned.errno or 0)
    fields = (root.mount_id, root.inode, root.statfs_id) if root is not None else (0, 0, 0)
    if root is not None:
        _need(root.mount_id != scope.original_mount_id)
    return (
        _prefix(scope, b"IKR1")
        + value.to_bytes(_ERRNO_BYTES, "big")
        + b"".join(field.to_bytes(_ID_BYTES, "big") for field in fields)
    )


def decode_return(
    scope: InitializationKernelScope, body: bytes, *, eof: bool, overflow: bool
) -> tuple[RawNfs4Result, MountedKernelRoot | None]:
    _need(type(body) is bytes and eof is True and overflow is False)
    prefix = _prefix(scope, b"IKR1")
    _need(len(body) == MAX_INIT_RETURN_BYTES and body.startswith(prefix))
    start = len(prefix) + _ERRNO_BYTES
    value = int.from_bytes(body[len(prefix) : start], "big")
    _need(value == _UNKNOWN or 0 <= value <= _MAX_ERRNO)
    if value == _UNKNOWN:
        returned = RawNfs4Result("unknown", None)
    else:
        returned = (
            RawNfs4Result("returned-error", value) if value else RawNfs4Result("returned-ok", None)
        )
    root = None
    if any(body[start:]):
        root = MountedKernelRoot(
            *(
                int.from_bytes(body[k : k + _ID_BYTES], "big")
                for k in range(start, len(body), _ID_BYTES)
            )
        )
    _need(encode_return(scope, returned, root) == body)
    return returned, root
