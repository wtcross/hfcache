"""Schema 21 selected-writer physical obligations and bounded scheduler state (ADR184)."""

# All SQL substitutions are fixed migration fragments, never job or worker inputs.
# ruff: noqa: S608

import hashlib
import json
import re
from typing import TYPE_CHECKING

from hfcache.job_attempt_schema import _no_replacement
from hfcache.job_schema import _retain
from hfcache.storage_sql import CAPACITY_SCHEMA_VERSION, PUBLICATION_CAPACITY_VERSION

if TYPE_CHECKING:
    import sqlite3

CAPACITY_ROW_BYTES = 24576
CONTROL_ROW_BYTES = 1024
FAIR_JOB_BYTES = 1024
MAX_SLOTS = 64
# Prevent integer overflow even at the maximum aggregate workflow count.
MAX_OBLIGATION = (2**63 - 1) // MAX_SLOTS
CAPACITY_USAGE_SQL = (
    f"({CONTROL_ROW_BYTES}*3+(SELECT COUNT(*)*{CONTROL_ROW_BYTES} FROM job_capacity_controls)"
    f"+(SELECT COUNT(*)*{CAPACITY_ROW_BYTES} FROM job_capacity_allocations)"
    f"+(SELECT COUNT(*)*{FAIR_JOB_BYTES} FROM jobs))"
)
_BYPASSES = 4
_DOMAIN = """CASE WHEN snapshot_json->>'$.snapshot.capacity_domain'
    NOT IN ('unknown','original-unknown') THEN snapshot_json->>'$.snapshot.capacity_domain' END"""
_SETTLED = """CREATE VIEW capacity_settled_attempts AS
    SELECT a.attempt_id FROM job_attempts a WHERE
    (a.state IN ('succeeded','failed') AND EXISTS(SELECT 1 FROM job_operation_stops s
        WHERE s.attempt_id=a.attempt_id))
    OR (a.state='stopped' AND (EXISTS(SELECT 1 FROM job_joined_retries s
        WHERE s.attempt_id=a.attempt_id) OR EXISTS(SELECT 1 FROM job_recovery_records r
        WHERE r.attempt_id=a.attempt_id)))"""


# Each checked addition of active obligations has at most 64 bounded operands.
# Subtract the floor and other liabilities before comparing to the proposed bytes.
def capacity_decision(candidate: str) -> str:
    return f"""WITH candidate(job_id,attempt_id,observed,free,floor,remaining,transfers,hashes,
        workflows_cap,transfers_cap,hashes_cap) AS ({candidate}),
    demand AS (SELECT c.*,s.domain,s.target_id FROM candidate c
        JOIN job_capacity_domains s USING(job_id)),
    peers AS (SELECT p.*,s.domain,s.target_id,h.usable FROM job_capacity_allocations p
        JOIN job_capacity_limits h USING(attempt_id)
        JOIN job_scoped_grants g USING(attempt_id) JOIN job_capacity_domains s USING(job_id)
        WHERE p.released=0 AND p.attempt_id IS NOT (SELECT attempt_id FROM demand)),
    shared AS (SELECT p.* FROM peers p,demand d WHERE
        p.target_id=d.target_id OR p.domain=d.domain OR p.domain IS NULL OR d.domain IS NULL)
    SELECT CASE
        WHEN d.observed<>(SELECT revision FROM capacity_clock) THEN 'capacity_changed'
        WHEN EXISTS(SELECT 1 FROM job_attempts a
            WHERE a.claim_sealed=1 AND a.attempt_id IS NOT d.attempt_id
            AND NOT EXISTS(SELECT 1 FROM job_capacity_allocations p WHERE p.attempt_id=a.attempt_id)
            AND NOT (a.state='stopped' AND EXISTS(SELECT 1 FROM job_capacity_controls v
                WHERE v.attempt_id=a.attempt_id))
            AND NOT EXISTS(SELECT 1 FROM capacity_settled_attempts z
                WHERE z.attempt_id=a.attempt_id)) THEN 'capacity_unknown'
        WHEN EXISTS(SELECT 1 FROM shared p JOIN job_attempts a USING(attempt_id)
            WHERE a.state NOT IN ('claimed','running') OR NOT EXISTS(SELECT 1
                FROM active_scoped_job_grants g WHERE g.attempt_id=p.attempt_id))
            THEN 'capacity_unknown'
        WHEN EXISTS(SELECT 1 FROM shared p WHERE p.domain IS NULL OR d.domain IS NULL
            OR (p.target_id=d.target_id AND p.domain IS NOT d.domain)) THEN 'capacity_unknown'
        WHEN (SELECT count(*) FROM peers)>=min(d.workflows_cap,
                coalesce((SELECT min(workflows_cap) FROM peers),d.workflows_cap)) OR
            (SELECT coalesce(sum(transfers),0) FROM peers)>min(d.transfers_cap,
                coalesce((SELECT min(transfers_cap) FROM peers),d.transfers_cap))-d.transfers OR
            (SELECT coalesce(sum(hashes),0) FROM peers)>min(d.hashes_cap,
                coalesce((SELECT min(hashes_cap) FROM peers),d.hashes_cap))-d.hashes
            THEN 'resource_wait'
        WHEN min(d.free,coalesce((SELECT min(usable+floor_bytes) FROM shared),d.free))
            -max(d.floor,coalesce((SELECT max(floor_bytes) FROM shared),d.floor))
            -d.remaining < (SELECT coalesce(sum(remaining),0) FROM shared)
            THEN 'capacity_wait'
        WHEN d.attempt_id IS NULL AND EXISTS(SELECT 1 FROM job_capacity_waits w
            JOIN jobs older USING(job_id) JOIN job_capacity_domains s USING(job_id)
            WHERE w.bypasses>={_BYPASSES} AND w.needed<=d.free-d.floor
            AND w.reason='capacity_wait' AND older.state IN ('queued','needs_attention')
            AND older.cancellation_requested=0 AND older.history_expired=0
            AND (s.domain=d.domain OR s.domain IS NULL OR d.domain IS NULL)
            AND older.job_number<(SELECT job_number FROM jobs WHERE job_id=d.job_id))
            THEN 'capacity_wait'
        END FROM demand d"""


