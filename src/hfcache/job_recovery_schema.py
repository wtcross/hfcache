"""Appended bounded recovery, action and immutable source authority (INV-025).

The first eight migrations remain byte-identical. A stopped process fact does
not qualify escaped descendants or reconcile storage; those remain protected
controller duties before it records a recovery decision.
"""


# Fixed schema fragments never contain caller-supplied SQL identifiers.
# ruff: noqa: S608

from hfcache.job_attempt_schema import JOB_ATTEMPT_SCHEMA, _json, _no_replacement, _time
from hfcache.job_schema import _principal, _retain
from hfcache.read_projection_schema import _hex

MAX_ATTEMPTS = 3
MAX_RECOVERY_BYTES = 256 * 1024

_ACTIONS = (
    "ALTER TABLE jobs ADD COLUMN retry_source_job_id TEXT REFERENCES jobs(job_id)",
    "DROP INDEX jobs_queued_intent",
    """CREATE UNIQUE INDEX jobs_queued_intent ON jobs(
        principal_method,principal_class,principal_subject,command,intent_digest)
        WHERE state='queued' AND cancellation_requested=0 AND admission_sealed=1
            AND retry_source_job_id IS NULL""",
    """CREATE TRIGGER retry_source_identity BEFORE UPDATE OF retry_source_job_id ON jobs
        WHEN NEW.retry_source_job_id IS NOT OLD.retry_source_job_id
        BEGIN SELECT RAISE(ABORT,'immutable derived retry source'); END""",
    f"""CREATE TABLE job_action_bindings(
        action_id TEXT NOT NULL UNIQUE CHECK({_hex("action_id", 32)}),
        principal_method TEXT NOT NULL CHECK(principal_method IN ('bearer','basic')),
        principal_class TEXT NOT NULL CHECK(principal_class IN ('rest-reader','rest-writer')),
        principal_subject TEXT NOT NULL CHECK(length(principal_subject) BETWEEN 1 AND 128),
        action TEXT NOT NULL CHECK(action IN ('cancel','retry')),
        key_digest TEXT NOT NULL CHECK({_hex("key_digest", 64)}),
        request_digest TEXT NOT NULL CHECK({_hex("request_digest", 64)}),
        job_id TEXT NOT NULL REFERENCES jobs(job_id),
        result_job_id TEXT REFERENCES jobs(job_id),
        created_at TEXT NOT NULL CHECK({_time("created_at")}),
        CHECK((action='cancel' AND result_job_id IS NULL)
            OR (action='retry' AND result_job_id IS NOT NULL AND result_job_id<>job_id)),
        CHECK({_principal()}),
        PRIMARY KEY(principal_method,principal_class,principal_subject,action,key_digest)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_retry_sources(
        job_id TEXT PRIMARY KEY REFERENCES jobs(job_id),
        source_job_id TEXT NOT NULL REFERENCES jobs(job_id),
        source_intent_digest TEXT NOT NULL CHECK({_hex("source_intent_digest", 64)}),
        created_at TEXT NOT NULL CHECK({_time("created_at")}),
        CHECK(job_id<>source_job_id),
        UNIQUE(job_id,source_job_id)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_retry_items(
        job_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 0 AND 99),
        source_job_id TEXT NOT NULL,
        source_ordinal INTEGER NOT NULL CHECK(source_ordinal BETWEEN 0 AND 99),
        commit_sha TEXT NOT NULL CHECK({_hex("commit_sha", 40)}),
        repository_key INTEGER NOT NULL,
        configuration_version INTEGER NOT NULL,
        PRIMARY KEY(job_id,ordinal),
        UNIQUE(job_id,source_ordinal),
        FOREIGN KEY(job_id,source_job_id) REFERENCES job_retry_sources(job_id,source_job_id),
        FOREIGN KEY(source_job_id,source_ordinal) REFERENCES job_items(job_id,ordinal),
        FOREIGN KEY(job_id,ordinal) REFERENCES job_items(job_id,ordinal)
            DEFERRABLE INITIALLY DEFERRED,
        FOREIGN KEY(repository_key,configuration_version) REFERENCES library_versions
    ) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER retry_source_scope BEFORE INSERT ON job_retry_sources
        WHEN NOT EXISTS(SELECT 1 FROM jobs child JOIN jobs source
            ON source.job_id=NEW.source_job_id
            JOIN job_specifications original ON original.job_id=source.job_id
            WHERE child.job_id=NEW.job_id AND child.admission_sealed=0
                AND child.retry_source_job_id=source.job_id
                AND child.state='queued' AND child.command='sync' AND source.command='sync'
                AND source.state='failed' AND source.admission_sealed=1
                AND source.intent_digest=NEW.source_intent_digest
                AND original.intent_digest=NEW.source_intent_digest
                AND child.target_id=source.target_id
                AND child.authority_digest=source.authority_digest
                AND child.policy_version=source.policy_version
                AND EXISTS(SELECT 1 FROM job_attempts a JOIN job_attempt_results ar
                    ON ar.attempt_id=a.attempt_id JOIN job_worker_messages m
                    ON m.attempt_id=a.attempt_id AND m.kind='outcome'
                    WHERE a.job_id=source.job_id AND a.claim_sealed=1
                        AND a.state IN ('failed','stopped') AND ar.exit_code<>0
                        AND json_extract(m.payload_json,'$.envelope')=ar.result))
        BEGIN SELECT RAISE(ABORT,'retry requires exact historical failed intent'); END""",
    """CREATE TRIGGER retry_item_scope BEFORE INSERT ON job_retry_items
        WHEN NOT EXISTS(SELECT 1 FROM job_retry_sources link JOIN jobs child
            ON child.job_id=link.job_id JOIN job_items source
            ON source.job_id=link.source_job_id
            WHERE link.job_id=NEW.job_id AND link.source_job_id=NEW.source_job_id
                AND child.admission_sealed=0 AND NEW.ordinal<child.item_count
                AND source.ordinal=NEW.source_ordinal AND source.state='failed'
                AND source.commit_sha=NEW.commit_sha
                AND source.repository_key=NEW.repository_key
                AND source.configuration_version=NEW.configuration_version
                AND EXISTS(SELECT 1 FROM job_attempts a JOIN job_attempt_work work
                    ON work.attempt_id=a.attempt_id JOIN job_attempt_results ar
                    ON ar.attempt_id=a.attempt_id JOIN job_worker_messages m
                    ON m.attempt_id=a.attempt_id AND m.kind='outcome',
                    json_each(work.work_json,'$.selected_ordinals') selected,
                    json_each(ar.result,'$.data.repositories') result
                    JOIN repositories repository ON repository.repository_key=source.repository_key
                    WHERE a.job_id=source.job_id AND a.claim_sealed=1
                        AND a.state IN ('failed','stopped') AND ar.exit_code<>0
                        AND json_extract(m.payload_json,'$.envelope')=ar.result
                        AND selected.value=source.ordinal
                        AND result.value->>'repository_type'=repository.repository_type
                        AND result.value->>'repository_id'=repository.repository_id
                        AND result.value->>'status'='failed'
                        AND result.value->>'resolved_commit_sha'=source.commit_sha
                        AND json_array_length(result.value,'$.errors')>0))
        BEGIN SELECT RAISE(ABORT,
            'retry item requires exact failed version and resolved SHA'); END""",
    """CREATE TRIGGER retry_seed_scope BEFORE INSERT ON job_items
        WHEN (NEW.commit_sha IS NOT NULL OR EXISTS(SELECT 1 FROM job_retry_sources
                WHERE job_id=NEW.job_id)) AND NOT EXISTS(
            SELECT 1 FROM job_retry_items source WHERE source.job_id=NEW.job_id
                AND source.ordinal=NEW.ordinal AND source.commit_sha=NEW.commit_sha
                AND source.repository_key=NEW.repository_key
                AND source.configuration_version=NEW.configuration_version)
        BEGIN SELECT RAISE(ABORT,'seeded resolution requires immutable retry source'); END""",
    """CREATE TRIGGER retry_seal_scope BEFORE INSERT ON job_admission_seals
        WHEN (EXISTS(SELECT 1 FROM jobs WHERE job_id=NEW.job_id AND retry_source_job_id IS NOT NULL)
            AND NOT EXISTS(SELECT 1 FROM job_retry_sources link JOIN jobs child ON
                child.job_id=link.job_id
                WHERE child.job_id=NEW.job_id AND child.retry_source_job_id=link.source_job_id))
            OR (EXISTS(SELECT 1 FROM job_retry_sources WHERE job_id=NEW.job_id)
            AND ((SELECT count(*) FROM job_retry_items WHERE job_id=NEW.job_id)
                <>(SELECT item_count FROM jobs WHERE job_id=NEW.job_id)
                OR NOT EXISTS(SELECT 1 FROM job_items WHERE job_id=NEW.job_id)))
        BEGIN SELECT RAISE(ABORT,'retry admission requires every frozen source pin'); END""",
    """CREATE TRIGGER action_result_scope BEFORE INSERT ON job_action_bindings
        WHEN NEW.action='retry' AND NOT EXISTS(SELECT 1 FROM job_retry_sources
            WHERE job_id=NEW.result_job_id AND source_job_id=NEW.job_id)
        BEGIN SELECT RAISE(ABORT,'retry action differs from its admitted source'); END""",
    *(
        statement
        for table in ("job_action_bindings", "job_retry_sources", "job_retry_items")
        for statement in _retain(table)
    ),
    _no_replacement(
        "job_action_bindings",
        "action_id=NEW.action_id OR "
        "(principal_method=NEW.principal_method AND principal_class=NEW.principal_class "
        "AND principal_subject=NEW.principal_subject AND action=NEW.action "
        "AND key_digest=NEW.key_digest)",
    ),
    _no_replacement("job_retry_sources", "job_id=NEW.job_id"),
    _no_replacement("job_retry_items", "job_id=NEW.job_id AND ordinal=NEW.ordinal"),
)


