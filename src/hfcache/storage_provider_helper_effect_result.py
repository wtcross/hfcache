"""Private scoped raw return data for an ordinary NFS mount (INV-026, ADR180).

The unprivileged reader may interpret these bytes from an already owned result
channel. The data does not grant a syscall, prove it was invoked, establish
mounted identity, or release a helper, original lease, coordinator or SQL slot.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import Literal

from hfcache.storage_provider_nfs4_syscall import RawNfs4Result

_ROLE = b"OMR1"
_PREPARED_ROLE = b"OMP1"
_DIGEST_BYTES = 32
_STATUS_BYTES = 2
_IPV4_BYTES = 4
_UNKNOWN = 0xFFFF
_MAX_ERRNO = 4095  # x86_64 fixed Linux syscall ABI.
MAX_ORDINARY_MOUNT_RETURN_BYTES = len(_ROLE) + 3 * _DIGEST_BYTES + _STATUS_BYTES
MAX_ORDINARY_MOUNT_PREPARED_BYTES = len(_PREPARED_ROLE) + 3 * _DIGEST_BYTES + _IPV4_BYTES

_HoldReason = Literal[
    "awaiting-result-eof",
    "observation-overdue",
    "result-absent",
    "result-invalid",
    "syscall-return-unknown",
    "release-unverified",
    "result-custody-unverified",
]


class OrdinaryMountReturnError(ValueError):
    """Fixed private refusal that never discloses host or source details."""

    def __init__(self) -> None:
        super().__init__("provider-ordinary-mount-return-unverified")


def _need(value: object) -> None:
    if not value:
        raise OrdinaryMountReturnError


@dataclass(frozen=True, slots=True)
class OrdinaryMountReturnScope:
    """Correlation for the held journal and launch, without ownership authority."""

    request_digest: str
    admission_digest: str
    launch_digest: str

    def __post_init__(self) -> None:
        for value in (self.request_digest, self.admission_digest, self.launch_digest):
            _need(type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value))


def _prefix(scope: OrdinaryMountReturnScope, role: bytes = _ROLE) -> bytes:
    return (
        role
        + bytes.fromhex(scope.request_digest)
        + bytes.fromhex(scope.admission_digest)
        + bytes.fromhex(scope.launch_digest)
    )


@dataclass(frozen=True, slots=True)
class OrdinaryMountPrepared:
    """Scoped child address claim; approval and effect authority remain separate."""

    scope: OrdinaryMountReturnScope
    prepared_ipv4: str

    def __post_init__(self) -> None:
        _need(type(self.scope) is OrdinaryMountReturnScope and type(self.prepared_ipv4) is str)
        try:
            address = IPv4Address(self.prepared_ipv4)
        except ValueError:
            raise OrdinaryMountReturnError from None
        _need(int(address) != 0 and str(address) == self.prepared_ipv4)


def encode_ordinary_mount_prepared(prepared: OrdinaryMountPrepared) -> bytes:
    _need(type(prepared) is OrdinaryMountPrepared)
    return _prefix(prepared.scope, _PREPARED_ROLE) + IPv4Address(prepared.prepared_ipv4).packed


def decode_ordinary_mount_prepared(
    scope: OrdinaryMountReturnScope, body: bytes, *, eof: bool, overflow: bool
) -> OrdinaryMountPrepared:
    """Accept only one complete frame from an independently closed ready channel."""
    _need(type(scope) is OrdinaryMountReturnScope and type(body) is bytes)
    _need(eof is True and overflow is False and len(body) == MAX_ORDINARY_MOUNT_PREPARED_BYTES)
    _need(body[:-_IPV4_BYTES] == _prefix(scope, _PREPARED_ROLE))
    return OrdinaryMountPrepared(scope, str(IPv4Address(body[-_IPV4_BYTES:])))


@dataclass(frozen=True, slots=True)
class OrdinaryMountReturned:
    """Scoped raw return claim. The helper and global exclusion stay owned."""

    scope: OrdinaryMountReturnScope
    result: RawNfs4Result

    def __post_init__(self) -> None:
        _need(type(self.scope) is OrdinaryMountReturnScope)
        _need(type(self.result) is RawNfs4Result and self.result.status != "unknown")


@dataclass(frozen=True, slots=True)
class OrdinaryMountReturnHeld:
    """A pending or unverified result, with continued original custody."""

    scope: OrdinaryMountReturnScope
    reason: _HoldReason


def encode_ordinary_mount_return(scope: OrdinaryMountReturnScope, result: RawNfs4Result) -> bytes:
    """Encode the fixed single frame for the separately qualified effect stage."""
    _need(type(scope) is OrdinaryMountReturnScope and type(result) is RawNfs4Result)
    code = _UNKNOWN if result.status == "unknown" else (result.errno or 0)
    return _prefix(scope) + code.to_bytes(_STATUS_BYTES, "big")


def observe_ordinary_mount_return(
    scope: OrdinaryMountReturnScope,
    body: bytes,
    *,
    eof: bool,
    overflow: bool,
    overdue: bool,
) -> OrdinaryMountReturned | OrdinaryMountReturnHeld:
    """Interpret bounded data only after independently observed channel EOF."""
    _need(type(scope) is OrdinaryMountReturnScope and type(body) is bytes)
    _need(type(eof) is bool and type(overflow) is bool and type(overdue) is bool)
    if overflow or len(body) > MAX_ORDINARY_MOUNT_RETURN_BYTES:
        return OrdinaryMountReturnHeld(scope, "result-invalid")
    if not eof:
        reason: _HoldReason = "observation-overdue" if overdue else "awaiting-result-eof"
        return OrdinaryMountReturnHeld(scope, reason)
    if len(body) != MAX_ORDINARY_MOUNT_RETURN_BYTES or body[:-_STATUS_BYTES] != _prefix(scope):
        return OrdinaryMountReturnHeld(scope, "result-invalid" if body else "result-absent")
    code = int.from_bytes(body[-_STATUS_BYTES:], "big")
    if code == _UNKNOWN:
        return OrdinaryMountReturnHeld(scope, "syscall-return-unknown")
    if code > _MAX_ERRNO:
        return OrdinaryMountReturnHeld(scope, "result-invalid")
    result = RawNfs4Result("returned-error", code) if code else RawNfs4Result("returned-ok", None)
    return OrdinaryMountReturned(scope, result)