_NEW_REQUEST = """SELECT g.job_id,NULL,NEW.sample_revision,NEW.free_bytes,NEW.floor_bytes,
    NEW.remaining,NEW.transfers,NEW.hashes,NEW.workflows_cap,
    NEW.transfers_cap,NEW.hashes_cap
    FROM job_scoped_grants g WHERE g.attempt_id=NEW.attempt_id"""
_RESIZE_REQUEST = _NEW_REQUEST.replace("g.job_id,NULL", "g.job_id,NEW.attempt_id")
_ADMISSION = capacity_decision(_NEW_REQUEST)
_RESIZE = capacity_decision(_RESIZE_REQUEST)
_BUMP = "UPDATE capacity_clock SET revision=revision+1 WHERE singleton=1;"
_SAFE_RELEASE = """EXISTS(SELECT 1 FROM job_capacity_retirements a
    WHERE a.attempt_id=NEW.attempt_id)"""
_IDENTITY = """(NEW.attempt_id,NEW.plan_digest,NEW.transfers,NEW.hashes,NEW.workflows_cap,
    NEW.transfers_cap,
    NEW.hashes_cap) IS NOT (OLD.attempt_id,OLD.plan_digest,OLD.transfers,OLD.hashes,
    OLD.workflows_cap,
    OLD.transfers_cap,OLD.hashes_cap)"""

PROPOSAL_FIELDS = (
    "phase",
    "intent_digest",
    "plan_digest",
    "commit_sha",
    "transaction_id",
    "publication_id",
    "manifest_sha256",
    "workspace_bytes",
    "download_bytes",
    "staging_bytes",
    "margin_bytes",
    "reserve_bytes",
    "total_bytes",
    "allocation_unit",
    "root_device",
    "root_inode",
    "free_bytes",
    "file_slots",
    "hash_slots",
    "capacity_revision",
)
_PREPARATION_KEYS = frozenset(PROPOSAL_FIELDS)
_PUBLICATION_KEYS = _PREPARATION_KEYS | {"publication_enrollment"}
_PROPOSAL_KEYS = ",".join(f"'{key}'" for key in PROPOSAL_FIELDS)
_PLAN_FIELDS = """(NEW.proposal_json,NEW.proposal_sha256) IS NOT
    (OLD.proposal_json,OLD.proposal_sha256)"""
_LEAF_LIVE = """EXISTS(SELECT 1 FROM active_scoped_job_grants g
    JOIN job_attempts a USING(attempt_id)
    JOIN job_capacity_allocations p USING(attempt_id) JOIN job_capacity_pins pin USING(attempt_id)
    WHERE a.attempt_id=NEW.attempt_id AND a.state IN ('claimed','running') AND p.released=0
        AND pin.phase=CASE NEW.phase WHEN 'hash' THEN 'transfer' ELSE NEW.phase END
        AND (NEW.phase<>'hash' OR EXISTS(SELECT 1 FROM job_capacity_leaves prior
            WHERE prior.attempt_id=NEW.attempt_id AND prior.phase='transfer'
                AND prior.state='joined')))"""


