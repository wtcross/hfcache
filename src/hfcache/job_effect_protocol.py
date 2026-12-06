"""Private native planner, sealed effect claim and original producer pin exchange (decision 184)."""

import hashlib
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.archive_scope_identity import ArchiveCustodyIdentity  # noqa: TC001
from hfcache.job_contract import JobModel
from hfcache.job_identity import specification_digest
from hfcache.job_models import TargetLibraryIntent, TargetVerificationIntent
from hfcache.job_protocol import (
    ControllerBinding,
    JobLease,
    JobProtocolError,
    TargetAttemptScope,
    WorkerIdentity,
    WorkerRole,
    canonical_bytes,
)
from hfcache.job_scoped_protocol import ScopedClaimed, ScopedPreparationGrant, WorkerScopedClaim
from hfcache.job_target import NativeTargetRegistration, TargetExecutionFacts  # noqa: TC001
from hfcache.models import (
    CommitShaField,
    PublicationIdField,
    RunIdField,
    Sha256,
    TransactionIdField,
    as_tuple,
)
from hfcache.storage_models import storage_spec_digest


def _version_number(value: object) -> int:
    if type(value) is not int:
        message = "unsupported scoped effect protocol"
        raise ValueError(message)
    return value


_MAX_RECEIPT = 4096
EffectVersion = Annotated[Literal[4], BeforeValidator(_version_number)]
PublicationVersion = Annotated[Literal[5], BeforeValidator(_version_number)]
Quantity = Annotated[int, Field(strict=True, ge=0, lt=2**63)]
EffectPhase = Literal["transfer", "hash", "verify"]


class _EffectRequest(JobModel):
    schema_version: EffectVersion
    role: WorkerRole
    worker: WorkerIdentity
    binding: ControllerBinding
    target_profile: NativeTargetRegistration
    owner: ArchiveCustodyIdentity
    publication_enrollment: Sha256 | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def original(self) -> Self:
        if (
            self.owner.process.instance_id != self.binding.execution_id
            or self.owner.selection_digest != self.target_profile.selection_digest
            or self.worker.boot_id != self.owner.process.boot_id
            or self.worker.pid == self.owner.process.pid
            or (self.publication_enrollment is not None and self.role != "writer")
        ):
            message = "effect request differs from the original selected execution"
            raise ValueError(message)
        return self


class WorkerEffectPlan(_EffectRequest):
    action: Literal["plan_effect"]
    expected_ticket_id: RunIdField | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class EffectPlanningTicket(JobModel):
    schema_version: EffectVersion
    outcome: Literal["plan"]
    ticket_id: RunIdField
    job_id: RunIdField
    domain_run_id: RunIdField
    intent_digest: Sha256
    request: WorkerEffectPlan
    storage: TargetExecutionFacts
    intent: TargetLibraryIntent | TargetVerificationIntent
    capacity_revision: Quantity

    @model_validator(mode="after")
    def original_target(self) -> Self:
        intent, spec = self.intent, self.storage.spec
        if (
            (
                intent.target_id,
                intent.archive_id,
                intent.storage_spec_version,
                intent.storage_snapshot_digest,
            )
            != (spec.target_id, spec.archive_id, spec.spec_version, storage_spec_digest(spec))
            or self.request.expected_ticket_id is not None
            or specification_digest(intent.model_dump(mode="json")) != self.intent_digest
            or (self.request.role == "verifier") != isinstance(intent, TargetVerificationIntent)
            or (
                isinstance(intent, TargetLibraryIntent)
                and (intent.command != "sync" or len(intent.entries) != 1)
            )
        ):
            message = "effect planning requires one matching native repository"
            raise ValueError(message)
        return self

    def require_request(self, request: WorkerEffectPlan) -> None:
        """Match an offer or refresh to the original request and named ticket."""
        if request.expected_ticket_id is not None:
            if request.expected_ticket_id != self.ticket_id:
                raise JobProtocolError
            request = request.model_copy(update={"expected_ticket_id": None})
        if request != self.request:
            raise JobProtocolError


