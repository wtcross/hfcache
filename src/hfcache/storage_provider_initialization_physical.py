"""Live manager, NFS root and local underlay custody for initialization (ADR175/180)."""

# The custody joins two manager slots, the original helper and the archive lock.
# ruff: noqa: SLF001

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from hfcache.storage_mounts import MAX_NFS_VOLUME_BYTES, _overlap, nfs_volume_id, verify_nfs_mount
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_helper_target import _lineage
from hfcache.storage_provider_manager import (
    ManagerAdapterError,
    _binding_matches,
    _mount_scope_absent,
    _need,
    _RetainedUnit,
)
from hfcache.storage_provider_manager_mounted import _PROC_PATHS, _KernelReader
from hfcache.storage_provider_manager_ordinary import _absent, _MountedRootCustody, _root_fdinfo
from hfcache.storage_provider_manager_ordinary_drain import _UnmountGeometry
from hfcache.storage_provider_nfs4_syscall import Nfs4BackendBinding

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_mounts import MountRecord
    from hfcache.storage_provider_broker import ProtectedProviderCoordinator, _Work
    from hfcache.storage_provider_helper_target import (
        HelperMountTargetFacts,
        ProtectedHelperMountTarget,
    )
    from hfcache.storage_provider_initialization_kernel import _InitializationKernelExecution
    from hfcache.storage_provider_initialization_mounts import RegisteredInitializationMounts
    from hfcache.storage_provider_journal import JournalEvent, JournalRecord
    from hfcache.storage_provider_manager import (
        ManagerMountHandle,
        ManagerUnitFacts,
        SystemManagerMountAdapter,
    )
    from hfcache.storage_provider_manager_mounted import _MountedView
    from hfcache.storage_provider_manager_ordinary import _ResidentOrigin
    from hfcache.storage_provider_protocol import AuthorizedProviderOperation


def _require_disjoint_source(
    adapter: SystemManagerMountAdapter, operation: AuthorizedProviderOperation
) -> None:
    """Reject already visible textual NFS aliases before the first possible effect."""
    server, export = operation.server, operation.export
    if server is None or export is None:
        reason = "unapproved-scope"
        raise ManagerAdapterError(reason)
    expected = PurePosixPath(export)
    reader = _KernelReader(adapter)
    for table in _PROC_PATHS:
        for row in reader._table(table):
            if row.filesystem_type in {"nfs", "nfs4"}:
                peer, separator, path = row.source.partition(":")
                if separator and peer == server and path.startswith("/"):
                    _need(not _overlap(expected, PurePosixPath(path)), "kernel-mounted")


@dataclass(frozen=True, slots=True)
class _CapturedRoot:
    execution: _InitializationKernelExecution
    dispatch: JournalEvent
    root: _MountedRootCustody
    facts: ManagerUnitFacts
    view: _MountedView
    geometry: _UnmountGeometry
    inode: int
    filesystem_id: str
    legacy_filesystem_id: str | None


