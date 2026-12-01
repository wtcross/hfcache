"""Selected-writer admission, fenced physical samples and fair queued visits (ADR184)."""

# All SQL fragments are fixed product declarations. All observations are parameters.
# ruff: noqa: S608

import hashlib
import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.job_capacity_schema import (
    MAX_OBLIGATION,
    MAX_SLOTS,
    PROPOSAL_FIELDS,
    capacity_decision,
)
from hfcache.job_protocol import WorkerIdentity, canonical_bytes
from hfcache.read_database import Statement

if TYPE_CHECKING:
    from hfcache.job_protocol import TargetAttemptScope
    from hfcache.read_database import ReadIndex, SQLValue

_MAX_INT = 2**63 - 1
_MAX_PROPOSAL = 4096
_MAX_WORKER_IDENTITY = 1024


def _bounded(value: int, minimum: int, maximum: int) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        message = "capacity values require bounded nonnegative integers"
        raise ValueError(message)


@dataclass(frozen=True, slots=True)
class CapacitySample:
    revision: int
    free_bytes: int
    reserve_bytes: int

    def __post_init__(self) -> None:
        for value in (self.revision, self.free_bytes, self.reserve_bytes):
            _bounded(value, 0, _MAX_INT)


@dataclass(frozen=True, slots=True)
class ResourceBudget:
    workflows: int = 1
    transfers: int = 1
    hashes: int = 1

    def __post_init__(self) -> None:
        for value in (self.workflows, self.transfers, self.hashes):
            _bounded(value, 1, MAX_SLOTS)


@dataclass(frozen=True, slots=True)
class CapacityRequest:
    sample: CapacitySample
    remaining_bytes: int
    transfers: int
    hashes: int
    budget: ResourceBudget
    plan_digest: str

    def __post_init__(self) -> None:
        _bounded(self.remaining_bytes, 0, MAX_OBLIGATION)
        _bounded(self.transfers, 0, MAX_SLOTS)
        _bounded(self.hashes, 0, MAX_SLOTS)
        if re.fullmatch("[0-9a-f]{64}", self.plan_digest) is None:
            message = "physical admission requires the original SHA-256 plan digest"
            raise ValueError(message)


@dataclass(frozen=True, slots=True)
class CapacityAllocation:
    attempt_id: str
    plan_digest: str
    revision: int
    remaining_bytes: int
    transfers: int
    hashes: int
    sample_revision: int
    free_bytes: int
    reserve_bytes: int
    released: bool


def capacity_revision(index: ReadIndex) -> int:
    with index.snapshot() as view:
        return view.query("SELECT revision FROM capacity_clock WHERE singleton=1")[0][0]


def read_allocation(index: ReadIndex, attempt_id: str) -> CapacityAllocation | None:
    with index.snapshot() as view:
        rows = view.query(
            "SELECT attempt_id,plan_digest,revision,remaining,transfers,hashes,sample_revision,"
            "free_bytes,floor_bytes,released FROM job_capacity_allocations WHERE attempt_id=?",
            (attempt_id,),
        )
    return CapacityAllocation(*rows[0][:-1], released=bool(rows[0][-1])) if rows else None


def read_plan(index: ReadIndex, attempt_id: str) -> str | None:
    with index.snapshot() as view:
        rows = view.query(
            "SELECT proposal_json FROM job_capacity_allocations WHERE attempt_id=?", (attempt_id,)
        )
    return rows[0][0] if rows else None


@dataclass(frozen=True, slots=True)
class EffectLeaf:
    phase: str
    challenge: str
    parent_json: str
    child_json: str
    state: str
    receipt_digest: str | None


def read_leaves(index: ReadIndex, attempt_id: str) -> tuple[EffectLeaf, ...]:
    with index.snapshot() as view:
        return tuple(
            EffectLeaf(*row)
            for row in view.query(
                "SELECT phase,challenge,parent_json,child_json,state,receipt_digest FROM "
                "job_capacity_leaves WHERE attempt_id=? ORDER BY phase",
                (attempt_id,),
            )
        )


