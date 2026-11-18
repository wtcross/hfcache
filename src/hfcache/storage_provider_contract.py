"""Closed asynchronous storage-provider values (INV-026, decision172).

HTTP submissions contain optimistic versions and product actions only. Private
requests freeze exact specs and protected policies; parsing any of these values
grants no SQL, host, mount, initialization or executor capability. Live custody,
mount/sentinel checks and stopped-owner proof remain the provider's responsibility.
"""

import hashlib
from pathlib import PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.config import RepairConfig, SyncConfig, VerificationConfig
from hfcache.config_models import SchemaOne  # noqa: TC001 - runtime Pydantic field
from hfcache.job_contract import JobModel, ProductPolicy
from hfcache.models import ArchiveIdField, RunIdField, Sha256, Timestamp, dump
from hfcache.storage_models import (
    BoundStorageSpec,
    ResourceVersion,
    StorageProviderPolicy,
    storage_spec_digest,
)
from hfcache.target_contract import NfsBinding, TargetId

StorageProviderAction = Literal["validate", "realize", "initialize", "unmount"]
StorageProviderOperationState = Literal[
    "queued", "running", "uncertain", "succeeded", "failed", "cancelled"
]
_TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})


def _confirmed(value: object) -> Literal[True]:
    if value is not True:
        message = "initialization requires explicit true confirmation of an empty owned root"
        raise ValueError(message)
    return True


class StorageInitializationConfirmation(JobModel):
    """Distinct initialization intent, never inferred from a missing sentinel."""

    target_id: TargetId
    spec_version: ResourceVersion
    spec_digest: Sha256
    archive_id: ArchiveIdField
    confirm_empty_owned_root: Annotated[Literal[True], BeforeValidator(_confirmed)]

    @model_validator(mode="after")
    def new_target(self) -> Self:
        if self.target_id == "default":
            message = "the adopted original target cannot be initialized"
            raise ValueError(message)
        return self


class StorageProviderSubmission(JobModel):
    """SQL/HTTP intake has no policy body, paths, commands or credential fields."""

    expected_version: ResourceVersion
    expected_spec_version: ResourceVersion
    action: StorageProviderAction
    initialize_confirmation: StorageInitializationConfirmation | None = None

    @model_validator(mode="after")
    def confirmation_scope(self) -> Self:
        confirmation = self.initialize_confirmation
        if (self.action == "initialize") != (confirmation is not None):
            message = "only initialize requires and accepts an initialization confirmation"
            raise ValueError(message)
        if confirmation is not None and confirmation.spec_version != self.expected_spec_version:
            message = "initialization confirmation differs from the expected spec version"
            raise ValueError(message)
        return self


def require_storage_provider_binding(spec: BoundStorageSpec, policy: StorageProviderPolicy) -> None:
    """Check frozen allowlist identity; this does not qualify policy file custody."""
    snapshot = spec.snapshot
    if (
        snapshot.provider_policy_version != policy.version
        or snapshot.provider_policy_digest != policy.digest
    ):
        message = "storage provider spec differs from the exact protected policy version/digest"
        raise ValueError(message)
    binding = policy.binding(spec.binding_id)
    if (
        snapshot.binding != binding.nfs
        or snapshot.capacity_domain != binding.capacity_domain
        or snapshot.capacity_policy_version != binding.capacity_policy_version
    ):
        message = "storage provider spec differs from its approved binding or capacity policy"
        raise ValueError(message)
    if (spec.target_id == "default") != (spec.binding_id == policy.original_binding_id):
        message = "the protected original binding belongs only to the adopted original target"
        raise ValueError(message)


def storage_provider_mountpoint(
    spec: BoundStorageSpec, policy: StorageProviderPolicy
) -> PurePosixPath:
    """Derive only the mountpoint; archive-relative roots are separate policy.

    The original root comes from the exact adopted spec, never from a binding ID
    convention. A qualified provider must additionally join it to bootstrap.
    """
    require_storage_provider_binding(spec, policy)
    if spec.original_root is not None:
        return PurePosixPath(spec.original_root)
    return PurePosixPath(policy.managed_mount_base) / spec.target_id