def _attempt_schema() -> tuple[str, ...]:
    original = next(
        statement
        for statement in JOB_ATTEMPT_SCHEMA
        if statement.startswith("CREATE TABLE job_attempts(")
    )
    replacement = original.replace(
        "job_id TEXT NOT NULL UNIQUE REFERENCES jobs(job_id)",
        "job_id TEXT NOT NULL REFERENCES jobs(job_id)",
    ).replace("CHECK(attempt_number=1)", "CHECK(attempt_number BETWEEN 1 AND 3)")
    return (
        "PRAGMA defer_foreign_keys=ON",
        "CREATE TABLE job_attempts_saved9 AS SELECT * FROM job_attempts",
        "DROP TABLE job_attempts",
        replacement,
        "INSERT INTO job_attempts SELECT * FROM job_attempts_saved9",
        "DROP TABLE job_attempts_saved9",
        "CREATE UNIQUE INDEX job_attempt_number ON job_attempts(job_id,attempt_number)",
        *(
            statement
            for statement in JOB_ATTEMPT_SCHEMA
            if (
                (statement.startswith("CREATE TRIGGER ") and " ON job_attempts" in statement)
                or statement.startswith(
                    (
                        "CREATE UNIQUE INDEX one_active_archive_workflow ",
                        "CREATE INDEX attempt_job_history ",
                    )
                )
            )
        ),
    )


