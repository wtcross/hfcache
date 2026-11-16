"""Native immutable job target snapshots (INV-026, decisions173/174).

Append migration14 without rewriting jobs, intents, original indices or sequence
state. The same admission transaction creates and seals its exact target scope;
historical rows are separately labelled migration observations.
"""

# Fixed schema constants, never request SQL.
# ruff: noqa: S608

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.models import format_timestamp
from hfcache.read_projection_schema import _hex

if TYPE_CHECKING:
    import sqlite3

STORAGE_SCOPE_OVERHEAD = 1024

JOB_STORAGE_SCHEMA = (
    f"""CREATE TABLE job_storage_scopes(
        job_id TEXT PRIMARY KEY REFERENCES jobs(job_id),
        target_id TEXT NOT NULL REFERENCES storage_targets,
        archive_id TEXT NOT NULL REFERENCES storage_targets(archive_id),
        spec_version INTEGER NOT NULL,
        snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json)
            AND json_type(snapshot_json)='object'
            AND length(CAST(snapshot_json AS BLOB))<=65536),
        snapshot_digest TEXT NOT NULL CHECK({_hex("snapshot_digest", 64)}),
        provenance TEXT NOT NULL CHECK(provenance IN ('admitted','adopted-history')),
        recorded_at TEXT NOT NULL,
        byte_count INTEGER NOT NULL CHECK(byte_count={STORAGE_SCOPE_OVERHEAD}
            +length(CAST(snapshot_json AS BLOB))),
        FOREIGN KEY(target_id,spec_version) REFERENCES storage_target_specs
    ) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER job_storage_scope_immutable_update BEFORE UPDATE ON job_storage_scopes
        BEGIN SELECT RAISE(ABORT,'immutable admitted storage scope'); END""",
    """CREATE TRIGGER job_storage_scope_immutable_delete BEFORE DELETE ON job_storage_scopes
        BEGIN SELECT RAISE(ABORT,'job storage evidence is permanent'); END""",
    """CREATE TRIGGER job_storage_scope_insert BEFORE INSERT ON job_storage_scopes
        WHEN EXISTS(SELECT 1 FROM job_storage_scopes WHERE job_id=NEW.job_id)
        OR ((SELECT MAX(version) FROM read_index_schema)<14
            AND NEW.provenance<>'adopted-history')
        OR ((SELECT MAX(version) FROM read_index_schema)>=14
            AND NEW.provenance<>'admitted')
        OR NOT EXISTS(SELECT 1 FROM jobs j JOIN storage_target_specs s
            ON s.target_id=NEW.target_id AND s.spec_version=NEW.spec_version
            JOIN storage_targets t ON t.target_id=s.target_id
            WHERE j.job_id=NEW.job_id AND j.target_id=NEW.target_id
                AND t.archive_id=NEW.archive_id AND s.snapshot_json=NEW.snapshot_json
                AND s.snapshot_digest=NEW.snapshot_digest
                AND (NEW.provenance='adopted-history' OR
                    (j.admission_sealed=0 AND NEW.recorded_at=j.created_at)))
        OR (NEW.provenance='adopted-history' AND (NEW.target_id<>'default'
            OR NEW.spec_version<>1))
        OR (NEW.provenance='admitted' AND NOT EXISTS(SELECT 1 FROM jobs j
            JOIN storage_target_heads h ON h.target_id=NEW.target_id
            WHERE j.job_id=NEW.job_id AND NEW.target_id='default' AND h.desired_state='enabled'
            AND ((j.retry_source_job_id IS NULL AND h.spec_version=NEW.spec_version)
                OR EXISTS(SELECT 1 FROM job_storage_scopes parent
                    WHERE parent.job_id=j.retry_source_job_id
                        AND parent.target_id=NEW.target_id AND parent.archive_id=NEW.archive_id
                        AND parent.spec_version=NEW.spec_version
                        AND parent.snapshot_json=NEW.snapshot_json
                        AND parent.snapshot_digest=NEW.snapshot_digest))))
        BEGIN SELECT RAISE(ABORT,'job storage scope differs from frozen authority'); END""",
    f"""CREATE TRIGGER job_storage_scope_capture AFTER INSERT ON jobs
        WHEN (SELECT MAX(version) FROM read_index_schema)>=14
        BEGIN
            INSERT INTO job_storage_scopes(job_id,target_id,archive_id,spec_version,
                snapshot_json,snapshot_digest,provenance,recorded_at,byte_count)
            SELECT NEW.job_id,s.target_id,t.archive_id,s.spec_version,
                s.snapshot_json,s.snapshot_digest,'admitted',NEW.created_at,
                {STORAGE_SCOPE_OVERHEAD}+length(CAST(s.snapshot_json AS BLOB))
            FROM storage_target_heads h JOIN storage_target_specs s
                ON s.target_id=h.target_id AND s.spec_version=h.spec_version
            JOIN storage_targets t ON t.target_id=s.target_id
            WHERE NEW.retry_source_job_id IS NULL AND h.target_id=NEW.target_id
                AND h.target_id='default' AND h.desired_state='enabled'
            UNION ALL
            SELECT NEW.job_id,p.target_id,p.archive_id,p.spec_version,
                p.snapshot_json,p.snapshot_digest,'admitted',NEW.created_at,p.byte_count
            FROM job_storage_scopes p JOIN storage_target_heads h ON h.target_id=p.target_id
            WHERE p.job_id=NEW.retry_source_job_id AND p.target_id=NEW.target_id
                AND h.desired_state='enabled';
        END""",
    """CREATE TRIGGER job_storage_scope_seal BEFORE INSERT ON job_admission_seals
        WHEN (SELECT MAX(version) FROM read_index_schema)>=14
        AND NOT EXISTS(SELECT 1 FROM job_storage_scopes scope JOIN jobs j USING(job_id)
            JOIN job_specifications intent USING(job_id)
            WHERE scope.job_id=NEW.job_id AND scope.provenance='admitted'
                AND j.target_id=scope.target_id
                AND intent.specification->>'$.target_id'=scope.target_id
                AND intent.specification->>'$.archive_id'=scope.archive_id)
        BEGIN SELECT RAISE(ABORT,'job seal requires truthful immutable storage scope'); END""",
)


