"""Bounded Root provider actor and retained original ownership (INV-026, ADR176/177).

Python3.12/stdlib TCB. This is composition source, not an activated wire profile.
The independently qualified sole SQL controller must supply the exact already
journaled message and complete inventory. No JSON flag qualifies that inventory.
Manager-bearing workflows remain unavailable until their concrete completion
seams exist. Native outcomes never release the original lease or complete SQL.
"""

# These objects compose the same protected Root implementation; no private wire
# exposes the referenced Python objects or accepts substitute authority callbacks.
# ruff: noqa: SLF001

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import threading
from collections import deque
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    ProviderArchiveLease,
    ProviderBootstrapError,
)
from hfcache.storage_provider_cgroup import PayloadCohortFence, ProviderPayloadCgroup, _read
from hfcache.storage_provider_checkpoint_executor import (
    OriginalCheckpointExecution,
    _seal_original_checkpoint,
    _start_original_checkpoint,
)
from hfcache.storage_provider_descriptors import descriptors_known
from hfcache.storage_provider_executor import ProtectedProviderExecutor, ProviderPayloadExecution
from hfcache.storage_provider_failed_realization_stopped import (
    PRELAUNCH_ABORT_OFFER,
    _first_realization,
)
from hfcache.storage_provider_issuer_service import ProtectedNativeIssuerService
from hfcache.storage_provider_journal import ProviderEffectJournal, _process_start
from hfcache.storage_provider_manager import (
    _REASONS,
    ManagerAdapterError,
    SystemManagerMountAdapter,
)
from hfcache.storage_provider_manifest import (
    PortableReleaseRefusedError,
    ProviderPhysicalOwner,
    _canonical,
    physical_inventory,
)
from hfcache.storage_provider_original_checkpoint import (
    encode_original_checkpoint_reply,
    original_checkpoint_observation,
)
from hfcache.storage_provider_owner_registration import (
    ProtectedProviderOwnerListener,
    RegisteredOriginalInspection,
    _RegisteredOwnerLocks,
)
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    MAX_REPLY_BYTES,
    ProviderMessage,
    ProviderNativeReceipt,
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
    portable_request,
)
from hfcache.storage_provider_received_intake import ReceivedProviderIntake
from hfcache.storage_provider_stopped_ack import (
    MAX_STOPPED_ACK_BYTES,
    require_stopped_ack,
    stopped_completion_evidence,
)
from hfcache.storage_provider_stopped_outcome import (
    decode_stopped_outcome,
    encode_stopped_outcome,
    supports_stopped_outcome,
)

if TYPE_CHECKING:
    from collections.abc import Generator
    from contextlib import AbstractContextManager

    from hfcache.storage_provider_failed_realization_actor import FailedRealizationCleanup
    from hfcache.storage_provider_failed_realization_program import (
        ProtectedFailedRealizationCleanupProgram,
    )
    from hfcache.storage_provider_helper_cgroup import HelperCohortFence
    from hfcache.storage_provider_helper_effect_launch import ProtectedOrdinaryMountPreparation
    from hfcache.storage_provider_helper_effect_result import (
        OrdinaryMountReturned,
        OrdinaryMountReturnHeld,
    )
    from hfcache.storage_provider_helper_executor import (
        ProtectedHelperPreparedExecutor,
        _OrdinaryPreparedExecution,
    )
    from hfcache.storage_provider_helper_ordinary_mount_program import (
        ProtectedOrdinaryMountEffectProgram,
    )
    from hfcache.storage_provider_helper_ordinary_unmount_executor import _OrdinaryUnmountExecution
    from hfcache.storage_provider_helper_ordinary_unmount_program import (
        ProtectedOrdinaryUnmountEffectProgram,
    )
    from hfcache.storage_provider_helper_target import ProtectedHelperMountTarget
    from hfcache.storage_provider_initialization_physical import _CapturedRoot
    from hfcache.storage_provider_initialization_program import ProtectedInitializationPrograms
    from hfcache.storage_provider_journal import (
        JournalEvent,
        JournalRecord,
        JournalStoppedAcknowledgement,
    )
    from hfcache.storage_provider_managed_unmount_actor import ManagedUnmountOperation
    from hfcache.storage_provider_manager_ordinary import (
        RetainedManagedMount,
        _NativeOrdinaryMountedObservation,
    )
    from hfcache.storage_provider_original_checkpoint import OriginalCheckpointReply
    from hfcache.storage_provider_registered_initialization import RegisteredInitialization
    from hfcache.storage_provider_stopped_ack import ProviderStoppedAcknowledgement
    from hfcache.storage_provider_stopped_outcome import ProviderStoppedOutcome
    from hfcache.storage_provider_transport import ProtectedProviderPeer, _BrokerLoop
    from hfcache.storage_provider_transport import _Work as TransportWork

MAX_PENDING = 4
MAX_RETAINED = 128
MAX_CONTEXT_BYTES = 8 * 1024 * 1024
_POLL_SECONDS = 0.05
_MAX_CLOSE_SECONDS = 5
_INVENTORY_DOMAIN = b"hfcache-storage-validation-inventory-v1\0"
_RECEIVED_METADATA_BYTES = 64 * 1024
_STOPPED_RECEIPT_BYTES = MAX_REPLY_BYTES + MAX_EVIDENCE_BYTES + MAX_STOPPED_ACK_BYTES


def _report_managed_hold(operation_id: str, phase: str, error: BaseException) -> None:
    """Write one bounded local diagnostic without serializing exception values or frames."""
    # Operation IDs are admitted protocol data. Check the closed spelling again
    # before writing to the system journal. The source line is local release code.
    if len(operation_id) != 32 or any(c not in "0123456789abcdef" for c in operation_id):  # noqa: PLR2004
        return
    modules = {
        "hfcache.storage_provider_bootstrap",
        "hfcache.storage_provider_broker",
        "hfcache.storage_provider_context_manifest",
        "hfcache.storage_provider_executor",
        "hfcache.storage_provider_failed_realization_actor",
        "hfcache.storage_provider_failed_realization_drain",
        "hfcache.storage_provider_helper_effect_launch",
        "hfcache.storage_provider_manifest",
        "hfcache.storage_provider_manager",
        "hfcache.storage_provider_manager_mounted",
        "hfcache.storage_provider_manager_ordinary",
        "hfcache.storage_provider_manager_ordinary_drain",
        "hfcache.storage_provider_managed_unmount_actor",
        "hfcache.storage_provider_owner_registration",
        "hfcache.storage_provider_received_intake",
    }
    reason = (
        error.reason
        if type(error) is ManagerAdapterError and error.reason in _REASONS
        else "unverified"
    )
    trace = error.__traceback__
    source, line = "coordinator", 0
    while trace is not None:
        module = trace.tb_frame.f_globals.get("__name__")
        if (
            isinstance(module, str)
            and module in modules
            and trace.tb_frame.f_code.co_name != "_need"
        ):
            source, line = module.removeprefix("hfcache.storage_provider_"), trace.tb_lineno
        trace = trace.tb_next
    # A failed journal write leaves the original hold intact.
    with suppress(OSError, ValueError):
        sys.stderr.write(
            f"Native managed {phase} held operation={operation_id} "
            f"reason={reason} source={source} line={line}\n"
        )


class ProviderCoordinatorError(ValueError):
    """Fixed nonsecret Root composition refusal; never a stopped capability."""


def _need(value: object) -> None:
    if not value:
        raise ProviderCoordinatorError


def _control_reply(
    message: ProviderMessage, *, phase: str, observed_at: str, evidence: bytes | None = None
) -> ProviderNativeReceipt:
    return decode_reply(
        encode_reply(
            {
                "schema_version": 1,
                "controller_id": message.controller_id,
                "operation_id": message.operation_id,
                "owner_id": message.owner_id,
                "request_digest": message.request_digest,
                "command": message.command,
                "phase": phase,
                "observed_at": observed_at,
                "evidence_json": None if evidence is None else evidence.decode(),
                "evidence_digest": None
                if evidence is None
                else hashlib.sha256(evidence).hexdigest(),
            }
        )
    )


class CoordinatorState(StrEnum):
    ADMITTING = "admitting-context-pair"
    REQUIRES_CONTEXT = "requires-qualified-sql-context-issuer"
    QUEUED = "queued"
    CHECKING = "checking-journal"
    WAITING_LOCK = "waiting-original-archive-lock"
    EXECUTING = "executing-payload"
    ORDINARY_EFFECT = "executing-ordinary-mount"
    AWAITING_ABORT = "awaiting-registered-prelaunch-abort"
    ABORTING_VALIDATION = "aborting-before-validation"
    FAILED_REALIZATION_CLEANUP = "recovering-captured-first-realization"
    ORDINARY_UNMOUNT = "executing-ordinary-unmount"
    INITIALIZING = "executing-registered-initialization"
    REQUIRES_MANAGER = "requires-mounted-manager-quiescence"
    REQUIRES_TARGET_DRAIN = "requires-qualified-target-drain"
    REQUIRES_RECONCILIATION = "requires-journal-owner-reconciliation"
    AWAITING_SQL = "awaiting-compound-sql-custody"
    FINALIZING = "finalizing-stopped-work"
    COMPLETED = "completed-stopped-work"
    STOP_BEFORE_EXECUTION = "stop-requested-before-execution"
    UNCERTAIN = "uncertain-owned-work"


@dataclass(frozen=True, slots=True)
class ProviderWorkflow:
    """Required ordering data only; a step name grants no effect authority."""

    action: str
    steps: tuple[str, ...]
    missing_seam: str | None