_RECOVERY = (
    f"""CREATE TABLE job_operation_stops(
        attempt_id TEXT PRIMARY KEY REFERENCES job_attempts,
        message_id TEXT NOT NULL UNIQUE REFERENCES job_worker_messages(message_id),
        result_digest TEXT NOT NULL CHECK({_hex("result_digest", 64)}),
        observed_at TEXT NOT NULL CHECK({_time("observed_at")})
    ) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER operation_stop_scope BEFORE INSERT ON job_operation_stops
        WHEN NOT EXISTS(SELECT 1 FROM job_attempts a JOIN job_attempt_results r
            USING(attempt_id) JOIN job_worker_messages m USING(attempt_id)
            WHERE a.attempt_id=NEW.attempt_id AND a.claim_sealed=1
                AND m.message_id=NEW.message_id AND m.kind='outcome'
                AND m.sequence=a.last_sequence AND m.received_at=NEW.observed_at
                AND json_extract(m.payload_json,'$.envelope')=r.result
                AND r.digest=NEW.result_digest)
        BEGIN SELECT RAISE(ABORT,'operation stop requires original joined outcome'); END""",
    f"""CREATE TABLE job_attempt_work(
        attempt_id TEXT PRIMARY KEY REFERENCES job_attempts,
        work_json TEXT NOT NULL CHECK({_json("work_json", 8192)}),
        work_digest TEXT CHECK(work_digest IS NULL OR {_hex("work_digest", 64)})
    ) STRICT, WITHOUT ROWID""",
    """INSERT INTO job_attempt_work SELECT a.attempt_id,
        json_object('schema_version',1,'command',a.command,'selected_ordinals',
            CASE WHEN a.command='sync' THEN json((SELECT json_group_array(ordinal)
                FROM (SELECT ordinal FROM job_items WHERE job_id=a.job_id ORDER BY ordinal)))
                ELSE NULL END),
        NULL FROM job_attempts a""",
    f"""CREATE TABLE job_joined_retries(
        attempt_id TEXT PRIMARY KEY REFERENCES job_attempts,
        failed_ordinals_json TEXT NOT NULL CHECK(json_valid(failed_ordinals_json)
            AND json_type(failed_ordinals_json)='array'
            AND json_array_length(failed_ordinals_json) BETWEEN 1 AND 100),
        result_digest TEXT NOT NULL CHECK({_hex("result_digest", 64)}),
        created_at TEXT NOT NULL CHECK({_time("created_at")})
    ) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER joined_retry_scope BEFORE INSERT ON job_joined_retries
        WHEN NOT EXISTS(SELECT 1 FROM job_attempts a JOIN job_attempt_results ar USING(attempt_id)
            JOIN job_operation_stops stop USING(attempt_id)
            WHERE a.attempt_id=NEW.attempt_id AND a.command='sync' AND a.attempt_number<3
                AND a.claim_sealed=1 AND a.state IN ('running','stopping','uncertain')
                AND stop.result_digest=NEW.result_digest AND ar.digest=NEW.result_digest
                AND ar.exit_code<>0
                AND NOT EXISTS(SELECT 1 FROM json_each(NEW.failed_ordinals_json) selected
                    WHERE selected.type<>'integer' OR NOT EXISTS(SELECT 1 FROM job_items i
                        JOIN job_attempt_checkpoints p ON p.job_id=i.job_id AND p.ordinal=i.ordinal
                        WHERE i.job_id=a.job_id AND i.ordinal=selected.value
                            AND i.commit_sha IS NOT NULL AND p.attempt_id=a.attempt_id
                            AND p.phase='failed' AND p.commit_sha=i.commit_sha)
                    OR EXISTS(SELECT 1 FROM json_each(NEW.failed_ordinals_json) old
                        WHERE old.key<selected.key AND old.value>=selected.value)
                    OR EXISTS(SELECT 1 FROM job_attempt_checkpoints p
                        WHERE p.attempt_id=a.attempt_id
                        AND p.ordinal=selected.value AND p.phase IN
                            ('prepared','publishing','reconciling','succeeded')))
                AND json_array_length(NEW.failed_ordinals_json)=(SELECT count(*)
                    FROM job_attempt_checkpoints p WHERE p.attempt_id=a.attempt_id
                        AND p.phase='failed'))
        BEGIN SELECT RAISE(ABORT,'joined retry requires exact idempotent failed scope'); END""",
    f"""CREATE TABLE job_recovery_records(
        recovery_id TEXT PRIMARY KEY CHECK({_hex("recovery_id", 32)}),
        job_id TEXT NOT NULL REFERENCES jobs(job_id),
        attempt_id TEXT NOT NULL UNIQUE REFERENCES job_attempts,
        controller_incarnation_id TEXT NOT NULL REFERENCES execution_incarnations,
        disposition TEXT NOT NULL CHECK(disposition IN ('retry_ready','adopted','cancelled')),
        stop_proof_digest TEXT NOT NULL CHECK({_hex("stop_proof_digest", 64)}),
        fencing_digest TEXT NOT NULL CHECK({_hex("fencing_digest", 64)}),
        fencing_json TEXT NOT NULL CHECK({_json("fencing_json", 8192)}),
        proof_digest TEXT NOT NULL CHECK({_hex("proof_digest", 64)}),
        proof_json TEXT NOT NULL CHECK({_json("proof_json", MAX_RECOVERY_BYTES)}),
        created_at TEXT NOT NULL CHECK({_time("created_at")}),
        UNIQUE(recovery_id,attempt_id)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_item_evidence(
        job_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL,
        attempt_id TEXT REFERENCES job_attempts,
        recovery_id TEXT REFERENCES job_recovery_records,
        state TEXT NOT NULL CHECK(state IN ('succeeded','failed','cancelled')),
        source TEXT NOT NULL CHECK(source IN
            ('original_attempt','exact_publication','no_publication')),
        commit_sha TEXT CHECK(commit_sha IS NULL OR {_hex("commit_sha", 40)}),
        publication_id TEXT CHECK(publication_id IS NULL OR {_hex("publication_id", 32)}),
        evidence_digest TEXT NOT NULL CHECK({_hex("evidence_digest", 64)}),
        evidence_json TEXT NOT NULL CHECK({_json("evidence_json", MAX_RECOVERY_BYTES)}),
        PRIMARY KEY(job_id,ordinal),
        FOREIGN KEY(job_id,ordinal) REFERENCES job_items(job_id,ordinal),
        CHECK(source<>'exact_publication' OR (attempt_id IS NOT NULL
            AND recovery_id IS NOT NULL AND commit_sha IS NOT NULL AND publication_id IS NOT NULL)),
        CHECK(source<>'original_attempt' OR attempt_id IS NOT NULL),
        CHECK(source<>'no_publication' OR publication_id IS NULL)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_aggregate_results(
        job_id TEXT PRIMARY KEY REFERENCES jobs(job_id),
        outcome_json TEXT NOT NULL CHECK({_json("outcome_json", MAX_RECOVERY_BYTES)}),
        digest TEXT NOT NULL CHECK({_hex("digest", 64)}),
        byte_count INTEGER NOT NULL CHECK(byte_count=length(CAST(outcome_json AS BLOB)))
    ) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER attempt_work_scope BEFORE INSERT ON job_attempt_work
        WHEN NEW.work_digest IS NULL OR NOT EXISTS(SELECT 1 FROM job_attempts a WHERE
            a.attempt_id=NEW.attempt_id
            AND a.claim_sealed=0 AND json_extract(NEW.work_json,'$.schema_version')=1
            AND json_extract(NEW.work_json,'$.command')=a.command
            AND CASE WHEN a.command='sync' THEN
                json_type(NEW.work_json,'$.selected_ordinals')='array'
                AND json_array_length(NEW.work_json,'$.selected_ordinals') BETWEEN 1 AND 100
                AND NOT EXISTS(SELECT 1 FROM json_each(NEW.work_json,'$.selected_ordinals') r
                    WHERE r.type<>'integer' OR NOT EXISTS(SELECT 1 FROM job_items i
                        WHERE i.job_id=a.job_id AND i.ordinal=r.value
                            AND i.state NOT IN ('succeeded','failed','cancelled'))
                        OR EXISTS(SELECT 1 FROM json_each(NEW.work_json,'$.selected_ordinals') old
                            WHERE old.key<r.key AND old.value>=r.value))
                AND json_array_length(NEW.work_json,'$.selected_ordinals')=(
                    SELECT count(*) FROM job_items i WHERE i.job_id=a.job_id
                        AND i.state NOT IN ('succeeded','failed','cancelled'))
            ELSE json_type(NEW.work_json,'$.selected_ordinals')='null' END)
        BEGIN SELECT RAISE(ABORT,'attempt work must freeze exactly unfinished scope'); END""",
    """CREATE TRIGGER claim_requires_work BEFORE INSERT ON job_attempt_seals
        WHEN NOT EXISTS(SELECT 1 FROM job_attempt_work WHERE attempt_id=NEW.attempt_id)
        BEGIN SELECT RAISE(ABORT,'claim requires immutable attempt work'); END""",
    "DROP TRIGGER attempt_begin_claimed",
    """CREATE TRIGGER attempt_begin_claimed BEFORE INSERT ON job_attempts
        WHEN NEW.state<>'claimed' OR NEW.state_version<>1 OR NEW.last_sequence<>0
            OR NEW.heartbeat_sequence<>0 OR NEW.claim_sealed<>0
            OR NEW.attempt_number<>coalesce((SELECT max(attempt_number)+1 FROM job_attempts
                WHERE job_id=NEW.job_id),1)
            OR NOT EXISTS(SELECT 1 FROM execution_control c WHERE c.singleton=1
                AND c.mode='running' AND c.current_incarnation_id=NEW.controller_incarnation_id
                AND c.execution_id=NEW.execution_id AND NEW.epoch=c.claim_epoch+1)
            OR NOT EXISTS(SELECT 1 FROM jobs j JOIN targets t ON t.target_id=j.target_id
                WHERE j.job_id=NEW.job_id AND j.state IN ('queued','needs_attention')
                    AND j.admission_sealed=1 AND j.cancellation_requested=0 AND j.history_expired=0
                    AND j.target_id=NEW.target_id AND t.archive_id=NEW.archive_id AND t.enabled=1)
            OR (NEW.attempt_number>1 AND NOT EXISTS(SELECT 1 FROM job_attempts old
                WHERE old.job_id=NEW.job_id AND old.attempt_number=NEW.attempt_number-1
                    AND old.state='stopped' AND (EXISTS(SELECT 1 FROM job_recovery_records r
                        JOIN job_stop_evidence s USING(attempt_id) WHERE r.attempt_id=old.attempt_id
                        AND r.disposition='retry_ready' AND s.proof_digest=r.stop_proof_digest)
                      OR EXISTS(SELECT 1 FROM job_joined_retries r
                        WHERE r.attempt_id=old.attempt_id))))
            OR NOT EXISTS(SELECT 1 FROM execution_incarnations i
                WHERE i.incarnation_id=NEW.worker_incarnation_id
                    AND i.role=CASE WHEN NEW.command='verify' THEN 'verifier' ELSE 'writer' END)
        BEGIN SELECT RAISE(ABORT,'replacement requires exact prior stop and effect
            reconciliation'); END""",
    "DROP TRIGGER job_attempts_no_replacement",
    _no_replacement(
        "job_attempts",
        "attempt_id=NEW.attempt_id OR epoch=NEW.epoch OR "
        "(job_id=NEW.job_id AND attempt_number=NEW.attempt_number)",
    ),
    """CREATE TRIGGER recovery_owner_scope BEFORE INSERT ON job_recovery_records
        WHEN NOT EXISTS(SELECT 1 FROM job_attempts a JOIN job_stop_evidence s
            ON s.attempt_id=a.attempt_id JOIN execution_control c ON c.singleton=1
            WHERE a.attempt_id=NEW.attempt_id AND a.job_id=NEW.job_id
                AND a.state IN ('claimed','running','stopping','uncertain')
                AND c.current_incarnation_id=NEW.controller_incarnation_id
                AND a.worker_incarnation_id=s.worker_incarnation_id
                AND s.proof_digest=NEW.stop_proof_digest AND s.descendants_stopped=1)
        BEGIN SELECT RAISE(ABORT,'recovery requires original stopped-owner evidence'); END""",
    """CREATE TRIGGER aggregate_scope BEFORE INSERT ON job_aggregate_results
        WHEN NOT EXISTS(SELECT 1 FROM jobs j WHERE j.job_id=NEW.job_id
            AND j.state NOT IN ('succeeded','failed','cancelled')
            AND json_extract(NEW.outcome_json,'$.job_id')=j.job_id
            AND json_extract(NEW.outcome_json,'$.retry_of') IS j.retry_source_job_id
            AND json_extract(NEW.outcome_json,'$.command')=j.command
            AND json_extract(NEW.outcome_json,'$.state') IN ('succeeded','failed','cancelled')
            AND json_array_length(NEW.outcome_json,'$.items')=j.item_count)
        BEGIN SELECT RAISE(ABORT,'aggregate requires the exact original job scope'); END""",
    *(
        statement
        for table in (
            "job_attempt_work",
            "job_operation_stops",
            "job_joined_retries",
            "job_recovery_records",
            "job_item_evidence",
            "job_aggregate_results",
        )
        for statement in _retain(table)
    ),
    *(
        _no_replacement(table, key)
        for table, key in (
            ("job_attempt_work", "attempt_id=NEW.attempt_id"),
            ("job_operation_stops", "attempt_id=NEW.attempt_id OR message_id=NEW.message_id"),
            ("job_joined_retries", "attempt_id=NEW.attempt_id"),
            ("job_recovery_records", "recovery_id=NEW.recovery_id OR attempt_id=NEW.attempt_id"),
            ("job_item_evidence", "job_id=NEW.job_id AND ordinal=NEW.ordinal"),
            ("job_aggregate_results", "job_id=NEW.job_id"),
        )
    ),
)


