"""Protected kernel payload cohorts, not whole-provider stop custody (INV-026).

Python3.12/stdlib TCB. The caller must run in the independently qualified Root
provider service. A gated fixed Root stage is attached before it drops privilege;
application execution is released only after attest_unprivileged succeeds.
No timeout, leader exit or serialized fact supplies a cohort fence.
"""

# These three classes are one Root-owned custody implementation.
# ruff: noqa: SLF001

from __future__ import annotations

import os
import re
import select
import stat
import subprocess
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, MountRecord, parse_mountinfo
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_broker import QualifiedProviderExecutionContext
    from hfcache.storage_provider_failed_realization_drain import FailedRealizationDrain
    from hfcache.storage_provider_helper_cgroup import HelperPhase, ProviderHelperCgroup
    from hfcache.storage_provider_protocol import ProviderMessage

_ROOT = Path("/sys/fs/cgroup")
_BYTES = 65536
_MAX_NAMES = 4096
_MAX_PARENTS = 32
_REGISTRY_PID = os.getpid()
_REGISTRY_MUTEX = threading.RLock()
_PARENT_OWNERS: dict[tuple[int, ...], _KernelParentOwner] = {}
_REGISTRY_FAILED = False
_REGISTRY_UNCERTAIN_DESCRIPTORS: tuple[int, ...] = ()
_REGISTRY_PENDING_DESCRIPTORS: tuple[int, ...] = ()
_START_FIELD = 19  # /proc/PID/stat field22 after the pid/comm prefix.
_PHASES = frozenset(
    {
        "validate",
        "initialize-parent",
        "initialize-archive",
        "initialize-validate",
        "original-checkpoint",
    }
)


def _descriptors_known() -> None:
    # Parent-only lifecycle dependency. Captured child helpers import this
    # module's pure proc/identity functions without importing this owner module.
    from hfcache.storage_provider_descriptors import descriptors_known  # noqa: PLC0415

    descriptors_known()


class ProviderCgroupError(ValueError):
    """Fixed private refusal; never disclose protected file or process contents."""


class _KernelParentOwner:
    """Private physical-owner ledger, not either wrapper's admission authority."""

    def __init__(
        self, path: Path, namespace: tuple[int, int], ancestry: tuple[tuple[int, ...], ...]
    ) -> None:
        self.pid, self.path, self.namespace, self.ancestry = os.getpid(), path, namespace, ancestry
        self.mutex = threading.RLock()
        self.active: object | None = None
        self.used: set[str] = set()
        self.failed = False
        self.uncertain_descriptors: tuple[int, ...] = ()
        self.pending_descriptors: tuple[int, ...] = ()

    def retire(self, descriptor: int) -> None:
        _need(os.getpid() == self.pid and descriptor >= 0)
        with self.mutex:
            _need(
                descriptor not in self.uncertain_descriptors
                and descriptor not in self.pending_descriptors
            )
            try:
                os.close(descriptor)
            except BaseException:
                self.failed = True
                self.uncertain_descriptors += (descriptor,)
                raise


def _registry_guard() -> None:
    # No child reinitialization: inherited registry mutexes may be held at fork.
    _need(os.getpid() == _REGISTRY_PID)


def _parent_precheck(path: Path) -> None:
    _registry_guard()
    with _REGISTRY_MUTEX:
        _need(not _REGISTRY_FAILED, "provider-cohort-busy")
        matching = [item for item in _PARENT_OWNERS.values() if item.path == path]
        _need(all(not item.failed for item in matching), "provider-cohort-busy")
        _need(bool(matching) or len(_PARENT_OWNERS) < _MAX_PARENTS, "provider-cohort-busy")


