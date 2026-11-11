"""Append-only durable job authority schema (INV-025, decision 168).

The native deferred admission seal makes incomplete admission uncommittable.
Controller code owns authorization, privacy, digest verification and external
termination proof; SQL owns durable identities and monotone recorded lifecycle.
"""

from hfcache.read_projection_schema import _hex

_COMMANDS = (
    "sync",
    "plan",
    "verify",
    "diagnostics",
    "catalog_refresh",
    "prune_preview",
    "prune_apply",
    "purge_preview",
    "purge_apply",
    "recovery_preview",
    "recovery_apply",
    "quarantine_preview",
    "quarantine_apply",
    "repair",
)
_JOB_STATES = (
    "queued",
    "running",
    "cancel_requested",
    "needs_attention",
    "succeeded",
    "failed",
    "cancelled",
)
_ITEM_STATES = (
    "queued",
    "resolving",
    "transferring",
    "prepared",
    "publishing",
    "reconciling",
    "needs_attention",
    "succeeded",
    "failed",
    "cancelled",
)
_EVENT_KINDS = (
    "admitted",
    "phase",
    "progress",
    "attempt",
    "attention",
    "cancellation",
    "outcome",
    "recovery",
)
_TERMINAL = "('succeeded','failed','cancelled')"


def _choices(values: tuple[str, ...]) -> str:
    return "(" + ",".join("'" + value + "'" for value in values) + ")"


def _principal() -> str:
    return """principal_method IN ('bearer','basic')
        AND principal_class IN ('rest-reader','rest-writer')
        AND length(principal_subject) BETWEEN 1 AND 128
        AND instr(principal_subject,char(0))=0
        AND principal_subject NOT GLOB '*[^A-Za-z0-9._:-]*'
        AND substr(principal_subject,1,1) GLOB '[A-Za-z0-9]'
        AND ((principal_method='bearer'
            AND principal_subject='credential-class:'||principal_class)
          OR (principal_method='basic' AND principal_class='rest-writer'))"""


def _retain(table: str, *, updates: bool = True) -> tuple[str, ...]:
    return tuple(
        f"CREATE TRIGGER preserve_{table}_{action} BEFORE {action} ON {table} "
        "BEGIN SELECT RAISE(ABORT,'immutable job authority evidence'); END"
        for action in (("UPDATE", "DELETE") if updates else ("DELETE",))
    )


def _transition(edges: tuple[tuple[str, tuple[str, ...]], ...]) -> str:
    return " OR ".join(
        f"(OLD.state='{source}' AND NEW.state IN {_choices(targets)})" for source, targets in edges
    )


_JOB_TRANSITION = _transition(
    (
        ("queued", ("running", "cancelled")),
        ("running", ("cancel_requested", "needs_attention", "succeeded", "failed")),
        ("cancel_requested", ("needs_attention", "cancelled", "succeeded", "failed")),
        ("needs_attention", ("running", "cancelled", "succeeded", "failed")),
    )
)
_ITEM_TRANSITION = _transition(
    (
        ("queued", ("resolving", "cancelled")),
        ("resolving", ("transferring", "failed", "cancelled", "needs_attention")),
        ("transferring", ("prepared", "failed", "cancelled", "needs_attention")),
        ("prepared", ("publishing", "reconciling", "needs_attention")),
        ("publishing", ("reconciling", "needs_attention")),
        ("reconciling", ("succeeded", "failed", "cancelled", "needs_attention")),
        ("needs_attention", ("resolving", "transferring", "reconciling", "failed", "cancelled")),
    )
)


