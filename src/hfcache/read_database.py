"""One local SQLite write owner and bounded read-only snapshots (INV-024).

Only trusted controller code receives the write capability. A read handle cannot
write, attach another database or run checkpoints. Archive I/O belongs outside
every SQL transaction; neither this module nor its migrations opens the archive.
"""

import fcntl
import hashlib
import json
import math
import os
import queue
import sqlite3
import stat
import threading
import time
from collections import deque
from concurrent.futures import Future
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Self
from uuid import UUID, uuid4

from hfcache.api.lifecycle import StartupOFDLoan, open_directory
from hfcache.authority_owner_loans import OwnerLoanError, _OriginalOFDCustody
from hfcache.authority_schema import AUTHORITY_SCHEMA
from hfcache.database_restore_schema import DATABASE_RESTORE_SCHEMA
from hfcache.errors import HfcacheError, SafetyError
from hfcache.job_attempt_schema import JOB_ATTEMPT_SCHEMA
from hfcache.job_capacity_schema import (
    CAPACITY_SCHEMA,
    PUBLICATION_CAPACITY_SCHEMA,
    capacity_schema_current,
)
from hfcache.job_progress_schema import JOB_PROGRESS_SCHEMA
from hfcache.job_recovery_schema import JOB_RECOVERY_SCHEMA
from hfcache.job_schedule_schema import JOB_SCHEDULE_SCHEMA
from hfcache.job_schema import JOB_SCHEMA
from hfcache.library_schema import LIBRARY_SCHEMA
from hfcache.read_health_schema import HEALTH_SCHEMA
from hfcache.read_ingest_schema import INGEST_SCHEMA
from hfcache.read_projection_schema import PROJECTION_SCHEMA
from hfcache.scoped_job_schema import SCOPED_JOB_SCHEMA, scoped_job_history_current
from hfcache.storage import read_mount_table
from hfcache.storage_job_schema import JOB_STORAGE_SCHEMA, seed_job_storage_scopes
from hfcache.storage_provider_absence_schema import REALIZATION_ABSENCE_SCHEMA
from hfcache.storage_provider_initialization_absence_schema import (
    INITIALIZATION_ABSENCE_SCHEMA,
    provider_evidence_schema_current,
)
from hfcache.storage_provider_physical_schema import PHYSICAL_ID_SCHEMA
from hfcache.storage_provider_schema import STORAGE_PROVIDER_SCHEMA
from hfcache.storage_schema import STORAGE_SCHEMA, seed_storage_adoption
from hfcache.storage_sql import (
    CAPACITY_SCHEMA_VERSION,
    INITIALIZATION_ABSENCE_VERSION,
    PHYSICAL_ID_VERSION,
    PUBLICATION_CAPACITY_VERSION,
    SCOPED_JOB_SCHEMA_VERSION,
    TARGET_JOB_SCHEMA_VERSION,
)
from hfcache.target_identity import MAX_STORAGE_TARGETS
from hfcache.target_job_schema import (
    TARGET_JOB_SCHEMA,
    target_job_schema_current,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable
    from contextlib import AbstractContextManager
    from pathlib import Path

    from hfcache.authority_fencing import TransitionGuard
    from hfcache.authority_guard import AuthorityBarrier
    from hfcache.read_visibility import ReadVisibility
    from hfcache.server_config import ReadIndexConfig

APPLICATION_ID = 0x48464352
MINIMUM_SQLITE = (3, 51, 3)
DATABASE_NAME = "read-index.sqlite"
LOCAL_FILESYSTEMS = frozenset({"ext4", "xfs", "btrfs", "zfs"})
MAX_STATEMENTS = 1000
MAX_SQL_BYTES = 32768
MAX_BATCH_BYTES = 64 * 1024 * 1024
MAX_PARAMETERS = 1000
MAX_BACKUP_BYTES = 8 * 1024 * 1024 * 1024
MAX_BACKUP_SECONDS = 900
_OWNER_LINEAGE_VERSION = 12
_STORAGE_AUTHORITY_VERSION = 13
_JOB_STORAGE_VERSION = 14
_VISIBILITY_FUNCTIONS = (
    ("index_visible", 1),
    ("index_json_visible", 1),
    ("index_variant_visible", 1),
    ("index_variant_eligible", 2),
)
_HEALTH_SQL = (
    "SELECT c.controller_id,c.archive_id,c.projection_generation,g.state,"
    "g.policy_fingerprint,g.curation_fingerprint,g.coverage,g.reconciled_at,"
    "g.inventory_at,g.metadata_at,g.reports_at,g.policy_at,s.observed_at,"
    "coalesce(h.state,'initializing'),json_extract(h.status_json,'$.collection_reason'),"
    "h.observed_at,coalesce(h.health_generation,0),coalesce(p.phase,'idle'),"
    "coalesce(p.heartbeat_generation,0),p.heartbeat_at,coalesce(p.pending_domains_json,'[]'),"
    "p.pending_repository_count,coalesce(p.failed_attempts,0),"
    "coalesce(p.writer_queue_depth,0),p.last_attempt_at,p.last_complete_scan FROM controller c "
    "LEFT JOIN catalog_generations g ON g.catalog_generation=c.projection_generation "
    "AND g.target_id='default' LEFT JOIN target_health h ON h.target_id='default' "
    "LEFT JOIN collector_progress p ON p.target_id='default' "
    "LEFT JOIN storage_observations s ON s.target_id='default' AND s.kind='health' "
    "WHERE c.singleton=1"
)
# SQLite can reprepare a query with a bound LIMIT on every execution. This
# registry ceiling is constant, so keep it in the prepared statement.
_QUALIFIED_HEALTH_FIELDS = """t.target_id,c.archive_id,c.controller_id,t.archive_id,
    coalesce(CASE WHEN t.original THEN c.projection_generation ELSE sel.catalog_generation END,0),
    g.state,g.policy_fingerprint,g.curation_fingerprint,g.coverage,g.reconciled_at,
    g.inventory_at,g.metadata_at,g.reports_at,g.policy_at,s.observed_at,
    coalesce(h.state,'initializing'),json_extract(h.status_json,'$.collection_reason'),
    h.observed_at,coalesce(h.health_generation,0),coalesce(p.phase,'idle'),
    coalesce(p.heartbeat_generation,0),p.heartbeat_at,coalesce(p.pending_domains_json,'[]'),
    p.pending_repository_count,coalesce(p.failed_attempts,0),coalesce(p.writer_queue_depth,0),
    p.last_attempt_at,p.last_complete_scan,
    s.state,s.attempt_at,s.reason,s.observed_at,s.catalog_generation,
    CASE WHEN s.payload_json IS NOT NULL THEN '{}' END,
    CASE WHEN ?2 THEN (SELECT count(*) FROM configuration_audit) END,
    ?3 IS NULL OR EXISTS(SELECT 1 FROM storage_targets WHERE target_id=?3),
    (SELECT o.status FROM storage_target_observations o JOIN storage_target_heads head
        ON head.target_id=o.target_id AND head.spec_version=o.spec_version
        WHERE o.target_id=t.target_id ORDER BY o.observation_number DESC LIMIT 1),
    s.payload_json"""
_QUALIFIED_HEALTH_FROM = """FROM controller c JOIN storage_targets t
LEFT JOIN storage_selected_catalogs sel USING(target_id)
LEFT JOIN catalog_generations g ON g.target_id=t.target_id AND g.catalog_generation=
    CASE WHEN t.original THEN c.projection_generation ELSE sel.catalog_generation END
LEFT JOIN target_health h ON h.target_id=t.target_id
LEFT JOIN collector_progress p ON p.target_id=t.target_id
LEFT JOIN storage_observations s ON s.target_id=t.target_id AND s.kind='health'"""
_QUALIFIED_HEALTH_SQL = f"""SELECT {_QUALIFIED_HEALTH_FIELDS} {_QUALIFIED_HEALTH_FROM}
WHERE c.singleton=1 AND (?1 IS NULL OR t.target_id=?1)
ORDER BY t.target_id LIMIT {MAX_STORAGE_TARGETS + 1}
"""
LOCATOR_FIELDS = """cp.target_id,r.repository_type,r.repository_id,e.commit_sha,e.publication_id,
    e.publication_generation,e.manifest_digest,e.tree,e.manifest_path"""
_EXACT_LOCATOR_SQL = f"""
SELECT {LOCATOR_FIELDS}
FROM catalog_publications cp
JOIN publication_evidence e USING(publication_key,target_id,repository_key)
JOIN repositories r USING(repository_key)
WHERE cp.catalog_generation=?1 AND cp.target_id=?2 AND r.repository_type=?3
    AND r.repository_id=?4 AND e.commit_sha=?5 AND e.publication_id=?6
    AND (?7 IS NULL OR (?7='current' AND cp.is_current=1) OR (?7='retained' AND cp.retained=1))
"""  # noqa: S608 - fixed columns and bound values
# The two sides of the outer join retain separate row and byte charges. A missing
# selected membership leaves every locator column NULL, including evidence from
# a different target or an earlier generation of the same target.
_LOCATOR_WIDTH = 9
_QUALIFIED_EXACT_SQL = f"""SELECT {_QUALIFIED_HEALTH_FIELDS}, {LOCATOR_FIELDS}
{_QUALIFIED_HEALTH_FROM}
LEFT JOIN catalog_publications cp ON cp.catalog_generation=
    CASE WHEN t.original THEN c.projection_generation ELSE sel.catalog_generation END
    AND cp.target_id=t.target_id AND (NOT ?8 OR cp.retained=1) AND cp.publication_key=(
        SELECT ev.publication_key FROM repositories repo JOIN publication_evidence ev
            ON ev.repository_key=repo.repository_key
        WHERE repo.repository_type=?4 AND repo.repository_id=?5 AND ev.target_id=?1
            AND ev.commit_sha=?6 AND ev.publication_id=?7)
LEFT JOIN publication_evidence e ON e.publication_key=cp.publication_key
    AND e.target_id=cp.target_id AND e.repository_key=cp.repository_key
LEFT JOIN repositories r ON r.repository_key=e.repository_key
WHERE c.singleton=1 AND t.target_id=?1
"""  # noqa: S608 - fixed columns and bound values
# Fatal ownership uncertainty must outlive failed constructors and garbage collection.
_UNCLOSED_OWNERS: dict[int, ReadIndex] = {}
_UNCLOSED_OWNERS_LOCK = threading.Lock()
SQLValue = str | bytes | int | float | None
SQLRow = tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class DatabaseImage:
    path: Path
    size_bytes: int
    sha256: str


class ReadIndexError(SafetyError):
    """Storage uncertainty is retained and classified, never reinitialized."""


class ReadIndexOwnerError(OwnerLoanError, ReadIndexError):
    """Observed original SQL FD custody loss, retaining the actual native owner."""


class ReadIndexConstraintError(ReadIndexError):
    """A native integrity or explicit match rejection with a proven unit rollback.

    This private subtype grants no classification to generic HFAPI023 failures,
    failed rollbacks or errors observed after the transaction already committed.
    """


def _failure(*, unavailable: bool = False, budget: bool = False) -> ReadIndexError:
    code = "HFAPI009" if unavailable else ("HFAPI005" if budget else "HFAPI023")
    return ReadIndexError.single("local read index is unavailable or unsafe", code=code)


def _sql_failure(error: sqlite3.Error) -> ReadIndexError:
    name = getattr(error, "sqlite_errorname", "")
    return _failure(
        unavailable=name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")),
        budget=name in {"SQLITE_INTERRUPT", "SQLITE_TOOBIG"},
    )


def require_runtime() -> None:
    # The WAL-reset fix is not present in arbitrary intervening older branches.
    if sqlite3.sqlite_version_info < MINIMUM_SQLITE or sqlite3.threadsafety == 0:
        raise _failure()


@dataclass(frozen=True, slots=True)
class Statement:
    sql: str
    parameters: tuple[SQLValue, ...] = ()
    require_rows: bool = False
    conflict_if_empty: bool = False

    def __post_init__(self) -> None:
        if (
            type(self.require_rows) is not bool
            or type(self.conflict_if_empty) is not bool
            or (self.conflict_if_empty and not self.require_rows)
        ):
            message = "SQL result requirement must be an explicit boolean"
            raise ValueError(message)

    @property
    def size_bytes(self) -> int:
        return len(self.sql.encode()) + sum(
            len(value) if isinstance(value, bytes) else len(str(value).encode())
            for value in self.parameters
        )


@dataclass(frozen=True, slots=True)
class _WriteUnit:
    statements: tuple[Statement, ...]
    future: Future[tuple[SQLRow, ...]]
    deadline: float | None
    guard: Callable[[], AbstractContextManager[None]] | None = None
    before_commit: Callable[[], bool] | None = None


@dataclass(frozen=True, slots=True)
class Migration:
    statements: tuple[str, ...]

    @property
    def checksum(self) -> str:
        raw = json.dumps(self.statements, separators=(",", ":"), ensure_ascii=True).encode()
        return hashlib.sha256(raw).hexdigest()


MIGRATIONS = (
    Migration(
        (
            (
                "CREATE TABLE read_index_schema(version INTEGER PRIMARY KEY, "
                "checksum TEXT NOT NULL) STRICT"
            ),
            (
                "CREATE TABLE controller(singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
                "controller_id TEXT NOT NULL, archive_id TEXT NOT NULL, "
                "lock_inode TEXT NOT NULL, "
                "projection_generation INTEGER NOT NULL DEFAULT 0 "
                "CHECK(projection_generation>=0)) STRICT"
            ),
        )
    ),
    Migration(PROJECTION_SCHEMA),
    Migration(INGEST_SCHEMA),
    Migration(HEALTH_SCHEMA),
    Migration(LIBRARY_SCHEMA),
    Migration(JOB_SCHEMA),
    Migration(JOB_ATTEMPT_SCHEMA),
    Migration(JOB_PROGRESS_SCHEMA),
    Migration(JOB_RECOVERY_SCHEMA),
    Migration(JOB_SCHEDULE_SCHEMA),
    Migration(AUTHORITY_SCHEMA),
    Migration(DATABASE_RESTORE_SCHEMA),
    Migration(STORAGE_SCHEMA),
    Migration(JOB_STORAGE_SCHEMA),
    Migration(STORAGE_PROVIDER_SCHEMA),
    Migration(REALIZATION_ABSENCE_SCHEMA),
    Migration(PHYSICAL_ID_SCHEMA),
    Migration(INITIALIZATION_ABSENCE_SCHEMA),
    Migration(TARGET_JOB_SCHEMA),
    Migration(SCOPED_JOB_SCHEMA),
    Migration(CAPACITY_SCHEMA),
    Migration(PUBLICATION_CAPACITY_SCHEMA),
)


def _validate_inode(info: os.stat_result, *, directory: bool = False) -> None:
    if (
        info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
        or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
        or (not directory and info.st_nlink != 1)
    ):
        raise _failure()


def _local_directory(root: Path, archive_root: Path, *, create: bool = True) -> int:
    """Reject network storage/overlap before creating even an empty local file."""
    if (
        not root.is_absolute()
        or ".." in root.parts
        or root.is_relative_to(archive_root)
        or archive_root.is_relative_to(root)
    ):
        raise _failure()
    try:
        table = read_mount_table()
    except SafetyError:
        raise _failure() from None
    mounts = [entry for entry in table if root.is_relative_to(entry.mount_point)]
    if not mounts:
        raise _failure()
    mount = max(enumerate(mounts), key=lambda item: (len(item[1].mount_point.parts), item[0]))[1]
    if mount.filesystem_type not in LOCAL_FILESYSTEMS or mount.read_only:
        raise _failure()
    parent = open_directory(root.parent)
    try:
        if create:
            try:
                os.mkdir(root.name, mode=0o700, dir_fd=parent)
                os.fsync(parent)
            except FileExistsError:
                pass
        descriptor = os.open(root.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            _validate_inode(os.fstat(descriptor), directory=True)
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor
    finally:
        os.close(parent)


def _disable_close_checkpoint(connection: sqlite3.Connection) -> None:
    flag = sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE
    connection.setconfig(flag, True)  # noqa: FBT003 - positional-only SQLite API
    if connection.getconfig(flag) is not True:
        raise _failure()


def _settings(connection: sqlite3.Connection, config: ReadIndexConfig, *, writer: bool) -> None:
    # Interpolated settings are validated bounded integers, never caller SQL.
    connection.execute(f"PRAGMA busy_timeout={config.busy_timeout_ms}")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA trusted_schema=OFF")
    # SQL sort/hash work must not consult an ambient possibly-network TMPDIR.
    connection.execute("PRAGMA temp_store=MEMORY")
    connection.execute("PRAGMA synchronous=FULL")
    if writer:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA wal_autocheckpoint=0")
    else:
        connection.execute("PRAGMA query_only=ON")
    expected = {"foreign_keys": 1, "synchronous": 2, "busy_timeout": config.busy_timeout_ms}
    expected["trusted_schema"] = 0
    expected["temp_store"] = 2
    expected["wal_autocheckpoint" if writer else "query_only"] = 0 if writer else 1
    if connection.execute("PRAGMA journal_mode").fetchone() != ("wal",) or any(
        connection.execute(f"PRAGMA {key}").fetchone() != (value,)
        for key, value in expected.items()
    ):
        raise _failure()
    connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, config.max_result_bytes)
    connection.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, MAX_SQL_BYTES)
    connection.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)


