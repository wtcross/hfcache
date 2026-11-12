"""Append-only same-lineage restore holds and native epoch transition (INV-025)."""

# Fixed schema fragments contain no caller SQL identifiers.
# ruff: noqa: S608

from hfcache.job_attempt_schema import _json, _no_replacement, _time
from hfcache.read_projection_schema import _hex

_SAFE_INTEGER = 2**53 - 1
_EVIDENCE_BYTES = 256 * 1024
_NONTERMINAL = "state NOT IN ('succeeded','failed','cancelled')"

RESTORE_USAGE = """(SELECT COUNT(*)*1024 FROM database_owner_lineage)
    +(SELECT COALESCE(SUM(1024+length(CAST(evidence_json AS BLOB))),0)
    FROM database_restores)
    +(SELECT COALESCE(SUM(512+length(CAST(snapshot_json AS BLOB))),0)
    FROM database_restore_jobs)
    +(SELECT COALESCE(SUM(1024+length(CAST(evidence_json AS BLOB))),0)
    FROM database_restore_decisions)
    +(SELECT COALESCE(SUM(1024+length(CAST(evidence_json AS BLOB))),0)
    FROM database_restore_qualifications)
    +(SELECT COALESCE(SUM(1024+length(CAST(evidence_json AS BLOB))),0)
    FROM database_restore_completions)"""

_ROTATION = """EXISTS(SELECT 1 FROM database_restores r
    WHERE r.state='held' AND r.old_execution_id=OLD.execution_id
        AND r.execution_id=NEW.execution_id AND r.claim_highwater=NEW.claim_epoch
        AND NEW.mode='paused' AND r.sealed=0)"""

