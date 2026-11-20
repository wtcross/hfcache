"""Distinct positively established privileged-helper cohorts (INV-026, ADR180).

Python3.12/stdlib Root component, not a qualified effect launcher. Attestation
observes current process/FD/kernel facts; Seccomp=2 does not identify a filter.
Effect release remains unavailable pending exact captured program/pin protection.
"""

# The parent, cohort, lease and resulting fence share one private Root boundary.
# ruff: noqa: SLF001

from __future__ import annotations

import os
import re
import stat
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import ProviderArchiveLease
from hfcache.storage_provider_cgroup import (
    ProtectedProviderCgroupParent,
    ProviderCgroupError,
    _at,
    _directory,
    _identity,
    _kernel_healthy,
    _need,
    _pidfd_identity,
    _poll,
    _read,
    _start,
)
from hfcache.storage_provider_protocol import decode_request, encode_request

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_descriptors import DescriptorCustody
    from hfcache.storage_provider_failed_realization_drain import FailedRealizationDrain
    from hfcache.storage_provider_helper_effect_launch import ProtectedOrdinaryMountPreparation
    from hfcache.storage_provider_helper_executor import _OrdinaryPreparedExecution
    from hfcache.storage_provider_helper_manifest import FrozenHelperLaunch
    from hfcache.storage_provider_protocol import ProviderMessage

_CAP_SYS_ADMIN = 1 << 21
_NAMESPACES = (
    "pid",
    "pid_for_children",
    "mnt",
    "cgroup",
    "user",
    "net",
    "ipc",
    "uts",
    "time",
    "time_for_children",
)
_LOCK = re.compile(
    rb"^lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+WRITE\s+([1-9][0-9]*)\s+"
    rb"([0-9a-fA-F]+):([0-9a-fA-F]+):([1-9][0-9]*)\s+0\s+EOF$"
)


class HelperPhase(StrEnum):
    MOUNT_ARCHIVE = "mount-archive"
    MOUNT_CONTROL = "mount-control"
    UNMOUNT_CONTROL = "unmount-control"
    MOUNT_CREATED_ARCHIVE = "mount-created-archive"
    UNMOUNT_ARCHIVE = "unmount-archive"
    UNMOUNT_FAILED_REALIZATION = "unmount-failed-realization"


@dataclass(frozen=True, slots=True)
class HelperCohortScope:
    controller_id: str
    operation_id: str
    owner_id: str
    request_digest: str
    phase: HelperPhase
    cgroup: str


@dataclass(frozen=True, slots=True)
class _PinFacts:
    flags: int
    mount_id: int
    inode: int
    donor: tuple[int, int, int, int]


def _pin_facts(raw: bytes) -> _PinFacts:
    """Kernel fdinfo ties a flock row to this descriptor's open description."""
    rows: dict[bytes, bytes] = {}
    locks = []
    for line in raw.splitlines():
        key, separator, value = line.partition(b":")
        _need(separator and key)
        if key == b"lock":
            match = _LOCK.fullmatch(line)
            _need(match is not None)
            if match is None:
                raise ProviderCgroupError
            pid, major, minor, inode = match.groups()
            locks.append((int(pid), int(major, 16), int(minor, 16), int(inode)))
        else:
            _need(key not in rows)
            rows[key] = value.strip()
    _need(len(locks) == 1)
    _need(re.fullmatch(rb"[0-7]{1,24}", rows.get(b"flags", b"")))
    _need(re.fullmatch(rb"[1-9][0-9]{0,19}", rows.get(b"mnt_id", b"")))
    _need(re.fullmatch(rb"[1-9][0-9]{0,19}", rows.get(b"ino", b"")))
    return _PinFacts(int(rows[b"flags"], 8), int(rows[b"mnt_id"]), int(rows[b"ino"]), locks[0])


