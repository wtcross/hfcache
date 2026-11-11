"""Versioned product resources exclude deployment authority (INV-025, ADR168)."""

from typing import Annotated, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.config import RepositoryConfig, RepositoryId  # noqa: TC001 - runtime Pydantic fields
from hfcache.config_models import SchemaOne  # noqa: TC001 - runtime Pydantic version field
from hfcache.job_contract import JobModel, JobVersionedModel, ProductPolicy
from hfcache.models import RepositoryTypeField, as_tuple

MAX_LIBRARY_ENTRIES = 10000


class SaveLibraryEntry(JobModel):
    expected_version: int = Field(strict=True, ge=0)
    repository: RepositoryConfig


class RemoveLibraryEntry(JobModel):
    expected_version: int = Field(strict=True, ge=1)
    repository_type: RepositoryTypeField
    repository_id: RepositoryId


class SaveProductPolicy(JobModel):
    expected_version: int = Field(strict=True, ge=1)
    policy: ProductPolicy


class LibraryEntryView(JobModel):
    version: int = Field(strict=True, ge=1)
    repository: RepositoryConfig
    removed: bool


class ProductPolicyView(JobModel):
    version: int = Field(strict=True, ge=1)
    policy: ProductPolicy


class LibraryPage(JobModel):
    entries: Annotated[
        tuple[LibraryEntryView, ...], BeforeValidator(as_tuple), Field(max_length=100)
    ]
    next_cursor: str | None = Field(default=None, max_length=256)


class LibraryInterchange(JobVersionedModel):
    """Explicit interchange, never a backup of accepted jobs or execution authority."""

    schema_version: SchemaOne
    policy: ProductPolicy
    repositories: Annotated[
        tuple[RepositoryConfig, ...],
        BeforeValidator(as_tuple),
        Field(max_length=MAX_LIBRARY_ENTRIES),
    ]

    @model_validator(mode="after")
    def unique(self) -> Self:
        keys = [repository.key for repository in self.repositories]
        if len(keys) != len(set(keys)):
            message = "duplicate library identity in interchange"
            raise ValueError(message)
        return self
