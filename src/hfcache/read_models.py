"""Versioned indexed observations, never live archive proof (decision 167).

The independently versioned read profile keeps legacy durable and command
schemas unchanged. A missing usable generation cannot describe an empty archive.
"""

from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, field_validator, model_validator

from hfcache.models import ArchiveIdField, DurableModel, Sha256, Timestamp, as_tuple
from hfcache.reporting import Envelope  # noqa: TC001 - runtime Pydantic field

INDEXED_READ_SCHEMA = 2
type ReadCapability = Literal[
    "library", "catalog", "inventory", "publications", "reports", "status", "estimate"
]
READ_CAPABILITIES: tuple[ReadCapability, ...] = (
    "library",
    "catalog",
    "inventory",
    "publications",
    "reports",
    "status",
    "estimate",
)


class ReadModel(DurableModel):
    """Independent non-durable DTO with the shared strict/frozen policy."""


class ReadProfile(ReadModel):
    """Startup-pinned indexed capabilities, available before initial collection."""

    schema_version: Literal[2]
    profile: Literal["indexed"]
    read_schema_version: Literal[2]
    controller_id: ArchiveIdField
    archive_id: ArchiveIdField
    target_id: Literal["default"]
    capabilities: Annotated[
        tuple[ReadCapability, ...],
        BeforeValidator(as_tuple),
        Field(min_length=7, max_length=7),
    ]

    @field_validator("capabilities")
    @classmethod
    def exact_capabilities(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if value != READ_CAPABILITIES:
            message = "Indexed read capabilities must match the supported ordered profile"
            raise ValueError(message)
        return value

    @field_validator("schema_version", "read_schema_version", mode="before")
    @classmethod
    def exact_profile_version(cls, value: object) -> object:
        if type(value) is not int or value != INDEXED_READ_SCHEMA:
            message = "Unsupported indexed read profile version"
            raise ValueError(message)
        return value


class ObservationTimes(ReadModel):
    """Per-domain observation times; null means no successful observation."""

    inventory: Timestamp | None
    metadata: Timestamp | None
    reports: Timestamp | None
    health: Timestamp | None
    policy: Timestamp | None


class ReadObservation(ReadModel):
    """One transaction's scope and provenance, separate from physical truth."""

    controller_id: ArchiveIdField
    archive_id: ArchiveIdField
    target_id: Literal["default"]
    catalog_generation: Annotated[int, Field(ge=1)] | None
    policy_fingerprint: Sha256 | None
    curation_fingerprint: Sha256 | None
    state: Literal["initializing", "current_as_observed", "refresh_pending", "stale", "unavailable"]
    coverage: Literal["complete", "incomplete"]
    last_complete_reconciliation: Timestamp | None
    observed_at: ObservationTimes

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.catalog_generation is None:
            if self.state not in {"initializing", "unavailable"} or self.coverage != "incomplete":
                message = (
                    "No usable generation requires initializing/unavailable incomplete coverage"
                )
                raise ValueError(message)
            if self.last_complete_reconciliation is not None:
                message = "No usable generation cannot claim a completed reconciliation"
                raise ValueError(message)
        elif self.state == "initializing":
            message = "An existing usable generation is not initializing"
            raise ValueError(message)
        if self.catalog_generation is not None and (
            self.last_complete_reconciliation is None
            or self.policy_fingerprint is None
            or self.curation_fingerprint is None
            or self.observed_at.inventory is None
            or self.observed_at.policy is None
        ):
            message = "Usable generation requires reconciliation and imported provenance"
            raise ValueError(message)
        return self


class IndexedRead(ReadModel):
    """Schema 2 refuses silent acceptance by strict legacy read clients."""

    schema_version: Literal[2] = 2
    request_id: Annotated[str, Field(min_length=1, max_length=256)]
    observation: ReadObservation
    envelope: Envelope
    next_cursor: Annotated[str, Field(max_length=256)] | None = None

    @field_validator("schema_version", mode="before")
    @classmethod
    def exact_read_version(cls, value: object) -> object:
        # Literal equality alone accepts 2.0 as 2, even with strict=True.
        if type(value) is not int or value != INDEXED_READ_SCHEMA:
            message = "Unsupported indexed read schema_version"
            raise ValueError(message)
        return value

    @model_validator(mode="after")
    def usable(self) -> Self:
        if self.observation.catalog_generation is None:
            message = "Indexed success metadata requires a usable generation"
            raise ValueError(message)
        return self
