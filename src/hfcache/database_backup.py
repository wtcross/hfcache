"""Protected native SQLite images and complete owned-state verification (INV-025)."""

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

from hfcache.authority_fencing import TransitionGuard, canonical_digest, unavailable
from hfcache.database_backup_models import (
    MAX_BACKUP_BYTES,
    MAX_BACKUP_ROWS,
    MAX_BACKUP_TABLES,
    BackupManifest,
    BackupTable,
    DatabaseIdentity,
)
from hfcache.identity import new_run_id
from hfcache.job_bootstrap import bootstrap_digest as fingerprint_bootstrap
from hfcache.job_capacity_schema import capacity_schema_current
from hfcache.job_models import JobEvent
from hfcache.read_database import APPLICATION_ID, MIGRATIONS, ReadIndex, ReadSnapshot
from hfcache.scoped_job_schema import scoped_job_history_current
from hfcache.server_config import ReadIndexConfig
from hfcache.storage_provider_bootstrap import MAX_FDINFO_BYTES, _require_flock
from hfcache.storage_provider_initialization_absence_schema import provider_evidence_schema_current
from hfcache.storage_sql import (
    SCOPED_JOB_SCHEMA_VERSION,
    STORAGE_PROVIDER_VERSION,
)
from hfcache.target_job_schema import target_job_schema_current

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from hfcache.authority_models import SelectionIdentity
    from hfcache.config import ApplicationConfig

_IMAGE = "database.sqlite"
_MANIFEST = "manifest.json"
_MAX_MANIFEST_BYTES = 1024 * 1024
_VERIFY_SECONDS = 900
_MAX_LOGICAL_BYTES = 16 * 1024 * 1024 * 1024
_MAX_ROW_BYTES = 128 * 1024 * 1024
_OWNER_LINEAGE_VERSION = 12
_STORAGE_AUTHORITY_VERSION = 13
_JOB_STORAGE_VERSION = 14
_PRIVATE_MODE = 0o600
_DIRECTORY_MODE = 0o700
_MAX_UID = 4294967294


def _document(raw: bytes) -> dict:
    def pairs(values: list[tuple[str, object]]) -> dict:
        result = {}
        for name, value in values:
            if name in result:
                raise unavailable()
            result[name] = value
        return result

    value = json.loads(raw, object_pairs_hook=pairs)
    if type(value) is not dict:
        raise unavailable()
    return value


def _private(
    path: Path, *, directory: bool = False, owner_uid: int | None = None
) -> os.stat_result:
    expected_uid = os.geteuid() if owner_uid is None else owner_uid
    if (
        type(expected_uid) is not int
        or not 0 <= expected_uid <= _MAX_UID
        or (expected_uid != os.geteuid() and os.geteuid() != 0)
    ):
        raise unavailable()
    info = path.stat(follow_symlinks=False)
    if (
        not path.is_absolute()
        or ".." in path.parts
        or info.st_uid != expected_uid
        or stat.S_IMODE(info.st_mode) != (_DIRECTORY_MODE if directory else _PRIVATE_MODE)
        or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
        or (not directory and info.st_nlink != 1)
    ):
        raise unavailable()
    return info


def _bytes(path: Path, maximum: int, *, owner_uid: int | None = None) -> bytes:
    before = _private(path, owner_uid=owner_uid)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            raw = stream.read(maximum + 1)
        after, linked = os.fstat(descriptor), _private(path, owner_uid=owner_uid)
        keys = ("st_dev", "st_ino", "st_size", "st_mtime_ns")
        if len(raw) > maximum or any(
            getattr(before, key) != getattr(info, key) for info in (after, linked) for key in keys
        ):
            raise unavailable()
        return raw
    finally:
        os.close(descriptor)


def _image_hash(path: Path, *, owner_uid: int | None = None) -> str:
    before = _private(path, owner_uid=owner_uid)
    if not 0 < before.st_size <= MAX_BACKUP_BYTES:
        raise unavailable()
    digest = hashlib.sha256()
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        after, linked = os.fstat(descriptor), _private(path, owner_uid=owner_uid)
        if any(
            getattr(before, key) != getattr(info, key)
            for info in (after, linked)
            for key in ("st_dev", "st_ino", "st_size", "st_mtime_ns")
        ):
            raise unavailable()
        return digest.hexdigest()
    finally:
        os.close(descriptor)


def _reader(path: Path, deadline: float) -> sqlite3.Connection:
    connection = sqlite3.connect(
        path.as_uri() + "?mode=ro&immutable=1", uri=True, isolation_level=None
    )
    connection.execute("PRAGMA trusted_schema=OFF")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA query_only=ON")
    connection.execute("PRAGMA temp_store=MEMORY")
    connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
    return connection