def _proposal_trigger(*, publication: bool) -> str:
    count = str(len(PROPOSAL_FIELDS))
    keys = _PROPOSAL_KEYS
    guard = ""
    if publication:
        path = "'$.publication_enrollment'"
        kind = f"json_type(NEW.proposal_json,{path})"
        digest = f"(NEW.proposal_json->>{path})"
        # A present member increases both expected counts, including explicit JSON null.
        count += f"+({kind} IS NOT NULL)"
        keys += ",'publication_enrollment'"
        guard = f"""
        OR ({kind} IS NOT NULL AND NOT (
            (NEW.proposal_json->>'$.phase') IS 'transfer' AND {kind} IS 'text'
            AND length({digest})=64 AND length(CAST({digest} AS BLOB))=64
            AND {digest} NOT GLOB '*[^0-9a-f]*'))"""
    return f"""CREATE TRIGGER capacity_proposal BEFORE INSERT ON job_capacity_allocations
        WHEN (SELECT count(DISTINCT key) FROM json_each(NEW.proposal_json))<>{count}
        OR (SELECT count(*) FROM json_each(NEW.proposal_json))<>{count}
        OR EXISTS(SELECT 1 FROM json_each(NEW.proposal_json) WHERE key NOT IN ({keys})){guard}
        OR NOT EXISTS(SELECT 1 FROM job_attempts a JOIN job_specifications i USING(job_id)
            WHERE a.attempt_id=NEW.attempt_id
            AND a.specification_digest=NEW.proposal_json->>'$.intent_digest'
            AND NEW.plan_digest=NEW.proposal_json->>'$.plan_digest'
            AND NEW.sample_revision=NEW.proposal_json->>'$.capacity_revision'
            AND NEW.free_bytes=NEW.proposal_json->>'$.free_bytes'
            AND NEW.floor_bytes=NEW.proposal_json->>'$.reserve_bytes'
            AND NEW.transfers=NEW.proposal_json->>'$.file_slots'
            AND NEW.hashes=NEW.proposal_json->>'$.hash_slots'
            AND NEW.remaining=(NEW.proposal_json->>'$.workspace_bytes')+
                (NEW.proposal_json->>'$.download_bytes')+(NEW.proposal_json->>'$.staging_bytes')+
                (NEW.proposal_json->>'$.margin_bytes')
            AND ((a.command='sync' AND NEW.proposal_json->>'$.phase'='transfer'
                AND length(NEW.proposal_json->>'$.transaction_id')=32)
            OR (a.command='verify' AND NEW.proposal_json->>'$.phase'='verify' AND NEW.transfers=0
                AND NEW.proposal_json->>'$.transaction_id' IS NULL
                AND i.specification->>'$.request.publication_id'=
                    NEW.proposal_json->>'$.publication_id'
                AND substr(i.specification->>'$.request.revision',-40)=
                    NEW.proposal_json->>'$.commit_sha'
                AND length(NEW.proposal_json->>'$.manifest_sha256')=64)))
        BEGIN SELECT RAISE(ABORT,'effect proposal differs from frozen intent'); END"""


_PREPARATION_PROPOSAL = _proposal_trigger(publication=False)
_PUBLICATION_PROPOSAL = _proposal_trigger(publication=True)
PUBLICATION_CAPACITY_SCHEMA = ("DROP TRIGGER capacity_proposal", _PUBLICATION_PROPOSAL)


def valid_proposal_fields(value: object, *, publication: bool) -> bool:
    if not isinstance(value, dict):
        return False
    if "publication_enrollment" not in value:
        return value.keys() == _PREPARATION_KEYS
    enrollment = value["publication_enrollment"]
    return (
        publication
        and value.keys() == _PUBLICATION_KEYS
        and value["phase"] == "transfer"
        and isinstance(enrollment, str)
        and re.fullmatch(r"[0-9a-f]{64}", enrollment) is not None
    )