def _same_pin(donor: bytes, inherited: bytes, info: os.stat_result, donor_pid: int) -> None:
    original, child = _pin_facts(donor), _pin_facts(inherited)
    expected = donor_pid, os.major(info.st_dev), os.minor(info.st_dev), info.st_ino
    _need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    _need(original.donor == child.donor == expected)
    _need(original.inode == child.inode == info.st_ino)
    _need(original.mount_id == child.mount_id)
    _need(original.flags & os.O_ACCMODE == child.flags & os.O_ACCMODE == os.O_RDWR)
    _need(not child.flags & os.O_CLOEXEC)
    _need(original.flags & ~os.O_CLOEXEC == child.flags)


def _privileged_status(raw: bytes, pid: int) -> None:
    rows = {}
    for line in raw.decode("ascii").splitlines():
        key, separator, value = line.partition(":")
        _need(separator and key and key not in rows)
        rows[key] = value.split()
    _need(rows.get("Uid") == ["0"] * 4 and rows.get("Gid") == ["0"] * 4)
    _need(rows.get("Groups") == [])
    _need(rows.get("Pid") == rows.get("Tgid") == rows.get("NSpid") == [str(pid)])
    _need(rows.get("Threads") == rows.get("NoNewPrivs") == ["1"])
    _need(rows.get("Seccomp") == ["2"])
    for key in ("CapEff", "CapPrm", "CapBnd", "CapInh", "CapAmb"):
        value = rows.get(key)
        _need(value is not None and len(value) == 1)
        if value is None:
            raise ProviderCgroupError
        _need(re.fullmatch(r"[0-9a-fA-F]{16}", value[0]))
        _need(int(value[0], 16) == (_CAP_SYS_ADMIN if key in {"CapEff", "CapPrm", "CapBnd"} else 0))


def _host_namespaces(pid: int) -> None:
    for name in _NAMESPACES:
        host = Path(f"/proc/1/ns/{name}").stat()
        expected = host.st_dev, host.st_ino
        for owner in ("self", "thread-self", str(pid)):
            info = Path(f"/proc/{owner}/ns/{name}").stat()
            _need((info.st_dev, info.st_ino) == expected)


def _singleton_task(pid: int) -> None:
    """Read at most two task entries; current singleton is not filter proof."""
    with os.scandir(Path(f"/proc/{pid}/task")) as entries:
        task = next(entries, None)
        _need(task is not None)
        if task is None:
            raise ProviderCgroupError
        _need(task.name == str(pid) and task.is_dir(follow_symlinks=False))
        _need(next(entries, None) is None)


class HelperCohortFence:
    """Removed privileged-helper cohort only; no payload/manager/SQL authority."""

    def __init__(self, cohort: ProviderHelperCgroup, token: object) -> None:
        _need(type(cohort) is ProviderHelperCgroup and cohort._fenced and token is cohort._token)
        self.scope = cohort.scope
        self._pid, self._token = os.getpid(), token
        self._mutex = threading.RLock()

    def validate(self) -> None:
        _need(os.getpid() == self._pid)

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        self.validate()
        with self._mutex:
            self.validate()  # Pure process-local guard: no kernel/file/SQL observations.
            yield


@dataclass(frozen=True, slots=True)
class _HelperEffectGateReadLoan:
    """Actual qualified child input slot. The parent keeps the writer."""

    launch: FrozenHelperLaunch
    descriptor: int


