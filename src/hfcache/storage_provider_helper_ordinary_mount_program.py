"""Separate protected source approval for the ordinary effect-mode entry."""

from __future__ import annotations

from typing import cast

from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache.storage_provider_helper_effect_program import (
    HelperEffectProgramApproval,
    _provider_input,
)
from hfcache.storage_provider_helper_ordinary_mount_stage import decode_mount_effect_profile
from hfcache.storage_provider_helper_program import HelperProgramError, ProtectedHelperProgram

ORDINARY_MOUNT_EFFECT_STAGE_SHA256 = (
    "fc08c5cf49da026edc753b4fa9501fd1025f086873663f7599e776dfe96de60c"
)
_PROFILE_ERRORS = (KeyError, TypeError, ValueError, RecursionError)


def decode_ordinary_mount_effect_program(raw: bytes) -> HelperEffectProgramApproval:
    """Select only the pinned effect entry and its exact captured sources."""
    try:
        proposed = decode_mount_effect_profile(raw, verifier)
        if proposed.stage.sha256 != ORDINARY_MOUNT_EFFECT_STAGE_SHA256:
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


class ProtectedOrdinaryMountEffectProgram(ProtectedHelperProgram):
    """Readonly effect-mode source custody. It cannot compose a launch or grant."""

    @staticmethod
    def _decode_source_approval(raw: bytes) -> HelperEffectProgramApproval:
        return decode_ordinary_mount_effect_program(raw)

    @property
    def approval(self) -> HelperEffectProgramApproval:
        return cast("HelperEffectProgramApproval", self._approval)
