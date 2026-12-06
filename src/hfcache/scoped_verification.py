"""Persist and recover the exact native Verify report/catalog effect."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.errors import IntegrityError
from hfcache.identity import RunId
from hfcache.job_effect_protocol import EffectPreparationReceipt
from hfcache.job_execution import execution_fingerprint
from hfcache.job_protocol import JobProtocolError, canonical_bytes
from hfcache.job_verification_guard import (
    VerificationGuardRequest,
    hold_verification_commit,
    sample_verification_catalog,
)
from hfcache.metadata import MetadataReader
from hfcache.models import dump
from hfcache.paths import ArchiveLayout
from hfcache.publication import publish_verification_catalog
from hfcache.reporting import VerificationCatalog, VerificationReport
from hfcache.scoped_preparation import (
    ScopedVerifyPlan,
    decode_plan,
    plan_digest,
    revalidate_verify,
)
from hfcache.scoped_target_work import findings_digest
from hfcache.storage import write_model
from hfcache.verification import (
    FINDING_CODES,
    REPORT_MODE,
    RUNS_MODE,
    RevisionOutcome,
    VerificationOutcome,
    build_report,
    verification_catalog,
)

if TYPE_CHECKING:
    from pathlib import Path

    from hfcache.config import ApplicationConfig
    from hfcache.job_effect_recovery import PhysicalInspection, WorkspaceObservation
    from hfcache.job_effect_target import ScopedTargetAttempt
    from hfcache.job_recovery import ArtifactDecision
    from hfcache.job_scoped_peer import ScopedCustodianPeer
    from hfcache.job_target_execution import PinnedJobRoot
    from hfcache.scoped_preparation import PinnedVerification
    from hfcache.scoped_target_work import ScopedPrepared


_MAX_REPORT = 256 * 1024
_MAX_CATALOG = 32 * 1024 * 1024


def _digest(value: object) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _report_path(layout: ArchiveLayout, domain_run_id: str) -> Path:
    reader = MetadataReader(layout.root)
    matches = tuple(
        entry.path
        for entry in reader.entries(layout.runs)
        if entry.path.name.endswith(f"-{domain_run_id}.json")
    )
    if len(matches) != 1:
        raise JobProtocolError
    return matches[0]


def _require_report(
    report: VerificationReport,
    receipt: EffectPreparationReceipt,
    plan: ScopedVerifyPlan,
    *,
    domain_run_id: str,
    config_fingerprint: str,
) -> None:
    expected_codes = tuple(sorted({FINDING_CODES[finding.kind] for finding in report.findings}))
    if (
        report.run_id != domain_run_id
        or report.archive_id != receipt.scope.archive_id
        or report.config_fingerprint != config_fingerprint
        or report.command != "verify --revision"
        or report.mode != "revision"
        or report.scope.repositories != 1
        or report.scope.revisions != 1
        or report.scope.unique_bytes_read != receipt.hashed_bytes
        or report.scope.unique_objects_read != receipt.hashed_objects
        or len(report.findings) != receipt.findings_count
        or findings_digest(report.findings) != receipt.findings_digest
        or report.errors != expected_codes
        or report.exit_code != (40 if report.findings else 0)
        or report.verification_outcome != ("failed" if report.findings else "clean")
    ):
        raise JobProtocolError
    for finding in report.findings:
        if (
            finding.repository_type,
            finding.repository_id,
            finding.commit_sha,
            finding.publication_id,
        ) != (
            plan.scope.repository_type,
            plan.scope.repository_id,
            plan.scope.commit_sha,
            plan.publication_id,
        ):
            raise JobProtocolError


def _require_catalog(
    catalog: VerificationCatalog, report: VerificationReport, plan: ScopedVerifyPlan
) -> None:
    entry = next(
        (
            item
            for item in catalog.repositories
            if (item.repository_type, item.repository_id)
            == (plan.scope.repository_type, plan.scope.repository_id)
        ),
        None,
    )
    revision = (
        None
        if entry is None
        else next(
            (item for item in entry.revisions if item.commit_sha == plan.scope.commit_sha),
            None,
        )
    )
    if (
        revision is None
        or revision.publication_id != plan.publication_id
        or revision.outcome != report.verification_outcome
        or revision.verified_at != report.completed_at
    ):
        raise JobProtocolError
    exact = {
        failure.sort_key
        for failure in catalog.outstanding_failures
        if (failure.repository_type, failure.repository_id)
        == (plan.scope.repository_type, plan.scope.repository_id)
        and failure.commit_sha == plan.scope.commit_sha
        and failure.publication_id == plan.publication_id
    }
    expected = {finding.sort_key for finding in report.findings}
    if exact != expected:
        raise JobProtocolError


def require_persisted_verification(  # noqa: PLR0913 - exact report and original receipt
    layout: ArchiveLayout,
    report: VerificationReport,
    report_path: Path,
    receipt: EffectPreparationReceipt,
    plan: ScopedVerifyPlan,
    *,
    domain_run_id: str,
    config_fingerprint: str,
) -> str:
    reader = MetadataReader(layout.root)
    raw = reader.read(report_path, maximum_bytes=_MAX_REPORT)
    persisted = VerificationReport.model_validate_json(raw)
    if persisted != report:
        raise JobProtocolError
    catalog_raw = reader.read(layout.verification_catalog, maximum_bytes=_MAX_CATALOG)
    catalog = VerificationCatalog.model_validate_json(catalog_raw)
    _require_report(
        persisted,
        receipt,
        plan,
        domain_run_id=domain_run_id,
        config_fingerprint=config_fingerprint,
    )
    _require_catalog(catalog, persisted, plan)
    return _digest(catalog.model_dump(mode="json"))


def persist_scoped_verification(  # noqa: PLR0913, PLR0917 - exact verifier inputs
    peer: ScopedCustodianPeer,
    attempt: ScopedTargetAttempt,
    root: PinnedJobRoot,
    verification: PinnedVerification,
    plan: ScopedVerifyPlan,
    prepared: ScopedPrepared,
    receipt: EffectPreparationReceipt,
    config: ApplicationConfig,
    started: datetime,
) -> Path:
    from hfcache.services.commands import _run_envelope  # noqa: PLC0415

    completed = datetime.now(UTC)
    outcome = VerificationOutcome(
        revisions_covered=(
            RevisionOutcome(
                commit_sha=plan.scope.commit_sha,
                findings=prepared.findings,
                identity=plan.scope.identity,
                publication_id=plan.publication_id,
            ),
        ),
        bytes_read=prepared.hashed_bytes,
        objects_read=prepared.hashed_objects,
        started_at=started,
        completed_at=completed,
    )
    report = build_report(
        outcome,
        envelope=_run_envelope(config),
        command="verify --revision",
        mode="revision",
        run_id=plan.scope.run_id,
    )
    layout = ArchiveLayout(root.path)
    report_path = layout.run_report(report.started_at, RunId(report.run_id))
    relative_report = layout.archive_relative(report_path)
    reference = VerificationGuardRequest(
        stage="sample", slot=attempt.slot_request(), receipt=receipt
    )
    for _ in range(12):
        attempt.require_phase(
            "verify", intent_digest=plan.scope.intent_digest, plan_digest=plan_digest(plan)
        )
        verification.revalidate()
        sample = sample_verification_catalog(peer, reference)
        catalog = verification_catalog(layout, outcome, mode="revision", report=relative_report)
        if len(dump(catalog)) > _MAX_CATALOG:
            raise JobProtocolError
        request = reference.model_copy(
            update={
                "stage": "commit",
                "catalog_version": sample.catalog_version,
                "catalog_sample": sample.digest,
            }
        )
        resample = False
        with hold_verification_commit(peer, request) as held:
            if held.state == "resample":
                resample = True
            else:
                attempt.require_phase(
                    "verify", intent_digest=plan.scope.intent_digest, plan_digest=plan_digest(plan)
                )
                verification.revalidate()
                report_path.parent.mkdir(mode=RUNS_MODE, parents=True, exist_ok=True)
                write_model(
                    report_path, report, mode=REPORT_MODE, code="HFVER007", error=IntegrityError
                )
                publish_verification_catalog(layout, catalog)
                verification.revalidate()
                require_persisted_verification(
                    layout,
                    report,
                    report_path,
                    receipt,
                    plan,
                    domain_run_id=plan.scope.run_id,
                    config_fingerprint=execution_fingerprint(config),
                )
        if resample:
            continue
        root.revalidate()
        revalidate_verify(plan, root)
        return report_path
    raise JobProtocolError


def reconcile_scoped_verification(  # noqa: PLR0913 - exact pinned recovery evidence
    root: PinnedJobRoot,
    effect: PhysicalInspection,
    workspace: WorkspaceObservation,
    decision: ArtifactDecision,
    *,
    domain_run_id: str,
    config_fingerprint: str,
) -> ArtifactDecision:
    proposal = effect.proposal
    if proposal.phase != "verify":
        return decision
    evidence = {**decision.evidence, "scoped_workspace": workspace.model_dump(mode="json")}
    if workspace.state == "absent":
        return replace(decision, evidence=evidence)
    if (
        workspace.state != "verified_readonly"
        or decision.disposition != "retry_ready"
        or decision.evidence.get("reason") != "no_publication_effect"
        or decision.report is not None
        or decision.publications
        or not effect.authorized
        or effect.prepared_json is None
        or effect.prepared_digest is None
        or workspace.receipt_digest != effect.prepared_digest
    ):
        return replace(
            decision,
            disposition="hold",
            evidence={**evidence, "reason": "verified_effect_unproven"},
        )
    try:
        receipt = EffectPreparationReceipt.model_validate_json(effect.prepared_json)
        plan = decode_plan(
            receipt.verify_plan.encode() if receipt.verify_plan is not None else b"",
            expected_digest=receipt.plan_digest,
        )
        if not isinstance(plan, ScopedVerifyPlan) or plan_digest(plan) != proposal.plan_digest:
            raise JobProtocolError  # noqa: TRY301
        layout = ArchiveLayout(root.path)
        report_path = _report_path(layout, domain_run_id)
        raw = MetadataReader(layout.root).read(report_path, maximum_bytes=_MAX_REPORT)
        report = VerificationReport.model_validate_json(raw)
        catalog_digest = require_persisted_verification(
            layout,
            report,
            report_path,
            receipt,
            plan,
            domain_run_id=domain_run_id,
            config_fingerprint=config_fingerprint,
        )
    except OSError, ValueError, TypeError, JobProtocolError:
        return replace(
            decision,
            disposition="hold",
            evidence={**evidence, "reason": "verified_report_unproven"},
        )
    relative = str(layout.archive_relative(report_path))
    root.revalidate()
    return replace(
        decision,
        disposition="complete",
        evidence={
            **evidence,
            "reason": "verified_readonly_report_catalog",
            "verification_report_path": relative,
            "verification_report_digest": _digest(report.model_dump(mode="json")),
            "verification_catalog_digest": catalog_digest,
        },
        report=report,
        report_path=relative,
    )
