"""Pure frozen execution values and synchronous safety acknowledgements (INV-025).

Workers receive values and callbacks, never SQL capabilities. Catalog observations
describe the current Library independently of the immutable execution selection.
"""

import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Event
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.config import ApplicationConfig, Revision, StorageConfig
from hfcache.config_models import SchemaOne  # noqa: TC001 - Pydantic fields
from hfcache.identity import (
    CommitSha,
    RepositoryIdentity,
    TransactionId,
    parse_commit_sha,
    parse_selector,
)
from hfcache.job_contract import JobModel, JobVersionedModel
from hfcache.job_measurements import MAX_BYTE_COUNTER
from hfcache.job_target import TARGET_JOB_VERSION, target_root
from hfcache.models import (
    ArchivePath,
    CommitShaField,
    PublicationIdField,
    RepositoryIdField,
    RepositoryTypeField,
    Sha256,
    Timestamp,
    TransactionIdField,
    as_tuple,
)
from hfcache.storage_models import storage_spec_digest
from hfcache.tags import Tags  # noqa: TC001 - Pydantic validates the annotated value

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping

    from hfcache.job_measurements import MetricKind
    from hfcache.job_models import StoredJobIntent
    from hfcache.storage_models import BoundStorageSpec, StorageProviderPolicy

_DIGEST_LENGTH = 64


class ExecutionControlLostError(RuntimeError):
    """An unacknowledged safety boundary must abort the joined command."""


ExecutionControlLost = ExecutionControlLostError


class ExecutionCancelledError(RuntimeError):
    """A requested cancellation reached a boundary that can unwind and join."""


ExecutionCancelled = ExecutionCancelledError


class LibraryMetadataEntry(JobModel):
    repository_type: RepositoryTypeField
    repository_id: RepositoryIdField
    version: int = Field(strict=True, ge=1)
    enabled: bool
    revision: Revision
    tags: Tags

    @property
    def identity(self) -> RepositoryIdentity:
        return RepositoryIdentity.of(self.repository_type, self.repository_id)


class LibraryMetadataSnapshot(JobVersionedModel):
    schema_version: SchemaOne
    observed_at: Timestamp
    entries: Annotated[
        tuple[LibraryMetadataEntry, ...], BeforeValidator(as_tuple), Field(max_length=10_000)
    ]

    @model_validator(mode="after")
    def complete_bound(self) -> Self:
        keys = tuple(entry.identity for entry in self.entries)
        if len(set(keys)) != len(keys) or len(self.model_dump_json().encode()) > 8 * 1024 * 1024:
            message = "current Library metadata is duplicate or exceeds the execution bound"
            raise ValueError(message)
        return self

    def curation_fingerprint(self) -> str:
        payload = {
            "schema_version": 1,
            "repositories": [
                {
                    "type": entry.repository_type,
                    "id": entry.repository_id,
                    "tags": list(entry.tags),
                }
                for entry in sorted(self.entries, key=lambda value: value.identity.sort_key)
            ],
        }
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


class ExecutionCheckpoint(JobModel):
    phase: Literal[
        "transferring", "prepared", "publishing", "committed", "retained_reference", "verifying"
    ]
    repository_type: RepositoryTypeField
    repository_id: RepositoryIdField
    commit_sha: CommitShaField
    transaction_id: TransactionIdField | None = None
    publication_id: PublicationIdField | None = None
    publication_generation: int | None = Field(default=None, strict=True, ge=1)
    manifest_sha256: Sha256 | None = None
    manifest_path: ArchivePath | None = None
    tree_path: ArchivePath | None = None
    revision_ref_path: ArchivePath | None = None
    current_ref_path: ArchivePath | None = None
    previous: Annotated[
        tuple[CommitShaField, PublicationIdField] | None, BeforeValidator(as_tuple)
    ] = None

    @model_validator(mode="after")
    def phase_evidence(self) -> Self:
        publication = (
            self.publication_id,
            self.publication_generation,
            self.manifest_sha256,
            self.manifest_path,
            self.tree_path,
            self.revision_ref_path,
            self.current_ref_path,
        )
        if self.phase == "transferring":
            valid = all(
                value is None for value in (*publication, self.transaction_id, self.previous)
            )
        else:
            valid = all(value is not None for value in publication)
            if self.phase in {"prepared", "publishing"}:
                valid = valid and self.transaction_id is not None
            if self.phase in {"retained_reference", "verifying"}:
                valid = valid and self.transaction_id is None
        if not valid:
            message = "execution checkpoint evidence contradicts its phase"
            raise ValueError(message)
        return self