def _schema_identity(
    connection: sqlite3.Connection,
    *,
    created: bool,
    archive_id: str,
    lock_inode: str,
) -> int:
    application = connection.execute("PRAGMA application_id").fetchone()[0]
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if created:
        table = connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
        if application or version or table is not None:
            raise _failure()
        return 0
    if (
        application != APPLICATION_ID
        or not 1 <= version <= len(MIGRATIONS)
        or not provider_evidence_schema_current(connection, version)
        or not target_job_schema_current(connection, version)
        or not capacity_schema_current(connection, version)
    ):
        raise _failure()
    held = connection.execute("SELECT version,checksum FROM read_index_schema ORDER BY version")
    if held.fetchmany(len(MIGRATIONS) + 1) != [
        (n, migration.checksum) for n, migration in enumerate(MIGRATIONS[:version], 1)
    ]:
        raise _failure()
    identity = connection.execute(
        "SELECT controller_id,archive_id,lock_inode FROM controller WHERE singleton=1"
    ).fetchone()
    if (
        identity is None
        or str(UUID(identity[0])) != identity[0]
        or identity[1] != archive_id
        or identity[2] != lock_inode
    ):
        raise _failure()
    return version


def _migration_qualification(guard: TransitionGuard | None) -> str:
    from hfcache.authority_fencing import TransitionGuard  # noqa: PLC0415

    if not isinstance(guard, TransitionGuard):
        raise _failure()
    return guard.validate()


