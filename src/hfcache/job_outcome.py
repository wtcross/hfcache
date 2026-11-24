"""Pure original-outcome classification; artifact reconciliation stays explicit.

No SQL, filesystem, credentials or execution capability enters this module.
Contradictory or incomplete publication evidence produces attention, never replay.
"""

import hashlib
import json
from dataclasses import dataclass, field
from typing import Literal

from pydantic import TypeAdapter, ValidationError

from hfcache.errors import ExitCode
from hfcache.job_contract import ItemState
from hfcache.job_models import (
    FrozenVerificationIntent,
    JobItem,
    JobTerminalSummary,
    StoredJobDetail,
    TargetVerificationIntent,
)
from hfcache.models import ArchivePath, TransactionIdField, parse_timestamp
from hfcache.reporting import Envelope, RepositoryRunResult, RunReport, VerificationReport
from hfcache.wire_models import PlannedRepositoryPayload, PlanPayload

_SUCCESS = frozenset(
    {"published", "completed_with_warnings", "skipped", "ref_moved_to_retained_revision"}
)
_CRITICAL = frozenset({"prepared", "publishing", "reconciling", "succeeded"})


class OutcomeError(ValueError):
    """The claimed invocation cannot accept this result as its own evidence."""


@dataclass(frozen=True, slots=True)
class OutcomeCheckpoint:
    ordinal: int | None
    phase: str
    commit_sha: str | None
    publication_id: str | None
    manifest_digest: str | None
    transaction_id: str | None
    retained: bool = False
    evidence: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ItemOutcome:
    ordinal: int
    state: Literal["succeeded", "failed", "needs_attention"]
    commit_sha: str | None
    publication_id: str | None = None
    manifest_digest: str | None = None
    transaction_id: str | None = None
    retained: bool = False
    evidence: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class OutcomeDecision:
    summary: JobTerminalSummary | None
    items: tuple[ItemOutcome, ...]
    attention_reason: Literal["outcome_ambiguous", "evidence_unsafe"] | None
    result_json: str
    result_digest: str
    report: str | None


def _json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def _critical(checkpoints: tuple[OutcomeCheckpoint, ...]) -> bool:
    return any(checkpoint.phase in _CRITICAL for checkpoint in checkpoints)


def _preflight_items(
    detail: StoredJobDetail, checkpoints: tuple[OutcomeCheckpoint, ...]
) -> tuple[ItemOutcome, ...] | None:
    if any(item.state is not ItemState.QUEUED for item in detail.items) or checkpoints:
        return None
    return tuple(
        ItemOutcome(item.ordinal, "failed", item.commit_sha, evidence={"reason": "not_started"})
        for item in detail.items
    )


def _result_evidence(result: RepositoryRunResult) -> dict[str, object]:
    """A bounded classification fact, distinct from the retained original DTO."""
    return {
        "schema_version": 1,
        "source": "validated_repository_result",
        "repository_type": result.repository_type,
        "repository_id": result.repository_id,
        "status": result.status,
        "resolved_commit_sha": result.resolved_commit_sha,
        "publication_id": result.publication_id,
        "row_digest": hashlib.sha256(_json(result.model_dump(mode="json")).encode()).hexdigest(),
    }


def _successful_item(
    item: JobItem,
    result: RepositoryRunResult,
    checkpoints: tuple[OutcomeCheckpoint, ...],
) -> ItemOutcome | None:
    committed = tuple(checkpoint for checkpoint in checkpoints if checkpoint.phase == "reconciling")
    if (
        item.state is not ItemState.RECONCILING
        or result.errors
        or item.commit_sha is None
        or result.resolved_commit_sha != item.commit_sha
        or result.publication_id is None
        or not committed
        or any(
            checkpoint.commit_sha != item.commit_sha
            or checkpoint.publication_id != result.publication_id
            or checkpoint.manifest_digest is None
            for checkpoint in committed
        )
    ):
        return None
    last = committed[-1]
    return ItemOutcome(
        item.ordinal,
        "succeeded",
        item.commit_sha,
        last.publication_id,
        last.manifest_digest,
        last.transaction_id,
        any(checkpoint.retained for checkpoint in committed),
        _result_evidence(result),
    )


def _failed_item(
    item: JobItem,
    result: RepositoryRunResult,
    checkpoints: tuple[OutcomeCheckpoint, ...],
) -> ItemOutcome | None:
    if (
        item.state not in {ItemState.QUEUED, ItemState.RESOLVING, ItemState.TRANSFERRING}
        or _critical(checkpoints)
        or result.publication_id is not None
        or (
            result.resolved_commit_sha is not None and result.resolved_commit_sha != item.commit_sha
        )
    ):
        return None
    return ItemOutcome(
        item.ordinal,
        "failed",
        item.commit_sha,
        evidence=_result_evidence(result),
    )