def _cell(value: object) -> object:
    return {"blob_hex": value.hex()} if isinstance(value, bytes) else value


@dataclass(frozen=True, slots=True)
class _Metadata:
    identity: DatabaseIdentity
    generation: str | None
    execution_id: str | None
    claim_epoch: int
    schema_digest: str
    logical_digest: str
    tables: tuple[BackupTable, ...]


def _metadata(  # noqa: PLR0912, PLR0915 - bounded native lineage and every owned table
    path: Path, bootstrap_digest: str, *, deadline: float
) -> _Metadata:
    with closing(_reader(path, deadline)) as connection:
        if (
            connection.execute("PRAGMA application_id").fetchone() != (APPLICATION_ID,)
            or connection.execute("PRAGMA integrity_check").fetchmany(2) != [("ok",)]
            or connection.execute("PRAGMA foreign_key_check").fetchone() is not None
        ):
            raise unavailable()
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if (
            type(version) is not int
            or not 1 <= version <= len(MIGRATIONS)
            or not provider_evidence_schema_current(connection, version)
            or not target_job_schema_current(connection, version)
            or not capacity_schema_current(connection, version)
        ):
            raise unavailable()
        if version >= SCOPED_JOB_SCHEMA_VERSION and not scoped_job_history_current(connection):
            raise unavailable()
        checksums = connection.execute(
            "SELECT version,checksum FROM read_index_schema ORDER BY version"
        ).fetchall()
        if checksums != [(i, m.checksum) for i, m in enumerate(MIGRATIONS[:version], 1)]:
            raise unavailable()
        controller = connection.execute(
            "SELECT archive_id,controller_id,lock_inode FROM controller WHERE singleton=1"
        ).fetchall()
        if len(controller) != 1:
            raise unavailable()
        lineage = (
            connection.execute(
                "SELECT owner_device,owner_inode FROM database_owner_lineage WHERE singleton=1"
            ).fetchall()
            if version >= _OWNER_LINEAGE_VERSION
            else []
        )
        if version >= _OWNER_LINEAGE_VERSION and (
            len(lineage) != 1 or lineage[0][1] != controller[0][2]
        ):
            raise unavailable()
        identity = DatabaseIdentity(
            archive_id=controller[0][0],
            controller_id=controller[0][1],
            lock_inode=controller[0][2],
            owner_device=lineage[0][0] if lineage else None,
            bootstrap_digest=bootstrap_digest,
            schema_version=version,
            migration_checksums=tuple(row[1] for row in checksums),
        )
        schema = connection.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name"
        ).fetchall()
        names = [row[1] for row in schema if row[0] == "table"]
        if not 1 <= len(names) <= MAX_BACKUP_TABLES:
            raise unavailable()
        tables, charged, rows_charged = [], 0, 0
        for name in sorted(names):
            quoted = '"' + name.replace('"', '""') + '"'
            columns = connection.execute(f"PRAGMA table_info({quoted})").fetchall()
            if not columns:
                raise unavailable()
            primary = sorted((column[5], i + 1) for i, column in enumerate(columns) if column[5])
            # Accepted native schemas have primary indexes; streaming that order
            # avoids a whole-table memory sort of preserved large legacy bodies.
            order = ",".join(str(i) for _, i in primary) if primary else "rowid"
            cursor = connection.execute(f"SELECT * FROM {quoted} ORDER BY {order}")  # noqa: S608 - escaped native identifier and numeric primary indices
            digest, count = hashlib.sha256(), 0
            for row in cursor:
                raw = json.dumps(
                    [_cell(value) for value in row], separators=(",", ":"), ensure_ascii=True
                ).encode()
                charged += len(raw)
                rows_charged += 1
                count += 1
                if (
                    len(raw) > _MAX_ROW_BYTES
                    or charged > _MAX_LOGICAL_BYTES
                    or rows_charged > MAX_BACKUP_ROWS
                    or time.monotonic() >= deadline
                ):
                    raise unavailable()
                digest.update(len(raw).to_bytes(8, "big"))
                digest.update(raw)
            tables.append(BackupTable(name=name, row_count=count, sha256=digest.hexdigest()))
        generation = None
        if "configuration_owner" in names:
            owners = connection.execute(
                "SELECT bootstrap_digest FROM configuration_owner"
            ).fetchall()
            if owners not in ([], [(bootstrap_digest,)]):
                raise unavailable()
        if "authority_state" in names:
            authority = connection.execute(
                "SELECT generation FROM authority_state WHERE singleton=1"
            ).fetchall()
            if len(authority) > 1:
                raise unavailable()
            generation = authority[0][0] if authority else None
        execution = (
            connection.execute(
                "SELECT execution_id,claim_epoch FROM execution_control WHERE singleton=1"
            ).fetchall()
            if "execution_control" in names
            else []
        )
        if len(execution) > 1:
            raise unavailable()
        return _Metadata(
            identity,
            generation,
            execution[0][0] if execution else None,
            execution[0][1] if execution else 0,
            canonical_digest(schema),
            canonical_digest([table.model_dump(mode="json") for table in tables]),
            tuple(tables),
        )