def _owner_lineage(connection: sqlite3.Connection, original: os.stat_result) -> None:
    lineage = connection.execute(
        "SELECT owner_device,owner_inode FROM database_owner_lineage WHERE singleton=1"
    ).fetchall()
    if lineage != [(str(original.st_dev), str(original.st_ino))]:
        raise _failure()


def _migrate(  # noqa: PLR0913 - actual original owner metadata is not caller intent
    connection: sqlite3.Connection,
    *,
    created: bool,
    archive_id: str,
    archive_root: Path,
    lock_inode: str,
    owner_device: str,
    checkpoint: Callable[[str], None] | None,
) -> None:
    version = _schema_identity(
        connection, created=created, archive_id=archive_id, lock_inode=lock_inode
    )
    for number, migration in enumerate(MIGRATIONS[version:], version + 1):
        connection.execute("BEGIN IMMEDIATE")
        try:
            for sql in migration.statements:
                connection.execute(sql)
            if created and number == 1:
                connection.execute(
                    "INSERT INTO controller(singleton,controller_id,archive_id,lock_inode) "
                    "VALUES(1,?,?,?)",
                    (str(uuid4()), archive_id, lock_inode),
                )
            if number == _STORAGE_AUTHORITY_VERSION:
                seed_storage_adoption(connection, archive_root, archive_id)
            if number == _JOB_STORAGE_VERSION:
                seed_job_storage_scopes(connection)
            if number == _OWNER_LINEAGE_VERSION:
                connection.execute(
                    "INSERT INTO database_owner_lineage VALUES(1,?,?)", (owner_device, lock_inode)
                )
            if number in {
                PHYSICAL_ID_VERSION,
                INITIALIZATION_ABSENCE_VERSION,
                TARGET_JOB_SCHEMA_VERSION,
                SCOPED_JOB_SCHEMA_VERSION,
                CAPACITY_SCHEMA_VERSION,
                PUBLICATION_CAPACITY_VERSION,
            } and (
                not provider_evidence_schema_current(connection, number)
                or not target_job_schema_current(connection, number)
                or not capacity_schema_current(connection, number)
                or connection.execute("PRAGMA foreign_key_check").fetchone() is not None
            ):
                raise _failure()  # noqa: TRY301 - validate within this transactional migration
            connection.execute(
                "INSERT INTO read_index_schema VALUES(?,?)", (number, migration.checksum)
            )
            connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
            connection.execute(f"PRAGMA user_version={number}")
            if checkpoint:
                checkpoint("before_migration_commit")
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
    if connection.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
        raise _failure()


def _read_authorizer(action: int, _first: str | None, second: str | None, *_: object) -> int:
    allowed = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    }
    if action not in allowed or (
        action == sqlite3.SQLITE_FUNCTION
        and second is not None
        and second.casefold() == "load_extension"
    ):
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _write_authorizer(action: int, _first: str | None, second: str | None, *_: object) -> int:
    # Transaction ownership cannot be delegated to one statement in an import unit.
    if action in {
        sqlite3.SQLITE_TRANSACTION,
        sqlite3.SQLITE_SAVEPOINT,
        sqlite3.SQLITE_PRAGMA,
        sqlite3.SQLITE_ATTACH,
        sqlite3.SQLITE_DETACH,
    } or (
        action == sqlite3.SQLITE_FUNCTION
        and second is not None
        and second.casefold() == "load_extension"
    ):
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


class _WriterControlError(RuntimeError):
    """Lost owner-control isolation is fatal, including after an actual COMMIT."""


class _CheckpointRole:
    """Only the original writer thread can issue fixed maintenance PRAGMAs."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection
        self.thread = threading.current_thread()
        self.operation: str | None = None
        self.observed = False
        self.failed = False
        self.active = False
        self.cursor: sqlite3.Cursor | None = None

    def activate(self) -> None:
        if threading.current_thread() is not self.thread or self.active or self.failed:
            self.failed = True
            raise _WriterControlError
        try:
            self.connection.set_authorizer(self.authorize)
        except BaseException as error:
            self.failed = True
            raise _WriterControlError from error
        self.active = True

    def authorize(
        self,
        action: int,
        first: str | None,
        second: str | None,
        database: str | None,
        source: str | None,
    ) -> int:
        if (
            threading.current_thread() is self.thread
            and not self.failed
            and action == sqlite3.SQLITE_PRAGMA
            and first == "wal_checkpoint"
            and self.operation is not None
            and second == self.operation
            and database == "main"
            and source is None
        ):
            self.observed = True
            return sqlite3.SQLITE_OK
        if self.operation is not None:
            self.failed = True
        return sqlite3.SQLITE_DENY

    def _pragma(self, mode: Literal["PASSIVE", "TRUNCATE"], *, fetch: bool) -> SQLRow:
        if (
            threading.current_thread() is not self.thread
            or not self.active
            or self.failed
            or self.operation is not None
            or self.connection.in_transaction
        ):
            self.failed = True
            raise _WriterControlError
        statements = {
            "PASSIVE": "PRAGMA main.wal_checkpoint(PASSIVE)",
            "TRUNCATE": "PRAGMA main.wal_checkpoint(TRUNCATE)",
        }
        self.operation, self.observed = mode, False
        row: SQLRow = ()
        try:
            try:
                self.cursor = self.connection.execute(statements[mode])
                if fetch:
                    row = self.cursor.fetchone()
            except sqlite3.Error as error:
                if not self.observed or self.failed:
                    self.failed = True
                    raise _WriterControlError from error
                raise
            except BaseException as error:
                self.failed = True
                raise _WriterControlError from error
            finally:
                try:
                    self.close_pending_cursor()
                except BaseException as error:
                    self.failed = True
                    raise _WriterControlError from error
            if not self.observed or self.failed:
                self.failed = True
                raise _WriterControlError
            return row
        finally:
            self.operation = None

    def close_pending_cursor(self) -> None:
        # Close-only retry is also safe after the owning writer has joined.
        if self.cursor is not None:
            self.cursor.close()
            self.cursor = None

    def checkpoint(self, *, truncate_only: bool = False) -> None:
        if not truncate_only:
            held = self._pragma("PASSIVE", fetch=True)
            # Preserve the original policy, including BUSY/-1/-1 tuples.
            if held[1] != held[2]:
                raise _failure(unavailable=True)
        # The existing policy does not inspect the TRUNCATE result row.
        self._pragma("TRUNCATE", fetch=False)


class _WriterControl:
    """Keep unit authorization stable; owner controls never enter its SQL cache.

    CPython 3.14 executescript prepares/finalizes directly, without execute's
    statement cache. Explicit autocommit=True prevents its legacy pre-COMMIT.
    Only the fixed owner transaction operation gains temporary permission;
    all other authorizer actions retain the ordinary write-unit policy.
    """

    def __init__(
        self, connection: sqlite3.Connection, *, checkpoint_role: _CheckpointRole | None = None
    ) -> None:
        self.connection = connection
        self._checkpoint_role = checkpoint_role
        self._operation: str | None = None
        self._observed = False
        self._set_authorizer(enabled=True)

    def _set_authorizer(self, *, enabled: bool) -> None:
        try:
            self.connection.set_authorizer(self.authorize if enabled else None)
        except Exception as error:
            # Native callback state is unknown: never recover as a unit error.
            raise _WriterControlError from error

    def authorize(self, action: int, first: str | None, second: str | None, *rest: object) -> int:
        if (
            action == sqlite3.SQLITE_TRANSACTION
            and self._operation is not None
            and first == self._operation
        ):
            self._observed = True
            return sqlite3.SQLITE_OK
        return _write_authorizer(action, first, second, *rest)

    def transaction(self, operation: Literal["BEGIN", "COMMIT", "ROLLBACK"]) -> None:
        if self.connection.autocommit is not True or self._operation is not None:
            raise _WriterControlError
        scripts = {"BEGIN": "BEGIN IMMEDIATE", "COMMIT": "COMMIT", "ROLLBACK": "ROLLBACK"}
        if operation not in scripts:
            raise _WriterControlError
        self._operation = operation
        self._observed = False
        try:
            self.connection.executescript(scripts[operation]).close()
            if not self._observed:
                raise _WriterControlError
        finally:
            self._operation = None

    def qualify(self, deadline: float) -> None:
        # Startup accepts no application DML until all exact owner controls have
        # repeatedly proved uncached authorization on the actual linked runtime.
        try:
            for operation in ("BEGIN", "ROLLBACK", "BEGIN", "COMMIT") * 2:
                if time.monotonic() >= deadline:
                    raise _failure(budget=True)
                self.transaction(operation)
        finally:
            self._set_authorizer(enabled=True)

    def checkpoint(self, *, truncate_only: bool = False) -> None:
        if (
            self.connection.in_transaction
            or self._operation is not None
            or self._checkpoint_role is None
        ):
            raise _WriterControlError
        self._checkpoint_role.checkpoint(truncate_only=truncate_only)


class _ReaderControlError(RuntimeError):
    """The native read-control premise failed; retire this exact handle."""


class _ReaderControl:
    """INV-024: cache only strict reads, never an owner's transaction permission."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection
        self.operation: str | None = None
        self.observed = False
        self.qualified = False
        self.failed = False
        self.visibility_installed = False

    def authorize(self, action: int, first: str | None, second: str | None, *rest: object) -> int:
        if (
            action == sqlite3.SQLITE_TRANSACTION
            and self.operation is not None
            and first == self.operation
        ):
            self.observed = True
            return sqlite3.SQLITE_OK
        return _read_authorizer(action, first, second, *rest)

    def transaction(self, operation: Literal["BEGIN", "COMMIT", "ROLLBACK"]) -> None:
        if self.connection.autocommit is not True or self.operation is not None or self.failed:
            self.failed = True
            raise _ReaderControlError
        scripts = {"BEGIN": "BEGIN", "COMMIT": "COMMIT", "ROLLBACK": "ROLLBACK"}
        if operation not in scripts:
            self.failed = True
            raise _ReaderControlError
        self.operation, self.observed = operation, False
        try:
            self.connection.executescript(scripts[operation]).close()
            if not self.observed:
                raise _ReaderControlError  # noqa: TRY301 - latch native premise loss before retirement
        except BaseException:
            self.failed = True
            raise
        finally:
            self.operation = None

    def qualify(self, deadline: float) -> None:
        try:
            self.connection.set_authorizer(self.authorize)
            for operation in ("BEGIN", "ROLLBACK", "BEGIN", "COMMIT") * 2:
                if time.monotonic() >= deadline:
                    raise _failure(budget=True)  # noqa: TRY301 - qualification shares lease failure latch
                self.transaction(operation)
            # As with writer qualification, expire every probe VM before grant.
            self.connection.set_authorizer(self.authorize)
        except BaseException:
            self.failed = True
            raise
        self.qualified = True


