"""Prospective ordinary mount reservation in the protected manager (ADR180).

The shared adapter slot records ownership before bounded read-only manager and
kernel checks. Neither its reservation nor those observations permit effect
release or create a mounted/stopped/SQL result.
"""

# This composition shares the exact coordinator, adapter and target owners.
# ruff: noqa: SLF001

from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_fixture_mounted import (
    MAX_FIXTURE_FDINFO_BYTES,
    FixtureMountedFdinfo,
    decode_fixture_mounted_fdinfo,
)
from hfcache.storage_provider_helper_effect_launch import ProtectedOrdinaryMountPreparation
from hfcache.storage_provider_inventory_codec import canonical, decode_identity_evidence
from hfcache.storage_provider_manager import (
    ManagerAdapterError,
    SystemManagerMountAdapter,
    _binding_matches,
    _mount_scope_absent,
    _need,
    _RetainedUnit,
    _same_archive_mount,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_broker import ProtectedProviderCoordinator, _Work
    from hfcache.storage_provider_helper_cgroup import ProviderHelperCgroup
    from hfcache.storage_provider_helper_effect_result import OrdinaryMountReturned
    from hfcache.storage_provider_helper_executor import (
        HelperPreparedExecution,
        _OrdinaryPreparedExecution,
    )
    from hfcache.storage_provider_helper_target import (
        HelperMountTargetFacts,
        ProtectedHelperMountTarget,
    )
    from hfcache.storage_provider_initialization_physical import (
        _CapturedRoot,
        _InitializationMountReservation,
    )
    from hfcache.storage_provider_journal import JournalStoppedAcknowledgement
    from hfcache.storage_provider_manager import ManagerMountHandle, ManagerUnitFacts
    from hfcache.storage_provider_manager_mounted import _MountedView
    from hfcache.storage_provider_protocol import ProviderNativeReceipt

_RESERVATION_KEY = object()
_USE_KEY = object()
_ROOT_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC
_CHILD_ROOT_FLAGS = _ROOT_FLAGS | os.O_NOFOLLOW
_MAX_HELPER_FDS = 64
_MAX_FD = 1048575


def _absent(facts: ManagerUnitFacts, handle: ManagerMountHandle) -> None:
    _require_absent_unit(facts, handle.unit)


def _require_absent_unit(facts: ManagerUnitFacts, unit: str) -> None:
    _need(
        facts.unit == unit
        and facts.load_state == "not-found"
        and facts.active_state == "inactive"
        and facts.sub_state == "dead"
        and not facts.transient
        and facts.description in {"", unit}
        and facts.job_id is None
        and facts.job_path is None
        and facts.invocation_id is None
        and facts.control_pid == 0
        and not facts.control_group
        and not facts.source
        and not facts.mountpoint
        and not facts.options
        and not facts.filesystem_type,
        "unit-collision",
    )


def _root_fdinfo(proc: str, descriptor: int) -> FixtureMountedFdinfo:
    # The shared decoder compares copied kernel fields and has no fixture authority.
    with Path(f"{proc}/fdinfo/{descriptor}").open("rb") as stream:
        return decode_fixture_mounted_fdinfo(stream.read(MAX_FIXTURE_FDINFO_BYTES + 1))


class _MountedRootCustody(DescriptorCustody):
    """Retain one exact O_PATH OFD and anchor without NFS getattr in the actor."""

    def __init__(self, holder: object) -> None:
        super().__init__(holder)
        self._root = -1

    def _identity(self, descriptor: int) -> tuple[int, ...]:
        info = _root_fdinfo("/proc/self", descriptor)
        _need(info.flags == _ROOT_FLAGS, "mount-binding-unproved")
        return info.flags, info.mount_id, info.inode

    def _capture(self, pid: int, *, mountpoint: str, mount_id: int) -> None:
        self._before_allocation()
        _need(self._root < 0 and pid > 1, "mount-binding-unproved")
        proc = f"/proc/{pid}"
        candidates = []
        with os.scandir(f"{proc}/fd") as descriptors:
            for index, entry in enumerate(descriptors):
                _need(index < _MAX_HELPER_FDS and entry.name.isdecimal(), "mount-binding-unproved")
                descriptor = int(entry.name)
                _need(0 <= descriptor <= _MAX_FD, "mount-binding-unproved")
                try:
                    info = _root_fdinfo(proc, descriptor)
                except ValueError:
                    continue  # Other fixed local inputs do not have an O_PATH root shape.
                if info.flags == _CHILD_ROOT_FLAGS and info.mount_id == mount_id:
                    candidates.append((descriptor, info))
        _need(len(candidates) == 1, "mount-binding-unproved")
        number, child = candidates[0]
        path = Path(f"{proc}/fd/{number}")
        _need(str(path.readlink()) == mountpoint, "mount-binding-unproved")
        # Intentional proc magic link. The protected child already did the
        # mounted lookup. The actor never opens or stat()s the archive path.
        try:
            self._root = os.open(path, _ROOT_FLAGS)
            self.adopt(self._root)
        except BaseException:
            self.opaque()
            raise
        self._require_root(mountpoint=mountpoint, mount_id=mount_id)
        _need(_root_fdinfo(proc, number) == child, "mount-binding-unproved")
        _need(_root_fdinfo("/proc/self", self._root).inode == child.inode, "mount-binding-unproved")
        _need(str(path.readlink()) == mountpoint, "mount-binding-unproved")

    def _require_root(self, *, mountpoint: str, mount_id: int) -> None:
        self.require_known()
        _need(self._root >= 0, "mount-binding-unproved")
        self.prove(self._root)
        _need(_root_fdinfo("/proc/self", self._root).mount_id == mount_id, "mount-binding-unproved")
        _need(
            str(Path(f"/proc/self/fd/{self._root}").readlink()) == mountpoint,
            "mount-binding-unproved",
        )
        self.prove(self._root)


@dataclass(frozen=True, slots=True)
class _NativeOrdinaryMountedObservation:
    """Retain the observed unit and kernel binding with the exact worker."""

    execution: _OrdinaryPreparedExecution
    returned: OrdinaryMountReturned
    facts: ManagerUnitFacts
    view: _MountedView
    root: _MountedRootCustody


@dataclass(frozen=True, slots=True)
class _ResidentOrigin:
    receiver: ProtectedProviderCoordinator
    item: _Work
    target: ProtectedHelperMountTarget
    target_facts: HelperMountTargetFacts
    address: str
    group: ProviderHelperCgroup
    execution: HelperPreparedExecution


class ManagerOrdinaryMountReservation:
    """Retain one exact prospective unit with no legacy creation witness."""

    def __init__(
        self,
        preparation: ProtectedOrdinaryMountPreparation,
        retained: _RetainedUnit,
        *,
        key: object,
    ) -> None:
        _need(key is _RESERVATION_KEY, "unapproved-scope")
        self._preparation, self._retained, self._handle = preparation, retained, retained.handle
        self._adapter = preparation._manager
        self._facts: ManagerUnitFacts | None = None
        self._effect_check: object | None = None
        self._native_attempted = False
        self._native: _NativeOrdinaryMountedObservation | None = None
        self._root: _MountedRootCustody | None = None

    def resident_origin(self) -> _ResidentOrigin:
        preparation = self._preparation
        saved, address, execution = (
            preparation._inputs,
            preparation._approved_ipv4,
            preparation._execution,
        )
        if execution is None or saved is None or address is None:
            msg = "creation-unproved"
            raise ManagerAdapterError(msg)
        return _ResidentOrigin(
            preparation._receiver,
            preparation._item,
            preparation._target,
            saved[2],
            address,
            preparation._group,
            execution,
        )

    def _require_owned(self, expected: ManagerMountHandle) -> None:
        preparation, adapter = self._preparation, self._adapter
        preparation._owner()
        adapter._owner()
        _need(preparation._receiver.archive_manager is adapter, "unapproved-scope")
        _need(preparation._item.ordinary_mount is preparation, "unapproved-scope")
        _need(preparation._manager_reservation is self, "unresolved-scope")
        _need(self._retained.ordinary_reservation is self, "unresolved-scope")
        _need(adapter._retained.get(expected.unit) is self._retained, "unresolved-scope")
        _need(
            self._retained.handle is self._handle and self._handle == expected, "unresolved-scope"
        )
        _need(expected.unit not in adapter._creation_results, "unresolved-scope")

    def _require_verified(self, expected: ManagerMountHandle) -> None:
        """Require the same local owner; an earlier observation is not fresh host proof."""
        self._require_owned(expected)
        _need(self._facts is not None, "manager-not-quiescent")

    @contextmanager
    def _refresh_for_effect(self, *, deadline: float) -> Generator[object]:
        """Retain the exact refreshed reservation inside the actor's gate boundary."""
        with self._adapter._lock:
            _need(self._preparation._effect_mode and self._effect_check is None, "unapproved-scope")
            self._require_verified(self._handle)
            self._facts = None  # A failed refresh cannot leave the old observation usable.
            self._observe_absence(deadline=deadline)
            check = self._effect_check = object()
            try:
                yield check
            finally:
                self._effect_check = None

    def _observe_native_mount(
        self, execution: _OrdinaryPreparedExecution, returned: OrdinaryMountReturned
    ) -> None:
        """Observe the actual ordinary native resource, without claiming Ready or stop."""
        from hfcache.storage_provider_helper_effect_result import (  # noqa: PLC0415
            OrdinaryMountReturned,
        )
        from hfcache.storage_provider_helper_executor import (  # noqa: PLC0415
            _OrdinaryPreparedExecution,
        )
        from hfcache.storage_provider_manager_mounted import _KernelReader  # noqa: PLC0415

        preparation, adapter, expected = self._preparation, self._adapter, self._handle
        _need(type(execution) is _OrdinaryPreparedExecution, "unapproved-scope")
        _need(type(returned) is OrdinaryMountReturned, "unapproved-scope")
        with adapter._lock, execution._lease.commit_guard():
            self._require_verified(expected)
            _need(not self._native_attempted, "unresolved-scope")
            self._native_attempted = True
            group = preparation._group
            _need(
                preparation._execution is execution
                and execution._owner._current is execution
                and group._ordinary_release is execution
                and group._gate_released
                and execution._effect_possible
                and execution._result is returned
                and execution._result_eof
                and returned.result.status == "returned-ok",
                "creation-unproved",
            )
            record = preparation._checked_record()
            _need(
                execution._dispatch_event is not None
                and bool(record.events)
                and record.events[-1] == execution._dispatch_event,
                "creation-unproved",
            )
            group.attest_privileged()
            _need(adapter._reap_cli(), "cli-unjoined")
            reader = _KernelReader(adapter)
            first = reader.views(expected)
            saved = preparation._inputs
            if saved is None:
                reason = "unapproved-scope"
                raise ManagerAdapterError(reason)
            _need(
                first.mount.filesystem_type == "nfs4"
                and f"addr={preparation._approved_ipv4}" in first.mount.super_options
                and first.mount.parent_id == saved[2].host_mount.mount_id
                and saved[2].host_mount in first.lineage[1:],
                "mount-binding-unproved",
            )
            before = adapter._show(expected, 5.0)
            _need(
                before.load_state == "loaded"
                and before.active_state == "active"
                and before.sub_state == "mounted"
                and before.job_id is None
                and before.control_pid == 0
                and not before.control_group
                and _binding_matches(before, expected),
                "manager-not-quiescent",
            )
            after = adapter._show(expected, 5.0)
            _need(after.properties == before.properties, "manager-not-quiescent")
            _need(adapter._reap_cli(), "cli-unjoined")
            _need(reader.views(expected) == first, "mount-binding-unproved")
            group.attest_privileged()
            worker = group._leader
            _need(worker is not None and worker is execution._process, "creation-unproved")
            if worker is None:
                reason = "creation-unproved"
                raise ManagerAdapterError(reason)
            root = self._root = _MountedRootCustody(self)
            root._capture(worker.pid, mountpoint=expected.mountpoint, mount_id=first.mount.mount_id)
            group.attest_privileged()
            _need(reader.views(expected) == first, "mount-binding-unproved")
            _need(preparation._checked_record() == record, "creation-unproved")
            self._native = _NativeOrdinaryMountedObservation(
                execution, returned, after, first, root
            )

    @contextmanager
    def _mounted_guard(
        self, execution: _OrdinaryPreparedExecution
    ) -> Generator[_NativeOrdinaryMountedObservation]:
        """Rejoin the retained mount and current journal before retiring any executor."""
        from hfcache.storage_provider_manager_mounted import _KernelReader  # noqa: PLC0415

        adapter, expected, preparation = self._adapter, self._handle, self._preparation
        with adapter._lock, execution._lease.commit_guard():
            self._require_verified(expected)
            native = self._native
            _need(
                native is not None
                and native.execution is execution
                and native.root is self._root
                and preparation._execution is execution
                and preparation._group._ordinary_release is execution,
                "creation-unproved",
            )
            if native is None:
                reason = "creation-unproved"
                raise ManagerAdapterError(reason)
            payload = preparation._item.execution
            terminal = (
                payload._receipt
                if payload is not None and payload._detached and payload._fence is not None
                else None
            )
            prelaunch = preparation._item.prelaunch_event
            if prelaunch is not None:
                _need(payload is None and terminal is None, "creation-unproved")
                terminal = prelaunch.receipt
            record = preparation._checked_record(terminal_receipt=terminal)
            saved = preparation._inputs
            if saved is None or execution._dispatch_event is None:
                reason = "creation-unproved"
                raise ManagerAdapterError(reason)
            prefix = (*saved[0].events, execution._dispatch_event)
            _need(record.events[: len(prefix)] == prefix, "creation-unproved")
            tail = record.events[len(prefix) :]
            if terminal is not None:
                _need(
                    len(tail) == 1
                    and (
                        (payload is not None and payload._lease is execution._lease)
                        or (prelaunch is not None and tail[0] == prelaunch)
                    )
                    and tail[0].receipt == terminal,
                    "creation-unproved",
                )
            else:
                _need(not tail, "creation-unproved")
            _need(adapter._reap_cli(), "cli-unjoined")
            _need(
                adapter._show(expected, 5.0).properties == native.facts.properties,
                "manager-not-quiescent",
            )
            _need(adapter._reap_cli(), "cli-unjoined")
            _need(_KernelReader(adapter).views(expected) == native.view, "mount-binding-unproved")
            native.root._require_root(
                mountpoint=expected.mountpoint, mount_id=native.view.mount.mount_id
            )
            _need(
                preparation._checked_record(terminal_receipt=terminal) == record,
                "creation-unproved",
            )
            yield native

    def _observe_absence(self, *, deadline: float) -> None:
        preparation, adapter = self._preparation, self._adapter
        saved, lease = preparation._inputs, preparation._lease
        if saved is None or lease is None:
            reason = "unapproved-scope"
            raise ManagerAdapterError(reason)
        record, expected, target_facts = saved
        self._require_owned(expected)
        with lease.commit_guard():
            _need(adapter._reap_cli(), "cli-unjoined")
            _mount_scope_absent(expected.mountpoint)
            before = adapter._show(expected, adapter._deadline(deadline - time.monotonic()))
            _absent(before, expected)
            _need(adapter._reap_cli(), "cli-unjoined")
            _mount_scope_absent(expected.mountpoint)
            _need(preparation._target.validate_before_effect() == target_facts, "binding-mismatch")
            after = adapter._show(expected, adapter._deadline(deadline - time.monotonic()))
            _absent(after, expected)
            _need(after.properties == before.properties, "manager-not-quiescent")
            _need(adapter._reap_cli(), "cli-unjoined")
            _mount_scope_absent(expected.mountpoint)
            _need(preparation._target.validate_before_effect() == target_facts, "binding-mismatch")
            _need(preparation._checked_record() == record, "unapproved-scope")
            adapter._protected_inputs().validate()
            lease.validate()
            with preparation._receiver._condition:
                preparation._require_active()
                self._require_owned(expected)
                self._facts = after


class _RetainedUnmountScope[Reservation]:
    """Original local owners needed to verify an unmount disposition."""

    def __init__(
        self,
        reservation: Reservation,
        receiver: ProtectedProviderCoordinator,
        item: _Work,
    ) -> None:
        self._reservation, self._receiver, self._item = reservation, receiver, item
        self._lease, self._received = item.lease, item.received

    def _scope(self, terminal: ProviderNativeReceipt | None) -> None:
        raise NotImplementedError


class RetainedManagedMount(
    _RetainedUnmountScope["ManagerOrdinaryMountReservation | _InitializationMountReservation"]
):
    """An actor-owned continuation of one already committed native mount."""

    def __init__(
        self,
        reservation: ManagerOrdinaryMountReservation | _InitializationMountReservation,
        receiver: ProtectedProviderCoordinator,
        item: _Work,
        *,
        key: object,
    ) -> None:
        _need(key is _USE_KEY, "unapproved-scope")
        super().__init__(reservation, receiver, item)

    def _scope(self, terminal: ProviderNativeReceipt | None) -> None:
        receiver, item, received = self._receiver, self._item, self._received
        reservation = self._reservation
        receiver._owner()
        _need(
            threading.current_thread() is receiver._thread
            and threading.get_ident() == receiver._actor_identity,
            "unapproved-scope",
        )
        _need(reservation.resident_origin().receiver is receiver, "unapproved-scope")
        _need(
            receiver._active is item
            and receiver._ledger.work.get(item.message.operation_id) is item
            and item.managed_mount is self
            and item.received is received
            and received is not None
            and receiver._received_intakes.get(id(received)) is received,
            "unapproved-scope",
        )
        if received is None:
            reason = "unapproved-scope"
            raise ManagerAdapterError(reason)
        listener = received._loop._original_listener
        record = receiver._current_journal(item, terminal_receipt=terminal)
        if listener is None or record is None or record.context is None:
            reason = "unapproved-scope"
            raise ManagerAdapterError(reason)
        _need(
            record.context.intake_digest == received.intake.digest
            and record.context.context == received.context
            and record.context.peer_binding == received.peer_binding,
            "unapproved-scope",
        )
        reserve = 2 if terminal is None else 1
        _need(len(record.events) + reserve <= record.event_limit, "unresolved-scope")
        listener.require_registered_execution(received)

    def _predecessor(
        self, native: _NativeOrdinaryMountedObservation | _CapturedRoot
    ) -> JournalStoppedAcknowledgement:
        from hfcache.storage_provider_broker import CoordinatorState  # noqa: PLC0415

        reservation, receiver, received = self._reservation, self._receiver, self._received
        previous = reservation.resident_origin().item
        _need(
            previous is not self._item
            and previous.state is CoordinatorState.COMPLETED
            and (
                previous.ordinary_resource_close_attempted
                if isinstance(reservation, ManagerOrdinaryMountReservation)
                else reservation.was_promoted(previous)
            )
            and previous.intakes_retired
            and previous.lease is None
            and previous.stopped_outcome is not None
            and previous.stopped_ack is not None,
            "creation-unproved",
        )
        native.root.require_known()
        _need(native.root._root < 0 and not native.root._slots, "creation-unproved")
        native.execution._lease._require_known_close()
        record = receiver.journal.lookup(previous.message.operation_id)
        ack = record.stopped_ack
        if ack is None or record.context is None or received is None or not record.events:
            reason = "creation-unproved"
            raise ManagerAdapterError(reason)
        _need(
            not record.incomplete
            and record.message == previous.message
            and ack.report == previous.stopped_outcome
            and ack.acknowledgement == previous.stopped_ack
            and record.boot_id == received.boot_id
            and record.selected_epoch == received.selected_epoch
            and record.selection_digest == received.context.scope.selection_digest,
            "creation-unproved",
        )
        facts = decode_identity_evidence(
            canonical(
                {
                    "schema_version": 1,
                    "receipt_json": record.events[-1].receipt.canonical_bytes.decode(),
                    "selection_digest": record.selection_digest,
                    "epoch_digest": record.context.context.scope.epoch_digest,
                    "boot_id": record.boot_id,
                }
            ),
            message=previous.message,
        )
        candidate = next(
            (
                row
                for row in received.context.owners
                if row.target_id == reservation._handle.target_id
            ),
            None,
        )
        _need(
            candidate is not None
            and not candidate.original
            and candidate.possibly_realized
            and candidate.identity is not None
            and (candidate.archive_id, *candidate.identity[:3]) == facts.physical_core,
            "mount-binding-unproved",
        )
        return ack

    @contextmanager
    def _guard(
        self, *, terminal: ProviderNativeReceipt | None = None
    ) -> Generator[
        tuple[_NativeOrdinaryMountedObservation | _CapturedRoot, JournalStoppedAcknowledgement]
    ]:
        from hfcache.storage_provider_manager_mounted import _KernelReader  # noqa: PLC0415

        reservation, receiver, item = self._reservation, self._receiver, self._item
        adapter, lease = reservation._adapter, self._lease
        native = reservation._native
        if lease is None or native is None:
            reason = "creation-unproved"
            raise ManagerAdapterError(reason)
        _need(item.lease is lease and adapter._bootstrap is lease._bootstrap, "unapproved-scope")
        with adapter._lock, lease.commit_guard():
            self._scope(terminal)
            _, expected = adapter._operation(receiver.bootstrap.authorize(item.message))
            reservation._require_verified(reservation._handle)
            _need(_same_archive_mount(expected, reservation._handle), "unresolved-scope")
            _need(
                not reservation._retained.stop_requested and not reservation._retained.frozen,
                "manager-not-quiescent",
            )
            ack = self._predecessor(native)
            _need(adapter._reap_cli(), "cli-unjoined")
            _need(
                adapter._show(expected, 5.0).properties == native.facts.properties,
                "manager-not-quiescent",
            )
            _need(adapter._reap_cli(), "cli-unjoined")
            _need(_KernelReader(adapter).views(expected) == native.view, "mount-binding-unproved")
            self._scope(terminal)
            yield native, ack


def _managed_mount(
    receiver: ProtectedProviderCoordinator, item: _Work
) -> ManagerOrdinaryMountReservation | _InitializationMountReservation | None:
    adapter = receiver.archive_manager
    with adapter._lock:
        _, expected = adapter._operation(receiver.bootstrap.authorize(item.message))
        retained = adapter._retained.get(expected.unit)
        owner = None if retained is None else retained.ordinary_reservation
        if owner is None:
            return None
        if type(owner) is not ManagerOrdinaryMountReservation:
            from hfcache.storage_provider_initialization_physical import (  # noqa: PLC0415
                _InitializationMountReservation,
            )

            if type(owner) is not _InitializationMountReservation:
                return None
            _need(owner.was_promoted(owner.resident_origin().item), "creation-unproved")
        _need(_same_archive_mount(expected, owner._handle), "unresolved-scope")
        return owner


def _bind_managed_mount(
    reservation: ManagerOrdinaryMountReservation | _InitializationMountReservation,
    receiver: ProtectedProviderCoordinator,
    item: _Work,
) -> RetainedManagedMount:
    _need(item.managed_mount is None, "unresolved-scope")
    held = item.managed_mount = RetainedManagedMount(reservation, receiver, item, key=_USE_KEY)
    with held._guard():
        return held


def _reserve_ordinary_mount(
    preparation: ProtectedOrdinaryMountPreparation, *, timeout: float
) -> ManagerOrdinaryMountReservation:
    _need(type(preparation) is ProtectedOrdinaryMountPreparation, "unapproved-scope")
    preparation._owner()
    adapter = preparation._manager
    _need(type(adapter) is SystemManagerMountAdapter, "unapproved-scope")
    timeout = adapter._deadline(timeout)
    with adapter._lock:
        _need(preparation._manager_reservation is None, "unresolved-scope")
        saved = preparation._inputs
        if saved is None:
            reason = "unapproved-scope"
            raise ManagerAdapterError(reason)
        _need(preparation._validate_inputs() == saved, "unapproved-scope")
        _, expected, _ = saved
        retained = _RetainedUnit(expected)
        reservation = ManagerOrdinaryMountReservation(preparation, retained, key=_RESERVATION_KEY)
        retained.ordinary_reservation = preparation._manager_reservation = reservation
        adapter._retained[expected.unit] = retained
        reservation._observe_absence(deadline=time.monotonic() + timeout)
        return reservation
