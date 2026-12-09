"""Keep the published stock SQLite authority cold across a release selector change."""

import argparse
import ctypes
import fcntl
import hashlib
import os
import re
import stat
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from hfcache.authority_guard import AuthorityBarrier, attest_stock_marker, read_barrier
from hfcache.authority_models import ImportDelegation, value_digest
from hfcache.authority_selection import AuthorityMarker, decode_marker
from hfcache.database_admin import (
    _DIRECTORY_MODE,
    _ROOT_MODE,
    RootProposal,
    ServiceProposal,
    SourceBackupManifest,
    _facts,
    _held,
    _image_authority,
    _load,
    _protected_parent,
    _read,
    _root_proposal,
    _Settings,
    _verify_raw,
)
from hfcache.database_backup import (
    VerifiedBackup,
    _require_owner_flock,
    inspect_native_replica,
    seal_replica_backup,
    verify_backup,
    verify_live_replica,
)
from hfcache.database_restore import assert_no_restore_holds
from hfcache.database_upgrade import _check_service, _read_root, _same_graph
from hfcache.database_upgrade_models import UpgradeRootProposal, UpgradeServiceProposal
from hfcache.job_attempt_schema import _ACTIVE
from hfcache.read_database import MIGRATIONS
from hfcache.storage_provider_bootstrap import (
    _STOCK_BOOTSTRAP,
    ProtectedProviderBootstrap,
    _local,
)
from hfcache.storage_sql import (
    CAPACITY_SCHEMA_VERSION,
    INITIALIZATION_ABSENCE_VERSION,
    PUBLICATION_CAPACITY_VERSION,
    SCOPED_JOB_SCHEMA_VERSION,
    TARGET_JOB_SCHEMA_VERSION,
)

if TYPE_CHECKING:
    from hfcache.authority_fencing import TransitionGuard
    from hfcache.database_backup import _Metadata
    from hfcache.database_backup_models import BackupManifest, BackupTable

type ReleaseCheck = Callable[[], dict[str, object]]
_RENAME_NOREPLACE = 1


def _require(condition: bool) -> None:  # noqa: FBT001 - a required predicate
    if not condition:
        message = "Selected release proof differs from the published database authority"
        raise _held(message)


def _bound_proposals(
    settings: _Settings, root_path: Path, service_path: Path, *, cutover_schema: int
) -> tuple[RootProposal, str, ServiceProposal]:
    root, digest = _root_proposal(settings, root_path)
    _require(
        root.kind == "cutover"
        and root.service_proposal == str(service_path)
        and (root.database_owner_uid, root.database_owner_gid) == settings.service_owner()
    )
    service = ServiceProposal.decode(_read(service_path, owner=root.database_owner_uid))
    _require(
        service.kind == "cutover"
        and service.root_proposal == str(root_path)
        and service.root_proposal_digest == digest
        and service.root_transition_id == root.transition_id == service.selection.generation
        and service.database_directory == root.database_directory
        and service.database_owner_uid == root.database_owner_uid
        and service.backup_bundle == root.final_backup
        and service.selection.archive_id == settings.bootstrap.storage.archive_id
        and service.selection.schema_version == cutover_schema
    )
    return root, digest, service


def _original_images(
    settings: _Settings, root: RootProposal, service: ServiceProposal
) -> VerifiedBackup:
    if root.pre_backup is None or root.import_identity is None:
        raise _held()
    _verify_raw(root, settings)
    owner = root.database_owner_uid
    pre = verify_backup(Path(root.pre_backup), bootstrap=settings.bootstrap, owner_uid=owner)
    image = verify_backup(
        Path(service.backup_bundle),
        expected=service.selection,
        bootstrap=settings.bootstrap,
        owner_uid=owner,
    )
    manifest = image.manifest
    _require(
        pre.manifest.selection is None
        and pre.manifest.generation is None
        and pre.manifest.identity == manifest.identity
        and pre.manifest.schema_digest == manifest.schema_digest
        and image.manifest_digest == service.backup_manifest_digest
        and manifest.logical_digest == service.native_logical_digest
        and manifest.execution_id == service.execution_id
        and manifest.maintenance_digest == service.service_guard_digest
    )
    authority, index = _image_authority(image.bundle / manifest.image_name, settings)
    # This private backup reader also checks a historical, checksummed cutover.
    native = authority.status(supported_prefix=True)
    _require(
        native.selection == service.selection
        and native.phase == "selected"
        and native.transition_id == service.native_transition_id
        and native.sources_digest == root.sources_digest
    )
    with index.snapshot() as snapshot:
        _require(
            snapshot.query("SELECT mode FROM execution_control WHERE singleton=1")
            in ((), (("paused",),))
        )
        rows = snapshot.query(
            "SELECT generation,sources_digest,backup_digest,delegation_json FROM authority_runs"
        )
    _require(
        len(rows) == 1
        and rows[0][:3] == (root.transition_id, root.sources_digest, pre.manifest_digest)
        and isinstance(rows[0][3], str)
    )
    delegation = ImportDelegation.decode(str(rows[0][3]))
    _require(
        delegation.root_proposal_digest == service.root_proposal_digest
        and delegation.root_guard_digest == root.root_guard_digest
        and delegation.subject == root.import_identity.subject
        and delegation.source_reference == root.import_identity.source_reference
        and delegation.identity_projection_digest
        == value_digest(root.import_identity.model_dump(mode="json"))
    )
    return image