def _check_reader_deadline(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise _failure(budget=True)


def _visible_health_row(row: SQLRow, visibility: ReadVisibility) -> SQLRow:
    # Match the old index_json_visible SQLite predicate, including its generic
    # error classification. Only the bit contributes to the lease's row budget.
    try:
        visible = int(visibility.json_visible(row[-1]))
    except Exception:  # noqa: BLE001 - match SQLite callback error masking for private data
        raise _failure() from None
    return (*row[:-1], visible)


class ReadSnapshot:
    """Finite query capability, intentionally without writer/connection access."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        config: ReadIndexConfig,
        *,
        deadline: float,
        control: _ReaderControl | None = None,
        visibility: ReadVisibility | None = None,
    ) -> None:
        # The writer's original accounting view has no pooled-reader role.
        self._managed_reader = control is not None
        self._control: _ReaderControl | None = control
        self._visibility = visibility
        self._visibility_state: Literal["pending", "installing", "installed", "failed"] = (
            "pending" if visibility is not None else "installed"
        )
        self._connection: sqlite3.Connection | None = connection
        self._owner_thread = threading.get_ident()
        self._failed = False
        self._config = config
        self._deadline = deadline
        self.statements = 0
        self.rows = 0
        self.bytes = 0

    def query(self, sql: str, parameters: tuple[SQLValue, ...] = ()) -> tuple[SQLRow, ...]:
        try:
            return self._query(sql, parameters)
        except BaseException:
            self._failed = True
            raise

    def _checked_connection(self) -> sqlite3.Connection:
        connection, control = self._connection, self._control
        if connection is None or threading.get_ident() != self._owner_thread:
            raise _failure(unavailable=True)
        self.statements += 1
        if self.statements > MAX_STATEMENTS or time.monotonic() >= self._deadline:
            raise _failure(budget=True)
        if self._managed_reader and (
            control is None
            or not control.qualified
            or control.failed
            or control.operation is not None
        ):
            raise _failure()
        if self._visibility_state in {"installing", "failed"}:
            self._visibility_state = "failed"
            raise _failure()
        return connection

    def _health_query(self) -> tuple[SQLRow, ...]:
        """Read current original health through a fixed SELECT with no visibility UDFs."""
        try:
            connection = self._checked_connection()
            return self._fetch(connection, _HEALTH_SQL, ())
        except BaseException:
            self._failed = True
            raise

    def _qualified_health_query(
        self, *, target_id: str | None, desired_target_id: str | None, library_intent: bool
    ) -> tuple[SQLRow, ...]:
        """Return scope evidence with only the visibility bit for private storage JSON."""
        try:
            connection = self._checked_connection()
            visibility = self._visibility
            if visibility is None:
                raise _failure()  # noqa: TRY301 - poison the unsupported lease
            parameters = (target_id, library_intent, desired_target_id)
            with closing(connection.execute(_QUALIFIED_HEALTH_SQL, parameters)) as cursor:
                return self._bounded_rows(_visible_health_row(row, visibility) for row in cursor)
        except BaseException:
            self._failed = True
            raise

    def _qualified_exact_query(  # noqa: PLR0913 - named target and complete immutable identity
        self,
        *,
        target_id: str,
        desired_target_id: str | None,
        library_intent: bool,
        repository_type: str,
        repository_id: str,
        commit_sha: str,
        publication_id: str,
        require_retained: bool = False,
    ) -> tuple[tuple[SQLRow, ...], tuple[SQLRow, ...]]:
        """Read one target and its optional selected publication in one fixed statement."""
        try:
            connection = self._checked_connection()
            visibility = self._visibility
            if visibility is None:
                raise _failure()  # noqa: TRY301 - require the request's visibility cohort
            parameters = (
                target_id,
                library_intent,
                desired_target_id,
                repository_type,
                repository_id,
                commit_sha,
                publication_id,
                require_retained,
            )
            with closing(connection.execute(_QUALIFIED_EXACT_SQL, parameters)) as cursor:
                # The target primary key and complete unique publication key yield at most one row.
                row = cursor.fetchone()
            if row is None:
                return (), ()
            health = self._bounded_rows((_visible_health_row(row[:-_LOCATOR_WIDTH], visibility),))
            locator = row[-_LOCATOR_WIDTH:]
            return health, self._bounded_rows((locator,)) if locator[0] is not None else ()
        except BaseException:
            self._failed = True
            raise

    def _exact_locator_query(  # noqa: PLR0913 - complete immutable identity and membership
        self,
        *,
        generation: int,
        target_id: str,
        repository_type: str,
        repository_id: str,
        commit_sha: str,
        publication_id: str,
        reference_membership: str | None,
    ) -> tuple[SQLRow, ...]:
        """Read one locator for the service's typed visibility check on this lease."""
        try:
            connection = self._checked_connection()
            if self._visibility is None:
                raise _failure()  # noqa: TRY301 - require a captured cohort for the locator check
            parameters = (
                generation,
                target_id,
                repository_type,
                repository_id,
                commit_sha,
                publication_id,
                reference_membership,
            )
            return self._fetch(connection, _EXACT_LOCATOR_SQL, parameters)
        except BaseException:
            self._failed = True
            raise

    def _query(self, sql: str, parameters: tuple[SQLValue, ...]) -> tuple[SQLRow, ...]:
        connection = self._checked_connection()
        if self._visibility_state == "pending":
            control, visibility = self._control, self._visibility
            if control is None or visibility is None:
                raise _failure()
            # Cleanup tracks an attempted install even if callback 1..4 fails.
            control.visibility_installed = True
            self._visibility_state = "installing"
            try:
                visibility.install(connection)
            except BaseException:
                self._visibility_state = "failed"
                raise
            # An installer may swallow a refused recursive query. Never fetch
            # with that partial installation, even after a caught exception.
            if self._visibility_state == "failed":
                raise _failure()
            self._visibility_state = "installed"
            if time.monotonic() >= self._deadline:
                raise _failure(budget=True)
        return self._fetch(connection, sql, parameters)

    def _fetch(
        self, connection: sqlite3.Connection, sql: str, parameters: tuple[SQLValue, ...]
    ) -> tuple[SQLRow, ...]:
        with closing(connection.execute(sql, parameters)) as cursor:
            return self._bounded_rows(cursor)

    def _bounded_rows(self, rows: Iterable[SQLRow]) -> tuple[SQLRow, ...]:
        found = []
        for row in rows:
            self.rows += 1
            self.bytes += sum(
                len(value) if isinstance(value, bytes) else len(str(value).encode())
                for value in row
            )
            if (
                self.rows > self._config.max_result_rows
                or self.bytes > self._config.max_result_bytes
                or time.monotonic() >= self._deadline
            ):
                raise _failure(budget=True)
            found.append(row)
        return tuple(found)

    def _expire(self) -> None:
        self._connection = None
        self._control = None
        self._visibility = None

    def require_generation(self) -> int:
        """Pin a usable generation; an initialized schema is not an empty catalog."""
        rows = self.query("SELECT projection_generation FROM controller WHERE singleton=1")
        if len(rows) != 1 or type(rows[0][0]) is not int or rows[0][0] < 0:
            self._failed = True
            raise _failure()
        generation: int = rows[0][0]
        if generation == 0:
            self._failed = True
            message = "local read index is initializing"
            raise ReadIndexError.single(message, code="HFAPI009")
        return generation


class ReadIndex:
    """Lifespan-owned local database; no archive/Hub/command capability."""

    def __init__(  # noqa: PLR0913, PLR0915 - selected checks precede creating operations
        self,
        config: ReadIndexConfig,
        *,
        archive_root: Path,
        archive_id: str,
        checkpoint: Callable[[str], None] | None = None,
        require_existing: bool = False,
        expected_schema_version: int | None = None,
        migration_guard: TransitionGuard | None = None,
    ) -> None:
        require_runtime()
        if (
            config.profile != "indexed"
            or config.directory is None
            or type(require_existing) is not bool
            or (
                expected_schema_version is not None
                and (
                    not require_existing
                    or type(expected_schema_version) is not int
                    or expected_schema_version != len(MIGRATIONS)
                )
            )
        ):
            raise _failure()
        self.config = config
        self.root = config.directory
        self._archive_root = archive_root
        self._expected_schema_version = expected_schema_version
        self._migration_guard = migration_guard
        self.path = self.root / DATABASE_NAME
        self._directory = -1
        self._lock = -1
        self._database_identity: tuple[int, int] | None = None
        self._closed = False
        self._pid = os.getpid()
        self._owner_mutex = threading.RLock()
        self._owner_custody = _OriginalOFDCustody(self, self.root / ".owner.lock")
        self._owner_loan: OriginalSqlOFDLoan | None = None
        self._owner_binding: tuple[str, str, int, str] | None = None
        self._mutex = threading.Lock()
        self._close_mutex = threading.Lock()
        self._readers = threading.BoundedSemaphore(config.readers)
        self._reader_waiters: deque[threading.Condition] = deque()
        self._reader_initializing = False
        self._idle_readers: list[sqlite3.Connection] = []
        self._reader_controls: dict[sqlite3.Connection, _ReaderControl] = {}
        self._writer_connection: sqlite3.Connection | None = None
        self._checkpoint_connection: sqlite3.Connection | None = None
        self._checkpoint_role: _CheckpointRole | None = None
        self._active_readers = 0
        self._reader_started: dict[object, float] = {}
        self._queue: queue.Queue[_WriteUnit | None] = queue.Queue(config.writer_queue)
        self._ready: Future[dict[str, object]] = Future()
        self._thread: threading.Thread | None = None
        try:
            self._directory = _local_directory(self.root, archive_root, create=not require_existing)
            self._owner_custody.adopt_metadata(self._directory)
            initial_names = self._validate_files()
            if require_existing and not {DATABASE_NAME, ".owner.lock"}.issubset(initial_names):
                raise _failure()  # noqa: TRY301 - selected authority never creates a replacement
            if DATABASE_NAME in initial_names and ".owner.lock" not in initial_names:
                raise _failure()  # noqa: TRY301 - never replace an unexplained owner inode
            self._lock = os.open(
                ".owner.lock",
                os.O_RDWR | os.O_NOFOLLOW | (0 if require_existing else os.O_CREAT),
                0o600,
                dir_fd=self._directory,
            )
            self._owner_custody.adopt_original(self._lock)
            _validate_inode(os.fstat(self._lock))
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._owner_custody.acquired()
            created = False
            names = self._validate_files()
            if DATABASE_NAME not in names and any(name.startswith(DATABASE_NAME) for name in names):
                raise _failure()  # noqa: TRY301 - preserve orphan sidecars before DB creation
            if not require_existing:
                try:
                    descriptor = os.open(
                        DATABASE_NAME,
                        os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                        0o600,
                        dir_fd=self._directory,
                    )
                    created = True
                    os.close(descriptor)
                    os.fsync(self._directory)
                except FileExistsError:
                    pass
            info = os.stat(DATABASE_NAME, dir_fd=self._directory, follow_symlinks=False)
            self._database_identity = (info.st_dev, info.st_ino)
            self._validate_files()
            self._thread = threading.Thread(
                target=self._writer,
                kwargs={"created": created, "archive_id": archive_id, "checkpoint": checkpoint},
                name="hfcache-index-writer",
            )
            self._thread.start()
            self.runtime = self._ready.result()
        except BaseException as error:
            self.close()
            if isinstance(error, (sqlite3.Error, OSError, ValueError)):
                raise _failure() from None
            raise

    @contextmanager
    def _owner_errors(self) -> Generator[None]:
        try:
            yield
        except OwnerLoanError as error:
            if isinstance(error, ReadIndexOwnerError) or error.owner is not self:
                raise
            try:
                self._owner_custody.require_known()  # pure ledger/PID proof only
            except OwnerLoanError:
                raise ReadIndexOwnerError(self) from None
            raise  # healthy selected/binding/business refusal is not owner loss

    def _require_owner_known(self) -> None:
        with self._owner_errors():
            self._owner_custody.require_known()

    @contextmanager
    def borrow_original_owner(
        self, startup: StartupOFDLoan, selection: AuthorityBarrier
    ) -> Generator[OriginalSqlOFDLoan]:
        """Nonclosing actual SQL OFD loan; no complete-context/issuer authority."""
        self._require_owner_known()
        if type(startup) is not StartupOFDLoan or startup.selection is not selection:
            raise OwnerLoanError(self)
        startup.require_known()
        with self._owner_mutex:
            if self._closed or self._owner_loan is not None:
                raise OwnerLoanError(self)
            loan = OriginalSqlOFDLoan(self, startup, selection, _key=_SQL_LOAN_KEY)
            self._owner_loan = loan
        try:
            loan.validate()
            yield loan
            loan.validate()
        finally:
            self._owner_custody.require_process()
            with self._owner_mutex:
                if self._owner_loan is loan:
                    self._owner_loan = None

    def _require_sql_loan(self, loan: OriginalSqlOFDLoan) -> None:
        self._require_owner_known()
        loan.startup.require_known()
        if self._owner_loan is not loan or self._closed:
            raise OwnerLoanError(self)

    def _validate_sql_loan(self, loan: OriginalSqlOFDLoan) -> None:
        with self._owner_errors():
            self._validate_current_sql_loan(loan)

    def _validate_current_sql_loan(self, loan: OriginalSqlOFDLoan) -> None:
        self._require_sql_loan(loan)
        with self._owner_mutex:
            self._require_sql_loan(loan)
            if (
                self._expected_schema_version is None
                or self._thread is None
                or not self._thread.is_alive()
                or not self._ready.done()
            ):
                raise OwnerLoanError(self)
            loan.startup.validate()
            self._owner_custody.prove_original()
            marker = self._owner_custody.selected(loan.selection)
            identity = marker.selection
            if (
                identity is None
                or self._owner_binding
                != (
                    identity.archive_id,
                    identity.controller_id,
                    identity.schema_version,
                    identity.lock_inode,
                )
                or self._expected_schema_version != identity.schema_version
            ):
                raise OwnerLoanError(self)
            # Validate through this same owner's bounded reader; no SQL lease escapes.
            with self.snapshot() as snapshot:
                current = snapshot.query(
                    "SELECT archive_id,controller_id,"
                    "(SELECT MAX(version) FROM read_index_schema),lock_inode "
                    "FROM controller WHERE singleton=1"
                )
                lineage = snapshot.query(
                    "SELECT owner_device,owner_inode FROM database_owner_lineage WHERE singleton=1"
                )
            original = self._owner_custody.identity
            if (
                current != (self._owner_binding,)
                or original is None
                or lineage != ((str(original[0]), str(original[1])),)
            ):
                raise OwnerLoanError(self)
            self._owner_custody.prove_original()
            self._owner_custody.selected(loan.selection)

    def _validate_files(self) -> set[str]:
        with self._owner_errors():
            return self._validate_owned_files()

    def _validate_owned_files(self) -> set[str]:
        self._require_owner_known()
        current = self.root.stat(follow_symlinks=False)
        _validate_inode(current, directory=True)
        held = self._owner_custody.prove_metadata(self._directory)
        if (current.st_dev, current.st_ino) != (held.st_dev, held.st_ino):
            raise _failure()
        allowed = {
            ".owner.lock",
            DATABASE_NAME,
            *(DATABASE_NAME + suffix for suffix in ("-wal", "-shm", "-journal")),
        }
        names = set()
        # scandir duplicates its fd. Separate open descriptions avoid sharing
        # the directory cursor between a reader and the WAL writer.
        descriptor = os.open(
            ".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=self._directory
        )
        try:
            with os.scandir(descriptor) as entries:
                for entry in entries:
                    names.add(entry.name)
                    if entry.name not in allowed:
                        raise _failure()
                    info = entry.stat(follow_symlinks=False)
                    _validate_inode(info)
                    if info.st_dev != held.st_dev:
                        raise _failure()
                    expected = None
                    if entry.name == DATABASE_NAME:
                        expected = self._database_identity
                    elif entry.name == ".owner.lock" and self._lock >= 0:
                        lock = self._owner_custody.prove_metadata(self._lock)
                        expected = (lock.st_dev, lock.st_ino)
                    if expected is not None and (info.st_dev, info.st_ino) != expected:
                        raise _failure()
        finally:
            os.close(descriptor)
        if (self._lock >= 0 and ".owner.lock" not in names) or (
            self._database_identity is not None and DATABASE_NAME not in names
        ):
            raise _failure()
        return names

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _validate_existing(
        self, archive_id: str, lock_inode: str, deadline: float
    ) -> tuple[int, bool]:
        names = self._validate_files()
        wal = DATABASE_NAME + "-wal" in names
        if DATABASE_NAME + "-journal" in names or (DATABASE_NAME + "-shm" in names and not wal):
            raise _failure()
        # Immutable mode is safe only under the owner lock and with no WAL.
        # It avoids even creating empty sidecars while refusing an unknown clean file.
        suffix = "?mode=ro" if wal else "?mode=ro&immutable=1"
        with closing(
            sqlite3.connect(
                self.path.as_uri() + suffix,
                uri=True,
                isolation_level=None,
                timeout=self.config.busy_timeout_ms / 1000,
            )
        ) as connection:
            _disable_close_checkpoint(connection)
            connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            connection.execute("PRAGMA trusted_schema=OFF")
            version = _schema_identity(
                connection, created=False, archive_id=archive_id, lock_inode=lock_inode
            )
            if (
                self._expected_schema_version is not None
                and version != self._expected_schema_version
            ):
                raise _failure()
            if version >= SCOPED_JOB_SCHEMA_VERSION and not scoped_job_history_current(connection):
                raise _failure()
            if version >= _OWNER_LINEAGE_VERSION:
                _owner_lineage(connection, os.fstat(self._lock))
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_schema WHERE type='table' AND name IN "
                    "('configuration_owner','jobs','authority_runs','authority_state')"
                )
            }
            owned = any(
                table in tables and connection.execute(query).fetchone() is not None
                for table, query in (
                    ("configuration_owner", "SELECT 1 FROM configuration_owner LIMIT 1"),
                    ("jobs", "SELECT 1 FROM jobs LIMIT 1"),
                    ("authority_runs", "SELECT 1 FROM authority_runs LIMIT 1"),
                    ("authority_state", "SELECT 1 FROM authority_state LIMIT 1"),
                )
            )
            return version, owned

    def _hold_uncertain_owner(self) -> None:
        with self._mutex:
            self._stop_admission()
        with _UNCLOSED_OWNERS_LOCK:
            _UNCLOSED_OWNERS[id(self)] = self

    def _open_checkpoint_role(
        self, main: sqlite3.Connection, *, archive_id: str, lock_inode: str, deadline: float
    ) -> _CheckpointRole:
        self._validate_files()
        connection = sqlite3.connect(
            self.path.as_uri() + "?mode=rw",
            uri=True,
            isolation_level=None,
            autocommit=True,
            cached_statements=0,
            check_same_thread=False,
            timeout=self.config.busy_timeout_ms / 1000,
        )
        # Record native ownership before any setup can fail. No SQL is exposed
        # to callers; False permits only joined-owner close retry.
        with self._mutex:
            self._checkpoint_connection = connection
        _disable_close_checkpoint(connection)
        connection.set_progress_handler(lambda until=deadline: int(time.monotonic() >= until), 1000)
        try:
            connection.execute(f"PRAGMA busy_timeout={self.config.busy_timeout_ms}")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("PRAGMA temp_store=MEMORY")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA wal_autocheckpoint=0")
            expected_settings = {
                "busy_timeout": self.config.busy_timeout_ms,
                "foreign_keys": 1,
                "trusted_schema": 0,
                "temp_store": 2,
                "synchronous": 2,
                "wal_autocheckpoint": 0,
            }
            if connection.execute("PRAGMA journal_mode").fetchone() != ("wal",) or any(
                connection.execute(f"PRAGMA {key}").fetchone() != (value,)
                for key, value in expected_settings.items()
            ):
                raise _failure()
            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, self.config.max_result_bytes)
            connection.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, MAX_SQL_BYTES)
            connection.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
            version = _schema_identity(
                connection, created=False, archive_id=archive_id, lock_inode=lock_inode
            )
            if version != len(MIGRATIONS):
                raise _failure()
            if version >= _OWNER_LINEAGE_VERSION:
                _owner_lineage(connection, os.fstat(self._lock))
            expected = main.execute(
                "SELECT controller_id FROM controller WHERE singleton=1"
            ).fetchone()
            if (
                connection.execute(
                    "SELECT controller_id FROM controller WHERE singleton=1"
                ).fetchone()
                != expected
            ):
                raise _failure()
            if time.monotonic() >= deadline:
                raise _failure(budget=True)
            self._validate_files()
        finally:
            # Never park an expired startup deadline on the maintenance role.
            connection.set_progress_handler(None, 0)
        role = _CheckpointRole(connection)
        with self._mutex:
            self._checkpoint_role = role
        role.activate()
        return role

    def _close_writer_handles(self) -> None:
        # Only the writer uses this path. A caller may retry maintenance.close
        # after join, but MAIN's native thread policy remains unchanged.
        for name in ("_checkpoint_connection", "_writer_connection"):
            with self._mutex:
                connection = getattr(self, name)
            if connection is None:
                continue
            try:
                if name == "_checkpoint_connection" and self._checkpoint_role is not None:
                    self._checkpoint_role.close_pending_cursor()
                connection.close()
            except BaseException:  # noqa: BLE001 - final drain must retain every uncertain native handle
                self._hold_uncertain_owner()
            else:
                with self._mutex:
                    setattr(self, name, None)
                    if name == "_checkpoint_connection":
                        self._checkpoint_role = None

    def _writer(  # noqa: PLR0912, PLR0915 - single owner covers startup, commit and fatal drain
        self, *, created: bool, archive_id: str, checkpoint: Callable[[str], None] | None
    ) -> None:
        connection = None
        current_future = None
        try:
            deadline = time.monotonic() + self.config.startup_timeout_ms / 1000
            lock_inode = str(os.fstat(self._lock).st_ino)
            version, owned = (
                (0, False) if created else self._validate_existing(archive_id, lock_inode, deadline)
            )
            proof = None
            if version < len(MIGRATIONS) and owned:
                proof = _migration_qualification(self._migration_guard)
            connection = sqlite3.connect(
                self.path,
                isolation_level=None,
                autocommit=True,
                timeout=self.config.busy_timeout_ms / 1000,
            )
            with self._mutex:
                self._writer_connection = connection
            _disable_close_checkpoint(connection)
            connection.set_progress_handler(
                lambda until=deadline: int(time.monotonic() >= until), 1000
            )
            connection.execute("PRAGMA trusted_schema=OFF")
            _schema_identity(
                connection, created=created, archive_id=archive_id, lock_inode=lock_inode
            )
            with (
                self._migration_guard.commit_guard(proof)
                if self._migration_guard is not None and proof is not None
                else nullcontext()
            ):
                _settings(connection, self.config, writer=True)
                _migrate(
                    connection,
                    created=created,
                    archive_id=archive_id,
                    archive_root=self._archive_root,
                    lock_inode=lock_inode,
                    owner_device=str(os.fstat(self._lock).st_dev),
                    checkpoint=checkpoint,
                )
            if len(MIGRATIONS) >= _OWNER_LINEAGE_VERSION:
                _owner_lineage(connection, os.fstat(self._lock))
            checkpoint_role = self._open_checkpoint_role(
                connection, archive_id=archive_id, lock_inode=lock_inode, deadline=deadline
            )
            control = _WriterControl(connection, checkpoint_role=checkpoint_role)
            control.qualify(deadline)
            if time.monotonic() >= deadline:
                raise _failure(budget=True)  # noqa: TRY301 - classify missed startup deadline
            connection.set_progress_handler(None, 0)
            self._validate_files()
            controller_id = connection.execute(
                "SELECT controller_id FROM controller WHERE singleton=1"
            ).fetchone()[0]
            self._owner_binding = (archive_id, controller_id, len(MIGRATIONS), lock_inode)
            self._ready.set_result(
                {
                    "sqlite_version": sqlite3.sqlite_version,
                    "sqlite_source_id": connection.execute("SELECT sqlite_source_id()").fetchone()[
                        0
                    ],
                    "journal_mode": "wal",
                    "foreign_keys": 1,
                    "synchronous": 2,
                    "busy_timeout_ms": self.config.busy_timeout_ms,
                    "wal_autocheckpoint": 0,
                    "checkpoint_on_close": False,
                    "temp_store": 2,
                    "schema_version": len(MIGRATIONS),
                    "controller_id": connection.execute(
                        "SELECT controller_id FROM controller"
                    ).fetchone()[0],
                }
            )
            while (unit := self._queue.get()) is not None:
                future = unit.future
                current_future = future
                if not future.set_running_or_notify_cancel():
                    continue
                unit_transaction = False
                required_match_missing = False
                try:
                    if unit.deadline is not None and time.monotonic() >= unit.deadline:
                        raise _failure(budget=True)
                    self._validate_files()
                    self._checkpoint(control)
                    deadline = time.monotonic() + self.config.query_timeout_ms / 1000
                    if unit.deadline is not None:
                        deadline = min(deadline, unit.deadline)
                    if time.monotonic() >= deadline:
                        raise _failure(budget=True)
                    connection.set_progress_handler(
                        lambda until=deadline: int(time.monotonic() >= until), 1000
                    )
                    with unit.guard() if unit.guard is not None else nullcontext():
                        control.transaction("BEGIN")
                        unit_transaction = True
                        result = ReadSnapshot(connection, self.config, deadline=deadline)
                        rows = []
                        for statement in unit.statements:
                            if time.monotonic() >= deadline:
                                raise _failure(budget=True)
                            statement_rows = result.query(statement.sql, statement.parameters)
                            if statement.require_rows and not statement_rows:
                                required_match_missing = statement.conflict_if_empty
                                raise _failure()
                            rows.extend(statement_rows)
                        if unit.before_commit is not None and unit.before_commit() is not True:
                            required_match_missing = True
                            raise _failure()
                        if time.monotonic() >= deadline:
                            raise _failure(budget=True)
                        control.transaction("COMMIT")
                        unit_transaction = False
                    future.set_result(tuple(rows))
                except (sqlite3.Error, HfcacheError, OSError, ValueError, OverflowError) as error:
                    connection.set_progress_handler(None, 0)
                    rolled_back = False
                    if connection.in_transaction:
                        control.transaction("ROLLBACK")
                        rolled_back = True
                    if (
                        unit_transaction
                        and rolled_back
                        and (isinstance(error, sqlite3.IntegrityError) or required_match_missing)
                    ):
                        failure = ReadIndexConstraintError.single(
                            "local read index write was rejected and rolled back", code="HFAPI023"
                        )
                    else:
                        # A callback cannot carry another unit's rollback witness
                        # across this unit's commit or ownership boundary.
                        failure = (
                            _sql_failure(error)
                            if isinstance(error, sqlite3.Error)
                            else (
                                error
                                if isinstance(error, HfcacheError)
                                and not isinstance(error, ReadIndexConstraintError)
                                else _failure()
                            )
                        )
                    future.set_exception(failure)
                finally:
                    connection.set_progress_handler(None, 0)
            self._validate_files()
            control.checkpoint(truncate_only=True)
        except BaseException as error:  # noqa: BLE001 - never strand accepted futures
            failure = _sql_failure(error) if isinstance(error, sqlite3.Error) else _failure()
            if not self._ready.done():
                self._ready.set_exception(failure)
            if current_future is not None and not current_future.done():
                current_future.set_exception(failure)
            with self._mutex:
                self._stop_admission()
            while True:
                try:
                    unit = self._queue.get_nowait()
                except queue.Empty:
                    break
                if unit is not None and not unit.future.done():
                    unit.future.set_exception(failure)
        finally:
            self._close_writer_handles()

    def _checkpoint(self, control: _WriterControl) -> None:
        role = self._checkpoint_role
        if role is None or not role.active or role.failed:
            raise _WriterControlError
        wal = self.path.with_name(DATABASE_NAME + "-wal")
        if wal.exists() and wal.stat().st_size >= self.config.wal_limit_bytes:
            control.checkpoint()

    def backup(  # noqa: PLR0912, PLR0915 - one owner retains source/destination through durable copy
        self,
        destination: Path,
        *,
        deadline: float | None = None,
        checkpoint: Callable[[str], None] | None = None,
    ) -> DatabaseImage:
        """INV-025 explicit bounded native backup; a partial image is preserved.

        The image is not a sealed authoritative backup until its caller verifies
        all metadata/proofs and commits its protected manifest. This method never
        replaces a destination or stops the source writer.
        """
        self._require_owner_known()
        started = time.monotonic()
        until = started + MAX_BACKUP_SECONDS if deadline is None else deadline
        if (
            not math.isfinite(until)
            or not started < until <= started + MAX_BACKUP_SECONDS
            or not destination.is_absolute()
            or destination.is_relative_to(self.root)
            or destination.is_relative_to(self._archive_root)
            or ".." in destination.parts
        ):
            raise _failure(budget=True)
        if not self._readers.acquire(blocking=False):
            raise _failure(unavailable=True)
        token = object()
        with self._mutex:
            if self._closed:
                self._readers.release()
                raise _failure(unavailable=True)
            self._active_readers += 1
            self._reader_started[token] = started
        source = target = None
        directory = descriptor = -1
        try:
            self._validate_files()
            directory = _local_directory(destination.parent, self._archive_root)
            descriptor = os.open(
                destination.name,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=directory,
            )
            original = os.fstat(descriptor)
            os.fsync(directory)
            source = self._new_reader()
            source.execute("BEGIN")
            # Establish the snapshot before backup_init while writes continue.
            source.execute("SELECT controller_id FROM controller WHERE singleton=1").fetchone()
            pages = source.execute("PRAGMA page_count").fetchone()[0]
            page_size = source.execute("PRAGMA page_size").fetchone()[0]
            if pages * page_size > MAX_BACKUP_BYTES:
                raise _failure(budget=True)
            target = sqlite3.connect(destination, isolation_level=None)

            def progress(_status: int, _remaining: int, _total: int) -> None:
                if time.monotonic() >= until:
                    raise _failure(budget=True)
                if checkpoint is not None:
                    checkpoint("backup_progress")

            if checkpoint is not None:
                checkpoint("backup_started")
            source.backup(target, pages=128, progress=progress, sleep=0.005)
            target.close()
            target = None
            if checkpoint is not None:
                checkpoint("backup_copied")
            digest = hashlib.sha256()
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
                    if time.monotonic() >= until:
                        raise _failure(budget=True)
            final = os.fstat(descriptor)
            linked = os.stat(destination.name, dir_fd=directory, follow_symlinks=False)
            if (
                (final.st_dev, final.st_ino) != (original.st_dev, original.st_ino)
                or (linked.st_dev, linked.st_ino) != (original.st_dev, original.st_ino)
                or final.st_size > MAX_BACKUP_BYTES
            ):
                raise _failure()
            _validate_inode(final)
            os.fsync(descriptor)
            os.fsync(directory)
            self._validate_files()
            with self._mutex:
                if self._closed:
                    raise _failure(unavailable=True)
            if checkpoint is not None:
                checkpoint("backup_fsynced")
            return DatabaseImage(destination, final.st_size, digest.hexdigest())
        except sqlite3.Error as error:
            raise _sql_failure(error) from None
        except OSError:
            raise _failure() from None
        finally:
            try:
                if target is not None:
                    target.close()
                if source is not None:
                    source.close()
            finally:
                for descriptor_value in (descriptor, directory):
                    if descriptor_value >= 0:
                        os.close(descriptor_value)
                with self._mutex:
                    self._active_readers -= 1
                    self._reader_started.pop(token)
                self._readers.release()

    def submit(
        self,
        statements: tuple[Statement, ...],
        *,
        deadline: float | None = None,
        guard: Callable[[], AbstractContextManager[None]] | None = None,
        before_commit: Callable[[], bool] | None = None,
    ) -> Future[tuple[SQLRow, ...]]:
        """Controller-only bounded transaction, never worker SQL capability.

        An optional pure guard fences local authority validation through commit.
        The optional predicate runs after all statements and immediately before
        COMMIT. A false result is a conflict only after a successful rollback.
        Both callbacks must be local and acquire no other SQL capability.
        """
        self._require_owner_known()
        if not isinstance(statements, tuple) or not 1 <= len(statements) <= MAX_STATEMENTS:
            raise _failure(budget=True)
        if deadline is not None and (not math.isfinite(deadline) or time.monotonic() >= deadline):
            raise _failure(budget=True)
        if (guard is not None and not callable(guard)) or (
            before_commit is not None and not callable(before_commit)
        ):
            raise _failure()
        size = 0
        for statement in statements:
            if (
                not isinstance(statement, Statement)
                or type(statement.sql) is not str
                or type(statement.parameters) is not tuple
                or len(statement.sql.encode()) > MAX_SQL_BYTES
                or len(statement.parameters) > MAX_PARAMETERS
            ):
                raise _failure(budget=True)
            if any(
                type(value) not in {str, bytes, int, float, type(None)}
                or (type(value) is int and not -(2**63) <= value < 2**63)
                or (type(value) is float and not math.isfinite(value))
                for value in statement.parameters
            ):
                raise _failure(budget=True)
            size += statement.size_bytes
        if size > MAX_BATCH_BYTES:
            raise _failure(budget=True)
        future: Future[tuple[SQLRow, ...]] = Future()
        with self._mutex:
            if self._closed:
                raise _failure(unavailable=True)
            try:
                self._queue.put_nowait(
                    _WriteUnit(statements, future, deadline, guard, before_commit)
                )
            except queue.Full:
                raise _failure(unavailable=True) from None
        return future

    @contextmanager
    def snapshot(  # noqa: PLR0912, PLR0915 - one owner grants/expires/retires each native lease
        self, *, visibility: ReadVisibility | None = None
    ) -> Generator[ReadSnapshot]:
        self._require_owner_known()
        token = object()
        started = time.monotonic()
        with self._mutex:
            if self._closed or not self._readers.acquire(blocking=False):
                raise _failure(unavailable=True)
            self._active_readers += 1
            self._reader_started[token] = started
            waiter = None
            connection = None
            if self._idle_readers and not self._reader_waiters:
                connection = self._idle_readers.pop()
            else:
                waiter = threading.Condition(self._mutex)
                self._reader_waiters.append(waiter)
        reader = None
        reusable = False
        try:
            deadline = started + self.config.query_timeout_ms / 1000
            checkout = (
                self._cold_reader_setup(waiter, deadline)
                if waiter is not None
                else nullcontext(connection)
            )
            with checkout as checked_out:
                connection = checked_out
                self._validate_files()
                self._check_reader_admission(deadline)
                fresh = connection is None
                if connection is None:
                    connection = self._new_reader()
                if (
                    connection.autocommit is not True
                    or connection.in_transaction
                    or connection.isolation_level is not None
                    or connection.row_factory is not None
                    or connection.text_factory is not str
                    or connection.getconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE) is not True
                ):
                    raise _failure()
                connection.set_progress_handler(
                    lambda until=deadline: int(time.monotonic() >= until), 1000
                )
                if fresh:
                    control = _ReaderControl(connection)
                    with self._mutex:
                        self._reader_controls[connection] = control
                    control.qualify(deadline)
                else:
                    with self._mutex:
                        control = self._reader_controls.get(connection)
                    if (
                        control is None
                        or not control.qualified
                        or control.failed
                        or control.visibility_installed
                    ):
                        raise _failure()
                _check_reader_deadline(deadline)
                control.transaction("BEGIN")
            reader = ReadSnapshot(
                connection, self.config, deadline=deadline, control=control, visibility=visibility
            )
            self._check_reader_admission(deadline)
            yield reader
            reader._expire()  # noqa: SLF001 - expire authority before native cleanup callbacks
            _check_reader_deadline(deadline)
            if not reader._failed:  # noqa: SLF001 - this owner returns the private lease
                self._clean_reader(connection)
                reusable = not reader._failed  # noqa: SLF001 - cleanup can refuse reentry
        except _ReaderControlError:
            raise _failure() from None
        except sqlite3.Error as error:
            raise _sql_failure(error) from None
        except OSError:
            raise _failure() from None
        finally:
            if reader is not None:
                reader._expire()  # noqa: SLF001 - only the lease owner expires its capability
            try:
                self._return_reader(connection, reusable=reusable)
            finally:
                with self._mutex:
                    self._active_readers -= 1
                    self._reader_started.pop(token)
                self._readers.release()

    def _check_reader_admission(self, deadline: float) -> None:
        with self._mutex:
            if self._closed:
                raise _failure(unavailable=True)
            _check_reader_deadline(deadline)

    def _stop_admission(self) -> None:
        # The owner holds _mutex. Failed native ownership and ordinary close both
        # refuse queued callers immediately; active transactions retain their drain.
        self._closed = True
        for waiter in self._reader_waiters:
            waiter.notify()

    def _wake_reader(self) -> None:
        # Only the oldest admitted waiter can claim a returned handle or initialize one.
        if self._reader_waiters and (self._idle_readers or not self._reader_initializing):
            self._reader_waiters[0].notify()

    @contextmanager
    def _cold_reader_setup(
        self, waiter: threading.Condition, deadline: float
    ) -> Generator[sqlite3.Connection | None]:
        with self._mutex:
            try:
                while True:
                    if self._closed:
                        raise _failure(unavailable=True)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise _failure(budget=True)
                    if self._reader_waiters[0] is waiter:
                        if self._idle_readers:
                            connection = self._idle_readers.pop()
                            break
                        if not self._reader_initializing:
                            self._reader_initializing = True
                            connection = None
                            break
                    if not waiter.wait(remaining):
                        raise _failure(budget=True)
            finally:
                self._reader_waiters.remove(waiter)
                self._wake_reader()
        try:
            yield connection
        finally:
            if connection is None:
                with self._mutex:
                    self._reader_initializing = False
                    self._wake_reader()

    def _new_reader(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path.as_uri() + "?mode=ro",
            uri=True,
            autocommit=True,
            isolation_level=None,
            timeout=self.config.busy_timeout_ms / 1000,
            check_same_thread=False,
        )
        try:
            _disable_close_checkpoint(connection)
            _settings(connection, self.config, writer=False)
        except BaseException:
            self._return_reader(connection, reusable=False)
            raise
        return connection

    def _clean_reader(self, connection: sqlite3.Connection) -> None:
        with self._mutex:
            control = self._reader_controls.get(connection)
        if control is None or not control.qualified or control.failed:
            raise _failure()
        connection.set_progress_handler(None, 0)
        control.transaction("ROLLBACK")
        if control.visibility_installed:
            for name, arity in _VISIBILITY_FUNCTIONS:
                connection.create_function(name, arity, None)
            control.visibility_installed = False

    def _return_reader(self, connection: sqlite3.Connection | None, *, reusable: bool) -> None:
        if connection is None:
            return
        with self._mutex:
            if reusable and not self._closed:
                self._idle_readers.append(connection)
                self._wake_reader()
                return
        try:
            connection.close()
        except BaseException as error:
            # A failed close cannot surrender ownership over an unexplained
            # native handle. Stop admission and retain it for close() to retry.
            with self._mutex:
                self._stop_admission()
                self._idle_readers.append(connection)
            if isinstance(error, sqlite3.Error):
                raise _sql_failure(error) from None
            if isinstance(error, OSError):
                raise _failure() from None
            raise
        with self._mutex:
            self._reader_controls.pop(connection, None)

    def metrics(self) -> dict[str, int | float]:
        """Bounded local pressure/old-reader observations, never archive health."""
        self._owner_custody.require_process()
        with self._mutex:
            oldest = min(self._reader_started.values(), default=None)
            return {
                "active_readers": self._active_readers,
                "oldest_reader_seconds": 0.0 if oldest is None else time.monotonic() - oldest,
                "queued_writes": self._queue.qsize(),
            }

    def close(self) -> None:
        with self._owner_errors():
            self._close_current_owner()

    def _close_current_owner(self) -> None:
        self._owner_custody.require_process()
        with self._owner_mutex:
            if self._owner_loan is not None:
                self._owner_custody.retain()
                raise OwnerLoanError(self)
            self._close_owned()

    def _close_owned(self) -> None:
        with self._close_mutex:
            with self._mutex:
                self._stop_admission()
            if self._thread is not None and self._thread.is_alive():
                self._queue.put(None)
                self._thread.join()
            with self._mutex:
                if self._active_readers:
                    # Retain idle handles and ownership until all read leases drain.
                    raise _failure(unavailable=True)
            with self._mutex:
                main = self._writer_connection
                maintenance = self._checkpoint_connection
            if maintenance is not None:
                try:
                    if self._checkpoint_role is not None:
                        self._checkpoint_role.close_pending_cursor()
                    maintenance.close()
                except BaseException as error:
                    self._hold_uncertain_owner()
                    if isinstance(error, sqlite3.Error):
                        raise _sql_failure(error) from None
                    if isinstance(error, OSError):
                        raise _failure() from None
                    raise
                with self._mutex:
                    self._checkpoint_connection = None
                    self._checkpoint_role = None
            if main is not None:
                # Even a wrapper that raised after native close leaves unknown
                # MAIN state. Never retry on the caller's thread or unlock it.
                self._hold_uncertain_owner()
                raise _failure()
            while self._idle_readers:
                connection = self._idle_readers[-1]
                connection.close()
                self._idle_readers.pop()
                with self._mutex:
                    self._reader_controls.pop(connection, None)
            # Retain SQL/native owner after observed FD uncertainty; no numeric retry.
            self._require_owner_known()
            if self._directory >= 0:
                descriptor, self._directory = self._directory, -1
                self._owner_custody.retire_metadata(descriptor)
            if self._lock >= 0:
                self._lock = -1
                self._owner_custody.close_original()
            with _UNCLOSED_OWNERS_LOCK:
                _UNCLOSED_OWNERS.pop(id(self), None)


_SQL_LOAN_KEY = object()


class OriginalSqlOFDLoan:
    """A registered nonclosing original SQL owner loan, not SQL issuer proof."""

    def __init__(
        self,
        owner: ReadIndex,
        startup: StartupOFDLoan,
        selection: AuthorityBarrier,
        *,
        _key: object,
    ) -> None:
        if _key is not _SQL_LOAN_KEY or type(owner) is not ReadIndex:
            raise OwnerLoanError(owner)
        self._owner, self._startup, self._selection = owner, startup, selection

    @property
    def owner(self) -> ReadIndex:
        return self._owner

    @property
    def startup(self) -> StartupOFDLoan:
        return self._startup

    @property
    def selection(self) -> AuthorityBarrier:
        return self._selection

    @property
    def descriptor(self) -> int:
        self.require_known()
        return self._owner._lock  # noqa: SLF001 - exact nonclosing original descriptor

    def require_known(self) -> None:
        self._owner._require_sql_loan(self)  # noqa: SLF001 - exact native registry join

    def validate(self) -> None:
        self._owner._validate_sql_loan(self)  # noqa: SLF001 - original owner validates its loan
