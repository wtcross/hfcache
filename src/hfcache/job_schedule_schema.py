"""Append-only desired schedules and atomic firing fences (INV-025, decision168).

Final migration10 follows the recovery migration9. Never edit accepted migrations.
"""

# Fixed schema fragments only; caller values remain bound parameters.
# ruff: noqa: S608

from hfcache.job_attempt_schema import _time
from hfcache.job_schema import _principal
from hfcache.read_projection_schema import _hex

SCHEDULE_CAPTURE = """EXISTS(
    SELECT 1 FROM job_schedule_heads h
    JOIN job_schedule_versions v ON v.schedule_id=h.schedule_id AND v.version=h.current_version
    JOIN job_schedule_progress p ON p.schedule_id=h.schedule_id
    JOIN job_scheduler_qualification q ON q.singleton=1
    JOIN execution_control c ON c.singleton=1
    JOIN configuration_owner o ON o.singleton=1
    WHERE h.schedule_id=? AND h.current_version=? AND p.consumed_through=?
        AND q.generation=? AND q.execution_id=? AND q.ready=1
        AND c.execution_id=q.execution_id AND c.current_incarnation_id IS NOT NULL
        AND c.mode='running' AND o.bootstrap_digest=q.bootstrap_digest
        AND v.authority_digest=q.bootstrap_digest AND v.deleted=0
        AND json_extract(v.definition_json,'$.enabled') IS 1
        AND json_extract(v.definition_json,'$.paused') IS 0
        AND ?>p.consumed_through AND ?>=?
        AND v.principal_method=? AND v.principal_class=? AND v.principal_subject=?
        AND NOT EXISTS(SELECT 1 FROM job_schedule_decisions d
            WHERE d.schedule_id=h.schedule_id AND d.due_at=?))"""

_READY = """SELECT 1 FROM job_scheduler_qualification q JOIN execution_control c ON c.singleton=1
    JOIN configuration_owner o ON o.singleton=1
    WHERE q.singleton=1 AND q.ready=1 AND q.generation=NEW.qualification_generation
        AND c.execution_id=q.execution_id AND c.current_incarnation_id IS NOT NULL
        AND c.mode='running' AND o.bootstrap_digest=q.bootstrap_digest"""

_FRESH_SCOPE = """EXISTS(SELECT 1 FROM configuration_owner o
    JOIN product_policies policy ON policy.version=o.policy_version
    JOIN targets target ON target.target_id='default'
    WHERE o.singleton=1 AND o.bootstrap_digest=j.authority_digest
        AND o.bootstrap_digest=v.authority_digest AND o.policy_version=j.policy_version
        AND target.enabled=1 AND s.specification->>'$.archive_id'=target.archive_id
        AND s.specification->>'$.authority_digest'=o.bootstrap_digest
        AND s.specification->>'$.policy_version'=o.policy_version
        AND s.specification->>'$.policy.publication_mode'=policy.publication_mode
        AND s.specification->>'$.policy.maximum_revisions'=policy.maximum_revisions
        AND s.specification->>'$.policy.minimum_free_space_gib'=policy.minimum_free_space_gib
        AND s.specification->>'$.policy.minimum_free_space_percent'
            =policy.minimum_free_space_percent
        AND json(s.specification->'$.policy.sync')=json(policy.sync_json)
        AND json(s.specification->'$.policy.verification')=json(policy.verification_json)
        AND json(s.specification->'$.policy.repair')=json(policy.repair_json))
    AND NOT EXISTS(SELECT 1 FROM json_each(s.specification,'$.entries') entry
        LEFT JOIN repositories r ON r.repository_type=entry.value->>'$.repository.type'
            AND r.repository_id=entry.value->>'$.repository.id'
        LEFT JOIN library_heads head USING(repository_key)
        LEFT JOIN library_versions current ON current.repository_key=head.repository_key
            AND current.version=head.current_version
        WHERE r.repository_key IS NULL OR current.version IS NULL
            OR current.version IS NOT entry.value->>'$.version'
            OR current.enabled<>1 OR current.removed<>0
            OR entry.value->>'$.repository.enabled' IS NOT 1
            OR current.desired_revision IS NOT entry.value->>'$.repository.revision'
            OR (SELECT json_group_array(tag) FROM (SELECT tag FROM library_tags tags
                WHERE tags.repository_key=r.repository_key AND tags.version=current.version
                ORDER BY tag)) IS NOT json(entry.value->'$.repository.tags')
            OR (SELECT json_group_array(dependency_id) FROM (SELECT dependency_id
                FROM library_dependencies dependencies
                WHERE dependencies.repository_key=r.repository_key
                    AND dependencies.version=current.version ORDER BY ordinal))
                IS NOT json(entry.value->'$.repository.declared_dependencies'))
    AND (json_array_length(v.definition_json,'$.request.selectors')>0
        OR (SELECT count(*) FROM library_heads head JOIN library_versions current
            ON current.repository_key=head.repository_key AND current.version=head.current_version
            WHERE current.enabled=1 AND current.removed=0)
                =json_array_length(s.specification,'$.entries'))
    AND (SELECT json_group_array(repository_id) FROM (SELECT DISTINCT r.repository_id
        FROM library_heads head JOIN library_versions current
            ON current.repository_key=head.repository_key AND current.version=head.current_version
        JOIN repositories r USING(repository_key) WHERE current.removed=0 ORDER BY r.repository_id))
        IS json(s.specification->'$.managed_repositories')"""