@contextmanager
def _sql_owner(directory: Path, uid: int, gid: int) -> Generator[int]:
    with ExitStack() as held:
        parent = _protected_parent(directory / ".owner.lock", uid)
        held.callback(os.close, parent)
        info = os.fstat(parent)
        _require((info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (uid, gid, 0o700))
        owner = os.open(
            ".owner.lock", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent
        )
        held.callback(os.close, owner)
        info = os.fstat(owner)
        _require(
            stat.S_ISREG(info.st_mode)
            and (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode), info.st_nlink)
            == (uid, gid, 0o600, 1)
            and os.path.samestat(info, os.stat(".owner.lock", dir_fd=parent, follow_symlinks=False))
        )
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield owner


def _selected_marker(
    settings: _Settings,
    root: RootProposal,
    expected: AuthorityMarker,
    digest: str,
    identity: tuple[int, int],
) -> AuthorityBarrier:
    witness = read_barrier(settings.context.selection_file)
    if witness is None:
        raise _held()
    _require(
        witness.digest == digest
        and witness.metadata[:2] == identity
        and witness.metadata[3:5] == (settings.root_uid, root.database_owner_gid)
        and stat.S_IMODE(witness.metadata[2]) == _ROOT_MODE
    )
    _require(decode_marker(witness) == expected)
    return witness


def _original_stock(
    settings: _Settings, witness: AuthorityBarrier, archive: tuple[int, int]
) -> Callable[[], None]:
    _require(
        settings.server.authority.rootless_stock_marker is True
        and settings.server.read_index.directory == Path("/var/lib/hfcache/read-index")
    )
    provider = ProtectedProviderBootstrap(_STOCK_BOOTSTRAP)
    stock = provider.settings
    _require(
        stock.profile == "rootless"
        and stock.archive_mode == "manual-writer"
        and stock.authority_marker == witness.path
        and stock.scope.original_root
        == str(settings.bootstrap.storage.archive_root)
        == "/srv/hfcache"
        and stock.archive_lock == Path("/run/hfcache/hfcache.lock")
        and archive == (stock.archive_lock_device, stock.archive_lock_inode)
        and (stock.service_uid, stock.service_gid) == settings.service_owner()
        and provider.admission_epoch() == witness.body
    )
    projection = attest_stock_marker(stock.service_gid)

    def check() -> None:
        provider.validate()
        _require(attest_stock_marker(stock.service_gid) == projection)

    return check


def _original_files(paths: tuple[Path, ...]) -> tuple[tuple[int, ...], ...]:
    return tuple(_facts(path.stat(follow_symlinks=False)) for path in paths)


def _private_output(settings: _Settings, path: Path, excluded: tuple[Path, ...]) -> Path:
    output = settings.output(path)
    _require(all(not output.is_relative_to(p) and not p.is_relative_to(output) for p in excluded))
    parent = output.parent.lstat()
    _require(parent.st_uid == settings.root_uid and stat.S_IMODE(parent.st_mode) == _DIRECTORY_MODE)
    if not settings.fixture:
        _local(output)
    return output