JOB_SCHEMA = (
    f"""CREATE TABLE jobs(
        job_number INTEGER PRIMARY KEY CHECK(job_number>=1),
        job_id TEXT NOT NULL UNIQUE CHECK({_hex("job_id", 32)}),
        command TEXT NOT NULL CHECK(command IN {_choices(_COMMANDS)}),
        state TEXT NOT NULL CHECK(state IN {_choices(_JOB_STATES)}),
        state_version INTEGER NOT NULL DEFAULT 1 CHECK(state_version>=1),
        principal_method TEXT NOT NULL,
        principal_class TEXT NOT NULL,
        principal_subject TEXT NOT NULL,
        authority_digest TEXT NOT NULL CHECK({_hex("authority_digest", 64)}),
        target_id TEXT NOT NULL REFERENCES targets,
        policy_version INTEGER NOT NULL REFERENCES product_policies,
        intent_digest TEXT NOT NULL CHECK({_hex("intent_digest", 64)}),
        created_at TEXT NOT NULL CHECK(length(created_at) BETWEEN 1 AND 64
            AND instr(created_at,char(0))=0),
        item_count INTEGER NOT NULL CHECK(item_count BETWEEN 0 AND 100),
        specification_bytes INTEGER NOT NULL CHECK(specification_bytes BETWEEN 1 AND 8388608),
        reserved_bytes INTEGER NOT NULL CHECK(reserved_bytes>=0),
        admission_sealed INTEGER NOT NULL DEFAULT 0 CHECK(admission_sealed IN (0,1)),
        event_sequence INTEGER NOT NULL DEFAULT 0 CHECK(event_sequence>=0),
        cancellation_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancellation_requested IN (0,1)),
        history_expired INTEGER NOT NULL DEFAULT 0 CHECK(history_expired IN (0,1)),
        terminal_at TEXT,
        terminal_summary TEXT,
        CHECK({_principal()}),
        CHECK((state IN {_TERMINAL} AND terminal_at IS NOT NULL AND terminal_summary IS NOT NULL)
            OR (state NOT IN {_TERMINAL} AND terminal_at IS NULL AND terminal_summary IS NULL)),
        CHECK(state<>'cancel_requested' OR cancellation_requested=1),
        CHECK(history_expired=0 OR state IN {_TERMINAL}),
        CHECK(terminal_summary IS NULL OR CASE WHEN json_valid(terminal_summary) THEN
            json_type(terminal_summary) IS 'object'
            AND length(CAST(terminal_summary AS BLOB)) BETWEEN 1 AND 65536
            AND json_type(terminal_summary,'$.state') IS 'text'
            AND json_extract(terminal_summary,'$.state') IS state
            AND json_type(terminal_summary,'$.completed_at') IS 'text'
            AND json_extract(terminal_summary,'$.completed_at') IS terminal_at
            ELSE 0 END),
        UNIQUE(job_id,command,intent_digest),
        UNIQUE(job_id,command),
        UNIQUE(job_id,principal_method,principal_class,principal_subject),
        UNIQUE(job_id,admission_sealed),
        FOREIGN KEY(job_id,admission_sealed) REFERENCES job_admission_seals(job_id,sealed)
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT""",
    """CREATE TABLE job_admission_seals(
        job_id TEXT PRIMARY KEY,
        sealed INTEGER NOT NULL CHECK(sealed=1),
        UNIQUE(job_id,sealed),
        FOREIGN KEY(job_id,sealed) REFERENCES jobs(job_id,admission_sealed)
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE job_specifications(
        job_id TEXT PRIMARY KEY,
        command TEXT NOT NULL,
        intent_digest TEXT NOT NULL,
        schema_version INTEGER NOT NULL CHECK(schema_version=1),
        specification TEXT NOT NULL CHECK(CASE WHEN json_valid(specification) THEN
            length(CAST(specification AS BLOB)) BETWEEN 1 AND 8388608
            AND json_type(specification) IS 'object'
            AND json_type(specification,'$.schema_version') IS 'integer'
            AND json_extract(specification,'$.schema_version') IS schema_version
            AND json_type(specification,'$.namespace') IS 'text'
            AND json_extract(specification,'$.namespace') IS 'jobs-v1'
            AND json_type(specification,'$.command') IS 'text'
            AND json_extract(specification,'$.command') IS command ELSE 0 END),
        FOREIGN KEY(job_id,command,intent_digest) REFERENCES jobs(job_id,command,intent_digest)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_items(
        job_id TEXT NOT NULL REFERENCES jobs(job_id),
        ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 0 AND 99),
        repository_key INTEGER NOT NULL,
        configuration_version INTEGER NOT NULL,
        desired_revision TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN {_choices(_ITEM_STATES)}),
        commit_sha TEXT CHECK(commit_sha IS NULL OR {_hex("commit_sha", 40)}),
        CHECK(state NOT IN ('transferring','prepared','publishing','reconciling','succeeded')
            OR commit_sha IS NOT NULL),
        PRIMARY KEY(job_id,ordinal),
        UNIQUE(job_id,repository_key),
        FOREIGN KEY(repository_key,configuration_version) REFERENCES library_versions
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_bindings(
        principal_method TEXT NOT NULL,
        principal_class TEXT NOT NULL,
        principal_subject TEXT NOT NULL,
        key_digest TEXT NOT NULL CHECK({_hex("key_digest", 64)}),
        request_digest TEXT NOT NULL CHECK({_hex("request_digest", 64)}),
        command TEXT NOT NULL,
        job_id TEXT NOT NULL,
        created_at TEXT NOT NULL CHECK(length(created_at) BETWEEN 1 AND 64
            AND instr(created_at,char(0))=0),
        namespace TEXT NOT NULL CHECK(namespace='jobs-v1'),
        CHECK({_principal()}),
        PRIMARY KEY(principal_method,principal_class,principal_subject,key_digest),
        FOREIGN KEY(job_id,principal_method,principal_class,principal_subject)
            REFERENCES jobs(job_id,principal_method,principal_class,principal_subject),
        FOREIGN KEY(job_id,command) REFERENCES jobs(job_id,command)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_events(
        job_id TEXT NOT NULL REFERENCES jobs(job_id),
        sequence INTEGER NOT NULL CHECK(sequence>0),
        schema_version INTEGER NOT NULL CHECK(schema_version=1),
        kind TEXT NOT NULL CHECK(kind IN {_choices(_EVENT_KINDS)}),
        occurred_at TEXT NOT NULL CHECK(length(occurred_at) BETWEEN 1 AND 64
            AND instr(occurred_at,char(0))=0),
        event TEXT NOT NULL CHECK(CASE WHEN json_valid(event) THEN
            length(CAST(event AS BLOB)) BETWEEN 1 AND 65536
            AND json_type(event) IS 'object'
            AND json_type(event,'$.schema_version') IS 'integer'
            AND json_extract(event,'$.schema_version') IS schema_version
            AND json_type(event,'$.job_id') IS 'text'
            AND json_extract(event,'$.job_id') IS job_id
            AND json_type(event,'$.sequence') IS 'integer'
            AND json_extract(event,'$.sequence') IS sequence
            AND json_type(event,'$.kind') IS 'text'
            AND json_extract(event,'$.kind') IS kind
            AND json_type(event,'$.at') IS 'text'
            AND json_extract(event,'$.at') IS occurred_at ELSE 0 END),
        PRIMARY KEY(job_id,sequence)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_results(
        job_id TEXT PRIMARY KEY REFERENCES jobs(job_id),
        result TEXT NOT NULL CHECK(CASE WHEN json_valid(result) THEN
            json_type(result) IS 'object' ELSE 0 END),
        digest TEXT NOT NULL CHECK({_hex("digest", 64)}),
        byte_count INTEGER NOT NULL CHECK(byte_count BETWEEN 1 AND 4194304
            AND byte_count=length(CAST(result AS BLOB)))
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_legacy_fences(
        namespace TEXT NOT NULL CHECK(namespace<>'jobs-v1'
            AND length(namespace) BETWEEN 1 AND 64 AND instr(namespace,char(0))=0),
        principal_scope TEXT NOT NULL CHECK(length(principal_scope) BETWEEN 1 AND 256
            AND instr(principal_scope,char(0))=0),
        key_digest TEXT NOT NULL CHECK({_hex("key_digest", 64)}),
        source_digest TEXT NOT NULL CHECK({_hex("source_digest", 64)}),
        state TEXT NOT NULL CHECK(state IN ('unknown','closed','succeeded','failed')),
        operation_id TEXT CHECK(operation_id IS NULL OR {_hex("operation_id", 32)}),
        recorded_at TEXT NOT NULL CHECK(length(recorded_at) BETWEEN 1 AND 64
            AND instr(recorded_at,char(0))=0),
        provenance TEXT NOT NULL CHECK(CASE WHEN json_valid(provenance) THEN
            length(CAST(provenance AS BLOB)) BETWEEN 1 AND 65536
            AND json_type(provenance) IS 'object' ELSE 0 END),
        PRIMARY KEY(namespace,principal_scope,key_digest)
    ) STRICT, WITHOUT ROWID""",
    """CREATE INDEX jobs_runnable ON jobs(state,cancellation_requested,job_number)""",
    """CREATE INDEX jobs_history ON jobs(job_number DESC,job_id)""",
    """CREATE INDEX jobs_principal_history
        ON jobs(principal_method,principal_class,principal_subject,job_number DESC)""",
    """CREATE INDEX jobs_coalescing
        ON jobs(principal_method,principal_class,principal_subject,command,intent_digest,state)""",
    """CREATE UNIQUE INDEX jobs_queued_intent
        ON jobs(principal_method,principal_class,principal_subject,command,intent_digest)
        WHERE state='queued' AND cancellation_requested=0 AND admission_sealed=1""",
    """CREATE INDEX job_bindings_job ON job_bindings(job_id)""",
    """CREATE TRIGGER jobs_begin_unsealed BEFORE INSERT ON jobs
        WHEN NEW.state<>'queued' OR NEW.state_version<>1 OR NEW.admission_sealed<>0
            OR NEW.event_sequence<>0 OR NEW.cancellation_requested<>0 OR NEW.history_expired<>0
        BEGIN SELECT RAISE(ABORT,'job admission must begin queued and unsealed'); END""",
    """CREATE TRIGGER jobs_no_replacement BEFORE INSERT ON jobs WHEN EXISTS(
        SELECT 1 FROM jobs WHERE job_id=NEW.job_id OR job_number=NEW.job_number)
        BEGIN SELECT RAISE(ABORT,'job identities cannot be replaced'); END""",
    """CREATE TRIGGER jobs_identity_immutable BEFORE UPDATE ON jobs
        WHEN NEW.job_number IS NOT OLD.job_number OR NEW.job_id IS NOT OLD.job_id
            OR NEW.command IS NOT OLD.command OR NEW.principal_method IS NOT OLD.principal_method
            OR NEW.principal_class IS NOT OLD.principal_class
            OR NEW.principal_subject IS NOT OLD.principal_subject
            OR NEW.authority_digest IS NOT OLD.authority_digest
            OR NEW.target_id IS NOT OLD.target_id OR NEW.policy_version IS NOT OLD.policy_version
            OR NEW.intent_digest IS NOT OLD.intent_digest OR NEW.created_at IS NOT OLD.created_at
            OR NEW.item_count IS NOT OLD.item_count
            OR NEW.specification_bytes IS NOT OLD.specification_bytes
            OR NEW.reserved_bytes IS NOT OLD.reserved_bytes
        BEGIN SELECT RAISE(ABORT,'immutable job admission identity'); END""",
    f"""CREATE TRIGGER jobs_lifecycle BEFORE UPDATE ON jobs
        WHEN (NEW.state<>OLD.state AND (OLD.admission_sealed<>1 OR NOT ({_JOB_TRANSITION})))
            OR NEW.state_version<>OLD.state_version+(NEW.state<>OLD.state)
            OR (NEW.cancellation_requested<OLD.cancellation_requested
                AND NOT (NEW.state IN {_TERMINAL} AND OLD.state NOT IN {_TERMINAL}))
            OR (OLD.state IN {_TERMINAL} AND (NEW.terminal_at IS NOT OLD.terminal_at
                OR NEW.terminal_summary IS NOT OLD.terminal_summary
                OR NEW.cancellation_requested<>OLD.cancellation_requested))
            OR (NEW.cancellation_requested>OLD.cancellation_requested
                AND OLD.state IN {_TERMINAL})
            OR NEW.history_expired<OLD.history_expired
        BEGIN SELECT RAISE(ABORT,'invalid job lifecycle change'); END""",
    """CREATE TRIGGER jobs_event_counter BEFORE UPDATE OF event_sequence ON jobs
        WHEN NEW.event_sequence<>OLD.event_sequence+1 OR NOT EXISTS(
            SELECT 1 FROM job_events WHERE job_id=OLD.job_id AND sequence=NEW.event_sequence)
        BEGIN SELECT RAISE(ABORT,'job event sequence follows append-only events'); END""",
    """CREATE TRIGGER jobs_seal_change BEFORE UPDATE OF admission_sealed ON jobs
        WHEN OLD.admission_sealed<>0 OR NEW.admission_sealed<>1
            OR OLD.event_sequence<>0 OR NEW.event_sequence<>1
            OR NOT EXISTS(SELECT 1 FROM job_admission_seals WHERE job_id=OLD.job_id AND sealed=1)
        BEGIN SELECT RAISE(ABORT,'job admission seal is permanent'); END""",
    """CREATE TRIGGER specifications_before_seal BEFORE INSERT ON job_specifications
        WHEN NOT EXISTS(SELECT 1 FROM jobs WHERE job_id=NEW.job_id AND admission_sealed=0
            AND specification_bytes=length(CAST(NEW.specification AS BLOB)))
            OR EXISTS(SELECT 1 FROM job_specifications WHERE job_id=NEW.job_id)
        BEGIN SELECT RAISE(ABORT,'specification must match unsealed admission'); END""",
    """CREATE TRIGGER items_before_seal BEFORE INSERT ON job_items
        WHEN NEW.state<>'queued' OR NOT EXISTS(SELECT 1 FROM jobs
            WHERE job_id=NEW.job_id AND admission_sealed=0 AND NEW.ordinal<item_count)
            OR NOT EXISTS(SELECT 1 FROM library_versions WHERE repository_key=NEW.repository_key
                AND version=NEW.configuration_version AND desired_revision IS NEW.desired_revision)
            OR EXISTS(SELECT 1 FROM job_items WHERE job_id=NEW.job_id
                AND (ordinal=NEW.ordinal OR repository_key=NEW.repository_key))
        BEGIN SELECT RAISE(ABORT,'item must match unsealed configuration intent'); END""",
    """CREATE TRIGGER items_identity_immutable BEFORE UPDATE ON job_items
        WHEN NEW.job_id IS NOT OLD.job_id OR NEW.ordinal IS NOT OLD.ordinal
            OR NEW.repository_key IS NOT OLD.repository_key
            OR NEW.configuration_version IS NOT OLD.configuration_version
            OR NEW.desired_revision IS NOT OLD.desired_revision
            OR (OLD.commit_sha IS NOT NULL AND NEW.commit_sha IS NOT OLD.commit_sha)
            OR (OLD.state IN ('succeeded','failed','cancelled')
                AND NEW.commit_sha IS NOT OLD.commit_sha)
        BEGIN SELECT RAISE(ABORT,'immutable item intent and resolved revision'); END""",
    f"""CREATE TRIGGER items_lifecycle BEFORE UPDATE OF state ON job_items
        WHEN NEW.state<>OLD.state AND NOT ({_ITEM_TRANSITION})
        BEGIN SELECT RAISE(ABORT,'invalid item lifecycle change'); END""",
    """CREATE TRIGGER items_only_after_seal BEFORE UPDATE OF state ON job_items
        WHEN NEW.state<>OLD.state AND NOT EXISTS(
            SELECT 1 FROM jobs WHERE job_id=OLD.job_id AND admission_sealed=1)
        BEGIN SELECT RAISE(ABORT,'item lifecycle requires sealed admission'); END""",
    """CREATE TRIGGER bindings_queued_only BEFORE INSERT ON job_bindings
        WHEN NOT EXISTS(SELECT 1 FROM jobs WHERE job_id=NEW.job_id AND state='queued'
            AND cancellation_requested=0 AND history_expired=0)
        BEGIN SELECT RAISE(ABORT,'new binding requires uncancelled queued work'); END""",
    """CREATE TRIGGER bindings_no_replacement BEFORE INSERT ON job_bindings WHEN EXISTS(
        SELECT 1 FROM job_bindings WHERE principal_method=NEW.principal_method
            AND principal_class=NEW.principal_class AND principal_subject=NEW.principal_subject
            AND key_digest=NEW.key_digest)
        BEGIN SELECT RAISE(ABORT,'submission identity cannot be replaced'); END""",
    """CREATE TRIGGER events_append BEFORE INSERT ON job_events
        WHEN NOT EXISTS(SELECT 1 FROM jobs WHERE job_id=NEW.job_id
                AND history_expired=0 AND NEW.sequence=event_sequence+1)
            OR EXISTS(SELECT 1 FROM job_events WHERE job_id=NEW.job_id AND sequence=NEW.sequence)
            OR (NEW.sequence=1 AND (NEW.kind<>'admitted' OR NOT EXISTS(
                SELECT 1 FROM jobs WHERE job_id=NEW.job_id AND admission_sealed=0
                    AND state='queued' AND state_version=1 AND event_sequence=0
                    AND item_count=(SELECT count(*) FROM job_items WHERE job_id=NEW.job_id)
                    AND NOT EXISTS(SELECT 1 FROM job_items
                        WHERE job_id=NEW.job_id AND state<>'queued')
                    AND (SELECT count(*) FROM job_specifications WHERE job_id=NEW.job_id)=1
                    AND EXISTS(SELECT 1 FROM job_bindings WHERE job_id=NEW.job_id)
                    AND CASE WHEN json_valid(NEW.event) THEN
                    json_type(NEW.event,'$.data') IS 'object'
                    AND json_type(NEW.event,'$.data.command') IS 'text'
                    AND json_extract(NEW.event,'$.data.command') IS command
                    AND json_type(NEW.event,'$.data.item_count') IS 'integer'
                    AND json_extract(NEW.event,'$.data.item_count') IS item_count
                    AND json_type(NEW.event,'$.data.policy_version') IS 'integer'
                    AND json_extract(NEW.event,'$.data.policy_version') IS policy_version
                    AND json_type(NEW.event,'$.data.selected_repositories') IS 'integer'
                    AND EXISTS(SELECT 1 FROM job_specifications s WHERE s.job_id=NEW.job_id
                        AND json_type(s.specification,'$.entries') IS 'array'
                        AND json_extract(NEW.event,'$.data.selected_repositories')
                            IS json_array_length(s.specification,'$.entries')) ELSE 0 END)))
            OR (NEW.sequence>1 AND NEW.kind='admitted')
        BEGIN SELECT RAISE(ABORT,'event must extend a complete durable admission'); END""",
    """CREATE TRIGGER seals_require_admission BEFORE INSERT ON job_admission_seals
        WHEN NOT EXISTS(SELECT 1 FROM jobs WHERE job_id=NEW.job_id AND admission_sealed=0
                AND event_sequence=0) OR NOT EXISTS(SELECT 1 FROM job_events
                WHERE job_id=NEW.job_id AND sequence=1 AND kind='admitted')
            OR EXISTS(SELECT 1 FROM job_admission_seals WHERE job_id=NEW.job_id)
        BEGIN SELECT RAISE(ABORT,'admission seal requires the first event'); END""",
    """CREATE TRIGGER events_seal_admission AFTER INSERT ON job_events WHEN NEW.sequence=1
        BEGIN
            INSERT INTO job_admission_seals(job_id,sealed) VALUES(NEW.job_id,1);
            UPDATE jobs SET admission_sealed=1,event_sequence=1 WHERE job_id=NEW.job_id;
        END""",
    """CREATE TRIGGER events_advance AFTER INSERT ON job_events WHEN NEW.sequence>1
        BEGIN UPDATE jobs SET event_sequence=NEW.sequence WHERE job_id=NEW.job_id; END""",
    """CREATE TRIGGER results_before_terminal BEFORE INSERT ON job_results
        WHEN NOT EXISTS(SELECT 1 FROM jobs WHERE job_id=NEW.job_id AND admission_sealed=1
            AND state NOT IN ('succeeded','failed','cancelled') AND history_expired=0)
            OR EXISTS(SELECT 1 FROM job_results WHERE job_id=NEW.job_id)
        BEGIN SELECT RAISE(ABORT,'result must precede terminal outcome'); END""",
    """CREATE TRIGGER legacy_fences_no_replacement BEFORE INSERT ON job_legacy_fences WHEN EXISTS(
        SELECT 1 FROM job_legacy_fences WHERE namespace=NEW.namespace
            AND principal_scope=NEW.principal_scope AND key_digest=NEW.key_digest)
        BEGIN SELECT RAISE(ABORT,'legacy submission closure cannot be replaced'); END""",
    *(trigger for table in ("jobs", "job_items") for trigger in _retain(table, updates=False)),
    *(
        trigger
        for table in (
            "job_admission_seals",
            "job_specifications",
            "job_bindings",
            "job_legacy_fences",
        )
        for trigger in _retain(table)
    ),
    *(
        f"CREATE TRIGGER immutable_{table} BEFORE UPDATE ON {table} "
        "BEGIN SELECT RAISE(ABORT,'immutable job evidence'); END"
        for table in ("job_events", "job_results")
    ),
    """CREATE TRIGGER retain_job_events BEFORE DELETE ON job_events WHEN NOT EXISTS(
        SELECT 1 FROM jobs WHERE job_id=OLD.job_id AND state IN ('succeeded','failed','cancelled')
        AND history_expired=1) BEGIN SELECT RAISE(ABORT,'job history is not expired'); END""",
    """CREATE TRIGGER retain_job_results BEFORE DELETE ON job_results WHEN NOT EXISTS(
        SELECT 1 FROM jobs WHERE job_id=OLD.job_id AND state IN ('succeeded','failed','cancelled')
        AND history_expired=1) BEGIN SELECT RAISE(ABORT,'job history is not expired'); END""",
    """CREATE TRIGGER seal_library_tags_insert BEFORE INSERT ON library_tags WHEN EXISTS(
        SELECT 1 FROM library_heads WHERE repository_key=NEW.repository_key
        AND current_version>=NEW.version)
        BEGIN SELECT RAISE(ABORT,'published Library version children are immutable'); END""",
    """CREATE TRIGGER seal_library_dependencies_insert
        BEFORE INSERT ON library_dependencies WHEN EXISTS(
        SELECT 1 FROM library_heads WHERE repository_key=NEW.repository_key
        AND current_version>=NEW.version)
        BEGIN SELECT RAISE(ABORT,'published Library version children are immutable'); END""",
    """CREATE TRIGGER policies_no_replacement BEFORE INSERT ON product_policies WHEN EXISTS(
        SELECT 1 FROM product_policies WHERE version=NEW.version)
        BEGIN SELECT RAISE(ABORT,'product policy versions cannot be replaced'); END""",
    """CREATE TRIGGER library_versions_no_replacement BEFORE INSERT ON library_versions WHEN EXISTS(
        SELECT 1 FROM library_versions
        WHERE repository_key=NEW.repository_key AND version=NEW.version)
        BEGIN SELECT RAISE(ABORT,'Library versions cannot be replaced'); END""",
    """CREATE TRIGGER configuration_audit_no_replacement BEFORE INSERT ON configuration_audit
        WHEN EXISTS(SELECT 1 FROM configuration_audit WHERE edit_id=NEW.edit_id)
        BEGIN SELECT RAISE(ABORT,'configuration audit cannot be replaced'); END""",
    """CREATE TRIGGER configuration_owner_no_replacement BEFORE INSERT ON configuration_owner
        WHEN EXISTS(SELECT 1 FROM configuration_owner WHERE singleton=NEW.singleton)
        BEGIN SELECT RAISE(ABORT,'configuration authority cannot be replaced'); END""",
    """CREATE TRIGGER library_heads_no_replacement BEFORE INSERT ON library_heads WHEN EXISTS(
        SELECT 1 FROM library_heads WHERE repository_key=NEW.repository_key)
        BEGIN SELECT RAISE(ABORT,'Library heads must advance without replacement'); END""",
    """CREATE TRIGGER library_tags_no_replacement BEFORE INSERT ON library_tags WHEN EXISTS(
        SELECT 1 FROM library_tags WHERE repository_key=NEW.repository_key
            AND version=NEW.version AND tag=NEW.tag)
        BEGIN SELECT RAISE(ABORT,'Library tag history cannot be replaced'); END""",
    """CREATE TRIGGER library_dependencies_no_replacement BEFORE INSERT ON library_dependencies
        WHEN EXISTS(SELECT 1 FROM library_dependencies WHERE repository_key=NEW.repository_key
            AND version=NEW.version AND (ordinal=NEW.ordinal OR dependency_id=NEW.dependency_id))
        BEGIN SELECT RAISE(ABORT,'Library dependency history cannot be replaced'); END""",
)
