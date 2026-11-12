"""Bounded attempt scope and truthful aggregate evidence (INV-025).

These values describe saved authority; they never grant a worker capability or
manufacture a domain Envelope for effects recovered after a process died.
"""

from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.config_models import SchemaOne  # noqa: TC001 - runtime Pydantic fields
from hfcache.job_contract import AttemptState, ItemState, JobModel, JobState
from hfcache.job_identity import JobCommand
from hfcache.models import (
    ArchivePath,
    CommitShaField,
    PublicationIdField,
    RunIdField,
    Sha256,
    Timestamp,
    as_tuple,
)

MAX_ATTEMPTS = 3
Ordinal = Annotated[int, Field(strict=True, ge=0, lt=100)]
Ordinals = Annotated[
    tuple[Ordinal, ...], BeforeValidator(as_tuple), Field(min_length=1, max_length=100)
]


class FrozenAttemptWork(JobModel):
    schema_version: SchemaOne
    command: Literal["sync", "plan", "verify"]
    selected_ordinals: Ordinals | None

    @model_validator(mode="after")
    def selection(self) -> Self:
        selected = self.selected_ordinals
        if (self.command == "sync") != (selected is not None) or (
            selected is not None and selected != tuple(sorted(set(selected)))
        ):
            message = "attempt work requires its exact ordered nonempty selection"
            raise ValueError(message)
        return self


class JobAggregateItem(JobModel):
    ordinal: Ordinal
    state: ItemState
    commit_sha: CommitShaField | None
    publication_id: PublicationIdField | None
    attempt_id: RunIdField | None
    source: Literal["unresolved", "original_attempt", "exact_publication", "no_publication"]
    evidence_digest: Sha256 | None

    @model_validator(mode="after")
    def provenance(self) -> Self:
        if (
            (self.source == "unresolved") != (self.evidence_digest is None)
            or (
                self.source == "exact_publication"
                and (
                    self.publication_id is None
                    or self.commit_sha is None
                    or self.attempt_id is None
                )
            )
            or (self.source == "original_attempt" and self.attempt_id is None)
            or (self.source in {"unresolved", "no_publication"} and self.publication_id is not None)
            or (self.source == "unresolved" and self.attempt_id is not None)
        ):
            message = "aggregate item differs from its recorded evidence"
            raise ValueError(message)
        return self


class JobAggregateAttempt(JobModel):
    attempt_id: RunIdField
    attempt_number: int = Field(strict=True, ge=1, le=MAX_ATTEMPTS)
    execution_id: RunIdField
    epoch: int = Field(strict=True, ge=1, le=9007199254740991)
    domain_run_id: RunIdField
    config_fingerprint: Sha256
    state: AttemptState
    work: FrozenAttemptWork
    original_result_digest: Sha256 | None
    report: ArchivePath | None

    @model_validator(mode="after")
    def original(self) -> Self:
        if self.report is not None and self.original_result_digest is None:
            message = "attempt report requires an exact original result"
            raise ValueError(message)
        return self


class JobAggregateOutcome(JobModel):
    schema_version: SchemaOne
    job_id: RunIdField
    retry_of: RunIdField | None
    command: JobCommand
    state: JobState
    completed_at: Timestamp | None
    original_availability: Literal["whole_job", "partial_only", "not_produced", "expired"]
    items: Annotated[tuple[JobAggregateItem, ...], BeforeValidator(as_tuple), Field(max_length=100)]
    attempts: Annotated[
        tuple[JobAggregateAttempt, ...], BeforeValidator(as_tuple), Field(max_length=MAX_ATTEMPTS)
    ]
    reconciliation_digest: Sha256 | None

    @model_validator(mode="after")
    def scope(self) -> Self:
        terminal = self.state in {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED}
        numbers = tuple(attempt.attempt_number for attempt in self.attempts)
        by_attempt = {attempt.attempt_id: attempt for attempt in self.attempts}
        originals = tuple(attempt for attempt in self.attempts if attempt.original_result_digest)
        whole = tuple(
            attempt
            for attempt in originals
            if attempt.state.value == self.state.value
            and (
                attempt.work.selected_ordinals == tuple(range(len(self.items)))
                if self.command is JobCommand.SYNC
                else attempt.work.selected_ordinals is None
            )
            and all(
                item.source == "original_attempt" and item.attempt_id == attempt.attempt_id
                for item in self.items
            )
        )
        if (
            (
                self.retry_of is not None
                and (self.retry_of == self.job_id or self.command is not JobCommand.SYNC)
            )
            or terminal != (self.completed_at is not None)
            or tuple(item.ordinal for item in self.items) != tuple(range(len(self.items)))
            or numbers != tuple(range(1, len(numbers) + 1))
            or len({attempt.attempt_id for attempt in self.attempts}) != len(self.attempts)
            or any(attempt.work.command != self.command.value for attempt in self.attempts)
            or (self.command is not JobCommand.SYNC and self.items)
            or any(
                attempt.work.selected_ordinals is not None
                and any(ordinal >= len(self.items) for ordinal in attempt.work.selected_ordinals)
                for attempt in self.attempts
            )
            or (self.original_availability in {"whole_job", "partial_only"} and not originals)
            or (self.original_availability == "whole_job" and (not terminal or not whole))
            or (self.original_availability == "not_produced" and originals)
            or any(
                item.attempt_id is not None
                and (
                    item.attempt_id not in by_attempt
                    or by_attempt[item.attempt_id].work.selected_ordinals is None
                    or item.ordinal
                    not in (by_attempt[item.attempt_id].work.selected_ordinals or ())
                    or (
                        item.source == "original_attempt"
                        and by_attempt[item.attempt_id].original_result_digest is None
                    )
                )
                for item in self.items
            )
        ):
            message = "aggregate outcome differs from its frozen job and attempt scopes"
            raise ValueError(message)
        return self
