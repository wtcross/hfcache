"""Closed execute-intake2 data only (INV026, ADR177/180).

Python3.12 stdlib. Exact message1/context1 bytes bind immutable intent; neither
this DTO nor its digest qualifies a peer, complete inventory or native custody.
No transport, selected authority, host effect or SQL outcome is implemented here.
"""

from __future__ import annotations

import hashlib
import json
import struct
from dataclasses import dataclass
from typing import cast

from hfcache.storage_provider_inventory_codec import (
    MAX_CONTEXT_BYTES,
    ProviderExecutionContext,
    canonical,
    decode_execution_context,
    require_context_message,
)
from hfcache.storage_provider_protocol import (
    MAX_REQUEST_BYTES,
    ProviderMessage,
    decode_request,
    encode_request,
)

MAX_EXECUTION_INTAKE_BYTES = 2 * (MAX_REQUEST_BYTES + MAX_CONTEXT_BYTES) + 4096
_HEADER = struct.Struct("!I")
_DOMAIN = b"hfcache-storage-provider-execution-intake-v2\0"
_PREFIX = b'{"context_json":'
_MIDDLE = b',"message_json":'
_SUFFIX = b',"schema_version":2}\n'
_HEX = frozenset(b"0123456789abcdefABCDEF")
_ESCAPES = frozenset(b'"\\/bfnrt')
_MIN_STRING_BYTE = 0x20


class ProviderIntakeError(ValueError):
    """Fixed data refusal without source bodies, host details or native errors."""

    def __init__(self) -> None:
        super().__init__("invalid-provider-execution-intake")


def _need(value: object) -> None:
    if not value:
        raise ProviderIntakeError


@dataclass(frozen=True, slots=True)
class ProviderExecutionIntake:
    """Inert framed-data projection; construction grants no execution authority."""

    message: ProviderMessage
    context: ProviderExecutionContext
    canonical_bytes: bytes
    digest: str


def execution_intake_payload_size(header: bytes) -> int:
    """Bound four header bytes before a receiver allocates the outer payload."""
    _need(type(header) is bytes and len(header) == _HEADER.size)
    size = _HEADER.unpack(header)[0]
    _need(0 < size <= MAX_EXECUTION_INTAKE_BYTES)
    return size


def _string_end(raw: bytes, start: int, maximum: int) -> int:
    """Scan one bounded flat JSON string without constructing decoded values."""
    _need(start < len(raw) and raw[start] == ord('"'))
    index = start + 1
    while index < len(raw):
        _need(index - start <= 2 * maximum + 1)
        value = raw[index]
        if value == ord('"'):
            return index + 1
        _need(value >= _MIN_STRING_BYTE)
        if value == ord("\\"):
            index += 1
            _need(index < len(raw))
            escape = raw[index]
            if escape == ord("u"):
                _need(index + 4 < len(raw))
                _need(all(raw[position] in _HEX for position in range(index + 1, index + 5)))
                index += 4
            else:
                _need(escape in _ESCAPES)
        index += 1
    raise ProviderIntakeError


def _flat_outer(raw: bytes) -> None:
    """Exact3-key/version2 grammar BEFORE json.loads allocates any object tree.

    Canonical order also prevents unknown/duplicate/oversized key tokens and
    nested values from reaching the JSON decoder. Only two string values exist;
    the sole number is the fixed token2. Decoded byte bounds are checked next.
    """
    _need(raw.startswith(_PREFIX))
    index = _string_end(raw, len(_PREFIX), MAX_CONTEXT_BYTES)
    _need(raw.startswith(_MIDDLE, index))
    index = _string_end(raw, index + len(_MIDDLE), MAX_REQUEST_BYTES)
    _need(index + len(_SUFFIX) == len(raw) and raw.startswith(_SUFFIX, index))


def decode_execution_intake(frame: bytes) -> ProviderExecutionIntake:
    """Decode closed data only; actual controller/peer/journal proof is separate."""
    try:
        _need(type(frame) is bytes and len(frame) >= _HEADER.size)
        size = execution_intake_payload_size(frame[: _HEADER.size])
        _need(len(frame) == _HEADER.size + size)
        raw = frame[_HEADER.size :]
        _flat_outer(raw)
        # The scanner admitted exactly two string values and integer2, no tree.
        value = cast("dict[str, str | int]", json.loads(raw))
        message_raw = cast("str", value["message_json"]).encode("utf-8")
        context_raw = cast("str", value["context_json"]).encode("utf-8")
        _need(0 < len(message_raw) <= MAX_REQUEST_BYTES)
        _need(0 < len(context_raw) <= MAX_CONTEXT_BYTES)
        message = decode_request(_HEADER.pack(len(message_raw)) + message_raw)
        context = decode_execution_context(context_raw)
        _need(message_raw == message.canonical_bytes and context_raw == context.canonical_bytes)
        require_context_message(context, message)
        _need(raw == canonical(value))
        return ProviderExecutionIntake(
            message, context, raw, hashlib.sha256(_DOMAIN + raw).hexdigest()
        )
    except (ValueError, TypeError, UnicodeError, KeyError, OverflowError, RecursionError):
        raise ProviderIntakeError from None


