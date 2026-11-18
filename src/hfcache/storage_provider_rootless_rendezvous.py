"""Two private rootless startup records bound to one selected registration (ADR177)."""

from __future__ import annotations

import struct
import uuid
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hfcache.storage_provider_owner_registration import ProviderOwnerRegistration


class RegistrationPhase(bytes, Enum):
    QUEUED = b"HPA1"
    QUALIFIED = b"HPA2"


_FRAME = struct.Struct("!4s16s16s16s32s32s")
REGISTRATION_FRAME_BYTES = _FRAME.size
_ATTEMPT_BYTES = 16


def registration_frame(
    registration: ProviderOwnerRegistration, phase: RegistrationPhase, attempt_id: bytes
) -> bytes:
    if type(phase) is not RegistrationPhase or not (
        type(attempt_id) is bytes and len(attempt_id) == _ATTEMPT_BYTES and any(attempt_id)
    ):
        reason = "storage-provider-rootless-rendezvous-unverified"
        raise ValueError(reason)
    registration.encode()  # Require the same canonical scope as the subsequent OFD offer.
    scope = registration.scope
    return _FRAME.pack(
        phase.value,
        attempt_id,
        uuid.UUID(registration.boot_id).bytes,
        uuid.UUID(scope.controller_id).bytes,
        bytes.fromhex(scope.selection_digest),
        bytes.fromhex(scope.epoch_digest),
    )


def check_registration_frame(
    body: bytes,
    registration: ProviderOwnerRegistration,
    phase: RegistrationPhase,
    *,
    expected_attempt: bytes | None = None,
) -> bytes:
    if type(body) is not bytes or len(body) != _FRAME.size:
        reason = "storage-provider-rootless-rendezvous-unverified"
        raise ValueError(reason)
    attempt = _FRAME.unpack(body)[1]
    if (expected_attempt is not None and attempt != expected_attempt) or body != registration_frame(
        registration, phase, attempt
    ):
        reason = "storage-provider-rootless-rendezvous-unverified"
        raise ValueError(reason)
    return attempt
