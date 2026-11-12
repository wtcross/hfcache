"""Native exact telemetry and retained event prefixes (INV-025, decision 168).

Append after the seven accepted migrations. Measurements reference authenticated
immutable inbox rows; they cannot change lifecycle or establish an outcome.
"""

# SQL fragments contain fixed identifiers only.
# ruff: noqa: S608

from hfcache.job_attempt_schema import _time
from hfcache.read_projection_schema import _decimal

_SAFE_INTEGER = 9007199254740991
_MAX_U64 = "18446744073709551615"


def _u64(value: str) -> str:
    return (
        f"({_decimal(value)} AND (length({value})<20 "
        f"OR (length({value})=20 AND {value}<='{_MAX_U64}')))"
    )


def _less(left: str, right: str) -> str:
    return (
        f"(length({left})<length({right}) OR (length({left})=length({right}) AND {left}<{right}))"
    )


_ROW_MATCH = """EXISTS(SELECT 1 FROM job_worker_messages m,
    json_each(m.payload_json,'$.measurements') r
    WHERE m.attempt_id=NEW.attempt_id AND m.sequence=NEW.message_sequence AND m.kind='progress'
        AND m.job_id=NEW.job_id AND m.item_ordinal IS NULL AND m.received_at IS NEW.observed_at
        AND NEW.message_sequence=(SELECT max(sequence) FROM job_worker_messages
            WHERE attempt_id=NEW.attempt_id)
        AND json_extract(r.value,'$.item_ordinal') IS NEW.item_ordinal
        AND json_extract(r.value,'$.metric') IS NEW.metric
        AND json_extract(r.value,'$.value') IS NEW.value
        AND json_extract(r.value,'$.total') IS NEW.total)"""

