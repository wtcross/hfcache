"""Pre-Library operator-fixture provenance (INV-026, decisions180/181).

Python3.12 stdlib TCB. Plan data, actual fixture lease and actual process/effect
grant remain distinct. No frame, phase fact, deadline or history reconstructs a
current admission, complete Library inventory, effect, Ready or stopped custody.
"""

from __future__ import annotations

import fcntl

# Reuse only the existing Root-local metadata/encoding primitives, not its
# application bootstrap, message, admission or stopped-authority constructors.
# ruff: noqa: SLF001
import hashlib
import ipaddress
import os
import re
import secrets
import stat
import threading
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from hfcache.storage_provider_fixture_plan import _binding
from hfcache.storage_provider_journal import (
    _file_identity,
    _identity,
    _local,
    _pack,
    _process_start,
    _unpack,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_fixture_executor import ProtectedOperatorFixtureExecutor
    from hfcache.storage_provider_fixture_pipeline import ProtectedFixturePipeline
    from hfcache.storage_provider_fixture_plan import (
        OperatorFixtureLease,
        ProtectedOperatorFixturePlan,
    )

MAX_ATTEMPTS = 32
MAX_JOURNAL_BYTES = 16 * 1024 * 1024
MAX_ADMISSION_BYTES = 16 * 1024
MAX_EVENT_BYTES = 16 * 1024
MAX_EVENTS = 96
MAX_STEPS = 12
ATTEMPT_RESERVATION = MAX_ADMISSION_BYTES + MAX_EVENTS * MAX_EVENT_BYTES
MAX_FILES = MAX_ATTEMPTS * (MAX_EVENTS + 1) * 2
_FDINFO_BYTES = 8192
_CGROUP_BYTES = 512
_DIRECTORY_IDENTITY_FIELDS = 6
_PARENT_IDENTITY_FIELDS = 5
_PUBLISHED_LINKS = 2
_MODE = 0o600
_DIRECTORY_MODE = 0o700
_ID = r"[a-f0-9]{32}"
_PLAN_ID = r"[a-f0-9]{12}"
_SHA = r"[a-f0-9]{64}"
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_ADMISSION_NAME = re.compile(r"([a-f0-9]{32})\.admit\.json")
_EVENT_NAME = re.compile(r"([a-f0-9]{32})\.([0-9]{8})\.event\.json")


class FixtureJournalError(ValueError):
    """Fixed private refusal; never copy paths, frames or exception text."""


def _need(value: object) -> None:
    if not value:
        raise FixtureJournalError


def _text(value: object, pattern: str) -> str:
    _need(type(value) is str and re.fullmatch(pattern, value))
    return cast("str", value)


def _number(value: object, *, minimum: int = 1, maximum: int = 2**64 - 1) -> int:
    _need(type(value) is int and minimum <= value <= maximum)
    return cast("int", value)


def _object(value: object, fields: set[str]) -> dict[str, Any]:
    _need(type(value) is dict and set(value) == fields)
    return cast("dict[str, Any]", value)


def _path(value: object) -> str:
    text = _text(value, r"/[A-Za-z0-9_./-]{1,4094}")
    _need(str(Path(text)) == text and text != "/" and ".." not in Path(text).parts)
    return text


class FixturePhase(StrEnum):
    PLANNED = "planned"
    ATTACHED = "attached"
    PREPARED = "prepared"
    DISPATCHING = "dispatching"
    RETURNED = "returned"
    OBSERVED = "observed"
    FENCED = "fenced"
    RETAINED = "retained"
    TRANSFER = "transfer"


class FixtureAction(StrEnum):
    MOUNT = "mount"
    CREATE_CHILD = "create-child"
    INITIALIZE = "initialize"
    INSPECT = "inspect"
    VALIDATE = "validate"
    UNMOUNT = "unmount"
    TRANSFER = "transfer"


class FixtureRetentionReason(StrEnum):
    PRE_EFFECT_REFUSED = "pre-effect-refused"
    EFFECT_UNKNOWN = "effect-unknown"
    OUTPUT_UNKNOWN = "output-unknown"
    PROCESS_LIVE = "process-live"
    COHORT_LIVE = "cohort-live"
    MOUNTED = "mounted"
    CLOSE_UNKNOWN = "close-unknown"
    PLAN_CHANGED = "plan-changed"
    OWNER_CHANGED = "owner-changed"
    HANDOFF_UNKNOWN = "handoff-unknown"
    JOURNAL_UNKNOWN = "journal-unknown"


@dataclass(frozen=True, slots=True)
class FixtureProcessFacts:
    """Bounded observed kernel/source facts, never a process capability."""

    pid: int
    start_ticks: int
    cgroup: str
    source_sha256: str
    namespaces_sha256: str
    pin_fdinfo_sha256: str

    def __post_init__(self) -> None:
        _number(self.pid, minimum=2, maximum=2**31 - 1)
        _number(self.start_ticks)
        _path(self.cgroup)
        _need(len(self.cgroup) <= _CGROUP_BYTES)
        for value in (self.source_sha256, self.namespaces_sha256, self.pin_fdinfo_sha256):
            _text(value, _SHA)


@dataclass(frozen=True, slots=True)
class FixtureObservationFacts:
    """Fixed metadata/hash references; no raw body or successful-effect grant."""

    kind: str
    mount_id: int | None = None
    parent_id: int | None = None
    source_sha256: str | None = None
    root_sha256: str | None = None
    options_sha256: str | None = None
    endpoint: str | None = None
    filesystem_id: str | None = None
    root_inode: str | None = None
    archive_id: str | None = None
    sentinel_sha256: str | None = None
    identity_sha256: str | None = None
    semantics_sha256: str | None = None
    parent_identity: tuple[int, ...] | None = None
    child_identity: tuple[int, ...] | None = None

    def __post_init__(self) -> None:
        _need(self.kind in {"absent", "bound", "created", "initialized", "semantics", "refused"})
        for value in (self.mount_id, self.parent_id):
            if value is not None:
                _number(value)
        for value in (
            self.source_sha256,
            self.root_sha256,
            self.options_sha256,
            self.sentinel_sha256,
            self.identity_sha256,
            self.semantics_sha256,
        ):
            if value is not None:
                _text(value, _SHA)
        if self.endpoint is not None:
            _need(str(ipaddress.ip_address(self.endpoint)) == self.endpoint)
        if self.filesystem_id is not None:
            _text(self.filesystem_id, r"0x[a-f0-9]{1,16}")
            _need(
                int(self.filesystem_id, 16) > 0
                and hex(int(self.filesystem_id, 16)) == self.filesystem_id
            )
        if self.root_inode is not None:
            _text(self.root_inode, r"[1-9][0-9]{0,19}")
            _need(int(self.root_inode) < 2**64)
        if self.archive_id is not None:
            _text(self.archive_id, _UUID)
        for identity in (self.parent_identity, self.child_identity):
            if identity is not None:
                _observed_directory_identity(identity)
        _observation_shape(self)


def _observed_directory_identity(identity: tuple[int, ...]) -> None:
    _need(type(identity) is tuple and len(identity) == _DIRECTORY_IDENTITY_FIELDS)
    for number in identity:
        _number(number, minimum=0)
    _need(identity[1] > 0 and stat.S_ISDIR(identity[2]))
    _number(identity[3], minimum=0, maximum=2**32 - 2)
    _number(identity[4], minimum=0, maximum=2**32 - 2)


def _observation_shape(self: FixtureObservationFacts) -> None:
    if self.kind == "bound":
        _need(
            all(
                value is not None
                for value in (
                    self.mount_id,
                    self.parent_id,
                    self.source_sha256,
                    self.root_sha256,
                    self.options_sha256,
                    self.endpoint,
                    self.filesystem_id,
                    self.root_inode,
                )
            )
        )
    if self.kind == "created":
        _need(self.parent_identity is not None and self.child_identity is not None)
    if self.kind in {"initialized", "semantics"}:
        _need(self.archive_id is not None and self.sentinel_sha256 is not None)
    if self.kind == "semantics":
        _need(self.semantics_sha256 is not None)


@dataclass(frozen=True, slots=True)
class FixturePhaseFacts:
    """Closed phase data; FENCED and TRANSFER never release or reconcile work."""

    phase: FixturePhase
    action: FixtureAction
    step: int
    process: FixtureProcessFacts | None = None
    address: str | None = None
    return_value: int | None = None
    errno: int | None = None
    observation: FixtureObservationFacts | None = None
    evidence_sha256: str | None = None
    reason: FixtureRetentionReason | None = None

    def __post_init__(self) -> None:
        _need(type(self.phase) is FixturePhase and type(self.action) is FixtureAction)
        _number(self.step, maximum=MAX_STEPS)
        if self.process is not None:
            _need(type(self.process) is FixtureProcessFacts)
            self.process.__post_init__()
        if self.address is not None:
            address = ipaddress.IPv4Address(self.address)
            _need(str(address) == self.address and int(address) != 0)
        if self.return_value is not None:
            _number(self.return_value, minimum=-(2**31), maximum=2**31 - 1)
        if self.errno is not None:
            _number(self.errno, minimum=0, maximum=4095)
        if self.observation is not None:
            _need(type(self.observation) is FixtureObservationFacts)
            self.observation.__post_init__()
        if self.evidence_sha256 is not None:
            _text(self.evidence_sha256, _SHA)
        if self.reason is not None:
            _need(type(self.reason) is FixtureRetentionReason)
        _phase_shape(self)


def _phase_shape(facts: FixturePhaseFacts) -> None:
    process_phases = {
        FixturePhase.ATTACHED,
        FixturePhase.PREPARED,
        FixturePhase.DISPATCHING,
        FixturePhase.RETURNED,
        FixturePhase.FENCED,
        FixturePhase.TRANSFER,
    }
    _need((facts.process is not None) == (facts.phase in process_phases))
    _need((facts.return_value is not None) == (facts.phase is FixturePhase.RETURNED))
    _need((facts.errno is not None) == (facts.phase is FixturePhase.RETURNED))
    _need((facts.observation is not None) == (facts.phase is FixturePhase.OBSERVED))
    _need((facts.reason is not None) == (facts.phase is FixturePhase.RETAINED))
    if facts.phase in {FixturePhase.PREPARED, FixturePhase.DISPATCHING}:
        _need(facts.address is not None and facts.evidence_sha256 is not None)
    else:
        _need(facts.address is None)
    if facts.phase in {FixturePhase.FENCED, FixturePhase.TRANSFER, FixturePhase.RETAINED}:
        _need(facts.evidence_sha256 is not None)
    if facts.phase is FixturePhase.TRANSFER:
        _need(facts.action is FixtureAction.TRANSFER)


def _phase_document(facts: FixturePhaseFacts) -> dict[str, object]:
    _need(type(facts) is FixturePhaseFacts)
    facts.__post_init__()
    return cast("dict[str, object]", asdict(facts))


def _decode_phase(value: object) -> FixturePhaseFacts:
    row = _object(
        value,
        {
            "phase",
            "action",
            "step",
            "process",
            "address",
            "return_value",
            "errno",
            "observation",
            "evidence_sha256",
            "reason",
        },
    )
    process = row["process"]
    if process is not None:
        process = FixtureProcessFacts(
            **_object(
                process,
                {
                    "pid",
                    "start_ticks",
                    "cgroup",
                    "source_sha256",
                    "namespaces_sha256",
                    "pin_fdinfo_sha256",
                },
            )
        )
    observation = row["observation"]
    if observation is not None:
        observation = _object(
            observation,
            {
                "kind",
                "mount_id",
                "parent_id",
                "source_sha256",
                "root_sha256",
                "options_sha256",
                "endpoint",
                "filesystem_id",
                "root_inode",
                "archive_id",
                "sentinel_sha256",
                "identity_sha256",
                "semantics_sha256",
                "parent_identity",
                "child_identity",
            },
        )
        for name in ("parent_identity", "child_identity"):
            if observation[name] is not None:
                _need(type(observation[name]) is list)
                observation[name] = tuple(observation[name])
        observation = FixtureObservationFacts(**observation)
    return FixturePhaseFacts(
        FixturePhase(row["phase"]),
        FixtureAction(row["action"]),
        row["step"],
        process,
        row["address"],
        row["return_value"],
        row["errno"],
        observation,
        row["evidence_sha256"],
        None if row["reason"] is None else FixtureRetentionReason(row["reason"]),
    )


@dataclass(frozen=True, slots=True)
class FixtureAdmissionRecord:
    """Immutable historical data; never a current admission or lease."""

    body: bytes
    digest: str
    attempt_id: str
    plan_id: str
    plan_sha256: str
    binding_index: int
    child_name: str
    archive_id: str
    process_id: int
    process_start: int


@dataclass(frozen=True, slots=True)
class FixtureJournalEvent:
    attempt_id: str
    sequence: int
    previous_sha256: str
    digest: str
    facts: FixturePhaseFacts


@dataclass(frozen=True, slots=True)
class FixtureJournalHistory:
    """Bounded observations only; no terminal release or replay capability."""

    records: tuple[FixtureAdmissionRecord, ...]
    events: tuple[FixtureJournalEvent, ...]
    incomplete: tuple[str, ...]
    tainted: bool
    reserved_bytes: int


def decode_fixture_admission(raw: bytes) -> FixtureAdmissionRecord:
    """Decode the closed admission1 frame as data, without filesystem I/O."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_ADMISSION_BYTES)
        body, digest = _unpack(raw)
        row = _object(
            body,
            {
                "schema_version",
                "kind",
                "plan_id",
                "plan_sha256",
                "program_profile_sha256",
                "boot_id",
                "attempt_id",
                "binding_index",
                "binding",
                "target",
                "child_name",
                "archive_id",
                "owner",
                "lease",
                "event_limit",
                "event_bytes",
                "reservation_bytes",
            },
        )
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["kind"] == "operator-fixture-admission")
        plan_id, attempt = _text(row["plan_id"], _PLAN_ID), _text(row["attempt_id"], _ID)
        _text(row["plan_sha256"], _SHA)
        _text(row["program_profile_sha256"], _SHA)
        _text(row["boot_id"], _UUID)
        index = _number(row["binding_index"], minimum=0, maximum=1)
        _binding(row["binding"])  # Same pure closed binding grammar as the protected plan.
        _need(row["target"] == f"/run/hfcache-stage3-fixture-{plan_id}/managed/binding-{index}")
        child = _text(row["child_name"], r"\.hfcache-stage3-" + plan_id + "-" + _ID)
        archive = _text(row["archive_id"], _UUID)
        owner = _object(row["owner"], {"pid", "start_ticks"})
        pid = _number(owner["pid"], minimum=2, maximum=2**31 - 1)
        start = _number(owner["start_ticks"])
        lease = _object(
            row["lease"],
            {
                "device",
                "inode",
                "mode",
                "uid",
                "gid",
                "nlink",
                "descriptor",
                "fdinfo_sha256",
                "parent_identity",
            },
        )
        for name in ("device", "inode"):
            _number(lease[name])
        _need(type(lease["mode"]) is int and lease["mode"] == stat.S_IFREG | 0o600)
        _need(type(lease["nlink"]) is int and lease["nlink"] == 1)
        for name in ("uid", "gid"):
            _number(lease[name], maximum=2**32 - 2)
        _number(lease["descriptor"], minimum=3, maximum=1048575)
        _text(lease["fdinfo_sha256"], _SHA)
        identity = lease["parent_identity"]
        _need(type(identity) is list and len(identity) == _PARENT_IDENTITY_FIELDS)
        for number in identity:
            _number(number, minimum=0)
        _need(stat.S_ISDIR(identity[2]) and not identity[2] & 0o022 and identity[3] == 0)
        _need(row["event_limit"] == MAX_EVENTS and type(row["event_limit"]) is int)
        _need(row["event_bytes"] == MAX_EVENT_BYTES and type(row["event_bytes"]) is int)
        _need(
            row["reservation_bytes"] == ATTEMPT_RESERVATION
            and type(row["reservation_bytes"]) is int
        )
        return FixtureAdmissionRecord(
            raw, digest, attempt, plan_id, row["plan_sha256"], index, child, archive, pid, start
        )
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        raise FixtureJournalError from None


def encode_fixture_admission(value: dict[str, object]) -> bytes:
    """Encode data only; caller-supplied identifiers construct no live authority."""
    try:
        raw = _pack(value)
        decode_fixture_admission(raw)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        raise FixtureJournalError from None
    else:
        return raw


def decode_fixture_event(raw: bytes) -> FixtureJournalEvent:
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_EVENT_BYTES)
        body, digest = _unpack(raw)
        row = _object(
            body, {"schema_version", "kind", "attempt_id", "sequence", "previous_sha256", "facts"}
        )
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["kind"] == "operator-fixture-event")
        return FixtureJournalEvent(
            _text(row["attempt_id"], _ID),
            _number(row["sequence"], maximum=MAX_EVENTS),
            _text(row["previous_sha256"], _SHA),
            digest,
            _decode_phase(row["facts"]),
        )
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        raise FixtureJournalError from None


def encode_fixture_event(value: dict[str, object]) -> bytes:
    try:
        raw = _pack(value)
        decode_fixture_event(raw)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
        raise FixtureJournalError from None
    else:
        return raw


def _next(
    previous: FixturePhaseFacts | None, current: FixturePhaseFacts, *, prior_fenced: bool = False
) -> None:
    """Check data chronology only; even a legal chain grants no effect."""
    if previous is None:
        _need(current.phase is FixturePhase.PLANNED and current.step == 1)
        return
    if current.step == previous.step + 1:
        _need(prior_fenced)
        _need(current.phase in {FixturePhase.PLANNED, FixturePhase.TRANSFER})
        return
    _need(current.step == previous.step and current.action is previous.action)
    allowed = {
        FixturePhase.PLANNED: {FixturePhase.ATTACHED, FixturePhase.RETURNED, FixturePhase.RETAINED},
        FixturePhase.ATTACHED: {
            FixturePhase.PREPARED,
            FixturePhase.RETURNED,
            FixturePhase.FENCED,
            FixturePhase.RETAINED,
        },
        FixturePhase.PREPARED: {
            FixturePhase.DISPATCHING,
            FixturePhase.RETURNED,
            FixturePhase.FENCED,
            FixturePhase.RETAINED,
        },
        FixturePhase.DISPATCHING: {FixturePhase.RETURNED, FixturePhase.RETAINED},
        FixturePhase.RETURNED: {FixturePhase.OBSERVED, FixturePhase.FENCED, FixturePhase.RETAINED},
        FixturePhase.OBSERVED: {FixturePhase.RETURNED, FixturePhase.FENCED, FixturePhase.RETAINED},
        FixturePhase.FENCED: {FixturePhase.RETURNED, FixturePhase.OBSERVED, FixturePhase.RETAINED},
        FixturePhase.RETAINED: {
            FixturePhase.DISPATCHING,
            FixturePhase.RETURNED,
            FixturePhase.OBSERVED,
            FixturePhase.FENCED,
        },
        FixturePhase.TRANSFER: {FixturePhase.RETAINED},
    }
    _need(current.phase in allowed[previous.phase])
    if previous.process is not None and current.process is not None:
        _need(current.process == previous.process)


def _freeze_preparation(facts: FixturePhaseFacts, prepared: dict[int, tuple[str, str]]) -> None:
    if facts.phase in {FixturePhase.PREPARED, FixturePhase.DISPATCHING}:
        address, evidence = facts.address, facts.evidence_sha256
        _need(type(address) is str and type(evidence) is str)
        scope = cast("str", address), cast("str", evidence)
        if facts.phase is FixturePhase.PREPARED:
            _need(facts.step not in prepared)
            prepared[facts.step] = scope
        else:
            _need(prepared.get(facts.step) == scope)


class _FixtureJournalStore:
    """Private owned-UID filesystem tests; public constructor always uses Root."""

    def __init__(self, path: Path, *, owner_uid: int, max_attempts: int, max_bytes: int) -> None:
        _number(max_attempts, maximum=MAX_ATTEMPTS)
        _number(max_bytes, maximum=MAX_JOURNAL_BYTES)
        self.path, self.owner_uid = path, owner_uid
        self.max_attempts, self.max_bytes = max_attempts, max_bytes
        self._pid, self._start = _process_start()
        self._mutex = threading.RLock()
        self._tainted, self._closed = False, False
        self._owned: set[int] = set()
        self._snapshot_files: dict[str, tuple[str, int]] = {}
        self._uncertain: tuple[int, ...] = ()
        self._directory, self._ancestry = self._open_owned_directory()
        try:
            fcntl.flock(self._directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            self._closed = True
            self._close_once(self._directory)
            raise

    def _owner(self) -> None:
        # A live object's original PID cannot be reused without ending its process.
        # Refuse fork copies before a mutex or a fresh process-metadata open.
        _need(os.getpid() == self._pid)

    def _open_owned_directory(self) -> tuple[int, tuple[tuple[int, ...], ...]]:
        _need(not self._uncertain)
        path = self.path
        _need(path.is_absolute() and ".." not in path.parts)
        _local(path)
        opened: set[int] = set()
        descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        self._owned.add(descriptor)
        opened.add(descriptor)
        identities = []
        try:
            for component in (None, *path.parts[1:]):
                if component is not None:
                    child = os.open(
                        component,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                        dir_fd=descriptor,
                    )
                    self._owned.add(child)
                    opened.add(child)
                    previous, descriptor = descriptor, child
                    opened.remove(previous)
                    self._close_once(previous)
                info = os.fstat(descriptor)
                _need(info.st_uid in {0, self.owner_uid})
                _need(
                    not info.st_mode & 0o022 or (info.st_uid == 0 and info.st_mode & stat.S_ISVTX)
                )
                identities.append(_identity(info))
            _need(info.st_uid == self.owner_uid and stat.S_IMODE(info.st_mode) == _DIRECTORY_MODE)
            return descriptor, tuple(identities)
        except BaseException:
            self._tainted = True
            # Drain each remaining known FD once, preserving any uncertain
            # numbers and the original failure; never reopen to repair custody.
            for held in tuple(opened):
                opened.remove(held)
                try:
                    self._close_once(held)
                except BaseException:  # noqa: BLE001 - drain finite known FDs, preserve original
                    self._tainted = True
            raise

    def _close_once(self, descriptor: int) -> None:
        _need(descriptor in self._owned)
        self._owned.remove(descriptor)
        try:
            os.close(descriptor)
        except BaseException:
            self._tainted = True
            self._uncertain += (descriptor,)
            raise

    def close(self) -> None:
        """Close only this local journal; no lease/stop/mount/reconciliation claim."""
        self._owner()
        with self._mutex:
            if not self._closed:
                self._closed = True
                self._close_once(self._directory)

    def _directory_proof(self) -> None:
        descriptor, ancestry = self._open_owned_directory()
        try:
            _need(ancestry == self._ancestry)
            _need(_identity(os.fstat(self._directory)) == ancestry[-1])
        finally:
            self._close_once(descriptor)

    @contextmanager
    def guard(self, *, new_work: bool) -> Generator[None]:
        self._owner()  # Refuse fork copies before touching an inherited mutex.
        with self._mutex:
            _need(not self._closed and not self._uncertain)
            if new_work:
                _need(not self._tainted)
            _need(_process_start() == (self._pid, self._start))
            self._directory_proof()
            try:
                yield
            except (OSError, ValueError):
                self._tainted = True
                raise
            self._directory_proof()

    def _names(self) -> tuple[str, ...]:
        names, total = [], 0
        with os.scandir(self._directory) as entries:
            for entry in entries:
                _need(len(names) < MAX_FILES)
                info = entry.stat(follow_symlinks=False)
                total += info.st_size
                _need(total <= MAX_JOURNAL_BYTES)
                names.append(entry.name)
        return tuple(sorted(names))

    def _read(self, name: str, maximum: int) -> bytes:
        descriptor = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=self._directory
        )
        self._owned.add(descriptor)
        try:
            before = os.fstat(descriptor)
            _need(stat.S_ISREG(before.st_mode) and before.st_uid == self.owner_uid)
            _need(stat.S_IMODE(before.st_mode) == _MODE and 0 < before.st_size <= maximum)
            _need(before.st_nlink in {1, _PUBLISHED_LINKS})
            if before.st_nlink == _PUBLISHED_LINKS:
                pending = os.stat(name + ".pending", dir_fd=self._directory, follow_symlinks=False)
                _need(_file_identity(pending) == _file_identity(before))
            raw = bytearray()
            while len(raw) <= maximum:
                part = os.read(descriptor, min(65536, maximum + 1 - len(raw)))
                if not part:
                    break
                raw.extend(part)
            named = os.stat(name, dir_fd=self._directory, follow_symlinks=False)
            _need(
                _file_identity(before)
                == _file_identity(os.fstat(descriptor))
                == _file_identity(named)
            )
            _need(len(raw) == before.st_size)
            return bytes(raw)
        finally:
            self._close_once(descriptor)

    def _publish(self, name: str, raw: bytes) -> None:
        descriptor = -1
        try:
            descriptor = os.open(
                name + ".pending",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                _MODE,
                dir_fd=self._directory,
            )
            self._owned.add(descriptor)
            _need(stat.S_IMODE(os.fstat(descriptor).st_mode) == _MODE)
            remaining = memoryview(raw)
            while remaining:
                written = os.write(descriptor, remaining)
                _need(written > 0)
                remaining = remaining[written:]
            os.fsync(descriptor)
            os.link(
                name + ".pending",
                name,
                src_dir_fd=self._directory,
                dst_dir_fd=self._directory,
                follow_symlinks=False,
            )
            os.fsync(self._directory)
            created = _file_identity(os.fstat(descriptor))
            retiring, descriptor = descriptor, -1
            self._close_once(retiring)
            pending = os.stat(name + ".pending", dir_fd=self._directory, follow_symlinks=False)
            final = os.stat(name, dir_fd=self._directory, follow_symlinks=False)
            _need(_file_identity(pending) == _file_identity(final) == created)
            os.unlink(name + ".pending", dir_fd=self._directory)
            os.fsync(self._directory)
        except BaseException:
            self._tainted = True
            raise
        finally:
            if descriptor >= 0 and descriptor in self._owned:
                self._close_once(descriptor)

    def _inspect(self) -> FixtureJournalHistory:
        names = self._names()
        incomplete, records, events = [], [], []
        admissions: dict[str, FixtureAdmissionRecord] = {}
        event_names: dict[str, list[str]] = {}
        snapshot: dict[str, tuple[str, int]] = {}
        for name in names:
            if _ADMISSION_NAME.fullmatch(name):
                raw = self._read(name, MAX_ADMISSION_BYTES)
                record = decode_fixture_admission(raw)
                snapshot[name] = hashlib.sha256(raw).hexdigest(), len(raw)
                _need(name == record.attempt_id + ".admit.json")
                records.append(record)
                admissions[record.attempt_id] = record
            elif match := _EVENT_NAME.fullmatch(name):
                event_names.setdefault(match[1], []).append(name)
            else:
                incomplete.append(name)  # Unknown/pending artifacts remain untouched.
        _need(len(records) <= MAX_ATTEMPTS)
        for attempt, rows in sorted(event_names.items()):
            _need(attempt in admissions)
            previous = admissions[attempt].digest
            last = None
            seen: dict[int, set[FixturePhase]] = {}
            processes: dict[int, FixtureProcessFacts] = {}
            prepared: dict[int, tuple[str, str]] = {}
            for sequence, name in enumerate(rows, 1):
                _need(sequence <= MAX_EVENTS)
                raw = self._read(name, MAX_EVENT_BYTES)
                event = decode_fixture_event(raw)
                snapshot[name] = hashlib.sha256(raw).hexdigest(), len(raw)
                _need(name == f"{attempt}.{sequence:08d}.event.json")
                _need(
                    (event.attempt_id, event.sequence, event.previous_sha256)
                    == (attempt, sequence, previous)
                )
                _next(
                    last,
                    event.facts,
                    prior_fenced=last is not None
                    and FixturePhase.FENCED in seen.get(last.step, set()),
                )
                _freeze_preparation(event.facts, prepared)
                phases = seen.setdefault(event.facts.step, set())
                _need(event.facts.phase not in phases)
                phases.add(event.facts.phase)
                if event.facts.process is not None:
                    prior_process = processes.setdefault(event.facts.step, event.facts.process)
                    _need(prior_process == event.facts.process)
                previous, last = event.digest, event.facts
                events.append(event)
        if incomplete:
            self._tainted = True
        self._snapshot_files = snapshot
        return FixtureJournalHistory(
            tuple(records),
            tuple(events),
            tuple(incomplete),
            self._tainted,
            len(records) * ATTEMPT_RESERVATION,
        )

    def inspect(self) -> FixtureJournalHistory:
        with self.guard(new_work=False):
            return self._inspect()

    def admit(self, raw: bytes) -> FixtureAdmissionRecord:
        record = decode_fixture_admission(raw)
        with self.guard(new_work=True):
            history = self._inspect()
            # Raw data admission cannot clear old history. Only the separate
            # exact native completed-owner receiver can admit a later scope.
            _need(not history.incomplete and not history.records and not history.events)
            _need(self.max_attempts >= 1 and self.max_bytes >= ATTEMPT_RESERVATION)
            _need((record.process_id, record.process_start) == (self._pid, self._start))
            self._publish(record.attempt_id + ".admit.json", raw)
            return record

    def _admit_after_completed(
        self, raw: bytes, journal: ProtectedOperatorFixtureJournal, *, _key: object
    ) -> FixtureAdmissionRecord:
        _need(type(journal) is ProtectedOperatorFixtureJournal and journal._store is self)
        _need(_key is journal._token)
        record = decode_fixture_admission(raw)
        with self.guard(new_work=True):
            history = self._inspect()
            journal._completed_history(history, require_all=True)
            _need(len(history.records) < self.max_attempts)
            historical_bytes = sum(size for _, size in self._snapshot_files.values())
            _need(historical_bytes + ATTEMPT_RESERVATION <= self.max_bytes)
            _need((record.process_id, record.process_start) == (self._pid, self._start))
            _need(record.attempt_id not in {row.attempt_id for row in history.records})
            self._publish(record.attempt_id + ".admit.json", raw)
            return record

    def append(
        self, record: FixtureAdmissionRecord, facts: FixturePhaseFacts, *, expected_sequence: int
    ) -> FixtureJournalEvent:
        _need(type(record) is FixtureAdmissionRecord and type(facts) is FixturePhaseFacts)
        _number(expected_sequence, minimum=0, maximum=MAX_EVENTS - 1)
        with self.guard(new_work=False):
            _need(not self._tainted and not self._uncertain)
            history = self._inspect()
            _need(not history.incomplete and record in history.records)
            _need((record.process_id, record.process_start) == (self._pid, self._start))
            rows = tuple(row for row in history.events if row.attempt_id == record.attempt_id)
            _need(len(rows) == expected_sequence)
            _need(
                not any(
                    row.facts.step == facts.step and row.facts.phase is facts.phase for row in rows
                )
            )
            if facts.process is not None:
                _need(
                    all(
                        row.facts.process in {None, facts.process}
                        for row in rows
                        if row.facts.step == facts.step
                    )
                )
            prepared: dict[int, tuple[str, str]] = {}
            for row in rows:
                _freeze_preparation(row.facts, prepared)
            _freeze_preparation(facts, prepared)
            previous = rows[-1] if rows else None
            _next(
                None if previous is None else previous.facts,
                facts,
                prior_fenced=previous is not None
                and any(
                    row.facts.step == previous.facts.step and row.facts.phase is FixturePhase.FENCED
                    for row in rows
                ),
            )
            raw = encode_fixture_event(
                {
                    "schema_version": 1,
                    "kind": "operator-fixture-event",
                    "attempt_id": record.attempt_id,
                    "sequence": expected_sequence + 1,
                    "previous_sha256": record.digest if previous is None else previous.digest,
                    "facts": _phase_document(facts),
                }
            )
            # All field maxima are closed; event encoding was validated before
            # any effect can be dispatched by the future SDK.
            self._publish(f"{record.attempt_id}.{expected_sequence + 1:08d}.event.json", raw)
            return decode_fixture_event(raw)


class CompletedFixtureOwner:
    """Native same-journal closed-owner token, never a parsed-history permission."""

    def __init__(
        self,
        journal: ProtectedOperatorFixtureJournal,
        executor: ProtectedOperatorFixtureExecutor,
        admission: CurrentFixtureAdmission,
        events: tuple[FixtureJournalEvent, ...],
        *,
        _key: object,
    ) -> None:
        _need(type(journal) is ProtectedOperatorFixtureJournal and _key is journal._token)
        _need(journal._completing is executor and type(admission) is CurrentFixtureAdmission)
        _need(journal._admission is admission)
        self._journal, self._executor = journal, executor
        self._pid, self._start, self._token = journal._pid, journal._start, _key
        self._record = admission._record
        self._events = tuple(event.digest for event in events)
        self._files = tuple(
            (name, digest, size)
            for name, (digest, size) in sorted(journal._store._snapshot_files.items())
            if name.startswith(self._record.attempt_id + ".")
        )
        self._executor_key = executor._completion_key

    @property
    def record(self) -> FixtureAdmissionRecord:
        self.validate()
        return self._record

    def _registered(self) -> None:
        journal, executor = self._journal, self._executor
        _need(os.getpid() == self._pid == journal._pid)
        _need(self._start == journal._start and self._token is journal._token)
        _need(journal._completed.get(self._record.attempt_id) is self)
        _need(executor._completion_key is self._executor_key and executor._closed)
        _need(
            executor.journal is journal
            and executor.plan is journal.plan
            and executor.lease is journal.lease
        )
        _need(
            self._record.plan_id == journal.plan.approval.plan_id
            and self._record.plan_sha256 == journal.plan.digest
        )

    def validate(self) -> None:
        # Stable old record/token, deliberately independent of current admission.
        _need(os.getpid() == self._pid)
        journal = self._journal
        journal._owner()
        with journal._mutex:
            self._registered()

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        _need(os.getpid() == self._pid)
        journal = self._journal
        journal._owner()
        with journal._mutex:
            self._registered()
            yield


class CurrentFixtureAdmission:
    """Current constructor-only provenance; no effect/stopped/release capability."""

    def __init__(
        self,
        journal: ProtectedOperatorFixtureJournal,
        record: FixtureAdmissionRecord,
        *,
        _key: object,
    ) -> None:
        _need(type(journal) is ProtectedOperatorFixtureJournal and _key is journal._token)
        _need(type(record) is FixtureAdmissionRecord and journal._admission is None)
        self._journal, self._record, self._token = journal, record, _key
        self._pid, self._start = _process_start()

    @property
    def plan(self) -> ProtectedOperatorFixturePlan:
        self._owner()
        return self._journal.plan

    @property
    def lease(self) -> OperatorFixtureLease:
        self._owner()
        return self._journal.lease

    @property
    def record(self) -> FixtureAdmissionRecord:
        self._owner()
        return self._record

    def _owner(self) -> None:
        _need(os.getpid() == self._pid)
        _need(self._journal._admission is self and self._token is self._journal._token)

    def validate(self) -> None:
        """Current plan/lease/local admission only; never permission to dispatch."""
        self._owner()
        self._journal.require_current(self)

    def validate_retained(self) -> None:
        """Retained original lease/admission, never a new-work/effect permission."""
        self._owner()
        self._journal.require_retained(self)


class ProtectedOperatorFixtureJournal:
    """Root-local provenance bound to a distinct actual pre-Library fixture lease.

    The caller owns the complete lease lifetime through SDK fences, mount absence
    or actual transfer. This class never closes that lease or reconciles history.
    """

    def __init__(self, plan: ProtectedOperatorFixturePlan, lease: OperatorFixtureLease) -> None:
        _need(os.getresuid() == (0, 0, 0))
        from hfcache.storage_provider_fixture_plan import (  # noqa: PLC0415 - exact role only
            OperatorFixtureLease,
            ProtectedOperatorFixturePlan,
        )

        _need(type(plan) is ProtectedOperatorFixturePlan and type(lease) is OperatorFixtureLease)
        _need(lease.plan is plan)
        plan.validate()
        lease.validate()
        self.plan, self.lease = plan, lease
        self._pid, self._start = _process_start()
        self._token, self._mutex = object(), threading.RLock()
        self._admission: CurrentFixtureAdmission | None = None
        self._fixture_pipeline: ProtectedFixturePipeline | None = None
        self._completed: dict[str, CompletedFixtureOwner] = {}
        self._bound_owner: (
            tuple[ProtectedOperatorFixtureExecutor, CurrentFixtureAdmission, object] | None
        ) = None
        self._completing: ProtectedOperatorFixtureExecutor | None = None
        limits = plan.approval.limits
        self._store = _FixtureJournalStore(
            plan.journal_directory,
            owner_uid=0,
            max_attempts=limits.max_attempts,
            max_bytes=limits.max_custody_bytes,
        )
        try:
            plan.validate()
            lease.validate()
        except BaseException:
            self._store.close()
            raise

    def _owner(self) -> None:
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))

    @contextmanager
    def _current_guard(self) -> Generator[None]:
        self._owner()
        with self._mutex:
            _need(not self._store._closed and not self._store._uncertain)
            _need(_process_start() == (self._pid, self._start))
            with self.lease.commit_guard():
                yield

    def _body(self, binding_index: int) -> dict[str, object]:
        approval = self.plan.approval
        target = self.plan.mountpoint(binding_index)
        binding = approval.bindings[binding_index]
        with self.lease.borrow_descriptor(plan=self.plan) as descriptor:
            info = os.fstat(descriptor)
            lock_identity = (
                info.st_dev,
                info.st_ino,
                info.st_mode,
                info.st_uid,
                info.st_gid,
                info.st_nlink,
            )
            _need(lock_identity == self.plan.proof.lock_identity)
            with Path(f"/proc/self/fdinfo/{descriptor}").open("rb") as stream:
                fdinfo = stream.read(_FDINFO_BYTES + 1)
            _need(0 < len(fdinfo) <= _FDINFO_BYTES)
            lease_facts = {
                "device": info.st_dev,
                "inode": info.st_ino,
                "mode": info.st_mode,
                "uid": info.st_uid,
                "gid": info.st_gid,
                "nlink": info.st_nlink,
                "descriptor": descriptor,
                "fdinfo_sha256": hashlib.sha256(fdinfo).hexdigest(),
                "parent_identity": list(self.plan.proof.custody_ancestry[-1]),
            }
        return {
            "schema_version": 1,
            "kind": "operator-fixture-admission",
            "plan_id": approval.plan_id,
            "plan_sha256": self.plan.digest,
            "program_profile_sha256": approval.program_profile_sha256,
            "boot_id": approval.boot_id,
            "attempt_id": secrets.token_hex(16),
            "binding_index": binding_index,
            "binding": {
                "server": binding.server,
                "export": binding.export,
                "mount_options": list(binding.mount_options),
                "capacity_domain": binding.capacity_domain,
                "capacity_policy_version": binding.capacity_policy_version,
            },
            "target": str(target),
            "child_name": ".hfcache-stage3-" + approval.plan_id + "-" + secrets.token_hex(16),
            "archive_id": str(uuid.uuid4()),
            "owner": {"pid": self._pid, "start_ticks": self._start},
            "lease": lease_facts,
            "event_limit": MAX_EVENTS,
            "event_bytes": MAX_EVENT_BYTES,
            "reservation_bytes": ATTEMPT_RESERVATION,
        }

    def admit(self, binding_index: int) -> CurrentFixtureAdmission:
        """Persist future ownership/name/UUID before any creation or effect."""
        self._owner()
        with self._current_guard():
            self.plan.mountpoint(binding_index)  # Exact int/index proof even for cached admission.
            previous = self._admission
            if previous is not None and previous._record.attempt_id not in self._completed:
                _need(previous.record.binding_index == binding_index)
                self.require_current(previous)
                return previous
            raw = encode_fixture_admission(self._body(binding_index))
            if previous is None:
                _need(not self._completed)
                record = self._store.admit(raw)
            else:
                record = self._store._admit_after_completed(raw, self, _key=self._token)
            self.plan.validate()
            self.lease.validate()
            self._admission = None
            admission = CurrentFixtureAdmission(self, record, _key=self._token)
            self._admission = admission
            self._bound_owner = None
            return admission

    def _same(self, admission: CurrentFixtureAdmission) -> FixtureAdmissionRecord:
        self._owner()
        _need(type(admission) is CurrentFixtureAdmission and admission is self._admission)
        admission._owner()
        record = admission.record
        _need((record.process_id, record.process_start) == (self._pid, self._start))
        _need(
            record.plan_id == self.plan.approval.plan_id and record.plan_sha256 == self.plan.digest
        )
        return record

    def require_current(self, admission: CurrentFixtureAdmission) -> None:
        """Fresh selected local prerequisites; no process/backend dispatch grant."""
        self._owner()
        with self._current_guard():
            record = self._same(admission)
            _need(record.attempt_id not in self._completed)
            history = self._store.inspect()
            self._completed_history(history, require_all=False)
            _need(not history.tainted and not history.incomplete and record in history.records)
            self.plan.validate()
            self.lease.validate()

    def require_retained(self, admission: CurrentFixtureAdmission) -> None:
        """Permit stop/observation metadata without blessing changed-plan work."""
        self._owner()
        with self._mutex, self.lease.retained_metadata_guard():
            record = self._same(admission)
            # Current constructor provenance and the actual retained lease permit
            # stop metadata even if a journal file subsequently became unsafe.
            # No named-file observation or new-work permission is supplied.
            _need(decode_fixture_admission(record.body) == record)

    def append(
        self,
        admission: CurrentFixtureAdmission,
        facts: FixturePhaseFacts,
        *,
        expected_sequence: int,
    ) -> FixtureJournalEvent:
        self._owner()
        _need(type(facts) is FixturePhaseFacts)
        new_work = facts.phase in {
            FixturePhase.PLANNED,
            FixturePhase.ATTACHED,
            FixturePhase.PREPARED,
            FixturePhase.DISPATCHING,
        }
        guard = self._current_guard if new_work else self.lease.retained_metadata_guard
        with self._mutex, guard():
            record = self._same(admission)
            _need(record.attempt_id not in self._completed)
            if new_work:
                self.require_current(admission)
            return self._store.append(record, facts, expected_sequence=expected_sequence)

    def _completed_history(self, history: FixtureJournalHistory, *, require_all: bool) -> None:
        _need(not history.tainted and not history.incomplete)
        records = {row.attempt_id: row for row in history.records}
        _need(set(self._completed) <= records.keys())
        if require_all:
            _need(set(self._completed) == records.keys() and bool(records))
        for attempt, owner in self._completed.items():
            _need(type(owner) is CompletedFixtureOwner and owner._journal is self)
            owner._registered()
            _need(records[attempt] == owner._record)
            events = tuple(row.digest for row in history.events if row.attempt_id == attempt)
            _need(events == owner._events)
            files = tuple(
                (name, digest, size)
                for name, (digest, size) in sorted(self._store._snapshot_files.items())
                if name.startswith(attempt + ".")
            )
            _need(files == owner._files)

    def _reserved_file_count(self, history: FixtureJournalHistory) -> int:
        """Native completed historical files plus full current future-file reserve."""
        self._owner()
        with self._mutex:
            self._completed_history(history, require_all=False)
            closed = set(self._completed)
            actual = sum(name.split(".", 1)[0] in closed for name in self._store._snapshot_files)
            pending = sum(row.attempt_id not in closed for row in history.records)
            return actual + pending * (MAX_EVENTS + 1)

    def _register_owner(
        self,
        executor: ProtectedOperatorFixtureExecutor,
        admission: CurrentFixtureAdmission,
        *,
        _key: object,
    ) -> None:
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - exact private SDK
            OperatorFixtureExecution,
            ProtectedOperatorFixtureExecutor,
        )

        self._owner()
        _need(
            type(executor) is ProtectedOperatorFixtureExecutor and _key is executor._completion_key
        )
        _need(
            executor.journal is self and executor.plan is self.plan and executor.lease is self.lease
        )
        _need(os.getpid() == executor._pid and not executor._closed)
        with executor._mutex, self._current_guard():
            self.require_current(admission)
            current = executor._current
            _need(type(current) is OperatorFixtureExecution and current in executor._executions)
            if current is None:
                raise FixtureJournalError
            _need(current.admission is admission and current._executor is executor)
            _need(not current._effect_attempted and not current._owned and current._process is None)
            if self._bound_owner is None:
                self._bound_owner = executor, admission, _key
            else:
                _need(self._bound_owner == (executor, admission, _key))

    def _complete_owner(
        self, executor: ProtectedOperatorFixtureExecutor, *, _key: object
    ) -> CompletedFixtureOwner:
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - actual final owner
            ProtectedOperatorFixtureExecutor,
        )

        self._owner()
        _need(
            type(executor) is ProtectedOperatorFixtureExecutor and _key is executor._completion_key
        )
        with executor._mutex, self._mutex:
            _need(
                not self._store._closed and not self._store._uncertain and not self._store._tainted
            )
            bound = self._bound_owner
            _need(bound is not None and bound[0] is executor and bound[2] is _key)
            if bound is None:
                raise FixtureJournalError
            admission = bound[1]
            existing = self._completed.get(admission._record.attempt_id)
            if existing is not None:
                existing._registered()
                _need(existing._executor is executor)
                return existing
            _need(admission is self._admission and len(self._completed) < MAX_ATTEMPTS)
            _need(self._completing is None)
            with executor._completion_guard(self, _key=_key):
                self._same(admission)
                history = self._store.inspect()
                self._completed_history(history, require_all=False)
                _need(
                    {row.attempt_id for row in history.records}
                    == set(self._completed) | {admission._record.attempt_id}
                )
                _need(admission._record in history.records)
                events = tuple(
                    row for row in history.events if row.attempt_id == admission._record.attempt_id
                )
                self._completing = executor
                try:
                    owner = CompletedFixtureOwner(
                        self, executor, admission, events, _key=self._token
                    )
                finally:
                    self._completing = None
            self._completed[admission._record.attempt_id] = owner
            return owner

    def inspect(self) -> FixtureJournalHistory:
        """Observe pinned Root-local metadata even if plan/lease ceased admitting.

        This intentionally claims no healthy lease, current plan or SDK custody.
        A poisoned/expired fixture lease cannot be reconstructed from this data.
        """
        self._owner()
        with self._mutex:
            history = self._store.inspect()
            if history.tainted or history.incomplete:
                return history  # Read-only history never grants completed-owner credit.
            try:
                self._completed_history(history, require_all=False)
            except FixtureJournalError:
                self._store._tainted = True
                return replace(history, tainted=True)
            closed = set(self._completed)
            actual = sum(
                size
                for name, (_, size) in self._store._snapshot_files.items()
                if name.split(".", 1)[0] in closed
            )
            pending = sum(row.attempt_id not in closed for row in history.records)
            return replace(history, reserved_bytes=actual + pending * ATTEMPT_RESERVATION)

    def close(self) -> None:
        self._owner()
        self._store.close()  # The caller's actual fixture OFD lease remains owned.