def _sync_items(
    detail: StoredJobDetail,
    result: RunReport,
    checkpoints: tuple[OutcomeCheckpoint, ...],
) -> tuple[tuple[ItemOutcome, ...], bool]:
    by_identity: dict[tuple[str, str], RepositoryRunResult] = {
        (row.repository_type, row.repository_id): row for row in result.repositories
    }
    expected = {item.configuration.repository.key for item in detail.items}
    if set(by_identity) - expected:
        return (), True
    classified = []
    ambiguous = False
    for item in detail.items:
        row = by_identity.get(item.configuration.repository.key)
        evidence = tuple(
            checkpoint for checkpoint in checkpoints if checkpoint.ordinal == item.ordinal
        )
        if row is None:
            # Strict stop-on-error may leave later selected entries unstarted.
            if result.exit_code != 0 and item.state is ItemState.QUEUED and not evidence:
                classified.append(
                    ItemOutcome(item.ordinal, "failed", None, evidence={"reason": "not_started"})
                )
            else:
                ambiguous = True
            continue
        if row.requested_revision != item.configuration.repository.revision:
            ambiguous = True
            continue
        outcome = None
        if row.status in _SUCCESS:
            outcome = _successful_item(item, row, evidence)
        elif row.status == "failed" and result.exit_code != 0:
            outcome = _failed_item(item, row, evidence)
        if outcome is None:
            ambiguous = True
        else:
            classified.append(outcome)
    return tuple(classified), ambiguous


def _bound_report(
    result: RunReport | VerificationReport,
    detail: StoredJobDetail,
    envelope: Envelope,
    fingerprint: str,
) -> bool:
    return (
        result.archive_id == detail.intent.archive_id
        and result.run_id == envelope.run_id
        and result.command == envelope.command
        and result.config_fingerprint == fingerprint
        and result.exit_code == envelope.exit_code
        and (result.exit_code != 0 or not result.errors)
        and result.started_at == parse_timestamp(envelope.started_at)
        and result.completed_at <= parse_timestamp(envelope.completed_at)
    )


def _verify_scope(
    detail: StoredJobDetail,
    result: VerificationReport,
    checkpoints: tuple[OutcomeCheckpoint, ...],
) -> bool:
    from hfcache.identity import parse_selector  # noqa: PLC0415 - pure identity boundary

    if not isinstance(detail.intent, (FrozenVerificationIntent, TargetVerificationIntent)):
        return False
    expected_exit = ExitCode.INTEGRITY if result.findings else ExitCode.SUCCESS
    if result.exit_code != expected_exit:
        return False
    selected = parse_selector(detail.intent.request.revision)
    requested_publication = (
        detail.intent.request.publication_id
        if isinstance(detail.intent, TargetVerificationIntent)
        else None
    )
    if result.mode != "revision" or any(
        (finding.repository_type, finding.repository_id)
        != (selected.identity.type, selected.identity.id)
        or (finding.commit_sha is not None and finding.commit_sha != selected.commit_sha)
        or (requested_publication is not None and finding.publication_id != requested_publication)
        for finding in result.findings
    ):
        return False
    observed = tuple(checkpoint for checkpoint in checkpoints if checkpoint.phase == "verifying")
    if any(
        checkpoint.ordinal is not None
        or checkpoint.commit_sha != selected.commit_sha
        or (
            requested_publication is not None and checkpoint.publication_id != requested_publication
        )
        or checkpoint.publication_id is None
        or checkpoint.manifest_digest is None
        for checkpoint in observed
    ):
        return False
    if result.exit_code == 0:
        return bool(observed) and result.scope.repositories == 1 and result.scope.revisions == 1
    return result.scope.repositories <= 1 and result.scope.revisions <= 1


