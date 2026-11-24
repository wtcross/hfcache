"""Immutable private target facts in the durable job protocol (INV-025/026)."""

from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.job_contract import JobModel
from hfcache.models import ArchiveIdField, Sha256, as_tuple
from hfcache.storage_models import (
    MAX_STORAGE_TARGETS,
    BoundStorageSpec,
    ResourceVersion,
    StorageProviderPolicy,
)
from hfcache.storage_provider_contract import (
    require_storage_provider_binding,
    storage_provider_mountpoint,
)
from hfcache.storage_provider_identity import (
    StoragePhysicalIdentity,
    require_disjoint_target_identities,
)
from hfcache.target_contract import TargetId  # noqa: TC001 - Pydantic fields

if TYPE_CHECKING:
    from hfcache.config import ApplicationConfig


TARGET_JOB_VERSION = 2


class NativeTargetRegistration(JobModel):
    """A worker's negotiated profile, compared with independent kernel and enrollment facts."""

    policy_digest: Sha256
    selection_digest: Sha256
    mount_namespace: int = Field(strict=True, ge=1)


class AttemptTarget(JobModel):
    """Second identity in the signed scope. The controller keeps its original anchor."""

    target_id: TargetId
    archive_id: ArchiveIdField
    spec_version: ResourceVersion
    snapshot_digest: Sha256


class PhysicalOwner(JobModel):
    target_id: TargetId
    archive_id: ArchiveIdField
    endpoint: Annotated[str, Field(min_length=1, max_length=64)]
    filesystem_id: Annotated[str, Field(min_length=1, max_length=64)]
    root_inode: Annotated[int, Field(strict=True, ge=1, lt=2**64)]

    def physical(self) -> StoragePhysicalIdentity:
        return StoragePhysicalIdentity(**self.model_dump())


class TargetExecutionFacts(JobModel):
    spec: BoundStorageSpec
    policy: StorageProviderPolicy
    owners: Annotated[
        tuple[PhysicalOwner, ...],
        BeforeValidator(as_tuple),
        Field(min_length=1, max_length=MAX_STORAGE_TARGETS),
    ]

    @model_validator(mode="after")
    def complete(self) -> Self:
        require_storage_provider_binding(self.spec, self.policy)
        ids = [owner.target_id for owner in self.owners]
        if ids != sorted(set(ids)) or "default" not in ids or self.spec.target_id not in ids:
            message = "target execution requires the selected and original physical owners"
            raise ValueError(message)
        candidate = next(owner for owner in self.owners if owner.target_id == self.spec.target_id)
        if candidate.archive_id != self.spec.archive_id:
            message = "physical owner archive UUID differs from the admitted target"
            raise ValueError(message)
        require_disjoint_target_identities(
            candidate.physical(), tuple(o.physical() for o in self.owners)
        )
        return self


def target_root(
    bootstrap: ApplicationConfig, spec: BoundStorageSpec, policy: StorageProviderPolicy
) -> Path:
    """Derive the approved root and keep the adopted archive and managed base disjoint."""
    point = Path(storage_provider_mountpoint(spec, policy))
    original = bootstrap.storage.archive_root
    base = Path(policy.managed_mount_base)
    if (
        base.is_relative_to(original)
        or original.is_relative_to(base)
        or (
            spec.target_id == "default"
            and (point, spec.archive_id) != (original, bootstrap.storage.archive_id)
        )
        or (spec.target_id != "default" and spec.archive_id == bootstrap.storage.archive_id)
    ):
        message = "target conflicts with the protected original archive binding"
        raise ValueError(message)
    return point
