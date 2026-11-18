"""Distinct native recovery of a qualified pre-Popen fixture failure (ADR181).

Python3.12 stdlib Root component. Parsed history supplies no old admission,
resource/fence/SDK completion or SQL authority. Actual same-OFD transfer,
exclusive recovery lock, freezer and protected kernel identities are retained.
No generic host operation, ordinary mount/init or caller PID/FD/path API exists.
"""

# Concrete protected owners share tracked private descriptors, never wire grants.
# Fixed ABI/schema sizes are literal checks; kernel proc calls deliberately use
# fd-relative/stat APIs and bounded directory enumeration (never Path iterators).
# ruff: noqa: SLF001, S108, PLR2004, PTH115, PTH116, PTH208
from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import json
import os
import re
import select
import stat
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, cast

from hfcache.storage_mounts import (
    MAX_MOUNTINFO_BYTES,
    MountRecord,
    parse_mountinfo,
    verify_nfs_mount,
)
from hfcache.storage_provider_fixture_executor import (
    FixtureHelperFenceRecord,
    decode_fixture_helper_fence,
)
from hfcache.storage_provider_fixture_journal import (
    FixtureAdmissionRecord,
    FixtureJournalEvent,
    FixturePhase,
    decode_fixture_admission,
    decode_fixture_event,
)
from hfcache.storage_provider_fixture_mounted import decode_fixture_mounted_fdinfo
from hfcache.storage_provider_fixture_outcome import (
    FixtureHelperOutcome,
    FixtureOutcomeScope,
    decode_fixture_helper_outcome,
    decode_fixture_helper_prepared_address,
)
from hfcache.storage_provider_fixture_plan import (
    OperatorFixtureApproval,
    decode_operator_fixture_plan,
)
from hfcache.storage_provider_fixture_recovery_stage import (
    decode_recovery_outcome,
    decode_recovery_prepared,
)
from hfcache.storage_provider_fixture_resource import (
    decode_fixture_resource_capture,
    decode_fixture_resource_drain,
)
from hfcache.storage_provider_fixture_stage import decode_fixture_launch
from hfcache.storage_provider_fixture_target import _lineage, _record_value
from hfcache.storage_provider_nfs4_syscall import (
    _ancestry as _library_ancestry,
)
from hfcache.storage_provider_nfs4_syscall import (
    _hash as _library_hash,
)
from hfcache.storage_provider_nfs4_syscall import (
    _library_file,
    _library_path,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from hfcache.storage_provider_fixture_initial_transition_native import (
        InitialCaptureContinuation,
        ProtectedInitialCaptureExclusion,
    )
    from hfcache.storage_provider_fixture_recovery_cgroup import FixtureRecoveryFence
    from hfcache.storage_provider_fixture_recovery_executor import (
        FixtureRecoveryDispatch,
        FixtureRecoveryExecution,
    )

MAX_RECOVERY_APPROVAL_BYTES = 16384
MAX_RECOVERY_EVENTS = 32
MAX_RECOVERY_EVENT_BYTES = 16384
MAX_RECOVERY_FDS = 256
MAX_RECOVERY_GROUPS = 16
MAX_RECOVERY_HELPERS = 2
_MAX_READ = 2 * 1024 * 1024
_MAX_PROC = 1024 * 1024
_MAX_DEPTH = 32
_LOCAL = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_KERNEL = _LOCAL | {"proc", "sysfs", "cgroup2"}
_NAMESPACES = ("cgroup", "ipc", "mnt", "net", "pid", "user", "uts")
_FIELDS = frozenset(
    {
        "schema_version",
        "kind",
        "plan_id",
        "recovery_id",
        "plan_sha256",
        "capture_sha256",
        "attempt_id",
        "admission_sha256",
        "old_pid",
        "old_start_ticks",
        "program_sha256",
        "libc_sha256",
    }
)
_O_PATH_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
_IO_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
# Fixed Linux x86_64 fdinfo includes this implicit bit although os.O_LARGEFILE
# is zero. It changes no access rights and is the only normalized flag.
_KERNEL_LARGEFILE = 0o100000
_DOMAIN = b"hfcache-fixture-recovery-ledger-v1\0"
_OLD_SOURCE_ORDER = (
    "authority_guard",
    "storage_mounts",
    "storage_provider_protocol",
    "storage_provider_bootstrap",
    "storage_provider_cgroup",
    "storage_provider_helper_cgroup",
    "storage_provider_helper_filter",
    "storage_provider_nfs4_arguments",
    "storage_provider_nfs4_syscall",
    "storage_provider_fixture_plan",
    "storage_provider_journal",
    "storage_provider_fixture_journal",
    "storage_provider_fixture_outcome",
    "storage_provider_helper_stage",
    "storage_provider_fixture_cgroup",
    "storage_provider_program",
    "storage_provider_fixture_program",
    "storage_provider_helper_target",
    "storage_provider_fixture_target",
    "storage_provider_fixture_stage",
    "storage_provider_fixture_mounted",
    "storage_provider_fixture_manifest",
    "storage_provider_fixture_executor",
    "storage_provider_fixture_resource",
)


class FixtureRecoveryError(ValueError):
    """Fixed refusal; retain the actual partial owner even before allocation."""

    def __init__(self, retained: object | None = None) -> None:
        self.retained = retained
        super().__init__("operator-fixture-recovery-unverified")


def _need(value: object) -> None:
    if not value:
        raise FixtureRecoveryError


def _canonical(value: object) -> bytes:
    return (
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        + "\n"
    ).encode()


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _load(raw: bytes, maximum: int) -> dict[str, Any]:
    _need(type(raw) is bytes and 0 < len(raw) <= maximum)
    row = json.loads(raw, object_pairs_hook=_unique)
    _need(type(row) is dict)
    return cast("dict[str, Any]", row)


def _sha(value: object) -> str:
    _need(type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value))
    return cast("str", value)


def _number(value: object, minimum: int = 1) -> int:
    _need(type(value) is int and minimum <= value < 2**63)
    return cast("int", value)


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return (*_identity(info), info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _root() -> None:
    _need(os.getresuid() == os.getresgid() == (0, 0, 0))


@dataclass(frozen=True, slots=True)
class _FdMetadata:
    flags: int
    mount_id: int
    inode: int


def _fd_metadata(raw: bytes) -> _FdMetadata:
    """Bounded native fdinfo metadata, not the O_PATH-only root handoff codec."""
    _need(type(raw) is bytes and 0 < len(raw) <= 16384)
    values: dict[bytes, bytes] = {}
    extras = {
        b"lock",
        b"Pid",
        b"NSpid",
        b"eventfd-count",
        b"eventfd-id",
        b"eventfd-semaphore",
        b"tfd",
    }
    for line in raw.splitlines():
        key, separator, value = line.partition(b":")
        _need(separator and (key not in values or key == b"tfd"))
        _need(key in {b"pos", b"flags", b"mnt_id", b"ino"} | extras)
        values[key] = value.strip()
    _need({b"pos", b"flags", b"mnt_id", b"ino"} <= set(values))
    for key in (b"pos", b"mnt_id", b"ino"):
        _need(re.fullmatch(rb"[0-9]{1,20}", values[key]) and int(values[key]) < 2**64)
    _need(re.fullmatch(rb"[0-7]{1,12}", values[b"flags"]) and int(values[b"flags"], 8) < 2**32)
    return _FdMetadata(int(values[b"flags"], 8), int(values[b"mnt_id"]), int(values[b"ino"]))


@dataclass(frozen=True, slots=True)
class RecoveryApprovalData:
    plan_id: str
    recovery_id: str
    plan_sha256: str
    capture_sha256: str
    attempt_id: str
    admission_sha256: str
    old_pid: int
    old_start_ticks: int
    program_sha256: str
    libc_sha256: str


def decode_recovery_approval(raw: bytes) -> RecoveryApprovalData:
    """Closed approval data only, never a freeze/transfer/effect permission."""
    try:
        row = _load(raw, MAX_RECOVERY_APPROVAL_BYTES)
        _need(set(row) == _FIELDS and _canonical(row) == raw)
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["kind"] == "operator-fixture-recovery-approval")
        _need(type(row["plan_id"]) is str and re.fullmatch(r"[a-f0-9]{12}", row["plan_id"]))
        for name in ("recovery_id", "attempt_id"):
            _need(type(row[name]) is str and re.fullmatch(r"[a-f0-9]{32}", row[name]))
        return RecoveryApprovalData(
            row["plan_id"],
            row["recovery_id"],
            _sha(row["plan_sha256"]),
            _sha(row["capture_sha256"]),
            row["attempt_id"],
            _sha(row["admission_sha256"]),
            _number(row["old_pid"], 2),
            _number(row["old_start_ticks"]),
            _sha(row["program_sha256"]),
            _sha(row["libc_sha256"]),
        )
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError):
        raise FixtureRecoveryError from None


@dataclass(frozen=True, slots=True)
class RecoveryScope:
    old_scope: FixtureOutcomeScope
    recovery_id: str


@dataclass(frozen=True, slots=True)
class RecoveryExecutionScope:
    old_scope: FixtureOutcomeScope
    recovery_id: str
    execution_id: str
    cleanup_number: int


@dataclass(frozen=True, slots=True)
class RecoveryParentLoan:
    descriptor: int
    path: Path
    identity: tuple[int, ...]
    ancestry: tuple[tuple[int, ...], ...]


@dataclass(frozen=True, slots=True)
class RecoveryUnmountLoan:
    original_pin_fd: int
    recovery_pin_fd: int
    underlay_fd: int
    old_owner_pidfd: int
    supervisor_pidfd: int
    inputs_directory_fd: int
    scope: RecoveryExecutionScope
    old_owner_json: bytes
    supervisor_json: bytes
    mount: MountRecord
    prepared_ipv4: str
    underlay_facts_json: bytes


@dataclass(frozen=True, slots=True)
class RecoveryEventRecord:
    canonical_bytes: bytes
    digest: str
    sequence: int
    phase: str
    scope: RecoveryScope
    facts_json: bytes


_FACT_KEYS = {
    "captured": {"inventory_sha256"},
    "abandoned-removed": {"identity"},
    "reserved": {"scope"},
    "prepared": {
        "scope",
        "prepared_sha256",
        "prepared_frame_hex",
        "process",
        "cohort",
        "cohort_identity",
        "parent_identity",
        "program_sha256",
        "launch_sha256",
    },
    "dispatching": {
        "scope",
        "prepared_sha256",
        "prepared_frame_hex",
        "process",
        "cohort",
        "cohort_identity",
        "parent_identity",
        "program_sha256",
        "launch_sha256",
    },
    "returned": {
        "scope",
        "outcome_sha256",
        "outcome_frame_hex",
        "process",
        "cohort",
        "cohort_identity",
        "parent_identity",
        "program_sha256",
        "launch_sha256",
    },
    "fenced": {
        "scope",
        "returncode",
        "cohort",
        "cohort_identity",
        "parent_identity",
        "ready_eof",
        "result_eof",
        "process",
        "program_sha256",
        "launch_sha256",
        "prepared_frame_hex",
        "outcome_frame_hex",
    },
    "bound": {"scope", "mountinfo_sha256"},
    "absent": {"scope", "mountinfo_sha256", "known_mount_id", "device", "inventory_sha256"},
    "old-stop-requested": {"old_owner"},
    "old-fenced": {
        "old_owner",
        "parent_identity",
        "broker_identity",
        "parent_state",
        "broker_state",
        "absence_sha256",
    },
    "release-authorized": {"absence_sha256", "old_fence_sha256"},
}


def _core(value: object) -> None:
    _need(type(value) is list and len(value) == 5)
    row = cast("list[object]", value)
    for number in row:
        _number(number, 0)
    _need(stat.S_ISDIR(cast("int", row[2])) and not cast("int", row[2]) & 0o022 and row[3] == 0)


