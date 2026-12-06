"""Read and reconcile the original physical allocation under a protected target inspection."""

from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple

from pydantic import BeforeValidator, Field

from hfcache.job_contract import JobModel
from hfcache.job_effect_protocol import EffectProposal
from hfcache.job_protocol import JobProtocolError, WorkerIdentity, canonical_bytes
from hfcache.models import Sha256, as_tuple
from hfcache.read_database import ReadIndexConstraintError, ReadIndexError, ReadIndexOwnerError
from hfcache.reporting import VerificationReport

if TYPE_CHECKING:
    from hfcache.archive_scope import ArchiveScopeReservation
    from hfcache.job_capacity import CapacityAllocation
    from hfcache.job_controller import JobController
    from hfcache.job_process import PeerProcess
    from hfcache.job_protocol import TargetAttemptScope
    from hfcache.job_recovery import ArtifactDecision, RecoveryCheckpoint
    from hfcache.job_target_execution import PinnedJobRoot
    from hfcache.job_target_recovery import RemoteInspection, WorkerUnitPin
    from hfcache.read_database import ReadIndex, Statement

# The original issuer alone can join its kernel holds to the durable recovery record.
# ruff: noqa: SLF001, PLC0415


class PhysicalInspection(JobModel):
    proposal: EffectProposal
    prepared_json: Annotated[str, Field(max_length=4096)] | None
    prepared_digest: Sha256 | None
    authorized: bool
    children: Annotated[
        tuple[WorkerIdentity, ...], BeforeValidator(as_tuple), Field(max_length=2)
    ] = ()


class WorkspaceObservation(JobModel):
    state: Literal["absent", "closed", "partial", "uncertain", "verified_readonly", "published"]
    plan_digest: Sha256
    receipt_digest: Sha256 | None
    evidence_digest: Sha256


def physical_inspection(index: ReadIndex, attempt_id: str) -> PhysicalInspection | None:
    from hfcache.job_capacity import (
        read_allocation,
        read_leaves,
        read_pins,
        read_plan,
        read_prepared,
    )

    allocation = read_allocation(index, attempt_id)
    if allocation is None:
        return None
    raw = read_plan(index, attempt_id)
    if allocation.released or allocation.hashes < 1 or raw is None:
        raise JobProtocolError
    proposal = EffectProposal.model_validate_json(raw)
    if proposal.plan_digest != allocation.plan_digest or canonical_bytes(proposal) != raw.encode():
        raise JobProtocolError
    prepared = read_prepared(index, attempt_id)
    if prepared is not None and hashlib.sha256(prepared[1].encode()).hexdigest() != prepared[0]:
        raise JobProtocolError
    return PhysicalInspection(
        proposal=proposal,
        prepared_digest=prepared[0] if prepared is not None else None,
        prepared_json=prepared[1] if prepared is not None else None,
        authorized=bool(read_pins(index, attempt_id)),
        children=tuple(
            WorkerIdentity.model_validate_json(leaf.child_json)
            for leaf in read_leaves(index, attempt_id)
        ),
    )


