"""Retained normal actor continuation for a drained ordinary managed unmount."""

# This actor shares the coordinator, helper, journal and archive lease owners.
# ruff: noqa: SLF001

from __future__ import annotations

import hashlib
import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.storage_provider_broker import (
    CoordinatorState,
    ProviderCoordinatorError,
    _need,
)
from hfcache.storage_provider_helper_ordinary_unmount_executor import (
    ORDINARY_UNMOUNT_POSSIBLE,
    _start_managed_unmount,
)
from hfcache.storage_provider_inventory_codec import _load
from hfcache.storage_provider_journal import _require_unmount_events
from hfcache.storage_provider_manager_ordinary import _bind_managed_mount, _managed_mount
from hfcache.storage_provider_manager_ordinary_drain import _DRAIN_RETAINED, _accept_managed_drain
from hfcache.storage_provider_protocol import MAX_EVIDENCE_BYTES, decode_reply, encode_reply
from hfcache.storage_provider_stopped_outcome import (
    UNMOUNT_GATE_CLOSED,
    decode_stopped_outcome,
    encode_stopped_outcome,
    managed_unmount_evidence,
    managed_unmount_gate_closed_evidence,
)

if TYPE_CHECKING:
    from hfcache.storage_provider_broker import ProtectedProviderCoordinator, _Work
    from hfcache.storage_provider_helper_ordinary_unmount_executor import (
        OrdinaryUnmountAbsence,
        OrdinaryUnmountGateClosed,
        _OrdinaryUnmountExecution,
    )
    from hfcache.storage_provider_journal import JournalRecord
    from hfcache.storage_provider_manager_ordinary_drain import ManagedTargetDrain
    from hfcache.storage_provider_protocol import ProviderNativeReceipt
    from hfcache.storage_provider_received_intake import ReceivedProviderIntake


