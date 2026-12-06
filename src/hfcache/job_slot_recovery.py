"""Keep one retired slot's original archive ranges and role owners through observation."""

# This adapter joins the original controller's private kernel pins and dispatcher records.
# ruff: noqa: SLF001

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from typing import TYPE_CHECKING

from hfcache.job_effect_activation import require_activation
from hfcache.job_effect_enrollment import (
    EffectEnrollment,
    _check_actor,
    _slot_records,
    require_role_locks,
    slot_service,
)
from hfcache.job_effect_witness_identity import original_pidfs
from hfcache.job_protocol import JobProtocolError
from hfcache.job_target_recovery import cgroup_path
from hfcache.job_target_state import read_target_execution_facts

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from hfcache.job_controller import JobController
    from hfcache.job_protocol import TargetAttemptScope
    from hfcache.job_target_recovery import GrantWitness

_ISSUER = object()


class StoppedSlotGuard:
    def __init__(
        self,
        controller: JobController,
        scope: TargetAttemptScope,
        check: Callable[[], None],
        *,
        issuer: object,
    ) -> None:
        if issuer is not _ISSUER:
            raise JobProtocolError
        self._controller, self._scope = controller, scope
        self._check: Callable[[], None] | None = check

    def validate(self) -> None:
        if self._check is None:
            raise JobProtocolError
        self._check()

    def require_attempt(self, controller: JobController, scope: TargetAttemptScope) -> None:
        if controller is not self._controller or scope != self._scope:
            raise JobProtocolError
        self.validate()


@contextmanager
def observe_stopped_slot(
    controller: JobController, witness: GrantWitness, selected: Callable[[], None]
) -> Iterator[StoppedSlotGuard]:
    """This capability permits read-only observation for the existing allocated attempt."""
    identifier = witness.grant.attempt_id
    owner, native, dispatcher = (
        controller._scope_owner,
        controller.native_targets,
        controller._effects,
    )
    reservation = controller._reservations.get(identifier)
    unit, worker = controller._origin_pins.get(identifier), controller._peers.get(identifier)
    if (
        owner is None
        or native is None
        or dispatcher is None
        or reservation is None
        or unit is None
        or worker is None
    ):
        raise JobProtocolError
    effect = dispatcher.active.get(identifier)
    if effect is None or effect.unit is None:
        raise JobProtocolError
    scope = reservation.scope
    source, public = _slot_records(
        native.settings.state_directory,
        f"effect-slot-{worker.identity.pid}-{worker.identity.start_ticks}.json",
    )
    enrolled = EffectEnrollment.from_record(source.body)
    origin = unit.origin
    if (
        not enrolled.separate_unit
        or enrolled.issuer != owner.identity.process
        or (enrolled.execution_id, enrolled.qualification_digest, enrolled.selection_digest)
        != (
            scope.execution_id,
            witness.provider.qualification_digest,
            native.settings.selection_digest,
        )
        or enrolled.role != effect.request.role
        or enrolled.publication_digest != effect.request.publication_enrollment
        or effect.request.owner != owner.identity
        or effect.request.worker != enrolled.slot.process
        or (enrolled.supervisor == enrolled.executor) != (enrolled.role == "writer")
        or not (enrolled.slot.process == worker.identity == origin.worker == witness.worker)
        or scope.worker_incarnation_id != worker.identity.instance_id
        or effect.unit != origin.worker_cgroup
        or witness.grant.worker_cgroup != effect.unit
        or (enrolled.slot.cgroup_device, enrolled.slot.cgroup_inode)
        != (origin.worker_cgroup_device, origin.worker_cgroup_inode)
    ):
        raise JobProtocolError
    roles = (
        (enrolled.executor,)
        if enrolled.role == "writer"
        else (enrolled.supervisor, enrolled.executor)
    )
    with ExitStack() as pins:
        retained = pins.enter_context(reservation.inspect_stopped_producer(worker, unit))
        births = [pins.enter_context(original_pidfs(enrolled.issuer, enrolled.issuer_pidfs))]
        births.extend(
            pins.enter_context(original_pidfs(role.process, role.pidfs)) for role in roles
        )

        def current() -> None:
            selected()
            source.validate()
            public.validate()
            for check in births:
                check()
            for role in roles:
                _check_actor(native, witness.provider, role)
            expected = witness.provider.cohort_path / slot_service(
                cgroup_path(enrolled.supervisor.process.pid).name, enrolled.slot_number
            )
            if (
                str(expected) != effect.unit
                or controller._closed
                or controller._scope_owner is not owner
                or controller._reservations.get(identifier) is not reservation
                or controller._origin_pins.get(identifier) is not unit
                or controller._peers.get(identifier) is not worker
                or dispatcher.active.get(identifier) is not effect
                or controller._scope_mode()
                != ("scoped", scope.execution_id, controller.controller_incarnation_id)
                or scope.binding() != controller.binding
                or not controller.target_registration_current()
            ):
                raise JobProtocolError
            retained()

        def check_all() -> None:
            current()
            witness.validate_retirement()
            require_activation(
                native,
                witness.provider,
                scope.execution_id,
                enrolled.activation_digest,
                scope.target,
            )
            require_role_locks(enrolled, witness.provider, current)
            if read_target_execution_facts(controller.index, scope.job_id) != effect.ticket.storage:
                raise JobProtocolError
            current()

        guard = StoppedSlotGuard(controller, scope, check_all, issuer=_ISSUER)
        try:
            guard.validate()
            yield guard
        finally:
            guard._check = None
