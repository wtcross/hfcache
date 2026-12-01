"""Private root/service selected schema upgrade (decision 174).

The external frozen marker is the admission barrier. Native configuration, jobs,
claims and transition history remain byte-identical; only appended schema state
and its newly qualified selection are admitted. No NFS or HTTP capability lives
here. Root opens SQLite only through independently verified private replicas.
"""

import hashlib
import time
from typing import TYPE_CHECKING, cast

from hfcache import database_admin as admin
from hfcache import read_database as database
from hfcache.authority_guard import read_barrier
from hfcache.authority_import import AuthorityImport
from hfcache.authority_models import SelectionIdentity, value_digest
from hfcache.authority_selection import AuthorityMarker, decode_marker, publish_marker
from hfcache.database_backup import (
    DatabaseBackups,
    _ImageIndex,
    inspect_native_replica,
    seal_replica_backup,
    verify_backup,
    verify_live_replica,
)
from hfcache.database_restore import assert_no_restore_holds
from hfcache.database_upgrade_models import UpgradeRootProposal, UpgradeServiceProposal
from hfcache.identity import new_run_id
from hfcache.job_bootstrap import bootstrap_digest

if TYPE_CHECKING:
    from argparse import Namespace
    from pathlib import Path

    from hfcache.authority_guard import AuthorityBarrier
    from hfcache.database_backup import NativeReplica, VerifiedBackup
    from hfcache.database_backup_models import BackupManifest, BackupTable
    from hfcache.read_database import ReadIndex

# These are the matched private operator primitives, never public request helpers.
# ruff: noqa: SLF001


def _checksums() -> tuple[str, ...]:
    return tuple(item.checksum for item in database.MIGRATIONS)


def _selection(before: SelectionIdentity, version: int | None = None) -> SelectionIdentity:
    return SelectionIdentity.model_validate_json(
        before.model_copy(
            update={"schema_version": len(database.MIGRATIONS) if version is None else version}
        ).model_dump_json()
    )


def _same_graph(
    before: BackupManifest, after: BackupManifest, *, version: int | None = None
) -> None:
    """Every old table survives exactly; migration history appends its suffix."""
    old_identity = before.identity.model_dump(exclude={"schema_version", "migration_checksums"})
    new_identity = after.identity.model_dump(exclude={"schema_version", "migration_checksums"})
    if (
        old_identity != new_identity
        or after.selection != _selection(cast("SelectionIdentity", before.selection), version)
        or after.execution_id != before.execution_id
        or after.claim_epoch != before.claim_epoch
        or after.generation != before.generation
    ):
        raise admin._held()
    _preserved_tables(before.tables, after.tables)


def _preserved_tables(before: tuple[BackupTable, ...], after: tuple[BackupTable, ...]) -> None:
    tables = {item.name: item for item in after}
    # On first migration, detect unexpected new authority even if every old row survives.
    old_names = {item.name for item in before}
    seeds: list[tuple[str, bytes]] = []
    if "capacity_clock" in tables and "capacity_clock" not in old_names:
        seeds.extend(
            (
                ("capacity_clock", b"[1,0,0]"),
                ("job_capacity_allocations", b""),
                ("job_capacity_controls", b""),
                ("job_capacity_retirements", b""),
                ("job_capacity_pins", b""),
                ("job_capacity_prepared", b""),
                ("job_capacity_leaves", b""),
                ("job_capacity_limits", b""),
                ("job_capacity_waits", b""),
                ("job_fair_visits", b""),
                ("job_fair_cursors", b""),
            )
        )
    if "archive_execution_mode" in tables and all(
        item.name != "archive_execution_mode" for item in before
    ):
        seeds.extend(
            (
                ("archive_execution_mode", b'[1,"global",null,null]'),
                ("archive_handover_hold", b"[1,0,null]"),
                ("job_scoped_grants", b""),
            )
        )
    for name, row in seeds:
        item = tables.get(name)
        digest = hashlib.sha256(len(row).to_bytes(8, "big") + row if row else b"").hexdigest()
        if item is None or item.row_count != int(bool(row)) or item.sha256 != digest:
            raise admin._held()
    if any(item.name != "read_index_schema" and tables.get(item.name) != item for item in before):
        raise admin._held()