def _old_scope(value: object) -> FixtureOutcomeScope:
    _need(
        type(value) is dict
        and set(cast("dict[str, object]", value))
        == {
            "plan_id",
            "plan_sha256",
            "attempt_id",
            "admission_sha256",
            "launch_sha256",
            "binding_index",
            "phase",
        }
    )
    scope = FixtureOutcomeScope(**cast("dict[str, Any]", value))
    _need(scope.phase == "mount-export" and scope.binding_index == 0)
    return scope


def decode_recovery_event(raw: bytes) -> RecoveryEventRecord:  # noqa: PLR0912, PLR0915 - closed phase grammar
    """Closed immutable ledger facts; never a live freeze/fence/release token."""
    try:
        row = _load(raw, MAX_RECOVERY_EVENT_BYTES)
        _need(
            set(row)
            == {
                "schema_version",
                "kind",
                "recovery_id",
                "approval_sha256",
                "old_scope",
                "sequence",
                "previous_sha256",
                "phase",
                "facts",
            }
        )
        _need(
            _canonical(row) == raw
            and type(row["schema_version"]) is int
            and row["schema_version"] == 1
        )
        _need(row["kind"] == "operator-fixture-recovery-event")
        _need(type(row["recovery_id"]) is str and re.fullmatch(r"[a-f0-9]{32}", row["recovery_id"]))
        _sha(row["approval_sha256"])
        _sha(row["previous_sha256"])
        sequence = _number(row["sequence"])
        _need(sequence <= MAX_RECOVERY_EVENTS)
        old = _old_scope(row["old_scope"])
        phase, facts = row["phase"], row["facts"]
        _need(
            type(phase) is str
            and phase in _FACT_KEYS
            and type(facts) is dict
            and set(facts) == _FACT_KEYS[phase]
        )
        if "scope" in facts:
            scope = facts["scope"]
            _need(
                type(scope) is dict
                and set(scope) == {"old_scope", "recovery_id", "execution_id", "cleanup_number"}
            )
            _need(
                _old_scope(scope["old_scope"]) == old and scope["recovery_id"] == row["recovery_id"]
            )
            _need(
                type(scope["execution_id"]) is str
                and re.fullmatch(r"[a-f0-9]{32}", scope["execution_id"])
            )
            _need(type(scope["cleanup_number"]) is int and scope["cleanup_number"] in {2, 3})
        for key, value in facts.items():
            if key.endswith("_sha256"):
                _need(value is not None or key == "outcome_sha256")
                if value is not None:
                    _sha(value)
            elif key in {"identity", "cohort_identity", "parent_identity", "broker_identity"}:
                _core(value)
            elif key == "returncode":
                _need(type(value) is int and -(2**31) <= value < 2**31)
            elif key in {"ready_eof", "result_eof"}:
                _need(type(value) is bool and value is True)
            elif key in {"old_owner", "process"}:
                _need(type(value) is dict and set(value) == {"pid", "start_ticks"})
                _number(value["pid"], 2)
                _number(value["start_ticks"])
            elif key in {"parent_state", "broker_state"}:
                _need(value in {"empty", "removed"})
            elif key.endswith("_frame_hex"):
                _need(value is not None or phase == "fenced")
                if value is not None:
                    _need(
                        type(value) is str
                        and 8 < len(value) <= 4104
                        and re.fullmatch(r"[a-f0-9]+", value)
                        and len(value) % 2 == 0
                    )
                    frame = bytes.fromhex(value)
                    decoded = (
                        decode_recovery_prepared(frame)
                        if key == "prepared_frame_hex"
                        else decode_recovery_outcome(frame)
                    )
                    _need(
                        decoded["scope"] == facts["scope"]
                        and decoded["launch_sha256"] == facts["launch_sha256"]
                    )
                    digest_key = (
                        "prepared_sha256" if key == "prepared_frame_hex" else "outcome_sha256"
                    )
                    if phase != "fenced":
                        _need(hashlib.sha256(frame).hexdigest() == facts[digest_key])
            elif key == "known_mount_id":
                _number(value)
            elif key == "device":
                _need(type(value) is list and len(value) == 2)
                for number in value:
                    _number(number, 0)
            elif key == "cohort":
                scope = facts["scope"]
                _need(
                    value
                    == (
                        f"/system.slice/hfcache-storage-provider-test-{old.plan_id}.service/"
                        f"recovery-{row['recovery_id']}-{scope['execution_id']}"
                    )
                )
        return RecoveryEventRecord(
            raw,
            hashlib.sha256(_DOMAIN + raw).hexdigest(),
            sequence,
            phase,
            RecoveryScope(old, row["recovery_id"]),
            _canonical(facts),
        )
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError):
        raise FixtureRecoveryError from None


def encode_recovery_event(value: dict[str, object]) -> bytes:
    raw = _canonical(value)
    decode_recovery_event(raw)
    return raw


def encode_recovery_approval(value: dict[str, object]) -> bytes:
    raw = _canonical(value)
    decode_recovery_approval(raw)
    return raw


