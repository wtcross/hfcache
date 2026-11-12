"""Closed database-owned intent and lifecycle contracts (INV-025, decision 168).

These pure types grant no execution or database capability. The authority profile
must be explicitly selected after migration; legacy receipts are never commands.
"""

import hashlib
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import BeforeValidator, ConfigDict, Field, model_validator

from hfcache.config import RepairConfig, RepositoryConfig, SyncConfig, VerificationConfig
from hfcache.config_models import Retention  # noqa: TC001 - Pydantic validates the annotated type
from hfcache.models import (
    CommitShaField,
    DurableModel,
    RunIdField,
    Sha256,
    VersionedModel,
    as_tuple,
    dump,
)

if TYPE_CHECKING:
    from hfcache.api.operations import OperationReceipt
    from hfcache.reporting import Envelope


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    CANCEL_REQUESTED = "cancel_requested"
    NEEDS_ATTENTION = "needs_attention"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ItemState(StrEnum):
    QUEUED = "queued"
    RESOLVING = "resolving"
    TRANSFERRING = "transferring"
    PREPARED = "prepared"
    PUBLISHING = "publishing"
    RECONCILING = "reconciling"
    NEEDS_ATTENTION = "needs_attention"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AttemptState(StrEnum):
    CLAIMED = "claimed"
    RUNNING = "running"
    STOPPING = "stopping"
    STOPPED = "stopped"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


JOB_TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.QUEUED: frozenset({JobState.RUNNING, JobState.CANCELLED}),
    JobState.RUNNING: frozenset(
        {JobState.CANCEL_REQUESTED, JobState.NEEDS_ATTENTION, JobState.SUCCEEDED, JobState.FAILED}
    ),
    JobState.CANCEL_REQUESTED: frozenset(
        {JobState.NEEDS_ATTENTION, JobState.CANCELLED, JobState.SUCCEEDED, JobState.FAILED}
    ),
    JobState.NEEDS_ATTENTION: frozenset(
        {JobState.RUNNING, JobState.CANCELLED, JobState.SUCCEEDED, JobState.FAILED}
    ),
    JobState.SUCCEEDED: frozenset(),
    JobState.FAILED: frozenset(),
    JobState.CANCELLED: frozenset(),
}

ITEM_TRANSITIONS: dict[ItemState, frozenset[ItemState]] = {
    ItemState.QUEUED: frozenset({ItemState.RESOLVING, ItemState.FAILED, ItemState.CANCELLED}),
    ItemState.RESOLVING: frozenset(
        {
            ItemState.TRANSFERRING,
            ItemState.RECONCILING,
            ItemState.FAILED,
            ItemState.CANCELLED,
            ItemState.NEEDS_ATTENTION,
        }
    ),
    ItemState.TRANSFERRING: frozenset(
        {ItemState.PREPARED, ItemState.FAILED, ItemState.CANCELLED, ItemState.NEEDS_ATTENTION}
    ),
    ItemState.PREPARED: frozenset(
        {ItemState.PUBLISHING, ItemState.RECONCILING, ItemState.NEEDS_ATTENTION}
    ),
    ItemState.PUBLISHING: frozenset({ItemState.RECONCILING, ItemState.NEEDS_ATTENTION}),
    ItemState.RECONCILING: frozenset(
        {ItemState.SUCCEEDED, ItemState.FAILED, ItemState.CANCELLED, ItemState.NEEDS_ATTENTION}
    ),
    # Only reconciliation with stopped-owner/effect proof may leave this state.
    ItemState.NEEDS_ATTENTION: frozenset(
        {
            ItemState.RESOLVING,
            ItemState.TRANSFERRING,
            ItemState.RECONCILING,
            ItemState.FAILED,
            ItemState.CANCELLED,
        }
    ),
    ItemState.SUCCEEDED: frozenset(),
    ItemState.FAILED: frozenset(),
    ItemState.CANCELLED: frozenset(),
}

ATTEMPT_TRANSITIONS: dict[AttemptState, frozenset[AttemptState]] = {
    AttemptState.CLAIMED: frozenset(
        {AttemptState.RUNNING, AttemptState.STOPPED, AttemptState.UNCERTAIN}
    ),
    AttemptState.RUNNING: frozenset(
        {AttemptState.STOPPING, AttemptState.SUCCEEDED, AttemptState.FAILED, AttemptState.UNCERTAIN}
    ),
    AttemptState.STOPPING: frozenset(
        {AttemptState.STOPPED, AttemptState.SUCCEEDED, AttemptState.FAILED, AttemptState.UNCERTAIN}
    ),
    AttemptState.UNCERTAIN: frozenset(
        {AttemptState.STOPPED, AttemptState.SUCCEEDED, AttemptState.FAILED}
    ),
    AttemptState.STOPPED: frozenset(),
    AttemptState.SUCCEEDED: frozenset(),
    AttemptState.FAILED: frozenset(),
}


