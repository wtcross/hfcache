"""Retained custody of a mounted target after its own first validator exits."""

# All participants are private owners in one selected coordinator.
# ruff: noqa: SLF001

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.storage_provider_broker import CoordinatorState, ProviderCoordinatorError, _need
from hfcache.storage_provider_failed_realization_stopped import (
    FAILED_REALIZATION_RETAINED,
    _require_running_receipt,
    _validation_report,
    decode_prelaunch_report,
    prelaunch_receipt,
)
from hfcache.storage_provider_helper_cgroup import HelperPhase, ProviderHelperCgroup
from hfcache.storage_provider_manager_mounted import _PROC_PATHS, _KernelReader
from hfcache.storage_provider_manager_ordinary import (
    ManagerOrdinaryMountReservation,
    _RetainedUnmountScope,
)
from hfcache.storage_provider_manager_ordinary_drain import _LocalUnmountParent, _UnmountGeometry
from hfcache.storage_provider_protocol import _canonical, decode_reply, encode_reply

if TYPE_CHECKING:
    from hfcache.storage_provider_broker import QualifiedProviderExecutionContext
    from hfcache.storage_provider_cgroup import PayloadCohortFence
    from hfcache.storage_provider_executor import ProviderPayloadExecution
    from hfcache.storage_provider_helper_cgroup import HelperCohortFence
    from hfcache.storage_provider_journal import JournalEvent
    from hfcache.storage_provider_protocol import ProviderNativeReceipt


def record_prelaunch_disposition(
    context: QualifiedProviderExecutionContext,
) -> tuple[bytes, ProviderNativeReceipt]:
    """Record the original actor's pre-executor branch under its surviving mount and lock."""
    receiver, item, prep = context._receiver, context._item, context._ordinary
    if prep is None or prep._cleanup_program is None or prep._inputs is None:
        raise ProviderCoordinatorError
    _need(item.state == CoordinatorState.ABORTING_VALIDATION and context._prelaunch_failed)
    _need(item.prelaunch_event is None and item.failed_realization is None)
    _need(
        prep._cleanup_program.allows_prelaunch_abort
        and prep._cleanup_program is receiver._failed_realization_program
    )
    _need(item.execution is receiver.executor._current is receiver.executor.parent._active is None)
    receiver.executor.store.validate()
    context.validate()
    with context._ordinary_guard() as native:
        helper, mount_id = native.execution, native.view.mount.mount_id
        record = prep._checked_record()
        dispatch, process = helper._dispatch_event, helper._process
        if dispatch is None or process is None or helper._group is None or record.context is None:
            raise ProviderCoordinatorError
        _need(
            record.events == (*prep._inputs[0].events, dispatch)
            and len(record.events) + 5 <= record.event_limit
        )
        _need(
            helper._detached and process.returncode is not None and helper._owner._current is None
        )
        ordinary: dict[str, object] = {
            "mount_id": mount_id,
            "dispatch_digest": dispatch.digest,
            "helper": {
                "pid": process.pid,
                "start_ticks": helper._group._start_ticks,
                "cgroup": helper._group.scope.cgroup,
            },
        }
        receipt = prelaunch_receipt(
            item.message,
            context.intake.context.digest,
            ordinary,
            datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        )
        event = item.prelaunch_event = receiver.journal.append_native(
            receipt, expected_sequence=dispatch.sequence
        )
        report = _canonical(
            {
                "schema_version": 1,
                "kind": "ordinary-validation-not-started",
                "context_digest": context.intake.context.digest,
                "boot_id": record.boot_id,
                "ordinary": ordinary,
                "receipt_json": receipt.canonical_bytes.decode(),
                "journal_sequence": event.sequence,
                "journal_event_digest": event.digest,
            }
        )
    return report, receipt