_CANCEL_SAFE_ITEMS = """NOT EXISTS(SELECT 1 FROM job_items i WHERE i.job_id=j.job_id
    AND i.state NOT IN ('succeeded','failed','cancelled') AND (
        i.state IN ('prepared','publishing','reconciling')
        OR NOT EXISTS(SELECT 1 FROM json_each(w.work_json,'$.selected_ordinals') selected
            WHERE selected.value=i.ordinal)
        OR EXISTS(SELECT 1 FROM job_attempt_checkpoints p WHERE p.attempt_id=a.attempt_id
            AND p.ordinal=i.ordinal AND p.phase IN
                ('prepared','publishing','reconciling','succeeded'))))
    AND (j.command<>'sync' OR EXISTS(SELECT 1 FROM job_items i WHERE i.job_id=j.job_id
        AND i.state NOT IN ('succeeded','failed','cancelled')))"""
_CANCEL_BASE = """j.state='needs_attention' AND j.cancellation_requested=1
    AND j.admission_sealed=1 AND j.history_expired=0 AND a.state='stopped'
    AND a.claim_sealed=1 AND a.command=j.command
    AND a.execution_id=(SELECT execution_id FROM execution_control WHERE singleton=1)
    AND a.attempt_number=(SELECT max(attempt_number) FROM job_attempts WHERE job_id=j.job_id)
    AND NOT EXISTS(SELECT 1 FROM job_attempts WHERE
        state IN ('claimed','running','stopping','uncertain'))"""
