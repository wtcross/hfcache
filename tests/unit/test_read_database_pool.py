"""INV-024: bounded idle readers retain no prior lease authority or visibility."""

import sqlite3
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import hfcache.read_database as database
from hfcache.read_database import ReadIndex, ReadIndexError, Statement
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import register_secret
from hfcache.server_config import ReadIndexConfig

ARCHIVE_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"


def _open(tmp_path, **updates):
    config = ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(tmp_path / "index"), **updates}
    )
    return ReadIndex(config, archive_root=tmp_path / "archive", archive_id=ARCHIVE_ID)


def _tracked(index, monkeypatch):
    opened = []
    original = index._new_reader

    def create():
        connection = original()
        opened.append(connection)
        return connection

    monkeypatch.setattr(index, "_new_reader", create)
    return opened


def _probe(index):
    index.submit((Statement("CREATE TABLE pool_probe(value BLOB NOT NULL) STRICT"),)).result(
        timeout=5
    )


def _connection(reader):
    connection = reader._connection
    assert connection is not None
    return connection


def test_successful_snapshot_reuses_connection_but_expires_original_capability(
    tmp_path, monkeypatch
):
    with _open(tmp_path, readers=1) as index:
        opened = _tracked(index, monkeypatch)
        with index.snapshot() as first:
            connection = _connection(first)
            assert first.query("SELECT 1") == ((1,),)
        assert first._connection is None
        assert len(index._idle_readers) == 1
        assert not connection.in_transaction
        with index.snapshot() as second:
            assert second._connection is connection
            assert second.statements == second.rows == second.bytes == 0
            with pytest.raises(ReadIndexError) as expired:
                first.query("SELECT 2")
            assert expired.value.problems[0].code == "HFAPI009"
            assert second.query("SELECT 3") == ((3,),)
            with (
                ThreadPoolExecutor(max_workers=1) as pool,
                pytest.raises(ReadIndexError) as other_thread,
            ):
                pool.submit(first.query, "SELECT 5").result(timeout=5)
            assert other_thread.value.problems[0].code == "HFAPI009"
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(first.query, "SELECT 4")
            with pytest.raises(ReadIndexError) as expired:
                pending.result(timeout=5)
        assert expired.value.problems[0].code == "HFAPI009"
        assert len(opened) == 1


def test_exclusive_connection_can_be_reused_on_a_different_thread(tmp_path, monkeypatch):
    with _open(tmp_path, readers=1) as index:
        opened = _tracked(index, monkeypatch)
        with index.snapshot() as first:
            connection = _connection(first)
            first.query("SELECT 1")

        def worker():
            with index.snapshot() as reader:
                assert reader._connection is connection
                return reader.query("SELECT 2")

        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(worker).result(timeout=5) == ((2,),)
        assert len(opened) == 1


def test_active_capability_refuses_cross_thread_use_and_poisoned_lease_is_discarded(tmp_path):
    with _open(tmp_path) as index:
        with index.snapshot() as reader:
            connection = _connection(reader)
            with (
                ThreadPoolExecutor(max_workers=1) as pool,
                pytest.raises(ReadIndexError) as refused,
            ):
                pool.submit(reader.query, "SELECT 1").result(timeout=5)
            assert refused.value.problems[0].code == "HFAPI009"
        assert not index._idle_readers
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            connection.execute("SELECT 1")


def test_each_reused_transaction_observes_new_commits_but_pins_its_own_read(tmp_path):
    with _open(tmp_path) as index:
        _probe(index)
        with index.snapshot() as first:
            connection = _connection(first)
            assert first.query("SELECT count(*) FROM pool_probe") == ((0,),)
            index.submit((Statement("INSERT INTO pool_probe VALUES(?)", (b"first",)),)).result(
                timeout=5
            )
            assert first.query("SELECT count(*) FROM pool_probe") == ((0,),)
        assert not connection.in_transaction
        index.submit((Statement("INSERT INTO pool_probe VALUES(?)", (b"second",)),)).result(
            timeout=5
        )
        with index.snapshot() as second:
            assert second._connection is connection
            assert second.query("SELECT count(*) FROM pool_probe") == ((2,),)


