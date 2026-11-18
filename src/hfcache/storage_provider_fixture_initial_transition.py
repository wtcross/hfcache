"""Inert initial-capture history. Decoding supplies no native custody or authority."""

from __future__ import annotations

import hashlib
import json
import re
import stat
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, cast

from hfcache.storage_mounts import MountRecord
from hfcache.storage_provider_fixture_outcome import FixtureOutcomeScope

MAX_INITIAL_CAPTURE_BYTES = 16_384
_MAX_NUMBER = (1 << 63) - 1
_MAX_UID = (1 << 32) - 1
_MAX_OPTIONS = 256
_DEVICE_FIELDS = 2
_RECAPTURED_SEQUENCE = 2
_ASCII_CONTROL = 32
_ASCII_DELETE = 127
_ERROR = "invalid initial-capture history"
_TRANSITION_KIND = "operator-fixture-initial-capture-transition"
_RECAPTURED_KIND = "operator-fixture-initial-capture-recaptured"
_TRANSITION_DOMAIN = b"hfcache-fixture-initial-capture-transition-v1\0"
_RECAPTURED_DOMAIN = b"hfcache-fixture-initial-capture-recaptured-v1\0"
_COMMON = {
    "schema_version",
    "kind",
    "recovery_id",
    "approval_sha256",
    "old_scope",
    "original_pin",
    "transition_lock",
    "mount",
    "views",
    "counters",
}
_TRANSITION_KEYS = _COMMON | {
    "original_process",
    "failed_process",
    "transition_process",
    "failed_source",
    "failed_cgroup",
    "physical_parent_identity",
    "partial_record",
    "inherited_recovery_pin",
    "old_broker",
    "fd_census",
}
_RECAPTURED_KEYS = _COMMON | {
    "transition_sha256",
    "process",
    "source",
    "old_head",
    "new_head",
    "recovery_pin",
}
_SCOPE_KEYS = {
    "plan_id",
    "plan_sha256",
    "attempt_id",
    "admission_sha256",
    "launch_sha256",
    "binding_index",
    "phase",
}
_MOUNT_KEYS = {
    "mount_id",
    "parent_id",
    "device",
    "root",
    "mount_point",
    "filesystem_type",
    "source",
    "options",
    "super_options",
    "optional_fields",
}


class FixtureInitialCaptureFormatError(ValueError):
    """Malformed inert initial-capture history; not an execution outcome."""


@dataclass(frozen=True, slots=True)
class FixtureInitialProcess:
    pid: int
    start_ticks: int


@dataclass(frozen=True, slots=True)
class FixtureInitialSource:
    capture_sha256: str
    runner_sha256: str
    owner_sha256: str
    program_sha256: str
    unit: str


@dataclass(frozen=True, slots=True)
class FixtureInitialPin:
    identity: tuple[int, ...]
    creator_pid: int
    fdinfo_sha256: str


@dataclass(frozen=True, slots=True)
class FixtureInitialCgroup:
    path: str
    identity: tuple[int, ...]
    parent_identity: tuple[int, ...]
    state: str
    fence_evidence_sha256: str


@dataclass(frozen=True, slots=True)
class FixtureInitialPartialRecord:
    sequence: int
    ledger_sha256: str
    body_sha256: str
    size: int
    identity: tuple[int, ...]
    names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FixtureInitialBroker:
    identity: tuple[int, ...]
    disposition: str
    before_frozen: int
    after_frozen: int
    hold_source_sha256: str


@dataclass(frozen=True, slots=True)
class FixtureInitialViews:
    host_sha256: str
    self_sha256: str


@dataclass(frozen=True, slots=True)
class FixtureInitialCounters:
    ledger_events_used: int
    max_ledger_events: int
    recovery_helpers_used: int
    max_recovery_helpers: int


@dataclass(frozen=True, slots=True)
class FixtureInitialFdCensus:
    failed_sha256: str
    original_sha256: str


@dataclass(frozen=True, slots=True)
class FixtureInitialOldHead:
    sequence: int
    ledger_sha256: str


@dataclass(frozen=True, slots=True)
class FixtureInitialNewHead:
    sequence: int
    ledger_sha256: str
    body_sha256: str
    inventory_sha256: str


