"""Read sealed target facts and the permanent physical inventory, without archive I/O."""

from typing import TYPE_CHECKING

from hfcache.errors import SafetyError
from hfcache.job_execution import materialize
from hfcache.job_protocol import JobProtocolError
from hfcache.job_target import PhysicalOwner, TargetExecutionFacts
from hfcache.storage_job_scope import admitted_job_storage_spec
from hfcache.storage_models import MAX_STORAGE_TARGETS, BoundStorageSpec, StorageProviderPolicy
from hfcache.storage_provider_schema import LEGACY_PROVIDER_HOLD_SQL, provider_owner_rows_sql

if TYPE_CHECKING:
    from hfcache.config import ApplicationConfig
    from hfcache.job_models import StoredJobIntent
    from hfcache.read_database import ReadIndex


def materialize_job(
    index: ReadIndex, job_id: str, intent: StoredJobIntent, bootstrap: ApplicationConfig
) -> ApplicationConfig:
    """Reproduce the accepted operational fingerprint even after policy or lifecycle edits."""
    if intent.schema_version == 1:
        return materialize(intent, bootstrap)
    spec = admitted_job_storage_spec(index, job_id)
    if not isinstance(spec, BoundStorageSpec):
        raise JobProtocolError
    return materialize(intent, bootstrap, spec=spec, policy=frozen_job_policy(index, spec))


def frozen_job_policy(index: ReadIndex, spec: BoundStorageSpec) -> StorageProviderPolicy:
    """Read the immutable policy named by this specification, including historical versions."""
    with index.snapshot() as snapshot:
        rows = snapshot.query(
            "SELECT body_json FROM storage_provider_policies WHERE version=? AND digest=?",
            (spec.snapshot.provider_policy_version, spec.snapshot.provider_policy_digest),
        )
    if len(rows) != 1:
        raise JobProtocolError
    return StorageProviderPolicy.model_validate_json(rows[0][0])


def read_target_execution_facts(index: ReadIndex, job_id: str) -> TargetExecutionFacts:
    """Original and every possibly realized owner require permanent physical evidence."""
    spec = admitted_job_storage_spec(index, job_id)
    if not isinstance(spec, BoundStorageSpec):
        raise JobProtocolError
    with index.snapshot() as snapshot:
        if snapshot.query("SELECT 1 WHERE " + LEGACY_PROVIDER_HOLD_SQL):
            message = "Unreviewed storage owner blocks target custody"
            raise SafetyError.single(message, code="HFMNT016")
        rows = snapshot.query(
            provider_owner_rows_sql("''", absences=True) + " ORDER BY t.target_id"
        )
    if len(rows) > MAX_STORAGE_TARGETS:
        raise JobProtocolError
    owners = []
    for (
        target,
        archive,
        _original,
        _version,
        _digest,
        possible,
        endpoint,
        fsid,
        inode,
        evidence,
    ) in rows:
        if possible:
            if any(value is None for value in (endpoint, fsid, inode, evidence)):
                message = "A possible storage owner lacks physical evidence"
                raise SafetyError.single(message, code="HFMNT016")
            owners.append(
                PhysicalOwner(
                    target_id=target,
                    archive_id=archive,
                    endpoint=endpoint,
                    filesystem_id=fsid,
                    root_inode=int(inode),
                )
            )
    if not {"default", spec.target_id} <= {owner.target_id for owner in owners}:
        message = "Target execution needs original and destination identity evidence"
        raise SafetyError.single(message, code="HFMNT016")
    return TargetExecutionFacts(
        spec=spec, policy=frozen_job_policy(index, spec), owners=tuple(owners)
    )