class ManagedUnmountOperation:
    """Retain every actual owner until authenticated SQL completion is durable."""

    def __init__(self, drain: ManagedTargetDrain) -> None:
        self._drain = drain
        self._absence: OrdinaryUnmountAbsence | None = None
        self._gate_closed: OrdinaryUnmountGateClosed | None = None
        self._terminal: ProviderNativeReceipt | None = None
        self._manager_retired = False

    def _require_owner(self) -> None:
        held = self._drain._mounted
        receiver, item = held._receiver, held._item
        _need(
            threading.current_thread() is receiver._thread
            and threading.get_ident() == receiver._actor_identity
        )
        with receiver._condition:
            _need(
                receiver._active is item
                and receiver._ledger.work.get(item.message.operation_id) is item
                and item.managed_mount is held
                and item.managed_unmount is self
                and item.lease is held._lease
            )

    def stop_before_effect(self) -> None:
        """A request can close the unopened gate; actual stop and EOF remain separate."""
        self._require_owner()
        item = self._drain._mounted._item
        native = self._drain._unmount_execution
        if (
            native is not None
            and item.stop_requested
            and not item.stop_dispatched
            and not native._effect_possible
            and not native._detached
        ):
            item.stop_dispatched = True
            native.request_stop()

    def observe(self) -> None:
        self._require_owner()
        held = self._drain._mounted
        receiver, item = held._receiver, held._item
        native = self._drain._unmount_execution
        if native is None:
            raise ProviderCoordinatorError
        self.stop_before_effect()
        current = native.observe()
        if native._dispatch_event is None and not native._effect_possible and native._aborted:
            if current.cohort_fenced:
                self._gate_closed = native._finish_unreleased()
                self._publish(native)
            elif current.observation_overdue and not (item.stop_requested and item.stop_dispatched):
                receiver._state(
                    item, CoordinatorState.UNCERTAIN, "managed-unmount-owner-unresolved"
                )
            return
        if current.failure or (current.process_exited and not native._retirement_attempted):
            receiver._state(item, CoordinatorState.UNCERTAIN, "managed-unmount-owner-unresolved")
            return
        if current.prepared or (native._dispatch_event is None and current.observation_overdue):
            receiver._observe_prepared_unmount(item, native, overdue=current.observation_overdue)
            return
        result = native._raw_result
        if result is not None and result.status != "unknown" and not native._retirement_attempted:
            native._request_returned_fence()
            return
        if not current.cohort_fenced:
            return
        if result is None or result.status != "returned-ok":
            receiver._state(item, CoordinatorState.UNCERTAIN, "managed-unmount-result-held")
            return
        self._absence = native._finish_absent()
        self._publish(native)

    def _publish(self, native: _OrdinaryUnmountExecution) -> None:
        self._require_owner()
        held = self._drain._mounted
        receiver, item, message = held._receiver, held._item, held._item.message
        stopped = self._absence or self._gate_closed
        dispatch, drain = native._dispatch_event, self._drain._event
        group, launch, process = native._group, native._launch, native._process
        received = item.received
        if (
            stopped is None
            or drain is None
            or group is None
            or launch is None
            or process is None
            or received is None
            or drain.receipt.evidence_bytes is None
        ):
            raise ProviderCoordinatorError
        _need(
            native._detached
            and native._absent is self._absence
            and native._gate_closed is self._gate_closed
            and (self._absence is not None) == (dispatch is not None)
            and (self._gate_closed is None) == (dispatch is not None)
            and stopped.fence is native._fence
            and native._lease is item.lease
            and native._owner._current is None
            and group._leader is process
            and process.returncode is not None
            and group._token is stopped.fence._token
            and group._fenced
            and group._removed
            and self._terminal is None
        )
        at = datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
        launch_digest = native._scope(launch).launch_digest
        outcome: dict[str, object]
        if dispatch is None:
            evidence = managed_unmount_gate_closed_evidence(
                stopped.mount_id, drain.digest, launch_digest
            )
            outcome = {
                "phase": "refused",
                "error_code": "HFAPI023",
                "message": UNMOUNT_GATE_CLOSED,
            }
        else:
            evidence, digest = managed_unmount_evidence(
                stopped.mount_id, drain.digest, dispatch.digest
            )
            outcome = {
                "phase": "observed",
                "observation": {
                    "observed_at": at,
                    "status": "unmounted",
                    "evidence_digest": digest,
                },
            }
        receipt = self._terminal = decode_reply(
            encode_reply(
                {
                    "schema_version": 1,
                    "controller_id": message.controller_id,
                    "operation_id": message.operation_id,
                    "owner_id": message.owner_id,
                    "request_digest": message.request_digest,
                    "command": "execute",
                    "observed_at": at,
                    "evidence_json": evidence.decode(),
                    "evidence_digest": hashlib.sha256(evidence).hexdigest(),
                    **outcome,
                }
            )
        )
        terminal = receiver.journal.append_native(
            receipt, expected_sequence=(dispatch or drain).sequence
        )
        predecessor = _load(drain.receipt.evidence_bytes, MAX_EVIDENCE_BYTES)
        raw = encode_stopped_outcome(
            {
                "schema_version": 1,
                "kind": "storage-provider-stopped-outcome",
                "context_digest": received.context.digest,
                "boot_id": received.boot_id,
                "journal_sequence": terminal.sequence,
                "journal_event_digest": terminal.digest,
                "receipt_json": receipt.canonical_bytes.decode(),
                "unmount": {
                    "mount_id": stopped.mount_id,
                    "realization_operation_id": predecessor["realization_operation_id"],
                    "realization_ack_digest": predecessor["realization_ack_digest"],
                    "drain_digest": drain.digest,
                    "dispatch_digest": None if dispatch is None else dispatch.digest,
                    "launch_digest": launch_digest,
                    "helper": {
                        "pid": process.pid,
                        "start_ticks": group._start_ticks,
                        "cgroup": stopped.fence.scope.cgroup,
                    },
                },
            },
            context=received.context,
            message=message,
        )
        record = receiver._current_journal(item, terminal_receipt=receipt)
        if record is None:
            raise ProviderCoordinatorError
        _need(
            _require_unmount_events(
                record, decode_stopped_outcome(raw, context=received.context, message=message)
            )
            == (drain, dispatch)
        )
        with receiver._condition:
            item.native_receipt, item.stopped_outcome = receipt, raw
            receiver._state(
                item, CoordinatorState.AWAITING_SQL, "compound-unmount-acknowledgement-pending"
            )

    def require_stopped(self) -> None:
        """Refresh the exact stopped disposition and lease before durable closure."""
        self._require_owner()
        item = self._drain._mounted._item
        native, stopped, receipt, drain = (
            self._drain._unmount_execution,
            self._absence or self._gate_closed,
            self._terminal,
            self._drain._event,
        )
        if native is None or stopped is None or receipt is None or drain is None:
            raise ProviderCoordinatorError
        dispatch = native._dispatch_event
        _need(
            native._detached
            and native._absent is self._absence
            and native._gate_closed is self._gate_closed
            and (self._absence is not None) == (dispatch is not None)
            and (self._gate_closed is None) == (dispatch is not None)
            and native._fence is stopped.fence
            and native._owner._current is None
            and native._lease is item.lease
            and item.native_receipt == receipt
            and item.stopped_outcome is not None
        )
        stopped.fence.validate()
        if dispatch is None:
            _need(native._observe_gate_closed(stopped.fence, drain, terminal=receipt) == stopped)
        else:
            _need(
                native._observe_absence(stopped.fence, dispatch, drain, terminal=receipt) == stopped
            )

    def retire_manager(self) -> None:
        """Remove a proven absent mount's slot after durable ACK and closed receipts."""
        self.require_stopped()
        held = self._drain._mounted
        receiver, item, reservation = held._receiver, held._item, held._reservation
        _need(
            item.state is CoordinatorState.FINALIZING
            and item.intakes_retired
            and item.stopped_ack_proof is not None
            and not self._manager_retired
        )
        if self._gate_closed is not None:
            return
        adapter = reservation._adapter
        with adapter._lock:
            reservation._require_verified(reservation._handle)
            _need(receiver.archive_manager is adapter)
            del adapter._retained[reservation._handle.unit]
            self._manager_retired = True


