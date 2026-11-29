"""Append-only schema 20 for selected, generation-bound repository grants (decision 184)."""

# All interpolated SQL comes from fixed migration declarations.
# ruff: noqa: S608

from typing import TYPE_CHECKING

from hfcache.job_attempt_schema import JOB_ATTEMPT_SCHEMA, _no_replacement
from hfcache.job_schema import _retain
from hfcache.storage_provider_schema import (
    JOB_ACTIVE_SQL,
    LEGACY_PROVIDER_HOLD_SQL,
    PROVIDER_ACTIVE_SQL,
)

if TYPE_CHECKING:
    import sqlite3

SCOPED_GRANT_BYTES = 1024
SCOPED_USAGE_SQL = (
    f"((SELECT COUNT(*)*{SCOPED_GRANT_BYTES} FROM job_scoped_grants)"
    f"+(SELECT COUNT(*)*{SCOPED_GRANT_BYTES} FROM archive_execution_mode)"
    f"+(SELECT COUNT(*)*{SCOPED_GRANT_BYTES} FROM archive_handover_hold))"
)

_CANDIDATES = """CREATE VIEW scoped_job_candidates AS
    WITH eligible AS (
        SELECT j.job_id,j.command,j.item_count,s.target_id,s.archive_id,s.spec_version,
            s.snapshot_digest,i.specification,i.specification->>'$.request.revision' AS revision
        FROM jobs j JOIN job_specifications i USING(job_id) JOIN job_storage_scopes s USING(job_id)
        WHERE j.admission_sealed=1 AND i.schema_version=2 AND s.provenance='admitted'
            AND json_type(s.snapshot_json,'$.binding_id')='text'
            AND i.specification->>'$.storage_snapshot_digest'=s.snapshot_digest
            AND i.specification->>'$.storage_spec_version'=s.spec_version
            AND i.specification->>'$.target_id'=s.target_id
            AND i.specification->>'$.archive_id'=s.archive_id),
    candidates AS (
        SELECT e.job_id,e.target_id,e.archive_id,e.spec_version,e.snapshot_digest,
            r.repository_type,lower(r.repository_id) AS repository_id,k.ordinal AS item_ordinal
        FROM eligible e JOIN job_items k USING(job_id) JOIN repositories r USING(repository_key)
        WHERE e.command='sync' AND e.item_count=1 AND k.ordinal=0
            AND json_array_length(e.specification,'$.entries')=1
            AND e.specification->>'$.entries[0].repository.type'=r.repository_type
            AND e.specification->>'$.entries[0].repository.id'=r.repository_id
            AND e.specification->>'$.entries[0].version'=k.configuration_version
        UNION ALL
        SELECT e.job_id,e.target_id,e.archive_id,e.spec_version,e.snapshot_digest,
            substr(e.revision,1,instr(e.revision,':')-1),
            lower(substr(e.revision,instr(e.revision,':')+1,
                instr(e.revision,'@')-instr(e.revision,':')-1)),NULL
        FROM eligible e WHERE e.command='verify' AND e.item_count=0
            AND e.specification->>'$.request.mode'='revision'
            AND e.specification->>'$.request.target_id'=e.target_id
            AND length(e.specification->>'$.request.publication_id')=32
            AND e.specification->>'$.request.publication_id' NOT GLOB '*[^0-9a-f]*'
            AND length(substr(e.revision,instr(e.revision,'@')+1))=40
            AND substr(e.revision,instr(e.revision,'@')+1) NOT GLOB '*[^0-9a-f]*')
    SELECT * FROM candidates WHERE repository_type IN ('model','dataset')
        AND repository_id NOT GLOB '*[^a-z0-9._/-]*'
        AND substr(repository_id,1,1) GLOB '[a-z0-9]'
        AND instr(repository_id,'/') BETWEEN 2 AND 97
        AND length(substr(repository_id,instr(repository_id,'/')+1)) BETWEEN 1 AND 96
        AND substr(repository_id,instr(repository_id,'/')+1,1) GLOB '[a-z0-9]'
        AND instr(substr(repository_id,instr(repository_id,'/')+1),'/')=0"""

_GRANT_COLUMNS = """attempt_id,job_id,execution_id,epoch,controller_incarnation_id,
    worker_incarnation_id,target_id,archive_id,spec_version,snapshot_digest,
    repository_type,repository_id,item_ordinal"""