_CANCELLATIONS = (
    f"""CREATE VIEW job_cancel_sources AS
        SELECT j.job_id,a.attempt_id,'joined_retry' AS proof_kind,
            retry.result_digest AS source_digest
        FROM jobs j JOIN job_attempts a USING(job_id) JOIN job_attempt_work w USING(attempt_id)
        JOIN job_joined_retries retry USING(attempt_id)
        JOIN job_operation_stops stopped USING(attempt_id)
        JOIN job_attempt_results original USING(attempt_id)
        JOIN job_worker_messages message ON message.message_id=stopped.message_id
            AND message.attempt_id=a.attempt_id AND message.kind='outcome'
        WHERE {_CANCEL_BASE} AND {_CANCEL_SAFE_ITEMS}
            AND stopped.result_digest=retry.result_digest AND original.digest=retry.result_digest
            AND original.exit_code<>0
            AND json_extract(message.payload_json,'$.envelope')=original.result
            AND json_array_length(retry.failed_ordinals_json)=(SELECT count(*)
                FROM job_items i WHERE i.job_id=j.job_id
                    AND i.state NOT IN ('succeeded','failed','cancelled'))
            AND NOT EXISTS(SELECT 1 FROM job_items i WHERE i.job_id=j.job_id
                AND i.state NOT IN ('succeeded','failed','cancelled')
                AND NOT EXISTS(SELECT 1 FROM json_each(retry.failed_ordinals_json) selected
                    WHERE selected.value=i.ordinal))
        UNION ALL
        SELECT j.job_id,a.attempt_id,'reconciled_retry',recovery.proof_digest
        FROM jobs j JOIN job_attempts a USING(job_id) JOIN job_attempt_work w USING(attempt_id)
        JOIN job_recovery_records recovery USING(attempt_id)
        JOIN job_stop_evidence stopped USING(attempt_id)
        WHERE {_CANCEL_BASE} AND {_CANCEL_SAFE_ITEMS}
            AND recovery.disposition='retry_ready'
            AND recovery.stop_proof_digest=stopped.proof_digest
            AND stopped.worker_incarnation_id=a.worker_incarnation_id
            AND stopped.descendants_stopped=1
            AND recovery.proof_json->>'reason'='no_publication_effect'
            AND recovery.proof_json->>'domain_run_id'=a.domain_run_id
            AND recovery.proof_json->>'config_fingerprint'=a.config_fingerprint
            AND NOT EXISTS(SELECT 1 FROM json_each(recovery.proof_json,'$.publications'))""",
    f"""CREATE TABLE job_cancel_completions(
        job_id TEXT PRIMARY KEY REFERENCES jobs(job_id),
        attempt_id TEXT NOT NULL UNIQUE REFERENCES job_attempts,
        action_id TEXT NOT NULL REFERENCES job_action_bindings(action_id),
        proof_kind TEXT NOT NULL CHECK(proof_kind IN ('joined_retry','reconciled_retry')),
        source_digest TEXT NOT NULL CHECK({_hex("source_digest", 64)}),
        completed_at TEXT NOT NULL CHECK({_time("completed_at")})
    ) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER cancel_completion_scope BEFORE INSERT ON job_cancel_completions
        WHEN NOT EXISTS(SELECT 1 FROM job_cancel_sources source JOIN job_action_bindings action
            ON action.job_id=source.job_id AND action.action='cancel'
            WHERE source.job_id=NEW.job_id AND source.attempt_id=NEW.attempt_id
                AND source.proof_kind=NEW.proof_kind AND source.source_digest=NEW.source_digest
                AND action.action_id=NEW.action_id)
        BEGIN SELECT RAISE(ABORT,
            'cancellation requires exact inactive safe-operation proof'); END""",
    *_retain("job_cancel_completions"),
    _no_replacement("job_cancel_completions", "job_id=NEW.job_id OR attempt_id=NEW.attempt_id"),
)


