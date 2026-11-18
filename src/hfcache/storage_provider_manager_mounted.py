"""INV026/ADR177 CLI-owned mounted quiescence; no effect, Ready or SQL authority.

Python3.12/stdlib. Retain the actual adapter's original successful create result,
handle and current caller lease. A bus reference, parsed result, an idle unit or
mount table alone cannot mint this object. The inherited manager CLI Popen/FD
custody issue remains a separate activation prerequisite, not hidden by this proof.
"""

# This module and the concrete adapter share their private ownership boundary.
# ruff: noqa: SLF001

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from hfcache import storage_provider_cgroup as cgroup
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, MountRecord, _profile, parse_mountinfo
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease
from hfcache.storage_provider_descriptors import DescriptorCustody, descriptors_known
from hfcache.storage_provider_manager import (
    ManagerAdapterError,
    ManagerMountHandle,
    ManagerResult,
    ManagerUnitFacts,
    SystemManagerMountAdapter,
    _control_groups_empty,
    _need,
)
from hfcache.storage_provider_program import _capture_known

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_manager import _RetainedUnit

_KEY = object()
_PROC_PATHS = ("/proc/1/mountinfo", "/proc/self/mountinfo")


@dataclass(frozen=True, slots=True)
class _MountedView:
    mount: MountRecord
    lineage: tuple[MountRecord, ...]


def _scoped_mount(records: tuple[MountRecord, ...], handle: ManagerMountHandle) -> _MountedView:
    """Scoped comparison data; no global alias, physical FSID or capacity claim."""
    _need(bool(records), "mount-binding-unproved")
    rows = {row.mount_id: row for row in records}
    _need(len(rows) == len(records), "mount-binding-unproved")
    point = PurePosixPath(handle.mountpoint)
    matches = tuple(row for row in records if row.mount_point == point)
    _need(len(matches) == 1, "mount-binding-unproved")
    mounted = matches[0]
    _need(
        mounted.filesystem_type in {"nfs", "nfs4"}
        and mounted.source == handle.source
        and mounted.root == PurePosixPath("/"),
        "mount-binding-unproved",
    )
    try:
        _profile(mounted, handle.requested_options)
    except ValueError:
        reason = "mount-binding-unproved"
        raise ManagerAdapterError(reason) from None
    lineage: list[MountRecord] = []
    seen: set[int] = set()
    current = mounted.mount_id
    while current in rows:
        _need(current not in seen, "mount-binding-unproved")
        seen.add(current)
        row = rows[current]
        lineage.append(row)
        current = row.parent_id
    for row in records:
        if row is mounted:
            continue
        _need(not row.mount_point.is_relative_to(point), "mount-binding-unproved")
        if point.is_relative_to(row.mount_point):
            _need(
                row.mount_id in seen and row.filesystem_type not in {"nfs", "nfs4", "autofs"},
                "mount-binding-unproved",
            )
    return _MountedView(mounted, tuple(lineage))