_GRANT_SELECT = """SELECT a.attempt_id,a.job_id,a.execution_id,a.epoch,a.controller_incarnation_id,
    a.worker_incarnation_id,a.target_id,a.archive_id,s.spec_version,s.snapshot_digest,
    s.repository_type,s.repository_id,s.item_ordinal FROM job_attempts a
    JOIN scoped_job_candidates s ON s.job_id=a.job_id AND s.target_id=a.target_id
        AND s.archive_id=a.archive_id"""
SCOPED_GRANT_INSERT_SQL = (
    f"INSERT INTO job_scoped_grants({_GRANT_COLUMNS}) {_GRANT_SELECT} "
    # The explicit job key pushes indexed lookup into both arms of the candidate view.
    "WHERE a.attempt_id=?1 AND a.claim_sealed=0 AND s.job_id="
    "(SELECT job_id FROM job_attempts WHERE attempt_id=?1)"
)

_CURRENT_MODE = """EXISTS(SELECT 1 FROM archive_execution_mode m JOIN execution_control c
    ON c.execution_id=m.execution_id AND c.current_incarnation_id=m.controller_incarnation_id
    WHERE m.singleton=1 AND m.mode='scoped')"""
_STALE_MODE = f"""(EXISTS(SELECT 1 FROM archive_execution_mode WHERE mode='scoped')
    AND NOT {_CURRENT_MODE})"""
_DELIVERY_DIGEST = """(length(delivery_digest)=64 AND length(CAST(delivery_digest AS BLOB))=64
    AND delivery_digest NOT GLOB '*[^0-9a-f]*')"""
_ADMISSION_HELD = f"""(EXISTS(SELECT 1 FROM archive_handover_hold
    WHERE held=1 OR delivery_digest IS NOT NULL) OR {_STALE_MODE})"""
_ACTIVE_GRANTS = f"""CREATE VIEW active_scoped_job_grants AS
    SELECT g.* FROM job_scoped_grants g JOIN job_attempts a USING(attempt_id)
    JOIN execution_control c ON c.execution_id=a.execution_id
        AND c.current_incarnation_id=a.controller_incarnation_id
    JOIN archive_execution_mode m ON m.execution_id=c.execution_id AND m.mode='scoped'
        AND m.controller_incarnation_id=c.current_incarnation_id
    WHERE a.claim_sealed=1 AND a.state IN {JOB_ACTIVE_SQL}
        AND NOT EXISTS(SELECT 1 FROM database_restores WHERE state='held')"""
_CONFLICT = f"""EXISTS(SELECT 1 FROM job_attempts peer LEFT JOIN active_scoped_job_grants g
    ON g.attempt_id=peer.attempt_id WHERE peer.state IN {JOB_ACTIVE_SQL}
    AND peer.attempt_id<>NEW.attempt_id AND (g.attempt_id IS NULL OR NOT EXISTS(
        SELECT 1 FROM scoped_job_candidates s WHERE s.job_id=NEW.job_id
        AND (s.target_id,s.repository_type,s.repository_id)
            <>(g.target_id,g.repository_type,g.repository_id))))"""
_MESSAGES = next(
    s for s in JOB_ATTEMPT_SCHEMA if s.startswith("CREATE TRIGGER worker_message_admission ")
)
_MESSAGE_ADMISSION = _MESSAGES.replace(
    "AND c.claim_epoch=a.epoch WHERE",
    """AND ((c.claim_epoch=a.epoch AND NOT EXISTS(SELECT 1 FROM job_scoped_grants g
            WHERE g.attempt_id=a.attempt_id)) OR EXISTS(SELECT 1 FROM active_scoped_job_grants g
            WHERE g.attempt_id=a.attempt_id AND g.epoch=NEW.epoch AND (NEW.item_ordinal IS NULL
                OR NEW.item_ordinal=g.item_ordinal)
            AND (NEW.kind<>'resolved' OR (NEW.item_ordinal=g.item_ordinal
                AND NEW.payload_json->>'$.repository_type'=g.repository_type
                AND lower(NEW.payload_json->>'$.repository_id')=g.repository_id))
            AND (NEW.kind<>'checkpoint' OR (NEW.item_ordinal IS g.item_ordinal
                AND NEW.payload_json->>'$.checkpoint.repository_type'=g.repository_type
                AND lower(NEW.payload_json->>'$.checkpoint.repository_id')=g.repository_id
                AND (g.item_ordinal IS NOT NULL OR EXISTS(SELECT 1 FROM job_specifications i
                    WHERE i.job_id=g.job_id AND i.specification->>'$.request.publication_id'
                      =NEW.payload_json->>'$.checkpoint.publication_id'
                    AND substr(i.specification->>'$.request.revision',-40)
                      =NEW.payload_json->>'$.checkpoint.commit_sha'))))
            AND (NEW.kind<>'progress' OR NOT EXISTS(SELECT 1 FROM
                json_each(NEW.payload_json,'$.measurements') m
                WHERE m.value->>'$.item_ordinal' IS NOT g.item_ordinal))
            AND (NEW.kind<>'outcome' OR (NOT EXISTS(SELECT 1 FROM
                json_each(NEW.payload_json,'$.envelope.data.repositories') r
                WHERE r.value->>'$.repository_type' IS NOT g.repository_type OR
                      lower(r.value->>'$.repository_id') IS NOT g.repository_id)
                AND NOT EXISTS(SELECT 1 FROM
                    json_each(NEW.payload_json,'$.envelope.data.findings') f
                    WHERE f.value->>'$.repository_type' IS NOT g.repository_type OR
                        lower(f.value->>'$.repository_id') IS NOT g.repository_id))))) WHERE""",
)

