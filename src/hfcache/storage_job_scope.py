"""SQL-only capture and views of immutable job target scope (INV-026, ADR173)."""

import json
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import TypeAdapter, ValidationError

from hfcache.errors import OperationError, RequestError
from hfcache.models import Timestamp
from hfcache.storage_job_schema import STORAGE_SCOPE_OVERHEAD
from hfcache.storage_models import (
    MAX_STORAGE_TARGETS,
    BoundStorageSpec,
    JobStorageScopeView,
    StorageSpec,
    UnboundStorageSpec,
    storage_spec_digest,
)
from hfcache.storage_sql import TARGET_JOB_SCHEMA_VERSION
from hfcache.target_job_schema import INTENT_SCOPE

if TYPE_CHECKING:
    from hfcache.job_contract import LibraryVersion
    from hfcache.read_database import ReadIndex, ReadSnapshot, SQLRow, SQLValue

_SPECS = TypeAdapter(StorageSpec)
_TIMESTAMPS = TypeAdapter(Timestamp)

# Fixed trusted SQL only; immutable spec JSON is decoded separately below.
# ruff: noqa: S608
_BAD_SCOPE = f"""SELECT j.job_id FROM jobs j
    LEFT JOIN job_storage_scopes scope ON scope.job_id=j.job_id
    LEFT JOIN storage_targets t ON t.target_id=scope.target_id
    LEFT JOIN storage_target_specs s ON s.target_id=scope.target_id
        AND s.spec_version=scope.spec_version
    LEFT JOIN job_specifications intent ON intent.job_id=j.job_id
    LEFT JOIN job_storage_scopes p ON p.job_id=j.retry_source_job_id
    WHERE (j.admission_sealed<>1 OR scope.job_id IS NULL OR s.target_id IS NULL
        OR scope.target_id IS NOT j.target_id OR scope.archive_id IS NOT t.archive_id
        OR scope.snapshot_json IS NOT s.snapshot_json
        OR scope.snapshot_digest IS NOT s.snapshot_digest
        OR scope.byte_count IS NOT 1024+length(CAST(scope.snapshot_json AS BLOB))
        OR intent.specification->>'$.target_id' IS NOT scope.target_id
        OR intent.specification->>'$.archive_id' IS NOT scope.archive_id
        OR NOT coalesce({INTENT_SCOPE},0)
        OR EXISTS(SELECT 1 FROM job_attempts a WHERE a.job_id=j.job_id
            AND (a.target_id IS NOT scope.target_id OR a.archive_id IS NOT scope.archive_id))
        OR scope.provenance NOT IN ('admitted','adopted-history') OR scope.provenance IS NULL
        OR (scope.provenance='admitted' AND scope.recorded_at IS NOT j.created_at)
        OR (scope.provenance='adopted-history' AND (scope.target_id<>'default'
            OR scope.spec_version<>1 OR s.kind<>'adopted-unbound'))
        OR (j.retry_source_job_id IS NOT NULL AND (p.job_id IS NULL
            OR p.target_id IS NOT scope.target_id OR p.archive_id IS NOT scope.archive_id
            OR p.spec_version IS NOT scope.spec_version
            OR p.snapshot_json IS NOT scope.snapshot_json
            OR p.snapshot_digest IS NOT scope.snapshot_digest)))"""


def _query(
    snapshot: ReadSnapshot, sql: str, parameters: tuple[SQLValue, ...] = ()
) -> tuple[SQLRow, ...]:
    try:
        return snapshot.query(sql, parameters)
    except sqlite3.Error:
        # Private replica adapters have no ReadIndex error boundary of their own.
        raise _unavailable() from None


def _schema(snapshot: ReadSnapshot) -> None:
    if not _query(snapshot, "SELECT 1 FROM read_index_schema WHERE version=14"):
        raise _unavailable()


def _unavailable() -> OperationError:
    return OperationError(
        code="HFAPI023",
        status_code=503,
        message="Job storage scope is absent, incompatible or unsafe",
    )


def _decode(raw: str, digest: str) -> UnboundStorageSpec | BoundStorageSpec:
    try:
        spec = _SPECS.validate_json(raw)
    except ValidationError, ValueError, TypeError:
        raise _unavailable() from None
    if storage_spec_digest(spec) != digest:
        raise _unavailable()
    return spec


@dataclass(frozen=True, slots=True)
class CapturedJobStorageScope:
    """Pure immutable read set; no SQL execution or provider capability."""

    spec: UnboundStorageSpec | BoundStorageSpec
    snapshot_json: str
    snapshot_digest: str
    target_id: str
    archive_id: str
    spec_version: int
    guard_sql: str
    guard_parameters: tuple[SQLValue, ...]
    byte_count: int


