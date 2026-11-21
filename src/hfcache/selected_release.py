"""Keep the published stock SQLite authority cold across a release selector change."""

import argparse
import fcntl
import hashlib
import os
import re
import stat
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from hfcache.authority_guard import AuthorityBarrier, attest_stock_marker, read_barrier
from hfcache.authority_models import ImportDelegation, value_digest
from hfcache.authority_selection import decode_marker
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
    verify_backup,
    verify_live_replica,
)
from hfcache.read_database import MIGRATIONS
from hfcache.storage_provider_bootstrap import (
    _STOCK_BOOTSTRAP,
    ProtectedProviderBootstrap,
    _local,
)

type ReleaseCheck = Callable[[], dict[str, object]]


def _require(condition: bool) -> None:  # noqa: FBT001 - a required predicate
    if not condition:
        message = "Selected release proof differs from the published database authority"
        raise _held(message)


def _bound_proposals(
    settings: _Settings, root_path: Path, service_path: Path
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
        and service.selection.schema_version == len(MIGRATIONS)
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
    authority.validate_selection(service.selection, require_paused=True)
    native = authority.status()
    _require(
        native.phase == "selected"
        and native.transition_id == service.native_transition_id
        and native.sources_digest == root.sources_digest
    )
    with index.snapshot() as snapshot:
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


def _original_marker(
    settings: _Settings,
    root: RootProposal,
    service: ServiceProposal,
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
    marker = decode_marker(witness)
    _require(
        marker.phase == "selected"
        and marker.selection == service.selection
        and marker.transition_id == service.native_transition_id
        and marker.restore_id is None
        and marker.execution_id == service.execution_id
    )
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


@contextmanager
def _hold(  # noqa: PLR0913, PLR0917 - one retained deployment/SQL lock lifetime
    settings: _Settings,
    server_config: Path,
    root_path: Path,
    service_path: Path,
    workspace: Path,
    approval_sha256: str,
    marker_sha256: str,
    marker_identity: tuple[int, int],
) -> Generator[ReleaseCheck]:
    root, root_digest, service = _bound_proposals(settings, root_path, service_path)
    if root.pre_backup is None or root.raw_sources_bundle is None:
        raise _held()
    directory = Path(root.database_directory)
    pre, selected, raw = (
        Path(root.pre_backup),
        Path(service.backup_bundle),
        Path(root.raw_sources_bundle),
    )
    workspace = settings.output(workspace)
    outputs = (
        pre,
        selected,
        raw,
        root_path,
        service_path,
        server_config,
        settings.server.archive_config,
    )
    for path in outputs:
        _require(not workspace.is_relative_to(path) and not path.is_relative_to(workspace))
    parent = workspace.parent.lstat()
    _require(parent.st_uid == settings.root_uid and stat.S_IMODE(parent.st_mode) == _DIRECTORY_MODE)
    if not settings.fixture:
        for path in (*outputs, directory, workspace):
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
        witness = _original_marker(settings, root, service, marker_sha256, marker_identity)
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
            _bound_proposals(settings, root_path, service_path) == (root, root_digest, service)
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
        verify_live_replica(
            directory,
            image,
            bootstrap=settings.bootstrap,
            guard=live,
            workspace=workspace,
            owner_uid=root.database_owner_uid,
            owner_lock_fd=owner,
        )

        def check() -> dict[str, object]:
            live.validate()
            witness.validate()
            if stock is not None:
                stock()
            _require(_original_files(files) == initial)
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
    ) as verify:
        yield verify
