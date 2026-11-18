"""Bounded stopped-outcome data for selected validation, realization and unmount."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.storage_provider_inventory_codec import (
    _load,
    _number,
    _object,
    _text,
    require_context_message,
)
from hfcache.storage_provider_journal import _UNMOUNT_EVENT_COUNT, MAX_EVENTS
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    _canonical,
    decode_reply,
    require_reply_scope,
)

if TYPE_CHECKING:
    from hfcache.storage_provider_inventory_codec import ProviderExecutionContext
    from hfcache.storage_provider_protocol import ProviderMessage, ProviderNativeReceipt

_DOMAIN = b"hfcache-storage-provider-stopped-outcome-v1\0"
_KIND = "storage-provider-stopped-outcome"
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_HASH = r"[a-f0-9]{64}"
_OPERATION = r"[a-f0-9]{32}"
_ROOT_UNIT = r"hfcache-storage-provider(?:-test-[a-f0-9]{12})?\.service"
UNMOUNT_GATE_CLOSED = "ordinary-unmount-gate-closed"
_FIELDS = {
    "schema_version",
    "kind",
    "boot_id",
    "context_digest",
    "journal_sequence",
    "journal_event_digest",
    "payload",
    "receipt_json",
}


class ProviderStoppedOutcomeError(ValueError):
    def __init__(self) -> None:
        super().__init__("invalid-provider-stopped-outcome")


def _need(condition: object) -> None:
    if not condition:
        raise ProviderStoppedOutcomeError


def supports_stopped_outcome(message: ProviderMessage) -> bool:
    request = message.request
    return request is not None and (
        request.action == "validate"
        or (request.target_id != "default" and request.action in {"realize", "unmount"})
    )


@dataclass(frozen=True, slots=True)
class OrdinaryStoppedFacts:
    dispatch_digest: str
    mount_id: int
    helper_pid: int
    helper_start: int
    helper_cgroup: str


def _ordinary_facts(value: object, message: ProviderMessage) -> OrdinaryStoppedFacts:
    row = _object(value, {"dispatch_digest", "mount_id", "helper"})
    dispatch = _text(row["dispatch_digest"], _HASH)
    mount_id = _number(row["mount_id"])
    helper = _object(row["helper"], {"pid", "start_ticks", "cgroup"})
    pid = _number(helper["pid"])
    start = _number(helper["start_ticks"])
    group = _text(
        helper["cgroup"],
        rf"/system\.slice/{_ROOT_UNIT}/helper-{message.operation_id}-mount-archive",
    )
    _need(mount_id > 0 and pid > 1 and start > 0)
    return OrdinaryStoppedFacts(dispatch, mount_id, pid, start, group)


@dataclass(frozen=True, slots=True)
class ManagedRevalidationFacts:
    mount_id: int
    realization_operation_id: str
    realization_ack_digest: str


def _revalidation_facts(value: object, message: ProviderMessage) -> ManagedRevalidationFacts:
    row = _object(value, {"mount_id", "realization_operation_id", "realization_ack_digest"})
    mount_id = _number(row["mount_id"])
    operation = _text(row["realization_operation_id"], _OPERATION)
    ack = _text(row["realization_ack_digest"], _HASH)
    _need(mount_id > 0 and operation != message.operation_id)
    return ManagedRevalidationFacts(mount_id, operation, ack)


@dataclass(frozen=True, slots=True)
class ManagedUnmountStoppedFacts:
    mount_id: int
    realization_operation_id: str
    realization_ack_digest: str
    drain_digest: str
    dispatch_digest: str | None
    launch_digest: str
    helper_pid: int
    helper_start: int
    helper_cgroup: str


def _unmount_facts(value: object, message: ProviderMessage) -> ManagedUnmountStoppedFacts:
    row = _object(
        value,
        {
            "mount_id",
            "realization_operation_id",
            "realization_ack_digest",
            "drain_digest",
            "dispatch_digest",
            "launch_digest",
            "helper",
        },
    )
    mounted = _number(row["mount_id"])
    realization = _text(row["realization_operation_id"], _OPERATION)
    realization_ack = _text(row["realization_ack_digest"], _HASH)
    drain = _text(row["drain_digest"], _HASH)
    dispatch = None if row["dispatch_digest"] is None else _text(row["dispatch_digest"], _HASH)
    launch = _text(row["launch_digest"], _HASH)
    helper = _object(row["helper"], {"pid", "start_ticks", "cgroup"})
    pid, start = _number(helper["pid"]), _number(helper["start_ticks"])
    group = _text(
        helper["cgroup"],
        rf"/system\.slice/{_ROOT_UNIT}/helper-{message.operation_id}-unmount-archive",
    )
    _need(mounted > 0 and realization != message.operation_id and drain != dispatch)
    _need(pid > 1 and start > 0)
    return ManagedUnmountStoppedFacts(
        mounted, realization, realization_ack, drain, dispatch, launch, pid, start, group
    )


def managed_unmount_evidence(
    mount_id: int, drain_digest: str, dispatch_digest: str
) -> tuple[bytes, str]:
    """Inert public-evidence digest of the exact private fenced absence projection."""
    evidence = _canonical(
        {
            "schema_version": 1,
            "kind": "storage-provider-unmount-absence",
            "mount_id": mount_id,
            "drain_digest": drain_digest,
            "dispatch_digest": dispatch_digest,
        }
    )
    digest = hashlib.sha256(b"hfcache-storage-unmount-absence-v1\0" + evidence).hexdigest()
    return evidence, digest


def _require_unmounted_receipt(
    receipt: ProviderNativeReceipt, unmount: ManagedUnmountStoppedFacts
) -> None:
    _need(
        receipt.phase == "observed"
        and receipt.error_code is None
        and receipt.observation_bytes is not None
    )
    if receipt.observation_bytes is None:
        raise ProviderStoppedOutcomeError
    if unmount.dispatch_digest is None:
        raise ProviderStoppedOutcomeError
    evidence, digest = managed_unmount_evidence(
        unmount.mount_id, unmount.drain_digest, unmount.dispatch_digest
    )
    _need(receipt.evidence_bytes == evidence)
    observed = _object(
        _load(receipt.observation_bytes, MAX_EVIDENCE_BYTES),
        {"observed_at", "status", "archive_id", "evidence_digest"},
    )
    _need(
        observed
        == {
            "observed_at": receipt.observed_at,
            "status": "unmounted",
            "archive_id": None,
            "evidence_digest": digest,
        }
    )


def managed_unmount_gate_closed_evidence(
    mount_id: int, drain_digest: str, launch_digest: str
) -> bytes:
    """Bind verified refusal to the exact mounted target and closed helper gate."""
    return _canonical(
        {
            "schema_version": 1,
            "kind": UNMOUNT_GATE_CLOSED,
            "mount_id": mount_id,
            "drain_digest": drain_digest,
            "launch_digest": launch_digest,
        }
    )


def _require_unmount_gate_closed_receipt(
    receipt: ProviderNativeReceipt, unmount: ManagedUnmountStoppedFacts
) -> None:
    _need(
        receipt.phase == "refused"
        and receipt.error_code == "HFAPI023"
        and receipt.message == UNMOUNT_GATE_CLOSED
        and receipt.observation_bytes is None
        and receipt.evidence_bytes
        == managed_unmount_gate_closed_evidence(
            unmount.mount_id, unmount.drain_digest, unmount.launch_digest
        )
    )


def _require_unmount_tail(
    receipt: ProviderNativeReceipt,
    unmount: ManagedUnmountStoppedFacts,
    sequence: int,
    digest: str,
) -> None:
    _need(digest not in {unmount.drain_digest, unmount.dispatch_digest})
    if unmount.dispatch_digest is None:
        _need(sequence >= _UNMOUNT_EVENT_COUNT - 1)
        _require_unmount_gate_closed_receipt(receipt, unmount)
    else:
        _need(sequence >= _UNMOUNT_EVENT_COUNT)
        _require_unmounted_receipt(receipt, unmount)


@dataclass(frozen=True, slots=True)
class ProviderStoppedOutcome:
    """Canonical provenance. Authenticated, retained ownership is separate."""

    context_digest: str
    boot_id: str
    journal_sequence: int
    event_digest: str
    payload_pid: int | None
    payload_start: int | None
    cgroup: str | None
    receipt: ProviderNativeReceipt
    canonical_bytes: bytes
    digest: str
    ordinary: OrdinaryStoppedFacts | None = None
    revalidation: ManagedRevalidationFacts | None = None
    unmount: ManagedUnmountStoppedFacts | None = None


def decode_stopped_outcome(
    raw: bytes, *, context: ProviderExecutionContext, message: ProviderMessage
) -> ProviderStoppedOutcome:
    try:
        require_context_message(context, message)
        request = message.request
        _need(request is not None)
        if request is None:
            raise ProviderStoppedOutcomeError
        _need(supports_stopped_outcome(message))
        ordinary_realize = request.target_id != "default" and request.action == "realize"
        managed_validation = request.target_id != "default" and request.action == "validate"
        managed_unmount = request.target_id != "default" and request.action == "unmount"
        fields = _FIELDS
        if ordinary_realize:
            fields = fields | {"ordinary"}
        elif managed_validation:
            fields = fields | {"revalidation"}
        elif managed_unmount:
            fields = (fields - {"payload"}) | {"unmount"}
        record = _object(_load(raw, MAX_EVIDENCE_BYTES), fields)
        _need(_canonical(record) == raw)
        _need(type(record["schema_version"]) is int and record["schema_version"] == 1)
        _need(record["kind"] == _KIND and record["context_digest"] == context.digest)
        boot = _text(record["boot_id"], _UUID)
        sequence = _number(record["journal_sequence"], maximum=MAX_EVENTS)
        digest = _text(record["journal_event_digest"], _HASH)
        pid = start = group = None
        if not managed_unmount:
            payload = _object(record["payload"], {"pid", "start_ticks", "cgroup"})
            pid = _number(payload["pid"])
            start = _number(payload["start_ticks"])
            _need(sequence > 0 and pid > 1 and start > 0)
            group = _text(
                payload["cgroup"],
                rf"/system\.slice/{_ROOT_UNIT}/payload-{message.operation_id}-validate",
            )
        _need(type(record["receipt_json"]) is str)
        receipt_bytes = record["receipt_json"].encode()
        receipt = decode_reply(len(receipt_bytes).to_bytes(4, "big") + receipt_bytes)
        _need(receipt.canonical_bytes == receipt_bytes)
        require_reply_scope(message, receipt)
        _need(receipt.phase in {"observed", "refused"})
        ordinary = _ordinary_facts(record["ordinary"], message) if ordinary_realize else None
        revalidation = (
            _revalidation_facts(record["revalidation"], message) if managed_validation else None
        )
        unmount = _unmount_facts(record["unmount"], message) if managed_unmount else None
        if ordinary is not None:
            _need(sequence > 1 and (ordinary.helper_pid, ordinary.helper_start) != (pid, start))
        if unmount is not None:
            _require_unmount_tail(receipt, unmount, sequence, digest)
        return ProviderStoppedOutcome(
            context.digest,
            boot,
            sequence,
            digest,
            pid,
            start,
            group,
            receipt,
            raw,
            hashlib.sha256(_DOMAIN + raw).hexdigest(),
            ordinary,
            revalidation,
            unmount,
        )
    except (ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        raise ProviderStoppedOutcomeError from None


def encode_stopped_outcome(
    value: dict[str, object], *, context: ProviderExecutionContext, message: ProviderMessage
) -> bytes:
    try:
        raw = _canonical(value)
    except (ValueError, TypeError, UnicodeError, OverflowError, RecursionError):
        raise ProviderStoppedOutcomeError from None
    return decode_stopped_outcome(raw, context=context, message=message).canonical_bytes
