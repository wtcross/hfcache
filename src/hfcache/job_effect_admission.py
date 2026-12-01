"""Join authenticated native planning, kernel exclusion and the selected SQL capacity ledger."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.archive_scope_locks import ScopeBusyError
from hfcache.authority_guard import read_barrier
from hfcache.database_restore import assert_no_restore_holds
from hfcache.errors import HfcacheError
from hfcache.identity import new_run_id
from hfcache.job_capacity import (
    CapacityRequest,
    CapacitySample,
    ResourceBudget,
    allocation_reason,
    allocation_units,
    capacity_revision,
    confirm_pin_units,
    fair_candidates_sql,
    fair_visit,
    fair_visit_units,
    prepared_units,
    read_allocation,
    read_leaves,
    resize_units,
)
from hfcache.job_effect_enrollment import (
    check_effect_owner,
    check_effect_peer,
    read_effect_enrollment,
)
from hfcache.job_effect_protocol import (
    EffectCapacityAck,
    EffectClaimed,
    EffectOwnerAck,
    EffectPlanningTicket,
    EffectPreparedAck,
    EffectResampleReply,
    EffectSampleReply,
    EffectWait,
    WorkerEffectCapacity,
    WorkerEffectClaim,
    WorkerEffectDecline,
    WorkerEffectOwner,
    WorkerEffectPins,
    WorkerEffectPlan,
    WorkerEffectPrepared,
    WorkerEffectSample,
)
from hfcache.job_models import TargetLibraryIntent, TargetVerificationIntent
from hfcache.job_protocol import (
    CheckpointPayload,
    JobProtocolError,
    ProgressPayload,
    ResolvedPayload,
    TransactionPayload,
    WorkerReport,
    attempt_capability,
    canonical_bytes,
    valid_capability,
)
from hfcache.job_scoped_protocol import ScopedClaimed
from hfcache.job_target_state import read_target_execution_facts
from hfcache.read_database import ReadIndexConstraintError
from hfcache.storage import effective_reserve
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope

if TYPE_CHECKING:
    from hfcache.archive_scope import ArchiveScopeReservation
    from hfcache.job_controller import JobController
    from hfcache.job_models import StoredJobDetail
    from hfcache.job_process import PeerProcess
    from hfcache.job_protocol import JobLease
    from hfcache.job_target import TargetExecutionFacts
    from hfcache.read_database import ReadIndex, Statement
    from hfcache.server_config import JobConcurrencyConfig

# These methods implement the private authenticated routes of their own controller.
# ruff: noqa: SLF001

# fair_candidates_sql selects the current sealed, eligible and retryable jobs within this role.
_CANDIDATES = """SELECT job_id FROM jobs WHERE command=?
    AND job_id NOT IN (SELECT value FROM json_each(?))"""

_CONFLICT = """SELECT 1 FROM scoped_job_candidates c JOIN active_scoped_job_grants g
    ON g.target_id=c.target_id AND g.archive_id=c.archive_id AND g.repository_type=c.repository_type
    AND g.repository_id=c.repository_id WHERE c.job_id=? LIMIT 1"""


# The ordinary native provider publishes these immutable facts together only after its
# full storage checks and original stopped custody. A later observation supersedes them.
LATEST_VALIDATION = """SELECT CASE WHEN status='ready' THEN provider_operation_id END
    FROM storage_target_observations
    WHERE target_id=? ORDER BY observation_number DESC LIMIT 1"""


def validated_target_operation(
    index: ReadIndex,
    storage: TargetExecutionFacts,
    publication_mode: str,
    scope: ProviderInventoryScope,
    boot_id: str,
) -> str | None:
    spec = storage.spec
    owner = next(fact for fact in storage.owners if fact.target_id == spec.target_id)
    with index.snapshot() as snapshot:
        rows = snapshot.query(
            "SELECT i.operation_id FROM storage_provider_identity_evidence i "  # noqa: S608 - fixed SQL
            "JOIN storage_provider_results r USING(operation_id,owner_id,request_digest) "
            "JOIN storage_provider_requests q USING(operation_id,request_digest) "
            "JOIN storage_target_observations o ON o.provider_operation_id=i.operation_id "
            "WHERE i.operation_id=(" + LATEST_VALIDATION + ") AND o.status='ready' "
            "AND r.state='succeeded' AND r.custody_digest=i.custody_digest "
            "AND i.controller_id=? AND i.selection_digest=? AND i.epoch_digest=? AND i.boot_id=? "
            "AND i.target_id=? AND i.spec_version=? AND i.archive_id=? "
            "AND i.endpoint=? AND i.filesystem_id=? AND i.root_inode=? "
            "AND q.request_json->>'$.provider_policy_digest'=? "
            "AND q.request_json->>'$.publication_mode'=? LIMIT 1",
            (
                spec.target_id,
                scope.controller_id,
                scope.selection_digest,
                scope.epoch_digest,
                boot_id,
                spec.target_id,
                spec.spec_version,
                spec.archive_id,
                owner.endpoint,
                owner.filesystem_id,
                str(owner.root_inode),
                storage.policy.digest,
                publication_mode,
            ),
        )
    return rows[0][0] if rows else None


def _wait(reason: str) -> EffectWait:
    return EffectWait.model_validate({"schema_version": 4, "outcome": "idle", "reason": reason})


@dataclass(frozen=True, slots=True)
class AdmittedEffect:
    ticket: EffectPlanningTicket
    request: WorkerEffectClaim
    capacity: CapacityRequest
    validation_operation: str

    def units(self, attempt_id: str) -> tuple[Statement, ...]:
        return allocation_units(
            attempt_id,
            self.capacity,
            proposal_json=canonical_bytes(self.request.proposal).decode("utf-8"),
        ) + fair_visit_units(self.ticket.job_id, None)

    def reply(self, lease: JobLease) -> EffectClaimed:
        if lease.domain_run_id != self.ticket.domain_run_id or lease.storage != self.ticket.storage:
            raise JobProtocolError
        scoped = ScopedClaimed.for_lease(lease, self.request.preparation_request())
        result = EffectClaimed(
            schema_version=4,
            outcome="claimed_effect",
            lease=lease,
            grant=scoped.grant,
            proposal=self.request.proposal,
            ticket_id=self.ticket.ticket_id,
        )
        result.require_request(self.request)
        canonical_bytes(result)
        return result


class JobEffectDispatcher:
    def __init__(self, controller: JobController, config: JobConcurrencyConfig) -> None:
        self.controller = controller
        self.budget = ResourceBudget(config.max_workflows, config.max_transfers, config.max_hashes)
        self.tickets: dict[str, EffectPlanningTicket] = {}
        self._invalidated: set[str] = set()
        self.active: dict[str, AdmittedEffect] = {}
        # A database preceding the capacity migration cannot commission version four.
        capacity_revision(controller.index)

    def invalidate_tickets(self) -> None:
        self._invalidated.update(self.tickets)

    def planning_jobs(self) -> tuple[str, ...]:
        """Count every original planner until it finishes or its registered pidfd exits."""
        c = self.controller
        with c._dispatch, c._mutex:
            for worker, ticket in tuple(self.tickets.items()):
                origin = c._target_peers.get((ticket.request.role, worker))
                # Registration eviction is allowed only after the original pidfd signalled.
                if origin is None or origin[0].original_exited():
                    del self.tickets[worker]
                    self._invalidated.discard(worker)
            return tuple(t.job_id for t in self.tickets.values())

    def forget_reconciled(self, attempt_id: str) -> None:
        self.active.pop(attempt_id, None)

    def may_finish_during_drain(self, attempt_id: str) -> bool:
        """Only an original, already pinned phase may finish an ordinary dispatch drain."""
        effect = self.active.get(attempt_id)
        if effect is None:
            return False
        return self.controller._query(
            "SELECT 1 FROM job_capacity_pins p JOIN job_capacity_allocations a USING(attempt_id) "
            "JOIN job_attempts t USING(attempt_id) JOIN jobs j ON j.job_id=t.job_id "
            "JOIN execution_control c ON c.execution_id=t.execution_id "
            "JOIN archive_handover_hold h ON h.singleton=c.singleton "
            "WHERE p.attempt_id=? AND p.phase=? AND a.plan_digest=? AND a.released=0 "
            "AND t.state='running' AND j.cancellation_requested=0 AND c.mode='draining' "
            "AND c.current_incarnation_id=? AND h.held=0 AND h.delivery_digest IS NULL",
            (
                attempt_id,
                effect.request.proposal.phase,
                effect.capacity.plan_digest,
                self.controller.controller_incarnation_id,
            ),
        ) == ((1,),)

    def _original(
        self, request: WorkerEffectPlan | WorkerEffectClaim | WorkerEffectDecline, peer: PeerProcess
    ) -> None:
        c = self.controller
        c._peer(request.worker, peer, request.role)
        if (
            c.native_targets is None
            or c.recovery_qualification is None
            or c._scope_owner is None
            or request.owner != c._scope_owner.identity
            or request.binding != c.binding
            or not c._register_target_peer(request, peer)
        ):
            raise JobProtocolError
        check_effect_peer(c.native_targets, c.recovery_qualification, request, peer)

    def _ready(self) -> EffectWait | None:
        c = self.controller
        if c._handover_held():
            return _wait("draining")
        if not c._check_dispatch_mode():
            raise JobProtocolError
        mode = c._control()[2]
        if mode != "running":
            return _wait(mode)
        assert_no_restore_holds(c.index)
        if c._provider_owns_slot():
            return _wait("busy")
        return None

    def _allowed(self, detail: StoredJobDetail, peer: PeerProcess) -> bool:
        c = self.controller
        return (
            c._scheduled_allowed(detail.job.job_id)
            and c._recovery_allowed(detail.job.job_id, peer=peer)
            and c._authorize(detail.job.principal, detail.job.command) is True
        )

    def _refresh_ticket(
        self, request: WorkerEffectPlan, peer: PeerProcess
    ) -> EffectPlanningTicket | EffectWait:
        key = peer.identity.instance_id
        ticket = self.tickets.get(key)
        if ticket is None:
            raise JobProtocolError
        ticket.require_request(request)
        if key in self._invalidated:
            return _wait("draining")
        if wait := self._ready():
            return wait
        if not self.controller._query(
            "SELECT 1 FROM jobs WHERE job_id=? AND state IN ('queued','needs_attention') "
            "AND cancellation_requested=0 AND history_expired=0",
            (ticket.job_id,),
        ):
            self._invalidated.add(key)
            return _wait("empty")
        return ticket

    def plan_effect(
        self, request: WorkerEffectPlan, peer: PeerProcess
    ) -> EffectPlanningTicket | EffectWait:
        c = self.controller
        with c._dispatch:
            self._original(request, peer)
            if request.expected_ticket_id is not None:
                return self._refresh_ticket(request, peer)
            if wait := self._ready():
                return wait
            c.reconcile_cancellations()
            holders = c._attempts()
            if any(a["attempt_id"] not in self.active for a in holders):
                return _wait("reconciliation")
            if any(a["worker_incarnation_id"] == peer.identity.instance_id for a in holders):
                return _wait("busy")
            key = peer.identity.instance_id
            previous = self.tickets.get(key)
            if previous is not None:
                if previous.request != request:
                    raise JobProtocolError
                return _wait("draining") if key in self._invalidated else previous
            return self._next_ticket(request, peer, len(holders))

    def _next_ticket(
        self, request: WorkerEffectPlan, peer: PeerProcess, holding: int
    ) -> EffectPlanningTicket | EffectWait:
        c = self.controller
        planned = self.planning_jobs()
        candidates = c._query(
            fair_candidates_sql(_CANDIDATES),
            (
                "verify" if request.role == "verifier" else "sync",
                canonical_bytes(list(planned)).decode("ascii"),
                c.limits.claim_candidates,
            ),
        )
        reason = (
            "busy"
            if any(t.request.role == request.role for t in self.tickets.values())
            else "empty"
        )
        for (job_id,) in candidates:
            if c._query(_CONFLICT, (job_id,)):
                reason = "repository_busy"
                fair_visit(c.index, job_id, reason)
                continue
            detail = c.jobs.get(job_id)
            if not self._allowed(detail, peer):
                reason = "authorization"
                fair_visit(c.index, job_id, reason)
                continue
            if not isinstance(detail.intent, TargetLibraryIntent | TargetVerificationIntent):
                raise JobProtocolError
            if holding + len(self.tickets) >= self.budget.workflows:
                fair_visit(c.index, job_id, "resource_wait")
                return _wait("resource_wait")
            try:
                storage = read_target_execution_facts(c.index, job_id)
            except HfcacheError as error:
                if not any(p.code in {"HFMNT016", "HFMNT017"} for p in error.problems):
                    raise
                reason = "target_unavailable"
                fair_visit(c.index, job_id, reason)
                continue
            ticket = EffectPlanningTicket(
                schema_version=4,
                outcome="plan",
                ticket_id=new_run_id(),
                job_id=job_id,
                domain_run_id=new_run_id(),
                intent_digest=detail.job.intent_digest,
                request=request,
                storage=storage,
                intent=detail.intent,
                capacity_revision=capacity_revision(c.index),
            )
            canonical_bytes(ticket)
            fair_visit(c.index, job_id, None, keep_wait=True)
            self.tickets[peer.identity.instance_id] = ticket
            return ticket
        return _wait(reason)

    def _finish_invalidated(self, worker: str) -> bool:
        if worker not in self._invalidated:
            return False
        self._invalidated.remove(worker)
        del self.tickets[worker]
        return True

    def decline_effect(self, request: WorkerEffectDecline, peer: PeerProcess) -> EffectWait:
        c = self.controller
        with c._dispatch:
            self._original(request, peer)
            key = peer.identity.instance_id
            ticket = self.tickets.get(key)
            if ticket is None or ticket.ticket_id != request.ticket_id:
                raise JobProtocolError
            if self._finish_invalidated(key):
                return _wait("draining")
            fair_visit(c.index, ticket.job_id, request.reason)
            del self.tickets[key]
            return _wait(request.reason)

    def _validation(self, ticket: EffectPlanningTicket) -> str | None:
        c = self.controller
        if c.native_targets is None:
            raise JobProtocolError
        settings = c.native_targets.settings
        barrier = read_barrier(settings.authority_marker)
        if barrier is None:
            return None
        scope = ProviderInventoryScope(c.controller_id, settings.selection_digest, barrier.digest)
        return validated_target_operation(
            c.index, ticket.storage, ticket.intent.policy.publication_mode, scope, settings.boot_id
        )

    def _admit(
        self, ticket: EffectPlanningTicket, request: WorkerEffectClaim, validation: str
    ) -> AdmittedEffect:
        p = request.proposal
        policy = ticket.intent.policy
        owner = next(o for o in ticket.storage.owners if o.target_id == ticket.intent.target_id)
        reserve = effective_reserve(
            p.total_bytes,
            minimum_gib=policy.minimum_free_space_gib,
            minimum_percent=policy.minimum_free_space_percent,
        )
        if (
            p.root_inode != owner.root_inode
            or not p.total_bytes
            or p.reserve_bytes != reserve
            or p.file_slots > policy.sync.max_workers
            or p.free_bytes % p.allocation_unit
            or p.total_bytes % p.allocation_unit
        ):
            raise JobProtocolError
        request_bytes = p.workspace_bytes + p.download_bytes + p.staging_bytes + p.margin_bytes
        capacity = CapacityRequest(
            CapacitySample(ticket.capacity_revision, p.free_bytes, reserve),
            request_bytes,
            p.file_slots,
            p.hash_slots,
            self.budget,
            p.plan_digest,
        )
        return AdmittedEffect(ticket, request, capacity, validation)

    def _incumbent(
        self, request: WorkerEffectClaim, peer: PeerProcess
    ) -> EffectClaimed | EffectWait | None:
        c = self.controller
        for attempt in c._attempts():
            held = self.active.get(attempt["attempt_id"])
            if held is None:
                return _wait("reconciliation")
            if attempt["worker_incarnation_id"] == peer.identity.instance_id:
                if (
                    held.request != request
                    or attempt["state"] != "claimed"
                    or attempt["last_sequence"]
                ):
                    return _wait("busy")
                lease = c._lease(attempt)
                c._check_scoped_attempt(lease.scope, peer)
                return held.reply(lease)
        return None

    def claim_effect(
        self, request: WorkerEffectClaim, peer: PeerProcess
    ) -> EffectClaimed | EffectWait:
        c = self.controller
        with c._dispatch:
            self._original(request, peer)
            key = peer.identity.instance_id
            ticket = self.tickets.get(key)
            if ticket is not None:
                request.require_ticket(ticket)
                if self._finish_invalidated(key):
                    return _wait("draining")
            if wait := self._ready():
                return wait
            if incumbent := self._incumbent(request, peer):
                return incumbent
            if ticket is None:
                raise JobProtocolError
            return self._claim_ticket(ticket, request, peer)

    def _claim_ticket(
        self, ticket: EffectPlanningTicket, request: WorkerEffectClaim, peer: PeerProcess
    ) -> EffectClaimed | EffectWait:
        c = self.controller
        key = peer.identity.instance_id
        validation = self._validation(ticket)
        if validation is None:
            fair_visit(c.index, ticket.job_id, "target_unavailable")
            del self.tickets[key]
            return _wait("target_unavailable")
        admitted = self._admit(ticket, request, validation)
        detail = c.jobs.get(ticket.job_id)
        if (
            detail.intent != ticket.intent
            or detail.job.intent_digest != ticket.intent_digest
            or read_target_execution_facts(c.index, ticket.job_id) != ticket.storage
            or not self._allowed(detail, peer)
        ):
            raise JobProtocolError
        reason = allocation_reason(c.index, ticket.job_id, admitted.capacity)
        if reason is None and c._query(_CONFLICT, (ticket.job_id,)):
            reason = "repository_busy"
        if reason is None:
            metadata = c.jobs.library.metadata_snapshot() if request.role == "writer" else None
            try:
                claimed = c._claim(
                    detail,
                    request.preparation_request(),
                    metadata,
                    peer=peer,
                    effect=admitted,
                    before_commit=c._provider_dispatch_idle,
                )
            except ScopeBusyError:
                reason = "repository_busy"
            except ReadIndexConstraintError:
                reason = allocation_reason(c.index, ticket.job_id, admitted.capacity)
                if reason is None:
                    raise
            else:
                if claimed is not None:
                    scope = claimed.lease.scope
                    self.active[scope.attempt_id] = admitted
                    c._retain(scope.attempt_id, peer)
                    del self.tickets[key]
                    return admitted.reply(claimed.lease)
                reason = "busy"
        fair_visit(c.index, ticket.job_id, reason, request=admitted.capacity)
        del self.tickets[key]
        return _wait(reason)

    def _live(
        self,
        request: WorkerEffectPins | WorkerEffectSample | WorkerEffectCapacity,
        peer: PeerProcess,
        *,
        settling: bool = False,
    ) -> tuple[AdmittedEffect, ArchiveScopeReservation]:
        c = self.controller
        scope = request.scope
        effect = self.active.get(scope.attempt_id)
        if (
            effect is None
            or c.native_targets is None
            or c.recovery_qualification is None
            or c._closed
            or c._scope_owner is None
            or c._scope_mode() != ("scoped", scope.execution_id, c.controller_incarnation_id)
            or (
                not settling
                and (
                    c._handover_held()
                    or (
                        c._control()[2] != "running"
                        and not self.may_finish_during_drain(scope.attempt_id)
                    )
                )
            )
            or request.role != effect.request.role
            or scope.worker_incarnation_id != peer.identity.instance_id
            or scope.binding() != c.binding
            or request.plan_digest != effect.capacity.plan_digest
            or scope.item_ordinal is not None
        ):
            raise JobProtocolError
        c._peer(peer.identity, peer, request.role)
        check_effect_peer(c.native_targets, c.recovery_qualification, request, peer)
        attempt = c._attempt(scope.attempt_id)
        if (
            attempt is None
            or attempt["state"] != "running"
            or c._scope(attempt) != scope
            or not valid_capability(attempt["token_digest"], request.capability)
            or not hmac.compare_digest(attempt_capability(c._secret, scope), request.capability)
            or (
                not settling
                and c._query(
                    "SELECT cancellation_requested FROM jobs WHERE job_id=?", (scope.job_id,)
                )
                != ((0,),)
            )
        ):
            raise JobProtocolError
        allocation = read_allocation(c.index, scope.attempt_id)
        if (
            allocation is None
            or allocation.released
            or allocation.plan_digest != request.plan_digest
        ):
            raise JobProtocolError
        grant = c._check_scoped_attempt(scope, peer)
        if (
            isinstance(request, WorkerEffectPins | WorkerEffectCapacity)
            and request.phase != effect.request.proposal.phase
        ):
            # The original parent owns one phase. A Sync's hash leaf gets a separate
            # authenticated child pin under the original transfer allocation.
            raise JobProtocolError
        return effect, grant

    def effect_pins(self, request: WorkerEffectPins, peer: PeerProcess) -> ArchiveScopeReservation:
        with self.controller._dispatch:
            effect, grant = self._live(request, peer)
            if request.intent_digest != effect.ticket.intent_digest:
                raise JobProtocolError
            recorded = self.controller._query(
                "SELECT challenge FROM job_capacity_pins WHERE attempt_id=? AND phase=?",
                (request.scope.attempt_id, request.phase),
            )
            if recorded and recorded != ((request.challenge,),):
                raise JobProtocolError
            return grant

    def joined_effect_pins(
        self, request: WorkerEffectPins, peer: PeerProcess
    ) -> ArchiveScopeReservation:
        """Receive terminal child evidence during drain without re-opening the effect channel."""
        c = self.controller
        with c._dispatch:
            effect, grant = self._live(request, peer, settling=True)
            confirmed = c._query(
                "SELECT challenge FROM job_capacity_pins WHERE attempt_id=? AND phase=?",
                (request.scope.attempt_id, request.phase),
            )
            if request.intent_digest != effect.ticket.intent_digest or confirmed != (
                (request.challenge,),
            ):
                raise JobProtocolError
            return grant

    def confirm_effect_pins(self, request: WorkerEffectPins, peer: PeerProcess) -> None:
        c = self.controller
        with c._dispatch:
            grant = self.effect_pins(request, peer)
            if c._write(
                confirm_pin_units(
                    request.scope, request.plan_digest, request.phase, request.challenge
                ),
                reservation=grant,
                before_commit=grant.current,
            ) != ((request.challenge,),):
                raise JobProtocolError

    def effect_sample(self, request: WorkerEffectSample, peer: PeerProcess) -> EffectSampleReply:
        c = self.controller
        with c._dispatch:
            self._live(request, peer)
            allocation = read_allocation(c.index, request.scope.attempt_id)
            if allocation is None:
                raise JobProtocolError
            return EffectSampleReply(
                schema_version=4,
                scope=request.scope,
                plan_digest=request.plan_digest,
                revision=allocation.revision,
                capacity_revision=capacity_revision(c.index),
            )

    def effect_capacity(
        self, request: WorkerEffectCapacity, peer: PeerProcess
    ) -> EffectCapacityAck | EffectResampleReply:
        c = self.controller
        with c._dispatch:
            effect, grant = self._live(request, peer)
            p = effect.request.proposal
            policy = effect.ticket.intent.policy
            reserve = effective_reserve(
                request.total_bytes,
                minimum_gib=policy.minimum_free_space_gib,
                minimum_percent=policy.minimum_free_space_percent,
            )
            if (
                (request.root_device, request.root_inode, request.allocation_unit)
                != (p.root_device, p.root_inode, p.allocation_unit)
                or request.total_bytes == 0
                or request.free_bytes > request.total_bytes
                or request.reserve_bytes != reserve
                or request.remaining_bytes > effect.capacity.remaining_bytes
                or request.free_bytes % request.allocation_unit
                or request.total_bytes % request.allocation_unit
                or not c._query(
                    "SELECT 1 FROM job_capacity_pins WHERE attempt_id=? AND phase=?",
                    (request.scope.attempt_id, request.phase),
                )
            ):
                raise JobProtocolError
            sample = CapacitySample(request.capacity_revision, request.free_bytes, reserve)
            try:
                rows = c._write(
                    resize_units(
                        request.scope,
                        expected_revision=request.revision,
                        sample=sample,
                        remaining_bytes=request.remaining_bytes,
                    ),
                    reservation=grant,
                    before_commit=grant.current,
                )
            except ReadIndexConstraintError:
                # The original CAS has rolled back. Only a peer's advance of the
                # shared clock can offer a resample. An exact lost-ACK replay of
                # our own successful resize has already returned above from SQL.
                self._live(request, peer)
                current = read_allocation(c.index, request.scope.attempt_id)
                revision = capacity_revision(c.index)
                if (
                    current is None
                    or current.released
                    or current.revision != request.revision
                    or current.plan_digest != request.plan_digest
                    or revision <= request.capacity_revision
                ):
                    raise
                return EffectResampleReply(
                    schema_version=4,
                    outcome="resample",
                    scope=request.scope,
                    plan_digest=request.plan_digest,
                    revision=current.revision,
                    capacity_revision=revision,
                )
            if rows != ((request.revision + 1,),):
                raise JobProtocolError
            return EffectCapacityAck(
                schema_version=4,
                scope=request.scope,
                plan_digest=request.plan_digest,
                prior_revision=request.revision,
                revision=request.revision + 1,
                remaining_bytes=request.remaining_bytes,
            )

    def authorize_effect_slot(
        self, request: WorkerEffectOwner, peer: PeerProcess
    ) -> EffectOwnerAck:
        c = self.controller
        pins = request.grant
        with c._dispatch:
            with c._mutex:
                slot = c._peers.get(pins.scope.attempt_id)
                if (
                    slot is None
                    or slot.identity != request.worker
                    or peer.identity != request.executor
                ):
                    raise JobProtocolError
                original = slot.retain()
            try:
                if (
                    c.native_targets is None
                    or c.recovery_qualification is None
                    or c._scope_owner is None
                    or c._scope_owner.identity != request.owner
                ):
                    raise JobProtocolError
                check_effect_owner(
                    c.native_targets, c.recovery_qualification, request, peer, original
                )
                self.effect_pins(pins, original)
                sealed = c._query(
                    "SELECT challenge FROM job_capacity_pins WHERE attempt_id=? AND phase=?",
                    (pins.scope.attempt_id, pins.phase),
                )
                if sealed != ((pins.challenge,),):
                    raise JobProtocolError
                return EffectOwnerAck(
                    schema_version=4,
                    scope=pins.scope,
                    phase=pins.phase,
                    plan_digest=pins.plan_digest,
                    challenge=pins.challenge,
                    executor=request.executor,
                    worker=request.worker,
                )
            finally:
                original.close()

    def finish_effect_preparation(
        self, request: WorkerEffectPrepared, peer: PeerProcess
    ) -> EffectPreparedAck:
        c = self.controller
        receipt = request.receipt
        scope = receipt.scope
        # This authenticates the return as the same worker, phase and allocation as its sample.
        sample = WorkerEffectSample(
            schema_version=4,
            action="effect_sample",
            role=request.role,
            scope=scope,
            capability=request.capability,
            plan_digest=receipt.plan_digest,
        )
        with c._dispatch:
            effect, grant = self._live(sample, peer, settling=True)
            proposal = effect.request.proposal
            if c.native_targets is None:
                raise JobProtocolError
            enrollment = read_effect_enrollment(c.native_targets, peer.identity)
            allocator_identity = hashlib.sha256(
                canonical_bytes(
                    {
                        "enrollment": enrollment.model_dump(mode="json"),
                        "scope": scope.model_dump(mode="json"),
                        "plan": proposal.plan_digest,
                    }
                )
            ).hexdigest()
            phases = ("transfer", "hash") if proposal.phase == "transfer" else ("verify",)
            leaves = {row.phase: row for row in read_leaves(c.index, scope.attempt_id)}
            if (
                receipt.intent_digest != effect.ticket.intent_digest
                or receipt.phase != proposal.phase
                or receipt.transaction_id != proposal.transaction_id
                or receipt.publication_id != proposal.publication_id
                or receipt.allocator_identity != allocator_identity
                or set(leaves) != set(phases)
                or any(leaves[phase].state != "joined" for phase in phases)
                or receipt.joins != tuple(leaves[phase].receipt_digest for phase in phases)
            ):
                raise JobProtocolError
            rows = c._write(
                prepared_units(
                    scope,
                    receipt.plan_digest,
                    receipt.digest,
                    canonical_bytes(receipt).decode("utf-8"),
                ),
                reservation=grant,
                before_commit=grant.current,
            )
            if rows != ((receipt.digest,),):
                raise JobProtocolError
            return EffectPreparedAck(
                schema_version=4,
                scope=scope,
                plan_digest=receipt.plan_digest,
                receipt_digest=receipt.digest,
            )

    def require_report(self, report: WorkerReport, peer: PeerProcess) -> None:
        """Only the original running producer may record its own preparation measurements."""
        c = self.controller
        with c._dispatch:
            attempt_id = report.scope.attempt_id
            effect = self.active.get(attempt_id)
            if effect is None or effect.request.worker != peer.identity:
                raise JobProtocolError
            proposal = effect.request.proposal
            payload = report.payload
            if isinstance(payload, ResolvedPayload):
                if proposal.phase != "transfer" or payload.commit_sha != proposal.commit_sha:
                    raise JobProtocolError
            elif isinstance(payload, TransactionPayload):
                if (
                    proposal.phase != "transfer"
                    or payload.transaction_id != proposal.transaction_id
                ):
                    raise JobProtocolError
            elif isinstance(payload, CheckpointPayload):
                checkpoint = payload.checkpoint
                if (
                    checkpoint.commit_sha != proposal.commit_sha
                    or checkpoint.phase
                    != ("transferring" if proposal.phase == "transfer" else "verifying")
                    or checkpoint.publication_id != proposal.publication_id
                    or checkpoint.manifest_sha256 != proposal.manifest_sha256
                ):
                    raise JobProtocolError
            elif not isinstance(payload, ProgressPayload):
                raise JobProtocolError
            if not c._query(
                "SELECT 1 FROM job_capacity_pins WHERE attempt_id=? LIMIT 1", (attempt_id,)
            ):
                raise JobProtocolError
            c._check_scoped_attempt(report.scope, peer)