def test_pool_remains_within_existing_reader_ceiling_and_exclusive_under_load(
    tmp_path, monkeypatch
):
    with _open(tmp_path, readers=3, query_timeout_ms=10000) as index:
        opened = _tracked(index, monkeypatch)
        ready, release = threading.Barrier(4), threading.Event()
        held = []
        mutex = threading.Lock()

        def worker():
            with index.snapshot() as reader:
                assert reader.query("SELECT 1") == ((1,),)
                with mutex:
                    held.append(_connection(reader))
                ready.wait(timeout=5)
                assert release.wait(5)

        with ThreadPoolExecutor(max_workers=3) as pool:
            pending = [pool.submit(worker) for _ in range(3)]
            ready.wait(timeout=5)
            try:
                assert index.metrics()["active_readers"] == 3
                assert len({id(connection) for connection in held}) == 3
                with pytest.raises(ReadIndexError) as refused, index.snapshot():
                    pytest.fail("reader ceiling was bypassed")
                assert refused.value.problems[0].code == "HFAPI009"
            finally:
                release.set()
            for future in pending:
                future.result(timeout=5)
        assert len(opened) == len(index._idle_readers) == 3
        assert index.metrics()["active_readers"] == 0


def test_returned_reader_serves_oldest_waiter_while_a_new_reader_is_opening(tmp_path, monkeypatch):
    with _open(tmp_path, readers=4, query_timeout_ms=10000) as index:
        with index.snapshot() as first:
            warm = _connection(first)
        opening, finish_open = threading.Event(), threading.Event()
        registered = {name: threading.Event() for name in ("older", "younger")}
        allow_older = threading.Event()
        received = []
        worker = threading.local()
        native = index._new_reader
        checkout = index._cold_reader_setup

        def pause_open():
            opening.set()
            assert finish_open.wait(5)
            return native()

        def observe_turn(waiter, deadline):
            role = worker.role
            if role in registered:
                registered[role].set()
                if role == "older":
                    assert allow_older.wait(5)
            return checkout(waiter, deadline)

        def read(role):
            worker.role = role
            with index.snapshot() as view:
                assert view.query("SELECT 1") == ((1,),)
                if role != "creator":
                    assert _connection(view) is warm
                    received.append(role)

        monkeypatch.setattr(index, "_new_reader", pause_open)
        monkeypatch.setattr(index, "_cold_reader_setup", observe_turn)
        with ThreadPoolExecutor(max_workers=3) as pool:
            try:
                with index.snapshot():
                    creator = pool.submit(read, "creator")
                    assert opening.wait(5)
                    older = pool.submit(read, "older")
                    assert registered["older"].wait(5)
                # An idle handle and an older admitted caller now coexist. A new
                # caller must queue; neither borrower needs the creator to finish.
                younger = pool.submit(read, "younger")
                assert registered["younger"].wait(5)
                allow_older.set()
                older.result(timeout=5)
                younger.result(timeout=5)
                assert received == ["older", "younger"]
                assert not creator.done()
            finally:
                finish_open.set()
                allow_older.set()
            creator.result(timeout=5)
        assert index.metrics()["active_readers"] == 0
        assert len(index._idle_readers) == 2


def test_waiting_for_native_setup_consumes_original_lease_budget(tmp_path, monkeypatch):
    with _open(tmp_path, query_timeout_ms=50) as index:
        opened = _tracked(index, monkeypatch)
        monkeypatch.setattr(index, "_reader_initializing", True)
        with pytest.raises(ReadIndexError) as held, index.snapshot():
            pytest.fail("expired cold checkout entered a transaction")
        assert held.value.problems[0].code == "HFAPI005"
        assert opened == []
        assert not index._reader_waiters
        assert index.metrics()["active_readers"] == 0