def provider_workflow(message: ProviderMessage) -> ProviderWorkflow:
    message = decode_request(encode_request(message))
    request = message.request
    _need(message.command == "execute" and request is not None)
    if request is None:
        raise ProviderCoordinatorError
    if request.target_id == "default":
        _need(request.action in {"validate", "realize"})
        return ProviderWorkflow(
            request.action, ("adopted-validation", "compound-sql-custody"), None
        )
    if request.action == "validate":
        steps = ("archive-manager-quiescent", "validation", "compound-sql-custody")
    elif request.action == "realize":
        steps = (
            "archive-realization",
            "archive-manager-quiescent",
            "validation",
            "compound-sql-custody",
        )
    elif request.action == "initialize":
        steps = (
            "control-realization",
            "control-manager-quiescent",
            "initialize-parent",
            "creator-fenced",
            "control-release",
            "control-manager-drained",
            "archive-realization",
            "archive-manager-quiescent",
            "initialize-archive",
            "initializer-fenced",
            "initialize-validate",
            "compound-sql-custody",
        )
    else:
        _need(request.action == "unmount")
        return ProviderWorkflow(
            request.action,
            (
                "qualified-target-drain",
                "payloads-fenced",
                "archive-stop",
                "archive-manager-drained",
                "compound-sql-custody",
            ),
            "qualified-target-drain-and-compound-manager-custody",
        )
    return ProviderWorkflow(request.action, steps, "mounted-manager-quiescence")


@dataclass(frozen=True, slots=True)
class CoordinatorSnapshot:
    """Bounded observation only; serialized state never releases custody."""

    operation_id: str
    owner_id: str
    request_digest: str
    inventory_digest: str | None
    workflow: ProviderWorkflow
    state: CoordinatorState
    revision: int
    stop_requested: bool
    native_receipt: ProviderNativeReceipt | None
    reason: str | None
    context_digest: str | None = None


@dataclass(frozen=True, slots=True)
class CoordinatorLifecycle:
    """Actual thread/lane observations, never process or manager stopped proof."""

    actor_started: bool
    actor_alive: bool
    accepting: bool
    closing: bool
    closed: bool
    pending: int
    retained: int
    active_operation_id: str | None


@dataclass(slots=True)
class _Work:
    message: ProviderMessage
    inventory: tuple[ProviderPhysicalOwner, ...]
    inventory_digest: str | None
    charge: int
    workflow: ProviderWorkflow
    state: CoordinatorState = CoordinatorState.QUEUED
    revision: int = 1
    stop_requested: bool = False
    stop_dispatched: bool = False
    native_receipt: ProviderNativeReceipt | None = None
    reason: str | None = None
    lease_context: AbstractContextManager[ProviderArchiveLease] | None = None
    lease: ProviderArchiveLease | None = None
    execution: ProviderPayloadExecution | None = None
    cohort: PayloadCohortFence | None = None
    received: ReceivedProviderIntake | None = None
    aliases: list[ReceivedProviderIntake] = field(default_factory=list)
    intake_digest: str | None = None
    context_digest: str | None = None
    peer_binding: bytes | None = None
    selected_epoch: bytes | None = None
    original: RegisteredOriginalInspection | None = None
    original_execution: OriginalCheckpointExecution | None = None
    original_reply: OriginalCheckpointReply | None = None
    stopped_outcome: bytes | None = None
    stopped_ack: ProviderStoppedAcknowledgement | None = None
    stopped_ack_proof: JournalStoppedAcknowledgement | None = None
    intakes_retiring: bool = False
    intakes_retired: bool = False
    lease_close_attempted: bool = False
    completed_peer: ProtectedProviderPeer | None = None
    qualification: QualifiedProviderExecutionContext | None = None
    ordinary_mount: ProtectedOrdinaryMountPreparation | None = None
    ordinary_target: ProtectedHelperMountTarget | None = None
    ordinary_result: OrdinaryMountReturned | OrdinaryMountReturnHeld | None = None
    ordinary_helper_fence: HelperCohortFence | None = None
    ordinary_resource_close_attempted: bool = False
    managed_mount: RetainedManagedMount | None = None
    managed_unmount: ManagedUnmountOperation | None = None
    failed_realization: FailedRealizationCleanup | None = None
    prelaunch_event: JournalEvent | None = None
    initialization: RegisteredInitialization | None = None

    def snapshot(self) -> CoordinatorSnapshot:
        return CoordinatorSnapshot(
            self.message.operation_id,
            self.message.owner_id,
            self.message.request_digest,
            self.inventory_digest,
            self.workflow,
            self.state,
            self.revision,
            self.stop_requested,
            self.native_receipt,
            self.reason,
            self.context_digest,
        )


class _WorkLedger:
    """Finite immutable-context ledger and queue; no filesystem or authority."""

    def __init__(self) -> None:
        self.work: dict[str, _Work] = {}
        self.pending: deque[_Work] = deque()
        self.bytes = 0

    def retained_count(self) -> int:
        return sum(
            max(1, len(item.aliases) + int(item.original is not None))
            for item in self.work.values()
        )

    def submit(
        self, message: ProviderMessage, inventory: tuple[ProviderPhysicalOwner, ...]
    ) -> _Work:
        message = decode_request(encode_request(message))
        workflow = provider_workflow(message)
        raw = _canonical(physical_inventory(inventory))
        digest = hashlib.sha256(_INVENTORY_DOMAIN + raw).hexdigest()
        existing = self.work.get(message.operation_id)
        if existing is not None:
            _need(
                existing.received is None
                and existing.message == message
                and existing.inventory_digest == digest
            )
            return existing
        charge = len(message.canonical_bytes) + len(raw)
        _need(len(self.pending) < MAX_PENDING and self.retained_count() < MAX_RETAINED)
        _need(self.bytes + charge <= MAX_CONTEXT_BYTES)
        item = _Work(message, inventory, digest, charge, workflow)
        self.work[message.operation_id] = item
        self.pending.append(item)
        self.bytes += charge
        return item

    def retain_received(self, received: ReceivedProviderIntake) -> tuple[_Work, bool, bool]:
        _need(type(received) is ReceivedProviderIntake)
        received.require_known()
        intake = received.intake
        message = decode_request(encode_request(intake.message))
        owners = tuple(
            ProviderPhysicalOwner(
                row.target_id,
                row.archive_id,
                row.identity[0],
                row.identity[1],
                int(row.identity[2]),
            )
            for row in intake.context.owners
            if row.identity is not None
        )
        raw = _canonical(physical_inventory(owners))
        _need(raw == intake.context.inventory_bytes)
        charge = (
            len(intake.canonical_bytes)
            + len(message.canonical_bytes)
            + len(intake.context.canonical_bytes)
            + len(raw)
            + len(received.peer_binding)
            + _RECEIVED_METADATA_BYTES
        )
        if supports_stopped_outcome(message):
            charge += _STOPPED_RECEIPT_BYTES
        existing = self.work.get(message.operation_id)
        if existing is not None and existing.original is not None and existing.received is None:
            _need(existing.state == CoordinatorState.AWAITING_SQL and not existing.stop_requested)
            _require_original_context(existing, received)
            _need(self.retained_count() < MAX_RETAINED and self.bytes + charge <= MAX_CONTEXT_BYTES)
            existing.received, existing.aliases = received, [received]
            existing.inventory, existing.inventory_digest = owners, intake.context.inventory_digest
            existing.intake_digest, existing.context_digest = intake.digest, intake.context.digest
            existing.peer_binding, existing.selected_epoch = (
                received.peer_binding,
                received.selected_epoch,
            )
            existing.state, existing.revision = CoordinatorState.ADMITTING, existing.revision + 1
            existing.charge += charge
            self.bytes += charge
            return existing, True, False
        if existing is not None:
            _need(existing.received is not None and existing.message == message)
            _need(existing.stopped_ack is None)
            _need(
                (
                    existing.intake_digest,
                    existing.context_digest,
                    existing.peer_binding,
                    existing.selected_epoch,
                )
                == (
                    intake.digest,
                    intake.context.digest,
                    received.peer_binding,
                    received.selected_epoch,
                )
            )
            if any(owner is received for owner in existing.aliases):
                return existing, False, False
        retained = self.retained_count()
        _need(retained < MAX_RETAINED and self.bytes + charge <= MAX_CONTEXT_BYTES)
        if existing is not None:
            existing.aliases.append(received)  # Strong actual identity, never replacement.
            existing.charge += charge
            self.bytes += charge
            return existing, True, False
        admitting = sum(item.state == CoordinatorState.ADMITTING for item in self.work.values())
        _need(len(self.pending) + admitting < MAX_PENDING and len(self.work) < MAX_RETAINED)
        item = _Work(
            message,
            owners,
            intake.context.inventory_digest,
            charge,
            provider_workflow(message),
            state=CoordinatorState.ADMITTING,
            received=received,
            aliases=[received],
            intake_digest=intake.digest,
            context_digest=intake.context.digest,
            peer_binding=received.peer_binding,
            selected_epoch=received.selected_epoch,
        )
        self.work[message.operation_id] = item
        self.bytes += charge
        return item, True, True

    def retain_original(self, original: RegisteredOriginalInspection) -> _Work:
        original.require_known()
        packet = original.packet
        message = packet.message
        existing = self.work.get(message.operation_id)
        if existing is not None:
            _need(existing.original is original)
            return existing
        charge = (
            len(packet.canonical_bytes) + len(message.canonical_bytes) + _RECEIVED_METADATA_BYTES
        )
        admitting = sum(item.state == CoordinatorState.ADMITTING for item in self.work.values())
        retained = self.retained_count()
        _need(len(self.pending) + admitting < MAX_PENDING and retained < MAX_RETAINED)
        _need(self.bytes + charge <= MAX_CONTEXT_BYTES)
        workflow = ProviderWorkflow(
            "validate", ("adopted-original-checkpoint", "compound-sql-custody"), None
        )
        item = _Work(message, (), None, charge, workflow, original=original)
        self.work[message.operation_id] = item
        self.pending.append(item)
        self.bytes += charge
        return item


def _require_original_context(item: _Work, received: ReceivedProviderIntake) -> None:
    inspection, proof = item.original, item.original_reply
    _need(inspection is not None and proof is not None)
    if inspection is None or proof is None:
        raise ProviderCoordinatorError
    facts = proof.facts
    _need(received.message == facts.message == inspection.packet.message == item.message)
    _need(received.peer == inspection._peer.expected and received.boot_id == facts.boot_id)
    _need(received.context.scope == facts.scope == inspection.registration.scope)
    (original,) = (owner for owner in received.context.owners if owner.original)
    _need(original.target_id == "default" and original.archive_id == facts.archive_id)
    _need(
        original.identity == (facts.endpoint, facts.filesystem_id, facts.root_inode, facts.digest)
    )


