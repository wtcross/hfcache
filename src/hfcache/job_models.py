"""Strict jobs-v1 resources; they grant no worker or SQL capability (INV-025)."""

import re
from typing import Annotated, Literal, Self

import pydantic
from pydantic import BeforeValidator, ConfigDict, Field, model_validator

from hfcache.config_models import SchemaOne, WholeSelector  # noqa: TC001 - Pydantic fields
from hfcache.errors import ConfigurationError
from hfcache.identity import parse_selector
from hfcache.job_contract import (
    ItemState,
    JobModel,
    JobState,
    JobVersionedModel,
    LibraryVersion,
    ProductPolicy,
)
from hfcache.job_identity import JobCommand
from hfcache.job_measurements import ProgressEventData
from hfcache.models import (
    ArchiveIdField,
    ArchivePath,
    CommitShaField,
    PublicationIdField,
    RepositoryIdField,
    RunIdField,
    Sha256,
    Timestamp,
    TransactionIdField,
    as_tuple,
)
from hfcache.storage_models import JobStorageScopeView  # noqa: TC001 - frozen admission resource
from hfcache.target_contract import TargetId  # noqa: TC001 - runtime Pydantic field

MAX_JOB_ITEMS = 100
MAX_MANAGED_REPOSITORIES = 10000
MAX_JOB_EVENTS_PAGE = 100
_SAFE_INTEGER = 9007199254740991
_GUARDED_SCHEMA = 2
_TERMINAL = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED})


def _two(value: object) -> int:
    if type(value) is not int or value != _GUARDED_SCHEMA:
        message = "guarded job schema must be integer2"
        raise ValueError(message)
    return value


class ExpectedLibraryEntry(JobModel):
    selector: WholeSelector
    version: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)


class GuardedJobSubmission(JobModel):
    """Admission preconditions; execution retains the existing frozen schema1."""

    schema_version: Annotated[Literal[2], BeforeValidator(_two)]
    namespace: Literal["jobs-v1"]
    selectors: Annotated[
        tuple[WholeSelector, ...], BeforeValidator(as_tuple), Field(max_length=MAX_JOB_ITEMS)
    ]
    expected_entries: Annotated[
        tuple[ExpectedLibraryEntry, ...], BeforeValidator(as_tuple), Field(max_length=MAX_JOB_ITEMS)
    ]
    expected_policy_version: Annotated[int, Field(strict=True, ge=1, le=_SAFE_INTEGER)] | None

    @model_validator(mode="after")
    def preconditions(self) -> Self:
        selectors = tuple(sorted(set(self.selectors)))
        entries = tuple(sorted(self.expected_entries, key=lambda entry: entry.selector))
        expected = tuple(entry.selector for entry in entries)
        if (
            len(set(expected)) != len(expected)
            or (entries and expected != selectors)
            or (not entries and self.expected_policy_version is None)
        ):
            message = "guarded Sync requires exact unique entry scope or a policy precondition"
            raise ValueError(message)
        object.__setattr__(self, "selectors", selectors)
        object.__setattr__(self, "expected_entries", entries)
        return self


class JobSubmission(JobModel):
    schema_version: SchemaOne
    namespace: Literal["jobs-v1"]
    selectors: Annotated[
        tuple[WholeSelector, ...], BeforeValidator(as_tuple), Field(max_length=MAX_JOB_ITEMS)
    ] = ()

    @model_validator(mode="after")
    def canonical(self) -> Self:
        object.__setattr__(self, "selectors", tuple(sorted(set(self.selectors))))
        return self


class SyncJobSubmission(pydantic.RootModel[JobSubmission | GuardedJobSubmission]):
    """Named strict intake union for browser export; serializes its branch directly."""

    model_config = ConfigDict(strict=True, frozen=True, hide_input_in_errors=True)


def _library_scope(
    entries: tuple[LibraryVersion, ...], managed: tuple[str, ...], requested: tuple[str, ...]
) -> None:
    selectors = tuple(entry.repository.selector for entry in entries)
    if (
        len(set(selectors)) != len(selectors)
        or any(not entry.repository.enabled for entry in entries)
        or managed != tuple(sorted(set(managed)))
        or not {entry.repository.id for entry in entries}.issubset(managed)
        or (requested and set(selectors) != set(requested))
    ):
        message = "invalid frozen Library job scope"
        raise ValueError(message)