CAPACITY_SCHEMA = (
    """CREATE TABLE capacity_clock(singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        revision INTEGER NOT NULL CHECK(revision>=0),
        turn INTEGER NOT NULL CHECK(turn>=0)) STRICT""",
    "INSERT INTO capacity_clock VALUES(1,0,0)",
    _no_replacement("capacity_clock", "singleton=NEW.singleton"),
    *_retain("capacity_clock", updates=False),
    """CREATE TRIGGER capacity_clock_monotone BEFORE UPDATE ON capacity_clock
        WHEN NEW.singleton<>OLD.singleton OR NOT ((NEW.revision=OLD.revision+1
            AND NEW.turn=OLD.turn)
            OR (NEW.revision=OLD.revision AND NEW.turn=OLD.turn+1))
        BEGIN SELECT RAISE(ABORT,'capacity clock requires the next revision'); END""",
    f"""CREATE VIEW job_capacity_domains AS SELECT job_id,target_id,{_DOMAIN} AS domain
        FROM job_storage_scopes""",
    _SETTLED,
    f"""CREATE TABLE job_capacity_allocations(
        attempt_id TEXT PRIMARY KEY REFERENCES job_scoped_grants,
        proposal_json TEXT NOT NULL CHECK(length(CAST(proposal_json AS BLOB))<=4096 AND
            json_valid(proposal_json) AND json_type(proposal_json)='object'),
        proposal_sha256 TEXT NOT NULL CHECK(length(proposal_sha256)=64 AND
            length(CAST(proposal_sha256 AS BLOB))=64 AND proposal_sha256 NOT GLOB '*[^0-9a-f]*'),
        plan_digest TEXT NOT NULL CHECK(length(plan_digest)=64 AND
            length(CAST(plan_digest AS BLOB))=64 AND plan_digest NOT GLOB '*[^0-9a-f]*'),
        revision INTEGER NOT NULL CHECK(revision>=1),
        remaining INTEGER NOT NULL CHECK(remaining BETWEEN 0 AND {MAX_OBLIGATION}),
        transfers INTEGER NOT NULL CHECK(transfers BETWEEN 0 AND {MAX_SLOTS}),
        hashes INTEGER NOT NULL CHECK(hashes BETWEEN 0 AND {MAX_SLOTS}),
        workflows_cap INTEGER NOT NULL CHECK(workflows_cap BETWEEN 1 AND {MAX_SLOTS}),
        transfers_cap INTEGER NOT NULL CHECK(transfers_cap BETWEEN 1 AND {MAX_SLOTS}),
        hashes_cap INTEGER NOT NULL CHECK(hashes_cap BETWEEN 1 AND {MAX_SLOTS}),
        sample_revision INTEGER NOT NULL CHECK(sample_revision>=0),
        free_bytes INTEGER NOT NULL CHECK(free_bytes>=0),
        floor_bytes INTEGER NOT NULL CHECK(floor_bytes>=0),
        released INTEGER NOT NULL CHECK(released IN (0,1) AND (released=0 OR remaining=0))
        ) STRICT, WITHOUT ROWID""",
    "CREATE INDEX capacity_outstanding ON job_capacity_allocations(attempt_id) WHERE released=0",
    _no_replacement("job_capacity_allocations", "attempt_id=NEW.attempt_id"),
    *_retain("job_capacity_allocations", updates=False),
    """CREATE TABLE job_capacity_pins(
        attempt_id TEXT NOT NULL REFERENCES job_capacity_allocations,
        phase TEXT NOT NULL CHECK(phase IN ('transfer','verify')),
        challenge TEXT NOT NULL UNIQUE CHECK(length(challenge)=32 AND
            length(CAST(challenge AS BLOB))=32 AND challenge NOT GLOB '*[^0-9a-f]*'),
        PRIMARY KEY(attempt_id,phase)) STRICT, WITHOUT ROWID""",
    _no_replacement(
        "job_capacity_pins",
        "(attempt_id,phase)=(NEW.attempt_id,NEW.phase) OR challenge=NEW.challenge",
    ),
    *_retain("job_capacity_pins"),
    """CREATE TRIGGER capacity_pin_authority BEFORE INSERT ON job_capacity_pins
        WHEN NOT EXISTS(SELECT 1 FROM job_capacity_allocations p
            JOIN active_scoped_job_grants g USING(attempt_id) JOIN job_attempts a USING(attempt_id)
            WHERE p.attempt_id=NEW.attempt_id AND p.released=0 AND a.state IN ('claimed','running')
            AND ((a.command='sync' AND ((NEW.phase='transfer' AND p.transfers>0)
                OR (NEW.phase='hash' AND p.hashes>0)))
                OR (a.command='verify' AND NEW.phase='verify' AND p.hashes>0)))
        BEGIN SELECT RAISE(ABORT,'phase pin lacks original active allocation'); END""",
    """CREATE TABLE job_capacity_leaves(
        attempt_id TEXT NOT NULL REFERENCES job_capacity_allocations,
        phase TEXT NOT NULL CHECK(phase IN ('transfer','hash','verify')),
        challenge TEXT NOT NULL UNIQUE CHECK(length(challenge)=32 AND
            length(CAST(challenge AS BLOB))=32 AND challenge NOT GLOB '*[^0-9a-f]*'),
        parent_json TEXT NOT NULL CHECK(length(CAST(parent_json AS BLOB))<=1024 AND
            json_valid(parent_json) AND json_type(parent_json)='object'),
        child_json TEXT NOT NULL CHECK(length(CAST(child_json AS BLOB))<=1024 AND
            json_valid(child_json) AND json_type(child_json)='object'),
        state TEXT NOT NULL CHECK(state IN ('armed','confirmed','joined')),
        receipt_digest TEXT CHECK(receipt_digest IS NULL OR (length(receipt_digest)=64 AND
            length(CAST(receipt_digest AS BLOB))=64 AND receipt_digest NOT GLOB '*[^0-9a-f]*')),
        PRIMARY KEY(attempt_id,phase),
        CHECK((state='joined')=(receipt_digest IS NOT NULL))) STRICT, WITHOUT ROWID""",
    """CREATE UNIQUE INDEX capacity_child_identity ON job_capacity_leaves(
        child_json->>'$.boot_id',child_json->>'$.pid',child_json->>'$.start_ticks')""",
    """CREATE UNIQUE INDEX capacity_child_incarnation ON job_capacity_leaves(
        child_json->>'$.instance_id')""",
    # Cover every alternate key before SQLite's conflict resolution can delete a row.
    _no_replacement(
        "job_capacity_leaves",
        "(attempt_id,phase)=(NEW.attempt_id,NEW.phase) OR challenge=NEW.challenge "
        "OR child_json->>'$.instance_id'=NEW.child_json->>'$.instance_id' OR "
        "(child_json->>'$.boot_id',child_json->>'$.pid',child_json->>'$.start_ticks')="
        "(NEW.child_json->>'$.boot_id',NEW.child_json->>'$.pid',NEW.child_json->>'$.start_ticks')",
    ),
    *_retain("job_capacity_leaves", updates=False),
    f"""CREATE TRIGGER capacity_leaf_arm BEFORE INSERT ON job_capacity_leaves
        WHEN NEW.state<>'armed' OR NOT {_LEAF_LIVE} OR NOT EXISTS(SELECT 1
            FROM job_scoped_grants g JOIN execution_incarnations w
            ON w.incarnation_id=g.worker_incarnation_id WHERE g.attempt_id=NEW.attempt_id
            AND (w.incarnation_id,w.boot_id,w.uid,w.pid,w.start_ticks,w.session_id,w.process_group)=
            (NEW.parent_json->>'$.instance_id',NEW.parent_json->>'$.boot_id',
             NEW.parent_json->>'$.uid',NEW.parent_json->>'$.pid',NEW.parent_json->>'$.start_ticks',
             NEW.parent_json->>'$.session_id',NEW.parent_json->>'$.process_group')
            AND NEW.child_json->>'$.boot_id'=w.boot_id AND NEW.child_json->>'$.uid'=w.uid
            AND NEW.child_json->>'$.pid'<>w.pid AND NEW.child_json->>'$.pid'>0
            AND NEW.child_json->>'$.start_ticks'>0
            AND NEW.child_json->>'$.instance_id'<>w.incarnation_id
            AND NEW.child_json->>'$.session_id'=NEW.child_json->>'$.pid'
            AND NEW.child_json->>'$.process_group'=NEW.child_json->>'$.pid')
        BEGIN SELECT RAISE(ABORT,'effect leaf requires original active parent'); END""",
    f"""CREATE TRIGGER capacity_leaf_transition BEFORE UPDATE ON job_capacity_leaves
        WHEN NOT {_LEAF_LIVE} OR
        (NEW.attempt_id,NEW.phase,NEW.challenge,NEW.parent_json,NEW.child_json) IS NOT
        (OLD.attempt_id,OLD.phase,OLD.challenge,OLD.parent_json,OLD.child_json)
        OR (OLD.state,NEW.state) NOT IN (('armed','confirmed'),('confirmed','joined'))
        BEGIN SELECT RAISE(ABORT,'effect leaf requires its exact original transition'); END""",
    """CREATE TABLE job_capacity_prepared(
        attempt_id TEXT PRIMARY KEY REFERENCES job_capacity_allocations,
        receipt_digest TEXT NOT NULL CHECK(length(receipt_digest)=64 AND
            length(CAST(receipt_digest AS BLOB))=64 AND receipt_digest NOT GLOB '*[^0-9a-f]*'),
        receipt_json TEXT NOT NULL CHECK(length(CAST(receipt_json AS BLOB))<=4096 AND
            json_valid(receipt_json) AND json_type(receipt_json)='object'))
        STRICT, WITHOUT ROWID""",
    _no_replacement("job_capacity_prepared", "attempt_id=NEW.attempt_id"),
    *_retain("job_capacity_prepared"),
    """CREATE TRIGGER capacity_prepared_scope BEFORE INSERT ON job_capacity_prepared
        WHEN NOT EXISTS(SELECT 1 FROM job_capacity_allocations p JOIN active_scoped_job_grants g
            USING(attempt_id) JOIN job_attempts a USING(attempt_id)
            WHERE p.attempt_id=NEW.attempt_id
            AND p.released=0 AND a.state IN ('claimed','running')
            AND NEW.receipt_json->>'$.intent_digest'=a.specification_digest
            AND NEW.receipt_json->>'$.plan_digest'=p.plan_digest
            AND NEW.receipt_json->>'$.phase'=p.proposal_json->>'$.phase'
            AND NEW.receipt_json->>'$.publication_id' IS p.proposal_json->>'$.publication_id'
            AND NEW.receipt_json->>'$.transaction_id' IS p.proposal_json->>'$.transaction_id'
            AND NEW.receipt_json->>'$.scope.job_id'=a.job_id
            AND NEW.receipt_json->>'$.scope.attempt_id'=a.attempt_id
            AND NEW.receipt_json->>'$.scope.execution_id'=a.execution_id
            AND NEW.receipt_json->>'$.scope.epoch'=a.epoch
            AND NEW.receipt_json->>'$.scope.worker_incarnation_id'=a.worker_incarnation_id
            AND NEW.receipt_json->>'$.scope.target.target_id'=g.target_id
            AND NEW.receipt_json->>'$.scope.target.archive_id'=g.archive_id
            AND NEW.receipt_json->>'$.scope.target.snapshot_digest'=g.snapshot_digest
            AND NEW.receipt_json->>'$.scope.target.spec_version'=g.spec_version
            AND json_array_length(NEW.receipt_json,'$.joins')=CASE a.command
                WHEN 'sync' THEN 2 ELSE 1 END
            AND NEW.receipt_json->>'$.joins[0]'=(SELECT receipt_digest FROM job_capacity_leaves l
                WHERE l.attempt_id=a.attempt_id AND l.phase=p.proposal_json->>'$.phase'
                AND l.state='joined')
            AND (a.command='verify' OR NEW.receipt_json->>'$.joins[1]'=(SELECT receipt_digest
                FROM job_capacity_leaves l WHERE l.attempt_id=a.attempt_id AND l.phase='hash'
                AND l.state='joined')))
        BEGIN SELECT RAISE(ABORT,'prepared receipt requires its original joined leaves'); END""",
    """CREATE TABLE job_capacity_limits(
        attempt_id TEXT PRIMARY KEY REFERENCES job_capacity_allocations,
        revision INTEGER NOT NULL CHECK(revision>=1),
        usable INTEGER NOT NULL CHECK(usable>=0)) STRICT, WITHOUT ROWID""",
    _no_replacement("job_capacity_limits", "attempt_id=NEW.attempt_id"),
    *_retain("job_capacity_limits", updates=False),
    """CREATE TRIGGER capacity_limit_update BEFORE UPDATE ON job_capacity_limits
        WHEN NEW.attempt_id<>OLD.attempt_id OR NOT ((NEW.revision=OLD.revision
            AND NEW.usable<=OLD.usable) OR (NEW.revision=OLD.revision+1 AND EXISTS(
            SELECT 1 FROM job_capacity_allocations p WHERE p.attempt_id=NEW.attempt_id
            AND NEW.revision=p.revision AND NEW.usable=CASE WHEN p.released=1 THEN 0
            ELSE p.free_bytes-p.floor_bytes END)))
        BEGIN SELECT RAISE(ABORT,'capacity ceiling requires fresh original measurement'); END""",
    """CREATE TABLE job_capacity_controls(attempt_id TEXT PRIMARY KEY REFERENCES job_scoped_grants)
        STRICT, WITHOUT ROWID""",
    _no_replacement("job_capacity_controls", "attempt_id=NEW.attempt_id"),
    *_retain("job_capacity_controls"),
    """CREATE TRIGGER capacity_control_insert BEFORE INSERT ON job_capacity_controls
        WHEN NOT EXISTS(SELECT 1 FROM job_scoped_grants g JOIN job_attempts a USING(attempt_id)
            WHERE g.attempt_id=NEW.attempt_id AND a.claim_sealed=0)
        OR EXISTS(SELECT 1 FROM job_capacity_allocations WHERE released=0)
        BEGIN SELECT RAISE(ABORT,'control-only preparation conflicts with physical allocation');
        END""",
    """CREATE TABLE job_fair_cursors(role TEXT NOT NULL CHECK(role IN ('writer','verifier')),
        target_id TEXT NOT NULL,repository_type TEXT NOT NULL,repository_id TEXT NOT NULL,
        turn INTEGER NOT NULL CHECK(turn>0), PRIMARY KEY(role,target_id))
        STRICT, WITHOUT ROWID""",
    """CREATE TABLE job_capacity_waits(job_id TEXT PRIMARY KEY REFERENCES jobs(job_id),
        reason TEXT NOT NULL CHECK(length(reason) BETWEEN 1 AND 48),
        needed INTEGER CHECK(needed>=0),bypasses INTEGER NOT NULL DEFAULT 0
        CHECK(bypasses BETWEEN 0 AND 4)) STRICT, WITHOUT ROWID""",
    """CREATE TABLE job_fair_visits(job_id TEXT PRIMARY KEY REFERENCES jobs(job_id),
        turn INTEGER NOT NULL UNIQUE CHECK(turn>0),visited INTEGER NOT NULL
        CHECK(visited IN (0,1))) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER capacity_enqueue AFTER INSERT ON jobs BEGIN
        UPDATE capacity_clock SET turn=turn+1 WHERE singleton=1;
        INSERT INTO job_fair_visits SELECT NEW.job_id,turn,0 FROM capacity_clock; END""",
    f"""CREATE TRIGGER capacity_admit BEFORE INSERT ON job_capacity_allocations
        WHEN NEW.released<>0 OR NEW.revision<>1 OR EXISTS(SELECT 1 FROM job_capacity_controls
            WHERE attempt_id=NEW.attempt_id) OR NOT EXISTS(SELECT 1 FROM job_scoped_grants g
            JOIN job_attempts a USING(attempt_id) WHERE g.attempt_id=NEW.attempt_id
            AND a.claim_sealed=0 AND a.state='claimed'
            AND (a.command<>'sync' OR (NEW.transfers>0 AND NEW.hashes>0))
            AND (a.command<>'verify' OR NEW.hashes>0)) OR ({_ADMISSION}) IS NOT NULL
        BEGIN SELECT RAISE(ABORT,'scoped capacity admission refused'); END""",
    _PREPARATION_PROPOSAL,
    f"""CREATE TRIGGER capacity_granted AFTER INSERT ON job_capacity_allocations BEGIN
        {_BUMP}
        INSERT INTO job_capacity_limits VALUES(NEW.attempt_id,1,NEW.free_bytes-NEW.floor_bytes);
        UPDATE job_capacity_waits SET bypasses=bypasses+1 WHERE reason='capacity_wait'
            AND needed IS NOT NULL AND bypasses<{_BYPASSES} AND job_id IN (
            SELECT w.job_id FROM job_capacity_domains w JOIN jobs older ON older.job_id=w.job_id
            JOIN job_scoped_grants g ON g.attempt_id=NEW.attempt_id
            JOIN job_capacity_domains s ON s.job_id=g.job_id JOIN jobs j ON j.job_id=g.job_id
            WHERE older.job_number<j.job_number AND older.state IN ('queued','needs_attention')
            AND (w.domain=s.domain OR w.domain IS NULL OR s.domain IS NULL));
        DELETE FROM job_capacity_waits WHERE job_id=(SELECT job_id FROM job_scoped_grants
            WHERE attempt_id=NEW.attempt_id); END""",
    f"""CREATE TRIGGER capacity_update BEFORE UPDATE ON job_capacity_allocations
        WHEN {_IDENTITY} OR {_PLAN_FIELDS} OR OLD.released=1 OR NEW.revision<>OLD.revision+1 OR
            (NEW.released=1 AND (NOT {_SAFE_RELEASE} OR
                (NEW.sample_revision,NEW.free_bytes,NEW.floor_bytes) IS NOT
                (OLD.sample_revision,OLD.free_bytes,OLD.floor_bytes))) OR
            (NEW.released=0 AND (NOT EXISTS(SELECT 1 FROM active_scoped_job_grants g
                JOIN job_attempts a USING(attempt_id) WHERE g.attempt_id=NEW.attempt_id
                AND a.state IN ('claimed','running')) OR ({_RESIZE}) IS NOT NULL))
        BEGIN SELECT RAISE(ABORT,'capacity change requires its original authority'); END""",
    f"""CREATE TRIGGER capacity_changed AFTER UPDATE ON job_capacity_allocations BEGIN
        {_BUMP}
        UPDATE job_capacity_limits SET usable=max(0,usable-(OLD.remaining-NEW.remaining))
            WHERE OLD.remaining>NEW.remaining AND attempt_id<>NEW.attempt_id AND attempt_id IN (
                SELECT p.attempt_id FROM job_capacity_allocations p JOIN job_scoped_grants g
                    USING(attempt_id) JOIN job_capacity_domains peer USING(job_id)
                JOIN job_scoped_grants original ON original.attempt_id=NEW.attempt_id
                JOIN job_capacity_domains own ON own.job_id=original.job_id
                WHERE p.released=0 AND (peer.domain IS own.domain OR peer.target_id=own.target_id));
        UPDATE job_capacity_limits SET revision=NEW.revision,usable=CASE WHEN NEW.released=1 THEN 0
            ELSE NEW.free_bytes-NEW.floor_bytes END WHERE attempt_id=NEW.attempt_id; END""",
    """CREATE TABLE job_capacity_retirements(
        attempt_id TEXT PRIMARY KEY REFERENCES job_capacity_allocations,
        plan_digest TEXT NOT NULL,recovery_id TEXT NOT NULL UNIQUE REFERENCES job_recovery_records,
        effect_stop_digest TEXT NOT NULL CHECK(length(effect_stop_digest)=64 AND
            length(CAST(effect_stop_digest AS BLOB))=64
            AND effect_stop_digest NOT GLOB '*[^0-9a-f]*')
        ) STRICT, WITHOUT ROWID""",
    _no_replacement("job_capacity_retirements", "attempt_id=NEW.attempt_id"),
    *_retain("job_capacity_retirements"),
    """CREATE TRIGGER capacity_retire BEFORE INSERT ON job_capacity_retirements
        WHEN NOT EXISTS(SELECT 1 FROM job_capacity_allocations p
            JOIN job_attempts a USING(attempt_id)
            JOIN job_recovery_records r USING(attempt_id)
            JOIN job_stop_evidence s USING(attempt_id)
            JOIN execution_control c ON c.current_incarnation_id=r.controller_incarnation_id
            WHERE p.attempt_id=NEW.attempt_id AND p.released=0 AND p.plan_digest=NEW.plan_digest
            AND a.state='stopped' AND r.job_id=a.job_id AND r.recovery_id=NEW.recovery_id
            AND r.stop_proof_digest=s.proof_digest AND s.descendants_stopped=1
            AND s.worker_incarnation_id=a.worker_incarnation_id
            AND r.fencing_json->>'$.worker.instance_id'=a.worker_incarnation_id
            AND r.fencing_json->>'$.qualification'='deployment'
            AND json_type(r.fencing_json,'$.descendants_stopped')='true'
            AND length(r.proof_json->>'$.stopped_target_grant.sha256')=64
            AND r.proof_json->>'$.effect_stop_digest'=NEW.effect_stop_digest
            AND r.proof_json->>'$.plan_digest'=NEW.plan_digest
            AND json_type(r.proof_json,'$.capacity_pins')='object'
            AND (SELECT count(*) FROM json_each(r.proof_json,'$.capacity_pins'))=(
                SELECT count(*) FROM job_capacity_pins q WHERE q.attempt_id=p.attempt_id)
            AND NOT EXISTS(SELECT 1 FROM job_capacity_pins q WHERE q.attempt_id=p.attempt_id
                AND NOT EXISTS(SELECT 1 FROM json_each(r.proof_json,'$.capacity_pins') v
                    WHERE v.key=q.phase AND v.value=q.challenge))
            AND json_type(r.proof_json,'$.capacity_leaves')='object'
            AND (SELECT count(*) FROM json_each(r.proof_json,'$.capacity_leaves'))=(
                SELECT count(*) FROM job_capacity_leaves leaf WHERE leaf.attempt_id=p.attempt_id)
            AND NOT EXISTS(SELECT 1 FROM job_capacity_leaves leaf WHERE leaf.attempt_id=p.attempt_id
                AND NOT EXISTS(SELECT 1 FROM json_each(r.proof_json,'$.capacity_leaves') v
                    WHERE v.key=leaf.phase AND v.value=leaf.challenge))
            AND NOT EXISTS(SELECT 1 FROM database_restores WHERE state='held'))
        BEGIN SELECT RAISE(ABORT,'capacity retirement requires original effect reconciliation');
        END""",
    """CREATE TRIGGER capacity_release AFTER INSERT ON job_capacity_retirements
        BEGIN UPDATE job_capacity_allocations SET revision=revision+1,remaining=0,released=1
            WHERE attempt_id=NEW.attempt_id AND released=0; END""",
    """CREATE TRIGGER capacity_seal BEFORE INSERT ON job_attempt_seals
        WHEN EXISTS(SELECT 1 FROM job_scoped_grants WHERE attempt_id=NEW.attempt_id)
        AND NOT EXISTS(SELECT 1 FROM job_capacity_allocations WHERE attempt_id=NEW.attempt_id)
        BEGIN INSERT INTO job_capacity_controls VALUES(NEW.attempt_id); END""",
    """CREATE TRIGGER capacity_domain_rebind BEFORE INSERT ON storage_target_specs
        WHEN EXISTS(SELECT 1 FROM job_capacity_allocations WHERE released=0)
        AND EXISTS(SELECT 1 FROM storage_target_specs old JOIN storage_target_heads h
            USING(target_id,spec_version) WHERE old.target_id=NEW.target_id
            AND old.snapshot_json->>'$.snapshot.capacity_domain' IS NOT
                NEW.snapshot_json->>'$.snapshot.capacity_domain')
        BEGIN SELECT RAISE(ABORT,'capacity domain rebind requires reconciled allocations'); END""",
    """CREATE TRIGGER capacity_global_claim BEFORE INSERT ON job_attempts
        WHEN EXISTS(SELECT 1 FROM archive_execution_mode WHERE mode='global')
        AND EXISTS(SELECT 1 FROM job_capacity_allocations WHERE released=0)
        BEGIN SELECT RAISE(ABORT,'global execution requires reconciled physical allocations');
        END""",
    """CREATE TRIGGER capacity_provider_claim BEFORE INSERT ON storage_provider_claims
        WHEN EXISTS(SELECT 1 FROM job_capacity_allocations WHERE released=0)
        BEGIN SELECT RAISE(ABORT,'provider execution requires reconciled physical allocations');
        END""",
    """CREATE TRIGGER capacity_handover BEFORE UPDATE ON archive_execution_mode
        WHEN EXISTS(SELECT 1 FROM job_capacity_allocations WHERE released=0)
        BEGIN SELECT RAISE(ABORT,'capacity handback requires a drained selected owner'); END""",
)

