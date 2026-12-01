"""Bind native scoped preparation and joined measurements to the original receipt (decision 184)."""

from __future__ import annotations

from contextlib import ExitStack
from typing import TYPE_CHECKING

from hfcache.archive_scope_pins import ScopedProducerPins
from hfcache.identity import CommitSha, TransactionId, new_run_id
from hfcache.job_effect_launcher import ScopedHelperLauncher
from hfcache.job_effect_protocol import (
    EffectPreparationReceipt,
    WorkerEffectPins,
    WorkerEffectPrepared,
)
from hfcache.job_effect_target import NativeTargetExecutor, ScopedTargetAttempt
from hfcache.job_execution import ExecutionCheckpoint, execution_hooks
from hfcache.job_protocol import JobProtocolError
from hfcache.paths import ArchiveLayout
from hfcache.scoped_preparation import ScopedSyncPlan, encode_plan, pin_verification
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


def execute_preparation(  # noqa: PLR0913, PLR0917 - sealed claim, original role and fixed participants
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
            if isinstance(plan, ScopedSyncPlan):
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
            worker.close_callbacks()
            worker.flush_scoped_progress()
            receipt = EffectPreparationReceipt(
                scope=claim.grant.scope,
                intent_digest=evidence.intent_digest,
                plan_digest=evidence.plan_digest,
                phase=evidence.phase,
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
