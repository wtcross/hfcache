"""Closed owned-child evidence facts, never creation custody (INV-026, ADR175).

Python3.12/stdlib Root TCB. Preserve the existing private schema1 canonical
bytes and domain digest without importing application initialization code.
The separate six-key initialization result likewise preserves its existing
initialization-v1 representation and binds the original created child.
Neither decoded facts nor request binding proves creator drain, parent control
release, current empty ownership, or permission to initialize an archive.
"""

# Share the native codec's bounded JSON and canonical representation, not effects.

from __future__ import annotations

import hashlib
import ipaddress
import re
from dataclasses import asdict, dataclass, fields
from pathlib import PurePosixPath
from typing import TypedDict, cast

from hfcache.storage_mounts import MAX_OPTIONS, MountRecord, _options, _profile
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    CanonicalProviderRequest,
    ProviderMessage,
    _canonical,
    _load_json,
    decode_provider_request,
    decode_request,
    encode_request,
    valid_filesystem_id,
)

_DOMAIN = b"hfcache-storage-created-child-v1\0"
_INITIALIZATION_DOMAIN = b"hfcache-storage-initialization-v1\0"
_NUMBER_LIMIT = 2**64
_TEXT_LIMIT = 4096
_PATH_PATTERN = r"/[A-Za-z0-9_./-]+"
_UUID_PATTERN = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_NUMBERS = frozenset(
    {
        "schema_version",
        "parent_device",
        "parent_inode",
        "child_inode",
        "child_uid",
        "child_gid",
        "child_ctime_ns",
        "child_mtime_ns",
        "parent_host_mount_id",
        "parent_executor_mount_id",
    }
)
_FRESH_DIRECTORIES = (
    ".store",
    ".store/health",
    ".store/hub",
    ".store/quarantine",
    ".store/repair",
    ".store/staging",
    ".store/transactions",
    ".store/trash",
    "audit",
    "audit/pruned",
    "audit/repairs",
    "published",
    "published/catalog",
    "published/manifests",
    "published/repos",
    "runs",
)
_IDENTITY_OPTIONS = (
    "host_options",
    "host_super_options",
    "executor_options",
    "executor_super_options",
)


class ProviderCreationError(ValueError):
    """Fixed nonsecret refusal; never disclose protected locators or values."""

    def __init__(self) -> None:
        super().__init__("provider-creation-unverified")


def _need(value: object) -> None:
    if not value:
        raise ProviderCreationError


@dataclass(frozen=True, slots=True)
class CreatedChildFacts:
    """Canonical creation evidence data only; no validate or commit capability."""

    operation_id: str
    request_digest: str
    target_id: str
    archive_id: str
    parent_mountpoint: str
    parent_source: str
    archive_subdirectory: str
    creation_nonce: str
    endpoint: str
    filesystem_id: str
    parent_device: int
    parent_inode: int
    child_inode: int
    child_uid: int
    child_gid: int
    child_ctime_ns: int
    child_mtime_ns: int
    parent_host_mount_id: int
    parent_executor_mount_id: int
    schema_version: int = 1

    @property
    def evidence(self) -> bytes:
        return encode_created_child(self)

    @property
    def digest(self) -> str:
        return hashlib.sha256(_DOMAIN + self.evidence).hexdigest()


class _CreatedChildFields(TypedDict):
    operation_id: str
    request_digest: str
    target_id: str
    archive_id: str
    parent_mountpoint: str
    parent_source: str
    archive_subdirectory: str
    creation_nonce: str
    endpoint: str
    filesystem_id: str
    parent_device: int
    parent_inode: int
    child_inode: int
    child_uid: int
    child_gid: int
    child_ctime_ns: int
    child_mtime_ns: int
    parent_host_mount_id: int
    parent_executor_mount_id: int
    schema_version: int


def _absolute(value: str) -> None:
    path = PurePosixPath(value)
    _need(re.fullmatch(_PATH_PATTERN, value) and str(path) == value)
    _need(value != "/" and not {".", ".."}.intersection(path.parts))


