"""Closed private job messages; never SQL capabilities or execution callables."""

import hashlib
import hmac
import json
import math
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, TypeAdapter, model_validator

from hfcache.config_models import SchemaOne  # noqa: TC001 - Pydantic runtime field
from hfcache.errors import OperationError
from hfcache.job_contract import JobModel, ResolvedItem
from hfcache.job_execution import (  # noqa: TC001 - Pydantic runtime fields
    ExecutionCheckpoint,
    LibraryMetadataSnapshot,
)
from hfcache.job_measurements import MeasurementBatch
from hfcache.job_models import StoredJobIntent  # noqa: TC001 - Pydantic runtime union
from hfcache.job_recovery_models import FrozenAttemptWork  # noqa: TC001 - runtime Pydantic field
from hfcache.job_target import (
    TARGET_JOB_VERSION,
    AttemptTarget,
    NativeTargetRegistration,
    TargetExecutionFacts,
)
from hfcache.models import (
    ArchiveIdField,
    CommitShaField,
    RepositoryIdField,
    RepositoryTypeField,
    RunIdField,
    Sha256,
    TransactionIdField,
    as_tuple,
)
from hfcache.reporting import Envelope
from hfcache.storage_models import storage_spec_digest

MAX_FRAME_BYTES = 16 * 1024 * 1024
MAX_RESULT_BYTES = 4 * 1024 * 1024
MAX_JSON_DEPTH = 64
MAX_JSON_NODES = 1_000_000
_MAX_INTEGER = 2**63 - 1
_MIN_KEY_BYTES = 32
_MAX_KEY_BYTES = 4096
type WorkerRole = Literal["writer", "verifier"]
type IdleReason = Literal[
    "paused",
    "busy",
    "no_work",
    "metadata_capacity",
    "draining",
    "authorization",
    "target_unavailable",
]


def _private_version(value: object) -> int:
    if type(value) is not int or value not in {1, 2}:
        message = "unsupported private job protocol version"
        raise ValueError(message)
    return value


PrivateVersion = Annotated[Literal[1, 2], BeforeValidator(_private_version)]


class JobProtocolError(OperationError):
    def __init__(self) -> None:
        super().__init__(
            code="HFAPI016", status_code=503, message="Job executor is unavailable or untrusted"
        )


class JobTransportInterruptedError(JobProtocolError):
    """No reply was available on the original request's transport."""


class ControllerBinding(JobModel):
    controller_id: ArchiveIdField
    execution_id: RunIdField
    target_id: Literal["default"]
    archive_id: ArchiveIdField


class ProcessIdentity(JobModel):
    instance_id: RunIdField
    boot_id: ArchiveIdField
    pid: int = Field(strict=True, ge=1, le=2**31 - 1)
    start_ticks: int = Field(strict=True, ge=1, le=_MAX_INTEGER)
    session_id: int = Field(strict=True, ge=1, le=2**31 - 1)
    process_group: int = Field(strict=True, ge=1, le=2**31 - 1)
    uid: int = Field(strict=True, ge=0, le=2**32 - 1)


class WorkerIdentity(ProcessIdentity):
    @model_validator(mode="after")
    def own_session(self) -> Self:
        if self.pid != self.session_id or self.pid != self.process_group:
            message = "worker must own its original session and process group"
            raise ValueError(message)
        return self


class AttemptScope(ControllerBinding):
    job_id: RunIdField
    attempt_id: RunIdField
    epoch: int = Field(strict=True, ge=1, le=_MAX_INTEGER)
    worker_incarnation_id: RunIdField
    item_ordinal: int | None = Field(default=None, strict=True, ge=0, le=99)

    def binding(self) -> ControllerBinding:
        return ControllerBinding(
            **{name: getattr(self, name) for name in ControllerBinding.model_fields}
        )


class TargetAttemptScope(AttemptScope):
    target: AttemptTarget


AnyAttemptScope = TargetAttemptScope | AttemptScope


