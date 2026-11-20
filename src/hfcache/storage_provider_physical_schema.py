"""Schema 17 preserves native history and adds the stable NFSv4 FSID (INV-026)."""

# SQL names, columns and statements below are fixed migration source constants.
# ruff: noqa: S608
from typing import TYPE_CHECKING

from hfcache.storage_provider_absence_schema import REALIZATION_ABSENCE_SCHEMA
from hfcache.storage_provider_original_checkpoint import MAX_ORIGINAL_CHECKPOINT_BYTES
from hfcache.storage_provider_protocol import MAX_EVIDENCE_BYTES, MAX_REPLY_BYTES
from hfcache.storage_provider_schema import (
    MAX_PROVIDER_BYTES,
    MAX_PROVIDER_IDENTITY_BYTES,
    MAX_PROVIDER_OPERATIONS,
    STORAGE_PROVIDER_SCHEMA,
)

if TYPE_CHECKING:
    import sqlite3

_IDENTITY = "storage_provider_identity_evidence"
_CHECKPOINT = "storage_provider_original_checkpoints"
_TABLES = (_IDENTITY, _CHECKPOINT)
_CORE_COLUMNS = ("target_id", "archive_id", "endpoint", "filesystem_id", "root_inode")
_OLD_CHECK = "length(filesystem_id) BETWEEN 3 AND 18"
_FSID_CHECK = """length(CAST(filesystem_id AS BLOB))=length(filesystem_id) AND (
            (length(filesystem_id) BETWEEN 3 AND 18
                AND substr(filesystem_id,1,2)='0x'
                AND substr(filesystem_id,3,1)<>'0'
                AND substr(filesystem_id,3) NOT GLOB '*[^0-9a-f]*')
            OR (length(filesystem_id)=38
                AND substr(filesystem_id,1,5)='nfs4:'
                AND substr(filesystem_id,6,16) NOT GLOB '*[^0-9a-f]*'
                AND substr(filesystem_id,22,1)=':'
                AND substr(filesystem_id,23,16) NOT GLOB '*[^0-9a-f]*'))"""

_OLD_TABLES = tuple(
    next(sql for sql in STORAGE_PROVIDER_SCHEMA if sql.startswith(f"CREATE TABLE {table}("))
    for table in _TABLES
)
_NEW_TABLES = tuple(sql.replace(_OLD_CHECK, _FSID_CHECK) for sql in _OLD_TABLES)
# Use the active 16-era definition when it replaced a named trigger from 15.
# Drop referencing triggers before either table disappears. Recreate their
# original bytes after copying history so their admission rules never replay.
_PREVIOUS_TRIGGERS = {
    sql.split()[2]: sql
    for sql in (*STORAGE_PROVIDER_SCHEMA, *REALIZATION_ABSENCE_SCHEMA)
    if sql.startswith("CREATE TRIGGER ")
}
_REBUILD_TRIGGERS = {
    name: sql for name, sql in _PREVIOUS_TRIGGERS.items() if any(table in sql for table in _TABLES)
}


def _stable(column: str) -> str:
    return f"(substr({column},1,5)='nfs4:')"


def _bounded_json_field(column: str, maximum: int, field: str, kind: str) -> str:
    # CASE keeps oversized or invalid JSON away from nested JSON functions.
    return f"""CASE WHEN typeof({column})='text'
        AND length(CAST({column} AS BLOB)) BETWEEN 1 AND {maximum}
        THEN CASE WHEN json_valid({column}) THEN
            CASE WHEN json_type({column},'$.{field}')='{kind}'
                AND (SELECT count(*) FROM json_each({column}) WHERE key='{field}')=1
                THEN json_extract({column},'$.{field}') END END END"""


def _matches_evidence(table: str, prefix: str) -> str:
    column = f"{prefix}record_json"
    fields = " AND ".join(
        f"json_type(body,'$.{field}')='text' AND json_extract(body,'$.{field}') IS {prefix}{field}"
        for field in _CORE_COLUMNS
    )
    keys = ",".join(f"'{field}'" for field in _CORE_COLUMNS)
    if table == _IDENTITY:
        receipt = _bounded_json_field(column, MAX_PROVIDER_IDENTITY_BYTES, "receipt_json", "text")
        evidence = _bounded_json_field("body", MAX_REPLY_BYTES, "evidence_json", "text")
        identity = _bounded_json_field("body", MAX_EVIDENCE_BYTES, "identity", "object")
        sources = f"""receipt(body) AS (SELECT {receipt}),
            evidence(body) AS (SELECT {evidence} FROM receipt),
            identity(body) AS MATERIALIZED (SELECT {identity} FROM evidence)"""
    else:
        identity = _bounded_json_field(column, MAX_ORIGINAL_CHECKPOINT_BYTES, "identity", "object")
        sources = f"identity(body) AS MATERIALIZED (SELECT {identity})"
    return f"""EXISTS(WITH {sources} SELECT 1 FROM identity WHERE {fields}
        AND (SELECT count(*) FROM json_each(identity.body) WHERE key IN ({keys}))
            ={len(_CORE_COLUMNS)})"""