def _current_lineage(
    settings: _Settings,
    original: VerifiedBackup,
    image: Path,
    actual: _Metadata | BackupManifest,
    service: ServiceProposal,
) -> None:
    before = original.manifest
    selection = before.selection
    if selection is None:
        raise _held()
    _require(
        actual.identity == before.identity
        and actual.schema_digest == before.schema_digest
        and actual.generation == before.generation
        and actual.execution_id == before.execution_id
        and actual.claim_epoch >= before.claim_epoch
        and settings.server.authority.execution_mode == "paused"
    )

    # The original closed import evidence and its selected transition are immutable.
    def import_tables(tables: tuple[BackupTable, ...]) -> list[BackupTable]:
        return [table for table in tables if table.name.startswith("authority_")]

    _require(import_tables(actual.tables) == import_tables(before.tables))
    authority, index = _image_authority(image, settings)
    state = authority.status(supported_prefix=True)
    _require(
        state.phase == "selected"
        and state.selection == selection
        and state.transition_id == service.native_transition_id
    )
    assert_no_restore_holds(index, generation_id=selection.generation)
    with index.snapshot() as snapshot:
        controls = snapshot.query(
            "SELECT c.mode,c.current_incarnation_id,i.role,i.controller_id,e.controller_id "
            "FROM execution_control c JOIN execution_epochs e ON e.execution_id=c.execution_id "
            "LEFT JOIN execution_incarnations i ON i.incarnation_id=c.current_incarnation_id "
            "WHERE c.singleton=1 AND c.execution_id=?",
            (actual.execution_id,),
        )
        _require(not snapshot.query(f"SELECT 1 FROM job_attempts WHERE state IN {_ACTIVE} LIMIT 1"))  # noqa: S608 - closed native attempt state set
    _require(len(controls) == 1)
    mode, incarnation, role, controller, epoch_controller = controls[0]
    _require(
        epoch_controller == selection.controller_id
        and mode in {"paused", "draining"}
        and (
            (incarnation is None and mode == "paused")
            or (role == "controller" and controller == epoch_controller)
        )
    )


def _publish_backup(source: Path, target: Path, owner: int) -> None:
    parent = _protected_parent(target, owner)
    try:
        rename = ctypes.CDLL(None, use_errno=True).renameat2
        rename.argtypes = (
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        )
        rename.restype = ctypes.c_int
        if (
            rename(
                parent,
                os.fsencode(source.name),
                parent,
                os.fsencode(target.name),
                _RENAME_NOREPLACE,
            )
            != 0
        ):
            raise _held()
        os.fsync(parent)
    finally:
        os.close(parent)


def _current_image(  # noqa: PLR0913, PLR0917 - one closed reader and publication scope
    settings: _Settings,
    service: ServiceProposal,
    original: VerifiedBackup,
    directory: Path,
    workspace: Path,
    bundle: Path,
    logical: str,
    guard: TransitionGuard,
    owner: int,
    *,
    require_existing: bool,
) -> VerifiedBackup:
    selection = original.manifest.selection
    if selection is None:
        raise _held()
    workspace.mkdir(mode=_DIRECTORY_MODE)
    replica = inspect_native_replica(
        directory,
        bootstrap=settings.bootstrap,
        guard=guard,
        workspace=workspace / "capture",
        owner_uid=service.database_owner_uid,
        owner_lock_fd=owner,
    )
    _require(replica.metadata.logical_digest == logical)
    _current_lineage(settings, original, replica.image, replica.metadata, service)
    if not os.path.lexists(bundle):
        _require(not require_existing)
        pending = bundle.with_name(".selected-backup-" + uuid4().hex)
        sealed = seal_replica_backup(
            replica, pending, selection=selection, bootstrap=settings.bootstrap, guard=guard
        )
        with guard.commit_guard(guard.validate()):
            _publish_backup(pending, bundle, settings.root_uid)
    else:
        sealed = None
    current = verify_backup(
        bundle,
        expected=selection,
        bootstrap=settings.bootstrap,
        owner_uid=settings.root_uid,
    )
    _require(
        current.manifest.logical_digest == logical
        and (sealed is None or sealed.manifest_digest == current.manifest_digest)
    )
    if sealed is None:
        # Also complete a previous publication interrupted between rename and parent fsync.
        parent = _protected_parent(bundle, settings.root_uid)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    return current