def _classify_report(
    detail: StoredJobDetail,
    envelope: Envelope,
    report: str | None,
    *,
    config_fingerprint: str,
    checkpoints: tuple[OutcomeCheckpoint, ...],
) -> tuple[tuple[ItemOutcome, ...], Literal["outcome_ambiguous", "evidence_unsafe"] | None]:
    if envelope.exit_code == 0 and envelope.errors:
        return (), "evidence_unsafe"
    body = {key: value for key, value in envelope.data.items() if key != "report"}
    items: tuple[ItemOutcome, ...] = ()
    reason: Literal["outcome_ambiguous", "evidence_unsafe"] | None = None
    if not body and envelope.exit_code != 0:
        observed = _preflight_items(detail, checkpoints)
        if observed is None:
            reason = "outcome_ambiguous"
        else:
            items = observed
    elif detail.intent.command == "sync":
        result = RunReport.model_validate_json(_json(body))
        if report is None or not _bound_report(result, detail, envelope, config_fingerprint):
            reason = "evidence_unsafe"
        else:
            items, ambiguous = _sync_items(detail, result, checkpoints)
            if ambiguous or (
                envelope.exit_code == 0 and any(item.state != "succeeded" for item in items)
            ):
                reason = "outcome_ambiguous"
    elif detail.intent.command == "verify":
        verification = VerificationReport.model_validate_json(_json(body))
        if (
            report is None
            or not _bound_report(verification, detail, envelope, config_fingerprint)
            or not _verify_scope(detail, verification, checkpoints)
        ):
            reason = "evidence_unsafe"
    else:
        plan = PlanPayload.model_validate_json(_json(body))
        expected = {entry.repository.key: entry.repository for entry in detail.intent.entries}
        actual: dict[tuple[str, str], PlannedRepositoryPayload] = {
            (row.repository_type, row.repository_id): row for row in plan.repositories
        }
        if (
            set(expected) != set(actual)
            or len(actual) != len(plan.repositories)
            or any(
                actual[key].requested_revision != repository.revision or not actual[key].enabled
                for key, repository in expected.items()
            )
        ):
            reason = "evidence_unsafe"
    return items, reason


def classify_outcome(  # noqa: PLR0913 - explicit immutable scope and evidence inputs
    detail: StoredJobDetail,
    envelope: Envelope,
    *,
    domain_run_id: str,
    config_fingerprint: str,
    checkpoints: tuple[OutcomeCheckpoint, ...],
    transaction_ids: tuple[str, ...],
    selected_ordinals: tuple[int, ...] | None = None,
) -> OutcomeDecision:
    """Retain the original Envelope; classify only matching explicit evidence."""
    expected_command = (
        "verify --revision" if detail.intent.command == "verify" else detail.intent.command
    )
    message = "outcome does not belong to the claimed invocation"
    try:
        original = _json(envelope.model_dump(mode="json"))
        envelope = Envelope.model_validate_json(original)
        started = parse_timestamp(envelope.started_at)
        completed = parse_timestamp(envelope.completed_at)
        if (
            envelope.run_id != domain_run_id
            or envelope.command != expected_command
            or completed < started
        ):
            raise OutcomeError(message)
    except ValidationError, ValueError, TypeError, AttributeError:
        raise OutcomeError(message) from None
    digest = hashlib.sha256(original.encode()).hexdigest()
    report = None
    items: tuple[ItemOutcome, ...] = ()
    reason: Literal["outcome_ambiguous", "evidence_unsafe"] | None = None
    try:
        if "report" in envelope.data:
            report = TypeAdapter(ArchivePath).validate_json(_json(envelope.data["report"]))
        scoped = detail
        if selected_ordinals is not None:
            if (
                detail.intent.command != "sync"
                or not selected_ordinals
                or selected_ordinals != tuple(sorted(set(selected_ordinals)))
                or any(value < 0 or value >= len(detail.items) for value in selected_ordinals)
                or any(
                    value.ordinal is not None and value.ordinal not in selected_ordinals
                    for value in checkpoints
                )
            ):
                raise ValueError(message)  # noqa: TRY301 - one pure classification refusal
            # The full admitted configuration and its fingerprint remain intact;
            # only this invocation's original result scope is reduced.
            scoped = detail.model_copy(
                update={"items": tuple(detail.items[i] for i in selected_ordinals)}
            )
        items, reason = _classify_report(
            scoped,
            envelope,
            report,
            config_fingerprint=config_fingerprint,
            checkpoints=checkpoints,
        )
        transactions = tuple(
            sorted(
                {
                    TypeAdapter(TransactionIdField).validate_json(_json(value))
                    for value in transaction_ids
                }
            )
        )
        summary = None
        if reason is None:
            summary = JobTerminalSummary(
                state="succeeded" if envelope.exit_code == 0 else "failed",
                completed_at=completed,
                domain_run_id=envelope.run_id,
                exit_code=envelope.exit_code,
                result_digest=digest,
                report=report,
                transaction_ids=transactions,
            )
    except ValidationError, ValueError, TypeError, KeyError:
        summary, reason = None, "evidence_unsafe"
    return OutcomeDecision(summary, items, reason, original, digest, report)
