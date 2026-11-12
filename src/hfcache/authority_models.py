"""Pure private authority identities; deployment permission is never serialized."""

import hashlib
import json
import math
import re
from typing import Literal, Self

from pydantic import ConfigDict, Field, field_validator, model_validator

from hfcache.job_models import SchemaOne  # noqa: TC001 - Pydantic runtime fields
from hfcache.models import (
    ArchiveIdField,
    DurableModel,
    Sha256,
)

AuthorityPhase = Literal[
    "unselected", "importing", "verified", "selected", "frozen", "restore_paused"
]
LegacyFamily = Literal[
    "configuration",
    "api_operation",
    "verifier_operation",
    "intent_disposition",
    "scheduled_observation",
    "host_configuration",
    "host_schedule",
    "host_observer",
    "legacy_schedule",
]
LegacyOutcome = Literal[
    "known_original", "unknown", "not_admitted", "retired_unknown", "observation_only"
]
MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_INVENTORY_RECORDS = 8192
MAX_INVENTORY_BYTES = 512 * 1024 * 1024
MAX_JSON_DEPTH = 64
MAX_JSON_NODES = 1048576


def canonical(value: object) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def value_digest(value: object) -> str:
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            message = "duplicate authority JSON field"
            raise ValueError(message)
        result[key] = value
    return result


def _constant(_value: str) -> None:
    message = "nonfinite authority JSON value"
    raise ValueError(message)


def decode_json(raw: str | bytes) -> object:
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    if len(text.encode("utf-8")) > MAX_SOURCE_BYTES:
        message = "authority JSON exceeds its byte budget"
        raise ValueError(message)
    value = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    pending = [(value, 0)]
    visited = 0
    while pending:
        item, depth = pending.pop()
        visited += 1
        if depth > MAX_JSON_DEPTH or visited > MAX_JSON_NODES:
            message = "authority JSON exceeds its structural budget"
            raise ValueError(message)
        if isinstance(item, dict):
            for key in item:
                key.encode("utf-8")
            pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            pending.extend((child, depth + 1) for child in item)
        elif isinstance(item, str):
            item.encode("utf-8")
        elif isinstance(item, float) and not math.isfinite(item):
            message = "nonfinite authority JSON value"
            raise ValueError(message)
    return value


class AuthorityModel(DurableModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)

    @classmethod
    def decode(cls, raw: str | bytes) -> Self:
        return cls.model_validate_json(canonical(decode_json(raw)))


class SelectionIdentity(AuthorityModel):
    """The marker's outer schema is independent of this database schema version."""

    archive_id: ArchiveIdField
    controller_id: ArchiveIdField
    lock_inode: str = Field(min_length=1, max_length=20)
    bootstrap_digest: Sha256
    generation: str = Field(min_length=32, max_length=32)
    schema_version: int = Field(strict=True, ge=11, le=2147483647)
    verification_digest: Sha256

    @field_validator("generation")
    @classmethod
    def generation_identity(cls, value: str) -> str:
        if re.fullmatch(r"[a-f0-9]{32}", value) is None:
            message = "invalid authority generation"
            raise ValueError(message)
        return value

    @field_validator("lock_inode")
    @classmethod
    def owner_inode(cls, value: str) -> str:
        if re.fullmatch(r"[1-9][0-9]{0,19}", value) is None or int(value) > 2**64 - 1:
            message = "invalid original owner-lock inode"
            raise ValueError(message)
        return value

    def revalidated(self) -> Self:
        return type(self).model_validate_json(self.model_dump_json())


def identity_digest(identity: SelectionIdentity) -> str:
    return value_digest(identity.revalidated().model_dump(mode="json"))


class ImportDelegation(AuthorityModel):
    """Historical root authorization, never a substitute for a current live guard."""

    schema_version: SchemaOne
    root_proposal_digest: Sha256
    root_guard_digest: Sha256
    subject: str = Field(min_length=1, max_length=128, pattern=r"\A[A-Za-z0-9][A-Za-z0-9._:-]*\z")
    source_reference: str = Field(min_length=1, max_length=4096)
    grant: Literal["config-write/import"]
    identity_projection_digest: Sha256

    def public_projection(self) -> dict[str, str]:
        return {
            "authentication_method": "basic",
            "credential_class": "rest-writer",
            "subject": self.subject,
            "source_reference": self.source_reference,
            "grant": self.grant,
        }

    @model_validator(mode="after")
    def projection_binding(self) -> Self:
        if (
            not self.source_reference.isprintable()
            or "\x00" in self.source_reference
            or self.identity_projection_digest != value_digest(self.public_projection())
        ):
            message = "maintenance delegation differs from its public identity projection"
            raise ValueError(message)
        return self


