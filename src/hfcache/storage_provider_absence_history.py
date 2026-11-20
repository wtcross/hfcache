"""ADR-176: immutable SQL history for a captured first-realization cleanup.

The selected writer and backup reader check the complete canonical report
against its immutable claim, context and result.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from hfcache.storage_provider_failed_realization_stopped import (
    FailedRealizationStoppedOutcome,
    decode_failed_realization_stopped_outcome,
)
from hfcache.storage_provider_inventory_codec import (
    ProviderInventoryError,
    decode_execution_context,
)
from hfcache.storage_provider_protocol import MAX_EVIDENCE_BYTES, decode_request, encode_request
from hfcache.storage_provider_schema import (
    MAX_PROVIDER_BYTES,
    MAX_PROVIDER_CONTEXT_BYTES,
    MAX_PROVIDER_OPERATIONS,
    MAX_PROVIDER_REQUEST_BYTES,
)
from hfcache.storage_provider_stopped_ack import stopped_result_columns
from hfcache.storage_provider_stopped_outcome import ProviderStoppedOutcome, decode_stopped_outcome
from hfcache.storage_sql import has_initialization_absences

if TYPE_CHECKING:
    from hfcache.read_database import ReadSnapshot, SQLRow
    from hfcache.storage_provider_inventory_codec import ProviderExecutionContext
    from hfcache.storage_provider_protocol import ProviderMessage


def is_proved_absence(outcome: ProviderStoppedOutcome) -> bool:
    return type(outcome) is FailedRealizationStoppedOutcome or (
        type(outcome) is ProviderStoppedOutcome and outcome.initialization_refusal is not None
    )


def decode_absence(
    raw: bytes, *, context: ProviderExecutionContext, message: ProviderMessage
) -> ProviderStoppedOutcome:
    if message.request is not None and message.request.action == "initialize":
        outcome = decode_stopped_outcome(raw, context=context, message=message)
        if outcome.initialization_refusal is None:
            raise ProviderInventoryError
        return outcome
    return decode_failed_realization_stopped_outcome(raw, context=context, message=message)


def absence_columns(outcome: ProviderStoppedOutcome) -> tuple[str, ...]:
    """SQL projection of typed history, without any write authority."""
    if type(outcome) is FailedRealizationStoppedOutcome:
        predecessor = outcome.validation.event_digest
    elif type(outcome) is ProviderStoppedOutcome and outcome.initialization_refusal is not None:
        predecessor = outcome.initialization_refusal.creator_event_digest
    else:
        raise ProviderInventoryError
    receipt = outcome.receipt
    return (
        receipt.operation_id,
        receipt.owner_id,
        receipt.request_digest,
        outcome.context_digest,
        outcome.digest,
        predecessor,
        outcome.event_digest,
        outcome.canonical_bytes.decode(),
    )


def verify_absence_values(
    row: SQLRow,
    context: ProviderExecutionContext,
    message: ProviderMessage,
    result: SQLRow,
) -> None:
    outcome = decode_absence(row[7].encode(), context=context, message=message)
    if row != absence_columns(outcome) or result != stopped_result_columns(outcome):
        raise ProviderInventoryError


def absence_history_count(snapshot: ReadSnapshot) -> int:
    count, largest, total = snapshot.query(
        "SELECT COUNT(*),COALESCE(MAX(length(CAST(report_json AS BLOB))),0),"
        "COALESCE(SUM(length(CAST(report_json AS BLOB))),0) "
        "FROM storage_provider_realization_absences"
    )[0]
    if (
        count > MAX_PROVIDER_OPERATIONS
        or largest > MAX_EVIDENCE_BYTES
        or total > MAX_PROVIDER_BYTES
        or snapshot.query(
            "SELECT 1 FROM storage_provider_realization_absences a "
            "LEFT JOIN storage_provider_operations o USING(operation_id) "
            "LEFT JOIN storage_provider_results r USING(operation_id) "
            "WHERE o.state IS NOT 'failed' OR (o.action IS NOT 'realize' "
            "AND (o.action IS NOT 'initialize' OR NOT ?)) "
            "OR o.updated_at IS NOT r.completed_at OR NOT EXISTS("
            "SELECT 1 FROM storage_target_observations h "
            "WHERE h.provider_operation_id=a.operation_id AND h.target_id=o.target_id "
            "AND h.spec_version=o.spec_version AND h.status='unavailable' "
            "AND h.observed_at=r.completed_at AND h.error_code IS r.error_code "
            "AND h.message IS r.message) LIMIT 1",
            (has_initialization_absences(snapshot),),
        )
    ):
        raise ProviderInventoryError
    return count


def _verify_absence(snapshot: ReadSnapshot, row: SQLRow) -> None:
    joined = snapshot.query(
        "SELECT controller.controller_id,r.request_json,c.context_json,o.action,o.state,"
        "o.target_id,o.spec_version,c.owner_id,c.request_digest,c.context_digest,"
        "result.operation_id,result.owner_id,result.request_digest,result.state,"
        "result.completed_at,result.observation_json,result.custody_digest,"
        "result.error_code,result.message "
        "FROM controller JOIN storage_provider_requests r "
        "JOIN storage_provider_execution_contexts c USING(operation_id) "
        "JOIN storage_provider_operations o USING(operation_id) "
        "JOIN storage_provider_claims claim USING(operation_id,owner_id,request_digest) "
        "JOIN storage_provider_results result USING(operation_id,owner_id,request_digest) "
        "WHERE controller.singleton=1 AND r.operation_id=? "
        "AND length(CAST(r.request_json AS BLOB)) BETWEEN 1 AND ? "
        "AND length(CAST(c.context_json AS BLOB)) BETWEEN 1 AND ? "
        "AND result.completed_at=o.updated_at "
        "AND EXISTS(SELECT 1 FROM storage_target_observations health "
        "WHERE health.provider_operation_id=result.operation_id AND health.target_id=o.target_id "
        "AND health.spec_version=o.spec_version AND health.status='unavailable' "
        "AND health.observed_at=result.completed_at AND health.error_code IS result.error_code "
        "AND health.message IS result.message) "
        "AND NOT EXISTS(SELECT 1 FROM storage_provider_identity_evidence identity "
        "WHERE identity.operation_id=r.operation_id)",
        (row[0], MAX_PROVIDER_REQUEST_BYTES, MAX_PROVIDER_CONTEXT_BYTES),
    )
    if len(joined) != 1:
        raise ProviderInventoryError
    controller, request_json, context_json, action, state, target, spec, *rest = joined[0]
    context = decode_execution_context(context_json.encode())
    if state != "failed" or action not in {"realize", "initialize"} or rest[:3] != list(row[1:4]):
        raise ProviderInventoryError
    message = decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": controller,
                "operation_id": row[0],
                "owner_id": row[1],
                "request_digest": row[2],
                "command": "execute",
                "request": json.loads(request_json),
            }
        )
    )
    if message.request is None or (target, spec, action) != (
        message.request.target_id,
        message.request.spec_version,
        message.request.action,
    ):
        raise ProviderInventoryError
    verify_absence_values(row, context, message, tuple(rest[3:]))


def require_absence_readback(snapshot: ReadSnapshot, outcome: ProviderStoppedOutcome) -> None:
    """Require exact immutable rows and the canonical report in one selected snapshot."""
    rows = snapshot.query(
        "SELECT * FROM storage_provider_realization_absences WHERE operation_id=?",
        (outcome.receipt.operation_id,),
    )
    if rows != (absence_columns(outcome),):
        raise ProviderInventoryError
    try:
        _verify_absence(snapshot, rows[0])
    except TypeError, ValueError, UnicodeError, RecursionError, OverflowError:
        raise ProviderInventoryError from None


def validate_absence_history(snapshot: ReadSnapshot) -> None:
    """Bounded inspection against frozen scope, independent of the current target head."""
    absence_history_count(snapshot)
    for row in snapshot.query(
        "SELECT operation_id,owner_id,request_digest,context_digest,report_digest,"
        "validation_event_digest,absence_event_digest,report_json "
        "FROM storage_provider_realization_absences ORDER BY operation_id"
    ):
        try:
            _verify_absence(snapshot, row)
        except TypeError, ValueError, UnicodeError, RecursionError, OverflowError:
            raise ProviderInventoryError from None
