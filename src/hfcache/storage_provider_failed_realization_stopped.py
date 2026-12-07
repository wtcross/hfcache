"""Journal verification for captured first-realization failure and scoped absence."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.storage_provider_inventory_codec import (
    _POLICY_DOMAIN,
    _VALIDATION_DOMAIN,
    _load,
    _number,
    _object,
    _text,
    require_context_message,
)
from hfcache.storage_provider_journal import (
    _UNSAFE,
    MAX_EVENT_BYTES,
    MAX_EVENTS,
    ProviderJournalError,
)
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    MAX_REPLY_BYTES,
    _canonical,
    decode_reply,
    encode_reply,
    require_reply_scope,
)
from hfcache.storage_provider_stopped_outcome import (
    _ROOT_UNIT,
    _UUID,
    ProviderStoppedOutcome,
    ProviderStoppedOutcomeError,
    _ordinary_facts,
    decode_stopped_outcome,
)

if TYPE_CHECKING:
    from hfcache.storage_provider_inventory_codec import ProviderExecutionContext
    from hfcache.storage_provider_journal import JournalEvent, JournalRecord
    from hfcache.storage_provider_protocol import (
        CanonicalProviderRequest,
        ProviderMessage,
        ProviderNativeReceipt,
    )

FAILED_REALIZATION_REPORT = "storage-provider-failed-realization-stopped-outcome"
FAILED_REALIZATION_RETAINED = "ordinary-failed-realization-cleanup-retained"
FAILED_REALIZATION_DISPATCH = "ordinary-failed-realization-cleanup-effect-possible"
FAILED_REALIZATION_ABSENT = "ordinary-failed-realization-absence"
PRELAUNCH_ABORT_OFFER = _canonical({"schema_version": 1, "kind": "ordinary-prelaunch-abort-offer"})
_NOT_STARTED = "ordinary-validation-not-started"
_PRELAUNCH_DOMAIN = b"hfcache-storage-provider-validation-not-started-v1\0"
_MOUNT_DISPATCH = "ordinary-mount-effect-possible"
_DOMAIN = b"hfcache-storage-provider-failed-realization-stopped-outcome-v1\0"
_HASH = r"[a-f0-9]{64}"
_EVENT_COUNT = 5
_VALIDATOR_ERROR = "HFMNT007"
_CAPACITY = "journal-capacity"
# Fixed maximum bytes outside the worker's dynamic evidence for these closed
# grammars. test_maximum_cleanup_frames_include_all_four_json_string_layers
# verifies both against fully encoded maximal reports and real packed ACKs.
_MAX_REPORT_FRAMING = 4775
_MAX_JOURNAL_ACK_FRAMING = 6436
_MAX_CONTROL_REPLY_FRAMING = 6095


def _need(condition: object) -> None:
    if not condition:
        raise ProviderStoppedOutcomeError


@dataclass(frozen=True, slots=True)
class FailedRealizationCleanupFacts:
    mount_launch_digest: str
    retained_digest: str
    dispatch_digest: str
    program_digest: str
    launch_digest: str
    underlay_geometry_digest: str
    return_digest: str
    fence_digest: str
    helper_pid: int
    helper_start: int
    helper_cgroup: str


@dataclass(frozen=True, slots=True, kw_only=True)
class FailedRealizationStoppedOutcome(ProviderStoppedOutcome):
    """Canonical compound history for the authenticated receiver and journal."""

    validation: ProviderStoppedOutcome
    cleanup: FailedRealizationCleanupFacts


def _cleanup_facts(value: object, message: ProviderMessage) -> FailedRealizationCleanupFacts:
    digests = (
        "mount_launch_digest",
        "retained_digest",
        "dispatch_digest",
        "program_digest",
        "launch_digest",
        "underlay_geometry_digest",
        "return_digest",
        "fence_digest",
    )
    row = _object(value, {*digests, "helper"})
    helper = _object(row["helper"], {"pid", "start_ticks", "cgroup"})
    pid = _number(helper["pid"])
    start = _number(helper["start_ticks"])
    group = _text(
        helper["cgroup"],
        rf"/system\.slice/{_ROOT_UNIT}/helper-{message.operation_id}-unmount-failed-realization",
    )
    _need(pid > 1 and start > 0)
    return FailedRealizationCleanupFacts(
        mount_launch_digest=_text(row["mount_launch_digest"], _HASH),
        retained_digest=_text(row["retained_digest"], _HASH),
        dispatch_digest=_text(row["dispatch_digest"], _HASH),
        program_digest=_text(row["program_digest"], _HASH),
        launch_digest=_text(row["launch_digest"], _HASH),
        underlay_geometry_digest=_text(row["underlay_geometry_digest"], _HASH),
        return_digest=_text(row["return_digest"], _HASH),
        fence_digest=_text(row["fence_digest"], _HASH),
        helper_pid=pid,
        helper_start=start,
        helper_cgroup=group,
    )


def _first_realization(
    context: ProviderExecutionContext, request: CanonicalProviderRequest
) -> bool:
    return request.action == "realize" and any(
        owner.target_id == request.target_id
        and not owner.possibly_realized
        and not owner.original
        and owner.identity is None
        for owner in context.owners
    )


def _inert_prefix(events: tuple[JournalEvent, ...]) -> bool:
    return all(
        event.receipt.phase == "accepted"
        and event.receipt.evidence_bytes is None
        and event.receipt.observation_bytes is None
        and event.receipt.error_code is None
        for event in events
    )


def _wrong_sentinel_evidence(
    context: ProviderExecutionContext, request: CanonicalProviderRequest
) -> bytes:
    # Match the exact pre-probe branch of validate_storage_provider, including
    # its complete frozen inventory and the absence of any partial identity.
    spec = json.loads(request.canonical_bytes)["spec"]["snapshot"]
    policy = json.loads(request.product_policy_bytes)
    frozen_policy = {"version": request.product_policy_version, "policy": policy}
    return _canonical(
        {
            "schema_version": 1,
            "operation_id": request.operation_id,
            "request_digest": request.digest,
            "target_id": request.target_id,
            "spec_version": request.spec_version,
            "spec_digest": request.spec_digest,
            "provider_policy_version": request.provider_policy_version,
            "provider_policy_digest": request.provider_policy_digest,
            "capacity_domain": spec["capacity_domain"],
            "capacity_policy_version": spec["capacity_policy_version"],
            "validation_policy": frozen_policy,
            "validation_policy_digest": hashlib.sha256(
                _POLICY_DOMAIN + _canonical(frozen_policy)
            ).hexdigest(),
            "publication_mode": request.publication_mode,
            "minimum_free_space_gib": policy["minimum_free_space_gib"],
            "minimum_free_space_percent": policy["minimum_free_space_percent"],
            "needed_bytes": 0,
            "probe_scope_entered": False,
            "inventory": json.loads(context.inventory_bytes),
            "inventory_digest": context.inventory_digest,
            "checks": [],
            "identity_current": False,
            "completed_revalidations": 0,
            "error_codes": [_VALIDATOR_ERROR],
            "ready": False,
        }
    )


def _cleanup_frame_sizes(evidence: bytes) -> tuple[int, int, int]:
    """Worst-case wire report and packed ACK charges for this frozen evidence."""
    # Envelope delimiters and all fixed fields are included in the framing.
    # Each layer escapes the previous layer's content inside a JSON string.
    escaped = evidence.decode()
    for _ in range(3):
        escaped = json.dumps(escaped, ensure_ascii=False)[1:-1]
    report = _MAX_REPORT_FRAMING + len(escaped.encode())
    fourth = len(json.dumps(escaped, ensure_ascii=False)[1:-1].encode())
    return report, _MAX_CONTROL_REPLY_FRAMING + fourth, _MAX_JOURNAL_ACK_FRAMING + fourth


def require_failed_realization_capacity(
    record: JournalRecord, receipt: ProviderNativeReceipt
) -> None:
    """Check the optional continuation before the original mount event is durable."""
    request = record.message.request
    if request is None or record.context is None or receipt.evidence_bytes is None:
        raise ProviderJournalError(_UNSAFE)
    fields = _load(receipt.evidence_bytes, MAX_EVIDENCE_BYTES)
    context = record.context.context
    if not _first_realization(context, request) or not _inert_prefix(record.events):
        raise ProviderJournalError(_UNSAFE)
    try:
        _require_running_receipt(
            receipt,
            _MOUNT_DISPATCH,
            {
                "admission_digest": record.digest,
                "launch_digest": _text(fields.get("launch_digest"), _HASH),
                "cleanup_program_digest": _text(fields.get("cleanup_program_digest"), _HASH),
            },
        )
    except ValueError:
        raise ProviderJournalError(_UNSAFE) from None
    if len(record.events) + _EVENT_COUNT + 1 > record.event_limit:
        raise ProviderJournalError(_CAPACITY)
    evidence = _wrong_sentinel_evidence(context, request)
    report, wire, packed = _cleanup_frame_sizes(evidence)
    if report > MAX_EVIDENCE_BYTES or wire > MAX_REPLY_BYTES or packed > MAX_EVENT_BYTES:
        raise ProviderJournalError(_CAPACITY)


def _validation_report(
    value: object, context: ProviderExecutionContext, message: ProviderMessage
) -> ProviderStoppedOutcome:
    if type(value) is not str or message.request is None:
        raise ProviderStoppedOutcomeError
    outcome = decode_stopped_outcome(value.encode(), context=context, message=message)
    receipt = outcome.receipt
    request = message.request
    _need(
        outcome.ordinary is not None
        and receipt.phase == "observed"
        and receipt.error_code is None
        and receipt.message is None
        and _first_realization(context, request)
    )
    evidence = _wrong_sentinel_evidence(context, request)
    _need(
        receipt.evidence_bytes == evidence
        and receipt.observation_bytes
        == _canonical(
            {
                "observed_at": receipt.observed_at,
                "status": "unavailable",
                "archive_id": None,
                "evidence_digest": hashlib.sha256(_VALIDATION_DOMAIN + evidence).hexdigest(),
            }
        )
    )
    return outcome


def prelaunch_receipt(
    message: ProviderMessage, context_digest: str, ordinary: dict[str, object], observed_at: str
) -> ProviderNativeReceipt:
    """The broker observed a preparation failure and a fenced mount helper."""
    mount = _ordinary_facts(ordinary, message)
    evidence = _canonical(
        {
            "schema_version": 1,
            "kind": _NOT_STARTED,
            "context_digest": context_digest,
            "mount_dispatch_digest": mount.dispatch_digest,
            "mount_id": mount.mount_id,
            "helper": ordinary["helper"],
        }
    )
    return decode_reply(
        encode_reply(
            {
                "schema_version": 1,
                "command": "execute",
                "controller_id": message.controller_id,
                "operation_id": message.operation_id,
                "owner_id": message.owner_id,
                "request_digest": message.request_digest,
                "phase": "observed",
                "observed_at": observed_at,
                "observation": {
                    "observed_at": observed_at,
                    "status": "unavailable",
                    "archive_id": None,
                    "evidence_digest": hashlib.sha256(_PRELAUNCH_DOMAIN + evidence).hexdigest(),
                },
                "evidence_json": evidence.decode(),
                "evidence_digest": hashlib.sha256(evidence).hexdigest(),
            }
        )
    )


def decode_prelaunch_report(
    value: object, context: ProviderExecutionContext, message: ProviderMessage
) -> ProviderStoppedOutcome:
    require_context_message(context, message)
    if type(value) is not str or message.request is None:
        raise ProviderStoppedOutcomeError
    raw = value.encode()
    row = _object(
        _load(raw, MAX_EVIDENCE_BYTES),
        {
            "kind",
            "schema_version",
            "context_digest",
            "boot_id",
            "ordinary",
            "receipt_json",
            "journal_sequence",
            "journal_event_digest",
        },
    )
    _need(
        _canonical(row) == raw
        and type(row["schema_version"]) is int
        and row["schema_version"] == 1
        and row["kind"] == _NOT_STARTED
        and row["context_digest"] == context.digest
        and _first_realization(context, message.request)
    )
    ordinary = row["ordinary"]
    if type(ordinary) is not dict or type(row["receipt_json"]) is not str:
        raise ProviderStoppedOutcomeError
    mount = _ordinary_facts(ordinary, message)
    body = row["receipt_json"].encode()
    receipt = decode_reply(len(body).to_bytes(4, "big") + body)
    _need(receipt.canonical_bytes == body)
    _need(receipt == prelaunch_receipt(message, context.digest, ordinary, receipt.observed_at))
    return ProviderStoppedOutcome(
        context.digest,
        _text(row["boot_id"], _UUID),
        _number(row["journal_sequence"], maximum=MAX_EVENTS),
        _text(row["journal_event_digest"], _HASH),
        None,
        None,
        None,
        receipt,
        raw,
        hashlib.sha256(_PRELAUNCH_DOMAIN + raw).hexdigest(),
        ordinary=mount,
    )


def _require_distinct_roles(
    validation: ProviderStoppedOutcome, cleanup: FailedRealizationCleanupFacts, digest: str
) -> int:
    mount = validation.ordinary
    if mount is None:
        raise ProviderStoppedOutcomeError
    roles = (
        (mount.helper_pid, mount.helper_start),
        (validation.payload_pid, validation.payload_start),
        (cleanup.helper_pid, cleanup.helper_start),
    )
    _need(len(set(roles)) == len(roles))
    service = mount.helper_cgroup.rpartition("/")[0]
    _need(cleanup.helper_cgroup.rpartition("/")[0] == service)
    if validation.cgroup is not None:
        _need(validation.cgroup.rpartition("/")[0] == service)
    _need(
        len(
            {
                mount.dispatch_digest,
                validation.event_digest,
                cleanup.retained_digest,
                cleanup.dispatch_digest,
                digest,
            }
        )
        == _EVENT_COUNT
    )
    return mount.mount_id


def _terminal_receipt(
    value: object,
    validation: ProviderStoppedOutcome,
    cleanup: FailedRealizationCleanupFacts,
    mount_id: int,
    message: ProviderMessage,
) -> ProviderNativeReceipt:
    if type(value) is not str:
        raise ProviderStoppedOutcomeError
    raw = value.encode()
    receipt = decode_reply(len(raw).to_bytes(4, "big") + raw)
    require_reply_scope(message, receipt)
    _need(
        receipt.canonical_bytes == raw
        and receipt.phase == "observed"
        and receipt.error_code == validation.receipt.error_code
        and receipt.message == validation.receipt.message
        and receipt.observation_bytes == validation.receipt.observation_bytes
        and receipt.observed_at >= validation.receipt.observed_at
        and receipt.evidence_bytes
        == _canonical(
            {
                "schema_version": 1,
                "kind": FAILED_REALIZATION_ABSENT,
                "mount_id": mount_id,
                "validation_event_digest": validation.event_digest,
                "retained_digest": cleanup.retained_digest,
                "dispatch_digest": cleanup.dispatch_digest,
                "result": "returned-ok",
                "return_digest": cleanup.return_digest,
                "fence_digest": cleanup.fence_digest,
            }
        )
    )
    return receipt


def decode_failed_realization_stopped_outcome(
    raw: bytes, *, context: ProviderExecutionContext, message: ProviderMessage
) -> FailedRealizationStoppedOutcome:
    """Decode the closed compound report against its original execution frame."""
    try:
        body = _object(
            _load(raw, MAX_EVIDENCE_BYTES),
            {
                "schema_version",
                "kind",
                "validation_json",
                "cleanup",
                "journal_sequence",
                "journal_event_digest",
                "receipt_json",
            },
        )
        _need(_canonical(body) == raw and body["kind"] == FAILED_REALIZATION_REPORT)
        version = body["schema_version"]
        _need(type(version) is int and version in {1, 2})
        decoder = _validation_report if version == 1 else decode_prelaunch_report
        validation = decoder(body["validation_json"], context, message)
        cleanup = _cleanup_facts(body["cleanup"], message)
        sequence = _number(body["journal_sequence"], maximum=MAX_EVENTS)
        digest = _text(body["journal_event_digest"], _HASH)
        _need(sequence >= _EVENT_COUNT and sequence == validation.journal_sequence + 3)
        mount_id = _require_distinct_roles(validation, cleanup, digest)
        receipt = _terminal_receipt(body["receipt_json"], validation, cleanup, mount_id, message)
        return FailedRealizationStoppedOutcome(
            validation.context_digest,
            validation.boot_id,
            sequence,
            digest,
            validation.payload_pid,
            validation.payload_start,
            validation.cgroup,
            receipt,
            raw,
            hashlib.sha256(_DOMAIN + raw).hexdigest(),
            validation.ordinary,
            validation=validation,
            cleanup=cleanup,
        )
    except (ValueError, TypeError, KeyError, UnicodeError, OverflowError, RecursionError):
        raise ProviderStoppedOutcomeError from None


def _require_running_receipt(
    receipt: ProviderNativeReceipt, kind: str, fields: dict[str, object]
) -> None:
    _need(
        receipt.phase == "running"
        and receipt.message == kind
        and receipt.error_code is None
        and receipt.observation_bytes is None
        and receipt.evidence_bytes == _canonical({"schema_version": 1, "kind": kind, **fields})
    )


def require_failed_realization_events(
    record: JournalRecord, outcome: FailedRealizationStoppedOutcome
) -> None:
    """Join exactly one prepared mount, validator refusal, cleanup and absence."""
    mount = outcome.ordinary
    if mount is None or len(record.events) < _EVENT_COUNT:
        raise ProviderStoppedOutcomeError
    original, validator, retained, dispatch, terminal = record.events[-_EVENT_COUNT:]
    validation, cleanup = outcome.validation, outcome.cleanup
    _need(_inert_prefix(record.events[:-_EVENT_COUNT]))
    _need(
        record.process_id not in {mount.helper_pid, validation.payload_pid, cleanup.helper_pid}
        and original.digest == mount.dispatch_digest
        and validator.digest == validation.event_digest
        and validator.sequence == validation.journal_sequence
        and validator.receipt == validation.receipt
        and retained.digest == cleanup.retained_digest
        and dispatch.digest == cleanup.dispatch_digest
        and terminal.digest == outcome.event_digest
        and terminal.receipt == outcome.receipt
    )
    _require_running_receipt(
        original.receipt,
        _MOUNT_DISPATCH,
        {
            "admission_digest": record.digest,
            "launch_digest": cleanup.mount_launch_digest,
            "cleanup_program_digest": cleanup.program_digest,
        },
    )
    _require_running_receipt(
        retained.receipt,
        FAILED_REALIZATION_RETAINED,
        {
            "admission_digest": record.digest,
            "context_digest": outcome.context_digest,
            "mount_dispatch_digest": mount.dispatch_digest,
            "validation_report_digest": validation.digest,
            "validation_event_digest": validation.event_digest,
            "mount_id": mount.mount_id,
            "underlay_geometry_digest": cleanup.underlay_geometry_digest,
            "program_digest": cleanup.program_digest,
        },
    )
    _require_running_receipt(
        dispatch.receipt,
        FAILED_REALIZATION_DISPATCH,
        {
            "admission_digest": record.digest,
            "retained_digest": cleanup.retained_digest,
            "mount_id": mount.mount_id,
            "program_digest": cleanup.program_digest,
            "launch_digest": cleanup.launch_digest,
            "helper": {
                "pid": cleanup.helper_pid,
                "start_ticks": cleanup.helper_start,
                "cgroup": cleanup.helper_cgroup,
            },
        },
    )