@dataclass(frozen=True, slots=True)
class FixtureInitialCaptureTransition:
    """Frozen comparison data. Cross-record and actual-handle joins remain native."""

    body: bytes
    digest: str
    recovery_id: str
    approval_sha256: str
    old_scope: FixtureOutcomeScope
    original_process: FixtureInitialProcess
    failed_process: FixtureInitialProcess
    transition_process: FixtureInitialProcess
    failed_source: FixtureInitialSource
    failed_cgroup: FixtureInitialCgroup
    physical_parent_identity: tuple[int, ...]
    partial_record: FixtureInitialPartialRecord
    original_pin: FixtureInitialPin
    inherited_recovery_pin: FixtureInitialPin
    transition_lock: FixtureInitialPin
    old_broker: FixtureInitialBroker
    mount: MountRecord
    views: FixtureInitialViews
    fd_census: FixtureInitialFdCensus
    counters: FixtureInitialCounters


@dataclass(frozen=True, slots=True)
class FixtureInitialCaptureRecaptured:
    """Frozen comparison data; never a continuation, fence, lease or effect grant."""

    body: bytes
    digest: str
    recovery_id: str
    approval_sha256: str
    old_scope: FixtureOutcomeScope
    transition_sha256: str
    process: FixtureInitialProcess
    source: FixtureInitialSource
    old_head: FixtureInitialOldHead
    new_head: FixtureInitialNewHead
    original_pin: FixtureInitialPin
    recovery_pin: FixtureInitialPin
    transition_lock: FixtureInitialPin
    mount: MountRecord
    views: FixtureInitialViews
    counters: FixtureInitialCounters


def _need(condition: object) -> None:
    if not condition:
        raise FixtureInitialCaptureFormatError(_ERROR)


def _object(value: object, keys: set[str]) -> dict[str, Any]:
    _need(type(value) is dict and set(value) == keys)
    return cast("dict[str, Any]", value)


def _number(value: object, low: int = 0, high: int = _MAX_NUMBER) -> int:
    _need(type(value) is int and low <= value <= high)
    return cast("int", value)


def _text(value: object, bound: int, pattern: str | None = None) -> str:
    _need(type(value) is str)
    text = cast("str", value)
    try:
        _need(0 < len(text.encode("utf-8")) <= bound and "\0" not in text)
    except UnicodeError as exc:
        raise FixtureInitialCaptureFormatError(_ERROR) from exc
    _need(pattern is None or re.fullmatch(pattern, text) is not None)
    return text


def _digest(value: object) -> str:
    return _text(value, 64, r"[a-f0-9]{64}")


def _identity(
    value: object, *, directory: bool = False, root: bool = False, mode: int = 0o600, links: int = 1
) -> tuple[int, ...]:
    _need(type(value) is list and len(value) == (5 if directory else 6))
    identity = tuple(_number(item) for item in cast("list[object]", value))
    _number(identity[3], 0, _MAX_UID)
    _number(identity[4], 0, _MAX_UID)
    if directory:
        _need(stat.S_ISDIR(identity[2]) and not identity[2] & (0o022 | stat.S_ISVTX))
        _need(identity[3] == 0)
    else:
        _need(stat.S_ISREG(identity[2]) and stat.S_IMODE(identity[2]) == mode)
        _need(identity[5] == links and (not root or identity[3] == 0))
    return identity


def _process(value: object) -> FixtureInitialProcess:
    row = _object(value, {"pid", "start_ticks"})
    return FixtureInitialProcess(
        _number(row["pid"], 1, (1 << 31) - 1), _number(row["start_ticks"], 1)
    )


def _source(value: object) -> FixtureInitialSource:
    row = _object(
        value, {"capture_sha256", "runner_sha256", "owner_sha256", "program_sha256", "unit"}
    )
    return FixtureInitialSource(
        _digest(row["capture_sha256"]),
        _digest(row["runner_sha256"]),
        _digest(row["owner_sha256"]),
        _digest(row["program_sha256"]),
        _text(row["unit"], 256, r"[A-Za-z0-9_:@.-]+\.service"),
    )


def _pin(value: object, *, creator: int | None = None, root: bool = False) -> FixtureInitialPin:
    row = _object(value, {"identity", "creator_pid", "fdinfo_sha256"})
    pid = _number(row["creator_pid"], 1, (1 << 31) - 1)
    _need(creator is None or pid == creator)
    return FixtureInitialPin(
        _identity(row["identity"], root=root), pid, _digest(row["fdinfo_sha256"])
    )


