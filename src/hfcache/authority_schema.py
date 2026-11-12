"""Append-only migration11: inert migration evidence and native admission closure.

Protected maintenance permission is a live process capability, never a SQL flag.
Rows remain useful provenance after subsequent accepted migrations are appended.
"""

# All identifiers below are fixed trusted schema fragments.
# ruff: noqa: S608

from hfcache.job_attempt_schema import _time
from hfcache.read_projection_schema import _hex

ADMISSION_WRITABLE_SQL = """NOT EXISTS(SELECT 1 FROM authority_state
    WHERE phase<>'selected' OR admission_frozen<>0)"""
_IMPORT = """EXISTS(SELECT 1 FROM authority_state s
    JOIN authority_config_imports i ON i.generation=s.generation
    WHERE s.phase='importing' AND s.admission_frozen=1
        AND NOT EXISTS(SELECT 1 FROM authority_config_seals))"""
_SCHEDULE_IMPORT = """EXISTS(SELECT 1 FROM authority_state s
    JOIN authority_schedule_imports i ON i.generation=s.generation
    WHERE s.phase='importing' AND i.schedule_id=NEW.schedule_id)"""


def _immutable(table: str) -> tuple[str, ...]:
    return tuple(
        f"CREATE TRIGGER retain_{table}_{action} BEFORE {action} ON {table} "
        "BEGIN SELECT RAISE(ABORT,'immutable migration evidence'); END"
        for action in ("UPDATE", "DELETE")
    )


def _gate(table: str, action: str, exception: str = "0") -> str:
    return f"""CREATE TRIGGER authority_gate_{table}_{action} BEFORE {action} ON {table}
        WHEN NOT ({ADMISSION_WRITABLE_SQL}) AND NOT ({exception})
        BEGIN SELECT RAISE(ABORT,'database authority admissions are frozen'); END"""


def _no_replace(table: str, predicate: str) -> str:
    return f"""CREATE TRIGGER no_replace_{table} BEFORE INSERT ON {table}
        WHEN EXISTS(SELECT 1 FROM {table} WHERE {predicate})
        BEGIN SELECT RAISE(ABORT,'migration evidence cannot be replaced'); END"""


