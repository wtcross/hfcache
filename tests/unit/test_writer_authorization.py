"""INV-024/025: cache reuse cannot delegate the owner's SQL controls."""

import sqlite3
import threading
import time
from contextlib import closing

import pytest

import hfcache.read_database as database
from hfcache.read_database import ReadIndexError, Statement
from tests.unit.test_read_database import generation, open_index, set_generation


@pytest.fixture(autouse=True)
def foundation_only(monkeypatch):
    monkeypatch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:1])


def track_writer(monkeypatch):
    native = sqlite3.connect
    owners = []
    checkpoints = []

    class Tracked(sqlite3.Connection):
        def set_authorizer(self, authorizer_callback):
            if authorizer_callback is not None and isinstance(
                getattr(authorizer_callback, "__self__", None), database._WriterControl
            ):
                if not hasattr(self, "authorizations"):
                    self.authorizations = []
                    self.installations = 0
                    self.scripts = []
                    self.checkpoints = checkpoints
                    self.configured_autocommit = self.autocommit
                    owners.append(self)
                self.installations += 1

                def counted(*arguments):
                    self.authorizations.append(arguments[:3])
                    return authorizer_callback(*arguments)

                return super().set_authorizer(counted)
            return super().set_authorizer(authorizer_callback)

        def executescript(self, sql):
            self.scripts.append(sql)
            return super().executescript(sql)

        def execute(self, sql, *args, **kwargs):
            if sql.startswith("PRAGMA main.wal_checkpoint"):
                checkpoints.append(sql)
            return super().execute(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        if str(args[0]).endswith("?mode=ro"):
            return native(*args, **kwargs)
        return native(*args, **kwargs, factory=Tracked)

    monkeypatch.setattr(sqlite3, "connect", connect)
    return owners


def test_real_writer_reuses_dml_preparation_but_observes_every_owner_script(tmp_path, monkeypatch):
    owners = track_writer(monkeypatch)
    with open_index(tmp_path) as index:
        owner = owners[0]
        assert owner.configured_autocommit is True
        assert owner.scripts == ["BEGIN IMMEDIATE", "ROLLBACK", "BEGIN IMMEDIATE", "COMMIT"] * 2
        installations = owner.installations
        updates = []
        for value in range(1, 4):
            before = len(owner.authorizations)
            set_generation(index, value)
            current = owner.authorizations[before:]
            updates.append(sum(action == sqlite3.SQLITE_UPDATE for action, *_rest in current))
            assert [
                first for action, first, _second in current if action == sqlite3.SQLITE_TRANSACTION
            ] == ["BEGIN", "COMMIT"]
        assert updates[0] > 0
        assert updates[1:] == [0, 0]
        assert owner.installations == installations
        assert generation(index) == 3


@pytest.mark.parametrize(
    "control",
    [
        "BEGIN IMMEDIATE",
        "BEGIN",
        "COMMIT",
        "END",
        "ROLLBACK",
        "SAVEPOINT misplaced",
        "RELEASE misplaced",
        "ROLLBACK TO misplaced",
        "PRAGMA wal_checkpoint(PASSIVE)",
        "PRAGMA wal_checkpoint(TRUNCATE)",
        "PRAGMA busy_timeout=1",
        "ATTACH DATABASE ':memory:' AS extra",
        "DETACH DATABASE extra",
        "SELECT load_extension('unavailable')",
    ],
)
def test_warmed_owner_controls_cannot_escape_a_unit_after_a_real_checkpoint(
    tmp_path, monkeypatch, control
):
    owners = track_writer(monkeypatch)
    with open_index(tmp_path, wal_limit_bytes=1_048_576) as index:
        owner = owners[0]
        index.submit((Statement("CREATE TABLE payload(body BLOB NOT NULL) STRICT"),)).result(5)
        index.submit((Statement("INSERT INTO payload VALUES(zeroblob(1100000))"),)).result(5)
        before = owner.installations
        checkpoint_count = len(owner.checkpoints)
        set_generation(index, 1)
        assert len(owner.checkpoints) > checkpoint_count  # Actual threshold, separate fixed role.
        assert owner.installations == before
        with pytest.raises(ReadIndexError):
            index.submit(
                (Statement("UPDATE controller SET projection_generation=6"), Statement(control))
            ).result(5)
        assert generation(index) == 1
        set_generation(index, 2)
        assert generation(index) == 2


@pytest.mark.parametrize("sql", ["SELECT FROM", "SELECT 1; COMMIT", "SELECT 1\0"])
def test_malformed_unit_sql_rolls_back_and_next_unit_still_works(tmp_path, sql):
    with open_index(tmp_path) as index:
        with pytest.raises(ReadIndexError):
            index.submit(
                (Statement("UPDATE controller SET projection_generation=7"), Statement(sql))
            ).result(5)
        assert generation(index) == 0
        set_generation(index, 1)
        assert generation(index) == 1


def test_schema_change_reauthorizes_cached_unit_sql_under_strict_policy(tmp_path, monkeypatch):
    owners = track_writer(monkeypatch)
    with open_index(tmp_path) as index:
        owner = owners[0]
        index.submit((Statement("CREATE TABLE probe(value INTEGER NOT NULL) STRICT"),)).result(5)
        write = Statement("INSERT INTO probe(value) VALUES(?)", (3,))
        index.submit((write,)).result(5)
        index.submit((Statement("CREATE INDEX probe_value ON probe(value)"),)).result(5)
        before = len(owner.authorizations)
        index.submit((write,)).result(5)
        assert any(
            action == sqlite3.SQLITE_INSERT and first == "probe"
            for action, first, _second in owner.authorizations[before:]
        )
        with pytest.raises(ReadIndexError):
            index.submit((Statement("COMMIT"),)).result(5)
        with index.snapshot() as sql:
            assert sql.query("SELECT value FROM probe") == ((3,), (3,))


@pytest.mark.parametrize("mode", ["legacy-autocommit", "cached-script", "cached-commit-only"])
def test_startup_refuses_a_runtime_that_cannot_prove_uncached_owner_controls(
    tmp_path, monkeypatch, mode
):
    native = sqlite3.connect
    scripts = []

    class ChangedRuntime(sqlite3.Connection):
        def executescript(self, sql):
            scripts.append(sql)
            if mode == "cached-script" or sql == "COMMIT":
                return self.execute(sql)
            return super().executescript(sql)

    def connect(*args, **kwargs):
        if mode == "legacy-autocommit":
            kwargs.pop("autocommit", None)
        else:
            kwargs["factory"] = ChangedRuntime
        return native(*args, **kwargs)

    with monkeypatch.context() as altered:
        altered.setattr(sqlite3, "connect", connect)
        with pytest.raises(ReadIndexError) as refused:
            open_index(tmp_path)
        assert refused.value.problems[0].code == "HFAPI023"
    expected = {
        "legacy-autocommit": [],
        "cached-script": ["BEGIN IMMEDIATE", "ROLLBACK", "BEGIN IMMEDIATE"],
        "cached-commit-only": ["BEGIN IMMEDIATE", "ROLLBACK", "BEGIN IMMEDIATE", "COMMIT"] * 2,
    }
    assert scripts == expected[mode]
    with open_index(tmp_path) as index:
        assert generation(index) == 0
        set_generation(index, 1)
        assert generation(index) == 1


def test_startup_qualification_keeps_the_original_deadline_and_strict_callback():
    with closing(sqlite3.connect(":memory:", autocommit=True)) as connection:
        control = database._WriterControl(connection)
        with pytest.raises(ReadIndexError) as refused:
            control.qualify(time.monotonic() - 1)
        assert refused.value.problems[0].code == "HFAPI005"
        assert not connection.in_transaction
        with pytest.raises(sqlite3.DatabaseError):
            connection.execute("PRAGMA query_only=OFF")
        control.transaction("BEGIN")
        control.transaction("ROLLBACK")


def test_checkpoint_missing_native_observation_drains_accepted_futures_without_unit_dml(
    tmp_path, monkeypatch
):
    native = sqlite3.connect
    armed = threading.Event()
    entering, release = threading.Event(), threading.Event()
    attempted = []

    class MissingObservation(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if armed.is_set() and sql == "PRAGMA main.wal_checkpoint(PASSIVE)":
                entering.set()
                assert release.wait(5)
                self.set_authorizer(None)
            if armed.is_set() and sql.startswith("UPDATE controller"):
                attempted.append(sql)
            return super().execute(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        return native(*args, **kwargs, factory=MissingObservation)

    monkeypatch.setattr(sqlite3, "connect", connect)
    with open_index(tmp_path, wal_limit_bytes=1_048_576) as index:
        index.submit((Statement("CREATE TABLE payload(body BLOB NOT NULL) STRICT"),)).result(5)
        index.submit((Statement("INSERT INTO payload VALUES(zeroblob(1100000))"),)).result(5)
        armed.set()
        first = index.submit((Statement("UPDATE controller SET projection_generation=8"),))
        try:
            assert entering.wait(5)
            pending = index.submit((Statement("UPDATE controller SET projection_generation=9"),))
        finally:
            release.set()
        for future in (first, pending):
            with pytest.raises(ReadIndexError):
                future.result(5)
        owner = index._thread
        assert owner is not None
        owner.join(5)
        assert not owner.is_alive()
        assert index._closed
        assert attempted == []
        armed.clear()
    with open_index(tmp_path) as index:
        assert generation(index) == 0


def test_post_startup_cached_commit_withholds_ack_and_stops_before_queued_unit_dml(
    tmp_path, monkeypatch
):
    native = sqlite3.connect
    armed, lost_commit, release = threading.Event(), threading.Event(), threading.Event()
    attempted = []

    class CacheAfterReady(sqlite3.Connection):
        commits = 0

        def execute(self, sql, *args, **kwargs):
            if armed.is_set() and sql.startswith("UPDATE controller"):
                attempted.append(args[0][0])
            return super().execute(sql, *args, **kwargs)

        def executescript(self, sql):
            if armed.is_set() and sql == "COMMIT":
                self.commits += 1
                if self.commits == 2:
                    lost_commit.set()
                    assert release.wait(5)
                return self.execute(sql)
            return super().executescript(sql)

    def connect(*args, **kwargs):
        return native(*args, **kwargs, factory=CacheAfterReady)

    monkeypatch.setattr(sqlite3, "connect", connect)
    with open_index(tmp_path) as index:
        armed.set()
        set_generation(index, 1)  # First real application COMMIT warms the native cache.
        affected = index.submit(
            (Statement("UPDATE controller SET projection_generation=? WHERE singleton=1", (2,)),)
        )
        try:
            assert lost_commit.wait(5)
            queued = index.submit(
                (
                    Statement(
                        "UPDATE controller SET projection_generation=? WHERE singleton=1", (3,)
                    ),
                )
            )
        finally:
            release.set()
        for future in (affected, queued):
            with pytest.raises(ReadIndexError):
                future.result(5)
        owner = index._thread
        assert owner is not None
        owner.join(5)
        stopped = not owner.is_alive()
        armed.clear()
    with open_index(tmp_path) as reopened:
        # The affected native COMMIT really persisted despite its withheld ACK;
        # a queued unit must never execute or commit after that integrity loss.
        assert generation(reopened) == 2
    assert attempted == [1, 2]
    assert stopped


@pytest.mark.parametrize("failure", ["missing_observation", "unexpected_action"])
def test_checkpoint_callback_failure_immediately_stops_owner_without_another_request(
    tmp_path, monkeypatch, failure
):
    native = sqlite3.connect
    armed = threading.Event()
    attempted = []

    class FailedCallback(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if armed.is_set() and sql == "PRAGMA main.wal_checkpoint(PASSIVE)":
                if failure == "missing_observation":
                    self.set_authorizer(None)
                else:
                    # This real unexpected callback latches the active role.
                    with pytest.raises(sqlite3.DatabaseError):
                        super().execute("SELECT 1")
            if armed.is_set() and sql.startswith("UPDATE controller"):
                attempted.append(sql)
            return super().execute(sql, *args, **kwargs)

    def connect(*args, **kwargs):
        return native(*args, **kwargs, factory=FailedCallback)

    monkeypatch.setattr(sqlite3, "connect", connect)
    with open_index(tmp_path, wal_limit_bytes=1_048_576) as index:
        index.submit((Statement("CREATE TABLE payload(body BLOB NOT NULL) STRICT"),)).result(5)
        index.submit((Statement("INSERT INTO payload VALUES(zeroblob(1100000))"),)).result(5)
        armed.set()
        try:
            # No subsequent request is submitted to discover the lost callback.
            with pytest.raises(ReadIndexError):
                index.submit((Statement("UPDATE controller SET projection_generation=8"),)).result(
                    5
                )
            owner = index._thread
            assert owner is not None
            owner.join(5)
            stopped = not owner.is_alive()
        finally:
            armed.clear()
        assert stopped
        assert index._closed
        assert attempted == []
    with open_index(tmp_path) as reopened:
        assert generation(reopened) == 0
