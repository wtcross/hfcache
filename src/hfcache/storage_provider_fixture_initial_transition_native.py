"""Protected initial-capture transition source/exclusion custody (ADR181).

Python3.12 stdlib. Actual source/exclusion, pre-fence census/transfer and
failed-actor kernel fence stay distinct from continuation, thaw and effects.
Parsed approval/source/evidence records never construct a live capability.
"""

# Concrete owners share tracked private descriptors, never public selectors.
# Fixed kernel calls intentionally use fd-relative/proc APIs (ADR181).
# ruff: noqa: SLF001, PLR2004, PTH115, PTH116
from __future__ import annotations

import fcntl
import hashlib
import math
import os
import re
import select
import stat
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, cast

from hfcache import storage_provider_fixture_initial_transition as _history
from hfcache.storage_mounts import verify_nfs_mount
from hfcache.storage_provider_fixture_plan import decode_operator_fixture_plan
from hfcache.storage_provider_fixture_recovery import (
    _OLD_SOURCE_ORDER,
    MAX_RECOVERY_APPROVAL_BYTES,
    ProtectedFixtureRecoveryApproval,
    ProtectedFixtureRecoveryOwner,
    RecoveryScope,
    _canonical,
    _Descriptors,
    _fd_metadata,
    _identity,
    _load,
    _number,
    _root,
    _sha,
    _stamp,
    decode_recovery_event,
)
from hfcache.storage_provider_fixture_target import _lineage, _record_value

if TYPE_CHECKING:
    from collections.abc import Generator

MAX_TRANSITION_SOURCE_BYTES = 2 * 1024 * 1024
MAX_TRANSITION_CAPTURE_BYTES = 65536
TRANSITION_LOCK_NAME = "initial-capture-transition.lock"
TRANSITION_SIDECARS = ("initial-capture-transition.json", "initial-capture-recaptured.json")
PRE_STOP_NAME = "initial-capture-transition-before.json"
_PRE_STOP_DOMAIN = b"hfcache-fixture-initial-capture-before-v1\0"
_FAILED_DESCRIPTOR_COUNT = 30
FUTURE_NAMES, FUTURE_BYTES = 43, 1110040
_PROTECTED_MODE, _LOCK_MODE = 0o400, 0o600
_FAILED_REVISION, _MAX_DIRECTORIES, _RETAINED_LINKS = 3, 64, 2
_NATIVE_SOURCE_ORDER = (
    *_OLD_SOURCE_ORDER,
    "storage_provider_fixture_recovery_filter",
    "storage_provider_fixture_recovery_stage",
    "storage_provider_fixture_recovery",
    "storage_provider_fixture_recovery_program",
    "storage_provider_fixture_recovery_cgroup",
    "storage_provider_fixture_recovery_executor",
)
TRANSITION_SOURCE_ORDER = (
    *_NATIVE_SOURCE_ORDER,
    "storage_provider_fixture_initial_transition",
    "storage_provider_fixture_initial_transition_native",
)


class InitialCaptureTransitionError(ValueError):
    """Fixed refusal retaining the actual partial approval/exclusion/owner."""

    def __init__(self, retained: object | None = None) -> None:
        self.retained = retained
        super().__init__("initial-capture-transition-unverified")


def _require(value: object) -> None:
    if not value:
        raise InitialCaptureTransitionError


@dataclass(frozen=True, slots=True)
class ExpectedFailedCaptureActor:
    """Expected facts only; actual process selection is a kernel operation."""

    pid: int
    start_ticks: int


@dataclass(frozen=True, slots=True)
class InitialCaptureApprovalData:
    recovery_approval_sha256: str
    failed_capture_sha256: str
    failed_actor: ExpectedFailedCaptureActor
    transition_capture_sha256: str
    old_broker_disposition: Literal["restored-zero", "retained-one"]


def decode_initial_capture_approval(raw: bytes) -> InitialCaptureApprovalData:
    """Closed inert protected approval data; no acquisition or capability."""
    try:
        row = _load(raw, MAX_RECOVERY_APPROVAL_BYTES)
        _require(
            set(row)
            == {
                "schema_version",
                "kind",
                "recovery_approval_sha256",
                "failed_capture_sha256",
                "failed_actor",
                "transition_capture_sha256",
                "old_broker_disposition",
            }
        )
        _require(
            _canonical(row) == raw
            and type(row["schema_version"]) is int
            and row["schema_version"] == 1
        )
        _require(row["kind"] == "operator-fixture-initial-capture-approval")
        actor = row["failed_actor"]
        _require(type(actor) is dict and set(actor) == {"pid", "start_ticks"})
        pid, birth = _number(actor["pid"], 2), _number(actor["start_ticks"])
        _require(pid < 2**31)
        _require(
            type(row["old_broker_disposition"]) is str
            and row["old_broker_disposition"] in {"restored-zero", "retained-one"}
        )
        return InitialCaptureApprovalData(
            _sha(row["recovery_approval_sha256"]),
            _sha(row["failed_capture_sha256"]),
            ExpectedFailedCaptureActor(pid, birth),
            _sha(row["transition_capture_sha256"]),
            cast("Literal['restored-zero', 'retained-one']", row["old_broker_disposition"]),
        )
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError):
        raise InitialCaptureTransitionError from None


@dataclass(frozen=True, slots=True)
class _SourceFile:
    path: Path
    body: bytes
    digest: str
    identity: tuple[int, ...]
    ancestry: tuple[tuple[int, ...], ...]


