"""Closed pre-mkdir refusal facts for a confirmed initialization (INV-026, ADR175)."""

from __future__ import annotations

import hashlib
import ipaddress
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import cast

from hfcache.storage_provider_creation import _initialize_request
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    ProviderMessage,
    _canonical,
    _load_json,
    valid_filesystem_id,
)

_DOMAIN = b"hfcache-storage-existing-child-v1\0"
EXISTING_CHILD_MESSAGE = "Initialization child already exists"


@dataclass(frozen=True, slots=True)
class ExistingChildFacts:
    """Inert metadata from two no-follow observations, before any mkdir attempt."""

    operation_id: str
    request_digest: str
    target_id: str
    archive_id: str
    archive_subdirectory: str
    parent_source: str
    parent_mountpoint: str
    endpoint: str
    filesystem_id: str
    host_mount_id: int
    executor_mount_id: int
    control_root_inode: int
    parent_device: int
    parent_inode: int
    leaf_device: int
    leaf_inode: int
    leaf_type: str
    schema_version: int = 1
    kind: str = "existing-initialization-child"
    action: str = "mkdir-not-attempted"

    @property
    def evidence(self) -> bytes:
        return _canonical(asdict(self))

    @property
    def digest(self) -> str:
        return hashlib.sha256(_DOMAIN + self.evidence).hexdigest()


class ExistingChildEvidenceError(ValueError):
    """Fixed private refusal with no locator or storage details."""


def _need(valid: object) -> None:
    if not valid:
        raise ExistingChildEvidenceError


def _number(value: object) -> int:
    _need(type(value) is int and 0 < cast("int", value) < 2**64)
    return cast("int", value)


def bind_existing_child(message: ProviderMessage, raw: bytes) -> ExistingChildFacts:
    """Bind exact closed canonical bytes to the approved request. No live authority."""
    try:
        _need(type(message) is ProviderMessage)
        request = _initialize_request(message)
        relative = request.archive_subdirectory
        if relative is None:
            raise ExistingChildEvidenceError
        obj = _load_json(raw, MAX_EVIDENCE_BYTES)
        endpoint = obj["endpoint"]
        _need(type(endpoint) is str)
        address = ipaddress.ip_address(cast("str", endpoint))
        _need(str(address) == endpoint and not address.is_unspecified)
        try:
            literal = str(ipaddress.ip_address(request.server))
        except ValueError:
            literal = None
        _need(literal is None or literal == endpoint)
        _need(valid_filesystem_id(obj["filesystem_id"]))
        _need(obj["leaf_type"] in ("directory", "regular", "symlink"))
        facts = ExistingChildFacts(
            operation_id=request.operation_id,
            request_digest=request.digest,
            target_id=request.target_id,
            archive_id=request.archive_id,
            archive_subdirectory=relative,
            parent_source=request.server + ":" + request.parent_export,
            parent_mountpoint=str(
                PurePosixPath(request.managed_mount_base)
                / (".provider-control-" + request.target_id)
            ),
            endpoint=cast("str", endpoint),
            filesystem_id=cast("str", obj["filesystem_id"]),
            host_mount_id=_number(obj["host_mount_id"]),
            executor_mount_id=_number(obj["executor_mount_id"]),
            control_root_inode=_number(obj["control_root_inode"]),
            parent_device=_number(obj["parent_device"]),
            parent_inode=_number(obj["parent_inode"]),
            leaf_device=_number(obj["leaf_device"]),
            leaf_inode=_number(obj["leaf_inode"]),
            leaf_type=cast("str", obj["leaf_type"]),
        )
        _need(facts.parent_device == facts.leaf_device)
        _need(facts.leaf_inode not in {facts.control_root_inode, facts.parent_inode})
        _need((facts.control_root_inode == facts.parent_inode) == ("/" not in relative))
        _need(facts.evidence == raw)
    except (
        AttributeError,
        ValueError,
        KeyError,
        TypeError,
        UnicodeError,
        RecursionError,
        OverflowError,
    ):
        raise ExistingChildEvidenceError from None
    else:
        return facts