def read_pins(index: ReadIndex, attempt_id: str) -> dict[str, str]:
    with index.snapshot() as view:
        return dict(
            view.query(
                "SELECT phase,challenge FROM job_capacity_pins WHERE attempt_id=? ORDER BY phase",
                (attempt_id,),
            )
        )


def allocation_revision(index: ReadIndex, attempt_id: str) -> int:
    with index.snapshot() as view:
        return view.query(
            "SELECT revision FROM job_capacity_allocations WHERE attempt_id=?", (attempt_id,)
        )[0][0]


_PROPOSE = capacity_decision("VALUES(?,NULL,?,?,?,?,?,?,?,?,?)")


def allocation_reason(index: ReadIndex, job_id: str, request: CapacityRequest) -> str | None:
    s, budget = request.sample, request.budget
    with index.snapshot() as view:
        rows = view.query(
            _PROPOSE,
            (
                job_id,
                s.revision,
                s.free_bytes,
                s.reserve_bytes,
                request.remaining_bytes,
                request.transfers,
                request.hashes,
                budget.workflows,
                budget.transfers,
                budget.hashes,
            ),
        )
    return rows[0][0] if rows else "capacity_unknown"


def allocation_units(
    attempt_id: str, request: CapacityRequest, *, proposal_json: str
) -> tuple[Statement, ...]:
    """Include after the exact scoped-grant INSERT, before sealing the original attempt."""
    raw = proposal_json.encode("utf-8")
    if len(raw) > _MAX_PROPOSAL:
        message = "physical proposal exceeds its durable bound"
        raise ValueError(message)
    value = json.loads(raw)
    if (
        not isinstance(value, dict)
        or set(value) != set(PROPOSAL_FIELDS)
        or canonical_bytes(value) != raw
    ):
        message = "physical proposal requires its exact canonical closed document"
        raise ValueError(message)
    s, budget = request.sample, request.budget
    return (
        Statement(
            "INSERT INTO job_capacity_allocations(attempt_id,proposal_json,proposal_sha256,"
            "plan_digest,"
            "revision,remaining,"
            "transfers,hashes,workflows_cap,transfers_cap,hashes_cap,sample_revision,"
            "free_bytes,floor_bytes,released) SELECT ?,?,?,?,1,?,?,?,?,?,?,?,?,?,0 WHERE EXISTS("
            "SELECT 1 FROM job_scoped_grants WHERE attempt_id=?)",
            (
                attempt_id,
                proposal_json,
                hashlib.sha256(raw).hexdigest(),
                request.plan_digest,
                request.remaining_bytes,
                request.transfers,
                request.hashes,
                budget.workflows,
                budget.transfers,
                budget.hashes,
                s.revision,
                s.free_bytes,
                s.reserve_bytes,
                attempt_id,
            ),
        ),
    )


_SCOPE = """attempt_id=? AND EXISTS(SELECT 1 FROM job_scoped_grants g JOIN controller c
    ON c.singleton=1 WHERE g.attempt_id=job_capacity_allocations.attempt_id
    AND g.job_id=? AND g.execution_id=? AND g.epoch=? AND g.worker_incarnation_id=?
    AND c.controller_id=? AND c.archive_id=? AND (g.target_id,g.archive_id,
    g.spec_version,g.snapshot_digest)=(?,?,?,?) AND (? IS NULL OR ? IS g.item_ordinal))"""
_LIVE = """EXISTS(SELECT 1 FROM active_scoped_job_grants g JOIN job_attempts a USING(attempt_id)
    WHERE g.attempt_id=job_capacity_allocations.attempt_id AND a.state IN ('claimed','running'))"""