def require_transition(
    current: JobState | ItemState | AttemptState, target: JobState | ItemState | AttemptState
) -> None:
    """Reject cross-machine and terminal regressions; proof is checked by the owner."""
    if type(current) is not type(target):
        message = "lifecycle states belong to different entities"
        raise ValueError(message)
    if isinstance(current, JobState):
        allowed = target in JOB_TRANSITIONS[current]
    elif isinstance(current, ItemState):
        allowed = target in ITEM_TRANSITIONS[current]
    else:
        allowed = target in ATTEMPT_TRANSITIONS[current]
    if not allowed:
        message = "invalid lifecycle transition"
        raise ValueError(message)


class JobModel(DurableModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class JobVersionedModel(VersionedModel, JobModel):
    pass


class LibraryVersion(JobModel):
    """Immutable admitted product intent, without bootstrap paths or credentials."""

    version: int = Field(strict=True, ge=1)
    repository: RepositoryConfig


class ProductPolicy(JobModel):
    """Nonsecret values frozen for execution; host binding stays in bootstrap."""

    publication_mode: Literal["hardlink", "copy"] = "hardlink"
    maximum_revisions: Retention = 3
    minimum_free_space_gib: int = Field(default=100, strict=True, ge=0, le=1_048_576)
    minimum_free_space_percent: int = Field(default=10, strict=True, ge=0, le=100)
    sync: SyncConfig = SyncConfig()
    verification: VerificationConfig = VerificationConfig()
    repair: RepairConfig = RepairConfig()


class SyncIntent(JobVersionedModel):
    """Executable sync scope is explicit and bounded, never reconstructed from history."""

    namespace: Literal["jobs-v1"]
    command: Literal["sync"]
    authority_digest: Sha256
    policy_version: int = Field(strict=True, ge=1)
    policy: ProductPolicy
    entries: Annotated[
        tuple[LibraryVersion, ...], BeforeValidator(as_tuple), Field(min_length=1, max_length=100)
    ]
    retry_of: RunIdField | None = None

    @model_validator(mode="after")
    def scope(self) -> Self:
        keys = [entry.repository.key for entry in self.entries]
        if len(set(keys)) != len(keys) or any(
            not entry.repository.enabled for entry in self.entries
        ):
            message = "sync intent requires unique enabled entries"
            raise ValueError(message)
        return self


class ResolvedItem(JobVersionedModel):
    """Resolve once before transfer; retries reuse this exact SHA and intent version."""

    job_id: RunIdField
    ordinal: int = Field(strict=True, ge=0, le=99)
    configuration: LibraryVersion
    commit_sha: CommitShaField


class LegacyJobEvidence(JobVersionedModel):
    """History preserves exact identities/uncertainty and has no runnable command."""

    namespace: Literal["legacy-receipt-v1"]
    operation_id: RunIdField
    source_digest: Sha256
    outcome: Literal["succeeded", "failed", "unknown"]
    domain_run_id: RunIdField | None
    result_digest: Sha256 | None

    @model_validator(mode="after")
    def terminal_identity(self) -> Self:
        if self.outcome != "unknown" and (self.domain_run_id is None or self.result_digest is None):
            message = "known legacy outcomes require exact domain and result identity"
            raise ValueError(message)
        return self


def legacy_evidence(receipt: OperationReceipt, result: Envelope | None) -> LegacyJobEvidence:
    """Map validated receipt/result bytes without executing or inferring missing work."""
    outcome = "unknown"
    result_digest = None
    if receipt.state in {"succeeded", "failed"} and result is not None:
        body = dump(result)
        result_digest = hashlib.sha256(body).hexdigest()
        expected = "succeeded" if result.exit_code == 0 else "failed"
        if (
            receipt.result is None
            or result_digest != receipt.result.sha256
            or len(body) != receipt.result.bytes
            or result.run_id != receipt.domain_run_id
            or expected != receipt.state
        ):
            message = "legacy result differs from exact receipt evidence"
            raise ValueError(message)
        outcome = expected
    return LegacyJobEvidence(
        namespace="legacy-receipt-v1",
        operation_id=receipt.operation_id,
        source_digest=hashlib.sha256(dump(receipt)).hexdigest(),
        outcome=outcome,
        domain_run_id=receipt.domain_run_id,
        result_digest=result_digest,
    )
