"""Storage authority values, distinct from derived observations (INV-026, ADR173).

Policy is protected bootstrap, never an HTTP request. Unbound adoption preserves
the original root/UUID honestly and grants no provider or execution capability.
"""

import hashlib
import re
from pathlib import PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.config import RepositoryConfig  # noqa: TC001 - runtime Pydantic field
from hfcache.config_models import SchemaOne  # noqa: TC001 - runtime Pydantic version field
from hfcache.job_contract import JobModel
from hfcache.models import (
    ArchiveIdField,
    CommitShaField,
    PublicationIdField,
    RunIdField,
    Sha256,
    Timestamp,
    as_tuple,
    dump,
)
from hfcache.target_contract import (  # noqa: TC001 - runtime Pydantic fields
    NfsBinding,
    TargetId,
    TargetSnapshot,
)
from hfcache.target_identity import MAX_STORAGE_TARGETS

SAFE_VERSION_LIMIT = 9_007_199_254_740_991
ResourceVersion = Annotated[int, Field(strict=True, ge=1, le=SAFE_VERSION_LIMIT)]
ExpectedVersion = Annotated[int, Field(strict=True, ge=0, le=SAFE_VERSION_LIMIT)]
StorageLifecycle = Literal["enabled", "draining", "disabled", "retired"]


def _absolute_root(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.startswith("/")
        or value == "/"
        or value.startswith("//")
        or str(PurePosixPath(value)) != value
        or ".." in PurePosixPath(value).parts
        or any(ord(char) < 32 or ord(char) == 127 for char in value)  # noqa: PLR2004
        or len(value.encode()) > 1024  # noqa: PLR2004 - bounded private mount-domain path
    ):
        message = "storage bootstrap root must be an absolute canonical path"
        raise ValueError(message)
    return value


BootstrapRoot = Annotated[str, BeforeValidator(_absolute_root)]


def _archive_subdirectory(value: object) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value.encode()) <= 512  # noqa: PLR2004 - bounded protected path
        or re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", value) is None
        or any(part in {".", ".."} for part in value.split("/"))
        or any(len(part) > 255 for part in value.split("/"))  # noqa: PLR2004 - Linux NAME_MAX
    ):
        message = "archive subdirectory must be a canonical relative path within the export"
        raise ValueError(message)
    return value


ArchiveSubdirectory = Annotated[str, BeforeValidator(_archive_subdirectory)]


class ApprovedStorageBinding(JobModel):
    binding_id: TargetId
    name: str = Field(min_length=1, max_length=80)
    nfs: NfsBinding
    capacity_domain: TargetId
    capacity_policy_version: ResourceVersion
    # Omitted defaults preserve every existing schema1 policy/spec digest (ADR175).
    archive_subdirectory: ArchiveSubdirectory | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    allow_initialization: Annotated[bool, Field(strict=True)] = Field(
        default=False, exclude_if=lambda value: value is False
    )

    @model_validator(mode="after")
    def bounded_client_source(self) -> Self:
        if self.archive_subdirectory is not None and (
            len(self.nfs.export.encode()) + 1 + len(self.archive_subdirectory.encode()) > 1024  # noqa: PLR2004
        ):
            message = "resolved archive client export exceeds the approved source bound"
            raise ValueError(message)
        return self