def _inspect_identity(replica: NativeReplica, settings: admin._Settings) -> SelectionIdentity:
    image = _ImageIndex(replica.image, time.monotonic() + 900)
    authority = AuthorityImport(cast("ReadIndex", image), settings.bootstrap)
    identity = authority.identity(supported_prefix=True)
    if identity is None or authority.status(supported_prefix=True).phase != "selected":
        raise admin._held()
    assert_no_restore_holds(cast("ReadIndex", image), generation_id=identity.generation)
    return identity


def _read_root(
    path: Path, settings: admin._Settings, *, version: int | None = None
) -> tuple[UpgradeRootProposal, str]:
    raw = admin._read(path, owner=settings.root_uid)
    root = UpgradeRootProposal.decode(raw)
    owner, gid = settings.service_owner()
    if (
        root.server_config_digest != settings.server_digest
        or root.bootstrap_digest != bootstrap_digest(settings.bootstrap)
        or root.database_directory != str(settings.server.read_index.directory)
        or (root.database_owner_uid, root.database_owner_gid) != (owner, gid)
        or root.target_checksums != _checksums()[:version]
        or path != admin._root_path(settings, root.transition_id)
    ):
        raise admin._held()
    return root, hashlib.sha256(raw).hexdigest()


def _frozen(root: UpgradeRootProposal) -> AuthorityMarker:
    return AuthorityMarker(
        schema_version=1,
        phase="frozen",
        transition_id=root.transition_id,
        selection=root.initial_selection,
        restore_id=None,
        execution_id=root.preimage_manifest.execution_id,
    )


def _require_frozen(root: UpgradeRootProposal, settings: admin._Settings) -> AuthorityBarrier:
    witness = read_barrier(settings.context.selection_file)
    if witness is None or decode_marker(witness) != _frozen(root):
        raise admin._held()
    return witness