def _scope_guards() -> tuple[str, ...]:
    """Bind legacy phase predicates to the current attempt, never an old proof."""
    statements = []
    for name in (
        "items_lifecycle",
        "item_phase_proof",
        "item_terminal_result",
        "checkpoint_terminal_result",
    ):
        original = next(
            s for s in JOB_ATTEMPT_SCHEMA if s.startswith("CREATE TRIGGER " + name + " ")
        )
        if name == "checkpoint_terminal_result":
            changed = original.replace(
                "p.job_id=NEW.job_id AND p.ordinal=NEW.ordinal",
                "p.attempt_id=NEW.attempt_id AND p.ordinal=NEW.ordinal",
            )
        else:
            if name in ("items_lifecycle", "item_phase_proof"):
                scope = (
                    "p.attempt_id=(SELECT attempt_id FROM job_attempts WHERE "
                    "job_id=OLD.job_id AND state IN "
                    "('claimed','running','stopping','uncertain'))"
                )
            else:
                scope = "p.attempt_id=a.attempt_id"
            changed = original.replace("p.job_id=OLD.job_id", scope).replace(
                "reconciled.job_id=p.job_id", "reconciled.attempt_id=p.attempt_id"
            )
            changed = changed.replace(
                "a.claim_sealed=1",
                (
                    "a.claim_sealed=1 AND a.state IN "
                    "('claimed','running','stopping','uncertain') AND "
                    "EXISTS(SELECT 1 FROM job_attempt_work "
                    "w,json_each(w.work_json,'$.selected_ordinals') selected "
                    "WHERE w.attempt_id=a.attempt_id AND "
                    "selected.value=OLD.ordinal)"
                ),
            )
            changed = changed.replace(
                "WHEN NEW.state<>OLD.state AND",
                (
                    "WHEN NEW.state<>OLD.state AND NOT EXISTS(SELECT 1 FROM "
                    "job_item_evidence e WHERE e.job_id=OLD.job_id AND "
                    "e.ordinal=OLD.ordinal AND e.state=NEW.state AND "
                    "e.commit_sha IS NEW.commit_sha) AND"
                ),
                1,
            )
        statements.extend(("DROP TRIGGER " + name, changed))
    return tuple(statements)


