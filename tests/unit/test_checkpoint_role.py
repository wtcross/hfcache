"""INV-024/025: checkpoint authority never expires main unit authorization."""

import fcntl
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import hfcache.read_database as database
from hfcache.read_database import ReadIndexError, Statement
from hfcache.server_config import ReadIndexConfig
from tests.unit.test_read_database_pool import _open


def tracked_connections(monkeypatch):
    native = sqlite3.connect
    connections = []

    class Tracked(sqlite3.Connection):
        main: bool = False
        installations: int = 0
        removals: int = 0
        authorizations: list[tuple[object, ...]]
        checkpoints: list[str]

        def set_authorizer(self, authorizer_callback):
            if isinstance(getattr(authorizer_callback, "__self__", None), database._WriterControl):
                self.main = True
            if self.main:
                self.installations += 1
                self.removals += authorizer_callback is None
            if authorizer_callback is None:
                return super().set_authorizer(authorizer_callback)

            def counted(*arguments):
                self.authorizations.append(arguments[:3])
                return authorizer_callback(*arguments)

            return super().set_authorizer(counted)

        def execute(self, sql, *args, **kwargs):
            if sql.startswith(("PRAGMA wal_checkpoint", "PRAGMA main.wal_checkpoint")):
                self.checkpoints.append(sql)
            return super().execute(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        if str(args[0]).endswith("?mode=ro") or "immutable=1" in str(args[0]):
            return native(*args, **kwargs)
        result = native(*args, **kwargs, factory=Tracked)
        result.authorizations = []
        result.checkpoints = []
        connections.append(result)
        return result

    monkeypatch.setattr(sqlite3, "connect", connect)
    return connections


def test_real_threshold_checkpoint_keeps_main_policy_and_prepared_dml(tmp_path, monkeypatch):
    connections = tracked_connections(monkeypatch)
    with _open(tmp_path, wal_limit_bytes=1_048_576) as index:
        main = next(connection for connection in connections if connection.main)
        index.submit(
            (Statement("CREATE TABLE checkpoint_blob(body BLOB NOT NULL) STRICT"),)
        ).result(5)
        index.submit(
            (Statement("CREATE TABLE checkpoint_probe(value INTEGER NOT NULL) STRICT"),)
        ).result(5)
        update = Statement("INSERT INTO checkpoint_probe(value) VALUES(?)", (1,))
        index.submit((update,)).result(5)
        installations = main.installations
        index.submit((Statement("INSERT INTO checkpoint_blob VALUES(zeroblob(1100000))"),)).result(
            5
        )
        before = len(main.authorizations)
        index.submit((update,)).result(5)
        updates = [row for row in main.authorizations[before:] if row[0] == sqlite3.SQLITE_INSERT]
        assert any(connection.checkpoints for connection in connections)
        assert main.installations == installations
        assert main.removals == 0
        assert updates == []
        with pytest.raises(ReadIndexError):
            index.submit((Statement("PRAGMA wal_checkpoint(PASSIVE)"),)).result(5)


def test_swallowed_reentry_then_native_error_stops_without_another_request(tmp_path, monkeypatch):
    native = sqlite3.connect
    armed = False

    class FailedCheckpoint(sqlite3.Connection):
        role = None

        def set_authorizer(self, authorizer_callback):
            owner = getattr(authorizer_callback, "__self__", None)
            if isinstance(owner, database._CheckpointRole):
                self.role = owner
            return super().set_authorizer(authorizer_callback)

        def execute(self, sql, *args, **kwargs):
            cursor = super().execute(sql, *args, **kwargs)
            if armed and "wal_checkpoint(PASSIVE)" in sql and self.role is not None:
                cursor.close()
                with pytest.raises(database._WriterControlError):
                    self.role._pragma("PASSIVE", fetch=True)
                message = "owned native error after swallowed reentry"
                raise sqlite3.OperationalError(message)
            return cursor

    def connect(*args, **kwargs):
        return native(*args, **kwargs, factory=FailedCheckpoint)

    monkeypatch.setattr(sqlite3, "connect", connect)
    with _open(tmp_path, wal_limit_bytes=1_048_576) as index:
        index.submit((Statement("CREATE TABLE held(body BLOB NOT NULL) STRICT"),)).result(5)
        index.submit((Statement("INSERT INTO held VALUES(zeroblob(1100000))"),)).result(5)
        armed = True
        with pytest.raises(ReadIndexError):
            index.submit((Statement("SELECT 1"),)).result(5)
        owner = index._thread
        assert owner is not None
        owner.join(2)
        assert not owner.is_alive()
        assert index._closed


@pytest.mark.parametrize(
    ("held", "failure", "truncated"),
    [
        ((0, 5, 5), None, True),
        ((1, -1, -1), None, True),
        ((1, 5, 2), "HFAPI009", False),
        (None, "HFAPI023", False),
    ],
)
def test_native_checkpoint_tuple_and_sql_error_policy_is_unchanged(
    tmp_path, monkeypatch, held, failure, truncated
):
    native = sqlite3.connect
    armed = False
    operations = []
    closed = []

    class NativeResult(sqlite3.Cursor):
        mode = ""

        def fetchone(self):
            assert self.mode != "TRUNCATE", "TRUNCATE status remains deliberately unread"
            super().fetchone()
            return held

        def close(self):
            closed.append(self.mode)
            return super().close()

    class Results(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if armed and sql.startswith("PRAGMA main.wal_checkpoint"):
                mode = "PASSIVE" if "PASSIVE" in sql else "TRUNCATE"
                operations.append(mode)
                cursor = self.cursor(factory=NativeResult)
                cursor.mode = mode
                cursor.execute(sql, *args, **kwargs)
                if held is None:
                    cursor.close()
                    message = "owned native checkpoint error after authorization"
                    raise sqlite3.OperationalError(message)
                return cursor
            return super().execute(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        return native(*args, **kwargs, factory=Results)

    monkeypatch.setattr(sqlite3, "connect", connect)
    with _open(tmp_path, wal_limit_bytes=1_048_576) as index:
        index.submit((Statement("CREATE TABLE held(body BLOB NOT NULL) STRICT"),)).result(5)
        index.submit((Statement("INSERT INTO held VALUES(zeroblob(1100000))"),)).result(5)
        armed = True
        try:
            future = index.submit((Statement("SELECT 17"),))
            if failure:
                with pytest.raises(ReadIndexError) as refused:
                    future.result(5)
                assert refused.value.problems[0].code == failure
            else:
                assert future.result(5) == ((17,),)
        finally:
            armed = False
        assert operations == (["PASSIVE", "TRUNCATE"] if truncated else ["PASSIVE"])
        assert closed == operations
        assert index._thread is not None
        assert index._thread.is_alive()
        assert index.submit((Statement("SELECT 19"),)).result(5) == ((19,),)


def test_maintenance_setup_is_existing_file_bound_and_fully_read_back(tmp_path, monkeypatch):
    native, activate = sqlite3.connect, database._CheckpointRole.activate
    configuration = []
    observed = []
    handlers = []
    checkpoint_calls = []

    class Settings(sqlite3.Connection):
        maintenance = False

        def set_progress_handler(self, progress_handler, n=0):
            if self.maintenance:
                handlers.append((progress_handler, n))
            return super().set_progress_handler(progress_handler, n)

        def execute(self, sql, *args, **kwargs):
            if self.maintenance and "wal_checkpoint" in sql:
                checkpoint_calls.append(sql)
            return super().execute(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        result = native(*args, **kwargs, factory=Settings)
        if str(args[0]).endswith("?mode=rw"):
            result.maintenance = True
            configuration.append((args[0], kwargs.copy()))
        return result

    def inspect(role):
        connection = role.connection
        observed.append(
            {
                key: connection.execute(f"PRAGMA {key}").fetchone()
                for key in (
                    "journal_mode",
                    "busy_timeout",
                    "foreign_keys",
                    "trusted_schema",
                    "temp_store",
                    "synchronous",
                    "wal_autocheckpoint",
                )
            }
        )
        assert connection.getconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE) is True
        assert connection.getlimit(sqlite3.SQLITE_LIMIT_ATTACHED) == 0
        assert connection.getlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH) == database.MAX_SQL_BYTES
        assert checkpoint_calls == []
        assert handlers[-1] == (None, 0)
        activate(role)

    monkeypatch.setattr(sqlite3, "connect", connect)
    monkeypatch.setattr(database._CheckpointRole, "activate", inspect)
    with _open(tmp_path, busy_timeout_ms=47) as index:
        uri, options = configuration[0]
        assert uri == index.path.as_uri() + "?mode=rw"
        assert options == {
            "uri": True,
            "isolation_level": None,
            "autocommit": True,
            "cached_statements": 0,
            "check_same_thread": False,
            "timeout": 0.047,
        }
        assert observed == [
            {
                "journal_mode": ("wal",),
                "busy_timeout": (47,),
                "foreign_keys": (1,),
                "trusted_schema": (0,),
                "temp_store": (2,),
                "synchronous": (2,),
                "wal_autocheckpoint": (0,),
            }
        ]
        assert handlers[0][0] is not None
        assert handlers[0][1] == 1000
        assert index._checkpoint_role is not None


def test_maintenance_startup_uses_original_deadline_and_closes_failed_handle(tmp_path, monkeypatch):
    original = database.ReadIndex._open_checkpoint_role
    owners = []

    def expired(owner, main, *, archive_id, lock_inode, deadline):
        owners.append(owner)
        return original(
            owner, main, archive_id=archive_id, lock_inode=lock_inode, deadline=time.monotonic() - 1
        )

    monkeypatch.setattr(database.ReadIndex, "_open_checkpoint_role", expired)
    with pytest.raises(ReadIndexError) as refused:
        _open(tmp_path)
    assert refused.value.problems[0].code == "HFAPI005"
    assert owners[0]._writer_connection is None
    assert owners[0]._checkpoint_connection is None
    assert owners[0]._lock == -1
    assert id(owners[0]) not in database._UNCLOSED_OWNERS


@pytest.mark.parametrize("fault", ["lineage", "schema", "controller", "settings", "missing"])
def test_maintenance_startup_refuses_native_identity_or_configuration_fault(
    tmp_path, monkeypatch, fault
):
    original = database.ReadIndex._open_checkpoint_role
    native = sqlite3.connect
    owners = []

    class FaultySettings(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if fault == "settings" and sql == "PRAGMA foreign_keys=ON":
                sql = "PRAGMA foreign_keys=OFF"
            return super().execute(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        if str(args[0]).endswith("?mode=rw"):
            return native(*args, **kwargs, factory=FaultySettings)
        return native(*args, **kwargs)

    def corrupt(owner, main, *, archive_id, lock_inode, deadline):
        owners.append(owner)
        if fault == "lineage":
            main.execute("UPDATE database_owner_lineage SET owner_inode='0'")
        elif fault == "schema":
            main.execute("PRAGMA user_version=0")
        elif fault == "controller":
            archive_id = "00000000-0000-4000-8000-000000000000"
        elif fault == "missing":
            owner.path.rename(owner.path.with_suffix(".preserved"))
        return original(
            owner, main, archive_id=archive_id, lock_inode=lock_inode, deadline=deadline
        )

    monkeypatch.setattr(sqlite3, "connect", connect)
    monkeypatch.setattr(database.ReadIndex, "_open_checkpoint_role", corrupt)
    with pytest.raises(ReadIndexError) as refused:
        _open(tmp_path)
    assert refused.value.problems[0].code == "HFAPI023"
    assert owners[0]._writer_connection is None
    assert owners[0]._checkpoint_connection is None
    assert owners[0]._lock == -1
    assert id(owners[0]) not in database._UNCLOSED_OWNERS
    if fault == "missing":
        assert not owners[0].path.exists()  # mode=rw never recreates the missing authority.


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "BEGIN",
        "PRAGMA query_only=OFF",
        "PRAGMA main.wal_checkpoint(RESTART)",
        "PRAGMA temp.wal_checkpoint(PASSIVE)",
        "CREATE TABLE forbidden(value)",
    ],
)
def test_fixed_maintenance_authority_denies_arbitrary_sql(tmp_path, monkeypatch, sql):
    activate = database._CheckpointRole.activate
    observed = []

    def inspect(role):
        activate(role)
        with pytest.raises(sqlite3.DatabaseError):
            role.connection.execute(sql)
        observed.append(role.failed)

    monkeypatch.setattr(database._CheckpointRole, "activate", inspect)
    with _open(tmp_path) as index:
        assert observed == [False]
        assert index.submit((Statement("SELECT 23"),)).result(5) == ((23,),)


def test_cross_thread_maintenance_sql_is_refused_and_owner_stops(tmp_path):
    with _open(tmp_path) as index:
        role = index._checkpoint_role
        assert role is not None
        assert role.thread is not threading.current_thread()
        with pytest.raises(database._WriterControlError):
            role._pragma("PASSIVE", fetch=True)
        with pytest.raises(ReadIndexError):
            index.submit((Statement("SELECT 29"),)).result(5)
        assert index._thread is not None
        index._thread.join(2)
        assert not index._thread.is_alive()
        assert index._closed


@pytest.mark.parametrize("error_type", [sqlite3.OperationalError, OSError])
@pytest.mark.parametrize("after_native", [False, True])
def test_caller_maintenance_close_error_is_typed_and_retains_ownership(
    tmp_path, monkeypatch, error_type, after_native
):
    native = sqlite3.connect
    armed = False

    class CloseFailure(sqlite3.Connection):
        maintenance = False

        def close(self):
            if armed and self.maintenance:
                if after_native:
                    super().close()
                message = "owned close result uncertainty"
                raise error_type(message)
            return super().close()

    def connect(*args, **kwargs):
        connection = native(*args, **kwargs, factory=CloseFailure)
        connection.maintenance = str(args[0]).endswith("?mode=rw")
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect)
    index = _open(tmp_path)
    armed = True
    try:
        with pytest.raises(ReadIndexError) as refused:
            index.close()
        assert refused.value.problems[0].code == "HFAPI023"
        assert index._closed
        assert index._writer_connection is None
        assert index._checkpoint_connection is not None
        assert database._UNCLOSED_OWNERS[id(index)] is index
        descriptor = os.open(index.root / ".owner.lock", os.O_RDWR)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(descriptor)
    finally:
        armed = False
        index.close()
    assert index._checkpoint_connection is None
    assert id(index) not in database._UNCLOSED_OWNERS
    with _open(tmp_path) as reopened:
        assert reopened.submit((Statement("SELECT 31"),)).result(5) == ((31,),)


@pytest.mark.parametrize("after_native", [False, True])
def test_failed_checkpoint_cursor_close_keeps_handle_until_joined_retry(
    tmp_path, monkeypatch, after_native
):
    native = sqlite3.connect
    armed = False

    class UncertainCursor(sqlite3.Cursor):
        def close(self):
            if armed:
                if after_native:
                    super().close()
                message = "owned checkpoint cursor close uncertainty"
                raise sqlite3.OperationalError(message)
            return super().close()

    class CursorOwner(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if armed and sql == "PRAGMA main.wal_checkpoint(PASSIVE)":
                return self.cursor(factory=UncertainCursor).execute(sql, *args, **kwargs)
            return super().execute(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        return native(*args, **kwargs, factory=CursorOwner)

    monkeypatch.setattr(sqlite3, "connect", connect)
    index = _open(tmp_path, wal_limit_bytes=1_048_576)
    index.submit((Statement("CREATE TABLE held(body BLOB NOT NULL) STRICT"),)).result(5)
    index.submit((Statement("INSERT INTO held VALUES(zeroblob(1100000))"),)).result(5)
    armed = True
    try:
        with pytest.raises(ReadIndexError):
            index.submit((Statement("SELECT 37"),)).result(5)
        with pytest.raises(ReadIndexError) as refused:
            index.close()
        assert refused.value.problems[0].code == "HFAPI023"
        assert index._thread is not None
        assert not index._thread.is_alive()
        assert index._checkpoint_role is not None
        assert index._checkpoint_role.cursor is not None
        assert index._checkpoint_connection is not None
        assert database._UNCLOSED_OWNERS[id(index)] is index
    finally:
        armed = False
        index.close()
    assert index._checkpoint_role is None
    assert index._checkpoint_connection is None
    assert index._lock == -1
    assert id(index) not in database._UNCLOSED_OWNERS


_GC_ARCHIVE_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"

# No owner object crosses a process boundary. The competitor starts with no
# inherited application handles, opens an independent lock description, and
# invokes the real constructor against the exact owned database.
_GC_COMPETITOR = r"""
import errno
import fcntl
import hashlib
import json
import os
import sys
from pathlib import Path

root, workspace = map(Path, sys.argv[1:3])
archive_id, expected_sha = sys.argv[3:5]
expected_lock = tuple(map(int, sys.argv[5:7]))
sys.path.insert(0, str(root / "src"))
import hfcache.read_database as database
from hfcache.server_config import ReadIndexConfig

source = Path(database.__file__).resolve()
assert source == root / "src/hfcache/read_database.py"
assert hashlib.sha256(source.read_bytes()).hexdigest() == expected_sha
lock_path = workspace / "index/.owner.lock"
descriptor = os.open(lock_path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
try:
    facts = os.fstat(descriptor)
    assert (facts.st_dev, facts.st_ino) == expected_lock
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        assert error.errno in {errno.EACCES, errno.EAGAIN}
    else:
        raise AssertionError("independent process acquired unresolved owner lock")
finally:
    os.close(descriptor)

config = ReadIndexConfig.model_validate(
    {"profile": "indexed", "directory": str(workspace / "index")}
)
try:
    replacement = database.ReadIndex(
        config,
        archive_root=workspace / "archive",
        archive_id=archive_id,
        require_existing=True,
        expected_schema_version=len(database.MIGRATIONS),
    )
except database.ReadIndexError as error:
    assert error.problems[0].code == "HFAPI023"
else:
    replacement.close()
    raise AssertionError("second owner started while unresolved owner was held")
print(json.dumps({"pid": os.getpid(), "lock_refused": True,
                  "constructor_refused": True, "source": str(source),
                  "source_sha256": expected_sha}))
"""

_GC_CHILD = r"""
import gc
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import weakref
from pathlib import Path

root, workspace = map(Path, sys.argv[1:3])
mode, archive_id, expected_sha, competitor_source = sys.argv[3:7]
assert mode in {"main_before_native_close", "main_after_native_close", "maintenance"}
sys.path.insert(0, str(root / "src"))
import hfcache.read_database as database
from hfcache.server_config import ReadIndexConfig

source = Path(database.__file__).resolve()
assert source == root / "src/hfcache/read_database.py"
assert hashlib.sha256(source.read_bytes()).hexdigest() == expected_sha
assert not database._UNCLOSED_OWNERS
state = {"allow_maintenance_close": False, "activation_faults": 0,
         "main_native_closed": False, "close_calls": [], "connect_options": {}}
native_connect = sqlite3.connect


def discard_exception_graph(error):
    # Remove all traceback/context/cause links, including native wrapper frames.
    # No exception or frame is retained by this helper after it returns.
    pending, seen = [error], set()
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        pending.extend((current.__cause__, current.__context__))
        current.__traceback__ = None
        current.__cause__ = None
        current.__context__ = None


def close_call_facts(connection):
    # Return scalar facts only; never retain the temporary owner/handle here.
    owner = state["owner_ref"]()
    assert owner is not None
    thread = owner._thread
    return {"role": connection.role, "thread": threading.get_ident(),
            "creator_thread": connection.creator_thread,
            "writer_alive": thread is not None and thread.is_alive(),
            "close_mutex_held": owner._close_mutex.locked()}


class FaultedConnection(sqlite3.Connection):
    role = "other"
    creator_thread = -1

    def set_authorizer(self, callback):
        if (self.role == "maintenance"
                and isinstance(getattr(callback, "__self__", None), database._CheckpointRole)):
            # This is the actual native-installation boundary called by
            # _CheckpointRole.activate, after schema migration/role setup.
            assert threading.get_ident() == self.creator_thread
            state["activation_faults"] += 1
            raise sqlite3.OperationalError("owned checkpoint activation fault")
        return super().set_authorizer(callback)

    def close(self):
        if self.role not in {"main", "maintenance"}:
            return super().close()
        state["close_calls"].append(close_call_facts(self))
        if self.role == "main" and mode != "maintenance":
            assert threading.get_ident() == self.creator_thread
            # Native state is inspected only on the creator thread, before
            # deliberately withholding the close acknowledgement.
            assert self.in_transaction is False
            if mode == "main_after_native_close":
                super().close()
                state["main_native_closed"] = True
                try:
                    self.in_transaction
                except sqlite3.ProgrammingError:
                    pass
                else:
                    raise AssertionError("native main close did not close its handle")
            raise sqlite3.OperationalError("owned unknown main close result")
        if (self.role == "maintenance" and mode == "maintenance"
                and not state["allow_maintenance_close"]):
            raise sqlite3.OperationalError("owned persistent maintenance close fault")
        result = super().close()
        if self.role == "main":
            state["main_native_closed"] = True
        return result


def connect(*args, **kwargs):
    target = str(args[0])
    role = "maintenance" if target.endswith("?mode=rw") else "main"
    connection = native_connect(*args, **kwargs, factory=FaultedConnection)
    connection.role = role
    connection.creator_thread = threading.get_ident()
    state[role + "_ref"] = weakref.ref(connection)
    state["connect_options"][role] = {
        "check_same_thread": kwargs.get("check_same_thread", True),
        "cached_statements": kwargs.get("cached_statements", 128),
        "uri": kwargs.get("uri", False), "target": target,
    }
    return connection


class CapturedIndex(database.ReadIndex):
    def __new__(cls, *args, **kwargs):
        owner = super().__new__(cls)
        state["owner_ref"] = weakref.ref(owner)
        state["owner_id"] = id(owner)
        return owner


sqlite3.connect = connect
config = ReadIndexConfig.model_validate(
    {"profile": "indexed", "directory": str(workspace / "index")}
)


def construct_without_returning_owner():
    try:
        CapturedIndex(config, archive_root=workspace / "archive", archive_id=archive_id)
    except database.ReadIndexError as error:
        assert error.problems[0].code == "HFAPI023"
        discard_exception_graph(error)
    else:
        raise AssertionError("faulted constructor unexpectedly returned an owner")


def discard_retained_future_tracebacks():
    owner = state["owner_ref"]()
    assert owner is not None
    assert owner._thread is not None and not owner._thread.is_alive()
    # CPython Thread.run discards its bound target on exit. The caller also
    # clears the Future's retained exception, so neither can stand in for the
    # required process registry hold during the following garbage collection.
    assert getattr(owner._thread, "_target", None) is None
    failure = owner._ready.exception(timeout=0)
    assert failure is not None
    discard_exception_graph(failure)


def assert_strong_hold():
    owner = state["owner_ref"]()
    connection = state[("maintenance" if mode == "maintenance" else "main") + "_ref"]()
    assert owner is not None and connection is not None
    assert database._UNCLOSED_OWNERS.get(state["owner_id"]) is owner
    assert list(database._UNCLOSED_OWNERS) == [state["owner_id"]]
    assert owner._closed and owner._thread is not None and not owner._thread.is_alive()
    assert owner._lock >= 0 and owner._directory >= 0
    if mode == "maintenance":
        assert owner._writer_connection is None
        assert owner._checkpoint_connection is connection
    else:
        assert owner._writer_connection is connection
        assert owner._checkpoint_connection is None
    try:
        owner.submit((database.Statement("SELECT 1"),))
    except database.ReadIndexError as error:
        assert error.problems[0].code == "HFAPI009"
        discard_exception_graph(error)
    else:
        raise AssertionError("unresolved owner admitted new SQL")
    held = os.fstat(owner._lock)
    path = os.stat(workspace / "index/.owner.lock", follow_symlinks=False)
    assert (held.st_dev, held.st_ino) == (path.st_dev, path.st_ino)
    image = os.stat(owner.path, follow_symlinks=False)
    return {"owner_id": id(owner), "lock_device": held.st_dev, "lock_inode": held.st_ino,
            "database_device": image.st_dev, "database_inode": image.st_ino,
            "owner_and_native_weakrefs_survived": True, "admission_closed": True}


def close_again_while_faulted():
    owner = state["owner_ref"]()
    assert owner is not None
    try:
        owner.close()
    except database.ReadIndexError as error:
        assert error.problems[0].code == "HFAPI023"
        discard_exception_graph(error)
    else:
        raise AssertionError("unresolved close incorrectly released ownership")


construct_without_returning_owner()
assert state["activation_faults"] == 1
assert state["connect_options"]["main"]["check_same_thread"] is True
assert state["connect_options"]["maintenance"]["check_same_thread"] is False
assert state["connect_options"]["maintenance"]["cached_statements"] == 0
discard_retained_future_tracebacks()
# At each collect boundary, application-level test state contains only
# identifiers, immutable facts and weakrefs: no owner/connection/exception local.
gc.collect()
initial = assert_strong_hold()
before_retry = len(state["close_calls"])
close_again_while_faulted()
discard_retained_future_tracebacks()
gc.collect()
assert assert_strong_hold() == initial

competitor = subprocess.run(
    [sys.executable, "-I", "-B", "-c", competitor_source, str(root), str(workspace),
     archive_id, expected_sha, str(initial["lock_device"]), str(initial["lock_inode"])],
    cwd=root, env={"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"},
    capture_output=True, text=True, timeout=20, close_fds=True, check=False,
)
assert competitor.returncode == 0, (competitor.stdout, competitor.stderr)
competitor_facts = json.loads(competitor.stdout)
assert competitor_facts["pid"] != os.getpid()
assert competitor_facts["lock_refused"] and competitor_facts["constructor_refused"]

if mode != "maintenance":
    main_calls = [call for call in state["close_calls"] if call["role"] == "main"]
    assert len(main_calls) == 1
    assert len(state["close_calls"]) == before_retry
    assert main_calls[0]["thread"] == main_calls[0]["creator_thread"]
    assert main_calls[0]["thread"] != threading.get_ident()
    assert state["main_native_closed"] is (mode == "main_after_native_close")
    assert_strong_hold()
    recovered_before_exit = False
else:
    # Writer close, constructor's joined retry and the explicit joined retry
    # must all have attempted the exact retained maintenance handle.
    maintenance_calls = [call for call in state["close_calls"] if call["role"] == "maintenance"]
    assert len(maintenance_calls) == 3
    assert maintenance_calls[0]["thread"] == maintenance_calls[0]["creator_thread"]
    assert all(call["thread"] == threading.get_ident()
               and not call["writer_alive"] and call["close_mutex_held"]
               for call in maintenance_calls[1:])
    assert state["main_native_closed"] is True
    state["allow_maintenance_close"] = True

    def recover_maintenance():
        owner = state["owner_ref"]()
        assert owner is not None and not owner._thread.is_alive()
        owner.close()
        assert owner._writer_connection is None and owner._checkpoint_connection is None
        assert owner._checkpoint_role is None
        assert owner._lock == -1 and owner._directory == -1
        assert state["owner_id"] not in database._UNCLOSED_OWNERS

    recover_maintenance()
    gc.collect()
    assert state["owner_ref"]() is None
    assert state["maintenance_ref"]() is None
    assert not database._UNCLOSED_OWNERS
    final_call = state["close_calls"][-1]
    assert final_call["role"] == "maintenance"
    assert final_call["thread"] == threading.get_ident()
    assert not final_call["writer_alive"] and final_call["close_mutex_held"]
    recovered_before_exit = True

print(json.dumps({"pid": os.getpid(), "mode": mode, "source": str(source),
                  "source_sha256": expected_sha, "initial_hold": initial,
                  "competitor": competitor_facts, "close_calls": state["close_calls"],
                  "main_native_closed": state["main_native_closed"],
                  "connect_options": state["connect_options"],
                  "recovered_before_exit": recovered_before_exit}))
"""


def _run_constructor_gc_case(tmp_path: Path, mode: str):
    root = Path(__file__).resolve().parents[2]
    source = Path(database.__file__).resolve()
    assert source == root / "src/hfcache/read_database.py"
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    child = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            _GC_CHILD,
            str(root),
            str(tmp_path),
            mode,
            _GC_ARCHIVE_ID,
            source_sha,
            _GC_COMPETITOR,
        ],
        cwd=root,
        env={"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8"},
        capture_output=True,
        text=True,
        timeout=60,
        close_fds=True,
        check=False,
    )
    assert child.returncode == 0, (child.stdout, child.stderr)
    result = json.loads(child.stdout)
    assert result["pid"] != os.getpid()
    assert result["mode"] == mode
    assert result["source"] == str(source)
    assert result["source_sha256"] == source_sha
    held = result["initial_hold"]
    assert held["owner_and_native_weakrefs_survived"]
    assert held["admission_closed"]
    # subprocess.run has reaped the actual child. Reopen the same existing
    # database and lock inodes with no fault injection or replacement creation.
    lock = (tmp_path / "index/.owner.lock").stat()
    image = (tmp_path / "index" / database.DATABASE_NAME).stat()
    assert (lock.st_dev, lock.st_ino) == (held["lock_device"], held["lock_inode"])
    assert (image.st_dev, image.st_ino) == (held["database_device"], held["database_inode"])
    config = ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(tmp_path / "index")}
    )
    with database.ReadIndex(
        config,
        archive_root=tmp_path / "archive",
        archive_id=_GC_ARCHIVE_ID,
        require_existing=True,
        expected_schema_version=len(database.MIGRATIONS),
    ) as reopened:
        assert reopened.runtime["schema_version"] == len(database.MIGRATIONS)
        assert reopened.submit(
            (database.Statement("SELECT archive_id FROM controller WHERE singleton=1"),)
        ).result(timeout=5) == ((_GC_ARCHIVE_ID,),)
    return result


@pytest.mark.parametrize("mode", ["main_before_native_close", "main_after_native_close"])
def test_failed_constructor_main_close_survives_gc_until_process_exit(tmp_path, mode):
    result = _run_constructor_gc_case(tmp_path, mode)
    assert result["recovered_before_exit"] is False
    assert result["main_native_closed"] is (mode == "main_after_native_close")


def test_failed_constructor_maintenance_close_survives_gc_and_joined_retry(tmp_path):
    result = _run_constructor_gc_case(tmp_path, "maintenance")
    assert result["recovered_before_exit"] is True
    assert result["main_native_closed"] is True