def freeze(args: Namespace, settings: admin._Settings) -> dict:
    """Root retains the exact preimage, then closes admission before service SQL."""
    settings.role(root=True)
    original, original_digest = admin._historical_cutover(
        settings, admin._path(args.cutover_proposal)
    )
    owner, gid = settings.service_owner()
    directory = settings.server.read_index.directory
    if directory is None:
        raise admin._held()
    witness = read_barrier(settings.context.selection_file)
    if witness is None:
        raise admin._held()
    marker = decode_marker(witness)
    if (
        marker.phase != "selected"
        or marker.selection is None
        or marker.selection.schema_version >= len(database.MIGRATIONS)
    ):
        raise admin._held()
    outputs = {
        "preimage": settings.output(args.preimage),
        "final_backup": settings.output(args.final_backup, owner_uid=owner),
        "service_proposal": settings.output(args.service_proposal, owner_uid=owner),
        "workspace": settings.output(args.workspace),
    }
    paths = list(outputs.values())
    if any(
        a.is_relative_to(b) or b.is_relative_to(a) for n, a in enumerate(paths) for b in paths[:n]
    ):
        raise admin._held()
    binding = value_digest(
        {
            "operation": "upgrade_freeze",
            "transition_id": args.transition_id,
            "selection": marker.selection.model_dump(mode="json"),
            "outputs": {name: str(path) for name, path in outputs.items()},
        }
    )
    if args.dry_run:
        return {"intent_digest": binding, "authority_granted": False}
    with settings.hold("freeze", binding, sources=original.source_plan) as live:
        if read_barrier(settings.context.selection_file) != witness:
            raise admin._held()
        replica = inspect_native_replica(
            directory,
            bootstrap=settings.bootstrap,
            guard=live,
            workspace=outputs["workspace"],
            owner_uid=owner,
        )
        if _inspect_identity(replica, settings) != marker.selection or (
            marker.execution_id is not None and marker.execution_id != replica.metadata.execution_id
        ):
            raise admin._held()
        preimage = seal_replica_backup(
            replica,
            outputs["preimage"],
            selection=marker.selection,
            bootstrap=settings.bootstrap,
            guard=live,
        )
        root = UpgradeRootProposal(
            schema_version=1,
            transition_id=args.transition_id,
            server_config_digest=settings.server_digest,
            bootstrap_digest=bootstrap_digest(settings.bootstrap),
            database_directory=str(settings.server.read_index.directory),
            database_owner_uid=owner,
            database_owner_gid=gid,
            cutover_proposal=str(args.cutover_proposal),
            cutover_proposal_digest=original_digest,
            predecessor_publication_id=marker.transition_id,
            initial_selection=marker.selection,
            preimage_bundle=str(preimage.bundle),
            preimage_manifest=preimage.manifest,
            preimage_manifest_digest=preimage.manifest_digest,
            target_checksums=_checksums(),
            final_backup=str(outputs["final_backup"]),
            service_proposal=str(outputs["service_proposal"]),
            qualification_profile_digest=live.profile_digest,
            root_guard_digest=live.digest,
        )
        proposal = admin._root_path(settings, root.transition_id)
        admin._new_file(proposal, admin._encoded(root), mode=0o640, gid=gid)
        if settings.checkpoint is not None:
            settings.checkpoint("upgrade_root_proposal_complete")
        published = publish_marker(
            settings.context.selection_file,
            _frozen(root),
            guard=live,
            expected=witness,
            context=settings.context,
            mode=0o640,
            gid=gid,
        )
        return {
            "phase": "frozen",
            "root_proposal": str(proposal),
            "root_proposal_digest": hashlib.sha256(admin._encoded(root)).hexdigest(),
            "preimage_manifest_digest": preimage.manifest_digest,
            "marker_digest": published.digest,
        }


def repair_freeze(args: Namespace, settings: admin._Settings) -> dict:
    """Finish only the exact retained root intent after fresh old-image proof."""
    settings.role(root=True)
    root, digest = _read_root(admin._path(args.root_proposal), settings)
    original, original_digest = admin._historical_cutover(
        settings, admin._path(root.cutover_proposal)
    )
    if original_digest != root.cutover_proposal_digest:
        raise admin._held()
    binding = value_digest({"operation": "upgrade_repair_freeze", "root_proposal_digest": digest})
    with settings.hold("repair_bootstrap", binding, sources=original.source_plan) as live:
        if live.profile_digest != root.qualification_profile_digest:
            raise admin._held()
        preimage = verify_backup(
            admin._path(root.preimage_bundle),
            expected=root.initial_selection,
            bootstrap=settings.bootstrap,
        )
        if (
            preimage.manifest != root.preimage_manifest
            or preimage.manifest_digest != root.preimage_manifest_digest
        ):
            raise admin._held()
        witness = read_barrier(settings.context.selection_file)
        if witness is None:
            raise admin._held()
        previous = decode_marker(witness)
        if previous != _frozen(root) and (
            previous.phase != "selected"
            or previous.selection != root.initial_selection
            or (
                root.predecessor_publication_id is not None
                and previous.transition_id != root.predecessor_publication_id
            )
            or (
                previous.execution_id is not None
                and previous.execution_id != preimage.manifest.execution_id
            )
        ):
            raise admin._held()
        checked = verify_live_replica(
            admin._path(root.database_directory),
            preimage,
            bootstrap=settings.bootstrap,
            guard=live,
            workspace=settings.output(args.workspace),
            owner_uid=root.database_owner_uid,
        )
        published = publish_marker(
            settings.context.selection_file,
            _frozen(root),
            guard=live,
            expected=witness,
            context=settings.context,
            mode=0o640,
            gid=root.database_owner_gid,
        )
        return {
            "phase": "frozen",
            "marker_digest": published.digest,
            "replica_digest": checked.digest,
        }