def observe_workspace(
    root: PinnedJobRoot,
    effect: PhysicalInspection,
    domain_run_id: str,
    decision: ArtifactDecision | None = None,
) -> WorkspaceObservation:
    from hfcache.errors import HfcacheError
    from hfcache.job_effect_protocol import EffectPreparationReceipt
    from hfcache.scoped_preparation import ScopedVerifyPlan, decode_plan
    from hfcache.scoped_publication_recovery import inspect_joined_publication
    from hfcache.scoped_workspace import inspect_scoped_workspace

    verify_plan = None
    receipt_bytes = effect.prepared_json.encode() if effect.prepared_json is not None else None
    if receipt_bytes is not None:
        receipt = EffectPreparationReceipt.model_validate_json(receipt_bytes)
        if (
            receipt.plan_digest != effect.proposal.plan_digest
            or canonical_bytes(receipt) != receipt_bytes
            or hashlib.sha256(receipt_bytes).hexdigest() != effect.prepared_digest
        ):
            raise JobProtocolError
        if (
            effect.proposal.publication_enrollment is not None
            and effect.authorized
            and decision is not None
        ):
            try:
                evidence = inspect_joined_publication(
                    root, effect.proposal, receipt, domain_run_id, decision
                )
            except OSError, ValueError, HfcacheError:
                pass
            else:
                return WorkspaceObservation(
                    state="published",
                    plan_digest=receipt.plan_digest,
                    receipt_digest=receipt.digest,
                    evidence_digest=evidence,
                )
        if receipt.verify_plan is not None:
            plan = decode_plan(receipt.verify_plan.encode(), expected_digest=receipt.plan_digest)
            if not isinstance(plan, ScopedVerifyPlan):
                raise JobProtocolError
            verify_plan = plan
    observed = inspect_scoped_workspace(
        root,
        effect.proposal,
        domain_run_id=domain_run_id,
        receipt_digest=effect.prepared_digest,
        verify_plan=verify_plan,
        verify_receipt=receipt_bytes if verify_plan is not None else None,
        no_authorization=not effect.authorized,
    )
    if observed.plan_digest != effect.proposal.plan_digest:
        raise JobProtocolError
    return WorkspaceObservation(
        state=observed.state,
        plan_digest=observed.plan_digest,
        receipt_digest=observed.receipt_digest,
        evidence_digest=observed.evidence_digest,
    )


def reconcile_scoped_preparation(
    effect: PhysicalInspection,
    workspace: WorkspaceObservation,
    decision: ArtifactDecision,
    *,
    transactions: tuple[str, ...],
    checkpoints: tuple[RecoveryCheckpoint, ...],
) -> ArtifactDecision:
    """A closed private spool has its own authority, before any publication right."""
    if workspace.plan_digest != effect.proposal.plan_digest:
        raise JobProtocolError
    proposal = effect.proposal
    evidence = {**decision.evidence, "scoped_workspace": workspace.model_dump(mode="json")}
    if (
        decision.disposition == "hold"
        and decision.evidence.get("reason")
        in {"legacy_recovery_required", "cancel_expected_refs_unknown"}
        and not decision.report
        and not decision.publications
        and proposal.publication_enrollment is None
        and workspace.state == "closed"
        and effect.authorized
        and effect.prepared_digest is not None
        and workspace.receipt_digest == effect.prepared_digest
        and proposal.phase == "transfer"
        and transactions == (proposal.transaction_id,)
        and checkpoints
        and all(
            c.checkpoint.phase == "transferring" and c.checkpoint.commit_sha == proposal.commit_sha
            for c in checkpoints
        )
    ):
        # The ordinary journal has only staging_created. This observer additionally
        # verified the private spool and the lack of outputs at this SHA. Original
        # process, leaf and observer retirement are still required at the controller.
        return replace(
            decision,
            disposition="retry_ready",
            evidence={
                **evidence,
                "reason": "closed_private_preparation",
                "abandoned_private_transaction": proposal.transaction_id,
                "cleanup_needed": True,
            },
        )
    return replace(decision, evidence=evidence)