JOB_SCHEDULE_SCHEMA = (
    f"""CREATE TABLE job_schedule_versions(
        schedule_id TEXT NOT NULL CHECK({_hex("schedule_id", 32)}),
        version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 9007199254740991),
        authority_digest TEXT NOT NULL CHECK({_hex("authority_digest", 64)}),
        principal_method TEXT NOT NULL,
        principal_class TEXT NOT NULL,
        principal_subject TEXT NOT NULL,
        occurred_at TEXT NOT NULL CHECK({_time("occurred_at")}),
        definition_json TEXT CHECK(definition_json IS NULL OR
            (json_valid(definition_json) AND length(CAST(definition_json AS BLOB))<=32768)),
        import_json TEXT CHECK(import_json IS NULL OR
            (json_valid(import_json) AND length(CAST(import_json AS BLOB))<=524288)),
        deleted INTEGER NOT NULL CHECK(deleted IN (0,1)),
        CHECK({_principal()}),
        CHECK(definition_json IS NOT NULL OR import_json IS NOT NULL),
        PRIMARY KEY(schedule_id,version),
        FOREIGN KEY(schedule_id) REFERENCES job_schedule_heads(schedule_id)
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE job_schedule_heads(
        schedule_number INTEGER PRIMARY KEY AUTOINCREMENT,
        schedule_id TEXT NOT NULL UNIQUE,
        current_version INTEGER NOT NULL,
        FOREIGN KEY(schedule_id,current_version) REFERENCES job_schedule_versions
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT""",
    f"""CREATE TABLE job_schedule_progress(
        schedule_id TEXT PRIMARY KEY REFERENCES job_schedule_heads(schedule_id),
        consumed_through TEXT NOT NULL CHECK({_time("consumed_through")})
    ) STRICT, WITHOUT ROWID""",
    f"""CREATE TABLE job_scheduler_qualification(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        ready INTEGER NOT NULL CHECK(ready IN (0,1)),
        generation TEXT CHECK(generation IS NULL OR {_hex("generation", 32)}),
        execution_id TEXT REFERENCES execution_epochs,
        bootstrap_digest TEXT CHECK(bootstrap_digest IS NULL OR {_hex("bootstrap_digest", 64)}),
        transition_digest TEXT CHECK(transition_digest IS NULL OR {_hex("transition_digest", 64)}),
        CHECK(ready=0 OR (generation IS NOT NULL AND execution_id IS NOT NULL
            AND bootstrap_digest IS NOT NULL AND transition_digest IS NOT NULL))
    ) STRICT""",
    """INSERT INTO job_scheduler_qualification(singleton,ready) VALUES(1,0)""",
    f"""CREATE TABLE job_schedule_decisions(
        schedule_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        due_at TEXT NOT NULL CHECK({_time("due_at")}),
        covered_from TEXT NOT NULL CHECK({_time("covered_from")}),
        covered_through TEXT NOT NULL CHECK({_time("covered_through")}),
        kind TEXT NOT NULL CHECK(kind IN ('admitted','skipped')),
        job_id TEXT REFERENCES jobs(job_id),
        key_digest TEXT CHECK(key_digest IS NULL OR {_hex("key_digest", 64)}),
        intent_digest TEXT CHECK(intent_digest IS NULL OR {_hex("intent_digest", 64)}),
        qualification_generation TEXT NOT NULL CHECK({_hex("qualification_generation", 32)}),
        CHECK(covered_from<due_at AND due_at<=covered_through),
        CHECK((kind='admitted' AND job_id IS NOT NULL AND key_digest IS NOT NULL
            AND intent_digest IS NOT NULL) OR (kind='skipped' AND job_id IS NULL
            AND key_digest IS NULL AND intent_digest IS NULL)),
        PRIMARY KEY(schedule_id,due_at),
        FOREIGN KEY(schedule_id,version) REFERENCES job_schedule_versions
    ) STRICT, WITHOUT ROWID""",
    """CREATE TRIGGER schedule_version_insert BEFORE INSERT ON job_schedule_versions
        WHEN EXISTS(SELECT 1 FROM job_schedule_versions WHERE schedule_id=NEW.schedule_id
            AND version=NEW.version)
            OR NEW.version<>coalesce((SELECT current_version+1 FROM job_schedule_heads
                WHERE schedule_id=NEW.schedule_id),1)
            OR (SELECT count(*) FROM job_schedule_versions)>=4096
            OR (NEW.version=1 AND (SELECT count(*) FROM job_schedule_heads)>=64)
            OR NOT EXISTS(SELECT 1 FROM configuration_owner
                WHERE singleton=1 AND bootstrap_digest=NEW.authority_digest)
            OR (NEW.version>1 AND (NEW.occurred_at<(SELECT occurred_at FROM job_schedule_versions
                WHERE schedule_id=NEW.schedule_id AND version=NEW.version-1)
                OR NEW.import_json IS NOT (SELECT import_json FROM job_schedule_versions
                    WHERE schedule_id=NEW.schedule_id AND version=NEW.version-1)))
            OR (NEW.version=1 AND NEW.import_json IS NOT NULL AND NEW.definition_json IS NOT NULL)
        BEGIN SELECT RAISE(ABORT,'schedule revision requires exact immutable predecessor'); END""",
    """CREATE TRIGGER schedule_definition_shape BEFORE INSERT ON job_schedule_versions
        WHEN NEW.definition_json IS NOT NULL AND (
            json_type(NEW.definition_json) IS NOT 'object'
            OR (SELECT count(*) FROM json_each(NEW.definition_json))<>6
            OR json_type(NEW.definition_json,'$.schema_version') IS NOT 'integer'
            OR json_extract(NEW.definition_json,'$.schema_version') IS NOT 1
            OR json_extract(NEW.definition_json,'$.command') IS NOT 'sync'
            OR (json_type(NEW.definition_json,'$.enabled') IS NOT 'true'
                AND json_type(NEW.definition_json,'$.enabled') IS NOT 'false')
            OR (json_type(NEW.definition_json,'$.paused') IS NOT 'true'
                AND json_type(NEW.definition_json,'$.paused') IS NOT 'false')
            OR json_type(NEW.definition_json,'$.request') IS NOT 'object'
            OR (SELECT count(*) FROM json_each(NEW.definition_json,'$.request'))<>3
            OR json_type(NEW.definition_json,'$.request.schema_version') IS NOT 'integer'
            OR json_extract(NEW.definition_json,'$.request.schema_version') IS NOT 1
            OR json_extract(NEW.definition_json,'$.request.namespace') IS NOT 'jobs-v1'
            OR json_type(NEW.definition_json,'$.request.selectors') IS NOT 'array'
            OR json_array_length(NEW.definition_json,'$.request.selectors')>100
            OR EXISTS(SELECT 1 FROM json_each(NEW.definition_json,'$.request.selectors')
                WHERE type<>'text' OR length(value) NOT BETWEEN 1 AND 1024
                    OR instr(value,char(0))<>0)
            OR EXISTS(SELECT 1 FROM json_each(NEW.definition_json,'$.request.selectors') d
                JOIN json_each(NEW.definition_json,'$.request.selectors') p ON p.key=d.key-1
                WHERE p.value>=d.value)
            OR json_type(NEW.definition_json,'$.calendar') IS NOT 'object'
            OR (SELECT count(*) FROM json_each(NEW.definition_json,'$.calendar'))<>7
            OR (json_extract(NEW.definition_json,'$.calendar.cadence') IS NOT 'daily'
                AND json_extract(NEW.definition_json,'$.calendar.cadence') IS NOT 'weekly')
            OR json_type(NEW.definition_json,'$.calendar.local_time') IS NOT 'text'
            OR length(json_extract(NEW.definition_json,'$.calendar.local_time'))<>5
            OR instr(json_extract(NEW.definition_json,'$.calendar.local_time'),char(0))<>0
            OR json_extract(NEW.definition_json,'$.calendar.local_time') NOT GLOB
                '[0-2][0-9]:[0-5][0-9]'
            OR substr(json_extract(NEW.definition_json,'$.calendar.local_time'),1,2)>'23'
            OR json_type(NEW.definition_json,'$.calendar.timezone') IS NOT 'text'
            OR length(json_extract(NEW.definition_json,'$.calendar.timezone')) NOT BETWEEN 1 AND 128
            OR json_extract(NEW.definition_json,'$.calendar.timezone') GLOB '*[^A-Za-z0-9_+/-]*'
            OR instr(json_extract(NEW.definition_json,'$.calendar.timezone'),char(0))<>0
            OR instr(json_extract(NEW.definition_json,'$.calendar.timezone'),'//')<>0
            OR substr(json_extract(NEW.definition_json,'$.calendar.timezone'),1,1)='/'
            OR substr(json_extract(NEW.definition_json,'$.calendar.timezone'),-1,1)='/'
            OR lower(json_extract(NEW.definition_json,'$.calendar.timezone'))
                IN ('localtime','posixrules')
            OR lower(substr(json_extract(NEW.definition_json,'$.calendar.timezone'),1,6))
                IN ('posix/','right/')
            OR json_extract(NEW.definition_json,'$.calendar.gap_policy') IS NOT 'skip'
            OR json_extract(NEW.definition_json,'$.calendar.fold_policy') IS NOT 'first'
            OR (json_extract(NEW.definition_json,'$.calendar.misfire_policy') IS NOT 'skip'
                AND json_extract(NEW.definition_json,'$.calendar.misfire_policy') IS NOT 'latest')
            OR json_type(NEW.definition_json,'$.calendar.weekdays') IS NOT 'array'
            OR (json_extract(NEW.definition_json,'$.calendar.cadence')='daily'
                AND json_array_length(NEW.definition_json,'$.calendar.weekdays')<>0)
            OR (json_extract(NEW.definition_json,'$.calendar.cadence')='weekly'
                AND json_array_length(NEW.definition_json,'$.calendar.weekdays')
                    NOT BETWEEN 1 AND 7)
            OR EXISTS(SELECT 1 FROM json_each(NEW.definition_json,'$.calendar.weekdays')
                WHERE type<>'integer' OR value NOT BETWEEN 1 AND 7)
            OR EXISTS(SELECT 1 FROM json_each(NEW.definition_json,'$.calendar.weekdays') d
                JOIN json_each(NEW.definition_json,'$.calendar.weekdays') p ON p.key=d.key-1
                WHERE p.value>=d.value)
            OR (NEW.deleted=1 AND json_extract(NEW.definition_json,'$.enabled') IS NOT 0)
            OR (NEW.import_json IS NOT NULL AND json_extract(NEW.definition_json,'$.enabled')=1
                AND NOT EXISTS(SELECT 1 FROM job_scheduler_qualification q
                    JOIN execution_control c ON c.singleton=1
                    WHERE q.singleton=1 AND q.ready=1 AND q.execution_id=c.execution_id
                        AND c.mode='running')))
        BEGIN SELECT RAISE(ABORT,'schedule definition cannot imply transition authority'); END""",
    """CREATE TRIGGER schedule_head_forward BEFORE UPDATE ON job_schedule_heads
        WHEN NEW.schedule_number<>OLD.schedule_number OR NEW.schedule_id<>OLD.schedule_id
            OR NEW.current_version<>OLD.current_version+1
        BEGIN SELECT RAISE(ABORT,'schedule head advances exactly once'); END""",
    """CREATE TRIGGER schedule_progress_initial AFTER INSERT ON job_schedule_heads BEGIN
        INSERT INTO job_schedule_progress SELECT NEW.schedule_id,occurred_at
        FROM job_schedule_versions WHERE schedule_id=NEW.schedule_id
            AND version=NEW.current_version; END""",
    """CREATE TRIGGER schedule_edit_anchor AFTER UPDATE ON job_schedule_heads BEGIN
        UPDATE job_schedule_progress SET consumed_through=max(consumed_through,
            (SELECT occurred_at FROM job_schedule_versions WHERE schedule_id=NEW.schedule_id
                AND version=NEW.current_version)) WHERE schedule_id=NEW.schedule_id; END""",
    """CREATE TRIGGER schedule_progress_forward BEFORE UPDATE ON job_schedule_progress
        WHEN NEW.schedule_id<>OLD.schedule_id OR NEW.consumed_through<OLD.consumed_through
            OR (NEW.consumed_through>OLD.consumed_through
                AND NOT EXISTS(SELECT 1 FROM job_schedule_decisions d
                    WHERE d.schedule_id=NEW.schedule_id AND d.covered_from=OLD.consumed_through
                        AND d.covered_through=NEW.consumed_through)
                AND NOT EXISTS(SELECT 1 FROM job_schedule_heads h
                    JOIN job_schedule_versions v ON v.schedule_id=h.schedule_id
                        AND v.version=h.current_version WHERE h.schedule_id=NEW.schedule_id
                        AND v.occurred_at=NEW.consumed_through))
        BEGIN SELECT RAISE(ABORT,'schedule cursor requires committed decision or edit'); END""",
    f"""CREATE TRIGGER schedule_decision_scope BEFORE INSERT ON job_schedule_decisions
        WHEN (SELECT count(*) FROM job_schedule_decisions)>=100000
            OR NOT EXISTS({_READY})
            OR NOT EXISTS(SELECT 1 FROM job_schedule_heads h
                JOIN job_schedule_versions v ON v.schedule_id=h.schedule_id
                    AND v.version=h.current_version
                JOIN job_schedule_progress p ON p.schedule_id=h.schedule_id
                WHERE h.schedule_id=NEW.schedule_id AND h.current_version=NEW.version
                    AND v.deleted=0 AND json_extract(v.definition_json,'$.enabled') IS 1
                    AND json_extract(v.definition_json,'$.paused') IS 0
                    AND p.consumed_through=NEW.covered_from)
            OR (NEW.kind='admitted' AND NOT EXISTS(
                SELECT 1 FROM job_schedule_versions v JOIN job_bindings b
                    ON b.principal_method=v.principal_method AND b.principal_class=v.principal_class
                        AND b.principal_subject=v.principal_subject
                JOIN jobs j ON j.job_id=b.job_id JOIN job_specifications s USING(job_id)
                WHERE v.schedule_id=NEW.schedule_id AND v.version=NEW.version
                    AND b.key_digest=NEW.key_digest AND b.job_id=NEW.job_id
                    AND b.command='sync' AND j.admission_sealed=1 AND j.state='queued'
                    AND j.intent_digest=NEW.intent_digest AND s.intent_digest=NEW.intent_digest
                    AND json(s.specification->'$.request')=json(v.definition_json->'$.request')
                    AND {_FRESH_SCOPE}))
        BEGIN SELECT RAISE(ABORT,'firing requires exact due authority and sealed admission');
            END""",
    """CREATE TRIGGER schedule_decision_advances_cursor AFTER INSERT ON job_schedule_decisions
        BEGIN UPDATE job_schedule_progress SET consumed_through=NEW.covered_through
        WHERE schedule_id=NEW.schedule_id AND consumed_through=NEW.covered_from; END""",
    *(
        f"CREATE TRIGGER schedule_preserve_{table}_{action} BEFORE {action} ON {table} "
        "BEGIN SELECT RAISE(ABORT,'permanent schedule provenance'); END"
        for table in ("job_schedule_versions", "job_schedule_decisions")
        for action in ("UPDATE", "DELETE")
    ),
    *(
        f"CREATE TRIGGER schedule_preserve_{table} BEFORE DELETE ON {table} "
        "BEGIN SELECT RAISE(ABORT,'permanent schedule identity'); END"
        for table in ("job_schedule_heads", "job_schedule_progress", "job_scheduler_qualification")
    ),
)