def test_shutdown_refuses_waiter_behind_native_setup_before_its_deadline(tmp_path, monkeypatch):
    with _open(tmp_path, readers=2, query_timeout_ms=10000) as index:
        waiting = threading.Event()
        checkout = index._cold_reader_setup

        def wait_for_handle(waiter, deadline):
            native_wait = waiter.wait

            def mark_wait(timeout):
                # Called with _mutex held: close cannot signal until wait releases it.
                waiting.set()
                return native_wait(timeout)

            monkeypatch.setattr(waiter, "wait", mark_wait)
            return checkout(waiter, deadline)

        def read():
            with index.snapshot():
                pytest.fail("closing index granted a queued checkout")

        with index.snapshot() as active, ThreadPoolExecutor(max_workers=1) as pool:
            monkeypatch.setattr(index, "_reader_initializing", True)
            monkeypatch.setattr(index, "_cold_reader_setup", wait_for_handle)
            pending = pool.submit(read)
            assert waiting.wait(5)
            with pytest.raises(ReadIndexError):
                index.close()
            with pytest.raises(ReadIndexError) as held:
                pending.result(timeout=5)
            assert held.value.problems[0].code == "HFAPI009"
            assert not index._reader_waiters
            assert active.query("SELECT 1") == ((1,),)


@pytest.mark.parametrize("stage", ["files", "qualification", "begin"])
def test_native_setup_deadline_is_checked_before_open_begin_and_grant(tmp_path, monkeypatch, stage):
    clock = [100.0]
    grants = []
    with _open(tmp_path, query_timeout_ms=100) as index:
        opened = _tracked(index, monkeypatch)
        validate = index._validate_files
        qualify = database._ReaderControl.qualify
        transact = database._ReaderControl.transaction

        def checked_files():
            names = validate()
            if stage == "files":
                clock[0] = 100.11
            return names

        def checked_qualification(control, deadline):
            qualify(control, deadline)
            if stage == "qualification":
                clock[0] = 100.11

        def checked_transaction(control, operation):
            transact(control, operation)
            if control.qualified and operation == "BEGIN":
                grants.append(operation)
                if stage == "begin":
                    clock[0] = 100.11

        monkeypatch.setattr(database, "time", SimpleNamespace(monotonic=lambda: clock[0]))
        monkeypatch.setattr(index, "_validate_files", checked_files)
        monkeypatch.setattr(database._ReaderControl, "qualify", checked_qualification)
        monkeypatch.setattr(database._ReaderControl, "transaction", checked_transaction)
        with pytest.raises(ReadIndexError) as expired, index.snapshot():
            pytest.fail("expired native setup granted a reader")
        assert expired.value.problems[0].code == "HFAPI005"
        assert len(opened) == (0 if stage == "files" else 1)
        assert grants == (["BEGIN"] if stage == "begin" else [])
        assert index.metrics()["active_readers"] == 0
        assert not index._idle_readers
        assert not index._reader_controls


@pytest.mark.parametrize("failure", ["sql", "rows", "cancel", "generation", "body"])
def test_caught_query_errors_and_failed_bodies_never_return_a_connection_idle(tmp_path, failure):
    with _open(tmp_path, max_result_rows=2) as index:
        if failure == "body":
            holder = []

            def fail_body():
                with index.snapshot() as reader:
                    holder.append(_connection(reader))
                    message = "owned body failure"
                    raise RuntimeError(message)

            with pytest.raises(RuntimeError, match="owned body failure"):
                fail_body()
            connection = holder[0]
        else:
            with index.snapshot() as reader:
                connection = _connection(reader)
                if failure == "sql":
                    with pytest.raises(sqlite3.OperationalError):
                        reader.query("SELECT missing_column")
                elif failure == "rows":
                    with pytest.raises(ReadIndexError):
                        reader.query("SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3")
                elif failure == "cancel":
                    connection.set_progress_handler(lambda: 1, 1)
                    with pytest.raises(sqlite3.OperationalError, match="interrupted") as cancelled:
                        reader.query("SELECT 1")
                    assert cancelled.value.sqlite_errorname == "SQLITE_INTERRUPT"
                else:
                    with pytest.raises(ReadIndexError):
                        reader.require_generation()
        assert not index._idle_readers
        assert index.metrics()["active_readers"] == 0
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            connection.execute("SELECT 1")
        with index.snapshot() as fresh:
            assert fresh._connection is not connection
            assert fresh.query("SELECT 1") == ((1,),)