class _InitializationMountReservation:
    """One original manager slot; copied handle/results cannot reconstruct its owner."""

    def __init__(
        self,
        graph: RegisteredInitializationMounts,
        adapter: SystemManagerMountAdapter,
        operation: AuthorizedProviderOperation,
        *,
        key: object,
    ) -> None:
        _need(key is graph._key and operation.message == graph._item.message, "unapproved-scope")
        self._graph, self._adapter, self._operation = graph, adapter, operation
        _, self._handle = adapter._operation(operation)
        self._retained = _RetainedUnit(self._handle)
        self._target: ProtectedHelperMountTarget | None = None
        self._target_facts: HelperMountTargetFacts | None = None
        self._native: _CapturedRoot | None = None
        self._promoted: JournalRecord | None = None
        self._retired = self._capture_attempted = self._close_attempted = False
        self._root = _MountedRootCustody(self)
        self._local = DescriptorCustody(self)

    @property
    def handle(self) -> ManagerMountHandle:
        return self._handle

    def install(self) -> None:
        adapter, handle = self._adapter, self._handle
        _need(
            handle.unit not in adapter._retained and handle.unit not in adapter._creation_results,
            "unresolved-scope",
        )
        _need(self._retained.ordinary_reservation is None, "unresolved-scope")
        self._retained.ordinary_reservation = self
        adapter._retained[handle.unit] = self._retained

    def owned(self) -> None:
        adapter, handle, graph = self._adapter, self._handle, self._graph
        _need(adapter._protected_inputs() is graph._receiver.bootstrap, "unapproved-scope")
        _need(
            adapter._retained.get(handle.unit) is self._retained
            and self._retained.handle is handle,
            "unresolved-scope",
        )
        _need(
            self._retained.ordinary_reservation is self
            and handle.unit not in adapter._creation_results,
            "unresolved-scope",
        )
        _need(
            not self._retired and not self._retained.frozen and not self._retained.stop_requested,
            "unresolved-scope",
        )
        self._local.require_known()
        self._root.require_known()

    def _require_reused_mount_id(self, prior: _CapturedRoot, successor: _CapturedRoot) -> None:
        """Join this new mount generation to the fenced withdrawal of the old one."""
        graph = self._graph
        grant, release = graph._grant, graph._release
        unmount = graph._steps.get("unmount-control")
        if grant is None or release is None or unmount is None or unmount._returned is None:
            reason = "creation-unproved"
            raise ManagerAdapterError(reason)
        step, released = successor.execution, unmount._returned
        _need(
            self is graph.control
            and graph.archive._native is successor
            and self._close_attempted
            and self._root._root < 0
            and not self._root._slots
            and release is grant._released
            and release.creator is grant._creator is graph._creator
            and unmount._resource is self
            and unmount._detached,
            "creation-unproved",
        )
        _need(
            graph._steps.get("mount-created-archive") is step
            and step._resource is graph.archive
            and step._dispatch is successor.dispatch
            and step._release_completed
            and step._predecessors
            and step._predecessors[-1] == released
            and step._claim
            == {
                "creation_digest": grant.creation_digest,
                "control_release_event_digest": released.digest,
            },
            "creation-unproved",
        )
        created = grant._facts
        old, new = prior.view.mount, successor.view.mount
        _need(
            str(old.mount_point) == self.handle.mountpoint == created.parent_mountpoint
            and str(new.mount_point) == graph.archive.handle.mountpoint != self.handle.mountpoint
            and old.source == created.parent_source
            and new.source == old.source + "/" + created.archive_subdirectory
            and old.mount_id == created.parent_host_mount_id
            and prior.inode == created.parent_inode != created.child_inode == successor.inode
            and prior.filesystem_id == successor.filesystem_id
            and prior.legacy_filesystem_id == successor.legacy_filesystem_id
            and prior.geometry.ipv4 == created.endpoint == successor.geometry.ipv4,
            "mount-binding-unproved",
        )

    def absent(self, *, successor: _CapturedRoot | None = None) -> None:
        """Require old unit, exact mount ID and all unauthorized aliases to be absent."""
        self.owned()
        adapter, handle = self._adapter, self._handle
        native = self._native
        if (
            successor is not None
            and native is not None
            and (successor.view.mount.mount_id == native.view.mount.mount_id)
        ):
            self._require_reused_mount_id(native, successor)
        before = None
        for _ in range(2):
            _need(adapter._reap_cli(), "cli-unjoined")
            facts = adapter._show(handle, 5.0)
            _absent(facts, handle)
            _need(before is None or facts.properties == before.properties, "manager-not-quiescent")
            before = facts
            _mount_scope_absent(handle.mountpoint)
            if native is not None:
                reader, geometry = _KernelReader(adapter), native.geometry
                for path in _PROC_PATHS:
                    rows = reader._table(path)
                    if successor is None:
                        geometry.require_absent(rows)
                    else:
                        # A later owned mount of this very child uses the same export.
                        # Remove exactly its independently pinned row for this alias check.
                        _need(
                            self is self._graph._control
                            and self._graph._archive is not None
                            and self._graph._archive._native is successor
                            and successor.view.mount in rows,
                            "mount-binding-unproved",
                        )
                        geometry.require_absent(tuple(r for r in rows if r != successor.view.mount))
            _need(adapter._reap_cli(), "cli-unjoined")
            if (
                self._target is not None
                and self._target_facts is not None
                and not self._target._closed
            ):
                _need(
                    self._target.validate_before_effect() == self._target_facts,
                    "mount-binding-unproved",
                )
        self.owned()

    def _volume(self, address: str, mount: MountRecord) -> str:
        """The manager reads only its local network namespace's kernel volume table."""
        custody = self._local
        custody._before_allocation()
        try:
            fd = os.open("/proc/self/net/nfsfs/volumes", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except BaseException:
            custody.opaque()
            raise
        custody.adopt(fd)
        try:
            body = custody.read(fd, MAX_NFS_VOLUME_BYTES)
        finally:
            custody.close(fd)
        return nfs_volume_id(
            body,
            (
                IPv4Address(address).packed.hex().encode("ascii"),
                f"{mount.device[0]}:{mount.device[1]}".encode("ascii"),
            ),
        )

    def _mounted(
        self, address: str
    ) -> tuple[ManagerUnitFacts, _MountedView, _UnmountGeometry, str]:
        self.owned()
        saved, operation = self._target_facts, self._operation
        if saved is None or operation.server is None or operation.export is None:
            msg = "unapproved-scope"
            raise ManagerAdapterError(msg)
        adapter, handle = self._adapter, self._handle
        reader = _KernelReader(adapter)
        _need(adapter._reap_cli(), "cli-unjoined")
        view = reader.views(handle)
        binding = Nfs4BackendBinding(
            operation.server, operation.export, address, operation.mount_options
        )
        geometry = _UnmountGeometry.from_mounted(view, saved, address)
        for path in _PROC_PATHS:
            rows = reader._table(path)
            mount = verify_nfs_mount(rows, binding, handle.mountpoint).mount
            _need(mount == view.mount and mount.filesystem_type == "nfs4", "mount-binding-unproved")
            _need(f"addr={address}" in mount.super_options, "mount-binding-unproved")
            remaining = tuple(row for row in rows if row.mount_id != mount.mount_id)
            _need(
                _lineage(remaining, Path(handle.mountpoint)) == geometry.underlay,
                "mount-binding-unproved",
            )
        filesystem_id = self._volume(address, view.mount)
        facts = adapter._show(handle, 5.0)
        _need(
            facts.unit == handle.unit
            and facts.load_state == "loaded"
            and facts.active_state == "active"
            and facts.sub_state == "mounted"
            and not facts.transient
            and facts.job_id is None
            and facts.job_path is None
            and facts.control_pid == 0
            and not facts.control_group
            and _binding_matches(facts, handle),
            "manager-not-quiescent",
        )
        _need(adapter._reap_cli() and reader.views(handle) == view, "manager-not-quiescent")
        return facts, view, geometry, filesystem_id

    def capture(self, execution: _InitializationKernelExecution) -> None:
        from hfcache.storage_provider_initialization_kernel import (  # noqa: PLC0415
            _InitializationKernelExecution,
        )

        _need(
            type(execution) is _InitializationKernelExecution and execution._resource is self,
            "creation-unproved",
        )
        pid, dispatch = execution.prove_returned()
        _need(
            execution.role
            == ("mount-control" if self is self._graph._control else "mount-created-archive"),
            "creation-unproved",
        )
        _need(not self._capture_attempted, "creation-unproved")
        self._capture_attempted = True
        facts, view, geometry, fsid = self._mounted(execution.address)
        self._root._capture(pid, mountpoint=self._handle.mountpoint, mount_id=view.mount.mount_id)
        inode = _root_fdinfo("/proc/self", self._root._root).inode
        after, current_view, current_geometry, current_fsid = self._mounted(execution.address)
        _need(
            after.properties == facts.properties
            and (current_view, current_geometry, current_fsid) == (view, geometry, fsid),
            "mount-binding-unproved",
        )
        _need(execution.prove_returned() == (pid, dispatch), "creation-unproved")
        emitted = execution._mounted_root
        if emitted is None or (emitted.mount_id, emitted.inode) != (view.mount.mount_id, inode):
            msg = "mount-binding-unproved"
            raise ManagerAdapterError(msg)
        self._native = _CapturedRoot(
            execution,
            dispatch,
            self._root,
            facts,
            view,
            geometry,
            inode,
            fsid,
            hex(emitted.statfs_id) if emitted.statfs_id else None,
        )

    @contextmanager
    def mounted(self, *, root: bool = True) -> Generator[_CapturedRoot]:
        native = self._native
        if native is None:
            msg = "creation-unproved"
            raise ManagerAdapterError(msg)
        with self._adapter._lock, self._graph._lease.commit_guard():

            def check() -> None:
                facts, view, geometry, fsid = self._mounted(native.geometry.ipv4)
                _need(
                    facts.properties == native.facts.properties
                    and (view, geometry, fsid)
                    == (native.view, native.geometry, native.filesystem_id),
                    "mount-binding-unproved",
                )
                if root:
                    self._root._require_root(
                        mountpoint=self._handle.mountpoint, mount_id=view.mount.mount_id
                    )
                    _need(
                        _root_fdinfo("/proc/self", self._root._root).inode == native.inode,
                        "mount-binding-unproved",
                    )
                else:
                    _need(
                        self._close_attempted and self._root._root < 0 and not self._root._slots,
                        "manager-not-drained",
                    )

            check()
            yield native
            check()

    def close_root(self) -> None:
        _need(not self._close_attempted and self._root._root >= 0, "manager-not-drained")
        self._close_attempted = True
        fd, self._root._root = self._root._root, -1
        self._root.close(fd)
        self._root.require_known()
        _need(not self._root._slots, "manager-not-drained")

    def retire(self) -> None:
        self.owned()
        _need(
            self._close_attempted and self._root._root < 0 and not self._root._slots,
            "manager-not-drained",
        )
        self._retired = True
        del self._adapter._retained[self._handle.unit]

    def promote(
        self, receiver: ProtectedProviderCoordinator, item: _Work, record: JournalRecord
    ) -> None:
        graph = self._graph
        _need(
            self is graph.archive
            and receiver is graph._receiver
            and item is graph._item
            and graph._ack_attempted,
            "creation-unproved",
        )
        _need(
            self._promoted is None
            and item.stopped_ack_proof is not None
            and record.stopped_ack == item.stopped_ack_proof
            and record.message == item.message,
            "creation-unproved",
        )
        _need(
            self._native is not None
            and graph._steps.get("mount-created-archive") is self._native.execution
            and self._native.execution._detached,
            "creation-unproved",
        )
        target = self._target
        _need(
            target is not None and target._closed and not target._owned and not target._uncertain,
            "manager-not-drained",
        )
        _need(
            graph.control._retired
            and self._close_attempted
            and self._root._root < 0
            and not self._root._slots,
            "manager-not-drained",
        )
        self.owned()
        self._promoted = record

    def was_promoted(self, item: _Work) -> bool:
        record = self._promoted
        return (
            self is self._graph.archive
            and item is self._graph._item
            and record is not None
            and record.stopped_ack is not None
            and record.stopped_ack.acknowledgement == item.stopped_ack
        )

    def _require_verified(self, expected: ManagerMountHandle) -> None:
        self.owned()
        _need(
            expected is self._handle and self.was_promoted(self._graph._item), "creation-unproved"
        )

    def resident_origin(self) -> _ResidentOrigin:
        from hfcache.storage_provider_manager_ordinary import _ResidentOrigin  # noqa: PLC0415

        self._require_verified(self._handle)
        native, saved, target = self._native, self._target_facts, self._target
        if native is None or native.execution._group is None or saved is None or target is None:
            msg = "creation-unproved"
            raise ManagerAdapterError(msg)
        original = native.execution
        return _ResidentOrigin(
            self._graph._receiver,
            self._graph._item,
            target,
            saved,
            original.address,
            native.execution._group,
            original,
        )

    def retire_unmounted_reservation(self) -> None:
        graph = self._graph
        self.owned()
        _need(
            self is graph.archive
            and graph._ack_attempted
            and graph._refused_release is not None
            and graph.control._retired,
            "unresolved-scope",
        )
        _need(
            self._native is None
            and not self._capture_attempted
            and not self._close_attempted
            and self._root._root < 0
            and not self._root._slots,
            "creation-unproved",
        )
        _need(
            self._target is not None
            and self._target._closed
            and not self._target._uncertain
            and not self._target._owned,
            "manager-not-drained",
        )
        self.absent()
        self._retired = True
        del self._adapter._retained[self._handle.unit]