@dataclass(frozen=True, slots=True)
class _PublishedUpgrade:
    root_path: Path
    root: UpgradeRootProposal
    prepared: UpgradeServiceProposal
    hashes: dict[str, str]

    @classmethod
    def read(cls, settings: _Settings, path: Path, *, version: int) -> _PublishedUpgrade:
        _require(path.parent == settings.context.selection_file.parent)
        if not settings.fixture:
            _local(path)
        root, digest = _read_root(path, settings, version=version)
        _require(
            (root.initial_selection.schema_version, version)
            in {
                (INITIALIZATION_ABSENCE_VERSION, TARGET_JOB_SCHEMA_VERSION),
                (INITIALIZATION_ABSENCE_VERSION, SCOPED_JOB_SCHEMA_VERSION),
                (TARGET_JOB_SCHEMA_VERSION, SCOPED_JOB_SCHEMA_VERSION),
                (INITIALIZATION_ABSENCE_VERSION, CAPACITY_SCHEMA_VERSION),
                (TARGET_JOB_SCHEMA_VERSION, CAPACITY_SCHEMA_VERSION),
                (SCOPED_JOB_SCHEMA_VERSION, CAPACITY_SCHEMA_VERSION),
                (INITIALIZATION_ABSENCE_VERSION, PUBLICATION_CAPACITY_VERSION),
                (TARGET_JOB_SCHEMA_VERSION, PUBLICATION_CAPACITY_VERSION),
                (SCOPED_JOB_SCHEMA_VERSION, PUBLICATION_CAPACITY_VERSION),
                (CAPACITY_SCHEMA_VERSION, PUBLICATION_CAPACITY_VERSION),
            }
        )
        if not settings.fixture:
            _local(Path(root.service_proposal))
        raw = _read(Path(root.service_proposal), owner=root.database_owner_uid)
        prepared = UpgradeServiceProposal.decode(raw)
        return cls(
            path,
            root,
            prepared,
            {
                "upgrade_root_sha256": digest,
                "upgrade_service_sha256": hashlib.sha256(raw).hexdigest(),
                "upgrade_preimage_sha256": root.preimage_manifest_digest,
                "upgrade_final_sha256": prepared.final_manifest_digest,
            },
        )

    def verify(
        self, settings: _Settings, original: VerifiedBackup, service: ServiceProposal
    ) -> VerifiedBackup:
        root = self.root
        _require(
            root.cutover_proposal == service.root_proposal
            and root.cutover_proposal_digest == service.root_proposal_digest
            and root.initial_selection == original.manifest.selection
        )
        pre = verify_backup(
            Path(root.preimage_bundle),
            expected=root.initial_selection,
            bootstrap=settings.bootstrap,
            owner_uid=settings.root_uid,
        )
        _require(
            pre.manifest == root.preimage_manifest
            and pre.manifest_digest == root.preimage_manifest_digest
        )
        _current_lineage(
            settings, original, pre.bundle / pre.manifest.image_name, pre.manifest, service
        )
        final = verify_backup(
            Path(root.final_backup),
            expected=self.prepared.selection,
            bootstrap=settings.bootstrap,
            owner_uid=root.database_owner_uid,
        )
        _check_service(
            self.prepared, root, self.hashes["upgrade_root_sha256"], final, root_path=self.root_path
        )
        _same_graph(pre.manifest, final.manifest, version=len(root.target_checksums))
        return final

    def paths(self) -> tuple[Path, ...]:
        return (
            self.root_path,
            Path(self.root.service_proposal),
            *(
                item
                for bundle in (Path(self.root.preimage_bundle), Path(self.root.final_backup))
                for item in (bundle, bundle / "manifest.json", bundle / "database.sqlite")
            ),
        )