class StorageProviderPolicy(JobModel):
    """An immutable deployment allowlist; parsing it alone does not qualify custody."""

    schema_version: SchemaOne
    version: ResourceVersion
    managed_mount_base: BootstrapRoot
    original_binding_id: TargetId | None
    bindings: Annotated[
        tuple[ApprovedStorageBinding, ...],
        BeforeValidator(as_tuple),
        Field(min_length=1, max_length=MAX_STORAGE_TARGETS),
    ]

    @model_validator(mode="after")
    def unique_bindings(self) -> Self:
        identities = [binding.binding_id for binding in self.bindings]
        sources = [(binding.nfs.server, binding.nfs.export) for binding in self.bindings]
        if (
            len(set(identities)) != len(identities)
            or len(set(sources)) != len(sources)
            or (self.original_binding_id is not None and self.original_binding_id not in identities)
            or any(
                binding.binding_id == self.original_binding_id
                and (binding.archive_subdirectory is not None or binding.allow_initialization)
                for binding in self.bindings
            )
        ):
            message = (
                "provider policy requires unique bindings and an exact original selection "
                "without a relative root or initialization permission"
            )
            raise ValueError(message)
        return self

    @property
    def digest(self) -> str:
        return hashlib.sha256(b"hfcache-storage-policy-v1\0" + dump(self)).hexdigest()

    def binding(self, binding_id: str) -> ApprovedStorageBinding:
        for binding in self.bindings:
            if binding.binding_id == binding_id:
                return binding
        message = "binding is not approved by the protected provider policy"
        raise ValueError(message)


class UnboundStorageSpec(JobModel):
    """Migration provenance, not a fabricated NFS source or a ready target."""

    kind: Literal["adopted-unbound"]
    target_id: Literal["default"]
    spec_version: SchemaOne
    archive_id: ArchiveIdField
    archive_root: BootstrapRoot
    capacity_domain: Literal["original-unknown"] = "original-unknown"
    capacity_policy_version: SchemaOne = 1


class BoundStorageSpec(JobModel):
    kind: Literal["host-nfs-v1"]
    snapshot: TargetSnapshot
    binding_id: TargetId
    original_root: BootstrapRoot | None = None

    @model_validator(mode="after")
    def original_scope(self) -> Self:
        if (self.snapshot.target_id == "default") != (self.original_root is not None):
            message = "only the adopted original target retains a protected bootstrap root"
            raise ValueError(message)
        return self

    @property
    def target_id(self) -> str:
        return self.snapshot.target_id

    @property
    def spec_version(self) -> int:
        return self.snapshot.spec_version

    @property
    def archive_id(self) -> str:
        return self.snapshot.archive_id

    @property
    def capacity_domain(self) -> str:
        return self.snapshot.capacity_domain

    @property
    def capacity_policy_version(self) -> int:
        return self.snapshot.capacity_policy_version


StorageSpec = Annotated[UnboundStorageSpec | BoundStorageSpec, Field(discriminator="kind")]


def storage_spec_digest(spec: UnboundStorageSpec | BoundStorageSpec) -> str:
    return hashlib.sha256(b"hfcache-storage-spec-v1\0" + dump(spec)).hexdigest()


class RegisterStorageTarget(JobModel):
    name: str = Field(min_length=1, max_length=80)
    expected_archive_id: ArchiveIdField
    binding_id: TargetId


class EditStorageTarget(JobModel):
    expected_version: ResourceVersion
    name: str = Field(min_length=1, max_length=80)
    desired_state: StorageLifecycle


class BindStorageTarget(JobModel):
    expected_version: ResourceVersion
    expected_spec_version: ResourceVersion
    binding_id: TargetId


class SelectDefaultStorageTarget(JobModel):
    expected_version: ResourceVersion
    target_id: TargetId
    expected_target_version: ResourceVersion


class StorageBindingView(JobModel):
    """Safe metadata projection; host mount paths and policy bodies stay private."""

    binding_id: TargetId
    name: str = Field(min_length=1, max_length=80)
    server: str = Field(min_length=1, max_length=253)
    export: str = Field(min_length=2, max_length=1024)
    capacity_domain: TargetId


class StorageHealthView(JobModel):
    status: Literal["unchecked", "checking", "ready", "unavailable"]
    observed_at: Timestamp | None
    provider_operation_id: RunIdField | None
    error_code: Annotated[str, Field(min_length=1, max_length=32)] | None
    message: Annotated[str, Field(max_length=1024)] | None


