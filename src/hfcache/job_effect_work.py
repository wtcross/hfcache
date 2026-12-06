"""Bind native scoped preparation and joined measurements to the original receipt (decision 184)."""

from __future__ import annotations

from contextlib import ExitStack
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.archive_scope_pins import ScopedProducerPins
from hfcache.identity import CommitSha, TransactionId, new_run_id
from hfcache.job_effect_launcher import ScopedHelperLauncher
from hfcache.job_effect_protocol import (
    EffectPreparationReceipt,
    PublicationAuthorization,
    WorkerAdoptPrepared,
    WorkerEffectPins,
    WorkerEffectPrepared,
)
from hfcache.job_effect_target import NativeTargetExecutor, ScopedTargetAttempt
from hfcache.job_execution import ExecutionCheckpoint, execution_hooks
from hfcache.job_protocol import JobProtocolError
from hfcache.paths import ArchiveLayout
from hfcache.scoped_preparation import (
    ScopedSyncPlan,
    ScopedVerifyPlan,
    encode_plan,
    pin_verification,
)
from hfcache.scoped_target_work import findings_digest, run_scoped_work
from hfcache.scoped_workspace import persist_preparation_receipt
from hfcache.services.commands import _acknowledge_verification
from hfcache.verification import Resolved

if TYPE_CHECKING:
    from pathlib import Path

    from hfcache.config import ApplicationConfig
    from hfcache.hub import HubClient
    from hfcache.job_effect_cohort import PhaseChildren
    from hfcache.job_effect_protocol import EffectClaimed
    from hfcache.job_scoped_peer import ScopedCustodianPeer
    from hfcache.job_target_execution import JobTargetGuard
    from hfcache.job_worker import _WorkerAttempt
    from hfcache.scoped_preparation import ScopedPlan


def execute_preparation(  # noqa: PLR0913, PLR0915, PLR0917 - sealed claim and fixed participants
    peer: ScopedCustodianPeer,
    claim: EffectClaimed,
    worker: _WorkerAttempt,
    guard: JobTargetGuard,
    plan: ScopedPlan,
    config: ApplicationConfig,
    client: HubClient | None,
    bootstrap_path: Path,
    target_socket: Path,
    children: PhaseChildren | None,
) -> None:
    proposal = claim.proposal
    request = WorkerEffectPins(
        schema_version=4,
        action="effect_pins",
        role=claim.grant.role,
        scope=claim.grant.scope,
        capability=claim.lease.capability,
        phase=proposal.phase,
        intent_digest=proposal.intent_digest,
        plan_digest=proposal.plan_digest,
        challenge=new_run_id(),
    )
    pins = ScopedProducerPins.receive(peer, claim, request)
    worker.start_heartbeat()
    executor = NativeTargetExecutor(peer, target_socket)
    attempt = ScopedTargetAttempt(executor, pins, claim, config.storage)
    try:
        with guard.effect_root(executor, attempt) as root, ExitStack() as active_use:
            verification = None
            run = None
            if isinstance(plan, ScopedSyncPlan):
                if plan.publication_enrollment is not None:
                    from hfcache.scoped_sync_run import begin_scoped_run  # noqa: PLC0415

                    with execution_hooks(worker.hooks):
                        run = begin_scoped_run(
                            peer, attempt, root, plan, config, hooks=worker.hooks
                        )
                worker.hooks.resolved(plan.scope.identity, CommitSha(plan.scope.commit_sha))
                if worker.hooks.transaction is None:
                    raise JobProtocolError
                worker.hooks.transaction(TransactionId(plan.transaction_id))
                worker.hooks.checkpoint(
                    ExecutionCheckpoint(
                        phase="transferring",
                        repository_type=plan.scope.identity.type,
                        repository_id=plan.scope.identity.id,
                        commit_sha=plan.scope.commit_sha,
                    )
                )
            else:
                verification = active_use.enter_context(pin_verification(plan, root))
                with execution_hooks(worker.hooks):
                    _acknowledge_verification(
                        ArchiveLayout(root.path), [Resolved(target=verification.target)]
                    )
            started = datetime.now(UTC)
            evidence = run_scoped_work(
                attempt,
                root,
                plan,
                config=config,
                client=client,
                launch=ScopedHelperLauncher(attempt, bootstrap_path, children),
                progress=worker.hooks.record_progress,
                verification=verification,
            )
            enrollment = plan.publication_enrollment if isinstance(plan, ScopedSyncPlan) else None
            if enrollment is None:
                worker.close_callbacks()
                worker.flush_scoped_progress()
            receipt = EffectPreparationReceipt(
                scope=claim.grant.scope,
                intent_digest=evidence.intent_digest,
                plan_digest=evidence.plan_digest,
                phase=evidence.phase,
                publication=PublicationAuthorization(
                    enrollment=enrollment, challenge=request.challenge
                )
                if enrollment is not None
                else None,
                transaction_id=evidence.transaction_id,
                publication_id=evidence.publication_id,
                joins=evidence.joins,
                transferred_bytes=evidence.transferred_bytes,
                hashed_bytes=evidence.hashed_bytes,
                hashed_objects=evidence.hashed_objects,
                findings_count=len(evidence.findings),
                findings_digest=findings_digest(evidence.findings),
                allocator_identity=attempt.allocator_identity,
                domain_result_digest=evidence.domain_result_digest,
                verify_plan=None
                if isinstance(plan, ScopedSyncPlan)
                else encode_plan(plan).decode("utf-8"),
            )
            if persist_preparation_receipt(attempt, root, plan, receipt) != receipt.digest:
                raise JobProtocolError
            if isinstance(plan, ScopedVerifyPlan):
                if verification is None or claim.grant.role != "verifier":
                    raise JobProtocolError
                from hfcache.scoped_verification import persist_scoped_verification  # noqa: PLC0415

                persist_scoped_verification(
                    peer,
                    attempt,
                    root,
                    verification,
                    plan,
                    evidence,
                    receipt,
                    config,
                    started,
                )
            if enrollment is not None:
                from hfcache.scoped_publication import publish_joined  # noqa: PLC0415

                if (
                    run is None
                    or not isinstance(plan, ScopedSyncPlan)
                    or claim.grant.role != "writer"
                ):
                    raise JobProtocolError
                permit = peer.adopt_prepared(
                    claim,
                    WorkerAdoptPrepared(
                        schema_version=5,
                        action="adopt_prepared",
                        role="writer",
                        capability=claim.lease.capability,
                        receipt=receipt,
                    ),
                )
                with execution_hooks(worker.hooks):
                    publish_joined(
                        peer,
                        attempt,
                        root,
                        plan,
                        config,
                        hooks=worker.hooks,
                        run=run,
                        receipt=receipt,
                        permit=permit,
                        started=started,
                    )
                worker.close_callbacks()
                worker.flush_scoped_progress()
                # Stopped observation retains the allocation until the archive and the
                # original nondelegated producer are independently reconciled.
                return
        # No target callbacks, active phase or NFS descriptor survives this acknowledgement.
    finally:
        attempt.close()
    prepared = WorkerEffectPrepared(
        schema_version=4,
        action="effect_prepared",
        role=claim.grant.role,
        capability=claim.lease.capability,
        receipt=receipt,
    )
    worker.deliver_prepared(peer, prepared)
