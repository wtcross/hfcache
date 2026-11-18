"""Closed NFSv4.2 syscall arguments, never effect authority (INV-026, decision180).

This Python3.12 stdlib-only builder derives data from an already authorized exact
operation. It performs no DNS, filesystem, syscall or capability work. Protected
address/target approval, original-lock custody, actual kernel resource identity
and effective shared-client behavior remain the concrete program's obligations.
"""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import AddressValueError, IPv4Address
from typing import Literal

from hfcache.storage_provider_protocol import (
    AuthorizedProviderOperation,
    CanonicalProviderRequest,
    ProviderMessage,
    ProviderProtocolError,
    decode_request,
    encode_request,
)

NFS4_PROFILE = "linux-nfs4.2-tcp-sys-v1"
NFS4_MOUNT_FLAGS = 2 | 4 | 8  # MS_NOSUID | MS_NODEV | MS_NOEXEC; read/write.
MAX_NFS4_ARGUMENT_BYTES = 4095  # Bounded text for the qualified 4KiB-page ABI.
_IPV4_TEXT_BYTES = 15
_REQUIRED_OPTIONS = frozenset({"rw", "hard", "nosuid", "nodev", "noexec", "vers=4.2"})
_ALLOWED_OPTIONS = _REQUIRED_OPTIONS | {"nconnect=4"}


class Nfs4ArgumentsError(ValueError):
    """One bounded reason; argument refusal never repeats supplied data."""

    def __init__(self) -> None:
        super().__init__("provider-nfs4-arguments-refused")


def _need(condition: object) -> None:
    if not condition:
        raise Nfs4ArgumentsError


@dataclass(frozen=True, slots=True)
class Nfs4MountArguments:
    """Immutable requested values; neither approval nor effective mount evidence."""

    profile: str
    controller_id: str
    operation_id: str
    owner_id: str
    request_digest: str
    action: Literal["realize", "initialize"]
    purpose: Literal["archive", "initialize-control"]
    prepared_ipv4: str
    source: bytes
    export: bytes
    target: bytes
    filesystem_type: bytes
    flags: int
    data: bytes
    requested_options: tuple[str, ...]
    requested_nconnect: int | None


def _ipv4(value: str) -> str:
    _need(type(value) is str and 1 <= len(value) <= _IPV4_TEXT_BYTES)  # IPv4 dotted-quad bound.
    try:
        address = IPv4Address(value)
    except AddressValueError:
        raise Nfs4ArgumentsError from None
    # The kernel rejects INADDR_ANY. Approval/routability is not a parser fact.
    _need(str(address) == value and int(address) != 0)
    return value


def _cstring(value: str) -> bytes:
    _need(type(value) is str and 1 <= len(value) <= MAX_NFS4_ARGUMENT_BYTES)
    try:
        result = value.encode("ascii")
    except UnicodeEncodeError:
        raise Nfs4ArgumentsError from None
    _need(b"\0" not in result)
    return result


def _message(operation: AuthorizedProviderOperation) -> ProviderMessage:
    _need(type(operation) is AuthorizedProviderOperation)
    _need(type(operation.message) is ProviderMessage)
    try:
        message = decode_request(encode_request(operation.message))
    except ProviderProtocolError:
        raise Nfs4ArgumentsError from None
    _need(message == operation.message and message.command == "execute")
    return message


def _scope(
    operation: AuthorizedProviderOperation, request: CanonicalProviderRequest
) -> Literal["archive", "initialize-control"]:
    _need(
        type(operation.mountpoint) is str
        and type(operation.server) is str
        and type(operation.export) is str
        and type(operation.mount_options) is tuple
        and operation.mount_options == request.mount_options
        and all(type(option) is str for option in operation.mount_options)
        and operation.server == request.server
    )
    archive_export = request.parent_export
    if request.archive_subdirectory is not None:
        archive_export += "/" + request.archive_subdirectory
    archive_target = request.managed_mount_base + "/" + request.target_id
    if operation.mountpoint == archive_target and operation.export == archive_export:
        return "archive"
    _need(
        request.action == "initialize"
        and request.archive_subdirectory is not None
        and operation.mountpoint
        == request.managed_mount_base + "/.provider-control-" + request.target_id
        and operation.export == request.parent_export
    )
    return "initialize-control"


def build_nfs4_mount_arguments(
    operation: AuthorizedProviderOperation, prepared_ipv4: str, *, profile: str
) -> Nfs4MountArguments:
    """Derive one fixed mount invocation; callers must prove all actual custody.

    The protected program must independently reauthorize the operation and prove
    prepared-address approval, target descriptor/ancestry and no existing mount,
    host namespace, complete inventory and backend identity before any syscall.
    In particular, this plain result cannot initialize an archive, release a
    helper gate or prove negotiated options, mounted quiescence or stopped work.
    """
    _need(type(profile) is str and profile == NFS4_PROFILE)
    address = _ipv4(prepared_ipv4)
    message = _message(operation)
    request = message.request
    _need(type(request) is CanonicalProviderRequest)
    # An execute validation or original target must never become a mount effect.
    if request is None:  # Also narrows the optional request for type checkers.
        raise Nfs4ArgumentsError
    _need(request.action in {"realize", "initialize"} and request.target_id != "default")
    purpose = _scope(operation, request)
    if all(character in "0123456789." for character in request.server):
        _need(address == request.server)  # A numeric binding has no DNS mapping to choose.
    options = request.mount_options
    _need(set(options) >= _REQUIRED_OPTIONS and set(options) <= _ALLOWED_OPTIONS)
    export = request.parent_export
    if purpose == "archive" and request.archive_subdirectory is not None:
        export += "/" + request.archive_subdirectory
    target = request.managed_mount_base + "/" + request.target_id
    if purpose == "initialize-control":
        target = request.managed_mount_base + "/.provider-control-" + request.target_id
    data = "vers=4.2,addr=" + address + ",proto=tcp,port=2049,sec=sys,hard"
    nconnect = 4 if "nconnect=4" in options else None
    if nconnect is not None:
        data += ",nconnect=4"
    return Nfs4MountArguments(
        profile=NFS4_PROFILE,
        controller_id=message.controller_id,
        operation_id=message.operation_id,
        owner_id=message.owner_id,
        request_digest=message.request_digest,
        action="initialize" if request.action == "initialize" else "realize",
        purpose=purpose,
        prepared_ipv4=address,
        source=_cstring(request.server + ":" + export),
        export=_cstring(export),
        target=_cstring(target),
        filesystem_type=b"nfs4",
        flags=NFS4_MOUNT_FLAGS,
        data=_cstring(data),
        requested_options=options,
        requested_nconnect=nconnect,
    )
