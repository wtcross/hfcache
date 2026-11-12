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
from concurrent.futures import Future
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Self
from uuid import UUID, uuid4

from hfcache.api.lifecycle import open_directory
from hfcache.authority_schema import AUTHORITY_SCHEMA
from hfcache.database_restore_schema import DATABASE_RESTORE_SCHEMA
from hfcache.errors import HfcacheError, SafetyError
from hfcache.job_attempt_schema import JOB_ATTEMPT_SCHEMA
from hfcache.job_progress_schema import JOB_PROGRESS_SCHEMA
from hfcache.job_recovery_schema import JOB_RECOVERY_SCHEMA
from hfcache.job_schedule_schema import JOB_SCHEDULE_SCHEMA
from hfcache.job_schema import JOB_SCHEMA
from hfcache.library_schema import LIBRARY_SCHEMA
from hfcache.read_health_schema import HEALTH_SCHEMA
from hfcache.read_ingest_schema import INGEST_SCHEMA
from hfcache.read_projection_schema import PROJECTION_SCHEMA
from hfcache.storage import read_mount_table

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from contextlib import AbstractContextManager
    from pathlib import Path

    from hfcache.authority_fencing import TransitionGuard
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
_VISIBILITY_FUNCTIONS = (
    ("index_visible", 1),
    ("index_json_visible", 1),
    ("index_variant_visible", 1),
    ("index_variant_eligible", 2),
)
SQLValue = str | bytes | int | float | None
SQLRow = tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class DatabaseImage:
    path: Path
    size_bytes: int
    sha256: str


class ReadIndexError(SafetyError):
    """Storage uncertainty is retained and classified, never reinitialized."""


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

    def __post_init__(self) -> None:
        if type(self.require_rows) is not bool:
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
    if application != APPLICATION_ID or not 1 <= version <= len(MIGRATIONS):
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
            if number == _OWNER_LINEAGE_VERSION:
                connection.execute(
                    "INSERT INTO database_owner_lineage VALUES(1,?,?)", (owner_device, lock_inode)
                )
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