class _ImageIndex:
    """Actual read-only SQLite capability for the existing owned-proof validators."""

    def __init__(self, path: Path, deadline: float) -> None:
        self.path, self.deadline = path, deadline
        with closing(_reader(path, deadline)) as connection:
            self.runtime = {
                "schema_version": connection.execute("PRAGMA user_version").fetchone()[0],
                "controller_id": connection.execute(
                    "SELECT controller_id FROM controller"
                ).fetchone()[0],
            }
        self.config = ReadIndexConfig.model_validate(
            {
                "profile": "indexed",
                "directory": str(path.parent),
                "query_timeout_ms": 10000,
                "max_result_bytes": 64 * 1024 * 1024,
            }
        )

    @contextmanager
    def snapshot(self) -> Generator[ReadSnapshot]:
        with closing(_reader(self.path, self.deadline)) as connection:
            connection.execute("BEGIN")
            view = ReadSnapshot(connection, self.config, deadline=self.deadline)
            try:
                yield view
            finally:
                view._expire()  # noqa: SLF001 - this private owner expires its actual read capability


def _structural_usage_sql(
    *,
    storage_owned: bool,
    provider_owned: bool,
    absences: bool = False,
    scoped: bool = False,
    capacity: bool = False,
) -> str:
    """ADR-176: bound qualified authority without imposing new limits on old history."""
    from hfcache.job_state import job_usage_sql  # noqa: PLC0415 - one operational accounting base

    usage = job_usage_sql(
        storage_owned=storage_owned, provider_owned=False, scoped=scoped, capacity=capacity
    )
    if provider_owned:
        from hfcache.storage_provider_schema import (  # noqa: PLC0415 - schema15-only tables
            provider_usage_sql,
        )

        return "(" + usage + "+" + provider_usage_sql(qualified=True, absences=absences) + ")"
    return usage


def _provider_proof(image: _ImageIndex) -> None:
    """Prove bounded qualified provider authority even without a bootstrap (ADR-176)."""
    if image.runtime["schema_version"] >= STORAGE_PROVIDER_VERSION:
        from hfcache.storage_provider_state import (  # noqa: PLC0415 - SQL proof only
            validate_storage_provider_state,
        )

        # Existing job history may have been admitted under larger finite limits.
        # Backup preservation never retroactively imposes current admission caps.
        validate_storage_provider_state(cast("ReadIndex", image))


def _storage_proofs(image: _ImageIndex, bootstrap: ApplicationConfig) -> None:
    if image.runtime["schema_version"] >= _STORAGE_AUTHORITY_VERSION:
        from hfcache.storage_state import validate_storage_authority  # noqa: PLC0415

        # Validate even an unowned default-only adoption; inspection never
        # installs a provider policy or grants realization permission.
        validate_storage_authority(cast("ReadIndex", image), bootstrap=bootstrap)
    if image.runtime["schema_version"] >= _JOB_STORAGE_VERSION:
        from hfcache.storage_job_scope import validate_job_storage_scopes  # noqa: PLC0415

        validate_job_storage_scopes(cast("ReadIndex", image))
    _provider_proof(image)


