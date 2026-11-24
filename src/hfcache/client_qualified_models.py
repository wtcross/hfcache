"""Typed client model for the explicitly negotiated target-qualified read protocol."""

from typing import Self

from pydantic import Field, model_validator

from hfcache.client_models import ClientIndexedRead, ClientRead, Identifier, exact_version
from hfcache.models import parse_timestamp
from hfcache.qualified_read_models import QualifiedRead


class ClientQualifiedRead(QualifiedRead):
    """Validate the qualified observation and schema-1 command receipt as a unit."""

    request_id: Identifier
    next_cursor: str | None = Field(min_length=1, max_length=256, pattern=r"^[!-~]+$")

    @model_validator(mode="before")
    @classmethod
    def required_envelope_version(cls, value: object) -> object:
        if not isinstance(value, dict) or not isinstance(value.get("envelope"), dict):
            message = "missing envelope"
            raise ValueError(message)  # noqa: TRY004 - Pydantic validator
        exact_version(value["envelope"].get("schema_version"))
        return value

    @model_validator(mode="after")
    def coherent_envelope(self) -> Self:
        started = parse_timestamp(self.envelope.started_at)
        completed = parse_timestamp(self.envelope.completed_at)
        if completed < started or (self.envelope.exit_code == 0 and self.envelope.errors):
            message = "inconsistent qualified envelope evidence"
            raise ValueError(message)
        return self

    @property
    def archive_id(self) -> str:
        return self.observation.original_archive_id

    @property
    def config_fingerprint(self) -> str:
        return self.observation.catalog_identity


type MetadataRead = ClientRead | ClientIndexedRead | ClientQualifiedRead