def _scope(scope: TargetAttemptScope) -> tuple[SQLValue, ...]:
    return (
        scope.attempt_id,
        scope.job_id,
        scope.execution_id,
        scope.epoch,
        scope.worker_incarnation_id,
        scope.controller_id,
        scope.archive_id,
        scope.target.target_id,
        scope.target.archive_id,
        scope.target.spec_version,
        scope.target.snapshot_digest,
        scope.item_ordinal,
        scope.item_ordinal,
    )


def resize_units(
    scope: TargetAttemptScope,
    *,
    expected_revision: int,
    sample: CapacitySample,
    remaining_bytes: int,
) -> tuple[Statement, ...]:
    _bounded(expected_revision, 1, _MAX_INT - 1)
    _bounded(remaining_bytes, 0, MAX_OBLIGATION)
    values = (sample.revision, sample.free_bytes, sample.reserve_bytes, remaining_bytes)
    return (
        Statement(
            "UPDATE job_capacity_allocations SET sample_revision=?,free_bytes=?,floor_bytes=?,"
            f"remaining=?,revision=revision+1 WHERE {_SCOPE} AND revision=? "
            f"AND released=0 AND {_LIVE}",
            (*values, *_scope(scope), expected_revision),
        ),
        Statement(
            f"SELECT revision FROM job_capacity_allocations WHERE {_SCOPE} AND {_LIVE} "
            "AND released=0 AND revision=? AND (sample_revision,free_bytes,floor_bytes,remaining)"
            "=(?,?,?,?)",
            (*_scope(scope), expected_revision + 1, *values),
            require_rows=True,
            conflict_if_empty=True,
        ),
    )


def retirement_units(  # noqa: PLR0913 - original effect and recovery identities
    scope: TargetAttemptScope,
    *,
    expected_revision: int,
    plan_digest: str,
    effect_stop_digest: str,
    recovery_id: str,
    controller_incarnation_id: str,
) -> tuple[Statement, ...]:
    """Require the protected reconciler to prove every original effect stopped."""
    _bounded(expected_revision, 1, _MAX_INT - 1)
    return (
        Statement(
            "INSERT INTO job_capacity_retirements SELECT attempt_id,plan_digest,?,? "
            f"FROM job_capacity_allocations WHERE {_SCOPE} AND revision=? AND released=0 "
            "AND plan_digest=? AND EXISTS(SELECT 1 FROM execution_control WHERE singleton=1 "
            "AND current_incarnation_id=?)",
            (
                recovery_id,
                effect_stop_digest,
                *_scope(scope),
                expected_revision,
                plan_digest,
                controller_incarnation_id,
            ),
        ),
        Statement(
            "SELECT revision FROM job_capacity_allocations WHERE " + _SCOPE + " AND released=1 "
            "AND revision=? AND EXISTS(SELECT 1 FROM job_capacity_retirements r "
            "JOIN job_recovery_records k USING(recovery_id) JOIN execution_control c "
            "ON c.current_incarnation_id=k.controller_incarnation_id "
            "WHERE r.attempt_id=job_capacity_allocations.attempt_id AND r.plan_digest=? "
            "AND r.effect_stop_digest=? AND r.recovery_id=? AND k.controller_incarnation_id=?)",
            (
                *_scope(scope),
                expected_revision + 1,
                plan_digest,
                effect_stop_digest,
                recovery_id,
                controller_incarnation_id,
            ),
            require_rows=True,
            conflict_if_empty=True,
        ),
    )


def release_units(scope: TargetAttemptScope, *, expected_revision: int) -> tuple[Statement, ...]:
    """Re-read the immutable retirement receipt without conveying any new effect authority."""
    _bounded(expected_revision, 1, _MAX_INT - 1)
    return (
        Statement(
            f"SELECT revision FROM job_capacity_allocations WHERE {_SCOPE} "
            "AND released=1 AND remaining=0 AND revision=?",
            (*_scope(scope), expected_revision + 1),
            require_rows=True,
            conflict_if_empty=True,
        ),
    )