def seed_job_storage_scopes(connection: sqlite3.Connection) -> None:
    """Preserve old default-only meaning; never invent historical NFS bindings."""
    original = connection.execute(
        "SELECT t.archive_id,s.snapshot_json,s.snapshot_digest FROM storage_targets t "
        "JOIN storage_target_specs s USING(target_id) WHERE t.target_id='default' "
        "AND t.original=1 AND s.spec_version=1 AND s.kind='adopted-unbound'"
    ).fetchall()
    if len(original) != 1:
        message = "historical job storage adoption requires the exact original unbound identity"
        raise ValueError(message)
    archive_id, snapshot_json, digest = original[0]
    invalid = connection.execute(
        "SELECT j.job_id FROM jobs j LEFT JOIN job_specifications s USING(job_id) "
        "WHERE j.target_id<>'default' OR s.specification IS NULL "
        "OR s.specification->>'$.target_id' IS NOT 'default' "
        "OR s.specification->>'$.archive_id' IS NOT ? LIMIT 1",
        (archive_id,),
    ).fetchall()
    if invalid:
        message = "historical jobs disagree with their original target/archive intent"
        raise ValueError(message)
    connection.execute(
        "INSERT INTO job_storage_scopes SELECT job_id,'default',?,1,?,?,'adopted-history',?,? "
        "FROM jobs ORDER BY job_number",
        (
            archive_id,
            snapshot_json,
            digest,
            format_timestamp(datetime.now(UTC)),
            STORAGE_SCOPE_OVERHEAD + len(snapshot_json.encode()),
        ),
    )