class ReadSnapshot:
    """Finite query capability, intentionally without writer/connection access."""

    def __init__(
        self, connection: sqlite3.Connection, config: ReadIndexConfig, *, deadline: float
    ) -> None:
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

    def _query(self, sql: str, parameters: tuple[SQLValue, ...]) -> tuple[SQLRow, ...]:
        connection = self._connection
        if connection is None or threading.get_ident() != self._owner_thread:
            raise _failure(unavailable=True)
        self.statements += 1
        if self.statements > MAX_STATEMENTS or time.monotonic() >= self._deadline:
            raise _failure(budget=True)
        found = []
        for row in connection.execute(sql, parameters):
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
        self._mutex = threading.Lock()
        self._close_mutex = threading.Lock()
        self._readers = threading.BoundedSemaphore(config.readers)
        self._idle_readers: list[sqlite3.Connection] = []
        self._active_readers = 0
        self._reader_started: dict[object, float] = {}
        self._queue: queue.Queue[_WriteUnit | None] = queue.Queue(config.writer_queue)
        self._ready: Future[dict[str, object]] = Future()
        self._thread: threading.Thread | None = None
        try:
            self._directory = _local_directory(self.root, archive_root, create=not require_existing)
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
            _validate_inode(os.fstat(self._lock))
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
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

    def _validate_files(self) -> set[str]:
        current = self.root.stat(follow_symlinks=False)
        _validate_inode(current, directory=True)
        held = os.fstat(self._directory)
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
                        lock = os.fstat(self._lock)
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
            if version < _OWNER_LINEAGE_VERSION <= len(MIGRATIONS) and owned:
                proof = _migration_qualification(self._migration_guard)
            connection = sqlite3.connect(
                self.path, isolation_level=None, timeout=self.config.busy_timeout_ms / 1000
            )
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
                    lock_inode=lock_inode,
                    owner_device=str(os.fstat(self._lock).st_dev),
                    checkpoint=checkpoint,
                )
            if len(MIGRATIONS) >= _OWNER_LINEAGE_VERSION:
                _owner_lineage(connection, os.fstat(self._lock))
            if time.monotonic() >= deadline:
                raise _failure(budget=True)  # noqa: TRY301 - classify missed startup deadline
            connection.set_progress_handler(None, 0)
            self._validate_files()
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
                try:
                    if unit.deadline is not None and time.monotonic() >= unit.deadline:
                        raise _failure(budget=True)
                    self._validate_files()
                    self._checkpoint(connection)
                    deadline = time.monotonic() + self.config.query_timeout_ms / 1000
                    if unit.deadline is not None:
                        deadline = min(deadline, unit.deadline)
                    if time.monotonic() >= deadline:
                        raise _failure(budget=True)
                    connection.set_progress_handler(
                        lambda until=deadline: int(time.monotonic() >= until), 1000
                    )
                    with unit.guard() if unit.guard is not None else nullcontext():
                        connection.execute("BEGIN IMMEDIATE")
                        connection.set_authorizer(_write_authorizer)
                        result = ReadSnapshot(connection, self.config, deadline=deadline)
                        rows = []
                        for statement in unit.statements:
                            if time.monotonic() >= deadline:
                                raise _failure(budget=True)
                            statement_rows = result.query(statement.sql, statement.parameters)
                            if statement.require_rows and not statement_rows:
                                raise _failure()
                            rows.extend(statement_rows)
                        connection.set_authorizer(None)
                        if time.monotonic() >= deadline:
                            raise _failure(budget=True)
                        connection.execute("COMMIT")
                    future.set_result(tuple(rows))
                except (sqlite3.Error, HfcacheError, OSError, ValueError, OverflowError) as error:
                    connection.set_authorizer(None)
                    connection.set_progress_handler(None, 0)
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    future.set_exception(
                        _sql_failure(error)
                        if isinstance(error, sqlite3.Error)
                        else (error if isinstance(error, HfcacheError) else _failure())
                    )
                finally:
                    connection.set_authorizer(None)
                    connection.set_progress_handler(None, 0)
            self._validate_files()
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except BaseException as error:  # noqa: BLE001 - never strand accepted futures
            failure = _sql_failure(error) if isinstance(error, sqlite3.Error) else _failure()
            if not self._ready.done():
                self._ready.set_exception(failure)
            if current_future is not None and not current_future.done():
                current_future.set_exception(failure)
            with self._mutex:
                self._closed = True
            while True:
                try:
                    unit = self._queue.get_nowait()
                except queue.Empty:
                    break
                if unit is not None and not unit.future.done():
                    unit.future.set_exception(failure)
        finally:
            if connection is not None:
                connection.close()

    def _checkpoint(self, connection: sqlite3.Connection) -> None:
        wal = self.path.with_name(DATABASE_NAME + "-wal")
        if wal.exists() and wal.stat().st_size >= self.config.wal_limit_bytes:
            held = connection.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            if held[1] != held[2]:
                raise _failure(unavailable=True)
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")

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
    ) -> Future[tuple[SQLRow, ...]]:
        """Controller-only bounded transaction, never worker SQL capability.

        An optional pure guard fences local authority validation through commit.
        It must not perform external I/O or acquire another SQL capability.
        """
        if not isinstance(statements, tuple) or not 1 <= len(statements) <= MAX_STATEMENTS:
            raise _failure(budget=True)
        if deadline is not None and (not math.isfinite(deadline) or time.monotonic() >= deadline):
            raise _failure(budget=True)
        if guard is not None and not callable(guard):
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
                self._queue.put_nowait(_WriteUnit(statements, future, deadline, guard))
            except queue.Full:
                raise _failure(unavailable=True) from None
        return future

    @contextmanager
    def snapshot(self, *, visibility: ReadVisibility | None = None) -> Generator[ReadSnapshot]:
        token = object()
        started = time.monotonic()
        with self._mutex:
            if self._closed or not self._readers.acquire(blocking=False):
                raise _failure(unavailable=True)
            self._active_readers += 1
            self._reader_started[token] = started
            connection = self._idle_readers.pop() if self._idle_readers else None
        reader = None
        reusable = False
        try:
            self._validate_files()
            if connection is None:
                connection = self._new_reader()
            if (
                connection.in_transaction
                or connection.isolation_level is not None
                or connection.row_factory is not None
                or connection.text_factory is not str
                or connection.getconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE) is not True
            ):
                raise _failure()
            if visibility is not None:
                visibility.install(connection)
            deadline = started + self.config.query_timeout_ms / 1000
            connection.set_progress_handler(
                lambda until=deadline: int(time.monotonic() >= until), 1000
            )
            connection.execute("BEGIN")
            connection.set_authorizer(_read_authorizer)
            reader = ReadSnapshot(connection, self.config, deadline=deadline)
            yield reader
            reader._expire()  # noqa: SLF001 - expire authority before native cleanup callbacks
            if time.monotonic() >= deadline:
                raise _failure(budget=True)
            if not reader._failed:  # noqa: SLF001 - this owner returns the private lease
                self._clean_reader(connection)
                reusable = not reader._failed  # noqa: SLF001 - cleanup can refuse reentry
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

    def _new_reader(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path.as_uri() + "?mode=ro",
            uri=True,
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
        connection.set_progress_handler(None, 0)
        connection.set_authorizer(None)
        connection.execute("ROLLBACK")
        for name, arity in _VISIBILITY_FUNCTIONS:
            connection.create_function(name, arity, None)

    def _return_reader(self, connection: sqlite3.Connection | None, *, reusable: bool) -> None:
        if connection is None:
            return
        with self._mutex:
            if reusable and not self._closed:
                self._idle_readers.append(connection)
                return
        try:
            connection.close()
        except BaseException as error:
            # A failed close cannot surrender ownership over an unexplained
            # native handle. Stop admission and retain it for close() to retry.
            with self._mutex:
                self._closed = True
                self._idle_readers.append(connection)
            if isinstance(error, sqlite3.Error):
                raise _sql_failure(error) from None
            if isinstance(error, OSError):
                raise _failure() from None
            raise

    def metrics(self) -> dict[str, int | float]:
        """Bounded local pressure/old-reader observations, never archive health."""
        with self._mutex:
            oldest = min(self._reader_started.values(), default=None)
            return {
                "active_readers": self._active_readers,
                "oldest_reader_seconds": 0.0 if oldest is None else time.monotonic() - oldest,
                "queued_writes": self._queue.qsize(),
            }

    def close(self) -> None:
        with self._close_mutex:
            with self._mutex:
                self._closed = True
            if self._thread is not None and self._thread.is_alive():
                self._queue.put(None)
                self._thread.join()
            with self._mutex:
                if self._active_readers:
                    # Retain idle handles and ownership until all read leases drain.
                    raise _failure(unavailable=True)
            while self._idle_readers:
                connection = self._idle_readers[-1]
                connection.close()
                self._idle_readers.pop()
            with self._mutex:
                for name in ("_lock", "_directory"):
                    descriptor = getattr(self, name)
                    if descriptor >= 0:
                        os.close(descriptor)
                        setattr(self, name, -1)
