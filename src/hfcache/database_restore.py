"""Same-lineage authoritative restore; execution/admission stay held (INV-025)."""

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from hfcache.authority_fencing import TransitionGuard, canonical_digest, unavailable
from hfcache.authority_models import SelectionIdentity, identity_digest
from hfcache.database_backup import (
    _bytes,
    _image_hash,
    _ImageIndex,
    _metadata,
    _owned_proofs,
    _private,
    _structural_usage_sql,
    authoritative_digest,
    verify_backup,
)
from hfcache.database_restore_models import RestorePrepared
from hfcache.identity import RepositoryIdentity, new_run_id
from hfcache.job_process import observed_process_identity
from hfcache.models import ArchiveSentinel, Reference, format_timestamp
from hfcache.read_database import DATABASE_NAME, MIGRATIONS, ReadIndex, Statement
from hfcache.storage_sql import (
    CAPACITY_SCHEMA_VERSION,
    REALIZATION_ABSENCE_VERSION,
    SCOPED_JOB_SCHEMA_VERSION,
    STORAGE_PROVIDER_VERSION,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from contextlib import AbstractContextManager

    from hfcache.config import ApplicationConfig
    from hfcache.database_backup import VerifiedBackup
    from hfcache.job_state import JobLimits
    from hfcache.locking import BorrowedExclusiveLock
    from hfcache.read_database import ReadSnapshot
    from hfcache.server_config import ReadIndexConfig

_RESTORE_SECONDS = 900
_JOB_STORAGE_VERSION = 14
_MAX_EVIDENCE_BYTES = 256 * 1024
_PREPARED = "prepared.json"


def _reported_publications(index: ReadIndex, target_id: str) -> Generator[tuple]:
    """Yield target-scoped Sync item and Verify checkpoint evidence in bounded pages."""
    after = ("", -1)
    while True:
        with index.snapshot() as view:
            rows = view.query(
                "SELECT "
                "e.job_id,e.ordinal,r.repository_type,r.repository_id,e.commit_sha,e.publication_id,"
                "(SELECT c.manifest_digest FROM job_attempt_checkpoints c "
                "WHERE c.job_id=e.job_id AND c.ordinal=e.ordinal "
                "AND c.publication_id=e.publication_id AND c.manifest_digest IS NOT NULL "
                "ORDER BY c.sequence DESC LIMIT 1) "
                "FROM job_item_evidence e JOIN job_items i USING(job_id,ordinal) "
                "JOIN jobs j ON j.job_id=e.job_id "
                "JOIN repositories r ON r.repository_key=i.repository_key "
                "WHERE j.target_id=? AND e.publication_id IS NOT NULL "
                "AND (e.job_id,e.ordinal)>(?,?) ORDER BY e.job_id,e.ordinal LIMIT 256",
                (target_id, *after),
            )
        if not rows:
            break
        yield from rows
        after = rows[-1][0], rows[-1][1]

    # Verify has no job items. Its evidence is bound to the admitted revision
    # and publication even if that repository is absent from the current Library.
    last_checkpoint = ""
    while True:
        with index.snapshot() as view:
            rows = view.query(
                "SELECT c.job_id,c.checkpoint_id,c.evidence_json->>'$.repository_type',"
                "c.evidence_json->>'$.repository_id',c.commit_sha,c.publication_id,"
                "CASE WHEN c.ordinal IS NULL AND "
                "s.specification->>'$.request.target_id'=j.target_id AND "
                "s.specification->>'$.request.publication_id'=c.publication_id AND "
                "s.specification->>'$.request.revision'=(c.evidence_json->>'$.repository_type')"
                "||':'||(c.evidence_json->>'$.repository_id')||'@'||c.commit_sha AND "
                "c.evidence_json->>'$.commit_sha'=c.commit_sha AND "
                "c.evidence_json->>'$.publication_id'=c.publication_id AND "
                "c.evidence_json->>'$.manifest_sha256'=c.manifest_digest "
                "THEN c.manifest_digest END "
                "FROM job_attempt_checkpoints c JOIN jobs j ON j.job_id=c.job_id "
                "JOIN job_specifications s ON s.job_id=j.job_id WHERE j.target_id=? "
                "AND j.command='verify' AND s.schema_version=2 AND c.phase='verifying' "
                "AND c.checkpoint_id>? ORDER BY c.checkpoint_id LIMIT 256",
                (target_id, last_checkpoint),
            )
        if not rows:
            return
        yield from rows
        last_checkpoint = rows[-1][1]


class ClosedRestoreBarrier(Protocol):
    @property
    def path(self) -> Path: ...

    @property
    def transition_id(self) -> str: ...

    def validate(self, identity_digest: str) -> str: ...

    def commit_guard(self, proof_digest: str) -> AbstractContextManager[None]: ...


@dataclass(frozen=True, slots=True)
class RestoreReceipt:
    restore_id: str
    generation: str
    execution_id: str
    claim_highwater: int
    pending_jobs: int
    state: str
    workspace: Path


@dataclass(frozen=True, slots=True)
class RestoreStatus:
    restore_id: str
    generation: str
    execution_id: str
    state: str
    pending_jobs: int
    attention_jobs: int
    full_authority_preserved: bool


def assert_no_restore_holds_view(view: ReadSnapshot, *, generation_id: str | None = None) -> None:
    """Pure existing-lease check, safe inside a current snapshot."""
    present = view.query(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='database_restores'"
    )
    if not present:
        if generation_id is not None:
            raise unavailable()
        return
    rows = view.query(
        "SELECT generation,state FROM database_restores "
        "ORDER BY created_at DESC,restore_id DESC LIMIT 1"
    )
    held = view.query("SELECT 1 FROM database_restores WHERE state='held' LIMIT 1")
    if held or (rows and generation_id is not None and rows[0][0] != generation_id):
        raise unavailable()


def assert_no_restore_holds(index: ReadIndex, *, generation_id: str | None = None) -> None:
    """Cheap SQL-only runtime backstop; never migrates, repairs or clears a hold."""
    with index.snapshot() as view:
        assert_no_restore_holds_view(view, generation_id=generation_id)


def assert_complete_restored_authority_view(view: ReadSnapshot) -> None:
    """Refuse current-state/missing-history claims when newer authority is absent."""
    present = view.query(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='database_restores'"
    )
    if present and view.query(
        "SELECT 1 FROM database_restores WHERE state='held' AND "
        "(current_backup_digest IS NULL OR current_owned_digest IS NULL OR "
        "current_owned_digest!=snapshot_owned_digest) LIMIT 1"
    ):
        raise unavailable()


def assert_complete_restored_authority(index: ReadIndex) -> None:
    """SQL-only public read-boundary check; raw maintenance inspection stays separate."""
    with index.snapshot() as view:
        assert_complete_restored_authority_view(view)


def validate_restore_marker(
    index: ReadIndex, *, restore_id: str, execution_id: str, generation_id: str
) -> None:
    """Bind paused restoration observations to the exact sealed native branch."""
    with index.snapshot() as view:
        rows = view.query(
            "SELECT generation,execution_id,state,sealed FROM database_restores WHERE restore_id=?",
            (restore_id,),
        )
        control = view.query("SELECT execution_id FROM execution_control WHERE singleton=1")
    if (
        len(rows) != 1
        or rows[0][0] != generation_id
        or rows[0][1] != execution_id
        or rows[0][2] not in {"held", "reconciled"}
        or rows[0][3] != 1
        or control != ((execution_id,),)
    ):
        raise unavailable()


def _write_new(path: Path, raw: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(descriptor)
    finally:
        os.close(descriptor)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _original_hash(path: Path) -> str:
    return hashlib.sha256(b"").hexdigest() if _private(path).st_size == 0 else _image_hash(path)


def _copy_new(source: Path, target: Path) -> None:
    original = _private(source)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    opened = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        with os.fdopen(opened, "rb", closefd=False) as stream:
            while chunk := stream.read(1024 * 1024):
                view = memoryview(chunk)
                while view:
                    view = view[os.write(descriptor, view) :]
        if (os.fstat(opened).st_dev, os.fstat(opened).st_ino, os.fstat(opened).st_size) != (
            original.st_dev,
            original.st_ino,
            original.st_size,
        ):
            raise unavailable()
        os.fsync(descriptor)
    finally:
        os.close(opened)
        os.close(descriptor)


def _execute(connection: sqlite3.Connection, units: tuple[Statement, ...]) -> None:
    for unit in units:
        cursor = connection.execute(unit.sql, unit.parameters)
        if unit.require_rows and cursor.fetchone() is None:
            raise unavailable()


def _operational_budget(connection: sqlite3.Connection, maximum: int) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    usage = _structural_usage_sql(
        storage_owned=version >= _JOB_STORAGE_VERSION,
        provider_owned=version >= STORAGE_PROVIDER_VERSION,
        absences=version >= REALIZATION_ABSENCE_VERSION,
        scoped=version >= SCOPED_JOB_SCHEMA_VERSION,
        capacity=version >= CAPACITY_SCHEMA_VERSION,
    )
    if connection.execute("SELECT (" + usage + ")<=?", (maximum,)).fetchone() != (1,):
        raise unavailable()


class DatabaseRestore:
    """Private maintenance adapter; no serialized proof can open its live guard."""

    def __init__(  # noqa: PLR0913 - closed maintenance capabilities are separate inputs
        self,
        config: ReadIndexConfig,
        bootstrap: ApplicationConfig,
        selection: SelectionIdentity,
        *,
        guard: TransitionGuard | None = None,
        barrier: ClosedRestoreBarrier | None = None,
        limits: JobLimits | None = None,
        native_storage_policy: Path | None = None,
    ) -> None:
        from hfcache.job_state import JobLimits  # noqa: PLC0415 - bounded operational metadata

        self.config, self.bootstrap, self.selection = config, bootstrap, selection.revalidated()
        self.guard, self.barrier = guard, barrier
        self.native_storage_policy = native_storage_policy
        self.limits = limits if limits is not None else JobLimits()
        if config.profile != "indexed" or config.directory is None:
            raise unavailable()
        self.root = config.directory
        self._identity_digest = identity_digest(self.selection)

    def _permission(self) -> tuple[TransitionGuard, ClosedRestoreBarrier, str, str]:
        if self.guard is None or self.barrier is None:
            raise unavailable()
        closed = self.barrier.validate(self._identity_digest)
        proof = self.guard.validate()
        return self.guard, self.barrier, proof, closed

    @contextmanager
    def _owner(self, owner_device: str) -> Generator[None]:
        _private(self.root, directory=True)
        lock = self.root / ".owner.lock"
        identity = _private(lock)
        if (
            str(identity.st_ino) != self.selection.lock_inode
            or str(identity.st_dev) != owner_device
        ):
            raise unavailable()
        descriptor = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            if (os.fstat(descriptor).st_dev, os.fstat(descriptor).st_ino) != (
                identity.st_dev,
                identity.st_ino,
            ):
                raise unavailable()
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(descriptor)

    def _candidate(
        self,
        image: Path,
        backup: VerifiedBackup,
        current: VerifiedBackup | None,
        workspace: Path,
        restore_id: str,
    ) -> RestoreReceipt:
        from hfcache.authority_import import AuthorityImport  # noqa: PLC0415 - fixed CAS units

        live, barrier, proof, closed = self._permission()
        deadline = time.monotonic() + _RESTORE_SECONDS
        source = backup.manifest
        if source.execution_id is None or source.identity.schema_version != len(MIGRATIONS):
            raise unavailable()
        highwater = max(
            source.claim_epoch, current.manifest.claim_epoch if current is not None else 0
        )
        execution, now = new_run_id(), format_timestamp(datetime.now(UTC))
        view = _ImageIndex(image, deadline)
        # The real immutable image supplies only read capabilities to the CAS builder.
        authority = AuthorityImport(cast("ReadIndex", view), self.bootstrap)
        status = authority.status()
        phase = authority.transition_units(
            live,
            "restore_paused",
            expected_generation=self.selection.generation,
            expected_state_version=status.state_version,
            expected_transition_id=status.transition_id,
            proof_digest=proof,
        )
        with closing(sqlite3.connect(image, isolation_level=None)) as connection:
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA journal_mode=DELETE")
            connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            jobs = connection.execute(
                "SELECT job_id,state,intent_digest,state_version,command "
                "FROM jobs WHERE state NOT IN ('succeeded','failed','cancelled') ORDER BY job_id"
            ).fetchall()
            physical = observed_process_identity(new_run_id())
            owner = connection.execute(
                "SELECT incarnation_id FROM execution_incarnations WHERE "
                "role='controller' AND uid=? AND pid=? AND boot_id=? AND start_ticks=? "
                "AND session_id=? AND process_group=?",
                (
                    physical.uid,
                    physical.pid,
                    physical.boot_id,
                    physical.start_ticks,
                    physical.session_id,
                    physical.process_group,
                ),
            ).fetchone()
            incarnation = owner[0] if owner else physical.instance_id
            evidence = {
                "schema_version": 1,
                "kind": "same_lineage_restore",
                "workspace": str(workspace),
                "backup_manifest": source.model_dump(mode="json"),
                "current_manifest": current.manifest.model_dump(mode="json")
                if current is not None
                else None,
                "current_bundle": str(current.bundle) if current is not None else None,
                "barrier_digest": closed,
                "reason": "artifact_review_required"
                if current is not None
                and authoritative_digest(current.manifest) == authoritative_digest(source)
                else "newer_authority_unreconciled",
            }
            document = json.dumps(evidence, sort_keys=True, separators=(",", ":"))
            if len(document.encode()) > _MAX_EVIDENCE_BYTES:
                raise unavailable()
            values = {
                "restore_id": restore_id,
                "generation": self.selection.generation,
                "backup_digest": backup.manifest_digest,
                "selection_digest": self._identity_digest,
                "old_execution_id": source.execution_id,
                "execution_id": execution,
                "claim_highwater": highwater,
                "maintenance_digest": live.digest,
                "proof_digest": proof,
                "snapshot_owned_digest": authoritative_digest(source),
                "current_owned_digest": authoritative_digest(current.manifest)
                if current is not None
                else None,
                "current_backup_digest": current.manifest_digest if current is not None else None,
                "expected_jobs": len(jobs),
                "created_at": now,
                "state": "held",
                "sealed": 0,
                "evidence_json": document,
            }
            units = list(phase)
            if owner is None:
                units.append(
                    Statement(
                        "INSERT INTO execution_incarnations VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (
                            incarnation,
                            self.selection.controller_id,
                            "controller",
                            physical.uid,
                            physical.pid,
                            physical.boot_id,
                            physical.start_ticks,
                            physical.session_id,
                            physical.process_group,
                            now,
                        ),
                    )
                )
            units.extend(
                (
                    Statement(
                        "UPDATE execution_control SET "
                        "current_incarnation_id=?,mode='paused' WHERE singleton=1",
                        (incarnation,),
                    ),
                    Statement(
                        "INSERT INTO database_restores("
                        + ",".join(values)
                        + ") VALUES("
                        + ",".join("?" for _ in values)
                        + ")",
                        tuple(values.values()),
                    ),
                    Statement(
                        "INSERT INTO execution_epochs VALUES(?,?,?,'restore')",
                        (execution, self.selection.controller_id, now),
                    ),
                    Statement(
                        "UPDATE execution_control SET "
                        "execution_id=?,claim_epoch=?,mode='paused' WHERE singleton=1",
                        (execution, highwater),
                    ),
                )
            )
            units.extend(
                Statement(
                    "INSERT INTO database_restore_jobs VALUES(?,?,?,?,?,?)",
                    (
                        restore_id,
                        job_id,
                        state,
                        intent,
                        version,
                        json.dumps(
                            {
                                "job_id": job_id,
                                "intent_digest": intent,
                                "state": state,
                                "state_version": version,
                                "command": command,
                            },
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                    ),
                )
                for job_id, state, intent, version, command in jobs
            )
            units.append(
                Statement("UPDATE database_restores SET sealed=1 WHERE restore_id=?", (restore_id,))
            )
            with barrier.commit_guard(closed), live.commit_guard(proof):
                connection.execute("BEGIN IMMEDIATE")
                try:
                    _execute(connection, tuple(units))
                    _operational_budget(connection, self.limits.max_bytes)
                    connection.execute("COMMIT")
                except BaseException:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
        _metadata(image, source.identity.bootstrap_digest, deadline=deadline)
        _owned_proofs(image, self.bootstrap, deadline)
        return RestoreReceipt(
            restore_id,
            self.selection.generation,
            execution,
            highwater,
            len(jobs),
            "held",
            workspace,
        )

    def restore(  # noqa: PLR0912 - preserve the ordered guarded handoff in one scope
        self,
        backup: VerifiedBackup,
        *,
        current: VerifiedBackup | None = None,
        workspace: Path | None = None,
        checkpoint: Callable[[str], None] | None = None,
    ) -> RestoreReceipt:
        """Install only a verified same-lineage image, always with permanent holds."""
        live, barrier, _proof, _closed = self._permission()
        original = verify_backup(backup.bundle, expected=self.selection, bootstrap=self.bootstrap)
        if original.manifest_digest != backup.manifest_digest:
            raise unavailable()
        current_checked = None
        if current is not None:
            current_checked = verify_backup(
                current.bundle, expected=self.selection, bootstrap=self.bootstrap
            )
            if (
                current_checked.manifest_digest != current.manifest_digest
                or current_checked.manifest.maintenance_digest != live.digest
            ):
                raise unavailable()
        transition = barrier.transition_id
        if re.fullmatch(r"[a-f0-9]{32}", transition) is None:
            raise unavailable()
        restore_id = canonical_digest(
            [self._identity_digest, original.manifest_digest, transition]
        )[:32]
        work = workspace if workspace is not None else self.root.parent / ("restore-" + restore_id)
        if (
            not work.is_absolute()
            or ".." in work.parts
            or work.is_relative_to(self.root)
            or work.is_relative_to(self.bootstrap.storage.archive_root)
        ):
            raise unavailable()
        if work.exists():
            existing = RestorePrepared.model_validate_json(
                _bytes(work / _PREPARED, _MAX_EVIDENCE_BYTES)
            )
            if existing.backup_digest != original.manifest_digest:
                raise unavailable()
            return self.finish(work, checkpoint=checkpoint)
        try:
            if original.manifest.identity.owner_device is None:
                raise unavailable()
            with self._owner(original.manifest.identity.owner_device):
                work.mkdir(mode=0o700)
                _private(work, directory=True)
                if work.stat().st_dev != self.root.stat().st_dev:
                    raise unavailable()
                if checkpoint is not None:
                    checkpoint("restore_workspace_created")
                image = work / "ready.sqlite"
                _copy_new(original.bundle / original.manifest.image_name, image)
                receipt = self._candidate(image, original, current_checked, work, restore_id)
                originals = []
                allowed = {
                    ".owner.lock",
                    DATABASE_NAME,
                    *(DATABASE_NAME + suffix for suffix in ("-wal", "-shm", "-journal")),
                }
                for path in sorted(self.root.iterdir()):
                    if path.name not in allowed:
                        raise unavailable()
                    if path.name == ".owner.lock":
                        continue
                    info = _private(path)
                    originals.append(
                        {
                            "name": path.name,
                            "device": info.st_dev,
                            "inode": info.st_ino,
                            "size": info.st_size,
                            "sha256": _original_hash(path),
                        }
                    )
                prepared = {
                    "schema_version": 1,
                    "restore_id": receipt.restore_id,
                    "generation": receipt.generation,
                    "execution_id": receipt.execution_id,
                    "claim_highwater": receipt.claim_highwater,
                    "pending_jobs": receipt.pending_jobs,
                    "selection_digest": self._identity_digest,
                    "transition_id": transition,
                    "backup_digest": original.manifest_digest,
                    "owner_device": original.manifest.identity.owner_device,
                    "image_sha256": _image_hash(image),
                    "originals": originals,
                }
                prepared = RestorePrepared.model_validate_json(json.dumps(prepared)).model_dump(
                    mode="json"
                )
                _write_new(
                    work / _PREPARED,
                    (json.dumps(prepared, sort_keys=True, separators=(",", ":")) + "\n").encode(),
                )
                if checkpoint is not None:
                    checkpoint("restore_prepared")
                return self._finish_locked(work, prepared, checkpoint)
        except OSError, ValueError, sqlite3.Error:
            raise unavailable() from None

    def _finish_locked(  # noqa: PLR0912 - exact crash replay checks stay adjacent to each rename
        self, work: Path, prepared: dict, checkpoint: Callable[[str], None] | None
    ) -> RestoreReceipt:
        self._permission()
        prepared = RestorePrepared.model_validate_json(json.dumps(prepared)).model_dump(mode="json")
        if (
            set(prepared)
            != {
                "schema_version",
                "restore_id",
                "generation",
                "execution_id",
                "claim_highwater",
                "pending_jobs",
                "selection_digest",
                "transition_id",
                "image_sha256",
                "backup_digest",
                "owner_device",
                "originals",
            }
            or prepared["schema_version"] != 1
            or prepared["selection_digest"] != self._identity_digest
            or prepared["generation"] != self.selection.generation
            or self.barrier is None
            or prepared["transition_id"] != self.barrier.transition_id
        ):
            raise unavailable()
        retained = work / "original"
        if not retained.exists():
            retained.mkdir(mode=0o700)
        _private(retained, directory=True)
        image = work / "ready.sqlite"
        main = self.root / DATABASE_NAME
        installed = main.exists() and _original_hash(main) == prepared["image_sha256"]
        for item in prepared["originals"]:
            if (
                type(item) is not dict
                or set(item) != {"name", "device", "inode", "size", "sha256"}
                or item["name"]
                not in {
                    DATABASE_NAME,
                    *(DATABASE_NAME + suffix for suffix in ("-wal", "-shm", "-journal")),
                }
            ):
                raise unavailable()
            source, target = self.root / item["name"], retained / item["name"]
            if target.exists():
                info = _private(target)
                if (info.st_dev, info.st_ino, info.st_size) != (
                    item["device"],
                    item["inode"],
                    item["size"],
                ) or _original_hash(target) != item["sha256"]:
                    raise unavailable()
                if source.exists() and not (installed and item["name"] == DATABASE_NAME):
                    raise unavailable()
            else:
                info = _private(source)
                if (info.st_dev, info.st_ino, info.st_size) != (
                    item["device"],
                    item["inode"],
                    item["size"],
                ) or _original_hash(source) != item["sha256"]:
                    raise unavailable()
                self._permission()
                source.rename(target)
                if checkpoint is not None:
                    checkpoint("restore_original_moved")
        if not installed:
            if main.exists() or _image_hash(image) != prepared["image_sha256"]:
                raise unavailable()
            self._permission()
            image.rename(main)
            if checkpoint is not None:
                checkpoint("restore_image_installed")
        for path in (self.root, retained, work):
            descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        with closing(
            sqlite3.connect(main.as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as connection:
            lineage = connection.execute(
                "SELECT owner_device,owner_inode FROM database_owner_lineage"
            ).fetchall()
            row = connection.execute(
                "SELECT "
                "generation,execution_id,claim_highwater,expected_jobs,state,sealed,backup_digest "
                "FROM database_restores WHERE restore_id=?",
                (prepared["restore_id"],),
            ).fetchone()
        if lineage != [(prepared["owner_device"], self.selection.lock_inode)]:
            raise unavailable()
        if row != (
            prepared["generation"],
            prepared["execution_id"],
            prepared["claim_highwater"],
            prepared["pending_jobs"],
            "held",
            1,
            prepared["backup_digest"],
        ):
            raise unavailable()
        self._permission()
        return RestoreReceipt(prepared["restore_id"], row[0], row[1], row[2], row[3], row[4], work)

    def finish(
        self, workspace: Path, *, checkpoint: Callable[[str], None] | None = None
    ) -> RestoreReceipt:
        """Repeat only the exact sealed filesystem handoff; never synthesize a new epoch."""
        _private(workspace, directory=True)
        raw = _bytes(workspace / _PREPARED, _MAX_EVIDENCE_BYTES)
        from hfcache.authority_models import decode_json  # noqa: PLC0415 - duplicate-key refusal

        prepared = decode_json(raw)
        if type(prepared) is not dict:
            raise unavailable()
        model = RestorePrepared.model_validate_json(json.dumps(prepared))
        with self._owner(model.owner_device):
            return self._finish_locked(workspace, prepared, checkpoint)

    @staticmethod
    def status(index: ReadIndex, restore_id: str) -> RestoreStatus:
        with index.snapshot() as view:
            rows = view.query(
                "SELECT generation,execution_id,state,current_owned_digest,snapshot_owned_digest "
                "FROM database_restores WHERE restore_id=?",
                (restore_id,),
            )
            counts = view.query(
                "SELECT COUNT(*),COALESCE(SUM(d.disposition='attention'),0) "
                "FROM database_restore_jobs h LEFT JOIN database_restore_decisions d "
                "ON d.restore_id=h.restore_id AND d.job_id=h.job_id "
                "AND d.decision_number=(SELECT MAX(x.decision_number) FROM "
                "database_restore_decisions x "
                "WHERE x.restore_id=h.restore_id AND x.job_id=h.job_id) "
                "WHERE h.restore_id=? AND (d.disposition IS NULL OR d.disposition<>'queued_safe')",
                (restore_id,),
            )
        if len(rows) != 1 or len(counts) != 1:
            raise unavailable()
        row = rows[0]
        return RestoreStatus(
            restore_id,
            row[0],
            row[1],
            row[2],
            counts[0][0],
            counts[0][1],
            row[3] is not None and row[3] == row[4],
        )

    def _artifact_review(
        self,
        index: ReadIndex,
        pins: ExitStack,
        recheck: list[Callable[[], None]],
        *,
        archive_lock: BorrowedExclusiveLock,
    ) -> tuple[bool, dict]:
        """Review each effect under its frozen target while the original global lock is held."""
        from hfcache.errors import HfcacheError  # noqa: PLC0415
        from hfcache.job_target import target_root  # noqa: PLC0415
        from hfcache.job_target_execution import JobTargetGuard, NativeJobTargets  # noqa: PLC0415
        from hfcache.job_target_state import read_target_execution_facts  # noqa: PLC0415
        from hfcache.storage_models import MAX_STORAGE_TARGETS, storage_spec_digest  # noqa: PLC0415

        deadline = time.monotonic() + _RESTORE_SECONDS
        with index.snapshot() as view:
            scopes = view.query(
                "SELECT j.target_id,min(j.job_id),s.specification->>'$.storage_snapshot_digest' "
                "FROM jobs j JOIN job_specifications s USING(job_id) WHERE s.schema_version=2 "
                "AND (j.state!='cancelled' OR EXISTS(SELECT 1 FROM job_attempts a "
                "WHERE a.job_id=j.job_id)) GROUP BY j.target_id,3 ORDER BY j.target_id,3 LIMIT ?",
                (MAX_STORAGE_TARGETS + 1,),
            )
        if not scopes:
            return self._review_layout(
                index,
                "default",
                self.selection.archive_id,
                self.bootstrap.storage.archive_root,
                deadline,
            )
        if len(scopes) > MAX_STORAGE_TARGETS or self.native_storage_policy is None:
            return False, {"kind": "target_custody_unavailable", "metadata_only": True}
        targets = {"default": (self.selection.archive_id, self.bootstrap.storage.archive_root)}
        evidence = []
        target = None
        try:
            native = NativeJobTargets.open(self.bootstrap, self.native_storage_policy)
            if (
                self.barrier is None
                or native.settings.authority_marker != self.barrier.path
                or native.settings.scope.controller_id != self.selection.controller_id
                or native.settings.selection_digest != self._identity_digest
            ):
                raise unavailable()
            for target, job_id, digest in scopes:
                if time.monotonic() >= deadline:
                    raise unavailable()
                facts = read_target_execution_facts(index, job_id)
                spec = facts.spec
                if (spec.target_id, storage_spec_digest(spec)) != (target, digest):
                    raise unavailable()
                root = target_root(self.bootstrap, spec, facts.policy)
                recheck.append(
                    pins.enter_context(
                        JobTargetGuard(native, facts).hold(root, restore_loan=archive_lock)
                    )
                )
                identity = (spec.archive_id, root)
                if targets.setdefault(target, identity) != identity:
                    raise unavailable()
                evidence.append([target, spec.archive_id, spec.spec_version, digest])
            reviews = {}
            for target, (archive_id, root) in targets.items():
                safe, report = self._review_layout(index, target, archive_id, root, deadline)
                if not safe:
                    return False, {**report, "target_id": target}
                reviews[target] = report
        except HfcacheError, OSError, ValueError:
            return False, {
                "kind": "target_custody_unavailable",
                "target_id": target,
                "metadata_only": True,
            }
        return True, {
            "kind": "exact_target_metadata_review",
            "metadata_only": True,
            "targets": reviews,
            "scopes": evidence,
        }

    def _review_layout(  # noqa: PLR0912, PLR0915 - bounded ordered metadata proof
        self, index: ReadIndex, target_id: str, archive_id: str, root: Path, deadline: float
    ) -> tuple[bool, dict]:
        from hfcache.catalog_storage import publication_binding, read_authority  # noqa: PLC0415
        from hfcache.identity import CommitSha, PublicationId  # noqa: PLC0415
        from hfcache.library_state import LibraryState  # noqa: PLC0415
        from hfcache.metadata import MetadataReader, QueryBounds  # noqa: PLC0415
        from hfcache.paths import ArchiveLayout  # noqa: PLC0415
        from hfcache.transactions import read_journal  # noqa: PLC0415

        layout = ArchiveLayout(root)
        reader = MetadataReader(
            layout.root,
            QueryBounds(
                maximum_entries=self.config.collection_max_entries,
                maximum_artifact_bytes=self.config.collection_max_artifact_bytes,
                maximum_total_bytes=self.config.collection_max_total_bytes,
            ),
        )
        digest, publications, journals, configured = hashlib.sha256(), 0, 0, 0

        def observe(value: object) -> None:
            if time.monotonic() >= deadline:
                raise unavailable()
            digest.update(canonical_digest(value).encode())

        try:
            sentinel_raw = reader.read(
                layout.sentinel, maximum_bytes=self.config.collection_max_artifact_bytes
            )
            sentinel = ArchiveSentinel.model_validate_json(sentinel_raw)
            if sentinel.archive_id != archive_id:
                return False, {"kind": "archive_identity_mismatch", "metadata_only": True}
            observe(["archive", hashlib.sha256(sentinel_raw).hexdigest()])
            for spec in layout.required_directories():
                descriptor = reader.open(spec.path, directory=True)
                os.close(descriptor)
            for area in (layout.staging, layout.trash, layout.quarantine, layout.repair_caches):
                if reader.entries(area, missing_ok=False):
                    return False, {"kind": "pending_archive_recovery", "metadata_only": True}
            for entry in reader.entries(layout.transactions, missing_ok=False):
                raw = reader.read(
                    entry.path, maximum_bytes=self.config.collection_max_artifact_bytes
                )
                journal = read_journal(layout, entry.path)
                if journal.unknown or not journal.journal.is_resolved:
                    return False, {"kind": "unresolved_archive_journal", "metadata_only": True}
                observe(["journal", entry.path.name, hashlib.sha256(raw).hexdigest()])
                journals += 1
            library = LibraryState(index, self.bootstrap)
            for config in library.export_authority_projection().repositories:
                repository = layout.repository(config.identity)
                try:
                    reference, reference_digest = read_authority(
                        repository.current_ref, Reference, reader, missing_ok=True
                    )
                except FileNotFoundError:
                    observe(["current", config.type, config.id, None])
                else:
                    if reference.identity != config.identity:
                        raise unavailable()
                    manifest, manifest_digest = publication_binding(
                        layout,
                        config.identity,
                        CommitSha(reference.commit_sha),
                        PublicationId(reference.publication_id),
                        reader=reader,
                    )
                    descriptor = reader.open(
                        repository.instance(
                            CommitSha(reference.commit_sha), PublicationId(reference.publication_id)
                        ),
                        directory=True,
                    )
                    os.close(descriptor)
                    observe(
                        [
                            "current",
                            config.type,
                            config.id,
                            reference_digest,
                            manifest_digest,
                            manifest.publication_id,
                        ]
                    )
                configured += 1
            for (
                job_id,
                evidence_id,
                kind,
                name,
                commit,
                publication,
                expected_digest,
            ) in _reported_publications(index, target_id):
                identity = RepositoryIdentity.of(kind, name)
                manifest, actual_digest = publication_binding(
                    layout, identity, CommitSha(commit), PublicationId(publication), reader=reader
                )
                if expected_digest is None or actual_digest != expected_digest:
                    return False, {"kind": "publication_metadata_mismatch", "metadata_only": True}
                descriptor = reader.open(
                    layout.repository(identity).instance(
                        CommitSha(commit), PublicationId(publication)
                    ),
                    directory=True,
                )
                os.close(descriptor)
                observe(
                    ["job_publication", job_id, evidence_id, actual_digest, manifest.publication_id]
                )
                publications += 1
            return True, {
                "kind": "exact_metadata_review",
                "metadata_only": True,
                "archive_id": sentinel.archive_id,
                "configured_repositories": configured,
                "journals": journals,
                "job_publications": publications,
                "sha256": digest.hexdigest(),
            }
        except Exception as error:
            from hfcache.errors import HfcacheError  # noqa: PLC0415

            if not isinstance(error, (OSError, ValueError, HfcacheError)):
                raise
            return False, {"kind": "missing_or_conflicting_artifact", "metadata_only": True}

    def reconcile(
        self, index: ReadIndex, restore_id: str, *, checkpoint: Callable[[str], None] | None = None
    ) -> RestoreStatus:
        """Release only preserved authority and freshly reviewed safe queued work.

        Older/unavailable current authority or started/unmapped effects retain
        global holds. Historical original results/scopes are never rewritten.
        """
        with ExitStack() as lifetime:
            return self._reconcile(index, restore_id, lifetime, checkpoint)

    def _reconcile(  # noqa: PLR0915 - evidence and release remain one atomic native decision
        self,
        index: ReadIndex,
        restore_id: str,
        lifetime: ExitStack,
        checkpoint: Callable[[str], None] | None,
    ) -> RestoreStatus:
        from hfcache.authority_import import AuthorityImport  # noqa: PLC0415
        from hfcache.authority_models import decode_json  # noqa: PLC0415
        from hfcache.database_backup import _reader  # noqa: PLC0415 - immutable retained image only

        live, barrier, proof, closed = self._permission()
        status = self.status(index, restore_id)
        if status.generation != self.selection.generation or index.root != self.root:
            raise unavailable()
        if status.state == "reconciled":
            return status
        validate_restore_marker(
            index,
            restore_id=restore_id,
            execution_id=status.execution_id,
            generation_id=self.selection.generation,
        )
        from hfcache.storage_sql import (  # noqa: PLC0415 - SQL-only schema witnesses
            has_capacity_jobs,
            has_job_storage,
            has_realization_absences,
            has_scoped_jobs,
            has_storage_provider,
        )

        with index.snapshot() as view:
            storage_owned = has_job_storage(view)
            provider_owned = has_storage_provider(view)
            absences = has_realization_absences(view)
            scoped = has_scoped_jobs(view)
            capacity = has_capacity_jobs(view)
            row = view.query(
                "SELECT maintenance_digest,current_backup_digest,current_owned_digest,"
                "snapshot_owned_digest,evidence_json FROM database_restores WHERE restore_id=?",
                (restore_id,),
            )[0]
            scopes = view.query(
                "SELECT job_id,original_state,intent_digest,state_version "
                "FROM database_restore_jobs WHERE restore_id=? ORDER BY job_id",
                (restore_id,),
            )
        evidence = decode_json(row[4])
        if type(evidence) is not dict:
            raise unavailable()
        current = None
        if row[1] is not None and type(evidence.get("current_bundle")) is str:
            current = verify_backup(
                Path(evidence["current_bundle"]), expected=self.selection, bootstrap=self.bootstrap
            )
            if (
                current.manifest_digest != row[1]
                or current.manifest.maintenance_digest != row[0]
                or authoritative_digest(current.manifest) != row[2]
            ):
                raise unavailable()
        full_graph = current is not None and row[2] == row[3]
        archive_lock = live.borrow_archive_lock()
        archive_path = next(lock.path for lock in live.request.interlocks if lock.role == "archive")
        pins = ExitStack()
        recheck: list[Callable[[], None]] = []

        @lifetime.callback
        def release_pins() -> None:
            # Re-enter on the calling thread. The SQL commit thread borrows the
            # transition mutex independently while the original flock stays held.
            if not recheck:
                return
            try:
                with archive_lock.hold(Path(archive_path)):
                    pins.close()
            finally:
                pins.close()

        with archive_lock.hold(Path(archive_path)):
            artifacts_safe, artifact_evidence = self._artifact_review(
                index, pins, recheck, archive_lock=archive_lock
            )
        artifact_digest = canonical_digest(artifact_evidence)
        now = format_timestamp(datetime.now(UTC))
        decisions = []
        for job_id, original_state, intent, version in scopes:
            safe = False
            if full_graph and artifacts_safe and current is not None and original_state == "queued":
                with closing(
                    _reader(
                        current.bundle / current.manifest.image_name,
                        time.monotonic() + _RESTORE_SECONDS,
                    )
                ) as connection:
                    observed = connection.execute(
                        "SELECT state,intent_digest,state_version,(SELECT "
                        "COUNT(*) FROM job_attempts WHERE job_id=j.job_id) "
                        "FROM jobs j WHERE job_id=?",
                        (job_id,),
                    ).fetchone()
                with index.snapshot() as view:
                    restored = view.query(
                        "SELECT state,intent_digest,state_version,(SELECT "
                        "COUNT(*) FROM job_attempts WHERE job_id=j.job_id) "
                        "FROM jobs j WHERE job_id=?",
                        (job_id,),
                    )
                safe = observed == ("queued", intent, version, 0) and restored == (
                    ("queued", intent, version, 0),
                )
            decisions.append(
                (
                    job_id,
                    "queued_safe" if safe else "attention",
                    {
                        "schema_version": 1,
                        "job_id": job_id,
                        "intent_digest": intent,
                        "kind": "current_authority_queued" if safe else "unresolved_restored_scope",
                        "current_backup_digest": row[1],
                        "artifact_digest": artifact_digest,
                        "metadata_only": True,
                    },
                )
            )
        live, barrier, proof, closed = self._permission()
        phase_proof = canonical_digest([proof, closed, artifact_digest, restore_id, "reconcile"])
        qualification = json.dumps(
            {
                "schema_version": 1,
                "kind": "fresh_external_fence",
                "artifact_digest": artifact_digest,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        with index.snapshot() as view:
            previous_qualification = view.query(
                "SELECT 1 FROM database_restore_qualifications WHERE restore_id=? "
                "AND maintenance_digest=? AND proof_digest=?",
                (restore_id, live.digest, phase_proof),
            )
        units = (
            []
            if previous_qualification
            else [
                Statement(
                    "INSERT INTO database_restore_qualifications VALUES(?,?,?,?,?)",
                    (restore_id, live.digest, phase_proof, qualification, now),
                )
            ]
        )
        for job_id, disposition, data in decisions:
            with index.snapshot() as view:
                number = view.query(
                    "SELECT COALESCE(MAX(decision_number),0)+1 FROM "
                    "database_restore_decisions WHERE restore_id=? AND job_id=?",
                    (restore_id, job_id),
                )[0][0]
            raw = json.dumps(data, sort_keys=True, separators=(",", ":"))
            units.append(
                Statement(
                    "INSERT INTO database_restore_decisions VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        restore_id,
                        job_id,
                        number,
                        disposition,
                        live.digest,
                        phase_proof,
                        hashlib.sha256(raw.encode()).hexdigest(),
                        raw,
                        now,
                    ),
                )
            )
        complete = (
            full_graph
            and artifacts_safe
            and all(disposition == "queued_safe" for _, disposition, _ in decisions)
        )
        if complete:
            authority = AuthorityImport(index, self.bootstrap)
            authority_status = authority.status()
            raw = json.dumps(
                {
                    "schema_version": 1,
                    "kind": "preserved_authority_and_artifacts",
                    "current_backup_digest": row[1],
                    "artifact_review": artifact_evidence,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            units.extend(
                (
                    Statement(
                        "INSERT INTO database_restore_completions VALUES(?,?,?,?,?,?,?,?)",
                        (
                            restore_id,
                            row[1],
                            row[3],
                            artifact_digest,
                            live.digest,
                            phase_proof,
                            raw,
                            now,
                        ),
                    ),
                    Statement(
                        "UPDATE database_restores SET state='reconciled' WHERE restore_id=?",
                        (restore_id,),
                    ),
                )
            )
            units.extend(
                authority.transition_units(
                    live,
                    "selected",
                    expected_generation=self.selection.generation,
                    expected_state_version=authority_status.state_version,
                    expected_transition_id=authority_status.transition_id,
                    proof_digest=proof,
                )
            )
        if checkpoint is not None:
            checkpoint("restore_before_reconcile_commit")
        if complete and recheck:
            with archive_lock.hold(Path(archive_path)):
                for witness in recheck:
                    witness()

        @contextmanager
        def commit() -> Generator[None]:
            with barrier.commit_guard(closed), live.commit_guard(proof):
                yield

        usage = _structural_usage_sql(
            storage_owned=storage_owned,
            provider_owned=provider_owned,
            absences=absences,
            scoped=scoped,
            capacity=capacity,
        )
        units.append(
            Statement(
                "SELECT 1 WHERE (" + usage + ")<=?", (self.limits.max_bytes,), require_rows=True
            )
        )
        index.submit(tuple(units), guard=commit).result()
        return self.status(index, restore_id)