SCOPED_JOB_SCHEMA = (
    """CREATE TABLE archive_execution_mode(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        mode TEXT NOT NULL CHECK(mode IN ('global','scoped')),
        execution_id TEXT REFERENCES execution_epochs,
        controller_incarnation_id TEXT REFERENCES execution_incarnations,
        CHECK((mode='global')=(execution_id IS NULL)),
        CHECK((mode='global')=(controller_incarnation_id IS NULL))) STRICT""",
    "INSERT INTO archive_execution_mode VALUES(1,'global',NULL,NULL)",
    _no_replacement("archive_execution_mode", "singleton=NEW.singleton"),
    *_retain("archive_execution_mode", updates=False),
    f"""CREATE TABLE archive_handover_hold(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        held INTEGER NOT NULL DEFAULT 0 CHECK(held IN (0,1)),
        delivery_digest TEXT CHECK(delivery_digest IS NULL OR {_DELIVERY_DIGEST})) STRICT""",
    "INSERT INTO archive_handover_hold VALUES(1,0,NULL)",
    _no_replacement("archive_handover_hold", "singleton=NEW.singleton"),
    *_retain("archive_handover_hold", updates=False),
    f"""CREATE TRIGGER archive_handover_change BEFORE UPDATE ON archive_handover_hold
        WHEN NEW.singleton<>OLD.singleton OR NOT EXISTS(SELECT 1 FROM execution_control
            WHERE singleton=1 AND mode IN ('paused','draining'))
        OR NOT EXISTS(SELECT 1 FROM authority_state WHERE phase='selected' AND admission_frozen=0)
        OR EXISTS(SELECT 1 FROM database_restores WHERE state='held')
        OR (NEW.delivery_digest IS NOT OLD.delivery_digest AND NOT (
            (OLD.delivery_digest IS NULL AND OLD.held=0 AND NEW.held=1)
            OR (NEW.delivery_digest IS NULL AND OLD.held=0 AND NEW.held=0)))
        OR (NEW.held=0 AND {_STALE_MODE})
        BEGIN SELECT RAISE(ABORT,'handover hold requires paused selected owner'); END""",
    f"""CREATE TRIGGER archive_handover_owner_lost AFTER UPDATE OF
        current_incarnation_id,execution_id ON execution_control
        WHEN {_STALE_MODE} AND NEW.mode IN ('paused','draining')
        AND EXISTS(SELECT 1 FROM authority_state WHERE phase='selected' AND admission_frozen=0)
        AND NOT EXISTS(SELECT 1 FROM database_restores WHERE state='held')
        BEGIN UPDATE archive_handover_hold SET held=1 WHERE held=0; END""",
    f"""CREATE TRIGGER archive_handover_resume BEFORE UPDATE ON execution_control
        WHEN NEW.mode='running' AND ({_ADMISSION_HELD} OR EXISTS(
            SELECT 1 FROM archive_execution_mode m WHERE m.mode='scoped' AND
                (m.execution_id IS NOT NEW.execution_id OR
                 m.controller_incarnation_id IS NOT NEW.current_incarnation_id)))
        BEGIN SELECT RAISE(ABORT,'handover admission held'); END""",
    f"""CREATE TRIGGER archive_mode_handover BEFORE UPDATE ON archive_execution_mode
        WHEN NEW.singleton<>OLD.singleton OR NOT EXISTS(
            SELECT 1 FROM archive_handover_hold WHERE held=1) OR NOT EXISTS(
            SELECT 1 FROM execution_control c WHERE c.singleton=1
            AND c.mode IN ('paused','draining')
            AND (NEW.mode='global' OR (NEW.execution_id=c.execution_id AND
                NEW.controller_incarnation_id=c.current_incarnation_id)))
        OR (NEW.mode='scoped' AND {_STALE_MODE})
        OR NOT EXISTS(SELECT 1 FROM authority_state WHERE phase='selected' AND admission_frozen=0)
        OR EXISTS(SELECT 1 FROM job_attempts WHERE state IN {JOB_ACTIVE_SQL})
        OR EXISTS(SELECT 1 FROM database_restores WHERE state='held')
        OR EXISTS(SELECT 1 FROM storage_provider_operations WHERE state IN {PROVIDER_ACTIVE_SQL})
        OR {LEGACY_PROVIDER_HOLD_SQL}
        BEGIN SELECT RAISE(ABORT,'archive mode requires a drained selected owner'); END""",
    _CANDIDATES,
    """CREATE TABLE job_scoped_grants(
        attempt_id TEXT PRIMARY KEY,job_id TEXT NOT NULL,execution_id TEXT NOT NULL,
        epoch INTEGER NOT NULL,controller_incarnation_id TEXT NOT NULL,
        worker_incarnation_id TEXT NOT NULL,target_id TEXT NOT NULL,archive_id TEXT NOT NULL,
        spec_version INTEGER NOT NULL,snapshot_digest TEXT NOT NULL,repository_type TEXT NOT NULL,
        repository_id TEXT NOT NULL,item_ordinal INTEGER,
        FOREIGN KEY(attempt_id,job_id,worker_incarnation_id,execution_id,epoch,target_id,archive_id)
            REFERENCES job_attempts(attempt_id,job_id,worker_incarnation_id,execution_id,epoch,
                target_id,archive_id)) STRICT, WITHOUT ROWID""",
    _no_replacement("job_scoped_grants", "attempt_id=NEW.attempt_id"),
    *_retain("job_scoped_grants"),
    _ACTIVE_GRANTS,
    f"""CREATE TRIGGER scoped_grant_admission BEFORE INSERT ON job_scoped_grants
        WHEN NOT {_CURRENT_MODE} OR NOT EXISTS(SELECT 1 FROM ({_GRANT_SELECT}) g
            JOIN job_attempts a ON a.attempt_id=g.attempt_id JOIN job_attempt_work w
                ON w.attempt_id=a.attempt_id JOIN execution_control c
                ON c.execution_id=a.execution_id
            WHERE a.attempt_id=NEW.attempt_id AND a.claim_sealed=0 AND a.state='claimed'
                AND c.current_incarnation_id=a.controller_incarnation_id
                AND (a.epoch=c.claim_epoch OR a.epoch=c.claim_epoch+1)
                AND (g.attempt_id,g.job_id,g.execution_id,g.epoch,g.controller_incarnation_id,
                    g.worker_incarnation_id,g.target_id,g.archive_id,g.spec_version,g.snapshot_digest,
                    g.repository_type,g.repository_id)=(NEW.attempt_id,NEW.job_id,NEW.execution_id,
                    NEW.epoch,NEW.controller_incarnation_id,NEW.worker_incarnation_id,NEW.target_id,
                    NEW.archive_id,NEW.spec_version,NEW.snapshot_digest,NEW.repository_type,
                    NEW.repository_id) AND g.item_ordinal IS NEW.item_ordinal
                AND (a.command='verify' OR
                    (json_array_length(w.work_json,'$.selected_ordinals')=1
                     AND w.work_json->>'$.selected_ordinals[0]'=g.item_ordinal)))
        OR {_CONFLICT}
        BEGIN SELECT RAISE(ABORT,'scoped grant requires its exact qualified attempt'); END""",
    """CREATE TRIGGER archive_mode_provider_claim BEFORE INSERT ON storage_provider_claims
        WHEN EXISTS(SELECT 1 FROM archive_execution_mode WHERE mode='scoped')
        BEGIN SELECT RAISE(ABORT,'provider execution requires global archive mode'); END""",
    "DROP INDEX one_active_archive_workflow",
    f"""CREATE UNIQUE INDEX one_active_archive_job ON job_attempts(job_id)
        WHERE state IN {JOB_ACTIVE_SQL}""",
    f"""CREATE UNIQUE INDEX one_active_archive_worker ON job_attempts(worker_incarnation_id)
        WHERE state IN {JOB_ACTIVE_SQL}""",
    f"""CREATE TRIGGER archive_attempt_admission BEFORE INSERT ON job_attempts
        WHEN {_STALE_MODE}
        OR (EXISTS(SELECT 1 FROM job_attempts WHERE state IN {JOB_ACTIVE_SQL})
            AND (NOT {_CURRENT_MODE} OR {_CONFLICT}))
        OR EXISTS(SELECT 1 FROM job_attempts a JOIN execution_incarnations original
            ON original.incarnation_id=a.worker_incarnation_id JOIN execution_incarnations fresh
            ON fresh.incarnation_id=NEW.worker_incarnation_id AND fresh.boot_id=original.boot_id
                AND fresh.pid=original.pid AND fresh.start_ticks=original.start_ticks
            WHERE a.state IN {JOB_ACTIVE_SQL})
        BEGIN SELECT RAISE(ABORT,'archive attempt conflicts with an active owner'); END""",
    """CREATE TRIGGER archive_grant_seal BEFORE INSERT ON job_attempt_seals
        WHEN EXISTS(SELECT 1 FROM archive_execution_mode WHERE mode='scoped')
            AND NOT EXISTS(SELECT 1 FROM job_scoped_grants WHERE attempt_id=NEW.attempt_id)
        BEGIN SELECT RAISE(ABORT,'scoped execution requires its sealed grant'); END""",
    "DROP TRIGGER worker_message_admission",
    _MESSAGE_ADMISSION,
    *(
        f"CREATE TRIGGER archive_handover_{table} BEFORE INSERT ON {table} "
        f"WHEN {_ADMISSION_HELD} "
        "BEGIN SELECT RAISE(ABORT,'handover admission held'); END"
        for table in (
            "jobs",
            "job_bindings",
            "job_attempts",
            "storage_provider_operations",
            "storage_provider_requests",
            "storage_provider_claims",
        )
    ),
)