def _attempt_lifecycle() -> tuple[str, ...]:
    original = next(
        s for s in JOB_ATTEMPT_SCHEMA if s.startswith("CREATE TRIGGER attempt_lifecycle ")
    )
    start = original.index("            OR (NEW.state IN ('succeeded','failed')")
    end = original.index("        BEGIN SELECT RAISE")
    terminal = """            OR (NEW.state IN ('succeeded','failed') AND NOT EXISTS(
                SELECT 1 FROM jobs j JOIN job_attempt_results ar ON ar.attempt_id=OLD.attempt_id
                JOIN job_operation_stops stop ON stop.attempt_id=OLD.attempt_id
                WHERE j.job_id=OLD.job_id AND j.state=NEW.state AND stop.result_digest=ar.digest
                    AND ((NEW.state='succeeded' AND ar.exit_code=0) OR
                        (NEW.state='failed' AND ar.exit_code<>0))
                    AND ((EXISTS(SELECT 1 FROM job_results r WHERE r.job_id=j.job_id
                        AND r.result=ar.result AND r.digest=ar.digest
                            AND r.byte_count=ar.byte_count)
                        AND json_extract(j.terminal_summary,'$.domain_run_id') IS ar.domain_run_id
                        AND json_extract(j.terminal_summary,'$.exit_code') IS ar.exit_code
                        AND json_extract(j.terminal_summary,'$.result_digest') IS ar.digest)
                      OR EXISTS(SELECT 1 FROM job_aggregate_results aggregate
                        WHERE aggregate.job_id=j.job_id AND
                            aggregate.digest=json_extract(j.terminal_summary,'$.reconciliation_digest')))
                    AND (OLD.command<>'verify' OR NEW.state='failed' OR EXISTS(
                        SELECT 1 FROM job_attempt_checkpoints p WHERE
                            p.attempt_id=OLD.attempt_id AND
                            p.phase='verifying'))
                    AND NOT EXISTS(SELECT 1 FROM job_items i WHERE i.job_id=OLD.job_id
                        AND i.state NOT IN ('succeeded','failed','cancelled'))))"""
    prefix = original[:start].replace("OR NEW.state_version", "OR NEW.state_version")
    prefix = prefix.replace(
        "NOT (",
        "NOT ((NEW.state='stopped' AND EXISTS(SELECT 1 FROM job_"
        "joined_retries WHERE attempt_id=OLD.attempt_id)) OR (",
        1,
    )
    prefix = prefix.replace("OR NEW.state_version", ") OR NEW.state_version", 1)
    prefix = prefix.replace(
        "OR (NEW.state='stopped' AND NOT EXISTS(",
        "OR (NEW.state='stopped' AND NOT EXISTS(SELECT 1 FROM jo"
        "b_joined_retries WHERE attempt_id=OLD.attempt_id) AND N"
        "OT EXISTS(",
    )
    return ("DROP TRIGGER attempt_lifecycle", prefix + terminal + original[end:])