def prepare(args: Namespace, settings: admin._Settings) -> dict:  # noqa: PLR0912 - preserve ordered migration and sealed-image retry branches
    """Only the qualified service owner may perform the checksummed forward step."""
    settings.role(root=False)
    root, digest = _read_root(admin._path(args.root_proposal), settings)
    _require_frozen(root, settings)
    binding = value_digest({"operation": "upgrade_prepare", "root_proposal_digest": digest})
    if args.dry_run:
        return {"intent_digest": binding, "authority_granted": False}
    with settings.hold("upgrade_prepare", binding) as live:
        if live.profile_digest != root.qualification_profile_digest:
            raise admin._held()
        witness = _require_frozen(root, settings)
        final = admin._path(root.final_backup)
        if final.exists():
            verified = verify_backup(
                final, expected=_selection(root.initial_selection), bootstrap=settings.bootstrap
            )
        else:
            replica = inspect_native_replica(
                admin._path(root.database_directory),
                bootstrap=settings.bootstrap,
                guard=live,
                workspace=settings.output(args.workspace),
            )
            version = replica.metadata.identity.schema_version
            if not root.initial_selection.schema_version <= version <= len(database.MIGRATIONS):
                raise admin._held()
            expected_prefix = root.initial_selection.model_copy(
                update={"schema_version": version}
            ).revalidated()
            if (
                _inspect_identity(replica, settings) != expected_prefix
                or replica.metadata.identity.model_dump(
                    exclude={"schema_version", "migration_checksums"}
                )
                != root.preimage_manifest.identity.model_dump(
                    exclude={"schema_version", "migration_checksums"}
                )
                or replica.metadata.execution_id != root.preimage_manifest.execution_id
                or replica.metadata.claim_epoch != root.preimage_manifest.claim_epoch
                or replica.metadata.generation != root.preimage_manifest.generation
            ):
                raise admin._held()
            _preserved_tables(root.preimage_manifest.tables, replica.metadata.tables)
            if (
                version == root.initial_selection.schema_version
                and replica.metadata.logical_digest != root.preimage_manifest.logical_digest
            ):
                raise admin._held()
            if settings.checkpoint is not None:
                settings.checkpoint("upgrade_preimage_verified")
            with admin._open_index(settings, live=live, migrate=True) as index:
                if read_barrier(settings.context.selection_file) != witness:
                    raise admin._held()
                authority = AuthorityImport(index, settings.bootstrap)
                authority.validate_selection(
                    _selection(root.initial_selection), require_paused=False
                )
                if settings.checkpoint is not None:
                    settings.checkpoint("upgrade_schema_migrated")
                DatabaseBackups(
                    index,
                    bootstrap_digest=root.bootstrap_digest,
                    selection=_selection(root.initial_selection),
                    bootstrap=settings.bootstrap,
                ).create(final, guard=live)
            verified = verify_backup(
                final, expected=_selection(root.initial_selection), bootstrap=settings.bootstrap
            )
        _same_graph(root.preimage_manifest, verified.manifest)
        if settings.checkpoint is not None:
            settings.checkpoint("upgrade_image_complete")
        # A second independent inspection follows closing the actual SQL owner.
        verify_live_replica(
            admin._path(root.database_directory),
            verified,
            bootstrap=settings.bootstrap,
            guard=live,
            workspace=settings.output(args.verify_workspace),
        )
        _require_frozen(root, settings)
        target = admin._path(root.service_proposal)
        maintenance_digest = verified.manifest.maintenance_digest
        if maintenance_digest is None:
            raise admin._held()
        if target.exists():
            prepared = UpgradeServiceProposal.decode(admin._read(target))
        else:
            prepared = UpgradeServiceProposal(
                schema_version=1,
                root_proposal=str(args.root_proposal),
                root_proposal_digest=digest,
                transition_id=root.transition_id,
                publication_id=new_run_id(),
                selection=_selection(root.initial_selection),
                final_backup=root.final_backup,
                final_manifest_digest=verified.manifest_digest,
                service_guard_digest=maintenance_digest,
            )
            admin._new_file(settings.output(target), admin._encoded(prepared))
        _check_service(prepared, root, digest, verified, root_path=admin._path(args.root_proposal))
        return {
            "phase": "prepared",
            "service_proposal": str(target),
            "selection": prepared.selection.model_dump(mode="json"),
            "final_manifest_digest": verified.manifest_digest,
        }