class EffectProposal(JobModel):
    phase: Literal["transfer", "verify"]
    publication_enrollment: Sha256 | None = Field(default=None, exclude_if=lambda v: v is None)
    intent_digest: Sha256
    plan_digest: Sha256
    commit_sha: CommitShaField
    transaction_id: TransactionIdField | None
    publication_id: PublicationIdField | None
    manifest_sha256: Sha256 | None
    workspace_bytes: Quantity
    download_bytes: Quantity
    staging_bytes: Quantity
    margin_bytes: Quantity
    reserve_bytes: Quantity
    total_bytes: Quantity
    allocation_unit: Annotated[int, Field(strict=True, gt=0, lt=2**63)]
    root_device: Quantity
    root_inode: Annotated[int, Field(strict=True, gt=0, lt=2**64)]
    free_bytes: Quantity
    file_slots: Annotated[int, Field(strict=True, ge=0, le=256)]
    hash_slots: Annotated[int, Field(strict=True, ge=0, le=256)]
    capacity_revision: Quantity

    @model_validator(mode="after")
    def phase_resources(self) -> Self:
        if self.phase == "transfer":
            valid = self.transaction_id is not None and self.file_slots > 0 and self.hash_slots > 0
        else:
            valid = (
                self.transaction_id is None
                and self.publication_id is not None
                and self.manifest_sha256 is not None
                and self.hash_slots > 0
                and self.file_slots == 0
                and self.download_bytes == 0
                and self.publication_enrollment is None
            )
        if not valid or self.free_bytes > self.total_bytes:
            message = "effect proposal lacks the phase identity or resource allocation"
            raise ValueError(message)
        return self


class WorkerEffectDecline(_EffectRequest):
    action: Literal["decline_effect"]
    ticket_id: RunIdField
    reason: Literal["capacity_unknown", "target_unavailable", "requires_exclusive"]


class WorkerEffectClaim(_EffectRequest):
    action: Literal["claim_effect"]
    ticket_id: RunIdField
    proposal: EffectProposal

    def require_ticket(self, ticket: EffectPlanningTicket) -> None:
        if (
            self.model_dump(exclude={"proposal", "action", "ticket_id"})
            != ticket.request.model_dump(exclude={"action"})
            or self.ticket_id != ticket.ticket_id
            or self.proposal.intent_digest != ticket.intent_digest
            or self.proposal.capacity_revision != ticket.capacity_revision
            or self.proposal.publication_enrollment != self.publication_enrollment
            or (self.proposal.phase == "verify") != (self.role == "verifier")
        ):
            raise JobProtocolError

    def preparation_request(self) -> WorkerScopedClaim:
        """Reuse the established immutable intent comparison inside effect admission."""
        return WorkerScopedClaim(
            schema_version=3,
            progress_version=1,
            recovery_version=1,
            action="claim_scoped",
            role=self.role,
            worker=self.worker,
            binding=self.binding,
            owner=self.owner,
            target_profile=self.target_profile,
        )


class EffectClaimed(JobModel):
    schema_version: EffectVersion
    outcome: Literal["claimed_effect"]
    lease: JobLease
    grant: ScopedPreparationGrant
    proposal: EffectProposal
    ticket_id: RunIdField

    def require_request(self, request: WorkerEffectClaim) -> None:
        prepared = ScopedClaimed.for_lease(self.lease, request.preparation_request())
        if (
            self.ticket_id != request.ticket_id
            or self.proposal != request.proposal
            or self.grant != prepared.grant
            or (
                self.proposal.phase == "verify"
                and (
                    self.proposal.commit_sha != self.grant.commit_sha
                    or self.proposal.publication_id != self.grant.publication_id
                )
            )
        ):
            raise JobProtocolError


class EffectWait(JobModel):
    schema_version: EffectVersion
    outcome: Literal["idle"]
    reason: Literal[
        "empty",
        "busy",
        "paused",
        "draining",
        "authorization",
        "target_unavailable",
        "repository_busy",
        "resource_wait",
        "capacity_wait",
        "capacity_changed",
        "capacity_unknown",
        "reconciliation",
        "requires_exclusive",
    ]


class WorkerEffectPins(JobModel):
    schema_version: EffectVersion
    action: Literal["effect_pins"]
    role: WorkerRole
    scope: TargetAttemptScope
    capability: Sha256 = Field(repr=False)
    phase: EffectPhase
    intent_digest: Sha256
    plan_digest: Sha256
    challenge: RunIdField


