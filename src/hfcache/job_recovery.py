"""Bounded recovery evidence under the ordinary archive mutation lock.

This adapter receives frozen values and filesystem paths, never SQL or worker
credentials. Incomplete publication/bookkeeping stays held. It neither guesses
an original Envelope nor changes legacy staging-age recovery rules.
"""

import hashlib
from dataclasses import dataclass
from typing import Literal

from hfcache.hashing import sha256_file
from hfcache.identity import CommitSha, RepositoryIdentity, TransactionId
from hfcache.job_contract import JobModel
from hfcache.job_execution import ExecutionCheckpoint  # noqa: TC001 - frozen runtime input
from hfcache.job_protocol import WorkerIdentity, canonical_bytes
from hfcache.locking import require_readonly_archive_lock
from hfcache.models import RunIdField, Sha256, Timestamp  # noqa: TC001 - runtime fields
from hfcache.paths import ArchiveLayout, RepositoryLayout
from hfcache.reporting import RunReport, VerificationReport
from hfcache.transactions import checkpoint_order_problems, evidence_problems, read_journal
from hfcache.verification import ReadSet, resolve_revision, verify_target

_MAX_TRANSACTIONS = 1024
_MAX_CHECKPOINTS = 10000


class DescendantFence(JobModel):
    """Fresh constructor-supplied protected profile/cohort qualification.

    The source process/session observer cannot produce this fact. A deployment
    adapter must account for escaped descendants and bind its protected profile.
    Owned process fixtures label their separate exact cohort qualification.
    """

    schema_version: Literal[1]
    worker: WorkerIdentity
    coverage: Literal["protected-descendant-cohort"]
    profile_digest: Sha256
    cohort_id: RunIdField
    qualification: Literal["deployment", "owned-process-fixture"]
    descendants_stopped: Literal[True]
    observed_at: Timestamp


@dataclass(frozen=True, slots=True)
class RecoveryCheckpoint:
    ordinal: int
    checkpoint: ExecutionCheckpoint


@dataclass(frozen=True, slots=True)
class ArtifactDecision:
    disposition: Literal["hold", "retry_ready", "complete"]
    evidence: dict[str, object]
    publications: tuple[RecoveryCheckpoint, ...] = ()
    report: RunReport | VerificationReport | None = None
    report_path: str | None = None