class QualifiedProviderExecutionContext:
    """Actual admitted continuation in the same selected coordinator and lease."""

    def __init__(
        self, receiver: ProtectedProviderCoordinator, item: _Work, *, _key: object
    ) -> None:
        _need(type(receiver) is ProtectedProviderCoordinator and _key is receiver._context_key)
        _need(threading.get_ident() == receiver._actor_identity)
        self._receiver, self._item, self._key, self._pid = receiver, item, _key, os.getpid()
        self._lease = item.lease
        self._execution = item.original_execution
        self._received = item.received
        self._inspection = item.original
        self._proof = item.original_reply
        self._ordinary = item.ordinary_mount
        self._helper_fence = item.ordinary_helper_fence
        self._managed = item.managed_mount
        self._prelaunch_failed = False

    @property
    def intake(self) -> ReceivedProviderIntake:
        if self._received is None:
            raise ProviderCoordinatorError
        return self._received

    def validate(self) -> None:
        self._validate_binding(require_unstopped=True)

    def _validate_binding(self, *, require_unstopped: bool) -> None:
        receiver, item = self._receiver, self._item
        _need(os.getpid() == self._pid == receiver._pid and self._key is receiver._context_key)
        receiver._known_metadata()
        with receiver._condition:
            _need(receiver._active is item and item.qualification is self)
            _need(not require_unstopped or not item.stop_requested)
            _need(receiver._ledger.work.get(item.message.operation_id) is item)
            _need(item.lease is self._lease and item.original_execution is self._execution)
            _need(item.original is self._inspection and item.original_reply is self._proof)
            _need(
                item.received is self.intake
                and receiver._received_intakes.get(id(self.intake)) is self.intake
            )
        self.intake._require_transferred()
        self.intake.validate()
        if item.initialization is not None:
            with item.initialization.phase_inputs(self):
                return
        if self._ordinary is not None:
            with self._ordinary_guard():
                return
        if self._managed is not None:
            with self._managed_guard():
                return
        if self._inspection is None:
            self._validate_registered_original()
            return
        _require_original_context(item, self.intake)
        lease, execution = self._lease, self._execution
        if lease is None or execution is None:
            raise ProviderCoordinatorError
        lease.validate()
        _need(execution._proof_for_context(self) == self._proof)

    def _validate_registered_original(self) -> None:
        """Validate the registered issuer, the original anchor and the current lease."""
        received, receiver, item = self.intake, self._receiver, self._item
        request, listener, lease = (
            item.message.request,
            received._loop._original_listener,
            self._lease,
        )
        if request is None or listener is None or lease is None:
            raise ProviderCoordinatorError
        _need(type(listener) is ProtectedProviderOwnerListener)
        _need(request.action == "validate" and request.target_id == "default")
        _need(self._execution is self._proof is None)
        _need(item.ordinary_mount is item.managed_mount is item.managed_unmount is None)
        _need(item.failed_realization is None and item.ordinary_helper_fence is None)
        _need(received._receiver is receiver and received.message == item.message)
        _need(type(lease) is ProviderArchiveLease and lease._bootstrap is receiver.bootstrap)
        _need(lease._custody is not None)
        listener.require_registered_execution(received)
        approved = receiver.bootstrap.authorize(received.message)
        _need(
            approved.mountpoint
            == request.original_root
            == receiver.bootstrap.settings.scope.original_root
        )
        (original,) = (owner for owner in received.context.owners if owner.original)
        _need(original.identity is not None)
        _need(original.target_id == request.target_id and original.archive_id == request.archive_id)
        _need(
            original.spec_version == request.spec_version
            and original.spec_digest == request.spec_digest
        )
        lease.validate()

    @contextmanager
    def _ordinary_guard(self) -> Generator[_NativeOrdinaryMountedObservation]:
        from hfcache.storage_provider_helper_cgroup import HelperCohortFence  # noqa: PLC0415
        from hfcache.storage_provider_helper_executor import (  # noqa: PLC0415
            _OrdinaryPreparedExecution,
        )

        item, preparation, fence = self._item, self._ordinary, self._helper_fence
        if preparation is None or fence is None:
            raise ProviderCoordinatorError
        preparation._owner()
        request = item.message.request
        _need(
            request is not None and request.action == "realize" and request.target_id != "default"
        )
        _need(item.original is item.original_execution is item.original_reply is None)
        _need(item.ordinary_mount is preparation and item.ordinary_helper_fence is fence)
        execution, reservation = preparation._execution, preparation._manager_reservation
        if type(execution) is not _OrdinaryPreparedExecution or reservation is None:
            raise ProviderCoordinatorError
        group = preparation._group
        _need(
            type(fence) is HelperCohortFence
            and execution._fence is fence
            and execution._detached
            and group._fenced
            and group._removed
            and fence._token is group._token
            and preparation._lease is execution._lease is self._lease
        )
        with fence.commit_guard(), reservation._mounted_guard(execution) as native:
            _need(execution._mounted_retirement is native and execution._result_eof)
            yield native

    @contextmanager
    def _managed_guard(
        self,
    ) -> Generator[
        tuple[_NativeOrdinaryMountedObservation | _CapturedRoot, JournalStoppedAcknowledgement]
    ]:
        held, item = self._managed, self._item
        _need(item.original is item.original_execution is item.original_reply is None)
        if held is None:
            raise ProviderCoordinatorError
        payload = item.execution
        terminal = (
            payload._receipt
            if payload is not None and payload._detached and payload._fence is not None
            else None
        )
        with held._guard(terminal=terminal) as witnessed:
            yield witnessed

    def _check_portable_release(self, group: ProviderPayloadCgroup) -> None:
        """Recheck the exact sealed portable approval at the final unspent grant."""
        request = self._item.message.request
        if request is None or not portable_request(request):
            return
        execution = self._item.execution
        if execution is None or execution._group is not group or execution._released:
            raise ProviderCoordinatorError
        manifest = execution._prepared_inputs
        if manifest is None or manifest is not execution._manifest or manifest._portable is None:
            raise PortableReleaseRefusedError
        _need(manifest.message == self._item.message and manifest._lease is self._lease)
        try:
            manifest._portable.require_portable_inventory(self.intake.context)
        except (OSError, ValueError):
            raise PortableReleaseRefusedError from None

    def _commit_application_gate(self, group: ProviderPayloadCgroup) -> None:
        """Choose between stop and possible release without metadata I/O."""
        receiver, item = self._receiver, self._item
        _need(os.getpid() == self._pid == receiver._pid and self._key is receiver._context_key)
        _need(threading.get_ident() == receiver._actor_identity)
        _need(type(group) is ProviderPayloadCgroup)
        with receiver._condition:
            execution = item.execution
            _need(
                receiver._active is item and item.qualification is self and not item.stop_requested
            )
            _need(
                execution is not None
                and receiver.executor._current is execution
                and item.state == CoordinatorState.EXECUTING
                and item.lease is self._lease
                and execution._lease is self._lease
                and execution._group is group
                and group._lease is self._lease
                and execution._prepared_inputs is not None
                and execution._prepared_inputs is execution._manifest
                and execution._readiness == b"R"
                and execution._failure is None
                and execution._fence is None
                and not execution._released
                and not group._gate_released
            )
            if execution is None:
                raise ProviderCoordinatorError
            # A stop after this point requires a real fence, even if the
            # byte write or descriptor close reports an ambiguous result.
            execution._released = group._gate_released = True