def _check_service(
    prepared: UpgradeServiceProposal,
    root: UpgradeRootProposal,
    digest: str,
    verified: VerifiedBackup,
    *,
    root_path: Path,
) -> None:
    if (
        prepared.root_proposal_digest != digest
        or prepared.root_proposal != str(root_path)
        or prepared.transition_id != root.transition_id
        or prepared.publication_id == root.transition_id
        or prepared.selection != _selection(root.initial_selection, len(root.target_checksums))
        or prepared.final_backup != root.final_backup
        or prepared.final_manifest_digest != verified.manifest_digest
        or prepared.service_guard_digest != verified.manifest.maintenance_digest
    ):
        raise admin._held()


def publish(args: Namespace, settings: admin._Settings) -> dict:
    """Fresh root fencing and whole-image comparison precede new selection."""
    settings.role(root=True)
    root, digest = _read_root(admin._path(args.root_proposal), settings)
    original, original_digest = admin._historical_cutover(
        settings, admin._path(root.cutover_proposal)
    )
    if (
        original_digest != root.cutover_proposal_digest
        or str(args.proposal) != root.service_proposal
    ):
        raise admin._held()
    prepared = UpgradeServiceProposal.decode(
        admin._read(admin._path(args.proposal), owner=root.database_owner_uid)
    )
    binding = value_digest(
        {
            "operation": "upgrade_publish",
            "root_proposal_digest": digest,
            "service_proposal": prepared.model_dump(mode="json"),
        }
    )
    if args.dry_run:
        return {"intent_digest": binding, "authority_granted": False}
    with settings.hold("publish", binding, sources=original.source_plan) as live:
        if live.profile_digest != root.qualification_profile_digest:
            raise admin._held()
        preimage = verify_backup(
            admin._path(root.preimage_bundle),
            expected=root.initial_selection,
            bootstrap=settings.bootstrap,
        )
        if (
            preimage.manifest != root.preimage_manifest
            or preimage.manifest_digest != root.preimage_manifest_digest
        ):
            raise admin._held()
        final = verify_backup(
            admin._path(root.final_backup),
            expected=prepared.selection,
            bootstrap=settings.bootstrap,
            owner_uid=root.database_owner_uid,
        )
        _check_service(prepared, root, digest, final, root_path=admin._path(args.root_proposal))
        _same_graph(preimage.manifest, final.manifest)
        marker = AuthorityMarker(
            schema_version=1,
            phase="selected",
            transition_id=prepared.publication_id,
            selection=prepared.selection,
            restore_id=None,
            execution_id=final.manifest.execution_id,
        )
        witness = read_barrier(settings.context.selection_file)
        if witness is None or decode_marker(witness) not in (_frozen(root), marker):
            raise admin._held()
        replica = verify_live_replica(
            admin._path(root.database_directory),
            final,
            bootstrap=settings.bootstrap,
            guard=live,
            workspace=settings.output(args.workspace),
            owner_uid=root.database_owner_uid,
        )
        published = publish_marker(
            settings.context.selection_file,
            marker,
            guard=live,
            expected=witness,
            context=settings.context,
            mode=0o640,
            gid=root.database_owner_gid,
        )
        return {
            "phase": "selected",
            "selection": prepared.selection.model_dump(mode="json"),
            "marker_digest": published.digest,
            "replica_digest": replica.digest,
            "preimage": root.preimage_bundle,
        }
