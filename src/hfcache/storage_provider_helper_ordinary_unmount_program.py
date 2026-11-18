"""Separate protected source approval for the ordinary unmount entry."""

from __future__ import annotations

from typing import cast

from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache.storage_provider_helper_effect_program import (
    HelperEffectProgramApproval,
    _provider_input,
)
from hfcache.storage_provider_helper_ordinary_unmount_stage import decode_unmount_effect_profile
from hfcache.storage_provider_helper_program import HelperProgramError, ProtectedHelperProgram

ORDINARY_UNMOUNT_EFFECT_STAGE_SHA256 = (
    "bc63d927148a40fd21a2e1137c726dbca42379cae28d3897f278d9be95046316"
)
_PROFILE_ERRORS = (KeyError, TypeError, ValueError, RecursionError)


def decode_ordinary_unmount_effect_program(raw: bytes) -> HelperEffectProgramApproval:
    """Select only the pinned unmount entry and its exact captured sources."""
    try:
        proposed = decode_unmount_effect_profile(raw, verifier)
        if proposed.stage.sha256 != ORDINARY_UNMOUNT_EFFECT_STAGE_SHA256:
            raise HelperProgramError
    except _PROFILE_ERRORS:
        raise HelperProgramError from None
    return HelperEffectProgramApproval(
        proposed.controller_id,
        proposed.selection_digest,
        proposed.profile,
        verifier.ORDINARY_EFFECT_BACKEND,
        _provider_input(proposed.stage),
        tuple(_provider_input(source) for source in proposed.helpers),
        proposed.libc_sha256,
    )


class ProtectedOrdinaryUnmountEffectProgram(ProtectedHelperProgram):
    """Readonly ordinary-unmount source custody. It cannot compose a launch or grant."""

    @staticmethod
    def _decode_source_approval(raw: bytes) -> HelperEffectProgramApproval:
        return decode_ordinary_unmount_effect_program(raw)

    @property
    def approval(self) -> HelperEffectProgramApproval:
        return cast("HelperEffectProgramApproval", self._approval)