@contextmanager
def _hold(  # noqa: PLR0913, PLR0915, PLR0917 - one retained deployment/SQL lock lifetime
    settings: _Settings,
    server_config: Path,
    root_path: Path,
    service_path: Path,
    workspace: Path,
    approval_sha256: str,
    marker_sha256: str,
    marker_identity: tuple[int, int],
    *,
    current_backup: Path | None = None,
    current_logical_sha256: str | None = None,
    require_current_backup: bool = False,
    schema_upgrade: tuple[Path, dict[str, str]] | None = None,
    prior_schema_upgrade: tuple[Path, dict[str, str]] | None = None,
    first_schema_upgrade: tuple[Path, dict[str, str]] | None = None,
) -> Generator[ReleaseCheck]:
    _require(
        (current_backup is None) == (current_logical_sha256 is None)
        and (not require_current_backup or current_backup is not None)
        and (
            current_logical_sha256 is None
            or re.fullmatch("[0-9a-f]{64}", current_logical_sha256) is not None
        )
    )
    _require(prior_schema_upgrade is None or schema_upgrade is not None)
    _require(first_schema_upgrade is None or prior_schema_upgrade is not None)
    verified: list[tuple[str, _PublishedUpgrade]] = []
    version = len(MIGRATIONS)
    for prefix, supplied in (
        ("", schema_upgrade),
        ("prior_", prior_schema_upgrade),
        ("first_", first_schema_upgrade),
    ):
        if supplied is None:
            break
        step = _PublishedUpgrade.read(settings, supplied[0], version=version)
        _require(step.hashes == supplied[1])
        if verified:
            _require(
                verified[-1][1].root.predecessor_publication_id == step.prepared.publication_id
            )
        verified.append((prefix, step))
        version = step.root.initial_selection.schema_version
    chain = tuple(step for _, step in reversed(verified))
    upgrade = chain[-1] if chain else None
    cutover_schema = chain[0].root.initial_selection.schema_version if chain else len(MIGRATIONS)
    root, root_digest, service = _bound_proposals(
        settings, root_path, service_path, cutover_schema=cutover_schema
    )
    if root.pre_backup is None or root.raw_sources_bundle is None:
        raise _held()
    directory = Path(root.database_directory)
    pre, selected, raw = (
        Path(root.pre_backup),
        Path(service.backup_bundle),
        Path(root.raw_sources_bundle),
    )
    outputs = (
        pre,
        selected,
        raw,
        root_path,
        service_path,
        server_config,
        settings.server.archive_config,
        *(path for step in chain for path in step.paths()),
    )
    workspace = _private_output(settings, workspace, outputs)
    if current_backup is not None:
        current_backup = _private_output(
            settings, current_backup, (*outputs, workspace, settings.context.selection_file)
        )
    if not settings.fixture:
        for path in (*outputs, directory):
            _local(path)
    for path in (pre, selected, raw):
        os.close(
            _protected_parent(
                path / "manifest.json",
                root.database_owner_uid if path != raw else settings.root_uid,
            )
        )
    with (
        settings.hold("selected_release", approval_sha256, sources=root.source_plan) as live,
        _sql_owner(directory, root.database_owner_uid, root.database_owner_gid) as owner,
    ):
        roles = live.request.interlocks
        _require(
            Counter(entry.role for entry in roles)
            == {
                "archive": 1,
                "startup": 1,
                "worker": 3,
                "configuration": 1,
                "scheduler": 1,
                "legacy": 1,
            }
        )
        locks = {entry.role: (entry.device, entry.inode) for entry in roles}
        marker = AuthorityMarker(
            schema_version=1,
            phase="selected",
            restore_id=None,
            execution_id=service.execution_id,
            transition_id=service.native_transition_id
            if upgrade is None
            else upgrade.prepared.publication_id,
            selection=service.selection if upgrade is None else upgrade.prepared.selection,
        )
        witness = _selected_marker(settings, root, marker, marker_sha256, marker_identity)
        stock = None if settings.fixture else _original_stock(settings, witness, locks["archive"])
        raw_manifest = raw / "manifest.json"
        members = SourceBackupManifest.decode(_read(raw_manifest, owner=settings.root_uid)).members
        files = (
            raw_manifest,
            *(raw / member.member for member in members),
            *outputs,
            directory,
            *(
                directory / name
                for name in (
                    ".owner.lock",
                    "read-index.sqlite",
                    "read-index.sqlite-wal",
                    "read-index.sqlite-shm",
                )
                if os.path.lexists(directory / name)
            ),
            *(
                path / name
                for path in (pre, selected)
                for name in ("database.sqlite", "manifest.json")
            ),
        )
        initial = _original_files(files)
        _require(
            _bound_proposals(settings, root_path, service_path, cutover_schema=cutover_schema)
            == (root, root_digest, service)
        )
        _require(
            hashlib.sha256(_read(server_config, owner=settings.root_uid)).hexdigest()
            == settings.server_digest
        )
        image = _original_images(settings, root, service)
        info = os.fstat(owner)
        sql = (info.st_dev, info.st_ino)
        _require(
            image.manifest.identity.owner_device == str(sql[0])
            and service.selection.lock_inode == str(sql[1])
        )
        comparison, replica_workspace = image, workspace
        for step in chain:
            _require(
                _PublishedUpgrade.read(
                    settings, step.root_path, version=len(step.root.target_checksums)
                )
                == step
            )
            comparison = step.verify(settings, comparison, service)
        backup_files: tuple[Path, ...] = ()
        backup_facts: tuple[tuple[int, ...], ...] = ()
        current_proof: dict[str, object] = {}
        if current_backup is not None and current_logical_sha256 is not None:
            comparison = _current_image(
                settings,
                service,
                comparison,
                directory,
                workspace,
                current_backup,
                current_logical_sha256,
                live,
                owner,
                require_existing=require_current_backup,
            )
            replica_workspace = workspace / "compare"
            backup_files = (
                current_backup,
                current_backup / "manifest.json",
                current_backup / "database.sqlite",
            )
            backup_facts = _original_files(backup_files)
            current_proof = {
                "current_backup": str(current_backup),
                "current_logical_sha256": comparison.manifest.logical_digest,
                "current_backup_manifest_sha256": comparison.manifest_digest,
                "current_backup_manifest_identity": list(backup_facts[1][:2]),
                "current_backup_image_identity": list(backup_facts[2][:2]),
            }
        verify_live_replica(
            directory,
            comparison,
            bootstrap=settings.bootstrap,
            guard=live,
            workspace=replica_workspace,
            owner_uid=root.database_owner_uid,
            backup_owner_uid=comparison.owner_uid,
            owner_lock_fd=owner,
        )

        def check() -> dict[str, object]:
            live.validate()
            witness.validate()
            if stock is not None:
                stock()
            _require(_original_files(files) == initial)
            _require(_original_files(backup_files) == backup_facts)
            _require(os.path.samestat(info, (directory / ".owner.lock").lstat()))
            _require_owner_flock(owner, info)
            return {
                "archive_id": service.selection.archive_id,
                "controller_id": service.selection.controller_id,
                "generation": service.selection.generation,
                "archive_lock": list(locks["archive"]),
                "startup_lock": list(locks["startup"]),
                "sql_lock": list(sql),
                "backup_manifest_sha256": image.manifest_digest,
                **current_proof,
                **{
                    prefix + key: value
                    for prefix, step in verified
                    for key, value in step.hashes.items()
                },
                **{
                    prefix + "upgrade_artifact_identities": [
                        list(facts[:2]) for facts in _original_files(step.paths())
                    ]
                    for prefix, step in verified
                },
            }

        check()
        yield check