_GUARDS = (
    "DROP TRIGGER item_execution_scope",
    """CREATE TRIGGER item_execution_scope BEFORE UPDATE OF state,commit_sha ON job_items
        WHEN (NEW.state<>OLD.state OR NEW.commit_sha IS NOT OLD.commit_sha) AND NOT (
            EXISTS(SELECT 1 FROM job_attempts a JOIN job_attempt_work w USING(attempt_id),
                json_each(w.work_json,'$.selected_ordinals') selected
                WHERE a.job_id=OLD.job_id AND a.command='sync' AND a.claim_sealed=1
                    AND a.state IN ('claimed','running','stopping','uncertain')
                    AND selected.value=OLD.ordinal)
            OR EXISTS(SELECT 1 FROM job_item_evidence e WHERE e.job_id=OLD.job_id
                AND e.ordinal=OLD.ordinal AND e.state=NEW.state AND e.commit_sha IS NEW.commit_sha)
            OR (NEW.state='cancelled' AND OLD.state='queued' AND NEW.commit_sha IS OLD.commit_sha
                AND EXISTS(SELECT 1 FROM jobs j JOIN job_action_bindings b ON b.job_id=j.job_id
                    WHERE j.job_id=OLD.job_id AND j.cancellation_requested=1 AND b.action='cancel'
                        AND NOT EXISTS(SELECT 1 FROM job_attempts WHERE job_id=j.job_id))))
        BEGIN SELECT RAISE(ABORT,'item requires exact current work or recovery evidence'); END""",
    """CREATE TRIGGER evidence_scope BEFORE INSERT ON job_item_evidence
        WHEN NOT EXISTS(SELECT 1 FROM job_items i JOIN job_attempts a ON a.job_id=i.job_id
            JOIN job_attempt_work w
                USING(attempt_id),json_each(w.work_json,'$.selected_ordinals')
                selected
            WHERE i.job_id=NEW.job_id AND i.ordinal=NEW.ordinal AND selected.value=i.ordinal
                AND a.attempt_id=NEW.attempt_id AND a.claim_sealed=1
                AND i.commit_sha IS NEW.commit_sha
                AND ((NEW.source='original_attempt' AND EXISTS(SELECT 1 FROM
                    job_attempt_checkpoints p
                    JOIN job_attempt_results r USING(attempt_id)
                    WHERE p.attempt_id=a.attempt_id AND p.ordinal=i.ordinal AND p.phase=NEW.state
                        AND p.publication_id IS NEW.publication_id AND
                            p.evidence_json=NEW.evidence_json))
                  OR (NEW.source='no_publication' AND NEW.state='cancelled'
                    AND NEW.recovery_id IS NULL AND EXISTS(SELECT 1 FROM job_cancel_completions c
                        WHERE c.job_id=i.job_id AND c.attempt_id=a.attempt_id
                            AND NEW.evidence_json->>'source_digest'=c.source_digest
                            AND NEW.evidence_json->>'proof_kind'=c.proof_kind
                            AND NEW.evidence_json->>'action_id'=c.action_id
                            AND NEW.evidence_json->>'ordinal'=i.ordinal))
                  OR (NEW.source IN ('exact_publication','no_publication') AND EXISTS(
                    SELECT 1 FROM job_recovery_records recovery WHERE
                        recovery.recovery_id=NEW.recovery_id
                        AND recovery.attempt_id=a.attempt_id
                        AND recovery.disposition IN ('adopted','cancelled')
                        AND ((NEW.source='no_publication' AND (
                            (NEW.state='cancelled' AND recovery.disposition='cancelled'
                                AND recovery.proof_json->>'reason' IN
                                    ('no_publication_effect','cancelled_no_publication_cleanup_pending'))
                            OR (NEW.state='failed' AND recovery.disposition='adopted'
                                AND ((a.attempt_number=3 AND
                                    recovery.proof_json->>'reason'='no_publication_effect')
                                  OR (json_extract(recovery.proof_json,'$.report.exit_code')<>0
                                    AND NOT EXISTS(SELECT 1 FROM
                                        json_each(recovery.proof_json,'$.publications') p
                                        WHERE p.value->>'ordinal'=i.ordinal)
                                    AND (NOT EXISTS(SELECT 1 FROM
                                        json_each(recovery.proof_json,'$.report.repositories') r
                                        JOIN repositories repo
                                            ON repo.repository_key=i.repository_key
                                        WHERE r.value->>'repository_type'=repo.repository_type
                                            AND r.value->>'repository_id'=repo.repository_id)
                                      OR EXISTS(SELECT 1 FROM
                                        json_each(recovery.proof_json,'$.report.repositories') r
                                        JOIN repositories repo
                                            ON repo.repository_key=i.repository_key
                                        WHERE r.value->>'repository_type'=repo.repository_type
                                            AND r.value->>'repository_id'=repo.repository_id
                                            AND r.value->>'status'='failed'
                                            AND json_array_length(r.value,'$.errors')>0
                                            AND r.value->>'publication_id' IS NULL)))))))
                          OR (NEW.state='succeeded' AND EXISTS(
                            SELECT 1 FROM json_each(recovery.proof_json,'$.publications') p,
                                json_each(recovery.proof_json,'$.report.repositories') r
                            JOIN repositories repository
                                ON repository.repository_key=i.repository_key
                            WHERE p.value->>'ordinal'=i.ordinal
                                AND p.value->>'commit_sha'=NEW.commit_sha
                                AND p.value->>'publication_id'=NEW.publication_id
                                AND r.value->>'repository_type'=repository.repository_type
                                AND r.value->>'repository_id'=repository.repository_id
                                AND r.value->>'resolved_commit_sha'=NEW.commit_sha
                                AND r.value->>'publication_id'=NEW.publication_id
                                AND r.value->>'status' IN ('published','completed_with_warnings',
                                    'skipped','ref_moved_to_retained_revision'))))))))
        BEGIN SELECT RAISE(ABORT,
            'item provenance lacks its exact original or recovery scope'); END""",
    """CREATE TRIGGER reconciled_terminal_scope BEFORE UPDATE OF state,terminal_summary ON jobs
        WHEN NEW.state IN ('succeeded','failed','cancelled')
            AND json_extract(NEW.terminal_summary,'$.reconciliation_digest') IS NOT NULL
            AND NOT EXISTS(SELECT 1 FROM job_aggregate_results r WHERE r.job_id=NEW.job_id
                AND r.digest=json_extract(NEW.terminal_summary,'$.reconciliation_digest')
                AND json_extract(r.outcome_json,'$.state')=NEW.state
                AND json_extract(r.outcome_json,'$.completed_at')=NEW.terminal_at
                AND json_type(NEW.terminal_summary,'$.domain_run_id')='null'
                AND json_type(NEW.terminal_summary,'$.exit_code')='null'
                AND json_type(NEW.terminal_summary,'$.result_digest')='null')
        BEGIN SELECT RAISE(ABORT,'reconciled terminal requires immutable aggregate'); END""",
)

JOB_RECOVERY_SCHEMA = (
    *_attempt_schema(),
    *_ACTIONS,
    *_RECOVERY,
    *_CANCELLATIONS,
    *_scope_guards(),
    *_GUARDS,
    *_attempt_lifecycle(),
)

# Append inside the shared authority usage expression. Fixed row charges cover
# identifiers/indexes; variable bytes are charged separately, including expired
# original results whose compact provenance remains durable.
RECOVERY_USAGE = """
    +(SELECT count(*)*1024 FROM job_action_bindings)
    +(SELECT count(*)*1024 FROM job_retry_sources)
    +(SELECT count(*)*1024 FROM job_retry_items)
    +(SELECT count(*)*1024 FROM job_operation_stops)
    +(SELECT count(*)*1024 FROM job_cancel_completions)
    +(SELECT coalesce(sum(1024+length(CAST(failed_ordinals_json AS BLOB))),0)
        FROM job_joined_retries)
    +(SELECT coalesce(sum(1024+length(CAST(work_json AS BLOB))),0) FROM job_attempt_work)
    +(SELECT coalesce(sum(1024+length(CAST(fencing_json AS BLOB))
        +length(CAST(proof_json AS BLOB))),0) FROM job_recovery_records)
    +(SELECT coalesce(sum(1024+length(CAST(evidence_json AS BLOB))),0) FROM job_item_evidence)
    +(SELECT coalesce(sum(1024+byte_count),0) FROM job_aggregate_results)
"""
