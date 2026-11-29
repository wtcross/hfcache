"""Private preparation grants bind one registered process to one immutable intent (decision 184)."""

from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.archive_scope_identity import ArchiveCustodyIdentity  # noqa: TC001 - Pydantic
from hfcache.config_models import SchemaOne  # noqa: TC001 - runtime Pydantic field
from hfcache.identity import RepositoryIdentity, parse_selector
from hfcache.job_contract import JobModel
from hfcache.job_models import TargetLibraryIntent, TargetVerificationIntent
from hfcache.job_protocol import (
    ClaimIdle,
    ControllerBinding,
    JobLease,
    JobProtocolError,
    TargetAttemptScope,
    WorkerIdentity,
    WorkerRole,
)
from hfcache.job_target import NativeTargetRegistration  # noqa: TC001 - runtime Pydantic field
from hfcache.models import (  # noqa: TC001 - runtime Pydantic fields
    CommitShaField,
    PublicationIdField,
    RepositoryIdField,
    RepositoryTypeField,
)

_SCOPED_VERSION = 3


def _three(value: object) -> int:
    if type(value) is not int or value != _SCOPED_VERSION:
        message = "unsupported scoped preparation protocol"
        raise ValueError(message)
    return value


class _ScopedRequest(JobModel):
    schema_version: Annotated[Literal[3], BeforeValidator(_three)]
    progress_version: SchemaOne
    recovery_version: SchemaOne
    role: WorkerRole
    worker: WorkerIdentity
    binding: ControllerBinding
    target_profile: NativeTargetRegistration


class WorkerScopedHello(_ScopedRequest):
    action: Literal["hello_scoped"]


class WorkerScopedClaim(_ScopedRequest):
    action: Literal["claim_scoped"]
    owner: ArchiveCustodyIdentity

    @model_validator(mode="after")
    def current_execution(self) -> Self:
        if (
            self.owner.process.instance_id != self.binding.execution_id
            or self.owner.selection_digest != self.target_profile.selection_digest
            or self.worker.boot_id != self.owner.process.boot_id
            or self.worker.pid == self.owner.process.pid
        ):
            message = "scoped claim differs from its enrolled execution"
            raise ValueError(message)
        return self


def prepare_repository(lease: JobLease) -> tuple[RepositoryIdentity, int | None]:
    """Only fresh single-item target Sync or immutable target Verify may reserve preparation."""
    if (
        not isinstance(lease.scope, TargetAttemptScope)
        or lease.scope.item_ordinal is not None
        or lease.storage is None
        or lease.attempt_state != "claimed"
        or lease.last_sequence != 0
    ):
        raise JobProtocolError
    intent = lease.intent
    if isinstance(intent, TargetVerificationIntent):
        return parse_selector(intent.request.revision).identity, None
    if (
        isinstance(intent, TargetLibraryIntent)
        and intent.command == "sync"
        and len(intent.entries) == 1
        and lease.work.selected_ordinals == (0,)
    ):
        return intent.entries[0].repository.identity, 0
    raise JobProtocolError


class ScopedPreparationGrant(JobModel):
    scope: TargetAttemptScope
    owner: ArchiveCustodyIdentity
    target_profile: NativeTargetRegistration
    worker: WorkerIdentity
    role: WorkerRole
    repository_type: RepositoryTypeField
    repository_id: RepositoryIdField
    item_ordinal: Annotated[int, Field(strict=True, ge=0, le=0)] | None
    commit_sha: CommitShaField | None
    publication_id: PublicationIdField | None


class ScopedClaimed(JobModel):
    schema_version: Annotated[Literal[3], BeforeValidator(_three)]
    outcome: Literal["claimed_scoped"]
    lease: JobLease
    grant: ScopedPreparationGrant

    @classmethod
    def for_lease(cls, lease: JobLease, request: WorkerScopedClaim) -> Self:
        identity, ordinal = prepare_repository(lease)
        scope = lease.scope
        if not isinstance(scope, TargetAttemptScope) or scope.binding() != request.binding:
            raise JobProtocolError
        intent = lease.intent
        revision = intent.request if isinstance(intent, TargetVerificationIntent) else None
        result = cls(
            schema_version=3,
            outcome="claimed_scoped",
            lease=lease,
            grant=ScopedPreparationGrant(
                scope=scope,
                owner=request.owner,
                target_profile=request.target_profile,
                worker=request.worker,
                role=request.role,
                repository_type=identity.type,
                repository_id=identity.id,
                item_ordinal=ordinal,
                commit_sha=parse_selector(revision.revision).commit_sha if revision else None,
                publication_id=revision.publication_id if revision else None,
            ),
        )
        result.require_request(request)
        return result

    @model_validator(mode="after")
    def exact_scope(self) -> Self:
        g, lease = self.grant, self.lease
        repo, ordinal = prepare_repository(lease)
        request = (
            lease.intent.request if isinstance(lease.intent, TargetVerificationIntent) else None
        )
        if (
            g.scope != lease.scope
            or g.owner.process.instance_id != g.scope.execution_id
            or g.owner.selection_digest != g.target_profile.selection_digest
            or g.worker.instance_id != g.scope.worker_incarnation_id
            or g.worker.boot_id != g.owner.process.boot_id
            or g.worker.pid == g.owner.process.pid
            or (g.role == "verifier") != (request is not None)
            or (g.repository_type, g.repository_id, g.item_ordinal) != (repo.type, repo.id, ordinal)
            or (g.commit_sha, g.publication_id)
            != (
                (parse_selector(request.revision).commit_sha, request.publication_id)
                if request
                else (None, None)
            )
        ):
            message = "scoped preparation differs from its frozen lease"
            raise ValueError(message)
        return self

    def require_request(self, request: WorkerScopedClaim) -> None:
        grant = self.grant
        if (
            grant.scope.binding() != request.binding
            or grant.role != request.role
            or grant.worker != request.worker
            or grant.owner != request.owner
            or grant.target_profile != request.target_profile
        ):
            raise JobProtocolError


class RepositoryWait(JobModel):
    schema_version: Annotated[Literal[3], BeforeValidator(_three)]
    outcome: Literal["idle"]
    reason: Literal["repository_busy"]


ScopedClaimReply = ScopedClaimed | RepositoryWait | ClaimIdle