def capture_job_storage_scope(
    index: ReadIndex,
    retry_source_job_id: str | None = None,
    *,
    target_id: str = "default",
    require_bound: bool = False,
) -> CapturedJobStorageScope:
    """Pin a current target or its exact retry parent while new admission is enabled."""
    with index.snapshot() as snapshot:
        _schema(snapshot)
        if (target_id != "default" or require_bound) and not snapshot.query(
            "SELECT 1 FROM read_index_schema WHERE version=?", (TARGET_JOB_SCHEMA_VERSION,)
        ):
            raise _unavailable()
        if retry_source_job_id is None:
            rows = snapshot.query(
                "SELECT s.snapshot_json,s.snapshot_digest,t.archive_id,h.spec_version "
                "FROM storage_target_heads h JOIN storage_target_specs s "
                "ON s.target_id=h.target_id AND s.spec_version=h.spec_version "
                "JOIN storage_targets t ON t.target_id=h.target_id "
                "WHERE h.target_id=? AND h.desired_state='enabled'",
                (target_id,),
            )
        else:
            if _query(snapshot, _BAD_SCOPE + " AND j.job_id=? LIMIT 1", (retry_source_job_id,)):
                raise _unavailable()
            rows = snapshot.query(
                "SELECT p.snapshot_json,p.snapshot_digest,p.archive_id,p.spec_version "
                "FROM job_storage_scopes p JOIN jobs j ON j.job_id=p.job_id "
                "AND j.admission_sealed=1 "
                "JOIN storage_target_heads h ON h.target_id=p.target_id "
                "WHERE p.job_id=? AND p.target_id=? AND h.desired_state='enabled'",
                (retry_source_job_id, target_id),
            )
    if len(rows) != 1:
        raise RequestError(
            code="HFAPI007",
            status_code=409,
            message="Storage target is closed to admission or frozen parent scope is unavailable",
        )
    raw, digest, archive_id, version = rows[0]
    spec = _decode(raw, digest)
    if (spec.target_id, spec.archive_id, spec.spec_version) != (target_id, archive_id, version):
        raise _unavailable()
    if require_bound and not isinstance(spec, BoundStorageSpec):
        raise RequestError(
            code="HFAPI007", status_code=409, message="Storage target requires an exact binding"
        )
    if retry_source_job_id is None:
        guard_sql = (
            "EXISTS(SELECT 1 FROM storage_target_heads h JOIN storage_target_specs s "
            "ON s.target_id=h.target_id AND s.spec_version=h.spec_version "
            "JOIN storage_targets t ON t.target_id=h.target_id WHERE h.target_id=? "
            "AND h.desired_state='enabled' AND s.spec_version=? AND s.snapshot_json=? "
            "AND s.snapshot_digest=? AND t.archive_id=?)"
        )
        parameters = (target_id, version, raw, digest, archive_id)
    else:
        guard_sql = (
            "EXISTS(SELECT 1 FROM job_storage_scopes p JOIN storage_target_heads h "
            "ON h.target_id=p.target_id JOIN jobs j ON j.job_id=p.job_id AND j.admission_sealed=1 "
            "WHERE p.job_id=? AND p.target_id=? "
            "AND h.desired_state='enabled' AND p.spec_version=? AND p.snapshot_json=? "
            "AND p.snapshot_digest=? AND p.archive_id=?)"
        )
        parameters = (retry_source_job_id, target_id, version, raw, digest, archive_id)
    return CapturedJobStorageScope(
        spec=spec,
        snapshot_json=raw,
        snapshot_digest=digest,
        target_id=target_id,
        archive_id=archive_id,
        spec_version=version,
        guard_sql=guard_sql,
        guard_parameters=parameters,
        byte_count=STORAGE_SCOPE_OVERHEAD + len(raw.encode()),
    )


def library_job_target(index: ReadIndex, entries: tuple[LibraryVersion, ...]) -> str:
    """Resolve the immutable destinations of the selected Library versions in one read."""
    with index.snapshot() as snapshot:
        if not _query(
            snapshot,
            "SELECT 1 FROM read_index_schema WHERE version=?",
            (TARGET_JOB_SCHEMA_VERSION,),
        ):
            raise _unavailable()
        rows = _query(
            snapshot,
            "SELECT DISTINCT d.target_id FROM json_each(?) e LEFT JOIN repositories r "
            "ON r.repository_type=e.value->>'$.repository.type' "
            "AND r.repository_id=e.value->>'$.repository.id' LEFT JOIN library_destinations d "
            "ON d.repository_key=r.repository_key AND d.library_version=e.value->>'$.version' "
            "LIMIT 2",
            (json.dumps([e.model_dump(mode="json") for e in entries]),),
        )
    if len(rows) != 1 or rows[0][0] is None:
        raise RequestError(
            code="HFAPI007", status_code=409, message="Job entries require one storage destination"
        )
    return rows[0][0]


