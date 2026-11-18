"""Immutable context-sidecar1 data only (INV026, ADR177/180).

The paired admission digest and exact context/intake/peer bytes preserve host
history, not SQL completeness, a live received owner, effects or stopped custody.
Python3.12 stdlib; this codec performs no I/O and creates no native capability.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from hfcache.storage_provider_intake import (
    ProviderExecutionIntake,
    decode_execution_intake,
    encode_execution_intake,
)
from hfcache.storage_provider_inventory_codec import (
    MAX_CONTEXT_BYTES,
    ProviderExecutionContext,
    decode_execution_context,
    require_context_message,
)
from hfcache.storage_provider_received_intake import MAX_PEER_BINDING_BYTES, decode_peer_binding

if TYPE_CHECKING:
    from hfcache.storage_provider_protocol import ProviderMessage

MAX_CONTEXT_SIDECAR_BYTES = 2 * (MAX_CONTEXT_BYTES + MAX_PEER_BINDING_BYTES) + 16384
_PEER_DOMAIN = b"hfcache-storage-provider-received-peer-v1\0"
_SHA = r"[a-f0-9]{64}"
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_FIELDS = {
    "schema_version",
    "kind",
    "admission_digest",
    "intake_digest",
    "context_digest",
    "context_json",
    "peer_json",
    "peer_digest",
    "receiver",
}
_RECEIVER_FIELDS = {"process_id", "process_start", "boot_id", "selection_digest", "epoch_digest"}


class ProviderContextSidecarError(ValueError):
    """Fixed inert-format refusal, without peer/source/host details."""

    def __init__(self) -> None:
        super().__init__("provider-context-sidecar-unverified")


def _need(value: object) -> None:
    if not value:
        raise ProviderContextSidecarError


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _object(value: object, fields: set[str]) -> dict[str, Any]:
    _need(type(value) is dict and set(value) == fields)
    return cast("dict[str,Any]", value)


def _digest(value: object) -> str:
    _need(type(value) is str and re.fullmatch(_SHA, value))
    return cast("str", value)


@dataclass(frozen=True, slots=True)
class ProviderJournalReceiver:
    process_id: int
    process_start: int
    boot_id: str
    selection_digest: str
    epoch_digest: str


@dataclass(frozen=True, slots=True)
class ProviderJournalContext:
    """Readonly linked history; never a received/qualified-controller owner."""

    admission_digest: str
    intake_digest: str
    context: ProviderExecutionContext
    peer_binding: bytes
    peer_digest: str
    receiver: ProviderJournalReceiver
    canonical_bytes: bytes
    digest: str


def decode_context_sidecar(raw: bytes) -> ProviderJournalContext:
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_CONTEXT_SIDECAR_BYTES)
        envelope = _object(json.loads(raw, object_pairs_hook=_unique), {"body", "sha256"})
        _need(_canonical(envelope) == raw)
        body = _object(envelope["body"], _FIELDS)
        digest = hashlib.sha256(_canonical(body)).hexdigest()
        _need(_digest(envelope["sha256"]) == digest)
        _need(type(body["schema_version"]) is int and body["schema_version"] == 1)
        _need(body["kind"] == "storage-provider-context-sidecar")
        admission, intake = _digest(body["admission_digest"]), _digest(body["intake_digest"])
        _need(type(body["context_json"]) is str and type(body["peer_json"]) is str)
        context_raw, peer_raw = (
            body["context_json"].encode("utf-8"),
            body["peer_json"].encode("utf-8"),
        )
        context = decode_execution_context(context_raw)
        _need(_digest(body["context_digest"]) == context.digest)
        peer = decode_peer_binding(peer_raw)
        peer_digest = hashlib.sha256(_PEER_DOMAIN + peer_raw).hexdigest()
        _need(_digest(body["peer_digest"]) == peer_digest)
        receiver = _object(body["receiver"], _RECEIVER_FIELDS)
        _need(type(receiver["process_id"]) is int and 1 < receiver["process_id"] < 2**31)
        _need(type(receiver["process_start"]) is int and 0 < receiver["process_start"] < 2**64)
        _need(type(receiver["boot_id"]) is str and re.fullmatch(_UUID, receiver["boot_id"]))
        selection, epoch = _digest(receiver["selection_digest"]), _digest(receiver["epoch_digest"])
        _need((context.scope.selection_digest, context.scope.epoch_digest) == (selection, epoch))
        _need(peer["controller_id"] == context.scope.controller_id)
        _need(
            (peer["selection_digest"], peer["epoch_digest"], peer["boot_id"])
            == (selection, epoch, receiver["boot_id"])
        )
        _need(peer["receiver_process"] == [receiver["process_id"], receiver["process_start"]])
        return ProviderJournalContext(
            admission,
            intake,
            context,
            peer_raw,
            peer_digest,
            ProviderJournalReceiver(**receiver),
            raw,
            digest,
        )
    except (ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        raise ProviderContextSidecarError from None


def encode_context_sidecar(
    *, admission_digest: str, intake: object, peer_binding: bytes, receiver: ProviderJournalReceiver
) -> bytes:
    """Encode data only; the normal journal additionally requires live receipt custody."""
    try:
        _need(type(intake) is ProviderExecutionIntake and type(receiver) is ProviderJournalReceiver)
        value = cast("ProviderExecutionIntake", intake)
        _need(
            decode_execution_intake(encode_execution_intake(value.message, value.context)) == value
        )
        _need(type(peer_binding) is bytes)
        body = {
            "schema_version": 1,
            "kind": "storage-provider-context-sidecar",
            "admission_digest": admission_digest,
            "intake_digest": value.digest,
            "context_digest": value.context.digest,
            "context_json": value.context.canonical_bytes.decode("utf-8"),
            "peer_json": peer_binding.decode("utf-8"),
            "peer_digest": hashlib.sha256(_PEER_DOMAIN + peer_binding).hexdigest(),
            "receiver": {
                "process_id": receiver.process_id,
                "process_start": receiver.process_start,
                "boot_id": receiver.boot_id,
                "selection_digest": receiver.selection_digest,
                "epoch_digest": receiver.epoch_digest,
            },
        }
        raw = _canonical({"body": body, "sha256": hashlib.sha256(_canonical(body)).hexdigest()})
        decode_context_sidecar(raw)
    except (ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        raise ProviderContextSidecarError from None
    return raw


def require_context_admission(  # noqa: PLR0913 - bind every immutable admission1 fact
    sidecar: ProviderJournalContext,
    message: ProviderMessage,
    *,
    admission_digest: str,
    selected_epoch: bytes,
    selection_digest: str,
    boot_id: str,
    process_id: int,
    process_start: int,
) -> None:
    """Validate readonly paired history; no actual peer or SQL issuer is created."""
    _need(type(sidecar) is ProviderJournalContext)
    _need(decode_context_sidecar(sidecar.canonical_bytes) == sidecar)
    require_context_message(sidecar.context, message)
    rebuilt = decode_execution_intake(encode_execution_intake(message, sidecar.context))
    _need(rebuilt.digest == sidecar.intake_digest and sidecar.admission_digest == admission_digest)
    _need(
        sidecar.receiver
        == ProviderJournalReceiver(
            process_id,
            process_start,
            boot_id,
            selection_digest,
            hashlib.sha256(selected_epoch).hexdigest(),
        )
    )