class FrozenLibraryIntent(JobVersionedModel):
    schema_version: SchemaOne
    namespace: Literal["jobs-v1"]
    command: Literal["sync", "plan"]
    request: JobSubmission
    target_id: Literal["default"]
    archive_id: ArchiveIdField
    authority_digest: Sha256
    policy_version: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    policy: ProductPolicy
    entries: Annotated[
        tuple[LibraryVersion, ...],
        BeforeValidator(as_tuple),
        Field(min_length=1, max_length=MAX_JOB_ITEMS),
    ]
    managed_repositories: Annotated[
        tuple[RepositoryIdField, ...],
        BeforeValidator(as_tuple),
        Field(max_length=MAX_MANAGED_REPOSITORIES),
    ]

    @model_validator(mode="after")
    def scope(self) -> Self:
        _library_scope(self.entries, self.managed_repositories, self.request.selectors)
        return self


def _verification_revision(value: object) -> str:
    if not isinstance(value, str):
        message = "verification requires an immutable revision selector"
        raise ValueError(message)  # noqa: TRY004 - Pydantic validators require ValueError
    try:
        parsed = parse_selector(value)
    except ConfigurationError:
        message = "verification requires an immutable revision selector"
        raise ValueError(message) from None
    if parsed.commit_sha is None:
        message = "verification requires an immutable revision selector"
        raise ValueError(message)
    return str(parsed)


class JobVerificationSubmission(JobModel):
    """An explicit archived revision, never a candidate path or moving ref."""

    schema_version: SchemaOne
    namespace: Literal["jobs-v1"]
    mode: Literal["revision"]
    revision: Annotated[str, BeforeValidator(_verification_revision), Field(max_length=256)]


class FrozenVerificationIntent(JobVersionedModel):
    schema_version: SchemaOne
    namespace: Literal["jobs-v1"]
    command: Literal["verify"]
    request: JobVerificationSubmission
    target_id: Literal["default"]
    archive_id: ArchiveIdField
    authority_digest: Sha256
    policy_version: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    policy: ProductPolicy
    entries: Annotated[
        tuple[LibraryVersion, ...], BeforeValidator(as_tuple), Field(max_length=0)
    ] = ()
    managed_repositories: Annotated[
        tuple[RepositoryIdField, ...], BeforeValidator(as_tuple), Field(max_length=0)
    ] = ()


FrozenJobIntent = Annotated[
    FrozenLibraryIntent | FrozenVerificationIntent, Field(discriminator="command")
]


class TargetJobSubmission(JobModel):
    """The selected Library versions own their destination."""

    schema_version: Annotated[Literal[2], BeforeValidator(_two)]
    namespace: Literal["jobs-v2"]
    selectors: Annotated[
        tuple[WholeSelector, ...], BeforeValidator(as_tuple), Field(max_length=MAX_JOB_ITEMS)
    ] = ()

    @model_validator(mode="after")
    def canonical(self) -> Self:
        object.__setattr__(self, "selectors", tuple(sorted(set(self.selectors))))
        return self


class GuardedTargetJobSubmission(TargetJobSubmission):
    """Selected Library read set and exact reviewed destination for Sync and Plan."""

    expected_entries: Annotated[
        tuple[ExpectedLibraryEntry, ...], BeforeValidator(as_tuple), Field(max_length=MAX_JOB_ITEMS)
    ]
    expected_target_id: TargetId
    expected_archive_id: ArchiveIdField
    expected_spec_version: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    expected_spec_digest: Sha256

    @model_validator(mode="after")
    def preconditions(self) -> Self:
        entries = tuple(sorted(self.expected_entries, key=lambda entry: entry.selector))
        if not entries or tuple(entry.selector for entry in entries) != self.selectors:
            message = "guarded target jobs require exact unique selected Library versions"
            raise ValueError(message)
        object.__setattr__(self, "expected_entries", entries)
        return self