def digest(value: object) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def reconcile_attempt(  # noqa: PLR0911, PLR0913, PLR0912 - closed evidence matrix
    layout: ArchiveLayout,
    *,
    archive_id: str,
    domain_run_id: str,
    config_fingerprint: str,
    transactions: tuple[str, ...],
    checkpoints: tuple[RecoveryCheckpoint, ...],
    cancellation_requested: bool = False,
) -> ArtifactDecision:
    """Prove an idempotent retry or complete surviving original bookkeeping.

    Read-only today: existing legacy recovery remains the only mutating journal
    engine. A prepared/published item without the complete original run report
    stays attention, including an exact current ref whose retention is unknown.
    """
    require_readonly_archive_lock()
    if len(transactions) > _MAX_TRANSACTIONS or len(checkpoints) > _MAX_CHECKPOINTS:
        return ArtifactDecision("hold", {"reason": "evidence_capacity"})
    journals = []
    evidence: dict[str, object] = {
        "schema_version": 1,
        "domain_run_id": domain_run_id,
        "config_fingerprint": config_fingerprint,
        "transactions": [],
    }
    for number in transactions:
        file = read_journal(layout, layout.journal(TransactionId(number)))
        journal = file.journal
        if (
            file.unknown
            or journal.run_id != domain_run_id
            or journal.archive_id != archive_id
            or journal.config_fingerprint != config_fingerprint
            or checkpoint_order_problems(journal)
            or (not journal.is_resolved and evidence_problems(layout, journal))
        ):
            return ArtifactDecision("hold", {"reason": "journal_identity_or_evidence"})
        journals.append(journal)
    evidence["transactions"] = [
        {
            "transaction_id": j.transaction_id,
            "state": j.state,
            "digest": digest(j.model_dump(mode="json")),
        }
        for j in journals
    ]
    effects = tuple(
        c
        for c in checkpoints
        if c.checkpoint.phase in ("prepared", "publishing", "committed", "retained_reference")
    )
    sync = tuple(j for j in journals if j.operation == "sync")
    if len(sync) == 1 and sync[0].state == "committed":
        original = sync[0]
        reports = [
            c.evidence.get("run_report_path")
            for c in original.checkpoints
            if c.name == "run_report_written"
        ]
        if len(reports) != 1 or not isinstance(reports[0], str):
            return ArtifactDecision("hold", {"reason": "run_report_missing"})
        with layout.resolve(reports[0], code="HFTXN003").open("rb") as stream:
            raw = stream.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            return ArtifactDecision("hold", {"reason": "run_report_capacity"})
        report = RunReport.model_validate_json(raw)
        if (
            report.run_id != domain_run_id
            or report.archive_id != archive_id
            or report.config_fingerprint != config_fingerprint
            or report.command != "sync"
            or any(not j.is_resolved for j in journals)
        ):
            return ArtifactDecision("hold", {"reason": "run_bookkeeping_incomplete"})
        for row in report.repositories:
            if row.status == "failed":
                if (
                    row.publication_id is not None
                    or not row.errors
                    or report.exit_code == 0
                    or any(
                        (c.checkpoint.repository_type, c.checkpoint.repository_id)
                        == (row.repository_type, row.repository_id)
                        for c in effects
                    )
                ):
                    return ArtifactDecision("hold", {"reason": "failed_item_effect_unproven"})
                continue
            matching = tuple(
                c
                for c in effects
                if c.checkpoint.repository_type == row.repository_type
                and c.checkpoint.repository_id == row.repository_id
                and c.checkpoint.commit_sha == row.resolved_commit_sha
                and c.checkpoint.publication_id == row.publication_id
            )
            if not matching or row.resolved_commit_sha is None or row.publication_id is None:
                return ArtifactDecision("hold", {"reason": "item_publication_scope"})
            resolved = resolve_revision(
                layout,
                RepositoryIdentity.of(row.repository_type, row.repository_id),
                CommitSha(row.resolved_commit_sha),
            )
            if (
                resolved.target is None
                or resolved.findings
                or resolved.target.reference.publication_id != row.publication_id
                or verify_target(resolved.target, ReadSet())
            ):
                return ArtifactDecision("hold", {"reason": "publication_verification_failed"})
            last = matching[-1].checkpoint
            target = resolved.target
            if (
                last.manifest_path is None
                or last.tree_path is None
                or target.tree != layout.resolve(last.tree_path, code="HFTXN003")
                or layout.published / target.reference.manifest
                != layout.resolve(last.manifest_path, code="HFTXN003")
                or target.reference.publication_generation != last.publication_generation
                or sha256_file(layout.resolve(last.manifest_path, code="HFTXN003")).digest
                != last.manifest_sha256
            ):
                return ArtifactDecision("hold", {"reason": "checkpoint_publication_tuple_changed"})
        evidence.update(
            report_path=reports[0], report_digest=digest(report.model_dump(mode="json"))
        )
        evidence["report"] = report.model_dump(mode="json")
        latest = {c.ordinal: c for c in effects}
        evidence["publications"] = [
            {"ordinal": c.ordinal, **c.checkpoint.model_dump(mode="json")}
            for _ordinal, c in sorted(latest.items())
        ]
        if len(canonical_bytes(evidence)) > 256 * 1024:
            return ArtifactDecision("hold", {"reason": "recovery_proof_capacity"})
        return ArtifactDecision("complete", evidence, effects, report, reports[0])
    if effects:
        return ArtifactDecision(
            "hold", {**evidence, "reason": "publication_bookkeeping_unproven"}, effects
        )
    if cancellation_requested:
        publication = tuple(j for j in journals if j.operation == "publication")
        allowed = {"staging_created", "download_completed", "content_hashed", "staging_built"}
        if (
            publication
            and all(j.operation in ("sync", "publication") for j in journals)
            and all(
                c.name in ("run_started", "preflight_passed", "journals_reconciled")
                for j in journals
                if j.operation == "sync"
                for c in j.checkpoints
            )
            and all(
                j.repository_type is not None
                and j.repository_id is not None
                and j.commit_sha is not None
                and all(c.name in allowed for c in j.checkpoints)
                for j in publication
            )
        ):
            absent = []
            for j in publication:
                if j.commit_sha is None or j.repository_type is None or j.repository_id is None:
                    return ArtifactDecision("hold", {**evidence, "reason": "cancel_scope_unknown"})
                repository = RepositoryLayout(
                    layout, RepositoryIdentity.of(j.repository_type, j.repository_id)
                )
                paths = (
                    repository.current_ref,
                    repository.revision_ref(CommitSha(j.commit_sha)),
                    repository.revision(CommitSha(j.commit_sha)),
                    repository.revision_manifests(CommitSha(j.commit_sha)),
                )
                if any(p.exists() or p.is_symlink() for p in paths):
                    return ArtifactDecision(
                        "hold", {**evidence, "reason": "cancel_expected_refs_unknown"}
                    )
                absent.extend(str(layout.archive_relative(p)) for p in paths)
            return ArtifactDecision(
                "retry_ready",
                {
                    **evidence,
                    "reason": "cancelled_no_publication_cleanup_pending",
                    "cleanup_needed": True,
                    "expected_absent": absent,
                    "preserved_journals": [j.transaction_id for j in journals],
                    "preserved_staging": [
                        str(
                            layout.archive_relative(
                                layout.staging_for(TransactionId(j.transaction_id)).directory
                            )
                        )
                        for j in publication
                    ],
                },
            )
    # Empty/preflight sync journals have not published. Populated publication
    # staging is deliberately not declared abandoned before its configured age.
    if any(j.operation != "sync" for j in journals):
        return ArtifactDecision("hold", {**evidence, "reason": "legacy_recovery_required"})
    if any(
        c.name not in ("run_started", "preflight_passed", "journals_reconciled")
        for j in journals
        for c in j.checkpoints
    ):
        return ArtifactDecision("hold", {**evidence, "reason": "unproven_external_effect"})
    return ArtifactDecision("retry_ready", {**evidence, "reason": "no_publication_effect"})