class EffectPinReceipt(JobModel):
    schema_version: EffectVersion
    scope: TargetAttemptScope
    phase: EffectPhase
    intent_digest: Sha256
    plan_digest: Sha256
    challenge: RunIdField
    state: Literal["sealed", "confirmed"]


EffectPlanReply = EffectPlanningTicket | EffectWait
EffectClaimReply = EffectClaimed | EffectWait


class WorkerEffectSample(JobModel):
    schema_version: EffectVersion
    action: Literal["effect_sample"]
    role: WorkerRole
    scope: TargetAttemptScope
    capability: Sha256 = Field(repr=False)
    plan_digest: Sha256


class EffectSampleReply(JobModel):
    schema_version: EffectVersion
    scope: TargetAttemptScope
    plan_digest: Sha256
    revision: Quantity
    capacity_revision: Quantity


class WorkerEffectCapacity(JobModel):
    schema_version: EffectVersion
    action: Literal["effect_capacity"]
    role: WorkerRole
    scope: TargetAttemptScope
    capability: Sha256 = Field(repr=False)
    plan_digest: Sha256
    revision: Quantity
    capacity_revision: Quantity
    phase: EffectPhase
    remaining_bytes: Quantity
    free_bytes: Quantity
    total_bytes: Quantity
    reserve_bytes: Quantity
    root_device: Quantity
    root_inode: Annotated[int, Field(strict=True, gt=0, lt=2**64)]
    allocation_unit: Annotated[int, Field(strict=True, gt=0, lt=2**63)]


class EffectCapacityAck(JobModel):
    schema_version: EffectVersion
    scope: TargetAttemptScope
    plan_digest: Sha256
    prior_revision: Quantity
    revision: Quantity
    remaining_bytes: Quantity


class EffectResampleReply(JobModel):
    schema_version: EffectVersion
    outcome: Literal["resample"]
    scope: TargetAttemptScope
    plan_digest: Sha256
    revision: Quantity
    capacity_revision: Quantity


EffectResizeReply = EffectCapacityAck | EffectResampleReply


def require_resize_reply(reply: EffectResizeReply, request: WorkerEffectCapacity) -> None:
    if reply.scope != request.scope or reply.plan_digest != request.plan_digest:
        raise JobProtocolError
    if isinstance(reply, EffectResampleReply):
        if (
            reply.revision != request.revision
            or reply.capacity_revision <= request.capacity_revision
        ):
            raise JobProtocolError
    elif (
        reply.prior_revision != request.revision
        or reply.revision != request.revision + 1
        or reply.remaining_bytes != request.remaining_bytes
    ):
        raise JobProtocolError


class WorkerEffectOwner(JobModel):
    schema_version: EffectVersion
    action: Literal["authorize_effect_slot"]
    owner: ArchiveCustodyIdentity
    executor: WorkerIdentity
    worker: WorkerIdentity
    grant: WorkerEffectPins

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if (
            self.worker.instance_id != self.grant.scope.worker_incarnation_id
            or self.worker.boot_id != self.executor.boot_id
            or self.worker.pid == self.executor.pid
        ):
            message = "target owner and original effect slot must be distinct authenticated births"
            raise ValueError(message)
        return self


class EffectOwnerAck(JobModel):
    schema_version: EffectVersion
    scope: TargetAttemptScope
    phase: EffectPhase
    plan_digest: Sha256
    challenge: RunIdField
    executor: WorkerIdentity
    worker: WorkerIdentity

    @classmethod
    def for_request(cls, request: WorkerEffectOwner) -> Self:
        g = request.grant
        return cls(
            schema_version=4,
            scope=g.scope,
            phase=g.phase,
            plan_digest=g.plan_digest,
            challenge=g.challenge,
            executor=request.executor,
            worker=request.worker,
        )


class WorkerEffectLeaf(JobModel):
    schema_version: EffectVersion
    action: Literal["effect_leaf"]
    role: WorkerRole
    scope: TargetAttemptScope
    parent: WorkerIdentity
    child: WorkerIdentity
    phase: EffectPhase
    intent_digest: Sha256
    plan_digest: Sha256
    challenge: RunIdField

    @model_validator(mode="after")
    def origin(self) -> Self:
        if (
            self.parent.instance_id != self.scope.worker_incarnation_id
            or self.child.pid == self.parent.pid
            or self.child.instance_id == self.parent.instance_id
            or (self.parent.boot_id, self.parent.uid) != (self.child.boot_id, self.child.uid)
            or (self.phase == "verify") != (self.role == "verifier")
        ):
            message = "effect leaf differs from its admitted parent and role"
            raise ValueError(message)
        return self


