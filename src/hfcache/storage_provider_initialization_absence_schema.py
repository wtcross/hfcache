"""Schema 18 retains both closed kinds of authenticated first-operation absence."""

# These SQL fragments derive solely from fixed, sealed predecessor declarations.
# ruff: noqa: S608
from __future__ import annotations

from typing import TYPE_CHECKING

from hfcache.read_projection_schema import _hex
from hfcache.storage_provider_absence_schema import _CATALOG_SQL as _SCHEMA16_CATALOG
from hfcache.storage_provider_absence_schema import (
    REALIZATION_ABSENCE_SCHEMA,
    has_absence_schema,
)
from hfcache.storage_provider_physical_schema import _CATALOG as _SCHEMA17_CATALOG
from hfcache.storage_provider_physical_schema import (
    has_physical_id_schema,
    physical_history_compatible,
)
from hfcache.storage_provider_protocol import MAX_EVIDENCE_BYTES
from hfcache.storage_sql import (
    INITIALIZATION_ABSENCE_VERSION,
    PHYSICAL_ID_VERSION,
    REALIZATION_ABSENCE_VERSION,
)

if TYPE_CHECKING:
    import sqlite3

_TABLE = "storage_provider_realization_absences"
_OLD_TABLE = next(
    sql for sql in REALIZATION_ABSENCE_SCHEMA if sql.startswith(f"CREATE TABLE {_TABLE}(")
)
_NEW_TABLE = f"""CREATE TABLE {_TABLE}(
        operation_id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        context_digest TEXT NOT NULL CHECK({_hex("context_digest", 64)}),
        report_digest TEXT NOT NULL CHECK({_hex("report_digest", 64)}),
        validation_event_digest TEXT NOT NULL CHECK({_hex("validation_event_digest", 64)}),
        absence_event_digest TEXT NOT NULL CHECK({_hex("absence_event_digest", 64)}),
        report_json TEXT NOT NULL CHECK(length(CAST(report_json AS BLOB))
            BETWEEN 1 AND {MAX_EVIDENCE_BYTES} AND json_valid(report_json)
            AND report_json->>'$.journal_event_digest' IS absence_event_digest
            AND ((report_json->>'$.kind' IS 'storage-provider-failed-realization-stopped-outcome'
                    AND (report_json->>'$.validation_json')->>'$.journal_event_digest'
                        IS validation_event_digest
                    AND (report_json->>'$.validation_json')->>'$.context_digest' IS context_digest)
                OR (report_json->>'$.kind' IS 'storage-provider-stopped-outcome'
                    AND json_type(report_json,'$.schema_version') IS 'integer'
                    AND report_json->>'$.schema_version' IS 2
                    AND json_type(report_json,'$.initialization_refusal') IS 'object'
                    AND json_type(report_json,'$.initialization') IS NULL
                    AND report_json->>'$.context_digest' IS context_digest
                    AND report_json->>'$.initialization_refusal.creator_event_digest'
                        IS validation_event_digest))),
        CHECK(validation_event_digest<>absence_event_digest),
        FOREIGN KEY(operation_id,owner_id,request_digest)
            REFERENCES storage_provider_claims(operation_id,owner_id,request_digest),
        FOREIGN KEY(operation_id,report_digest)
            REFERENCES storage_provider_results(operation_id,custody_digest)
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT, WITHOUT ROWID"""
_OLD_TRIGGERS = {
    sql.split()[2]: sql
    for sql in REALIZATION_ABSENCE_SCHEMA
    if sql.startswith("CREATE TRIGGER ") and _TABLE in sql
}
# The table's retention triggers, admission predicates, complete-context query
# and existing byte accounting are all restored on the same eight columns.
_TRIGGERS = _OLD_TRIGGERS.copy()
_SCOPE = "storage_provider_absence_scope"
_RESULT = "storage_provider_absence_result"
_TRIGGERS[_SCOPE] = _OLD_TRIGGERS[_SCOPE].replace(
    "AND o.action='realize'",
    "AND ((o.action='realize' AND NEW.report_json->>'$.kind' IS "
    "'storage-provider-failed-realization-stopped-outcome') "
    "OR (o.action='initialize' AND NEW.report_json->>'$.kind' IS "
    "'storage-provider-stopped-outcome'))",
)
_TRIGGERS[_RESULT] = f"""CREATE TRIGGER {_RESULT} BEFORE INSERT ON storage_provider_results
        WHEN EXISTS(SELECT 1 FROM {_TABLE} a WHERE a.operation_id=NEW.operation_id
            AND (NEW.state IS NOT 'failed' OR NEW.custody_digest IS NOT a.report_digest
            OR NEW.owner_id IS NOT a.owner_id OR NEW.request_digest IS NOT a.request_digest
            OR NEW.observation_json->>'$.status' IS NOT 'unavailable'
            OR json_type(NEW.observation_json,'$.archive_id') IS NOT 'null'
            OR (a.report_json->>'$.kind' IS 'storage-provider-failed-realization-stopped-outcome'
                AND (NEW.error_code IS NOT NULL OR NEW.message IS NOT NULL
                OR json(NEW.observation_json) IS NOT
                    json((a.report_json->>'$.receipt_json')->'$.observation')))
            OR (a.report_json->>'$.kind' IS 'storage-provider-stopped-outcome'
                AND (NEW.error_code IS NOT 'HFMNT014'
                OR NEW.message IS NOT 'Initialization child already exists'
                OR json_type(NEW.observation_json,'$.evidence_digest') IS NOT 'null'
                OR NEW.observation_json->>'$.observed_at' IS NOT NEW.completed_at
                OR (a.report_json->>'$.receipt_json')->>'$.observed_at' IS NOT NEW.completed_at
                OR (a.report_json->>'$.receipt_json')->>'$.phase' IS NOT 'refused'
                OR (a.report_json->>'$.receipt_json')->>'$.error_code' IS NOT NEW.error_code
                OR (a.report_json->>'$.receipt_json')->>'$.message' IS NOT NEW.message))))
        BEGIN SELECT RAISE(ABORT,'absence differs from the failed result'); END"""