class ProviderHelperCgroup:
    """One actual parent slot, retained helper pin and independently owned gate."""

    def __init__(
        self,
        parent: ProtectedProviderCgroupParent,
        message: ProviderMessage,
        phase: HelperPhase,
        name: str,
        lease: ProviderArchiveLease,
    ) -> None:
        _need(type(parent) is ProtectedProviderCgroupParent and type(lease) is ProviderArchiveLease)
        _need(type(phase) is HelperPhase)
        self.message = decode_request(encode_request(message))
        self._parent, self._name, self._lease = parent, name, lease
        self._pid, self._token = os.getpid(), object()
        self._descriptor, self._pidfd, self._pin = -1, -1, -1
        self._ancestry: tuple[tuple[int, ...], ...] = ()
        self._gate_read, self._gate_write = -1, -1
        self._gate_custody: DescriptorCustody | None = None
        self._gate_launch: FrozenHelperLaunch | ProtectedOrdinaryMountPreparation | None = None
        self._failed_realization: FailedRealizationDrain | None = None
        self._ordinary_release: _OrdinaryPreparedExecution | None = None
        self._uncertain_descriptors: tuple[int, ...] = ()
        self._gate_released, self._gate_aborted = False, False
        self._prepared, self._attested, self._removed, self._fenced = False, False, False, False
        self._leader: subprocess.Popen[bytes] | None = None
        self._start_ticks = 0
        self.scope = HelperCohortScope(
            message.controller_id,
            message.operation_id,
            message.owner_id,
            message.request_digest,
            phase,
            "/system.slice/" + parent.path.name + "/" + name,
        )

    def _owner(self) -> None:
        _need(os.getpid() == self._pid == self._parent._pid)

    def _prepare(self) -> None:
        self._owner()
        _need(self._parent._active is self and self._pin < 0)
        with self._lease.borrow_descriptor(bootstrap=self._parent.bootstrap) as descriptor:
            self._pin = os.dup(descriptor)  # Same original OFD; retained on every partial failure.
        os.mkdir(self._name, mode=0o755, dir_fd=self._parent._descriptor)
        self._descriptor, self._ancestry = _directory(self._parent.path / self._name)
        self._prepare_effect_gate()
        self._prepared = True

    def _prepare_effect_gate(self) -> None:
        # Captured child imports use the process/pin predicates of this module.
        # Only the parent allocates and observes the owned effect pipe.
        from hfcache.storage_provider_descriptors import DescriptorCustody  # noqa: PLC0415

        self._owner()
        _need(self._parent._active is self and self._gate_custody is None)
        custody = DescriptorCustody(self)
        self._gate_custody = custody
        self._gate_read, self._gate_write = custody.pipe()
        custody.blocking(self._gate_read, value=True)
        read_info, write_info = custody.stat(self._gate_read), custody.stat(self._gate_write)
        _need(_identity(read_info) == _identity(write_info))

    def validate(self) -> None:
        self._owner()
        _need(not self._uncertain_descriptors, "provider-helper-owned-fd-unknown")
        _kernel_healthy(self._parent._kernel)
        _need(self._prepared and not self._fenced and not self._removed)
        _need(self._parent._active is self)
        self._lease.validate_retained()
        self._parent.validate()
        descriptor, ancestry = _directory(self._parent.path / self._name)
        try:
            _need(ancestry == self._ancestry)
            _need(_identity(os.fstat(descriptor)) == _identity(os.fstat(self._descriptor)))
            _need(_at(descriptor, "cgroup.type").strip() == b"domain")
        finally:
            os.close(descriptor)

    def effect_gate_descriptor(self) -> int:
        self._owner()
        with self._parent._mutex:
            _need(not self._uncertain_descriptors, "provider-helper-owned-fd-unknown")
            _need(not self._gate_released and not self._gate_aborted)
            custody = self._gate_custody
            if custody is None:
                raise ProviderCgroupError
            _need(custody.holder is self)
            custody.require_known()
            custody.prove(self._gate_read)
            custody.prove(self._gate_write)
            self.validate()
            self._lease.validate()
            custody.prove(self._gate_read)
            custody.prove(self._gate_write)
            return self._gate_read

    @contextmanager
    def borrow_effect_gate(
        self, launch: FrozenHelperLaunch
    ) -> Generator[_HelperEffectGateReadLoan]:
        """Bind the actual child read slot to one current protected launch loan."""
        from hfcache.storage_provider_helper_manifest import FrozenHelperLaunch  # noqa: PLC0415
        from hfcache.storage_provider_helper_program import ProtectedHelperProgram  # noqa: PLC0415

        self._owner()
        _need(type(launch) is FrozenHelperLaunch)
        with self._parent._mutex:
            _need(launch._group is self and launch._lease is self._lease)
            _need(launch.message == self.message and launch.phase is self.scope.phase)
            producer, program = launch._producer, launch._program
            _need(producer._retained.get(launch.name) is launch)
            if self.scope.phase is HelperPhase.UNMOUNT_ARCHIVE:
                from hfcache.storage_provider_helper_ordinary_unmount_program import (  # noqa: PLC0415
                    ProtectedOrdinaryUnmountEffectProgram,
                )

                drain = launch._managed_unmount
                _need(type(program) is ProtectedOrdinaryUnmountEffectProgram and drain is not None)
                if drain is None:
                    raise ProviderCgroupError
                _need(drain._parent_loan is not None)
                drain._verify_group(self)
            elif self.scope.phase is HelperPhase.UNMOUNT_FAILED_REALIZATION:
                from hfcache.storage_provider_failed_realization_program import (  # noqa: PLC0415
                    ProtectedFailedRealizationCleanupProgram,
                )

                failure = launch._failed_realization
                if failure is None:
                    raise ProviderCgroupError
                _need(
                    type(program) is ProtectedFailedRealizationCleanupProgram
                    and program is failure._program
                )
                _need(failure is self._failed_realization and failure._parent_loan is not None)
                failure._verify_group(self)
            else:
                _need(type(program) is ProtectedHelperProgram and launch._managed_unmount is None)
            program._require_current_source_loan(launch._sources)
            _need(producer.bootstrap is program.bootstrap is self._parent.bootstrap)
            _need(self._gate_launch is None and self._leader is None)
            launch.validate_metadata()
            descriptor = self.effect_gate_descriptor()
            self._gate_launch = launch  # Retain even if spawn or a loan postcheck fails.
            yield _HelperEffectGateReadLoan(launch, descriptor)
            _need(self._gate_launch is launch and self._leader is None)
            program._require_current_source_loan(launch._sources)
            _need(self.effect_gate_descriptor() == descriptor)
            launch.validate_metadata()

    def inherited_pin_descriptor(self) -> int:
        self._owner()
        with self._parent._mutex:
            self.validate()
            self._lease.validate()
            _need(not self._uncertain_descriptors, "provider-helper-owned-fd-unknown")
            return self._pin

    def attach_gated(self, leader: subprocess.Popen[bytes]) -> None:
        self._owner()
        with self._parent._mutex:
            self.validate()
            self._lease.validate()
            _need(not self._uncertain_descriptors, "provider-helper-owned-fd-unknown")
            _need(type(leader) is subprocess.Popen and self._leader is None)
            _need(not self._gate_aborted and not self._gate_released)
            self._leader = leader  # Retain even when pidfd/attachment fails partway.
            _need(leader.poll() is None)
            self._pidfd = os.pidfd_open(leader.pid, 0)
            _pidfd_identity(self._pidfd, leader.pid)
            self._start_ticks = _start(leader.pid)
            _need(not _poll(self._pidfd))
            _at(self._descriptor, "cgroup.procs", str(leader.pid).encode())
            self._membership()
            _need(not _poll(self._pidfd) and _start(leader.pid) == self._start_ticks)

    def _membership(self) -> None:
        leader = self._leader
        if leader is None:
            raise ProviderCgroupError
        _need(
            _read(Path(f"/proc/{leader.pid}/cgroup")).strip()
            == ("0::" + self.scope.cgroup).encode()
        )

    def attest_privileged(self) -> None:
        """Observe exact current geometry; never claim source/filter/pin survival."""
        self._owner()
        with self._parent._mutex:
            self.validate()
            _need(not self._uncertain_descriptors, "provider-helper-owned-fd-unknown")
            leader = self._leader
            if leader is None:
                raise ProviderCgroupError
            with self._lease.borrow_descriptor(bootstrap=self._parent.bootstrap) as donor:
                _need(not _poll(self._pidfd))
                _pidfd_identity(self._pidfd, leader.pid)
                _need(_start(leader.pid) == self._start_ticks)
                _host_namespaces(leader.pid)
                _privileged_status(_read(Path(f"/proc/{leader.pid}/status")), leader.pid)
                _singleton_task(leader.pid)
                self._membership()
                info = os.fstat(donor)
                inherited = Path(f"/proc/{leader.pid}/fd/{self._pin}").stat()
                _need(_identity(info) == _identity(inherited) == _identity(os.fstat(self._pin)))
                _same_pin(
                    _read(Path(f"/proc/self/fdinfo/{donor}")),
                    _read(Path(f"/proc/{leader.pid}/fdinfo/{self._pin}")),
                    info,
                    os.getpid(),
                )
                _host_namespaces(leader.pid)
                self._membership()
                _singleton_task(leader.pid)
                _need(not _poll(self._pidfd) and _start(leader.pid) == self._start_ticks)
                self._attested = True

    def release_effect(self) -> None:
        """Unavailable until exact captured program/filter capability is implemented."""
        self._owner()
        with self._parent._mutex:
            self.validate()
            self._lease.validate()
            reason = "provider-helper-program-unavailable"
            raise ProviderCgroupError(reason)

    def _retain_ordinary_release(
        self,
        preparation: ProtectedOrdinaryMountPreparation,
        execution: _OrdinaryPreparedExecution,
        *,
        manager_check: object,
    ) -> None:
        """One current actor can reserve the actual unopened writer for this effect child."""
        from hfcache.storage_provider_helper_executor import (  # noqa: PLC0415
            _OrdinaryPreparedExecution,
        )

        self._owner()
        preparation._owner()
        with self._parent._mutex:
            _need(type(execution) is _OrdinaryPreparedExecution and preparation._effect_mode)
            _need(preparation._execution is execution and execution._owner._current is execution)
            _need(execution._group is self and preparation._group is self)
            _need(self._gate_launch is preparation and self._ordinary_release is None)
            reservation = preparation._manager_reservation
            _need(reservation is not None and manager_check is not None)
            _need(reservation is not None and reservation._effect_check is manager_check)
            _need(execution._prepared and not execution._aborted and self._attested)
            leader = self._leader
            _need(leader is not None and leader is execution._process and leader.poll() is None)
            self.effect_gate_descriptor()
            self._ordinary_release = execution  # No FD loan, dispatch marker or write.

    def _release_ordinary_effect(
        self, execution: _OrdinaryPreparedExecution, *, manager_check: object
    ) -> None:
        """Release the exact group-owned pipe once, after the durable possible-effect event."""
        self._owner()
        preparation = execution._preparation
        preparation._owner()
        with self._parent._mutex, preparation._initial_cleanup_guard():
            _need(self._ordinary_release is execution and self._gate_launch is preparation)
            _need(preparation._execution is execution and execution._owner._current is execution)
            _need(preparation._effect_mode and execution._dispatch_event is not None)
            reservation = preparation._manager_reservation
            _need(reservation is not None and manager_check is not None)
            _need(reservation is not None and reservation._effect_check is manager_check)
            record = preparation._checked_record()
            _need(bool(record.events) and record.events[-1] == execution._dispatch_event)
            preparation._require_active()
            self.attest_privileged()
            self.effect_gate_descriptor()
            custody = self._gate_custody
            if custody is None:
                raise ProviderCgroupError
            owned = self._gate_write, self._gate_read
            _need(not execution._effect_possible)
            _need(time.monotonic() < execution._deadline)
            # A returned error or failed close can follow real delivery.
            self._gate_released = execution._effect_possible = True
            execution._prepared = False
            uncertain = False
            try:
                custody.write(owned[0], b"H")
            except BaseException:  # noqa: BLE001 - never infer non-delivery
                uncertain = True
            self._gate_write = self._gate_read = -1
            try:
                custody.close_many(owned)
            except BaseException:  # noqa: BLE001 - known siblings were tried once
                self._uncertain_descriptors += owned
                self._parent._failed = uncertain = True
            if uncertain:
                reason = "provider-helper-release-unknown"
                raise ProviderCgroupError(reason)

    def _close_owned(self, attribute: str) -> None:
        descriptor = getattr(self, attribute)
        if descriptor >= 0:
            # Never retry a numeric descriptor after close-then-raise ambiguity:
            # it may already identify an unrelated newly opened file. Retain
            # the uncertain number as diagnostics, the original slot and pin.
            setattr(self, attribute, -1)
            try:
                os.close(descriptor)
            except BaseException:
                self._uncertain_descriptors += (descriptor,)
                self._parent._failed = True
                raise

    def _close_gate(self) -> None:
        _need(not self._uncertain_descriptors, "provider-helper-owned-fd-unknown")
        custody = self._gate_custody
        if custody is None:
            _need(self._gate_write < 0 and self._gate_read < 0)
            return
        _need(custody.holder is self)
        for attribute in ("_gate_write", "_gate_read"):
            descriptor = getattr(self, attribute)
            if descriptor >= 0:
                setattr(self, attribute, -1)
                try:
                    custody.close(descriptor)
                except BaseException:
                    self._uncertain_descriptors += (descriptor,)
                    self._parent._failed = True
                    raise
        custody.require_known()
        _need(not custody._slots)

    def abort_effect(self) -> None:
        """Close the never-loaned writer; EOF is never a stopped/effect proof."""
        self._owner()
        with self._parent._mutex:
            self.validate()
            _need(not self._gate_released)
            self._gate_aborted = True
            self._close_gate()

    def _abort_ordinary_preparation(self, preparation: ProtectedOrdinaryMountPreparation) -> None:
        """Close the known never-loaned writer, even under an unrelated hold."""
        self._owner()
        with self._parent._mutex:
            _need(self._parent._active is self and preparation._group is self)
            _need(self._gate_launch is None or self._gate_launch is preparation)
            _need(not self._gate_released)
            self._gate_aborted = True
            self._close_gate()

    def request_kill(self) -> None:
        self._owner()
        with self._parent._mutex:
            self.validate()  # Retained metadata/lease only, including authority holds.
            _at(self._descriptor, "cgroup.kill", b"1")

    def fence_after_join(self) -> HelperCohortFence:
        self._owner()
        with self._parent._mutex:
            self.validate()
            _need(not self._uncertain_descriptors, "provider-helper-owned-fd-unknown")
            leader = self._leader
            if leader is None:
                raise ProviderCgroupError
            _need(self._attested or self._gate_aborted)
            _need(leader.poll() is not None and _poll(self._pidfd), "provider-cohort-busy")
            _need(type(leader.wait(timeout=0)) is int)
            events = {}
            for line in _at(self._descriptor, "cgroup.events").decode("ascii").splitlines():
                key, value = line.split()
                _need(key not in events)
                events[key] = value
            _need(events.get("populated") == "0", "provider-cohort-busy")
            _need(not _at(self._descriptor, "cgroup.procs").strip(), "provider-cohort-busy")
            _need(not _at(self._descriptor, "cgroup.threads").strip(), "provider-cohort-busy")
            # populated is hierarchical; any residual child directory also makes
            # this exclusive original-cohort rmdir fail. Never recursively erase.
            os.rmdir(self._name, dir_fd=self._parent._descriptor)
            self._removed = True
            self._close_gate()
            for attribute in ("_descriptor", "_pidfd", "_pin"):
                self._close_owned(attribute)
            self._fenced = True
            fence = HelperCohortFence(self, self._token)
            self._parent._active = None
            return fence