class ProtectedInitialCaptureTransitionApproval(_Descriptors):
    """Current-process Root source binding; never a failed-process selector."""

    def __init__(self, recovery: ProtectedFixtureRecoveryApproval) -> None:
        super().__init__()
        self.recovery = recovery
        try:
            _root()
            _require(
                type(recovery) is ProtectedFixtureRecoveryApproval and recovery._pid == self._pid
            )
            recovery.validate()
            self.path = recovery.directory / "initial-capture-transition-approval.json"
            approved = self._source_file(self.path, MAX_RECOVERY_APPROVAL_BYTES)
            self.body, self.digest = approved.body, approved.digest
            self.data = decode_initial_capture_approval(self.body)
            _require(self.data.recovery_approval_sha256 == recovery.digest)
            self._approval_file = approved
            self._failed_capture, self._failed_files = self._failed_source()
            self._transition_capture, self._transition_files = self._current_source()
            plan = decode_operator_fixture_plan(self._read_local(recovery.old_plan_path, 16384))
            self._boot_id = plan.boot_id
            _require(
                self._read_proc(Path("/proc/sys/kernel/random/boot_id"), 64)
                == self._boot_id.encode() + b"\n"
            )
        except BaseException:  # noqa: BLE001 - actual partial ownership remains retained
            self._failed = True
            raise InitialCaptureTransitionError(self) from None

    def _source_file(self, path: Path, maximum: int) -> _SourceFile:
        descriptor, ancestry = self._open_path(path)
        try:
            info = self._inspect(descriptor)
            _require(
                info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) == _PROTECTED_MODE
                and 0 < info.st_size <= maximum
            )
            body = self._pread_known(descriptor, maximum)
            _require(len(body) == info.st_size)
            result = _SourceFile(
                path,
                body,
                hashlib.sha256(body).hexdigest(),
                _stamp(self._inspect(descriptor)),
                ancestry,
            )
        finally:
            self._retire((descriptor,))
        return result

    def _failed_source(self) -> tuple[_SourceFile, tuple[_SourceFile, ...]]:
        recovery = self.recovery
        capture = self._source_file(
            recovery.directory / "capture-r3.json", MAX_TRANSITION_CAPTURE_BYTES
        )
        _require(capture.digest == self.data.failed_capture_sha256)
        row = _load(capture.body, MAX_TRANSITION_CAPTURE_BYTES)
        _require(type(row["revision"]) is int and row["revision"] == _FAILED_REVISION)
        _require(
            row["base"] == str(recovery.directory)
            and row["recovery_id"] == recovery.data.recovery_id
        )
        unit = (
            f"hfcache-storage-recovery-test-{recovery.data.plan_id}-"
            f"{recovery.data.recovery_id}-r3.service"
        )
        _require(
            row["unit"] == unit
            and type(row["load_order"]) is list
            and tuple(row["load_order"]) == _NATIVE_SOURCE_ORDER
        )
        _require(set(row["sources"]) == {*_NATIVE_SOURCE_ORDER, "runner"})
        files = []
        for name in (*_NATIVE_SOURCE_ORDER, "runner"):
            path = (
                recovery.directory / "runner-r3.py"
                if name == "runner"
                else recovery.directory / "tcb-r3" / (name + ".py")
            )
            item = self._source_file(path, MAX_TRANSITION_SOURCE_BYTES)
            expected = row["sources"][name]
            _require(type(expected) is dict and set(expected) == {"path", "sha256", "bytes"})
            _require(
                item.digest == _sha(expected["sha256"])
                and len(item.body) == _number(expected["bytes"])
            )
            files.append(item)
        _require(sum(len(item.body) for item in files) <= MAX_TRANSITION_SOURCE_BYTES)
        _require(
            row["sources"]["storage_provider_fixture_recovery"]["sha256"]
            == "dc4d05cb1d96c7452e2f948da62eee106bc54dd204ec38dac144b57c6accd3ee"
        )
        _require(
            row["sources"]["runner"]["sha256"]
            == "af364a8759e996545c628a4ff54a38bfc99ee93879a1b6550a24df5153f8b9c9"
        )
        _require(
            row["approval_json"].encode() == recovery.body
            and hashlib.sha256(row["program_json"].encode()).hexdigest() == recovery.program_digest
        )
        return capture, tuple(files)

    def _current_source(self) -> tuple[_SourceFile, tuple[_SourceFile, ...]]:
        recovery = self.recovery
        capture = self._source_file(
            recovery.directory / "capture-initial-transition.json", MAX_TRANSITION_CAPTURE_BYTES
        )
        _require(capture.digest == self.data.transition_capture_sha256)
        row = _load(capture.body, MAX_TRANSITION_CAPTURE_BYTES)
        _require(
            set(row)
            == {
                "schema_version",
                "kind",
                "plan_id",
                "recovery_id",
                "base",
                "unit",
                "load_order",
                "sources",
                "runner_sha256",
                "recovery_approval_sha256",
                "failed_capture_sha256",
                "old_broker_disposition",
            }
        )
        _require(_canonical(row) == capture.body)
        _require(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _require(row["kind"] == "owned-native-initial-capture-transition-source")
        _require(
            row["plan_id"] == recovery.data.plan_id
            and row["recovery_id"] == recovery.data.recovery_id
            and row["base"] == str(recovery.directory)
        )
        _require(
            row["recovery_approval_sha256"] == recovery.digest
            and row["failed_capture_sha256"] == self.data.failed_capture_sha256
        )
        _require(row["old_broker_disposition"] == self.data.old_broker_disposition)
        unit = (
            f"hfcache-storage-initial-transition-test-{recovery.data.plan_id}-"
            f"{recovery.data.recovery_id}.service"
        )
        _require(
            row["unit"] == unit
            and type(row["load_order"]) is list
            and tuple(row["load_order"]) == TRANSITION_SOURCE_ORDER
        )
        _require(
            type(row["sources"]) is dict and set(row["sources"]) == set(TRANSITION_SOURCE_ORDER)
        )
        files = []
        # Every one of32 bodies is captured before any consumer may compile.
        # This class never compiles, imports or executes those captured bodies.
        for name in TRANSITION_SOURCE_ORDER:
            item = self._source_file(
                recovery.directory / "tcb-initial-transition" / (name + ".py"),
                MAX_TRANSITION_SOURCE_BYTES,
            )
            expected = row["sources"][name]
            _require(type(expected) is dict and set(expected) == {"sha256", "bytes"})
            _require(
                item.digest == _sha(expected["sha256"])
                and len(item.body) == _number(expected["bytes"])
            )
            files.append(item)
        runner = self._source_file(
            recovery.directory / "runner-initial-transition.py", MAX_TRANSITION_SOURCE_BYTES
        )
        _require(runner.digest == _sha(row["runner_sha256"]))
        files.append(runner)
        _require(sum(len(item.body) for item in files) <= MAX_TRANSITION_SOURCE_BYTES)
        return capture, tuple(files)

    def validate(self) -> None:
        self._pid_only()
        with self._mutex:
            self._healthy()
            try:
                _root()
                self.recovery.validate()
                _require(self.recovery._pid == self._pid)
                for expected in (
                    self._approval_file,
                    self._failed_capture,
                    *self._failed_files,
                    self._transition_capture,
                    *self._transition_files,
                ):
                    _require(
                        self._source_file(expected.path, MAX_TRANSITION_SOURCE_BYTES) == expected
                    )
                _require(
                    self._read_proc(Path("/proc/sys/kernel/random/boot_id"), 64)
                    == self._boot_id.encode() + b"\n"
                )
            except BaseException:  # noqa: BLE001 - actual partial ownership remains retained
                self._failed = True
                raise InitialCaptureTransitionError(self) from None

    def validate_actor(self) -> None:
        self._pid_only()
        self.validate()
        ProtectedFixtureRecoveryOwner._host(cast("Any", self))
        row = _load(self._transition_capture.body, MAX_TRANSITION_CAPTURE_BYTES)
        _require(
            self._read_proc(Path("/proc/self/cgroup"), 8192).decode().strip()
            == "0::/system.slice/" + row["unit"]
        )
        expected = [
            b"/usr/bin/python3.12",
            b"-I",
            b"-S",
            b"-B",
            os.fsencode(self.recovery.directory / "runner-initial-transition.py"),
        ]
        _require(
            self._read_proc(Path("/proc/self/cmdline"), 8192).rstrip(b"\0").split(b"\0") == expected
        )


class ProtectedInitialCaptureExclusion(_Descriptors):
    """Actual old-plan exclusive OFD; never recreated from a sidecar/token."""

    def __init__(self, approval: ProtectedFixtureRecoveryApproval) -> None:
        super().__init__()
        self.approval = approval
        self._token = object()
        self._holder: object | None = None
        self._directory = self._descriptor = -1
        self._locked = False

    @classmethod
    def acquire(
        cls, approval: ProtectedFixtureRecoveryApproval
    ) -> ProtectedInitialCaptureExclusion:
        owner = cls(approval)  # Actual owner exists before the first allocation.
        try:
            owner._acquire()
        except BaseException:  # noqa: BLE001 - actual partial ownership remains retained
            owner._failed = True
            raise InitialCaptureTransitionError(owner) from None
        return owner

    def _acquire_for_recovery_owner(self, owner: ProtectedFixtureRecoveryOwner) -> None:
        self._pid_only()
        _require(
            type(owner) is ProtectedFixtureRecoveryOwner and owner._transition_exclusion is self
        )
        _require(owner._pid == self._pid and owner.approval is self.approval)
        try:
            self._acquire()
            self._bind_recovery_owner(owner)
        except BaseException:  # noqa: BLE001 - actual partial ownership remains retained
            self._failed = True
            raise InitialCaptureTransitionError(self) from None

    def _acquire_for_transition(self, owner: ProtectedInitialCaptureTransition) -> None:
        self._pid_only()
        _require(type(owner) is ProtectedInitialCaptureTransition and owner._exclusion is self)
        _require(owner._pid == self._pid and owner.approval.recovery is self.approval)
        try:
            self._acquire()
            self._bind_transition(owner)
        except BaseException:  # noqa: BLE001 - actual partial ownership remains retained
            self._failed = True
            raise InitialCaptureTransitionError(self) from None

    def _acquire(self) -> None:
        self._healthy()
        _root()
        _require(
            type(self.approval) is ProtectedFixtureRecoveryApproval
            and self.approval._pid == self._pid
        )
        self.approval.validate()
        self._budget()
        self._directory, self._ancestry = self._open_io_directory(self.approval.base)
        self._directory_identity = _identity(self._inspect(self._directory))
        self._descriptor = self._allocate(
            os.open,
            TRANSITION_LOCK_NAME,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
            0o600,
            dir_fd=self._directory,
        )
        self._known(self._descriptor)
        info = self._inspect(self._descriptor)
        _require(
            info.st_uid == info.st_gid == 0
            and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == _LOCK_MODE
            and info.st_size == 0
        )
        self._identity = _stamp(info)[:6]
        fcntl.flock(self._descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self._locked = True
        os.fsync(self._descriptor)
        os.fsync(self._directory)
        self.validate()

    def _budget(self) -> None:
        """Measure every old name/byte before creating the one fixed lock."""
        body = self._read_local(self.approval.old_plan_path, 16384)
        _require(hashlib.sha256(body).hexdigest() == self.approval.old_plan_digest)
        plan = decode_operator_fixture_plan(body)
        paths: set[Path] = set()
        count = total = directories = 0
        stack = [self.approval.base]
        while stack:
            path = stack.pop()
            parent, _ = self._open_path(path, directory=True)
            try:
                directories += 1
                _require(directories <= _MAX_DIRECTORIES)
                for name in self._list(parent):
                    _require(re.fullmatch(r"[A-Za-z0-9_.-]+", name))
                    child = path / name
                    mount = self._local_mount(self._tables()[1], child)
                    descriptor = self._allocate(
                        os.open, name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent
                    )
                    facts = self._fdinfo(descriptor)
                    _require(_fd_metadata(facts).mount_id == mount.mount_id)
                    info = self._known(descriptor)
                    _require(not info.st_mode & 0o022)
                    if stat.S_ISDIR(info.st_mode):
                        _require(info.st_uid == 0)
                        stack.append(child)
                    else:
                        pair = (
                            child.parent == self.approval.directory / "ledger"
                            and child.name in {"00000001.json", "00000001.json.pending"}
                        )
                        _require(
                            stat.S_ISREG(info.st_mode) and info.st_uid in {0, plan.service_uid}
                        )
                        _require(info.st_nlink == 1 or (pair and info.st_nlink == _RETAINED_LINKS))
                        paths.add(child)
                        count += 1
                        total += info.st_size
                        _require(
                            count <= plan.limits.max_files
                            and total <= plan.limits.max_custody_bytes
                        )
                        self._owned[descriptor] = _identity(info)
                    self._retire((descriptor,))
            finally:
                self._retire((parent,))
        sidecars = sum(
            self.approval.directory / name not in paths
            for name in (*TRANSITION_SIDECARS, PRE_STOP_NAME)
        )
        new_lock = int(self.approval.base / TRANSITION_LOCK_NAME not in paths)
        _require(count + FUTURE_NAMES + sidecars + new_lock <= plan.limits.max_files)
        _require(total + FUTURE_BYTES + sidecars * 16384 <= plan.limits.max_custody_bytes)
        self._reserved_names = FUTURE_NAMES + sidecars + new_lock
        self._reserved_bytes = FUTURE_BYTES + sidecars * 16384

    def validate(self) -> None:
        self._pid_only()
        with self._mutex:
            self._healthy()
            try:
                _require(self._locked and self._descriptor >= 0)
                _require(_stamp(self._inspect(self._descriptor))[:6] == self._identity)
                _require(_identity(self._inspect(self._directory)) == self._directory_identity)
                named = os.stat(TRANSITION_LOCK_NAME, dir_fd=self._directory, follow_symlinks=False)
                _require(_stamp(named)[:6] == self._identity)
                raw = self._fdinfo(self._descriptor)
                locks = re.findall(
                    rb"^lock:\s+\d+: FLOCK\s+ADVISORY\s+WRITE\s+(\d+)\s+"
                    rb"([0-9a-f]+):([0-9a-f]+):(\d+)\s+0 EOF$",
                    raw,
                    re.MULTILINE,
                )
                _require(len(locks) == 1)
                pid, major, minor, inode = locks[0]
                _require(
                    (int(pid), int(major, 16), int(minor, 16), int(inode))
                    == (
                        self._pid,
                        os.major(self._identity[0]),
                        os.minor(self._identity[0]),
                        self._identity[1],
                    )
                )
                _require(fcntl.fcntl(self._descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR)
                self._matches(self._descriptor)
            except BaseException:  # noqa: BLE001 - actual partial ownership remains retained
                self._failed = True
                if self._descriptor in self._owned:
                    self._lose(self._descriptor)
                raise InitialCaptureTransitionError(self) from None

    def _bind_recovery_owner(self, owner: ProtectedFixtureRecoveryOwner) -> None:
        self._pid_only()
        with self._mutex:
            self.validate()
            _require(type(owner) is ProtectedFixtureRecoveryOwner and owner._pid == self._pid)
            _require(
                owner.approval is self.approval
                and owner._transition_exclusion is self
                and self._holder is None
            )
            self._holder = owner

    def _bind_transition(self, owner: ProtectedInitialCaptureTransition) -> None:
        self._pid_only()
        with self._mutex:
            self.validate()
            _require(type(owner) is ProtectedInitialCaptureTransition and owner._pid == self._pid)
            _require(
                owner.approval.recovery is self.approval
                and owner._exclusion is self
                and self._holder is None
            )
            self._holder = owner

    def validate_recovery_owner(self, owner: ProtectedFixtureRecoveryOwner) -> None:
        self._pid_only()
        with self._mutex:
            _require(self._holder is owner and type(owner) is ProtectedFixtureRecoveryOwner)
            _require(owner._pid == self._pid and owner._transition_exclusion is self)
            self.validate()

    @contextmanager
    def commit_guard(self, owner: object) -> Generator[None]:
        self._pid_only()
        with self._mutex:
            self._healthy()
            _require(self._holder is not None and self._holder is owner and self._locked)
            _require(
                type(owner) in {ProtectedFixtureRecoveryOwner, ProtectedInitialCaptureTransition}
            )
            if type(owner) is ProtectedInitialCaptureTransition:
                cast("ProtectedInitialCaptureTransition", owner)._known_state()
            else:
                cast("ProtectedFixtureRecoveryOwner", owner)._healthy()
            yield  # Pure local PID/token/registry state; no filesystem/SQL/CLI.
            self._healthy()
            _require(self._holder is not None and self._holder is owner and self._locked)
            if type(owner) is ProtectedInitialCaptureTransition:
                cast("ProtectedInitialCaptureTransition", owner)._known_state()
            else:
                cast("ProtectedFixtureRecoveryOwner", owner)._healthy()

    def _close_after_recovery_owner(self, owner: ProtectedFixtureRecoveryOwner) -> None:
        self._pid_only()
        with self._mutex:
            self.validate_recovery_owner(owner)
            _require(
                owner._closed and not owner._owned and not owner._uncertain and not owner._opaque
            )
            _require(owner._original_pin == owner._recovery_pin == -1)
            _require(
                owner._release_raw is not None
                and owner._old_fence is not None
                and owner._absence is not None
            )
            self._retire((self._directory,))
            self._directory = -1
            self._retire((self._descriptor,))  # Actual independent exclusion last.
            self._descriptor, self._locked, self._closed = -1, False, True


_BEFORE_KEYS = {
    "schema_version",
    "kind",
    "recovery_id",
    "approval_sha256",
    "old_scope",
    "original_process",
    "failed_process",
    "transition_process",
    "failed_source",
    "source",
    "failed_cgroup",
    "physical_parent_identity",
    "partial_record",
    "original_pin",
    "inherited_recovery_pin",
    "transition_lock",
    "old_broker",
    "mount",
    "underlay",
    "views",
    "fd_census",
    "counters",
}


@dataclass(frozen=True, slots=True)
class FixtureInitialCaptureBefore:
    """Closed inert pre-stop evidence; no fence/continuation or work authority."""

    body: bytes
    digest: str


def decode_initial_capture_before(raw: bytes) -> FixtureInitialCaptureBefore:
    """Strict data only; a decoded record can never request or permit a stop."""
    try:
        row = _load(raw, 16384)
        _require(set(row) == _BEFORE_KEYS and _canonical(row) == raw)
        _require(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _require(row["kind"] == "operator-fixture-initial-capture-before")
        _require(
            type(row["recovery_id"]) is str and re.fullmatch(r"[a-f0-9]{32}", row["recovery_id"])
        )
        _sha(row["approval_sha256"])
        scope = _history._scope(row["old_scope"])
        original = _history._process(row["original_process"])
        failed = _history._process(row["failed_process"])
        current = _history._process(row["transition_process"])
        _require(len({original.pid, failed.pid, current.pid}) == 3)
        failed_source = _history._source(row["failed_source"])
        source = _history._source(row["source"])
        _require(
            failed_source.unit
            == f"hfcache-storage-recovery-test-{scope.plan_id}-{row['recovery_id']}-r3.service"
        )
        _require(
            source.unit
            == (
                f"hfcache-storage-initial-transition-test-{scope.plan_id}-"
                f"{row['recovery_id']}.service"
            )
        )
        _require(failed_source.program_sha256 == source.program_sha256)
        _history._pin(row["original_pin"], creator=original.pid)
        _history._pin(row["inherited_recovery_pin"], creator=failed.pid, root=True)
        _history._pin(row["transition_lock"], creator=current.pid, root=True)
        _history._identity(row["physical_parent_identity"], directory=True)
        group = _history._object(
            row["failed_cgroup"], {"path", "identity", "parent_identity", "frozen"}
        )
        _require(
            _history._path(group["path"]) == PurePosixPath("/system.slice") / failed_source.unit
        )
        _history._identity(group["identity"], directory=True)
        _history._identity(group["parent_identity"], directory=True)
        _require(type(group["frozen"]) is int and group["frozen"] == 1)
        broker = _history._object(row["old_broker"], {"identity", "frozen", "hold_source_sha256"})
        _history._identity(broker["identity"], directory=True)
        _require(type(broker["frozen"]) is int and broker["frozen"] == 1)
        _sha(broker["hold_source_sha256"])
        partial = _history._object(
            row["partial_record"],
            {"sequence", "ledger_sha256", "body_sha256", "size", "identity", "names"},
        )
        _require(type(partial["sequence"]) is int and partial["sequence"] == 1)
        _history._number(partial["size"], 1, 16384)
        _history._identity(partial["identity"], root=True, mode=0o400, links=2)
        _sha(partial["ledger_sha256"])
        _sha(partial["body_sha256"])
        _require(
            type(partial["names"]) is list
            and partial["names"] == ["00000001.json", "00000001.json.pending"]
        )
        underlay = _history._object(row["underlay"], {"identity", "mount_id", "flags"})
        _history._identity(underlay["identity"], directory=True)
        _history._number(underlay["mount_id"], 1, 2**32 - 1)
        _require(
            type(underlay["flags"]) is int
            and underlay["flags"] == os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        _history._views(row["views"])
        census = _history._object(
            row["fd_census"], {"failed_sha256", "original_sha256", "maps_sha256"}
        )
        for value in census.values():
            _sha(value)
        _history._counters(row["counters"], 1)
        mount = _history._mount(row["mount"])
        _require(
            mount.mount_point
            == PurePosixPath(f"/run/hfcache-stage3-fixture-{scope.plan_id}/managed/binding-0")
        )
        return FixtureInitialCaptureBefore(raw, hashlib.sha256(_PRE_STOP_DOMAIN + raw).hexdigest())
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError):
        raise InitialCaptureTransitionError from None


def encode_initial_capture_before(value: object) -> bytes:
    """Encode only inert evidence; no native owner accepts parsed data as proof."""
    raw = _canonical(value)
    decode_initial_capture_before(raw)
    return raw


@dataclass(frozen=True, slots=True)
class _ActorDescriptor:
    """Observed inert census entry, never a descriptor selector or grant."""

    number: int
    role: str
    target: str
    fdinfo: bytes


@dataclass(frozen=True, slots=True)
class _ExpectedActorDescriptor:
    role: str
    target: str
    mount_id: int
    inode: int
    flags: int
    position: int = 0
    creator: int | None = None
    device: int | None = None
    pidfd_pid: int | None = None


def _classify_actor_descriptor(
    number: int, target: str, raw: bytes, expected: tuple[_ExpectedActorDescriptor, ...]
) -> _ActorDescriptor:
    """Closed failed-R3 FD grammar over already native-qualified expectations.

    It parses facts only. The live owner derives the expectations from held
    local descriptors, actual cgroup census and immutable approved source.
    """
    facts = _fd_metadata(raw)
    values = {}
    for line in raw.splitlines():
        key, _, value = line.partition(b":")
        _require(key not in values)
        values[key] = value.strip()
    matches = [
        value
        for value in expected
        if value.target == target
        and (facts.mount_id, facts.inode, facts.flags & ~0o100000, int(values[b"pos"]))
        == (value.mount_id, value.inode, value.flags, value.position)
    ]
    _require(len(matches) == 1)
    chosen = matches[0]
    keys = {b"pos", b"flags", b"mnt_id", b"ino"}
    if chosen.creator is not None:
        keys.add(b"lock")
        lock = re.fullmatch(
            rb"[0-9]+: FLOCK\s+ADVISORY\s+WRITE\s+([0-9]+)\s+"
            rb"([0-9a-f]+):([0-9a-f]+):([0-9]+)\s+0 EOF",
            values.get(b"lock", b""),
        )
        _require(lock is not None and chosen.device is not None)
        if lock is None or chosen.device is None:
            raise InitialCaptureTransitionError
        pid, major, minor, inode = lock.groups()
        _require(
            (int(pid), int(major, 16), int(minor, 16), int(inode))
            == (chosen.creator, os.major(chosen.device), os.minor(chosen.device), chosen.inode)
        )
    if chosen.pidfd_pid is not None:
        keys |= {b"Pid", b"NSpid"}
        _require(values.get(b"Pid") == values.get(b"NSpid") == str(chosen.pidfd_pid).encode())
    _require(set(values) == keys)
    if chosen.role == "stdin":
        _require(number == 0)
    elif chosen.role in {"stdout", "stderr"}:
        _require(number == (1 if chosen.role == "stdout" else 2))
    else:
        _require(number > 2)
    return _ActorDescriptor(number, chosen.role, target, raw)


class _InitialTransitionKernel(ProtectedFixtureRecoveryOwner):
    """Actual private kernel owner; exact-type ordinary SDK receivers refuse it.

    No inherited capture/ordinary capability is called or reconstructed. This
    owner reuses bounded metadata/library primitives while retaining each new
    descriptor before its first inspection and each child before allocation.
    """

    def __init__(self, transition: ProtectedInitialCaptureTransition) -> None:
        _require(type(transition) is ProtectedInitialCaptureTransition)
        _require(type(transition.approval) is ProtectedInitialCaptureTransitionApproval)
        _require(transition._pid == transition.approval._pid == os.getpid())
        super().__init__(transition.approval.recovery)
        self.transition = transition
        self._failed_actor_pidfd = self._failed_directory = -1
        self._failed_procs = self._failed_threads = self._failed_events = -1
        self._failed_freeze = self._failed_freeze_state = self._failed_kill = -1
        self._failed_frozen_requested = self._failed_stopping = False
        self._native_captured = False
        self._failed_fence: FailedCaptureActorFence | None = None
        self._role_expectations: tuple[_ExpectedActorDescriptor, ...] = ()
        self._failed_inventory: tuple[_ActorDescriptor, ...] = ()
        self._before_file = self._publication_directory = -1
        self._before_record: FixtureInitialCaptureBefore | None = None
        self._publication_attempts: dict[str, int] = {}
        self._publication_records: dict[str, tuple[int, bytes]] = {}
        self._old_restore_requested = False
        self._old_restored = False
        self._old_status = self._old_status_parent = -1
        self._transition_file = -1
        self._transition_record: _history.FixtureInitialCaptureTransition | None = None

    def _current(self) -> None:
        self._healthy()
        _require(type(self.transition) is ProtectedInitialCaptureTransition)
        _require(self.transition._kernel is self and self.transition._pid == self._pid)
        self.transition._known_state()
        self.transition.approval.validate_actor()
        exclusion = self.transition._exclusion
        _require(type(exclusion) is ProtectedInitialCaptureExclusion)
        if exclusion is None:
            raise InitialCaptureTransitionError(self.transition)
        exclusion.validate()
        self.transition._known_state()

    def _prepare_old_kernel(self) -> None:
        self._host()
        self._original = self._read_original()
        self.scope = RecoveryScope(self._original.scope, self.approval.data.recovery_id)
        self._host_mountinfo, _ = self._open_path(Path("/proc/1/mountinfo"), kernel=True)
        self._self_mountinfo, _ = self._open_path(Path(f"/proc/{self._pid}/mountinfo"), kernel=True)
        self._unit_path = Path("/sys/fs/cgroup/system.slice") / (
            f"hfcache-storage-provider-test-{self.approval.data.plan_id}.service"
        )
        self._broker_path = self._unit_path / "broker"
        hierarchy = self._local_mount(self._tables()[1], self._unit_path, kernel=True)
        _require(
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
        self._parent_identity = _identity(self._inspect(self._parent))
        _require(self._parent_identity == self._original.parent_identity)
        self._broker, _ = self._open_path(self._broker_path, directory=True, kernel=True)
        self._broker_identity = _identity(self._inspect(self._broker))
        self._parent_procs = self._open_control(self._unit_path / "cgroup.procs")
        self._parent_threads = self._open_control(self._unit_path / "cgroup.threads")
        self._parent_events = self._open_control(self._unit_path / "cgroup.events")
        self._broker_procs = self._open_control(self._broker_path / "cgroup.procs")
        self._broker_threads = self._open_control(self._broker_path / "cgroup.threads")
        actual = self._derive_old_pid()
        self._old_pidfd = self._allocate(os.pidfd_open, actual, 0)
        self._known(self._old_pidfd)
        self._freeze = self._open_control(self._broker_path / "cgroup.freeze", writable=True)
        self._freeze_state = self._open_control(self._broker_path / "cgroup.freeze")
        self._freeze_events = self._open_control(self._broker_path / "cgroup.events")
        self._old_kill = self._open_control(self._broker_path / "cgroup.kill", writable=True)
        self._abandoned_name = (
            f"fixture-{self.approval.data.attempt_id}-unmount-export-{self._original.cleanup_id}"
        )
        self._abandoned, _ = self._open_path(
            self._unit_path / self._abandoned_name, directory=True, kernel=True
        )
        self._abandoned_identity = _identity(self._inspect(self._abandoned))
        # This route observes an already frozen predecessor; it never requests
        # or invents that historical freeze or applies the R3 FD grammar to it.
        _require(self._read_control(self._freeze_state).strip() == b"1")
        self._frozen = True
        self._check_frozen()
        self._original_inventory = self._old_inventory()
        lock = _load(self._original.admission.body, 16384)["body"]["lease"]
        self._original_identity = tuple(
            lock[name] for name in ("device", "inode", "mode", "uid", "gid", "nlink")
        )

    def _prepare_partial_pair(self) -> None:
        self._ledger, _ = self._open_io_directory(self.approval.directory / "ledger")
        names = ("00000001.json", "00000001.json.pending")
        _require(self._list(self._ledger) == names)
        descriptors = []
        ledger_mount = _fd_metadata(self._fdinfo(self._ledger)).mount_id
        for name in names:
            descriptor = self._allocate(
                os.open,
                name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                dir_fd=self._ledger,
            )
            descriptors.append(descriptor)
            facts = _fd_metadata(self._fdinfo(descriptor))
            _require(facts.mount_id == ledger_mount)
            info = self._known(descriptor)
            _require(
                stat.S_ISREG(info.st_mode)
                and info.st_uid == info.st_gid == 0
                and stat.S_IMODE(info.st_mode) == 0o400
                and info.st_nlink == 2
                and 0 < info.st_size <= 16384
            )
        first, pending = descriptors
        _require(_stamp(self._inspect(first)) == _stamp(self._inspect(pending)))
        self._partial_identity = _stamp(self._inspect(first))
        self._partial_body = self._pread_known(first, 16384)
        _require(self._pread_known(pending, 16384) == self._partial_body)
        self._partial_record = decode_recovery_event(self._partial_body)
        row = _load(self._partial_body, 16384)
        _require(
            self._partial_record.sequence == 1
            and self._partial_record.phase == "captured"
            and self._partial_record.scope == self.scope
            and row["previous_sha256"] == "0" * 64
            and row["approval_sha256"] == self.approval.digest
            and row["recovery_id"] == self.approval.data.recovery_id
        )
        self._partial_file = first
        self._partial_pending = pending
        self._inputs, self._inputs_ancestry = self._open_io_directory(
            self.approval.directory / "inputs"
        )
        _require(not self._list(self._inputs))
        _require(stat.S_IMODE(self._inspect(self._inputs).st_mode) == 0o700)
        self._inputs_identity = _identity(self._inspect(self._inputs))
        self._publication_directory, self._publication_ancestry = self._open_io_directory(
            self.approval.directory
        )
        _require(PRE_STOP_NAME not in self._list(self._publication_directory))

    def _prepare_failed_kernel(self) -> None:
        row = _load(self.transition.approval._failed_capture.body, MAX_TRANSITION_CAPTURE_BYTES)
        self._failed_unit_path = self._unit_path.parent / row["unit"]
        _require(
            self._local_mount(self._tables()[1], self._failed_unit_path, kernel=True)
            == self._cgroup_mount
        )
        self._failed_directory, self._failed_ancestry = self._open_path(
            self._failed_unit_path, directory=True, kernel=True
        )
        self._failed_identity = _identity(self._inspect(self._failed_directory))
        self._failed_procs = self._open_control(self._failed_unit_path / "cgroup.procs")
        self._failed_threads = self._open_control(self._failed_unit_path / "cgroup.threads")
        self._failed_events = self._open_control(self._failed_unit_path / "cgroup.events")
        self._failed_freeze = self._open_control(
            self._failed_unit_path / "cgroup.freeze", writable=True
        )
        self._failed_freeze_state = self._open_control(self._failed_unit_path / "cgroup.freeze")
        self._failed_kill = self._open_control(
            self._failed_unit_path / "cgroup.kill", writable=True
        )
        # Derive from the exact qualified physical cgroup before pidfd_open.
        self._failed_pid = self._derive_failed_pid()
        self._failed_actor_pidfd = self._allocate(os.pidfd_open, self._failed_pid, 0)
        self._known(self._failed_actor_pidfd)
        self._failed_birth = self._birth(self._failed_pid)
        _require(self._failed_birth == self.transition.approval.data.failed_actor.start_ticks)
        self._failed_process()
        _require(self._read_control(self._failed_freeze_state).strip() == b"0")
        self._prepare_library()

    def _derive_failed_pid(self) -> int:
        procs = self._read_control(self._failed_procs).split()
        threads = self._read_control(self._failed_threads).split()
        _require(len(procs) == 1 and procs == threads and procs[0].isdigit())
        actual = int(procs[0])
        _require(actual == self.transition.approval.data.failed_actor.pid)
        return actual

    def _failed_process(self) -> None:
        self._healthy()
        _require(self._derive_failed_pid() == self._failed_pid)
        self._live(self._failed_actor_pidfd)
        _require(self._birth(self._failed_pid) == self._failed_birth)
        process = Path(f"/proc/{self._failed_pid}")
        _require(self._list(process / "task") == (str(self._failed_pid),))
        _require(
            not self._read_proc(process / "task" / str(self._failed_pid) / "children", 4096).strip()
        )
        _require(
            self._read_proc(process / "cgroup", 8192).strip()
            == ("0::/" + str(self._failed_unit_path.relative_to("/sys/fs/cgroup"))).encode()
        )
        status = {}
        for line in self._read_proc(process / "status", 65536).splitlines():
            key, _, value = line.partition(b":")
            _require(key not in status)
            status[key] = value.split()
        _require(status[b"Uid"] == status[b"Gid"] == [b"0"] * 4)
        _require(status[b"Threads"] == [b"1"] and status[b"NoNewPrivs"] == [b"1"])
        for name in ("cgroup", "ipc", "mnt", "net", "pid", "user", "uts"):
            one = os.stat(f"/proc/1/ns/{name}")
            actual = os.stat(process / "ns" / name)
            _require((one.st_dev, one.st_ino) == (actual.st_dev, actual.st_ino))
        _require(
            self._read_proc(process / "cmdline", 8192).rstrip(b"\0").split(b"\0")
            == [
                b"/usr/bin/python3.12",
                b"-I",
                b"-S",
                b"-B",
                os.fsencode(self.approval.directory / "runner-r3.py"),
            ]
        )
        for name, expected in (("cwd", "/"), ("root", "/"), ("exe", "/usr/bin/python3.12")):
            _require(os.readlink(process / name) == expected)
        self._matches(self._failed_directory)
        _require(_identity(self._inspect(self._failed_directory)) == self._failed_identity)
        for name in self._list(self._failed_directory):
            _require(
                not stat.S_ISDIR(
                    os.stat(name, dir_fd=self._failed_directory, follow_symlinks=False).st_mode
                )
            )
        _require(
            self._read_proc(Path("/proc/sys/kernel/random/boot_id"), 64)
            == self.transition.approval._boot_id.encode() + b"\n"
        )

    def _failed_frozen(self) -> None:
        self._failed_process()
        _require(self._failed_frozen_requested)
        _require(self._read_control(self._failed_freeze_state).strip() == b"1")
        event = self._events_dict(self._read_control(self._failed_events))
        _require(event.get(b"frozen") == event.get(b"populated") == b"1")
        self._check_frozen()

    def _freeze_failed(self) -> None:
        self._current()
        self._failed_process()
        _require(not self._failed_frozen_requested)
        _require(self._read_control(self._failed_freeze_state).strip() == b"0")
        before = self._events_dict(self._read_control(self._failed_events))
        _require(before.get(b"frozen") == b"0" and before.get(b"populated") == b"1")
        self._failed_frozen_requested = True  # Before the possibly effective write.
        self._write_native_control(self._failed_freeze, b"1")
        deadline = time.monotonic() + 5
        while True:
            self._failed_process()
            event = self._events_dict(self._read_control(self._failed_events))
            if event.get(b"frozen") == b"1":
                self._failed_frozen()
                return
            _require(event.get(b"frozen") == b"0" and event.get(b"populated") == b"1")
            _require(time.monotonic() < deadline)
            time.sleep(0.01)

    def _expect_fd(  # noqa: PLR0913 - closed native role dimensions
        self,
        role: str,
        path: Path,
        flags: int,
        *,
        descriptor: int | None = None,
        position: int = 0,
        creator: int | None = None,
    ) -> _ExpectedActorDescriptor:
        if descriptor is None:
            descriptor, _ = self._open_path(path, directory=bool(flags & os.O_PATH), kernel=True)
        facts = _fd_metadata(self._fdinfo(descriptor))
        info = self._inspect(descriptor)
        return _ExpectedActorDescriptor(
            role,
            str(path),
            facts.mount_id,
            facts.inode,
            flags,
            position,
            creator,
            info.st_dev if creator is not None else None,
        )

    def _prepare_role_expectations(self) -> None:
        ro = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        rw = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        wr = os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        directory = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        expected = []
        for role, path, descriptor in (
            ("system-slice", self._unit_path.parent, self._system_slice),
            ("original-unit", self._unit_path, self._parent),
            ("original-broker", self._broker_path, self._broker),
            ("abandoned", self._unit_path / self._abandoned_name, self._abandoned),
            ("inputs", self.approval.directory / "inputs", self._inputs),
            ("ledger", self.approval.directory / "ledger", self._ledger),
        ):
            expected.append(self._expect_fd(role, path, directory, descriptor=descriptor))
        for role, path, descriptor, flags, position in (
            ("parent-procs", self._unit_path / "cgroup.procs", self._parent_procs, ro, 0),
            ("parent-threads", self._unit_path / "cgroup.threads", self._parent_threads, ro, 0),
            ("parent-events", self._unit_path / "cgroup.events", self._parent_events, ro, 0),
            ("broker-procs", self._broker_path / "cgroup.procs", self._broker_procs, ro, 0),
            ("broker-threads", self._broker_path / "cgroup.threads", self._broker_threads, ro, 0),
            ("broker-freeze-write", self._broker_path / "cgroup.freeze", self._freeze, wr, 1),
            ("broker-freeze-read", self._broker_path / "cgroup.freeze", self._freeze_state, ro, 0),
            ("broker-kill", self._broker_path / "cgroup.kill", self._old_kill, wr, 0),
            ("broker-events", self._broker_path / "cgroup.events", self._freeze_events, ro, 0),
            ("host-mountinfo", Path("/proc/1/mountinfo"), self._host_mountinfo, ro, 0),
            (
                "partial-record",
                self.approval.directory / "ledger/00000001.json.pending",
                self._partial_pending,
                os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                len(self._partial_body),
            ),
        ):
            expected.append(
                self._expect_fd(role, path, flags, descriptor=descriptor, position=position)
            )
        self._diagnostic_descriptors: dict[str, int] = {}
        for role, path, flags in (
            ("failed-mountinfo", Path(f"/proc/{self._failed_pid}/mountinfo"), ro),
            ("observation", self.approval.directory / "observation-r3.json", rw),
            ("result", self.approval.directory / "result-r3.json", rw),
            ("qualification", self.approval.directory / "service-qualification-r3.json", rw),
            ("libc", Path("/usr/lib64/libc.so.6"), ro),
        ):
            descriptor, _ = self._open_path(path, kernel=True)
            expected.append(self._expect_fd(role, path, flags, descriptor=descriptor))
            if role in {"observation", "result", "qualification"}:
                self._diagnostic_descriptors[role] = descriptor
        base, _ = self._open_io_directory(self.approval.base)
        base_mount = _fd_metadata(self._fdinfo(base)).mount_id
        original = self._allocate(os.open, "fixture.lock", rw, dir_fd=base)
        original_facts = _fd_metadata(self._fdinfo(original))
        _require(original_facts.mount_id == base_mount)
        self._known(original)
        _require(_stamp(self._inspect(original))[:6] == self._original_identity)
        expected.append(
            self._expect_fd(
                "original-pin",
                self.approval.base / "fixture.lock",
                rw,
                descriptor=original,
                creator=self.approval.data.old_pid,
            )
        )
        recovery, _ = self._open_path(self.approval.recovery_lock_path, writable=True)
        info = self._inspect(recovery)
        _require(info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600)
        self._recovery_identity = _stamp(info)[:6]
        expected.append(
            self._expect_fd(
                "failed-recovery-pin",
                self.approval.recovery_lock_path,
                rw,
                descriptor=recovery,
                creator=self._failed_pid,
            )
        )
        facts = _load(self._original.facts_json, 16384)["target"]
        expected.append(
            _ExpectedActorDescriptor(
                "underlay",
                str(self._original.mount.mount_point),
                facts["mount_id"],
                facts["identity"][1],
                directory,
            )
        )
        for role, pid, descriptor in (
            ("original-pidfd", self.approval.data.old_pid, self._old_pidfd),
            ("failed-pidfd", self._failed_pid, self._failed_actor_pidfd),
        ):
            info = _fd_metadata(self._fdinfo(descriptor))
            expected.append(
                _ExpectedActorDescriptor(
                    role,
                    "anon_inode:[pidfd]",
                    info.mount_id,
                    info.inode,
                    os.O_RDWR | os.O_CLOEXEC,
                    pidfd_pid=pid,
                )
            )
        # Only inherited standard streams may be unmounted pipe/devtmpfs FDs.
        _, rows = self._tables()
        dev = [row for row in rows if row.mount_point == PurePosixPath("/dev")]
        _require(len(dev) == 1 and dev[0].filesystem_type == "devtmpfs")
        _require(not any(row.mount_point.is_relative_to("/dev/null") for row in rows))
        parent = os.stat("/dev", follow_symlinks=False)
        _require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == 0 and not parent.st_mode & 0o022)
        null = os.stat("/dev/null", follow_symlinks=False)
        _require(
            stat.S_ISCHR(null.st_mode) and null.st_uid == 0 and null.st_rdev == os.makedev(1, 3)
        )
        expected.append(
            _ExpectedActorDescriptor(
                "stdin", "/dev/null", dev[0].mount_id, null.st_ino, os.O_RDONLY
            )
        )
        # stdout/stderr exact pipe identities are established by the current
        # frozen singleton census; arbitrary additional pipe roles are refused.
        for number, role in ((1, "stdout"), (2, "stderr")):
            raw = self._fdinfo(number, process=self._failed_pid)
            info = _fd_metadata(raw)
            target = os.readlink(f"/proc/{self._failed_pid}/fd/{number}")
            _require(re.fullmatch(r"pipe:\[[0-9]+\]", target))
            expected.append(
                _ExpectedActorDescriptor(role, target, info.mount_id, info.inode, os.O_WRONLY)
            )
        _require(
            len(expected) == _FAILED_DESCRIPTOR_COUNT
            and len({item.role for item in expected}) == _FAILED_DESCRIPTOR_COUNT
        )
        self._role_expectations = tuple(expected)

    def _census_failed(self) -> tuple[_ActorDescriptor, ...]:
        self._failed_frozen()
        first, rows = self._tables()
        nfs_ids = {row.mount_id for row in rows if row.filesystem_type in {"nfs", "nfs4"}}
        nfs_devices = {row.device for row in rows if row.filesystem_type in {"nfs", "nfs4"}}
        names = self._list(Path(f"/proc/{self._failed_pid}/fd"))
        _require(len(names) == _FAILED_DESCRIPTOR_COUNT and all(name.isdigit() for name in names))
        values = []
        for name in sorted(names, key=int):
            raw = self._fdinfo(int(name), process=self._failed_pid)
            _require(_fd_metadata(raw).mount_id not in nfs_ids)
            target = os.readlink(f"/proc/{self._failed_pid}/fd/{name}")
            values.append(
                _classify_actor_descriptor(int(name), target, raw, self._role_expectations)
            )
        _require(len({entry.role for entry in values}) == len(self._role_expectations))
        maps = self._read_proc(Path(f"/proc/{self._failed_pid}/maps"), 1024 * 1024)
        for line in maps.splitlines():
            fields = line.split(None, 5)
            _require(len(fields) >= 5)
            major, separator, minor = fields[3].partition(b":")
            _require(separator and re.fullmatch(rb"[0-9a-f]+", major + minor))
            device = int(major, 16), int(minor, 16)
            _require(device not in nfs_devices)
            _require(
                device == (0, 0)
                or device
                in {
                    row.device
                    for row in rows
                    if row.filesystem_type
                    in {"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"}
                }
            )
        _require(names == self._list(Path(f"/proc/{self._failed_pid}/fd")))
        _require(
            tuple(entry.fdinfo for entry in values)
            == tuple(self._fdinfo(entry.number, process=self._failed_pid) for entry in values)
        )
        _require(self._tables()[0] == first)
        _require(self._read_proc(Path(f"/proc/{self._failed_pid}/maps"), 1024 * 1024) == maps)
        self._failed_maps = maps
        self._qualify_failed_outputs()
        self._failed_inventory_sha256 = hashlib.sha256(
            _canonical(
                {
                    "descriptors": [
                        asdict(entry) | {"fdinfo": entry.fdinfo.decode()} for entry in values
                    ],
                    "diagnostics": self._failed_status_hashes,
                }
            )
        ).hexdigest()
        self._failed_frozen()
        return tuple(values)

    def _qualify_failed_outputs(self) -> None:
        """Frozen source-loop observations corroborate, never grant, custody."""
        bodies = {}
        for role, size in (("observation", 16384), ("result", 131072), ("qualification", 32768)):
            descriptor = self._diagnostic_descriptors[role]
            info = self._inspect(descriptor)
            _require(
                info.st_nlink == 1 and info.st_size == size and stat.S_IMODE(info.st_mode) == 0o600
            )
            bodies[role] = self._pread_known(descriptor, size)
        status = _load(bodies["observation"].rstrip(b" "), 16384)
        _require(
            set(status)
            == {
                "state",
                "phase",
                "sequence",
                "supervisor_pid",
                "stop_requested",
                "failure",
                "scope",
            }
        )
        _require(status["state"] == "held" and status["phase"] == "actual-native-old-owner-capture")
        _require(status["failure"] == "FixtureRecoveryError")
        _require(
            type(status["supervisor_pid"]) is int and status["supervisor_pid"] == self._failed_pid
        )
        _number(status["sequence"])
        _require(type(status["stop_requested"]) is bool)
        _require(
            status["scope"] == "one failed first-share native recovery only; no new plan/SQL/Ready"
        )
        _require(bodies["result"] == b" " * 131072)
        qualifications = _load(bodies["qualification"].rstrip(b" "), 32768)
        _require(set(qualifications) == {"old", "supervisor"})
        for role, pid, birth, unit in (
            (
                "old",
                self.approval.data.old_pid,
                self.approval.data.old_start_ticks,
                self._unit_path.name,
            ),
            ("supervisor", self._failed_pid, self._failed_birth, self._failed_unit_path.name),
        ):
            row = qualifications[role]
            _require(
                type(row) is dict and set(row) == {"argv", "properties", "pid_birth", "raw_stdout"}
            )
            _require(type(row["pid_birth"]) is int and row["pid_birth"] == birth)
            expected = {
                "MainPID": str(pid),
                "ControlGroup": "/system.slice/" + unit,
                "Type": "exec",
                "Restart": "no",
                "RuntimeMaxUSec": "infinity",
                "TimeoutStopUSec": "infinity",
                "WatchdogUSec": "0",
                "SendSIGKILL": "no",
                "ActiveState": "active",
                "SubState": "running",
            }
            _require(row["properties"] == expected)
            _require(
                row["argv"]
                == [
                    "/usr/bin/systemctl",
                    "show",
                    unit,
                    "--no-pager",
                    "--property=" + ",".join(expected),
                ]
            )
            _require(type(row["raw_stdout"]) is str)
            observed = {}
            for line in row["raw_stdout"].splitlines():
                key, separator, value = line.partition("=")
                _require(separator and key not in observed)
                observed[key] = value
            _require(observed == expected)
        self._failed_status_hashes = {
            name: hashlib.sha256(body).hexdigest() for name, body in bodies.items()
        }

    def _get_failed_fd(self, descriptor: int) -> int:
        _require(self._library is not None)
        library = cast("Any", self._library)
        result = library.pidfd_getfd(self._failed_actor_pidfd, descriptor, 0)
        _require(result >= 0)
        return result

    def _transfer(self, inventory: tuple[_ActorDescriptor, ...]) -> None:
        by_role = {entry.role: entry for entry in inventory}
        for role, field, creator, identity in (
            ("original-pin", "_original_pin", self.approval.data.old_pid, self._original_identity),
            ("failed-recovery-pin", "_recovery_pin", self._failed_pid, self._recovery_identity),
        ):
            donor = by_role[role]
            self._pin(donor.number, creator=creator, expected=identity, process=self._failed_pid)
            descriptor = self._allocate(self._get_failed_fd, donor.number)
            setattr(self, field, descriptor)  # Actual owner retained BEFORE inspection.
            self._pin(descriptor, creator=creator, expected=identity)
            _require(self._fdinfo(donor.number, process=self._failed_pid) == donor.fdinfo)
        self._underlay = self._allocate(self._get_failed_fd, by_role["underlay"].number)
        self._check_underlay()
        _require(self._census_failed() == inventory)

    def _bound_with_inherited_pin(self) -> bytes:
        self._pin(self._recovery_pin, creator=self._failed_pid, expected=self._recovery_identity)
        return self._bound_original()

    def _bound_original(self) -> bytes:
        first, rows = self._tables()
        self._pin(
            self._original_pin, creator=self.approval.data.old_pid, expected=self._original_identity
        )
        self._check_underlay()
        _require(self._tables()[0] == first)
        original = self._original
        observed = verify_nfs_mount(
            rows, original.approval.bindings[0], original.mount.mount_point, expected_root="/"
        ).mount
        _require(
            observed == original.mount
            and "addr=" + original.prepared_ipv4 in observed.super_options
        )
        local = tuple(row for row in rows if row.mount_id != observed.mount_id)
        chain = _lineage(local, Path(original.mount.mount_point))
        facts = _load(original.facts_json, 16384)
        geometry = [[_record_value(row) for row in chain], [_record_value(row) for row in chain]]
        _require(
            hashlib.sha256(
                b"hfcache-fixture-target-geometry-v1\0" + _canonical(geometry).rstrip(b"\n")
            ).hexdigest()
            == facts["geometry_digest"]
        )
        return first

    def _old_hold(self) -> tuple[tuple[int, bytes], ...]:
        """Exact immutable predecessor HOLD source plus actual live metadata."""
        self._check_old_process()
        self._check_old_layout()
        _require(self._read_original() == self._original)
        expected_runner = dict(self._original.raw_hashes)[str(self.approval.base / "runner.py")]
        _require(
            hashlib.sha256(
                self._read_local(self.approval.base / "runner.py", MAX_TRANSITION_SOURCE_BYTES)
            ).hexdigest()
            == expected_runner
        )
        raw = self._read_old_hold_snapshot()
        self._validate_old_hold_snapshot(raw)
        return self._old_metadata_inventory()

    def _validate_old_hold_snapshot(self, raw: bytes) -> None:
        row = _load(raw.rstrip(b" "), 16384)
        _require(
            set(row)
            == {
                "status",
                "phase",
                "sequence",
                "binding_index",
                "controller_pid",
                "monotonic",
                "failure",
                "stop_requested",
                "attempts_completed",
                "scope",
            }
        )
        _require(row["status"] == "held" and row["phase"] == "held:prepare-cleanup-observe")
        _require(row["failure"] == "controller-prerequisite-or-custody-held")
        _require(type(row["binding_index"]) is int and row["binding_index"] == 0)
        _require(type(row["attempts_completed"]) is int and row["attempts_completed"] == 0)
        _require(
            type(row["controller_pid"]) is int
            and row["controller_pid"] == self.approval.data.old_pid
        )
        _number(row["sequence"])
        _require(type(row["stop_requested"]) is bool)
        _require(
            type(row["monotonic"]) in {int, float}
            and math.isfinite(row["monotonic"])
            and row["monotonic"] >= 0
        )
        _require(
            row["scope"]
            == "control NFS component only; no payload writes/SQL/full Stage3 acceptance"
        )

    def _read_old_hold_snapshot(self) -> bytes:
        self._healthy()
        if self._old_status < 0:
            self._old_status_parent, _ = self._open_io_directory(self.approval.base)
            mount = _fd_metadata(self._fdinfo(self._old_status_parent)).mount_id
            self._old_status = self._allocate(
                os.open,
                "observation.json",
                os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=self._old_status_parent,
            )
            _require(_fd_metadata(self._fdinfo(self._old_status)).mount_id == mount)
            info = self._known(self._old_status)
            self._old_status_core = _identity(info)
            # This one protected status role is intentionally mutable. Its
            # times may change in the immutable runner's 1s HOLD loop; its
            # identity, link count, mode, owner and fixed size may not change.
            self._owned[self._old_status] = self._old_status_core
        self._old_status_shape()
        for _sample in range(3):
            first = self._pread_known(self._old_status, 16384)
            self._old_status_shape()
            second = self._pread_known(self._old_status, 16384)
            self._old_status_shape()
            if first != second:
                continue
            try:
                self._validate_old_hold_snapshot(first)
            except (ValueError, TypeError, KeyError, UnicodeError, RecursionError, OverflowError):
                continue
            return first
        raise InitialCaptureTransitionError(self.transition)

    def _old_status_shape(self) -> None:
        self._healthy()
        try:
            info = self._inspect(self._old_status)
            _require(_identity(info) == self._old_status_core)
            _require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600)
            _require(
                info.st_uid == info.st_gid == 0 and info.st_nlink == 1 and info.st_size == 16384
            )
            named = os.stat(
                "observation.json", dir_fd=self._old_status_parent, follow_symlinks=False
            )
            _require(_identity(named) == self._old_status_core)
            _require(named.st_nlink == 1 and named.st_size == 16384)

        except BaseException:  # noqa: BLE001 - a protected mutable-role drift never repairs itself
            self._failed = True
            raise InitialCaptureTransitionError(self.transition) from None

    def _sync_preserved_pair(self) -> None:
        self._validate_partial_pair()
        for descriptor in (self._partial_file, self._partial_pending, self._ledger):
            self._matches(descriptor)
            try:
                os.fsync(descriptor)
                self._matches(descriptor)
            except BaseException:  # noqa: BLE001 - no retry or cleanup after sync ambiguity
                self._lose(descriptor)
                raise InitialCaptureTransitionError(self.transition) from None
        self._validate_partial_pair()

    def _restore_old_hold(self, fence: FailedCaptureActorFence) -> None:
        _require(type(fence) is FailedCaptureActorFence and self._failed_fence is fence)
        fence.validate()
        _require(not self._old_restore_requested and not self._old_restored)
        _require(self.transition.approval.data.old_broker_disposition == "restored-zero")
        self._bound_with_inherited_pin()
        self._check_frozen()
        self._old_hold()
        self._sync_preserved_pair()
        self._old_restore_requested = True  # Before the actual possibly effective write.
        self._write_native_control(self._freeze, b"0")
        deadline = time.monotonic() + 5
        while True:
            self._check_old_process()
            events = self._events_dict(self._read_control(self._freeze_events))
            if events.get(b"frozen") == b"0":
                _require(events.get(b"populated") == b"1")
                _require(self._read_control(self._freeze_state).strip() == b"0")
                self._old_hold()
                self._bound_with_inherited_pin()
                fence.validate()
                self._old_restored = True
                return
            _require(events.get(b"frozen") == b"1" and events.get(b"populated") == b"1")
            _require(time.monotonic() < deadline)
            time.sleep(0.01)

    def capture_failed_actor(self) -> None:
        self._current()
        self._prepare_old_kernel()
        self._prepare_partial_pair()
        self._prepare_failed_kernel()
        self._freeze_failed()
        self._prepare_role_expectations()
        inventory = self._census_failed()
        self._transfer(inventory)
        self._bound_with_inherited_pin()
        _require(self._old_inventory() == self._original_inventory)
        self._failed_inventory = inventory
        self._native_captured = True

    def _complete_transition(self, fence: FailedCaptureActorFence) -> None:
        _require(self._transition_record is None and self._recovery_pin >= 0)
        self._restore_old_hold(fence)
        _require(self._old_restored)
        self._sync_preserved_pair()
        old_inventory = self._old_hold()
        table = self._bound_with_inherited_pin()
        _require(self._read_control(self._freeze_state).strip() == b"0")
        _require(self._events_dict(self._read_control(self._freeze_events)).get(b"frozen") == b"0")
        if self._before_record is None:
            raise InitialCaptureTransitionError(self.transition)
        before = _load(self._before_record.body, 16384)
        raw = _history.encode_fixture_initial_capture_transition(
            {
                "schema_version": 1,
                "kind": "operator-fixture-initial-capture-transition",
                "recovery_id": self.scope.recovery_id,
                "approval_sha256": self.approval.digest,
                "old_scope": asdict(self._original.scope),
                "original_process": before["original_process"],
                "failed_process": before["failed_process"],
                "transition_process": before["transition_process"],
                "failed_source": before["failed_source"],
                "failed_cgroup": {
                    "path": before["failed_cgroup"]["path"],
                    "identity": list(self._failed_identity),
                    "parent_identity": list(self._system_slice_identity),
                    "state": "removed",
                    "fence_evidence_sha256": fence.digest,
                },
                "physical_parent_identity": list(self._parent_identity),
                "partial_record": before["partial_record"],
                "original_pin": before["original_pin"],
                "inherited_recovery_pin": before["inherited_recovery_pin"],
                "transition_lock": before["transition_lock"],
                "mount": before["mount"],
                "old_broker": {
                    "identity": list(self._broker_identity),
                    "disposition": "restored-zero",
                    "before_frozen": 1,
                    "after_frozen": 0,
                    "hold_source_sha256": before["old_broker"]["hold_source_sha256"],
                },
                "views": {
                    "host_sha256": hashlib.sha256(table).hexdigest(),
                    "self_sha256": hashlib.sha256(table).hexdigest(),
                },
                "fd_census": {
                    "failed_sha256": self._failed_inventory_sha256,
                    "original_sha256": hashlib.sha256(
                        _canonical([(fd, body.decode()) for fd, body in old_inventory])
                    ).hexdigest(),
                },
                "counters": before["counters"],
            }
        )
        self._transition_file = self._publish_sidecar(TRANSITION_SIDECARS[0], raw)
        self._transition_record = _history.decode_fixture_initial_capture_transition(raw)
        fence.validate()
        self._sync_preserved_pair()
        self._old_hold()
        self._bound_with_inherited_pin()
        self._validate_sidecar(TRANSITION_SIDECARS[0])
        # ONLY the inherited R3 recovery alias may close here. The global
        # original alias and actual transition exclusion survive fresh capture.
        retiring = self._recovery_pin
        self._retire((retiring,))
        self._recovery_pin = -1

    def _continuation_ready(self) -> None:
        self._current()
        _require(self._old_restored and self._old_restore_requested)
        _require(self._recovery_pin == -1 and self._transition_record is not None)
        _require(type(self._failed_fence) is FailedCaptureActorFence)
        if self._failed_fence is None:
            raise InitialCaptureTransitionError(self.transition)
        self._failed_fence.validate()
        self._validate_before_stop()
        self._validate_sidecar(TRANSITION_SIDECARS[0])
        self._validate_partial_pair()
        self._old_hold()
        self._bound_original()
        _require(self._read_control(self._freeze_state).strip() == b"0")
        event = self._events_dict(self._read_control(self._freeze_events))
        _require(event.get(b"frozen") == b"0" and event.get(b"populated") == b"1")

    def _write_native_control(self, descriptor: int, value: bytes) -> None:
        self._healthy()
        self._matches(descriptor)
        try:
            _require(os.write(descriptor, value) == len(value))
            self._matches(descriptor)
        except BaseException:  # noqa: BLE001 - observed native write ambiguity poisons the slot
            self._lose(descriptor)
            raise InitialCaptureTransitionError(self.transition) from None

    def _validate_native(self) -> None:
        self._current()
        _require(self._native_captured and not self._failed_stopping)
        self._bound_with_inherited_pin()
        _require(self._census_failed() == self._failed_inventory)
        _require(self._old_inventory() == self._original_inventory)
        self._validate_partial_pair()

    def _validate_partial_pair(self) -> None:
        _require(self._list(self._ledger) == ("00000001.json", "00000001.json.pending"))
        for descriptor, name in (
            (self._partial_file, "00000001.json"),
            (self._partial_pending, "00000001.json.pending"),
        ):
            self._matches(descriptor)
            _require(_stamp(self._inspect(descriptor)) == self._partial_identity)
            _require(self._pread_known(descriptor, 16384) == self._partial_body)
            _require(
                _stamp(os.stat(name, dir_fd=self._ledger, follow_symlinks=False))
                == self._partial_identity
            )
        _require(not self._list(self._inputs))

    def _source_projection(self, *, failed: bool) -> dict[str, object]:
        approval = self.transition.approval
        captured = approval._failed_capture if failed else approval._transition_capture
        row = _load(captured.body, MAX_TRANSITION_CAPTURE_BYTES)
        return {
            "capture_sha256": captured.digest,
            "runner_sha256": row["sources"]["runner"]["sha256"] if failed else row["runner_sha256"],
            "owner_sha256": row["sources"][
                "storage_provider_fixture_recovery"
                if failed
                else "storage_provider_fixture_initial_transition_native"
            ]["sha256"],
            "program_sha256": self.approval.program_digest,
            "unit": row["unit"],
        }

    def _before_body(self) -> bytes:
        self._validate_native()
        table = self._bound_with_inherited_pin()
        raw_original = self._pin(
            self._original_pin, creator=self.approval.data.old_pid, expected=self._original_identity
        )
        raw_recovery = self._pin(
            self._recovery_pin, creator=self._failed_pid, expected=self._recovery_identity
        )
        exclusion = self.transition._exclusion
        _require(exclusion is not None)
        if exclusion is None:
            raise InitialCaptureTransitionError(self.transition)
        exclusion.validate()
        raw_transition = exclusion._fdinfo(exclusion._descriptor)
        pin_identity = exclusion._inspect(exclusion._descriptor)
        underlay = _fd_metadata(self._fdinfo(self._underlay))
        old_sha = dict(self._original.raw_hashes)[str(self.approval.base / "runner.py")]
        raw = _canonical(
            {
                "schema_version": 1,
                "kind": "operator-fixture-initial-capture-before",
                "recovery_id": self.approval.data.recovery_id,
                "approval_sha256": self.transition.approval.digest,
                "old_scope": asdict(self._original.scope),
                "original_process": {
                    "pid": self.approval.data.old_pid,
                    "start_ticks": self.approval.data.old_start_ticks,
                },
                "failed_process": {"pid": self._failed_pid, "start_ticks": self._failed_birth},
                "transition_process": {"pid": self._pid, "start_ticks": self._birth(self._pid)},
                "failed_source": self._source_projection(failed=True),
                "source": self._source_projection(failed=False),
                "failed_cgroup": {
                    "path": "/" + str(self._failed_unit_path.relative_to("/sys/fs/cgroup")),
                    "identity": self._failed_identity,
                    "parent_identity": self._system_slice_identity,
                    "frozen": 1,
                },
                "physical_parent_identity": self._parent_identity,
                "partial_record": {
                    "sequence": 1,
                    "ledger_sha256": self._partial_record.digest,
                    "body_sha256": hashlib.sha256(self._partial_body).hexdigest(),
                    "size": len(self._partial_body),
                    "identity": self._partial_identity[:6],
                    "names": ["00000001.json", "00000001.json.pending"],
                },
                "original_pin": {
                    "identity": self._original_identity,
                    "creator_pid": self.approval.data.old_pid,
                    "fdinfo_sha256": hashlib.sha256(raw_original).hexdigest(),
                },
                "inherited_recovery_pin": {
                    "identity": self._recovery_identity,
                    "creator_pid": self._failed_pid,
                    "fdinfo_sha256": hashlib.sha256(raw_recovery).hexdigest(),
                },
                "transition_lock": {
                    "identity": _stamp(pin_identity)[:6],
                    "creator_pid": self._pid,
                    "fdinfo_sha256": hashlib.sha256(raw_transition).hexdigest(),
                },
                "old_broker": {
                    "identity": self._broker_identity,
                    "frozen": 1,
                    "hold_source_sha256": old_sha,
                },
                "mount": {
                    **asdict(self._original.mount),
                    "root": str(self._original.mount.root),
                    "mount_point": str(self._original.mount.mount_point),
                },
                "underlay": {
                    "identity": _identity(self._inspect(self._underlay)),
                    "mount_id": underlay.mount_id,
                    "flags": underlay.flags,
                },
                "views": {
                    "host_sha256": hashlib.sha256(table).hexdigest(),
                    "self_sha256": hashlib.sha256(table).hexdigest(),
                },
                "fd_census": {
                    "failed_sha256": self._failed_inventory_sha256,
                    "original_sha256": hashlib.sha256(
                        _canonical([(fd, raw.decode()) for fd, raw in self._original_inventory])
                    ).hexdigest(),
                    "maps_sha256": hashlib.sha256(self._failed_maps).hexdigest(),
                },
                "counters": {
                    "ledger_events_used": 1,
                    "max_ledger_events": 32,
                    "recovery_helpers_used": 0,
                    "max_recovery_helpers": 2,
                },
            }
        )
        decode_initial_capture_before(raw)
        return raw

    def _publish_sidecar(self, name: str, raw: bytes) -> int:
        """Fixed three-role O_EXCL publication; unknown attempts never replay."""
        self._healthy()
        _require(name in {*TRANSITION_SIDECARS, PRE_STOP_NAME})
        _require(name not in self._publication_attempts and 0 < len(raw) <= 16384)
        mount = _fd_metadata(self._fdinfo(self._publication_directory)).mount_id
        descriptor = self._allocate(
            os.open,
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
            0o400,
            dir_fd=self._publication_directory,
        )
        self._publication_attempts[name] = descriptor
        if name == PRE_STOP_NAME:
            self._before_file = descriptor  # Retained even before first metadata.
        _require(_fd_metadata(self._fdinfo(descriptor)).mount_id == mount)
        info = self._known(descriptor)
        _require(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and info.st_uid == info.st_gid == 0
            and stat.S_IMODE(info.st_mode) == 0o400
            and info.st_size == 0
        )
        core = _identity(info)
        try:
            _require(os.write(descriptor, raw) == len(raw))
            os.fsync(descriptor)
            _require(_identity(self._known(descriptor)) == core)
            os.fsync(self._publication_directory)
        except BaseException:  # noqa: BLE001 - publication uncertainty retains every pin
            self._lose(descriptor)
            raise InitialCaptureTransitionError(self.transition) from None
        reader = self._allocate(
            os.open,
            name,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
            dir_fd=self._publication_directory,
        )
        _require(_fd_metadata(self._fdinfo(reader)).mount_id == mount)
        _require(_identity(self._known(reader)) == core)
        _require(self._pread_known(reader, 16384) == raw)
        self._retire((descriptor,))
        self._publication_attempts[name] = reader
        self._publication_records[name] = (reader, raw)
        self._validate_sidecar(name)
        return reader

    def _publish_before_stop(self) -> None:
        _require(self._before_record is None and self._before_file < 0)
        raw = self._before_body()
        self._before_file = self._publish_sidecar(PRE_STOP_NAME, raw)
        self._before_record = decode_initial_capture_before(raw)
        self._validate_before_stop()

    def _validate_sidecar(self, name: str) -> None:
        self._healthy()
        _require(name in self._publication_records)
        descriptor, raw = self._publication_records[name]
        _require(self._publication_attempts.get(name) == descriptor)
        info = self._inspect(descriptor)
        _require(info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o400)
        _require(self._pread_known(descriptor, 16384) == raw)
        _require(
            _stamp(os.stat(name, dir_fd=self._publication_directory, follow_symlinks=False))
            == _stamp(info)
        )

    def _validate_before_stop(self) -> None:
        _require(self._before_record is not None and self._before_file >= 0)
        if self._before_record is None:
            raise InitialCaptureTransitionError(self.transition)
        info = self._inspect(self._before_file)
        _require(info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o400)
        _require(self._pread_known(self._before_file, 16384) == self._before_record.body)
        _require(
            _stamp(
                os.stat(PRE_STOP_NAME, dir_fd=self._publication_directory, follow_symlinks=False)
            )
            == _stamp(info)
        )

    def _failed_generation(self) -> str | None:
        self._current()
        _require(self._failed_stopping and self._native_captured)
        self._matches(self._failed_actor_pidfd)
        poller = select.poll()
        poller.register(self._failed_actor_pidfd, select.POLLIN | select.POLLHUP | select.POLLERR)
        ready = poller.poll(0)
        _require(
            ready
            and all(
                mask & select.POLLIN and not mask & (select.POLLERR | select.POLLNVAL)
                for _, mask in ready
            )
        )
        state = self._control_generation(
            self._failed_directory, self._failed_procs, self._failed_threads, self._failed_events
        )
        self._matches(self._system_slice)
        _require(_identity(self._inspect(self._system_slice)) == self._system_slice_identity)
        try:
            named = os.stat(
                self._failed_unit_path.name, dir_fd=self._system_slice, follow_symlinks=False
            )
        except FileNotFoundError:
            if state == "empty":
                return None
            _require(state == "removed")
        else:
            _require(_identity(named) == self._failed_identity and state == "empty")
            for name in self._list(self._failed_directory):
                _require(
                    not stat.S_ISDIR(
                        os.stat(name, dir_fd=self._failed_directory, follow_symlinks=False).st_mode
                    )
                )
        if state == "empty":
            return None
        _require(
            self._control_generation(
                self._failed_directory,
                self._failed_procs,
                self._failed_threads,
                self._failed_events,
            )
            == "removed"
        )
        return "removed"

    def _failed_terminal(self) -> str | None:
        state = self._failed_generation()
        self._bound_with_inherited_pin()
        _require(self._old_inventory() == self._original_inventory)
        self._validate_partial_pair()
        self._validate_before_stop()
        return state

    def fence_failed_actor(self) -> FailedCaptureActorFence | None:
        self._healthy()
        if self._failed_fence is not None:
            self._failed_fence.validate()
            return self._failed_fence
        if not self._failed_stopping:
            self._validate_native()
            self._publish_before_stop()
            self._validate_native()
            self._validate_before_stop()
            self._failed_stopping = True  # No automatic replay after write ambiguity.
            self._write_native_control(self._failed_kill, b"1")
        self._matches(self._failed_actor_pidfd)
        poller = select.poll()
        poller.register(self._failed_actor_pidfd, select.POLLIN | select.POLLHUP | select.POLLERR)
        if not poller.poll(0):
            return None
        state = self._failed_terminal()
        if state is None:
            return None
        fence = FailedCaptureActorFence(self.transition, state, _key=self.transition._token)
        self._failed_fence = fence
        return fence


class FailedCaptureActorFence:
    """Process-local R3-only pidfd/recursive kernel end proof, never old stop."""

    def __init__(
        self, transition: ProtectedInitialCaptureTransition, state: str, *, _key: object
    ) -> None:
        _require(type(transition) is ProtectedInitialCaptureTransition)
        _require(_key is transition._token and transition._kernel is not None)
        kernel = transition._kernel
        _require(kernel is not None and kernel._failed_stopping and state == "removed")
        if kernel is None:
            raise InitialCaptureTransitionError(transition)
        self._transition, self._key, self._pid = transition, _key, os.getpid()
        self._state = state
        _require(kernel._before_record is not None)
        if kernel._before_record is None:
            raise InitialCaptureTransitionError(transition)
        self._body = _canonical(
            {
                "before_sha256": kernel._before_record.digest,
                "process": {"pid": kernel._failed_pid, "start_ticks": kernel._failed_birth},
                "cgroup": {
                    "path": "/" + str(kernel._failed_unit_path.relative_to("/sys/fs/cgroup")),
                    "identity": kernel._failed_identity,
                    "parent_identity": kernel._system_slice_identity,
                    "state": "removed",
                },
            }
        )
        self._digest = hashlib.sha256(
            b"hfcache-fixture-failed-initial-capture-fence-v1\0" + self._body
        ).hexdigest()

    @property
    def body(self) -> bytes:
        return self._body

    @property
    def digest(self) -> str:
        return self._digest

    def validate(self) -> None:
        transition = self._transition
        transition._pid_only()  # Before taking either possibly inherited mutex.
        _require(self._pid == os.getpid())
        with transition._mutex:
            kernel = transition._kernel
            _require(type(kernel) is _InitialTransitionKernel)
            if kernel is None:
                raise InitialCaptureTransitionError(transition)
            with kernel._mutex:
                transition._healthy()
                _require(self._key is transition._token and kernel._failed_fence is self)
                _require(kernel._failed_generation() == self._state)
                kernel._validate_before_stop()

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        transition = self._transition
        transition._pid_only()
        _require(self._pid == os.getpid())
        with transition._mutex:
            kernel = transition._kernel
            _require(type(kernel) is _InitialTransitionKernel)
            if kernel is None:
                raise InitialCaptureTransitionError(transition)
            with kernel._mutex:
                transition._known_state()
                kernel._healthy()
                _require(self._key is transition._token and kernel._failed_fence is self)
                yield
                transition._known_state()
                kernel._healthy()
                _require(kernel._failed_fence is self)


class ProtectedInitialCaptureTransition(_Descriptors):
    """Actual source/exclusion and failed-actor custody; no effect grant."""

    def __init__(self, approval: ProtectedInitialCaptureTransitionApproval) -> None:
        super().__init__()
        self.approval = approval
        self._token = object()
        self._exclusion: ProtectedInitialCaptureExclusion | None = None
        self._source_and_exclusion_prepared = False
        self._kernel: _InitialTransitionKernel | None = None
        self._continuation_key = object()
        self._continuation: InitialCaptureContinuation | None = None

    @classmethod
    def prepare(
        cls, approval: ProtectedInitialCaptureTransitionApproval
    ) -> ProtectedInitialCaptureTransition:
        owner = cls(approval)  # Retained before source/descriptor acquisition.
        try:
            owner._prepare()
        except BaseException:  # noqa: BLE001 - actual partial ownership remains retained
            owner._failed = True
            raise InitialCaptureTransitionError(owner) from None
        return owner

    def _prepare(self) -> None:
        self._healthy()
        _root()
        _require(
            type(self.approval) is ProtectedInitialCaptureTransitionApproval
            and self.approval._pid == self._pid
        )
        self.approval.validate_actor()
        # The retained-one recapture branch has not been implemented/qualified.
        # It remains a representable approval value, never an operational bypass.
        _require(self.approval.data.old_broker_disposition == "restored-zero")
        self._exclusion = ProtectedInitialCaptureExclusion(self.approval.recovery)
        self._exclusion._acquire_for_transition(self)  # Parent retains child BEFORE acquisition.
        self._source_and_exclusion_prepared = True

    def _known_state(self) -> None:
        """Pure local health of the actual retained child graph, before IO."""
        self._healthy()
        _require(type(self._exclusion) is ProtectedInitialCaptureExclusion)
        if self._exclusion is None:
            raise InitialCaptureTransitionError(self)
        self._exclusion._healthy()
        holder = self._exclusion._holder
        if holder is not self:
            continuation = self._continuation
            _require(type(continuation) is InitialCaptureContinuation)
            if continuation is None:
                raise InitialCaptureTransitionError(self)
            continuation._known_join(holder)
        if self._kernel is not None:
            _require(type(self._kernel) is _InitialTransitionKernel)
            self._kernel._healthy()

    def validate_prepared(self) -> None:
        self._pid_only()
        with self._mutex:
            self._healthy()
            _require(self._source_and_exclusion_prepared and self._exclusion is not None)
            self._known_state()
            self.approval.validate_actor()
            if self._exclusion is None:
                raise InitialCaptureTransitionError(self)
            self._exclusion.validate()
            _require(self._exclusion._holder is self)

    def capture_failed_actor(self) -> None:
        """Freeze/census and retain actual R3 pins/underlay; never H or stop.

        Any ambiguous operation keeps this exact parent, child and exclusion.
        There is no cleanup, thaw, descriptor-number retry or history factory.
        """
        self._pid_only()
        with self._mutex:
            self._healthy()
            _require(self._kernel is None)
            try:
                self.validate_prepared()
                self._kernel = _InitialTransitionKernel(self)
                self._kernel.capture_failed_actor()
            except BaseException:  # noqa: BLE001 - retain all actual native owners
                self._failed = True
                if self._kernel is not None:
                    self._kernel._failed = True
                raise InitialCaptureTransitionError(self) from None

    def fence_failed_actor(self) -> FailedCaptureActorFence | None:
        """Request only exact retained R3 end; None keeps all native custody.

        A non-child pidfd end plus recursive empty/qualified removed-generation
        proof is required. The original actor/mount/pins stay held unchanged.
        """
        self._pid_only()
        with self._mutex:
            self._healthy()
            _require(type(self._kernel) is _InitialTransitionKernel)
            if self._kernel is None:
                raise InitialCaptureTransitionError(self)
            with self._kernel._mutex:
                try:
                    return self._kernel.fence_failed_actor()
                except BaseException:  # noqa: BLE001 - retain all actual native owners
                    self._failed = self._kernel._failed = True
                    raise InitialCaptureTransitionError(self) from None

    def complete_initial_capture_transition(
        self, fence: FailedCaptureActorFence
    ) -> InitialCaptureContinuation:
        self._pid_only()
        with self._mutex:
            self._known_state()
            _require(self._continuation is None and type(fence) is FailedCaptureActorFence)
            kernel = self._kernel
            _require(type(kernel) is _InitialTransitionKernel)
            if kernel is None:
                raise InitialCaptureTransitionError(self)
            with kernel._mutex:
                try:
                    _require(kernel._failed_fence is fence and fence._transition is self)
                    kernel._complete_transition(fence)
                    continuation = InitialCaptureContinuation(self, _key=self._continuation_key)
                    self._continuation = continuation
                    return continuation  # noqa: TRY300 - ordered native transition remains retained
                except BaseException:  # noqa: BLE001 - every original pin remains held on ambiguity
                    self._failed = kernel._failed = True
                    raise InitialCaptureTransitionError(self) from None


class InitialCaptureContinuation:
    """One-use actual handoff; neither JSON nor source facts construct it."""

    def __init__(self, transition: ProtectedInitialCaptureTransition, *, _key: object) -> None:
        _require(type(transition) is ProtectedInitialCaptureTransition)
        transition._known_state()
        _require(_key is transition._continuation_key and transition._continuation is None)
        kernel = transition._kernel
        _require(type(kernel) is _InitialTransitionKernel)
        if kernel is None:
            raise InitialCaptureTransitionError(transition)
        kernel._continuation_ready()
        self._transition, self._key, self._pid = transition, _key, os.getpid()
        self._owner: ProtectedFixtureRecoveryOwner | None = None
        self._consumed = self._captured = self._closed = False

    def _known_join(self, owner: object) -> None:
        _require(os.getpid() == self._pid and self._key is self._transition._continuation_key)
        _require(self._transition._continuation is self and not self._closed)
        _require(type(owner) is ProtectedFixtureRecoveryOwner and owner is self._owner)
        concrete = cast("ProtectedFixtureRecoveryOwner", owner)
        _require(concrete._pid == self._pid and concrete._initial_continuation is self)
        _require(concrete._transition_exclusion is self._transition._exclusion)
        _require(self._consumed)
        if concrete._closed:
            _require(
                not concrete._failed
                and not concrete._owned
                and not concrete._uncertain
                and not concrete._opaque
            )
            _require(
                concrete._original_pin == concrete._recovery_pin == -1
                and concrete._release_raw is not None
            )
        else:
            concrete._healthy()

    def _pid_only(self) -> None:
        _require(os.getpid() == self._pid)

    def _validate_registered(self, owner: ProtectedFixtureRecoveryOwner) -> None:
        self._pid_only()
        self._known_join(owner)
        owner._healthy()
        self._transition._known_state()
        _require(owner.approval is self._transition.approval.recovery)
        exclusion = self._transition._exclusion
        _require(type(exclusion) is ProtectedInitialCaptureExclusion)
        if exclusion is None:
            raise InitialCaptureTransitionError(self._transition)
        exclusion.validate_recovery_owner(owner)

    def _begin_capture(self, owner: ProtectedFixtureRecoveryOwner) -> None:
        self._pid_only()
        transition = self._transition
        transition._known_state()
        _require(type(owner) is ProtectedFixtureRecoveryOwner and owner._pid == self._pid)
        _require(transition._continuation is self and self._key is transition._continuation_key)
        _require(not self._consumed and not self._closed and self._owner is None)
        _require(not owner._owned and not owner._uncertain and not owner._opaque)
        _require(
            owner.approval is transition.approval.recovery and owner._initial_continuation is self
        )
        kernel, exclusion = transition._kernel, transition._exclusion
        _require(
            type(kernel) is _InitialTransitionKernel
            and type(exclusion) is ProtectedInitialCaptureExclusion
        )
        if kernel is None or exclusion is None:
            raise InitialCaptureTransitionError(transition)
        kernel._continuation_ready()
        with exclusion._mutex:
            exclusion.validate()
            _require(exclusion._holder is transition)
            self._owner, self._consumed = owner, True  # BEFORE any new-owner allocation.
            owner._transition_exclusion = exclusion
            exclusion._holder = owner  # SAME actual OFD; never a second flock/skip flag.
            self._validate_registered(owner)

    def _allow_preserved_pair(
        self, owner: ProtectedFixtureRecoveryOwner, path: Path, info: os.stat_result
    ) -> None:
        self._known_join(owner)
        _require(not self._captured)
        kernel = self._transition._kernel
        _require(type(kernel) is _InitialTransitionKernel)
        if kernel is None:
            raise InitialCaptureTransitionError(self._transition)
        kernel._healthy()
        _require(path.parent == owner.approval.directory / "ledger")
        _require(path.name in {"00000001.json", "00000001.json.pending"})
        _require(_stamp(info) == kernel._partial_identity)

    def _seed_existing_head(self, owner: ProtectedFixtureRecoveryOwner) -> None:
        self._validate_registered(owner)
        _require(not self._captured and owner._events == 0 and owner._previous == "0" * 64)
        kernel = self._transition._kernel
        if kernel is None:
            raise InitialCaptureTransitionError(self._transition)
        _require(owner._original == kernel._original)
        _require(owner._parent_identity == kernel._parent_identity)
        _require(owner._original_identity == kernel._original_identity)
        _require(owner._recovery_identity == kernel._recovery_identity)
        _require(owner._original_pin >= 0 and owner._recovery_pin >= 0 and owner._underlay >= 0)
        owner._check_frozen()
        owner._binding()  # Actual current self-created RecoveryOFD + exact NFS binding.
        _require(
            _identity(owner._inspect(owner._ledger)) == _identity(kernel._inspect(kernel._ledger))
        )
        kernel._sync_preserved_pair()
        _require(owner._list(owner._ledger) == ("00000001.json", "00000001.json.pending"))
        owner._events, owner._previous = 1, kernel._partial_record.digest

    def _finish_capture(self, owner: ProtectedFixtureRecoveryOwner) -> None:
        self._validate_registered(owner)
        _require(not self._captured and owner._events == 2)
        kernel = self._transition._kernel
        if kernel is None or kernel._transition_record is None:
            raise InitialCaptureTransitionError(self._transition)
        owner._validate_captured()
        head = decode_recovery_event(owner._last_event_raw)
        row = _load(head.canonical_bytes, 16384)
        _require(head.sequence == 2 and head.phase == "captured")
        _require(row["previous_sha256"] == kernel._partial_record.digest)
        _require(row["facts"] == {"inventory_sha256": owner._old_inventory_digest})
        table = owner._binding()
        exclusion = self._transition._exclusion
        if exclusion is None:
            raise InitialCaptureTransitionError(self._transition)
        source = kernel._source_projection(failed=False)
        capture = _load(
            self._transition.approval._transition_capture.body, MAX_TRANSITION_CAPTURE_BYTES
        )
        source["owner_sha256"] = capture["sources"]["storage_provider_fixture_recovery"]["sha256"]
        original = owner._pin(
            owner._original_pin,
            creator=owner.approval.data.old_pid,
            expected=owner._original_identity,
        )
        recovery = owner._pin(
            owner._recovery_pin, creator=self._pid, expected=owner._recovery_identity
        )
        raw = _history.encode_fixture_initial_capture_recaptured(
            {
                "schema_version": 1,
                "kind": "operator-fixture-initial-capture-recaptured",
                "recovery_id": owner.scope.recovery_id,
                "approval_sha256": owner.approval.digest,
                "old_scope": asdict(owner.scope.old_scope),
                "transition_sha256": kernel._transition_record.digest,
                "process": {"pid": self._pid, "start_ticks": owner._start},
                "source": source,
                "old_head": {"sequence": 1, "ledger_sha256": kernel._partial_record.digest},
                "new_head": {
                    "sequence": 2,
                    "ledger_sha256": head.digest,
                    "body_sha256": hashlib.sha256(head.canonical_bytes).hexdigest(),
                    "inventory_sha256": owner._old_inventory_digest,
                },
                "original_pin": {
                    "identity": list(owner._original_identity),
                    "creator_pid": owner.approval.data.old_pid,
                    "fdinfo_sha256": hashlib.sha256(original).hexdigest(),
                },
                "recovery_pin": {
                    "identity": list(owner._recovery_identity),
                    "creator_pid": self._pid,
                    "fdinfo_sha256": hashlib.sha256(recovery).hexdigest(),
                },
                "transition_lock": {
                    "identity": list(exclusion._identity),
                    "creator_pid": self._pid,
                    "fdinfo_sha256": hashlib.sha256(
                        exclusion._fdinfo(exclusion._descriptor)
                    ).hexdigest(),
                },
                "mount": {
                    **asdict(owner._original.mount),
                    "device": list(owner._original.mount.device),
                    "options": list(owner._original.mount.options),
                    "super_options": list(owner._original.mount.super_options),
                    "optional_fields": list(owner._original.mount.optional_fields),
                    "root": str(owner._original.mount.root),
                    "mount_point": str(owner._original.mount.mount_point),
                },
                "views": {
                    "host_sha256": hashlib.sha256(table).hexdigest(),
                    "self_sha256": hashlib.sha256(table).hexdigest(),
                },
                "counters": {
                    "ledger_events_used": 2,
                    "max_ledger_events": 32,
                    "recovery_helpers_used": 0,
                    "max_recovery_helpers": 2,
                },
            }
        )
        kernel._publish_sidecar(TRANSITION_SIDECARS[1], raw)
        self._recaptured = _history.decode_fixture_initial_capture_recaptured(raw)
        owner._validate_captured()
        kernel._validate_sidecar(TRANSITION_SIDECARS[0])
        kernel._validate_sidecar(TRANSITION_SIDECARS[1])
        self._captured_head = head
        self._captured = True

    def _accepted_owner(self, owner: ProtectedFixtureRecoveryOwner) -> None:
        self._validate_registered(owner)
        _require(self._captured and not self._closed)
        _require(self._recaptured.old_scope == owner.scope.old_scope)
        _require(self._recaptured.approval_sha256 == owner.approval.digest)
        _require(self._recaptured.new_head.ledger_sha256 == self._captured_head.digest)
        kernel = self._transition._kernel
        if kernel is None:
            raise InitialCaptureTransitionError(self._transition)
        kernel._validate_sidecar(TRANSITION_SIDECARS[1])
        _require(kernel._publication_records[TRANSITION_SIDECARS[1]][1] == self._recaptured.body)

    def _finish_closed_owner(self, owner: ProtectedFixtureRecoveryOwner) -> None:
        """Final actual release only; no transferred-owner or receipt shortcut."""
        self._pid_only()
        transition = self._transition
        with transition._mutex:
            self._known_join(owner)
            _require(self._captured and not self._closed)
            _require(
                owner._closed and not owner._owned and not owner._uncertain and not owner._opaque
            )
            _require(owner._original_pin == owner._recovery_pin == -1)
            _require(
                owner._release_raw is not None
                and owner._absence is not None
                and owner._old_fence is not None
            )
            if owner._old_fence is None or owner._absence is None:
                raise InitialCaptureTransitionError(transition)
            _require(owner._old_fence._owner is owner and owner._absence._owner is owner)
            kernel = transition._kernel
            if kernel is None:
                raise InitialCaptureTransitionError(transition)
            with kernel._mutex:
                kernel._healthy()
                _require(kernel._recovery_pin == -1 and kernel._original_pin >= 0)
                kernel._pin(
                    kernel._original_pin,
                    creator=owner.approval.data.old_pid,
                    expected=kernel._original_identity,
                )
                original = kernel._original_pin
                kernel._retire(tuple(fd for fd in kernel._owned if fd != original))
                kernel._retire(
                    (original,)
                )  # Final extra original alias, after actual absence/old end.
                kernel._original_pin = -1
                kernel._closed = transition._closed = self._closed = True
