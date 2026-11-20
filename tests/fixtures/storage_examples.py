"""Real SQLite storage authority fixtures; no archive/provider or SQL mock."""

import sqlite3
import threading
from concurrent.futures import Future
from contextlib import contextmanager, nullcontext
from typing import cast

from hfcache.config import ApplicationConfig
from hfcache.errors import HfcacheError
from hfcache.library_state import LibraryState
from hfcache.read_database import MIGRATIONS, ReadIndex, ReadIndexConstraintError, ReadIndexError
from hfcache.storage_models import StorageProviderPolicy
from hfcache.storage_schema import STORAGE_SCHEMA, seed_storage_adoption
from tests.fixtures import examples
from tests.unit.test_library_state import ADMIN

NOW = "2026-11-14T00:00:00.000000Z"
OTHER_ARCHIVE = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d"


def policy():
    return StorageProviderPolicy.model_validate(
        {
            "schema_version": 1,
            "version": 1,
            "managed_mount_base": "/var/lib/hfcache/targets",
            "original_binding_id": "original",
            "bindings": [
                {
                    "binding_id": name,
                    "name": name,
                    "nfs": {
                        "server": "nas.lab.cross.solutions",
                        "export": export,
                        "mount_options": ["hard", "nodev", "noexec", "nosuid", "rw"],
                    },
                    "capacity_domain": "same-nas",
                    "capacity_policy_version": 1,
                }
                for name, export in (
                    ("original", "/archive-original"),
                    ("second", "/archive-second"),
                    ("third", "/archive-third"),
                )
            ],
        }
    )


class SQLiteIndex:
    """Thin actual-SQLite owner interface for transaction/native constraint tests.

    This is not ReadIndex lifecycle/process acceptance. Production integration
    separately exercises that owner; these tests prove actual schema semantics.
    """

    def __init__(self, path):
        self.connection = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.execute("PRAGMA recursive_triggers=ON")
        self.connection.execute("PRAGMA trusted_schema=OFF")
        self.mutex = threading.RLock()

    @property
    def index(self) -> ReadIndex:
        """The service borrows only the snapshot/submit surface implemented here."""
        return cast("ReadIndex", self)

    def query(self, sql, parameters=()):
        return tuple(self.connection.execute(sql, parameters).fetchall())

    @contextmanager
    def snapshot(self):
        with self.mutex:
            yield self

    def submit(self, statements, *, guard=None, before_commit=None):
        future = Future()
        with self.mutex:
            unit_transaction = False
            try:
                with guard() if guard else nullcontext():
                    self.connection.execute("BEGIN IMMEDIATE")
                    unit_transaction = True
                    results = []
                    for statement in statements:
                        rows = self.query(statement.sql, statement.parameters)
                        if statement.require_rows and not rows:
                            message = "required rows absent"
                            raise sqlite3.IntegrityError(message)
                        results.extend(rows)
                    if before_commit is not None and before_commit() is not True:
                        message = "final condition rejected"
                        raise sqlite3.IntegrityError(message)
                    self.connection.execute("COMMIT")
                    unit_transaction = False
                future.set_result(tuple(results))
            except (sqlite3.Error, HfcacheError) as error:
                rollback_proven = False
                if self.connection.in_transaction:
                    try:
                        self.connection.execute("ROLLBACK")
                    except sqlite3.Error:
                        rollback_proven = False
                    else:
                        rollback_proven = unit_transaction and not self.connection.in_transaction
                if isinstance(error, HfcacheError) and rollback_proven:
                    future.set_exception(error)
                    return future
                kind = (
                    ReadIndexConstraintError
                    if isinstance(error, sqlite3.IntegrityError) and rollback_proven
                    else ReadIndexError
                )
                future.set_exception(
                    kind.single("native storage transaction refused", code="HFAPI023")
                )
        return future


def bootstrap(root):
    return ApplicationConfig.model_validate(
        {
            "schema_version": 1,
            "storage": {"archive_root": str(root), "archive_id": examples.ARCHIVE_ID},
            "repositories": [{"type": "model", "id": examples.REPOSITORY_ID}],
        }
    )


def legacy(path, config, *, initialize=True):
    owner = SQLiteIndex(path)
    connection = owner.connection
    for number, migration in enumerate(MIGRATIONS[:12], 1):
        for sql in migration.statements:
            connection.execute(sql)
        if number == 1:
            connection.execute(
                "INSERT INTO controller VALUES(1,?,?,'100',0)",
                ("11111111-1111-4111-8111-111111111111", examples.ARCHIVE_ID),
            )
        connection.execute(
            "INSERT INTO read_index_schema VALUES(?,?)", (number, migration.checksum)
        )
    if initialize:
        LibraryState(cast("ReadIndex", owner), config).initialize(ADMIN)
    return owner


def migrate(owner, config):
    connection = owner.connection
    connection.execute("BEGIN IMMEDIATE")
    try:
        for sql in STORAGE_SCHEMA:
            connection.execute(sql)
        seed_storage_adoption(connection, config.storage.archive_root, config.storage.archive_id)
        connection.execute("INSERT INTO read_index_schema VALUES(13,?)", ("a" * 64,))
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    return owner
