"""Private identity/history and execution context data (INV-026, decision180).

Python3.12 stdlib only. These bounded canonical facts grant no controller,
inventory completeness, stopped custody, effect, Ready or SQL authority.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from dataclasses import dataclass
from typing import Any, cast

from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    MAX_REPLY_BYTES,
    ProviderMessage,
    ProviderNativeReceipt,
    decode_reply,
    decode_request,
    encode_request,
    require_reply_scope,
    valid_filesystem_id,
)

# Canonical receipt text has escaped its own control characters already. Quoting
# it once more costs at most twice its UTF-8 bound plus the fixed scope fields.
MAX_IDENTITY_BYTES = 2 * MAX_REPLY_BYTES + 4096
MAX_CONTEXT_BYTES = 512 * 1024
MAX_INVENTORY_OWNERS = 256
_MAX_OPTIONS = 256
_MAX_ERRORS = 64
_MAX_CAPACITY_DETAIL = 256
_CHECK_NAMES = (
    "archive_root",
    "mount_point",
    "filesystem_type",
    "mount_writable",
    "sentinel",
    "directory_writability",
    "staging_filesystem",
    "hardlink_capability",
    "atomic_directory_rename",
    "reference_replacement",
    "free_space",
)
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_ID = r"[a-f0-9]{32}"
_SHA = r"[a-f0-9]{64}"
_TARGET = r"[a-z0-9][a-z0-9-]{0,63}"
_IDENTITY_DOMAIN = b"hfcache-storage-identity-v1\0"
_PUBLICATION_DOMAIN = b"hfcache-storage-provider-identity-evidence-v1\0"
_CONTEXT_DOMAIN = b"hfcache-storage-provider-execution-context-v1\0"
_INVENTORY_DOMAIN = b"hfcache-storage-validation-inventory-v1\0"
_VALIDATION_DOMAIN = b"hfcache-storage-validation-v1\0"
_POLICY_DOMAIN = b"hfcache-storage-validation-policy-v1\0"
_IDENTITY_FIELDS = frozenset(
    {
        "request_digest",
        "target_id",
        "archive_id",
        "endpoint",
        "filesystem_id",
        "root_inode",
        "device",
        "sentinel_sha256",
        "host_mount_id",
        "executor_mount_id",
        "source",
        "mount_root",
        "host_options",
        "host_super_options",
        "executor_options",
        "executor_super_options",
    }
)
_VALIDATION_FIELDS = frozenset(
    {
        "schema_version",
        "operation_id",
        "request_digest",
        "target_id",
        "spec_version",
        "spec_digest",
        "provider_policy_version",
        "provider_policy_digest",
        "capacity_domain",
        "capacity_policy_version",
        "validation_policy",
        "validation_policy_digest",
        "publication_mode",
        "minimum_free_space_gib",
        "minimum_free_space_percent",
        "needed_bytes",
        "probe_scope_entered",
        "inventory",
        "inventory_digest",
        "identity",
        "checks",
        "identity_current",
        "completed_revalidations",
        "error_codes",
        "ready",
    }
)


class ProviderInventoryError(ValueError):
    """Fixed private refusal, without evidence or host detail."""


def _need(value: object) -> None:
    if not value:
        raise ProviderInventoryError


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        _need(key not in value)
        value[key] = item
    return value


def canonical(value: object) -> bytes:
    """Canonical private document bytes, without validation or authority."""
    return (
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        + "\n"
    ).encode()


def _native(value: object) -> bytes:
    return (
        json.dumps(
            value,
            sort_keys=True,
            indent=2,
            separators=(",", ": "),
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    ).encode()


def _load(raw: bytes, maximum: int) -> dict[str, Any]:
    _need(type(raw) is bytes and 0 < len(raw) <= maximum)
    value = json.loads(raw, object_pairs_hook=_unique)
    _need(type(value) is dict)
    return cast("dict[str, Any]", value)


def _object(value: object, keys: set[str] | frozenset[str]) -> dict[str, Any]:
    _need(type(value) is dict and set(value) == keys)
    return cast("dict[str, Any]", value)


def _text(value: object, pattern: str) -> str:
    _need(type(value) is str and re.fullmatch(pattern, value))
    return cast("str", value)


def _number(value: object, *, maximum: int = 2**63 - 1) -> int:
    _need(type(value) is int and 0 < value <= maximum)
    return cast("int", value)


def _decimal(value: object) -> str:
    text = _text(value, r"[1-9][0-9]{0,19}")
    _need(int(text) < 2**64)
    return text


def _endpoint(value: object) -> str:
    _need(type(value) is str)
    text = cast("str", value)
    address = ipaddress.ip_address(text)
    _need(str(address) == text and not address.is_unspecified)
    return text


def _fsid(value: object) -> str:
    _need(valid_filesystem_id(value))
    return cast("str", value)


@dataclass(frozen=True, slots=True)
class ProviderInventoryScope:
    """Selected-scope data; the actual runtime must independently qualify it."""

    controller_id: str
    selection_digest: str
    epoch_digest: str

    def __post_init__(self) -> None:
        _text(self.controller_id, _UUID)
        _text(self.selection_digest, _SHA)
        _text(self.epoch_digest, _SHA)


@dataclass(frozen=True, slots=True)
class ProviderIdentityEvidence:
    """Validated private native/identity bytes, never a publication capability."""

    message: ProviderMessage
    receipt: ProviderNativeReceipt
    scope: ProviderInventoryScope
    boot_id: str
    canonical_bytes: bytes
    digest: str
    identity_bytes: bytes
    identity_digest: str
    endpoint: str
    filesystem_id: str
    root_inode: str

    @property
    def physical_core(self) -> tuple[str, str, str, str]:
        request = self.message.request
        _need(request is not None)
        if request is None:
            raise ProviderInventoryError
        return request.archive_id, self.endpoint, self.filesystem_id, self.root_inode


def _physical_rows(value: object) -> list[dict[str, str]]:
    _need(type(value) is list and len(value) <= MAX_INVENTORY_OWNERS)
    rows = []
    seen = set()
    for item in cast("list[object]", value):
        row = _object(item, {"target_id", "archive_id", "endpoint", "filesystem_id", "root_inode"})
        target = _text(row["target_id"], _TARGET)
        _need(target not in seen)
        seen.add(target)
        rows.append(
            {
                "target_id": target,
                "archive_id": _text(row["archive_id"], _UUID),
                "endpoint": _endpoint(row["endpoint"]),
                "filesystem_id": _fsid(row["filesystem_id"]),
                "root_inode": _decimal(row["root_inode"]),
            }
        )
    return rows


def _identity(value: object, message: ProviderMessage) -> dict[str, Any]:
    row = _object(value, _IDENTITY_FIELDS)
    request = message.request
    _need(request is not None)
    if request is None:
        raise ProviderInventoryError
    _need(
        (row["request_digest"], row["target_id"], row["archive_id"])
        == (request.digest, request.target_id, request.archive_id)
    )
    _endpoint(row["endpoint"])
    _fsid(row["filesystem_id"])
    _decimal(row["root_inode"])
    _decimal(row["device"])
    _text(row["sentinel_sha256"], _SHA)
    _number(row["host_mount_id"])
    _number(row["executor_mount_id"])
    export = request.parent_export
    if request.archive_subdirectory is not None:
        export = export.rstrip("/") + "/" + request.archive_subdirectory
    _need(row["source"] == request.server + ":" + export and row["mount_root"] == "/")
    for name in (
        "host_options",
        "host_super_options",
        "executor_options",
        "executor_super_options",
    ):
        options = row[name]
        _need(type(options) is list and 0 < len(options) <= _MAX_OPTIONS)
        keys = []
        for option in options:
            text = _text(option, r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}(?:=[^\s,\x00]{1,1024})?")
            keys.append(text.partition("=")[0])
        _need(len(set(keys)) == len(keys))
    return row


def _codes(value: object) -> list[str]:
    _need(type(value) is list and len(value) <= _MAX_ERRORS)
    codes = cast("list[str]", value)
    _need(all(type(code) is str and re.fullmatch(r"[A-Z]+[0-9]{3}", code) for code in codes))
    _need(codes == sorted(set(codes)))
    return codes


def _checks(value: object, publication_mode: str) -> tuple[bool, set[str]]:
    _need(type(value) is list and len(value) == len(_CHECK_NAMES))
    passed, errors = True, set()
    fields = {"name", "outcome", "problem_codes", "warning_codes", "blocking_code"}
    for expected, row in zip(_CHECK_NAMES, cast("list[dict[str, Any]]", value), strict=True):
        _need(type(row) is dict and set(row) in (fields, fields | {"capacity_detail"}))
        _need(row["name"] == expected and row["outcome"] in {"pass", "fail", "skipped"})
        problems = _codes(row["problem_codes"])
        _codes(row["warning_codes"])
        blocking = row["blocking_code"]
        if blocking is not None:
            _text(blocking, r"[A-Z]+[0-9]{3}")
            errors.add(blocking)
        errors.update(problems)
        if "capacity_detail" in row:
            _need(expected == "free_space" and row["outcome"] in {"pass", "fail"})
            _need(
                type(row["capacity_detail"]) is str
                and len(row["capacity_detail"].encode()) <= _MAX_CAPACITY_DETAIL
            )
        allowed = row["outcome"] == "pass" or (
            expected == "hardlink_capability"
            and publication_mode == "copy"
            and row["outcome"] == "skipped"
        )
        passed = passed and not problems and blocking is None and allowed
    return passed, errors


def _validation(message: ProviderMessage, receipt: ProviderNativeReceipt) -> dict[str, Any]:
    request = message.request
    _need(request is not None and request.action in {"validate", "realize", "initialize"})
    _need(receipt.phase == "observed" and receipt.evidence_bytes is not None)
    if request is None or receipt.evidence_bytes is None:
        raise ProviderInventoryError
    body = _object(_load(receipt.evidence_bytes, MAX_EVIDENCE_BYTES), _VALIDATION_FIELDS)
    _need(_native(body) == receipt.evidence_bytes)
    raw_request = json.loads(request.canonical_bytes)
    spec = raw_request["spec"]["snapshot"]
    for name in (
        "operation_id",
        "request_digest",
        "target_id",
        "spec_version",
        "spec_digest",
        "provider_policy_version",
        "provider_policy_digest",
        "publication_mode",
    ):
        expected = request.digest if name == "request_digest" else getattr(request, name)
        _need(type(body[name]) is type(expected) and body[name] == expected)
    _need(type(body["schema_version"]) is int and body["schema_version"] == 1)
    for name in ("capacity_domain", "capacity_policy_version"):
        _need(type(body[name]) is type(spec[name]) and body[name] == spec[name])
    policy = {
        "version": request.product_policy_version,
        "policy": json.loads(request.product_policy_bytes),
    }
    _need(_native(body["validation_policy"]) == _native(policy))
    _need(
        body["validation_policy_digest"]
        == hashlib.sha256(_POLICY_DOMAIN + _native(policy)).hexdigest()
    )
    inventory = _physical_rows(body["inventory"])
    _need(body["inventory"] == inventory)
    identity = _identity(body["identity"], message)
    for owner in inventory:
        _need(owner["filesystem_id"].startswith("0x") == identity["filesystem_id"].startswith("0x"))
        if owner["target_id"] == request.target_id:
            _need(all(owner[key] == identity[key] for key in owner))
        else:
            _need(owner["archive_id"] != request.archive_id)
            _need(owner["filesystem_id"] != identity["filesystem_id"])
    _need(
        body["inventory_digest"]
        == hashlib.sha256(_INVENTORY_DOMAIN + _native(body["inventory"])).hexdigest()
    )
    for name in ("probe_scope_entered", "identity_current", "ready"):
        _need(type(body[name]) is bool)
    _need(body["identity_current"] is True and body["probe_scope_entered"] is True)
    _number(body["completed_revalidations"])
    _need(type(body["needed_bytes"]) is int and body["needed_bytes"] == 0)
    for name in ("minimum_free_space_gib", "minimum_free_space_percent"):
        _need(type(body[name]) is int and body[name] == policy["policy"][name])
    passed, check_errors = _checks(body["checks"], request.publication_mode)
    errors = _codes(body["error_codes"])
    _need(check_errors.issubset(errors) and body["ready"] == (passed and not errors))
    _need(receipt.observation_bytes is not None)
    observation = json.loads(receipt.observation_bytes or b"null")
    _need(observation["archive_id"] == request.archive_id)
    _need(observation["status"] == ("ready" if body["ready"] else "unavailable"))
    _need(
        observation["evidence_digest"]
        == hashlib.sha256(_VALIDATION_DOMAIN + receipt.evidence_bytes).hexdigest()
    )
    return identity


def decode_identity_evidence(raw: bytes, *, message: ProviderMessage) -> ProviderIdentityEvidence:
    """Decode only existing validation-result identity facts, without host I/O."""
    try:
        value = _object(
            _load(raw, MAX_IDENTITY_BYTES),
            {
                "schema_version",
                "receipt_json",
                "selection_digest",
                "epoch_digest",
                "boot_id",
            },
        )
        _need(
            canonical(value) == raw
            and type(value["schema_version"]) is int
            and value["schema_version"] == 1
        )
        _need(type(message) is ProviderMessage and type(value["receipt_json"]) is str)
        message = decode_request(encode_request(message))
        receipt_raw = value["receipt_json"].encode()
        receipt = decode_reply(len(receipt_raw).to_bytes(4, "big") + receipt_raw)
        _need(receipt.canonical_bytes == receipt_raw)
        _need(message.command == "execute")
        require_reply_scope(message, receipt)
        scope = ProviderInventoryScope(
            message.controller_id, value["selection_digest"], value["epoch_digest"]
        )
        boot_id = _text(value["boot_id"], _UUID)
        identity = _validation(message, receipt)
        identity_bytes = _native(identity)
        return ProviderIdentityEvidence(
            message,
            receipt,
            scope,
            boot_id,
            raw,
            hashlib.sha256(_PUBLICATION_DOMAIN + raw).hexdigest(),
            identity_bytes,
            hashlib.sha256(_IDENTITY_DOMAIN + identity_bytes).hexdigest(),
            identity["endpoint"],
            identity["filesystem_id"],
            identity["root_inode"],
        )
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise ProviderInventoryError from None


def encode_identity_evidence(value: dict[str, object], *, message: ProviderMessage) -> bytes:
    """Canonical data only; no parsed fact can publish itself to SQL."""
    try:
        raw = canonical(value)
        decode_identity_evidence(raw, message=message)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise ProviderInventoryError from None
    else:
        return raw


@dataclass(frozen=True, slots=True)
class ProviderInventoryOwner:
    """Retained SQL owner facts; unmaterialized is not an effect permission."""

    target_id: str
    archive_id: str
    original: bool
    spec_version: int
    spec_digest: str
    possibly_realized: bool
    identity: tuple[str, str, str, str] | None


@dataclass(frozen=True, slots=True)
class ProviderExecutionContext:
    """Complete-shaped context data; actual SQL/peer/journal proof is separate."""

    scope: ProviderInventoryScope
    operation_id: str
    owner_id: str
    request_digest: str
    owners: tuple[ProviderInventoryOwner, ...]
    canonical_bytes: bytes
    digest: str
    inventory_bytes: bytes
    inventory_digest: str


def _owner(value: object) -> ProviderInventoryOwner:
    row = _object(
        value,
        {
            "target_id",
            "archive_id",
            "original",
            "spec_version",
            "spec_digest",
            "possibly_realized",
            "identity",
        },
    )
    target, archive = _text(row["target_id"], _TARGET), _text(row["archive_id"], _UUID)
    _need(type(row["original"]) is bool and row["original"] == (target == "default"))
    _need(type(row["possibly_realized"]) is bool)
    _number(row["spec_version"], maximum=9007199254740991)
    _text(row["spec_digest"], _SHA)
    identity = row["identity"]
    physical = None
    if identity is None:
        _need(not row["original"] and not row["possibly_realized"])
    else:
        item = _object(identity, {"endpoint", "filesystem_id", "root_inode", "evidence_digest"})
        physical = (
            _endpoint(item["endpoint"]),
            _fsid(item["filesystem_id"]),
            _decimal(item["root_inode"]),
            _text(item["evidence_digest"], _SHA),
        )
        _need(row["possibly_realized"] is True)
    return ProviderInventoryOwner(
        target,
        archive,
        row["original"],
        row["spec_version"],
        row["spec_digest"],
        row["possibly_realized"],
        physical,
    )


def decode_execution_context(raw: bytes) -> ProviderExecutionContext:
    """Closed context1 data; omitted original/unknown owners always refuse."""
    try:
        value = _object(
            _load(raw, MAX_CONTEXT_BYTES),
            {
                "schema_version",
                "controller_id",
                "selection_digest",
                "epoch_digest",
                "operation_id",
                "owner_id",
                "request_digest",
                "owners",
                "inventory_digest",
            },
        )
        _need(
            canonical(value) == raw
            and type(value["schema_version"]) is int
            and value["schema_version"] == 1
        )
        scope = ProviderInventoryScope(
            value["controller_id"], value["selection_digest"], value["epoch_digest"]
        )
        operation, owner, request = (
            _text(value[name], pattern)
            for name, pattern in (
                ("operation_id", _ID),
                ("owner_id", _ID),
                ("request_digest", _SHA),
            )
        )
        _need(type(value["owners"]) is list and 1 <= len(value["owners"]) <= MAX_INVENTORY_OWNERS)
        owners = tuple(_owner(row) for row in value["owners"])
        ids = [row.target_id for row in owners]
        _need(ids == sorted(set(ids)) and "default" in ids)
        _need(len({row.archive_id for row in owners}) == len(owners))
        fsids = [row.identity[1] for row in owners if row.identity is not None]
        _need(len(set(fsids)) == len(fsids))
        _need(len({fsid.startswith("nfs4:") for fsid in fsids}) <= 1)
        facts = [
            {
                "target_id": row.target_id,
                "archive_id": row.archive_id,
                "endpoint": row.identity[0],
                "filesystem_id": row.identity[1],
                "root_inode": row.identity[2],
            }
            for row in owners
            if row.identity is not None
        ]
        inventory = _native(facts)
        digest = hashlib.sha256(_INVENTORY_DOMAIN + inventory).hexdigest()
        _need(value["inventory_digest"] == digest)
        return ProviderExecutionContext(
            scope,
            operation,
            owner,
            request,
            owners,
            raw,
            hashlib.sha256(_CONTEXT_DOMAIN + raw).hexdigest(),
            inventory,
            digest,
        )
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise ProviderInventoryError from None


def encode_execution_context(value: dict[str, object]) -> bytes:
    """Validate/canonicalize context facts; never a controller capability."""
    try:
        raw = canonical(value)
        decode_execution_context(raw)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise ProviderInventoryError from None
    else:
        return raw


def require_context_message(context: ProviderExecutionContext, message: ProviderMessage) -> None:
    """Bind facts to the exact admitted inner message, not current target heads."""
    _need(type(context) is ProviderExecutionContext and type(message) is ProviderMessage)
    try:
        message = decode_request(encode_request(message))
    except (ValueError, TypeError):
        raise ProviderInventoryError from None
    request = message.request
    _need(request is not None and message.command == "execute")
    _need(
        (
            context.scope.controller_id,
            context.operation_id,
            context.owner_id,
            context.request_digest,
        )
        == (message.controller_id, message.operation_id, message.owner_id, message.request_digest)
    )
    if request is None:
        raise ProviderInventoryError
    matching = [row for row in context.owners if row.target_id == request.target_id]
    _need(len(matching) == 1)
    candidate = matching[0]
    _need(
        (candidate.archive_id, candidate.spec_version, candidate.spec_digest)
        == (request.archive_id, request.spec_version, request.spec_digest)
    )
