"""Bind independent publication verification to the originally joined writer and its Sync run."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from hfcache.identity import RunId, TransactionId
from hfcache.job_protocol import JobProtocolError
from hfcache.job_recovery import RecoveryCheckpoint, digest
from hfcache.locking import require_readonly_archive_lock
from hfcache.metadata import MetadataReader
from hfcache.paths import ArchiveLayout
from hfcache.publication_comparison import recorded_comparison
from hfcache.reporting import RunReport, RunTotals
from hfcache.scoped_publication_inventory import run_transaction_id
from hfcache.scoped_target_work import findings_digest
from hfcache.sync import _publication_checkpoint
from hfcache.transactions import CHECKPOINTS, read_journal

if TYPE_CHECKING:
    from hfcache.job_effect_protocol import EffectPreparationReceipt, EffectProposal
    from hfcache.job_recovery import ArtifactDecision
    from hfcache.job_target_execution import PinnedJobRoot
    from hfcache.manifests import RevisionManifest
    from hfcache.models import TransactionJournal


def _original_journal(
    layout: ArchiveLayout, identifier: TransactionId, operation: str, report: RunReport
) -> TransactionJournal:
    file = read_journal(layout, layout.journal(identifier), reader=MetadataReader(layout.root))
    journal = file.journal
    if (
        file.unknown
        or (journal.transaction_id, journal.operation, journal.state)
        != (identifier, operation, "committed")
        or (journal.archive_id, journal.run_id, journal.config_fingerprint)
        != (report.archive_id, report.run_id, report.config_fingerprint)
        or tuple(c.name for c in journal.checkpoints) != CHECKPOINTS[operation]
    ):
        raise JobProtocolError
    return journal


def _manifest(
    layout: ArchiveLayout, decision: ArtifactDecision, publication: TransactionJournal
) -> RevisionManifest:
    comparison = recorded_comparison(layout, publication)
    if comparison is None:
        raise JobProtocolError
    repo = layout.repository(comparison.proposed.identity)
    names = {c.name for c in publication.checkpoints}
    if comparison.require_references(repo, names) != (True, True) or not comparison.renamed(
        repo, publication
    ):
        raise JobProtocolError
    manifest = comparison.manifest(repo, publication)
    if manifest is None:
        raise JobProtocolError
    previous = comparison.previous
    pair = (previous.commit_sha, previous.publication_id) if previous else None
    committed = _publication_checkpoint(
        layout,
        manifest,
        phase="committed",
        transaction_id=TransactionId(publication.transaction_id),
        manifest_digest=comparison.manifest_sha256,
    )
    if decision.publications != (
        RecoveryCheckpoint(0, committed.model_copy(update={"phase": "prepared", "previous": pair})),
        RecoveryCheckpoint(
            0, committed.model_copy(update={"phase": "publishing", "previous": pair})
        ),
        RecoveryCheckpoint(0, committed),
    ):
        raise JobProtocolError
    return manifest


def _require_result(
    report: RunReport, manifest: RevisionManifest, receipt: EffectPreparationReceipt
) -> None:
    if len(report.repositories) != 1:
        raise JobProtocolError
    row = report.repositories[0]
    if (
        row.status != ("completed_with_warnings" if row.warnings else "published")
        or row.warnings != report.warnings
        or row.errors
        or row.pruned
        or row.reused_bytes
        or (row.repository_type, row.repository_id, row.requested_revision, row.resolved_commit_sha)
        != (
            manifest.repository_type,
            manifest.repository_id,
            manifest.requested_revision,
            manifest.commit_sha,
        )
        or (row.publication_id, row.publication_generation, row.file_count, row.hashed_bytes)
        != (
            manifest.publication_id,
            manifest.publication_generation,
            manifest.file_count,
            manifest.verification.hashed_bytes,
        )
        or row.downloaded_bytes != receipt.transferred_bytes
        or manifest.total_bytes != receipt.transferred_bytes
        or receipt.hashed_bytes != manifest.total_bytes
        or receipt.hashed_objects != manifest.file_count
        or receipt.findings_count
        or receipt.findings_digest != findings_digest(())
        or report.totals
        != RunTotals(
            downloaded_bytes=receipt.transferred_bytes,
            hashed_bytes=row.hashed_bytes,
            published_bytes=manifest.total_bytes,
        )
    ):
        raise JobProtocolError


def inspect_joined_publication(
    root: PinnedJobRoot,
    proposal: EffectProposal,
    receipt: EffectPreparationReceipt,
    domain_run_id: str,
    decision: ArtifactDecision,
) -> str:
    """A positive result requires the generic reader's independent full-tree verification."""
    require_readonly_archive_lock()
    root.revalidate()
    actual = os.fstat(root.descriptor)
    report = decision.report
    if (
        (actual.st_dev, actual.st_ino) != (proposal.root_device, proposal.root_inode)
        or decision.disposition != "complete"
        or not isinstance(report, RunReport)
        or report.command != "sync"
        or report.exit_code
        or report.run_id != domain_run_id
        or report.archive_id != receipt.scope.archive_id
        or receipt.scope.target.archive_id != report.archive_id
        or receipt.phase != "transfer"
        or receipt.phase != proposal.phase
        or receipt.transaction_id is None
        or receipt.transaction_id != proposal.transaction_id
        or receipt.plan_digest != proposal.plan_digest
        or receipt.intent_digest != proposal.intent_digest
        or receipt.publication is None
        or receipt.publication.enrollment != proposal.publication_enrollment
    ):
        raise JobProtocolError
    layout = ArchiveLayout(root.path)
    tx = TransactionId(receipt.transaction_id)
    run = _original_journal(layout, run_transaction_id(tx), "sync", report)
    publication = _original_journal(layout, tx, "publication", report)
    journals = sorted((run, publication), key=lambda j: j.transaction_id)
    if decision.evidence.get("transactions") != [
        {
            "transaction_id": j.transaction_id,
            "state": j.state,
            "digest": digest(j.model_dump(mode="json")),
        }
        for j in journals
    ]:
        raise JobProtocolError
    manifest = _manifest(layout, decision, publication)
    _require_result(report, manifest, receipt)
    archived = layout.run_report(run.created_at, RunId(domain_run_id))
    path = str(layout.archive_relative(archived))
    stage = layout.staging_for(tx).directory
    run_steps = {c.name: c.evidence for c in run.checkpoints}
    steps = {c.name: c.evidence for c in publication.checkpoints}
    proof = steps["publication_committed"]
    if (
        any(
            c.get("prepared_plan_sha256") != receipt.plan_digest
            or c.get("publication_enrollment") != proposal.publication_enrollment
            for c in (steps["staging_created"], run_steps["run_started"])
        )
        or steps["download_completed"].get("downloaded_bytes") != receipt.transferred_bytes
        or manifest.commit_sha != proposal.commit_sha
        or steps["catalog_rebuilt"] != run_steps["catalog_rebuilt"]
        or steps["catalog_rebuilt"].get("catalog_path")
        != str(layout.archive_relative(layout.repositories_catalog))
        or not isinstance(steps["catalog_rebuilt"].get("catalog_sha256"), str)
        or run_steps["repositories_processed"].get("statuses")
        != {manifest.identity.selector: report.repositories[0].status}
        or run_steps["run_completed"] != {"outcome": report.outcome, "exit_code": report.exit_code}
        or (run_steps["run_report_written"].get("run_report_path"), decision.report_path)
        != (path, path)
        or RunReport.model_validate_json(
            MetadataReader(layout.root).read(archived, maximum_bytes=256 * 1024)
        )
        != report
        or proof.get("joined_preparation_sha256") != receipt.digest
        or proof.get("joined_domain_sha256") != receipt.domain_result_digest
        or proof.get("staging_absent") != str(layout.archive_relative(stage))
        or stage.exists(follow_symlinks=False)
    ):
        raise JobProtocolError
    root.revalidate()
    require_readonly_archive_lock()
    return digest(
        {
            "receipt": receipt.digest,
            "journals": decision.evidence["transactions"],
            "report": digest(report.model_dump(mode="json")),
        }
    )