def _owned_proofs(path: Path, bootstrap: ApplicationConfig, deadline: float) -> None:
    from hfcache.job_state import JobState  # noqa: PLC0415 - no SQL worker/runtime dependency
    from hfcache.library_state import LibraryState  # noqa: PLC0415

    image = _ImageIndex(path, deadline)
    _storage_proofs(image, bootstrap)
    # This adapter supplies real read-only SQLite, never a simulated result/ACK.
    library = LibraryState(cast("ReadIndex", image), bootstrap)
    with image.snapshot() as view:
        owners = view.query("SELECT 1 FROM configuration_owner")
        tables = {row[0] for row in view.query("SELECT name FROM sqlite_schema WHERE type='table'")}
        has_jobs = bool(view.query("SELECT 1 FROM jobs LIMIT 1")) if "jobs" in tables else False
        has_events = (
            bool(view.query("SELECT 1 FROM job_events LIMIT 1"))
            if "job_events" in tables
            else False
        )
    if not owners:
        if has_jobs or has_events:
            raise unavailable()
        return
    library.export_authority_projection()
    state = JobState(library) if "jobs" in tables else None
    if state is not None:
        after = ""
        while True:
            with image.snapshot() as view:
                jobs = view.query(
                    "SELECT job_id FROM jobs WHERE job_id>? ORDER BY job_id LIMIT 256", (after,)
                )
            if not jobs:
                break
            for (job_id,) in jobs:
                state.get(job_id)
                state.outcome(job_id)
            after = jobs[-1][0]
    if "job_events" in tables:
        after_job, after_sequence = "", 0
        while True:
            with image.snapshot() as view:
                events = view.query(
                    "SELECT job_id,sequence,event FROM job_events WHERE (job_id,sequence)>(?,?) "
                    "ORDER BY job_id,sequence LIMIT 256",
                    (after_job, after_sequence),
                )
            if not events:
                break
            for _, _, event in events:
                JobEvent.model_validate_json(event)
            after_job, after_sequence = events[-1][:2]


def _selected_proof(
    path: Path, selection: SelectionIdentity, bootstrap: ApplicationConfig, deadline: float
) -> None:
    from hfcache.authority_import import AuthorityImport  # noqa: PLC0415 - readonly native proof

    image = _ImageIndex(path, deadline)
    authority = AuthorityImport(cast("ReadIndex", image), bootstrap)
    if authority.identity(supported_prefix=True) != selection or authority.status(
        supported_prefix=True
    ).phase not in {
        "selected",
        "frozen",
        "restore_paused",
    }:
        raise unavailable()


@dataclass(frozen=True, slots=True)
class VerifiedBackup:
    bundle: Path
    manifest: BackupManifest
    manifest_digest: str
    owner_uid: int


def authoritative_digest(manifest: BackupManifest) -> str:
    """Compare preserved owned graphs; derived read observations may differ.

    Execution mode/current local incarnation are restored paused deliberately;
    immutable execution history, logical identity and claim highwater remain in
    the comparison. Every other post-read-model table is preserved exactly.
    """
    derived = {
        found.group(1)
        for migration in MIGRATIONS[:4]
        for statement in migration.statements
        if (found := re.search(r"CREATE TABLE ([a-z_][a-z0-9_]*)", statement)) is not None
    }
    tables = [
        table.model_dump(mode="json")
        for table in manifest.tables
        if table.name not in derived and table.name != "execution_control"
    ]
    return canonical_digest(
        {
            "identity": manifest.identity.model_dump(mode="json"),
            "execution_id": manifest.execution_id,
            "claim_epoch": manifest.claim_epoch,
            "tables": tables,
        }
    )


def verify_backup(
    bundle: Path,
    *,
    expected: SelectionIdentity | None = None,
    bootstrap: ApplicationConfig | None = None,
    owner_uid: int | None = None,
) -> VerifiedBackup:
    """Recompute every image/native/owned proof; metadata alone grants nothing."""
    try:
        _private(bundle, directory=True, owner_uid=owner_uid)
        if {child.name for child in bundle.iterdir()} != {_IMAGE, _MANIFEST}:
            raise unavailable()
        raw = _bytes(bundle / _MANIFEST, _MAX_MANIFEST_BYTES, owner_uid=owner_uid)
        _document(raw)
        manifest = BackupManifest.model_validate_json(raw)
        if expected is not None and manifest.selection != expected:
            raise unavailable()
        if (
            bootstrap is not None
            and fingerprint_bootstrap(bootstrap) != manifest.identity.bootstrap_digest
        ):
            raise unavailable()
        image = bundle / _IMAGE
        if (
            _image_hash(image, owner_uid=owner_uid) != manifest.image_sha256
            or image.stat().st_size != manifest.image_size_bytes
        ):
            raise unavailable()
        deadline = time.monotonic() + _VERIFY_SECONDS
        actual = _metadata(image, manifest.identity.bootstrap_digest, deadline=deadline)
        if (
            actual.identity != manifest.identity
            or actual.generation != manifest.generation
            or actual.execution_id != manifest.execution_id
            or actual.claim_epoch != manifest.claim_epoch
            or actual.schema_digest != manifest.schema_digest
            or actual.logical_digest != manifest.logical_digest
            or actual.tables != manifest.tables
        ):
            raise unavailable()
        if bootstrap is not None:
            _owned_proofs(image, bootstrap, deadline)
        elif actual.identity.schema_version >= STORAGE_PROVIDER_VERSION:
            _provider_proof(_ImageIndex(image, deadline))
        if manifest.selection is not None:
            if bootstrap is None:
                raise unavailable()
            _selected_proof(image, manifest.selection, bootstrap, deadline)
        return VerifiedBackup(
            bundle,
            manifest,
            hashlib.sha256(raw).hexdigest(),
            os.geteuid() if owner_uid is None else owner_uid,
        )
    except OSError, ValueError, TypeError, sqlite3.Error:
        raise unavailable() from None


