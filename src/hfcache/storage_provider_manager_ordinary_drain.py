"""Exact managed drain and kernel geometry for the ordinary unmount boundary.

The accepted selected-SQL intake and the current archive lease precede this
phase. This module observes and journals that drain. Only the separate
retained native helper may authorize or attempt an unmount.
"""

# The unmount boundary joins exact private owners in the same protected actor.
# ruff: noqa: SLF001

from __future__ import annotations

import hashlib
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_mounts import _aliases, verify_nfs_mount
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_helper_cgroup import HelperPhase, ProviderHelperCgroup
from hfcache.storage_provider_helper_target import (
    _OPEN_FLAGS,
    _fdinfo,
    _identity,
    _lineage,
    _protected_directory,
)
from hfcache.storage_provider_manager import ManagerAdapterError, _need
from hfcache.storage_provider_manager_mounted import _PROC_PATHS, _KernelReader
from hfcache.storage_provider_manager_ordinary import RetainedManagedMount, _RetainedUnmountScope
from hfcache.storage_provider_nfs4_syscall import Nfs4BackendBinding
from hfcache.storage_provider_protocol import (
    AuthorizedProviderOperation,
    _canonical,
    decode_reply,
    encode_reply,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_mounts import MountRecord
    from hfcache.storage_provider_helper_ordinary_unmount_executor import _OrdinaryUnmountExecution
    from hfcache.storage_provider_helper_target import (
        HelperMountTargetFacts,
        HelperTargetDirectoryFacts,
    )
    from hfcache.storage_provider_initialization_physical import _CapturedRoot
    from hfcache.storage_provider_journal import JournalEvent
    from hfcache.storage_provider_manager_mounted import _MountedView
    from hfcache.storage_provider_manager_ordinary import _NativeOrdinaryMountedObservation

_DRAIN_RETAINED = "managed-unmount-drain-retained"
_DRAIN_KEY = object()


@dataclass(frozen=True, slots=True)
class _UnmountGeometry:
    """Inert exact archived mount and original local underlay metadata."""

    mountpoint: str
    mounted: MountRecord
    underlay: tuple[MountRecord, ...]
    ipv4: str

    @classmethod
    def from_mounted(
        cls, mount: _MountedView, target: HelperMountTargetFacts, ipv4: str
    ) -> _UnmountGeometry:
        underlay = tuple(reversed(mount.lineage[1:]))
        _need(
            bool(underlay)
            and target.host_mount == target.executor_mount == underlay[-1]
            and mount.mount.parent_id == underlay[-1].mount_id
            and str(mount.mount.mount_point) == target.mountpoint
            and f"addr={ipv4}" in mount.mount.super_options,
            "mount-binding-unproved",
        )
        return cls(target.mountpoint, mount.mount, underlay, ipv4)

    def require_mounted(
        self, records: tuple[MountRecord, ...], operation: AuthorizedProviderOperation
    ) -> None:
        """Prove complete exact NFS binding and original local ancestry without I/O."""
        _need(
            operation.message.request is not None and operation.message.request.action == "unmount",
            "unapproved-scope",
        )
        self._require_mounted_view(records, operation)

    def _require_mounted_view(
        self, records: tuple[MountRecord, ...], operation: AuthorizedProviderOperation
    ) -> None:
        _need(type(operation) is AuthorizedProviderOperation, "unapproved-scope")
        request = operation.message.request
        server, export = operation.server, operation.export
        if request is None or server is None or export is None:
            reason = "unapproved-scope"
            raise ManagerAdapterError(reason)
        frozen_export = request.parent_export
        if request.archive_subdirectory is not None:
            frozen_export += "/" + request.archive_subdirectory
        _need(
            operation.message.command == "execute"
            and request.target_id != "default"
            and operation.mountpoint == self.mountpoint
            and operation.server == request.server
            and export == frozen_export
            and operation.mount_options == request.mount_options,
            "unapproved-scope",
        )
        binding = Nfs4BackendBinding(server, export, self.ipv4, operation.mount_options)
        mounted = verify_nfs_mount(records, binding, self.mountpoint).mount
        _need(mounted == self.mounted, "mount-binding-unproved")
        local = tuple(row for row in records if row.mount_id != mounted.mount_id)
        _need(_lineage(local, Path(self.mountpoint)) == self.underlay, "mount-binding-unproved")

    def require_absent(self, records: tuple[MountRecord, ...]) -> None:
        """Reject a surviving mount, alias, remount, descendant or changed underlay."""
        _need(
            not any(
                row.mount_id == self.mounted.mount_id or _aliases(self.mounted, row)
                for row in records
            ),
            "kernel-mounted",
        )
        _need(_lineage(records, Path(self.mountpoint)) == self.underlay, "mount-binding-unproved")


@dataclass(frozen=True, slots=True)
class ManagedUnmountTargetLoan:
    """Actual local containing-directory slot and immutable checked launch facts."""

    descriptor: int
    geometry: _UnmountGeometry
    target: HelperMountTargetFacts
    event: JournalEvent


class _LocalUnmountParent[Scope: _RetainedUnmountScope]:
    """Open and lend only the captured local containing directory."""

    def __init__(self, mounted: Scope) -> None:
        self._mounted = mounted
        self._event: JournalEvent | None = None
        self._geometry: _UnmountGeometry | None = None
        self._parent_loan: ManagedUnmountTargetLoan | None = None
        self._loan_attempted = False
        self._unmount_execution: _OrdinaryUnmountExecution | None = None
        self._descriptors = DescriptorCustody(self)

    def _verify_group(self, group: ProviderHelperCgroup) -> None:
        raise NotImplementedError

    def _refresh_before_launch(self, group: ProviderHelperCgroup | None = None) -> None:
        raise NotImplementedError

    def _prove_directory(self, descriptor: int, expected: HelperTargetDirectoryFacts) -> None:
        custody = self._descriptors
        custody.prove(descriptor)
        _need(
            _fdinfo(descriptor) == (_OPEN_FLAGS, expected.mount_id, expected.identity[1]),
            "mount-binding-unproved",
        )
        info = custody.stat(descriptor)
        _protected_directory(info)
        _need(_identity(info) == expected.identity, "mount-binding-unproved")

    def _open_parent(self, target: HelperMountTargetFacts) -> int:
        """Open only the protected local path above the mounted leaf."""
        custody = self._descriptors
        names = ("/", *Path(target.managed_base).parts[1:])
        _need(
            tuple(directory.name for directory in target.ancestry) == names
            and Path(target.mountpoint).parent == Path(target.managed_base),
            "mount-binding-unproved",
        )
        try:
            native = os.open("/", _OPEN_FLAGS)
        except BaseException:
            custody.opaque()
            raise
        descriptor = custody.adopt(native)
        self._prove_directory(descriptor, target.ancestry[0])
        for expected in target.ancestry[1:]:
            child = custody.open(expected.name, _OPEN_FLAGS, directory=descriptor)
            self._prove_directory(child, expected)
            custody.close(descriptor)
            descriptor = child
        _need(
            Path(f"/proc/self/fd/{descriptor}").readlink() == Path(target.managed_base),
            "mount-binding-unproved",
        )
        return descriptor

    @contextmanager
    def _borrow_local_parent(
        self, group: ProviderHelperCgroup
    ) -> Generator[ManagedUnmountTargetLoan]:
        """Retain the exact local parent through sealed source capture and gated spawn."""
        self._verify_group(group)
        self._refresh_before_launch(group)
        saved = self._mounted._reservation.resident_origin().target_facts
        event, geometry = self._event, self._geometry
        if saved is None or event is None or geometry is None:
            reason = "unapproved-scope"
            raise ManagerAdapterError(reason)
        _need(not self._loan_attempted and self._parent_loan is None, "unresolved-scope")
        self._loan_attempted = True
        target, custody = saved, self._descriptors
        try:
            descriptor = self._open_parent(target)
            self._refresh_before_launch(group)
            loan = self._parent_loan = ManagedUnmountTargetLoan(descriptor, geometry, target, event)
            try:
                yield loan
            finally:
                self._verify_group(group)
                self._refresh_before_launch(group)
                self._prove_directory(descriptor, target.ancestry[-1])
        finally:
            custody.close_many(tuple(custody._slots))
            self._parent_loan = None


class ManagedTargetDrain(_LocalUnmountParent[RetainedManagedMount]):
    """Retain one accepted unmount request and its proven idle target geometry."""

    def __init__(self, mounted: RetainedManagedMount, *, _key: object) -> None:
        _need(type(mounted) is RetainedManagedMount and _key is _DRAIN_KEY, "unapproved-scope")
        super().__init__(mounted)

    def _require_idle(
        self,
        native: _NativeOrdinaryMountedObservation | _CapturedRoot,
        group: ProviderHelperCgroup | None = None,
    ) -> None:
        held = self._mounted
        receiver, item = held._receiver, held._item
        runtime = receiver._ordinary_runtime
        reservation = held._reservation
        previous = reservation.resident_origin()
        previous_group = previous.group
        target = previous.target
        _need(
            native.execution is previous.execution
            and native.execution._group is previous_group
            and native.execution._detached
            and native.execution._result_eof
            and previous_group._fenced
            and previous_group._removed
            and target._closed
            and not target._owned
            and not target._uncertain
            and target._base_fd == target._target_fd == -1
            and not target._loan_active,
            "manager-not-drained",
        )
        with receiver._condition:
            _need(
                receiver._active is item
                and item.managed_mount is held
                and item.original is None
                and not item.stop_requested
                and item.execution is receiver.executor._current is None
                and receiver.executor.parent._active is group
                and runtime is not None
                and runtime[0]._current is self._unmount_execution,
                "manager-not-drained",
            )

    def _refresh_before_launch(self, group: ProviderHelperCgroup | None = None) -> None:
        """Join that same durable drain and fresh local mounted views before launch."""
        held = self._mounted
        receiver, item, reservation = held._receiver, held._item, held._reservation
        geometry, event = self._geometry, self._event
        if geometry is None or event is None:
            reason = "unresolved-scope"
            raise ManagerAdapterError(reason)
        with held._guard() as (native, _ack):
            self._require_idle(native, group)
            _need(native.view.mount == geometry.mounted, "mount-binding-unproved")
            record = receiver._current_journal(item)
            _need(
                record is not None
                and len(record.events) == event.sequence
                and record.events[-1] == event
                and len(record.events) + 3 <= record.event_limit,
                "unresolved-scope",
            )
            operation = receiver.bootstrap.authorize(item.message)
            reader = _KernelReader(reservation._adapter)
            for path in _PROC_PATHS:
                geometry.require_mounted(reader._table(path), operation)
            self._require_idle(native, group)

    def _verify_group(self, group: ProviderHelperCgroup) -> None:
        held = self._mounted
        receiver, item = held._receiver, held._item
        _need(
            type(group) is ProviderHelperCgroup
            and group._parent is receiver.executor.parent
            and group._parent._active is group
            and group._lease is held._lease is item.lease
            and group.message == item.message
            and group.scope.phase is HelperPhase.UNMOUNT_ARCHIVE
            and group._leader is None
            and not group._gate_released
            and not group._gate_aborted,
            "unapproved-scope",
        )
        group.validate()

    def _retain(self) -> None:
        held = self._mounted
        receiver, item, reservation = held._receiver, held._item, held._reservation
        message = item.message
        origin = reservation.resident_origin()
        request, saved, address = message.request, origin.target_facts, origin.address
        if request is None or saved is None or address is None:
            reason = "unapproved-scope"
            raise ManagerAdapterError(reason)
        _need(request.target_id != "default" and request.action == "unmount", "unapproved-scope")
        _need(self._event is self._geometry is None, "unresolved-scope")
        with held._guard() as (native, ack):
            self._require_idle(native)
            geometry = _UnmountGeometry.from_mounted(native.view, saved, address)
            operation = receiver.bootstrap.authorize(message)
            reader = _KernelReader(reservation._adapter)
            for path in _PROC_PATHS:
                geometry.require_mounted(reader._table(path), operation)
            record = receiver._current_journal(item)
            if record is None or record.context is None:
                reason = "unresolved-scope"
                raise ManagerAdapterError(reason)
            _need(
                len(record.events) + 4 <= record.event_limit
                and not any(event.receipt.message == _DRAIN_RETAINED for event in record.events),
                "unresolved-scope",
            )
            self._require_idle(native)
            evidence = _canonical(
                {
                    "schema_version": 1,
                    "kind": _DRAIN_RETAINED,
                    "context_digest": record.context.context.digest,
                    "mount_id": geometry.mounted.mount_id,
                    "realization_operation_id": native.execution.message.operation_id,
                    "realization_ack_digest": ack.digest,
                    "underlay_geometry_digest": saved.geometry_digest,
                }
            )
            receipt = decode_reply(
                encode_reply(
                    {
                        "schema_version": 1,
                        "controller_id": message.controller_id,
                        "operation_id": message.operation_id,
                        "owner_id": message.owner_id,
                        "request_digest": message.request_digest,
                        "command": message.command,
                        "phase": "running",
                        "observed_at": datetime.now(UTC)
                        .isoformat(timespec="microseconds")
                        .replace("+00:00", "Z"),
                        "message": _DRAIN_RETAINED,
                        "evidence_json": evidence.decode(),
                        "evidence_digest": hashlib.sha256(evidence).hexdigest(),
                    }
                )
            )
            self._event = receiver.journal.append_native(
                receipt, expected_sequence=len(record.events)
            )
            self._geometry = geometry


def _accept_managed_drain(mounted: RetainedManagedMount) -> ManagedTargetDrain:
    """Freeze exact selected admission, old realization and actually idle local slots."""
    drained = ManagedTargetDrain(mounted, _key=_DRAIN_KEY)
    drained._retain()
    return drained
