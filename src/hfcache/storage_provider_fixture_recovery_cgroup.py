"""Distinct frozen-owner recovery cohorts and actual helper fences (ADR181, INV026).

The native recovery owner proves cross-process exclusion before joining the
same physical kernel parent. A new registry, parsed scope or a readiness byte
cannot authorize an unmount. Python3.12 stdlib only.
"""

# Concrete roles share private physical custody; no authority is interchangeable.
# ruff: noqa: SLF001
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import threading
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_cgroup import (
    _MAX_NAMES,
    ProviderCgroupError,
    _directory,
    _identity,
    _join_parent,
    _kernel_healthy,
    _need,
    _parent_precheck,
    _pidfd_identity,
    _poll,
    _read,
    _start,
)
from hfcache.storage_provider_fixture_cgroup import _open_control, _root_gate_info
from hfcache.storage_provider_fixture_recovery import ProtectedFixtureRecoveryOwner
from hfcache.storage_provider_helper_cgroup import (
    _host_namespaces,
    _pin_facts,
    _privileged_status,
    _same_pin,
    _singleton_task,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_cgroup import _KernelParentOwner
    from hfcache.storage_provider_fixture_recovery_executor import (
        FixtureRecoveryDispatch,
        FixtureRecoveryExecution,
    )

_BYTES = 65536
_FILES = ("cgroup.type", "cgroup.events", "cgroup.procs", "cgroup.threads")
_GATE_UNVERIFIED = "provider-effect-gate-unverified"
_RELEASE_UNVERIFIED = "provider-effect-release-unverified"


class FixtureRecoveryFence:
    """Actual recovery helper join/exit/empty/removal, never mount absence."""

    def __init__(self, cohort: FixtureRecoveryCohort, token: object) -> None:
        _need(type(cohort) is FixtureRecoveryCohort and cohort._fenced and token is cohort._token)
        self._cohort, self._token, self._pid = cohort, token, os.getpid()
        self.scope, self.cgroup = cohort.scope, cohort.cgroup
        self.cohort_identity, self.parent_identity = (
            cohort._cohort_identity,
            cohort._parent_identity,
        )
        self._mutex = threading.RLock()

    def validate(self) -> None:
        _need(
            os.getpid() == self._pid and self._cohort._fenced and self._token is self._cohort._token
        )

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        self.validate()
        with self._mutex:
            self.validate()
            yield


class ProtectedFixtureRecoveryCgroupParent:
    """Only an actual frozen/exclusive recovery owner may join the old parent."""

    def __init__(self, owner: ProtectedFixtureRecoveryOwner) -> None:
        _need(type(owner) is ProtectedFixtureRecoveryOwner and os.getresuid() == (0, 0, 0))
        self.owner, self._pid = owner, os.getpid()
        self._descriptor, self._closed = -1, False
        self._kernel_owner: _KernelParentOwner | None = None
        self._ancestry: tuple[tuple[int, ...], ...] = ()
        self._uncertain: tuple[int, ...] = ()
        self._path = Path("/")

    def _process(self) -> None:
        _need(os.getpid() == self._pid and not self._closed)

    @property
    def _kernel(self) -> _KernelParentOwner:
        self._process()
        if self._kernel_owner is None:
            raise ProviderCgroupError
        return self._kernel_owner

    @property
    def _mutex(self) -> threading.RLock:
        self._process()
        _need(self._kernel_owner is not None)
        if self._kernel_owner is None:
            raise ProviderCgroupError
        return self._kernel.mutex

    @property
    def _active(self) -> object | None:
        return None if self._kernel_owner is None else self._kernel_owner.active

    def prepare(self, execution: FixtureRecoveryExecution) -> FixtureRecoveryCohort:
        self._process()
        from hfcache.storage_provider_fixture_recovery_executor import (  # noqa: PLC0415 - concrete cycle
            FixtureRecoveryExecution,
        )

        _need(type(execution) is FixtureRecoveryExecution and execution.owner is self.owner)
        _need(execution._executor.parent is self and execution._group is None)
        # Native owner first: actual old broker freeze, shared recovery.lock and
        # same-OFD custody precede this process-local physical registry.
        with execution._executor._mutex, self.owner.borrow_parent(execution) as loan:
            _parent_precheck(loan.path)
            if self._kernel_owner is None:
                self._descriptor = os.dup(loan.descriptor)
                try:
                    _need(_identity(os.fstat(self._descriptor)) == loan.identity)
                    self._kernel_owner = _join_parent(loan.path, loan.ancestry)
                    self._ancestry, self._path = loan.ancestry, loan.path
                except BaseException:
                    self._uncertain += (self._descriptor,)
                    self._descriptor = -1
                    raise
            else:
                _need(self._path == loan.path and self._ancestry == loan.ancestry)
                _need(_identity(os.fstat(self._descriptor)) == loan.identity)
        kernel = self._kernel
        _need(kernel is not None)
        if kernel is None:
            raise ProviderCgroupError
        with execution._executor._mutex, kernel.mutex:
            _kernel_healthy(kernel)
            _need(
                not self._uncertain and kernel.active is None and len(kernel.used) < _MAX_NAMES,
                "provider-cohort-busy",
            )
            name = "recovery-" + execution.scope.recovery_id + "-" + execution.execution_id
            _need(name not in kernel.used, "provider-cohort-replay")
            cohort = FixtureRecoveryCohort(self, execution, name)
            kernel.active = cohort
            kernel.used.add(name)
            execution._group = cohort  # Actual ownership before duplication/mkdir.
            try:
                cohort._prepare()
            except BaseException:
                kernel.failed = True
                raise
            return cohort

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        kernel = self._kernel_owner
        if self._closed:
            _need(not self._uncertain and (kernel is None or not kernel.failed))
            return
        if kernel is None:
            _need(self._descriptor < 0 and not self._uncertain)
            self._closed = True
            return
        with kernel.mutex:
            _need(
                not kernel.failed and not self._uncertain and self._active is None,
                "provider-cohort-busy",
            )
            self._closed = True
            descriptor, self._descriptor = self._descriptor, -1
            try:
                kernel.retire(descriptor)
            except BaseException:
                self._uncertain += (descriptor,)
                raise


class FixtureRecoveryCohort:
    """Actual helper, two inherited OFD pins and retained kill/gate controls."""

    def __init__(
        self,
        parent: ProtectedFixtureRecoveryCgroupParent,
        execution: FixtureRecoveryExecution,
        name: str,
    ) -> None:
        _need(
            type(parent) is ProtectedFixtureRecoveryCgroupParent and parent.owner is execution.owner
        )
        self._parent, self.execution, self._name = parent, execution, name
        self._pid, self._token = os.getpid(), object()
        self._descriptor = self._pidfd = self._original_pin = self._recovery_pin = self._kill = -1
        self._gate_read = self._gate_write = -1
        self._gate_identities: dict[int, tuple[int, ...] | None] = {}
        self._gate_flags: dict[int, int] = {}
        self._owned: dict[int, tuple[int, ...] | None] = {}
        self._pin_provenance: dict[int, object] = {}
        self._controls: dict[str, tuple[int, tuple[int, ...]]] = {}
        self._uncertain_descriptors: tuple[int, ...] = ()
        self._leader: subprocess.Popen[bytes] | None = None
        self._start_ticks = 0
        self._prepared = self._attested = self._removed = self._fenced = False
        self._gate_released = self._gate_aborted = False
        self._ancestry: tuple[tuple[int, ...], ...] = ()
        self._parent_identity = _identity(os.fstat(parent._descriptor))
        self.scope = execution.scope
        self.cgroup = "/system.slice/" + parent._path.name + "/" + name

    def _owner(self) -> None:
        _need(os.getpid() == self._pid == self._parent._pid)
        _need(self._parent._active is self and not self._fenced)

    def _remember(self, descriptor: int) -> int:
        self._owned[descriptor] = None
        kernel = self._parent._kernel
        kernel.pending_descriptors += (descriptor,)
        try:
            info = os.fstat(descriptor)
            self._owned[descriptor] = _identity(info)
            kernel.pending_descriptors = tuple(
                number for number in kernel.pending_descriptors if number != descriptor
            )
        except BaseException:
            self._quarantine(descriptor)
            raise
        return descriptor

    def _quarantine(self, descriptor: int) -> None:
        kernel = self._parent._kernel
        kernel.pending_descriptors = tuple(
            number for number in kernel.pending_descriptors if number != descriptor
        )
        if descriptor not in kernel.uncertain_descriptors:
            kernel.uncertain_descriptors += (descriptor,)
        if descriptor not in self._uncertain_descriptors:
            self._uncertain_descriptors += (descriptor,)
        self._owned.pop(descriptor, None)
        kernel.failed = True

    def _prepare(self) -> None:
        self._owner()
        with self.execution.owner.borrow_unmount_inputs(self.execution) as loan:
            self._original_pin = self._remember(os.dup(loan.original_pin_fd))
            self._recovery_pin = self._remember(os.dup(loan.recovery_pin_fd))
            for pin in (self._original_pin, self._recovery_pin):
                self._pin_provenance[pin] = _pin_facts(_read(Path(f"/proc/self/fdinfo/{pin}")))
        os.mkdir(self._name, mode=0o755, dir_fd=self._parent._descriptor)
        self._descriptor, self._ancestry = _directory(self._parent._path / self._name)
        self._cohort_identity = _identity(os.fstat(self._descriptor))
        self._owned[self._descriptor] = self._cohort_identity
        self._kill, self._kill_identity = _open_control(
            self._descriptor, "cgroup.kill", self._parent._kernel, write=True
        )
        self._owned[self._kill] = self._kill_identity
        for name in _FILES:
            self._controls[name] = _open_control(
                self._descriptor, name, self._parent._kernel, write=False
            )
            descriptor, identity = self._controls[name]
            self._owned[descriptor] = identity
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

    def _parent_known(self) -> None:
        parent, kernel = self._parent, self._parent._kernel
        descriptor = parent._descriptor
        _need(descriptor >= 0 and descriptor not in parent._uncertain)
        _need(
            descriptor not in kernel.uncertain_descriptors
            and descriptor not in kernel.pending_descriptors
        )
        try:
            _need(_identity(os.fstat(descriptor)) == self._parent_identity)
        except BaseException:  # noqa: BLE001 - actual parent identity lost, retain shared custody
            if descriptor not in parent._uncertain:
                parent._uncertain += (descriptor,)
            if descriptor not in kernel.uncertain_descriptors:
                kernel.uncertain_descriptors += (descriptor,)
            kernel.failed = True
            raise ProviderCgroupError(_GATE_UNVERIFIED) from None

    def _known_descriptor(self, descriptor: int, expected: tuple[int, ...]) -> None:
        _need(descriptor >= 0 and descriptor not in self._uncertain_descriptors)
        kernel = self._parent._kernel
        _need(
            descriptor not in kernel.pending_descriptors
            and descriptor not in kernel.uncertain_descriptors
        )
        try:
            _need(self._owned.get(descriptor) == expected)
            _need(_identity(os.fstat(descriptor)) == expected)
        except BaseException:  # noqa: BLE001 - quarantine detected unknown slot without numeric retry
            self._quarantine(descriptor)
            raise ProviderCgroupError(_GATE_UNVERIFIED) from None

    def _retained(self) -> None:
        self._owner()
        _need(self._prepared and not self._removed and os.getresuid() == (0, 0, 0))
        self._parent_known()
        self._known_descriptor(self._descriptor, self._cohort_identity)

    def validate(self) -> None:
        self._retained()
        _kernel_healthy(self._parent._kernel)
        _need(not self._uncertain_descriptors)
        self.execution.owner.validate_retained(self.execution)
        _need(self._control("cgroup.type").strip() == b"domain")

    def effect_gate_descriptor(self) -> int:
        self._owner()
        with self.execution._executor._mutex, self._parent._mutex:
            self.validate()
            _need(not self._gate_released and not self._gate_aborted)
            self._effect_pair_current()
            return self._gate_read

    def inherited_pin_descriptors(self) -> tuple[int, int]:
        self._owner()
        with self.execution._executor._mutex, self._parent._mutex:
            self.validate()
            _need(self._original_pin >= 0 and self._recovery_pin >= 0)
            return self._original_pin, self._recovery_pin

    def retain_gated(self, leader: subprocess.Popen[bytes]) -> None:
        self._owner()
        with self._parent._mutex:
            self._retained()
            _need(type(leader) is subprocess.Popen and self._leader is None)
            self._leader = leader
            try:
                self._pidfd = self._remember(os.pidfd_open(leader.pid, 0))
                _pidfd_identity(self._pidfd, leader.pid)
                self._start_ticks = _start(leader.pid)
            except BaseException:
                self._parent._kernel.failed = True
                raise

    def attach_gated(self, leader: subprocess.Popen[bytes]) -> None:
        self._owner()
        with self.execution._executor._mutex, self._parent._mutex:
            self.validate()
            _need(type(leader) is subprocess.Popen and self._leader is leader)
            _need(not self._gate_aborted and not self._gate_released)
            _need(leader.poll() is None and not _poll(self._pidfd))
            _pidfd_identity(self._pidfd, leader.pid)
            _need(_start(leader.pid) == self._start_ticks)
            descriptor, identity = _open_control(
                self._descriptor, "cgroup.procs", self._parent._kernel, write=True
            )
            self._owned[descriptor] = identity
            try:
                _need(identity == self._controls["cgroup.procs"][1])
                _need(os.write(descriptor, str(leader.pid).encode()) == len(str(leader.pid)))
            finally:
                self._close_descriptor(descriptor)
            self._membership()
            _need(not _poll(self._pidfd) and _start(leader.pid) == self._start_ticks)

    def _membership(self) -> None:
        leader = self._leader
        if leader is None:
            raise ProviderCgroupError
        _need(_read(Path(f"/proc/{leader.pid}/cgroup")).strip() == ("0::" + self.cgroup).encode())

    def attest_privileged(self) -> None:
        self._owner()
        with self.execution._executor._mutex, self._parent._mutex:
            self.validate()
            leader = self._leader
            if leader is None:
                raise ProviderCgroupError
            with self.execution.owner.borrow_unmount_inputs(self.execution) as loan:
                _need(not _poll(self._pidfd))
                _pidfd_identity(self._pidfd, leader.pid)
                _need(_start(leader.pid) == self._start_ticks)
                _host_namespaces(leader.pid)
                _privileged_status(_read(Path(f"/proc/{leader.pid}/status")), leader.pid)
                _singleton_task(leader.pid)
                self._membership()
                for donor, pin, creator in (
                    (
                        loan.original_pin_fd,
                        self._original_pin,
                        json.loads(loan.old_owner_json)["flock_creator_pid"],
                    ),
                    (loan.recovery_pin_fd, self._recovery_pin, os.getpid()),
                ):
                    info = os.fstat(donor)
                    inherited = Path(f"/proc/{leader.pid}/fd/{pin}").stat()
                    _need(_identity(info) == _identity(inherited) == _identity(os.fstat(pin)))
                    _same_pin(
                        _read(Path(f"/proc/self/fdinfo/{donor}")),
                        _read(Path(f"/proc/{leader.pid}/fdinfo/{pin}")),
                        info,
                        creator,
                    )
                _host_namespaces(leader.pid)
                _singleton_task(leader.pid)
                self._membership()
                _need(not _poll(self._pidfd) and _start(leader.pid) == self._start_ticks)
                self._attested = True

    def release_effect(self, dispatch: FixtureRecoveryDispatch) -> None:
        self._owner()
        from hfcache.storage_provider_fixture_recovery_executor import (  # noqa: PLC0415 - concrete cycle
            FixtureRecoveryDispatch,
        )

        _need(type(dispatch) is FixtureRecoveryDispatch)
        with dispatch._release_guard(self), self._parent._mutex:
            self.validate()
            _need(self._attested and not self._gate_released and not self._gate_aborted)
            self._effect_pair_current()
            self._gate_released = True
            error: BaseException | None = None
            try:
                _need(os.write(self._gate_write, b"H") == 1)
            except BaseException as failure:  # noqa: BLE001 - retain uncertainty while finite known closes drain
                error = failure
            for attribute in ("_gate_write", "_gate_read"):
                try:
                    self._close_owned(attribute)
                except BaseException as failure:  # noqa: BLE001 - retain uncertainty while finite known closes drain
                    if error is None:
                        error = failure
            if error is not None:
                raise ProviderCgroupError(_RELEASE_UNVERIFIED) from None

    def _close_descriptor(self, descriptor: int) -> None:
        expected = self._owned.pop(descriptor, None)
        try:
            if descriptor in self._pin_provenance:
                _need(
                    _pin_facts(_read(Path(f"/proc/self/fdinfo/{descriptor}")))
                    == self._pin_provenance[descriptor]
                )
            _need(expected is not None and _identity(os.fstat(descriptor)) == expected)
            self._parent._kernel.retire(descriptor)
            self._pin_provenance.pop(descriptor, None)
        except BaseException:
            self._quarantine(descriptor)
            raise

    def _close_owned(self, attribute: str) -> None:
        descriptor = getattr(self, attribute)
        if descriptor >= 0:
            setattr(self, attribute, -1)
            if attribute in {"_gate_read", "_gate_write"}:
                try:
                    expected = self._gate_identities.pop(descriptor)
                    self._gate_flags.pop(descriptor, None)
                    _need(expected is not None and _identity(os.fstat(descriptor)) == expected)
                    self._parent._kernel.retire(descriptor)
                except BaseException:
                    self._quarantine_gate(descriptor)
                    raise
            else:
                self._close_descriptor(descriptor)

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
                except BaseException:  # noqa: BLE001 - finite known sibling cleanup
                    failed = True
            if failed:
                raise ProviderCgroupError(_GATE_UNVERIFIED)

    def request_kill(self) -> None:
        self._owner()
        with self._parent._mutex:
            # Retained kill needs this actual writer, not healthy unrelated
            # parent/cohort/source descriptors, new opens or a stop assumption.
            _need(os.getresuid() == (0, 0, 0))
            self._known_descriptor(self._kill, self._kill_identity)
            try:
                _need(os.write(self._kill, b"1") == 1)
            except BaseException:  # noqa: BLE001 - write may have happened; retain uncertain writer
                self._quarantine(self._kill)
                raise ProviderCgroupError(_GATE_UNVERIFIED) from None

    def _control(self, name: str) -> bytes:
        descriptor, identity = self._controls[name]
        self._known_descriptor(descriptor, identity)
        try:
            raw = bytearray()
            while len(raw) <= _BYTES:
                part = os.pread(descriptor, min(65536, _BYTES + 1 - len(raw)), len(raw))
                if not part:
                    break
                raw.extend(part)
            _need(len(raw) <= _BYTES)
            self._known_descriptor(descriptor, identity)
        except BaseException:  # noqa: BLE001 - quarantine detected unknown slot without numeric retry
            self._quarantine(descriptor)
            raise ProviderCgroupError(_GATE_UNVERIFIED) from None
        return bytes(raw)

    def fence_after_join(self) -> FixtureRecoveryFence:
        self._owner()
        with self._parent._mutex:
            self._retained()
            _need(not self._parent._kernel.failed and not self._uncertain_descriptors)
            leader = self._leader
            if leader is None:
                raise ProviderCgroupError
            _need(self._attested or self._gate_aborted)
            _need(leader.poll() is not None and _poll(self._pidfd), "provider-cohort-busy")
            _need(type(leader.wait(timeout=0)) is int)
            events = {}
            for line in self._control("cgroup.events").splitlines():
                key, value = line.split()
                _need(key not in events)
                events[key] = value
            _need(events.get(b"populated") == b"0", "provider-cohort-busy")
            _need(
                not self._control("cgroup.procs").strip()
                and not self._control("cgroup.threads").strip(),
                "provider-cohort-busy",
            )
            _need(
                _identity(
                    os.stat(self._name, dir_fd=self._parent._descriptor, follow_symlinks=False)
                )
                == self._cohort_identity
            )
            os.rmdir(self._name, dir_fd=self._parent._descriptor)
            self._removed = True
            error: BaseException | None = None
            # All finite known non-pin slots drain once; both pins stay held if
            # any uncertainty prevents the actual fence.
            for attribute in ("_gate_write", "_gate_read", "_kill", "_descriptor", "_pidfd"):
                try:
                    self._close_owned(attribute)
                except BaseException as failure:  # noqa: BLE001 - retain uncertainty while finite known closes drain
                    error = failure
            for name in _FILES:
                descriptor, _ = self._controls.pop(name)
                try:
                    self._close_descriptor(descriptor)
                except BaseException as failure:  # noqa: BLE001 - retain uncertainty while finite known closes drain
                    error = failure
            if error is not None:
                raise ProviderCgroupError(_GATE_UNVERIFIED) from None
            self._close_owned("_original_pin")
            self._close_owned("_recovery_pin")
            self._fenced = True
            fence = FixtureRecoveryFence(self, self._token)
            self._parent._kernel.active = None
            return fence