def storage_provider_archive_binding(
    spec: BoundStorageSpec, policy: StorageProviderPolicy
) -> NfsBinding:
    """Derive an exact client subpath while retaining an NFS archive mount root.

    The parent export and optional relative child both come from the frozen
    protected policy (ADR175). This does not create the child or authorize I/O.
    """
    require_storage_provider_binding(spec, policy)
    binding = policy.binding(spec.binding_id)
    if binding.archive_subdirectory is None:
        return binding.nfs
    return NfsBinding.model_validate(
        binding.nfs.model_dump(mode="json")
        | {"export": str(PurePosixPath(binding.nfs.export) / binding.archive_subdirectory)}
    )


def _full_product_policy(value: object) -> object:
    # This new private snapshot has every field. ProductPolicy's general-purpose
    # configuration defaults must not silently fill an incomplete execute frame.
    if isinstance(value, ProductPolicy):
        value = value.model_dump(mode="json")
    if type(value) is not dict or set(value) != set(ProductPolicy.model_fields):
        message = "provider requests require the complete closed product policy body"
        raise ValueError(message)
    for name, model in (
        ("sync", SyncConfig),
        ("verification", VerificationConfig),
        ("repair", RepairConfig),
    ):
        child = value[name]
        if type(child) is not dict or set(child) != set(model.model_fields):
            message = "provider requests require every nested product policy field"
            raise ValueError(message)
    return value


class StorageProviderRequest(JobModel):
    """Private sealed scope, independent of mutable names/default selection."""

    schema_version: SchemaOne
    operation_id: RunIdField
    target_id: TargetId
    spec_version: ResourceVersion
    spec_digest: Sha256
    provider_policy_version: ResourceVersion
    provider_policy_digest: Sha256
    product_policy_version: ResourceVersion
    product_policy: Annotated[ProductPolicy, BeforeValidator(_full_product_policy)]
    publication_mode: Literal["hardlink", "copy"]
    action: StorageProviderAction
    spec: BoundStorageSpec
    policy: StorageProviderPolicy
    initialize_confirmation: StorageInitializationConfirmation | None = None

    @model_validator(mode="after")
    def exact_scope(self) -> Self:
        require_storage_provider_binding(self.spec, self.policy)
        if (
            self.target_id != self.spec.target_id
            or self.spec_version != self.spec.spec_version
            or self.spec_digest != storage_spec_digest(self.spec)
            or self.provider_policy_version != self.policy.version
            or self.provider_policy_digest != self.policy.digest
            or self.publication_mode != self.product_policy.publication_mode
        ):
            message = "storage provider request differs from its exact immutable spec/policy scope"
            raise ValueError(message)
        self._confirmation_scope()
        return self

    def _confirmation_scope(self) -> None:
        confirmation = self.initialize_confirmation
        if (self.action == "initialize") != (confirmation is not None):
            message = "only initialize requires and accepts an initialization confirmation"
            raise ValueError(message)
        if (
            self.action == "initialize"
            and not self.policy.binding(self.spec.binding_id).allow_initialization
        ):
            message = "protected binding policy does not permit initialization"
            raise ValueError(message)
        if confirmation is not None and (
            confirmation.target_id != self.target_id
            or confirmation.spec_version != self.spec_version
            or confirmation.spec_digest != self.spec_digest
            or confirmation.archive_id != self.spec.archive_id
        ):
            message = "initialization confirmation differs from the exact target/spec/archive UUID"
            raise ValueError(message)

    @property
    def product_policy_bytes(self) -> bytes:
        return dump(self.product_policy)

    @property
    def digest(self) -> str:
        return storage_provider_request_digest(self)


