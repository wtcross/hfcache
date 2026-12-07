"""Broker disposition for the captured first-realization validator and cleanup."""

# This actor joins the concrete execution, lease and manager owners.
# ruff: noqa: SLF001

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.storage_provider_broker import CoordinatorState, ProviderCoordinatorError, _need
from hfcache.storage_provider_failed_realization_drain import (
    FailedRealizationDrain,
    record_prelaunch_disposition,
)
from hfcache.storage_provider_failed_realization_stopped import (
    FAILED_REALIZATION_ABSENT,
    FAILED_REALIZATION_REPORT,
    decode_failed_realization_stopped_outcome,
    require_failed_realization_events,
)
from hfcache.storage_provider_helper_ordinary_unmount_executor import (
    _start_failed_realization_cleanup,
)
from hfcache.storage_provider_protocol import _canonical, decode_reply, encode_reply

if TYPE_CHECKING:
    from hfcache.storage_provider_broker import QualifiedProviderExecutionContext
    from hfcache.storage_provider_cgroup import PayloadCohortFence
    from hfcache.storage_provider_executor import ProviderPayloadExecution
    from hfcache.storage_provider_helper_ordinary_unmount_executor import (
        OrdinaryUnmountAbsence,
        _OrdinaryUnmountExecution,
    )
    from hfcache.storage_provider_protocol import ProviderNativeReceipt