_CATALOG = tuple(s for s in SCOPED_JOB_SCHEMA if s.startswith("CREATE "))


def scoped_job_schema_current(connection: sqlite3.Connection) -> bool:
    """Authenticate replacement fences and deny a missing or invalid singleton."""
    params = ",".join("?" for _ in _CATALOG)
    return (
        connection.execute(
            f"SELECT COUNT(*) FROM sqlite_schema WHERE sql IN ({params})", _CATALOG
        ).fetchone()
        == (len(_CATALOG),)
        and connection.execute(
            "SELECT 1 FROM archive_execution_mode m WHERE singleton=1 AND "
            "((mode='global' AND execution_id IS NULL AND controller_incarnation_id IS NULL) OR "
            "(mode='scoped' AND EXISTS(SELECT 1 FROM execution_epochs e JOIN "
            "execution_incarnations i USING(controller_id) WHERE e.execution_id=m.execution_id "
            "AND i.incarnation_id=m.controller_incarnation_id AND i.role='controller')))"
        ).fetchall()
        == [(1,)]
        and connection.execute(
            "SELECT 1 FROM archive_handover_hold WHERE singleton=1 AND held IN (0,1) "
            f"AND (delivery_digest IS NULL OR ({_DELIVERY_DIGEST} AND EXISTS("
            "SELECT 1 FROM execution_control WHERE singleton=1 AND mode IN ('paused','draining'))))"
        ).fetchall()
        == [(1,)]
    )