class _SubmissionScope(JobModel):
    target_id: TargetId
    submission: StorageProviderSubmission

    @model_validator(mode="after")
    def exact_target(self) -> Self:
        confirmation = self.submission.initialize_confirmation
        if confirmation is not None and confirmation.target_id != self.target_id:
            message = "initialization confirmation differs from the submitted target"
            raise ValueError(message)
        return self


def storage_provider_submission_digest(
    target_id: str, submission: StorageProviderSubmission
) -> str:
    """Scope an HTTP idempotency key without a newly generated operation ID."""
    scope = _SubmissionScope(target_id=target_id, submission=submission)
    return hashlib.sha256(b"hfcache-storage-provider-submission-v1\0" + dump(scope)).hexdigest()


def storage_provider_request_digest(request: StorageProviderRequest) -> str:
    """Bind the complete private request, including operation ID and frozen policy."""
    return hashlib.sha256(b"hfcache-storage-provider-request-v1\0" + dump(request)).hexdigest()


class StorageProviderObservation(JobModel):
    """Bounded public projection; native proof bytes and host paths stay private."""

    observed_at: Timestamp
    status: Literal["ready", "unavailable", "unmounted"]
    archive_id: ArchiveIdField | None = None
    evidence_digest: Sha256 | None = None

    @model_validator(mode="after")
    def known_identity(self) -> Self:
        if self.status == "ready" and (self.archive_id is None or self.evidence_digest is None):
            message = (
                "a ready provider observation requires observed archive UUID and outcome evidence"
            )
            raise ValueError(message)
        return self


class StorageProviderOperationView(JobModel):
    """A durable queue projection; uncertain work is never a terminal outcome."""

    schema_version: SchemaOne
    operation_id: RunIdField
    target_id: TargetId
    archive_id: ArchiveIdField
    spec_version: ResourceVersion
    spec_digest: Sha256
    provider_policy_version: ResourceVersion
    provider_policy_digest: Sha256
    product_policy_version: ResourceVersion
    publication_mode: Literal["hardlink", "copy"]
    action: StorageProviderAction
    state: StorageProviderOperationState
    created_at: Timestamp
    updated_at: Timestamp
    started_at: Timestamp | None = None
    completed_at: Timestamp | None = None
    observation: StorageProviderObservation | None = None
    error_code: Annotated[str, Field(min_length=1, max_length=32)] | None = None
    message: Annotated[str, Field(max_length=1024)] | None = None

    @model_validator(mode="after")
    def lifecycle(self) -> Self:
        if (
            (self.state in _TERMINAL_STATES) != (self.completed_at is not None)
            or (self.state == "queued" and self.started_at is not None)
            or (self.state in {"running", "uncertain", "succeeded"} and self.started_at is None)
        ):
            message = "provider state differs from its start/completion evidence"
            raise ValueError(message)
        times = (self.started_at, self.completed_at)
        if (
            self.updated_at < self.created_at
            or any(at is not None and not self.created_at <= at <= self.updated_at for at in times)
            or (
                self.started_at is not None
                and self.completed_at is not None
                and self.completed_at < self.started_at
            )
        ):
            message = "provider operation timestamps are inconsistent"
            raise ValueError(message)
        self._observation_scope()
        return self

    def _observation_scope(self) -> None:
        observation = self.observation
        if observation is not None and (
            self.state == "queued"
            or not self.created_at <= observation.observed_at <= self.updated_at
            or (observation.status == "ready" and observation.archive_id != self.archive_id)
        ):
            message = "provider observation differs from its exact operation scope"
            raise ValueError(message)
        if (
            self.state in {"failed", "cancelled"}
            and observation is not None
            and observation.status != "unavailable"
        ):
            message = "failed or cancelled provider work cannot report a successful observation"
            raise ValueError(message)
        if self.state == "succeeded" and (
            observation is None
            or observation.status != ("unmounted" if self.action == "unmount" else "ready")
            or observation.evidence_digest is None
            or self.error_code is not None
        ):
            message = "successful provider operation requires matching observed outcome evidence"
            raise ValueError(message)