def _noop_checkpoint(_checkpoint: ExecutionCheckpoint) -> None:
    pass


@dataclass(frozen=True, slots=True)
class ExecutionProgress:
    """Actual work, independent of integrity success or external-effect evidence."""

    repository_type: Literal["model", "dataset"]
    repository_id: str
    metric: MetricKind
    delta: int
    total: int | None

    def __post_init__(self) -> None:
        RepositoryIdentity.of(self.repository_type, self.repository_id)
        if (
            self.metric not in {"transferred_bytes", "verification_read_bytes"}
            or type(self.delta) is not int
            or self.delta < 0
            or (self.total is not None and (type(self.total) is not int or self.total < 0))
        ):
            message = "execution progress requires exact nonnegative work measurements"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class ExecutionHooks:
    config_fingerprint: str
    managed_repositories: tuple[str, ...]
    pinned_shas: Mapping[str, str]
    metadata: LibraryMetadataSnapshot | None
    resolved: Callable[[RepositoryIdentity, CommitSha], None]
    checkpoint: Callable[[ExecutionCheckpoint], None] = _noop_checkpoint
    transaction: Callable[[TransactionId], None] | None = None
    progress: Callable[[ExecutionProgress], None] | None = None
    _lost: Event = field(default_factory=Event, init=False, repr=False, compare=False)
    _cancelled: Event = field(default_factory=Event, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if len(self.config_fingerprint) != _DIGEST_LENGTH or any(
            character not in "0123456789abcdef" for character in self.config_fingerprint
        ):
            message = "execution fingerprint must be a canonical SHA-256"
            raise ValueError(message)
        pins = dict(self.pinned_shas)
        for selector, sha in pins.items():
            if parse_selector(selector).identity.selector != selector:
                message = "execution pins require whole canonical selectors"
                raise ValueError(message)
            parse_commit_sha(sha)
        object.__setattr__(self, "pinned_shas", MappingProxyType(pins))
        object.__setattr__(self, "managed_repositories", tuple(self.managed_repositories))

    def require_control(self) -> None:
        if self._lost.is_set():
            message = "execution authority was lost at an earlier checkpoint"
            raise ExecutionControlLost(message)

    def lose_control(self) -> None:
        self._lost.set()

    def request_cancel(self) -> None:
        self._cancelled.set()

    def require_work(self) -> None:
        self.require_control()
        if self._cancelled.is_set():
            message = "cancellation reached a joined execution boundary"
            raise ExecutionCancelled(message)

    def record_progress(self, event: ExecutionProgress) -> None:
        """A captured-safe callback for SDK threads; no ambient context is needed."""
        self.require_control()
        if event.delta > MAX_BYTE_COUNTER or (
            event.total is not None and event.total > MAX_BYTE_COUNTER
        ):
            self.lose_control()
            message = "execution byte measurement exceeds unsigned64-bit capacity"
            raise ExecutionControlLost(message)
        try:
            if self.progress is not None:
                self.progress(event)
        except Exception as error:
            self.lose_control()
            message = "execution progress cannot retain trusted measurement state"
            raise ExecutionControlLost(message) from error


_execution: ContextVar[ExecutionHooks | None] = ContextVar("job_execution", default=None)


@contextmanager
def execution_hooks(hooks: ExecutionHooks | None) -> Generator[None]:
    """Scope trusted values; producers use submit_with_context's separate copies."""
    if hooks is None:
        yield
        return
    if (active := current_execution()) is not None and active is not hooks:
        message = "different execution authorities cannot be nested"
        raise ExecutionControlLost(message)
    token = _execution.set(hooks)
    try:
        yield
    finally:
        _execution.reset(token)


def current_execution() -> ExecutionHooks | None:
    return _execution.get()


def record_progress(event: ExecutionProgress) -> None:
    if (hooks := current_execution()) is not None:
        hooks.record_progress(event)


def execution_fingerprint(config: ApplicationConfig) -> str:
    actual = config.fingerprint()
    hooks = current_execution()
    if hooks is not None:
        hooks.require_control()
    if hooks is not None and actual != hooks.config_fingerprint:
        hooks.lose_control()
        message = "materialized configuration differs from claimed execution provenance"
        raise ExecutionControlLost(message)
    return actual if hooks is None else hooks.config_fingerprint


def acknowledge(checkpoint: ExecutionCheckpoint) -> None:
    hooks = current_execution()
    if hooks is None:
        return
    safe = checkpoint.phase not in {"committed"}
    (hooks.require_work if safe else hooks.require_control)()
    try:
        hooks.checkpoint(checkpoint)
        (hooks.require_work if safe else hooks.require_control)()
    except ExecutionCancelled:
        raise
    except ExecutionControlLost:
        hooks.lose_control()
        raise
    except Exception as error:
        hooks.lose_control()
        message = "execution checkpoint acknowledgement was lost"
        raise ExecutionControlLost(message) from error


def acknowledge_resolution(identity: RepositoryIdentity, sha: CommitSha) -> None:
    hooks = current_execution()
    if hooks is None:
        return
    hooks.require_work()
    if (pinned := hooks.pinned_shas.get(identity.selector)) is not None and pinned != sha:
        message = "upstream facts differ from the persisted immutable revision"
        hooks.lose_control()
        raise ExecutionControlLost(message)
    try:
        hooks.resolved(identity, sha)
        hooks.require_work()
    except ExecutionCancelled:
        raise
    except ExecutionControlLost:
        hooks.lose_control()
        raise
    except Exception as error:
        hooks.lose_control()
        message = "resolved revision acknowledgement was lost"
        raise ExecutionControlLost(message) from error


def acknowledge_transaction(transaction_id: TransactionId) -> None:
    hooks = current_execution()
    if hooks is None:
        return
    hooks.require_control()
    if hooks.transaction is None:
        return
    try:
        hooks.transaction(transaction_id)
    except ExecutionControlLost:
        hooks.lose_control()
        raise
    except Exception as error:
        hooks.lose_control()
        message = "transaction identity acknowledgement was lost"
        raise ExecutionControlLost(message) from error


def materialize(
    intent: StoredJobIntent,
    bootstrap: ApplicationConfig,
    *,
    spec: BoundStorageSpec | None = None,
    policy: StorageProviderPolicy | None = None,
) -> ApplicationConfig:
    """Combine real frozen product values with already trusted protected bootstrap.

    The caller verifies the protected bootstrap digest before using this pure
    function. Desired references remain unchanged; persisted SHA pins are separate.
    """
    root = bootstrap.storage.archive_root
    if intent.schema_version == TARGET_JOB_VERSION:
        if (
            spec is None
            or policy is None
            or (spec.target_id, spec.archive_id, spec.spec_version, storage_spec_digest(spec))
            != (
                intent.target_id,
                intent.archive_id,
                intent.storage_spec_version,
                intent.storage_snapshot_digest,
            )
        ):
            message = "missing or contradictory immutable execution target"
            raise ValueError(message)
        root = target_root(bootstrap, spec, policy)
    elif (
        spec is not None or policy is not None or intent.archive_id != bootstrap.storage.archive_id
    ):
        message = "original execution differs from its protected bootstrap"
        raise ValueError(message)
    product = intent.policy
    storage = StorageConfig.model_validate(
        {
            "archive_root": str(root),
            "archive_id": intent.archive_id,
            "publication_mode": product.publication_mode,
            "maximum_revisions": product.maximum_revisions,
            "minimum_free_space_gib": product.minimum_free_space_gib,
            "minimum_free_space_percent": product.minimum_free_space_percent,
        }
    )
    return ApplicationConfig(
        schema_version=bootstrap.schema_version,
        hub=bootstrap.hub,
        storage=storage,
        sync=product.sync,
        verification=product.verification,
        repair=product.repair,
        repositories=tuple(entry.repository for entry in intent.entries)
        if intent.command != "verify"
        else (),
    )