def scoped_job_history_current(connection: sqlite3.Connection) -> bool:
    """Check immutable grant provenance independently on a stopped native image."""
    return (
        connection.execute(
            f"SELECT 1 FROM job_scoped_grants g WHERE NOT EXISTS(SELECT 1 FROM ({_GRANT_SELECT}) s "
            "JOIN job_attempt_work w ON w.attempt_id=s.attempt_id "
            "JOIN job_attempt_seals a ON a.attempt_id=s.attempt_id WHERE s.attempt_id=g.attempt_id "
            "AND (s.job_id,s.execution_id,s.epoch,s.controller_incarnation_id,"
            "s.worker_incarnation_id,"
            "s.target_id,s.archive_id,s.spec_version,s.snapshot_digest,s.repository_type,s.repository_id)"
            "=(g.job_id,g.execution_id,g.epoch,g.controller_incarnation_id,g.worker_incarnation_id,"
            "g.target_id,g.archive_id,g.spec_version,g.snapshot_digest,g.repository_type,g.repository_id)"
            " AND s.item_ordinal IS g.item_ordinal AND (s.item_ordinal IS NULL OR "
            "(json_array_length(w.work_json,'$.selected_ordinals')=1 AND "
            "w.work_json->>'$.selected_ordinals[0]'=s.item_ordinal))) LIMIT 1"
        ).fetchone()
        is None
    )
