"""Protected source owner for the ordinary managed-mount profile (ADR180)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import cast

from hfcache.storage_provider_helper_effect_stage import (
    ORDINARY_EFFECT_BACKEND,
    HelperEffectSource,
    HelperEffectSourceError,
    decode_effect_source_profile,
)
from hfcache.storage_provider_helper_program import (
    HelperProgramApproval,
    HelperProgramError,
    ProtectedHelperProgram,
)
from hfcache.storage_provider_program import ProviderProgramInput

# Pin the separate ordinary child source in the protected parent. A Root
# configuration hash alone cannot assign a fixture or abort entry this role.
ORDINARY_EFFECT_STAGE_SHA256 = "be244e7f689a1cd7d187eeec554796dacbdb63d2932fdcc5b5cb62ef0221f5d2"


@dataclass(frozen=True, slots=True)
class HelperEffectProgramApproval(HelperProgramApproval):
    """Inert ordinary source selection and fixed libc hash."""

    libc_sha256: str


def _provider_input(source: HelperEffectSource) -> ProviderProgramInput:
    return ProviderProgramInput(source.name, Path(source.path), source.sha256)


def decode_helper_effect_program(raw: bytes) -> HelperEffectProgramApproval:
    """Parse and bind the ordinary child role to its exact source identity."""
    try:
        proposed = decode_effect_source_profile(raw)
    except HelperEffectSourceError:
        raise HelperProgramError from None
    if proposed.stage.sha256 != ORDINARY_EFFECT_STAGE_SHA256:
        raise HelperProgramError
    return HelperEffectProgramApproval(
        proposed.controller_id,
        proposed.selection_digest,
        proposed.profile,
        ORDINARY_EFFECT_BACKEND,
        _provider_input(proposed.stage),
        tuple(_provider_input(source) for source in proposed.helpers),
        proposed.libc_sha256,
    )


class ProtectedHelperEffectProgram(ProtectedHelperProgram):
    """Root-bound immutable source only, distinct from the abort-only owner."""

    @staticmethod
    def _decode_source_approval(raw: bytes) -> HelperEffectProgramApproval:
        return decode_helper_effect_program(raw)

    @property
    def approval(self) -> HelperEffectProgramApproval:
        return cast("HelperEffectProgramApproval", self._approval)
