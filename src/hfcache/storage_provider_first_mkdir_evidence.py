"""Bounded private original-validation diagnostic. No filesystem or SQL authority."""

from __future__ import annotations

import errno
import hashlib
import json
import re
from typing import TYPE_CHECKING

from hfcache.storage_provider_protocol import _canonical, decode_reply

if TYPE_CHECKING:
    from hfcache.storage_provider_intake import ProviderExecutionIntake
    from hfcache.storage_provider_protocol import ProviderNativeReceipt

KIND = "storage-provider-first-mkdir-refusal"
MAX_FIRST_MKDIR_BYTES = 2048
_DEVICE_COMPONENTS = 2
_DIRECTORY_COUNT = 3
_DIGEST = r"[a-f0-9]{64}"
_DOMAIN = b"hfcache-storage-provider-first-mkdir-v1\0"
_VALIDATION_DOMAIN = b"hfcache-storage-validation-v1\0"


class FirstMkdirEvidenceError(ValueError):
    """The private diagnostic differs from the protected adopted original."""


def _require(value: object) -> None:
    if not value:
        raise FirstMkdirEvidenceError


def reserved_leaf(request_digest: str, context_digest: str, approval_digest: str) -> str:
    values = [request_digest, context_digest, approval_digest]
    _require(all(type(value) is str and re.fullmatch(_DIGEST, value) for value in values))
    return "probe-" + hashlib.sha256(_DOMAIN + _canonical(values)).hexdigest()[:16]


def require_original_refusal(
    receipt: ProviderNativeReceipt,
    intake: ProviderExecutionIntake,
    approval: tuple[str, str, str] | None,
) -> None:
    """Compare exact joined return/observation to immutable selection and inventory."""
    raw = receipt.evidence_bytes
    request = intake.message.request
    if (
        raw is None
        or approval is None
        or request is None
        or not 0 < len(raw) <= MAX_FIRST_MKDIR_BYTES
    ):
        raise FirstMkdirEvidenceError
    try:
        canonical = receipt.canonical_bytes
        _require(decode_reply(len(canonical).to_bytes(4, "big") + canonical) == receipt)
        _require(
            receipt.command == "execute"
            and (
                receipt.controller_id,
                receipt.operation_id,
                receipt.owner_id,
                receipt.request_digest,
            )
            == (
                intake.message.controller_id,
                intake.message.operation_id,
                intake.message.owner_id,
                request.digest,
            )
        )
        doc = json.loads(raw)
        _require(type(doc) is dict and _canonical(doc) == raw)
        _require(
            request.target_id == "default"
            and request.action == "validate"
            and request.original_root is not None
        )
        (original,) = [
            owner
            for owner in intake.context.owners
            if owner.original and owner.target_id == "default"
        ]
        if original.identity is None or not original.possibly_realized:
            raise FirstMkdirEvidenceError
        _require(approval[0] == request.archive_id == original.archive_id)
        _require(
            (request.spec_version, request.spec_digest)
            == (original.spec_version, original.spec_digest)
        )
        _require(type(doc["device"]) is list and len(doc["device"]) == _DEVICE_COMPONENTS)
        _require(all(type(n) is int and 0 <= n < 2**32 for n in doc["device"]))
        _require(type(doc["mount_id"]) is int and 0 < doc["mount_id"] < 2**64)
        for field in ("health_inode", "store_inode"):
            v = doc[field]
            _require(type(v) is str and re.fullmatch(r"[1-9][0-9]{0,19}", v) and int(v) < 2**64)
        _require(
            len({doc["store_inode"], doc["health_inode"], original.identity[2]}) == _DIRECTORY_COUNT
        )
        expected = {
            "schema_version": 1,
            "kind": KIND,
            "request_digest": request.digest,
            "context_digest": intake.context.digest,
            "approval_digest": approval[2],
            "target_id": "default",
            "archive_id": original.archive_id,
            "sentinel_sha256": approval[1],
            "endpoint": original.identity[0],
            "filesystem_id": original.identity[1],
            "root_inode": original.identity[2],
            "mount_id": doc["mount_id"],
            "device": doc["device"],
            "store_inode": doc["store_inode"],
            "health_inode": doc["health_inode"],
            "name": reserved_leaf(request.digest, intake.context.digest, approval[2]),
            "syscall": "mkdirat",
            "mode": 0o700,
            "errno": errno.EROFS,
            "absent_before": True,
            "absent_after": True,
        }
        _require(raw == _canonical(expected))
        _require(
            receipt.phase == "observed" and receipt.error_code is None and receipt.message is None
        )
        _require(
            receipt.observation_bytes
            == _canonical(
                {
                    "observed_at": receipt.observed_at,
                    "status": "unavailable",
                    "archive_id": None,
                    "evidence_digest": hashlib.sha256(_VALIDATION_DOMAIN + raw).hexdigest(),
                }
            )
        )
    except (KeyError, TypeError, ValueError, UnicodeError, RecursionError):
        raise FirstMkdirEvidenceError from None