class TargetLibraryJobSubmission(
    pydantic.RootModel[TargetJobSubmission | GuardedTargetJobSubmission]
):
    """Existing selectors-only admission or an explicit optimistic read set."""

    model_config = ConfigDict(strict=True, frozen=True, hide_input_in_errors=True)


class TargetVerificationSubmission(JobModel):
    schema_version: Annotated[Literal[2], BeforeValidator(_two)]
    namespace: Literal["jobs-v2"]
    mode: Literal["revision"]
    target_id: TargetId
    revision: Annotated[str, BeforeValidator(_verification_revision), Field(max_length=256)]
    publication_id: PublicationIdField


class _TargetIntent(JobModel):
    schema_version: Annotated[Literal[2], BeforeValidator(_two)]
    namespace: Literal["jobs-v2"]
    target_id: TargetId
    archive_id: ArchiveIdField
    storage_spec_version: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    storage_snapshot_digest: Sha256
    authority_digest: Sha256
    policy_version: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    policy: ProductPolicy


class TargetLibraryIntent(_TargetIntent):
    command: Literal["sync", "plan"]
    request: TargetJobSubmission
    entries: Annotated[
        tuple[LibraryVersion, ...],
        BeforeValidator(as_tuple),
        Field(min_length=1, max_length=MAX_JOB_ITEMS),
    ]
    managed_repositories: Annotated[
        tuple[RepositoryIdField, ...],
        BeforeValidator(as_tuple),
        Field(max_length=MAX_MANAGED_REPOSITORIES),
    ]

    @model_validator(mode="after")
    def scope(self) -> Self:
        _library_scope(self.entries, self.managed_repositories, self.request.selectors)
        return self


class TargetVerificationIntent(_TargetIntent):
    command: Literal["verify"]
    request: TargetVerificationSubmission
    entries: Annotated[
        tuple[LibraryVersion, ...], BeforeValidator(as_tuple), Field(max_length=0)
    ] = ()
    managed_repositories: Annotated[
        tuple[RepositoryIdField, ...], BeforeValidator(as_tuple), Field(max_length=0)
    ] = ()

    @model_validator(mode="after")
    def scope(self) -> Self:
        if self.target_id != self.request.target_id:
            message = "verification publication differs from the admitted target"
            raise ValueError(message)
        return self


TargetJobIntent = Annotated[
    TargetLibraryIntent | TargetVerificationIntent, Field(discriminator="command")
]
StoredJobIntent = FrozenJobIntent | TargetJobIntent
JobRequest = (
    JobSubmission
    | GuardedJobSubmission
    | JobVerificationSubmission
    | TargetJobSubmission
    | GuardedTargetJobSubmission
    | TargetVerificationSubmission
)


class JobPrincipal(JobModel):
    authentication_method: Literal["bearer", "basic"]
    credential_class: Literal["rest-reader", "rest-writer"]
    subject: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def identity(self) -> Self:
        if (
            self.authentication_method == "bearer"
            and self.subject != "credential-class:" + self.credential_class
        ) or (
            self.authentication_method == "basic"
            and (
                self.credential_class != "rest-writer"
                or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", self.subject) is None
            )
        ):
            message = "invalid job principal identity"
            raise ValueError(message)
        return self


class JobTerminalSummary(JobModel):
    state: Literal["succeeded", "failed", "cancelled"]
    completed_at: Timestamp
    domain_run_id: RunIdField | None
    exit_code: Annotated[int, Field(strict=True, ge=0, le=50)] | None
    result_digest: Sha256 | None
    reconciliation_digest: Sha256 | None = None
    report: ArchivePath | None = None
    transaction_ids: Annotated[
        tuple[TransactionIdField, ...], BeforeValidator(as_tuple), Field(max_length=1000)
    ] = ()

    @model_validator(mode="after")
    def outcome(self) -> Self:
        evidence = (self.domain_run_id, self.exit_code, self.result_digest)
        present = tuple(value is not None for value in evidence)
        if (
            (self.reconciliation_digest is not None and any(present))
            or self.exit_code not in {None, 0, 10, 20, 30, 40, 50}
            or (any(present) and not all(present))
            or (
                self.state != "cancelled"
                and not all(present)
                and self.reconciliation_digest is None
            )
            or (self.state == "succeeded" and all(present) and self.exit_code != 0)
            or (self.state == "failed" and self.exit_code == 0)
            or (not all(present) and (self.report is not None or self.transaction_ids))
        ):
            message = "terminal job summary requires consistent domain evidence"
            raise ValueError(message)
        return self