class _KernelReader:
    """Tracked reads of two fixed proc files, never archive metadata or DNS."""

    def __init__(self, adapter: SystemManagerMountAdapter) -> None:
        self.adapter = adapter
        self.custody = DescriptorCustody(self)

    def _table(self, path: str) -> tuple[MountRecord, ...]:
        self.custody.require_known()
        _need(path in _PROC_PATHS, "unapproved-scope")
        try:
            try:
                descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            except BaseException:
                self.custody.opaque()
                raise
            self.custody.adopt(descriptor)
            self.custody._role(descriptor, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            raw = self.custody.read(descriptor, MAX_MOUNTINFO_BYTES)
            records = parse_mountinfo(raw)
            self.custody.close(descriptor)
            return records
        finally:
            # Unknown operated slots are never closed numerically; remaining
            # known readonly siblings retire once under the actual owner.
            self.custody.close_many(tuple(self.custody._slots))

    def views(self, handle: ManagerMountHandle) -> _MountedView:
        views = tuple(_scoped_mount(self._table(path), handle) for path in _PROC_PATHS)
        _need(views[0] == views[1], "mount-binding-unproved")
        return views[0]


def _known() -> None:
    descriptors_known()
    _capture_known()
    cgroup._registry_guard()  # PID before its inherited kernel-registry mutex.
    with cgroup._REGISTRY_MUTEX:
        _need(
            not cgroup._REGISTRY_FAILED
            and not cgroup._REGISTRY_PENDING_DESCRIPTORS
            and not cgroup._REGISTRY_UNCERTAIN_DESCRIPTORS,
            "cgroup-unproved",
        )


def _creation(adapter: SystemManagerMountAdapter, retained: _RetainedUnit) -> ManagerResult:
    created = adapter._creation_results.get(retained.handle.unit)
    _need(type(created) is ManagerResult, "creation-unproved")
    if created is None:
        reason = "creation-unproved"
        raise ManagerAdapterError(reason)
    _need(
        created.handle is retained.handle
        and created.disposition == "submitted"
        and created.cli_returncode == 0
        and created.error_code is None
        and not created.retained_cli_pids
        and created.facts is not None,
        "creation-unproved",
    )
    return created


def _idle(facts: ManagerUnitFacts, retained: _RetainedUnit) -> None:
    _need(
        facts.load_state == "loaded"
        and facts.active_state == "active"
        and facts.sub_state == "mounted"
        and facts.result == "success"
        and facts.job_id is None
        and facts.control_pid == 0
        and facts.invocation_id is not None
        and facts.invocation_id == retained.invocation_id,
        "manager-not-quiescent",
    )
    _need(bool(retained.control_groups), "cgroup-unproved")


def _observe(
    adapter: SystemManagerMountAdapter,
    operation: object,
    retained: _RetainedUnit,
    lease: ProviderArchiveLease,
    timeout: float,
) -> tuple[ManagerUnitFacts, _MountedView]:
    _known()
    bootstrap = adapter._protected_inputs()
    _need(type(lease) is ProviderArchiveLease and lease._bootstrap is bootstrap, "unapproved-scope")
    request, expected = adapter._operation(operation)
    _need(request.target_id != "default", "original-target-refused")
    actions = (
        {"initialize"}
        if adapter._scope.purpose == "initialize-control"
        else {"realize", "validate", "initialize"}
    )
    _need(request.action in actions, "action-refused")
    _need(adapter._handle(expected, retained.handle) is retained, "unresolved-scope")
    _need(not retained.frozen and not retained.stop_requested, "manager-not-quiescent")
    _creation(adapter, retained)
    with lease.commit_guard():
        _need(adapter._reap_cli(), "cli-unjoined")
        facts = adapter._show(retained.handle, timeout)
        adapter._record(retained, facts)
        _idle(facts, retained)
        _control_groups_empty(retained.control_groups)
        reader = _KernelReader(adapter)
        before = reader.views(retained.handle)
        after = adapter._show(retained.handle, timeout)
        adapter._record(retained, after)
        _idle(after, retained)
        _need(after.properties == facts.properties, "manager-not-quiescent")
        _need(not adapter._retained_cli, "cli-unjoined")
        _control_groups_empty(retained.control_groups)
        _need(reader.views(retained.handle) == before, "mount-binding-unproved")
        bootstrap.validate()
        return after, before


class ManagerMountedQuiescence:
    """Actual CLI adapter/component observation; neither drain nor payload/SQL grant."""

    def __init__(  # noqa: PLR0913, PLR0917 - exact retained native observation bundle
        self,
        adapter: SystemManagerMountAdapter,
        operation: object,
        retained: _RetainedUnit,
        lease: ProviderArchiveLease,
        facts: ManagerUnitFacts,
        view: _MountedView,
        *,
        _key: object,
    ) -> None:
        _need(_key is _KEY, "mounted-expired")
        self._adapter, self._operation, self._retained = adapter, operation, retained
        self._lease, self._facts, self._view = lease, facts, view
        self._created = _creation(adapter, retained)
        self._pid, self._generation = os.getpid(), retained.mounted_generation
        self._lease_identity = lease._identity

    @property
    def handle(self) -> ManagerMountHandle:
        return self._retained.handle

    @property
    def lease(self) -> ProviderArchiveLease:
        return self._lease

    @property
    def bootstrap(self) -> ProtectedProviderBootstrap:
        bootstrap = self._adapter._bootstrap
        _need(type(bootstrap) is ProtectedProviderBootstrap, "mounted-expired")
        if bootstrap is None:
            reason = "mounted-expired"
            raise ManagerAdapterError(reason)
        return bootstrap

    @property
    def facts(self) -> ManagerUnitFacts:
        return self._facts

    @property
    def mount(self) -> MountRecord:
        return self._view.mount

    @property
    def creation_result(self) -> ManagerResult:
        return self._created

    def _local_identity(self) -> None:
        _need(os.getpid() == self._pid == self._adapter._pid, "mounted-expired")
        _known()  # Pure native-owner ledgers; no filesystem/proc/socket observation.
        retained, lease = self._retained, self._lease
        _need(
            self._adapter._retained.get(self.handle.unit) is retained
            and retained.mounted_proof is self
            and retained.mounted_generation == self._generation
            and retained.mounted_binding == self._view
            and not retained.frozen
            and not retained.stop_requested
            and self._adapter._creation_results.get(self.handle.unit) is self._created
            and lease._active
            and lease._pid == self._pid
            and lease._bootstrap is self.bootstrap
            and lease._identity == self._lease_identity
            and lease._descriptor >= 0,
            "mounted-expired",
        )

    def _invalidate(self) -> None:
        self._retained.mounted_proof = None
        self._retained.mounted_generation += 1

    def validate(self) -> None:
        _need(os.getpid() == self._pid, "mounted-expired")
        _known()
        with self._adapter._lock:
            self._local_identity()
            try:
                facts, view = _observe(
                    self._adapter, self._operation, self._retained, self.lease, 5
                )
                _need(
                    facts.properties == self.facts.properties and view == self._view,
                    "mounted-expired",
                )
            except BaseException:
                self._invalidate()
                raise

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        _need(os.getpid() == self._pid, "mounted-expired")
        with self._adapter._lock, self.lease._lock:
            self._local_identity()
            yield
            self._local_identity()


def _prove_mounted(
    adapter: SystemManagerMountAdapter,
    operation: object,
    handle: ManagerMountHandle,
    *,
    lease: ProviderArchiveLease,
    timeout: float,
) -> ManagerMountedQuiescence:
    _need(type(adapter) is SystemManagerMountAdapter, "unapproved-scope")
    adapter._owner()
    _known()
    timeout = adapter._deadline(timeout)
    with adapter._lock:
        _, expected = adapter._operation(operation)
        retained = adapter._handle(expected, handle)
        retained.mounted_proof = None
        retained.mounted_generation += 1
        facts, view = _observe(adapter, operation, retained, lease, timeout)
        _need(
            retained.mounted_binding is None or retained.mounted_binding == view,
            "mount-binding-unproved",
        )
        if retained.mounted_binding is None:
            retained.mounted_binding = (
                view  # First actual kernel binding is immutable for this resource.
            )
        proof = ManagerMountedQuiescence(
            adapter, operation, retained, lease, facts, view, _key=_KEY
        )
        retained.mounted_proof = proof
        return proof