def test_each_lease_has_fresh_deadline_and_aggregate_counters(tmp_path, monkeypatch):
    with _open(tmp_path, query_timeout_ms=100) as index:
        clock = [100.0]
        monkeypatch.setattr(database, "time", SimpleNamespace(monotonic=lambda: clock[0]))
        with index.snapshot() as first:
            connection = _connection(first)
            assert first.query("SELECT 1") == ((1,),)
            clock[0] = 100.05
        clock[0] = 200.0
        with index.snapshot() as second:
            assert second._connection is connection
            assert second.statements == second.rows == second.bytes == 0
            assert second.query("SELECT 2") == ((2,),)
        clock[0] = 300.0

        def expire():
            with index.snapshot() as third:
                assert third._connection is connection
                clock[0] = 300.11
                third.query("SELECT 3")

        with pytest.raises(ReadIndexError) as expired:
            expire()
        assert expired.value.problems[0].code == "HFAPI005"
        assert not index._idle_readers


def test_visibility_functions_and_memo_closures_expire_before_idle_reuse(tmp_path):
    class TrackedVisibility(ReadVisibility):
        pass

    with _open(tmp_path) as index:
        scope = TrackedVisibility.capture()
        reference = weakref.ref(scope)
        with index.snapshot(visibility=scope) as first:
            connection = _connection(first)
            assert first.query("SELECT index_visible(?)", ("new-private",)) == ((1,),)
            assert first.query("SELECT index_json_visible('{}'),index_variant_visible('{}')") == (
                (1, 1),
            )
            assert first.query("SELECT index_variant_eligible('{}',1)") == ((1,),)
        del scope
        assert reference() is None
        register_secret("new-private")
        with index.snapshot(visibility=ReadVisibility.capture()) as second:
            assert second._connection is connection
            assert second.query("SELECT index_visible(?)", ("new-private",)) == ((0,),)
        with index.snapshot() as third:
            assert third._connection is connection
            with pytest.raises(sqlite3.OperationalError):
                third.query("SELECT index_visible('new-private')")
        assert not index._idle_readers


@pytest.mark.parametrize("poison", ["text", "rows", "transaction"])
def test_poisoned_idle_configuration_refuses_and_discards_instead_of_inheriting(tmp_path, poison):
    with _open(tmp_path) as index:
        with index.snapshot() as reader:
            connection = _connection(reader)
            reader.query("SELECT 1")
        if poison == "text":
            connection.text_factory = bytes
        elif poison == "rows":
            connection.row_factory = sqlite3.Row
        else:
            # The idle handle now keeps strict SQL authorization; only the
            # actual owner-control path can inject a native open transaction.
            index._reader_controls[connection].transaction("BEGIN")
        with pytest.raises(ReadIndexError), index.snapshot():
            pytest.fail("poisoned connection was leased")
        assert not index._idle_readers
        with index.snapshot() as fresh:
            assert fresh._connection is not connection
            assert fresh.query("SELECT 1") == ((1,),)


def test_unknown_file_between_leases_is_preserved_and_old_connection_is_discarded(tmp_path):
    with _open(tmp_path) as index:
        with index.snapshot() as reader:
            connection = _connection(reader)
            reader.query("SELECT 1")
        unknown = index.root / "operator-evidence"
        unknown.write_bytes(b"unknown state must remain untouched")
        unknown.chmod(0o600)
        before = (unknown.stat().st_ino, unknown.stat().st_mode, unknown.read_bytes())
        with pytest.raises(ReadIndexError), index.snapshot():
            pytest.fail("unknown state was ignored on a reused handle")
        assert not index._idle_readers
        assert (unknown.stat().st_ino, unknown.stat().st_mode, unknown.read_bytes()) == before
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            connection.execute("SELECT 1")