def _join_parent(path: Path, ancestry: tuple[tuple[int, ...], ...]) -> _KernelParentOwner:
    _registry_guard()
    info = Path("/proc/self/ns/cgroup").stat()
    namespace = info.st_dev, info.st_ino
    key = (*namespace, *ancestry[-1][:2])
    with _REGISTRY_MUTEX:
        _need(not _REGISTRY_FAILED, "provider-cohort-busy")
        # A physical key alone must not turn a recreated pathname into a new
        # execution lane while the old generation retains custody/history.
        prior = [item for item in _PARENT_OWNERS.values() if item.path == path]
        _need(
            all((item.namespace, item.ancestry) == (namespace, ancestry) for item in prior),
            "provider-parent-generation-unknown",
        )
        owner = _PARENT_OWNERS.get(key)
        if owner is None:
            _need(len(_PARENT_OWNERS) < _MAX_PARENTS, "provider-cohort-busy")
            owner = _KernelParentOwner(path, namespace, ancestry)
            _PARENT_OWNERS[key] = owner
        _need(owner.pid == os.getpid() and not owner.failed, "provider-cohort-busy")
        _need((owner.path, owner.ancestry) == (path, ancestry))
        return owner


def _retire_unjoined_parent(path: Path, descriptor: int) -> None:
    """Unknown physical ownership can deny fresh wrappers, never create authority."""
    _registry_guard()
    with _REGISTRY_MUTEX:
        existing = [item for item in _PARENT_OWNERS.values() if item.path == path]
    if existing:
        _need(len(existing) == 1)
        existing[0].failed = True
        existing[0].retire(descriptor)
        return
    _raw_close(descriptor)


def _raw_close(descriptor: int) -> None:
    """Cold kernel metadata has no physical owner yet; unknown close denies entry."""
    global _REGISTRY_FAILED, _REGISTRY_UNCERTAIN_DESCRIPTORS  # noqa: PLW0603 - permanent process denial
    _registry_guard()
    with _REGISTRY_MUTEX:
        _need(
            descriptor not in _REGISTRY_UNCERTAIN_DESCRIPTORS
            and descriptor not in _REGISTRY_PENDING_DESCRIPTORS
        )
        try:
            os.close(descriptor)
        except BaseException:
            _REGISTRY_FAILED = True
            _REGISTRY_UNCERTAIN_DESCRIPTORS += (descriptor,)
            raise


@contextmanager
def _kernel_available(kernel: _KernelParentOwner) -> Generator[None]:
    _need(os.getpid() == kernel.pid)
    with kernel.mutex:
        _kernel_healthy(kernel)
        _need(
            not kernel.failed and kernel.active is None and len(kernel.used) < _MAX_NAMES,
            "provider-cohort-busy",
        )
        yield


def _kernel_healthy(kernel: _KernelParentOwner) -> None:
    _registry_guard()
    _need(
        os.getpid() == kernel.pid and not _REGISTRY_FAILED and not kernel.failed,
        "provider-cohort-busy",
    )
    _descriptors_known()


def _validate_parent_kernel(
    path: Path, held: int, expected: tuple[tuple[int, ...], ...], kernel: _KernelParentOwner
) -> None:
    mount = ProtectedProviderCgroupParent._mount_proof()
    descriptor, ancestry = _directory(path)
    try:
        _need(ancestry == expected)
        _need(_identity(os.fstat(descriptor)) == _identity(os.fstat(held)))
        info = os.fstat(descriptor)
        _need((os.major(info.st_dev), os.minor(info.st_dev)) == mount.device)
        membership = _read(Path("/proc/self/cgroup")).decode().strip()
        base = "/system.slice/" + path.name
        _need(membership in {"0::" + base, "0::" + base + "/broker"})
        _need(_at(descriptor, "cgroup.type").strip() == b"domain")
        _at(descriptor, "cgroup.procs")
        _at(descriptor, "cgroup.threads")
    finally:
        kernel.retire(descriptor)


def _need(value: object, reason: str = "provider-cohort-unverified") -> None:
    if not value:
        raise ProviderCgroupError(reason)


def _read(path: Path, maximum: int = _BYTES) -> bytes:
    with path.open("rb") as stream:
        value = stream.read(maximum + 1)
    _need(len(value) <= maximum)
    return value