_CATALOG = tuple(s for s in CAPACITY_SCHEMA if s.startswith("CREATE "))
_PUBLICATION_CATALOG = tuple(
    _PUBLICATION_PROPOSAL if s == _PREPARATION_PROPOSAL else s for s in _CATALOG
)


def capacity_schema_current(connection: sqlite3.Connection, version: int) -> bool:
    if version < CAPACITY_SCHEMA_VERSION:
        return True
    publication = version >= PUBLICATION_CAPACITY_VERSION
    catalog = _PUBLICATION_CATALOG if publication else _CATALOG
    placeholders = ",".join("?" for _ in catalog)
    return (
        connection.execute(
            f"SELECT COUNT(*) FROM sqlite_schema WHERE sql IN ({placeholders})", catalog
        ).fetchone()
        == (len(catalog),)
        and connection.execute(
            "SELECT COUNT(*) FROM capacity_clock WHERE singleton=1 AND revision="
            "(SELECT coalesce(sum(revision),0) FROM job_capacity_allocations) AND turn>="
            "(SELECT coalesce(max(turn),0) FROM job_fair_visits)"
        ).fetchone()
        == (1,)
        and all(
            hashlib.sha256(raw.encode()).hexdigest() == digest
            for raw, digest in connection.execute(
                "SELECT receipt_json,receipt_digest FROM job_capacity_prepared"
            )
        )
        and all(
            hashlib.sha256(raw.encode()).hexdigest() == digest
            and valid_proposal_fields(json.loads(raw), publication=publication)
            for raw, digest in connection.execute(
                "SELECT proposal_json,proposal_sha256 FROM job_capacity_allocations"
            )
        )
        and connection.execute(
            "SELECT 1 FROM job_capacity_allocations a "
            "LEFT JOIN job_capacity_limits l USING(attempt_id) "
            "LEFT JOIN job_capacity_retirements s "
            "USING(attempt_id) WHERE a.released<>(s.attempt_id IS NOT NULL) "
            "OR l.attempt_id IS NULL OR l.revision<>a.revision "
            "OR l.usable>a.free_bytes-a.floor_bytes OR (a.released=1 AND l.usable<>0) LIMIT 1"
        ).fetchone()
        is None
    )