class _FailedMount(_RetainedUnmountScope[ManagerOrdinaryMountReservation]):
    def _scope(self, terminal: ProviderNativeReceipt | None) -> None:
        item, receiver, prep = self._item, self._receiver, self._reservation._preparation
        prep._owner()
        record = prep._checked_record(terminal_receipt=terminal)
        _need(
            receiver._active is item
            and receiver._ledger.work.get(item.message.operation_id) is item
            and item.lease is self._lease is prep._lease
            and item.lease_context is prep._lease_context
            and item.failed_realization is not None
            and item.failed_realization._drain._mounted is self
            and item.received is self._received is prep._received
            and item.managed_mount is None
            and item.original is None
            and record.stopped_ack == item.stopped_ack_proof
        )


class FailedRealizationDrain(_LocalUnmountParent[_FailedMount]):
    """Original helper, validator and mounted reservation remain one live operation."""

    def __init__(
        self,
        context: QualifiedProviderExecutionContext,
        validator: ProviderPayloadExecution | None,
        fence: PayloadCohortFence | None,
        report: bytes,
        receipt: ProviderNativeReceipt,
    ) -> None:
        from hfcache.storage_provider_broker import (  # noqa: PLC0415
            QualifiedProviderExecutionContext,
        )
        from hfcache.storage_provider_cgroup import PayloadCohortFence  # noqa: PLC0415
        from hfcache.storage_provider_executor import ProviderPayloadExecution  # noqa: PLC0415

        _need(type(context) is QualifiedProviderExecutionContext)
        prep = context._ordinary
        if prep is None or prep._cleanup_program is None or prep._manager_reservation is None:
            raise ProviderCoordinatorError
        context._validate_binding(require_unstopped=True)
        super().__init__(_FailedMount(prep._manager_reservation, context._receiver, context._item))
        self._context, self._validator = context, validator
        self._phase_fence: PayloadCohortFence | HelperCohortFence
        if validator is None:
            event = context._item.prelaunch_event
            if fence is not None or event is None or context._helper_fence is None:
                raise ProviderCoordinatorError
            _need(
                context._prelaunch_failed
                and event.receipt == receipt
                and prep._cleanup_program.allows_prelaunch_abort
            )
            self.validation = decode_prelaunch_report(
                report.decode(), context.intake.context, context._item.message
            )
            _need(
                self.validation.event_digest == event.digest and self.validation.receipt == receipt
            )
            self._phase_fence = context._helper_fence
        else:
            if (
                type(validator) is not ProviderPayloadExecution
                or type(fence) is not PayloadCohortFence
            ):
                raise ProviderCoordinatorError
            self.validation = _validation_report(
                report.decode(), context.intake.context, context._item.message
            )
            self._phase_fence = fence
        self._validation_receipt = receipt
        self._mount = prep._manager_reservation._native
        self._program = prep._cleanup_program
        self._require_joined()

    def _require_joined(self) -> None:
        held = self._mounted
        item, prep = held._item, held._reservation._preparation
        helper = None if self._mount is None else self._mount.execution
        mount_fence = item.ordinary_helper_fence
        _need(
            item.qualification is self._context
            and self._context._ordinary is prep
            and item.execution is self._validator
            and helper is not None
            and prep._execution is helper
            and helper._detached
            and helper._result_eof
            and helper._mounted_retirement is self._mount
            and helper._group is prep._group
            and prep._group._ordinary_release is helper
            and mount_fence is helper._fence
            and mount_fence is not None
            and mount_fence._token is prep._group._token
            and prep._group._fenced
            and prep._group._removed
            and held._reservation._native is self._mount
            and helper._lease is item.lease
            and prep._cleanup_program is self._program is held._receiver._failed_realization_program
        )
        original = self.validation.ordinary
        if original is None or helper is None or helper._process is None or mount_fence is None:
            raise ProviderCoordinatorError
        _need(
            (original.helper_pid, original.helper_start, original.helper_cgroup)
            == (helper._process.pid, prep._group._start_ticks, prep._group.scope.cgroup)
        )
        helper._custody.require_known()
        _need(not helper._custody._slots and helper._pin == -1 and not helper._uncertain)
        mount_fence.validate()
        if self._validator is None:
            _need(
                self._context._prelaunch_failed
                and self._phase_fence is mount_fence
                and item.prelaunch_event is not None
                and item.prelaunch_event.receipt == self._validation_receipt
                and item.cohort is held._receiver.executor._current is None
            )
        else:
            self._require_validator(self._validator)

    def _require_validator(self, validator: ProviderPayloadExecution) -> None:
        group, process = validator._group, validator._process
        item, receipt = self._mounted._item, self._validation_receipt
        fence = validator._fence
        if group is None or process is None or fence is None:
            raise ProviderCoordinatorError
        _need(
            validator._phase == "validate"
            and validator._released
            and validator._detached
            and validator._failure is None
            and validator._receipt is receipt
            and self.validation.receipt == receipt
            and bytes(validator._output) == encode_reply(receipt)
            and not validator._errors
            and validator._ready_eof
            and validator._output_eof
            and validator._errors_eof
            and validator._owner._current is None
            and validator._lease is item.lease
            and group._fenced
            and group._descriptor == group._pidfd == -1
            and group._leader is process
            and process.returncode == 0
            and self._phase_fence is fence
            and fence._token is group._token
            and item.cohort is fence
        )
        _need(
            (self.validation.payload_pid, self.validation.payload_start, self.validation.cgroup)
            == (process.pid, group._start_ticks, fence.scope.cgroup)
        )
        validator._custody.require_known()
        _need(not validator._custody._slots)
        fence.validate()

    def _retain(self) -> None:
        held = self._mounted
        receiver, item, reservation = held._receiver, held._item, held._reservation
        prep, validation = reservation._preparation, self.validation
        saved, address, mount = prep._inputs, prep._approved_ipv4, validation.ordinary
        helper, lease = prep._execution, held._lease
        if saved is None or address is None or mount is None or helper is None or lease is None:
            raise ProviderCoordinatorError
        _need(self._event is self._geometry is None and not item.ordinary_resource_close_attempted)
        with self._context._ordinary_guard() as native, self._phase_fence.commit_guard():
            self._require_joined()
            held._scope(self._validation_receipt)
            record = receiver._current_journal(item, terminal_receipt=self._validation_receipt)
            dispatch, launch = native.execution._dispatch_event, native.execution._launch
            if record is None or dispatch is None or launch is None:
                raise ProviderCoordinatorError
            _need(
                record.events == (*saved[0].events, dispatch, record.events[-1])
                and validation.event_digest == record.events[-1].digest
                and dispatch.digest == mount.dispatch_digest
                and validation.journal_sequence == len(record.events)
                and len(record.events) + 4 <= record.event_limit
                and not item.stop_requested
                and native is self._mount
                and item.ordinary_target is prep._target
            )
            self.mount_launch_digest = hashlib.sha256(launch._raw).hexdigest()
            _require_running_receipt(
                dispatch.receipt,
                "ordinary-mount-effect-possible",
                {
                    "admission_digest": record.digest,
                    "launch_digest": self.mount_launch_digest,
                    "cleanup_program_digest": prep._cleanup_program_digest,
                },
            )
            geometry = _UnmountGeometry.from_mounted(native.view, saved[2], address)
            _need(mount.mount_id == geometry.mounted.mount_id)
            self._check_tables(geometry)
            item.ordinary_resource_close_attempted = True
            descriptor, native.root._root = native.root._root, -1
            native.root.close(descriptor)
            prep._target.close()
            self._require_closed()
            self._check_tables(geometry)
            self._require_joined()
            evidence = _canonical(
                {
                    "schema_version": 1,
                    "kind": FAILED_REALIZATION_RETAINED,
                    "admission_digest": record.digest,
                    "context_digest": validation.context_digest,
                    "mount_dispatch_digest": dispatch.digest,
                    "validation_report_digest": validation.digest,
                    "validation_event_digest": validation.event_digest,
                    "mount_id": mount.mount_id,
                    "underlay_geometry_digest": saved[2].geometry_digest,
                    "program_digest": prep._cleanup_program_digest,
                }
            )
            message = item.message
            receipt = decode_reply(
                encode_reply(
                    {
                        "schema_version": 1,
                        "controller_id": message.controller_id,
                        "operation_id": message.operation_id,
                        "owner_id": message.owner_id,
                        "request_digest": message.request_digest,
                        "command": "execute",
                        "phase": "running",
                        "observed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                        "message": FAILED_REALIZATION_RETAINED,
                        "evidence_json": evidence.decode(),
                        "evidence_digest": hashlib.sha256(evidence).hexdigest(),
                    }
                )
            )
            _need(
                receiver._current_journal(item, terminal_receipt=self._validation_receipt) == record
            )
            self._event = receiver.journal.append_native(
                receipt, expected_sequence=len(record.events)
            )
            self._geometry = geometry

    def _require_closed(self) -> None:
        held, native = self._mounted, self._mount
        target = held._reservation._preparation._target
        if native is None:
            raise ProviderCoordinatorError
        native.root.require_known()
        _need(
            held._item.ordinary_resource_close_attempted
            and native.root._root < 0
            and not native.root._slots
            and target._closed
            and not target._owned
            and not target._uncertain
            and target._base_fd == target._target_fd == -1
            and not target._loan_active
        )

    def _check_tables(self, geometry: _UnmountGeometry) -> None:
        held = self._mounted
        reservation, native = held._reservation, self._mount
        if native is None:
            raise ProviderCoordinatorError
        adapter = reservation._adapter
        operation = held._receiver.bootstrap.authorize(held._item.message)
        _need(
            operation.message.request is not None and operation.message.request.action == "realize"
        )
        _, expected = adapter._operation(operation)
        reservation._require_verified(expected)
        _need(not reservation._retained.stop_requested and not reservation._retained.frozen)
        reader = _KernelReader(adapter)
        _need(adapter._reap_cli() and reader.views(expected) == native.view)
        _need(
            adapter._show(expected, 5.0).properties == native.facts.properties
            and adapter._reap_cli()
        )
        for path in _PROC_PATHS:
            geometry._require_mounted_view(reader._table(path), operation)

    def _refresh_before_launch(self, group: ProviderHelperCgroup | None = None) -> None:
        held, event, geometry = self._mounted, self._event, self._geometry
        receiver, item, lease = held._receiver, held._item, held._lease
        if event is None or geometry is None or lease is None:
            raise ProviderCoordinatorError
        with (
            held._reservation._adapter._lock,
            lease.commit_guard(),
            self._phase_fence.commit_guard(),
        ):
            held._scope(None)
            self._require_joined()
            self._require_closed()
            record = receiver._current_journal(item)
            _need(
                record is not None
                and record.events[-1] == event
                and len(record.events) + 3 <= record.event_limit
                and not item.stop_requested
                and receiver.executor.parent._active is group
                and receiver._ordinary_runtime is not None
                and receiver._ordinary_runtime[0]._current is self._unmount_execution
            )
            self._check_tables(geometry)

    def _check_recorded_dispatch(self, group: ProviderHelperCgroup, dispatch: JournalEvent) -> None:
        """A journal sync can outlast a mounted view, stop request or program lease."""
        held, retained, geometry = self._mounted, self._event, self._geometry
        lease, receiver, item = held._lease, held._receiver, held._item
        if lease is None or retained is None or geometry is None:
            raise ProviderCoordinatorError
        with (
            held._reservation._adapter._lock,
            lease.commit_guard(),
            self._phase_fence.commit_guard(),
        ):
            self._require_joined()
            self._require_closed()
            held._scope(None)
            record = receiver._current_journal(item)
            _need(
                record is not None
                and record.events[-2:] == (retained, dispatch)
                and len(record.events) + 2 <= record.event_limit
                and not item.stop_requested
                and receiver.executor.parent._active is group
                and group._failed_realization is self
                and group._lease is lease
                and group._leader is not None
            )
            self._check_tables(geometry)

    def _verify_group(self, group: ProviderHelperCgroup) -> None:
        held = self._mounted
        _need(
            type(group) is ProviderHelperCgroup
            and group._parent is held._receiver.executor.parent
            and group._parent._active is group
            and group._lease is held._lease is held._item.lease
            and group.message == held._item.message
            and group._failed_realization is self
            and group.scope.phase is HelperPhase.UNMOUNT_FAILED_REALIZATION
            and group._leader is None
            and not group._gate_released
            and not group._gate_aborted
        )
        group.validate()