def _scope(value: object) -> FixtureOutcomeScope:
    row = _object(value, _SCOPE_KEYS)
    _need(type(row["binding_index"]) is int and row["binding_index"] == 0)
    _need(type(row["phase"]) is str and row["phase"] == "mount-export")
    try:
        return FixtureOutcomeScope(**row)
    except ValueError as exc:
        raise FixtureInitialCaptureFormatError(_ERROR) from exc


def _path(value: object, bound: int = 4096) -> PurePosixPath:
    text = _text(value, bound)
    path = PurePosixPath(text)
    _need(text.startswith("/") and not text.startswith("//"))
    _need(str(path) == text and ".." not in path.parts)
    _need(not any(ord(char) < _ASCII_CONTROL or ord(char) == _ASCII_DELETE for char in text))
    return path


def _mount(value: object) -> MountRecord:
    row = _object(value, _MOUNT_KEYS)
    _need(type(row["device"]) is list and len(row["device"]) == _DEVICE_FIELDS)
    device = cast("list[object]", row["device"])
    arrays: dict[str, tuple[str, ...]] = {}
    for name in ("options", "super_options", "optional_fields"):
        entries = row[name]
        _need(type(entries) is list and len(entries) <= _MAX_OPTIONS)
        values = tuple(_text(item, 4096) for item in entries)
        _need(len(set(values)) == len(values))
        arrays[name] = values
    _need(type(row["filesystem_type"]) is str and row["filesystem_type"] == "nfs4")
    return MountRecord(
        _number(row["mount_id"], 1, _MAX_UID),
        _number(row["parent_id"], 1, _MAX_UID),
        (_number(device[0], 0, _MAX_UID), _number(device[1], 0, _MAX_UID)),
        _path(row["root"]),
        _path(row["mount_point"]),
        "nfs4",
        _text(row["source"], 4096),
        arrays["options"],
        arrays["super_options"],
        arrays["optional_fields"],
    )


def _views(value: object) -> FixtureInitialViews:
    row = _object(value, {"host_sha256", "self_sha256"})
    return FixtureInitialViews(_digest(row["host_sha256"]), _digest(row["self_sha256"]))


def _counters(value: object, events: int) -> FixtureInitialCounters:
    row = _object(
        value,
        {
            "ledger_events_used",
            "max_ledger_events",
            "recovery_helpers_used",
            "max_recovery_helpers",
        },
    )
    expected = (events, 32, 0, 2)
    actual = tuple(
        _number(row[key])
        for key in (
            "ledger_events_used",
            "max_ledger_events",
            "recovery_helpers_used",
            "max_recovery_helpers",
        )
    )
    _need(actual == expected)
    return FixtureInitialCounters(*actual)


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    row: dict[str, object] = {}
    for key, value in pairs:
        _need(key not in row)
        row[key] = value
    return row


def _canonical(value: object) -> bytes:
    try:
        _json_types(value)
        return (
            json.dumps(
                value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
            )
            + "\n"
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise FixtureInitialCaptureFormatError(_ERROR) from exc


def _json_types(value: object) -> None:
    if type(value) is dict:
        for key, child in cast("dict[object, object]", value).items():
            _need(type(key) is str)
            _json_types(child)
    elif type(value) is list:
        for child in cast("list[object]", value):
            _json_types(child)
    else:
        _need(type(value) in {str, int})


def _decode(raw: bytes, keys: set[str], kind: str) -> dict[str, Any]:
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_INITIAL_CAPTURE_BYTES)
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise FixtureInitialCaptureFormatError(_ERROR) from exc
    row = _object(value, keys)
    _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
    _need(type(row["kind"]) is str and row["kind"] == kind)
    _need(_canonical(row) == raw)
    return row