class FailedRealizationCleanup:
    def __init__(self, drain: FailedRealizationDrain) -> None:
        self._drain = drain
        self._absence: OrdinaryUnmountAbsence | None = None
        self._terminal: ProviderNativeReceipt | None = None
        self._manager_retired = False

    def _require_owner(self) -> None:
        drain = self._drain
        held = drain._mounted
        receiver, item = held._receiver, held._item
        held._reservation._preparation._owner()
        _need(
            item.failed_realization is self
            and receiver._active is item
            and receiver._ledger.work.get(item.message.operation_id) is item
            and item.received is held._received
            and item.lease is held._lease
        )
        drain._require_joined()
        drain._require_closed()

    def stop_before_effect(self) -> None:
        self._require_owner()
        item, execution = self._drain._mounted._item, self._drain._unmount_execution
        if (
            execution is not None
            and item.stop_requested
            and not item.stop_dispatched
            and not execution._effect_possible
            and not execution._detached
        ):
            item.stop_dispatched = True
            execution.request_stop()

    def observe(self) -> None:
        self._require_owner()
        held = self._drain._mounted
        receiver, item, execution = held._receiver, held._item, self._drain._unmount_execution
        if execution is None:
            raise ProviderCoordinatorError
        self.stop_before_effect()
        current = execution.observe()
        if (
            current.failure
            or (execution._aborted and not execution._effect_possible)
            or (current.process_exited and not execution._retirement_attempted)
        ):
            receiver._state(item, CoordinatorState.UNCERTAIN, "failed-realization-cleanup-held")
            return
        if current.prepared or (execution._dispatch_event is None and current.observation_overdue):
            receiver._observe_prepared_unmount(item, execution, overdue=current.observation_overdue)
            return
        result = execution._raw_result
        if (
            result is not None
            and result.status != "unknown"
            and not execution._retirement_attempted
        ):
            execution._request_returned_fence()
            return
        if not current.cohort_fenced:
            return
        if result is None or result.status != "returned-ok":
            receiver._state(item, CoordinatorState.UNCERTAIN, "failed-realization-cleanup-held")
            return
        self._absence = execution._finish_absent()
        self._publish(execution)

    def _publish(self, execution: _OrdinaryUnmountExecution) -> None:
        self._require_owner()
        drain = self._drain
        held, validation, stopped = drain._mounted, drain.validation, self._absence
        retained, dispatch, launch = drain._event, execution._dispatch_event, execution._launch
        process, group = execution._process, execution._group
        saved = held._reservation._preparation._inputs
        receiver, item, received = held._receiver, held._item, held._received
        if (
            retained is None
            or dispatch is None
            or launch is None
            or stopped is None
            or process is None
            or group is None
            or saved is None
            or received is None
        ):
            raise ProviderCoordinatorError
        _need(
            execution._detached
            and execution._absent is stopped
            and execution._fence is stopped.fence
            and execution._can_fence()
            and execution._effect_possible
            and execution._retirement_attempted
            and execution._raw_result is not None
            and execution._raw_result.status == "returned-ok"
            and execution._failure is None
            and execution._owner._current is None
            and execution._lease is item.lease
            and group._leader is process
            and process.returncode is not None
            and stopped.fence._token is group._token
            and group._fenced
            and group._removed
            and self._terminal is None
        )
        helper = {
            "pid": process.pid,
            "start_ticks": group._start_ticks,
            "cgroup": stopped.fence.scope.cgroup,
        }
        returned = hashlib.sha256(bytes(execution._result_data)).hexdigest()
        fence_digest = hashlib.sha256(
            _canonical(
                {
                    "schema_version": 1,
                    "kind": "ordinary-failed-realization-helper-fence",
                    "helper": helper,
                    "dispatch_digest": dispatch.digest,
                    "return_digest": returned,
                    "exit_status": process.returncode,
                    "ready_eof": execution._ready_eof,
                    "output_eof": execution._output_eof,
                    "errors_eof": execution._errors_eof,
                    "result_eof": execution._result_eof,
                    "cgroup_removed": group._removed,
                }
            )
        ).hexdigest()
        evidence = _canonical(
            {
                "schema_version": 1,
                "kind": FAILED_REALIZATION_ABSENT,
                "mount_id": stopped.mount_id,
                "validation_event_digest": validation.event_digest,
                "retained_digest": retained.digest,
                "dispatch_digest": dispatch.digest,
                "result": "returned-ok",
                "return_digest": returned,
                "fence_digest": fence_digest,
            }
        )
        observation = validation.receipt.observation_bytes
        if observation is None:
            raise ProviderCoordinatorError
        message = item.message
        receipt = self._terminal = decode_reply(
            encode_reply(
                {
                    "schema_version": 1,
                    "command": "execute",
                    "controller_id": message.controller_id,
                    "operation_id": message.operation_id,
                    "owner_id": message.owner_id,
                    "request_digest": message.request_digest,
                    "phase": "observed",
                    "observed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                    "observation": json.loads(observation),
                    "evidence_json": evidence.decode(),
                    "evidence_digest": hashlib.sha256(evidence).hexdigest(),
                }
            )
        )
        terminal = receiver.journal.append_native(receipt, expected_sequence=dispatch.sequence)
        raw = _canonical(
            {
                "kind": FAILED_REALIZATION_REPORT,
                "schema_version": 2 if validation.payload_pid is None else 1,
                "validation_json": validation.canonical_bytes.decode(),
                "receipt_json": receipt.canonical_bytes.decode(),
                "journal_sequence": terminal.sequence,
                "journal_event_digest": terminal.digest,
                "cleanup": {
                    "mount_launch_digest": drain.mount_launch_digest,
                    "retained_digest": retained.digest,
                    "dispatch_digest": dispatch.digest,
                    "program_digest": launch._sources.configuration_sha256,
                    "launch_digest": hashlib.sha256(launch._raw).hexdigest(),
                    "underlay_geometry_digest": saved[2].geometry_digest,
                    "return_digest": returned,
                    "fence_digest": fence_digest,
                    "helper": helper,
                },
            }
        )
        outcome = decode_failed_realization_stopped_outcome(
            raw, context=received.context, message=message
        )
        record = receiver._current_journal(item, terminal_receipt=receipt)
        if record is None:
            raise ProviderCoordinatorError
        require_failed_realization_events(record, outcome)
        with receiver._condition:
            item.native_receipt, item.stopped_outcome = receipt, raw
            receiver._state(
                item,
                CoordinatorState.AWAITING_SQL,
                "failed-realization-cleanup-acknowledgement-pending",
            )

    def require_stopped(self) -> None:
        self._require_owner()
        drain, stopped, receipt = self._drain, self._absence, self._terminal
        execution, retained = drain._unmount_execution, drain._event
        if (
            stopped is None
            or receipt is None
            or execution is None
            or execution._dispatch_event is None
            or retained is None
        ):
            raise ProviderCoordinatorError
        item = drain._mounted._item
        _need(
            execution._detached
            and execution._absent is stopped
            and execution._fence is stopped.fence
            and execution._owner._current is None
            and execution._lease is item.lease
            and item.native_receipt is receipt
            and item.stopped_outcome is not None
        )
        stopped.fence.validate()
        _need(
            execution._observe_absence(
                stopped.fence, execution._dispatch_event, retained, terminal=receipt
            )
            == stopped
        )

    def retire_manager(self) -> None:
        self.require_stopped()
        held = self._drain._mounted
        receiver, item, reservation = held._receiver, held._item, held._reservation
        _need(
            item.state is CoordinatorState.FINALIZING
            and item.intakes_retired
            and item.stopped_ack_proof is not None
            and not self._manager_retired
        )
        with reservation._adapter._lock:
            reservation._require_verified(reservation._handle)
            _need(receiver.archive_manager is reservation._adapter)
            del reservation._adapter._retained[reservation._handle.unit]
            self._manager_retired = True


def begin_failed_realization(
    context: QualifiedProviderExecutionContext,
    validator: ProviderPayloadExecution,
    fence: PayloadCohortFence,
    report: bytes,
    receipt: ProviderNativeReceipt,
) -> None:
    drain = FailedRealizationDrain(context, validator, fence, report, receipt)
    _begin_cleanup(context, drain)


def begin_prelaunch_abort(context: QualifiedProviderExecutionContext) -> None:
    report, receipt = record_prelaunch_disposition(context)
    drain = FailedRealizationDrain(context, None, None, report, receipt)
    _begin_cleanup(context, drain)


def _begin_cleanup(
    context: QualifiedProviderExecutionContext, drain: FailedRealizationDrain
) -> None:
    receiver, item = context._receiver, context._item
    runtime = receiver._ordinary_runtime
    if runtime is None or item.failed_realization is not None:
        raise ProviderCoordinatorError
    cleanup = item.failed_realization = FailedRealizationCleanup(drain)
    receiver._state(item, CoordinatorState.FAILED_REALIZATION_CLEANUP)
    drain._retain()
    cleanup._require_owner()
    helper, _ = runtime
    _start_failed_realization_cleanup(
        helper,
        drain,
        drain._program,
        observation_seconds=helper.registered_helper_observation_seconds,
    )