def fair_candidates_sql(base_sql: str) -> str:
    """Wrap the trusted eligible-job SELECT; the outer query binds the caller's page limit."""
    return f"""WITH eligible AS ({base_sql}), ordered AS (
        SELECT j.job_id,j.job_number,c.target_id,c.repository_type,c.repository_id,
        CASE j.command WHEN 'verify' THEN 'verifier' ELSE 'writer' END role,
        row_number() OVER(PARTITION BY c.target_id,c.repository_type,c.repository_id
            ORDER BY coalesce(v.turn,0),j.job_number) AS rank
        FROM eligible e JOIN jobs j ON j.job_id=e.job_id JOIN scoped_job_candidates c
            ON c.job_id=j.job_id LEFT JOIN job_fair_visits v ON v.job_id=j.job_id
            WHERE j.state IN ('queued','needs_attention') AND j.admission_sealed=1
            AND j.cancellation_requested=0 AND j.history_expired=0 AND
            (NOT EXISTS(SELECT 1 FROM job_attempts a WHERE a.job_id=j.job_id)
            OR EXISTS(SELECT 1 FROM job_attempts a WHERE a.job_id=j.job_id AND a.state='stopped'
                AND a.attempt_number<3 AND a.attempt_number=(SELECT max(attempt_number)
                FROM job_attempts WHERE job_id=j.job_id) AND (EXISTS(SELECT 1 FROM
                job_joined_retries jr WHERE jr.attempt_id=a.attempt_id) OR EXISTS(SELECT 1 FROM
                job_recovery_records r WHERE r.attempt_id=a.attempt_id
                    AND r.disposition='retry_ready')))))
        ,targets AS (
        SELECT j.job_id,j.job_number,j.target_id,coalesce(f.turn,0) AS target_turn,
            row_number() OVER(PARTITION BY j.target_id ORDER BY rank,
                coalesce((j.repository_type,j.repository_id)
                    <=(f.repository_type,f.repository_id),0),
                j.repository_type,j.repository_id,j.job_number) AS target_rank
            FROM ordered j LEFT JOIN job_fair_cursors f ON f.role=j.role
                AND f.target_id=j.target_id)
        SELECT job_id FROM targets ORDER BY target_rank,target_turn,target_id,job_number LIMIT ?"""


def fair_visit_units(
    job_id: str,
    reason: str | None,
    *,
    request: CapacityRequest | None = None,
    keep_wait: bool = False,
) -> tuple[Statement, ...]:
    """Move past an inspected candidate even when every job on this page was blocked."""
    units = [
        Statement("UPDATE capacity_clock SET turn=turn+1 WHERE singleton=1"),
        Statement(
            "INSERT INTO job_fair_visits SELECT ?,turn,1 FROM capacity_clock WHERE singleton=1 "
            "ON CONFLICT(job_id) DO UPDATE SET turn=excluded.turn,visited=1",
            (job_id,),
        ),
        Statement(
            "INSERT INTO job_fair_cursors SELECT CASE j.command WHEN 'verify' THEN 'verifier' "
            "ELSE 'writer' END,c.target_id,c.repository_type,c.repository_id,"
            "(SELECT turn FROM capacity_clock) FROM jobs j JOIN "
            "scoped_job_candidates c USING(job_id) WHERE j.job_id=? "
            "ON CONFLICT(role,target_id) DO UPDATE "
            "SET turn=excluded.turn,repository_type=excluded.repository_type,"
            "repository_id=excluded.repository_id",
            (job_id,),
        ),
    ]
    if keep_wait and reason is None:
        return tuple(units)
    if reason is None:
        units.append(Statement("DELETE FROM job_capacity_waits WHERE job_id=?", (job_id,)))
    else:
        # Reserve bypass protection only for a demand which fit the most recent
        # live sample in isolation. An impossible sized request cannot stall this pool.
        solo = (
            request.remaining_bytes
            if request is not None
            and request.remaining_bytes <= request.sample.free_bytes - request.sample.reserve_bytes
            else None
        )
        needed = solo if reason == "capacity_wait" else None
        # Neither a stale sample nor a full planning cohort can disprove an
        # earlier feasible demand. A fresh resource-only refusal can compare it.
        no_sample = reason == "capacity_changed" or (reason == "resource_wait" and request is None)
        comparable = solo if reason == "resource_wait" else None
        units.append(
            Statement(
                "INSERT INTO job_capacity_waits(job_id,reason,needed) VALUES(?,?,?) "
                "ON CONFLICT(job_id) DO UPDATE SET reason=excluded.reason,needed=excluded.needed,"
                "bypasses=0 WHERE (reason IS NOT excluded.reason OR needed IS NOT excluded.needed) "
                "AND NOT (reason='capacity_wait' AND needed IS NOT NULL AND (? OR needed IS ?))",
                (job_id, reason, needed, int(no_sample), comparable),
            )
        )
    return tuple(units)