class JobHeader(JobModel):
    job_id: RunIdField
    command: JobCommand
    state: JobState
    principal: JobPrincipal
    created_at: Timestamp
    intent_digest: Sha256
    policy_version: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    item_count: int = Field(strict=True, ge=0, le=MAX_JOB_ITEMS)
    event_sequence: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    history_expired: bool
    terminal: JobTerminalSummary | None

    @model_validator(mode="after")
    def terminal_identity(self) -> Self:
        if (self.state in _TERMINAL) != (self.terminal is not None) or (
            self.terminal is not None and self.terminal.state != self.state.value
        ):
            message = "job state differs from terminal summary"
            raise ValueError(message)
        return self


class JobItem(JobModel):
    ordinal: int = Field(strict=True, ge=0, lt=MAX_JOB_ITEMS)
    configuration: LibraryVersion
    state: ItemState
    commit_sha: CommitShaField | None


JobItems = Annotated[
    tuple[JobItem, ...], BeforeValidator(as_tuple), Field(max_length=MAX_JOB_ITEMS)
]


def _detail_scope(job: JobHeader, intent: StoredJobIntent, items: tuple[JobItem, ...]) -> None:
    expected = len(intent.entries) if intent.command == "sync" else 0
    if (
        job.command.value != intent.command
        or job.policy_version != intent.policy_version
        or job.item_count != expected
        or len(items) != expected
        or any(
            item.ordinal != ordinal or item.configuration != intent.entries[ordinal]
            for ordinal, item in enumerate(items)
        )
    ):
        message = "job detail differs from immutable admission scope"
        raise ValueError(message)


class JobDetail(JobModel):
    job: JobHeader
    intent: FrozenJobIntent
    items: JobItems

    @model_validator(mode="after")
    def scope(self) -> Self:
        _detail_scope(self.job, self.intent, self.items)
        return self


class TargetJobDetail(JobModel):
    job: JobHeader
    intent: TargetJobIntent
    items: JobItems

    @model_validator(mode="after")
    def scope(self) -> Self:
        _detail_scope(self.job, self.intent, self.items)
        return self


StoredJobDetail = JobDetail | TargetJobDetail


class NegotiatedJobDetail(pydantic.RootModel[StoredJobDetail]):
    """The cumulative v3 reader preserves the admitted intent's original format."""

    model_config = ConfigDict(strict=True, frozen=True, hide_input_in_errors=True)


class JobPage(JobModel):
    jobs: Annotated[
        tuple[JobHeader, ...], BeforeValidator(as_tuple), Field(max_length=MAX_JOB_ITEMS)
    ]
    next_cursor: RunIdField | None = None


class JobLookup(JobModel):
    job: JobHeader


class AdmissionEventData(JobModel):
    command: JobCommand
    item_count: int = Field(strict=True, ge=0, le=MAX_JOB_ITEMS)
    selected_repositories: int = Field(strict=True, ge=0, le=MAX_JOB_ITEMS)
    policy_version: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)

    @model_validator(mode="after")
    def selection(self) -> Self:
        if (
            self.command is JobCommand.VERIFY
            and (self.item_count != 0 or self.selected_repositories != 0)
        ) or (self.command is not JobCommand.VERIFY and self.selected_repositories == 0):
            message = "admission event differs from command scope"
            raise ValueError(message)
        return self


class AttemptEventData(JobModel):
    attempt_id: RunIdField
    epoch: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    worker_role: Literal["writer", "verifier"]
    domain_run_id: RunIdField
    action: Literal["claimed", "started", "stopping", "stopped", "uncertain"]


class PhaseEventData(JobModel):
    attempt_id: RunIdField
    epoch: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    item_ordinal: int | None = Field(strict=True, ge=0, lt=MAX_JOB_ITEMS)
    phase: Literal[
        "resolving",
        "transferring",
        "prepared",
        "publishing",
        "reconciling",
        "verifying",
        "succeeded",
        "failed",
        "cancelled",
        "needs_attention",
    ]
    commit_sha: CommitShaField | None = None
    publication_id: PublicationIdField | None = None