def decode_fixture_initial_capture_transition(raw: bytes) -> FixtureInitialCaptureTransition:
    """Decode closed canonical history. No live/native authority is constructed."""
    row = _decode(raw, _TRANSITION_KEYS, _TRANSITION_KIND)
    original = _process(row["original_process"])
    failed = _process(row["failed_process"])
    transition = _process(row["transition_process"])
    group = _object(
        row["failed_cgroup"],
        {"path", "identity", "parent_identity", "state", "fence_evidence_sha256"},
    )
    _need(type(group["state"]) is str and group["state"] in {"empty", "removed"})
    partial = _object(
        row["partial_record"],
        {"sequence", "ledger_sha256", "body_sha256", "size", "identity", "names"},
    )
    _need(_number(partial["sequence"]) == 1)
    _need(
        type(partial["names"]) is list
        and partial["names"] == ["00000001.json", "00000001.json.pending"]
    )
    broker = _object(
        row["old_broker"],
        {"identity", "disposition", "before_frozen", "after_frozen", "hold_source_sha256"},
    )
    _need(
        type(broker["disposition"]) is str
        and broker["disposition"] in {"restored-zero", "retained-one"}
    )
    _need(_number(broker["before_frozen"]) == 1)
    after = _number(broker["after_frozen"])
    _need(after == (0 if broker["disposition"] == "restored-zero" else 1))
    census = _object(row["fd_census"], {"failed_sha256", "original_sha256"})
    return FixtureInitialCaptureTransition(
        raw,
        hashlib.sha256(_TRANSITION_DOMAIN + raw).hexdigest(),
        _text(row["recovery_id"], 32, r"[a-f0-9]{32}"),
        _digest(row["approval_sha256"]),
        _scope(row["old_scope"]),
        original,
        failed,
        transition,
        _source(row["failed_source"]),
        FixtureInitialCgroup(
            str(_path(group["path"], 256)),
            _identity(group["identity"], directory=True),
            _identity(group["parent_identity"], directory=True),
            group["state"],
            _digest(group["fence_evidence_sha256"]),
        ),
        _identity(row["physical_parent_identity"], directory=True),
        FixtureInitialPartialRecord(
            1,
            _digest(partial["ledger_sha256"]),
            _digest(partial["body_sha256"]),
            _number(partial["size"], 1, MAX_INITIAL_CAPTURE_BYTES),
            _identity(partial["identity"], root=True, mode=0o400, links=2),
            tuple(partial["names"]),
        ),
        _pin(row["original_pin"], creator=original.pid),
        _pin(row["inherited_recovery_pin"], creator=failed.pid, root=True),
        _pin(row["transition_lock"], creator=transition.pid, root=True),
        FixtureInitialBroker(
            _identity(broker["identity"], directory=True),
            broker["disposition"],
            1,
            after,
            _digest(broker["hold_source_sha256"]),
        ),
        _mount(row["mount"]),
        _views(row["views"]),
        FixtureInitialFdCensus(
            _digest(census["failed_sha256"]), _digest(census["original_sha256"])
        ),
        _counters(row["counters"], 1),
    )


def decode_fixture_initial_capture_recaptured(raw: bytes) -> FixtureInitialCaptureRecaptured:
    """Decode recapture comparison data without performing cross-record/native joins."""
    row = _decode(raw, _RECAPTURED_KEYS, _RECAPTURED_KIND)
    process = _process(row["process"])
    old = _object(row["old_head"], {"sequence", "ledger_sha256"})
    new = _object(row["new_head"], {"sequence", "ledger_sha256", "body_sha256", "inventory_sha256"})
    _need(_number(old["sequence"]) == 1 and _number(new["sequence"]) == _RECAPTURED_SEQUENCE)
    return FixtureInitialCaptureRecaptured(
        raw,
        hashlib.sha256(_RECAPTURED_DOMAIN + raw).hexdigest(),
        _text(row["recovery_id"], 32, r"[a-f0-9]{32}"),
        _digest(row["approval_sha256"]),
        _scope(row["old_scope"]),
        _digest(row["transition_sha256"]),
        process,
        _source(row["source"]),
        FixtureInitialOldHead(1, _digest(old["ledger_sha256"])),
        FixtureInitialNewHead(
            2,
            _digest(new["ledger_sha256"]),
            _digest(new["body_sha256"]),
            _digest(new["inventory_sha256"]),
        ),
        _pin(row["original_pin"]),
        _pin(row["recovery_pin"], creator=process.pid, root=True),
        _pin(row["transition_lock"], creator=process.pid, root=True),
        _mount(row["mount"]),
        _views(row["views"]),
        _counters(row["counters"], 2),
    )


def encode_fixture_initial_capture_transition(value: object) -> bytes:
    """Encode inert projection data; callers receive no publication permission."""
    return decode_fixture_initial_capture_transition(_canonical(value)).body


def encode_fixture_initial_capture_recaptured(value: object) -> bytes:
    """Encode inert projection data; native continuation remains unavailable here."""
    return decode_fixture_initial_capture_recaptured(_canonical(value)).body
