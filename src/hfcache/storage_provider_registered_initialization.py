"""Registered native initialization, under one original lease and one frozen SQL intake.

Only the selected coordinator may advance this operation. The mount owner, creator
and initializer are live handles. Their serialized results cannot advance a new
operation or replay a previous attempt.
"""

# Protected actors share private ownership checks and the coordinator's one serial slot.
# ruff: noqa: SLF001
from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from enum import StrEnum
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import ProviderArchiveLease
from hfcache.storage_provider_broker import (
    CoordinatorState,
    ProtectedProviderCoordinator,
    ProviderCoordinatorError,
    QualifiedProviderExecutionContext,
    _need,
)
from hfcache.storage_provider_context_manifest import decode_context_manifest
from hfcache.storage_provider_creation import bind_created_child, bind_initialized_archive
from hfcache.storage_provider_creation_custody import ProtectedArchiveCreationGrant
from hfcache.storage_provider_executor import ProviderPayloadPhaseFence
from hfcache.storage_provider_owner_registration import ProtectedProviderOwnerListener
from hfcache.storage_provider_received_intake import ReceivedProviderIntake
from hfcache.storage_provider_registered_refusal import (
    RegisteredInitializationRefusal,
    is_existing_child_reply,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_broker import _Work
    from hfcache.storage_provider_executor import ProviderPayloadExecution
    from hfcache.storage_provider_initialization_mounts import (
        PhysicalRefusedControlRelease,
        RegisteredInitializationMounts,
    )
    from hfcache.storage_provider_initialization_program import ProtectedInitializationPrograms
    from hfcache.storage_provider_journal import JournalRecord
    from hfcache.storage_provider_protocol import ProviderNativeReceipt


class _Step(StrEnum):
    MOUNT_CONTROL = "mount-control"
    CREATE = "initialize-parent"
    RELEASE_CONTROL = "unmount-control"
    RELEASE_REFUSED = "release-refused-control"
    MOUNT_ARCHIVE = "mount-archive"
    INITIALIZE = "initialize-archive"
    VALIDATE = "initialize-validate"


def _require_new_intake(
    coordinator: ProtectedProviderCoordinator, item: _Work, received: ReceivedProviderIntake
) -> None:
    _need(type(received) is ReceivedProviderIntake and received is item.received)
    _need(received.bootstrap is coordinator.bootstrap and received.message == item.message)
    _need(coordinator._received_intakes.get(id(received)) is received)
    received._require_transferred()
    received.validate()
    listener = received._loop._original_listener
    _need(
        type(listener) is ProtectedProviderOwnerListener
        and listener is coordinator._initialization_listener
    )
    if listener is None:
        raise ProviderCoordinatorError
    listener.require_registered_execution(received)
    scope = coordinator.bootstrap.authorize_control(item.message)
    request = scope.message.request
    _need(request is not None)
    if request is None:
        raise ProviderCoordinatorError
    _need(
        any(
            owner.target_id == request.target_id
            and not owner.original
            and not owner.possibly_realized
            and owner.identity is None
            for owner in received.context.owners
        )
    )


class RegisteredInitialization:
    """One currently admitted initialization, never a factory for prior effects."""

    def __init__(
        self,
        coordinator: ProtectedProviderCoordinator,
        item: _Work,
        *,
        programs: ProtectedInitializationPrograms,
        _key: object,
    ) -> None:
        from hfcache.storage_provider_initialization_mounts import (  # noqa: PLC0415 - optional profile
            RegisteredInitializationMounts,
        )

        _need(
            type(coordinator) is ProtectedProviderCoordinator and _key is coordinator._context_key
        )
        _need(item.initialization is self and item is coordinator._active)
        _need(threading.get_ident() == coordinator._actor_identity)
        _need(type(item.lease) is ProviderArchiveLease and item.lease_context is not None)
        self._coordinator, self._item = coordinator, item
        self._received, self._lease, self._pid = item.received, item.lease, os.getpid()
        self._step = _Step.MOUNT_CONTROL
        self._creator: ProviderPayloadPhaseFence | None = None
        self._initializer: ProviderPayloadPhaseFence | None = None
        self._grant: ProtectedArchiveCreationGrant | None = None
        self._refusal: RegisteredInitializationRefusal | None = None
        self._refused_release: PhysicalRefusedControlRelease | None = None
        self._retirement_attempted = False
        self._mounts: RegisteredInitializationMounts = RegisteredInitializationMounts.__new__(
            RegisteredInitializationMounts
        )
        self._mounts.__init__(coordinator, item, programs=programs, _key=_key)
        self._mounts.prepare()

    def _require_current(self) -> None:
        coordinator, item = self._coordinator, self._item
        _need(os.getpid() == self._pid == coordinator._pid)
        _need(threading.get_ident() == coordinator._actor_identity)
        _need(coordinator._active is item and item.initialization is self)
        _need(coordinator._ledger.work.get(item.message.operation_id) is item)
        _need(item.lease is self._lease and item.lease_context is not None)
        if self._received is None or self._lease is None:
            raise ProviderCoordinatorError
        _require_new_intake(coordinator, item, self._received)
        self._lease.validate()

    def require_group(self, actual: str, *, kind: str, phase: str) -> None:
        operation_id = self._item.message.operation_id
        base = self._coordinator._initialization_kernel_group()
        _need(actual == f"{base}/{kind}-{operation_id}-{phase}")

    def _require_helper_groups(self, roles: tuple[str, ...]) -> None:
        for role in roles:
            step = self._mounts._joined(role)
            group = step._group
            if group is None or step._fence is None:
                raise ProviderCoordinatorError
            _need(
                group._parent is self._coordinator.executor.parent
                and step._fence.scope is group.scope
            )
            self.require_group(group.scope.cgroup, kind="helper", phase=role)

    def _require_prior_phases(self) -> None:
        creator, grant, initializer = self._creator, self._grant, self._initializer
        if self._step is _Step.CREATE:
            _need(creator is grant is initializer is None)
            return
        _need(self._step in {_Step.INITIALIZE, _Step.VALIDATE})
        if creator is None or grant is None or self._lease is None:
            raise ProviderCoordinatorError
        _need(type(grant) is ProtectedArchiveCreationGrant and grant._creator is creator)
        grant.authorize(
            self._item.message, bootstrap=self._coordinator.bootstrap, lease=self._lease
        )
        if self._step is _Step.INITIALIZE:
            _need(initializer is None)
            return
        if initializer is None:
            raise ProviderCoordinatorError
        self._phase_evidence(initializer, _Step.INITIALIZE)

    @contextmanager
    def phase_inputs(
        self, qualification: QualifiedProviderExecutionContext
    ) -> Generator[tuple[str, int, dict[str, str] | None]]:
        self._require_current()
        item = self._item
        _need(qualification._item is item and item.qualification is qualification)
        _need(qualification._lease is self._lease and qualification.intake is self._received)
        self._require_prior_phases()
        step = self._step
        grant = self._grant
        created = (
            None
            if grant is None
            else {
                "evidence_json": grant.creation_evidence.decode(),
                "digest": grant.creation_digest,
            }
        )
        with self._mounts.mounted_guard(step.value) as mount_id:
            _need(type(mount_id) is int and mount_id > 0)
            execution = item.execution
            if execution is not None:
                manifest = execution._prepared_inputs
                if manifest is None or manifest is not execution._manifest:
                    raise ProviderCoordinatorError
                observed = decode_context_manifest(manifest._raw)
                _need(
                    observed.intake == qualification.intake.intake and observed.phase == step.value
                )
                _need(observed.mounted_id == mount_id)
                _need(observed.creation_evidence == (grant.creation_evidence if grant else None))
            yield step.value, mount_id, created
            _need(self._step is step and self._grant is grant)
            self._require_prior_phases()

    def _phase_evidence(
        self, fence: ProviderPayloadPhaseFence, phase: _Step
    ) -> tuple[bytes, dict[str, object]]:
        _need(type(fence) is ProviderPayloadPhaseFence and fence.lease is self._lease)
        _need(
            fence.bootstrap is self._coordinator.bootstrap and fence.message == self._item.message
        )
        execution = fence._execution
        _need(execution._owner is self._coordinator.executor and execution._phase == phase.value)
        _need(
            execution._prepared_inputs is not None
            and execution._prepared_inputs is execution._manifest
        )
        group, process = execution._group, execution._process
        raw = fence.receipt.evidence_bytes
        if group is None or process is None or raw is None:
            raise ProviderCoordinatorError
        _need(group._leader is process and process.returncode == 0)
        _need(execution._released and execution._failure is None and execution._detached)
        _need(execution._ready_eof and execution._output_eof and execution._errors_eof)
        _need(fence.cohort is execution._fence and fence.receipt.phase == "running")
        _need(group.scope.phase == phase.value and fence.cohort.scope is group.scope)
        self.require_group(group.scope.cgroup, kind="payload", phase=phase.value)
        fence.validate()
        if phase is _Step.CREATE:
            bind_created_child(self._item.message, raw)
        else:
            _need(phase is _Step.INITIALIZE and self._grant is not None)
            if self._grant is None:
                raise ProviderCoordinatorError
            bind_initialized_archive(self._item.message, self._grant.creation_evidence, raw)
        return raw, {
            "pid": process.pid,
            "start_ticks": group._start_ticks,
            "cgroup": group.scope.cgroup,
        }

    def _start_payload(self, step: _Step) -> None:
        coordinator, item = self._coordinator, self._item
        _need(not item.stop_requested and item.execution is None and item.qualification is None)
        self._step = step
        qualification = QualifiedProviderExecutionContext(
            coordinator, item, _key=coordinator._context_key
        )
        item.qualification = qualification
        manifest = coordinator.executor.store._seal_registered_initialization(qualification)
        qualification.validate()
        item.execution = coordinator.executor._start_prepared(manifest)
        coordinator._state(item, CoordinatorState.EXECUTING, step.value)

    def stop_before_effect(self) -> None:
        item = self._item
        if not item.stop_requested or item.stop_dispatched:
            return
        # An interrupted abort must not be issued again. Only an explicit
        # pending observation from the original typed worker permits polling.
        item.stop_dispatched = True
        if self._step is _Step.MOUNT_CONTROL and not self._mounts.stop_before_effect():
            item.stop_dispatched = False
            return
        self._coordinator._state(
            item, CoordinatorState.REQUIRES_RECONCILIATION, "initialization-stop-held"
        )

    def observe(self) -> None:
        self._require_current()
        coordinator, item = self._coordinator, self._item
        if item.stop_requested:
            self.stop_before_effect()
            return
        if self._step is _Step.MOUNT_CONTROL:
            if self._mounts.observe_control_mount():
                self._start_payload(_Step.CREATE)
        elif self._step is _Step.RELEASE_REFUSED:
            refusal = self._refusal
            if refusal is None or self._refused_release is not None:
                raise ProviderCoordinatorError
            released_refusal = self._mounts.observe_refused_control_release(refusal)
            if released_refusal is not None:
                self._refused_release = released_refusal
                terminal, outcome = refusal.stopped(released_refusal)
                with coordinator._condition:
                    item.native_receipt, item.stopped_outcome = terminal, outcome
                    coordinator._state(
                        item, CoordinatorState.AWAITING_SQL, "compound-sql-acknowledgement-pending"
                    )
        elif self._step is _Step.RELEASE_CONTROL:
            if self._creator is None:
                raise ProviderCoordinatorError
            self._phase_evidence(self._creator, _Step.CREATE)
            released = self._mounts.observe_control_release(self._creator)
            if released is not None:
                self._grant = ProtectedArchiveCreationGrant(self._creator, released)
                self._step = _Step.MOUNT_ARCHIVE
        else:
            _need(self._step is _Step.MOUNT_ARCHIVE and self._grant is not None)
            if self._grant is None:
                raise ProviderCoordinatorError
            if self._mounts.observe_archive_mount(self._grant):
                self._start_payload(_Step.INITIALIZE)

    def hold_fenced_result(self, receipt: ProviderNativeReceipt) -> None:
        """Preserve a joined phase result without deriving SQL or cleanup authority."""
        self._require_current()
        item = self._item
        execution = item.execution
        if execution is None or execution._fence is None or execution._process is None:
            raise ProviderCoordinatorError
        _need(execution._process.returncode is not None and receipt is execution._receipt)
        _need(execution._ready_eof and execution._output_eof and execution._errors_eof)
        _need(receipt.phase in {"observed", "refused"})
        execution._fence.validate()
        journal = self._coordinator.journal
        record = journal.lookup(item.message.operation_id)
        _need(
            record.message == item.message and record.stopped_ack is None and not record.incomplete
        )
        if not record.events or record.events[-1].receipt != receipt:
            journal.append_native(receipt, expected_sequence=len(record.events))
        self._coordinator._state(
            item, CoordinatorState.REQUIRES_RECONCILIATION, "initialization-phase-held"
        )

    def observe_payload(
        self, execution: ProviderPayloadExecution, receipt: ProviderNativeReceipt
    ) -> bool:
        """Consume an intermediate or unsuccessful result and retain its actual owners."""
        _need(execution is self._item.execution and receipt is execution._receipt)
        if execution._phase in {_Step.CREATE.value, _Step.INITIALIZE.value}:
            self.finish_intermediate(receipt)
            return True
        _need(execution._phase == _Step.VALIDATE.value)
        facts = receipt.observation_bytes
        if self._item.stop_requested or facts is None or json.loads(facts).get("status") != "ready":
            self.hold_fenced_result(receipt)
            return True
        return False

    def finish_intermediate(self, receipt: ProviderNativeReceipt) -> None:
        self._require_current()
        coordinator, item = self._coordinator, self._item
        qualification, execution = item.qualification, item.execution
        if qualification is None or execution is None:
            raise ProviderCoordinatorError
        _need(self._step in {_Step.CREATE, _Step.INITIALIZE} and receipt is execution._receipt)
        if (
            self._step is _Step.CREATE
            and not item.stop_requested
            and is_existing_child_reply(receipt)
        ):
            _need(self._refusal is None)
            with self.phase_inputs(qualification) as (_, mount_id, creation):
                _need(creation is None)
                refusal = self._refusal = RegisteredInitializationRefusal.__new__(
                    RegisteredInitializationRefusal
                )
                refusal.__init__(self, execution, mount_id=mount_id, key=coordinator._context_key)
            refusal.validate()
            item.execution = item.qualification = None
            self._step = _Step.RELEASE_REFUSED
            coordinator._state(item, CoordinatorState.INITIALIZING, self._step.value)
            return
        if receipt.phase != "running":
            # Unclassified failures retain all original inputs; none can release the control.
            self.hold_fenced_result(receipt)
            return
        with self.phase_inputs(qualification):
            phase = execution.finish_phase()
        if self._step is _Step.CREATE:
            self._creator = phase
        else:
            self._initializer = phase
        self._phase_evidence(phase, self._step)
        item.execution = item.qualification = None
        if self._step is _Step.CREATE:
            self._step = _Step.RELEASE_CONTROL
            coordinator._state(item, CoordinatorState.INITIALIZING, self._step.value)
        elif item.stop_requested:
            coordinator._state(
                item, CoordinatorState.REQUIRES_RECONCILIATION, "initialized-validation-held"
            )
        else:
            self._start_payload(_Step.VALIDATE)

    def stopped_fields(self) -> dict[str, object]:
        self._require_current()
        _need(self._step is _Step.VALIDATE)
        if self._creator is None or self._initializer is None:
            raise ProviderCoordinatorError
        execution = self._item.execution
        if execution is None or execution._process is None or execution._receipt is None:
            raise ProviderCoordinatorError
        receipt = execution._receipt
        _need(execution._released and execution._failure is None and execution._detached)
        _need(execution._phase == _Step.VALIDATE.value and execution._process.returncode == 0)
        if receipt.phase != "observed" or receipt.observation_bytes is None:
            raise ProviderCoordinatorError
        _need(json.loads(receipt.observation_bytes).get("status") == "ready")
        self._mounts.require_stopped()
        self._require_helper_groups(("mount-control", "unmount-control", "mount-created-archive"))
        if execution._group is None:
            raise ProviderCoordinatorError
        self.require_group(
            execution._group.scope.cgroup, kind="payload", phase=_Step.VALIDATE.value
        )
        created, creator = self._phase_evidence(self._creator, _Step.CREATE)
        initialized, initializer = self._phase_evidence(self._initializer, _Step.INITIALIZE)
        _need(self._creator._sequence < self._initializer._sequence)
        return {
            "created_json": created.decode(),
            "initialized_json": initialized.decode(),
            "creator": creator,
            "initializer": initializer,
        }

    def require_stopped(self) -> None:
        if self._refusal is None:
            self.stopped_fields()
            return
        self._require_current()
        if self._refused_release is None:
            raise ProviderCoordinatorError
        self._refused_release.validate()
        self._mounts.require_stopped()
        self._require_helper_groups(("mount-control", "unmount-control"))
        item = self._item
        _need(item.native_receipt is not None and item.stopped_outcome is not None)
        _need(item.execution is None and item.qualification is None)
        _need(
            item.lease is self._refusal.lease
            and self._creator is self._initializer is self._grant is None
        )

    def retire_after_ack(self) -> None:
        item = self._item
        _need(item.stopped_ack_proof is not None and item.state is CoordinatorState.FINALIZING)
        self.require_stopped()
        _need(not self._retirement_attempted)
        self._retirement_attempted = True
        self._mounts.retire_after_ack()
        if self._refusal is not None:
            self._refusal.retire_inputs()
        else:
            if self._creator is None or self._initializer is None:
                raise ProviderCoordinatorError
            self._initializer.retire_inputs()
            self._creator.retire_inputs()


def _require_event_capacity(record: JournalRecord) -> None:
    # Three physical roles each reserve a dispatch and a returned record.
    # Three executor phase receipts and one spare slot for the separate final
    # ACK file complete the largest supported transaction.
    physical_events, payload_events, ack_headroom = 6, 3, 1
    _need(
        len(record.events) + physical_events + payload_events + ack_headroom <= record.event_limit
    )


def begin_registered_initialization(
    coordinator: ProtectedProviderCoordinator,
    item: _Work,
    received: ReceivedProviderIntake,
    record: JournalRecord,
) -> None:
    _require_new_intake(coordinator, item, received)
    _need(
        coordinator._active is item
        and coordinator._ledger.work.get(item.message.operation_id) is item
    )
    _need(not item.stop_requested and item.initialization is None)
    _need(record.context is not None and record.context.context == received.context)
    _need(record.context is not None and record.context.peer_binding == received.peer_binding)
    _need(
        all(
            event.receipt.phase == "accepted" and event.receipt.evidence_bytes is None
            for event in record.events
        )
    )
    _require_event_capacity(record)
    if not coordinator.ordinary_initialization_ready():
        coordinator._state(
            item, CoordinatorState.REQUIRES_MANAGER, "initialization-programs-unavailable"
        )
        return
    programs = coordinator._initialization_programs
    if programs is None:
        raise ProviderCoordinatorError
    coordinator._require_initialization_graph(programs)
    if not coordinator._take_managed_lease(item):
        return
    operation = RegisteredInitialization.__new__(RegisteredInitialization)
    item.initialization = operation
    operation.__init__(coordinator, item, programs=programs, _key=coordinator._context_key)
    coordinator._state(item, CoordinatorState.INITIALIZING, "mount-control")