AUTHORITY_SCHEMA = (
    """CREATE TABLE authority_limits(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        stored_source_bytes_limit INTEGER NOT NULL
            CHECK(stored_source_bytes_limit BETWEEN 1024 AND 1073741824)
    ) STRICT""",
    "INSERT INTO authority_limits VALUES(1,1073741824)",
    """CREATE TRIGGER authority_limits_lower_only BEFORE UPDATE ON authority_limits
        WHEN NEW.singleton<>OLD.singleton
            OR NEW.stored_source_bytes_limit>=OLD.stored_source_bytes_limit
            OR EXISTS(SELECT 1 FROM authority_state) OR EXISTS(SELECT 1 FROM authority_runs)
        BEGIN SELECT RAISE(ABORT,'import capacity can only decrease before initialization'); END""",
    """CREATE TRIGGER retain_authority_limits BEFORE DELETE ON authority_limits
        BEGIN SELECT RAISE(ABORT,'import capacity cannot be discarded'); END""",
    _no_replace("authority_limits", "singleton=NEW.singleton"),
    f"""CREATE TABLE authority_runs(
        generation TEXT PRIMARY KEY CHECK({_hex("generation", 32)}),
        archive_id TEXT NOT NULL, controller_id TEXT NOT NULL, lock_inode TEXT NOT NULL,
        bootstrap_digest TEXT NOT NULL CHECK({_hex("bootstrap_digest", 64)}),
        schema_version INTEGER NOT NULL CHECK(schema_version BETWEEN 11 AND 2147483647),
        checksums_json TEXT NOT NULL CHECK(json_valid(checksums_json)
            AND length(CAST(checksums_json AS BLOB))<=65536),
        sources_digest TEXT NOT NULL CHECK({_hex("sources_digest", 64)}),
        backup_digest TEXT NOT NULL CHECK({_hex("backup_digest", 64)}),
        expected_records INTEGER NOT NULL CHECK(expected_records BETWEEN 1 AND 8192),
        total_bytes INTEGER NOT NULL CHECK(total_bytes BETWEEN 1 AND 536870912),
        expected_json TEXT NOT NULL CHECK(json_valid(expected_json)
            AND length(CAST(expected_json AS BLOB))<=1048576),
        plan_json TEXT NOT NULL CHECK(json_valid(plan_json)
            AND length(CAST(plan_json AS BLOB))<=65536),
        files_json TEXT NOT NULL CHECK(json_valid(files_json)
            AND length(CAST(files_json AS BLOB))<=4194304),
        created_at TEXT NOT NULL CHECK({_time("created_at")}),
        delegation_json TEXT CHECK(delegation_json IS NULL OR (json_valid(delegation_json)
            AND length(CAST(delegation_json AS BLOB))<=65536))
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE authority_state(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        generation TEXT REFERENCES authority_runs,
        archive_id TEXT NOT NULL, controller_id TEXT NOT NULL, lock_inode TEXT NOT NULL,
        bootstrap_digest TEXT NOT NULL CHECK({_hex("bootstrap_digest", 64)}),
        phase TEXT NOT NULL CHECK(phase IN
            ('unselected','importing','verified','selected','frozen','restore_paused')),
        admission_frozen INTEGER NOT NULL CHECK(admission_frozen IN (0,1)),
        verification_digest TEXT CHECK(verification_digest IS NULL OR
            {_hex("verification_digest", 64)}),
        state_version INTEGER NOT NULL CHECK(state_version BETWEEN 1 AND 100000),
        transition_id TEXT NOT NULL UNIQUE CHECK({_hex("transition_id", 32)}),
        proof_digest TEXT NOT NULL CHECK({_hex("proof_digest", 64)}),
        updated_at TEXT NOT NULL CHECK({_time("updated_at")}),
        CHECK((phase='selected')=(admission_frozen=0)),
        CHECK(phase NOT IN ('importing','verified','selected','restore_paused')
            OR generation IS NOT NULL),
        CHECK(phase NOT IN ('verified','selected','restore_paused')
            OR verification_digest IS NOT NULL)
    ) STRICT""",
    f"""CREATE TABLE authority_transitions(
        state_version INTEGER PRIMARY KEY, transition_id TEXT NOT NULL UNIQUE,
        generation TEXT REFERENCES authority_runs, phase TEXT NOT NULL,
        admission_frozen INTEGER NOT NULL, verification_digest TEXT,
        proof_digest TEXT NOT NULL CHECK({_hex("proof_digest", 64)}),
        occurred_at TEXT NOT NULL CHECK({_time("occurred_at")})
    ) STRICT""",
    f"""CREATE TABLE authority_sources(
        source_number INTEGER PRIMARY KEY AUTOINCREMENT,
        generation TEXT NOT NULL REFERENCES authority_runs,
        family TEXT NOT NULL CHECK(family IN ('configuration','api_operation',
            'verifier_operation','intent_disposition','scheduled_observation',
            'host_configuration','host_schedule','host_observer','legacy_schedule')),
        source_id TEXT NOT NULL CHECK(length(source_id) BETWEEN 1 AND 512),
        original_id TEXT NOT NULL CHECK(length(original_id) BETWEEN 1 AND 512),
        source_digest TEXT NOT NULL CHECK({_hex("source_digest", 64)}),
        evidence_digest TEXT NOT NULL CHECK({_hex("evidence_digest", 64)}),
        byte_count INTEGER NOT NULL CHECK(byte_count BETWEEN 1 AND 8388608),
        record_json TEXT NOT NULL CHECK(json_valid(record_json)
            AND length(CAST(record_json AS BLOB))<=8388608),
        raw_text TEXT CHECK(raw_text IS NULL OR
            length(CAST(raw_text AS BLOB))=byte_count),
        result_text TEXT CHECK(result_text IS NULL OR
            length(CAST(result_text AS BLOB))<=8388608),
        UNIQUE(generation,family,source_id,original_id),
        CHECK((family='scheduled_observation')=(raw_text IS NULL))
    ) STRICT""",
    f"""CREATE TABLE authority_legacy_bindings(
        namespace TEXT NOT NULL CHECK(namespace IN ('legacy-public','legacy-verifier')),
        principal_class TEXT NOT NULL CHECK(principal_class IN ('rest-reader','rest-writer')),
        key_digest TEXT NOT NULL CHECK({_hex("key_digest", 64)}),
        source_number INTEGER NOT NULL REFERENCES authority_sources,
        original_id TEXT NOT NULL CHECK(length(original_id) BETWEEN 1 AND 512
            AND instr(original_id,char(0))=0), outcome TEXT NOT NULL CHECK(outcome IN
            ('known_original','unknown','not_admitted','retired_unknown','observation_only')),
        PRIMARY KEY(namespace,principal_class,key_digest)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE authority_config_imports(
        generation TEXT PRIMARY KEY REFERENCES authority_runs,
        source_number INTEGER NOT NULL UNIQUE REFERENCES authority_sources,
        edit_id TEXT NOT NULL UNIQUE CHECK({_hex("edit_id", 32)}),
        interchange_json TEXT NOT NULL CHECK(json_valid(interchange_json)
            AND length(CAST(interchange_json AS BLOB))<=8388608),
        interchange_digest TEXT NOT NULL CHECK({_hex("interchange_digest", 64)})
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE authority_config_seals(
        generation TEXT PRIMARY KEY REFERENCES authority_config_imports,
        edit_id TEXT NOT NULL UNIQUE REFERENCES configuration_audit,
        sealed_at TEXT NOT NULL CHECK({_time("sealed_at")})
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE authority_schedule_imports(
        schedule_id TEXT PRIMARY KEY CHECK({_hex("schedule_id", 32)}),
        generation TEXT NOT NULL REFERENCES authority_runs,
        source_number INTEGER NOT NULL UNIQUE REFERENCES authority_sources,
        import_json TEXT NOT NULL CHECK(json_valid(import_json)
            AND length(CAST(import_json AS BLOB))<=524288)
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE authority_verifications(
        generation TEXT PRIMARY KEY REFERENCES authority_runs,
        manifest_json TEXT NOT NULL CHECK(json_valid(manifest_json)
            AND length(CAST(manifest_json AS BLOB))<=4194304),
        verification_digest TEXT NOT NULL UNIQUE CHECK({_hex("verification_digest", 64)}),
        verified_at TEXT NOT NULL CHECK({_time("verified_at")})
    ) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER authority_owner_insert BEFORE INSERT ON authority_state
        WHEN NEW.state_version<>1 OR NEW.phase<>'frozen' OR NEW.generation IS NOT NULL
            OR NEW.verification_digest IS NOT NULL OR NOT EXISTS(SELECT 1 FROM controller c
            WHERE c.singleton=1 AND c.archive_id=NEW.archive_id
                AND c.controller_id=NEW.controller_id AND c.lock_inode=NEW.lock_inode)
        BEGIN SELECT RAISE(ABORT,'authority owner binding differs'); END""",
    """CREATE TRIGGER authority_owner_update BEFORE UPDATE ON authority_state
        WHEN NEW.singleton<>OLD.singleton OR NEW.archive_id<>OLD.archive_id
            OR NEW.controller_id<>OLD.controller_id OR NEW.lock_inode<>OLD.lock_inode
            OR NEW.bootstrap_digest<>OLD.bootstrap_digest
            OR (OLD.generation IS NOT NULL AND NEW.generation IS NOT OLD.generation)
            OR (OLD.verification_digest IS NOT NULL
                AND NEW.verification_digest IS NOT OLD.verification_digest)
            OR NEW.state_version<>OLD.state_version+1 OR NEW.transition_id=OLD.transition_id
        BEGIN SELECT RAISE(ABORT,'authority identity or transition differs'); END""",
    """CREATE TRIGGER authority_phase_transition BEFORE UPDATE ON authority_state
        WHEN NOT ((OLD.phase IN ('unselected','frozen') AND NEW.phase IN
            ('importing','selected','frozen','restore_paused'))
            OR (OLD.phase='importing' AND NEW.phase IN ('verified','frozen'))
            OR (OLD.phase='verified' AND NEW.phase IN ('selected','frozen'))
            OR (OLD.phase='selected' AND NEW.phase IN ('frozen','restore_paused'))
            OR (OLD.phase='restore_paused' AND NEW.phase IN ('selected','frozen')))
        BEGIN SELECT RAISE(ABORT,'invalid authority phase transition'); END""",
    """CREATE TRIGGER authority_verification_binding BEFORE UPDATE ON authority_state
        WHEN NEW.verification_digest IS NOT NULL AND NOT EXISTS(
            SELECT 1 FROM authority_verifications v WHERE v.generation=NEW.generation
                AND v.verification_digest=NEW.verification_digest)
        BEGIN SELECT RAISE(ABORT,'authority verification is missing'); END""",
    """CREATE TRIGGER authority_state_history_insert AFTER INSERT ON authority_state BEGIN
        INSERT INTO authority_transitions SELECT NEW.state_version,NEW.transition_id,
            NEW.generation,NEW.phase,NEW.admission_frozen,NEW.verification_digest,
            NEW.proof_digest,NEW.updated_at; END""",
    """CREATE TRIGGER authority_transition_scope BEFORE INSERT ON authority_transitions
        WHEN NOT EXISTS(SELECT 1 FROM authority_state s
            WHERE s.state_version=NEW.state_version AND s.transition_id=NEW.transition_id
                AND s.generation IS NEW.generation AND s.phase=NEW.phase
                AND s.admission_frozen=NEW.admission_frozen
                AND s.verification_digest IS NEW.verification_digest
                AND s.proof_digest=NEW.proof_digest AND s.updated_at=NEW.occurred_at)
        BEGIN SELECT RAISE(ABORT,'authority transition lacks its exact current state'); END""",
    """CREATE TRIGGER authority_state_history_update AFTER UPDATE ON authority_state BEGIN
        INSERT INTO authority_transitions SELECT NEW.state_version,NEW.transition_id,
            NEW.generation,NEW.phase,NEW.admission_frozen,NEW.verification_digest,
            NEW.proof_digest,NEW.updated_at; END""",
    """CREATE TRIGGER retain_authority_state BEFORE DELETE ON authority_state
        BEGIN SELECT RAISE(ABORT,'authority cannot be discarded'); END""",
    """CREATE TRIGGER authority_source_admission BEFORE INSERT ON authority_sources
        WHEN NOT EXISTS(SELECT 1 FROM authority_state s JOIN authority_runs r
            ON r.generation=s.generation WHERE s.phase='importing'
                AND s.generation=NEW.generation
                AND (SELECT count(*) FROM authority_sources)<r.expected_records)
            OR (SELECT coalesce(sum(byte_count+coalesce(length(CAST(result_text AS BLOB)),0)),0)
                FROM authority_sources)+NEW.byte_count+
                    coalesce(length(CAST(NEW.result_text AS BLOB)),0)>536870912
            OR (SELECT coalesce(sum(length(CAST(record_json AS BLOB))+
                coalesce(length(CAST(raw_text AS BLOB)),0)+
                coalesce(length(CAST(result_text AS BLOB)),0)+1024),0)
                FROM authority_sources)+length(CAST(NEW.record_json AS BLOB))+
                    coalesce(length(CAST(NEW.raw_text AS BLOB)),0)+
                    coalesce(length(CAST(NEW.result_text AS BLOB)),0)+1024>
                        (SELECT stored_source_bytes_limit FROM authority_limits WHERE singleton=1)
        BEGIN SELECT RAISE(ABORT,'legacy import source is outside the active bounded run'); END""",
    """CREATE TRIGGER authority_source_shape BEFORE INSERT ON authority_sources
        WHEN NEW.record_json->>'$.schema_version' IS NOT 1
            OR NEW.record_json->>'$.source_version' IS NOT 1
            OR NEW.record_json->>'$.family' IS NOT NEW.family
            OR NEW.record_json->>'$.source_id' IS NOT NEW.source_id
            OR NEW.record_json->>'$.original_id' IS NOT NEW.original_id
            OR NEW.record_json->>'$.source_digest' IS NOT NEW.source_digest
            OR NEW.record_json->>'$.byte_count' IS NOT NEW.byte_count
            OR json_type(NEW.record_json,'$.raw_text') IS NOT NULL
            OR json_type(NEW.record_json,'$.result_text') IS NOT NULL
            OR NOT EXISTS(SELECT 1 FROM authority_runs r,json_each(r.expected_json) e
                WHERE r.generation=NEW.generation AND e.value=NEW.evidence_digest)
            OR EXISTS(SELECT 1 FROM authority_sources s WHERE s.generation=NEW.generation
                AND s.evidence_digest=NEW.evidence_digest)
        BEGIN SELECT RAISE(ABORT,'legacy source shape or expected digest differs'); END""",
    """CREATE TRIGGER authority_run_binding BEFORE INSERT ON authority_runs
        WHEN EXISTS(SELECT 1 FROM authority_runs) OR NOT EXISTS(SELECT 1 FROM authority_state s
            WHERE s.generation IS NULL AND s.phase='frozen' AND s.archive_id=NEW.archive_id
                AND s.controller_id=NEW.controller_id AND s.lock_inode=NEW.lock_inode
                AND s.bootstrap_digest=NEW.bootstrap_digest)
        BEGIN SELECT RAISE(ABORT,'authority run owner differs'); END""",
    f"""CREATE TRIGGER authority_delegation_shape BEFORE INSERT ON authority_runs
        WHEN NEW.delegation_json IS NOT NULL AND NOT coalesce((CASE
            WHEN json_valid(NEW.delegation_json) AND json_type(NEW.delegation_json)='object' THEN
                (SELECT count(*) FROM json_each(NEW.delegation_json))=7
                AND json_type(NEW.delegation_json,'$.schema_version')='integer'
                AND NEW.delegation_json->>'$.schema_version'=1
                AND NEW.delegation_json->>'$.grant'='config-write/import'
                AND json_type(NEW.delegation_json,'$.subject')='text'
                AND length(NEW.delegation_json->>'$.subject') BETWEEN 1 AND 128
                AND (NEW.delegation_json->>'$.subject') NOT GLOB '*[^A-Za-z0-9._:-]*'
                AND substr(NEW.delegation_json->>'$.subject',1,1) GLOB '[A-Za-z0-9]'
                AND json_type(NEW.delegation_json,'$.source_reference')='text'
                AND length(NEW.delegation_json->>'$.source_reference') BETWEEN 1 AND 4096
                AND instr(NEW.delegation_json->>'$.source_reference',char(0))=0
                AND {_hex("(NEW.delegation_json->>'$.root_proposal_digest')", 64)}
                AND {_hex("(NEW.delegation_json->>'$.root_guard_digest')", 64)}
                AND {_hex("(NEW.delegation_json->>'$.identity_projection_digest')", 64)}
            ELSE 0 END),0)
        BEGIN SELECT RAISE(ABORT,'maintenance delegation shape differs'); END""",
    """CREATE TRIGGER authority_legacy_binding_scope BEFORE INSERT ON authority_legacy_bindings
        WHEN (SELECT count(*) FROM authority_legacy_bindings)>=16384 OR NOT EXISTS(
            SELECT 1 FROM authority_sources source JOIN authority_state s
            USING(generation) WHERE source.source_number=NEW.source_number AND s.phase='importing'
                AND ((NEW.namespace='legacy-verifier' AND source.family='verifier_operation')
                    OR (NEW.namespace='legacy-public' AND source.family IN
                        ('api_operation','intent_disposition','scheduled_observation')))
                AND ((source.family<>'intent_disposition'
                    AND source.record_json->>'$.principal_class'=NEW.principal_class
                    AND source.record_json->>'$.key_digest'=NEW.key_digest
                    AND source.original_id=NEW.original_id
                    AND source.record_json->>'$.outcome'=NEW.outcome)
                    OR (source.family='intent_disposition' AND EXISTS(
                        SELECT 1 FROM json_each(source.raw_text,'$.entries') e
                        WHERE e.value->>'$.principal'=NEW.principal_class
                            AND e.value->>'$.key_digest'=NEW.key_digest
                            AND e.value->>'$.disposition_id'=NEW.original_id
                            AND NEW.outcome=CASE WHEN json_type(e.value,'$.review')='object'
                                THEN 'retired_unknown' ELSE e.value->>'$.state' END))))
        BEGIN SELECT RAISE(ABORT,'legacy namespace differs from its original source'); END""",
    """CREATE TRIGGER authority_schedule_source BEFORE INSERT ON authority_schedule_imports
        WHEN (SELECT count(*) FROM authority_schedule_imports)>=64 OR NOT EXISTS(
            SELECT 1 FROM authority_sources source JOIN authority_state s USING(generation)
            WHERE source.source_number=NEW.source_number AND source.family='legacy_schedule'
                AND source.generation=NEW.generation AND s.phase='importing'
                AND json(source.record_json->>'$.metadata_json')=json(NEW.import_json))
        BEGIN SELECT RAISE(ABORT,'disabled schedule import provenance differs'); END""",
    """CREATE TRIGGER authority_config_binding BEFORE INSERT ON authority_config_imports
        WHEN EXISTS(SELECT 1 FROM configuration_owner) OR NOT EXISTS(
            SELECT 1 FROM authority_sources s JOIN authority_state a USING(generation)
            WHERE s.source_number=NEW.source_number AND s.family='configuration'
                AND a.phase='importing' AND a.generation=NEW.generation)
        BEGIN SELECT RAISE(ABORT,'configuration import provenance differs'); END""",
    """CREATE TRIGGER authority_config_seal BEFORE INSERT ON authority_config_seals
        WHEN NOT EXISTS(SELECT 1 FROM authority_config_imports i JOIN authority_state a
            USING(generation) JOIN configuration_owner o ON o.singleton=1
            JOIN authority_runs run USING(generation)
            JOIN configuration_audit audit ON audit.edit_id=i.edit_id
            JOIN product_policies p ON p.version=o.policy_version
            WHERE i.generation=NEW.generation AND i.edit_id=NEW.edit_id
                AND audit.action='import' AND audit.repository_key IS NULL
                AND (run.delegation_json IS NULL OR audit.actor=
                    'maintenance-delegation:'||(run.delegation_json->>'$.root_proposal_digest'))
                AND a.phase='importing' AND o.bootstrap_digest=run.bootstrap_digest
                AND o.policy_version=1
                AND p.publication_mode=i.interchange_json->>'$.policy.publication_mode'
                AND p.maximum_revisions=i.interchange_json->>'$.policy.maximum_revisions'
                AND p.minimum_free_space_gib=i.interchange_json->>'$.policy.minimum_free_space_gib'
                AND p.minimum_free_space_percent=
                    i.interchange_json->>'$.policy.minimum_free_space_percent'
                AND json(p.sync_json)=json(i.interchange_json->'$.policy.sync')
                AND json(p.verification_json)=json(i.interchange_json->'$.policy.verification')
                AND json(p.repair_json)=json(i.interchange_json->'$.policy.repair')
                AND (SELECT count(*) FROM library_heads)=
                    json_array_length(i.interchange_json,'$.repositories')
                AND NOT EXISTS(SELECT 1 FROM json_each(i.interchange_json,'$.repositories') e
                    LEFT JOIN repositories r ON r.repository_type=e.value->>'$.type'
                        AND r.repository_id=e.value->>'$.id'
                    LEFT JOIN library_heads h USING(repository_key)
                    LEFT JOIN library_versions v ON v.repository_key=h.repository_key
                        AND v.version=h.current_version
                    WHERE r.repository_key IS NULL OR v.version IS NOT 1 OR v.removed<>0
                        OR v.desired_revision IS NOT e.value->>'$.revision'
                        OR v.enabled IS NOT e.value->>'$.enabled'
                        OR v.configuration_order IS NOT e.key
                        OR (SELECT json_group_array(tag) FROM (SELECT tag FROM library_tags t
                            WHERE t.repository_key=r.repository_key AND t.version=1 ORDER BY tag))
                            IS NOT json(e.value->'$.tags')
                        OR (SELECT json_group_array(dependency_id) FROM (SELECT dependency_id
                            FROM library_dependencies d WHERE d.repository_key=r.repository_key
                                AND d.version=1 ORDER BY ordinal))
                            IS NOT json(e.value->'$.declared_dependencies')))
        BEGIN SELECT RAISE(ABORT,'configuration and provenance must seal atomically'); END""",
    """CREATE TRIGGER authority_verification_complete BEFORE INSERT ON authority_verifications
        WHEN NOT EXISTS(SELECT 1 FROM authority_state s JOIN authority_runs r USING(generation)
            JOIN authority_config_seals seal USING(generation)
            WHERE s.phase='importing' AND s.generation=NEW.generation
                AND (SELECT count(*) FROM authority_sources)=r.expected_records
                AND NEW.manifest_json->>'$.schema_version' IS 1
                AND NEW.manifest_json->>'$.generation' IS r.generation
                AND NEW.manifest_json->>'$.sources_digest' IS r.sources_digest
                AND NEW.manifest_json->>'$.backup_digest' IS r.backup_digest
                AND NEW.manifest_json->>'$.source_schema_version' IS r.schema_version
                AND json(NEW.manifest_json->'$.delegation') IS
                    coalesce(json(r.delegation_json),'null')
                AND json(NEW.manifest_json->'$.checksums')=json(r.checksums_json)
                AND json(NEW.manifest_json->'$.records')=json(r.expected_json)
                AND (SELECT json_group_array(evidence_digest) FROM
                    (SELECT evidence_digest FROM authority_sources
                        ORDER BY family,source_id,original_id))=json(r.expected_json)
                AND NOT EXISTS(SELECT 1 FROM authority_sources source
                    WHERE source.family='legacy_schedule' AND NOT EXISTS(
                        SELECT 1 FROM authority_schedule_imports imported
                        JOIN job_schedule_heads h USING(schedule_id)
                        JOIN job_schedule_versions v ON v.schedule_id=h.schedule_id
                            AND v.version=h.current_version
                        WHERE imported.source_number=source.source_number
                            AND h.current_version=1 AND v.definition_json IS NULL
                            AND v.deleted=0 AND v.import_json=imported.import_json))
                AND NOT EXISTS(SELECT 1 FROM authority_sources source
                    WHERE source.family IN ('api_operation','verifier_operation',
                        'scheduled_observation')
                        AND source.record_json->>'$.key_digest' IS NOT NULL
                        AND NOT EXISTS(SELECT 1 FROM authority_legacy_bindings binding
                            WHERE binding.namespace=CASE WHEN source.family='verifier_operation'
                                THEN 'legacy-verifier' ELSE 'legacy-public' END
                                AND binding.principal_class=
                                    source.record_json->>'$.principal_class'
                                AND binding.key_digest=source.record_json->>'$.key_digest'
                                AND (source.family='scheduled_observation' OR
                                    (binding.source_number=source.source_number
                                        AND binding.original_id=source.original_id
                                        AND binding.outcome=source.record_json->>'$.outcome'))))
                AND NOT EXISTS(SELECT 1 FROM authority_sources source,
                    json_each(CASE WHEN source.family='intent_disposition'
                        THEN source.raw_text ELSE '{}' END,'$.entries') entry
                    WHERE source.family='intent_disposition' AND NOT EXISTS(
                        SELECT 1 FROM authority_legacy_bindings binding
                        WHERE binding.namespace='legacy-public'
                            AND binding.principal_class=entry.value->>'$.principal'
                            AND binding.key_digest=entry.value->>'$.key_digest'
                            AND binding.source_number=source.source_number
                            AND binding.original_id=entry.value->>'$.disposition_id'
                            AND binding.outcome=CASE
                                WHEN json_type(entry.value,'$.review')='object'
                                THEN 'retired_unknown' ELSE entry.value->>'$.state' END)))
        BEGIN SELECT RAISE(ABORT,'incomplete authority import cannot verify'); END""",
    *(
        trigger
        for table in (
            "authority_runs",
            "authority_transitions",
            "authority_sources",
            "authority_legacy_bindings",
            "authority_config_imports",
            "authority_config_seals",
            "authority_verifications",
            "authority_schedule_imports",
        )
        for trigger in _immutable(table)
    ),
    *(
        _no_replace(table, predicate)
        for table, predicate in (
            ("authority_runs", "generation=NEW.generation"),
            ("authority_transitions", "state_version=NEW.state_version"),
            (
                "authority_sources",
                (
                    "source_number=NEW.source_number OR (generation=NEW.generation "
                    "AND family=NEW.family AND source_id=NEW.source_id "
                    "AND original_id=NEW.original_id)"
                ),
            ),
            (
                "authority_legacy_bindings",
                (
                    "namespace=NEW.namespace "
                    "AND principal_class=NEW.principal_class AND key_digest=NEW.key_digest"
                ),
            ),
            ("authority_config_imports", "generation=NEW.generation"),
            ("authority_config_seals", "generation=NEW.generation"),
            ("authority_schedule_imports", "schedule_id=NEW.schedule_id"),
            ("authority_verifications", "generation=NEW.generation"),
        )
    ),
    *(
        _gate(table, "INSERT")
        for table in (
            "jobs",
            "job_bindings",
            "job_action_bindings",
            "job_attempts",
            "job_schedule_decisions",
        )
    ),
    _gate(
        "job_schedule_versions",
        "INSERT",
        _SCHEDULE_IMPORT + " AND NEW.version=1 AND NEW.definition_json IS NULL AND NEW.deleted=0"
        " AND NEW.import_json=(SELECT import_json FROM authority_schedule_imports"
        " WHERE schedule_id=NEW.schedule_id)",
    ),
    _gate("job_schedule_heads", "INSERT", _SCHEDULE_IMPORT + " AND NEW.current_version=1"),
    _gate("job_schedule_progress", "INSERT", _SCHEDULE_IMPORT),
    *(
        _gate(table, "UPDATE")
        for table in (
            "job_schedule_heads",
            "job_schedule_progress",
            "job_scheduler_qualification",
        )
    ),
    *(
        _gate(table, "INSERT", _IMPORT + " AND NEW.version=1")
        for table in (
            "product_policies",
            "library_versions",
            "library_tags",
            "library_dependencies",
        )
    ),
    _gate("configuration_owner", "INSERT", _IMPORT + " AND NEW.policy_version=1"),
    _gate("library_heads", "INSERT", _IMPORT + " AND NEW.current_version=1"),
    _gate(
        "configuration_audit",
        "INSERT",
        _IMPORT + " AND NEW.action='import' AND NEW.previous_version=0 AND NEW.version=1"
        " AND NOT EXISTS(SELECT 1 FROM authority_runs run WHERE run.delegation_json IS NOT NULL"
        " AND NEW.actor<>('maintenance-delegation:'||"
        "(run.delegation_json->>'$.root_proposal_digest')))",
    ),
    _gate("configuration_owner", "UPDATE"),
    _gate("library_heads", "UPDATE"),
)