JOB_PROGRESS_SCHEMA = (
    f"""CREATE TABLE job_progress_current(
        attempt_id TEXT NOT NULL REFERENCES job_attempts,
        job_id TEXT NOT NULL REFERENCES jobs(job_id),
        scope_key INTEGER NOT NULL CHECK(scope_key BETWEEN -1 AND 99),
        item_ordinal INTEGER CHECK(item_ordinal IS NULL OR item_ordinal BETWEEN 0 AND 99),
        metric TEXT NOT NULL CHECK(metric IN ('transferred_bytes','verification_read_bytes')),
        value TEXT NOT NULL CHECK({_u64("value")}),
        total TEXT CHECK(total IS NULL OR ({_u64("total")}
            AND metric='verification_read_bytes' AND total=value)),
        message_sequence INTEGER NOT NULL CHECK(message_sequence BETWEEN 1 AND {_SAFE_INTEGER}),
        observed_at TEXT NOT NULL CHECK({_time("observed_at")}),
        CHECK(scope_key=coalesce(item_ordinal,-1)),
        PRIMARY KEY(attempt_id,scope_key,metric),
        FOREIGN KEY(attempt_id,message_sequence) REFERENCES
            job_worker_messages(attempt_id,sequence),
        FOREIGN KEY(job_id,item_ordinal) REFERENCES job_items(job_id,ordinal)
    ) STRICT, WITHOUT ROWID""",
    """CREATE TABLE job_event_retention(
        job_id TEXT PRIMARY KEY REFERENCES jobs(job_id),
        pruned_through INTEGER NOT NULL DEFAULT 0 CHECK(pruned_through>=0)
    ) STRICT, WITHOUT ROWID""",
    """INSERT INTO job_event_retention SELECT job_id,
        CASE WHEN history_expired=1 THEN event_sequence ELSE 0 END FROM jobs""",
    """CREATE TRIGGER event_retention_initial AFTER INSERT ON jobs BEGIN
        INSERT INTO job_event_retention(job_id,pruned_through) VALUES(NEW.job_id,0); END""",
    """CREATE TRIGGER event_retention_no_replacement BEFORE INSERT ON job_event_retention
        WHEN EXISTS(SELECT 1 FROM job_event_retention WHERE job_id=NEW.job_id)
        BEGIN SELECT RAISE(ABORT,'permanent event retention identity'); END""",
    """CREATE TRIGGER event_retention_permanent BEFORE DELETE ON job_event_retention
        BEGIN SELECT RAISE(ABORT,'permanent event retention identity'); END""",
    """CREATE TRIGGER event_retention_forward BEFORE UPDATE ON job_event_retention
        WHEN NEW.job_id IS NOT OLD.job_id OR NEW.pruned_through<OLD.pruned_through
            OR NOT EXISTS(SELECT 1 FROM jobs j WHERE j.job_id=NEW.job_id
                AND NEW.pruned_through<=j.event_sequence
                AND (NEW.pruned_through<j.event_sequence OR j.history_expired=1))
        BEGIN SELECT RAISE(ABORT,'event retention must preserve the latest known state'); END""",
    """CREATE TRIGGER event_retention_expired AFTER UPDATE OF history_expired ON jobs
        WHEN OLD.history_expired=0 AND NEW.history_expired=1 BEGIN
        UPDATE job_event_retention SET pruned_through=NEW.event_sequence WHERE job_id=NEW.job_id;
        END""",
    "DROP TRIGGER retain_job_events",
    """CREATE TRIGGER retain_job_events BEFORE DELETE ON job_events
        WHEN NOT EXISTS(SELECT 1 FROM job_event_retention r WHERE r.job_id=OLD.job_id
            AND OLD.sequence<=r.pruned_through)
        BEGIN SELECT RAISE(ABORT,'event is outside the validated retained prefix'); END""",
    f"""CREATE TRIGGER event_sequence_bound BEFORE INSERT ON job_events
        WHEN NEW.sequence>{_SAFE_INTEGER}
        BEGIN SELECT RAISE(ABORT,'event sequence exceeds the exact public domain'); END""",
    f"""CREATE TRIGGER progress_message_shape BEFORE INSERT ON job_worker_messages
        WHEN NEW.kind='progress' AND (
            NEW.item_ordinal IS NOT NULL OR json_type(NEW.payload_json,'$.kind') IS NOT 'text'
            OR json_extract(NEW.payload_json,'$.kind') IS NOT 'progress'
            OR (SELECT count(*) FROM json_each(NEW.payload_json))<>2
            OR json_type(NEW.payload_json,'$.measurements') IS NOT 'array'
            OR json_array_length(NEW.payload_json,'$.measurements') NOT BETWEEN 1 AND 200
            OR EXISTS(SELECT 1 FROM json_each(NEW.payload_json,'$.measurements') r WHERE
                json_type(r.value) IS NOT 'object' OR (SELECT count(*) FROM json_each(r.value))<>4
                OR json_type(r.value,'$.item_ordinal') IS NULL
                OR json_type(r.value,'$.item_ordinal') NOT IN ('null','integer')
                OR (json_type(r.value,'$.item_ordinal')='integer'
                    AND json_extract(r.value,'$.item_ordinal') NOT BETWEEN 0 AND 99)
                OR json_type(r.value,'$.metric') IS NOT 'text'
                OR json_extract(r.value,'$.metric') NOT IN
            ('transferred_bytes','verification_read_bytes')
                OR json_type(r.value,'$.value') IS NOT 'text'
                OR NOT {_u64("json_extract(r.value,'$.value')")}
                OR json_type(r.value,'$.total') IS NULL
                OR json_type(r.value,'$.total') NOT IN ('null','text')
                OR (json_type(r.value,'$.total')='text' AND (
                    NOT {_u64("json_extract(r.value,'$.total')")}
                    OR json_extract(r.value,'$.metric')<>'verification_read_bytes'
                    OR json_extract(r.value,'$.total') IS NOT json_extract(r.value,'$.value'))))
            OR EXISTS(SELECT 1 FROM json_each(NEW.payload_json,'$.measurements') r
                JOIN json_each(NEW.payload_json,'$.measurements') previous ON previous.key=r.key-1
                WHERE coalesce(json_extract(previous.value,'$.item_ordinal'),-1)
                    >coalesce(json_extract(r.value,'$.item_ordinal'),-1)
                OR (coalesce(json_extract(previous.value,'$.item_ordinal'),-1)
                    =coalesce(json_extract(r.value,'$.item_ordinal'),-1)
                    AND json_extract(previous.value,'$.metric')>=json_extract(r.value,'$.metric'))))
        BEGIN SELECT RAISE(ABORT,'progress payload exceeds the closed exact measurement
            grammar'); END""",
    """CREATE TRIGGER progress_message_scope BEFORE INSERT ON job_worker_messages
        WHEN NEW.kind='progress' AND EXISTS(
            SELECT 1 FROM json_each(NEW.payload_json,'$.measurements') r
            WHERE NOT EXISTS(SELECT 1 FROM job_attempts a WHERE a.attempt_id=NEW.attempt_id
                AND a.job_id=NEW.job_id AND a.claim_sealed=1
                AND a.state IN ('running','stopping','uncertain')
                AND ((a.command='sync' AND json_type(r.value,'$.item_ordinal')='integer'
                    AND EXISTS(SELECT 1 FROM job_items i WHERE i.job_id=NEW.job_id
                        AND i.ordinal=json_extract(r.value,'$.item_ordinal')
                        AND i.commit_sha IS NOT NULL AND i.state IN ('resolving','transferring')))
                  OR (a.command='verify' AND json_type(r.value,'$.item_ordinal')='null'
                    AND json_extract(r.value,'$.metric')='verification_read_bytes'
                    AND EXISTS(SELECT 1 FROM job_attempt_checkpoints c
                        WHERE c.attempt_id=a.attempt_id AND c.phase='verifying')))))
        BEGIN SELECT RAISE(ABORT,'measurement lacks its exact executing scope'); END""",
    f"""CREATE TRIGGER progress_message_monotone BEFORE INSERT ON job_worker_messages
        WHEN NEW.kind='progress' AND EXISTS(
            SELECT 1 FROM json_each(NEW.payload_json,'$.measurements') r
            JOIN job_progress_current p ON p.attempt_id=NEW.attempt_id
                AND p.scope_key=coalesce(json_extract(r.value,'$.item_ordinal'),-1)
                AND p.metric=json_extract(r.value,'$.metric')
            WHERE {_less("json_extract(r.value,'$.value')", "p.value")}
                OR (p.total IS NOT NULL AND (p.total IS NOT json_extract(r.value,'$.total')
                    OR p.value IS NOT json_extract(r.value,'$.value'))))
        BEGIN SELECT RAISE(ABORT,'measurement cannot regress or change a complete scope'); END""",
    f"""CREATE TRIGGER progress_current_insert BEFORE INSERT ON job_progress_current
        WHEN EXISTS(SELECT 1 FROM job_progress_current WHERE attempt_id=NEW.attempt_id
            AND scope_key=NEW.scope_key AND metric=NEW.metric) OR NOT {_ROW_MATCH}
        BEGIN SELECT RAISE(ABORT,'measurement requires its immutable authenticated message');
            END""",
    f"""CREATE TRIGGER progress_current_update BEFORE UPDATE ON job_progress_current
        WHEN NEW.attempt_id IS NOT OLD.attempt_id OR NEW.job_id IS NOT OLD.job_id
            OR NEW.scope_key IS NOT OLD.scope_key OR NEW.item_ordinal IS NOT OLD.item_ordinal
            OR NEW.metric IS NOT OLD.metric OR NEW.message_sequence<=OLD.message_sequence
            OR NEW.observed_at<OLD.observed_at OR {_less("NEW.value", "OLD.value")}
            OR (OLD.total IS NOT NULL
            AND (NEW.value IS NOT OLD.value OR NEW.total IS NOT OLD.total))
            OR NOT {_ROW_MATCH}
        BEGIN SELECT RAISE(ABORT,'current measurement must advance exact immutable evidence');
            END""",
    """CREATE TRIGGER progress_current_permanent BEFORE DELETE ON job_progress_current
        BEGIN SELECT RAISE(ABORT,'measurement evidence is retained'); END""",
    """CREATE TRIGGER progress_message_current AFTER INSERT ON job_worker_messages
        WHEN NEW.kind='progress' BEGIN
        UPDATE job_progress_current SET
            value=(SELECT json_extract(r.value,'$.value')
                FROM json_each(NEW.payload_json,'$.measurements') r
                WHERE coalesce(json_extract(r.value,'$.item_ordinal'),-1)=scope_key
                    AND json_extract(r.value,'$.metric')=metric),
            total=(SELECT json_extract(r.value,'$.total')
                FROM json_each(NEW.payload_json,'$.measurements') r
                WHERE coalesce(json_extract(r.value,'$.item_ordinal'),-1)=scope_key
                    AND json_extract(r.value,'$.metric')=metric),
            message_sequence=NEW.sequence,observed_at=NEW.received_at
            WHERE attempt_id=NEW.attempt_id AND EXISTS(
                SELECT 1 FROM json_each(NEW.payload_json,'$.measurements') r
                WHERE coalesce(json_extract(r.value,'$.item_ordinal'),-1)=scope_key
                    AND json_extract(r.value,'$.metric')=metric);
        INSERT INTO job_progress_current SELECT NEW.attempt_id,NEW.job_id,
            coalesce(json_extract(r.value,'$.item_ordinal'),-1),
            json_extract(r.value,'$.item_ordinal'),json_extract(r.value,'$.metric'),

            json_extract(r.value,'$.value'),json_extract(r.value,'$.total'),NEW.sequence,NEW.received_at
            FROM json_each(NEW.payload_json,'$.measurements') r WHERE NOT EXISTS(
                SELECT 1 FROM job_progress_current p WHERE p.attempt_id=NEW.attempt_id
                    AND p.scope_key=coalesce(json_extract(r.value,'$.item_ordinal'),-1)
                    AND p.metric=json_extract(r.value,'$.metric'));
        END""",
)
