"""Versioned protected backup metadata; never a credential or execution grant."""

from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.authority_models import SelectionIdentity  # noqa: TC001 - Pydantic runtime field
from hfcache.job_contract import JobModel
from hfcache.models import ArchiveIdField, RunIdField, Sha256, Timestamp, as_tuple

MAX_BACKUP_TABLES = 256
MAX_BACKUP_ROWS = 10_000_000
MAX_BACKUP_BYTES = 8 * 1024 * 1024 * 1024
_MAX_INODE = 2**64 - 1
_OWNER_LINEAGE_VERSION = 12


class DatabaseIdentity(JobModel):
    archive_id: ArchiveIdField
    controller_id: ArchiveIdField
    lock_inode: str = Field(min_length=1, max_length=20)
    owner_device: str | None = Field(max_length=20)
    bootstrap_digest: Sha256
    schema_version: int = Field(strict=True, ge=1, le=64)
    migration_checksums: Annotated[
        tuple[Sha256, ...], BeforeValidator(as_tuple), Field(min_length=1, max_length=64)
    ]

    @model_validator(mode="after")
    def native_identity(self) -> Self:
        if (
            not self.lock_inode.isascii()
            or not self.lock_inode.isdecimal()
            or not 1 <= int(self.lock_inode) <= _MAX_INODE
            or str(int(self.lock_inode)) != self.lock_inode
            or len(self.migration_checksums) != self.schema_version
            or (self.schema_version >= _OWNER_LINEAGE_VERSION) != (self.owner_device is not None)
            or (
                self.owner_device is not None
                and (
                    not self.owner_device.isascii()
                    or not self.owner_device.isdecimal()
                    or not 1 <= int(self.owner_device) <= _MAX_INODE
                    or str(int(self.owner_device)) != self.owner_device
                )
            )
        ):
            message = "backup identity differs from its native lineage/schema"
            raise ValueError(message)
        return self


class BackupTable(JobModel):
    name: str = Field(min_length=1, max_length=128)
    row_count: int = Field(strict=True, ge=0, le=MAX_BACKUP_ROWS)
    sha256: Sha256


class BackupManifest(JobModel):
    schema_version: Literal[1]
    backup_id: RunIdField
    created_at: Timestamp
    identity: DatabaseIdentity
    selection: SelectionIdentity | None
    generation: RunIdField | None
    maintenance_digest: Sha256 | None
    execution_id: RunIdField | None
    claim_epoch: int = Field(strict=True, ge=0, le=2**53 - 1)
    image_name: Literal["database.sqlite"]
    image_sha256: Sha256
    image_size_bytes: int = Field(strict=True, ge=1, le=MAX_BACKUP_BYTES)
    schema_digest: Sha256
    logical_digest: Sha256
    tables: Annotated[
        tuple[BackupTable, ...],
        BeforeValidator(as_tuple),
        Field(min_length=1, max_length=MAX_BACKUP_TABLES),
    ]

    @model_validator(mode="after")
    def selection_scope(self) -> Self:
        names = tuple(table.name for table in self.tables)
        if names != tuple(sorted(set(names))):
            message = "backup tables must have a unique canonical order"
            raise ValueError(message)
        if self.selection is not None and (
            any(
                getattr(self.selection, name) != getattr(self.identity, name)
                for name in (
                    "archive_id",
                    "controller_id",
                    "lock_inode",
                    "bootstrap_digest",
                    "schema_version",
                )
            )
            or self.generation != self.selection.generation
        ):
            message = "selected backup differs from its exact native identity"
            raise ValueError(message)
        return self
