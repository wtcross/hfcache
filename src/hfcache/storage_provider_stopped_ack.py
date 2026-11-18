"""Closed selected-controller acknowledgement data for an exact stopped outcome."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.storage_provider_inventory_codec import _load, _object, _text, canonical
from hfcache.storage_provider_protocol import _canonical as native_canonical
from hfcache.storage_provider_protocol import decode_request, encode_request

if TYPE_CHECKING:
    from hfcache.storage_provider_protocol import ProviderMessage
    from hfcache.storage_provider_stopped_outcome import ProviderStoppedOutcome

MAX_STOPPED_ACK_BYTES = 1024
STOPPED_ACK_PREFIX = b'{"committed_result_digest":'
MAX_STOPPED_COMPLETION_QUERY_BYTES = MAX_STOPPED_ACK_BYTES + 128
STOPPED_COMPLETION_QUERY_PREFIX = b'{"completion_ack_json":'
_HEADER_BYTES = 4
_KIND = "storage-provider-stopped-ack"
_DOMAIN = b"hfcache-storage-provider-stopped-ack-v1\0"
_RESULT_DOMAIN = b"hfcache-storage-provider-committed-result-v1\0"
_HASH = r"[a-f0-9]{64}"
_ID = r"[a-f0-9]{32}"
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_FIELDS = {
    "schema_version",
    "kind",
    "controller_id",
    "operation_id",
    "owner_id",
    "request_digest",
    "context_digest",
    "stopped_report_digest",
    "committed_result_digest",
}


class ProviderStoppedAcknowledgementError(ValueError):
    def __init__(self) -> None:
        super().__init__("invalid-provider-stopped-ack")


def _need(value: object) -> None:
    if not value:
        raise ProviderStoppedAcknowledgementError


@dataclass(frozen=True, slots=True)
class ProviderStoppedAcknowledgement:
    """Exact result acknowledgement data, without transport or release authority."""

    controller_id: str
    operation_id: str
    owner_id: str
    request_digest: str
    context_digest: str
    stopped_report_digest: str
    committed_result_digest: str
    canonical_bytes: bytes
    digest: str


def stopped_result_columns(
    outcome: ProviderStoppedOutcome,
) -> tuple[str, str, str, str, str, str, str, str | None, str | None]:
    """Expected immutable SQL result columns, computed from the exact native report."""
    receipt = outcome.receipt
    observation = receipt.observation_bytes or native_canonical(
        {
            "observed_at": receipt.observed_at,
            "status": "unavailable",
            "archive_id": None,
            "evidence_digest": None,
        }
    )
    value = _load(observation, MAX_STOPPED_ACK_BYTES)
    if outcome.unmount is not None and outcome.unmount.dispatch_digest is not None:
        _need(value["status"] == "unmounted" and receipt.error_code is None)
    else:
        _need(value["status"] in {"ready", "unavailable"})
        _need(value["status"] != "ready" or receipt.error_code is None)
    succeeded = value["status"] in {"ready", "unmounted"}
    return (
        receipt.operation_id,
        receipt.owner_id,
        receipt.request_digest,
        "succeeded" if succeeded else "failed",
        value["observed_at"],
        observation.decode(),
        outcome.digest,
        receipt.error_code,
        receipt.message,
    )


def committed_result_digest(values: tuple[object, ...]) -> str:
    return hashlib.sha256(_RESULT_DOMAIN + canonical(values)).hexdigest()


def decode_stopped_ack(frame: bytes) -> ProviderStoppedAcknowledgement:
    try:
        _need(
            type(frame) is bytes
            and _HEADER_BYTES < len(frame) <= MAX_STOPPED_ACK_BYTES + _HEADER_BYTES
        )
        raw = frame[_HEADER_BYTES:]
        _need(int.from_bytes(frame[:_HEADER_BYTES], "big") == len(raw))
        value = _object(_load(raw, MAX_STOPPED_ACK_BYTES), _FIELDS)
        _need(canonical(value) == raw)
        _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
        _need(value["kind"] == _KIND)
        return ProviderStoppedAcknowledgement(
            _text(value["controller_id"], _UUID),
            _text(value["operation_id"], _ID),
            _text(value["owner_id"], _ID),
            _text(value["request_digest"], _HASH),
            _text(value["context_digest"], _HASH),
            _text(value["stopped_report_digest"], _HASH),
            _text(value["committed_result_digest"], _HASH),
            raw,
            hashlib.sha256(_DOMAIN + raw).hexdigest(),
        )
    except (ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        raise ProviderStoppedAcknowledgementError from None


def encode_stopped_ack(outcome: ProviderStoppedOutcome, committed: tuple[object, ...]) -> bytes:
    """Require the exact immutable result row before encoding its acknowledgement."""
    _need(committed == stopped_result_columns(outcome))
    receipt = outcome.receipt
    body = canonical(
        {
            "schema_version": 1,
            "kind": _KIND,
            "controller_id": receipt.controller_id,
            "operation_id": receipt.operation_id,
            "owner_id": receipt.owner_id,
            "request_digest": receipt.request_digest,
            "context_digest": outcome.context_digest,
            "stopped_report_digest": outcome.digest,
            "committed_result_digest": committed_result_digest(committed),
        }
    )
    frame = len(body).to_bytes(_HEADER_BYTES, "big") + body
    decode_stopped_ack(frame)
    return frame


def require_stopped_ack(
    acknowledgement: ProviderStoppedAcknowledgement, outcome: ProviderStoppedOutcome
) -> None:
    expected = encode_stopped_ack(outcome, stopped_result_columns(outcome))
    _need(decode_stopped_ack(expected) == acknowledgement)


def stopped_ack_message(acknowledgement: ProviderStoppedAcknowledgement) -> ProviderMessage:
    """Use the existing observation scope for authentication and reply correlation."""
    return decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": acknowledgement.controller_id,
                "operation_id": acknowledgement.operation_id,
                "owner_id": acknowledgement.owner_id,
                "request_digest": acknowledgement.request_digest,
                "command": "observe",
            }
        )
    )


def encode_stopped_completion_query(committed_ack: bytes) -> bytes:
    """Frame a read-only query for the exact acknowledgement already offered."""
    ack = decode_stopped_ack(committed_ack)
    raw = canonical({"completion_ack_json": ack.canonical_bytes.decode()})
    _need(len(raw) <= MAX_STOPPED_COMPLETION_QUERY_BYTES)
    return len(raw).to_bytes(_HEADER_BYTES, "big") + raw


def decode_stopped_completion_query(frame: bytes) -> ProviderStoppedAcknowledgement:
    try:
        _need(
            type(frame) is bytes
            and _HEADER_BYTES < len(frame) <= MAX_STOPPED_COMPLETION_QUERY_BYTES + _HEADER_BYTES
        )
        raw = frame[_HEADER_BYTES:]
        _need(int.from_bytes(frame[:_HEADER_BYTES], "big") == len(raw))
        value = _object(_load(raw, MAX_STOPPED_COMPLETION_QUERY_BYTES), {"completion_ack_json"})
        _need(canonical(value) == raw)
        body = _text(value["completion_ack_json"], r"[ -~]{1,1023}\n").encode()
        return decode_stopped_ack(len(body).to_bytes(_HEADER_BYTES, "big") + body)
    except (ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        raise ProviderStoppedAcknowledgementError from None


def stopped_completion_evidence(ack: ProviderStoppedAcknowledgement) -> bytes:
    """Correlate authenticated observation with the original SQL ACK, without authority."""
    return native_canonical(
        {"kind": "storage-provider-stopped-completion", "ack_digest": ack.digest}
    )