def fair_visit(
    index: ReadIndex,
    job_id: str,
    reason: str | None,
    *,
    request: CapacityRequest | None = None,
    keep_wait: bool = False,
) -> None:
    index.submit(fair_visit_units(job_id, reason, request=request, keep_wait=keep_wait)).result()


def confirm_pin_units(
    scope: TargetAttemptScope, plan_digest: str, phase: str, challenge: str
) -> tuple[Statement, ...]:
    """Bind the first original peer confirmation per phase; exact replays only read."""
    if (
        phase not in {"transfer", "hash", "verify"}
        or re.fullmatch("[0-9a-f]{64}", plan_digest) is None
        or re.fullmatch("[0-9a-f]{32}", challenge) is None
    ):
        message = "invalid physical plan or phase confirmation"
        raise ValueError(message)
    active = (
        f"SELECT attempt_id FROM job_capacity_allocations WHERE {_SCOPE} AND {_LIVE} "
        "AND released=0 AND plan_digest=?"
    )
    guard = (*_scope(scope), plan_digest)
    return (
        Statement(
            "INSERT INTO job_capacity_pins SELECT attempt_id,?,? FROM ("
            + active
            + ") a WHERE NOT EXISTS(SELECT 1 FROM job_capacity_pins p "
            "WHERE p.attempt_id=a.attempt_id AND p.phase=?)",
            (phase, challenge, *guard, phase),
        ),
        Statement(
            "SELECT challenge FROM job_capacity_pins WHERE phase=? AND challenge=? "
            "AND attempt_id IN (" + active + ")",
            (phase, challenge, *guard),
            require_rows=True,
            conflict_if_empty=True,
        ),
    )


def _leaf_guard() -> str:
    return (
        f"SELECT attempt_id FROM job_capacity_allocations WHERE {_SCOPE} AND {_LIVE} "
        "AND released=0 AND plan_digest=?"
    )


def arm_leaf_units(  # noqa: PLR0913, PLR0917 - original parent and child lifetime
    scope: TargetAttemptScope,
    plan_digest: str,
    phase: str,
    challenge: str,
    parent_json: str,
    child_json: str,
) -> tuple[Statement, ...]:
    for raw in (parent_json, child_json):
        if (
            len(raw) > _MAX_WORKER_IDENTITY
            or canonical_bytes(WorkerIdentity.model_validate_json(raw)).decode() != raw
        ):
            message = "effect leaf requires bounded canonical worker identities"
            raise ValueError(message)
    active = _leaf_guard()
    guard = (*_scope(scope), plan_digest)
    return (
        Statement(
            "INSERT INTO job_capacity_leaves SELECT attempt_id,?,?,?,?,'armed',NULL FROM ("
            + active
            + ") a WHERE NOT EXISTS(SELECT 1 FROM job_capacity_leaves p "
            "WHERE p.attempt_id=a.attempt_id AND p.phase=?)",
            (phase, challenge, parent_json, child_json, *guard, phase),
        ),
        Statement(
            "SELECT challenge FROM job_capacity_leaves WHERE attempt_id IN (" + active + ") "
            "AND (phase,challenge,parent_json,child_json)=(?,?,?,?) AND state='armed'",
            (*guard, phase, challenge, parent_json, child_json),
            require_rows=True,
            conflict_if_empty=True,
        ),
    )


