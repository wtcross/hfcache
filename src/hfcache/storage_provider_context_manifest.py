"""Closed context-manifest3 data, never a native issuer (INV-026, ADR177).

Python3.12 stdlib. Exact unframed intake2 LF bytes carry immutable message1 and
context1. This codec performs no I/O and creates no write, complete-SQL, stopped,
Ready, original-checkpoint or SQL-acknowledgement capability.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, cast

from hfcache.storage_provider_intake import ProviderExecutionIntake, decode_execution_intake
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope, _native
from hfcache.storage_provider_protocol import ProviderMessage, decode_request

MAX_CONTEXT_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_CONTEXT_MANIFEST_POLICY_BYTES = 32768
_DOMAIN = b"hfcache-storage-provider-context-manifest-v3\0"
_POLICY_DOMAIN = b"hfcache-storage-validation-policy-v1\0"
_FIELDS = frozenset(
    {
        "schema_version",
        "intake_json",
        "validation_policy",
        "validation_policy_digest",
        "parent",
        "child",
        "lock",
        "phase",
        "creation",
    }
)
_PARENT = frozenset(
    {"pid", "start_ticks", "boot_id", "pid_namespace_device", "pid_namespace_inode"}
)
_CHILD = frozenset({"uid", "gid"})
_LOCK = frozenset(
    {
        "path",
        "device",
        "inode",
        "uid",
        "gid",
        "parent_device",
        "parent_inode",
        "parent_mode",
        "parent_uid",
        "parent_gid",
    }
)
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_DIGEST = r"[a-f0-9]{64}"
_PERMISSION_BITS = 0o7777
_VERSION = 3
_CHECKPOINT_KIND = "storage-provider-original-checkpoint-input"
_CHECKPOINT_FIELDS = frozenset(
    {
        "schema_version",
        "kind",
        "message_json",
        "selection_digest",
        "epoch_digest",
        "parent",
        "child",
        "lock",
    }
)


class ProviderContextManifestError(ValueError):
    def __init__(self) -> None:
        super().__init__("invalid-provider-context-manifest")


class OriginalCheckpointInputError(ValueError):
    def __init__(self) -> None:
        super().__init__("invalid-provider-original-checkpoint-input")


def _need(value: object) -> None:
    if not value:
        raise ProviderContextManifestError


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value = {}
    for key, item in pairs:
        _need(key not in value)
        value[key] = item
    return value


def _object(value: object, fields: frozenset[str]) -> dict[str, Any]:
    _need(type(value) is dict and set(cast("dict", value)) == fields)
    return cast("dict[str, Any]", value)


def _number(value: object, minimum: int = 0) -> None:
    _need(type(value) is int and minimum <= cast("int", value) < 2**63)


@dataclass(frozen=True, slots=True)
class ProviderContextManifest:
    """Immutable decoded facts; root ownership and actual guards stay separate."""

    intake: ProviderExecutionIntake
    phase: str
    creation_evidence: bytes | None
    validation_policy_bytes: bytes
    validation_policy_digest: str
    parent_bytes: bytes
    child_bytes: bytes
    lock_bytes: bytes
    canonical_bytes: bytes
    digest: str
    mounted_id: int | None = None
    original_probe: tuple[str, str, str] | None = None


@dataclass(frozen=True, slots=True)
class OriginalCheckpointInput:
    """Sealed input data for a distinct read-only inspection."""

    message: ProviderMessage
    scope: ProviderInventoryScope
    parent_bytes: bytes
    child_bytes: bytes
    lock_bytes: bytes
    canonical_bytes: bytes


def _metadata(value: dict[str, Any]) -> None:
    parent, child, lock = (
        _object(value[name], fields)
        for name, fields in (("parent", _PARENT), ("child", _CHILD), ("lock", _LOCK))
    )
    _need(type(parent["boot_id"]) is str and re.fullmatch(_UUID, parent["boot_id"]))
    for key in ("pid", "start_ticks", "pid_namespace_inode"):
        _number(parent[key], 1)
    _number(parent["pid_namespace_device"])
    for item in child.values():
        _number(item, 1)
    _need(type(lock["path"]) is str and re.fullmatch(r"/[A-Za-z0-9_./-]{1,4095}", lock["path"]))
    path = PurePosixPath(lock["path"])
    _need(
        path.root == "/" and str(path) == lock["path"] and not {".", ".."}.intersection(path.parts)
    )
    for key, item in lock.items():
        if key != "path":
            _number(item)
    _need(lock["parent_mode"] <= _PERMISSION_BITS)


def _phase(value: dict[str, Any], intake: ProviderExecutionIntake) -> tuple[str, bytes | None]:
    request = intake.message.request
    _need(request is not None)
    if request is None:
        raise ProviderContextManifestError
    phase, creation = value["phase"], value["creation"]
    _need(type(phase) is str)
    if phase == "validate":
        _need(request.action in {"validate", "realize"} and creation is None)
        return phase, None
    _need(phase in {"initialize-parent", "initialize-archive", "initialize-validate"})
    _need(request.action == "initialize" and request.target_id != "default")
    _need(request.original_root is None and request.archive_subdirectory is not None)
    if phase == "initialize-parent":
        _need(creation is None)
        return phase, None
    item = _object(creation, frozenset({"evidence_json", "digest"}))
    _need(type(item["evidence_json"]) is str)
    _need(type(item["digest"]) is str and re.fullmatch(_DIGEST, item["digest"]))
    from hfcache.storage_provider_creation import (  # noqa: PLC0415 - phase-only data codec
        bind_created_child,
    )

    raw = item["evidence_json"].encode()
    facts = bind_created_child(intake.message, raw)
    _need(item["digest"] == facts.digest)
    return phase, raw


def decode_context_manifest(raw: bytes) -> ProviderContextManifest:
    """Bounded closed data only; never qualifies its controller or original."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_CONTEXT_MANIFEST_BYTES)
        parsed = json.loads(raw, object_pairs_hook=_unique)
        fields = (
            _FIELDS | {"mounted_id"} if type(parsed) is dict and "mounted_id" in parsed else _FIELDS
        )
        if type(parsed) is dict and "original_first_mkdir" in parsed:
            fields = _FIELDS | {"original_first_mkdir"}
        value = _object(parsed, fields)
        _need(type(value["schema_version"]) is int and value["schema_version"] == _VERSION)
        _need(raw == _native(value))
        _need(type(value["intake_json"]) is str)
        intake_raw = value["intake_json"].encode()
        intake = decode_execution_intake(len(intake_raw).to_bytes(4, "big") + intake_raw)
        _need(intake.canonical_bytes == intake_raw)
        request = intake.message.request
        _need(request is not None)
        if request is None:
            raise ProviderContextManifestError
        policy = {
            "version": request.product_policy_version,
            "policy": json.loads(request.product_policy_bytes),
        }
        policy_raw = _native(policy)
        _need(len(policy_raw) <= MAX_CONTEXT_MANIFEST_POLICY_BYTES)
        policy_digest = hashlib.sha256(_POLICY_DOMAIN + policy_raw).hexdigest()
        _need(
            value["validation_policy"] == policy
            and _native(value["validation_policy"]) == policy_raw
        )
        _need(value["validation_policy_digest"] == policy_digest)
        _metadata(value)
        phase, creation = _phase(value, intake)
        if "mounted_id" in value:
            _need(request.target_id != "default")
            if request.action == "initialize":
                _need(
                    any(
                        owner.target_id == request.target_id
                        and not owner.original
                        and not owner.possibly_realized
                        and owner.identity is None
                        for owner in intake.context.owners
                    )
                )
            elif request.action == "validate":
                _need(
                    any(
                        owner.target_id == request.target_id
                        and not owner.original
                        and owner.possibly_realized
                        and owner.identity is not None
                        for owner in intake.context.owners
                    )
                )
            _number(value["mounted_id"], 1)
        original_probe = None
        if "original_first_mkdir" in value:
            _need(
                request.target_id == "default"
                and request.original_root is not None
                and request.action == "validate"
                and phase == "validate"
            )
            _need(
                any(
                    owner.original
                    and owner.target_id == "default"
                    and owner.possibly_realized
                    and owner.identity is not None
                    for owner in intake.context.owners
                )
            )
            probe = _object(
                value["original_first_mkdir"],
                frozenset({"archive_id", "sentinel_sha256", "approval_sha256"}),
            )
            _need(probe["archive_id"] == request.archive_id)
            _need(
                all(
                    type(probe[k]) is str and re.fullmatch(_DIGEST, probe[k])
                    for k in ("sentinel_sha256", "approval_sha256")
                )
            )
            original_probe = probe["archive_id"], probe["sentinel_sha256"], probe["approval_sha256"]
        return ProviderContextManifest(
            intake,
            phase,
            creation,
            policy_raw,
            policy_digest,
            _native(value["parent"]),
            _native(value["child"]),
            _native(value["lock"]),
            raw,
            hashlib.sha256(_DOMAIN + raw).hexdigest(),
            value.get("mounted_id"),
            original_probe,
        )
    except (ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        raise ProviderContextManifestError from None


def encode_context_manifest(value: dict[str, object]) -> bytes:
    """Canonicalize data without creating a protected file or an actual issuer."""
    try:
        raw = _native(value)
        decode_context_manifest(raw)
    except (ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        raise ProviderContextManifestError from None
    else:
        return raw


def decode_original_checkpoint_input(raw: bytes) -> OriginalCheckpointInput:
    """Check the separate original validation intent and sealed donor metadata."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_CONTEXT_MANIFEST_BYTES)
        value = _object(json.loads(raw, object_pairs_hook=_unique), _CHECKPOINT_FIELDS)
        _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
        _need(value["kind"] == _CHECKPOINT_KIND and _native(value) == raw)
        _need(type(value["message_json"]) is str)
        message_raw = value["message_json"].encode()
        message = decode_request(len(message_raw).to_bytes(4, "big") + message_raw)
        _need(message.canonical_bytes == message_raw and message.command == "execute")
        request = message.request
        if (
            request is None
            or request.action != "validate"
            or request.target_id != "default"
            or request.original_root is None
            or request.archive_subdirectory is not None
        ):
            raise OriginalCheckpointInputError
        scope = ProviderInventoryScope(
            message.controller_id, value["selection_digest"], value["epoch_digest"]
        )
        _metadata(value)
    except (ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        raise OriginalCheckpointInputError from None
    return OriginalCheckpointInput(
        message,
        scope,
        _native(value["parent"]),
        _native(value["child"]),
        _native(value["lock"]),
        raw,
    )


def encode_original_checkpoint_input(value: dict[str, object]) -> bytes:
    """Encode data for the protected input store."""
    try:
        raw = _native(value)
    except (ValueError, TypeError, UnicodeError, OverflowError, RecursionError):
        raise OriginalCheckpointInputError from None
    return decode_original_checkpoint_input(raw).canonical_bytes
