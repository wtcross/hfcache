"""Per-run preflight, journal and report for a single enrolled cold Sync (§7.6)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.catalog_capture import capture_warning
from hfcache.dependencies import undeclared_warnings
from hfcache.errors import SynchronizationError
from hfcache.identity import RunId
from hfcache.job_execution import execution_fingerprint
from hfcache.job_protocol import JobProtocolError
from hfcache.metadata import MetadataReader
from hfcache.paths import ArchiveLayout
from hfcache.preflight import storage_checks
from hfcache.publication import retained_references
from hfcache.recovery import _remediation
from hfcache.reporting import RepositoryRunResult, RunReport, RunTotals
from hfcache.scoped_preparation import plan_digest
from hfcache.scoped_publication_inventory import original_inventory, run_transaction_id
from hfcache.services.commands import _run_envelope
from hfcache.storage import fsync_directory, write_model
from hfcache.sync import RUN_REPORT_MODE
from hfcache.transactions import (
    Transaction,
    checkpoint_order_problems,
    open_journals,
    open_transaction,
)

if TYPE_CHECKING:
    from hfcache.config import ApplicationConfig
    from hfcache.job_effect_protocol import EffectPreparationReceipt, WorkerEffectPins
    from hfcache.job_effect_target import ScopedTargetAttempt
    from hfcache.job_execution import ExecutionHooks
    from hfcache.job_scoped_peer import ScopedCustodianPeer
    from hfcache.job_target_execution import PinnedJobRoot
    from hfcache.manifests import RevisionManifest
    from hfcache.scoped_preparation import ScopedSyncPlan
    from hfcache.scoped_publication_inventory import JournalInventory, JournalOwner


class _UnattributedJournalError(JobProtocolError):
    """The sampled roster does not explain an unfinished journal."""

    def __init__(self, transaction_id: str) -> None:
        super().__init__()
        self.transaction_id = transaction_id


def _journal_owners(inventory: JournalInventory) -> dict[str, tuple[str, JournalOwner]]:
    known = {}
    for entry in inventory.owners:
        if entry.transaction_id in known:
            raise JobProtocolError
        known[entry.transaction_id] = ("publication", entry)
        if entry.publication_enrollment is not None:
            run = run_transaction_id(entry.transaction_id)
            if run in known:
                raise JobProtocolError
            known[run] = ("sync", entry)
    return known


def _inspect_journals(
    layout: ArchiveLayout, plan: ScopedSyncPlan, inventory: JournalInventory, stale_hours: int
) -> tuple[list[str], list[str]]:
    active, pending = [], []
    known = _journal_owners(inventory)
    own = known.get(plan.transaction_id)
    if (
        own is None
        or own[0] != "publication"
        or own[1].plan_digest != plan_digest(plan)
        or own[1].run_id != plan.scope.run_id
        or own[1].publication_enrollment != plan.publication_enrollment
        or (own[1].repository_type, own[1].repository_id, own[1].commit_sha)
        != (plan.scope.repository_type, plan.scope.repository_id, plan.scope.commit_sha)
    ):
        raise JobProtocolError
    for file in open_journals(layout, reader=MetadataReader(layout.root)):
        journal = file.journal
        if journal.transaction_id in known:
            operation, owner = known[journal.transaction_id]
            if (
                owner == own[1]
                or file.unknown
                or journal.state != "open"
                or checkpoint_order_problems(journal)
                or journal.archive_id != plan.scope.archive_id
                or journal.run_id != owner.run_id
                or journal.config_fingerprint != owner.config_fingerprint
                or journal.operation != operation
            ):
                raise JobProtocolError
            if operation == "publication" and (
                (journal.repository_type, journal.repository_id, journal.commit_sha)
                != (owner.repository_type, owner.repository_id, owner.commit_sha)
                or (
                    journal.checkpoints
                    and (
                        journal.checkpoints[0].evidence.get("prepared_plan_sha256")
                        != owner.plan_digest
                        or journal.checkpoints[0].evidence.get("publication_enrollment")
                        != owner.publication_enrollment
                    )
                )
            ):
                raise JobProtocolError
            if (
                operation == "sync"
                and journal.checkpoints
                and (
                    journal.checkpoints[0].evidence.get("prepared_plan_sha256") != owner.plan_digest
                    or journal.checkpoints[0].evidence.get("publication_enrollment")
                    != owner.publication_enrollment
                )
            ):
                raise JobProtocolError
            active.append(journal.transaction_id)
        elif journal.operation == "repair" and (
            _remediation(
                layout, file, stale_staging_age_hours=stale_hours, now=datetime.now(UTC)
            ).remedy
            == "wait"
        ):
            pending.append(journal.transaction_id)
        else:
            raise _UnattributedJournalError(journal.transaction_id)
    return sorted(active), sorted(pending)


def _inspect_current_journals(
    layout: ArchiveLayout,
    plan: ScopedSyncPlan,
    peer: ScopedCustodianPeer,
    slot: WorkerEffectPins,
    stale_hours: int,
) -> tuple[JournalInventory, tuple[list[str], list[str]]]:
    inventory = original_inventory(peer, slot)
    for _ in range(3):
        unattributed = None
        try:
            observed = _inspect_journals(layout, plan, inventory, stale_hours)
        except _UnattributedJournalError as error:
            unattributed = error.transaction_id
            observed = None
        refreshed = original_inventory(peer, slot)
        if (refreshed.request_digest, refreshed.validation_operation) != (
            inventory.request_digest,
            inventory.validation_operation,
        ):
            break
        if refreshed == inventory:
            if observed is not None:
                return inventory, observed
            break
        if unattributed is not None and unattributed not in _journal_owners(refreshed):
            break
        inventory = refreshed
    raise JobProtocolError


@dataclass(frozen=True)
class ScopedRun:
    transaction: Transaction
    warnings: tuple[str, ...]


def begin_scoped_run(  # noqa: PLR0913 - original claim, checked target and immutable intent
    peer: ScopedCustodianPeer,
    attempt: ScopedTargetAttempt,
    root: PinnedJobRoot,
    plan: ScopedSyncPlan,
    config: ApplicationConfig,
    *,
    hooks: ExecutionHooks,
) -> ScopedRun:
    layout = ArchiveLayout(root.path)
    slot = attempt.slot_request()
    # Commissioning qualified all target-wide write probes under exclusive ownership.
    # Repeat live read-only mount, sentinel, same-filesystem and free-space observations.
    checks = storage_checks(
        layout, storage=config.storage, read_only=True, revalidate=root.revalidate
    )
    if any(check.outcome == "fail" or check.blocking_code is not None for check in checks):
        raise JobProtocolError
    if len(retained_references(layout, plan.scope.identity)) >= config.storage.maximum_revisions:
        raise JobProtocolError
    if hooks.transaction is None:
        raise JobProtocolError
    inventory, (active, pending) = _inspect_current_journals(
        layout, plan, peer, slot, config.sync.stale_staging_age_hours
    )
    root.revalidate()
    attempt.check_capacity(root, remaining_bytes=plan.obligation)
    identifier = run_transaction_id(plan.transaction_id)
    run_id = RunId(plan.scope.run_id)
    fingerprint = execution_fingerprint(config)
    transaction = open_transaction(
        layout,
        transaction_id=identifier,
        operation="sync",
        run_id=run_id,
        archive_id=plan.scope.archive_id,
        config_fingerprint=fingerprint,
    )
    transaction.checkpoint(
        "run_started",
        archive_id=plan.scope.archive_id,
        config_fingerprint=fingerprint,
        run_id=run_id,
        prepared_plan_sha256=slot.plan_digest,
        publication_enrollment=plan.publication_enrollment,
    )
    transaction.checkpoint(
        "preflight_passed",
        checks=[check.as_entry() for check in checks],
        provider_validation_operation=inventory.validation_operation,
    )
    transaction.checkpoint(
        "journals_reconciled",
        reconciled_transaction_ids=[],
        pending_transaction_ids=pending,
        active_scoped_transaction_ids=active,
    )
    return ScopedRun(transaction, tuple(sorted({p.code for c in checks for p in c.warnings})))


def result_for_run(
    run: ScopedRun, manifest: RevisionManifest, receipt: EffectPreparationReceipt
) -> RepositoryRunResult:
    codes = {*run.warnings, *undeclared_warnings(manifest.dependencies)}
    # Supplemental capture writes the shared global namespace under its wider lock.
    # Report the existing partial-capture warning in this narrow writer profile.
    codes.update(w.code for w in capture_warning(manifest.identity))
    return RepositoryRunResult(
        repository_type=manifest.repository_type,
        repository_id=manifest.repository_id,
        requested_revision=manifest.requested_revision,
        resolved_commit_sha=manifest.commit_sha,
        publication_generation=manifest.publication_generation,
        publication_id=manifest.publication_id,
        downloaded_bytes=receipt.transferred_bytes,
        file_count=manifest.file_count,
        hashed_bytes=manifest.verification.hashed_bytes,
        duration_seconds=(datetime.now(UTC) - run.transaction.journal.created_at).total_seconds(),
        status="completed_with_warnings" if codes else "published",
        warnings=tuple(sorted(codes)),
    )


def finish_scoped_run(
    run: ScopedRun,
    config: ApplicationConfig,
    manifest: RevisionManifest,
    result: RepositoryRunResult,
) -> None:
    txn = run.transaction
    layout = txn.layout
    journal = txn.journal
    if journal.last_checkpoint_name != "catalog_rebuilt" or journal.checkpoints[3].evidence.get(
        "statuses"
    ) != {manifest.identity.selector: result.status}:
        raise JobProtocolError
    report = RunReport.model_validate(
        {
            **_run_envelope(config),
            "command": "sync",
            "started_at": journal.created_at,
            "completed_at": datetime.now(UTC),
            "run_id": journal.run_id,
            "exit_code": 0,
            "outcome": "success_with_warnings" if result.warnings else "success",
            "warnings": result.warnings,
            "repositories": (result,),
            "totals": RunTotals(
                downloaded_bytes=result.downloaded_bytes,
                hashed_bytes=result.hashed_bytes,
                published_bytes=manifest.total_bytes,
                reused_bytes=0,
            ),
        }
    )
    path = layout.run_report(journal.created_at, RunId(journal.run_id))
    if any(layout.runs.glob(f"*-{journal.run_id}.json")):
        raise JobProtocolError
    write_model(path, report, mode=RUN_REPORT_MODE, code="HFSYN008", error=SynchronizationError)
    fsync_directory(path.parent)
    txn.checkpoint("run_report_written", run_report_path=str(layout.archive_relative(path)))
    txn.checkpoint("run_completed", exit_code=report.exit_code, outcome=report.outcome)
    txn.commit()
