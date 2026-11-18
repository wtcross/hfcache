"""Closed ordinary-unmount prepared and raw return frames, without authority."""

from __future__ import annotations

import re
from dataclasses import dataclass

from hfcache.storage_provider_nfs4_syscall import RawNfs4Result

_READY = b"OUP1"
_RETURNED = b"OUR1"
_DIGEST_BYTES = 32
_ID_BYTES = 8
_ERRNO_BYTES = 2
_ERRNO_MAX = 4095
_UNKNOWN = 65535
MAX_UNMOUNT_PREPARED_BYTES = len(_READY) + 4 * _DIGEST_BYTES + _ID_BYTES
MAX_UNMOUNT_RETURN_BYTES = MAX_UNMOUNT_PREPARED_BYTES + _ERRNO_BYTES


class OrdinaryUnmountResultError(ValueError):
    def __init__(self) -> None:
        super().__init__("provider-ordinary-unmount-result-unverified")


def _need(condition: object) -> None:
    if not condition:
        raise OrdinaryUnmountResultError


@dataclass(frozen=True, slots=True)
class OrdinaryUnmountScope:
    """Correlate the exact request, durable drain, native mount and fixed launch."""

    request_digest: str
    admission_digest: str
    launch_digest: str
    drain_digest: str
    mount_id: int

    def __post_init__(self) -> None:
        for value in (
            self.request_digest,
            self.admission_digest,
            self.launch_digest,
            self.drain_digest,
        ):
            _need(type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value))
        _need(type(self.mount_id) is int and 0 < self.mount_id < 2**64)


def _prefix(scope: OrdinaryUnmountScope, role: bytes) -> bytes:
    _need(type(scope) is OrdinaryUnmountScope)
    return (
        role
        + bytes.fromhex(scope.request_digest)
        + bytes.fromhex(scope.admission_digest)
        + bytes.fromhex(scope.launch_digest)
        + bytes.fromhex(scope.drain_digest)
        + scope.mount_id.to_bytes(_ID_BYTES, "big")
    )


def encode_ordinary_unmount_prepared(scope: OrdinaryUnmountScope) -> bytes:
    return _prefix(scope, _READY)


def require_ordinary_unmount_prepared(
    scope: OrdinaryUnmountScope, body: bytes, *, eof: bool, overflow: bool
) -> None:
    _need(type(body) is bytes and eof is True and overflow is False)
    _need(body == encode_ordinary_unmount_prepared(scope))


def encode_ordinary_unmount_return(scope: OrdinaryUnmountScope, result: RawNfs4Result) -> bytes:
    _need(type(result) is RawNfs4Result)
    code = _UNKNOWN if result.status == "unknown" else (result.errno or 0)
    return _prefix(scope, _RETURNED) + code.to_bytes(_ERRNO_BYTES, "big")


def decode_ordinary_unmount_return(
    scope: OrdinaryUnmountScope, body: bytes, *, eof: bool, overflow: bool
) -> RawNfs4Result:
    """Require exact closed output and preserve the raw return, including unknown."""
    _need(type(body) is bytes and eof is True and overflow is False)
    _need(len(body) == MAX_UNMOUNT_RETURN_BYTES)
    _need(body[:-_ERRNO_BYTES] == _prefix(scope, _RETURNED))
    code = int.from_bytes(body[-_ERRNO_BYTES:], "big")
    if code == _UNKNOWN:
        return RawNfs4Result("unknown", None)
    _need(0 <= code <= _ERRNO_MAX)
    return RawNfs4Result("returned-error", code) if code else RawNfs4Result("returned-ok", None)