class OutcomeEventData(JobModel):
    attempt_id: RunIdField
    epoch: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    summary: JobTerminalSummary


class AttentionEventData(JobModel):
    attempt_id: RunIdField
    epoch: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    reason: Literal[
        "control_lost",
        "outcome_ambiguous",
        "worker_unavailable",
        "lease_suspect",
        "authorization",
        "evidence_unsafe",
    ]


class CancellationEventData(JobModel):
    action_id: RunIdField
    state: Literal["cancel_requested", "cancelled"]


class RecoveryEventData(JobModel):
    attempt_id: RunIdField
    epoch: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    action: Literal["hold", "retry_ready", "adopted", "cancelled"]
    evidence_digest: Sha256 | None


class JobEvent(JobVersionedModel):
    schema_version: SchemaOne
    job_id: RunIdField
    sequence: int = Field(strict=True, ge=1, le=_SAFE_INTEGER)
    kind: Literal[
        "admitted",
        "attempt",
        "phase",
        "progress",
        "outcome",
        "attention",
        "cancellation",
        "recovery",
    ]
    at: Timestamp
    data: (
        AdmissionEventData
        | AttemptEventData
        | PhaseEventData
        | ProgressEventData
        | OutcomeEventData
        | AttentionEventData
        | CancellationEventData
        | RecoveryEventData
    )

    @model_validator(mode="after")
    def payload_kind(self) -> Self:
        expected = {
            "admitted": AdmissionEventData,
            "attempt": AttemptEventData,
            "phase": PhaseEventData,
            "progress": ProgressEventData,
            "outcome": OutcomeEventData,
            "attention": AttentionEventData,
            "cancellation": CancellationEventData,
            "recovery": RecoveryEventData,
        }
        if not isinstance(self.data, expected[self.kind]):
            message = "job event kind differs from its typed payload"
            raise ValueError(message)  # noqa: TRY004 - Pydantic validators require ValueError
        return self


class JobHistory(JobModel):
    job_id: RunIdField
    events: Annotated[
        tuple[JobEvent, ...], BeforeValidator(as_tuple), Field(max_length=MAX_JOB_EVENTS_PAGE)
    ]
    expired: bool
    summary: JobTerminalSummary | None

    @model_validator(mode="after")
    def event_order(self) -> Self:
        sequences = tuple(event.sequence for event in self.events)
        if sequences != tuple(sorted(set(sequences))) or any(
            event.job_id != self.job_id for event in self.events
        ):
            message = "job history has inconsistent event identity or order"
            raise ValueError(message)
        return self


class JobLinks(JobModel):
    status: str = Field(min_length=1, max_length=2048)
    history: str = Field(min_length=1, max_length=2048)


class JobAcceptance(JobVersionedModel):
    schema_version: SchemaOne
    namespace: Literal["jobs-v1"]
    request_id: str = Field(min_length=1, max_length=128)
    archive_id: ArchiveIdField
    job: JobHeader
    created: bool
    coalesced: bool
    links: JobLinks

    @model_validator(mode="after")
    def creation(self) -> Self:
        if self.created and self.coalesced:
            message = "a new job cannot also be coalesced"
            raise ValueError(message)
        return self


class TargetJobAcceptance(JobModel):
    schema_version: Annotated[Literal[2], BeforeValidator(_two)]
    namespace: Literal["jobs-v2"]
    request_id: str = Field(min_length=1, max_length=128)
    archive_id: ArchiveIdField
    original_archive_id: ArchiveIdField
    storage: JobStorageScopeView
    job: JobHeader
    created: bool
    coalesced: bool
    links: JobLinks

    @model_validator(mode="after")
    def scope(self) -> Self:
        if (
            self.storage.job_id != self.job.job_id
            or self.storage.archive_id != self.archive_id
            or (self.created and self.coalesced)
        ):
            message = "job acceptance differs from the admitted storage scope"
            raise ValueError(message)
        return self
