"""Local fixture mountpoint custody before effects (INV026, ADR180/181).

Python3.12 stdlib Root component. The exact current fixture admission selects a
single managed leaf. No ordinary bootstrap/request is fabricated. The retained
O_PATH descriptor identifies local underlay, never a mounted NFS root. Finish
all loans before effects. Close owns local FDs only, with no pathname traversal,
cleanup, mount/unmount, initialization, grant, transfer or stopped-work claim.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, MountRecord, parse_mountinfo
from hfcache.storage_provider_fixture_journal import CurrentFixtureAdmission
from hfcache.storage_provider_fixture_plan import OperatorFixtureLease, ProtectedOperatorFixturePlan
from hfcache.storage_provider_helper_target import _identity, _lineage, _metadata, _record_value

if TYPE_CHECKING:
    from collections.abc import Generator

_OPEN_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
_FDINFO_BYTES = 16384
_START_INDEX = 19  # starttime field22, following pid/comm in /proc/PID/stat.


class FixtureTargetError(ValueError):
    """Fixed refusal, retaining the actual owner after descriptor uncertainty."""

    def __init__(self, retained: ProtectedOperatorFixtureTarget | None = None) -> None:
        super().__init__("operator-fixture-target-unverified")
        self.retained = retained


def _need(value: object) -> None:
    if not value:
        raise FixtureTargetError


def _root_owner(info: os.stat_result) -> None:
    _need(info.st_uid == 0)


def _root_process() -> None:
    _need(os.getresuid() == (0, 0, 0))


def _directory(info: os.stat_result) -> None:
    _need(stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o022)
    _root_owner(info)


@dataclass(frozen=True, slots=True)
class FixtureTargetDirectoryFacts:
    """Inert local named-directory/core and descriptor facts."""

    name: str
    identity: tuple[int, ...]
    mount_id: int
    flags: int


@dataclass(frozen=True, slots=True)
class FixtureTargetFacts:
    """Sealable observations only, never an effect or mounted-resource owner."""

    plan_id: str
    plan_sha256: str
    attempt_id: str
    admission_sha256: str
    binding_index: int
    mountpoint: str
    managed_base: str
    ancestry: tuple[FixtureTargetDirectoryFacts, ...]
    target: FixtureTargetDirectoryFacts
    target_metadata: tuple[int, ...]
    host_mount: MountRecord
    executor_mount: MountRecord
    geometry_digest: str
    process_root_identity: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class FixtureTargetLoan:
    """Actual borrowed underlay FD plus facts; finish before attachment/effect."""

    descriptor: int
    facts: FixtureTargetFacts


class ProtectedOperatorFixtureTarget:
    """One PID/birth's actual local target, usable only with its live admission."""

    def __init__(self, admission: CurrentFixtureAdmission) -> None:
        _need(type(admission) is CurrentFixtureAdmission)
        _root_process()
        self._pid, self._start = os.getpid(), 0
        self._mutex = threading.RLock()
        self._admission = admission
        self._owned: dict[int, tuple[int, int] | None] = {}
        self._uncertain: tuple[int, ...] = ()
        self._opaque_uncertainty = False
        self._failed = self._closed = self._ready = self._loan_active = False
        self._base_fd = self._target_fd = -1
        try:
            self._start = self._birth_now()
            admission.validate()
            self._plan, self._lease = admission.plan, admission.lease
            _need(type(self._plan) is ProtectedOperatorFixturePlan)
            _need(type(self._lease) is OperatorFixtureLease and self._lease.plan is self._plan)
            self._record = admission.record
            _need((self._record.process_id, self._record.process_start) == (self._pid, self._start))
            self._base = self._plan.managed_base
            self._target = self._plan.mountpoint(self._record.binding_index)
            _need(self._target.parent == self._base)
            with self._lease.borrow_descriptor(plan=self._plan):
                self._geometry = self._geometry_now()
                self._root = self._root_view()
                self._base_fd, self._ancestry = self._walk_base()
                self._check_plan_ancestry(self._ancestry)
                self._prepare_leaf()
                self._ready = True
                self._validate_locked()
        except BaseException as error:
            self._failed = True
            try:
                self.close()
            except BaseException:  # noqa: BLE001 - partial cleanup may already have closed an FD
                raise FixtureTargetError(self) from None
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                raise
            raise FixtureTargetError from None

    @property
    def admission(self) -> CurrentFixtureAdmission:
        return self._admission

    @property
    def plan(self) -> ProtectedOperatorFixturePlan:
        return self._plan

    @property
    def lease(self) -> OperatorFixtureLease:
        return self._lease

    def _pid_only(self) -> None:
        _need(os.getpid() == self._pid)

    def _current_owner(self) -> None:
        self._pid_only()  # No inherited mutex or proc opens after fork/poison.
        _need(not self._closed and not self._failed and not self._uncertain)
        _root_process()
        try:
            _need(self._birth_now() == self._start)
        except BaseException:  # noqa: BLE001 - failed birth/FD custody denies this actual owner
            self._failed = True
            raise FixtureTargetError(self) from None

    def _birth_now(self) -> int:
        raw = self._read_proc(Path("/proc/self/stat"), _FDINFO_BYTES)
        _need(raw.startswith(str(self._pid).encode() + b" ("))
        fields = raw.rpartition(b") ")[2].split()
        _need(len(fields) > _START_INDEX and fields[_START_INDEX].isdigit())
        start = int(fields[_START_INDEX])
        _need(0 < start < 2**64)
        return start

    def _uncertain_fd(self, descriptor: int) -> NoReturn:
        self._owned.pop(descriptor, None)
        self._uncertain += (descriptor,)
        self._failed, self._ready = True, False
        raise FixtureTargetError(self)

    def _register(self, descriptor: int, *, mount_id: int | None = None) -> int:
        _need(descriptor not in self._owned and descriptor not in self._uncertain)
        self._owned[descriptor] = None
        try:
            if mount_id is not None:
                # proc fdinfo first: never getattr a raced remote mount root.
                _need(self._fdinfo(descriptor)[1] == mount_id)
            info = os.fstat(descriptor)
        except BaseException:  # noqa: BLE001 - initial FD identity qualification is uncertain
            self._uncertain_fd(descriptor)
        self._owned[descriptor] = (info.st_dev, info.st_ino)
        return descriptor

    def _drop(self, descriptor: int) -> None:
        _need(descriptor in self._owned)
        identity = self._owned.pop(descriptor)  # Clear slot before any uncertain close.
        if identity is None:
            self._uncertain_fd(descriptor)
        try:
            info = os.fstat(descriptor)  # Already-qualified local inode, no pathname.
            _need((info.st_dev, info.st_ino) == identity)
            os.close(descriptor)
        except BaseException:  # noqa: BLE001 - a close exception may follow actual descriptor release
            self._uncertain_fd(descriptor)

    def _read_proc(self, path: Path, maximum: int) -> bytes:
        descriptor = self._register(os.open(path, _READ_FLAGS))
        try:
            result = bytearray()
            while len(result) <= maximum:
                body = os.read(descriptor, min(65536, maximum + 1 - len(result)))
                if not body:
                    break
                result.extend(body)
            _need(0 < len(result) <= maximum)
            return bytes(result)
        finally:
            self._drop(descriptor)

    def _fdinfo(self, descriptor: int) -> tuple[int, int, int]:
        values: dict[bytes, bytes] = {}
        for line in self._read_proc(
            Path(f"/proc/self/fdinfo/{descriptor}"), _FDINFO_BYTES
        ).splitlines():
            key, separator, value = line.partition(b":")
            _need(separator and key not in values)
            values[key] = value.strip()
        _need({b"flags", b"mnt_id", b"ino"} <= values.keys())
        _need(re.fullmatch(rb"[0-7]{1,24}", values[b"flags"]))
        for key in (b"mnt_id", b"ino"):
            _need(re.fullmatch(rb"[1-9][0-9]{0,19}", values[key]))
            _need(int(values[key]) < 2**64)
        return int(values[b"flags"], 8), int(values[b"mnt_id"]), int(values[b"ino"])

    def _mount_tables(self) -> tuple[tuple[MountRecord, ...], tuple[MountRecord, ...]]:
        return (
            parse_mountinfo(self._read_proc(Path("/proc/1/mountinfo"), MAX_MOUNTINFO_BYTES)),
            parse_mountinfo(self._read_proc(Path("/proc/self/mountinfo"), MAX_MOUNTINFO_BYTES)),
        )

    def _geometry_now(self) -> tuple[tuple[MountRecord, ...], tuple[MountRecord, ...]]:
        self._admission.validate()
        host, own = self._mount_tables()
        host_chain, own_chain = _lineage(host, self._target), _lineage(own, self._target)
        _need(host_chain == own_chain)
        return host_chain, own_chain

    def _root_view(self) -> tuple[int, ...]:
        identities = []
        for path in ("/", "/proc/1/root", "/proc/self/root", "/proc/thread-self/root"):
            # Only these fixed proc root links are intentionally followed.
            descriptor = self._register(
                os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC),
                mount_id=self._geometry[1][0].mount_id,
            )
            try:
                info = os.fstat(descriptor)
                _directory(info)
                _, mount_id, inode = self._fdinfo(descriptor)
                _need(inode == info.st_ino)
                identities.append((*_identity(info), mount_id))
            finally:
                self._drop(descriptor)
        _need(all(value == identities[0] for value in identities))
        return identities[0]

    def _cover(self, path: Path) -> MountRecord:
        applicable = [row for row in self._geometry[1] if path.is_relative_to(row.mount_point)]
        _need(applicable)
        return max(applicable, key=lambda row: len(row.mount_point.parts))

    def _open_directory(self, path: Path, *, parent: int | None = None) -> int:
        name = str(path) if parent is None else path.name
        descriptor = os.open(name, _OPEN_FLAGS, dir_fd=parent)
        return self._register(descriptor, mount_id=self._cover(path).mount_id)

    def _directory_facts(self, descriptor: int, path: Path) -> FixtureTargetDirectoryFacts:
        flags, mount_id, inode = self._fdinfo(descriptor)
        covering = self._cover(path)
        _need(flags == _OPEN_FLAGS and mount_id == covering.mount_id)
        info = os.fstat(descriptor)  # Mount ID was proved local before fstat.
        _directory(info)
        _need(inode == info.st_ino)
        _need((os.major(info.st_dev), os.minor(info.st_dev)) == covering.device)
        _need(Path(f"/proc/self/fd/{descriptor}").readlink() == path)
        return FixtureTargetDirectoryFacts(path.name or "/", _identity(info), mount_id, flags)

    def _walk_base(self) -> tuple[int, tuple[FixtureTargetDirectoryFacts, ...]]:
        descriptor = self._open_directory(Path("/"))
        path, facts = Path("/"), []
        try:
            facts.append(self._directory_facts(descriptor, path))
            for name in self._base.parts[1:]:
                path /= name
                child = self._open_directory(path, parent=descriptor)
                previous, descriptor = (
                    descriptor,
                    child,
                )  # Ownership changes before retiring previous.
                self._drop(previous)
                current = self._directory_facts(descriptor, path)
                _need(all(row.identity[:2] != current.identity[:2] for row in facts))
                facts.append(current)
            result, descriptor = descriptor, -1
            return result, tuple(facts)
        finally:
            if descriptor >= 0 and descriptor in self._owned:
                self._drop(descriptor)

    def _check_plan_ancestry(self, facts: tuple[FixtureTargetDirectoryFacts, ...]) -> None:
        _need(tuple(row.identity for row in facts) == self._plan.proof.managed_ancestry)
        _need(facts[0].identity == self._root[:5] and facts[0].mount_id == self._root[5])

    def _empty(self, *, newly_created: bool = False) -> None:
        descriptor = self._register(
            os.open(
                ".",
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=self._target_fd,
            ),
            mount_id=self._target_facts.mount_id,
        )
        try:
            _need(_metadata(os.fstat(descriptor)) == _metadata(os.fstat(self._target_fd)))
            if newly_created:
                os.fchmod(descriptor, 0o755)  # Only this exclusive new local inode.
            try:
                with os.scandir(descriptor) as entries:
                    empty = next(entries, None) is None  # At most one entry, never recursive.
            except BaseException:
                # scandir owns an internal duplicate before returning its iterator.
                # Any failure denies this owner, including unreported close custody.
                self._failed = True
                self._opaque_uncertainty = True
                raise
            _need(empty)
        finally:
            self._drop(descriptor)

    def _validate_geometry(self) -> None:
        _need(self._geometry_now() == self._geometry and self._root_view() == self._root)

    def _prepare_leaf(self) -> None:
        self._validate_geometry()
        created = False
        try:
            self._target_fd = self._open_directory(self._target, parent=self._base_fd)
        except FileNotFoundError:
            self._validate_geometry()
            os.mkdir(self._target.name, mode=0o755, dir_fd=self._base_fd)
            created = True  # EEXIST refuses; never adopt the concurrent creator.
            self._target_fd = self._open_directory(self._target, parent=self._base_fd)
        self._target_facts = self._directory_facts(self._target_fd, self._target)
        _need(all(row.identity[:2] != self._target_facts.identity[:2] for row in self._ancestry))
        self._empty(newly_created=created)
        self._target_facts = self._directory_facts(self._target_fd, self._target)
        self._target_metadata = _metadata(os.fstat(self._target_fd))
        self._validate_geometry()

    def _validate_locked(self) -> FixtureTargetFacts:
        _need(self._ready and not self._closed and not self._failed and not self._uncertain)
        self._admission.validate()
        _need(self._admission.record == self._record)
        _need(self._plan.mountpoint(self._record.binding_index) == self._target)
        self._validate_geometry()  # Before any managed pathname traversal.
        descriptor, ancestry = self._walk_base()
        try:
            self._check_plan_ancestry(ancestry)
            _need(ancestry == self._ancestry)
            _need(self._directory_facts(self._base_fd, self._base) == ancestry[-1])
            named = self._open_directory(self._target, parent=descriptor)
            try:
                _need(self._directory_facts(named, self._target) == self._target_facts)
                _need(_metadata(os.fstat(named)) == self._target_metadata)
            finally:
                self._drop(named)
            _need(self._directory_facts(self._target_fd, self._target) == self._target_facts)
            _need(_metadata(os.fstat(self._target_fd)) == self._target_metadata)
            self._empty()
            _need(_metadata(os.fstat(self._target_fd)) == self._target_metadata)
        finally:
            self._drop(descriptor)
        self._validate_geometry()
        return self._facts()

    def _facts(self) -> FixtureTargetFacts:
        body = [[_record_value(row) for row in chain] for chain in self._geometry]
        digest = hashlib.sha256(
            b"hfcache-fixture-target-geometry-v1\0"
            + json.dumps(body, separators=(",", ":")).encode()
        ).hexdigest()
        return FixtureTargetFacts(
            self._record.plan_id,
            self._record.plan_sha256,
            self._record.attempt_id,
            self._record.digest,
            self._record.binding_index,
            str(self._target),
            str(self._base),
            self._ancestry,
            self._target_facts,
            self._target_metadata,
            self._geometry[0][-1],
            self._geometry[1][-1],
            digest,
            self._root,
        )

    def validate_before_effect(self) -> FixtureTargetFacts:
        self._current_owner()
        try:
            with self._mutex, self._lease.borrow_descriptor(plan=self._plan):
                self._current_owner()
                return self._validate_locked()
        except BaseException:  # noqa: BLE001 - failed current validation denies subsequent loans
            self._failed = True
            raise FixtureTargetError(self) from None

    @contextmanager
    def borrow_descriptor(self) -> Generator[FixtureTargetLoan]:
        self._current_owner()
        with self._mutex, self._lease.borrow_descriptor(plan=self._plan):
            self._current_owner()
            _need(not self._loan_active)
            facts = self._validate_locked()
            self._loan_active = True
            try:
                yield FixtureTargetLoan(self._target_fd, facts)
            finally:
                try:
                    self._admission.validate()
                    self._validate_locked()  # Effect gate must remain closed through this check.
                except BaseException:  # noqa: BLE001 - no healthy loan may escape a failed postcheck
                    self._failed = True
                    raise FixtureTargetError(self) from None
                finally:
                    self._loan_active = False

    def close(self) -> None:
        """FD-only metadata drain, including authority hold or covered pathname."""
        self._pid_only()
        with self._mutex:
            _need(not self._loan_active)
            self._closed, self._ready = True, False
            self._base_fd = self._target_fd = -1
            for descriptor in tuple(self._owned):
                try:
                    self._drop(descriptor)
                except FixtureTargetError:
                    continue
            if self._uncertain or self._opaque_uncertainty:
                raise FixtureTargetError(self)
