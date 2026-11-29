"""Schema 19 binds negotiated durable jobs and claims to immutable target specs (INV-026)."""

# All SQL is built from fixed, checksum-sealed schema declarations.
# ruff: noqa: S608

from typing import TYPE_CHECKING

from hfcache.authority_schema import AUTHORITY_SCHEMA
from hfcache.database_restore_schema import DATABASE_RESTORE_SCHEMA
from hfcache.job_recovery_schema import JOB_RECOVERY_SCHEMA
from hfcache.job_schema import JOB_SCHEMA
from hfcache.scoped_job_schema import scoped_job_schema_current
from hfcache.storage_job_schema import JOB_STORAGE_SCHEMA
from hfcache.storage_provider_schema import STORAGE_PROVIDER_SCHEMA
from hfcache.storage_sql import SCOPED_JOB_SCHEMA_VERSION, TARGET_JOB_SCHEMA_VERSION

if TYPE_CHECKING:
    import sqlite3


def _declaration(schema: tuple[str, ...], prefix: str) -> str:
    # Migration 9 supersedes its own initial attempt triggers before committing.
    return next(sql for sql in reversed(schema) if sql.startswith(prefix))


def _rebuild(table: str, declaration: str, constraints: tuple[str, ...]) -> tuple[str, ...]:
    history = table + "_schema19_history"
    return (
        f"CREATE TABLE {history} AS SELECT * FROM {table}",
        f"DROP TABLE {table}",
        declaration,
        f"INSERT INTO {table} SELECT * FROM {history}",
        f"DROP TABLE {history}",
        *constraints,
    )


_SPECIFICATION = (
    _declaration(JOB_SCHEMA, "CREATE TABLE job_specifications(")
    .replace("CHECK(schema_version=1)", "CHECK(schema_version IN (1,2))")
    .replace(
        "json_extract(specification,'$.namespace') IS 'jobs-v1'",
        "json_extract(specification,'$.namespace') IS "
        "CASE schema_version WHEN 1 THEN 'jobs-v1' ELSE 'jobs-v2' END",
    )
)
_SPECIFICATION_GUARDS = tuple(
    _declaration(JOB_SCHEMA, "CREATE TRIGGER " + name + " ")
    for name in (
        "specifications_before_seal",
        "preserve_job_specifications_UPDATE",
        "preserve_job_specifications_DELETE",
    )
)
_ATTEMPT = _declaration(JOB_RECOVERY_SCHEMA, "CREATE TABLE job_attempts(").replace(
    "REFERENCES targets CHECK(target_id='default')", "REFERENCES storage_targets"
)
_CLAIM = (
    _declaration(JOB_RECOVERY_SCHEMA, "CREATE TRIGGER attempt_begin_claimed ")
    .replace(
        "JOIN targets t ON t.target_id=j.target_id",
        "JOIN job_storage_scopes t ON t.job_id=j.job_id "
        "JOIN storage_target_heads h ON h.target_id=t.target_id",
    )
    .replace(
        "AND t.enabled=1",
        "AND t.target_id=NEW.target_id AND h.desired_state IN ('enabled','draining')",
    )
)
_ATTEMPT_GUARDS = (
    _declaration(JOB_RECOVERY_SCHEMA, "CREATE UNIQUE INDEX job_attempt_number "),
    _declaration(JOB_RECOVERY_SCHEMA, "CREATE UNIQUE INDEX one_active_archive_workflow "),
    _declaration(JOB_RECOVERY_SCHEMA, "CREATE INDEX attempt_job_history "),
    *(
        _declaration(JOB_RECOVERY_SCHEMA, "CREATE TRIGGER " + name + " ")
        for name in (
            "attempt_identity_immutable",
            "attempt_sequence",
            "attempt_heartbeat",
            "attempt_seal_change",
            "preserve_job_attempts_DELETE",
            "job_attempts_no_replacement",
            "attempt_lifecycle",
        )
    ),
    _CLAIM,
    _declaration(AUTHORITY_SCHEMA, "CREATE TRIGGER authority_gate_job_attempts_INSERT "),
    _declaration(DATABASE_RESTORE_SCHEMA, "CREATE TRIGGER database_restore_claim "),
    _declaration(STORAGE_PROVIDER_SCHEMA, "CREATE TRIGGER storage_provider_job_insert "),
    _declaration(STORAGE_PROVIDER_SCHEMA, "CREATE TRIGGER storage_provider_job_update "),
)
_INSERT = _declaration(JOB_STORAGE_SCHEMA, "CREATE TRIGGER job_storage_scope_insert ").replace(
    "AND NEW.target_id='default' AND h.desired_state='enabled'", "AND h.desired_state='enabled'"
)
_CAPTURE = _declaration(JOB_STORAGE_SCHEMA, "CREATE TRIGGER job_storage_scope_capture ").replace(
    "AND h.target_id='default' AND h.desired_state='enabled'", "AND h.desired_state='enabled'"
)
# Scan the immutable Library versions in the specification, including Plan
# admissions which intentionally have no job_items. Retries carry the failed
# subset of the original versions; a later desired placement is irrelevant.
BAD_JOB_DESTINATION = """EXISTS(SELECT 1 FROM json_each(intent.specification,'$.entries') e
    WHERE NOT EXISTS(SELECT 1 FROM repositories r JOIN library_destinations d USING(repository_key)
        WHERE r.repository_type=e.value->>'$.repository.type'
        AND r.repository_id=e.value->>'$.repository.id'
        AND d.library_version=e.value->>'$.version' AND d.target_id=scope.target_id))"""
