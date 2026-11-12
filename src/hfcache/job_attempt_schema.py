"""Native claimed-execution evidence and ownership fences (INV-025, decision 168).

Append this fragment after the six accepted migrations. Kernel authentication,
cryptographic digests, complete typed payloads and artifact reconciliation remain
controller duties. No lease, worker message or epoch proves external termination.
"""

# All SQL identifiers and fragments are module constants, never request values.
# ruff: noqa: S608

from hfcache.job_schema import _choices, _retain, _transition
from hfcache.read_projection_schema import _hex

MAX_METADATA_BYTES = 8 * 1024 * 1024
# Original Envelope remains capped at 4 MiB; only its fixed tagged wrapper
# receives these 64 extra bytes. Canonical result evidence is never rewritten.
MAX_MESSAGE_BYTES = 4 * 1024 * 1024 + 64
MAX_ACK_BYTES = 65536
MAX_CHECKPOINT_BYTES = 65536
MAX_ATTEMPT_RESULT_BYTES = 4 * 1024 * 1024
_SAFE_INTEGER = 9007199254740991
_ACTIVE = "('claimed','running','stopping','uncertain')"
_ATTEMPT_STATES = ("claimed", "running", "stopping", "stopped", "succeeded", "failed", "uncertain")
_MESSAGE_KINDS = (
    "started",
    "heartbeat",
    "resolved",
    "checkpoint",
    "transaction",
    "outcome",
    "drain",
    "progress",
)
_CHECKPOINT_PHASES = (
    "resolving",
    "transferring",
    "prepared",
    "publishing",
    "reconciling",
    "succeeded",
    "failed",
    "cancelled",
    "needs_attention",
    "verifying",
)


def _uuid(column: str) -> str:
    return (
        f"length({column})=36 AND substr({column},9,1)='-' "
        f"AND substr({column},14,1)='-' AND substr({column},19,1)='-' "
        f"AND substr({column},24,1)='-' AND length(replace({column},'-',''))=32 "
        f"AND replace({column},'-','') NOT GLOB '*[^0-9a-f]*'"
    )


def _time(column: str) -> str:
    return f"length({column}) BETWEEN 1 AND 64 AND instr({column},char(0))=0"


def _json(column: str, maximum: int) -> str:
    return (
        f"CASE WHEN json_valid({column}) THEN json_type({column})='object' "
        f"AND length(CAST({column} AS BLOB)) BETWEEN 1 AND {maximum} ELSE 0 END"
    )


def _no_replacement(table: str, condition: str) -> str:
    return (
        f"CREATE TRIGGER {table}_no_replacement BEFORE INSERT ON {table} "
        f"WHEN EXISTS(SELECT 1 FROM {table} WHERE {condition}) "
        "BEGIN SELECT RAISE(ABORT,'permanent execution evidence cannot be replaced'); END"
    )


_ATTEMPT_TRANSITION = _transition(
    (
        ("claimed", ("running", "stopped", "uncertain")),
        ("running", ("stopping", "succeeded", "failed", "uncertain")),
        ("stopping", ("stopped", "succeeded", "failed", "uncertain")),
        ("uncertain", ("stopped", "succeeded", "failed")),
    )
)
_ITEM_TRANSITION = _transition(
    (
        ("queued", ("resolving", "failed", "cancelled")),
        ("resolving", ("transferring", "reconciling", "failed", "cancelled", "needs_attention")),
        ("transferring", ("prepared", "failed", "cancelled", "needs_attention")),
        ("prepared", ("publishing", "reconciling", "needs_attention")),
        ("publishing", ("reconciling", "needs_attention")),
        ("reconciling", ("succeeded", "failed", "cancelled", "needs_attention")),
        ("needs_attention", ("resolving", "transferring", "reconciling", "failed", "cancelled")),
    )
)
_IMMUTABLE_ATTEMPT = (
    "attempt_id",
    "job_id",
    "command",
    "attempt_number",
    "execution_id",
    "epoch",
    "controller_id",
    "controller_incarnation_id",
    "worker_incarnation_id",
    "target_id",
    "archive_id",
    "specification_digest",
    "domain_run_id",
    "config_fingerprint",
    "token_digest",
    "metadata_json",
    "metadata_digest",
    "metadata_observed_at",
    "created_at",
)
_ATTEMPT_IDENTITY_GUARD = " OR ".join(
    f"NEW.{column} IS NOT OLD.{column}" for column in _IMMUTABLE_ATTEMPT
)
_MESSAGE_SCOPE = """a.attempt_id=NEW.attempt_id AND a.job_id=NEW.job_id
    AND a.execution_id=NEW.execution_id AND a.epoch=NEW.epoch
    AND a.worker_incarnation_id=NEW.worker_incarnation_id
    AND a.target_id=NEW.target_id AND a.archive_id=NEW.archive_id"""
_RESULT_ITEM = """SELECT 1 FROM job_attempt_results ar,json_each(ar.result,'$.data.repositories') r
    JOIN repositories repository ON repository.repository_type=r.value->>'repository_type'
        AND repository.repository_id=r.value->>'repository_id'
    WHERE ar.attempt_id=a.attempt_id AND repository.repository_key=OLD.repository_key"""


