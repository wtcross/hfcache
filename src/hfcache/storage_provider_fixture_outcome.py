"""Closed raw fixture-helper outcome data (INV026, decisions180/181).

Python3.12 stdlib only. A frame, raw success or reported descriptor cannot
construct a live helper, mounted-resource owner, Ready, grant or stopped proof.
The exclusive protected result pipe and actual helper/program/lease provenance
must be qualified separately. No I/O, process or descriptor access occurs here.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from dataclasses import dataclass
from ipaddress import IPv4Address
from typing import cast

MAX_FIXTURE_OUTCOME_BYTES = 2048
MAX_FIXTURE_OUTCOME_FRAME_BYTES = MAX_FIXTURE_OUTCOME_BYTES + 4
_HEADER = struct.Struct("!I")
_MIN_FD = 3
_MAX_FD = 1048575
_MAX_ERRNO = 4095
_MOUNT_PHASES = frozenset({"mount-export", "mount-archive"})
_PHASES = _MOUNT_PHASES | {"unmount-export", "unmount-archive"}
_STATUSES = frozenset({"returned-ok", "returned-error", "unknown"})
_KIND = "operator-fixture-helper-outcome"
_PREPARED_KIND = "operator-fixture-helper-prepared-address"
_DOMAIN = b"hfcache-operator-fixture-helper-outcome-v1\0"
_FIELDS = frozenset(
    {
        "schema_version",
        "kind",
        "plan_id",
        "plan_sha256",
        "attempt_id",
        "admission_sha256",
        "launch_sha256",
        "binding_index",
        "phase",
        "status",
        "errno",
        "mounted_root_fd",
    }
)
_PREPARED_FIELDS = (_FIELDS - {"status", "errno", "mounted_root_fd"}) | {"prepared_ipv4"}


class FixtureOutcomeError(ValueError):
    """Fixed data refusal, never input or host diagnostics."""

    def __init__(self) -> None:
        super().__init__("operator-fixture-outcome-unverified")


def _need(value: object) -> None:
    if not value:
        raise FixtureOutcomeError


def _text(value: object, pattern: str) -> str:
    _need(type(value) is str and re.fullmatch(pattern, value))
    return cast("str", value)


def _number(value: object, minimum: int, maximum: int) -> int:
    _need(type(value) is int and minimum <= value <= maximum)
    return cast("int", value)


@dataclass(frozen=True, slots=True)
class FixtureOutcomeScope:
    """Exact inert scope comparison data, never a current admission or helper."""

    plan_id: str
    plan_sha256: str
    attempt_id: str
    admission_sha256: str
    launch_sha256: str
    binding_index: int
    phase: str

    def __post_init__(self) -> None:
        _text(self.plan_id, r"[a-f0-9]{12}")
        _text(self.attempt_id, r"[a-f0-9]{32}")
        for digest in (self.plan_sha256, self.admission_sha256, self.launch_sha256):
            _text(digest, r"[a-f0-9]{64}")
        _number(self.binding_index, 0, 1)
        _need(type(self.phase) is str and self.phase in _PHASES)


@dataclass(frozen=True, slots=True)
class FixtureHelperOutcome:
    """Exact bounded claims from one child, never execution/resource custody.

    mounted_root_fd is only a candidate in that still-live child's FD table.
    A successful mount without a retained root descriptor remains representable
    and unavailable for capture. No PID, path, program or binding is selectable
    through this data; actual retained owners provide those independently.
    """

    plan_id: str
    plan_sha256: str
    attempt_id: str
    admission_sha256: str
    launch_sha256: str
    binding_index: int
    phase: str
    status: str
    errno: int | None
    mounted_root_fd: int | None

    @property
    def scope(self) -> FixtureOutcomeScope:
        return FixtureOutcomeScope(
            self.plan_id,
            self.plan_sha256,
            self.attempt_id,
            self.admission_sha256,
            self.launch_sha256,
            self.binding_index,
            self.phase,
        )

    def __post_init__(self) -> None:
        self.scope.__post_init__()
        _need(type(self.status) is str and self.status in _STATUSES)
        if self.status == "returned-error":
            _number(self.errno, 1, _MAX_ERRNO)
        else:
            _need(self.errno is None)
        if self.mounted_root_fd is not None:
            _number(self.mounted_root_fd, _MIN_FD, _MAX_FD)
            _need(self.phase in _MOUNT_PHASES and self.status == "returned-ok")

    @property
    def canonical_bytes(self) -> bytes:
        return _body(self)

    @property
    def digest(self) -> str:
        return hashlib.sha256(_DOMAIN + self.canonical_bytes).hexdigest()


def require_fixture_outcome_scope(
    outcome: FixtureHelperOutcome, expected: FixtureOutcomeScope
) -> None:
    """Exact data comparison only; actual owners must provide expected scope."""
    _need(type(outcome) is FixtureHelperOutcome and type(expected) is FixtureOutcomeScope)
    outcome.__post_init__()
    expected.__post_init__()
    _need(outcome.scope == expected)


def _scope_body(scope: FixtureOutcomeScope, kind: str) -> dict[str, object]:
    _need(type(scope) is FixtureOutcomeScope)
    scope.__post_init__()
    return {
        "schema_version": 1,
        "kind": kind,
        "plan_id": scope.plan_id,
        "plan_sha256": scope.plan_sha256,
        "attempt_id": scope.attempt_id,
        "admission_sha256": scope.admission_sha256,
        "launch_sha256": scope.launch_sha256,
        "binding_index": scope.binding_index,
        "phase": scope.phase,
    }


def _canonical(value: dict[str, object]) -> bytes:
    result = (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True) + "\n").encode("ascii")
    _need(0 < len(result) <= MAX_FIXTURE_OUTCOME_BYTES)
    return result


def _body(outcome: FixtureHelperOutcome) -> bytes:
    _need(type(outcome) is FixtureHelperOutcome)
    outcome.__post_init__()
    value = _scope_body(outcome.scope, _KIND)
    value.update(
        status=outcome.status, errno=outcome.errno, mounted_root_fd=outcome.mounted_root_fd
    )
    return _canonical(value)


def encode_fixture_helper_outcome(outcome: FixtureHelperOutcome) -> bytes:
    """One length-delimited canonical frame, never transport authentication."""
    body = _body(outcome)
    return _HEADER.pack(len(body)) + body


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _decode_frame(frame: bytes, fields: frozenset[str], kind: str) -> dict[str, object]:
    _need(type(frame) is bytes and _HEADER.size < len(frame) <= MAX_FIXTURE_OUTCOME_FRAME_BYTES)
    length = _HEADER.unpack(frame[: _HEADER.size])[0]
    body = frame[_HEADER.size :]
    _need(length == len(body) and 0 < length <= MAX_FIXTURE_OUTCOME_BYTES)
    value = json.loads(body, object_pairs_hook=_unique)
    _need(type(value) is dict and set(value) == fields)
    row = cast("dict[str, object]", value)
    _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
    _need(row["kind"] == kind)
    return row


def decode_fixture_helper_outcome(frame: bytes) -> FixtureHelperOutcome:
    """Refuse truncation, trailing frames, noncanonical JSON and coercions."""
    try:
        row = _decode_frame(frame, _FIELDS, _KIND)
        # Validate every runtime type before constructing the immutable data.
        outcome = FixtureHelperOutcome(
            plan_id=_text(row["plan_id"], r"[a-f0-9]{12}"),
            plan_sha256=_text(row["plan_sha256"], r"[a-f0-9]{64}"),
            attempt_id=_text(row["attempt_id"], r"[a-f0-9]{32}"),
            admission_sha256=_text(row["admission_sha256"], r"[a-f0-9]{64}"),
            launch_sha256=_text(row["launch_sha256"], r"[a-f0-9]{64}"),
            binding_index=_number(row["binding_index"], 0, 1),
            phase=cast("str", row["phase"]),
            status=cast("str", row["status"]),
            errno=cast("int | None", row["errno"]),
            mounted_root_fd=cast("int | None", row["mounted_root_fd"]),
        )
        _need(frame[_HEADER.size :] == outcome.canonical_bytes)
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise FixtureOutcomeError from None
    else:
        return outcome


@dataclass(frozen=True, slots=True)
class FixtureHelperPreparedAddress:
    """Child address claim to persist before release, never address approval."""

    scope: FixtureOutcomeScope
    prepared_ipv4: str

    def __post_init__(self) -> None:
        _need(type(self.scope) is FixtureOutcomeScope)
        self.scope.__post_init__()
        text = _text(self.prepared_ipv4, r"[0-9.]{7,15}")
        try:
            address = IPv4Address(text)
        except ValueError:
            raise FixtureOutcomeError from None
        _need(str(address) == text and int(address) != 0)

    @property
    def canonical_bytes(self) -> bytes:
        self.__post_init__()
        row = _scope_body(self.scope, _PREPARED_KIND)
        row["prepared_ipv4"] = self.prepared_ipv4
        return _canonical(row)

    @property
    def digest(self) -> str:
        return hashlib.sha256(
            b"hfcache-operator-fixture-helper-prepared-address-v1\0" + self.canonical_bytes
        ).hexdigest()


def encode_fixture_helper_prepared_address(prepared: FixtureHelperPreparedAddress) -> bytes:
    """A distinct frame, never ordinary launch1/R or permission to release."""
    _need(type(prepared) is FixtureHelperPreparedAddress)
    body = prepared.canonical_bytes
    return _HEADER.pack(len(body)) + body


def decode_fixture_helper_prepared_address(frame: bytes) -> FixtureHelperPreparedAddress:
    """Exact closed address/scope data; the parent must authenticate its source."""
    try:
        row = _decode_frame(frame, _PREPARED_FIELDS, _PREPARED_KIND)
        scope = FixtureOutcomeScope(
            plan_id=cast("str", row["plan_id"]),
            plan_sha256=cast("str", row["plan_sha256"]),
            attempt_id=cast("str", row["attempt_id"]),
            admission_sha256=cast("str", row["admission_sha256"]),
            launch_sha256=cast("str", row["launch_sha256"]),
            binding_index=cast("int", row["binding_index"]),
            phase=cast("str", row["phase"]),
        )
        prepared = FixtureHelperPreparedAddress(scope, cast("str", row["prepared_ipv4"]))
        _need(frame[_HEADER.size :] == prepared.canonical_bytes)
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise FixtureOutcomeError from None
    else:
        return prepared
