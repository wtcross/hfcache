"""Protected ordinary mount input preparation, before any child effect (ADR180)."""

# These objects join private native owners in the protected parent.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.storage_provider_archive_lease_custody import _OriginalArchiveLeaseCustody
from hfcache.storage_provider_bootstrap import ProviderArchiveLease
from hfcache.storage_provider_broker import CoordinatorState, ProtectedProviderCoordinator, _Work
from hfcache.storage_provider_descriptors import _F_DUPFD_QUERY
from hfcache.storage_provider_helper_cgroup import HelperPhase, ProviderHelperCgroup
from hfcache.storage_provider_helper_effect_program import ProtectedHelperEffectProgram
from hfcache.storage_provider_helper_ordinary_mount_program import (
    ProtectedOrdinaryMountEffectProgram,
)
from hfcache.storage_provider_helper_program import FIXED_ROOT_INTERPRETER
from hfcache.storage_provider_helper_stage import _resolve_ipv4
from hfcache.storage_provider_helper_target import ProtectedHelperMountTarget
from hfcache.storage_provider_manager import SystemManagerMountAdapter
from hfcache.storage_provider_nfs4_arguments import NFS4_PROFILE, build_nfs4_mount_arguments
from hfcache.storage_provider_received_intake import ReceivedProviderIntake

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_helper_executor import HelperPreparedExecution
    from hfcache.storage_provider_helper_program import HelperProgramSources
    from hfcache.storage_provider_helper_target import HelperMountTargetFacts, HelperMountTargetLoan
    from hfcache.storage_provider_journal import JournalRecord
    from hfcache.storage_provider_manager import ManagerMountHandle
    from hfcache.storage_provider_manager_ordinary import ManagerOrdinaryMountReservation
    from hfcache.storage_provider_protocol import ProviderNativeReceipt

ORDINARY_EFFECT_POSSIBLE = "ordinary-mount-effect-possible"


class OrdinaryMountPreparationError(ValueError):
    """Fixed refusal for the protected local composition."""

    def __init__(self) -> None:
        super().__init__("provider-ordinary-mount-preparation-unverified")


def _need(condition: object) -> None:
    if not condition:
        raise OrdinaryMountPreparationError


@dataclass(frozen=True, slots=True)
class OrdinaryMountPreparationLoan:
    """Borrowed actual child slots and frozen work bytes."""

    sources: HelperProgramSources
    target: HelperMountTargetLoan
    pin: int
    effect_reader: int
    intake_bytes: bytes
    admission_digest: str
    _donor: int

    @property
    def argv(self) -> tuple[str, ...]:
        """The bare entry refuses until the parent supplies sealed preparation roles."""
        return (
            FIXED_ROOT_INTERPRETER,
            "-I",
            "-S",
            "-B",
            f"/proc/self/fd/{self.sources.stage_fd}",
        )

    @property
    def pass_fds(self) -> tuple[int, ...]:
        return (
            self.sources.configuration_fd,
            self.sources.stage_fd,
            *(source.descriptor for source in self.sources.helpers),
            self.target.descriptor,
            self.pin,
            self.effect_reader,
        )