def encode_execution_intake(message: ProviderMessage, context: ProviderExecutionContext) -> bytes:
    """Frame exact typed inner data without supplying any private live owner."""
    try:
        _need(type(message) is ProviderMessage and type(context) is ProviderExecutionContext)
        _need(decode_request(encode_request(message)) == message)
        _need(decode_execution_context(context.canonical_bytes) == context)
        require_context_message(context, message)
        raw = canonical(
            {
                "schema_version": 2,
                "message_json": message.canonical_bytes.decode("utf-8"),
                "context_json": context.canonical_bytes.decode("utf-8"),
            }
        )
        _need(0 < len(raw) <= MAX_EXECUTION_INTAKE_BYTES)
        return _HEADER.pack(len(raw)) + raw
    except (ValueError, TypeError, UnicodeError, KeyError, OverflowError, RecursionError):
        raise ProviderIntakeError from None


_CHECKPOINT_KIND = "storage-provider-original-checkpoint-intake"
_CHECKPOINT_PREFIX = b'{"kind":"storage-provider-original-checkpoint-intake","message_json":'
_CHECKPOINT_SUFFIX = b',"schema_version":1}\n'
_CHECKPOINT_DOMAIN = b"hfcache-storage-provider-original-checkpoint-intake-v1\0"
MAX_CHECKPOINT_INTAKE_BYTES = (
    2 * MAX_REQUEST_BYTES + len(_CHECKPOINT_PREFIX) + len(_CHECKPOINT_SUFFIX) + 2
)


@dataclass(frozen=True, slots=True)
class OriginalCheckpointIntake:
    """The separate typed inspection request, before live issuer qualification."""

    message: ProviderMessage
    canonical_bytes: bytes
    digest: str


def decode_checkpoint_intake(frame: bytes) -> OriginalCheckpointIntake:
    """Check one bounded canonical envelope and its exact original claim."""
    try:
        _need(type(frame) is bytes and len(frame) >= _HEADER.size)
        size = _HEADER.unpack_from(frame)[0]
        _need(0 < size <= MAX_CHECKPOINT_INTAKE_BYTES and len(frame) == _HEADER.size + size)
        raw = frame[_HEADER.size :]
        _need(raw.startswith(_CHECKPOINT_PREFIX))
        end = _string_end(raw, len(_CHECKPOINT_PREFIX), MAX_REQUEST_BYTES)
        _need(len(raw) == end + len(_CHECKPOINT_SUFFIX) and raw.startswith(_CHECKPOINT_SUFFIX, end))
        value = json.loads(raw)
        _need(raw == canonical(value))
        message_raw = value["message_json"].encode("utf-8")
        _need(0 < len(message_raw) <= MAX_REQUEST_BYTES)
        message = decode_request(_HEADER.pack(len(message_raw)) + message_raw)
        _need(message.canonical_bytes == message_raw and message.command == "execute")
        request = message.request
        _need(
            request is not None
            and request.target_id == "default"
            and request.action == "validate"
            and request.original_root is not None
            and request.archive_subdirectory is None
        )
        return OriginalCheckpointIntake(
            message, raw, hashlib.sha256(_CHECKPOINT_DOMAIN + raw).hexdigest()
        )
    except (ValueError, TypeError, UnicodeError, KeyError, OverflowError, RecursionError):
        raise ProviderIntakeError from None


def encode_checkpoint_intake(message: ProviderMessage) -> bytes:
    """Serialize the bound validation request without an inventory or effect grant."""
    try:
        _need(type(message) is ProviderMessage)
        raw = canonical(
            {
                "schema_version": 1,
                "kind": _CHECKPOINT_KIND,
                "message_json": message.canonical_bytes.decode("utf-8"),
            }
        )
        _need(0 < len(raw) <= MAX_CHECKPOINT_INTAKE_BYTES)
        frame = _HEADER.pack(len(raw)) + raw
        _need(decode_checkpoint_intake(frame).message == message)
    except (ValueError, TypeError, UnicodeError, KeyError, OverflowError, RecursionError):
        raise ProviderIntakeError from None
    else:
        return frame
