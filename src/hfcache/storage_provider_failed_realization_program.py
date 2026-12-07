"""Separate protected source approval for the first-realization cleanup entry."""

from __future__ import annotations

import json
from typing import cast

from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache.storage_provider_failed_realization_stage import decode_cleanup_effect_profile
from hfcache.storage_provider_helper_effect_program import (
    HelperEffectProgramApproval,
    _provider_input,
)
from hfcache.storage_provider_helper_program import HelperProgramError, ProtectedHelperProgram

FAILED_REALIZATION_CLEANUP_STAGE_SHA256 = (
    "54101df02f2d156a684684359c462e54cd5d052abf6ed7600a7cd5bd45db673a"
)
_ORIGINAL_CLEANUP_STAGE_SHA256 = "4bb45db065feedb63370cbe1b29ffeef26ffef71ad5484a807a44240d4b4dff0"
_PROFILE_ERRORS = (KeyError, TypeError, ValueError, RecursionError)


def decode_failed_realization_cleanup_program(raw: bytes) -> HelperEffectProgramApproval:
    """Select only the pinned cleanup entry and its exact captured sources."""
    try:
        proposed = decode_cleanup_effect_profile(raw, verifier)
        if proposed.stage.sha256 != FAILED_REALIZATION_CLEANUP_STAGE_SHA256 and (
            proposed.stage.sha256 != _ORIGINAL_CLEANUP_STAGE_SHA256
            or json.loads(raw)["schema_version"] != 1
        ):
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


class ProtectedFailedRealizationCleanupProgram(ProtectedHelperProgram):
    """Root-selected immutable cleanup source, with a separately held gate and lease."""

    @staticmethod
    def _decode_source_approval(raw: bytes) -> HelperEffectProgramApproval:
        return decode_failed_realization_cleanup_program(raw)

    @property
    def approval(self) -> HelperEffectProgramApproval:
        return cast("HelperEffectProgramApproval", self._approval)

    @property
    def allows_prelaunch_abort(self) -> bool:
        return json.loads(self._configuration.body)["schema_version"] == 2  # noqa: PLR2004