def qualify_stopped_effect(  # noqa: PLR0911 - each incomplete observation retains the allocation
    controller: JobController,
    scope: TargetAttemptScope,
    remote: RemoteInspection,
    decision: ArtifactDecision,
    inspection: PhysicalInspection,
) -> ArtifactDecision:
    from hfcache.job_capacity import read_leaves, read_pins
    from hfcache.job_effect_protocol import EffectPreparationReceipt

    observed = WorkspaceObservation.model_validate(decision.evidence.get("scoped_workspace"))
    pins = read_pins(controller.index, scope.attempt_id)
    leaves = read_leaves(controller.index, scope.attempt_id)
    expected = "closed" if inspection.proposal.phase == "transfer" else "verified_readonly"
    if (
        inspection.proposal.phase == "verify"
        and observed.state == "verified_readonly"
        and (
            decision.disposition != "complete"
            or not isinstance(decision.report, VerificationReport)
            or decision.report_path is None
            or decision.publications
        )
    ):
        return replace(decision, disposition="hold")
    if inspection.proposal.publication_enrollment is not None:
        expected = "published"
        if inspection.prepared_json is not None:
            receipt = EffectPreparationReceipt.model_validate_json(inspection.prepared_json)
            joined = {leaf.phase: leaf.receipt_digest for leaf in leaves}
            if (
                decision.disposition != "complete"
                or receipt.scope != scope
                or receipt.digest != inspection.prepared_digest
                or receipt.publication is None
                or receipt.publication.enrollment != inspection.proposal.publication_enrollment
                or pins.get("transfer") != receipt.publication.challenge
                or set(joined) != {"transfer", "hash"}
                or receipt.joins != (joined["transfer"], joined["hash"])
            ):
                return replace(decision, disposition="hold")
    if (
        observed.plan_digest != inspection.proposal.plan_digest
        or bool(pins) != inspection.authorized
        or not (
            (
                observed.state == "absent"
                and (
                    inspection.proposal.publication_enrollment is None
                    or decision.disposition == "retry_ready"
                )
                and not pins
                and not leaves
                and not inspection.prepared_json
            )
            or (
                observed.state == expected
                and pins
                and inspection.prepared_digest
                and observed.receipt_digest == inspection.prepared_digest
            )
        )
    ):
        return replace(decision, disposition="hold")
    remote.owner()
    origin = controller.recovery_origin(scope.attempt_id)
    with controller._mutex:
        original = controller._peers.get(scope.attempt_id)
        if (
            original is None
            or original.identity != origin.worker
            or not original.original_group_exited()
        ):
            return replace(decision, disposition="hold")
    observed_stops = remote.stopped_members(scope)
    if (
        len(observed_stops) != 1 + len(leaves)
        or observed_stops[0].worker != origin.worker
        or remote.witness.worker != origin.worker
    ):
        return replace(decision, disposition="hold")
    proof, *children = observed_stops
    descendants = []
    for leaf, retired in zip(leaves, children, strict=True):
        child = WorkerIdentity.model_validate_json(leaf.child_json)
        if WorkerIdentity.model_validate_json(leaf.parent_json) != proof.worker:
            return replace(decision, disposition="hold")
        if retired.worker != child or leaf.state != "joined" or leaf.receipt_digest is None:
            return replace(decision, disposition="hold")
        descendants.append({"leaf": asdict(leaf), "stop": retired.model_dump(mode="json")})
    actors = {
        "scope": scope.model_dump(mode="json"),
        "origin": origin.model_dump(mode="json"),
        "stop": proof.model_dump(mode="json"),
        "leaves": descendants,
        "grant": remote.witness.digest,
        "workspace": observed.model_dump(mode="json"),
        "pins": pins,
    }
    return replace(
        decision,
        evidence={
            **decision.evidence,
            "plan_digest": observed.plan_digest,
            "capacity_pins": pins,
            "capacity_leaves": {leaf.phase: leaf.challenge for leaf in leaves},
            "effect_stop": actors,
            "effect_stop_digest": hashlib.sha256(canonical_bytes(actors)).hexdigest(),
        },
    )


class RecoveryRecord(NamedTuple):
    """The exact original decision submitted in the stopped-attempt SQL unit."""

    recovery_id: str
    job_id: str
    attempt_id: str
    controller_incarnation_id: str
    disposition: str
    stop_proof_digest: str
    fencing_digest: str
    fencing_json: str
    proof_digest: str
    proof_json: str
    created_at: str