JOB_ATTEMPT_SCHEMA = (
    f"""CREATE TABLE execution_incarnations(
        incarnation_id TEXT PRIMARY KEY CHECK({_hex("incarnation_id", 32)}),
        controller_id TEXT NOT NULL CHECK({_uuid("controller_id")}),
        role TEXT NOT NULL CHECK(role IN ('controller','writer','verifier')),
        uid INTEGER NOT NULL CHECK(uid BETWEEN 0 AND 4294967294),
        pid INTEGER NOT NULL CHECK(pid BETWEEN 1 AND 2147483647),
        boot_id TEXT NOT NULL CHECK({_uuid("boot_id")}),
        start_ticks INTEGER NOT NULL CHECK(start_ticks BETWEEN 1 AND {_SAFE_INTEGER}),
        session_id INTEGER NOT NULL CHECK(session_id BETWEEN 1 AND 2147483647),
        process_group INTEGER NOT NULL CHECK(process_group BETWEEN 1 AND 2147483647),
        registered_at TEXT NOT NULL CHECK({_time("registered_at")}),
        UNIQUE(incarnation_id,controller_id),
        UNIQUE(role,uid,pid,boot_id,start_ticks,session_id,process_group)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE execution_epochs(
        execution_id TEXT PRIMARY KEY CHECK({_hex("execution_id", 32)}),
        controller_id TEXT NOT NULL CHECK({_uuid("controller_id")}),
        created_at TEXT NOT NULL CHECK({_time("created_at")}),
        reason TEXT NOT NULL CHECK(reason IN ('initial','restore'))
    ) STRICT, WITHOUT ROWID""",
    """CREATE UNIQUE INDEX execution_initial_epoch ON execution_epochs((1))
        WHERE reason='initial'""",
    """INSERT INTO execution_epochs(execution_id,controller_id,created_at,reason)
        SELECT lower(hex(randomblob(16))),controller_id,
            strftime('%Y-%m-%dT%H:%M:%fZ','now'),'initial' FROM controller WHERE singleton=1""",
    f"""CREATE TABLE execution_control(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        current_incarnation_id TEXT REFERENCES execution_incarnations,
        execution_id TEXT NOT NULL UNIQUE REFERENCES execution_epochs,
        claim_epoch INTEGER NOT NULL DEFAULT 0 CHECK(claim_epoch BETWEEN 0 AND {_SAFE_INTEGER}),
        mode TEXT NOT NULL DEFAULT 'paused' CHECK(mode IN ('paused','running','draining')),
        CHECK(current_incarnation_id IS NOT NULL OR (mode='paused' AND claim_epoch=0))
    ) STRICT""",
    """INSERT INTO execution_control(singleton,current_incarnation_id,execution_id,claim_epoch,mode)
        SELECT 1,NULL,execution_id,0,'paused' FROM execution_epochs WHERE reason='initial'""",
    f"""CREATE TABLE job_attempts(
        attempt_id TEXT PRIMARY KEY CHECK({_hex("attempt_id", 32)}),
        job_id TEXT NOT NULL UNIQUE REFERENCES jobs(job_id),
        command TEXT NOT NULL CHECK(command IN ('sync','plan','verify')),
        attempt_number INTEGER NOT NULL CHECK(attempt_number=1),
        execution_id TEXT NOT NULL REFERENCES execution_epochs,
        epoch INTEGER NOT NULL UNIQUE CHECK(epoch BETWEEN 1 AND {_SAFE_INTEGER}),
        controller_id TEXT NOT NULL CHECK({_uuid("controller_id")}),
        controller_incarnation_id TEXT NOT NULL,
        worker_incarnation_id TEXT NOT NULL,
        target_id TEXT NOT NULL REFERENCES targets CHECK(target_id='default'),
        archive_id TEXT NOT NULL REFERENCES targets(archive_id),
        specification_digest TEXT NOT NULL CHECK({_hex("specification_digest", 64)}),
        domain_run_id TEXT NOT NULL UNIQUE CHECK({_hex("domain_run_id", 32)}),
        config_fingerprint TEXT NOT NULL CHECK({_hex("config_fingerprint", 64)}),
        token_digest TEXT NOT NULL CHECK({_hex("token_digest", 64)}),
        metadata_json TEXT CHECK(metadata_json IS NULL OR
            {_json("metadata_json", MAX_METADATA_BYTES)}),
        metadata_digest TEXT CHECK(metadata_digest IS NULL OR {_hex("metadata_digest", 64)}),
        metadata_observed_at TEXT CHECK(metadata_observed_at IS NULL OR
            {_time("metadata_observed_at")}),
        state TEXT NOT NULL DEFAULT 'claimed' CHECK(state IN {_choices(_ATTEMPT_STATES)}),
        state_version INTEGER NOT NULL DEFAULT 1 CHECK(state_version BETWEEN 1 AND {_SAFE_INTEGER}),
        last_sequence INTEGER NOT NULL DEFAULT 0 CHECK(last_sequence BETWEEN 0 AND {_SAFE_INTEGER}),
        heartbeat_sequence INTEGER NOT NULL DEFAULT 0
            CHECK(heartbeat_sequence BETWEEN 0 AND last_sequence),
        heartbeat_at TEXT NOT NULL CHECK({_time("heartbeat_at")}),
        lease_deadline TEXT NOT NULL CHECK({_time("lease_deadline")}
            AND lease_deadline>=heartbeat_at),
        created_at TEXT NOT NULL CHECK({_time("created_at")}),
        claim_sealed INTEGER NOT NULL DEFAULT 0 CHECK(claim_sealed IN (0,1)),
        CHECK((command='verify' AND metadata_json IS NULL AND metadata_digest IS NULL
                AND metadata_observed_at IS NULL)
            OR (command IN ('sync','plan') AND metadata_json IS NOT NULL
                AND metadata_digest IS NOT NULL AND metadata_observed_at IS NOT NULL)),
        UNIQUE(attempt_id,claim_sealed),
        UNIQUE(attempt_id,domain_run_id),
        UNIQUE(attempt_id,job_id,worker_incarnation_id,execution_id,epoch,target_id,archive_id),
        FOREIGN KEY(job_id,command,specification_digest)
            REFERENCES jobs(job_id,command,intent_digest),
        FOREIGN KEY(controller_incarnation_id,controller_id)
            REFERENCES execution_incarnations(incarnation_id,controller_id),
        FOREIGN KEY(worker_incarnation_id,controller_id)
            REFERENCES execution_incarnations(incarnation_id,controller_id),
        FOREIGN KEY(attempt_id,claim_sealed) REFERENCES job_attempt_seals(attempt_id,sealed)
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE job_attempt_seals(
        attempt_id TEXT PRIMARY KEY,
        sealed INTEGER NOT NULL CHECK(sealed=1),
        UNIQUE(attempt_id,sealed),
        FOREIGN KEY(attempt_id,sealed) REFERENCES job_attempts(attempt_id,claim_sealed)
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_worker_messages(
        message_id TEXT NOT NULL UNIQUE CHECK({_hex("message_id", 32)}),
        attempt_id TEXT NOT NULL,
        sequence INTEGER NOT NULL CHECK(sequence BETWEEN 1 AND {_SAFE_INTEGER}),
        job_id TEXT NOT NULL,
        execution_id TEXT NOT NULL,
        epoch INTEGER NOT NULL,
        worker_incarnation_id TEXT NOT NULL,
        target_id TEXT NOT NULL,
        archive_id TEXT NOT NULL,
        item_ordinal INTEGER CHECK(item_ordinal IS NULL OR item_ordinal BETWEEN 0 AND 99),
        kind TEXT NOT NULL CHECK(kind IN {_choices(_MESSAGE_KINDS)}),
        payload_digest TEXT NOT NULL CHECK({_hex("payload_digest", 64)}),
        payload_json TEXT NOT NULL CHECK({_json("payload_json", MAX_MESSAGE_BYTES)}),
        ack_json TEXT NOT NULL CHECK({_json("ack_json", MAX_ACK_BYTES)}),
        received_at TEXT NOT NULL CHECK({_time("received_at")}),
        PRIMARY KEY(attempt_id,sequence),
        UNIQUE(message_id,attempt_id,sequence),
        FOREIGN KEY(attempt_id,job_id,worker_incarnation_id,execution_id,epoch,target_id,archive_id)
            REFERENCES job_attempts(attempt_id,job_id,worker_incarnation_id,
                execution_id,epoch,target_id,archive_id),
        FOREIGN KEY(job_id,item_ordinal) REFERENCES job_items(job_id,ordinal),
        CHECK(json_type(payload_json,'$.token') IS NULL
            AND json_type(payload_json,'$.capability') IS NULL)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_stop_evidence(
        attempt_id TEXT PRIMARY KEY REFERENCES job_attempts,
        worker_incarnation_id TEXT NOT NULL REFERENCES execution_incarnations,
        controller_incarnation_id TEXT NOT NULL REFERENCES execution_incarnations,
        observed_at TEXT NOT NULL CHECK({_time("observed_at")}),
        proof_digest TEXT NOT NULL CHECK({_hex("proof_digest", 64)}),
        proof_json TEXT NOT NULL CHECK({_json("proof_json", MAX_CHECKPOINT_BYTES)}),
        descendants_stopped INTEGER NOT NULL CHECK(descendants_stopped=1)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_attempt_results(
        attempt_id TEXT PRIMARY KEY,
        result TEXT NOT NULL CHECK({_json("result", MAX_ATTEMPT_RESULT_BYTES)}),
        digest TEXT NOT NULL CHECK({_hex("digest", 64)}),
        byte_count INTEGER NOT NULL CHECK(byte_count BETWEEN 1 AND {MAX_ATTEMPT_RESULT_BYTES}
            AND byte_count=length(CAST(result AS BLOB))),
        domain_run_id TEXT NOT NULL CHECK({_hex("domain_run_id", 32)}),
        exit_code INTEGER NOT NULL CHECK(exit_code IN (0,10,20,30,40,50)),
        FOREIGN KEY(attempt_id,domain_run_id) REFERENCES job_attempts(attempt_id,domain_run_id),
        CHECK(json_type(result,'$.schema_version') IS 'integer'
            AND json_extract(result,'$.schema_version') IS 1
            AND json_type(result,'$.run_id') IS 'text'
            AND json_extract(result,'$.run_id') IS domain_run_id
            AND json_type(result,'$.exit_code') IS 'integer'
            AND json_extract(result,'$.exit_code') IS exit_code)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_attempt_transactions(
        attempt_id TEXT NOT NULL REFERENCES job_attempts,
        transaction_id TEXT NOT NULL CHECK({_hex("transaction_id", 32)}),
        PRIMARY KEY(attempt_id,transaction_id)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_attempt_checkpoints(
        checkpoint_id TEXT PRIMARY KEY CHECK({_hex("checkpoint_id", 32)}),
        message_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        job_id TEXT NOT NULL REFERENCES jobs(job_id),
        ordinal INTEGER CHECK(ordinal IS NULL OR ordinal BETWEEN 0 AND 99),
        phase TEXT NOT NULL CHECK(phase IN {_choices(_CHECKPOINT_PHASES)}),
        commit_sha TEXT CHECK(commit_sha IS NULL OR {_hex("commit_sha", 40)}),
        publication_id TEXT CHECK(publication_id IS NULL OR {_hex("publication_id", 32)}),
        manifest_digest TEXT CHECK(manifest_digest IS NULL OR {_hex("manifest_digest", 64)}),
        transaction_id TEXT CHECK(transaction_id IS NULL OR {_hex("transaction_id", 32)}),
        retained INTEGER NOT NULL DEFAULT 0 CHECK(retained IN (0,1)),
        evidence_json TEXT NOT NULL CHECK({_json("evidence_json", MAX_CHECKPOINT_BYTES)}),
        FOREIGN KEY(message_id,attempt_id,sequence)
            REFERENCES job_worker_messages(message_id,attempt_id,sequence),
        FOREIGN KEY(job_id,ordinal) REFERENCES job_items(job_id,ordinal),
        FOREIGN KEY(attempt_id,transaction_id)
            REFERENCES job_attempt_transactions(attempt_id,transaction_id),
        CHECK((publication_id IS NULL)=(manifest_digest IS NULL)),
        CHECK(commit_sha IS NOT NULL OR (phase='failed' AND ordinal IS NOT NULL)),
        CHECK(retained=0 OR (phase IN ('reconciling','succeeded') AND publication_id IS NOT NULL)),
        CHECK(phase NOT IN ('prepared','publishing','reconciling','succeeded','verifying')
            OR publication_id IS NOT NULL),
        CHECK(phase NOT IN ('prepared','publishing') OR transaction_id IS NOT NULL)
    ) STRICT, WITHOUT ROWID""",
    """CREATE UNIQUE INDEX attempt_checkpoint_scope
        ON job_attempt_checkpoints(attempt_id,sequence,COALESCE(ordinal,-1),phase)""",
    f"""CREATE UNIQUE INDEX one_active_archive_workflow ON job_attempts((1))
        WHERE state IN {_ACTIVE}""",
    "CREATE INDEX attempt_job_history ON job_attempts(job_id,attempt_number)",
    """CREATE INDEX attempt_message_identity
        ON job_worker_messages(attempt_id,sequence,payload_digest)""",
    "CREATE INDEX attempt_item_evidence ON job_attempt_checkpoints(job_id,ordinal,sequence)",
    """CREATE TRIGGER incarnation_controller_identity BEFORE INSERT ON execution_incarnations
        WHEN NOT EXISTS(SELECT 1 FROM controller WHERE controller_id=NEW.controller_id)
        BEGIN SELECT RAISE(ABORT,'execution incarnation belongs to this controller'); END""",
    _no_replacement("execution_incarnations", "incarnation_id=NEW.incarnation_id"),
    _no_replacement("execution_epochs", "execution_id=NEW.execution_id"),
    """CREATE TRIGGER execution_epoch_controller BEFORE INSERT ON execution_epochs
        WHEN NOT EXISTS(SELECT 1 FROM controller WHERE controller_id=NEW.controller_id)
        BEGIN SELECT RAISE(ABORT,'logical execution belongs to this controller'); END""",
    _no_replacement("execution_control", "singleton=NEW.singleton"),
    """CREATE TRIGGER execution_control_owner BEFORE UPDATE ON execution_control
        WHEN NEW.singleton IS NOT OLD.singleton OR NEW.execution_id IS NOT OLD.execution_id
            OR NEW.current_incarnation_id IS NULL
            OR NOT EXISTS(SELECT 1 FROM execution_incarnations
                WHERE incarnation_id=NEW.current_incarnation_id AND role='controller')
            OR (NEW.claim_epoch<>OLD.claim_epoch AND (NEW.claim_epoch<>OLD.claim_epoch+1
                OR NEW.mode<>'running' OR NOT EXISTS(SELECT 1 FROM job_attempts a
                    WHERE a.execution_id=NEW.execution_id AND a.epoch=NEW.claim_epoch
                    AND a.controller_incarnation_id=NEW.current_incarnation_id
                    AND a.claim_sealed=0)))
        BEGIN SELECT RAISE(ABORT,'execution control preserves its fence and claim'); END""",
    """CREATE TRIGGER attempt_begin_claimed BEFORE INSERT ON job_attempts
        WHEN NEW.attempt_number<>1 OR NEW.state<>'claimed' OR NEW.state_version<>1
            OR NEW.last_sequence<>0 OR NEW.heartbeat_sequence<>0 OR NEW.claim_sealed<>0
            OR NOT EXISTS(SELECT 1 FROM execution_control c WHERE c.singleton=1
                AND c.mode='running' AND c.current_incarnation_id=NEW.controller_incarnation_id
                AND c.execution_id=NEW.execution_id AND NEW.epoch=c.claim_epoch+1)
            OR NOT EXISTS(SELECT 1 FROM jobs j JOIN targets t ON t.target_id=j.target_id
                WHERE j.job_id=NEW.job_id AND j.state='queued' AND j.admission_sealed=1
                AND j.cancellation_requested=0 AND j.history_expired=0
                AND j.target_id=NEW.target_id AND t.archive_id=NEW.archive_id AND t.enabled=1)
            OR NOT EXISTS(SELECT 1 FROM execution_incarnations i
                WHERE i.incarnation_id=NEW.worker_incarnation_id
                AND i.role=CASE WHEN NEW.command='verify' THEN 'verifier' ELSE 'writer' END)
        BEGIN SELECT RAISE(ABORT,'claim requires running control and exact queued scope'); END""",
    _no_replacement(
        "job_attempts", "attempt_id=NEW.attempt_id OR job_id=NEW.job_id OR epoch=NEW.epoch"
    ),
    f"""CREATE TRIGGER attempt_identity_immutable BEFORE UPDATE ON job_attempts
        WHEN {_ATTEMPT_IDENTITY_GUARD}
        BEGIN SELECT RAISE(ABORT,'immutable claimed execution identity'); END""",
    f"""CREATE TRIGGER attempt_lifecycle BEFORE UPDATE ON job_attempts
        WHEN (NEW.state<>OLD.state AND (OLD.claim_sealed<>1 OR NOT ({_ATTEMPT_TRANSITION})))
            OR NEW.state_version<>OLD.state_version+(NEW.state<>OLD.state)
            OR (OLD.state IN ('stopped','succeeded','failed') AND (
                NEW.last_sequence<>OLD.last_sequence
                OR NEW.heartbeat_sequence<>OLD.heartbeat_sequence
                OR NEW.heartbeat_at IS NOT OLD.heartbeat_at
                OR NEW.lease_deadline IS NOT OLD.lease_deadline))
            OR (OLD.state='claimed' AND NEW.state='running' AND NOT EXISTS(
                SELECT 1 FROM job_worker_messages WHERE attempt_id=OLD.attempt_id
                    AND sequence=OLD.last_sequence AND kind='started'))
            OR (NEW.state='stopped' AND NOT EXISTS(SELECT 1 FROM job_stop_evidence
                WHERE attempt_id=OLD.attempt_id AND worker_incarnation_id=OLD.worker_incarnation_id
                AND descendants_stopped=1))
            OR (NEW.state IN ('succeeded','failed') AND NOT EXISTS(
                SELECT 1 FROM jobs j JOIN job_attempt_results ar ON ar.attempt_id=OLD.attempt_id
                JOIN job_results r ON r.job_id=j.job_id
                WHERE j.job_id=OLD.job_id AND j.state=NEW.state
                    AND r.result=ar.result AND r.digest=ar.digest AND r.byte_count=ar.byte_count
                    AND json_extract(j.terminal_summary,'$.domain_run_id') IS ar.domain_run_id
                    AND json_extract(j.terminal_summary,'$.exit_code') IS ar.exit_code
                    AND json_extract(j.terminal_summary,'$.result_digest') IS ar.digest
                    AND ((NEW.state='succeeded' AND ar.exit_code=0)
                        OR (NEW.state='failed' AND ar.exit_code<>0))
                    AND (OLD.command<>'verify' OR NEW.state='failed' OR EXISTS(
                        SELECT 1 FROM job_attempt_checkpoints p WHERE p.attempt_id=OLD.attempt_id
                            AND p.phase='verifying' AND p.ordinal IS NULL))
                    AND NOT EXISTS(SELECT 1 FROM job_items i WHERE i.job_id=OLD.job_id
                        AND i.state NOT IN ('succeeded','failed','cancelled'))))
        BEGIN SELECT RAISE(ABORT,'attempt lacks exact terminal or stop evidence'); END""",
    """CREATE TRIGGER attempt_sequence BEFORE UPDATE OF last_sequence ON job_attempts
        WHEN NEW.last_sequence<>OLD.last_sequence+1 OR NOT EXISTS(
            SELECT 1 FROM job_worker_messages WHERE attempt_id=OLD.attempt_id
                AND sequence=NEW.last_sequence)
        BEGIN SELECT RAISE(ABORT,'attempt sequence follows durable messages'); END""",
    """CREATE TRIGGER attempt_heartbeat BEFORE UPDATE OF
        heartbeat_sequence,heartbeat_at,lease_deadline ON job_attempts
        WHEN NEW.heartbeat_sequence<=OLD.heartbeat_sequence
            OR NEW.heartbeat_sequence<>NEW.last_sequence OR NEW.heartbeat_at<OLD.heartbeat_at
            OR NEW.lease_deadline<OLD.lease_deadline OR NOT EXISTS(
                SELECT 1 FROM job_worker_messages WHERE attempt_id=OLD.attempt_id
                    AND sequence=NEW.heartbeat_sequence)
        BEGIN SELECT RAISE(ABORT,'heartbeat follows authenticated monotonic messages'); END""",
    """CREATE TRIGGER attempt_seal_change BEFORE UPDATE OF claim_sealed ON job_attempts
        WHEN OLD.claim_sealed<>0 OR NEW.claim_sealed<>1 OR OLD.state<>'claimed'
            OR OLD.last_sequence<>0 OR NOT EXISTS(SELECT 1 FROM job_attempt_seals
                WHERE attempt_id=OLD.attempt_id AND sealed=1)
        BEGIN SELECT RAISE(ABORT,'claim seal is permanent'); END""",
    """CREATE TRIGGER attempt_seal_complete BEFORE INSERT ON job_attempt_seals
        WHEN NOT EXISTS(SELECT 1 FROM job_attempts a JOIN jobs j USING(job_id)
            JOIN execution_control c ON c.execution_id=a.execution_id AND c.claim_epoch=a.epoch
            JOIN job_events e ON e.job_id=j.job_id AND e.sequence=j.event_sequence
            WHERE a.attempt_id=NEW.attempt_id AND a.claim_sealed=0 AND a.state='claimed'
                AND j.state='running' AND e.kind='attempt'
                AND json_type(e.event,'$.data.attempt_id') IS 'text'
                AND json_extract(e.event,'$.data.attempt_id') IS a.attempt_id
                AND json_type(e.event,'$.data.epoch') IS 'integer'
                AND json_extract(e.event,'$.data.epoch') IS a.epoch)
        BEGIN SELECT RAISE(ABORT,'claim seal requires complete durable ownership'); END""",
    _no_replacement("job_attempt_seals", "attempt_id=NEW.attempt_id"),
    """CREATE TRIGGER attempt_seal_applied AFTER INSERT ON job_attempt_seals
        BEGIN UPDATE job_attempts SET claim_sealed=1 WHERE attempt_id=NEW.attempt_id; END""",
    """CREATE TRIGGER worker_message_admission BEFORE INSERT ON job_worker_messages BEGIN
        SELECT CASE WHEN EXISTS(SELECT 1 FROM job_worker_messages m
            WHERE m.attempt_id=NEW.attempt_id AND m.sequence=NEW.sequence
                AND m.job_id=NEW.job_id AND m.execution_id=NEW.execution_id AND m.epoch=NEW.epoch
                AND m.worker_incarnation_id=NEW.worker_incarnation_id
                AND m.target_id=NEW.target_id AND m.archive_id=NEW.archive_id
                AND m.item_ordinal IS NEW.item_ordinal AND m.kind=NEW.kind
                AND m.payload_digest=NEW.payload_digest AND m.payload_json=NEW.payload_json)
            THEN RAISE(IGNORE) END;
        SELECT CASE WHEN EXISTS(SELECT 1 FROM job_worker_messages
            WHERE attempt_id=NEW.attempt_id AND sequence=NEW.sequence OR message_id=NEW.message_id)
            THEN RAISE(ABORT,'worker message conflicts with durable acknowledgement') END;
        SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM job_attempts a JOIN execution_control c
            ON c.execution_id=a.execution_id AND c.claim_epoch=a.epoch WHERE """
    + _MESSAGE_SCOPE
    + f"""
                AND a.claim_sealed=1 AND a.state IN {_ACTIVE} AND NEW.sequence=a.last_sequence+1)
            THEN RAISE(ABORT,'worker message has stale scope or sequence') END;
        END""",
    """CREATE TRIGGER worker_message_advance AFTER INSERT ON job_worker_messages
        BEGIN UPDATE job_attempts SET last_sequence=NEW.sequence
            WHERE attempt_id=NEW.attempt_id; END""",
    _no_replacement("job_stop_evidence", "attempt_id=NEW.attempt_id"),
    """CREATE TRIGGER stop_evidence_scope BEFORE INSERT ON job_stop_evidence
        WHEN NOT EXISTS(SELECT 1 FROM job_attempts a WHERE a.attempt_id=NEW.attempt_id
            AND a.claim_sealed=1 AND a.worker_incarnation_id=NEW.worker_incarnation_id)
            OR NOT EXISTS(SELECT 1 FROM execution_incarnations i JOIN execution_control c
                ON c.current_incarnation_id=i.incarnation_id
                WHERE i.incarnation_id=NEW.controller_incarnation_id AND i.role='controller')
        BEGIN SELECT RAISE(ABORT,'stop proof requires exact worker and current controller'); END""",
    _no_replacement("job_attempt_results", "attempt_id=NEW.attempt_id"),
    f"""CREATE TRIGGER attempt_result_scope BEFORE INSERT ON job_attempt_results
        WHEN NOT EXISTS(SELECT 1 FROM job_attempts a WHERE a.attempt_id=NEW.attempt_id
            AND a.claim_sealed=1 AND a.state IN {_ACTIVE} AND EXISTS(
                SELECT 1 FROM job_worker_messages m WHERE m.attempt_id=a.attempt_id
                    AND m.sequence=a.last_sequence AND m.kind='outcome'))
        BEGIN SELECT RAISE(ABORT,'observed outcome requires exact active sealed attempt'); END""",
    _no_replacement(
        "job_attempt_transactions",
        "attempt_id=NEW.attempt_id AND transaction_id=NEW.transaction_id",
    ),
    f"""CREATE TRIGGER attempt_transaction_scope BEFORE INSERT ON job_attempt_transactions
        WHEN NOT EXISTS(SELECT 1 FROM job_attempts a WHERE a.attempt_id=NEW.attempt_id
            AND a.claim_sealed=1 AND a.state IN {_ACTIVE})
        BEGIN SELECT RAISE(ABORT,'transaction evidence requires exact sealed attempt'); END""",
    _no_replacement("job_attempt_checkpoints", "checkpoint_id=NEW.checkpoint_id"),
    f"""CREATE TRIGGER checkpoint_scope BEFORE INSERT ON job_attempt_checkpoints
        WHEN NOT EXISTS(SELECT 1 FROM job_attempts a JOIN job_worker_messages m
            ON m.attempt_id=a.attempt_id AND m.sequence=NEW.sequence AND m.message_id=NEW.message_id
            WHERE a.attempt_id=NEW.attempt_id AND a.job_id=NEW.job_id AND a.claim_sealed=1
                AND a.state IN {_ACTIVE} AND a.last_sequence=NEW.sequence
                AND ((m.kind='outcome' AND m.item_ordinal IS NULL)
                    OR m.item_ordinal IS NEW.ordinal)
                AND ((m.kind='resolved' AND NEW.phase='resolving')
                    OR (m.kind='checkpoint' AND NEW.phase IN
                        ('transferring','prepared','publishing','reconciling','verifying'))
                    OR (m.kind='outcome' AND NEW.phase IN
                        ('succeeded','failed','cancelled','needs_attention')))
                AND ((a.command='sync' AND NEW.ordinal IS NOT NULL
                    AND EXISTS(SELECT 1 FROM job_items i WHERE i.job_id=a.job_id
                        AND i.ordinal=NEW.ordinal AND i.commit_sha IS NEW.commit_sha
                        AND (NEW.commit_sha IS NOT NULL
                            OR (NEW.phase='failed' AND i.state='queued')))
                    AND NEW.phase<>'verifying')
                  OR (a.command='verify' AND NEW.ordinal IS NULL AND NEW.phase='verifying'
                    AND NEW.retained=0 AND EXISTS(SELECT 1 FROM job_specifications s
                        WHERE s.job_id=a.job_id AND NEW.commit_sha=
                            substr(json_extract(s.specification,'$.request.revision'),-40)))))
            OR EXISTS(SELECT 1 FROM job_attempt_checkpoints old
                WHERE old.attempt_id=NEW.attempt_id AND old.ordinal IS NEW.ordinal
                    AND (old.commit_sha<>NEW.commit_sha
                        OR (old.publication_id IS NOT NULL AND NEW.publication_id IS NOT NULL
                            AND old.publication_id<>NEW.publication_id)
                        OR (old.manifest_digest IS NOT NULL AND NEW.manifest_digest IS NOT NULL
                            AND old.manifest_digest<>NEW.manifest_digest)
                        OR (old.transaction_id IS NOT NULL AND NEW.transaction_id IS NOT NULL
                            AND old.transaction_id<>NEW.transaction_id)))
        BEGIN SELECT RAISE(ABORT,'checkpoint differs from sealed immutable attempt scope'); END""",
    """CREATE TRIGGER checkpoint_terminal_result BEFORE INSERT ON job_attempt_checkpoints
        WHEN NEW.phase IN ('succeeded','failed') AND NOT EXISTS(
            SELECT 1 FROM job_attempt_results ar
            JOIN job_items i ON i.job_id=NEW.job_id AND i.ordinal=NEW.ordinal
            JOIN repositories repository USING(repository_key)
            WHERE ar.attempt_id=NEW.attempt_id
                AND ((NEW.phase='failed' AND ar.exit_code<>0 AND i.state='queued'
                    AND NEW.commit_sha IS NULL
                    AND NOT EXISTS(SELECT 1 FROM json_each(ar.result,'$.data.repositories') missing
                        WHERE missing.value->>'repository_type'=repository.repository_type
                            AND missing.value->>'repository_id'=repository.repository_id)
                    AND NOT EXISTS(SELECT 1 FROM job_attempt_checkpoints p
                        WHERE p.job_id=NEW.job_id AND p.ordinal=NEW.ordinal AND p.phase<>'failed'))
                  OR EXISTS(SELECT 1 FROM json_each(ar.result,'$.data.repositories') result
                    WHERE result.value->>'repository_type'=repository.repository_type
                    AND result.value->>'repository_id'=repository.repository_id
                    AND ((NEW.phase='succeeded' AND result.value->>'status' IN
                    ('published','completed_with_warnings','skipped','ref_moved_to_retained_revision')
                    AND result.value->>'resolved_commit_sha' IS NEW.commit_sha
                    AND result.value->>'publication_id' IS NEW.publication_id
                    AND EXISTS(SELECT 1 FROM job_attempt_checkpoints p
                        WHERE p.attempt_id=NEW.attempt_id AND p.ordinal=NEW.ordinal
                            AND p.phase='reconciling' AND p.commit_sha=NEW.commit_sha
                            AND p.publication_id=NEW.publication_id))
                  OR (NEW.phase='failed' AND ar.exit_code<>0 AND result.value->>'status'='failed'
                    AND json_array_length(result.value,'$.errors')>0
                    AND NOT EXISTS(SELECT 1 FROM job_attempt_checkpoints p
                        WHERE p.attempt_id=NEW.attempt_id AND p.ordinal=NEW.ordinal
                            AND p.phase IN ('prepared','publishing') AND NOT EXISTS(
                                SELECT 1 FROM job_attempt_checkpoints reconciled
                                WHERE reconciled.attempt_id=p.attempt_id
                                    AND reconciled.ordinal=p.ordinal
                                    AND reconciled.phase='reconciling'
                                    AND reconciled.publication_id=p.publication_id)))))))
        BEGIN SELECT RAISE(ABORT,'final checkpoint lacks exact observed item outcome'); END""",
    "DROP TRIGGER items_lifecycle",
    f"""CREATE TRIGGER items_lifecycle BEFORE UPDATE OF state ON job_items
        WHEN NEW.state<>OLD.state AND NOT ({_ITEM_TRANSITION})
        BEGIN SELECT RAISE(ABORT,'invalid item lifecycle change'); END""",
    f"""CREATE TRIGGER item_execution_scope BEFORE UPDATE OF state,commit_sha ON job_items
        WHEN (NEW.state<>OLD.state OR NEW.commit_sha IS NOT OLD.commit_sha) AND NOT EXISTS(
            SELECT 1 FROM job_attempts a WHERE a.job_id=OLD.job_id AND a.command='sync'
                AND a.claim_sealed=1 AND a.state IN {_ACTIVE})
        BEGIN SELECT RAISE(ABORT,'item execution requires a sealed active attempt'); END""",
    """CREATE TRIGGER item_phase_proof BEFORE UPDATE OF state ON job_items
        WHEN NEW.state<>OLD.state AND (
            (NEW.state='transferring' AND NOT EXISTS(SELECT 1 FROM job_attempt_checkpoints p
                WHERE p.job_id=OLD.job_id AND p.ordinal=OLD.ordinal AND p.phase='resolving'
                    AND p.commit_sha=NEW.commit_sha))
            OR (NEW.state IN ('prepared','publishing','reconciling','succeeded') AND NOT EXISTS(
                SELECT 1 FROM job_attempt_checkpoints p WHERE p.job_id=OLD.job_id
                    AND p.ordinal=OLD.ordinal AND p.phase=NEW.state
                    AND p.commit_sha=NEW.commit_sha))
            OR (OLD.state='resolving' AND NEW.state='reconciling' AND NOT EXISTS(
                SELECT 1 FROM job_attempt_checkpoints p WHERE p.job_id=OLD.job_id
                    AND p.ordinal=OLD.ordinal AND p.phase='reconciling' AND p.retained=1
                    AND p.commit_sha=NEW.commit_sha AND p.publication_id IS NOT NULL)))
        BEGIN SELECT RAISE(ABORT,'item phase lacks durable exact effect proof'); END""",
    f"""CREATE TRIGGER item_terminal_result BEFORE UPDATE OF state ON job_items
        WHEN NEW.state<>OLD.state AND NEW.state IN ('succeeded','failed') AND NOT EXISTS(
            SELECT 1 FROM job_attempts a WHERE a.job_id=OLD.job_id AND a.claim_sealed=1
                AND (EXISTS({_RESULT_ITEM}
                    AND ((NEW.state='succeeded' AND r.value->>'status' IN
                        ('published','completed_with_warnings','skipped','ref_moved_to_retained_revision')
                        AND r.value->>'resolved_commit_sha' IS NEW.commit_sha
                        AND EXISTS(SELECT 1 FROM job_attempt_checkpoints p WHERE p.job_id=OLD.job_id
                            AND p.ordinal=OLD.ordinal AND p.phase='reconciling'
                            AND p.commit_sha=NEW.commit_sha
                            AND p.publication_id IS r.value->>'publication_id'))
                      OR (NEW.state='failed' AND ar.exit_code<>0 AND r.value->>'status'='failed'
                        AND json_array_length(r.value,'$.errors')>0
                        AND NOT EXISTS(SELECT 1 FROM job_attempt_checkpoints p
                            WHERE p.job_id=OLD.job_id AND p.ordinal=OLD.ordinal
                            AND p.phase IN ('prepared','publishing') AND NOT EXISTS(
                                SELECT 1 FROM job_attempt_checkpoints reconciled
                                WHERE reconciled.job_id=p.job_id AND reconciled.ordinal=p.ordinal
                                    AND reconciled.phase='reconciling'
                                    AND reconciled.publication_id=p.publication_id)))))
                  OR (NEW.state='failed' AND OLD.state='queued' AND NEW.commit_sha IS NULL
                    AND EXISTS(SELECT 1 FROM job_attempt_results ar WHERE ar.attempt_id=a.attempt_id
                        AND ar.exit_code<>0 AND NOT EXISTS(
                            SELECT 1 FROM json_each(ar.result,'$.data.repositories') missing
                            JOIN repositories repository
                                ON repository.repository_key=OLD.repository_key
                            WHERE missing.value->>'repository_type'=repository.repository_type
                                AND missing.value->>'repository_id'=repository.repository_id))
                    AND NOT EXISTS(SELECT 1 FROM job_attempt_checkpoints p
                        WHERE p.job_id=OLD.job_id AND p.ordinal=OLD.ordinal
                            AND p.phase<>'failed'))))
        BEGIN SELECT RAISE(ABORT,'item outcome differs from observed domain result'); END""",
    *(
        trigger
        for table in ("job_attempts", "execution_control")
        for trigger in _retain(table, updates=False)
    ),
    *(
        trigger
        for table in (
            "execution_incarnations",
            "execution_epochs",
            "job_attempt_seals",
            "job_worker_messages",
            "job_stop_evidence",
            "job_attempt_results",
            "job_attempt_transactions",
            "job_attempt_checkpoints",
        )
        for trigger in _retain(table)
    ),
)
