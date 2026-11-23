"""Two private rootless startup records bound to one selected registration (ADR177)."""

from __future__ import annotations

import struct
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hfcache.storage_provider_owner_registration import ProviderOwnerRegistration


class RegistrationPhase(bytes, Enum):
    QUEUED = b"HPA1"
    QUALIFIED = b"HPA3"


_FRAME = struct.Struct("!4s16s16s16s32s32s")
_EXPIRY = struct.Struct("!Q")
REGISTRATION_FRAME_BYTES = _FRAME.size + _EXPIRY.size
_ATTEMPT_BYTES = 16


@dataclass(frozen=True, slots=True)
class RegistrationNotice:
    attempt: bytes
    expires_ns: int


def registration_frame(
    registration: ProviderOwnerRegistration,
    phase: RegistrationPhase,
    attempt_id: bytes,
    *,
    expires_ns: int = 0,
) -> bytes:
    if type(phase) is not RegistrationPhase or not (
        type(attempt_id) is bytes and len(attempt_id) == _ATTEMPT_BYTES and any(attempt_id)
    ):
        reason = "storage-provider-rootless-rendezvous-unverified"
        raise ValueError(reason)
    if type(expires_ns) is not int or not (
        expires_ns == 0 if phase is RegistrationPhase.QUEUED else 0 < expires_ns < 2**64
    ):
        reason = "storage-provider-rootless-rendezvous-unverified"
        raise ValueError(reason)
    registration.encode()  # Require the same canonical scope as the subsequent OFD offer.
    scope = registration.scope
    frame = _FRAME.pack(
        phase.value,
        attempt_id,
        uuid.UUID(registration.boot_id).bytes,
        uuid.UUID(scope.controller_id).bytes,
        bytes.fromhex(scope.selection_digest),
        bytes.fromhex(scope.epoch_digest),
    )
    return frame + (_EXPIRY.pack(expires_ns) if phase is RegistrationPhase.QUALIFIED else b"")


def check_registration_frame(
    body: bytes,
    registration: ProviderOwnerRegistration,
    phase: RegistrationPhase,
    *,
    expected_attempt: bytes | None = None,
) -> RegistrationNotice:
    size = REGISTRATION_FRAME_BYTES if phase is RegistrationPhase.QUALIFIED else _FRAME.size
    if type(body) is not bytes or len(body) != size:
        reason = "storage-provider-rootless-rendezvous-unverified"
        raise ValueError(reason)
    attempt = _FRAME.unpack_from(body)[1]
    expires_ns = (
        _EXPIRY.unpack_from(body, _FRAME.size)[0] if phase is RegistrationPhase.QUALIFIED else 0
    )
    if (expected_attempt is not None and attempt != expected_attempt) or body != registration_frame(
        registration, phase, attempt, expires_ns=expires_ns
    ):
        reason = "storage-provider-rootless-rendezvous-unverified"
        raise ValueError(reason)
    return RegistrationNotice(attempt, expires_ns)