def _begin_managed_unmount(
    receiver: ProtectedProviderCoordinator,
    item: _Work,
    received: ReceivedProviderIntake,
    record: JournalRecord,
) -> None:
    program, runtime = receiver._ordinary_unmount_program, receiver._ordinary_runtime
    with receiver._condition:
        _need(
            receiver._active is item
            and receiver._ledger.work.get(item.message.operation_id) is item
            and item.received is received
            and receiver._received_intakes.get(id(received)) is received
            and item.original is None
            and not item.stop_requested
            and item.managed_mount is item.managed_unmount is None
        )
    request, context, listener = (
        item.message.request,
        record.context,
        received._loop._original_listener,
    )
    if request is None or context is None or listener is None:
        raise ProviderCoordinatorError
    _need(
        request.action == "unmount"
        and request.target_id != "default"
        and record.message == item.message == received.message
        and context.context == received.context
        and context.intake_digest == received.intake.digest
        and context.peer_binding == received.peer_binding
    )
    listener.require_registered_execution(received)
    if any(
        event.receipt.message in {_DRAIN_RETAINED, ORDINARY_UNMOUNT_POSSIBLE}
        for event in record.events
    ):
        # A replay has no live claim to the earlier child's gate, lock or stop.
        receiver._state(
            item, CoordinatorState.REQUIRES_RECONCILIATION, "managed-unmount-prior-drain"
        )
        return
    actual = _managed_mount(receiver, item) if runtime is not None and program is not None else None
    if actual is None or runtime is None or program is None:
        receiver._state(
            item, CoordinatorState.REQUIRES_TARGET_DRAIN, "managed-native-unmount-unavailable"
        )
        return
    if not receiver._take_managed_lease(item):
        return
    mounted = _bind_managed_mount(actual, receiver, item)
    drain = _accept_managed_drain(mounted)
    item.managed_unmount = ManagedUnmountOperation(drain)
    helper, _ = runtime
    _start_managed_unmount(
        helper, drain, program, observation_seconds=helper.registered_helper_observation_seconds
    )
    receiver._state(item, CoordinatorState.ORDINARY_UNMOUNT)
