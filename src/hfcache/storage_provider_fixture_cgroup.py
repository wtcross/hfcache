"""Distinct retained operator-fixture helper cohorts (INV026, ADR180/181).

Python3.12/stdlib Root component. Geometry/filter-mode observations do not
qualify a program or release effects. No fixture grant or effect release exists.
"""

# These concrete owners share private retained kernel custody, never authority.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import os
import stat
import subprocess
import threading
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_cgroup import (
    _MAX_NAMES,
    _ROOT,
    ProviderCgroupError,
    _directory,
    _identity,
    _join_parent,
    _kernel_available,
    _kernel_healthy,
    _KernelParentOwner,
    _MetadataDescriptor,
    _need,
    _parent_precheck,
    _pidfd_identity,
    _poll,
    _read,
    _retire_unjoined_parent,
    _start,
    _validate_parent_kernel,
)
from hfcache.storage_provider_fixture_journal import CurrentFixtureAdmission
from hfcache.storage_provider_fixture_plan import OperatorFixtureLease, ProtectedOperatorFixturePlan
from hfcache.storage_provider_helper_cgroup import (
    _host_namespaces,
    _privileged_status,
    _same_pin,
    _singleton_task,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_fixture_executor import FixtureCleanupClaim, FixtureEffectDispatch

_BYTES = 65536
_GATE_UNVERIFIED = "provider-effect-gate-unverified"
_DISPATCH_UNVERIFIED = "provider-effect-dispatch-unverified"
_RELEASE_UNVERIFIED = "provider-effect-release-unverified"
_FILES = ("cgroup.type", "cgroup.events", "cgroup.procs", "cgroup.threads")


def _root_gate_info(info: os.stat_result) -> None:
    _need(stat.S_ISFIFO(info.st_mode) and info.st_uid == 0)


class FixtureHelperPhase(StrEnum):
    MOUNT_EXPORT = "mount-export"
    UNMOUNT_EXPORT = "unmount-export"
    MOUNT_ARCHIVE = "mount-archive"
    UNMOUNT_ARCHIVE = "unmount-archive"


@dataclass(frozen=True, slots=True)
class FixtureCohortScope:
    plan_id: str
    plan_sha256: str
    attempt_id: str
    admission_sha256: str
    binding_index: int
    phase: FixtureHelperPhase
    cgroup: str


class FixtureCohortFence:
    """Actual joined/empty/removed fixture helper only, never adoption/SQL power."""

    def __init__(self, cohort: OperatorFixtureHelperCgroup, token: object) -> None:
        _need(
            type(cohort) is OperatorFixtureHelperCgroup
            and cohort._fenced
            and token is cohort._token
        )
        self.scope = cohort.scope
        self._cohort_identity = tuple(cohort._cohort_identity)
        self._parent_identity = tuple(cohort._parent_identity)
        self._pid, self._mutex = os.getpid(), threading.RLock()

    @property
    def cohort_identity(self) -> tuple[int, ...]:
        return self._cohort_identity

    @property
    def parent_identity(self) -> tuple[int, ...]:
        return self._parent_identity

    def validate(self) -> None:
        _need(os.getpid() == self._pid)

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        self.validate()
        with self._mutex:
            self.validate()  # Pure local commit check, no file/process/SQL observations.
            yield


class ProtectedOperatorFixtureCgroupParent:
    """Distinct fixture plan authority joined to the actual shared kernel slot."""

    def __init__(self, plan: ProtectedOperatorFixturePlan) -> None:
        _need(type(plan) is ProtectedOperatorFixturePlan and os.getresuid() == (0, 0, 0))
        self.plan = plan
        self.path = (
            _ROOT
            / "system.slice"
            / ("hfcache-storage-provider-test-" + plan.approval.plan_id + ".service")
        )
        _parent_precheck(self.path)
        plan.validate()
        self._pid, self._closed = os.getpid(), False
        self._descriptor, self._ancestry = _directory(self.path)
        try:
            self._kernel = _join_parent(self.path, self._ancestry)
        except BaseException:
            descriptor, self._descriptor = self._descriptor, -1
            self._closed = True
            _retire_unjoined_parent(self.path, descriptor)
            raise
        try:
            self.validate()
        except BaseException:
            descriptor, self._descriptor = self._descriptor, -1
            self._closed = True
            self._kernel.failed = True
            self._kernel.retire(descriptor)
            raise

    @property
    def _mutex(self) -> threading.RLock:
        return self._kernel.mutex

    @property
    def _active(self) -> object | None:
        return self._kernel.active

    @_active.setter
    def _active(self, value: object | None) -> None:
        self._kernel.active = value

    def validate(self) -> None:
        _need(os.getpid() == self._pid and not self._closed)
        _kernel_healthy(self._kernel)
        self.plan.validate()
        try:
            _validate_parent_kernel(self.path, self._descriptor, self._ancestry, self._kernel)
        except BaseException:
            self._kernel.failed = True
            raise

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            if self._closed:
                return
            _need(not self._kernel.failed and self._active is None, "provider-cohort-busy")
            self._closed = True
            descriptor, self._descriptor = self._descriptor, -1
            self._kernel.retire(descriptor)

    def prepare_helper(
        self,
        admission: CurrentFixtureAdmission,
        *,
        phase: FixtureHelperPhase,
        lease: OperatorFixtureLease,
    ) -> OperatorFixtureHelperCgroup:
        _need(os.getpid() == self._pid)
        _need(type(admission) is CurrentFixtureAdmission and type(lease) is OperatorFixtureLease)
        _need(type(phase) is FixtureHelperPhase)
        with _kernel_available(self._kernel), lease.borrow_descriptor(plan=self.plan):
            _need(
                admission.plan is self.plan and admission.lease is lease and lease.plan is self.plan
            )
            self.validate()
            admission.validate()
            record = admission.record
            _need(
                (record.plan_id, record.plan_sha256)
                == (self.plan.approval.plan_id, self.plan.digest)
            )
            _need(
                type(record.binding_index) is int
                and 0 <= record.binding_index < len(self.plan.approval.bindings)
            )
            _need(record.process_id == os.getpid() and record.process_start == _start(os.getpid()))
            kernel = self._kernel
            _need(
                not kernel.failed and kernel.active is None and len(kernel.used) < _MAX_NAMES,
                "provider-cohort-busy",
            )
            name = "fixture-" + record.attempt_id + "-" + phase.value
            _need(name not in kernel.used, "provider-cohort-replay")
            group = OperatorFixtureHelperCgroup(self, admission, phase, name, lease)
            kernel.active = group
            kernel.used.add(name)
            try:
                group._prepare()
            except BaseException:
                kernel.failed = True
                raise
            return group

    def prepare_cleanup(
        self, claim: FixtureCleanupClaim, *, lease: OperatorFixtureLease
    ) -> OperatorFixtureHelperCgroup:
        """Derive a unique bounded cleanup leaf from the actual one-use SDK claim."""
        _need(os.getpid() == self._pid)
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - concrete cycle
            FixtureCleanupClaim,
        )

        _need(type(claim) is FixtureCleanupClaim and type(lease) is OperatorFixtureLease)
        _need(claim._executor.parent is self and claim._executor.lease is lease)
        _need(claim._consumed and claim._execution is claim._executor._current)
        _need(os.getpid() == claim._executor._pid)
        with (
            claim._executor._mutex,
            _kernel_available(self._kernel),
            lease.borrow_descriptor(plan=self.plan),
        ):
            claim._validate()
            self.validate()
            admission = claim._original.admission
            _need(admission.plan is self.plan and admission.lease is lease)
            kernel = self._kernel
            _need(
                not kernel.failed and kernel.active is None and len(kernel.used) < _MAX_NAMES,
                "provider-cohort-busy",
            )
            phase = claim.phase
            name = f"fixture-{admission.record.attempt_id}-{phase.value}-{claim.execution_id}"
            _need(name not in kernel.used, "provider-cohort-replay")
            group = OperatorFixtureHelperCgroup(self, admission, phase, name, lease)
            kernel.active = group
            kernel.used.add(name)
            try:
                group._prepare()
            except BaseException:
                kernel.failed = True
                raise
            return group


