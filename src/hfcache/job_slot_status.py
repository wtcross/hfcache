"""Root-only observation of one commissioned birth's original SQL and kernel settlement."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Literal

from hfcache.authority_fencing import CgroupFenceProvider
from hfcache.job_contract import JobModel
from hfcache.job_effect_activation import require_activation
from hfcache.job_effect_enrollment import EffectEnrollment, _slot_records
from hfcache.job_protocol import JobProtocolError, WorkerIdentity, canonical_bytes
from hfcache.job_target import AttemptTarget
from hfcache.models import RunIdField, Sha256  # noqa: TC001 - runtime Pydantic fields

if TYPE_CHECKING:
    from hfcache.job_controller import JobController
    from hfcache.job_effect_admission import JobEffectDispatcher

# This read joins the issuing controller's retained pins to its own append-only evidence.
# ruff: noqa: SLF001


class SlotLookup(JobModel):
    action: Literal["observe_slot_retirement"]
    execution_id: RunIdField
    worker: WorkerIdentity
    enrollment_sha256: Sha256
    challenge: RunIdField

    @property
    def digest(self) -> str:
        return hashlib.sha256(canonical_bytes(self)).hexdigest()


class SlotStatus(JobModel):
    request_digest: Sha256
    attempt_id: RunIdField
    state: Literal["observe", "settling", "released"]
    retirement: Sha256 | None
    dispatch: bool


_ORIGINAL = """SELECT a.attempt_id, a.state, p.released, p.remaining, g.target_id, g.archive_id,
    g.spec_version, g.snapshot_digest, t.effect_stop_digest
    FROM job_attempts a JOIN job_scoped_grants g USING(attempt_id)
    JOIN job_capacity_allocations p USING(attempt_id)
    LEFT JOIN job_recovery_records r ON r.attempt_id=a.attempt_id AND
        r.controller_incarnation_id=a.controller_incarnation_id AND
        r.disposition IN ('adopted','cancelled','retry_ready')
    LEFT JOIN job_capacity_retirements t ON t.attempt_id=a.attempt_id AND
        t.recovery_id=r.recovery_id AND t.plan_digest=p.plan_digest AND
        t.effect_stop_digest=r.proof_json->>'$.effect_stop_digest'
    WHERE a.worker_incarnation_id=? AND a.execution_id=? AND a.controller_incarnation_id=?
    LIMIT 2"""


def _allocation_status(
    controller: JobController, dispatcher: JobEffectDispatcher, request: SlotLookup
) -> tuple[SlotStatus, AttemptTarget]:
    worker = request.worker
    rows = controller._query(
        _ORIGINAL,
        (worker.instance_id, request.execution_id, controller.controller_incarnation_id),
    )
    if len(rows) != 1:
        raise JobProtocolError
    aid, status, released, remaining, target_id, archive, version, snapshot, proof = rows[0]
    attempt = controller._attempt(aid)
    if attempt is None or controller._worker_identity(attempt) != worker:
        raise JobProtocolError
    held = (
        aid in controller._reservations,
        aid in controller._origin_pins,
        aid in dispatcher.active,
        aid in controller._peers,
    )
    if status == "stopped":
        if released == 1 and remaining == 0 and proof is not None and not any(held):
            state = "released"
        elif all(held):
            state = "settling"
        else:
            raise JobProtocolError
    else:
        if released or proof is not None or not all(held):
            raise JobProtocolError
        origin = controller.recovery_origin(aid)
        if origin.worker != worker or origin.worker_cgroup != dispatcher.active[aid].unit:
            raise JobProtocolError
        state = "observe"
    dispatch = (
        state == "released"
        and controller._control()[2] == "running"
        and not controller._handover_held()
    )
    target = AttemptTarget(
        target_id=target_id, archive_id=archive, spec_version=version, snapshot_digest=snapshot
    )
    return SlotStatus(
        request_digest=request.digest,
        attempt_id=aid,
        state=state,
        retirement=proof,
        dispatch=dispatch,
    ), target


def slot_status(controller: JobController, request: SlotLookup) -> SlotStatus:
    owner, native, dispatcher = (
        controller._scope_owner,
        controller.native_targets,
        controller._effects,
    )
    if (
        owner is None
        or native is None
        or dispatcher is None
        or controller.recovery_qualification is None
        or controller._closed
        or not controller.target_registration_current()
        or controller._scope_mode()
        != ("scoped", request.execution_id, controller.controller_incarnation_id)
    ):
        raise JobProtocolError
    worker = request.worker
    source, public = _slot_records(
        native.settings.state_directory, f"effect-slot-{worker.pid}-{worker.start_ticks}.json"
    )
    enrolled = EffectEnrollment.from_record(source.body)
    if (
        not enrolled.separate_unit
        or enrolled.slot.process != worker
        or enrolled.issuer != owner.identity.process
        or request.execution_id != enrolled.execution_id
        or request.execution_id != controller.binding.execution_id
        or hashlib.sha256(source.body).hexdigest() != request.enrollment_sha256
    ):
        raise JobProtocolError
    provider = CgroupFenceProvider(
        controller.recovery_qualification, identity_digest=native.settings.selection_digest
    )
    provider.validate_profile()
    if (enrolled.selection_digest, enrolled.qualification_digest) != (
        native.settings.selection_digest,
        provider.qualification_digest,
    ):
        raise JobProtocolError
    with controller._mutex:
        reply, target = _allocation_status(controller, dispatcher, request)
    owner.revalidate()
    require_activation(native, provider, request.execution_id, enrolled.activation_digest, target)
    source.validate()
    public.validate()
    return reply
