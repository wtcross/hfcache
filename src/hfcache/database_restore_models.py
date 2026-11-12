"""Strict persisted same-lineage restore handoff; no execution permission in JSON."""

from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.database_backup_models import MAX_BACKUP_BYTES
from hfcache.job_contract import JobModel
from hfcache.models import RunIdField, Sha256, as_tuple


class RestoreOriginal(JobModel):
    name: Literal[
        "read-index.sqlite",
        "read-index.sqlite-wal",
        "read-index.sqlite-shm",
        "read-index.sqlite-journal",
    ]
    device: int = Field(strict=True, ge=1, le=2**64 - 1)
    inode: int = Field(strict=True, ge=1, le=2**64 - 1)
    size: int = Field(strict=True, ge=0, le=MAX_BACKUP_BYTES)
    sha256: Sha256


class RestorePrepared(JobModel):
    schema_version: Literal[1]
    restore_id: RunIdField
    generation: RunIdField
    execution_id: RunIdField
    claim_highwater: int = Field(strict=True, ge=0, le=2**53 - 1)
    pending_jobs: int = Field(strict=True, ge=0, le=100000)
    selection_digest: Sha256
    transition_id: RunIdField
    backup_digest: Sha256
    owner_device: str = Field(min_length=1, max_length=20)
    image_sha256: Sha256
    originals: Annotated[
        tuple[RestoreOriginal, ...], BeforeValidator(as_tuple), Field(max_length=4)
    ]

    @model_validator(mode="after")
    def original_order(self) -> Self:
        names = tuple(value.name for value in self.originals)
        if (
            names != tuple(sorted(set(names)))
            or not self.owner_device.isascii()
            or not self.owner_device.isdecimal()
            or not 1 <= int(self.owner_device) <= 2**64 - 1
            or str(int(self.owner_device)) != self.owner_device
        ):
            message = "restore originals must preserve unique canonical file identities"
            raise ValueError(message)
        return self
