"""Bind a managed catalog capture to its registered archive and selected SQL facts (INV-026)."""

import os
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.database_policy import FrozenDatabasePolicy
from hfcache.errors import SafetyError
from hfcache.job_target import target_root
from hfcache.read_database import Statement
from hfcache.server_config import PolicySnapshot
from hfcache.storage_models import BoundStorageSpec, storage_spec_digest
from hfcache.storage_mounts import parse_mountinfo, verify_metadata_nfs_mount
from hfcache.storage_provider_contract import storage_provider_archive_binding
from hfcache.storage_provider_identity import (
    _PROJECTED_HOST_VOLUMES,
    StoragePhysicalIdentity,
    _endpoint,
    _mountinfo,
    _open_root,
    _read_proc_volumes,
    _read_volume_descriptor,
    _require_descriptor_mount,
    _sentinel,
    _volume_id,
    _volume_source,
)
from hfcache.storage_provider_schema import provider_owner_rows_sql

if TYPE_CHECKING:
    from collections.abc import Iterator

    from hfcache.database_policy import DatabasePolicy
    from hfcache.storage_models import StorageProviderPolicy
    from hfcache.storage_mounts import MountRecord, NfsMountProof


# SQL composes only fixed internal fragments. Target values use parameters.
# ruff: noqa: S608

# Read the permanent first qualified physical evidence. An unobserved registered
# target must never gain a placeholder staging row, which itself affects owner history.
_OWNER = provider_owner_rows_sql("''", absences=True)
_SOURCE = (
    "SELECT r.target_id,r.archive_id,r.spec_version,r.snapshot_digest,r.endpoint,"
    "r.filesystem_id,r.root_inode,r.record_digest,s.snapshot_json,"
    "o.observation_number FROM (" + _OWNER + ") r "
    "JOIN storage_target_specs s ON (s.target_id,s.spec_version)=(r.target_id,r.spec_version) "
    "JOIN storage_target_observations o ON (o.target_id,o.spec_version)="
    "(r.target_id,r.spec_version) "
    "WHERE r.target_id=?1 AND r.original=0 AND r.record_digest IS NOT NULL "
    "AND o.observation_number=(SELECT max(observation_number) FROM storage_target_observations "
    "WHERE target_id=r.target_id AND spec_version=r.spec_version) AND o.status='ready'"
)
SELECTED = (
    "(CASE WHEN ?1='default' THEN (SELECT projection_generation FROM controller WHERE singleton=1) "
    "ELSE coalesce((SELECT catalog_generation FROM storage_selected_catalogs "
    "WHERE target_id=?1),0) END)"
)


def _unavailable() -> SafetyError:
    return SafetyError.single("Managed archive observation is unavailable", code="HFMNT016")


@dataclass(frozen=True, slots=True)
class ManagedReadTarget:
    spec: BoundStorageSpec
    policy: StorageProviderPolicy
    physical: StoragePhysicalIdentity
    evidence_digest: str
    observation_number: int
    previous: int

    def statement(self) -> Statement:
        return Statement(
            "SELECT 1 FROM (" + _SOURCE + ") WHERE snapshot_digest=?2 AND record_digest=?3 "
            "AND observation_number=?4",
            (
                self.spec.target_id,
                storage_spec_digest(self.spec),
                self.evidence_digest,
                self.observation_number,
            ),
            require_rows=True,
        )


@dataclass(frozen=True, slots=True)
class ManagedDatabasePolicy(FrozenDatabasePolicy):
    managed: ManagedReadTarget


def capture_managed(
    database: DatabasePolicy, target_id: str, approved: StorageProviderPolicy | None
) -> ManagedDatabasePolicy:
    """Capture the product and immutable binding without accessing target storage."""
    if approved is None:
        raise _unavailable()
    frozen = database.capture()
    with database.library.index.snapshot() as db:
        rows = db.query(_SOURCE, (target_id,))
        if len(rows) != 1:
            raise _unavailable()
        target, archive, version, digest, endpoint, fsid, inode, evidence, raw, number = rows[0]
        ((previous,),) = db.query("SELECT " + SELECTED, (target_id,))
        desired = set(
            db.query(
                "SELECT r.repository_type,r.repository_id FROM library_heads h "
                "JOIN library_versions v USING(repository_key) "
                "JOIN library_destinations d USING(repository_key) "
                "JOIN repositories r USING(repository_key) WHERE v.removed=0 AND d.target_id=? "
                "AND h.current_version=v.version AND d.library_version=v.version",
                (target_id,),
            )
        )
        witness = frozen.product_witness.statement()
        if db.query(witness.sql, witness.parameters) != ((1,),):
            raise _unavailable()
    spec = BoundStorageSpec.model_validate_json(raw)
    if (
        (spec.target_id, spec.archive_id, spec.spec_version, storage_spec_digest(spec))
        != (target, archive, version, digest)
        or not endpoint
        or not fsid
        or not inode
    ):
        raise _unavailable()
    root = target_root(database.library.bootstrap, spec, approved)
    owner = StoragePhysicalIdentity(target, archive, endpoint, fsid, int(inode))
    managed = ManagedReadTarget(spec, approved, owner, evidence, number, previous)
    config = frozen.policy.config
    configured = tuple(row for row in config.repositories if (row.type, row.id) in desired)
    if len(configured) != len(desired):
        raise _unavailable()
    storage = config.storage.model_copy(update={"archive_root": root, "archive_id": archive})
    config = config.model_copy(update={"storage": storage, "repositories": configured})
    return ManagedDatabasePolicy(
        product_witness=frozen.product_witness,
        root=root,
        archive_id=archive,
        policy=PolicySnapshot(config, config.fingerprint()),
        managed=managed,
    )