def test_idle_readers_do_not_pin_wal_and_writer_checkpoint_keeps_progressing(tmp_path):
    with _open(tmp_path, wal_limit_bytes=1048576) as index:
        _probe(index)
        with index.snapshot() as reader:
            connection = _connection(reader)
            assert reader.query("SELECT count(*) FROM pool_probe") == ((0,),)
        assert not connection.in_transaction
        for _ in range(12):
            index.submit((Statement("INSERT INTO pool_probe VALUES(?)", (b"x" * 200000,)),)).result(
                timeout=5
            )
        assert (index.root / (database.DATABASE_NAME + "-wal")).stat().st_size < 1400000
        with index.snapshot() as fresh:
            assert fresh._connection is connection
            assert fresh.query("SELECT count(*) FROM pool_probe") == ((12,),)


def test_shutdown_retains_idle_handles_and_owner_until_active_lease_drains(tmp_path):
    index = _open(tmp_path, readers=2, query_timeout_ms=10000)
    with index.snapshot() as active:
        active.query("SELECT count(*) FROM controller")
        with index.snapshot() as second:
            idle = _connection(second)
            second.query("SELECT 1")
        with pytest.raises(ReadIndexError) as draining:
            index.close()
        assert draining.value.problems[0].code == "HFAPI009"
        assert len(index._idle_readers) == 1
        assert idle.execute("SELECT 2").fetchone() == (2,)
        assert index._lock >= 0
        with pytest.raises(ReadIndexError):
            _open(tmp_path)
        assert active.query("SELECT 3") == ((3,),)
    index.close()
    assert not index._idle_readers
    assert index._lock == -1
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        idle.execute("SELECT 1")
    with _open(tmp_path) as restarted, restarted.snapshot() as reader:
        assert reader.query("SELECT 4") == ((4,),)


def test_full_reader_settings_run_once_per_connection_and_readonly_flags_remain(
    tmp_path, monkeypatch
):
    original = database._settings
    settings_calls = []

    def counted(connection, config, *, writer):
        settings_calls.append(writer)
        return original(connection, config, writer=writer)

    with _open(tmp_path) as index:
        monkeypatch.setattr(database, "_settings", counted)
        for _ in range(4):
            with index.snapshot() as reader:
                connection = _connection(reader)
                assert reader.query("SELECT 1") == ((1,),)
        assert settings_calls == [False]
        # _settings already read back query_only=ON. Idle handles now retain
        # strict authorization instead of delegating trusted PRAGMA access.
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute("PRAGMA query_only")
        assert connection.getconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE)
        assert connection.getlimit(sqlite3.SQLITE_LIMIT_ATTACHED) == 0
        assert connection.getlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH) == database.MAX_SQL_BYTES


@pytest.mark.parametrize(
    "statement", ["COMMIT", "PRAGMA query_only=OFF", "ATTACH ':memory:' AS other"]
)
def test_reused_lease_reinstalls_readonly_authorizer_and_discards_refused_sql(tmp_path, statement):
    with _open(tmp_path) as index:
        with index.snapshot() as first:
            connection = _connection(first)
            first.query("SELECT 1")
        with index.snapshot() as second:
            assert second._connection is connection
            with pytest.raises(sqlite3.DatabaseError):
                second.query(statement)
        assert not index._idle_readers


def test_expiry_precedes_cleanup_callbacks_and_refused_reentry_discards_connection(
    tmp_path, monkeypatch
):
    with _open(tmp_path) as index:
        original = index._clean_reader

        def clean(connection):
            assert reader._connection is None
            with pytest.raises(ReadIndexError):
                reader.query("SELECT 99")
            original(connection)

        monkeypatch.setattr(index, "_clean_reader", clean)
        with index.snapshot() as reader:
            connection = _connection(reader)
            reader.query("SELECT 1")
        assert not index._idle_readers
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            connection.execute("SELECT 1")


@pytest.mark.parametrize("entry", [database.DATABASE_NAME, ".owner.lock"])
def test_replaced_database_or_owner_inode_never_reuses_idle_connection(tmp_path, entry):
    with _open(tmp_path) as index:
        with index.snapshot() as reader:
            connection = _connection(reader)
            reader.query("SELECT 1")
        path = index.root / entry
        retained = tmp_path / (entry + ".preserved")
        path.rename(retained)
        path.write_bytes(retained.read_bytes())
        path.chmod(0o600)
        before = path.read_bytes()
        with pytest.raises(ReadIndexError), index.snapshot():
            pytest.fail("replaced identity was ignored")
        assert path.read_bytes() == before
        assert retained.exists()
        assert not index._idle_readers
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            connection.execute("SELECT 1")