class _Descriptors:
    def __init__(self) -> None:
        self._pid = os.getpid()
        self._mutex = threading.RLock()
        self._owned: dict[int, tuple[int, ...] | None] = {}
        self._uncertain: tuple[int, ...] = ()
        self._opaque = self._failed = self._closed = False

    def _pid_only(self) -> None:
        _need(os.getpid() == self._pid)

    def _healthy(self, *, metadata_for: int | None = None) -> None:
        self._pid_only()
        _need(not self._failed and not self._closed and not self._opaque and not self._uncertain)
        _need(all(value is not None or fd == metadata_for for fd, value in self._owned.items()))
        _need(metadata_for is None or self._owned.get(metadata_for, ()) is None)

    def _allocate(
        self,
        function: Callable[..., int],
        *args: object,
        _metadata_for: int | None = None,
        **kwargs: object,
    ) -> int:
        self._healthy(metadata_for=_metadata_for)
        _need(len(self._owned) + len(self._uncertain) < MAX_RECOVERY_FDS)
        try:
            descriptor = function(*args, **kwargs)
        except BaseException:  # noqa: BLE001 - native ambiguity retains the actual owner
            parent = kwargs.get("dir_fd")
            if type(parent) is int and parent in self._owned:
                self._lose(parent)
            self._opaque = self._failed = True
            raise FixtureRecoveryError(self) from None
        _need(type(descriptor) is int and descriptor >= 0)
        if descriptor in self._owned or descriptor in self._uncertain:
            self._failed = self._opaque = True
            raise FixtureRecoveryError(self)
        self._owned[descriptor] = None  # BEFORE first metadata, including pidfd_getfd.
        return descriptor

    def _lose(self, descriptor: int) -> None:
        self._owned.pop(descriptor, None)
        if descriptor not in self._uncertain:
            self._uncertain += (descriptor,)
        self._failed = True

    def _known(self, descriptor: int) -> os.stat_result:
        self._pid_only()
        _need(descriptor in self._owned)
        try:
            info = os.fstat(descriptor)
            self._owned[descriptor] = (
                _identity(info) if stat.S_ISDIR(info.st_mode) else _stamp(info)
            )
        except BaseException:  # noqa: BLE001 - first identity ambiguity is never numeric-close permission
            self._lose(descriptor)
            raise FixtureRecoveryError(self) from None
        else:
            return info

    def _inspect(self, descriptor: int) -> os.stat_result:
        self._pid_only()
        expected = self._owned.get(descriptor)
        if expected is None:
            self._lose(descriptor)
            raise FixtureRecoveryError(self)
        try:
            info = os.fstat(descriptor)
            _need(_stamp(info)[: len(expected)] == expected)
        except BaseException:  # noqa: BLE001 - same-inode replacement after metadata loss stays quarantined
            self._lose(descriptor)
            raise FixtureRecoveryError(self) from None
        else:
            return info

    def _matches(self, descriptor: int) -> None:
        self._inspect(descriptor)

    def _retire(self, descriptors: tuple[int, ...]) -> None:
        self._pid_only()
        failed = False
        for descriptor in descriptors:
            if descriptor not in self._owned:
                self._failed = failed = True
                continue
            expected = self._owned.pop(descriptor)
            if expected is None:
                self._uncertain += (descriptor,)
                self._failed = failed = True
                continue
            try:
                _need(_stamp(os.fstat(descriptor))[: len(expected)] == expected)
                os.close(descriptor)
            except BaseException:  # noqa: BLE001 - finite known siblings drain once
                self._uncertain += (descriptor,)
                self._failed = failed = True
        if failed:
            raise FixtureRecoveryError(self)

    def _pread_known(
        self,
        descriptor: int,
        maximum: int,
        *,
        metadata_for: int | None = None,
        _removed_generation: bool = False,
    ) -> bytes:
        self._healthy(metadata_for=metadata_for)
        self._matches(descriptor)
        raw = bytearray()
        try:
            while len(raw) <= maximum:
                part = os.pread(descriptor, min(65536, maximum + 1 - len(raw)), len(raw))
                if not part:
                    break
                raw.extend(part)
        except BaseException as error:
            self._matches(descriptor)
            # Only the fixed terminal kernel-generation observer classifies
            # exact still-owned ENODEV. It never means descriptor identity loss.
            if _removed_generation and isinstance(error, OSError) and error.errno == errno.ENODEV:
                self._matches(descriptor)
                raise
            self._lose(descriptor)
            raise FixtureRecoveryError(self) from None
        _need(len(raw) <= maximum)
        self._matches(descriptor)
        return bytes(raw)

    def _read_proc(
        self, path: Path, maximum: int = _MAX_PROC, *, metadata_for: int | None = None
    ) -> bytes:
        _need(metadata_for is None or path == Path(f"/proc/self/fdinfo/{metadata_for}"))
        descriptor = self._allocate(
            os.open,
            path,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            _metadata_for=metadata_for,
        )
        try:
            self._known(descriptor)  # Fixed host-qualified proc/cgroup metadata only.
            raw = bytearray()
            while len(raw) <= maximum:
                try:
                    part = os.read(descriptor, min(65536, maximum + 1 - len(raw)))
                except BaseException:  # noqa: BLE001 - no metadata/close retry after read ownership ambiguity
                    self._lose(descriptor)
                    raise FixtureRecoveryError(self) from None
                if not part:
                    break
                raw.extend(part)
            _need(len(raw) <= maximum)
            self._matches(descriptor)
            return bytes(raw)
        except BaseException:  # noqa: BLE001 - even interrupted proc reads retain known ownership
            self._failed = True
            raise FixtureRecoveryError(self) from None
        finally:
            if descriptor in self._owned:
                self._retire((descriptor,))

    def _fdinfo(self, descriptor: int, *, process: int | None = None) -> bytes:
        return self._read_proc(
            Path(f"/proc/{'self' if process is None else process}/fdinfo/{descriptor}"),
            16384,
            metadata_for=descriptor
            if process is None and self._owned.get(descriptor, ()) is None
            else None,
        )

    def _tables(self) -> tuple[bytes, tuple[MountRecord, ...]]:
        host = self._read_proc(Path("/proc/1/mountinfo"), MAX_MOUNTINFO_BYTES)
        own = self._read_proc(Path("/proc/self/mountinfo"), MAX_MOUNTINFO_BYTES)
        _need(host == own and host)
        return host, parse_mountinfo(host)

    def _list(self, path: Path | int) -> tuple[str, ...]:
        self._healthy()
        listing = -1
        try:
            if type(path) is int:
                self._matches(path)
                original = _fd_metadata(self._fdinfo(path))
                listing = self._allocate(
                    os.open,
                    ".",
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                    dir_fd=path,
                )
                actual = _fd_metadata(self._fdinfo(listing))
                _need(actual.mount_id == original.mount_id and actual.inode == original.inode)
                self._known(listing)
                _need(_identity(self._inspect(listing)) == _identity(self._inspect(path)))
            names = tuple(os.listdir(listing if listing >= 0 else path))
            _need(len(names) <= MAX_RECOVERY_FDS)
            return tuple(sorted(names))
        except BaseException:  # noqa: BLE001 - native ambiguity retains the actual owner
            if listing >= 0:
                self._lose(listing)
            self._opaque = self._failed = True
            raise FixtureRecoveryError(self) from None
        finally:
            if listing in self._owned:
                self._retire((listing,))

    def _local_mount(
        self, rows: tuple[MountRecord, ...], path: Path, *, kernel: bool = False
    ) -> MountRecord:
        point = PurePosixPath(path)
        ancestors = [row for row in rows if point.is_relative_to(row.mount_point)]
        _need(ancestors and len({row.mount_point for row in ancestors}) == len(ancestors))
        allowed = _KERNEL if kernel else _LOCAL
        _need(all(row.filesystem_type in allowed for row in ancestors))
        visible = max(ancestors, key=lambda row: len(row.mount_point.parts))
        by_id = {row.mount_id: row for row in rows}
        current = visible
        seen = set()
        while True:
            _need(current.mount_id not in seen and current in ancestors)
            seen.add(current.mount_id)
            if current.parent_id not in by_id:
                break
            current = by_id[current.parent_id]
        _need(
            current.mount_point == PurePosixPath("/")
            and seen == {row.mount_id for row in ancestors}
        )
        return visible

    def _open_path(
        self,
        path: Path,
        *,
        directory: bool = False,
        writable: bool = False,
        kernel: bool = False,
        write_only: bool = False,
    ) -> tuple[int, tuple[tuple[int, ...], ...]]:
        self._healthy()
        _need(path.is_absolute() and len(path.parts) <= _MAX_DEPTH and ".." not in path.parts)
        _, rows = self._tables()
        held = []
        ancestry = []
        current = Path("/")
        descriptor = self._allocate(
            os.open, current, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        held.append(descriptor)
        try:
            for index, component in enumerate((None, *path.parts[1:])):
                if component is not None:
                    current /= component
                    last = index == len(path.parts) - 1
                    flags = (
                        (os.O_PATH | os.O_DIRECTORY)
                        if (not last or directory)
                        else (os.O_WRONLY if write_only else os.O_RDWR if writable else os.O_RDONLY)
                        | os.O_NONBLOCK
                    )
                    descriptor = self._allocate(
                        os.open, component, flags | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=descriptor
                    )
                    held.append(descriptor)
                mount = self._local_mount(rows, current, kernel=kernel)
                facts = _fd_metadata(self._fdinfo(descriptor))
                _need(facts.mount_id == mount.mount_id)  # BEFORE any raced remote getattr.
                info = self._known(descriptor)
                _need(info.st_uid == 0)
                _need(
                    not info.st_mode & 0o022
                    or (
                        current == Path("/var/tmp")
                        and stat.S_ISDIR(info.st_mode)
                        and info.st_mode & stat.S_ISVTX
                    )
                )
                _need(
                    stat.S_ISDIR(info.st_mode)
                    if (component is None or current != path or directory)
                    else stat.S_ISREG(info.st_mode)
                )
                ancestry.append(_identity(info))
            _need(self._tables()[1] == rows)
            self._retire(tuple(held[:-1]))
            return descriptor, tuple(ancestry)
        except BaseException:
            # Pending first identities quarantine; finite known siblings close once.
            self._retire(tuple(fd for fd in held if fd in self._owned))
            raise

    def _open_io_directory(self, path: Path) -> tuple[int, tuple[tuple[int, ...], ...]]:
        """Actual fsync-capable local OFD derived from the qualified O_PATH FD."""
        self._healthy()
        parent, ancestry = self._open_path(path, directory=True)
        descriptor = -1
        try:
            original = _fd_metadata(self._fdinfo(parent))
            descriptor = self._allocate(os.open, ".", _IO_DIRECTORY_FLAGS, dir_fd=parent)
            actual = _fd_metadata(self._fdinfo(descriptor))  # BEFORE any new directory getattr.
            _need(
                actual.mount_id == original.mount_id
                and actual.inode == original.inode
                and actual.flags & ~_KERNEL_LARGEFILE == _IO_DIRECTORY_FLAGS
            )
            info = self._known(descriptor)
            _need(_identity(info) == _identity(self._inspect(parent)))
            self._retire((parent,))
        except BaseException:  # noqa: BLE001 - native ambiguity retains the actual owner
            self._failed = True
            self._retire(tuple(fd for fd in (descriptor, parent) if fd in self._owned))
            raise FixtureRecoveryError(self) from None
        else:
            return descriptor, ancestry

    def _read_local(self, path: Path, maximum: int, *, mode: int = 0o400) -> bytes:
        descriptor, _ = self._open_path(path)
        try:
            info = self._inspect(descriptor)
            _need(info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == mode)
            _need(0 < info.st_size <= maximum)
            raw = self._pread_known(descriptor, maximum)
            _need(
                len(raw) == info.st_size
                and _stamp(self._inspect(descriptor)) == self._owned[descriptor]
            )
            return raw
        finally:
            self._retire((descriptor,))


class ProtectedFixtureRecoveryApproval(_Descriptors):
    """Root-local fixed recovery approval capture, not a live recovery owner."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self._path = path
        try:
            _root()
            body = self._read_local(path, MAX_RECOVERY_APPROVAL_BYTES)
            self.data = decode_recovery_approval(body)
            self.body, self.digest = body, hashlib.sha256(body).hexdigest()
            self.base = Path("/var/tmp") / ("hfcache-stage3-fixture-" + self.data.plan_id)
            self.directory = self.base / "recovery" / self.data.recovery_id
            _need(path == self.directory / "approval.json")
            self.recovery_lock_path = self.base / "recovery.lock"
            self.old_plan_path = self.base / "plan.json"
            self.old_plan_digest = self.data.plan_sha256
            self.program_path = self.directory / "program.json"
            self.program_digest = self.data.program_sha256
            descriptor, ancestry = self._open_path(path)
            try:
                info = self._inspect(descriptor)
                _need(info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o400)
                self.file_identity = _stamp(info)
                self.ancestry = ancestry
                _need(self._pread_known(descriptor, MAX_RECOVERY_APPROVAL_BYTES) == self.body)
            finally:
                self._retire((descriptor,))
            self.validate()
        except BaseException:  # noqa: BLE001 - native ambiguity retains the actual owner
            self._failed = True
            raise FixtureRecoveryError(self) from None

    @property
    def path(self) -> Path:
        self._pid_only()
        return self._path

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        self._pid_only()
        with self._mutex:
            self._healthy()
            yield
            self._healthy()

    def validate(self) -> None:
        self._healthy()
        _root()
        _need(decode_recovery_approval(self.body) == self.data)
        descriptor, ancestry = self._open_path(self._path)
        try:
            _need(
                _stamp(self._inspect(descriptor)) == self.file_identity
                and ancestry == self.ancestry
            )
            _need(self._pread_known(descriptor, MAX_RECOVERY_APPROVAL_BYTES) == self.body)
        finally:
            self._retire((descriptor,))
        _need(
            hashlib.sha256(self._read_local(self.old_plan_path, 16384)).hexdigest()
            == self.old_plan_digest
        )
        _need(
            hashlib.sha256(self._read_local(self.program_path, 16384)).hexdigest()
            == self.program_digest
        )


@dataclass(frozen=True, slots=True)
class _Original:
    approval: OperatorFixtureApproval
    admission: FixtureAdmissionRecord
    scope: FixtureOutcomeScope
    binding_index: int
    cleanup_id: str
    mount: MountRecord
    prepared_ipv4: str
    facts_json: bytes
    parent_identity: tuple[int, ...]
    raw_hashes: tuple[tuple[str, str], ...]


def _mount(value: dict[str, Any]) -> MountRecord:
    return MountRecord(
        value["mount_id"],
        value["parent_id"],
        tuple(value["device"]),
        PurePosixPath(value["root"]),
        PurePosixPath(value["mount_point"]),
        value["filesystem_type"],
        value["source"],
        tuple(value["options"]),
        tuple(value["super_options"]),
        tuple(value["optional_fields"]),
    )


def _require_original_fence_evidence(
    event: FixtureJournalEvent, fence: FixtureHelperFenceRecord
) -> None:
    """Match existing SDK-native evidence; historical bytes grant no custody."""
    _need(event.facts.phase is FixturePhase.FENCED and event.facts.evidence_sha256 == fence.digest)


def _require_original_outcome_evidence(
    event: FixtureJournalEvent, outcome: FixtureHelperOutcome
) -> None:
    """Match existing SDK-native returned evidence; no history grants custody."""
    _need(
        event.facts.phase is FixturePhase.RETURNED and event.facts.evidence_sha256 == outcome.digest
    )


class ProtectedFixtureRecoveryOwner(_Descriptors):
    """Actual retained kernel transfer/frozen-old-owner authority, never replay."""

    def __init__(self, approval: ProtectedFixtureRecoveryApproval) -> None:
        super().__init__()
        self.approval = approval
        self._token = object()
        self._original_pin = self._recovery_pin = self._underlay = -1
        self._old_pidfd = self._supervisor_pidfd = -1
        self._host_mountinfo = self._self_mountinfo = -1
        self._freeze_state = -1
        self._abandoned = -1
        self._abandoned_removed = False
        self._loan_execution = None
        self._parent = self._broker = self._freeze = self._old_kill = -1
        self._frozen = False
        self._library: ctypes.CDLL | None = None
        self._executions: list[FixtureRecoveryExecution] = []
        self._active: FixtureRecoveryExecution | None = None
        self._loaned = False
        self._events = 0
        self._previous: str = "0" * 64
        self._absence: RecoveryAbsence | None = None
        self._fences: dict[str, FixtureRecoveryFence] = {}
        self._pending_absence: bytes | None = None
        self._old_stopping = False
        self._old_dead = False
        self._old_fence: RecoveryControllerFence | None = None
        self._ledger = self._inputs = self._system_slice = -1
        self._parent_procs = self._parent_threads = self._parent_events = -1
        self._release_raw: bytes | None = None
        self._pending_old_fence: bytes | None = None
        self._transition_exclusion: ProtectedInitialCaptureExclusion | None = None
        self._initial_continuation: InitialCaptureContinuation | None = None

    @classmethod
    def capture(cls, approval: ProtectedFixtureRecoveryApproval) -> ProtectedFixtureRecoveryOwner:
        _need(type(approval) is ProtectedFixtureRecoveryApproval)
        owner = cls(approval)  # Retained exception owner exists BEFORE any native allocation.
        try:
            owner._capture()
        except BaseException:  # noqa: BLE001 - failed underlay identity is retained, never repaired
            owner._failed = True
            raise FixtureRecoveryError(owner) from None
        return owner

    @classmethod
    def capture_after_initial_transition(
        cls, continuation: InitialCaptureContinuation
    ) -> ProtectedFixtureRecoveryOwner:
        from hfcache.storage_provider_fixture_initial_transition_native import (  # noqa: PLC0415 - exact native cycle, never a history factory
            InitialCaptureContinuation,
        )

        _need(
            cls is ProtectedFixtureRecoveryOwner
            and type(continuation) is InitialCaptureContinuation
        )
        continuation._pid_only()
        owner = cls(continuation._transition.approval.recovery)
        owner._initial_continuation = continuation
        with owner._mutex, continuation._transition._mutex:
            try:
                continuation._begin_capture(owner)
                owner._capture()
                continuation._finish_capture(owner)
            except BaseException:  # noqa: BLE001 - exact actual new owner retains the native chain
                owner._failed = True
                if continuation._owner is owner:
                    continuation._transition._failed = True
                raise FixtureRecoveryError(owner) from None
        return owner

    def _host(self) -> None:
        _root()
        _need(self._list(Path("/proc/self/task")) == (str(self._pid),))
        _need(os.readlink("/proc/self/root") == os.readlink("/proc/1/root") == "/")
        for name in _NAMESPACES:
            one = os.stat(f"/proc/1/ns/{name}")
            own = os.stat(f"/proc/self/ns/{name}")
            _need((one.st_dev, one.st_ino) == (own.st_dev, own.st_ino))

    def _birth(self, pid: int) -> int:
        raw = self._read_proc(Path(f"/proc/{pid}/stat"), 8192)
        _need(raw.startswith(f"{pid} (".encode()))
        words = raw.rpartition(b") ")[2].split()
        _need(len(words) >= 20 and words[19].isdigit())
        return int(words[19])

    def _live(self, descriptor: int) -> None:
        _need(descriptor >= 0 and descriptor in self._owned)
        poller = select.poll()
        poller.register(descriptor, select.POLLIN | select.POLLHUP | select.POLLERR)
        _need(not poller.poll(0))

    def _open_control(self, path: Path, *, writable: bool = False) -> int:
        descriptor, _ = self._open_path(path, write_only=writable, kernel=True)
        self._owned[descriptor] = _identity(self._inspect(descriptor))
        return descriptor

    def _read_control(self, descriptor: int) -> bytes:
        return self._pread_known(descriptor, 65536)

    def _read_original(self) -> _Original:  # noqa: PLR0915 - one exact predecessor shape
        approval, data = self.approval, self.approval.data
        plan_raw = self._read_local(approval.old_plan_path, 16384)
        _need(hashlib.sha256(plan_raw).hexdigest() == data.plan_sha256)
        plan = decode_operator_fixture_plan(plan_raw)
        _need(plan.plan_id == data.plan_id)
        _need(
            self._read_proc(Path("/proc/sys/kernel/random/boot_id"), 64).decode().strip()
            == plan.boot_id
        )
        capture_raw = self._read_local(approval.base / "capture.json", 65536)
        _need(hashlib.sha256(capture_raw).hexdigest() == data.capture_sha256)
        capture = _load(capture_raw, 65536)
        _need(
            capture["plan_id"] == data.plan_id
            and capture["unit"] == f"hfcache-storage-provider-test-{data.plan_id}.service"
        )
        source_hashes = []
        _need(
            type(capture["sources"]) is dict and tuple(capture["load_order"]) == _OLD_SOURCE_ORDER
        )
        _need(len(capture["sources"]) == 25)
        _need(
            set(capture["sources"]) == set(capture["load_order"]) | {"runner"}
            and len(capture["load_order"]) == 24
        )
        for name, item in sorted(capture["sources"].items()):
            _need(type(name) is str and re.fullmatch(r"[a-z0-9_]+", name))
            path = (
                approval.base / "runner.py"
                if name == "runner"
                else approval.base / "tcb" / (name + ".py")
            )
            raw = self._read_local(path, _MAX_READ)
            _need(len(raw) == item["bytes"] and hashlib.sha256(raw).hexdigest() == item["sha256"])
            source_hashes.append((str(path), hashlib.sha256(raw).hexdigest()))
        profile_raw = self._read_local(approval.base / "program.json", 16384)
        _need(hashlib.sha256(profile_raw).hexdigest() == plan.program_profile_sha256)
        prefix = data.attempt_id
        directory, _ = self._open_path(approval.base / "journal", directory=True)
        try:
            names = self._list(directory)
        finally:
            self._retire((directory,))
        expected = (
            prefix + ".admit.json",
            *(f"{prefix}.{number:08d}.event.json" for number in range(1, 8)),
        )
        _need(set(names) == set(expected))
        admission_raw = self._read_local(
            approval.base / "journal" / (prefix + ".admit.json"), 16384, mode=0o600
        )
        admission = decode_fixture_admission(admission_raw)
        _need(admission.digest == data.admission_sha256)
        _need(
            (admission.process_id, admission.process_start) == (data.old_pid, data.old_start_ticks)
        )
        body = _load(admission_raw, 16384)["body"]
        _need(body["plan_id"] == plan.plan_id and body["plan_sha256"] == data.plan_sha256)
        _need(
            body["binding_index"] == 0
            and body["binding"] == json.loads(_canonical(asdict(plan.bindings[0])))
        )
        _need(
            admission.binding_index == 0
            and body["program_profile_sha256"] == plan.program_profile_sha256
        )
        phases = (
            FixturePhase.PLANNED,
            FixturePhase.ATTACHED,
            FixturePhase.PREPARED,
            FixturePhase.DISPATCHING,
            FixturePhase.RETURNED,
            FixturePhase.FENCED,
            FixturePhase.PLANNED,
        )
        previous = admission.digest
        events = []
        for number, phase in enumerate(phases, 1):
            raw = self._read_local(
                approval.base / "journal" / f"{prefix}.{number:08d}.event.json", 16384, mode=0o600
            )
            event = decode_fixture_event(raw)
            _need(
                event.attempt_id == prefix
                and event.sequence == number
                and event.previous_sha256 == previous
            )
            _need(event.facts.phase is phase and event.facts.step == (1 if number <= 6 else 2))
            _need(event.facts.action.value == ("mount" if number <= 6 else "unmount"))
            _need((event.facts.process is None) == (number in {1, 7}))
            previous = event.digest
            events.append(event)
        _need(events[4].facts.return_value == 0 and events[4].facts.errno == 0)
        directory, _ = self._open_path(approval.base / "inputs", directory=True)
        try:
            inputs = self._list(directory)
        finally:
            self._retire((directory,))
        mount_names = {
            prefix + ".mount-export." + role
            for role in ("launch", "prepared", "outcome", "capture", "fence", "drain")
        }
        cleanup = [
            name
            for name in inputs
            if re.fullmatch(prefix + r"\.unmount-export\.[a-f0-9]{32}\.launch", name)
        ]
        _need(len(cleanup) == 1 and set(inputs) == mount_names | set(cleanup))
        records = {
            name: self._read_local(approval.base / "inputs" / name, 262144) for name in inputs
        }
        mounted = decode_fixture_resource_capture(records[prefix + ".mount-export.capture"])
        drained = decode_fixture_resource_drain(records[prefix + ".mount-export.drain"])
        fenced = decode_fixture_helper_fence(records[prefix + ".mount-export.fence"])
        launch = decode_fixture_launch(records[prefix + ".mount-export.launch"])
        cleanup_launch = decode_fixture_launch(records[cleanup[0]])
        _need(mounted.scope == drained.scope == fenced.scope)
        _need(
            mounted.scope.admission_sha256 == admission.digest
            and mounted.scope.plan_sha256 == data.plan_sha256
        )
        _need(mounted.scope.phase == "mount-export" and mounted.scope.binding_index == 0)
        _need(
            hashlib.sha256(records[prefix + ".mount-export.launch"]).hexdigest()
            == mounted.scope.launch_sha256
        )
        _need(
            _load(drained.body, 8192)["capture_sha256"] == mounted.digest and fenced.returncode == 0
        )
        _require_original_fence_evidence(events[5], fenced)
        _need(all(event.facts.process == events[1].facts.process for event in events[1:6]))
        _need(
            events[1].facts.process is not None and events[1].facts.process.pid == fenced.process_id
        )
        _need(
            launch["admission_json"].encode() == admission_raw
            and cleanup_launch["admission_json"].encode() == admission_raw
        )
        _need(cleanup_launch["schema_version"] == 2 and cleanup_launch["phase"] == "unmount-export")
        _need(cleanup_launch["unmount"]["capture_sha256"] == mounted.digest)
        _need(cleanup_launch["unmount"]["scope"] == asdict(mounted.scope))
        parsed = _load(mounted.body, 8192)
        prepared_frame = records[prefix + ".mount-export.prepared"]
        outcome_frame = records[prefix + ".mount-export.outcome"]
        prepared = decode_fixture_helper_prepared_address(prepared_frame)
        outcome = decode_fixture_helper_outcome(outcome_frame)
        _need(prepared.scope == outcome.scope == mounted.scope)
        _need(
            prepared.digest == parsed["prepared_sha256"]
            and prepared.prepared_ipv4 == parsed["prepared_ipv4"]
        )
        _need(
            outcome.digest == parsed["outcome_sha256"]
            and outcome.status == "returned-ok"
            and outcome.mounted_root_fd is not None
        )
        _need(
            events[2].facts.evidence_sha256
            == events[3].facts.evidence_sha256
            == hashlib.sha256(prepared_frame).hexdigest()
        )
        _require_original_outcome_evidence(events[4], outcome)
        _need(parsed["process"] == {"pid": fenced.process_id, "start_ticks": fenced.start_ticks})
        mount = _mount(parsed["mount"])
        _need(cleanup_launch["unmount"]["mount"] == parsed["mount"])
        _need(cleanup_launch["target"]["facts"] == launch["target"]["facts"])
        _need(cleanup_launch["target"]["facts"]["target"]["mount_id"] != mounted.mount_id)
        cleanup_id = cleanup[0].split(".")[2]
        _need(cleanup_launch["unmount"]["execution_id"] == cleanup_id)
        return _Original(
            plan,
            admission,
            mounted.scope,
            0,
            cleanup_id,
            mount,
            parsed["prepared_ipv4"],
            _canonical(cleanup_launch["target"]["facts"]),
            fenced.parent_identity,
            tuple(source_hashes),
        )

    def _prepare_library(self) -> None:
        # Fixed OS dependency only. Capture/qualify before load and retain it.
        self._local_mount(self._tables()[1], Path("/usr/lib64/libc.so.6"))
        ancestry = _library_ancestry()
        path, link_identity = _library_path()
        descriptor, _ = self._open_path(path)
        info = self._inspect(descriptor)
        _library_file(info)
        _need(_library_hash(descriptor, info.st_size) == self.approval.data.libc_sha256)
        library = ctypes.CDLL(
            f"/proc/self/fd/{descriptor}", use_errno=True, mode=os.RTLD_NOW | os.RTLD_LOCAL
        )
        library.pidfd_getfd.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        library.pidfd_getfd.restype = ctypes.c_int
        _need(_library_ancestry() == ancestry and _library_path() == (path, link_identity))
        _need(_stamp(self._inspect(descriptor)) == self._owned[descriptor])
        _need(_library_hash(descriptor, info.st_size) == self.approval.data.libc_sha256)
        self._library = library

    def _getfd(self, old_descriptor: int) -> int:
        _need(self._library is not None)
        library = cast("ctypes.CDLL", self._library)
        result = library.pidfd_getfd(self._old_pidfd, old_descriptor, 0)
        _need(result >= 0)
        return result

    def _pin(
        self,
        descriptor: int,
        *,
        creator: int,
        expected: tuple[int, ...],
        process: int | None = None,
    ) -> bytes:
        self._pid_only()
        try:
            return self._pin_facts(descriptor, creator=creator, expected=expected, process=process)
        except BaseException:
            if process is None:
                self._lose(descriptor)
                raise FixtureRecoveryError(self) from None
            raise

    def _pin_facts(
        self,
        descriptor: int,
        *,
        creator: int,
        expected: tuple[int, ...],
        process: int | None = None,
    ) -> bytes:
        raw = self._fdinfo(descriptor, process=process)
        facts = _fd_metadata(raw)
        _need(facts.inode == expected[1])
        if process is None:
            _, rows = self._tables(
                metadata_for=descriptor if self._owned.get(descriptor, ()) is None else None
            )
            _need(
                any(
                    row.mount_id == facts.mount_id and row.filesystem_type in _LOCAL for row in rows
                )
            )
        lock = re.findall(
            (
                rb"^lock:\s+\d+: FLOCK\s+ADVISORY\s+WRITE\s+(\d+)\s+"
                rb"([0-9a-f]+):([0-9a-f]+):(\d+)\s+0 EOF$"
            ),
            raw,
            re.MULTILINE,
        )
        _need(len(lock) == 1)
        pid, major, minor, inode = lock[0]
        _need(
            (int(pid), int(major, 16), int(minor, 16), int(inode))
            == (creator, os.major(expected[0]), os.minor(expected[0]), expected[1])
        )
        if process is None:
            self._known(descriptor)
            _need(_stamp(self._inspect(descriptor))[:6] == expected)
            _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR)
        return raw

    def _capture(self) -> None:  # noqa: PLR0915 - ordered native capture, retained on any failure
        self._healthy()
        self._host()
        self.approval.validate()
        self._original = self._read_original()
        self._capacity()
        data = self.approval.data
        self.scope = RecoveryScope(self._original.scope, data.recovery_id)
        from hfcache.storage_provider_fixture_initial_transition_native import (  # noqa: PLC0415 - exact native cycle, never wire grants
            ProtectedInitialCaptureExclusion,
        )

        if self._initial_continuation is None:
            self._transition_exclusion = ProtectedInitialCaptureExclusion(self.approval)
            self._transition_exclusion._acquire_for_recovery_owner(self)
        else:
            self._initial_continuation._validate_registered(self)
        self._host_mountinfo, _ = self._open_path(Path("/proc/1/mountinfo"), kernel=True)
        self._self_mountinfo, _ = self._open_path(Path(f"/proc/{self._pid}/mountinfo"), kernel=True)
        self._unit_path = (
            Path("/sys/fs/cgroup/system.slice")
            / f"hfcache-storage-provider-test-{data.plan_id}.service"
        )
        self._broker_path = self._unit_path / "broker"
        hierarchy = self._local_mount(self._tables()[1], self._unit_path, kernel=True)
        _need(
            hierarchy.filesystem_type == "cgroup2"
            and hierarchy.mount_point == PurePosixPath("/sys/fs/cgroup")
            and hierarchy.root == PurePosixPath("/")
        )
        self._cgroup_mount = hierarchy
        self._system_slice, _ = self._open_path(self._unit_path.parent, directory=True, kernel=True)
        self._system_slice_identity = _identity(self._inspect(self._system_slice))
        self._parent, self._parent_ancestry = self._open_path(
            self._unit_path, directory=True, kernel=True
        )
        _need(_identity(self._inspect(self._parent)) == self._original.parent_identity)
        self._broker, _ = self._open_path(self._broker_path, directory=True, kernel=True)
        self._parent_identity, self._broker_identity = (
            _identity(self._inspect(self._parent)),
            _identity(self._inspect(self._broker)),
        )
        self._parent_procs = self._open_control(self._unit_path / "cgroup.procs")
        self._parent_threads = self._open_control(self._unit_path / "cgroup.threads")
        self._parent_events = self._open_control(self._unit_path / "cgroup.events")
        # Derive the actor from the fixed protected broker, never an approval
        # PID selector. Immutable admission/approval corroborate this census.
        self._broker_procs = self._open_control(self._broker_path / "cgroup.procs")
        self._broker_threads = self._open_control(self._broker_path / "cgroup.threads")
        actual_pid = self._derive_old_pid()
        self._old_pidfd = self._allocate(os.pidfd_open, actual_pid, 0)
        self._known(self._old_pidfd)
        self._supervisor_pidfd = self._allocate(os.pidfd_open, self._pid, 0)
        self._known(self._supervisor_pidfd)
        self._start = self._birth(self._pid)
        self._live(self._old_pidfd)
        _need(self._birth(data.old_pid) == data.old_start_ticks)
        self._acquire_recovery_lock()
        self._prepare_library()
        old_body = _load(self._original.admission.body, 16384)["body"]
        lock = old_body["lease"]
        self._original_identity = tuple(
            lock[name] for name in ("device", "inode", "mode", "uid", "gid", "nlink")
        )
        donor_fd = self._derive_original_donor(lock["descriptor"])
        before = self._pin(
            donor_fd, creator=actual_pid, expected=self._original_identity, process=actual_pid
        )
        self._original_pin = self._allocate(self._getfd, donor_fd)
        self._pin(self._original_pin, creator=data.old_pid, expected=self._original_identity)
        _need(
            self._pin(
                donor_fd,
                creator=actual_pid,
                expected=self._original_identity,
                process=actual_pid,
            )
            == before
        )
        self._freeze = self._open_control(self._broker_path / "cgroup.freeze", writable=True)
        self._freeze_state = self._open_control(self._broker_path / "cgroup.freeze")
        self._old_kill = self._open_control(self._broker_path / "cgroup.kill", writable=True)
        self._freeze_events = self._open_control(self._broker_path / "cgroup.events")
        self._inputs, self._inputs_ancestry = self._open_io_directory(
            self.approval.directory / "inputs"
        )
        self._inputs_identity = _identity(self._inspect(self._inputs))
        _need(
            stat.S_IMODE(self._inspect(self._inputs).st_mode) == 0o700
            and not self._list(self._inputs)
        )
        self._abandoned_name = (
            f"fixture-{data.attempt_id}-unmount-export-{self._original.cleanup_id}"
        )
        self._abandoned, _ = self._open_path(
            self._unit_path / self._abandoned_name, directory=True, kernel=True
        )
        self._abandoned_identity = _identity(self._inspect(self._abandoned))
        self._check_old_process()
        _need(os.write(self._freeze, b"1") == 1)
        self._frozen = True  # Request is retained even before actual completion.
        self._wait_frozen()
        inventory = self._old_inventory()
        facts = _load(self._original.facts_json, 16384)
        expected = facts["target"]
        choices = [
            fd
            for fd, raw in inventory
            if (
                _fd_metadata(raw).mount_id,
                _fd_metadata(raw).inode,
                _fd_metadata(raw).flags & ~os.O_CLOEXEC,
            )
            == (expected["mount_id"], expected["identity"][1], _O_PATH_FLAGS)
        ]
        _need(choices)
        self._underlay = self._allocate(self._getfd, min(choices))
        self._underlay_facts_json = self._original.facts_json
        self._check_underlay()
        _need(self._old_inventory() == inventory)
        self._old_inventory_digest = hashlib.sha256(
            _canonical([(fd, raw.decode()) for fd, raw in inventory])
        ).hexdigest()
        self._ledger, _ = self._open_io_directory(self.approval.directory / "ledger")
        if self._initial_continuation is None:
            _need(not self._list(self._ledger))
        else:
            self._initial_continuation._seed_existing_head(self)
        self._append("captured", {"inventory_sha256": self._old_inventory_digest})
        self._validate_captured()

    def _derive_old_pid(self) -> int:
        self._healthy()
        procs = self._read_control(self._broker_procs).split()
        threads = self._read_control(self._broker_threads).split()
        _need(len(procs) == 1 and procs == threads and procs[0].isdigit())
        pid = int(procs[0])
        _need(pid >= 2 and pid == self.approval.data.old_pid == self._original.admission.process_id)
        _need(self.approval.data.old_start_ticks == self._original.admission.process_start)
        return pid

    def _derive_original_donor(self, expected_descriptor: int) -> int:
        self._healthy()
        pid = self._derive_old_pid()
        names = self._list(Path(f"/proc/{pid}/fd"))
        _need(names and all(name.isdigit() for name in names))
        candidates = []
        for name in names:
            descriptor = int(name)
            raw = self._fdinfo(descriptor, process=pid)
            if b"FLOCK" not in raw:
                continue
            try:
                self._pin(descriptor, creator=pid, expected=self._original_identity, process=pid)
            except FixtureRecoveryError:
                continue
            candidates.append(descriptor)
        _need(expected_descriptor in candidates)
        _need(names == self._list(Path(f"/proc/{pid}/fd")))
        return min(candidates)

    def _check_old_process(self) -> None:
        self._healthy()
        data = self.approval.data
        _need(self._derive_old_pid() == data.old_pid)
        self._live(self._old_pidfd)
        _need(self._birth(data.old_pid) == data.old_start_ticks)
        _need(self._list(Path(f"/proc/{data.old_pid}/task")) == (str(data.old_pid),))
        _need(self._read_control(self._broker_procs).split() == [str(data.old_pid).encode()])
        _need(self._read_control(self._broker_threads).split() == [str(data.old_pid).encode()])
        group = self._read_proc(Path(f"/proc/{data.old_pid}/cgroup"), 4096).decode().strip()
        _need(group == "0::/" + str(self._broker_path.relative_to("/sys/fs/cgroup")))
        status = {}
        for line in self._read_proc(Path(f"/proc/{data.old_pid}/status"), 65536).splitlines():
            key, _, value = line.partition(b":")
            _need(key not in status)
            status[key] = value.split()
        _need(status[b"Uid"] == status[b"Gid"] == [b"0"] * 4 and status[b"Threads"] == [b"1"])
        _need(status[b"NoNewPrivs"] == [b"1"])
        for name in _NAMESPACES:
            expected = os.stat(f"/proc/1/ns/{name}")
            actual = os.stat(f"/proc/{data.old_pid}/ns/{name}")
            _need((expected.st_dev, expected.st_ino) == (actual.st_dev, actual.st_ino))
        command = (
            self._read_proc(Path(f"/proc/{data.old_pid}/cmdline"), 8192).rstrip(b"\0").split(b"\0")
        )
        _need(
            command
            == [
                b"/usr/bin/python3.12",
                b"-I",
                b"-S",
                b"-B",
                os.fsencode(self.approval.base / "runner.py"),
            ]
        )

    def _check_frozen(self) -> None:
        self._check_old_process()
        _need(
            self._local_mount(self._tables()[1], self._unit_path, kernel=True) == self._cgroup_mount
        )
        _need(self._frozen and self._read_control(self._freeze_state).strip() == b"1")
        events = self._events_dict(self._read_control(self._freeze_events))
        _need(events.get(b"frozen") == b"1" and events.get(b"populated") == b"1")
        self._check_old_layout()

    def _check_old_layout(self) -> None:
        self._healthy()
        _need(
            self._local_mount(self._tables()[1], self._unit_path, kernel=True) == self._cgroup_mount
        )
        self._matches(self._parent)
        self._matches(self._broker)
        _need(
            not self._read_control(self._parent_procs).strip()
            and not self._read_control(self._parent_threads).strip()
        )
        _need(
            not any(
                stat.S_ISDIR(os.stat(name, dir_fd=self._broker, follow_symlinks=False).st_mode)
                for name in self._list(self._broker)
            )
        )
        _need(_identity(self._inspect(self._parent)) == self._parent_identity)
        _need(_identity(self._inspect(self._broker)) == self._broker_identity)
        expected = {
            "broker",
            f"fixture-{self.approval.data.attempt_id}-unmount-export-{self._original.cleanup_id}",
        }
        if self._active is not None:
            expected.add(self._execution_name(self._active))
        found = set()
        for name in self._list(self._parent):
            info = os.stat(name, dir_fd=self._parent, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                _need(name in expected and info.st_uid == 0 and not info.st_mode & 0o022)
                found.add(name)
                if name not in {
                    "broker",
                    self._execution_name(self._active) if self._active is not None else "",
                }:
                    for leaf in ("cgroup.procs", "cgroup.threads"):
                        _need(not self._read_proc(self._unit_path / name / leaf, 65536).strip())
                    event = self._events_dict(
                        self._read_proc(self._unit_path / name / "cgroup.events", 65536)
                    )
                    _need(event.get(b"populated") == b"0")
        _need("broker" in found)
        if self._abandoned_removed:
            _need(self._abandoned_name not in found)
        else:
            _need(
                self._abandoned_name in found
                and _identity(self._inspect(self._abandoned)) == self._abandoned_identity
            )

    def _old_inventory(self) -> tuple[tuple[int, bytes], ...]:
        self._check_frozen()
        result = self._old_metadata_inventory()
        self._check_frozen()
        return result

    def _old_metadata_inventory(self) -> tuple[tuple[int, bytes], ...]:
        self._check_old_process()
        old = self.approval.data.old_pid
        first, rows = self._tables()
        nfs_ids = {row.mount_id for row in rows if row.filesystem_type in {"nfs", "nfs4"}}
        nfs_devices = {row.device for row in rows if row.filesystem_type in {"nfs", "nfs4"}}
        by_id = {row.mount_id: row for row in rows}
        names = self._list(Path(f"/proc/{old}/fd"))
        _need(names and all(name.isdigit() for name in names))
        values = []
        for name in sorted(names, key=int):
            raw = self._fdinfo(int(name), process=old)
            facts = _fd_metadata(raw)
            _need(facts.mount_id not in nfs_ids)
            self._healthy()
            target = os.readlink(f"/proc/{old}/fd/{name}")
            if facts.mount_id not in by_id:
                _need(
                    re.fullmatch(
                        r"(?:pipe|socket):\[\d+\]|anon_inode:\[(?:eventpoll|eventfd|pidfd)\]",
                        target,
                    )
                )
            else:
                _need(by_id[facts.mount_id].filesystem_type in _KERNEL | {"devtmpfs", "devpts"})
                _need(
                    not target.endswith(" (deleted)")
                    or (
                        self._abandoned_removed
                        and by_id[facts.mount_id].filesystem_type == "cgroup2"
                        and (
                            target.removesuffix(" (deleted)")
                            == str(self._unit_path / self._abandoned_name)
                            or target.removesuffix(" (deleted)").startswith(
                                str(self._unit_path / self._abandoned_name) + "/"
                            )
                        )
                    )
                )
            values.append((int(name), raw))
        maps = self._read_proc(Path(f"/proc/{old}/maps"), _MAX_PROC)
        for line in maps.splitlines():
            fields = line.split(None, 5)
            _need(len(fields) >= 5)
            major, separator, minor = fields[3].partition(b":")
            _need(separator and re.fullmatch(rb"[0-9a-f]+", major + minor))
            device = int(major, 16), int(minor, 16)
            _need(device not in nfs_devices)
            _need(
                device == (0, 0)
                or device in {row.device for row in rows if row.filesystem_type in _LOCAL}
            )
        for name, expected in (("cwd", "/"), ("root", "/"), ("exe", "/usr/bin/python3.12")):
            self._healthy()
            _need(os.readlink(f"/proc/{old}/{name}") == expected)
        _need(self._list(Path(f"/proc/{old}/fd")) == names)
        _need(tuple((fd, self._fdinfo(fd, process=old)) for fd, _ in values) == tuple(values))
        _need(self._tables()[0] == first)
        self._check_old_process()
        return tuple(values)

    def _check_underlay(self) -> None:
        self._pid_only()
        try:
            self._underlay_proof()
        except BaseException:  # noqa: BLE001 - native ambiguity retains the actual owner
            self._lose(self._underlay)
            raise FixtureRecoveryError(self) from None

    def _underlay_proof(self) -> None:
        self._healthy(
            metadata_for=self._underlay if self._owned.get(self._underlay, ()) is None else None
        )
        _need(self._underlay >= 0)
        facts = _load(self._original.facts_json, 16384)
        observed = decode_fixture_mounted_fdinfo(self._fdinfo(self._underlay))
        target = facts["target"]
        _need(
            (observed.mount_id, observed.inode, observed.flags & ~os.O_CLOEXEC)
            == (target["mount_id"], target["identity"][1], _O_PATH_FLAGS)
        )
        _, rows = self._tables(
            metadata_for=self._underlay if self._owned.get(self._underlay, ()) is None else None
        )
        _need(
            any(row.mount_id == observed.mount_id and row.filesystem_type in _LOCAL for row in rows)
        )
        self._known(self._underlay)
        _need(_identity(self._inspect(self._underlay)) == tuple(target["identity"]))
        _need(fcntl.fcntl(self._underlay, fcntl.F_GETFL) == _O_PATH_FLAGS)

    def _binding(self, *, absent: bool = False) -> bytes:
        first, rows = self._tables()
        self._pin(
            self._original_pin, creator=self.approval.data.old_pid, expected=self._original_identity
        )
        self._pin(self._recovery_pin, creator=self._pid, expected=self._recovery_identity)
        self._check_underlay()
        second, again = self._tables()
        _need(first == second and rows == again)
        original = self._original
        point = original.mount.mount_point
        if absent:
            _need(
                not any(
                    row.mount_id == original.mount.mount_id
                    or row.device == original.mount.device
                    or row.mount_point.is_relative_to(point)
                    for row in rows
                )
            )
            for row in rows:
                if row.filesystem_type in {"nfs", "nfs4"}:
                    server, _, export = row.source.partition(":")
                    if (
                        server == original.approval.bindings[0].server
                        or "addr=" + original.prepared_ipv4 in row.super_options
                    ):
                        _need(
                            not (
                                PurePosixPath(export).is_relative_to(
                                    original.approval.bindings[0].export
                                )
                                or PurePosixPath(
                                    original.approval.bindings[0].export
                                ).is_relative_to(export)
                            )
                        )
            local = rows
        else:
            observed = verify_nfs_mount(
                rows, original.approval.bindings[0], point, expected_root="/"
            ).mount
            _need(
                observed == original.mount
                and "addr=" + original.prepared_ipv4 in observed.super_options
            )
            local = tuple(row for row in rows if row.mount_id != observed.mount_id)
        chain = _lineage(local, Path(point))
        facts = _load(original.facts_json, 16384)
        geometry = [[_record_value(row) for row in chain], [_record_value(row) for row in chain]]
        _need(
            hashlib.sha256(
                b"hfcache-fixture-target-geometry-v1\0"
                + json.dumps(geometry, separators=(",", ":")).encode()
            ).hexdigest()
            == facts["geometry_digest"]
        )
        return first

    def _validate_captured(self) -> None:
        self._healthy()
        self._validate_transition_exclusion()
        self._host()
        self.approval.validate()
        _need(self._read_original() == self._original)
        self._check_frozen()
        _need(
            hashlib.sha256(
                _canonical([(fd, raw.decode()) for fd, raw in self._old_inventory()])
            ).hexdigest()
            == self._old_inventory_digest
        )
        self._binding()
        descriptor, ancestry = self._open_path(self.approval.directory / "inputs", directory=True)
        try:
            _need(
                _identity(self._inspect(descriptor)) == self._inputs_identity
                and ancestry == self._inputs_ancestry
            )
            _need(stat.S_IMODE(self._inspect(descriptor).st_mode) == 0o700)
            self._matches(self._inputs)
        finally:
            self._retire((descriptor,))

    def _append(self, phase: str, facts: dict[str, object]) -> None:
        self._healthy()
        _need(self._ledger >= 0 and self._events < MAX_RECOVERY_EVENTS)
        _need(
            phase
            in {
                "captured",
                "abandoned-removed",
                "reserved",
                "prepared",
                "dispatching",
                "returned",
                "fenced",
                "bound",
                "absent",
                "old-stop-requested",
                "old-fenced",
                "release-authorized",
            }
        )
        number = self._events + 1
        raw = _canonical(
            {
                "schema_version": 1,
                "kind": "operator-fixture-recovery-event",
                "recovery_id": self.scope.recovery_id,
                "approval_sha256": self.approval.digest,
                "old_scope": asdict(self.scope.old_scope),
                "sequence": number,
                "previous_sha256": self._previous,
                "phase": phase,
                "facts": facts,
            }
        )
        decode_recovery_event(raw)
        name = f"{number:08d}.json"
        descriptor = self._allocate(
            os.open,
            name + ".pending",
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o400,
            dir_fd=self._ledger,
        )
        try:
            self._known(descriptor)
            before = _identity(self._inspect(descriptor))
            _need(os.write(descriptor, raw) == len(raw))
            os.fsync(descriptor)
            refreshed = self._known(descriptor)  # This controlled write changed size/times.
            if _identity(refreshed) != before:
                self._lose(descriptor)
                raise FixtureRecoveryError(self)  # noqa: TRY301 - exact native transition retains slot
            os.link(
                name + ".pending",
                name,
                src_dir_fd=self._ledger,
                dst_dir_fd=self._ledger,
                follow_symlinks=False,
            )
            os.fsync(self._ledger)
            refreshed = self._known(
                descriptor
            )  # Publication changed nlink; same inode is still held.
            if _identity(refreshed) != before:
                self._lose(descriptor)
                raise FixtureRecoveryError(self)  # noqa: TRY301 - exact native transition retains slot
            self._retire((descriptor,))
            os.unlink(name + ".pending", dir_fd=self._ledger)
            os.fsync(self._ledger)
        except BaseException:  # noqa: BLE001 - native ambiguity retains the actual owner
            self._failed = True
            raise FixtureRecoveryError(self) from None
        self._events, self._previous = number, hashlib.sha256(_DOMAIN + raw).hexdigest()
        self._last_event_raw = raw

    def _execution_name(self, execution: FixtureRecoveryExecution) -> str:
        return "recovery-" + self.scope.recovery_id + "-" + execution.execution_id

    def _registered_identity(self, execution: FixtureRecoveryExecution) -> None:
        self._healthy()
        from hfcache.storage_provider_fixture_recovery_executor import (  # noqa: PLC0415 - exact private runtime cycle
            FixtureRecoveryExecution,
        )

        self._healthy()
        _need(type(execution) is FixtureRecoveryExecution and execution.owner is self)
        _need(
            execution in self._executions
            and self._active is execution
            and execution._pid == self._pid
        )
        _need(execution._executor._owner_key is self._execution_key)
        execution._known_metadata()  # No proc/lease/source opens under FD uncertainty.

    def _registered(self, execution: FixtureRecoveryExecution) -> None:
        self._registered_identity(execution)
        self._validate_transition_exclusion()

    def _registered_after_dispatch(self, execution: FixtureRecoveryExecution) -> None:
        self._registered_identity(execution)
        _need(
            execution._effect_attempted
            and execution._dispatch_recorded
            and execution._dispatch is not None
            and not self._loaned
            and self._absence is None
        )

    def _register_execution(
        self, execution: FixtureRecoveryExecution, *, _key: object
    ) -> RecoveryExecutionScope:
        self._healthy()
        from hfcache.storage_provider_fixture_recovery_executor import (  # noqa: PLC0415 - exact private runtime cycle
            FixtureRecoveryExecution,
        )

        _need(type(execution) is FixtureRecoveryExecution and execution.owner is self)
        with execution._executor._mutex, self._mutex:
            self._healthy()
            _need(self._absence is None and not self._old_stopping)
            _need(_key is execution._executor._owner_key and execution._pid == self._pid)
            _need(self._active is None and len(self._executions) < MAX_RECOVERY_HELPERS)
            _need(execution._process is None and execution._group is None)
            execution._known_metadata()
            for old in self._executions:
                old._known_metadata()
                _need(
                    self._fences.get(old.execution_id) is old._fence
                    and old._fence is not None
                    and not old._owned
                    and old._ready_eof
                    and old._result_eof
                )
            if self._initial_continuation is not None:
                self._initial_continuation._accepted_owner(self)
            self._validate_captured()
            execution_id = execution.execution_id
            _need(type(execution_id) is str and re.fullmatch(r"[a-f0-9]{32}", execution_id))
            _need(all(old.execution_id != execution_id for old in self._executions))
            self._active, self._execution_key = execution, _key
            self._executions.append(execution)
            scope = RecoveryExecutionScope(
                self.scope.old_scope,
                self.scope.recovery_id,
                execution_id,
                len(self._executions) + 1,
            )
            execution._scope = scope
            self._append("reserved", {"scope": asdict(scope)})
            return scope

    def validate_before_effect(self, execution: FixtureRecoveryExecution) -> None:
        self._pid_only()
        with execution._executor._mutex, self._mutex:
            self._registered(execution)
            _need(not self._loaned and self._absence is None)
            self._validate_captured()

    @contextmanager
    def borrow_parent(self, execution: FixtureRecoveryExecution) -> Generator[RecoveryParentLoan]:
        self._pid_only()
        with execution._executor._mutex, self._mutex:
            self.validate_before_effect(execution)
            self._retire_abandoned(execution)
            self._loaned, self._loan_execution = True, execution
            try:
                yield RecoveryParentLoan(
                    self._parent, self._unit_path, self._parent_identity, self._parent_ancestry
                )
            except BaseException:  # noqa: BLE001 - native ambiguity retains the actual owner
                self._failed = True
                raise FixtureRecoveryError(self) from None
            finally:
                self._loaned, self._loan_execution = False, None
            self._validate_captured()

    @contextmanager
    def borrow_unmount_inputs(
        self, execution: FixtureRecoveryExecution
    ) -> Generator[RecoveryUnmountLoan]:
        self._pid_only()
        with execution._executor._mutex, self._mutex:
            self.validate_before_effect(execution)
            self._loaned, self._loan_execution = True, execution
            data = self.approval.data
            old_owner = {
                "pid": data.old_pid,
                "start_ticks": data.old_start_ticks,
                "flock_creator_pid": data.old_pid,
                "broker_cgroup": "/" + str(self._broker_path.relative_to("/sys/fs/cgroup")),
                "broker_identity": self._broker_identity,
                "parent_cgroup": "/" + str(self._unit_path.relative_to("/sys/fs/cgroup")),
                "parent_identity": self._parent_identity,
            }
            supervisor = {
                "pid": self._pid,
                "start_ticks": self._start,
                "original_pin_fd": self._original_pin,
                "recovery_pin_fd": self._recovery_pin,
                "pidfd": self._supervisor_pidfd,
            }
            try:
                yield RecoveryUnmountLoan(
                    self._original_pin,
                    self._recovery_pin,
                    self._underlay,
                    self._old_pidfd,
                    self._supervisor_pidfd,
                    self._inputs,
                    execution.scope,
                    _canonical(old_owner),
                    _canonical(supervisor),
                    self._original.mount,
                    self._original.prepared_ipv4,
                    self._original.facts_json,
                )
            except BaseException:  # noqa: BLE001 - native ambiguity retains the actual owner
                self._failed = True
                raise FixtureRecoveryError(self) from None
            finally:
                self._loaned, self._loan_execution = False, None
            self._validate_captured()

    def _tables(self, *, metadata_for: int | None = None) -> tuple[bytes, tuple[MountRecord, ...]]:
        if self._host_mountinfo < 0 or self._self_mountinfo < 0:
            _need(metadata_for is None)
            return super()._tables()
        self._healthy(metadata_for=metadata_for)
        bodies = []
        for descriptor in (self._host_mountinfo, self._self_mountinfo):
            self._matches(descriptor)
            raw = self._pread_known(descriptor, MAX_MOUNTINFO_BYTES, metadata_for=metadata_for)
            _need(0 < len(raw) <= MAX_MOUNTINFO_BYTES)
            bodies.append(raw)
        _need(bodies[0] == bodies[1])
        return bodies[0], parse_mountinfo(bodies[0])

    def _retire_abandoned(self, execution: FixtureRecoveryExecution) -> None:
        self._registered(execution)
        if self._abandoned_removed:
            return
        self._check_frozen()
        _need(
            _identity(os.stat(self._abandoned_name, dir_fd=self._parent, follow_symlinks=False))
            == self._abandoned_identity
        )
        # Exact empty pre-Popen directory only. This grants no original leader fence.
        try:
            os.rmdir(self._abandoned_name, dir_fd=self._parent)
        except BaseException:  # noqa: BLE001 - native ambiguity retains the actual owner
            self._failed = True
            raise FixtureRecoveryError(self) from None
        self._abandoned_removed = True
        retiring, self._abandoned = self._abandoned, -1
        self._retire((retiring,))
        self._append("abandoned-removed", {"identity": self._abandoned_identity})

    def validate_retained(self, execution: FixtureRecoveryExecution) -> None:
        """Fresh metadata for this exact loan owner; never H permission."""
        self._pid_only()
        with execution._executor._mutex, self._mutex:
            if execution._effect_attempted and execution._outcome is None:
                # A result poll can overlap the authorized mount-table transition.
                self._registered_after_dispatch(execution)
                return
            self._registered(execution)
            _need(not self._loaned or self._loan_execution is execution)
            if execution._effect_attempted:
                self._retained_checks()
            else:
                self._validate_captured()

    @contextmanager
    def effect_guard(self, dispatch: FixtureRecoveryDispatch) -> Generator[None]:
        self._healthy()
        from hfcache.storage_provider_fixture_recovery_executor import (  # noqa: PLC0415 - exact private runtime cycle
            FixtureRecoveryDispatch,
        )

        _need(type(dispatch) is FixtureRecoveryDispatch)
        execution = dispatch.execution
        with execution._executor._mutex, self._mutex:
            self._registered(execution)
            _need(dispatch is execution._dispatch and not self._loaned and self._absence is None)
            _need(self._frozen and self._abandoned_removed)
            self._validate_captured()
            yield
            # The helper may have removed the approved binding during the send.
            # The result and terminal checks revalidate the physical scope.
            self._registered_after_dispatch(execution)
            _need(dispatch is execution._dispatch)

    def _acquire_recovery_lock(self) -> None:
        self._healthy()
        self._recovery_pin, _ = self._open_path(self.approval.recovery_lock_path, writable=True)
        info = self._inspect(self._recovery_pin)
        _need(info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600)
        fcntl.flock(self._recovery_pin, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self._recovery_identity = _stamp(info)[:6]
        self._pin(self._recovery_pin, creator=self._pid, expected=self._recovery_identity)

    def _capacity(self) -> None:  # noqa: PLR0915 - full bounded history plus native transition roles
        """Full fresh future reservation before freeze; old bytes/names retained."""
        limits = self._original.approval.limits
        count = total = directories = 0
        stack = [self.approval.base]
        while stack:
            path = stack.pop()
            descriptor, _ = self._open_path(path, directory=True)
            try:
                directories += 1
                _need(directories <= 64)
                for name in self._list(descriptor):
                    _need(re.fullmatch(r"[A-Za-z0-9_.-]+", name))
                    child = path / name
                    # Inspect mount geometry before even statting an entry.
                    self._local_mount(self._tables()[1], child)
                    info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        _need(info.st_uid == 0 and not info.st_mode & 0o022)
                        if path == self.approval.base / "recovery":
                            _need(name == self.approval.data.recovery_id)
                        stack.append(child)
                    else:
                        _need(stat.S_ISREG(info.st_mode))
                        if info.st_nlink != 1:
                            _need(self._initial_continuation is not None)
                            if self._initial_continuation is None:
                                raise FixtureRecoveryError(self)
                            self._initial_continuation._allow_preserved_pair(self, child, info)
                        _need(info.st_uid in {0, self._original.approval.service_uid})
                        _need(not info.st_mode & 0o022)
                        count += 1
                        total += info.st_size
                        _need(count <= limits.max_files and total <= limits.max_custody_bytes)
            finally:
                self._retire((descriptor,))
        # Sources/profile already exist and were measured above. Two bounded
        # launches + three2052B frame/fence roles each,32 bounded ledger records
        # and two16KiB terminal/status records are still fully reserved.
        future_files = MAX_RECOVERY_HELPERS * 4 + MAX_RECOVERY_EVENTS + 2 + 1
        future_bytes = (
            MAX_RECOVERY_HELPERS * (262144 + 3 * 2052)
            + MAX_RECOVERY_EVENTS * MAX_RECOVERY_EVENT_BYTES
            + 2 * 16384
            + 16384
        )
        # The fixed independent transition lock and both immutable sidecars
        # have separate finite roles; existing roles are already in history.
        sidecars = (
            self.approval.directory / "initial-capture-transition.json",
            self.approval.directory / "initial-capture-recaptured.json",
            self.approval.directory / "initial-capture-transition-before.json",
        )
        extra_names = 0
        extra_bytes = 0
        for path in (*sidecars, self.approval.base / "initial-capture-transition.lock"):
            parent, _ = self._open_path(path.parent, directory=True)
            try:
                self._local_mount(self._tables()[1], path)
                try:
                    os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    extra_names += 1
                    if path in sidecars:
                        extra_bytes += 16384
            finally:
                self._retire((parent,))
        future_files += extra_names
        future_bytes += extra_bytes
        _need(count + future_files <= limits.max_files)
        _need(total + future_bytes <= limits.max_custody_bytes)
        self._reserved_bytes, self._reserved_files = future_bytes, future_files

    def _validate_transition_exclusion(self) -> None:
        self._pid_only()
        self._healthy()
        from hfcache.storage_provider_fixture_initial_transition_native import (  # noqa: PLC0415 - exact native cycle, never wire grants
            ProtectedInitialCaptureExclusion,
        )

        exclusion = self._transition_exclusion
        _need(type(exclusion) is ProtectedInitialCaptureExclusion)
        if exclusion is None:
            raise FixtureRecoveryError(self)
        exclusion.validate_recovery_owner(self)

    @property
    def old_admission_json(self) -> bytes:
        self._healthy()
        return self._original.admission.body

    @property
    def underlay_facts_json(self) -> bytes:
        self._healthy()
        return self._original.facts_json

    @property
    def mount(self) -> MountRecord:
        self._healthy()
        return self._original.mount

    @property
    def prepared_ipv4(self) -> str:
        self._healthy()
        return self._original.prepared_ipv4

    @staticmethod
    def _events_dict(raw: bytes) -> dict[bytes, bytes]:
        events = {}
        for line in raw.splitlines():
            values = line.split()
            _need(len(values) == 2 and values[0] not in events)
            events[values[0]] = values[1]
        return events

    def _wait_frozen(self) -> None:
        deadline = time.monotonic() + 5
        while True:
            self._check_old_process()
            self._pin(
                self._original_pin,
                creator=self.approval.data.old_pid,
                expected=self._original_identity,
            )
            self._pin(self._recovery_pin, creator=self._pid, expected=self._recovery_identity)
            events = self._events_dict(self._read_control(self._freeze_events))
            if events.get(b"frozen") == b"1":
                self._check_frozen()
                return
            _need(events.get(b"frozen") == b"0" and events.get(b"populated") == b"1")
            _need(time.monotonic() < deadline)
            time.sleep(0.01)

    def _retained_checks(self) -> None:
        self._healthy()
        self._validate_transition_exclusion()
        self._check_frozen()
        _need(
            hashlib.sha256(
                _canonical([(fd, raw.decode()) for fd, raw in self._old_inventory()])
            ).hexdigest()
            == self._old_inventory_digest
        )
        _, rows = self._tables()
        present = any(row.mount_point == self._original.mount.mount_point for row in rows)
        self._binding(absent=not present)

    def _receiver(self, execution: FixtureRecoveryExecution, key: object) -> None:
        self._registered(execution)
        _need(key is execution._executor._owner_key)
        execution._known_metadata()

    def _native_facts(self, execution: FixtureRecoveryExecution) -> dict[str, object]:
        self._receiver(execution, execution._executor._owner_key)
        process, group = execution._process, execution._group
        _need(process is not None and group is not None and group._leader is process)
        if process is None or group is None:
            raise FixtureRecoveryError(self)
        _need(execution._birth == group._start_ticks and execution._birth > 0)
        _need(execution._executor.program.digest == self.approval.program_digest)
        _sha(execution._launch_sha256)
        return {
            "scope": asdict(execution.scope),
            "process": {"pid": process.pid, "start_ticks": execution._birth},
            "cohort": group.cgroup,
            "cohort_identity": group._cohort_identity,
            "parent_identity": group._parent_identity,
            "program_sha256": self.approval.program_digest,
            "launch_sha256": execution._launch_sha256,
        }

    def _record_prepared(self, execution: FixtureRecoveryExecution, *, _key: object) -> None:
        self._pid_only()
        with execution._executor._mutex, self._mutex:
            self._receiver(execution, _key)
            self.validate_before_effect(execution)
            process, group = execution._process, execution._group
            if process is None or group is None:
                raise FixtureRecoveryError(self)
            _need(process.poll() is None)
            _need(group._leader is process and execution._native_prepared)
            _need(0 < len(execution._prepared_frame) <= 2052)
            self._append(
                "prepared",
                self._native_facts(execution)
                | {
                    "prepared_sha256": hashlib.sha256(execution._prepared_frame).hexdigest(),
                    "prepared_frame_hex": execution._prepared_frame.hex(),
                },
            )

    def _record_dispatching(self, dispatch: FixtureRecoveryDispatch, *, _key: object) -> None:
        self._healthy()
        from hfcache.storage_provider_fixture_recovery_executor import (  # noqa: PLC0415 - exact private runtime cycle
            FixtureRecoveryDispatch,
        )

        _need(type(dispatch) is FixtureRecoveryDispatch)
        execution = dispatch.execution
        with execution._executor._mutex, self._mutex:
            self._receiver(execution, _key)
            _need(dispatch is execution._dispatch and not execution._effect_attempted)
            self.validate_before_effect(execution)
            self._append(
                "dispatching",
                self._native_facts(execution)
                | {
                    "prepared_sha256": hashlib.sha256(execution._prepared_frame).hexdigest(),
                    "prepared_frame_hex": execution._prepared_frame.hex(),
                },
            )

    def _record_returned(self, execution: FixtureRecoveryExecution, *, _key: object) -> None:
        self._pid_only()
        with execution._executor._mutex, self._mutex:
            self._receiver(execution, _key)
            _need(execution._effect_attempted and execution._dispatch is not None)
            _need(0 < len(execution._outcome_frame) <= 2052)
            self._retained_checks()
            self._append(
                "returned",
                self._native_facts(execution)
                | {
                    "outcome_sha256": hashlib.sha256(execution._outcome_frame).hexdigest(),
                    "outcome_frame_hex": execution._outcome_frame.hex(),
                },
            )

    def _finished(self, execution: FixtureRecoveryExecution, fence: FixtureRecoveryFence) -> None:
        self._healthy()
        from hfcache.storage_provider_fixture_recovery_cgroup import (  # noqa: PLC0415 - exact private runtime cycle
            FixtureRecoveryFence,
        )

        self._registered(execution)
        execution._known_metadata()
        _need(type(fence) is FixtureRecoveryFence and fence is execution._fence)
        process, group = execution._process, execution._group
        _need(process is not None and group is not None)
        if process is None or group is None:
            raise FixtureRecoveryError(self)
        _need(group._leader is process and process.poll() is not None)
        _need(type(process.wait(timeout=0)) is int)
        _need(execution._ready_eof and execution._result_eof and not execution._owned)
        fence.validate()
        _need(fence.scope == execution.scope and fence.cgroup == group.cgroup)
        _need(
            fence.parent_identity == self._parent_identity
            and fence.cohort_identity == group._cohort_identity
        )

    def _record_fenced(
        self, execution: FixtureRecoveryExecution, fence: FixtureRecoveryFence, *, _key: object
    ) -> None:
        self._pid_only()
        with execution._executor._mutex, self._mutex:
            self._receiver(execution, _key)
            self._finished(execution, fence)
            _need(execution.execution_id not in self._fences)
            self._fences[execution.execution_id] = fence
            self._append(
                "fenced",
                self._native_facts(execution)
                | {
                    "returncode": execution._process.returncode
                    if execution._process is not None
                    else None,
                    "ready_eof": True,
                    "result_eof": True,
                    "prepared_frame_hex": execution._prepared_frame.hex()
                    if execution._prepared_frame
                    else None,
                    "outcome_frame_hex": execution._outcome_frame.hex()
                    if execution._outcome_frame
                    else None,
                },
            )

    def observe_absence(
        self, execution: FixtureRecoveryExecution, fence: FixtureRecoveryFence
    ) -> RecoveryAbsence | None:
        self._pid_only()
        with execution._executor._mutex, self._mutex:
            self._finished(execution, fence)
            _need(self._fences.get(execution.execution_id) is fence and self._absence is None)
            self._retained_checks()
            _, rows = self._tables()
            if any(row.mount_point == self._original.mount.mount_point for row in rows):
                raw = self._binding()
                self._append(
                    "bound",
                    {
                        "scope": asdict(execution.scope),
                        "mountinfo_sha256": hashlib.sha256(raw).hexdigest(),
                    },
                )
                self._active = None
                return None
            raw = self._binding(absent=True)
            facts: dict[str, object] = {
                "scope": asdict(execution.scope),
                "mountinfo_sha256": hashlib.sha256(raw).hexdigest(),
                "known_mount_id": self._original.mount.mount_id,
                "device": self._original.mount.device,
                "inventory_sha256": self._old_inventory_digest,
            }
            self._append("absent", facts)
            self._pending_absence = self._last_event_raw
            absence = RecoveryAbsence(self, self._pending_absence, _key=self._token)
            self._absence = absence
            self._pending_absence = None
            return absence

    def _absence_owned(self, absence: RecoveryAbsence) -> None:
        self._healthy()
        _need(
            type(absence) is RecoveryAbsence and self._absence is absence and absence._owner is self
        )
        _need(
            absence._pid == self._pid
            and absence._key is self._token
            and self._pending_absence is None
        )
        _need(not self._loaned and self._active is absence._execution)
        _need(self._fences.get(absence._execution.execution_id) is absence._execution._fence)

    def _control_generation(self, directory: int, procs: int, threads: int, events: int) -> str:
        self._matches(directory)
        samples: list[bytes | None] = []
        for descriptor in (procs, threads, events):
            self._matches(descriptor)
            try:
                raw = self._pread_known(descriptor, 65536, _removed_generation=True)
            except OSError as error:
                _need(error.errno == errno.ENODEV)
                raw = None
            self._matches(descriptor)
            samples.append(raw)
        if all(raw is None for raw in samples):
            return "removed"
        _need(all(raw is not None for raw in samples))
        _need(not cast("bytes", samples[0]).strip() and not cast("bytes", samples[1]).strip())
        _need(self._events_dict(cast("bytes", samples[2])).get(b"populated") == b"0")
        return "empty"

    def _old_terminal(self) -> tuple[str, str]:
        self._healthy()
        self._host()
        self._matches(self._old_pidfd)
        poller = select.poll()
        poller.register(self._old_pidfd, select.POLLIN | select.POLLHUP | select.POLLERR)
        events = poller.poll(0)
        _need(
            events
            and all(
                mask & select.POLLIN and not mask & (select.POLLERR | select.POLLNVAL)
                for _, mask in events
            )
        )
        _need(self._old_stopping and self._abandoned_removed)
        broker = self._control_generation(
            self._broker, self._broker_procs, self._broker_threads, self._freeze_events
        )
        parent = self._control_generation(
            self._parent, self._parent_procs, self._parent_threads, self._parent_events
        )
        self._matches(self._system_slice)
        _need(_identity(self._inspect(self._system_slice)) == self._system_slice_identity)
        try:
            named = os.stat(self._unit_path.name, dir_fd=self._system_slice, follow_symlinks=False)
        except FileNotFoundError:
            _need(parent == "removed" and broker == "removed")
        else:
            _need(_identity(named) == self._parent_identity)
            _need(parent == "empty")
            # No successor generation or foreign child may be hidden beneath
            # the retained original unit, even though populated=0 is recursive.
            for name in self._list(self._parent):
                info = os.stat(name, dir_fd=self._parent, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    _need(
                        name == "broker"
                        and _identity(info) == self._broker_identity
                        and broker == "empty"
                    )
        self._binding(absent=True)
        self._old_dead = True
        return parent, broker

    def fence_old_controller(self, absence: RecoveryAbsence) -> RecoveryControllerFence | None:
        """One exact broker kill after helper fence+durable kernel absence.

        None retains the original owner and BOTH pins while the non-child
        pidfd is still live. Unit disappearance alone is never a fence.
        """
        self._pid_only()
        self._healthy()
        _need(type(absence) is RecoveryAbsence and absence._owner is self)
        with absence._execution._executor._mutex, self._mutex:
            self._absence_owned(absence)
            if self._old_fence is not None:
                self._old_fence.validate()
                return self._old_fence
            try:
                if not self._old_stopping:
                    self._finished(
                        absence._execution, cast("FixtureRecoveryFence", absence._execution._fence)
                    )
                    self._retained_checks()
                    self._binding(absent=True)
                    self._append(
                        "old-stop-requested",
                        {
                            "old_owner": {
                                "pid": self.approval.data.old_pid,
                                "start_ticks": self.approval.data.old_start_ticks,
                            }
                        },
                    )
                    self._old_stopping = True  # Before the one possibly effective write.
                    _need(os.write(self._old_kill, b"1") == 1)
                poller = select.poll()
                poller.register(self._old_pidfd, select.POLLIN | select.POLLHUP | select.POLLERR)
                if not poller.poll(0):
                    return None
                parent, broker = self._old_terminal()
                self._append(
                    "old-fenced",
                    {
                        "old_owner": {
                            "pid": self.approval.data.old_pid,
                            "start_ticks": self.approval.data.old_start_ticks,
                        },
                        "parent_identity": self._parent_identity,
                        "broker_identity": self._broker_identity,
                        "parent_state": parent,
                        "broker_state": broker,
                        "absence_sha256": hashlib.sha256(absence._raw).hexdigest(),
                    },
                )
                self._pending_old_fence = self._last_event_raw
                fence = RecoveryControllerFence(self, _key=self._token)
                self._old_fence = fence
                self._pending_old_fence = None
                return fence  # noqa: TRY300 - native transition is guarded as one retained operation
            except BaseException:  # noqa: BLE001 - native ambiguity retains the actual owner
                self._failed = True
                raise FixtureRecoveryError(self) from None

    def close_after_recovery(
        self, absence: RecoveryAbsence, fence: RecoveryControllerFence
    ) -> None:
        """Durably retire this failed drill; no ordinary SDK/SQL completion."""
        self._pid_only()
        self._healthy()
        _need(type(absence) is RecoveryAbsence and absence._owner is self)
        with absence._execution._executor._mutex, self._mutex:
            try:
                self._absence_owned(absence)
                _need(type(fence) is RecoveryControllerFence and self._old_fence is fence)
                fence.validate()
                self._old_terminal()
                self._append(
                    "release-authorized",
                    {
                        "absence_sha256": hashlib.sha256(absence._raw).hexdigest(),
                        "old_fence_sha256": hashlib.sha256(fence._raw).hexdigest(),
                    },
                )
                self._release_raw = self._last_event_raw
                # All non-pin descriptors close once before either original OFD can
                # be dropped. An ambiguous sibling close keeps BOTH pins retained.
                pins = (self._original_pin, self._recovery_pin)
                self._retire(tuple(fd for fd in self._owned if fd not in pins))
                self._retire((self._original_pin,))
                self._original_pin = -1
                self._retire((self._recovery_pin,))
                self._recovery_pin = -1
                self._closed = True
                if self._initial_continuation is not None:
                    self._initial_continuation._finish_closed_owner(self)
                exclusion = self._transition_exclusion
                if exclusion is None:
                    raise FixtureRecoveryError(self)  # noqa: TRY301 - exact final native boundary
                exclusion._close_after_recovery_owner(self)
            except BaseException:  # noqa: BLE001 - final close ambiguity remains held
                self._failed = True
                if self._initial_continuation is not None:
                    self._initial_continuation._transition._failed = True
                raise FixtureRecoveryError(self) from None


class RecoveryAbsence:
    """Private actual owner result; decoder/history can never construct it."""

    def __init__(self, owner: ProtectedFixtureRecoveryOwner, raw: bytes, *, _key: object) -> None:
        _need(type(owner) is ProtectedFixtureRecoveryOwner and _key is owner._token)
        _need(
            owner._absence is None and owner._active is not None and owner._pending_absence is raw
        )
        self._owner, self._raw, self._pid, self._key = owner, raw, os.getpid(), _key
        if owner._active is None:
            raise FixtureRecoveryError(owner)
        self._execution = owner._active

    @property
    def canonical_bytes(self) -> bytes:
        self.validate()
        return self._raw

    def validate(self) -> None:
        _need(os.getpid() == self._pid)
        owner = self._owner
        with owner._mutex:
            owner._healthy()
            _need(owner._absence is self and self._key is owner._token)


class RecoveryControllerFence:
    """Actual old pidfd exit/recursive empty proof, never an invented Popen join."""

    def __init__(self, owner: ProtectedFixtureRecoveryOwner, *, _key: object) -> None:
        _need(type(owner) is ProtectedFixtureRecoveryOwner and _key is owner._token)
        _need(
            owner._absence is not None
            and owner._old_fence is None
            and owner._old_dead
            and owner._old_stopping
            and owner._pending_old_fence is not None
        )
        self._owner, self._pid, self._key = owner, os.getpid(), _key
        if owner._pending_old_fence is None:
            raise FixtureRecoveryError(owner)
        self._raw = owner._pending_old_fence

    def validate(self) -> None:
        _need(os.getpid() == self._pid)
        with self._owner._mutex:
            self._owner._healthy()
            _need(self._owner._old_fence is self and self._key is self._owner._token)