class ProtectedProviderCoordinator:
    """One non-daemon actor retains actual storage ownership across observations.

    Root-only composition uses submit_journaled. The selected transport uses
    submit_received to retain the actual intake, verify the stopped SQL ACK,
    and finalize custody through its independently qualified runtime.
    """

    def __init__(  # noqa: PLR0913 - optional installed ordinary source and executor owners
        self,
        bootstrap: ProtectedProviderBootstrap,
        *,
        journal: ProviderEffectJournal,
        executor: ProtectedProviderExecutor,
        archive_manager: SystemManagerMountAdapter,
        control_manager: SystemManagerMountAdapter,
        ordinary: tuple[ProtectedHelperPreparedExecutor, ProtectedOrdinaryMountEffectProgram]
        | None = None,
        ordinary_unmount: ProtectedOrdinaryUnmountEffectProgram | None = None,
        failed_realization_cleanup: ProtectedFailedRealizationCleanupProgram | None = None,
    ) -> None:
        _need(os.getresuid() == (0, 0, 0) and type(bootstrap) is ProtectedProviderBootstrap)
        _need(type(journal) is ProviderEffectJournal and journal.binds_bootstrap(bootstrap))
        _need(type(executor) is ProtectedProviderExecutor and executor.bootstrap is bootstrap)
        _need(executor.store.journal is journal)
        for adapter, purpose in (
            (archive_manager, "archive"),
            (control_manager, "initialize-control"),
        ):
            _need(type(adapter) is SystemManagerMountAdapter and adapter._bootstrap is bootstrap)
            _need(adapter._scope.purpose == purpose)
        _need(executor._current is None)
        if ordinary is not None:
            self._require_ordinary_runtime(bootstrap, executor, ordinary)
        if ordinary_unmount is not None:
            from hfcache.storage_provider_helper_ordinary_unmount_program import (  # noqa: PLC0415
                ProtectedOrdinaryUnmountEffectProgram,
            )

            _need(
                ordinary is not None
                and type(ordinary_unmount) is ProtectedOrdinaryUnmountEffectProgram
                and ordinary_unmount.bootstrap is bootstrap
            )
            ordinary_unmount.validate()
        if failed_realization_cleanup is not None:
            from hfcache.storage_provider_failed_realization_program import (  # noqa: PLC0415
                ProtectedFailedRealizationCleanupProgram,
            )

            _need(
                ordinary is not None
                and type(failed_realization_cleanup) is ProtectedFailedRealizationCleanupProgram
            )
            _need(failed_realization_cleanup.bootstrap is bootstrap)
            failed_realization_cleanup.validate()
        self._initialization_programs: ProtectedInitializationPrograms | None = None
        self._initialization_listener: ProtectedProviderOwnerListener | None = None
        self._initialization_group: str | None = None
        self._failed_realization_program = failed_realization_cleanup
        bootstrap.validate()
        self.bootstrap, self.journal, self.executor = bootstrap, journal, executor
        self.archive_manager, self.control_manager = archive_manager, control_manager
        self._ordinary_runtime = ordinary
        self._ordinary_unmount_program = ordinary_unmount
        self._pid, self._condition = os.getpid(), threading.Condition(threading.RLock())
        self._ledger = _WorkLedger()
        self._received_key = object()
        self._context_key = object()
        self._received_intakes: dict[int, ReceivedProviderIntake] = {}
        self._active: _Work | None = None
        self._thread: threading.Thread | None = None
        self._start_refused = False
        self._actor_identity: int | None = None
        self._accepting, self._closing, self._closed = True, False, False

    @staticmethod
    def _require_ordinary_runtime(
        bootstrap: ProtectedProviderBootstrap,
        executor: ProtectedProviderExecutor,
        ordinary: tuple[ProtectedHelperPreparedExecutor, ProtectedOrdinaryMountEffectProgram],
    ) -> None:
        from hfcache.storage_provider_helper_executor import (  # noqa: PLC0415
            ProtectedHelperPreparedExecutor,
        )
        from hfcache.storage_provider_helper_ordinary_mount_program import (  # noqa: PLC0415
            ProtectedOrdinaryMountEffectProgram,
        )

        _need(type(ordinary) is tuple and len(ordinary) == 2)  # noqa: PLR2004 - fixed pair.
        helper, program = ordinary
        _need(type(helper) is ProtectedHelperPreparedExecutor)
        _need(type(program) is ProtectedOrdinaryMountEffectProgram)
        _need(helper.bootstrap is program.bootstrap is bootstrap)
        _need(helper.parent is executor.parent and helper.producer.store is executor.store)
        _need(helper._current is None and not helper._closed)
        program.validate()

    def _enroll_initialization(
        self,
        programs: ProtectedInitializationPrograms,
        listener: ProtectedProviderOwnerListener,
        *,
        installed: bool,
    ) -> None:
        from hfcache.storage_provider_initialization_program import (  # noqa: PLC0415 - optional role
            ProtectedInitializationPrograms,
        )
        from hfcache.storage_provider_native_fixture_runtime import _scope  # noqa: PLC0415

        self._owner()
        _need(type(listener) is ProtectedProviderOwnerListener)
        _need(
            type(programs) is ProtectedInitializationPrograms
            and programs.bootstrap is self.bootstrap
        )
        # This scope rechecks the protected captured issuer service, root-owned
        # release, actual two lock paths, fixed candidate group and disjoint state.
        unit, artifact = _scope(self.bootstrap, listener, installed=installed)
        _need(artifact is programs.artifact and self.bootstrap.supports_registered_initialization())
        programs.validate()
        with self._condition:
            _need(self._thread is None and not self._ledger.work and not self._closed)
            _need(
                self._initialization_programs
                is self._initialization_listener
                is self._initialization_group
                is None
            )
            self._initialization_group = "/system.slice/" + unit
            self._initialization_listener = listener
            self._initialization_programs = programs
            self._initialization_kernel_group()

    def _initialization_kernel_group(self) -> str:
        self._owner()
        group, listener, programs = (
            self._initialization_group,
            self._initialization_listener,
            self._initialization_programs,
        )
        if group is None or listener is None or programs is None:
            raise ProviderCoordinatorError
        issuer = listener._issuer
        if type(issuer) is not ProtectedNativeIssuerService:
            raise ProviderCoordinatorError
        _need(issuer._artifact is programs.artifact and programs.bootstrap is self.bootstrap)
        parent = self.executor.parent
        _need(parent.bootstrap is self.bootstrap and parent.path == Path("/sys/fs/cgroup" + group))
        parent.validate()
        _need(_read(Path("/proc/self/cgroup")).strip() == ("0::" + group).encode())
        return group

    def ordinary_initialization_ready(self) -> bool:
        programs = self._initialization_programs
        if programs is None:
            return False
        try:
            self._require_initialization_graph(programs)
        except (OSError, ValueError):
            return False
        return True

    def _require_initialization_graph(self, programs: ProtectedInitializationPrograms) -> None:
        from hfcache.storage_provider_initialization_mounts import (  # noqa: PLC0415 - optional registered phase
            RegisteredInitializationMounts,
        )
        from hfcache.storage_provider_initialization_program import (  # noqa: PLC0415 - installed role
            ProtectedInitializationPrograms,
        )

        _need(
            type(programs) is ProtectedInitializationPrograms
            and programs is self._initialization_programs
        )
        _need(programs.bootstrap is self.bootstrap)
        self._initialization_kernel_group()
        listener = self._initialization_listener
        if listener is None:
            raise ProviderCoordinatorError
        with listener._mutex:
            registration = listener._registration
            _need(not listener._closed)
        if type(registration) is not _RegisteredOwnerLocks:
            raise ProviderCoordinatorError
        _need(
            registration.registration == listener._packet
            and registration._peer.expected == listener._peer
        )
        _need(listener._epoch == self.bootstrap.admission_epoch())
        registration.validate()
        unmount, failed = self._ordinary_unmount_program, self._failed_realization_program
        if self._ordinary_runtime is None or unmount is None or failed is None:
            raise ProviderCoordinatorError
        # The v18 selected database can durably certify the existing-child refusal,
        # so its next frozen inventory can distinguish this target from an unknown effect.
        _need(self.bootstrap.supports_registered_initialization())
        unmount.validate()
        failed.validate()
        self._known_metadata()
        self.bootstrap.validate()
        programs.validate()
        RegisteredInitializationMounts.require_ready(self, programs)
        with listener._mutex:
            _need(not listener._closed and listener._registration is registration)

    def _owner(self) -> None:
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))

    def _known_metadata(self) -> None:
        """Pure custody gates precede any selected/bootstrap/journal file work."""
        self._owner()
        descriptors_known()
        self.journal.require_known()
        with self._condition:
            for received in self._received_intakes.values():
                received.require_known()
            for item in self._ledger.work.values():
                if item.original is not None:
                    item.original.require_known()

    def start(self) -> None:
        self._known_metadata()
        self.bootstrap.validate()
        with self._condition:
            _need(not self._closed and not self._closing and self._thread is None)
            thread = threading.Thread(target=self._run, name="hfcache-provider-owner", daemon=False)
            self._thread = thread
            try:
                thread.start()
            except RuntimeError:
                # Thread.start's native refusal does not discard its handle.
                # An interrupted startup is a different, unresolved condition.
                self._start_refused, self._accepting = True, False
                raise
            except BaseException:
                self._accepting = False
                raise

    def submit_journaled(
        self,
        message: ProviderMessage,
        *,
        inventory: tuple[ProviderPhysicalOwner, ...],
    ) -> CoordinatorSnapshot:
        """Freeze explicit complete caller context; no target or local-file I/O here."""
        self._owner()
        with self._condition:
            _need(self._accepting and not self._closing and not self._closed)
            result = self._ledger.submit(message, inventory).snapshot()
            self._condition.notify_all()
            return result

    def submit_received(self, received: ReceivedProviderIntake) -> CoordinatorSnapshot:
        """Retain exact received custody and reserve the queue before paired publication."""
        self._owner()
        _need(type(received) is ReceivedProviderIntake and received.bootstrap is self.bootstrap)
        self._known_metadata()
        received.require_known()
        received.validate()
        with self._condition:
            _need(self._accepting and not self._closing and not self._closed)
            item, new_owner, new_work = self._ledger.retain_received(received)
            if not new_owner:
                return item.snapshot()
            self._received_intakes[id(received)] = received
        # Protected metadata/publication is outside the short observation lock.
        try:
            received._claim(self, _key=self._received_key)
            self.journal.admit_received(received, coordinator=self)
        except BaseException:  # noqa: BLE001 - retain reception and partial pair ownership
            self._state(
                item,
                CoordinatorState.REQUIRES_RECONCILIATION,
                "context-pair-or-received-owner-unresolved",
            )
            raise ProviderCoordinatorError from None
        with self._condition:
            if new_work or (item.original is not None and item.state == CoordinatorState.ADMITTING):
                item.state = CoordinatorState.QUEUED
                item.revision += 1
                if new_work:
                    self._ledger.pending.append(item)
            self._condition.notify_all()
            return item.snapshot()

    def snapshot(self, operation_id: str) -> CoordinatorSnapshot:
        self._owner()
        with self._condition:
            _need(operation_id in self._ledger.work)
            return self._ledger.work[operation_id].snapshot()

    def submit_original_inspection(
        self, inspection: RegisteredOriginalInspection
    ) -> ProviderNativeReceipt:
        """Claim actual transport ownership in the existing single actor lane."""
        self._known_metadata()
        _need(type(inspection) is RegisteredOriginalInspection)
        inspection.require_known()
        _need(inspection._listener._bootstrap is self.bootstrap)
        with self._condition:
            _need(self._accepting and not self._closing and not self._closed)
            item = self._ledger.retain_original(inspection)
            proof = item.original_reply
            self._condition.notify_all()
        message = item.message
        evidence = None if proof is None else encode_original_checkpoint_reply(proof)
        return decode_reply(
            encode_reply(
                {
                    "schema_version": 1,
                    "controller_id": message.controller_id,
                    "operation_id": message.operation_id,
                    "owner_id": message.owner_id,
                    "request_digest": message.request_digest,
                    "command": message.command,
                    "phase": "accepted" if evidence is None else "observed",
                    "observed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                    "evidence_json": None if evidence is None else evidence.decode(),
                    "evidence_digest": None
                    if evidence is None
                    else hashlib.sha256(evidence).hexdigest(),
                }
            )
        )

    def _require_control_work(
        self, loop: _BrokerLoop, work: TransportWork, *, _key: object, command: str = "observe"
    ) -> None:
        from hfcache.storage_provider_transport import _BrokerLoop  # noqa: PLC0415

        self._known_metadata()
        _need(
            type(loop) is _BrokerLoop and loop.receiver is self and loop.bootstrap is self.bootstrap
        )
        _need(loop._active_work is work and loop._receipt_key is _key)
        _need(work.message.command == command)
        work.peer.validate()

    def _prelaunch_control(
        self, loop: _BrokerLoop, work: TransportWork, *, _key: object
    ) -> ProviderNativeReceipt | None:
        """Offer and accept withdrawal only on the original authenticated intake."""
        message = work.message
        with self._condition:
            item = self._ledger.work.get(message.operation_id)
            if item is None or item.state != CoordinatorState.AWAITING_ABORT:
                return None
        _need(message.command in {"observe", "drain"})
        self._require_control_work(loop, work, _key=_key, command=message.command)
        with self._condition:
            received = item.received
            _need(item is self._active and item.state == CoordinatorState.AWAITING_ABORT)
            _need(
                received is not None
                and received._loop is loop
                and received.peer == work.peer.expected
            )
            _need(
                (message.controller_id, message.owner_id, message.request_digest)
                == (item.message.controller_id, item.message.owner_id, item.message.request_digest)
            )
            if message.command == "drain":
                self._state(item, CoordinatorState.ABORTING_VALIDATION)
                self._condition.notify_all()
        return _control_reply(
            message,
            phase="accepted" if message.command == "drain" else "running",
            observed_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            evidence=PRELAUNCH_ABORT_OFFER,
        )

    def _require_open_receipt_admission(
        self, loop: _BrokerLoop, work: TransportWork, *, _key: object
    ) -> None:
        """Prevent new receipt aliases once the serial wire actor has accepted an ACK."""
        _need(loop.receiver is self and loop.bootstrap is self.bootstrap)
        _need(loop._active_work is work and loop._receipt_key is _key)
        _need(threading.current_thread() is loop._actor)
        _need(work.intake is not None or work.checkpoint is not None)
        with self._condition:
            item = self._ledger.work.get(work.message.operation_id)
            _need(item is None or item.stopped_ack is None)

    def _stopped_observation(
        self, loop: _BrokerLoop, work: TransportWork, *, _key: object
    ) -> ProviderNativeReceipt | None:
        """Return prepared evidence to the same actual registered transport peer."""
        self._require_control_work(loop, work, _key=_key)
        message = work.message
        with self._condition:
            item = self._ledger.work.get(message.operation_id)
            if item is None or (
                item is not self._active and item.state != CoordinatorState.COMPLETED
            ):
                return None
            raw, received = item.stopped_outcome, item.received
            if raw is None:
                return None
            _need(
                item.state
                in {
                    CoordinatorState.AWAITING_SQL,
                    CoordinatorState.FINALIZING,
                    CoordinatorState.COMPLETED,
                }
            )
            if item.native_receipt is None:
                raise ProviderCoordinatorError
            _need(
                (message.controller_id, message.owner_id, message.request_digest)
                == (item.message.controller_id, item.message.owner_id, item.message.request_digest)
            )
            peer = item.completed_peer if received is None else received.peer
            _need(peer == work.peer.expected)
            _need(item.intakes_retired or self._received_intakes.get(id(received)) is received)
            observed_at = item.native_receipt.observed_at
        return _control_reply(message, phase="observed", observed_at=observed_at, evidence=raw)

    def _original_observation(
        self, loop: _BrokerLoop, work: TransportWork, *, _key: object
    ) -> ProviderNativeReceipt | None:
        """Observe only the existing exact inspection, without accepting an intake."""
        self._require_control_work(loop, work, _key=_key)
        with self._condition:
            item = self._ledger.work.get(work.message.operation_id)
            if item is None or item.received is not None or item.original is None:
                return None
            inspection = item.original
            _need(original_checkpoint_observation(item.message) == work.message)
            _need(inspection._peer.expected == work.peer.expected)
        inspection.require_known()
        with self._condition:
            _need(item.original is inspection and item.received is None)
            proof = item.original_reply
        raw = None if proof is None else encode_original_checkpoint_reply(proof)
        return _control_reply(
            work.message,
            phase="running" if raw is None else "observed",
            observed_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            evidence=raw,
        )

    @staticmethod
    def _decode_active_stopped(
        item: _Work, received: ReceivedProviderIntake, raw: bytes
    ) -> ProviderStoppedOutcome:
        if item.failed_realization is not None:
            from hfcache.storage_provider_failed_realization_stopped import (  # noqa: PLC0415
                decode_failed_realization_stopped_outcome,
            )

            outcome = decode_failed_realization_stopped_outcome(
                raw, context=received.context, message=item.message
            )
            _need(
                outcome.validation == item.failed_realization._drain.validation
                and outcome.receipt == item.native_receipt
            )
            return outcome
        return decode_stopped_outcome(raw, context=received.context, message=item.message)

    def _stopped_completion(
        self, loop: _BrokerLoop, work: TransportWork, *, _key: object
    ) -> ProviderNativeReceipt:
        """Observe exact durable ACK and native clearance without accepting an ACK."""
        self._require_control_work(loop, work, _key=_key)
        ack = work.completion_query
        if ack is None:
            raise ProviderCoordinatorError
        with self._condition:
            item = self._ledger.work.get(ack.operation_id)
            if item is None or item.stopped_outcome is None or item.native_receipt is None:
                raise ProviderCoordinatorError
            raw, observed_at = item.stopped_outcome, item.native_receipt.observed_at
            completed = item.state == CoordinatorState.COMPLETED
            if completed:
                _need(item.stopped_ack == ack and item.completed_peer == work.peer.expected)
                _need(item is not self._active and item.received is None and not item.aliases)
                _need(item.intakes_retired and item.lease_close_attempted)
                _need(item.lease is None and item.lease_context is None)
            else:
                received = item.received
                if item is not self._active or received is None:
                    raise ProviderCoordinatorError
                _need(received.peer == work.peer.expected and item.stopped_ack in {None, ack})
                outcome = self._decode_active_stopped(item, received, raw)
                require_stopped_ack(ack, outcome)
        if not completed:
            return _control_reply(work.message, phase="running", observed_at=observed_at)
        record = self.journal.lookup(ack.operation_id)
        proof = record.stopped_ack
        _need(not record.incomplete and proof is not None)
        if proof is None or proof.acknowledgement != ack or proof.report != raw:
            raise ProviderCoordinatorError
        return _control_reply(
            work.message,
            phase="observed",
            observed_at=observed_at,
            evidence=stopped_completion_evidence(ack),
        )

    def _receive_stopped_ack(
        self, loop: _BrokerLoop, work: TransportWork, *, _key: object
    ) -> ProviderNativeReceipt:
        """Retain one exact acknowledgement for the serial native actor."""
        self._require_control_work(loop, work, _key=_key)
        acknowledgement = work.acknowledgement
        if acknowledgement is None:
            raise ProviderCoordinatorError
        with self._condition:
            item = self._ledger.work.get(acknowledgement.operation_id)
            if item is None or item.stopped_outcome is None or item.native_receipt is None:
                raise ProviderCoordinatorError
            if item.state == CoordinatorState.COMPLETED:
                _need(
                    item.completed_peer == work.peer.expected
                    and item.stopped_ack == acknowledgement
                )
            else:
                self._accept_active_stopped_ack(item, work, acknowledgement)
            observed_at = item.native_receipt.observed_at
        return _control_reply(work.message, phase="accepted", observed_at=observed_at)

    def _accept_active_stopped_ack(
        self, item: _Work, work: TransportWork, acknowledgement: ProviderStoppedAcknowledgement
    ) -> None:
        _need(item is self._active)
        _need(item.state in {CoordinatorState.AWAITING_SQL, CoordinatorState.FINALIZING})
        received, report = item.received, item.stopped_outcome
        if received is None or report is None:
            raise ProviderCoordinatorError
        _need(received.peer == work.peer.expected)
        _need(item.intakes_retired or self._received_intakes.get(id(received)) is received)
        outcome = self._decode_active_stopped(item, received, report)
        require_stopped_ack(acknowledgement, outcome)
        _need(item.stopped_ack in {None, acknowledgement})
        if item.stopped_ack is None:
            item.stopped_ack = acknowledgement
        self._condition.notify_all()

    def lifecycle(self) -> CoordinatorLifecycle:
        self._owner()
        with self._condition:
            thread = self._thread
            return CoordinatorLifecycle(
                thread is not None and thread.ident is not None,
                thread is not None and thread.is_alive(),
                self._accepting,
                self._closing,
                self._closed,
                len(self._ledger.pending),
                len(self._ledger.work),
                None if self._active is None else self._active.message.operation_id,
            )

    def stop_accepting(self) -> None:
        self._owner()
        with self._condition:
            self._accepting = False

    def request_stop(self, operation_id: str) -> CoordinatorSnapshot:
        """Queue an owned stop request; this is never a cancellation/stop result."""
        self._owner()
        with self._condition:
            _need(operation_id in self._ledger.work)
            item = self._ledger.work[operation_id]
            if item.state == CoordinatorState.COMPLETED:
                return item.snapshot()
            item.stop_requested = True
            item.revision += 1
            self._condition.notify_all()
            return item.snapshot()

    def _state(self, item: _Work, state: CoordinatorState, reason: str | None = None) -> None:
        with self._condition:
            item.state, item.reason = state, reason
            item.revision += 1

    def _current_journal(
        self, item: _Work, *, terminal_receipt: ProviderNativeReceipt | None = None
    ) -> JournalRecord | None:
        self._known_metadata()
        if item.received is not None:
            item.received.require_known()
            item.received.validate()
        self.bootstrap.authorize(item.message)
        record = self.journal.lookup(item.message.operation_id)
        same = (
            record.message == item.message
            and not record.incomplete
            and record.selected_epoch == self.bootstrap.admission_epoch()
            and record.selection_digest == self.bootstrap.settings.selection_digest
            and record.boot_id == self.bootstrap.settings.boot_id
            and (record.process_id, record.process_start) == _process_start()
            and (
                not record.events
                or record.events[-1].receipt.phase in {"accepted", "running"}
                or record.events[-1].receipt == terminal_receipt
            )
            and (item.original is None or len(record.events) + 2 <= record.event_limit)
        )
        if terminal_receipt is not None:
            _need(terminal_receipt.phase in {"observed", "refused"})
            same = same and bool(record.events) and record.events[-1].receipt == terminal_receipt
        if same and item.received is not None:
            context = record.context
            same = (
                context is not None
                and context.intake_digest == item.intake_digest
                and context.context.digest == item.context_digest
                and context.peer_binding == item.peer_binding
            )
        if not same:
            self._state(
                item, CoordinatorState.REQUIRES_RECONCILIATION, "journal-owner-epoch-unproved"
            )
        return record if same else None

    def _begin_registered_validation(
        self, item: _Work, received: ReceivedProviderIntake, record: JournalRecord
    ) -> None:
        """Validate an adopted original or rejoin a managed native mount."""
        _need(threading.current_thread() is self._thread)
        _need(threading.get_ident() == self._actor_identity)
        with self._condition:
            _need(self._active is item and self._ledger.work.get(item.message.operation_id) is item)
            _need(item.original is None and item.received is received)
            _need(self._received_intakes.get(id(received)) is received)
            lease, lease_context = item.lease, item.lease_context
        request, context = item.message.request, record.context
        listener = received._loop._original_listener
        if request is None or context is None or listener is None:
            raise ProviderCoordinatorError
        _need(request.action == "validate")
        _need(record.message == item.message == received.message)
        _need(
            context.context == received.context and context.intake_digest == received.intake.digest
        )
        _need(context.peer_binding == received.peer_binding)
        _need(len(record.events) + 2 <= record.event_limit)
        listener.require_registered_execution(received)
        _need((lease is None) == (lease_context is None))
        if lease is not None:
            _need(type(lease) is ProviderArchiveLease and lease._bootstrap is self.bootstrap)
            _need(lease._custody is not None)
            lease.validate()
        if request.target_id == "default" and not item.stop_requested:
            if lease is None and not self._take_managed_lease(item):
                return
            self._start_ordinary_validation(item, reason="adopted-original-validating")
            return
        if self._ordinary_runtime is not None and not item.stop_requested:
            from hfcache.storage_provider_manager_ordinary import (  # noqa: PLC0415
                _bind_managed_mount,
                _managed_mount,
            )

            actual = _managed_mount(self, item)
            if actual is not None:
                if lease is None and not self._take_managed_lease(item):
                    return
                _bind_managed_mount(actual, self, item)
                self._start_ordinary_validation(item)
                return
        with self._condition:
            _need(
                self._active is item and item.lease is lease and item.lease_context is lease_context
            )
            if item.stop_requested:
                state, reason = (
                    CoordinatorState.STOP_BEFORE_EXECUTION,
                    "compound-sql-stop-bridge-unavailable",
                )
            else:
                # A stock manager result or an observed mount cannot stand in
                # for the retained, positively gated creation and pin custody.
                state, reason = (
                    CoordinatorState.REQUIRES_MANAGER,
                    "managed-creation-witness-unavailable",
                )
            self._state(item, state, reason)

    def _take_managed_lease(self, item: _Work) -> bool:
        _need(item.lease is None and item.lease_context is None)
        item.lease_context = self.bootstrap.mutation_lock()
        try:
            item.lease = item.lease_context.__enter__()
        except ProviderBootstrapError as error:
            if str(error) != "provider-archive-busy":
                raise
            item.lease_context = None
            self._state(item, CoordinatorState.WAITING_LOCK)
            return False
        return True

    def _begin(self, item: _Work) -> None:
        if item.original is not None and item.received is None:
            self._begin_original(item, item.original)
            return
        self._state(item, CoordinatorState.CHECKING)
        record = self._current_journal(item)
        if record is None:
            return
        if item.stop_requested:
            self._state(
                item, CoordinatorState.STOP_BEFORE_EXECUTION, "compound-sql-stop-bridge-unavailable"
            )
            return
        if item.original is not None:
            qualification = QualifiedProviderExecutionContext(self, item, _key=self._context_key)
            item.qualification = qualification
            qualification.validate()
            previous = item.original_execution
            if previous is None:
                raise ProviderCoordinatorError
            previous._retire_for_context(qualification)
            inputs = self.executor.store._seal_qualified_validation(qualification)
            qualification.validate()
            item.execution = self.executor._start_prepared(inputs)
            self._state(item, CoordinatorState.EXECUTING)
            return
        if self._begin_registered(item, record):
            return
        # Neither a caller tuple nor actual authenticated receipt proves that
        # this is the independently qualified sole-SQL complete-context issuer.
        # No lease, input manifest, executor or gate is available on either path.
        self._state(item, CoordinatorState.REQUIRES_CONTEXT, "sole-sql-context-issuer-unavailable")

    def _begin_registered(self, item: _Work, record: JournalRecord) -> bool:
        received, request = item.received, item.message.request
        if (
            received is not None
            and received._loop._original_listener is not None
            and request is not None
        ):
            if request.action == "validate":
                self._begin_registered_validation(item, received, record)
                return True
            if request.target_id == "default":
                return False
            if request.action == "initialize" and self._initialization_programs is not None:
                from hfcache.storage_provider_registered_initialization import (  # noqa: PLC0415
                    begin_registered_initialization,
                )

                begin_registered_initialization(self, item, received, record)
                return True
            if request.action == "unmount":
                from hfcache.storage_provider_managed_unmount_actor import (  # noqa: PLC0415
                    _begin_managed_unmount,
                )

                _begin_managed_unmount(self, item, received, record)
                return True
            if request.action == "realize" and self._ordinary_runtime is not None:
                self._begin_ordinary_mount(item, received, record)
                return True
        return False

    def _begin_ordinary_mount(
        self, item: _Work, received: ReceivedProviderIntake, record: JournalRecord
    ) -> None:
        from hfcache.storage_provider_helper_cgroup import HelperPhase  # noqa: PLC0415
        from hfcache.storage_provider_helper_effect_launch import (  # noqa: PLC0415
            ORDINARY_EFFECT_POSSIBLE,
            ProtectedOrdinaryMountPreparation,
        )
        from hfcache.storage_provider_helper_target import (  # noqa: PLC0415
            ProtectedHelperMountTarget,
            ProviderHelperTargetError,
        )

        runtime, listener = self._ordinary_runtime, received._loop._original_listener
        if runtime is None or listener is None or record.context is None:
            raise ProviderCoordinatorError
        self._require_ordinary_runtime(self.bootstrap, self.executor, runtime)
        _need(item.received is received and item.original is None and item.ordinary_mount is None)
        _need(
            record.context.context == received.context
            and record.context.peer_binding == received.peer_binding
        )
        _need(all(event.receipt.message != ORDINARY_EFFECT_POSSIBLE for event in record.events))
        listener.require_registered_execution(received)
        if not self._take_managed_lease(item):
            return
        lease = item.lease
        if lease is None:
            raise ProviderCoordinatorError
        helper, program = runtime
        phase = HelperPhase.MOUNT_ARCHIVE
        try:
            target = item.ordinary_target = ProtectedHelperMountTarget(
                self.bootstrap, item.message, phase, lease
            )
        except ProviderHelperTargetError as error:
            item.ordinary_target = error.retained_target
            raise
        group = helper.parent.prepare_helper(item.message, phase=phase, lease=lease)
        preparation = ProtectedOrdinaryMountPreparation(
            self, item, program=program, target=target, group=group, _key=self._context_key
        )
        preparation._reserve_manager()
        helper.start_ordinary_prepared(
            preparation, observation_seconds=helper.registered_helper_observation_seconds
        )
        self._state(item, CoordinatorState.ORDINARY_EFFECT)

    def _observe_ordinary_return(
        self,
        item: _Work,
        preparation: ProtectedOrdinaryMountPreparation,
        execution: _OrdinaryPreparedExecution,
    ) -> None:
        from hfcache.storage_provider_helper_effect_result import (  # noqa: PLC0415
            OrdinaryMountReturnHeld,
        )

        result = execution._observe_ordinary_effect()
        if result == item.ordinary_result:
            return
        item.ordinary_result = result
        if isinstance(result, OrdinaryMountReturnHeld):
            reason = result.reason
        else:
            reason = "ordinary-mount-raw-return-held"
            reservation = preparation._manager_reservation
            if result.result.status == "returned-ok" and reservation is not None:
                try:
                    reservation._observe_native_mount(execution, result)
                except (OSError, ValueError):
                    reason = "ordinary-native-mount-unverified"
                else:
                    reason = "ordinary-native-mounted-root-held"
        self._state(item, CoordinatorState.ORDINARY_EFFECT, reason)

    def _observe_ordinary_mount(self, item: _Work) -> None:
        from hfcache.storage_provider_helper_executor import (  # noqa: PLC0415
            _OrdinaryPreparedExecution,
        )

        preparation = item.ordinary_mount
        execution = None if preparation is None else preparation._execution
        _need(type(execution) is _OrdinaryPreparedExecution)
        if not isinstance(execution, _OrdinaryPreparedExecution) or preparation is None:
            raise ProviderCoordinatorError
        if execution._effect_possible:
            reservation = preparation._manager_reservation
            if reservation is None or reservation._native is None:
                self._observe_ordinary_return(item, preparation, execution)
            elif item.ordinary_helper_fence is None:
                self._observe_ordinary_retirement(item, execution)
            return
        if item.stop_requested and not item.stop_dispatched:
            item.stop_dispatched = True
            execution.abort()
        observed = execution.observe()
        if observed.cohort_fenced:
            execution.finish_aborted()
            state = (
                CoordinatorState.STOP_BEFORE_EXECUTION
                if item.stop_requested
                else CoordinatorState.REQUIRES_RECONCILIATION
            )
            self._state(item, state, "ordinary-child-aborted-before-effect")
        elif observed.prepared and not observed.observation_overdue:
            try:
                execution._dispatch_ordinary_effect()
            except (OSError, ValueError):
                if not execution._effect_possible:
                    raise
                self._state(
                    item, CoordinatorState.ORDINARY_EFFECT, "ordinary-mount-release-unverified"
                )

    def _observe_prepared_unmount(
        self, item: _Work, execution: _OrdinaryUnmountExecution, *, overdue: bool
    ) -> None:
        if not overdue and execution._release_effect():
            return
        if execution._dispatch_event is not None:
            # The recorded attempt stays uncertain even when our gate is still closed.
            self._state(item, CoordinatorState.UNCERTAIN, "unmount-helper-release-overdue")
        elif item.reason != "unmount-helper-preparation-overdue":
            # Continue observing the original child and any independently requested stop.
            self._state(item, item.state, "unmount-helper-preparation-overdue")

    def _observe_ordinary_retirement(
        self, item: _Work, execution: _OrdinaryPreparedExecution
    ) -> None:
        try:
            if execution._mounted_retirement is None:
                execution._request_mounted_retirement()
            if not execution.observe().cohort_fenced:
                return
            item.ordinary_helper_fence = execution._finish_mounted()
        except (OSError, ValueError):
            self._state(
                item, CoordinatorState.ORDINARY_EFFECT, "ordinary-helper-retirement-unverified"
            )
            return
        try:
            self._start_ordinary_validation(item)
        except (OSError, ValueError) as error:
            context, prep = item.qualification, item.ordinary_mount
            if (
                context is not None
                and context._prelaunch_failed
                and prep is not None
                and prep._cleanup_program is not None
                and prep._cleanup_program.allows_prelaunch_abort
            ):
                self._state(
                    item, CoordinatorState.AWAITING_ABORT, "ordinary-validation-not-started"
                )
            else:
                self._state(
                    item, CoordinatorState.UNCERTAIN, "ordinary-validation-launch-unverified"
                )
            _report_managed_hold(item.message.operation_id, "validation launch", error)

    def _start_ordinary_validation(
        self, item: _Work, *, reason: str = "managed-mount-validating"
    ) -> None:
        qualification = QualifiedProviderExecutionContext(self, item, _key=self._context_key)
        item.qualification = qualification
        inputs = None
        try:
            inputs = self.executor.store._seal_qualified_validation(qualification)
            qualification.validate()
        except (OSError, ValueError):
            if inputs is not None:
                inputs.close()
            qualification._prelaunch_failed = True
            raise
        # A failure after crossing this boundary may already own a validator.
        item.execution = self.executor._start_prepared(inputs)
        self._state(item, CoordinatorState.EXECUTING, reason)

    def _begin_original(self, item: _Work, inspection: RegisteredOriginalInspection) -> None:
        self._known_metadata()
        self._state(item, CoordinatorState.CHECKING)
        inspection.validate()
        if item.stop_requested:
            self._state(
                item, CoordinatorState.STOP_BEFORE_EXECUTION, "compound-sql-stop-bridge-unavailable"
            )
            return
        item.lease_context = self.bootstrap.mutation_lock()
        try:
            item.lease = item.lease_context.__enter__()
        except ProviderBootstrapError as error:
            if str(error) != "provider-archive-busy":
                raise
            item.lease_context = None
            self._state(item, CoordinatorState.WAITING_LOCK)
            return
        inspection.validate()
        inputs = _seal_original_checkpoint(self.executor.store, item.message, lease=item.lease)
        item.original_execution = _start_original_checkpoint(
            self.executor, inputs, inspection=inspection
        )
        self._state(item, CoordinatorState.EXECUTING)

    def _observe(self, item: _Work) -> None:  # noqa: PLR0911 - each concrete owner consumes its phase
        if item.execution is None and item.original_execution is not None:
            self._dispatch_stop(item)
            observed = item.original_execution.observe()
            if observed.evidence is not None and observed.cohort_fenced:
                proof = item.original_execution.publication_facts()
                with self._condition:
                    item.original_reply = proof
                    self._state(
                        item,
                        CoordinatorState.AWAITING_SQL,
                        "original-checkpoint-sql-publication-pending",
                    )
            return
        execution = item.execution
        if execution is None:
            # An SDK BaseException may have escaped after installing its actual
            # owner but before returning it. Retain the SDK and original context.
            self._state(item, CoordinatorState.UNCERTAIN, "payload-owner-unresolved")
            return
        self._dispatch_stop(item)
        observed = execution.observe()
        qualification = item.qualification
        if (
            qualification is not None
            and not item.stop_requested
            and not observed.process_exited
            and execution._awaiting_application_gate()
        ):
            execution._release_prepared(context=qualification)
            return
        if observed.receipt is None or not observed.cohort_fenced:
            return  # Overdue observations retain all original ownership.
        if item.initialization is not None and item.initialization.observe_payload(
            execution, observed.receipt
        ):
            return
        cohort = execution.retire_completed()
        with self._condition:
            item.cohort = cohort
        stopped = (
            None
            if qualification is None
            else self._prepare_stopped_outcome(qualification, execution, cohort, observed.receipt)
        )
        if qualification is not None and qualification._ordinary is not None:
            request, receipt = item.message.request, observed.receipt
            if (
                request is not None
                and _first_realization(qualification.intake.context, request)
                and (
                    receipt.observation_bytes is None
                    or json.loads(receipt.observation_bytes).get("status") != "ready"
                )
            ):
                if qualification._ordinary._cleanup_program is None:
                    self._state(
                        item,
                        CoordinatorState.REQUIRES_RECONCILIATION,
                        "failed-realization-cleanup-not-reserved",
                    )
                    return
                from hfcache.storage_provider_failed_realization_actor import (  # noqa: PLC0415
                    begin_failed_realization,
                )

                if stopped is None:
                    raise ProviderCoordinatorError
                begin_failed_realization(qualification, execution, cohort, stopped, receipt)
                return
        with self._condition:
            item.cohort, item.native_receipt = cohort, observed.receipt
            item.stopped_outcome = stopped
            item.state = CoordinatorState.AWAITING_SQL
            item.reason = (
                "compound-sql-acknowledgement-pending"
                if stopped is not None
                else "compound-sql-stop-bridge-unavailable"
            )
            item.revision += 1
        # The SDK released only its extra OFD pin. Keep the actual generator/
        # original descriptor/lease and slot; no data ACK can release them.

    def _prepare_stopped_outcome(
        self,
        context: QualifiedProviderExecutionContext,
        execution: ProviderPayloadExecution,
        cohort: PayloadCohortFence,
        receipt: ProviderNativeReceipt,
    ) -> bytes:
        context._validate_binding(require_unstopped=False)
        item, received = context._item, context.intake
        _need(
            item.execution is execution and item.lease is execution._lease and execution._detached
        )
        _need(type(cohort) is PayloadCohortFence and execution._fence is cohort)
        message = item.message
        scope = cohort.scope
        _need(
            (
                scope.controller_id,
                scope.operation_id,
                scope.owner_id,
                scope.request_digest,
                scope.phase,
            )
            == (
                message.controller_id,
                message.operation_id,
                message.owner_id,
                message.request_digest,
                "initialize-validate" if item.initialization is not None else "validate",
            )
        )
        cohort.validate()
        process, group = execution._process, execution._group
        record = self.journal.lookup(item.message.operation_id)
        _need(
            process is not None
            and group is not None
            and group._leader is process
            and process.returncode is not None
            and execution._ready_eof
            and execution._output_eof
            and execution._errors_eof
            and record.context is not None
            and record.context.context == received.context
            and record.message == item.message
            and not record.incomplete
            and record.boot_id == received.boot_id
            and record.selection_digest == received.context.scope.selection_digest
            and record.selected_epoch == received.selected_epoch
            and (record.process_id, record.process_start) == _process_start()
            and bool(record.events)
            and record.events[-1].receipt == receipt
        )
        if process is None or group is None:
            raise ProviderCoordinatorError
        event = record.events[-1]
        ordinary: dict[str, object] = {}
        if item.initialization is not None:
            ordinary["initialization"] = item.initialization.stopped_fields()
        if context._ordinary is not None:
            with context._ordinary_guard() as native:
                helper = native.execution
                dispatch = helper._dispatch_event
                helper_process, helper_group = helper._process, helper._group
                if dispatch is None or helper_process is None or helper_group is None:
                    raise ProviderCoordinatorError
                _need(
                    helper_process.returncode is not None
                    and len(record.events) > 1
                    and record.events[-2] == dispatch
                )
                ordinary["ordinary"] = {
                    "dispatch_digest": dispatch.digest,
                    "mount_id": native.view.mount.mount_id,
                    "helper": {
                        "pid": helper_process.pid,
                        "start_ticks": helper_group._start_ticks,
                        "cgroup": helper_group.scope.cgroup,
                    },
                }
        if context._managed is not None:
            with context._managed_guard() as (native, ack):
                ordinary["revalidation"] = {
                    "mount_id": native.view.mount.mount_id,
                    "realization_operation_id": native.execution.message.operation_id,
                    "realization_ack_digest": ack.digest,
                }
        raw = encode_stopped_outcome(
            {
                "schema_version": 2 if item.initialization is not None else 1,
                "kind": "storage-provider-stopped-outcome",
                "boot_id": record.boot_id,
                "context_digest": received.context.digest,
                "journal_sequence": event.sequence,
                "journal_event_digest": event.digest,
                "payload": {
                    "pid": process.pid,
                    "start_ticks": group._start_ticks,
                    "cgroup": cohort.scope.cgroup,
                },
                "receipt_json": receipt.canonical_bytes.decode(),
                **ordinary,
            },
            context=received.context,
            message=item.message,
        )
        if item.initialization is not None:
            from hfcache.storage_provider_initialization_events import (  # noqa: PLC0415 - exact durable phase events
                require_initialized_events,
            )

            outcome = decode_stopped_outcome(raw, context=received.context, message=item.message)
            require_initialized_events(record, outcome)
        return raw

    def _dispatch_stop(self, item: _Work) -> None:
        if item.failed_realization is not None:
            item.failed_realization.stop_before_effect()
            return
        if item.managed_unmount is not None:
            item.managed_unmount.stop_before_effect()
            return
        if item.initialization is not None and item.execution is None and item.stop_requested:
            item.initialization.stop_before_effect()
            return
        if item.cohort is not None:
            return  # Final native fence and EOF already retired the executor.
        execution: ProviderPayloadExecution | OriginalCheckpointExecution | None = item.execution
        checkpoint = item.original_execution
        if execution is None and checkpoint is not None and checkpoint._retired_context is None:
            execution = checkpoint
        if execution is not None and item.stop_requested and not item.stop_dispatched:
            # Preserve a stop-only path after an observation/retirement failure.
            # Mark the bounded attempt before invoking the concrete SDK owner:
            # an exception never implies delivery, stopped proof or permission
            # to repeatedly invoke a partially completed control operation.
            item.stop_dispatched = True
            execution.request_stop()

    def _persist_stopped_ack(self, item: _Work) -> None:
        scope, acknowledgement, report = item.qualification, item.stopped_ack, item.stopped_outcome
        _need(item.state == CoordinatorState.AWAITING_SQL and item.stopped_ack_proof is None)
        if acknowledgement is None or report is None:
            raise ProviderCoordinatorError
        if item.initialization is not None:
            item.initialization.require_stopped()
        elif item.failed_realization is not None:
            item.failed_realization.require_stopped()
        elif item.managed_unmount is not None:
            item.managed_unmount.require_stopped()
        else:
            if scope is None or item.cohort is None:
                raise ProviderCoordinatorError
            scope._validate_binding(require_unstopped=False)
            item.cohort.validate()
        proof = self.journal._append_stopped_ack(acknowledgement, report)
        with self._condition:
            _need(item.stopped_ack is acknowledgement and item.stopped_outcome == proof.report)
            item.stopped_ack_proof = proof
            self._state(item, CoordinatorState.FINALIZING, "stopped-ack-durable-awaiting-closure")

    def _retire_stopped_intakes(self, item: _Work) -> None:
        _need(threading.get_ident() == self._actor_identity)
        self._known_metadata()
        proof, received, execution, cohort = (
            item.stopped_ack_proof,
            item.received,
            item.execution,
            item.cohort,
        )
        if proof is None or received is None:
            raise ProviderCoordinatorError
        _need(proof.acknowledgement == item.stopped_ack and proof.report == item.stopped_outcome)
        if item.initialization is not None:
            item.initialization.require_stopped()
        elif item.failed_realization is not None:
            item.failed_realization.require_stopped()
        elif item.managed_unmount is not None:
            item.managed_unmount.require_stopped()
        else:
            if execution is None or cohort is None:
                raise ProviderCoordinatorError
            _need(
                execution._detached
                and execution._fence is cohort
                and execution._lease is item.lease
            )
            cohort.validate()
        if item.ordinary_mount is not None and item.failed_realization is None:
            self._retire_stopped_ordinary_resource(item)
        with self._condition:
            _need(self._active is item and item.state == CoordinatorState.FINALIZING)
            _need(not item.intakes_retiring and not item.intakes_retired)
            item.intakes_retiring = True
        if item.initialization is not None:
            item.initialization.retire_after_ack()
        received._loop._retire_stopped_receipts(self, item, _key=self._received_key)
        _need(item.intakes_retired)
        self._state(item, CoordinatorState.FINALIZING, "stopped-intakes-retired-awaiting-lease")

    def _retire_stopped_ordinary_resource(self, item: _Work) -> None:
        context, target = item.qualification, item.ordinary_target
        if context is None or target is None:
            raise ProviderCoordinatorError
        _need(item.stopped_ack_proof is not None and not item.ordinary_resource_close_attempted)
        _need(self._active is item and item.state == CoordinatorState.FINALIZING)
        context._validate_binding(require_unstopped=False)
        with context._ordinary_guard() as native:
            item.ordinary_resource_close_attempted = True
            descriptor, native.root._root = native.root._root, -1
            native.root.close(descriptor)
            target.close()

    def _finalize_stopped_work(self, item: _Work) -> None:
        _need(threading.get_ident() == self._actor_identity)
        self._known_metadata()
        lease, context = item.lease, item.lease_context
        ack, proof, received = item.stopped_ack, item.stopped_ack_proof, item.received
        if lease is None or context is None or ack is None or proof is None or received is None:
            raise ProviderCoordinatorError
        native, raw = item.native_receipt, item.stopped_outcome
        if native is None or raw is None:
            raise ProviderCoordinatorError
        _need(item.intakes_retiring and item.intakes_retired and item.original is None)
        _need(proof.acknowledgement == ack and proof.report == raw)
        _need(self.executor._current is None)
        charge = (
            len(item.message.canonical_bytes)
            + len(ack.canonical_bytes)
            + len(native.canonical_bytes)
            + len(raw)
            + _RECEIVED_METADATA_BYTES
        )
        _need(charge <= item.charge)
        peer = received.peer
        lease._require_owned_release()
        if item.failed_realization is not None:
            item.failed_realization.retire_manager()
        elif item.managed_unmount is not None:
            item.managed_unmount.retire_manager()
        with self._condition:
            _need(self._active is item and item.state == CoordinatorState.FINALIZING)
            _need(not item.lease_close_attempted)
            _need(item.lease is lease and item.lease_context is context)
            item.lease_close_attempted = True
        # Native close stays outside the observation condition. A raised exit
        # retains the actual owner and this bounded attempt for reconciliation.
        context.__exit__(None, None, None)
        lease._require_known_close()
        with self._condition:
            item.completed_peer = peer
            item.aliases.clear()
            item.received = item.qualification = item.managed_mount = None
            if item.failed_realization is not None:
                item.ordinary_mount = item.ordinary_target = None
                item.ordinary_helper_fence = item.ordinary_result = None
                item.prelaunch_event = None
            item.managed_unmount = item.failed_realization = item.initialization = None
            item.lease, item.lease_context = None, None
            item.execution, item.cohort = None, None
            item.original_execution, item.original_reply = None, None
            item.stopped_ack_proof = None
            item.inventory, item.selected_epoch, item.peer_binding = (), None, None
            self._ledger.bytes -= item.charge - charge
            item.charge = charge
            self._state(item, CoordinatorState.COMPLETED, "archive-lease-closed")
            self._active = None
            self._condition.notify_all()

    def _advance_managed_operation(self, item: _Work) -> None:
        if item.state == CoordinatorState.ABORTING_VALIDATION:
            from hfcache.storage_provider_failed_realization_actor import (  # noqa: PLC0415
                begin_prelaunch_abort,
            )

            if item.qualification is None:
                raise ProviderCoordinatorError
            begin_prelaunch_abort(item.qualification)
            return
        operation = {
            CoordinatorState.INITIALIZING: item.initialization,
            CoordinatorState.ORDINARY_UNMOUNT: item.managed_unmount,
            CoordinatorState.FAILED_REALIZATION_CLEANUP: item.failed_realization,
        }[item.state]
        if operation is None:
            raise ProviderCoordinatorError
        operation.observe()

    def _tick(self, item: _Work) -> None:
        _need(threading.get_ident() == self._actor_identity)
        try:
            if item.state in {CoordinatorState.QUEUED, CoordinatorState.WAITING_LOCK}:
                self._begin(item)
            elif item.state == CoordinatorState.EXECUTING:
                self._observe(item)
            elif item.state == CoordinatorState.ORDINARY_EFFECT:
                self._observe_ordinary_mount(item)
            elif item.state in {
                CoordinatorState.ABORTING_VALIDATION,
                CoordinatorState.INITIALIZING,
                CoordinatorState.FAILED_REALIZATION_CLEANUP,
                CoordinatorState.ORDINARY_UNMOUNT,
            }:
                self._advance_managed_operation(item)
            elif item.state == CoordinatorState.AWAITING_SQL and item.stopped_ack is not None:
                self._persist_stopped_ack(item)
            elif item.state == CoordinatorState.FINALIZING:
                if item.intakes_retired:
                    self._finalize_stopped_work(item)
                else:
                    self._retire_stopped_intakes(item)
            elif item.state == CoordinatorState.UNCERTAIN:
                self._dispatch_stop(item)
        except BaseException as error:  # noqa: BLE001 - retain ownership after any actor failure
            first_hold = item.state is not CoordinatorState.UNCERTAIN
            recovering = (
                item.prelaunch_event is not None
                or item.state == CoordinatorState.ABORTING_VALIDATION
            )
            self._state(
                item,
                CoordinatorState.UNCERTAIN,
                "prelaunch-withdrawal-unverified" if recovering else "provider-owner-unresolved",
            )
            request = item.message.request
            if first_hold and recovering:
                _report_managed_hold(item.message.operation_id, "prelaunch withdrawal", error)
            elif first_hold and request is not None and request.action == "unmount":
                _report_managed_hold(item.message.operation_id, "unmount", error)

    def _run(self) -> None:
        self._actor_identity = threading.get_ident()
        while True:
            with self._condition:
                if self._closing and self._active is None and not self._ledger.pending:
                    return
                if self._active is None and self._ledger.pending:
                    self._active = self._ledger.pending.popleft()
                item = self._active
            if item is not None:
                self._tick(item)
            with self._condition:
                self._condition.wait(_POLL_SECONDS)

    def _idle_for_close(self) -> bool:
        """Inspect the exact actor ledger while the caller holds the condition."""
        return (
            self._active is None
            and not self._ledger.pending
            and all(item.state == CoordinatorState.COMPLETED for item in self._ledger.work.values())
            and not self._received_intakes
        )

    def close(self, *, timeout: float = 5.0) -> None:
        """Join only an idle actor; failed close never releases accepted ownership."""
        self._owner()
        _need(
            type(timeout) in {float, int}
            and math.isfinite(timeout)
            and 0 < timeout <= _MAX_CLOSE_SECONDS
        )
        with self._condition:
            _need(self._idle_for_close())
            self._accepting, self._closing = False, True
            self._condition.notify_all()
            thread = self._thread
        if thread is not None:
            _need(thread is not threading.current_thread())
            if thread.ident is None:
                _need(self._start_refused and not thread.is_alive())
            else:
                thread.join(timeout=timeout)
            _need(not thread.is_alive())
        with self._condition:
            self._closed = True