class StorageTargetSpecIdentity(JobModel):
    target_id: TargetId
    archive_id: ArchiveIdField
    version: ResourceVersion
    spec_version: ResourceVersion
    spec_digest: Sha256


class StorageTargetActions(StorageTargetSpecIdentity):
    """Point-in-time protected provider capabilities for this exact target."""

    initialize_available: bool


class StorageTargetView(JobModel):
    target_id: TargetId
    archive_id: ArchiveIdField
    version: ResourceVersion
    spec_version: ResourceVersion
    name: str = Field(min_length=1, max_length=80)
    desired_state: StorageLifecycle
    original: bool
    is_default: bool
    bound: bool
    binding: StorageBindingView | None
    provider_policy_version: ResourceVersion | None
    capacity_domain: TargetId
    capacity_policy_version: ResourceVersion
    health: StorageHealthView


class StorageTargetsView(JobModel):
    targets: Annotated[
        tuple[StorageTargetView, ...],
        BeforeValidator(as_tuple),
        Field(max_length=MAX_STORAGE_TARGETS),
    ]
    default_target_id: TargetId
    default_version: ResourceVersion
    approved_bindings: Annotated[
        tuple[StorageBindingView, ...],
        BeforeValidator(as_tuple),
        Field(max_length=MAX_STORAGE_TARGETS),
    ]


class StorageResourceProfileView(JobModel):
    schema_version: SchemaOne
    profile: Literal["storage-targets-v1"]
    controller_id: ArchiveIdField
    original_archive_id: ArchiveIdField
    original_target_id: Literal["default"]
    registration_available: bool
    library_destinations_available: bool
    provider_operations_available: bool
    target_aware_execution_available: bool
    provider_policy_version: ResourceVersion | None


class SavePlacementLibraryEntry(JobModel):
    expected_version: ExpectedVersion
    repository: RepositoryConfig
    desired_target_id: TargetId
    expected_target_version: ResourceVersion


class ActualStoragePlacement(JobModel):
    target_id: TargetId
    archive_id: ArchiveIdField
    commit_sha: CommitShaField
    publication_id: PublicationIdField
    manifest_digest: Sha256
    membership: Literal["current", "retained", "repair_grace"]
    observed_at: Timestamp | None
    availability: Literal["unknown", "last_observed", "unavailable"]


class PlacementLibraryEntryView(JobModel):
    version: ResourceVersion
    repository: RepositoryConfig
    removed: bool
    desired_target_id: TargetId
    actual_placements: Annotated[
        tuple[ActualStoragePlacement, ...], BeforeValidator(as_tuple), Field(max_length=1024)
    ]


class PlacementLibraryPage(JobModel):
    entries: Annotated[
        tuple[PlacementLibraryEntryView, ...], BeforeValidator(as_tuple), Field(max_length=100)
    ]
    next_cursor: Annotated[str, Field(max_length=256)] | None


class JobStorageScope(JobModel):
    """Private sealed intent sidecar; migrated history is labelled rather than invented."""

    job_id: RunIdField
    spec: StorageSpec
    snapshot_digest: Sha256
    provenance: Literal["admitted", "adopted-history"]
    recorded_at: Timestamp

    @model_validator(mode="after")
    def exact_digest(self) -> Self:
        if storage_spec_digest(self.spec) != self.snapshot_digest:
            message = "job storage scope digest does not match its exact immutable spec"
            raise ValueError(message)
        return self


class JobStorageScopeView(JobModel):
    job_id: RunIdField
    target_id: TargetId
    archive_id: ArchiveIdField
    spec_version: ResourceVersion
    snapshot_digest: Sha256
    bound: bool
    binding_id: TargetId | None
    provider_policy_version: ResourceVersion | None
    capacity_domain: TargetId
    capacity_policy_version: ResourceVersion
    provenance: Literal["admitted", "adopted-history"]
    recorded_at: Timestamp
