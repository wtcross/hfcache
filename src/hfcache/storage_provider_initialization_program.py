"""Fixed protected source approvals for registered initialization (ADR175, ADR180)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import cast

from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, _directory
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_helper_effect_program import (
    HelperEffectProgramApproval,
    _provider_input,
)
from hfcache.storage_provider_helper_program import HelperProgramError, ProtectedHelperProgram
from hfcache.storage_provider_initialization_stage import ROLES, decode_initialization_profile
from hfcache.storage_provider_issuer_artifact import ProtectedProviderIssuerArtifact

_STAGE_SHA256 = "5881690e364463681488b5d04cfb711d93ceb055e87827ac698c42c652fba1b0"
_PROFILE_ERRORS = (KeyError, TypeError, ValueError, RecursionError)
_CAPTURE_KEY = object()
_SOURCE_MODE = 0o444
_PACKAGE = Path("lib/python3.14/site-packages/hfcache")


def _need(condition: object) -> None:
    if not condition:
        raise HelperProgramError


def decode_initialization_program(raw: bytes, *, role: str) -> HelperEffectProgramApproval:
    try:
        profile = decode_initialization_profile(raw, verifier, role=role)
        _need(profile.stage.sha256 == _STAGE_SHA256)
    except _PROFILE_ERRORS:
        raise HelperProgramError from None
    return HelperEffectProgramApproval(
        profile.controller_id,
        profile.selection_digest,
        profile.profile,
        verifier.ORDINARY_EFFECT_BACKEND,
        _provider_input(profile.stage),
        tuple(_provider_input(item) for item in profile.helpers),
        profile.libc_sha256,
    )


class _KernelProgram(ProtectedHelperProgram):
    role: str

    def __init__(self, bootstrap: ProtectedProviderBootstrap, path: Path) -> None:
        self._capture_owner = DescriptorCustody(self)
        super().__init__(bootstrap, path)

    def _retire(self, descriptors: list[int]) -> None:
        try:
            super()._retire(descriptors)
        finally:
            if self._uncertain_descriptors:
                # Keep the original owner through failed construction.
                self._capture_owner.opaque()

    @classmethod
    def _decode_source_approval(cls, raw: bytes) -> HelperEffectProgramApproval:
        return decode_initialization_program(raw, role=cls.role)

    @property
    def approval(self) -> HelperEffectProgramApproval:
        return cast("HelperEffectProgramApproval", self._approval)


class MountControlProgram(_KernelProgram):
    role = "mount-control"


class UnmountControlProgram(_KernelProgram):
    role = "unmount-control"


class MountCreatedArchiveProgram(_KernelProgram):
    role = "mount-created-archive"


_PROGRAMS = (
    MountControlProgram,
    UnmountControlProgram,
    MountCreatedArchiveProgram,
)


class ProtectedInitializationPrograms:
    """Capture all three optional native roles against the same selected artifact."""

    def __init__(
        self,
        bootstrap: ProtectedProviderBootstrap,
        artifact: ProtectedProviderIssuerArtifact,
        *,
        _key: object,
    ) -> None:
        _need(_key is _CAPTURE_KEY and type(bootstrap) is ProtectedProviderBootstrap)
        _need(type(artifact) is ProtectedProviderIssuerArtifact and artifact.bootstrap is bootstrap)
        self.bootstrap, self.artifact = bootstrap, artifact
        directory = bootstrap.settings.state_directory / "provider-programs"
        self._roles = tuple(
            program(bootstrap, directory / (program.role + ".json")) for program in _PROGRAMS
        )
        self.validate()

    @classmethod
    def capture_optional(
        cls, bootstrap: ProtectedProviderBootstrap, artifact: ProtectedProviderIssuerArtifact
    ) -> ProtectedInitializationPrograms | None:
        _need(
            cls is ProtectedInitializationPrograms and type(bootstrap) is ProtectedProviderBootstrap
        )
        _need(type(artifact) is ProtectedProviderIssuerArtifact and artifact.bootstrap is bootstrap)
        bootstrap.validate()
        state = bootstrap.settings.state_directory
        directory = state / "provider-programs"
        custody = DescriptorCustody(bootstrap)
        parent = _directory(state, owner_uid=0)
        custody.adopt(parent)
        try:
            try:
                os.stat("provider-programs", dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                return None
            fd = _directory(directory, owner_uid=0)
            custody.adopt(fd)
            try:
                present = []
                for role in ROLES:
                    try:
                        os.stat(role + ".json", dir_fd=fd, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    present.append(role)
            finally:
                custody.close(fd)
        finally:
            custody.close(parent)
        if not present:
            return None
        _need(tuple(present) == ROLES)
        _need(
            bootstrap.settings.profile == "native"
            and bootstrap.settings.archive_mode == "manual-writer"
        )
        return cls(bootstrap, artifact, _key=_CAPTURE_KEY)

    def validate(self) -> None:
        self.artifact.validate()
        _need(
            self.artifact.bootstrap is self.bootstrap
            and tuple(type(p) for p in self._roles) == _PROGRAMS
        )
        manifest = self.artifact.manifest
        approved = {entry.path: entry for entry in manifest.entries}
        libc = tuple(row.sha256 for row in manifest.os_files if row.role == "libc")
        directory = self.bootstrap.settings.state_directory / "provider-programs" / "sources"
        for program in self._roles:
            program.validate()
            _need(program.bootstrap is self.bootstrap and (program.approval.libc_sha256,) == libc)
            for source in (program.approval.stage, *program.approval.helpers):
                _need(source.path.parent == directory)
                entry = approved.get(str(_PACKAGE / source.path.name))
                _need(
                    entry is not None
                    and entry.sha256 == source.sha256
                    and entry.mode == _SOURCE_MODE
                )

    def for_role(self, role: str) -> _KernelProgram:
        _need(type(role) is str and role in ROLES)
        program = self._roles[ROLES.index(role)]
        _need(program.role == role and type(program) is _PROGRAMS[ROLES.index(role)])
        return program