def admitted_job_storage_spec(index: ReadIndex, job_id: str) -> StorageSpec:
    """Read the exact permanent spec even when the current head is closed or renamed."""
    return _admitted_scope(index, job_id)[0]


def job_storage_scope_view(index: ReadIndex, job_id: str) -> JobStorageScopeView:
    return _admitted_scope(index, job_id)[1]


def _admitted_scope(index: ReadIndex, job_id: str) -> tuple[StorageSpec, JobStorageScopeView]:
    with index.snapshot() as snapshot:
        _schema(snapshot)
        if _query(snapshot, _BAD_SCOPE + " AND j.job_id=? LIMIT 1", (job_id,)):
            raise _unavailable()
        rows = _query(
            snapshot,
            "SELECT q.target_id,q.archive_id,q.spec_version,q.snapshot_json,q.snapshot_digest,"
            "q.provenance,q.recorded_at FROM jobs j JOIN job_storage_scopes q USING(job_id) "
            "WHERE j.admission_sealed=1 AND j.job_id=?",
            (job_id,),
        )
    if len(rows) != 1:
        raise RequestError(code="HFAPI007", status_code=404, message="Job storage scope is absent")
    target_id, archive_id, version, raw, digest, provenance, recorded_at = rows[0]
    spec = _decode(raw, digest)
    if (spec.target_id, spec.archive_id, spec.spec_version) != (target_id, archive_id, version):
        raise _unavailable()
    try:
        return spec, JobStorageScopeView(
            job_id=job_id,
            target_id=spec.target_id,
            archive_id=spec.archive_id,
            spec_version=spec.spec_version,
            snapshot_digest=digest,
            bound=isinstance(spec, BoundStorageSpec),
            binding_id=spec.binding_id if isinstance(spec, BoundStorageSpec) else None,
            provider_policy_version=spec.snapshot.provider_policy_version
            if isinstance(spec, BoundStorageSpec)
            else None,
            capacity_domain=spec.capacity_domain,
            capacity_policy_version=spec.capacity_policy_version,
            provenance=provenance,
            recorded_at=recorded_at,
        )
    except ValidationError, ValueError, TypeError:
        raise _unavailable() from None


def validate_job_storage_scopes(index: ReadIndex) -> None:
    """Validate every sealed job and exact parent/spec relation in one SQL lease.

    The complete relation is checked in SQL; decoding each distinct immutable
    spec avoids one Python query per retained job. Callers separately validate
    the storage authority against protected bootstrap and the native job graph.
    """
    with index.snapshot() as snapshot:
        _schema(snapshot)
        if _query(snapshot, _BAD_SCOPE + " LIMIT 1") or _query(
            snapshot,
            "SELECT 1 FROM job_storage_scopes q LEFT JOIN jobs j USING(job_id) "
            "WHERE j.job_id IS NULL LIMIT 1",
        ):
            raise _unavailable()
        specs = _query(
            snapshot,
            "SELECT DISTINCT target_id,archive_id,spec_version,snapshot_json,snapshot_digest "
            "FROM job_storage_scopes ORDER BY target_id,spec_version LIMIT 258",
        )
        timestamp_chunks = _query(
            snapshot,
            "SELECT json_group_array(recorded_at) FROM ("
            "SELECT recorded_at,(ROW_NUMBER() OVER (ORDER BY job_id)-1)/256 AS batch "
            "FROM job_storage_scopes) GROUP BY batch ORDER BY batch LIMIT 392",
        )
    if len(specs) > MAX_STORAGE_TARGETS + 1:
        raise _unavailable()
    for target_id, archive_id, version, raw, digest in specs:
        spec = _decode(raw, digest)
        if (spec.target_id, spec.archive_id, spec.spec_version) != (target_id, archive_id, version):
            raise _unavailable()
    try:
        total = 0
        for (chunk,) in timestamp_chunks:
            timestamps = json.loads(chunk)
            if not isinstance(timestamps, list) or not 1 <= len(timestamps) <= 256:  # noqa: PLR2004
                raise _unavailable()
            total += len(timestamps)
            if total > 100000:  # noqa: PLR2004 - retained-job proof bound
                raise _unavailable()
            for recorded_at in timestamps:
                _TIMESTAMPS.validate_python(recorded_at)
    except ValidationError, ValueError, TypeError:
        raise _unavailable() from None
