"""Strict private schema-upgrade handoffs; none grants live authority."""

from typing import Annotated, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.authority_models import AuthorityModel, SelectionIdentity
from hfcache.config_models import SchemaOne  # noqa: TC001 - strict Pydantic runtime version
from hfcache.database_backup_models import BackupManifest  # noqa: TC001 - Pydantic runtime field
from hfcache.models import RunIdField, Sha256, as_tuple

_MINIMUM_SCHEMA = 12


class UpgradeRootProposal(AuthorityModel):
    schema_version: SchemaOne
    transition_id: RunIdField
    server_config_digest: Sha256
    bootstrap_digest: Sha256
    database_directory: str = Field(min_length=1, max_length=4096)
    database_owner_uid: int = Field(strict=True, ge=0, le=4294967294)
    database_owner_gid: int = Field(strict=True, ge=0, le=4294967294)
    cutover_proposal: str = Field(min_length=1, max_length=4096)
    cutover_proposal_digest: Sha256
    # Older published root proposals predate this exact predecessor marker witness.
    predecessor_publication_id: RunIdField | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    initial_selection: SelectionIdentity
    preimage_bundle: str = Field(min_length=1, max_length=4096)
    preimage_manifest: BackupManifest
    preimage_manifest_digest: Sha256
    target_checksums: Annotated[tuple[Sha256, ...], BeforeValidator(as_tuple), Field(max_length=64)]
    final_backup: str = Field(min_length=1, max_length=4096)
    service_proposal: str = Field(min_length=1, max_length=4096)
    qualification_profile_digest: Sha256
    root_guard_digest: Sha256

    @model_validator(mode="after")
    def scope(self) -> Self:
        initial = self.initial_selection
        original = self.preimage_manifest
        if (
            initial.schema_version < _MINIMUM_SCHEMA
            or len(self.target_checksums) <= initial.schema_version
            or original.selection != initial
            or original.identity.bootstrap_digest != self.bootstrap_digest
            or original.identity.migration_checksums
            != self.target_checksums[: initial.schema_version]
        ):
            message = "upgrade requires an exact selected supported prefix and retained preimage"
            raise ValueError(message)
        paths = [self.preimage_bundle, self.final_backup, self.service_proposal]
        if len(set(paths)) != len(paths):
            message = "upgrade outputs must be distinct"
            raise ValueError(message)
        return self


class UpgradeServiceProposal(AuthorityModel):
    schema_version: SchemaOne
    root_proposal: str = Field(min_length=1, max_length=4096)
    root_proposal_digest: Sha256
    transition_id: RunIdField
    publication_id: RunIdField
    selection: SelectionIdentity
    final_backup: str = Field(min_length=1, max_length=4096)
    final_manifest_digest: Sha256
    service_guard_digest: Sha256