DATABASE_RESTORE_SCHEMA = (
    """CREATE TABLE database_owner_lineage(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        owner_device TEXT NOT NULL CHECK(length(owner_device) BETWEEN 1 AND 20
            AND owner_device NOT GLOB '*[^0-9]*' AND substr(owner_device,1,1)<>'0'
            AND (length(owner_device)<20 OR owner_device<='18446744073709551615')),
        owner_inode TEXT NOT NULL CHECK(length(owner_inode) BETWEEN 1 AND 20
            AND owner_inode NOT GLOB '*[^0-9]*' AND substr(owner_inode,1,1)<>'0'
            AND (length(owner_inode)<20 OR owner_inode<='18446744073709551615'))
    ) STRICT""",
    """CREATE TRIGGER database_owner_lineage_initial BEFORE INSERT ON database_owner_lineage
        WHEN EXISTS(SELECT 1 FROM database_owner_lineage)
            OR (SELECT MAX(version) FROM read_index_schema)<>11
            OR NOT EXISTS(SELECT 1 FROM controller WHERE singleton=1 AND lock_inode=NEW.owner_inode)
        BEGIN SELECT RAISE(ABORT,'original owner lineage pins only in forward migration'); END""",
    *tuple(
        f"CREATE TRIGGER database_owner_lineage_{verb.lower()} BEFORE {verb} "
        "ON database_owner_lineage BEGIN SELECT "
        "RAISE(ABORT,'immutable original owner lineage'); END"
        for verb in ("UPDATE", "DELETE")
    ),
    f"""CREATE TABLE database_restores(
        restore_id TEXT PRIMARY KEY CHECK({_hex("restore_id", 32)}),
        generation TEXT NOT NULL CHECK({_hex("generation", 32)}),
        backup_digest TEXT NOT NULL CHECK({_hex("backup_digest", 64)}),
        selection_digest TEXT NOT NULL CHECK({_hex("selection_digest", 64)}),
        old_execution_id TEXT NOT NULL REFERENCES execution_epochs,
        execution_id TEXT NOT NULL UNIQUE CHECK({_hex("execution_id", 32)}),
        claim_highwater INTEGER NOT NULL CHECK(claim_highwater BETWEEN 0 AND {_SAFE_INTEGER}),
        maintenance_digest TEXT NOT NULL CHECK({_hex("maintenance_digest", 64)}),
        proof_digest TEXT NOT NULL CHECK({_hex("proof_digest", 64)}),
        snapshot_owned_digest TEXT NOT NULL CHECK({_hex("snapshot_owned_digest", 64)}),
        current_owned_digest TEXT CHECK(current_owned_digest IS NULL
            OR {_hex("current_owned_digest", 64)}),
        current_backup_digest TEXT CHECK(current_backup_digest IS NULL
            OR {_hex("current_backup_digest", 64)}),
        expected_jobs INTEGER NOT NULL CHECK(expected_jobs BETWEEN 0 AND 100000),
        created_at TEXT NOT NULL CHECK({_time("created_at")}),
        state TEXT NOT NULL CHECK(state IN ('held','reconciled')),
        sealed INTEGER NOT NULL CHECK(sealed IN (0,1)),
        evidence_json TEXT NOT NULL CHECK({_json("evidence_json", _EVIDENCE_BYTES)}),
        CHECK(old_execution_id<>execution_id),
        CHECK((current_owned_digest IS NULL)=(current_backup_digest IS NULL))
    ) STRICT, WITHOUT ROWID""",
    "CREATE UNIQUE INDEX database_one_restore_hold ON database_restores((1)) WHERE state='held'",
    f"""CREATE TABLE database_restore_qualifications(
        restore_id TEXT NOT NULL REFERENCES database_restores,
        maintenance_digest TEXT NOT NULL CHECK({_hex("maintenance_digest", 64)}),
        proof_digest TEXT NOT NULL CHECK({_hex("proof_digest", 64)}),
        evidence_json TEXT NOT NULL CHECK({_json("evidence_json", _EVIDENCE_BYTES)}),
        created_at TEXT NOT NULL CHECK({_time("created_at")}),
        PRIMARY KEY(restore_id,maintenance_digest,proof_digest)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE database_restore_jobs(
        restore_id TEXT NOT NULL REFERENCES database_restores,
        job_id TEXT NOT NULL REFERENCES jobs(job_id),
        original_state TEXT NOT NULL
            CHECK(original_state IN ('queued','running','cancel_requested','needs_attention')),
        intent_digest TEXT NOT NULL CHECK({_hex("intent_digest", 64)}),
        state_version INTEGER NOT NULL CHECK(state_version BETWEEN 1 AND {_SAFE_INTEGER}),
        snapshot_json TEXT NOT NULL CHECK({_json("snapshot_json", _EVIDENCE_BYTES)}),
        PRIMARY KEY(restore_id,job_id)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE database_restore_decisions(
        restore_id TEXT NOT NULL,
        job_id TEXT NOT NULL,
        decision_number INTEGER NOT NULL CHECK(decision_number BETWEEN 1 AND {_SAFE_INTEGER}),
        disposition TEXT NOT NULL CHECK(disposition IN ('queued_safe','attention')),
        maintenance_digest TEXT NOT NULL CHECK({_hex("maintenance_digest", 64)}),
        proof_digest TEXT NOT NULL CHECK({_hex("proof_digest", 64)}),
        evidence_digest TEXT NOT NULL CHECK({_hex("evidence_digest", 64)}),
        evidence_json TEXT NOT NULL CHECK({_json("evidence_json", _EVIDENCE_BYTES)}),
        created_at TEXT NOT NULL CHECK({_time("created_at")}),
        PRIMARY KEY(restore_id,job_id,decision_number),
        FOREIGN KEY(restore_id,job_id) REFERENCES database_restore_jobs
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE database_restore_completions(
        restore_id TEXT PRIMARY KEY REFERENCES database_restores,
        current_backup_digest TEXT NOT NULL CHECK({_hex("current_backup_digest", 64)}),
        owned_digest TEXT NOT NULL CHECK({_hex("owned_digest", 64)}),
        artifact_digest TEXT NOT NULL CHECK({_hex("artifact_digest", 64)}),
        maintenance_digest TEXT NOT NULL CHECK({_hex("maintenance_digest", 64)}),
        proof_digest TEXT NOT NULL CHECK({_hex("proof_digest", 64)}),
        evidence_json TEXT NOT NULL CHECK({_json("evidence_json", _EVIDENCE_BYTES)}),
        completed_at TEXT NOT NULL CHECK({_time("completed_at")})
    ) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER database_restore_begin BEFORE INSERT ON database_restores
        WHEN NEW.state<>'held' OR NEW.sealed<>0
            OR NEW.claim_highwater<(SELECT claim_epoch FROM execution_control WHERE singleton=1)
            OR NEW.claim_highwater<COALESCE((SELECT MAX(epoch) FROM job_attempts),0)
            OR NEW.expected_jobs<>(SELECT COUNT(*) FROM jobs WHERE """
    + _NONTERMINAL
    + """ )
            OR NOT EXISTS(SELECT 1 FROM execution_control c JOIN authority_state a
                WHERE c.singleton=1 AND a.singleton=1 AND c.execution_id=NEW.old_execution_id
                    AND a.generation=NEW.generation
            AND a.phase='restore_paused' AND a.admission_frozen=1)
        BEGIN SELECT RAISE(ABORT,'restore begins held from the exact existing authority'); END""",
    """CREATE TRIGGER database_restore_job_scope BEFORE INSERT ON database_restore_jobs
        WHEN NOT EXISTS(SELECT 1 FROM database_restores r JOIN jobs j
            WHERE r.restore_id=NEW.restore_id AND r.sealed=0 AND r.state='held'
                AND j.job_id=NEW.job_id AND j.state=NEW.original_state
                AND j.intent_digest=NEW.intent_digest AND j.state_version=NEW.state_version
                AND j."""
    + _NONTERMINAL
    + """
                AND json_extract(NEW.snapshot_json,'$.job_id')=j.job_id
                AND json_extract(NEW.snapshot_json,'$.intent_digest')=j.intent_digest)
        BEGIN SELECT RAISE(ABORT,'restore holds every exact original nonterminal scope'); END""",
    """CREATE TRIGGER database_restore_decision_scope BEFORE INSERT ON database_restore_decisions
        WHEN NOT EXISTS(SELECT 1 FROM database_restores r JOIN database_restore_jobs h
            USING(restore_id) JOIN jobs j ON j.job_id=h.job_id
            WHERE r.restore_id=NEW.restore_id AND h.job_id=NEW.job_id
                AND r.state='held' AND r.sealed=1
                AND NEW.decision_number=COALESCE((SELECT MAX(x.decision_number)+1
                    FROM database_restore_decisions x
                    WHERE x.restore_id=NEW.restore_id AND x.job_id=NEW.job_id),1)
                AND EXISTS(SELECT 1 FROM database_restore_qualifications q
                    WHERE q.restore_id=r.restore_id AND q.maintenance_digest=NEW.maintenance_digest
                        AND q.proof_digest=NEW.proof_digest)
                AND json_extract(NEW.evidence_json,'$.job_id')=NEW.job_id
                AND json_extract(NEW.evidence_json,'$.intent_digest')=h.intent_digest
                AND (NEW.disposition='attention' OR
                    (r.current_owned_digest IS r.snapshot_owned_digest
                    AND r.current_backup_digest IS NOT NULL AND h.original_state='queued'
                    AND j.state='queued' AND j.state_version=h.state_version
                    AND j.intent_digest=h.intent_digest
                    AND NOT EXISTS(SELECT 1 FROM job_attempts x WHERE x.job_id=j.job_id)
                    AND json_extract(NEW.evidence_json,'$.kind')='current_authority_queued'
                    AND
            json_extract(NEW.evidence_json,'$.current_backup_digest')=r.current_backup_digest)))
        BEGIN SELECT RAISE(ABORT,'restore release requires exact current authority and artifact
            proof'); END""",
    """CREATE TRIGGER database_restore_completion_scope BEFORE INSERT ON
            database_restore_completions
        WHEN NOT EXISTS(SELECT 1 FROM database_restores r WHERE r.restore_id=NEW.restore_id
            AND r.state='held' AND r.sealed=1 AND r.current_backup_digest=NEW.current_backup_digest
            AND r.current_owned_digest=r.snapshot_owned_digest
            AND r.snapshot_owned_digest=NEW.owned_digest
            AND EXISTS(SELECT 1 FROM database_restore_qualifications q
                WHERE q.restore_id=r.restore_id AND q.maintenance_digest=NEW.maintenance_digest
                    AND q.proof_digest=NEW.proof_digest)
            AND NOT EXISTS(SELECT 1 FROM database_restore_jobs h LEFT JOIN
            database_restore_decisions d
                ON d.restore_id=h.restore_id AND d.job_id=h.job_id
                    AND d.decision_number=(SELECT MAX(x.decision_number)
                        FROM database_restore_decisions x
                        WHERE x.restore_id=h.restore_id AND x.job_id=h.job_id)
                WHERE h.restore_id=r.restore_id
                    AND (d.disposition IS NULL OR d.disposition<>'queued_safe')))
        BEGIN SELECT RAISE(ABORT,'complete owned state and every restored scope must
            reconcile'); END""",
    """CREATE TRIGGER database_restore_update BEFORE UPDATE ON database_restores
        WHEN NEW.restore_id IS NOT OLD.restore_id OR NEW.generation IS NOT OLD.generation
            OR NEW.backup_digest IS NOT OLD.backup_digest
            OR NEW.selection_digest IS NOT OLD.selection_digest
            OR NEW.old_execution_id IS NOT OLD.old_execution_id
            OR NEW.execution_id IS NOT OLD.execution_id
            OR NEW.claim_highwater IS NOT OLD.claim_highwater
            OR NEW.maintenance_digest IS NOT OLD.maintenance_digest
            OR NEW.proof_digest IS NOT OLD.proof_digest
            OR NEW.snapshot_owned_digest IS NOT OLD.snapshot_owned_digest
            OR NEW.current_owned_digest IS NOT OLD.current_owned_digest
            OR NEW.current_backup_digest IS NOT OLD.current_backup_digest
            OR NEW.expected_jobs IS NOT OLD.expected_jobs OR NEW.created_at IS NOT OLD.created_at
            OR NEW.evidence_json IS NOT OLD.evidence_json OR NEW.sealed<OLD.sealed
            OR (NEW.sealed<>OLD.sealed AND (NEW.sealed<>1 OR NEW.state<>'held'
                OR NOT EXISTS(SELECT 1 FROM execution_control c WHERE
            c.execution_id=NEW.execution_id
                    AND c.claim_epoch=NEW.claim_highwater AND c.mode='paused')
                OR (SELECT COUNT(*) FROM database_restore_jobs h WHERE
            h.restore_id=NEW.restore_id)<>NEW.expected_jobs))
            OR (NEW.state<>OLD.state AND (OLD.state<>'held' OR NEW.state<>'reconciled'
                OR NOT EXISTS(SELECT 1 FROM database_restore_completions c WHERE
            c.restore_id=NEW.restore_id)))
        BEGIN SELECT RAISE(ABORT,'restore history and holds are permanent'); END""",
    "DROP TRIGGER execution_control_owner",
    f"""CREATE TRIGGER execution_control_owner BEFORE UPDATE ON execution_control
        WHEN NEW.singleton IS NOT OLD.singleton OR NEW.current_incarnation_id IS NULL
            OR NOT EXISTS(SELECT 1 FROM execution_incarnations
                WHERE incarnation_id=NEW.current_incarnation_id AND role='controller')
            OR (NEW.execution_id IS NOT OLD.execution_id AND NOT {_ROTATION})
            OR (NEW.claim_epoch<>OLD.claim_epoch AND NOT {_ROTATION}
                AND (NEW.claim_epoch<>OLD.claim_epoch+1 OR NEW.mode<>'running'
                    OR NOT EXISTS(SELECT 1 FROM job_attempts a
                        WHERE a.execution_id=NEW.execution_id AND a.epoch=NEW.claim_epoch
                            AND a.controller_incarnation_id=NEW.current_incarnation_id
            AND a.claim_sealed=0)))
        BEGIN SELECT RAISE(ABORT,'execution control preserves claim or exact sealed restore');
            END""",
    """CREATE TRIGGER database_restore_running BEFORE UPDATE ON execution_control
        WHEN NEW.mode='running' AND EXISTS(SELECT 1 FROM database_restores WHERE state='held')
        BEGIN SELECT RAISE(ABORT,'restore reconciliation holds execution'); END""",
    """CREATE TRIGGER database_restore_claim BEFORE INSERT ON job_attempts
        WHEN EXISTS(SELECT 1 FROM database_restores WHERE state='held')
        BEGIN SELECT RAISE(ABORT,'restore reconciliation holds claims'); END""",
    """CREATE TRIGGER database_restore_authority_release BEFORE UPDATE ON authority_state
        WHEN NEW.admission_frozen=0 AND EXISTS(SELECT 1 FROM database_restores WHERE state='held')
        BEGIN SELECT RAISE(ABORT,'restore reconciliation holds all admission'); END""",
    *tuple(
        _no_replacement(table, key)
        for table, key in (
            ("database_restores", "restore_id=NEW.restore_id"),
            ("database_restore_jobs", "restore_id=NEW.restore_id AND job_id=NEW.job_id"),
            (
                "database_restore_decisions",
                (
                    "restore_id=NEW.restore_id AND job_id=NEW.job_id AND "
                    "decision_number=NEW.decision_number"
                ),
            ),
            ("database_restore_completions", "restore_id=NEW.restore_id"),
            (
                "database_restore_qualifications",
                (
                    "restore_id=NEW.restore_id AND "
                    "maintenance_digest=NEW.maintenance_digest AND proof_digest=NEW.proof_digest"
                ),
            ),
        )
    ),
    *tuple(
        f"CREATE TRIGGER {table}_{verb.lower()} BEFORE {verb} ON {table} "
        "BEGIN SELECT RAISE(ABORT,'immutable restore evidence'); END"
        for table in (
            "database_restore_jobs",
            "database_restore_decisions",
            "database_restore_completions",
            "database_restore_qualifications",
        )
        for verb in ("UPDATE", "DELETE")
    ),
    """CREATE TRIGGER database_restore_no_delete BEFORE DELETE ON database_restores
        BEGIN SELECT RAISE(ABORT,'permanent restore lineage'); END""",
)