_STAGING = "storage_provider_schema18_history"
INITIALIZATION_ABSENCE_SCHEMA = (
    *(f"DROP TRIGGER {name}" for name in _TRIGGERS),
    f"CREATE TABLE {_STAGING} AS SELECT * FROM {_TABLE}",
    f"DROP TABLE {_TABLE}",
    _NEW_TABLE,
    f"INSERT INTO {_TABLE} SELECT * FROM {_STAGING}",
    f"DROP TABLE {_STAGING}",
    *_TRIGGERS.values(),
)

# The new catalog changes only one Table and two Trigger definitions in the
# combined 16/17 catalog. Preserve the physical history predicates of 17.
_CATALOG = set(_SCHEMA16_CATALOG) | set(_SCHEMA17_CATALOG)
_CATALOG.difference_update({_OLD_TABLE, _OLD_TRIGGERS[_SCOPE], _OLD_TRIGGERS[_RESULT]})
_CATALOG.update({_NEW_TABLE, _TRIGGERS[_SCOPE], _TRIGGERS[_RESULT]})
_CATALOG_SQL = (
    "SELECT COUNT(*) FROM sqlite_schema WHERE sql IN (" + ",".join("?" for _ in _CATALOG) + ")"
)


def provider_evidence_schema_current(connection: sqlite3.Connection, version: int) -> bool:
    if version < INITIALIZATION_ABSENCE_VERSION:
        return (version < REALIZATION_ABSENCE_VERSION or has_absence_schema(connection)) and (
            version < PHYSICAL_ID_VERSION or has_physical_id_schema(connection)
        )
    return connection.execute(_CATALOG_SQL, tuple(_CATALOG)).fetchone() == (
        len(_CATALOG),
    ) and physical_history_compatible(connection)