@contextmanager
def hold_selected_release(  # noqa: PLR0913 - independently bound installer approval inputs
    server_config: Path,
    root_proposal: Path,
    service_proposal: Path,
    workspace: Path,
    *,
    approval_sha256: str,
    marker_sha256: str,
    marker_identity: tuple[int, int],
    current_backup: Path | None = None,
    current_logical_sha256: str | None = None,
    require_current_backup: bool = False,
    schema_upgrade: tuple[Path, dict[str, str]] | None = None,
    prior_schema_upgrade: tuple[Path, dict[str, str]] | None = None,
    first_schema_upgrade: tuple[Path, dict[str, str]] | None = None,
) -> Generator[ReleaseCheck]:
    """Called by the independently installed maintenance runtime, after external drain.

    The installer holds its release-update serialization and keeps activation fenced.
    This scope acquires the original eight product interlocks and the SQL owner's
    flock. Its callable must be checked around selector publication while still held.
    """
    _require(
        re.fullmatch("[0-9a-f]{64}", approval_sha256) is not None
        and re.fullmatch("[0-9a-f]{64}", marker_sha256) is not None
        and type(marker_identity) is tuple
        and all(type(value) is int and value > 0 for value in marker_identity)
    )
    settings = _load(argparse.Namespace(server_config=server_config), None, None)
    settings.role(root=True)
    with _hold(
        settings,
        server_config,
        root_proposal,
        service_proposal,
        workspace,
        approval_sha256,
        marker_sha256,
        marker_identity,
        current_backup=current_backup,
        current_logical_sha256=current_logical_sha256,
        require_current_backup=require_current_backup,
        schema_upgrade=schema_upgrade,
        prior_schema_upgrade=prior_schema_upgrade,
        first_schema_upgrade=first_schema_upgrade,
    ) as verify:
        yield verify
