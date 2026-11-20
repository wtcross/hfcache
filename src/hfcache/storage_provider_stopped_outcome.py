"""Bounded stopped-outcome data for selected validation, realization, initialization and unmount."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from hfcache.storage_provider_inventory_codec import (
    _load,
    _number,
    _object,
    _text,
    _validation,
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
    from hfcache.storage_provider_existing_child_stopped import RefusedInitializationFacts
    from hfcache.storage_provider_inventory_codec import ProviderExecutionContext
    from hfcache.storage_provider_protocol import ProviderMessage, ProviderNativeReceipt

_DOMAIN = b"hfcache-storage-provider-stopped-outcome-v1\0"
_KIND = "storage-provider-stopped-outcome"
_INITIALIZATION_PHASES = 3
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
        or (
            request.target_id != "default"
            and request.action in {"realize", "initialize", "unmount"}
        )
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
class InitializedStoppedFacts:
    created: bytes
    initialized: bytes
    mount_id: int
    creator: tuple[int, int, str]
    initializer: tuple[int, int, str]


def _payload_process(value: object, message: ProviderMessage, phase: str) -> tuple[int, int, str]:
    row = _object(value, {"pid", "start_ticks", "cgroup"})
    pid, start = _number(row["pid"]), _number(row["start_ticks"])
    group = _text(
        row["cgroup"], rf"/system\.slice/{_ROOT_UNIT}/payload-{message.operation_id}-{phase}"
    )
    _need(pid > 1 and start > 0)
    return pid, start, group


def _initialized_facts(
    value: object,
    message: ProviderMessage,
    context: ProviderExecutionContext,
    receipt: ProviderNativeReceipt,
    validator: tuple[int, int, str],
) -> InitializedStoppedFacts:
    from hfcache.storage_provider_creation import (  # noqa: PLC0415 - version-specific offline codec
        bind_created_child,
        bind_initialized_archive,
    )

    row = _object(value, {"created_json", "initialized_json", "creator", "initializer"})
    _need(type(row["created_json"]) is str and type(row["initialized_json"]) is str)
    created = bind_created_child(message, row["created_json"].encode())
    initialized = bind_initialized_archive(message, created, row["initialized_json"].encode())
    creator = _payload_process(row["creator"], message, "initialize-parent")
    initializer = _payload_process(row["initializer"], message, "initialize-archive")
    phases = (creator, initializer, validator)
    _need(len({(pid, start) for pid, start, _ in phases}) == len(phases))
    _need(len({group.rsplit("/", 1)[0] for _, _, group in phases}) == 1)
    identity = _validation(message, receipt)
    _need(receipt.error_code is None and receipt.message is None)
    observed = json.loads(receipt.observation_bytes or b"null")
    evidence = json.loads(receipt.evidence_bytes or b"null")
    _need(observed["status"] == "ready" and observed["observed_at"] == receipt.observed_at)
    _need(evidence["inventory_digest"] == context.inventory_digest)
    _need(identity == json.loads(row["initialized_json"])["identity"])
    return InitializedStoppedFacts(
        created.evidence,
        initialized.evidence,
        initialized.identity.host_mount_id,
        creator,
        initializer,
    )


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
    initialization: InitializedStoppedFacts | None = None
    initialization_refusal: RefusedInitializationFacts | None = None


def _stopped_document(
    raw: bytes, action: str, context_digest: str, *, original: bool
) -> dict[str, Any]:
    body = _load(raw, MAX_EVIDENCE_BYTES)
    fields = _FIELDS
    if action == "initialize":
        detail = "initialization_refusal" if "initialization_refusal" in body else "initialization"
        fields = fields | {detail}
    elif action == "unmount":
        fields = (fields - {"payload"}) | {"unmount"}
    elif not original:
        fields = fields | {"ordinary" if action == "realize" else "revalidation"}
    record = _object(body, fields)
    _need(_canonical(record) == raw)
    _need(
        type(record["schema_version"]) is int
        and record["schema_version"] == (2 if action == "initialize" else 1)
    )
    _need(record["kind"] == _KIND and record["context_digest"] == context_digest)
    return record


def decode_stopped_outcome(
    raw: bytes, *, context: ProviderExecutionContext, message: ProviderMessage
) -> ProviderStoppedOutcome:
    try:
        require_context_message(context, message)
        request = message.request
        if request is None or not supports_stopped_outcome(message):
            raise ProviderStoppedOutcomeError
        record = _stopped_document(
            raw, request.action, context.digest, original=request.target_id == "default"
        )
        boot = _text(record["boot_id"], _UUID)
        sequence = _number(record["journal_sequence"], maximum=MAX_EVENTS)
        digest = _text(record["journal_event_digest"], _HASH)
        pid = start = group = None
        if "payload" in record:
            phase = "initialize-validate" if "initialization" in record else "validate"
            if "initialization_refusal" in record:
                phase = "initialize-parent"
            pid, start, group = _payload_process(record["payload"], message, phase)
            _need(sequence > 0)
        _need(type(record["receipt_json"]) is str)
        receipt_bytes = record["receipt_json"].encode()
        receipt = decode_reply(len(receipt_bytes).to_bytes(4, "big") + receipt_bytes)
        _need(receipt.canonical_bytes == receipt_bytes)
        require_reply_scope(message, receipt)
        _need(receipt.phase in {"observed", "refused"})
        ordinary = _ordinary_facts(record["ordinary"], message) if "ordinary" in record else None
        revalidation = (
            _revalidation_facts(record["revalidation"], message)
            if "revalidation" in record
            else None
        )
        unmount = _unmount_facts(record["unmount"], message) if "unmount" in record else None
        if ordinary is not None:
            _need(sequence > 1 and (ordinary.helper_pid, ordinary.helper_start) != (pid, start))
        if unmount is not None:
            _require_unmount_tail(receipt, unmount, sequence, digest)
        initialization = refusal = None
        if request.action == "initialize":
            _need(
                any(
                    owner.target_id == request.target_id
                    and not owner.original
                    and not owner.possibly_realized
                    and owner.identity is None
                    for owner in context.owners
                )
            )
            _need(sequence >= _INITIALIZATION_PHASES)
            if pid is None or start is None or group is None:
                raise ProviderStoppedOutcomeError
            if "initialization_refusal" in record:
                from hfcache.storage_provider_existing_child_stopped import (  # noqa: PLC0415 - optional native format
                    decode_existing_child_stopped,
                )

                refusal = decode_existing_child_stopped(
                    record["initialization_refusal"],
                    message,
                    receipt,
                    (pid, start, group),
                    (sequence, digest),
                )
            else:
                initialization = _initialized_facts(
                    record["initialization"], message, context, receipt, (pid, start, group)
                )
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
            initialization,
            refusal,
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