def test_failed_udf_cleanup_discards_native_handle_and_releases_capacity(tmp_path, monkeypatch):
    original = database.sqlite3.connect
    opened = []

    class FailedCleanup(sqlite3.Connection):
        def create_function(self, name, narg, func, *, deterministic=False):
            if func is None:
                message = "owned UDF cleanup failure"
                raise sqlite3.OperationalError(message)
            return super().create_function(name, narg, func, deterministic=deterministic)

    def connect(*args, **kwargs):
        connection = original(*args, **kwargs, factory=FailedCleanup)
        opened.append(connection)
        return connection

    with _open(tmp_path) as index:
        monkeypatch.setattr(database.sqlite3, "connect", connect)

        def lease():
            with index.snapshot(visibility=ReadVisibility.capture()) as reader:
                reader.query("SELECT 1")

        with pytest.raises(ReadIndexError):
            lease()
        assert index.metrics()["active_readers"] == 0
        assert not index._idle_readers
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            opened[0].execute("SELECT 1")


def test_failed_discard_close_retains_owner_and_native_handle_until_retry(tmp_path, monkeypatch):
    original = database.sqlite3.connect

    class FailedClose(sqlite3.Connection):
        failed = False

        def close(self):
            if not self.failed:
                self.failed = True
                message = "owned reader close failure"
                raise sqlite3.OperationalError(message)
            return super().close()

    def connect(*args, **kwargs):
        return original(*args, **kwargs, factory=FailedClose)

    index = _open(tmp_path)
    with monkeypatch.context() as fault:
        fault.setattr(database.sqlite3, "connect", connect)

        def lease():
            with index.snapshot() as reader:
                reader.query("SELECT missing_column")

        with pytest.raises(ReadIndexError):
            lease()
        assert index.metrics()["active_readers"] == 0
        assert len(index._idle_readers) == 1
        assert index._lock >= 0
        with pytest.raises(ReadIndexError):
            _open(tmp_path)
        index.close()
    assert not index._idle_readers
    assert index._lock == -1


def test_failed_setup_and_close_retains_owner_until_retry(tmp_path, monkeypatch):
    original = database.sqlite3.connect
    opened = []

    class FailedClose(sqlite3.Connection):
        failed = False

        def close(self):
            if not self.failed:
                self.failed = True
                message = "owned reader setup-close failure"
                raise sqlite3.OperationalError(message)
            return super().close()

    def connect(*args, **kwargs):
        connection = original(*args, **kwargs, factory=FailedClose)
        opened.append(connection)
        return connection

    def settings(*_args, **_kwargs):
        message = "owned reader setup failure"
        raise sqlite3.OperationalError(message)

    index = _open(tmp_path)
    with monkeypatch.context() as fault:
        fault.setattr(database.sqlite3, "connect", connect)
        fault.setattr(database, "_settings", settings)
        with pytest.raises(ReadIndexError), index.snapshot():
            pytest.fail("failed setup unexpectedly granted a read capability")
        assert index.metrics()["active_readers"] == 0
        assert index._idle_readers == opened
        assert index._closed
        assert index._lock >= 0
        with pytest.raises(ReadIndexError), index.snapshot():
            pytest.fail("failed setup-close left admission open")
        with pytest.raises(ReadIndexError):
            _open(tmp_path)
        index.close()
    assert not index._idle_readers
    assert index._lock == -1
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        opened[0].execute("SELECT 1")


def test_concurrent_close_calls_drain_idle_connections_once(tmp_path):
    index = _open(tmp_path)
    with index.snapshot() as reader:
        connection = _connection(reader)
        reader.query("SELECT 1")
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(index.close), pool.submit(index.close)
        first.result(timeout=5)
        second.result(timeout=5)
    assert index._lock == -1
    assert not index._idle_readers
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        connection.execute("SELECT 1")