def _leaf_step(
    scope: TargetAttemptScope,
    plan_digest: str,
    phase: str,
    challenge: str,
    receipt_digest: str | None,
) -> tuple[Statement, ...]:
    active = _leaf_guard()
    guard = (*_scope(scope), plan_digest, phase, challenge)
    old, new = ("armed", "confirmed") if receipt_digest is None else ("confirmed", "joined")
    return (
        Statement(
            "UPDATE job_capacity_leaves SET state=?,receipt_digest=? WHERE attempt_id IN ("
            + active
            + ") AND phase=? AND challenge=? AND state=?",
            (new, receipt_digest, *guard, old),
        ),
        Statement(
            "SELECT coalesce(receipt_digest,challenge) FROM job_capacity_leaves "
            "WHERE attempt_id IN (" + active + ") AND phase=? AND challenge=? AND state=? "
            "AND receipt_digest IS ?",
            (*guard, new, receipt_digest),
            require_rows=True,
            conflict_if_empty=True,
        ),
    )


def confirm_leaf_units(
    scope: TargetAttemptScope, plan_digest: str, phase: str, challenge: str
) -> tuple[Statement, ...]:
    return _leaf_step(scope, plan_digest, phase, challenge, None)


def join_leaf_units(
    scope: TargetAttemptScope, plan_digest: str, phase: str, challenge: str, receipt_digest: str
) -> tuple[Statement, ...]:
    if re.fullmatch("[0-9a-f]{64}", receipt_digest) is None:
        message = "invalid effect leaf retirement digest"
        raise ValueError(message)
    return _leaf_step(scope, plan_digest, phase, challenge, receipt_digest)


def read_prepared(index: ReadIndex, attempt_id: str) -> tuple[str, str] | None:
    with index.snapshot() as view:
        rows = view.query(
            "SELECT receipt_digest,receipt_json FROM job_capacity_prepared WHERE attempt_id=?",
            (attempt_id,),
        )
    return (rows[0][0], rows[0][1]) if rows else None


def prepared_units(
    scope: TargetAttemptScope, plan_digest: str, receipt_digest: str, receipt_json: str
) -> tuple[Statement, ...]:
    """Retain the original joined result without releasing any slot or authorizing publication."""
    from hfcache.job_effect_protocol import EffectPreparationReceipt  # noqa: PLC0415

    raw = receipt_json.encode("utf-8")
    if len(raw) > _MAX_PROPOSAL or hashlib.sha256(raw).hexdigest() != receipt_digest:
        message = "original preparation receipt exceeds its bound or digest"
        raise ValueError(message)
    receipt = EffectPreparationReceipt.model_validate_json(raw)
    if (
        canonical_bytes(receipt) != raw
        or receipt.scope != scope
        or receipt.plan_digest != plan_digest
    ):
        message = "preparation receipt differs from the original attempt"
        raise ValueError(message)
    guard = (*_scope(scope), plan_digest)
    active = _leaf_guard()
    return (
        Statement(
            "INSERT INTO job_capacity_prepared SELECT attempt_id,?,? FROM (" + active + ") a "
            "WHERE NOT EXISTS(SELECT 1 FROM job_capacity_prepared p "
            "WHERE p.attempt_id=a.attempt_id)",
            (receipt_digest, receipt_json, *guard),
        ),
        Statement(
            "SELECT receipt_digest FROM job_capacity_prepared WHERE attempt_id IN ("
            + active
            + ") AND receipt_digest=? AND receipt_json=?",
            (*guard, receipt_digest, receipt_json),
            require_rows=True,
            conflict_if_empty=True,
        ),
    )
