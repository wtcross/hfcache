"""Pure storage identity and lifecycle contracts (INV-026, decisions 171/172).

These values grant no mount, SQL, initialization or execution authority. Binding
authorization and live mount/sentinel/semantics checks belong to the provider.
"""

import re
from ipaddress import IPv4Address
from pathlib import PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.config_models import SchemaOne  # noqa: TC001 - Pydantic runtime version validator
from hfcache.job_contract import JobModel
from hfcache.models import ArchiveIdField, Sha256, as_tuple
from hfcache.target_identity import TargetId  # noqa: TC001 - shared public Pydantic field

LEGACY_TARGET_ID = "default"
PositiveVersion = Annotated[int, Field(strict=True, ge=1)]

# A closed initial profile; deployment may authorize a subset, never add options.
MountOption = Literal["rw", "hard", "nosuid", "nodev", "noexec", "vers=4.2", "nconnect=4"]
REQUIRED_MOUNT_OPTIONS = frozenset({"rw", "hard", "nosuid", "nodev", "noexec"})


class NfsBinding(JobModel):
    """Exact client source, not a NAS dataset name, URL or command fragment."""

    server: str = Field(min_length=1, max_length=253)
    export: str = Field(min_length=2, max_length=1024)
    mount_options: Annotated[
        tuple[MountOption, ...], BeforeValidator(as_tuple), Field(min_length=5, max_length=7)
    ]

    @model_validator(mode="after")
    def canonical(self) -> Self:
        if re.fullmatch(r"[0-9.]+", self.server):
            try:
                canonical_ip = str(IPv4Address(self.server))
            except ValueError:
                message = "numeric server must be a canonical IPv4 address"
                raise ValueError(message) from None
            if canonical_ip != self.server:
                message = "numeric server must be a canonical IPv4 address"
                raise ValueError(message)
        labels = self.server.split(".")
        if any(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) is None for label in labels
        ):
            message = "server must be a canonical lowercase DNS name or IPv4 spelling"
            raise ValueError(message)
        parts = self.export.split("/")
        if (
            not self.export.startswith("/")
            or any(not part or part in {".", ".."} for part in parts[1:])
            or re.fullmatch(r"/[A-Za-z0-9_./-]+", self.export) is None
        ):
            message = "export must be an absolute canonical NFS client path"
            raise ValueError(message)
        options = self.mount_options
        if tuple(sorted(set(options))) != options or not set(options) >= REQUIRED_MOUNT_OPTIONS:
            message = "mount options must be unique, sorted and include the required safe profile"
            raise ValueError(message)
        return self


class TargetSnapshot(JobModel):
    """Immutable execution scope; friendly names and current default are absent."""

    target_id: TargetId
    spec_version: PositiveVersion
    archive_id: ArchiveIdField
    provider: Literal["host-nfs-v1"]
    provider_version: SchemaOne
    provider_policy_version: PositiveVersion
    provider_policy_digest: Sha256
    binding: NfsBinding
    capacity_domain: TargetId
    capacity_policy_version: PositiveVersion


class TargetDefinition(JobModel):
    """Desired SQL state is independent from provider observations."""

    resource_version: PositiveVersion
    name: str = Field(min_length=1, max_length=80)
    desired_state: Literal["enabled", "draining", "disabled", "retired"]
    spec: TargetSnapshot

    @model_validator(mode="after")
    def display_name(self) -> Self:
        if self.name != self.name.strip() or any(
            re.match(r"[\x00-\x1f\x7f]", char) is not None for char in self.name
        ):
            message = "target name must be trimmed and contain no control characters"
            raise ValueError(message)
        return self


def validate_target_set(targets: tuple[TargetDefinition, ...], *, default_target_id: str) -> None:
    """Reject static identity aliases; physical alias checks still require realization."""
    ids = [target.spec.target_id for target in targets]
    names = [target.name.casefold() for target in targets]
    archives = [target.spec.archive_id for target in targets]
    if any(len(set(values)) != len(values) for values in (ids, names, archives)):
        message = "duplicate target identity, name or archive UUID"
        raise ValueError(message)
    if LEGACY_TARGET_ID not in ids:
        message = "registry must retain the original adopted target identity"
        raise ValueError(message)
    defaults = [target for target in targets if target.spec.target_id == default_target_id]
    if len(defaults) != 1 or defaults[0].desired_state != "enabled":
        message = "default must identify exactly one enabled target"
        raise ValueError(message)
    for index, target in enumerate(targets):
        binding = target.spec.binding
        root = PurePosixPath(binding.export)
        for other in targets[index + 1 :]:
            candidate = other.spec.binding
            path = PurePosixPath(candidate.export)
            if candidate.server == binding.server and (
                root == path or root in path.parents or path in root.parents
            ):
                message = "duplicate or overlapping NFS exports"
                raise ValueError(message)


def select_legacy_target(*, requested_target_id: str | None = None) -> str:
    """Schema1 never follows the mutable default or accepts multi-target scope."""
    if requested_target_id not in {None, LEGACY_TARGET_ID}:
        message = "legacy scope is pinned to the original adopted target"
        raise ValueError(message)
    return LEGACY_TARGET_ID


def require_target_transition(
    current: TargetDefinition,
    replacement: TargetDefinition,
    *,
    accepted_work: bool,
    executor_stopped: bool,
) -> None:
    """Drain preserves accepted work; stop proof is external, never a timeout."""
    if (
        current.spec != replacement.spec
        or replacement.resource_version != current.resource_version + 1
    ):
        message = "lifecycle edits must preserve the exact target spec and advance resource version"
        raise ValueError(message)
    allowed = {
        "enabled": {"enabled", "draining"},
        "draining": {"draining", "enabled", "disabled"},
        "disabled": {"disabled", "enabled", "retired"},
        "retired": {"retired"},
    }
    if replacement.desired_state not in allowed[current.desired_state]:
        message = "invalid target lifecycle transition"
        raise ValueError(message)
    if replacement.desired_state in {"disabled", "retired"} and (
        accepted_work or not executor_stopped
    ):
        message = "target disable/retire requires drained accepted work and stopped executor proof"
        raise ValueError(message)