_IDENTITIES = (
    f"SELECT target_id,filesystem_id FROM {_IDENTITY} UNION ALL "
    f"SELECT target_id,filesystem_id FROM {_CHECKPOINT}"
)
_SCHEME_TRIGGERS = tuple(
    f"""CREATE TRIGGER {table}_filesystem_scheme BEFORE INSERT ON {table}
        BEGIN
            SELECT RAISE(ABORT,'incomparable filesystem identity schemes')
            WHERE EXISTS(SELECT 1 FROM ({_IDENTITIES}) prior
                WHERE prior.target_id<>NEW.target_id
                AND {_stable("prior.filesystem_id")}<>{_stable("NEW.filesystem_id")});
            SELECT RAISE(ABORT,'native identity record disagrees with physical scope')
            WHERE NOT ({_matches_evidence(table, "NEW.")});
        END"""
    for table in _TABLES
)
PHYSICAL_ID_SCHEMA = (
    *(f"DROP TRIGGER {name}" for name in _REBUILD_TRIGGERS),
    *(
        statement
        for index, (table, ddl) in enumerate(zip(_TABLES, _NEW_TABLES, strict=True), 1)
        for staging in (f"storage_provider_schema17_history_{index}",)
        for statement in (
            f"CREATE TABLE {staging} AS SELECT * FROM {table}",
            f"DROP TABLE {table}",
            ddl,
            f"INSERT INTO {table} SELECT * FROM {staging}",
            f"DROP TABLE {staging}",
        )
    ),
    *_REBUILD_TRIGGERS.values(),
    *_SCHEME_TRIGGERS,
)

_CATALOG = (*_NEW_TABLES, *_REBUILD_TRIGGERS.values(), *_SCHEME_TRIGGERS)
_CATALOG_COUNT = (
    "SELECT COUNT(*) FROM sqlite_schema WHERE sql IN (" + ",".join("?" for _ in _CATALOG) + ")"
)
_COMPATIBLE_HISTORY = f"""WITH physical AS (
    SELECT {",".join(_CORE_COLUMNS)} FROM {_IDENTITY} UNION
    SELECT {",".join(_CORE_COLUMNS)} FROM {_CHECKPOINT})
    SELECT NOT EXISTS(SELECT 1 FROM physical WHERE NOT ({_FSID_CHECK}))
        AND NOT EXISTS(SELECT 1 FROM physical GROUP BY target_id HAVING count(*)>1)
        AND NOT EXISTS(SELECT 1 FROM physical GROUP BY filesystem_id HAVING count(*)>1)
        AND NOT EXISTS(SELECT 1 FROM physical GROUP BY archive_id HAVING count(*)>1)
        AND (SELECT count(DISTINCT {_stable("filesystem_id")}) FROM physical)<=1"""
_BOUNDED_HISTORY = f"""SELECT
    (SELECT count(*) FROM {_IDENTITY})<={MAX_PROVIDER_OPERATIONS}
    AND (SELECT count(*) FROM {_CHECKPOINT})<=1
    AND (SELECT coalesce(sum(length(CAST(record_json AS BLOB))),0) FROM {_IDENTITY})
        +(SELECT coalesce(sum(length(CAST(record_json AS BLOB))),0) FROM {_CHECKPOINT})
        <={MAX_PROVIDER_BYTES}"""
_EVIDENCE_HISTORY = "SELECT " + " AND ".join(
    f"NOT EXISTS(SELECT 1 FROM {table} stored WHERE NOT ({_matches_evidence(table, 'stored.')}))"
    for table in _TABLES
)


def has_physical_id_schema(connection: sqlite3.Connection) -> bool:
    """Check the exact SQL catalog and reject inconsistent native image rows."""
    return connection.execute(_CATALOG_COUNT, _CATALOG).fetchone() == (
        len(_CATALOG),
    ) and physical_history_compatible(connection)


def physical_history_compatible(connection: sqlite3.Connection) -> bool:
    """All retained physical IDs still match the original native evidence."""
    return (
        connection.execute(_BOUNDED_HISTORY).fetchone() == (1,)
        and connection.execute(_COMPATIBLE_HISTORY).fetchone() == (1,)
        and connection.execute(_EVIDENCE_HISTORY).fetchone() == (1,)
    )