class LegacyRecord(AuthorityModel):
    """Validated inert source, deliberately without executable job intent."""

    schema_version: SchemaOne
    family: LegacyFamily
    source_id: str = Field(min_length=1, max_length=512)
    original_id: str = Field(min_length=1, max_length=512)
    source_version: int = Field(strict=True, ge=1, le=1)
    source_digest: Sha256
    byte_count: int = Field(strict=True, ge=1, le=MAX_SOURCE_BYTES)
    raw_text: str | None
    result_text: str | None = None
    result_digest: Sha256 | None = None
    original_state: str = Field(min_length=1, max_length=64)
    outcome: LegacyOutcome
    principal_class: Literal["rest-reader", "rest-writer"] | None = None
    key_digest: Sha256 | None = None
    request_digest: Sha256 | None = None
    route: str | None = Field(default=None, max_length=256)
    metadata_json: str = Field(min_length=2, max_length=MAX_SOURCE_BYTES)
    backup_reference: str | None = Field(default=None, max_length=512)
    ready: bool = True

    @model_validator(mode="after")
    def coherent(self) -> Self:
        for value in (self.source_id, self.original_id, self.original_state):
            if not value.isprintable() or "\x00" in value:
                message = "invalid legacy source identity"
                raise ValueError(message)
        if self.raw_text is None:
            if self.family != "scheduled_observation":
                message = "only protected observation handles omit raw source bytes"
                raise ValueError(message)
        else:
            raw = self.raw_text.encode("utf-8")
            if len(raw) != self.byte_count or hashlib.sha256(raw).hexdigest() != self.source_digest:
                message = "legacy source bytes differ from their digest"
                raise ValueError(message)
        if (self.result_text is None) != (self.result_digest is None):
            message = "legacy result identity is incomplete"
            raise ValueError(message)
        if self.result_text is not None:
            result = self.result_text.encode("utf-8")
            if (
                len(result) > MAX_SOURCE_BYTES
                or hashlib.sha256(result).hexdigest() != self.result_digest
            ):
                message = "legacy original result bytes differ from their digest"
                raise ValueError(message)
        if (self.outcome == "known_original") != (self.result_text is not None):
            message = "legacy outcome contradicts original result availability"
            raise ValueError(message)
        if (self.principal_class is None) != (self.key_digest is None):
            message = "legacy opaque principal/key binding is incomplete"
            raise ValueError(message)
        metadata = decode_json(self.metadata_json)
        if not isinstance(metadata, dict) or len(self.metadata_json.encode()) > MAX_SOURCE_BYTES:
            message = "legacy metadata must be bounded JSON object"
            raise ValueError(message)
        return self

    def evidence_digest(self) -> str:
        return value_digest(self.model_dump(mode="json"))


class ImportInventory(AuthorityModel):
    schema_version: SchemaOne
    archive_id: ArchiveIdField
    records: tuple[LegacyRecord, ...] = Field(max_length=MAX_INVENTORY_RECORDS)
    configuration_json: str = Field(min_length=2, max_length=MAX_SOURCE_BYTES)
    source_plan_json: str = Field(min_length=2, max_length=65536)
    file_manifest_json: str = Field(min_length=2, max_length=4 * 1024 * 1024)
    sources_digest: Sha256
    total_bytes: int = Field(strict=True, ge=1, le=MAX_INVENTORY_BYTES)
    ready: bool

    @model_validator(mode="after")
    def coherent(self) -> Self:
        identities = [(r.family, r.source_id, r.original_id) for r in self.records]
        if identities != sorted(set(identities)):
            message = "legacy source identities must be ordered and unique"
            raise ValueError(message)
        digests = [record.evidence_digest() for record in self.records]
        total = sum(
            record.byte_count + len((record.result_text or "").encode()) for record in self.records
        )
        if (
            self.sources_digest
            != value_digest(
                {
                    "records": digests,
                    "files": decode_json(self.file_manifest_json),
                    "plan": decode_json(self.source_plan_json),
                }
            )
            or self.total_bytes != total
            or self.ready != all(record.ready for record in self.records)
            or not isinstance(decode_json(self.configuration_json), dict)
            or not isinstance(decode_json(self.source_plan_json), dict)
        ):
            message = "inventory counts, digests or readiness differ from its sources"
            raise ValueError(message)
        return self


class AuthorityFamilyUsage(AuthorityModel):
    family: str = Field(min_length=1, max_length=64)
    rows: int = Field(strict=True, ge=0)
    row_limit: int = Field(strict=True, ge=1)
    accounted_bytes: int = Field(strict=True, ge=0)
    byte_limit: int = Field(strict=True, ge=1024)

    @model_validator(mode="after")
    def within_native_limits(self) -> Self:
        if self.rows > self.row_limit or self.accounted_bytes > self.byte_limit:
            message = "authority evidence exceeds its native capacity"
            raise ValueError(message)
        return self


class AuthorityStorageUsage(AuthorityModel):
    source_original_bytes: int = Field(strict=True, ge=0, le=536870912)
    source_original_byte_limit: Literal[536870912]
    families: tuple[AuthorityFamilyUsage, ...] = Field(min_length=10, max_length=10)

    @model_validator(mode="after")
    def ordered_families(self) -> Self:
        names = [family.family for family in self.families]
        if names != sorted(set(names)):
            message = "authority usage families must be ordered and unique"
            raise ValueError(message)
        return self


class AuthorityStatus(AuthorityModel):
    schema_version: SchemaOne
    generation: str | None
    phase: AuthorityPhase
    admission_frozen: bool
    sources_digest: Sha256 | None
    verification_digest: Sha256 | None
    selection: SelectionIdentity | None
    state_version: int = Field(strict=True, ge=1)
    transition_id: str = Field(pattern=r"\A[a-f0-9]{32}\z")
    storage: AuthorityStorageUsage


class LegacyHistoryRecord(AuthorityModel):
    schema_version: SchemaOne
    family: LegacyFamily
    source_id: str
    original_id: str
    original_state: str
    outcome: LegacyOutcome
    principal_class: Literal["rest-reader", "rest-writer"] | None
    source_digest: Sha256
    byte_count: int
    result_digest: Sha256 | None
    ready: bool


class LegacyHistoryPage(AuthorityModel):
    schema_version: SchemaOne
    records: tuple[LegacyHistoryRecord, ...] = Field(max_length=100)
    next_after: int | None