class JobLease(JobModel):
    schema_version: PrivateVersion
    scope: AnyAttemptScope
    storage: TargetExecutionFacts | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    capability: Sha256 = Field(repr=False)
    attempt_state: Literal["claimed", "running", "stopping", "uncertain"]
    last_sequence: int = Field(strict=True, ge=0, le=_MAX_INTEGER)
    domain_run_id: RunIdField
    config_fingerprint: Sha256
    intent: StoredJobIntent
    work: FrozenAttemptWork
    resolved: Annotated[tuple[ResolvedItem, ...], BeforeValidator(as_tuple), Field(max_length=100)]
    metadata: LibraryMetadataSnapshot | None
    lease_deadline: float = Field(strict=True, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def exact_intent(self) -> Self:
        if isinstance(self.scope, TargetAttemptScope):
            target = self.scope.target
            if (
                self.schema_version != TARGET_JOB_VERSION
                or self.intent.schema_version != TARGET_JOB_VERSION
                or self.storage is None
                or (
                    target.target_id,
                    target.archive_id,
                    target.spec_version,
                    target.snapshot_digest,
                )
                != (
                    self.intent.target_id,
                    self.intent.archive_id,
                    self.intent.storage_spec_version,
                    self.intent.storage_snapshot_digest,
                )
                or (
                    target.target_id,
                    target.archive_id,
                    target.spec_version,
                    target.snapshot_digest,
                )
                != (
                    self.storage.spec.target_id,
                    self.storage.spec.archive_id,
                    self.storage.spec.spec_version,
                    storage_spec_digest(self.storage.spec),
                )
            ):
                message = "negotiated lease differs from admitted storage scope"
                raise ValueError(message)
        elif (
            self.schema_version != 1
            or self.intent.schema_version != 1
            or self.storage is not None
            or self.scope.archive_id != self.intent.archive_id
        ):
            message = "lease differs from its exact frozen execution scope"
            raise ValueError(message)
        ordinals = tuple(item.ordinal for item in self.resolved)
        if (
            self.scope.item_ordinal is not None
            or (self.attempt_state == "claimed" and self.last_sequence != 0)
            or (self.attempt_state == "running" and self.last_sequence == 0)
            or self.work.command != self.intent.command
            or (
                self.work.selected_ordinals is not None
                and any(
                    ordinal >= len(self.intent.entries) for ordinal in self.work.selected_ordinals
                )
            )
            or ordinals != tuple(sorted(set(ordinals)))
            or (self.intent.command != "sync" and self.resolved)
            or (self.intent.command != "verify" and self.metadata is None)
            or any(
                item.job_id != self.scope.job_id
                or item.ordinal >= len(self.intent.entries)
                or item.configuration != self.intent.entries[item.ordinal]
                for item in self.resolved
            )
        ):
            message = "lease differs from its exact frozen execution scope"
            raise ValueError(message)
        return self


class WorkerHello(JobModel):
    schema_version: SchemaOne
    progress_version: SchemaOne
    recovery_version: SchemaOne
    action: Literal["hello"]
    role: WorkerRole
    worker: WorkerIdentity
    archive_id: ArchiveIdField
    authority_digest: Sha256


class HelloReply(JobModel):
    schema_version: SchemaOne
    binding: ControllerBinding


class WorkerClaim(JobModel):
    schema_version: PrivateVersion
    progress_version: SchemaOne
    recovery_version: SchemaOne
    action: Literal["claim"]
    role: WorkerRole
    worker: WorkerIdentity
    binding: ControllerBinding

    target_profile: NativeTargetRegistration | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def negotiated(self) -> Self:
        if (self.schema_version == TARGET_JOB_VERSION) != (self.target_profile is not None):
            message = "target negotiation requires the original native enrollment reference"
            raise ValueError(message)
        return self


class Claimed(JobModel):
    schema_version: SchemaOne
    outcome: Literal["claimed"]
    lease: JobLease


class ClaimIdle(JobModel):
    schema_version: PrivateVersion
    outcome: Literal["idle"]
    reason: IdleReason

    @model_validator(mode="after")
    def negotiated_reason(self) -> Self:
        if (self.schema_version == TARGET_JOB_VERSION) != (self.reason == "target_unavailable"):
            message = "target custody refusals require the negotiated target protocol"
            raise ValueError(message)
        return self


ClaimReply = Annotated[Claimed | ClaimIdle, Field(discriminator="outcome")]


class StartedPayload(JobModel):
    kind: Literal["started"]
    companion_device: int = Field(strict=True, ge=0, le=_MAX_INTEGER)
    companion_inode: int = Field(strict=True, ge=1, le=_MAX_INTEGER)


class HeartbeatPayload(JobModel):
    kind: Literal["heartbeat"]


class ProgressPayload(MeasurementBatch):
    kind: Literal["progress"]


class ResolvedPayload(JobModel):
    kind: Literal["resolved"]
    repository_type: RepositoryTypeField
    repository_id: RepositoryIdField
    commit_sha: CommitShaField


class CheckpointPayload(JobModel):
    kind: Literal["checkpoint"]
    checkpoint: ExecutionCheckpoint


class TransactionPayload(JobModel):
    kind: Literal["transaction"]
    transaction_id: TransactionIdField


class OutcomePayload(JobModel):
    kind: Literal["outcome"]
    envelope: Envelope

    @model_validator(mode="after")
    def bounded_result(self) -> Self:
        if len(canonical_bytes(self.envelope)) > MAX_RESULT_BYTES:
            message = "job outcome exceeds its result byte limit"
            raise ValueError(message)
        return self


class DrainPayload(JobModel):
    kind: Literal["drain"]


ReportPayload = Annotated[
    StartedPayload
    | HeartbeatPayload
    | ProgressPayload
    | ResolvedPayload
    | CheckpointPayload
    | TransactionPayload
    | OutcomePayload
    | DrainPayload,
    Field(discriminator="kind"),
]


class ScopedFrame(JobModel):
    schema_version: PrivateVersion
    scope: AnyAttemptScope

    @model_validator(mode="after")
    def version_matches(self) -> Self:
        if (self.schema_version == TARGET_JOB_VERSION) != isinstance(
            self.scope, TargetAttemptScope
        ):
            message = "private message version differs from its signed attempt scope"
            raise ValueError(message)
        return self


class WorkerReport(ScopedFrame):
    action: Literal["report"]
    capability: Sha256 = Field(repr=False)
    sequence: int = Field(strict=True, ge=1, le=_MAX_INTEGER)
    payload: ReportPayload

    def persisted_payload(self) -> dict[str, object]:
        """Only nonsecret typed content; raw proof is deliberately excluded."""
        return self.payload.model_dump(mode="json")


class ReportAck(ScopedFrame):
    sequence: int = Field(strict=True, ge=1, le=_MAX_INTEGER)
    payload_digest: Sha256
    control: Literal["continue", "drain"]


class WorkerControlRequest(ScopedFrame):
    action: Literal["control"]
    capability: Sha256 = Field(repr=False)


class WorkerControlReply(ScopedFrame):
    cancel_requested: bool
    control: Literal["continue", "drain"]


WorkerRequest = Annotated[
    WorkerHello | WorkerClaim | WorkerReport | WorkerControlRequest,
    Field(discriminator="action"),
]


def _json_values(value: object, depth: int, count: list[int]) -> None:
    count[0] += 1
    if count[0] > MAX_JSON_NODES or depth > MAX_JSON_DEPTH:
        raise JobProtocolError
    if value is None or type(value) in {str, int, bool}:
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise JobProtocolError
        return
    if isinstance(value, dict):
        for key, member in value.items():
            if type(key) is not str:
                raise JobProtocolError
            _json_values(member, depth + 1, count)
        return
    if isinstance(value, list):
        for member in value:
            _json_values(member, depth + 1, count)
        return
    raise JobProtocolError


def canonical_bytes(value: object) -> bytes:
    if isinstance(value, JobModel | Envelope):
        value = value.model_dump(mode="json")
    try:
        _json_values(value, 0, [0])
        result = json.dumps(
            value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    except ValueError, TypeError, UnicodeError, RecursionError:
        raise JobProtocolError from None
    if len(result) > MAX_FRAME_BYTES:
        raise JobProtocolError
    return result


def decode_message[ModelT](authority: type[ModelT] | object, value: object) -> ModelT:
    """Validate the actual strict JSON wire, including open Envelope data."""
    try:
        return TypeAdapter(authority).validate_json(canonical_bytes(value))
    except ValueError, TypeError, UnicodeError, RecursionError:
        raise JobProtocolError from None


def payload_digest(payload: ReportPayload) -> str:
    return hashlib.sha256(b"hfcache\0jobs\0report\0v1\0" + canonical_bytes(payload)).hexdigest()


def attempt_capability(key: bytes, scope: AttemptScope) -> str:
    if type(key) is not bytes or not _MIN_KEY_BYTES <= len(key) <= _MAX_KEY_BYTES:
        raise JobProtocolError
    body = scope.model_dump(mode="json", exclude={"item_ordinal"})
    domain = (
        b"hfcache\0jobs\0attempt-capability\0v2\0"
        if isinstance(scope, TargetAttemptScope)
        else b"hfcache\0jobs\0attempt-capability\0v1\0"
    )
    return hmac.new(key, domain + canonical_bytes(body), hashlib.sha256).hexdigest()


def capability_digest(capability: str) -> str:
    try:
        parsed = TypeAdapter(Sha256).validate_python(capability)
    except ValueError, TypeError:
        raise JobProtocolError from None
    return hashlib.sha256(
        b"hfcache\0jobs\0capability-digest\0v1\0" + parsed.encode("ascii")
    ).hexdigest()


def valid_capability(expected_digest: str, capability: str) -> bool:
    try:
        parsed = TypeAdapter(Sha256).validate_python(expected_digest)
        return hmac.compare_digest(parsed, capability_digest(capability))
    except ValueError, TypeError, JobProtocolError:
        return False