class DatabaseBackups:
    def __init__(
        self,
        index: ReadIndex,
        *,
        bootstrap_digest: str,
        selection: SelectionIdentity | None = None,
        bootstrap: ApplicationConfig | None = None,
    ) -> None:
        self.index, self.bootstrap_digest, self.selection, self.bootstrap = (
            index,
            bootstrap_digest,
            selection,
            bootstrap,
        )

    def create(
        self,
        new_bundle: Path,
        *,
        guard: TransitionGuard | None = None,
        checkpoint: Callable[[str], None] | None = None,
    ) -> BackupManifest:
        """New exclusive private bundle; failed images are never overwritten."""
        proof = guard.validate() if guard is not None else None
        try:
            new_bundle.mkdir(mode=_DIRECTORY_MODE)
            _private(new_bundle, directory=True)
            image = self.index.backup(new_bundle / _IMAGE, checkpoint=checkpoint)
            metadata = _metadata(
                image.path, self.bootstrap_digest, deadline=time.monotonic() + _VERIFY_SECONDS
            )
            manifest = BackupManifest(
                schema_version=1,
                backup_id=new_run_id(),
                created_at=datetime.now(UTC),
                identity=metadata.identity,
                selection=self.selection,
                generation=metadata.generation,
                maintenance_digest=guard.digest if guard is not None else None,
                execution_id=metadata.execution_id,
                claim_epoch=metadata.claim_epoch,
                image_name=_IMAGE,
                image_sha256=image.sha256,
                image_size_bytes=image.size_bytes,
                schema_digest=metadata.schema_digest,
                logical_digest=metadata.logical_digest,
                tables=metadata.tables,
            )
            if self.bootstrap is not None:
                _owned_proofs(image.path, self.bootstrap, time.monotonic() + _VERIFY_SECONDS)
            elif metadata.identity.schema_version >= STORAGE_PROVIDER_VERSION:
                _provider_proof(_ImageIndex(image.path, time.monotonic() + _VERIFY_SECONDS))
            if self.selection is not None:
                if self.bootstrap is None:
                    raise unavailable()
                _selected_proof(
                    image.path, self.selection, self.bootstrap, time.monotonic() + _VERIFY_SECONDS
                )
            if guard is not None:
                proof = guard.validate()
            raw = (
                json.dumps(manifest.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
                + "\n"
            ).encode()
            if len(raw) > _MAX_MANIFEST_BYTES:
                raise unavailable()
            if checkpoint is not None:
                checkpoint("backup_before_manifest")
            directory = os.open(new_bundle, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                descriptor = os.open(
                    _MANIFEST,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    _PRIVATE_MODE,
                    dir_fd=directory,
                )
                try:
                    with os.fdopen(descriptor, "wb", closefd=False) as stream:
                        stream.write(raw)
                        stream.flush()
                        os.fsync(descriptor)
                finally:
                    os.close(descriptor)
                os.fsync(directory)
            finally:
                os.close(directory)
            if guard is not None and proof is not None:
                with guard.commit_guard(proof):
                    pass
            verify_backup(new_bundle, expected=self.selection, bootstrap=self.bootstrap)
            return manifest  # noqa: TRY300 - preserve all failed partial bundle evidence
        except OSError, ValueError, sqlite3.Error:
            raise unavailable() from None


@dataclass(frozen=True, slots=True)
class ReplicaVerification:
    proposal_digest: str
    selection_digest: str
    logical_digest: str
    source_files_digest: str
    maintenance_digest: str
    proof_digest: str
    file_count: int

    @property
    def digest(self) -> str:
        return canonical_digest(
            [
                self.proposal_digest,
                self.selection_digest,
                self.logical_digest,
                self.source_files_digest,
                self.maintenance_digest,
                self.proof_digest,
                self.file_count,
            ]
        )


@dataclass(frozen=True, slots=True)
class NativeReplica:
    metadata: _Metadata
    source_files_digest: str
    maintenance_digest: str
    proof_digest: str
    file_count: int
    image: Path


@dataclass(frozen=True, slots=True)
class UnselectedVerification:
    state: str
    identity: DatabaseIdentity | None
    logical_digest: str
    source_files_digest: str
    maintenance_digest: str
    proof_digest: str

    @property
    def digest(self) -> str:
        return canonical_digest(
            [
                self.state,
                self.identity.model_dump(mode="json") if self.identity else None,
                self.logical_digest,
                self.source_files_digest,
                self.maintenance_digest,
                self.proof_digest,
            ]
        )


def _require_owner_flock(descriptor: int, original: os.stat_result) -> None:
    """An existing read-only description must still carry this process's whole-file flock."""
    if (
        not os.path.samestat(os.fstat(descriptor), original)
        or (fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE) != os.O_RDONLY
    ):
        raise unavailable()
    with Path(f"/proc/self/fdinfo/{descriptor}").open("rb") as stream:
        _require_flock(stream.read(MAX_FDINFO_BYTES + 1), original, os.getpid())


def inspect_native_replica(  # noqa: PLR0912, PLR0913, PLR0915 - complete quiesced copy/verify lifetime
    directory: Path,
    *,
    bootstrap: ApplicationConfig,
    guard: TransitionGuard,
    workspace: Path,
    owner_uid: int | None = None,
    owner_lock_fd: int | None = None,
    checkpoint: Callable[[str], None] | None = None,
) -> NativeReplica:
    """Privileged publication reads originals, opens SQLite ONLY on a private copy.

    The approved service UID may differ from root's UID. Source SHM/read marks,
    owner files and native state are never created or changed by this verifier.
    All original locks/qualification remain held; this grants no root SQL writes.
    """
    if not isinstance(guard, TransitionGuard):
        raise unavailable()
    expected_uid = os.geteuid() if owner_uid is None else owner_uid
    if (
        not workspace.is_absolute()
        or ".." in workspace.parts
        or workspace.is_relative_to(directory)
        or workspace.is_relative_to(bootstrap.storage.archive_root)
    ):
        raise unavailable()
    proof = guard.validate()
    lock = -1
    deadline = time.monotonic() + _VERIFY_SECONDS
    try:
        _private(directory, directory=True, owner_uid=expected_uid)
        names = {child.name for child in directory.iterdir()}
        main = "read-index.sqlite"
        if not {".owner.lock", main}.issubset(names) or not names.issubset(
            {".owner.lock", main, main + "-wal", main + "-shm"}
        ):
            raise unavailable()
        lock_info = _private(directory / ".owner.lock", owner_uid=expected_uid)
        # An installer retaining the original flock across selector publication
        # lends its open file description. Closing our duplicate preserves its lock.
        lock = (
            os.open(directory / ".owner.lock", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            if owner_lock_fd is None
            else os.dup(owner_lock_fd)
        )
        if (os.fstat(lock).st_dev, os.fstat(lock).st_ino) != (lock_info.st_dev, lock_info.st_ino):
            raise unavailable()
        if owner_lock_fd is None:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            _require_owner_flock(lock, lock_info)
        workspace.mkdir(mode=_DIRECTORY_MODE)
        _private(workspace, directory=True)
        facts: list[tuple[str, int, int, int, int, str]] = []
        for name in sorted(names - {".owner.lock"}):
            source_path = directory / name
            before = _private(source_path, owner_uid=expected_uid)
            maximum = 64 * 1024 * 1024 if name.endswith("-shm") else MAX_BACKUP_BYTES
            if before.st_size > maximum:
                raise unavailable()
            source = os.open(source_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            target = -1
            try:
                # SHM belongs only to the original service. SQLite reconstructs
                # its own replica SHM; copied committed WAL remains included.
                if not name.endswith("-shm"):
                    replica_name = "source.sqlite" + ("-wal" if name.endswith("-wal") else "")
                    target = os.open(
                        workspace / replica_name,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                        _PRIVATE_MODE,
                    )
                digest = hashlib.sha256()
                with os.fdopen(source, "rb", closefd=False) as stream:
                    while chunk := stream.read(1024 * 1024):
                        digest.update(chunk)
                        if time.monotonic() >= deadline:
                            raise unavailable()
                        if target >= 0:
                            view = memoryview(chunk)
                            while view:
                                view = view[os.write(target, view) :]
                after = os.fstat(source)
                if any(
                    getattr(before, key) != getattr(after, key)
                    for key in ("st_dev", "st_ino", "st_size", "st_mtime_ns")
                ):
                    raise unavailable()
                if target >= 0:
                    os.fsync(target)
                facts.append(
                    (
                        name,
                        before.st_dev,
                        before.st_ino,
                        before.st_size,
                        before.st_mtime_ns,
                        digest.hexdigest(),
                    )
                )
            finally:
                os.close(source)
                if target >= 0:
                    os.close(target)
        if checkpoint is not None:
            checkpoint("replica_files_copied")
        image = workspace / "verified.sqlite"
        descriptor = os.open(
            image, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, _PRIVATE_MODE
        )
        os.close(descriptor)
        with (
            closing(sqlite3.connect(workspace / "source.sqlite", isolation_level=None)) as replica,
            closing(sqlite3.connect(image, isolation_level=None)) as target,
        ):
            replica.execute("PRAGMA trusted_schema=OFF")
            replica.execute("PRAGMA query_only=ON")
            replica.execute("BEGIN")
            replica.execute("SELECT controller_id FROM controller").fetchone()

            def progress(_status: int, _remaining: int, _total: int) -> None:
                if time.monotonic() >= deadline:
                    raise unavailable()

            replica.backup(target, pages=128, progress=progress, sleep=0.005)
        metadata = _metadata(image, fingerprint_bootstrap(bootstrap), deadline=deadline)
        if (
            metadata.identity.archive_id != bootstrap.storage.archive_id
            or metadata.identity.lock_inode != str(lock_info.st_ino)
            or (
                metadata.identity.owner_device is not None
                and metadata.identity.owner_device != str(lock_info.st_dev)
            )
        ):
            raise unavailable()
        if any(table.name == "configuration_owner" for table in metadata.tables):
            _owned_proofs(image, bootstrap, deadline)
        if {child.name for child in directory.iterdir()} != names:
            raise unavailable()
        for name, device, inode, size, modified, _digest in facts:
            info = _private(directory / name, owner_uid=expected_uid)
            if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != (
                device,
                inode,
                size,
                modified,
            ):
                raise unavailable()
        proof = guard.validate()
        return NativeReplica(
            metadata, canonical_digest(facts), guard.digest, proof, len(facts), image
        )
    except OSError, ValueError, sqlite3.Error:
        raise unavailable() from None
    finally:
        if lock >= 0:
            os.close(lock)


def verify_live_replica(  # noqa: PLR0913 - explicit protected readonly replica inputs
    directory: Path,
    proposal: VerifiedBackup,
    *,
    bootstrap: ApplicationConfig,
    guard: TransitionGuard,
    workspace: Path,
    owner_uid: int | None = None,
    backup_owner_uid: int | None = None,
    owner_lock_fd: int | None = None,
    checkpoint: Callable[[str], None] | None = None,
) -> ReplicaVerification:
    if proposal.manifest.selection is None:
        raise unavailable()
    current = verify_backup(
        proposal.bundle,
        expected=proposal.manifest.selection,
        bootstrap=bootstrap,
        owner_uid=owner_uid if backup_owner_uid is None else backup_owner_uid,
    )
    if current.manifest_digest != proposal.manifest_digest or current.manifest.selection is None:
        raise unavailable()
    replica = inspect_native_replica(
        directory,
        bootstrap=bootstrap,
        guard=guard,
        workspace=workspace,
        owner_uid=owner_uid,
        owner_lock_fd=owner_lock_fd,
        checkpoint=checkpoint,
    )
    actual, expected = replica.metadata, current.manifest
    if (
        actual.identity != expected.identity
        or actual.generation != expected.generation
        or actual.execution_id != expected.execution_id
        or actual.claim_epoch != expected.claim_epoch
        or actual.schema_digest != expected.schema_digest
        or actual.logical_digest != expected.logical_digest
        or actual.tables != expected.tables
    ):
        raise unavailable()
    return ReplicaVerification(
        current.manifest_digest,
        canonical_digest(current.manifest.selection.model_dump(mode="json")),
        actual.logical_digest,
        replica.source_files_digest,
        replica.maintenance_digest,
        replica.proof_digest,
        replica.file_count,
    )


def verify_unselected_replica(
    directory: Path,
    *,
    bootstrap: ApplicationConfig,
    guard: TransitionGuard,
    workspace: Path,
    owner_uid: int | None = None,
) -> UnselectedVerification:
    """Root's initial freeze proof: actual absent or supported unselected native state."""
    proof = guard.validate()
    if not os.path.lexists(directory):
        # No fake controller/lock/generation is constructed for an absent index.
        parent = directory.parent.stat(follow_symlinks=False)
        if (
            not stat.S_ISDIR(parent.st_mode)
            or not directory.is_absolute()
            or ".." in directory.parts
        ):
            raise unavailable()
        return UnselectedVerification(
            "absent",
            None,
            canonical_digest(None),
            canonical_digest([str(directory), parent.st_dev, parent.st_ino]),
            guard.digest,
            proof,
        )
    replica = inspect_native_replica(
        directory, bootstrap=bootstrap, guard=guard, workspace=workspace, owner_uid=owner_uid
    )
    names = {table.name for table in replica.metadata.tables}
    with closing(_reader(replica.image, time.monotonic() + _VERIFY_SECONDS)) as connection:
        if (
            "authority_state" in names
            and connection.execute(
                "SELECT 1 FROM authority_state WHERE generation IS NOT NULL "
                "OR phase IN ('verified','selected','restore_paused') LIMIT 1"
            ).fetchone()
            is not None
        ):
            raise unavailable()
        if (
            "authority_runs" in names
            and connection.execute("SELECT 1 FROM authority_runs LIMIT 1").fetchone() is not None
        ):
            raise unavailable()
        if (
            "database_restores" in names
            and connection.execute("SELECT 1 FROM database_restores LIMIT 1").fetchone() is not None
        ):
            raise unavailable()
    return UnselectedVerification(
        "existing_unselected",
        replica.metadata.identity,
        replica.metadata.logical_digest,
        replica.source_files_digest,
        replica.maintenance_digest,
        replica.proof_digest,
    )


def seal_replica_backup(  # noqa: PLR0912, PLR0915 - one bounded image-copy/seal lifetime
    replica: NativeReplica,
    new_bundle: Path,
    *,
    selection: SelectionIdentity,
    bootstrap: ApplicationConfig,
    guard: TransitionGuard,
) -> VerifiedBackup:
    """Retain an already verified stopped image without opening original SQL.

    Used before a selected schema upgrade. The caller still owns the live fence;
    this creates an exclusive complete bundle, preserving every failed artifact.
    """
    proof = guard.validate()
    try:
        new_bundle.mkdir(mode=_DIRECTORY_MODE)
        _private(new_bundle, directory=True)
        source_info = _private(replica.image)
        if source_info.st_size > MAX_BACKUP_BYTES:
            raise unavailable()
        deadline = time.monotonic() + _VERIFY_SECONDS
        source = os.open(replica.image, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        destination = -1
        image = new_bundle / _IMAGE
        try:
            if (os.fstat(source).st_dev, os.fstat(source).st_ino) != (
                source_info.st_dev,
                source_info.st_ino,
            ):
                raise unavailable()
            destination = os.open(
                image, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, _PRIVATE_MODE
            )
            copied = 0
            digest = hashlib.sha256()
            with os.fdopen(source, "rb", closefd=False) as stream:
                while block := stream.read(1024 * 1024):
                    copied += len(block)
                    if copied > source_info.st_size or time.monotonic() >= deadline:
                        raise unavailable()
                    digest.update(block)
                    view = memoryview(block)
                    while view:
                        written = os.write(destination, view)
                        if written <= 0:
                            raise unavailable()
                        view = view[written:]
            after = os.fstat(source)
            if copied != source_info.st_size or any(
                getattr(after, field) != getattr(source_info, field)
                for field in ("st_dev", "st_ino", "st_size", "st_mtime_ns")
            ):
                raise unavailable()
            os.fsync(destination)
        finally:
            os.close(source)
            if destination >= 0:
                os.close(destination)
        if _image_hash(image) != digest.hexdigest():
            raise unavailable()
        metadata = _metadata(
            image, fingerprint_bootstrap(bootstrap), deadline=time.monotonic() + _VERIFY_SECONDS
        )
        if metadata != replica.metadata:
            raise unavailable()
        _owned_proofs(image, bootstrap, time.monotonic() + _VERIFY_SECONDS)
        _selected_proof(image, selection, bootstrap, time.monotonic() + _VERIFY_SECONDS)
        manifest = BackupManifest(
            schema_version=1,
            backup_id=new_run_id(),
            created_at=datetime.now(UTC),
            identity=metadata.identity,
            selection=selection,
            generation=metadata.generation,
            maintenance_digest=guard.digest,
            execution_id=metadata.execution_id,
            claim_epoch=metadata.claim_epoch,
            image_name=_IMAGE,
            image_sha256=_image_hash(image),
            image_size_bytes=image.stat().st_size,
            schema_digest=metadata.schema_digest,
            logical_digest=metadata.logical_digest,
            tables=metadata.tables,
        )
        proof = guard.validate()
        raw = (
            json.dumps(manifest.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
            + "\n"
        ).encode()
        if len(raw) > _MAX_MANIFEST_BYTES:
            raise unavailable()
        descriptor = os.open(
            new_bundle / _MANIFEST,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            _PRIVATE_MODE,
        )
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        directory = os.open(new_bundle, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        parent = os.open(new_bundle.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
        with guard.commit_guard(proof):
            pass
        return verify_backup(new_bundle, expected=selection, bootstrap=bootstrap)
    except OSError, ValueError, sqlite3.Error:
        raise unavailable() from None
