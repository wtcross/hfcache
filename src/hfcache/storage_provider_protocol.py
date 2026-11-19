"""Standalone closed provider transport values (INV-026, decisions172/175).

This Python3.12 standard-library codec grants no host or process capability. A
future protected bootstrap supplies TrustedProviderScope separately from the
wire; peer authentication, profile qualification, actual custody and all effects
remain outside this module. Native receipts never assert SQL state or stop proof.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

MAX_REQUEST_BYTES = 2 * 1024 * 1024
MAX_REPLY_BYTES = 64 * 1024
MAX_EVIDENCE_BYTES = 32 * 1024
MAX_JSON_DEPTH = 32
MAX_JSON_NODES = 100000
MAX_BINDINGS = 256
SAFE_VERSION_LIMIT = 9_007_199_254_740_991
_SURROGATE_MIN = 0xD800
_SURROGATE_MAX = 0xDFFF
_INVALID_JSON = "invalid-json"
_INVALID_REPLY = "invalid-reply"
_HEADER = struct.Struct("!I")
_COMMANDS = frozenset({"execute", "observe", "drain"})
_ACTIONS = frozenset({"validate", "realize", "initialize", "unmount"})
_PHASES = frozenset({"accepted", "running", "uncertain", "observed", "refused"})
_OPTIONS = frozenset({"rw", "hard", "nosuid", "nodev", "noexec", "vers=4.2", "nconnect=4"})
_REQUIRED_OPTIONS = frozenset({"rw", "hard", "nosuid", "nodev", "noexec"})
_ENVELOPE_FIELDS = frozenset(
    {"schema_version", "controller_id", "operation_id", "owner_id", "request_digest", "command"}
)
_REASONS = frozenset(
    {
        "invalid-frame",
        "invalid-json",
        "invalid-request",
        "invalid-reply",
        "scope-mismatch",
        "unapproved-scope",
        "original-target-refused",
    }
)


class ProviderProtocolError(ValueError):
    """A fixed private reason; never echo an untrusted value or secret."""

    def __init__(self, reason: str = "invalid-request") -> None:
        self.reason = reason if reason in _REASONS else "invalid-request"
        super().__init__(self.reason)


def _need(condition: object, reason: str = "invalid-request") -> None:
    if not condition:
        raise ProviderProtocolError(reason)


def valid_filesystem_id(value: object, *, canonical_legacy: bool = True) -> bool:
    """Recognize retained VFS IDs and complete, fixed-width NFSv4 server IDs."""
    if type(value) is not str:
        return False
    text = cast("str", value)
    if re.fullmatch(r"nfs4:[0-9a-f]{16}:[0-9a-f]{16}", text):
        return True
    if not re.fullmatch(r"0x[0-9a-f]{1,16}", text):
        return False
    number = int(text, 16)
    return number != 0 and (not canonical_legacy or hex(number) == text)


def _object(
    value: object, required: frozenset[str], optional: frozenset[str] = frozenset()
) -> dict[str, object]:
    _need(type(value) is dict)
    result = cast("dict[str, object]", value)
    _need(required <= result.keys() <= required | optional)
    return result


def _text(value: object, minimum: int, maximum: int) -> str:
    _need(type(value) is str)
    result = cast("str", value)
    _need(
        minimum <= len(result) <= maximum
        and not any(_SURROGATE_MIN <= ord(char) <= _SURROGATE_MAX for char in result)
    )
    return result


def _match(value: object, expression: str, maximum: int) -> str:
    result = _text(value, 1, maximum)
    _need(re.fullmatch(expression, result) is not None)
    return result


def _identifier(value: object) -> str:
    return _match(value, r"[a-z0-9][a-z0-9-]{0,63}", 64)


def _uuid(value: object) -> str:
    return _match(value, r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", 36)


def _opaque(value: object) -> str:
    return _match(value, r"[a-f0-9]{32}", 32)


def _digest(value: object) -> str:
    return _match(value, r"[a-f0-9]{64}", 64)


def _version(value: object) -> int:
    _need(type(value) is int and 1 <= value <= SAFE_VERSION_LIMIT)
    return cast("int", value)


def _schema(value: object) -> int:
    _need(type(value) is int and value == 1)
    return 1


def _choice(value: object, choices: frozenset[str]) -> str:
    _need(type(value) is str and value in choices)
    return cast("str", value)


def _absolute_root(value: object) -> str:
    result = _text(value, 2, 1024)
    _need(
        result.startswith("/")
        and all(part and part not in {".", ".."} for part in result.split("/")[1:])
        and not any(ord(char) < 32 or ord(char) == 127 for char in result)  # noqa: PLR2004
        and len(result.encode()) <= 1024  # noqa: PLR2004 - BootstrapRoot bound
    )
    return result


def _subdirectory(value: object) -> str:
    result = _match(value, r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", 512)
    _need(
        len(result.encode()) <= 512  # noqa: PLR2004 - protected relative path bound
        and all(part not in {".", ".."} and len(part) <= 255 for part in result.split("/"))  # noqa: PLR2004
    )
    return result


def _nfs(value: object) -> dict[str, object]:
    obj = _object(value, frozenset({"server", "export", "mount_options"}))
    server = _text(obj["server"], 1, 253)
    labels = server.split(".")
    _need(all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s) for s in labels))
    if re.fullmatch(r"[0-9.]+", server):
        _need(len(labels) == 4)  # noqa: PLR2004 - canonical IPv4 spelling
        _need(all(str(int(s)) == s and 0 <= int(s) <= 255 for s in labels))  # noqa: PLR2004
    export = _match(obj["export"], r"/[A-Za-z0-9_./-]+", 1024)
    _need(all(part and part not in {".", ".."} for part in export.split("/")[1:]))
    options = obj["mount_options"]
    _need(type(options) is list and 5 <= len(options) <= 7)  # noqa: PLR2004 - closed NfsBinding
    raw_options = cast("list[object]", options)
    _need(all(type(option) is str and option in _OPTIONS for option in raw_options))
    values = cast("list[str]", raw_options)
    _need(values == sorted(set(values)) and set(values) >= _REQUIRED_OPTIONS)
    return {"server": server, "export": export, "mount_options": list(values)}


def _canonical(value: object) -> bytes:
    try:
        return (
            json.dumps(
                value,
                indent=2,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ": "),
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8", errors="strict")
    except (TypeError, ValueError, UnicodeError, RecursionError, OverflowError):
        raise ProviderProtocolError(_INVALID_JSON) from None


def _hash(domain: bytes, canonical: bytes) -> str:
    return hashlib.sha256(domain + canonical).hexdigest()


def _policy(value: object) -> tuple[dict[str, object], dict[str, object]]:
    obj = _object(
        value,
        frozenset(
            {"schema_version", "version", "managed_mount_base", "original_binding_id", "bindings"}
        ),
    )
    original = obj["original_binding_id"]
    if original is not None:
        original = _identifier(original)
    raw_bindings = obj["bindings"]
    _need(type(raw_bindings) is list and 1 <= len(raw_bindings) <= MAX_BINDINGS)
    bindings = []
    by_id: dict[str, object] = {}
    sources = set()
    for raw in cast("list[object]", raw_bindings):
        item = _object(
            raw,
            frozenset({"binding_id", "name", "nfs", "capacity_domain", "capacity_policy_version"}),
            frozenset({"archive_subdirectory", "allow_initialization"}),
        )
        binding_id = _identifier(item["binding_id"])
        nfs = _nfs(item["nfs"])
        allowed = item.get("allow_initialization", False)
        _need(type(allowed) is bool)
        child = item.get("archive_subdirectory")
        if child is not None:
            child = _subdirectory(child)
            _need(len(cast("str", nfs["export"]).encode()) + 1 + len(child.encode()) <= 1024)  # noqa: PLR2004
        normalized: dict[str, object] = {
            "binding_id": binding_id,
            "name": _text(item["name"], 1, 80),
            "nfs": nfs,
            "capacity_domain": _identifier(item["capacity_domain"]),
            "capacity_policy_version": _version(item["capacity_policy_version"]),
        }
        if child is not None:
            normalized["archive_subdirectory"] = child
        if allowed:
            normalized["allow_initialization"] = True
        source = (nfs["server"], nfs["export"])
        _need(binding_id not in by_id and source not in sources)
        _need(binding_id != original or (child is None and not allowed))
        by_id[binding_id] = normalized
        sources.add(source)
        bindings.append(normalized)
    _need(original is None or original in by_id)
    return {
        "schema_version": _schema(obj["schema_version"]),
        "version": _version(obj["version"]),
        "managed_mount_base": _absolute_root(obj["managed_mount_base"]),
        "original_binding_id": original,
        "bindings": bindings,
    }, by_id


def _bounded_integer(value: object, minimum: int, maximum: int) -> int:
    _need(type(value) is int and minimum <= value <= maximum)
    return cast("int", value)


def _boolean(value: object) -> bool:
    _need(type(value) is bool)
    return cast("bool", value)


def _product_policy(value: object) -> dict[str, object]:
    """Complete immutable ProductPolicy body; no defaults or type coercion."""
    obj = _object(
        value,
        frozenset(
            {
                "publication_mode",
                "maximum_revisions",
                "minimum_free_space_gib",
                "minimum_free_space_percent",
                "sync",
                "verification",
                "repair",
            }
        ),
    )
    sync = _object(
        obj["sync"],
        frozenset(
            {
                "max_workers",
                "lock_wait_seconds",
                "continue_on_repository_error",
                "dependency_policy",
                "stale_staging_age_hours",
            }
        ),
    )
    verification = _object(
        obj["verification"],
        frozenset({"algorithm", "hash_new_content", "lock_wait_seconds"}),
    )
    repair = _object(obj["repair"], frozenset({"retired_instance_grace_hours"}))
    retention = _bounded_integer(obj["maximum_revisions"], 3, 5)
    _need(retention in frozenset({3, 5}))
    _need(_boolean(verification["hash_new_content"]) is True)
    return {
        "publication_mode": _choice(obj["publication_mode"], frozenset({"hardlink", "copy"})),
        "maximum_revisions": retention,
        "minimum_free_space_gib": _bounded_integer(obj["minimum_free_space_gib"], 0, 1048576),
        "minimum_free_space_percent": _bounded_integer(obj["minimum_free_space_percent"], 0, 100),
        "sync": {
            "max_workers": _bounded_integer(sync["max_workers"], 1, 32),
            "lock_wait_seconds": _bounded_integer(sync["lock_wait_seconds"], 0, 86400),
            "continue_on_repository_error": _boolean(sync["continue_on_repository_error"]),
            "dependency_policy": _choice(sync["dependency_policy"], frozenset({"warn"})),
            "stale_staging_age_hours": _bounded_integer(sync["stale_staging_age_hours"], 1, 8760),
        },
        "verification": {
            "algorithm": _choice(verification["algorithm"], frozenset({"sha256"})),
            "hash_new_content": True,
            "lock_wait_seconds": _bounded_integer(verification["lock_wait_seconds"], 0, 604800),
        },
        "repair": {
            "retired_instance_grace_hours": _bounded_integer(
                repair["retired_instance_grace_hours"], 168, 8760
            ),
        },
    }


def _spec(value: object) -> dict[str, object]:
    obj = _object(
        value, frozenset({"kind", "snapshot", "binding_id"}), frozenset({"original_root"})
    )
    _need(obj["kind"] == "host-nfs-v1")
    raw = _object(
        obj["snapshot"],
        frozenset(
            {
                "target_id",
                "spec_version",
                "archive_id",
                "provider",
                "provider_version",
                "provider_policy_version",
                "provider_policy_digest",
                "binding",
                "capacity_domain",
                "capacity_policy_version",
            }
        ),
    )
    _need(raw["provider"] == "host-nfs-v1")
    snapshot = {
        "target_id": _identifier(raw["target_id"]),
        "spec_version": _version(raw["spec_version"]),
        "archive_id": _uuid(raw["archive_id"]),
        "provider": "host-nfs-v1",
        "provider_version": _schema(raw["provider_version"]),
        "provider_policy_version": _version(raw["provider_policy_version"]),
        "provider_policy_digest": _digest(raw["provider_policy_digest"]),
        "binding": _nfs(raw["binding"]),
        "capacity_domain": _identifier(raw["capacity_domain"]),
        "capacity_policy_version": _version(raw["capacity_policy_version"]),
    }
    original = obj.get("original_root")
    if original is not None:
        original = _absolute_root(original)
    _need((snapshot["target_id"] == "default") == (original is not None))
    return {
        "kind": "host-nfs-v1",
        "snapshot": snapshot,
        "binding_id": _identifier(obj["binding_id"]),
        "original_root": original,
    }


def _confirmation(value: object) -> dict[str, object]:
    obj = _object(
        value,
        frozenset(
            {"target_id", "spec_version", "spec_digest", "archive_id", "confirm_empty_owned_root"}
        ),
    )
    target = _identifier(obj["target_id"])
    _need(target != "default" and obj["confirm_empty_owned_root"] is True)
    return {
        "target_id": target,
        "spec_version": _version(obj["spec_version"]),
        "spec_digest": _digest(obj["spec_digest"]),
        "archive_id": _uuid(obj["archive_id"]),
        "confirm_empty_owned_root": True,
    }


@dataclass(frozen=True, slots=True)
class CanonicalProviderRequest:
    """Validated private bytes plus immutable derived accessors, never a plan."""

    canonical_bytes: bytes
    digest: str
    operation_id: str
    target_id: str
    archive_id: str
    spec_version: int
    spec_digest: str
    provider_policy_version: int
    provider_policy_digest: str
    product_policy_version: int
    product_policy_bytes: bytes
    publication_mode: str
    action: str
    policy_bytes: bytes
    managed_mount_base: str
    original_root: str | None
    server: str
    parent_export: str
    archive_subdirectory: str | None
    mount_options: tuple[str, ...]


PORTABLE_SERVER = "nas.lab.cross.solutions"
PORTABLE_EXPORT = "/mnt/tank/huggingface-archive-test-1/read-only-test"
PORTABLE_CHILD = re.compile(r"\.hfcache-stage3-portable-([0-9a-f]{12})-[0-9a-f]{32}")


def portable_request(request: CanonicalProviderRequest) -> bool:
    """Identify only a portable fixture on its dedicated approved export (ADR181)."""
    export = request.parent_export
    if request.archive_subdirectory is not None:
        export += "/" + request.archive_subdirectory
    prefix = PORTABLE_EXPORT + "/"
    if request.server != PORTABLE_SERVER or not export.startswith(prefix):
        return False
    return PORTABLE_CHILD.fullmatch(export[len(prefix) :].split("/", 1)[0]) is not None


def decode_provider_request(data: bytes) -> CanonicalProviderRequest:
    """Match the canonical StorageProviderRequest model without app imports."""
    return _provider_request(_load_json(data, MAX_REQUEST_BYTES))


def _provider_request(value: object) -> CanonicalProviderRequest:
    obj = _object(
        value,
        frozenset(
            {
                "schema_version",
                "operation_id",
                "target_id",
                "spec_version",
                "spec_digest",
                "provider_policy_version",
                "provider_policy_digest",
                "product_policy_version",
                "product_policy",
                "publication_mode",
                "action",
                "spec",
                "policy",
            }
        ),
        frozenset({"initialize_confirmation"}),
    )
    product_policy = _product_policy(obj["product_policy"])
    publication_mode = _choice(obj["publication_mode"], frozenset({"hardlink", "copy"}))
    _need(publication_mode == product_policy["publication_mode"])
    spec = _spec(obj["spec"])
    snapshot = cast("dict[str, object]", spec["snapshot"])
    policy, bindings = _policy(obj["policy"])
    _need(spec["binding_id"] in bindings)
    approved = cast("dict[str, object]", bindings[cast("str", spec["binding_id"])])
    policy_bytes = _canonical(policy)
    policy_digest = _hash(b"hfcache-storage-policy-v1\0", policy_bytes)
    spec_digest = _hash(b"hfcache-storage-spec-v1\0", _canonical(spec))
    _need(
        snapshot["provider_policy_version"] == policy["version"]
        and snapshot["provider_policy_digest"] == policy_digest
        and snapshot["binding"] == approved["nfs"]
        and snapshot["capacity_domain"] == approved["capacity_domain"]
        and snapshot["capacity_policy_version"] == approved["capacity_policy_version"]
        and (
            (snapshot["target_id"] == "default")
            == (spec["binding_id"] == policy["original_binding_id"])
        )
    )
    target = _identifier(obj["target_id"])
    version = _version(obj["spec_version"])
    provider_version = _version(obj["provider_policy_version"])
    _need(target == snapshot["target_id"] and version == snapshot["spec_version"])
    _need(_digest(obj["spec_digest"]) == spec_digest)
    _need(provider_version == policy["version"])
    _need(_digest(obj["provider_policy_digest"]) == policy_digest)
    action = _choice(obj["action"], _ACTIONS)
    confirmation = obj.get("initialize_confirmation")
    if confirmation is not None:
        confirmation = _confirmation(confirmation)
    _need((action == "initialize") == (confirmation is not None))
    if action == "initialize":
        _need(approved.get("allow_initialization", False) is True)
        _need(
            confirmation
            == {
                "target_id": target,
                "spec_version": version,
                "spec_digest": spec_digest,
                "archive_id": snapshot["archive_id"],
                "confirm_empty_owned_root": True,
            }
        )
    normalized = {
        "schema_version": _schema(obj["schema_version"]),
        "operation_id": _opaque(obj["operation_id"]),
        "target_id": target,
        "spec_version": version,
        "spec_digest": spec_digest,
        "provider_policy_version": provider_version,
        "provider_policy_digest": policy_digest,
        "product_policy_version": _version(obj["product_policy_version"]),
        "product_policy": product_policy,
        "publication_mode": publication_mode,
        "action": action,
        "spec": spec,
        "policy": policy,
        "initialize_confirmation": confirmation,
    }
    canonical = _canonical(normalized)
    _need(len(canonical) <= MAX_REQUEST_BYTES)
    nfs = cast("dict[str, object]", approved["nfs"])
    return CanonicalProviderRequest(
        canonical,
        _hash(b"hfcache-storage-provider-request-v1\0", canonical),
        cast("str", normalized["operation_id"]),
        target,
        cast("str", snapshot["archive_id"]),
        version,
        spec_digest,
        provider_version,
        policy_digest,
        cast("int", normalized["product_policy_version"]),
        _canonical(product_policy),
        cast("str", normalized["publication_mode"]),
        action,
        policy_bytes,
        cast("str", policy["managed_mount_base"]),
        cast("str | None", spec["original_root"]),
        cast("str", nfs["server"]),
        cast("str", nfs["export"]),
        cast("str | None", approved.get("archive_subdirectory")),
        tuple(cast("list[str]", nfs["mount_options"])),
    )


def _lexical_limits(text: str) -> None:
    """Bound nesting and tokens before JSON allocates a recursive object graph."""
    depth = nodes = index = 0
    while index < len(text):
        char = text[index]
        if char in " \t\r\n,:":
            index += 1
            continue
        if char in "}]":
            depth -= 1
            _need(depth >= 0, "invalid-json")
            index += 1
            continue
        nodes += 1
        _need(nodes <= MAX_JSON_NODES, "invalid-json")
        if char in "{[":
            depth += 1
            _need(depth <= MAX_JSON_DEPTH, "invalid-json")
            index += 1
            continue
        if char == '"':
            index += 1
            while index < len(text):
                if text[index] == "\\":
                    index += 2
                elif text[index] == '"':
                    index += 1
                    break
                else:
                    index += 1
            else:
                raise ProviderProtocolError(_INVALID_JSON)
        else:
            start = index
            while index < len(text) and text[index] not in " \t\r\n,]}:":
                index += 1
            _need(0 < index - start <= 32, "invalid-json")  # noqa: PLR2004 - primitive token bound
    _need(depth == 0, "invalid-json")


def _pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        _need(key not in result, "invalid-json")
        result[key] = value
    return result


def _integer(value: str) -> int:
    _need(len(value) <= 20, "invalid-json")  # noqa: PLR2004 - bounded numeric parsing
    return int(value)


def _noninteger(_value: str) -> object:
    raise ProviderProtocolError(_INVALID_JSON)


def _load_json(data: bytes, maximum: int) -> dict[str, object]:
    _need(type(data) is bytes and 0 < len(data) <= maximum, "invalid-json")
    try:
        text = data.decode("utf-8", errors="strict")
        _lexical_limits(text)
        value = json.loads(
            text,
            object_pairs_hook=_pairs,
            parse_int=_integer,
            parse_float=_noninteger,
            parse_constant=_noninteger,
        )
        _need(type(value) is dict, "invalid-json")
        stack = [value]
        while stack:
            item = stack.pop()
            if type(item) is dict:
                stack.extend(item.keys())
                stack.extend(item.values())
            elif type(item) is list:
                stack.extend(item)
            elif type(item) is str:
                _need(
                    not any(_SURROGATE_MIN <= ord(c) <= _SURROGATE_MAX for c in item),
                    "invalid-json",
                )
        return cast("dict[str, object]", value)
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise ProviderProtocolError(_INVALID_JSON) from None


@dataclass(frozen=True, slots=True)
class ProviderMessage:
    schema_version: int
    controller_id: str
    operation_id: str
    owner_id: str
    request_digest: str
    command: str
    request: CanonicalProviderRequest | None
    canonical_bytes: bytes


def _headers(obj: dict[str, object]) -> dict[str, object]:
    return {
        "schema_version": _schema(obj["schema_version"]),
        "controller_id": _uuid(obj["controller_id"]),
        "operation_id": _opaque(obj["operation_id"]),
        "owner_id": _opaque(obj["owner_id"]),
        "request_digest": _digest(obj["request_digest"]),
        "command": _choice(obj["command"], _COMMANDS),
    }


def _message(value: object) -> ProviderMessage:
    obj = _object(value, _ENVELOPE_FIELDS, frozenset({"request"}))
    header = _headers(obj)
    request = None
    if header["command"] == "execute":
        _need("request" in obj)
        request = _provider_request(obj["request"])
        _need(
            request.operation_id == header["operation_id"]
            and request.digest == header["request_digest"]
        )
        header["request"] = json.loads(request.canonical_bytes)
    else:
        _need("request" not in obj)
    canonical = _canonical(header)
    _need(len(canonical) <= MAX_REQUEST_BYTES, "invalid-frame")
    return ProviderMessage(
        1,
        cast("str", header["controller_id"]),
        cast("str", header["operation_id"]),
        cast("str", header["owner_id"]),
        cast("str", header["request_digest"]),
        cast("str", header["command"]),
        request,
        canonical,
    )


def _payload_size(header: bytes, maximum: int) -> int:
    _need(type(header) is bytes and len(header) == _HEADER.size, "invalid-frame")
    length = _HEADER.unpack(header)[0]
    _need(0 < length <= maximum, "invalid-frame")
    return length


def request_payload_size(header: bytes) -> int:
    """Validate four received header bytes before allocating/reading a body."""
    return _payload_size(header, MAX_REQUEST_BYTES)


def reply_payload_size(header: bytes) -> int:
    return _payload_size(header, MAX_REPLY_BYTES)


def _unframe(frame: bytes, maximum: int) -> bytes:
    _need(type(frame) is bytes and len(frame) >= _HEADER.size, "invalid-frame")
    length = _payload_size(frame[: _HEADER.size], maximum)
    _need(len(frame) == _HEADER.size + length, "invalid-frame")
    return frame[_HEADER.size :]


def decode_request(frame: bytes) -> ProviderMessage:
    return _message(_load_json(_unframe(frame, MAX_REQUEST_BYTES), MAX_REQUEST_BYTES))


def encode_request(value: dict[str, object] | ProviderMessage) -> bytes:
    _need(type(value) in {dict, ProviderMessage})
    if type(value) is ProviderMessage:
        message = _message(_load_json(value.canonical_bytes, MAX_REQUEST_BYTES))
        _need(message == value)
    else:
        message = _message(_load_json(_canonical(value), MAX_REQUEST_BYTES))
    return _HEADER.pack(len(message.canonical_bytes)) + message.canonical_bytes


def _timestamp(value: object) -> str:
    text = _text(value, 1, 128)
    _need(text.endswith("Z"))
    try:
        parsed = datetime.fromisoformat(text)
        return parsed.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError):
        raise ProviderProtocolError(_INVALID_REPLY) from None


def _observation(value: object) -> dict[str, object]:
    obj = _object(
        value, frozenset({"observed_at", "status"}), frozenset({"archive_id", "evidence_digest"})
    )
    status = _choice(obj["status"], frozenset({"ready", "unavailable", "unmounted"}))
    archive = obj.get("archive_id")
    digest = obj.get("evidence_digest")
    if archive is not None:
        archive = _uuid(archive)
    if digest is not None:
        digest = _digest(digest)
    _need(status != "ready" or (archive is not None and digest is not None))
    return {
        "observed_at": _timestamp(obj["observed_at"]),
        "status": status,
        "archive_id": archive,
        "evidence_digest": digest,
    }


@dataclass(frozen=True, slots=True)
class ProviderNativeReceipt:
    """Native facts only: no SQL terminal state, custody or stopped assertion.

    Optional evidence is opaque canonical data for a separate native validator;
    no key within it is interpreted as permission or stopped-owner proof.
    """

    schema_version: int
    controller_id: str
    operation_id: str
    owner_id: str
    request_digest: str
    command: str
    phase: str
    observed_at: str
    observation_bytes: bytes | None
    evidence_bytes: bytes | None
    evidence_digest: str | None
    error_code: str | None
    message: str | None
    canonical_bytes: bytes


def _receipt(value: object) -> ProviderNativeReceipt:
    obj = _object(
        value,
        _ENVELOPE_FIELDS | frozenset({"phase", "observed_at"}),
        frozenset({"observation", "error_code", "message", "evidence_json", "evidence_digest"}),
    )
    normalized = _headers(obj)
    phase = _choice(obj["phase"], _PHASES)
    observed_at = _timestamp(obj["observed_at"])
    observation = obj.get("observation")
    if observation is not None:
        observation = _observation(observation)
        _need(cast("str", observation["observed_at"]) <= observed_at)
        _need(observation["status"] == "unavailable" or phase == "observed")
    evidence_json, evidence_digest = obj.get("evidence_json"), obj.get("evidence_digest")
    _need((evidence_json is None) == (evidence_digest is None))
    evidence = None
    if evidence_json is not None:
        evidence = _text(evidence_json, 1, MAX_EVIDENCE_BYTES).encode()
        _need(len(evidence) <= MAX_EVIDENCE_BYTES)
        _need(_canonical(_load_json(evidence, MAX_EVIDENCE_BYTES)) == evidence)
        evidence_digest = _digest(evidence_digest)
        _need(hashlib.sha256(evidence).hexdigest() == evidence_digest)
    error = obj.get("error_code")
    message = obj.get("message")
    if error is not None:
        error = _text(error, 1, 32)
    if message is not None:
        message = _text(message, 0, 1024)
    _need(phase != "refused" or error is not None)
    _need(phase != "observed" or observation is not None or evidence is not None)
    normalized.update(
        phase=phase,
        observed_at=observed_at,
        observation=observation,
        error_code=error,
        message=message,
        evidence_json=None if evidence is None else evidence.decode(),
        evidence_digest=evidence_digest,
    )
    canonical = _canonical(normalized)
    _need(len(canonical) <= MAX_REPLY_BYTES, "invalid-frame")
    return ProviderNativeReceipt(
        1,
        cast("str", normalized["controller_id"]),
        cast("str", normalized["operation_id"]),
        cast("str", normalized["owner_id"]),
        cast("str", normalized["request_digest"]),
        cast("str", normalized["command"]),
        phase,
        observed_at,
        None if observation is None else _canonical(observation),
        evidence,
        cast("str | None", evidence_digest),
        cast("str | None", error),
        cast("str | None", message),
        canonical,
    )


def decode_reply(frame: bytes) -> ProviderNativeReceipt:
    return _receipt(_load_json(_unframe(frame, MAX_REPLY_BYTES), MAX_REPLY_BYTES))


def encode_reply(value: dict[str, object] | ProviderNativeReceipt) -> bytes:
    _need(type(value) in {dict, ProviderNativeReceipt}, "invalid-reply")
    if type(value) is ProviderNativeReceipt:
        receipt = _receipt(_load_json(value.canonical_bytes, MAX_REPLY_BYTES))
        _need(receipt == value, "invalid-reply")
    else:
        receipt = _receipt(_load_json(_canonical(value), MAX_REPLY_BYTES))
    return _HEADER.pack(len(receipt.canonical_bytes)) + receipt.canonical_bytes


def require_reply_scope(request: ProviderMessage, reply: ProviderNativeReceipt) -> None:
    """Match transport identity only; a native receipt never proves stopped custody."""
    _need(type(request) is ProviderMessage and type(reply) is ProviderNativeReceipt)
    _need(_message(_load_json(request.canonical_bytes, MAX_REQUEST_BYTES)) == request)
    _need(_receipt(_load_json(reply.canonical_bytes, MAX_REPLY_BYTES)) == reply, "invalid-reply")
    fields = ("controller_id", "operation_id", "owner_id", "request_digest", "command")
    _need(all(getattr(request, key) == getattr(reply, key) for key in fields), "scope-mismatch")
    if request.request is not None and reply.observation_bytes is not None:
        observation = _load_json(reply.observation_bytes, MAX_REPLY_BYTES)
        _need(
            observation["status"] != "ready"
            or observation["archive_id"] == request.request.archive_id,
            "scope-mismatch",
        )


@dataclass(frozen=True, slots=True)
class TrustedProviderScope:
    """Constructor-only protected bootstrap input; never decoded from a frame."""

    controller_id: str
    original_root: str
    original_archive_id: str
    approved_policies: tuple[tuple[int, str], ...]

    def __post_init__(self) -> None:
        _uuid(self.controller_id)
        _absolute_root(self.original_root)
        _uuid(self.original_archive_id)
        _need(type(self.approved_policies) is tuple, "unapproved-scope")
        versions = set()
        for pair in self.approved_policies:
            _need(type(pair) is tuple and len(pair) == 2, "unapproved-scope")  # noqa: PLR2004
            version, digest = pair
            _version(version)
            _digest(digest)
            _need(version not in versions, "unapproved-scope")
            versions.add(version)


@dataclass(frozen=True, slots=True)
class AuthorizedProviderOperation:
    """Pure approved derivation, not filesystem/process capability or stop proof."""

    message: ProviderMessage
    mountpoint: str | None
    server: str | None
    export: str | None
    mount_options: tuple[str, ...]


def authorize_provider_message(
    message: ProviderMessage, scope: TrustedProviderScope
) -> AuthorizedProviderOperation:
    """Match protected complete policy approval before deriving any target path."""
    _need(
        type(message) is ProviderMessage and type(scope) is TrustedProviderScope, "unapproved-scope"
    )
    _need(_message(_load_json(message.canonical_bytes, MAX_REQUEST_BYTES)) == message)
    _need(message.controller_id == scope.controller_id, "unapproved-scope")
    request = message.request
    if request is None:
        # Observe/drain can refer only to retained work in the future owner;
        # these commands contain no new request and derive no effect inputs.
        return AuthorizedProviderOperation(message, None, None, None, ())
    actual = _hash(b"hfcache-storage-policy-v1\0", request.policy_bytes)
    _need(
        actual == request.provider_policy_digest
        and (request.provider_policy_version, actual) in scope.approved_policies,
        "unapproved-scope",
    )
    if request.target_id == "default":
        _need(request.action not in {"initialize", "unmount"}, "original-target-refused")
        _need(
            request.original_root == scope.original_root
            and request.archive_id == scope.original_archive_id,
            "unapproved-scope",
        )
        point = scope.original_root
    else:
        _need(request.archive_id != scope.original_archive_id, "unapproved-scope")
        point = request.managed_mount_base + "/" + request.target_id
    export = request.parent_export
    if request.archive_subdirectory is not None:
        export += "/" + request.archive_subdirectory
    return AuthorizedProviderOperation(
        message, point, request.server, export, request.mount_options
    )


def authorize_provider_control(
    message: ProviderMessage, scope: TrustedProviderScope
) -> AuthorizedProviderOperation:
    """Derive an internal initialization parent mount after full approval (175).

    This purpose is selected only by protected bootstrap, never by a wire field.
    Normal reauthorization revalidates the exact initialization confirmation and
    protected permission before the approved parent export can be derived here.
    It confers no child-creation, payload, Ready or stopped-custody capability.
    """
    approved = authorize_provider_message(message, scope)
    request = message.request
    _need(
        message.command == "execute"
        and request is not None
        and request.action == "initialize"
        and request.target_id != "default"
        and request.archive_subdirectory is not None,
        "unapproved-scope",
    )
    request = cast("CanonicalProviderRequest", request)
    return AuthorizedProviderOperation(
        message,
        request.managed_mount_base + "/.provider-control-" + request.target_id,
        approved.server,
        request.parent_export,
        approved.mount_options,
    )