class _MetadataDescriptor:
    """Scoped first-identity custody; uncertain numeric slots are never closed.

    Successful handoff ends this temporary ledger entry. Existing concrete
    owners retain the qualified descriptor; this is no execution authority.
    """

    def __init__(
        self,
        name: str,
        flags: int,
        *,
        directory: int | None = None,
        kernel: _KernelParentOwner | None = None,
    ) -> None:
        self._pid, self._kernel = os.getpid(), kernel
        self._descriptor = -1
        self._identity: tuple[int, ...] | None = None
        self._owner()
        with self._mutex():
            if kernel is None:
                _need(not _REGISTRY_FAILED, "provider-cohort-busy")
            else:
                _kernel_healthy(kernel)
            descriptor = os.open(name, flags, dir_fd=directory)
            self._descriptor = descriptor
            self._pending((*self._pending(), descriptor))

    def _owner(self) -> None:
        _registry_guard()  # Before either inherited mutex, including cleanup.
        _need(os.getpid() == self._pid)
        if self._kernel is not None:
            _need(os.getpid() == self._kernel.pid)

    def _mutex(self) -> threading.RLock:
        return _REGISTRY_MUTEX if self._kernel is None else self._kernel.mutex

    def _pending(self, value: tuple[int, ...] | None = None) -> tuple[int, ...]:
        global _REGISTRY_PENDING_DESCRIPTORS  # noqa: PLW0603 - finite cold capture ledger
        if self._kernel is None:
            if value is not None:
                _REGISTRY_PENDING_DESCRIPTORS = value
            return _REGISTRY_PENDING_DESCRIPTORS
        if value is not None:
            self._kernel.pending_descriptors = value
        return self._kernel.pending_descriptors

    def _quarantine(self) -> None:
        global _REGISTRY_FAILED, _REGISTRY_UNCERTAIN_DESCRIPTORS  # noqa: PLW0603
        descriptor, self._descriptor = self._descriptor, -1
        self._pending(tuple(item for item in self._pending() if item != descriptor))
        if self._kernel is None:
            _REGISTRY_FAILED = True
            _REGISTRY_UNCERTAIN_DESCRIPTORS += (descriptor,)
        else:
            self._kernel.failed = True
            self._kernel.uncertain_descriptors += (descriptor,)

    @property
    def descriptor(self) -> int:
        self._owner()
        _need(self._descriptor >= 0)
        return self._descriptor

    def qualify(self) -> os.stat_result:
        self._owner()
        with self._mutex():
            _need(self._descriptor >= 0 and self._identity is None)
            try:
                info = os.fstat(self._descriptor)
                self._identity = _identity(info)
            except BaseException:
                self._quarantine()  # No close: even the first fstat may have reused this slot.
                raise
            return info

    def detach(self) -> int:
        self._owner()
        with self._mutex():
            _need(self._descriptor >= 0 and self._identity is not None)
            descriptor, self._descriptor = self._descriptor, -1
            self._pending(tuple(item for item in self._pending() if item != descriptor))
            return descriptor

    def close(self) -> None:
        self._owner()
        with self._mutex():
            if self._descriptor < 0:
                return
            try:
                _need(self._identity is not None)
                _need(_identity(os.fstat(self._descriptor)) == self._identity)
            except BaseException:
                self._quarantine()
                raise
            descriptor = self.detach()  # Ownership leaves before any fallible close.
            if self._kernel is None:
                _raw_close(descriptor)
            else:
                self._kernel.retire(descriptor)


def _at(directory: int, name: str, value: bytes | None = None) -> bytes:
    flags = os.O_RDONLY if value is None else os.O_WRONLY
    captured = _MetadataDescriptor(
        name, flags | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, directory=directory
    )
    try:
        info = captured.qualify()
        _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022)
        if value is not None:
            _need(os.write(captured.descriptor, value) == len(value))
            return b""
        result = os.read(captured.descriptor, _BYTES + 1)
        _need(len(result) <= _BYTES)
        return result
    finally:
        captured.close()


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid


def _directory(path: Path) -> tuple[int, tuple[tuple[int, ...], ...]]:
    """Every common cgroup ancestor must deny service-user migration writes."""
    captured = _MetadataDescriptor("/", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    identities = []
    try:
        info = captured.qualify()
        _need(info.st_uid == 0 and not info.st_mode & 0o022)
        identities.append(_identity(info))
        current = Path("/")
        if current.is_relative_to(_ROOT):
            _at(captured.descriptor, "cgroup.procs")
            _at(captured.descriptor, "cgroup.threads")
        for component in path.parts[1:]:
            current = current / component
            child = _MetadataDescriptor(
                component,
                os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                directory=captured.descriptor,
            )
            try:
                info = child.qualify()
                _need(info.st_uid == 0 and not info.st_mode & 0o022)
            except BaseException:
                child.close()
                raise
            previous, captured = captured, child
            previous.close()  # The new child is already qualified if this close fails.
            identities.append(_identity(info))
            if current.is_relative_to(_ROOT):
                _at(captured.descriptor, "cgroup.procs")
                _at(captured.descriptor, "cgroup.threads")
        return captured.detach(), tuple(identities)
    finally:
        captured.close()


def _start(pid: int) -> int:
    raw = _read(Path(f"/proc/{pid}/stat"))
    _need(raw.startswith(f"{pid} (".encode()))
    fields = raw.rpartition(b") ")[2].split()
    _need(len(fields) > _START_FIELD and fields[_START_FIELD].isdigit())
    return int(fields[_START_FIELD])


def _poll(descriptor: int) -> bool:
    poller = select.poll()
    poller.register(descriptor, select.POLLIN | select.POLLHUP | select.POLLERR)
    return bool(poller.poll(0))


def _pidfd_identity(descriptor: int, pid: int) -> None:
    rows = _read(Path(f"/proc/self/fdinfo/{descriptor}")).splitlines()
    values = [line.removeprefix(b"Pid:\t") for line in rows if line.startswith(b"Pid:\t")]
    _need(values == [str(pid).encode()])


@dataclass(frozen=True, slots=True)
class PayloadCohortScope:
    controller_id: str
    operation_id: str
    owner_id: str
    request_digest: str
    phase: str
    cgroup: str


class PayloadCohortFence:
    """Stable removed-cgroup fact held locally; manager custody remains separate."""

    def __init__(self, cohort: ProviderPayloadCgroup, token: object) -> None:
        _need(cohort._fenced and token is cohort._token)
        self.scope = cohort.scope
        self._pid, self._token = os.getpid(), token
        self._mutex = threading.RLock()

    def validate(self) -> None:
        _need(os.getpid() == self._pid)

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        self.validate()
        with self._mutex:
            # No filesystem, SQL, socket or process observation under SQL commit.
            self.validate()
            yield


class ProtectedProviderCgroupParent:
    """One Root-owned system-service payload slot; no user-slice fallback."""

    def __init__(self, bootstrap: ProtectedProviderBootstrap, *, unit: str) -> None:
        _need(type(bootstrap) is ProtectedProviderBootstrap and os.getresuid() == (0, 0, 0))
        _need(
            unit == "hfcache-storage-provider.service"
            or re.fullmatch(r"hfcache-storage-provider-test-[a-f0-9]{12}\.service", unit)
        )
        self.bootstrap = bootstrap
        self.path = _ROOT / "system.slice" / unit
        _descriptors_known()
        _parent_precheck(self.path)
        bootstrap.validate_protected_inputs()
        self._mount_proof()
        self._pid = os.getpid()
        self._closed = False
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

    @property
    def _used(self) -> set[str]:
        return self._kernel.used

    @property
    def _failed(self) -> bool:
        return self._kernel.failed

    @_failed.setter
    def _failed(self, value: bool) -> None:
        _need(value or not self._kernel.failed)
        self._kernel.failed = value

    @staticmethod
    def _mount_proof() -> MountRecord:
        _need(Path("/proc/self/ns/cgroup").stat().st_ino == Path("/proc/1/ns/cgroup").stat().st_ino)
        rows = parse_mountinfo(_read(Path("/proc/self/mountinfo"), MAX_MOUNTINFO_BYTES))
        mounts = tuple(row for row in rows if row.mount_point.is_relative_to(_ROOT))
        _need(len(mounts) == 1 and str(mounts[0].mount_point) == str(_ROOT))
        _need(mounts[0].filesystem_type == "cgroup2" and str(mounts[0].root) == "/")
        return mounts[0]

    def validate(self) -> None:
        _need(os.getpid() == self._pid and not self._closed)
        _descriptors_known()
        _kernel_healthy(self._kernel)
        self.bootstrap.validate_protected_inputs()
        try:
            _validate_parent_kernel(self.path, self._descriptor, self._ancestry, self._kernel)
        except BaseException:
            self._failed = True
            raise

    def prepare(
        self, message: ProviderMessage, *, phase: str, lease: ProviderArchiveLease
    ) -> ProviderPayloadCgroup:
        _need(os.getpid() == self._pid)
        _descriptors_known()
        with _kernel_available(self._kernel), lease.borrow_descriptor(bootstrap=self.bootstrap):
            self.validate()
            self.bootstrap.authorize(message)
            request = message.request
            if request is None:
                raise ProviderCgroupError
            _need(phase in _PHASES)
            _need(
                (request.action in {"validate", "realize"} and phase == "validate")
                or (request.action == "initialize" and phase.startswith("initialize-"))
                or (
                    phase == "original-checkpoint"
                    and request.action == "validate"
                    and request.target_id == "default"
                    and request.original_root is not None
                    and request.archive_subdirectory is None
                )
            )
            _need(
                not self._failed and self._active is None and len(self._used) < _MAX_NAMES,
                "provider-cohort-busy",
            )
            name = "payload-" + message.operation_id + "-" + phase
            _need(name not in self._used, "provider-cohort-replay")
            try:
                os.mkdir(name, mode=0o755, dir_fd=self._descriptor)
                # Constructor failure retains the artifact and refuses new work.
                self._used.add(name)
                group = ProviderPayloadCgroup(self, message, phase, name, lease)
            except BaseException:
                self._failed = True
                raise
            self._active = group
            return group

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            if self._closed:
                return
            _need(not self._failed and self._active is None, "provider-cohort-busy")
            self._closed = True
            descriptor, self._descriptor = self._descriptor, -1
            self._kernel.retire(descriptor)

    def prepare_helper(
        self,
        message: ProviderMessage,
        *,
        phase: HelperPhase,
        lease: ProviderArchiveLease,
        failed_realization: FailedRealizationDrain | None = None,
    ) -> ProviderHelperCgroup:
        """One positively gated privileged role in the existing payload lane."""
        _need(os.getpid() == self._pid)
        _need(type(lease) is ProviderArchiveLease)
        _descriptors_known()
        from hfcache.storage_provider_helper_cgroup import (  # noqa: PLC0415 - distinct private role
            HelperPhase,
            ProviderHelperCgroup,
        )
        from hfcache.storage_provider_protocol import (  # noqa: PLC0415
            decode_request,
            encode_request,
        )

        _need(type(phase) is HelperPhase)
        with _kernel_available(self._kernel), lease.borrow_descriptor(bootstrap=self.bootstrap):
            self.validate()
            message = decode_request(encode_request(message))
            request = message.request
            _need(request is not None)
            if request is None:
                raise ProviderCgroupError
            _need(request.target_id != "default")
            if phase is HelperPhase.UNMOUNT_FAILED_REALIZATION:
                from hfcache.storage_provider_failed_realization_drain import (  # noqa: PLC0415
                    FailedRealizationDrain,
                )

                if type(failed_realization) is not FailedRealizationDrain:
                    raise ProviderCgroupError
                held = failed_realization._mounted
                _need(
                    held._receiver.executor.parent is self
                    and held._item.message == message
                    and held._lease is lease
                    and request.action == "realize"
                )
                failed_realization._refresh_before_launch()
            elif failed_realization is not None:
                raise ProviderCgroupError
            elif phase in {HelperPhase.MOUNT_CONTROL, HelperPhase.UNMOUNT_CONTROL}:
                _need(request.action == "initialize")
                self.bootstrap.authorize_control(message)
            else:
                self.bootstrap.authorize(message)
                _need(
                    (
                        phase == HelperPhase.MOUNT_ARCHIVE
                        and request.action in {"realize", "initialize"}
                    )
                    or (phase == HelperPhase.UNMOUNT_ARCHIVE and request.action == "unmount")
                )
            _need(
                not self._failed and self._active is None and len(self._used) < _MAX_NAMES,
                "provider-cohort-busy",
            )
            name = "helper-" + message.operation_id + "-" + phase.value
            _need(name not in self._used, "provider-cohort-replay")
            group = ProviderHelperCgroup(self, message, phase, name, lease)
            group._failed_realization = failed_realization
            # Register before duplicating the original OFD or creating a kernel
            # artifact. Any partial preparation keeps this actual shared slot.
            self._active = group
            self._used.add(name)
            try:
                group._prepare()
            except BaseException:
                self._failed = True
                raise
            return group


class ProviderPayloadCgroup:
    """Original kernel cgroup plus gated process identity; never timeout-as-stop."""

    def __init__(
        self,
        parent: ProtectedProviderCgroupParent,
        message: ProviderMessage,
        phase: str,
        name: str,
        lease: ProviderArchiveLease,
    ) -> None:
        # Parent-only admission. The captured child imports this module for procfs.
        from hfcache.storage_provider_protocol import portable_request  # noqa: PLC0415

        self._portable_gate = (
            phase == "validate"
            and message.request is not None
            and portable_request(message.request)
        )
        self._parent, self._name = parent, name
        self._lease = lease
        self._descriptor, self._ancestry = _directory(parent.path / name)
        self._gate_read, self._gate_write = -1, -1
        from hfcache.storage_provider_descriptors import (  # noqa: PLC0415 - parent-only owner
            DescriptorCustody,
        )

        self._gate_custody = DescriptorCustody(self)
        try:
            self._gate_read, self._gate_write = self._gate_custody.pipe()
            self._gate_custody.blocking(self._gate_read, value=True)
        except BaseException:
            parent._kernel.failed = True
            # The actual shared slot and gate ledger retain partial allocation.
            # No unqualified numeric close and no stopped/removed assertion.
            raise
        self._gate_released, self._gate_aborted = False, False
        self._pid, self._token = os.getpid(), object()
        self._leader: subprocess.Popen[bytes] | None = None
        self._pidfd, self._start_ticks = -1, 0
        self._confined, self._fenced = False, False
        self.scope = PayloadCohortScope(
            message.controller_id,
            message.operation_id,
            message.owner_id,
            message.request_digest,
            phase,
            "/system.slice/" + parent.path.name + "/" + name,
        )

    def _owner(self) -> None:
        _need(os.getpid() == self._pid == self._parent._pid)
        try:
            _descriptors_known()
            self._gate_custody.require_known()
        except BaseException:
            self._parent._kernel.failed = True
            raise

    def validate(self) -> None:
        self._owner()
        _need(not self._fenced)
        self._lease.validate_retained()
        self._parent.validate()
        descriptor, ancestry = _directory(self._parent.path / self._name)
        try:
            _need(ancestry == self._ancestry)
            _need(_identity(os.fstat(descriptor)) == _identity(os.fstat(self._descriptor)))
            _need(_at(descriptor, "cgroup.type").strip() == b"domain")
        finally:
            os.close(descriptor)

    def attach_gated(self, leader: subprocess.Popen[bytes]) -> None:
        """Caller supplies its actual fixed Root stage, still blocked before drop."""
        self._owner()
        with self._parent._mutex:
            self.validate()
            self._lease.validate()
            _need(type(leader) is subprocess.Popen and self._leader is None)
            _need(leader.poll() is None)
            descriptor = os.pidfd_open(leader.pid, 0)
            self._leader, self._pidfd = leader, descriptor
            _pidfd_identity(descriptor, leader.pid)
            self._start_ticks = _start(leader.pid)
            _need(not _poll(descriptor))
            _at(self._descriptor, "cgroup.procs", str(leader.pid).encode())
            _need(
                _read(Path(f"/proc/{leader.pid}/cgroup")).strip()
                == ("0::" + self.scope.cgroup).encode()
            )
            _need(not _poll(descriptor) and _start(leader.pid) == self._start_ticks)

    def attest_unprivileged(self) -> None:
        """Second gate: exact UID/GID/NNP/caps before application exec/imports."""
        self._owner()
        with self._parent._mutex:
            self.validate()
            leader = self._leader
            if leader is None:
                raise ProviderCgroupError
            _need(not _poll(self._pidfd))
            _pidfd_identity(self._pidfd, leader.pid)
            _need(_start(leader.pid) == self._start_ticks)
            settings = self._parent.bootstrap.settings
            rows = {}
            for line in _read(Path(f"/proc/{leader.pid}/status")).decode().splitlines():
                key, _, value = line.partition(":")
                _need(key not in rows)
                rows[key] = value.split()
            _need(tuple(map(int, rows["Uid"])) == (settings.service_uid,) * 4)
            _need(tuple(map(int, rows["Gid"])) == (settings.service_gid,) * 4)
            _need(set(map(int, rows["Groups"])) <= {settings.service_gid})
            _need(rows["NoNewPrivs"] == ["1"])
            _need(rows["Seccomp"] == ["2"])
            _need(
                all(
                    rows[key] == ["0000000000000000"]
                    for key in ("CapEff", "CapPrm", "CapInh", "CapAmb")
                )
            )
            _need(
                _read(Path(f"/proc/{leader.pid}/cgroup")).strip()
                == ("0::" + self.scope.cgroup).encode()
            )
            _need(not _poll(self._pidfd))
            self._confined = True

    def application_gate_descriptor(self) -> int:
        """Only the read end is loaned; the write end stays inside this owner."""
        self._owner()
        with self._parent._mutex:
            self.validate()
            self._lease.validate()
            _need(not self._gate_released and not self._gate_aborted)
            try:
                self._gate_custody.prove(self._gate_read)
                self._gate_custody.prove(self._gate_write)
            except BaseException:
                self._parent._kernel.failed = True
                raise
            return self._gate_read

    def _close_gate(self) -> None:
        first = None
        for attribute in ("_gate_write", "_gate_read"):
            descriptor = getattr(self, attribute)
            if descriptor >= 0:
                setattr(self, attribute, -1)
                try:
                    self._gate_custody.close(descriptor)
                except BaseException as exc:  # noqa: BLE001 - drain remaining known gate FDs once
                    self._parent._kernel.failed = True
                    if first is None:
                        first = exc
        if first is not None:
            raise first

    def release_application(
        self, *, context: QualifiedProviderExecutionContext | None = None
    ) -> None:
        self._owner()
        with self._parent._mutex:
            self.validate()
            self._lease.validate()
            _need(self._confined and not self._gate_released and not self._gate_aborted)
            # Mark before the syscall: uncertainty is never treated as an
            # unreleased gate. Only the owned read end was ever lent to a child.
            if context is None:
                _need(not self._portable_gate)
                self._gate_released = True
            else:
                from hfcache.storage_provider_broker import (  # noqa: PLC0415 - parent-only owner
                    QualifiedProviderExecutionContext,
                )

                _need(type(context) is QualifiedProviderExecutionContext)
                context._check_portable_release(self)
                context._commit_application_gate(self)
            try:
                self._gate_custody.write(self._gate_write, b"2")
            finally:
                self._close_gate()

    def abort_application(self) -> None:
        """Close the original never-loaned writer: EOF irrevocably fences launch."""
        self._owner()
        with self._parent._mutex:
            self.validate()
            _need(not self._gate_released)
            self._close_gate()
            self._gate_aborted = True

    def request_kill(self) -> None:
        """Request only this owned cohort's kill; D-state work remains owned."""
        self._owner()
        with self._parent._mutex:
            self.validate()
            _at(self._descriptor, "cgroup.kill", b"1")

    def fence_after_join(self) -> PayloadCohortFence:
        self._owner()
        with self._parent._mutex:
            self.validate()
            leader = self._leader
            if leader is None:
                raise ProviderCgroupError
            _need(self._confined or self._gate_aborted)
            _need(leader.poll() is not None and _poll(self._pidfd), "provider-cohort-busy")
            _need(leader.wait(timeout=0) == leader.returncode, "provider-cohort-busy")
            events = {}
            for line in _at(self._descriptor, "cgroup.events").decode().splitlines():
                key, value = line.split()
                _need(key not in events)
                events[key] = value
            _need(events.get("populated") == "0", "provider-cohort-busy")
            _need(not _at(self._descriptor, "cgroup.procs").strip(), "provider-cohort-busy")
            _need(not _at(self._descriptor, "cgroup.threads").strip(), "provider-cohort-busy")
            # Exclusive removal is the fence against any future membership.
            # All common ancestors are Root-controlled; no service delegation.
            os.rmdir(self._name, dir_fd=self._parent._descriptor)
            self._close_gate()
            descriptor, self._descriptor = self._descriptor, -1
            pidfd, self._pidfd = self._pidfd, -1
            self._parent._kernel.retire(descriptor)
            self._parent._kernel.retire(pidfd)
            self._fenced = True
            self._parent._active = None
            return PayloadCohortFence(self, self._token)