@dataclass(frozen=True, slots=True)
class PhysicalRecovery:
    """Process-local confirmation of one inspected decision under its original custody."""

    controller: JobController
    reservation: ArchiveScopeReservation
    observer: RemoteInspection
    worker: PeerProcess
    unit: WorkerUnitPin
    allocation: CapacityAllocation
    record: RecoveryRecord
    effect_stop_digest: str

    def committed(self) -> bool:
        scope = self.reservation.scope
        stopped = self.observer.stopped_members(scope)
        if (
            self.observer.recovery is not self
            or self.controller._reservations.get(scope.attempt_id) is not self.reservation
            or self.controller._peers.get(scope.attempt_id) is not self.worker
            or self.controller._origin_pins.get(scope.attempt_id) is not self.unit
            or self.record.controller_incarnation_id != self.controller.controller_incarnation_id
            or (self.record.job_id, self.record.attempt_id) != (scope.job_id, scope.attempt_id)
            or self.observer.witness.grant.attempt_id != scope.attempt_id
            or not stopped
            or stopped[0].worker != self.worker.identity
            or self.unit.origin.worker != self.worker.identity
            or self.observer.witness.worker != self.worker.identity
        ):
            raise JobProtocolError
        rows = self.controller._query(
            "SELECT a.state,s.proof_digest,r.* FROM job_attempts a "
            "JOIN execution_control c ON c.current_incarnation_id=a.controller_incarnation_id "
            "AND c.execution_id=a.execution_id "
            "JOIN job_stop_evidence s USING(attempt_id) "
            "LEFT JOIN job_recovery_records r USING(attempt_id) WHERE a.attempt_id=? "
            "AND a.job_id=? AND a.execution_id=? AND a.worker_incarnation_id=? AND a.epoch=?",
            (
                scope.attempt_id,
                scope.job_id,
                scope.execution_id,
                scope.worker_incarnation_id,
                scope.epoch,
            ),
        )
        if len(rows) != 1 or rows[0][1] != self.record.stop_proof_digest:
            raise JobProtocolError
        if rows[0][0] == "uncertain" and rows[0][2] is None:
            return False
        if rows[0][0] != "stopped" or rows[0][2:] != self.record:
            raise JobProtocolError
        return True

    def commit(self, units: tuple[Statement, ...]) -> bool:
        # The transaction can have reached COMMIT even when the writer future failed.
        try:
            self.controller._write(units)
        except ReadIndexConstraintError, ReadIndexOwnerError:
            self.observer.recovery = None
            raise
        except ReadIndexError:
            if self.committed():
                return True
            raise
        return self.committed()

    def retire(self) -> None:
        from hfcache.job_capacity import read_allocation, retirement_units

        if (
            not self.observer.effect_observer_joined
            or not self.worker.original_group_exited()
            or not self.controller.target_registration_current()
            or not self.committed()
        ):
            raise JobProtocolError
        self.unit.require_retired()
        previous = self.allocation
        units = retirement_units(
            self.reservation.scope,
            expected_revision=previous.revision,
            plan_digest=previous.plan_digest,
            effect_stop_digest=self.effect_stop_digest,
            recovery_id=self.record.recovery_id,
            controller_incarnation_id=self.record.controller_incarnation_id,
        )
        receipt = units[-1]
        expected = ((previous.revision + 1,),)
        if self.controller._query(receipt.sql, receipt.parameters) == expected:
            return
        if read_allocation(self.controller.index, previous.attempt_id) != previous:
            raise JobProtocolError
        try:
            self.controller._write(units)
        except ReadIndexConstraintError, ReadIndexOwnerError:
            raise
        except ReadIndexError:
            if self.controller._query(receipt.sql, receipt.parameters) == expected:
                return
            raise
        if self.controller._query(receipt.sql, receipt.parameters) != expected:
            raise JobProtocolError

    def settle(self) -> None:
        """Only the joining handler can retry, with the observer pidfd and cgroup still held."""
        retried = False
        while True:
            self.observer.transition.validate()
            try:
                if self.committed():
                    self.controller.release_origin(
                        self.record.attempt_id, joined_observer=self.observer
                    )
            except ReadIndexConstraintError, ReadIndexOwnerError:
                raise
            except ReadIndexError as error:
                # An ambiguous write can also have stopped before COMMIT. Re-enter
                # through the exact immutable receipt and still-retained kernel owners.
                if retried and not all(p.code == "HFAPI009" for p in error.problems):
                    raise
                retried = True
                time.sleep(0.2)
            else:
                return
