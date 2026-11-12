"""Detached coherent job observations and finite replay pages (INV-025)."""

import re
from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.config_models import SchemaOne  # noqa: TC001 - Pydantic fields
from hfcache.identity import parse_run_id
from hfcache.job_contract import ItemState, JobModel, JobVersionedModel
from hfcache.job_identity import JobCommand
from hfcache.job_measurements import MAX_MEASUREMENTS, JobMeasurement, measurement_order
from hfcache.job_models import MAX_JOB_EVENTS_PAGE, MAX_JOB_ITEMS, JobEvent, JobHeader
from hfcache.models import (
    ArchiveIdField,
    CommitShaField,
    RepositoryIdField,
    RepositoryTypeField,
    RunIdField,
    Sha256,
    Timestamp,
    as_tuple,
)

_SAFE_INTEGER = 9007199254740991
_CURSOR = re.compile(r"([0-9a-f]{32}):(unclaimed|[0-9a-f]{32}):(0|[1-9][0-9]{0,15})")


class JobObservedItem(JobModel):
    ordinal: int = Field(strict=True, ge=0, lt=MAX_JOB_ITEMS)
    repository_type: RepositoryTypeField
    repository_id: RepositoryIdField
    configuration_version: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    state: ItemState
    commit_sha: CommitShaField | None


class JobAttemptObservation(JobModel):
    attempt_id: RunIdField
    execution_id: RunIdField
    epoch: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    worker_role: Literal["writer", "verifier"]
    domain_run_id: RunIdField
    config_fingerprint: Sha256
    state: Literal["claimed", "running", "stopping", "stopped", "succeeded", "failed", "uncertain"]
    last_sequence: int = Field(strict=True, ge=0, le=_SAFE_INTEGER)
    heartbeat_at: Timestamp
    lease_deadline: Timestamp

    @model_validator(mode="after")
    def heartbeat_window(self) -> Self:
        if self.lease_deadline < self.heartbeat_at:
            message = "attempt lease deadline precedes its recorded heartbeat"
            raise ValueError(message)
        return self


class JobProgressSnapshot(JobVersionedModel):
    schema_version: SchemaOne
    archive_id: ArchiveIdField
    execution_id: RunIdField | None
    observed_at: Timestamp
    job: JobHeader
    items: Annotated[
        tuple[JobObservedItem, ...], BeforeValidator(as_tuple), Field(max_length=MAX_JOB_ITEMS)
    ]
    attempt: JobAttemptObservation | None
    measurements: Annotated[
        tuple[JobMeasurement, ...], BeforeValidator(as_tuple), Field(max_length=MAX_MEASUREMENTS)
    ]
    pruned_through: int = Field(strict=True, ge=0, le=_SAFE_INTEGER)

    @model_validator(mode="after")
    def scope(self) -> Self:
        if (
            len(self.items) != self.job.item_count
            or tuple(item.ordinal for item in self.items) != tuple(range(len(self.items)))
            or len({(item.repository_type, item.repository_id) for item in self.items})
            != len(self.items)
            or not measurement_order(self.measurements)
            or self.pruned_through > self.job.event_sequence
            or (self.job.history_expired and self.pruned_through != self.job.event_sequence)
            or (self.attempt is None and bool(self.measurements))
            or (self.job.command is JobCommand.SYNC and not self.items)
            or (self.job.command is not JobCommand.SYNC and bool(self.items))
            or (self.job.command is JobCommand.PLAN and bool(self.measurements))
            or (
                self.attempt is not None
                and (self.job.command is JobCommand.VERIFY)
                != (self.attempt.worker_role == "verifier")
            )
            or any(
                (
                    self.job.command is JobCommand.SYNC
                    and (value.item_ordinal is None or value.item_ordinal >= len(self.items))
                )
                or (
                    self.job.command is JobCommand.VERIFY
                    and (
                        value.item_ordinal is not None or value.metric != "verification_read_bytes"
                    )
                )
                for value in self.measurements
            )
            or (
                self.attempt is not None
                and self.job.terminal is not None
                and self.job.terminal.domain_run_id is not None
                and self.attempt.domain_run_id != self.job.terminal.domain_run_id
            )
        ):
            message = "progress snapshot differs from its coherent job scope"
            raise ValueError(message)
        return self


class JobEventPage(JobVersionedModel):
    schema_version: SchemaOne
    job_id: RunIdField
    execution_id: RunIdField | None
    after: int = Field(strict=True, ge=0, le=_SAFE_INTEGER)
    pruned_through: int = Field(strict=True, ge=0, le=_SAFE_INTEGER)
    latest_sequence: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    history_expired: bool
    events: Annotated[
        tuple[JobEvent, ...], BeforeValidator(as_tuple), Field(max_length=MAX_JOB_EVENTS_PAGE)
    ]
    next_after: int | None = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    resync: Literal["retention_gap", "history_expired", "epoch_changed"] | None

    @model_validator(mode="after")
    def sequence_scope(self) -> Self:
        sequences = tuple(event.sequence for event in self.events)
        if (
            self.pruned_through > self.latest_sequence
            or (self.history_expired and self.pruned_through != self.latest_sequence)
            or any(event.job_id != self.job_id for event in self.events)
            or (self.resync is not None and (bool(self.events) or self.next_after is not None))
            or (self.resync == "history_expired" and not self.history_expired)
            or (self.resync == "retention_gap" and self.after >= self.pruned_through)
            or (
                self.resync is None
                and (
                    self.history_expired
                    or self.after < self.pruned_through
                    or self.after > self.latest_sequence
                    or (not sequences and self.after < self.latest_sequence)
                    or sequences != tuple(range(self.after + 1, self.after + len(sequences) + 1))
                    or (bool(sequences) and sequences[-1] > self.latest_sequence)
                    or (
                        self.next_after
                        != (
                            sequences[-1]
                            if sequences and sequences[-1] < self.latest_sequence
                            else None
                        )
                    )
                )
            )
        ):
            message = "event page differs from its cursor, scope or retention position"
            raise ValueError(message)
        return self


class JobStreamEnd(JobVersionedModel):
    schema_version: SchemaOne
    job_id: RunIdField
    reason: Literal["duration", "events", "bytes", "shutdown", "terminal"]


@dataclass(frozen=True, slots=True)
class JobEventCursor:
    job_id: str
    execution_id: str | None
    sequence: int

    def __post_init__(self) -> None:
        parse_run_id(self.job_id)
        if self.execution_id is not None:
            parse_run_id(self.execution_id)
        if type(self.sequence) is not int or not 0 <= self.sequence <= _SAFE_INTEGER:
            message = "invalid job event cursor sequence"
            raise ValueError(message)

    def __str__(self) -> str:
        return f"{self.job_id}:{self.execution_id or 'unclaimed'}:{self.sequence}"

    @classmethod
    def parse(cls, value: str) -> Self:
        match = _CURSOR.fullmatch(value) if isinstance(value, str) else None
        if match is None:
            message = "invalid job event cursor"
            raise ValueError(message)
        job, execution, sequence = match.groups()
        return cls(job, None if execution == "unclaimed" else execution, int(sequence))