def _open_control(
    directory: int, name: str, kernel: _KernelParentOwner, *, write: bool
) -> tuple[int, tuple[int, ...]]:
    flags = os.O_WRONLY if write else os.O_RDONLY
    captured = _MetadataDescriptor(
        name,
        flags | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
        directory=directory,
        kernel=kernel,
    )
    try:
        info = captured.qualify()
        _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022)
        return captured.detach(), _identity(info)
    finally:
        captured.close()


class OperatorFixtureHelperCgroup:
    """Retained actual cohort and original fixture pin, never a wire capability."""

    def __init__(
        self,
        parent: ProtectedOperatorFixtureCgroupParent,
        admission: CurrentFixtureAdmission,
        phase: FixtureHelperPhase,
        name: str,
        lease: OperatorFixtureLease,
    ) -> None:
        _need(
            type(parent) is ProtectedOperatorFixtureCgroupParent
            and type(admission) is CurrentFixtureAdmission
        )
        _need(type(lease) is OperatorFixtureLease and type(phase) is FixtureHelperPhase)
        self._parent, self._admission, self._lease, self._name = parent, admission, lease, name
        self._pid, self._token = os.getpid(), object()
        self._descriptor = self._pidfd = self._pin = self._kill = -1
        self._gate_read = self._gate_write = -1
        self._gate_identities: dict[int, tuple[int, ...] | None] = {}
        self._gate_flags: dict[int, int] = {}
        self._controls: dict[str, tuple[int, tuple[int, ...]]] = {}
        self._uncertain_descriptors: tuple[int, ...] = ()
        self._leader: subprocess.Popen[bytes] | None = None
        self._start_ticks = 0
        self._prepared = self._attested = self._removed = self._fenced = False
        self._gate_released = self._gate_aborted = False
        self._ancestry: tuple[tuple[int, ...], ...] = ()
        self._parent_identity = _identity(os.fstat(parent._descriptor))
        record = admission.record
        self.scope = FixtureCohortScope(
            record.plan_id,
            record.plan_sha256,
            record.attempt_id,
            record.digest,
            record.binding_index,
            phase,
            "/system.slice/" + parent.path.name + "/" + name,
        )

    def _owner(self) -> None:
        _need(os.getpid() == self._pid == self._parent._pid)
        _need(self._parent._active is self and not self._fenced)

    def _prepare(self) -> None:
        self._owner()
        with self._lease.borrow_descriptor(plan=self._parent.plan) as descriptor:
            self._pin = os.dup(descriptor)  # Register slot before original-OFD duplication.
        os.mkdir(self._name, mode=0o755, dir_fd=self._parent._descriptor)
        self._descriptor, self._ancestry = _directory(self._parent.path / self._name)
        self._cohort_identity = _identity(os.fstat(self._descriptor))
        self._kill, self._kill_identity = _open_control(
            self._descriptor, "cgroup.kill", self._parent._kernel, write=True
        )
        for name in _FILES:
            self._controls[name] = _open_control(
                self._descriptor, name, self._parent._kernel, write=False
            )
        _need(self._control("cgroup.type").strip() == b"domain")
        self._prepare_effect_pair()
        self._prepared = True

    def _quarantine_gate(self, descriptor: int) -> None:
        kernel = self._parent._kernel
        kernel.pending_descriptors = tuple(
            number for number in kernel.pending_descriptors if number != descriptor
        )
        if descriptor not in kernel.uncertain_descriptors:
            kernel.uncertain_descriptors += (descriptor,)
        if descriptor not in self._uncertain_descriptors:
            self._uncertain_descriptors += (descriptor,)
        self._gate_identities.pop(descriptor, None)
        self._gate_flags.pop(descriptor, None)
        for attribute in ("_gate_read", "_gate_write"):
            if getattr(self, attribute) == descriptor:
                setattr(self, attribute, -1)
        kernel.failed = True

    def _prepare_effect_pair(self) -> None:
        self._owner()
        kernel = self._parent._kernel
        with self._parent._mutex:
            _kernel_healthy(kernel)
            _need(self._gate_read < 0 and self._gate_write < 0 and not self._gate_identities)
            pair = os.pipe2(os.O_CLOEXEC)
            self._gate_read, self._gate_write = pair
            # Both actual allocations are retained BEFORE either first fstat.
            self._gate_identities.update(dict.fromkeys(pair))
            kernel.pending_descriptors += pair
            try:
                for descriptor in pair:
                    info = os.fstat(descriptor)
                    self._gate_identities[descriptor] = _identity(info)
                    kernel.pending_descriptors = tuple(
                        number for number in kernel.pending_descriptors if number != descriptor
                    )
                    _root_gate_info(info)
                    flags = fcntl.fcntl(descriptor, fcntl.F_GETFL)
                    _need(
                        flags & os.O_ACCMODE
                        == (os.O_RDONLY if descriptor == pair[0] else os.O_WRONLY)
                    )
                os.set_blocking(self._gate_write, False)
                self._gate_flags = {number: fcntl.fcntl(number, fcntl.F_GETFL) for number in pair}
                _need(self._gate_flags[self._gate_write] & os.O_NONBLOCK)
                self._effect_pair_current()
            except BaseException:  # noqa: BLE001 - retain every actual unqualified allocation
                for descriptor, identity in tuple(self._gate_identities.items()):
                    if identity is None:
                        self._quarantine_gate(descriptor)  # No numeric close of an unknown slot.
                kernel.failed = True
                for attribute in ("_gate_write", "_gate_read"):
                    if getattr(self, attribute) >= 0:
                        with suppress(
                            BaseException
                        ):  # Known siblings close once; owner stays failed.
                            self._close_owned(attribute)
                raise ProviderCgroupError(_GATE_UNVERIFIED) from None

    def _effect_pair_current(self) -> None:
        self._owner()
        _need(not self._uncertain_descriptors and not self._parent._kernel.failed)
        _need(self._gate_read >= 0 and self._gate_write >= 0)
        for descriptor in (self._gate_read, self._gate_write):
            _need(
                descriptor in self._gate_identities
                and self._gate_identities[descriptor] is not None
            )
            try:
                _need(_identity(os.fstat(descriptor)) == self._gate_identities[descriptor])
                _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) == self._gate_flags[descriptor])
            except BaseException:  # noqa: BLE001 - observed identity can be lost after reuse
                self._quarantine_gate(descriptor)
                raise ProviderCgroupError(_GATE_UNVERIFIED) from None

    def _retained(self) -> None:
        """No paths/proc/lease/files opened: only already retained actual objects."""
        self._owner()
        _need(self._prepared and not self._removed)
        _need(os.getresuid() == (0, 0, 0))
        _need(_identity(os.fstat(self._parent._descriptor)) == self._parent_identity)
        _need(_identity(os.fstat(self._descriptor)) == self._cohort_identity)

    def validate(self) -> None:
        self._retained()
        _kernel_healthy(self._parent._kernel)
        _need(not self._parent._kernel.failed and not self._uncertain_descriptors)
        _need(self._control("cgroup.type").strip() == b"domain")
        self._lease.validate()
        self._admission.validate()
        self._parent.validate()

    def effect_gate_descriptor(self) -> int:
        self._owner()
        with self._parent._mutex:
            self.validate()
            _need(not self._gate_released and not self._gate_aborted)
            return self._gate_read

    def inherited_pin_descriptor(self) -> int:
        self._owner()
        with self._parent._mutex:
            self.validate()
            return self._pin

    def retain_gated(self, leader: subprocess.Popen[bytes]) -> None:
        """Retain actual leader before caller loan postchecks; no current selection."""
        self._owner()
        with self._parent._mutex:
            self._retained()
            _need(type(leader) is subprocess.Popen and self._leader is None)
            self._leader = leader  # Actual Popen retained before any pidfd/proc failure.
            try:
                self._pidfd = os.pidfd_open(leader.pid, 0)
                _pidfd_identity(self._pidfd, leader.pid)
                self._start_ticks = _start(leader.pid)
            except BaseException:
                self._parent._kernel.failed = True
                raise

    def attach_gated(self, leader: subprocess.Popen[bytes]) -> None:
        self._owner()
        with self._parent._mutex:
            self.validate()
            _need(type(leader) is subprocess.Popen and self._leader is leader)
            _need(not self._gate_aborted and not self._gate_released)
            _need(leader.poll() is None and not _poll(self._pidfd))
            _pidfd_identity(self._pidfd, leader.pid)
            _need(_start(leader.pid) == self._start_ticks)
            descriptor, identity = _open_control(
                self._descriptor, "cgroup.procs", self._parent._kernel, write=True
            )
            try:
                _need(identity == self._controls["cgroup.procs"][1])
                _need(os.write(descriptor, str(leader.pid).encode()) == len(str(leader.pid)))
            finally:
                self._parent._kernel.retire(descriptor)
            self._membership()
            _need(not _poll(self._pidfd) and _start(leader.pid) == self._start_ticks)

    def _membership(self) -> None:
        leader = self._leader
        _need(leader is not None)
        if leader is None:
            raise ProviderCgroupError
        _need(
            _read(Path(f"/proc/{leader.pid}/cgroup")).strip()
            == ("0::" + self.scope.cgroup).encode()
        )

    def attest_privileged(self) -> None:
        self._owner()
        with self._parent._mutex:
            self.validate()
            leader = self._leader
            _need(leader is not None)
            if leader is None:
                raise ProviderCgroupError
            with self._lease.borrow_descriptor(plan=self._parent.plan) as donor:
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
                _singleton_task(leader.pid)
                self._membership()
                _need(not _poll(self._pidfd) and _start(leader.pid) == self._start_ticks)
                self._attested = True

    def release_effect(self, dispatch: FixtureEffectDispatch | None = None) -> None:
        """Only the actual SDK dispatch may write the single H then EOF."""
        self._owner()
        from hfcache.storage_provider_fixture_executor import (  # noqa: PLC0415 - concrete SDK cycle
            FixtureEffectDispatch,
        )

        _need(type(dispatch) is FixtureEffectDispatch)
        if dispatch is None:
            raise ProviderCgroupError(_DISPATCH_UNVERIFIED)
        # Exact execution lock BEFORE physical lock, including direct calls.
        with dispatch._release_guard(self), self._parent._mutex:
            self.validate()
            _need(self._attested and not self._gate_released and not self._gate_aborted)
            self._effect_pair_current()
            self._gate_released = True  # Possibly released BEFORE the first write, never replayed.
            error: BaseException | None = None
            try:
                _need(os.write(self._gate_write, b"H") == 1)
            except BaseException as failure:  # noqa: BLE001 - H may have been consumed already
                error = failure
            for attribute in ("_gate_write", "_gate_read"):
                try:
                    self._close_owned(attribute)
                except BaseException as failure:  # noqa: BLE001 - drain finite known pair once
                    if error is None:
                        error = failure
            if error is not None:
                raise ProviderCgroupError(_RELEASE_UNVERIFIED) from None

    def _close_owned(self, attribute: str) -> None:
        descriptor = getattr(self, attribute)
        if descriptor >= 0:
            setattr(self, attribute, -1)
            try:
                if attribute in {"_gate_read", "_gate_write"}:
                    expected = self._gate_identities.pop(descriptor)
                    self._gate_flags.pop(descriptor, None)
                    _need(expected is not None)
                    _need(_identity(os.fstat(descriptor)) == expected)
                self._parent._kernel.retire(descriptor)
            except BaseException:
                if attribute in {"_gate_read", "_gate_write"}:
                    self._quarantine_gate(descriptor)
                elif descriptor not in self._uncertain_descriptors:
                    self._uncertain_descriptors += (descriptor,)
                raise

    def abort_effect(self) -> None:
        self._owner()
        with self._parent._mutex:
            self._retained()
            _need(not self._gate_released)
            self._gate_aborted = True
            failed = False
            for attribute in ("_gate_write", "_gate_read"):
                try:
                    self._close_owned(attribute)
                except BaseException:  # noqa: BLE001 - finite known siblings still close once
                    failed = True
            if failed:
                raise ProviderCgroupError(_GATE_UNVERIFIED)

    def request_kill(self) -> None:
        """Owned kill writer only; no fresh plan/lease/proc/path work or stop claim."""
        self._owner()
        with self._parent._mutex:
            self._retained()
            _need(self._kill >= 0 and _identity(os.fstat(self._kill)) == self._kill_identity)
            _need(os.write(self._kill, b"1") == 1)

    def _control(self, name: str) -> bytes:
        descriptor, identity = self._controls[name]
        _need(_identity(os.fstat(descriptor)) == identity)
        raw = os.pread(descriptor, _BYTES + 1, 0)
        _need(len(raw) <= _BYTES)
        return raw

    def fence_after_join(self) -> FixtureCohortFence:
        self._owner()
        with self._parent._mutex:
            self._retained()
            _need(not self._parent._kernel.failed and not self._uncertain_descriptors)
            leader = self._leader
            _need(leader is not None and (self._attested or self._gate_aborted))
            if leader is None:
                raise ProviderCgroupError
            _need(leader.poll() is not None and _poll(self._pidfd), "provider-cohort-busy")
            _need(type(leader.wait(timeout=0)) is int)
            events = {}
            for line in self._control("cgroup.events").decode("ascii").splitlines():
                key, value = line.split()
                _need(key not in events)
                events[key] = value
            _need(events.get("populated") == "0", "provider-cohort-busy")
            _need(
                not self._control("cgroup.procs").strip()
                and not self._control("cgroup.threads").strip(),
                "provider-cohort-busy",
            )
            # The named entry must still be this original retained cohort.
            _need(
                _identity(
                    os.stat(self._name, dir_fd=self._parent._descriptor, follow_symlinks=False)
                )
                == self._cohort_identity
            )
            os.rmdir(self._name, dir_fd=self._parent._descriptor)
            self._removed = True
            for attribute in ("_gate_write", "_gate_read", "_kill", "_descriptor", "_pidfd"):
                self._close_owned(attribute)
            for name in _FILES:
                descriptor, _identity_value = self._controls.pop(name)
                self._parent._kernel.retire(descriptor)
            self._close_owned("_pin")  # Original fixture exclusion closes last.
            self._fenced = True
            fence = FixtureCohortFence(self, self._token)
            self._parent._active = None
            return fence