class ProtectedOrdinaryMountPreparation:
    """Actual active work, readonly program, target and unopened effect gate."""

    def __init__(
        self,
        receiver: ProtectedProviderCoordinator,
        item: _Work,
        *,
        program: ProtectedHelperEffectProgram | ProtectedOrdinaryMountEffectProgram,
        target: ProtectedHelperMountTarget,
        group: ProviderHelperCgroup,
        _key: object,
    ) -> None:
        _need(type(receiver) is ProtectedProviderCoordinator and _key is receiver._context_key)
        _need(type(item) is _Work)
        _need(type(program) in {ProtectedHelperEffectProgram, ProtectedOrdinaryMountEffectProgram})
        _need(type(target) is ProtectedHelperMountTarget and type(group) is ProviderHelperCgroup)
        self._pid = os.getpid()
        self._receiver, self._item = receiver, item
        self._program, self._target, self._group = program, target, group
        self._received, self._lease, self._lease_context = (
            item.received,
            item.lease,
            item.lease_context,
        )
        self._manager = receiver.archive_manager
        self._inputs: tuple[JournalRecord, ManagerMountHandle, HelperMountTargetFacts] | None = None
        self._execution: HelperPreparedExecution | None = None
        self._manager_reservation: ManagerOrdinaryMountReservation | None = None
        self._approved_ipv4: str | None = None
        self._cleanup_program = None
        self._cleanup_program_digest: str | None = None
        self._lent = False
        self._owner()
        with receiver._condition:
            self._require_active()
            _need(item.ordinary_mount is None)
            item.ordinary_mount = self  # Retain even if a protected metadata check fails.
        self._inputs = self._validate_inputs()
        cleanup = getattr(receiver, "_failed_realization_program", None)
        if self._effect_mode and cleanup is not None and self._received is not None:
            from hfcache.storage_provider_failed_realization_stopped import (  # noqa: PLC0415
                _first_realization,
            )

            request = item.message.request
            if request is not None and _first_realization(self._received.context, request):
                with cleanup.borrow_sources() as sources:
                    cleanup._require_current_source_loan(sources)
                    self._cleanup_program_digest = sources.configuration_sha256
                self._cleanup_program = cleanup

    def _require_cleanup_approval(self) -> None:
        program = self._cleanup_program
        if program is None:
            _need(self._cleanup_program_digest is None)
            return
        _need(program is self._receiver._failed_realization_program)
        from hfcache.storage_provider_cgroup import _MAX_NAMES as _MAX_CGROUPS  # noqa: PLC0415
        from hfcache.storage_provider_helper_stage import MAX_HELPER_LAUNCH_BYTES  # noqa: PLC0415
        from hfcache.storage_provider_manifest import (  # noqa: PLC0415
            _MAX_LAUNCH_BYTES,
            _MAX_MANIFEST_BYTES,
            _MAX_NAMES,
        )

        receiver, message = self._receiver, self._item.message
        store, parent = receiver.executor.store, receiver.executor.parent
        stem = f"{message.operation_id}-{message.owner_id}."
        names = {
            stem + suffix
            for suffix in ("validation.json", "launch.json", "failed-realization.json")
        }
        cohorts = {
            f"payload-{message.operation_id}-validate",
            f"helper-{message.operation_id}-unmount-failed-realization",
        }
        with store._mutex, parent._mutex:
            _need(
                parent._active is self._group and len(parent._used) + len(cohorts) <= _MAX_CGROUPS
            )
            _need(cohorts.isdisjoint(parent._used))
            _need(len(store._used) + len(store._reserved) + len(names) <= _MAX_NAMES)
            _need(names.isdisjoint(store._used) and names.isdisjoint(store._reserved))
            store._capacity(
                _MAX_MANIFEST_BYTES + _MAX_LAUNCH_BYTES + MAX_HELPER_LAUNCH_BYTES, files=len(names)
            )
            for name in names:
                try:
                    os.stat(name, dir_fd=store._descriptor, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                raise OrdinaryMountPreparationError

    @contextmanager
    def _initial_cleanup_guard(self) -> Generator[None]:
        """Requalify the approved continuation on both sides of original dispatch sync."""
        program = self._cleanup_program
        self._require_cleanup_approval()
        if program is None:
            yield
            return
        execution, saved = self._execution, self._inputs
        if execution is None or saved is None or execution._launch is None:
            raise OrdinaryMountPreparationError
        with program.borrow_sources() as sources:
            program._require_current_source_loan(sources)
            _need(sources.configuration_sha256 == self._cleanup_program_digest)
            self._program.validate()
            execution._launch.validate_metadata()
            _need(self._target.validate_before_effect() == saved[2])
            yield

    @property
    def _effect_mode(self) -> bool:
        return type(self._program) is ProtectedOrdinaryMountEffectProgram

    def _freeze_effect_address(self) -> None:
        """Derive the frozen address from this already approved server."""
        self._owner()
        saved, reservation = self._inputs, self._manager_reservation
        _need(self._effect_mode and self._approved_ipv4 is None and not self._lent)
        if saved is None or reservation is None:
            raise OrdinaryMountPreparationError
        _need(self._validate_inputs() == saved)
        operation = self._target.operation
        server = operation.server
        if server is None:
            raise OrdinaryMountPreparationError
        addr = _resolve_ipv4(server)
        args = build_nfs4_mount_arguments(operation, addr, profile=NFS4_PROFILE)
        _need(args.action == "realize" and args.purpose == "archive")
        _need(self._validate_inputs() == saved)
        self._approved_ipv4 = addr

    def _owner(self) -> None:
        receiver = self._receiver
        receiver._owner()
        _need(os.getpid() == self._pid)
        _need(threading.current_thread() is receiver._thread)
        _need(threading.get_ident() == receiver._actor_identity)

    def _require_active(self) -> None:
        receiver, item = self._receiver, self._item
        _need(
            receiver._active is item
            and receiver._ledger.work.get(item.message.operation_id) is item
        )
        active = item.state is CoordinatorState.CHECKING or (
            self._effect_mode and item.state is CoordinatorState.ORDINARY_EFFECT
        )
        _need(active and item.native_receipt is None)
        _need(item.received is self._received and item.original is None)
        _need(item.lease is self._lease and item.lease_context is self._lease_context)
        _need(not item.stop_requested and not item.lease_close_attempted)
        _need(item.execution is None and receiver.executor._current is None)

    def _checked_record(
        self, *, terminal_receipt: ProviderNativeReceipt | None = None
    ) -> JournalRecord:
        receiver, item, received = self._receiver, self._item, self._received
        if type(received) is not ReceivedProviderIntake:
            raise OrdinaryMountPreparationError
        listener = received._loop._original_listener
        if listener is None:
            raise OrdinaryMountPreparationError
        _need(receiver._received_intakes.get(id(received)) is received)
        record = receiver._current_journal(item, terminal_receipt=terminal_receipt)
        if record is None or record.context is None:
            raise OrdinaryMountPreparationError
        _need(record.message == received.message)
        _need(record.context.context == received.context)
        _need(record.context.intake_digest == received.intake.digest)
        _need(record.context.peer_binding == received.peer_binding)
        reserve = 2 if terminal_receipt is None else 1
        _need(len(record.events) + reserve <= record.event_limit)
        listener.require_registered_execution(received)
        return record

    def _manager_binding(self) -> ManagerMountHandle:
        receiver, manager, item = self._receiver, self._manager, self._item
        _need(type(manager) is SystemManagerMountAdapter and receiver.archive_manager is manager)
        _need(manager._bootstrap is receiver.bootstrap and manager._scope.purpose == "archive")
        with manager._lock:
            bootstrap = manager._protected_inputs()
            operation = bootstrap.authorize(item.message)
            _need(operation == self._target.operation)
            _, expected = manager._operation(operation)
            retained = manager._retained.get(expected.unit)
            reservation = self._manager_reservation
            if reservation is None:
                # Prepare-only inputs make no host manager claim.
                _need(retained is None)
            else:
                reservation._require_verified(expected)
            _need(expected.unit not in manager._creation_results)
            return expected

    def _reserve_manager(self, *, timeout: float = 5.0) -> ManagerOrdinaryMountReservation:
        """Retain the adapter's prospective ordinary owner before read-only checks."""
        from hfcache.storage_provider_manager_ordinary import (  # noqa: PLC0415
            _reserve_ordinary_mount,
        )

        return _reserve_ordinary_mount(self, timeout=timeout)

    def _validate_inputs(self) -> tuple[JournalRecord, ManagerMountHandle, HelperMountTargetFacts]:
        self._owner()
        receiver, item = self._receiver, self._item
        lease, target, group = self._lease, self._target, self._group
        with receiver._condition:
            self._require_active()
            _need(item.ordinary_mount is self)
        request = item.message.request
        if request is None or type(lease) is not ProviderArchiveLease:
            raise OrdinaryMountPreparationError
        _need(request.action == "realize" and request.target_id != "default")
        _need(
            type(lease._custody) is _OriginalArchiveLeaseCustody and self._lease_context is not None
        )
        _need(lease._bootstrap is self._program.bootstrap is target.bootstrap is receiver.bootstrap)
        _need(target.lease is group._lease is lease and target.phase is HelperPhase.MOUNT_ARCHIVE)
        _need(target.operation.message == group.message == item.message)
        _need(group.scope.phase is HelperPhase.MOUNT_ARCHIVE and group._leader is None)
        _need(group._parent is receiver.executor.parent and group._parent._active is group)
        lease.validate()
        record = self._checked_record()
        if self._effect_mode:
            _need(all(event.receipt.message != ORDINARY_EFFECT_POSSIBLE for event in record.events))
            _need(len(record.events) + 3 <= record.event_limit)
        expected = self._manager_binding()
        self._program.validate()
        facts = target.validate_before_effect()
        _need(facts.mountpoint == expected.mountpoint)
        return record, expected, facts

    def _require_prepared_observation(self, execution: HelperPreparedExecution) -> None:
        """Check the exact actor work and unopened gate after native attestation."""
        self._owner()
        receiver, item, group = self._receiver, self._item, self._group
        saved = self._inputs
        _need(saved is not None and self._lent and group._leader is not None)
        _need(group._parent._active is group and group._gate_launch is self)
        group.effect_gate_descriptor()
        _need(saved is not None and self._checked_record() == saved[0])
        if self._effect_mode:
            _need(saved is not None and self._manager_binding() == saved[1])
        with receiver._condition:
            self._require_active()
            _need(item.ordinary_mount is self and self._execution is execution)

    @contextmanager
    def borrow(self) -> Generator[OrdinaryMountPreparationLoan]:
        """Reserve once and lend only the parent-owned prepared child inputs."""
        self._owner()
        saved, lease, received = self._inputs, self._lease, self._received
        if saved is None or lease is None or received is None:
            raise OrdinaryMountPreparationError
        _need(not self._lent and self._validate_inputs() == saved)
        _need(not self._effect_mode or self._approved_ipv4 is not None)
        admission, _, target_facts = saved
        group, bootstrap = self._group, self._receiver.bootstrap
        with (
            self._program.borrow_sources() as sources,
            self._target.borrow_descriptor() as target,
            lease.borrow_descriptor(bootstrap=bootstrap) as donor,
            group._parent._mutex,
        ):
            self._program._require_current_source_loan(sources)
            _need(sources.interpreter == FIXED_ROOT_INTERPRETER)
            _need(
                target.facts == target_facts
                and group._gate_launch is None
                and group._leader is None
            )
            reader, pin = group.effect_gate_descriptor(), group.inherited_pin_descriptor()
            _need(pin != donor and fcntl.fcntl(pin, _F_DUPFD_QUERY, donor) == 1)
            loan = OrdinaryMountPreparationLoan(
                sources,
                target,
                pin,
                reader,
                received.intake.canonical_bytes,
                admission.digest,
                donor,
            )
            descriptors = loan.pass_fds
            _need(len(descriptors) == len(set(descriptors)) and donor not in descriptors)
            custody = group._gate_custody
            if custody is None:
                raise OrdinaryMountPreparationError
            _need(group._gate_write not in descriptors)
            _need(custody._anchors[group._gate_write] not in descriptors)
            with self._receiver._condition:
                self._require_active()
                group._gate_launch = self
                self._lent = True
            yield loan
            _need(group._gate_launch is self and group._leader is None)
            self._program._require_current_source_loan(sources)
            _need(
                group.effect_gate_descriptor() == reader and group.inherited_pin_descriptor() == pin
            )
            _need(fcntl.fcntl(pin, _F_DUPFD_QUERY, donor) == 1)
        _need(self._validate_inputs() == saved)
