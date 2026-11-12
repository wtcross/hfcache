"""Closed desired schedules and immutable firing provenance (INV-025, decision168)."""

import hashlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.config_models import SchemaOne  # noqa: TC001 - Pydantic runtime field
from hfcache.job_models import JobModel, JobPrincipal, JobSubmission, JobVersionedModel
from hfcache.models import RunIdField, Sha256, Timestamp, as_tuple

if TYPE_CHECKING:
    from datetime import datetime

MAX_SCHEDULES = 64
MAX_SCHEDULE_VERSIONS = 4096
MAX_SCHEDULE_DECISIONS = 100000


class ScheduleCalendar(JobModel):
    cadence: Literal["daily", "weekly"]
    local_time: str = Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    weekdays: Annotated[
        tuple[Annotated[int, Field(strict=True, ge=1, le=7)], ...],
        BeforeValidator(as_tuple),
        Field(max_length=7),
    ]
    timezone: str = Field(min_length=1, max_length=128)
    gap_policy: Literal["skip"]
    fold_policy: Literal["first"]
    misfire_policy: Literal["skip", "latest"]

    @model_validator(mode="after")
    def calendar(self) -> Self:
        if (
            self.weekdays != tuple(sorted(set(self.weekdays)))
            or re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", self.local_time) is None
            or (self.cadence == "daily" and self.weekdays)
            or (self.cadence == "weekly" and not self.weekdays)
            or re.fullmatch(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", self.timezone) is None
            or self.timezone.casefold() in {"localtime", "posixrules"}
            or self.timezone.casefold().startswith(("posix/", "right/"))
        ):
            message = "schedule calendar requires ordered days and an explicit IANA timezone"
            raise ValueError(message)
        return self


class ScheduleDefinition(JobVersionedModel):
    schema_version: SchemaOne
    command: Literal["sync"]
    request: JobSubmission
    calendar: ScheduleCalendar
    enabled: bool
    paused: bool


class SaveSchedule(JobVersionedModel):
    schema_version: SchemaOne
    expected_version: int = Field(strict=True, ge=0, le=9007199254740991)
    definition: ScheduleDefinition


class ImportedSchedule(JobVersionedModel):
    """Exact nonsecret legacy text; never an inferred executable calendar."""

    schema_version: SchemaOne
    source_id: str = Field(min_length=1, max_length=512)
    raw_calendar: str = Field(min_length=1, max_length=4096)
    raw_source: str = Field(min_length=1, max_length=65536)
    source_digest: Sha256

    @model_validator(mode="after")
    def digest(self) -> Self:
        if hashlib.sha256(self.raw_source.encode()).hexdigest() != self.source_digest:
            message = "imported schedule source digest differs from its exact bytes"
            raise ValueError(message)
        return self


class JobSchedule(JobVersionedModel):
    schema_version: SchemaOne
    schedule_id: RunIdField
    version: int = Field(strict=True, ge=1, le=9007199254740991)
    principal: JobPrincipal
    created_at: Timestamp
    updated_at: Timestamp
    definition: ScheduleDefinition | None
    imported: ImportedSchedule | None
    deleted: bool
    consumed_through: Timestamp

    @model_validator(mode="after")
    def scope(self) -> Self:
        if (
            (self.definition is None and self.imported is None)
            or self.updated_at < self.created_at
            or self.consumed_through < self.updated_at
            or (self.deleted and self.definition is not None and self.definition.enabled)
        ):
            message = "schedule state differs from its immutable revision"
            raise ValueError(message)
        return self


class JobSchedulePage(JobVersionedModel):
    schema_version: SchemaOne
    schedules: Annotated[
        tuple[JobSchedule, ...], BeforeValidator(as_tuple), Field(max_length=MAX_SCHEDULES)
    ]


class ScheduleDecision(JobVersionedModel):
    schema_version: SchemaOne
    schedule_id: RunIdField
    version: int = Field(strict=True, ge=1, le=9007199254740991)
    due_at: Timestamp
    covered_from: Timestamp
    covered_through: Timestamp
    kind: Literal["admitted", "skipped"]
    job_id: RunIdField | None
    intent_digest: Sha256 | None
    qualification_generation: RunIdField

    @model_validator(mode="after")
    def scope(self) -> Self:
        if (
            not self.covered_from < self.due_at <= self.covered_through
            or (self.kind == "admitted") != (self.job_id is not None)
            or (self.job_id is None) != (self.intent_digest is None)
        ):
            message = "schedule decision differs from its covered interval"
            raise ValueError(message)
        return self


class ScheduleDecisionPage(JobVersionedModel):
    schema_version: SchemaOne
    decisions: Annotated[
        tuple[ScheduleDecision, ...], BeforeValidator(as_tuple), Field(max_length=100)
    ]


@dataclass(frozen=True, slots=True)
class ScheduledAdmission:
    """Trusted data-only capture; JobState builds all SQL itself."""

    schedule_id: str
    version: int
    due_at: datetime
    expected_consumed_through: datetime
    consume_through: datetime
    qualification_generation: str
    execution_id: str
