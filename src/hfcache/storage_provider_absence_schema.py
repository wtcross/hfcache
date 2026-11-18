"""Schema16 append-only first-realization evidence migration (ADR-176)."""

# SQL identifiers and grammar originate in fixed module constants.
# ruff: noqa: S608
from typing import TYPE_CHECKING

from hfcache.read_projection_schema import _hex
from hfcache.storage_provider_protocol import MAX_EVIDENCE_BYTES
from hfcache.storage_provider_schema import (
    MAX_PROVIDER_BYTES,
    PROVIDER_EVIDENCE_RESERVATION,
    PROVIDER_PRIVATE_ROW_BYTES,
    _retain,
    provider_context_scope_trigger,
    provider_future_bytes_sql,
    provider_usage_sql,
)

if TYPE_CHECKING:
    import sqlite3

_TABLE = "storage_provider_realization_absences"
# The report and the complete ordinary result must be committed together.
# An existing terminal result can never acquire an absence via a later write.
_USAGE = provider_usage_sql(qualified=False, absences=True)
_FUTURE = provider_future_bytes_sql("NEW.operation_id", absences=True)
_HEALTH_FUTURE = provider_future_bytes_sql("NEW.provider_operation_id", absences=True)
REALIZATION_ABSENCE_SCHEMA = (
    (
        "CREATE UNIQUE INDEX storage_provider_result_custody ON "
        "storage_provider_results(operation_id,custody_digest)"
    ),
    f"""CREATE TABLE {_TABLE}(
        operation_id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        context_digest TEXT NOT NULL CHECK({_hex("context_digest", 64)}),
        report_digest TEXT NOT NULL CHECK({_hex("report_digest", 64)}),
        validation_event_digest TEXT NOT NULL CHECK({_hex("validation_event_digest", 64)}),
        absence_event_digest TEXT NOT NULL CHECK({_hex("absence_event_digest", 64)}),
        report_json TEXT NOT NULL CHECK(length(CAST(report_json AS BLOB))
            BETWEEN 1 AND {MAX_EVIDENCE_BYTES} AND json_valid(report_json)
            AND (report_json->>'$.kind') IS 'storage-provider-failed-realization-stopped-outcome'
            AND (report_json->>'$.journal_event_digest') IS absence_event_digest
            AND ((report_json->>'$.validation_json')->>'$.journal_event_digest')
                IS validation_event_digest
            AND ((report_json->>'$.validation_json')->>'$.context_digest') IS context_digest),
        CHECK(validation_event_digest<>absence_event_digest),
        FOREIGN KEY(operation_id,owner_id,request_digest)
            REFERENCES storage_provider_claims(operation_id,owner_id,request_digest),
        FOREIGN KEY(operation_id,report_digest)
            REFERENCES storage_provider_results(operation_id,custody_digest)
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT, WITHOUT ROWID""",
    *_retain(_TABLE),
    f"""CREATE TRIGGER storage_provider_absence_scope BEFORE INSERT ON {_TABLE}
        WHEN {_FUTURE}+length(CAST(NEW.report_json AS BLOB))+{PROVIDER_PRIVATE_ROW_BYTES}
                >{PROVIDER_EVIDENCE_RESERVATION}
        OR NOT EXISTS(SELECT 1 FROM storage_provider_operations o
            JOIN storage_provider_execution_contexts c USING(operation_id)
            JOIN json_each(c.context_json,'$.owners') owner
                ON owner.value->>'$.target_id'=o.target_id
            WHERE o.operation_id=NEW.operation_id AND o.state IN ('running','uncertain')
            AND o.action='realize' AND o.target_id<>'default'
            AND c.owner_id=NEW.owner_id AND c.request_digest=NEW.request_digest
            AND c.context_digest=NEW.context_digest
            AND owner.value->>'$.spec_version'=o.spec_version
            AND json_type(owner.value,'$.original')='false'
            AND json_type(owner.value,'$.possibly_realized')='false'
            AND json_type(owner.value,'$.identity')='null'
            AND NOT EXISTS(SELECT 1 FROM storage_provider_results
                WHERE operation_id=o.operation_id)
            AND NOT EXISTS(SELECT 1 FROM storage_provider_identity_evidence
                WHERE target_id=o.target_id)
            AND NOT EXISTS(SELECT 1 FROM catalog_generations WHERE target_id=o.target_id))
        BEGIN SELECT RAISE(ABORT,'absence requires a current first realization'); END""",
    f"""CREATE TRIGGER storage_provider_absence_result BEFORE INSERT ON storage_provider_results
        WHEN EXISTS(SELECT 1 FROM {_TABLE} a WHERE a.operation_id=NEW.operation_id
            AND (NEW.state IS NOT 'failed' OR NEW.custody_digest IS NOT a.report_digest
            OR NEW.owner_id IS NOT a.owner_id OR NEW.request_digest IS NOT a.request_digest
            OR NEW.error_code IS NOT NULL OR NEW.message IS NOT NULL
            OR NEW.observation_json->>'$.status' IS NOT 'unavailable'
            OR json_type(NEW.observation_json,'$.archive_id') IS NOT 'null'
            OR json(NEW.observation_json) IS NOT json((a.report_json->>'$.receipt_json')
                ->'$.observation')))
        BEGIN SELECT RAISE(ABORT,'absence differs from the failed result'); END""",
    f"""CREATE TRIGGER storage_provider_absence_excludes_identity BEFORE INSERT
        ON storage_provider_identity_evidence WHEN EXISTS(SELECT 1 FROM {_TABLE}
            WHERE operation_id=NEW.operation_id)
        BEGIN SELECT RAISE(ABORT,'absent realization cannot publish identity'); END""",
    f"""CREATE TRIGGER storage_provider_absence_request_budget AFTER INSERT
        ON storage_provider_requests
        WHEN {_USAGE}>{MAX_PROVIDER_BYTES}
        BEGIN SELECT RAISE(ABORT,'finite provider capacity exhausted'); END""",
    f"""CREATE TRIGGER storage_provider_absence_terminal_budget AFTER UPDATE OF state
        ON storage_provider_operations WHEN NEW.state='failed'
        AND EXISTS(SELECT 1 FROM {_TABLE} WHERE operation_id=NEW.operation_id)
        AND ({_USAGE}>{MAX_PROVIDER_BYTES} OR {_FUTURE}>{PROVIDER_EVIDENCE_RESERVATION})
        BEGIN SELECT RAISE(ABORT,'finite provider evidence exhausted'); END""",
    f"""CREATE TRIGGER storage_provider_absence_health_budget AFTER INSERT
        ON storage_target_observations
        WHEN NEW.provider_operation_id IS NOT NULL AND EXISTS(SELECT 1 FROM
            storage_provider_requests WHERE operation_id=NEW.provider_operation_id)
        AND ({_USAGE}>{MAX_PROVIDER_BYTES} OR {_HEALTH_FUTURE}>{PROVIDER_EVIDENCE_RESERVATION})
        BEGIN SELECT RAISE(ABORT,'finite provider evidence exhausted'); END""",
    "DROP TRIGGER storage_provider_context_scope",
    provider_context_scope_trigger(absences=True),
)

# All CREATE statements in this migration are retained verbatim by SQLite.
# The DROP statement retires the predecessor context trigger with the same name.
_CATALOG_SQL = tuple(sql for sql in REALIZATION_ABSENCE_SCHEMA if sql.startswith("CREATE "))
_CATALOG_COUNT = (
    "SELECT COUNT(*) FROM sqlite_schema WHERE sql IN (" + ",".join("?" for _ in _CATALOG_SQL) + ")"
)


def has_absence_schema(connection: sqlite3.Connection) -> bool:
    """Prove the native constraints still exist as registered, including on an empty database."""
    return connection.execute(_CATALOG_COUNT, _CATALOG_SQL).fetchone() == (len(_CATALOG_SQL),)