def _volume_projection(records: tuple[MountRecord, ...]) -> MountRecord | None:
    matches = [row for row in records if row.mount_point == _PROJECTED_HOST_VOLUMES]
    if not matches:
        return None
    if len(matches) != 1:
        raise _unavailable()
    (row,) = matches
    if (
        row.filesystem_type != "proc"
        or row.source != "proc"
        or str(row.root) != "/1/net/nfsfs/volumes"
        or not {"ro", "nosuid", "nodev", "noexec"}.issubset(row.options)
        or "rw" in row.options
        # A regular proc file has no child paths. Propagation flags describe
        # mount events only. The full row and open mount ID still bind every read.
        or any(
            field.partition(":")[0] not in {"shared", "master", "propagate_from"}
            for field in row.optional_fields
        )
    ):
        raise _unavailable()
    return row


def _projected_volumes(projection: MountRecord, descriptor: int) -> bytes:
    # The manager supplies the one kernel file. Keep its original mount pinned
    # while reading the archive to prevent mount ID reuse between observations.
    _require_descriptor_mount(descriptor, projection.mount_id)
    held = os.fstat(descriptor)
    os.lseek(descriptor, 0, os.SEEK_SET)
    table = _read_volume_descriptor(descriptor, device=os.makedev(*projection.device))
    _require_descriptor_mount(descriptor, projection.mount_id)
    if not os.path.samestat(held, _PROJECTED_HOST_VOLUMES.stat(follow_symlinks=False)):
        raise _unavailable()
    return table


@contextmanager
def hold_managed_root(target: ManagedReadTarget, root: Path) -> Iterator[int]:
    """Require the actual reading thread's qualified managed NFS leaf before and after the cut."""
    binding = storage_provider_archive_binding(target.spec, target.policy)
    proc = Path("/proc/thread-self")

    def mounts() -> tuple[NfsMountProof, MountRecord | None]:
        records = parse_mountinfo(_mountinfo(proc / "mountinfo"))
        return verify_metadata_nfs_mount(records, binding, str(root)), _volume_projection(records)

    with ExitStack() as pins:
        namespaces = []
        for kind in ("mnt", "net"):
            name = proc / "ns" / kind
            descriptor = os.open(name, os.O_RDONLY | os.O_CLOEXEC)
            pins.callback(os.close, descriptor)
            namespaces.append((name, os.fstat(descriptor)))
        original, projection = mounts()
        volume_fd = None
        if projection is not None and not target.physical.filesystem_id.startswith("0x"):
            volume_fd = os.open(
                _PROJECTED_HOST_VOLUMES,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            )
            pins.callback(os.close, volume_fd)
        descriptor = _open_root(root)
        pins.callback(os.close, descriptor)
        held = os.fstat(descriptor)

        def check() -> str:
            if mounts() != (original, projection) or any(
                not os.path.samestat(stamp, name.stat()) for name, stamp in namespaces
            ):
                raise _unavailable()
            _require_descriptor_mount(descriptor, original.mount.mount_id)
            current = _open_root(root)
            try:
                _require_descriptor_mount(current, original.mount.mount_id)
                if not os.path.samestat(held, os.fstat(current)):
                    raise _unavailable()
            finally:
                os.close(current)
            if (os.major(held.st_dev), os.minor(held.st_dev)) != original.mount.device:
                raise _unavailable()
            if target.physical.filesystem_id.startswith("0x"):
                fsid = hex(os.fstatvfs(descriptor).f_fsid)
            else:
                table = (
                    _projected_volumes(projection, volume_fd)
                    if projection is not None and volume_fd is not None
                    else _read_proc_volumes(proc / "net/nfsfs/volumes")
                )
                fsid = _volume_id(table, _volume_source(original))
            archive_id, sentinel_digest = _sentinel(descriptor, target.spec.archive_id)
            if (
                StoragePhysicalIdentity(
                    target.spec.target_id, archive_id, _endpoint(original), fsid, held.st_ino
                )
                != target.physical
            ):
                raise _unavailable()
            return sentinel_digest

        before = check()
        yield descriptor
        if check() != before:
            raise _unavailable()