class WorkerEffectArm(JobModel):
    schema_version: EffectVersion
    action: Literal["arm_effect_leaf"]
    leaf: WorkerEffectLeaf
    slot: WorkerEffectPins


class WorkerEffectJoined(JobModel):
    schema_version: EffectVersion
    action: Literal["join_effect_leaf"]
    leaf: WorkerEffectLeaf
    slot: WorkerEffectPins


class EffectLeafAck(JobModel):
    schema_version: EffectVersion
    leaf: WorkerEffectLeaf
    state: Literal["armed", "sealed", "confirmed", "joined"]


class PublicationAuthorization(JobModel):
    enrollment: Sha256
    challenge: RunIdField


class EffectPreparationReceipt(JobModel):
    scope: TargetAttemptScope
    intent_digest: Sha256
    plan_digest: Sha256
    phase: Literal["transfer", "verify"]
    publication: PublicationAuthorization | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    transaction_id: TransactionIdField | None
    publication_id: PublicationIdField | None
    joins: Annotated[
        tuple[Sha256, ...], BeforeValidator(as_tuple), Field(min_length=1, max_length=2)
    ]
    transferred_bytes: Quantity
    hashed_bytes: Quantity
    hashed_objects: Quantity
    findings_count: Quantity
    findings_digest: Sha256
    allocator_identity: Sha256
    domain_result_digest: Sha256
    verify_plan: Annotated[str, Field(min_length=2, max_length=4096)] | None

    @model_validator(mode="after")
    def bounded(self) -> Self:
        verify = self.phase == "verify"
        if (
            len(canonical_bytes(self.model_dump(mode="json"))) > _MAX_RECEIPT
            or len(self.joins) != (1 if verify else 2)
            or len(set(self.joins)) != len(self.joins)
            or (self.verify_plan is not None) != verify
            or (self.publication_id is not None) != verify
            or (self.transaction_id is None) != verify
            or (verify and self.transferred_bytes != 0)
            or (verify and self.publication is not None)
            or (
                self.verify_plan is not None
                and hashlib.sha256(self.verify_plan.encode()).hexdigest() != self.plan_digest
            )
        ):
            message = "prepared receipt differs from its closed phase or exceeds its storage budget"
            raise ValueError(message)
        return self

    @property
    def digest(self) -> str:
        return hashlib.sha256(canonical_bytes(self)).hexdigest()


class WorkerEffectPrepared(JobModel):
    schema_version: EffectVersion
    action: Literal["effect_prepared"]
    role: WorkerRole
    capability: Sha256 = Field(repr=False)
    receipt: EffectPreparationReceipt


class EffectPreparedAck(JobModel):
    schema_version: EffectVersion
    scope: TargetAttemptScope
    plan_digest: Sha256
    receipt_digest: Sha256


class WorkerAdoptPrepared(JobModel):
    schema_version: PublicationVersion
    action: Literal["adopt_prepared"]
    role: Literal["writer"]
    capability: Sha256 = Field(repr=False)
    receipt: EffectPreparationReceipt

    @model_validator(mode="after")
    def authorized(self) -> Self:
        if self.receipt.publication is None or self.receipt.phase != "transfer":
            message = "joined snapshot adoption requires the original publication enrollment"
            raise ValueError(message)
        return self


class PublicationPermit(JobModel):
    schema_version: PublicationVersion
    outcome: Literal["adopt_prepared"]
    scope: TargetAttemptScope
    plan_digest: Sha256
    receipt_digest: Sha256
    publication: PublicationAuthorization

    @classmethod
    def for_request(cls, request: WorkerAdoptPrepared) -> Self:
        receipt = request.receipt
        if receipt.publication is None:
            raise JobProtocolError
        return cls(
            schema_version=5,
            outcome="adopt_prepared",
            scope=receipt.scope,
            plan_digest=receipt.plan_digest,
            receipt_digest=receipt.digest,
            publication=receipt.publication,
        )