def _relative(value: str) -> None:
    _need(re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", value))
    _need(len(value.encode()) <= 512)  # noqa: PLR2004 - protected policy subdirectory bound
    _need(all(part not in {".", ".."} and len(part) <= 255 for part in value.split("/")))  # noqa: PLR2004


def _facts(value: object) -> CreatedChildFacts:
    _need(type(value) is dict)
    obj = cast("dict[str, object]", value)
    _need(set(obj) == {field.name for field in fields(CreatedChildFacts)})
    for name, item in obj.items():
        if name in _NUMBERS:
            _need(type(item) is int and 0 <= item < _NUMBER_LIMIT)
            _need(name in {"child_uid", "child_gid"} or cast("int", item) > 0)
        else:
            _need(type(item) is str and 0 < len(cast("str", item).encode()) <= _TEXT_LIMIT)
    _need(obj["schema_version"] == 1)
    _need(re.fullmatch(r"[a-f0-9]{32}", cast("str", obj["operation_id"])))
    for name in ("request_digest", "creation_nonce"):
        _need(re.fullmatch(r"[a-f0-9]{64}", cast("str", obj[name])))
    _need(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", cast("str", obj["target_id"])))
    _need(re.fullmatch(_UUID_PATTERN, cast("str", obj["archive_id"])))
    _absolute(cast("str", obj["parent_mountpoint"]))
    _relative(cast("str", obj["archive_subdirectory"]))
    source = cast("str", obj["parent_source"])
    server, separator, export = source.partition(":")
    _need(separator == ":" and ":" not in export)
    _need(len(server) <= 253)  # noqa: PLR2004 - NFS server grammar bound
    _need(
        all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
            for part in server.split(".")
        )
    )
    if re.fullmatch(r"[0-9.]+", server):
        _need(str(ipaddress.IPv4Address(server)) == server)
    _absolute(export)
    _need(len(export) <= 1024)  # noqa: PLR2004 - NFS export grammar bound
    endpoint = cast("str", obj["endpoint"])
    _need(str(ipaddress.ip_address(endpoint)) == endpoint)
    fsid = cast("str", obj["filesystem_id"])
    _need(valid_filesystem_id(fsid, canonical_legacy=False))
    return CreatedChildFacts(**cast("_CreatedChildFields", obj))


def decode_created_child(raw: bytes) -> CreatedChildFacts:
    """Decode strict bounded canonical facts; successful parsing grants no custody."""
    try:
        value = _facts(_load_json(raw, MAX_EVIDENCE_BYTES))
        _need(_canonical(asdict(value)) == raw)
    except (AttributeError, ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise ProviderCreationError from None
    else:
        return value


def encode_created_child(value: CreatedChildFacts) -> bytes:
    """Validate even directly constructed data, preserving existing schema1 bytes."""
    try:
        _need(type(value) is CreatedChildFacts)
        # Validate primitive slot values before dataclasses.asdict could invoke
        # a supplied object's __deepcopy__. Only decoded scalar facts are data.
        supplied = {field.name: getattr(value, field.name) for field in fields(CreatedChildFacts)}
        validated = _facts(supplied)
        raw = _canonical(asdict(validated))
        _need(0 < len(raw) <= MAX_EVIDENCE_BYTES)
    except (AttributeError, ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise ProviderCreationError from None
    else:
        return raw


def _initialize_request(
    value: ProviderMessage | CanonicalProviderRequest,
) -> CanonicalProviderRequest:
    if type(value) is ProviderMessage:
        message = decode_request(encode_request(value))
        _need(message == value and message.command == "execute" and message.request is not None)
        request = message.request
    else:
        _need(type(value) is CanonicalProviderRequest)
        request = decode_provider_request(value.canonical_bytes)
        _need(request == value)
    _need(request is not None)
    if request is None:
        raise ProviderCreationError
    _need(
        request.action == "initialize"
        and request.target_id != "default"
        and request.original_root is None
        and request.archive_subdirectory is not None
    )
    # Native request decoding validates the exact confirmation and protected
    # allow_initialization permission; no mutable lookup or inferred permission.
    return request


def bind_created_child(
    request: ProviderMessage | CanonicalProviderRequest,
    evidence: CreatedChildFacts | bytes,
) -> CreatedChildFacts:
    """Bind facts to one confirmed frozen request; still no live creation custody."""
    try:
        native = _initialize_request(request)
        raw = evidence if isinstance(evidence, bytes) else encode_created_child(evidence)
        facts = decode_created_child(raw)
        _need(
            facts.operation_id == native.operation_id
            and facts.request_digest == native.digest
            and facts.target_id == native.target_id
            and facts.archive_id == native.archive_id
            and facts.parent_mountpoint
            == str(
                PurePosixPath(native.managed_mount_base) / (".provider-control-" + native.target_id)
            )
            and facts.parent_source == native.server + ":" + native.parent_export
            and facts.archive_subdirectory == native.archive_subdirectory
        )
        try:
            literal = str(ipaddress.ip_address(native.server))
        except ValueError:
            literal = None
        _need(literal is None or facts.endpoint == literal)
    except (AttributeError, ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise ProviderCreationError from None
    else:
        return facts


@dataclass(frozen=True, slots=True)
class InitializedIdentityFacts:
    """Inert identity observations; no mountpoint or current mount proof is encoded."""

    request_digest: str
    target_id: str
    archive_id: str
    endpoint: str
    filesystem_id: str
    root_inode: int
    device: int
    sentinel_sha256: str
    host_mount_id: int
    executor_mount_id: int
    source: str
    mount_root: str
    host_options: tuple[str, ...]
    host_super_options: tuple[str, ...]
    executor_options: tuple[str, ...]
    executor_super_options: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class InitializedArchiveFacts:
    """Frozen initialization-v1 facts, never initialized/stop/Ready authority."""

    request_digest: str
    creation: CreatedChildFacts
    identity: InitializedIdentityFacts
    created_directories: tuple[str, ...]
    phase: str = "initialize-archive"

    @property
    def evidence(self) -> bytes:
        return encode_initialized_archive(self)

    @property
    def digest(self) -> str:
        return hashlib.sha256(_INITIALIZATION_DOMAIN + self.evidence).hexdigest()

    @property
    def creation_digest(self) -> str:
        return self.creation.digest


class _IdentityFields(TypedDict):
    request_digest: str
    target_id: str
    archive_id: str
    endpoint: str
    filesystem_id: str
    root_inode: int
    device: int
    sentinel_sha256: str
    host_mount_id: int
    executor_mount_id: int
    source: str
    mount_root: str
    host_options: tuple[str, ...]
    host_super_options: tuple[str, ...]
    executor_options: tuple[str, ...]
    executor_super_options: tuple[str, ...]


def _decimal(value: object) -> int:
    _need(type(value) is str and re.fullmatch(r"[1-9][0-9]{0,19}", cast("str", value)))
    number = int(cast("str", value))
    _need(number < _NUMBER_LIMIT)
    return number


def _observed_options(value: object) -> tuple[str, ...]:
    _need(type(value) is list and 0 < len(cast("list[object]", value)) <= MAX_OPTIONS)
    items = cast("list[object]", value)
    _need(all(type(item) is str for item in items))
    options = tuple(cast("list[str]", items))
    _need(_options(",".join(options)) == options)
    return options


def _identity(value: object, created: CreatedChildFacts) -> InitializedIdentityFacts:
    _need(type(value) is dict)
    obj = cast("dict[str, object]", value)
    _need(set(obj) == {field.name for field in fields(InitializedIdentityFacts)})
    for key in set(obj) - set(_IDENTITY_OPTIONS) - {"host_mount_id", "executor_mount_id"}:
        item = obj[key]
        _need(type(item) is str and 0 < len(cast("str", item).encode()) <= _TEXT_LIMIT)
    normalized = dict(obj)
    for key in ("root_inode", "device"):
        normalized[key] = _decimal(obj[key])
    for key in ("host_mount_id", "executor_mount_id"):
        _need(type(obj[key]) is int and 0 < cast("int", obj[key]) < 2**32)
    for key in _IDENTITY_OPTIONS:
        normalized[key] = _observed_options(obj[key])
    _need(re.fullmatch(r"[a-f0-9]{64}", cast("str", obj["sentinel_sha256"])))
    _need(
        obj["request_digest"] == created.request_digest
        and obj["target_id"] == created.target_id
        and obj["archive_id"] == created.archive_id
        and obj["endpoint"] == created.endpoint
        and obj["filesystem_id"] == created.filesystem_id
        and normalized["root_inode"] == created.child_inode
        and obj["mount_root"] == "/"
        and obj["source"] == created.parent_source + "/" + created.archive_subdirectory
    )
    result = InitializedIdentityFacts(**cast("_IdentityFields", normalized))
    _identity_profile(result, ("hard", "nodev", "noexec", "nosuid", "rw"))
    return result


def _identity_profile(identity: InitializedIdentityFacts, requested: tuple[str, ...]) -> None:
    for options, super_options in (
        (identity.host_options, identity.host_super_options),
        (identity.executor_options, identity.executor_super_options),
    ):
        # Reuse the parser's exact option semantics only. This synthetic data
        # record does not represent a fresh kernel observation or mount proof.
        record = MountRecord(
            1,
            0,
            (0, 0),
            PurePosixPath("/"),
            PurePosixPath("/"),
            "nfs4",
            identity.source,
            options,
            super_options,
            (),
        )
        _profile(record, requested)
        endpoints = tuple(
            item.removeprefix("addr=") for item in super_options if item.startswith("addr=")
        )
        _need(len(endpoints) == 1 and str(ipaddress.ip_address(endpoints[0])) == identity.endpoint)


def _identity_payload(value: InitializedIdentityFacts) -> dict[str, object]:
    _need(type(value) is InitializedIdentityFacts)
    body = {field.name: getattr(value, field.name) for field in fields(InitializedIdentityFacts)}
    for key in ("root_inode", "device"):
        _need(type(body[key]) is int and 0 < body[key] < _NUMBER_LIMIT)
        body[key] = str(body[key])
    for key in _IDENTITY_OPTIONS:
        _need(type(body[key]) is tuple)
        body[key] = list(body[key])
    return body


def _initialized(value: object) -> InitializedArchiveFacts:
    _need(type(value) is dict)
    obj = cast("dict[str, object]", value)
    _need(
        set(obj)
        == {
            "phase",
            "request_digest",
            "creation_digest",
            "creation",
            "identity",
            "created_directories",
        }
    )
    _need(type(obj["phase"]) is str and obj["phase"] == "initialize-archive")
    for key in ("request_digest", "creation_digest"):
        _need(type(obj[key]) is str)
    created = decode_created_child(_canonical(obj["creation"]))
    _need(
        obj["creation_digest"] == created.digest and obj["request_digest"] == created.request_digest
    )
    _need(
        type(obj["created_directories"]) is list
        and len(obj["created_directories"]) == len(_FRESH_DIRECTORIES)
    )
    directories = tuple(cast("list[object]", obj["created_directories"]))
    _need(all(type(item) is str for item in directories))
    _need(directories == _FRESH_DIRECTORIES)
    return InitializedArchiveFacts(
        created.request_digest,
        created,
        _identity(obj["identity"], created),
        _FRESH_DIRECTORIES,
    )


def _initialization_payload(value: InitializedArchiveFacts) -> dict[str, object]:
    _need(type(value) is InitializedArchiveFacts and type(value.created_directories) is tuple)
    _need(type(value.creation) is CreatedChildFacts)
    return {
        "phase": value.phase,
        "request_digest": value.request_digest,
        "creation_digest": value.creation.digest,
        "creation": _load_json(encode_created_child(value.creation), MAX_EVIDENCE_BYTES),
        "identity": _identity_payload(value.identity),
        "created_directories": list(value.created_directories),
    }


def encode_initialized_archive(value: InitializedArchiveFacts) -> bytes:
    """Preserve the existing exact six-key initialization-v1 representation."""
    try:
        body = _initialization_payload(value)
        _initialized(body)
        raw = _canonical(body)
        _need(0 < len(raw) <= MAX_EVIDENCE_BYTES)
    except (AttributeError, ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise ProviderCreationError from None
    else:
        return raw


def decode_initialized_archive(raw: bytes) -> InitializedArchiveFacts:
    """Decode inert initialized facts, preserving canonical order and bytes."""
    try:
        value = _initialized(_load_json(raw, MAX_EVIDENCE_BYTES))
        _need(encode_initialized_archive(value) == raw)
    except (AttributeError, ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise ProviderCreationError from None
    else:
        return value


def bind_initialized_archive(
    request: ProviderMessage | CanonicalProviderRequest,
    created: CreatedChildFacts | bytes,
    evidence: bytes,
) -> InitializedArchiveFacts:
    """Bind exact creator/result facts before a separate live validation admission."""
    try:
        native = _initialize_request(request)
        creator = bind_created_child(native, created)
        result = decode_initialized_archive(evidence)
        _need(result.creation == creator and result.creation_digest == creator.digest)
        _identity_profile(result.identity, native.mount_options)
    except (AttributeError, ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
        raise ProviderCreationError from None
    else:
        return result