INTENT_SCOPE = f"""((intent.schema_version=1 AND scope.target_id='default')
    OR (intent.schema_version=2 AND json_type(scope.snapshot_json,'$.binding_id')='text'
        AND json_type(intent.specification,'$.storage_spec_version')='integer'
        AND intent.specification->>'$.storage_spec_version'=scope.spec_version
        AND intent.specification->>'$.storage_snapshot_digest'=scope.snapshot_digest
        AND ((intent.command='verify'
            AND intent.specification->>'$.request.target_id'=scope.target_id)
            OR (intent.command IN ('sync','plan') AND NOT {BAD_JOB_DESTINATION}))))"""
_SEAL = _declaration(JOB_STORAGE_SCHEMA, "CREATE TRIGGER job_storage_scope_seal ").replace(
    "AND intent.specification->>'$.archive_id'=scope.archive_id)",
    "AND intent.specification->>'$.archive_id'=scope.archive_id AND " + INTENT_SCOPE + ")",
)
TARGET_JOB_SCHEMA = (
    "PRAGMA defer_foreign_keys=ON",
    *_rebuild("job_specifications", _SPECIFICATION, _SPECIFICATION_GUARDS),
    *_rebuild("job_attempts", _ATTEMPT, _ATTEMPT_GUARDS),
    "DROP TRIGGER job_storage_scope_insert",
    "DROP TRIGGER job_storage_scope_capture",
    "DROP TRIGGER job_storage_scope_seal",
    _INSERT,
    _CAPTURE,
    _SEAL,
)
_CATALOG = (
    _SPECIFICATION,
    *_SPECIFICATION_GUARDS,
    _ATTEMPT,
    *_ATTEMPT_GUARDS,
    _INSERT,
    _CAPTURE,
    _SEAL,
    _declaration(STORAGE_PROVIDER_SCHEMA, "CREATE TRIGGER storage_provider_claim_scope "),
)
_CATALOG_QUERY = (
    "SELECT COUNT(*) FROM sqlite_schema WHERE sql IN (" + ",".join("?" for _ in _CATALOG) + ")"
)


def target_job_schema_current(connection: sqlite3.Connection, version: int) -> bool:
    """A version marker alone cannot authenticate the reconstructed native fences."""
    if version >= SCOPED_JOB_SCHEMA_VERSION:
        retained = tuple(
            s
            for s in _CATALOG
            if not s.startswith("CREATE UNIQUE INDEX one_active_archive_workflow ")
        )
        markers = ",".join("?" for _ in retained)
        return connection.execute(
            f"SELECT COUNT(*) FROM sqlite_schema WHERE sql IN ({markers})", retained
        ).fetchone() == (len(retained),) and scoped_job_schema_current(connection)
    return version < TARGET_JOB_SCHEMA_VERSION or connection.execute(
        _CATALOG_QUERY, _CATALOG
    ).fetchone() == (len(_CATALOG),)
