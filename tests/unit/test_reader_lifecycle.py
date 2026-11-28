"""INV-024: fresh reader authority can reuse only unprivileged prepared SQL."""

import sqlite3
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import hfcache.read_database as database
from hfcache.read_database import ReadIndexError, Statement
from hfcache.read_health import read_health_snapshot
from hfcache.read_visibility import ReadVisibility
from hfcache.redaction import register_secret
from tests.unit.test_read_database_pool import _open


def tracked_readers(monkeypatch, *, mode=None):
    native = sqlite3.connect
    readers = []

    class Tracked(sqlite3.Connection):
        authorizations: list[tuple[object, ...]]
        functions: list[tuple[str, bool]]
        scripts: list[str]

        def set_authorizer(self, authorizer_callback):
            self.installations = getattr(self, "installations", 0) + 1
            if authorizer_callback is None:
                return super().set_authorizer(authorizer_callback)

            def counted(*arguments):
                self.authorizations.append(arguments[:3])
                return authorizer_callback(*arguments)

            return super().set_authorizer(counted)

        def create_function(self, name, narg, func, *, deterministic=False):
            self.functions.append((name, func is not None))
            return super().create_function(name, narg, func, deterministic=deterministic)

        def executescript(self, sql):
            self.scripts.append(sql)
            if mode == "cached-controls" or (mode == "cached-commit" and sql == "COMMIT"):
                return self.execute(sql)
            return super().executescript(sql)

    def connect(*args, **kwargs):
        if not str(args[0]).endswith("?mode=ro"):
            return native(*args, **kwargs)
        if mode == "legacy":
            kwargs.pop("autocommit", None)
        connection = native(*args, **kwargs, factory=Tracked)
        connection.authorizations = []
        connection.functions = []
        connection.scripts = []
        readers.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect)
    return readers


def test_fresh_health_keeps_preparation_and_never_installs_a_visibility_callback(
    tmp_path, monkeypatch
):
    readers = tracked_readers(monkeypatch)
    with _open(tmp_path) as index:
        preparations = []
        for _ in range(3):
            with index.snapshot(visibility=ReadVisibility.capture()) as view:
                connection = readers[-1]
                assert view._connection is connection
                before = len(connection.authorizations)
                assert (
                    read_health_snapshot(view, index.config).observation.catalog_generation is None
                )
                preparations.append(len(connection.authorizations) - before)
                assert (view.statements, view.rows) == (1, 1)
                assert view.bytes > 0
        assert len(readers) == 1
        assert preparations[0] > 0
        assert preparations[1:] == [0, 0]
        assert connection.functions == []
        assert connection.scripts[:8] == ["BEGIN", "ROLLBACK", "BEGIN", "COMMIT"] * 2
        assert connection.scripts[8:] == ["BEGIN", "ROLLBACK"] * 3
        assert not connection.in_transaction


_EXACT_FILES_PARAMETERS = {
    "target_id": "default",
    "desired_target_id": None,
    "library_intent": False,
    "repository_type": "model",
    "repository_id": "org/model",
    "commit_sha": "a" * 40,
    "publication_id": "b" * 32,
}


def test_qualified_health_reuses_preparation_and_rechecks_private_storage(tmp_path, monkeypatch):
    readers = tracked_readers(monkeypatch)
    payload = '{"host":"case-marker","padding":"' + "p" * 2048 + '"}'
    with _open(tmp_path) as index:
        index.submit(
            (
                Statement(
                    "INSERT INTO storage_observations VALUES"
                    "('default','health','now','available',NULL,'now',1,?)",
                    (payload,),
                ),
            )
        ).result(5)
        preparations = []
        for desired, literals, expected in (
            ("default", (), (True, True)),
            ("unknown", ("case-marker",), (False, False)),
            (None, (), (True, True)),
        ):
            with index.snapshot(visibility=ReadVisibility(literals)) as view:
                connection = readers[-1]
                before = len(connection.authorizations)
                (row,) = view._qualified_health_query(
                    target_id=None, desired_target_id=desired, library_intent=True
                )
                preparations.append(len(connection.authorizations) - before)
                assert (row[-3], row[-1]) == expected
                assert type(row[-4]) is int
                assert "case-marker" not in str(row)
                assert (view.statements, view.rows) == (1, 1)
                assert 0 < view.bytes < 1024 < len(payload.encode())
        assert len(readers) == 1
        assert preparations[0] > 0
        assert preparations[1:] == [0, 0]
        assert connection.functions == []
        with index.snapshot(visibility=ReadVisibility(())) as view:
            assert not view._qualified_health_query(
                target_id="unknown", desired_target_id=None, library_intent=False
            )
            (original,) = view._qualified_health_query(
                target_id="default", desired_target_id=None, library_intent=False
            )
            assert original[-4] is None


def test_qualified_locator_and_health_reuse_preparation_on_a_fresh_lease(tmp_path, monkeypatch):
    readers = tracked_readers(monkeypatch)
    preparations = []
    with _open(tmp_path) as index:
        for membership in (None, "current", "retained"):
            with index.snapshot(visibility=ReadVisibility.capture()) as view:
                connection = readers[-1]
                before = len(connection.authorizations)
                assert view._qualified_health_query(
                    target_id="default", desired_target_id=None, library_intent=False
                )
                assert not view._exact_locator_query(
                    generation=1,
                    target_id="default",
                    repository_type="model",
                    repository_id="test/missing",
                    commit_sha="0" * 40,
                    publication_id="1" * 32,
                    reference_membership=membership,
                )
                preparations.append(len(connection.authorizations) - before)
                assert (view.statements, view.rows) == (2, 1)
        assert len(readers) == 1
        assert preparations[0] > 0
        assert preparations[1:] == [0, 0]
        assert connection.functions == []


def test_general_query_after_fixed_health_installs_the_captured_cohort(tmp_path, monkeypatch):
    class TrackedVisibility(ReadVisibility):
        pass

    readers = tracked_readers(monkeypatch)
    with _open(tmp_path) as index:
        scope = TrackedVisibility.capture()
        reference = weakref.ref(scope)
        with index.snapshot(visibility=scope) as view:
            assert view._health_query()
            assert readers[0].functions == []
            assert view.query(database._HEALTH_SQL)
            assert [present for _name, present in readers[0].functions] == [True] * 4
            assert (view.statements, view.rows) == (2, 2)
        del scope
        assert reference() is None
        assert view._visibility is None
        assert view._control is None
        assert [present for _name, present in readers[0].functions] == [True] * 4 + [False] * 4


@pytest.mark.parametrize(
    "sql",
    [
        "BEGIN",
        "COMMIT",
        "END",
        "ROLLBACK",
        "SAVEPOINT probe",
        "RELEASE probe",
        "PRAGMA query_only=OFF",
        "PRAGMA page_count",
        "ATTACH ':memory:' AS other",
        "DETACH other",
        "SELECT load_extension('missing')",
        "DELETE FROM controller",
    ],
)
def test_qualified_owner_controls_never_authorize_public_sql(tmp_path, sql):
    with _open(tmp_path) as index:
        with index.snapshot() as first:
            assert first._health_query()
        with index.snapshot() as second, pytest.raises(sqlite3.DatabaseError):
            second.query(sql)
        assert not index._idle_readers
        assert not index._reader_controls


@pytest.mark.parametrize("mode", ["legacy", "cached-controls", "cached-commit"])
def test_runtime_without_uncached_controls_is_refused_before_query(tmp_path, monkeypatch, mode):
    readers = tracked_readers(monkeypatch, mode=mode)
    with _open(tmp_path) as index:
        with pytest.raises(ReadIndexError), index.snapshot():
            pytest.fail("unqualified runtime granted a lease")
        assert readers
        assert not index._idle_readers
        assert not index._reader_controls
        assert index.metrics()["active_readers"] == 0


def test_schema_reprepare_keeps_the_strict_read_policy(tmp_path, monkeypatch):
    readers = tracked_readers(monkeypatch)
    with _open(tmp_path) as index:
        for _ in range(2):
            with index.snapshot() as view:
                assert view._health_query()
        index.submit((Statement("CREATE TABLE reader_schema_probe(value TEXT) STRICT"),)).result(5)
        before = len(readers[0].authorizations)
        with index.snapshot() as view:
            assert view._health_query()
            assert len(readers[0].authorizations) - before > 1
            with pytest.raises(sqlite3.DatabaseError):
                view.query("COMMIT")


@pytest.mark.parametrize(
    "entry", ["query", "_health_query", "_qualified_health_query", "_qualified_exact_query"]
)
def test_cross_thread_and_expired_views_cannot_install_native_callbacks(tmp_path, entry):
    installations = []

    class Visible(ReadVisibility):
        def install(self, connection):
            installations.append(threading.get_ident())
            return super().install(connection)

    with _open(tmp_path) as index:
        with index.snapshot(visibility=Visible.capture()) as view:
            function = getattr(view, entry)
            arguments = ("SELECT 1",) if entry == "query" else ()
            keywords = (
                {"target_id": None, "desired_target_id": None, "library_intent": False}
                if entry == "_qualified_health_query"
                else {}
            )
            if entry == "_qualified_exact_query":
                keywords = _EXACT_FILES_PARAMETERS
            with ThreadPoolExecutor(max_workers=1) as pool, pytest.raises(ReadIndexError):
                pool.submit(function, *arguments, **keywords).result(5)
            assert view.statements == 0
        with pytest.raises(ReadIndexError):
            function(*arguments, **keywords)
        assert installations == []
        assert view._visibility is None
        assert view._control is None


def test_expired_budget_is_charged_before_any_visibility_install(tmp_path, monkeypatch):
    installations = []
    clock = [100.0]

    class Visible(ReadVisibility):
        def install(self, connection):
            installations.append(True)
            return super().install(connection)

    with _open(tmp_path, query_timeout_ms=100) as index:
        monkeypatch.setattr(database, "time", SimpleNamespace(monotonic=lambda: clock[0]))
        with pytest.raises(ReadIndexError), index.snapshot(visibility=Visible.capture()) as view:  # noqa: PT012 - assert both query and final lease deadline refusals
            clock[0] = 100.11
            with pytest.raises(ReadIndexError) as failure:
                view.query("SELECT 1")
            assert failure.value.problems[0].code == "HFAPI005"
            assert (view.statements, view.rows, view.bytes) == (1, 0, 0)
        assert installations == []


def test_install_time_consumes_original_deadline_before_native_query(tmp_path, monkeypatch):
    clock = [100.0]

    class SlowVisibility(ReadVisibility):
        def install(self, connection):
            result = super().install(connection)
            clock[0] = 100.11
            return result

    with _open(tmp_path, query_timeout_ms=100) as index:
        monkeypatch.setattr(database, "time", SimpleNamespace(monotonic=lambda: clock[0]))
        with (  # noqa: PT012 - assert both query and final lease deadline refusals
            pytest.raises(ReadIndexError),
            index.snapshot(visibility=SlowVisibility.capture()) as view,
        ):
            with pytest.raises(ReadIndexError) as failure:
                view.query("SELECT 1")
            assert failure.value.problems[0].code == "HFAPI005"
            assert (view.statements, view.rows, view.bytes) == (1, 0, 0)
        assert not index._reader_controls


def test_partial_or_reentrant_install_never_leaves_an_idle_native_cohort(tmp_path):
    retained = []

    class Reentrant(ReadVisibility):
        def install(self, connection):
            retained.append(connection)
            connection.create_function("index_visible", 1, self.visible)
            with pytest.raises(ReadIndexError):
                view.query("SELECT 1")
            return super().install(connection)

    with _open(tmp_path) as index:
        with index.snapshot(visibility=Reentrant.capture()) as view, pytest.raises(ReadIndexError):
            view.query("SELECT 1")
        assert not index._idle_readers
        assert not index._reader_controls
        assert view._visibility is None
        assert view._control is None
        with pytest.raises(sqlite3.ProgrammingError):
            retained[0].execute("SELECT 1")


@pytest.mark.parametrize(
    "next_entry", ["query", "_health_query", "_qualified_health_query", "_qualified_exact_query"]
)
def test_caught_partial_install_cannot_be_followed_by_any_query(tmp_path, next_entry):
    class Partial(ReadVisibility):
        def install(self, connection):
            connection.create_function("index_visible", 1, self.visible)
            msg = "owned partial install"
            raise RuntimeError(msg)

    with _open(tmp_path) as index:
        with index.snapshot(visibility=Partial.capture()) as view:
            with pytest.raises(RuntimeError, match="owned partial install"):
                view.query("SELECT 1")

            def refused_query():
                if next_entry == "_qualified_exact_query":
                    return view._qualified_exact_query(**_EXACT_FILES_PARAMETERS)
                if next_entry == "_qualified_health_query":
                    return view._qualified_health_query(
                        target_id=None, desired_target_id=None, library_intent=False
                    )
                return view.query("SELECT 2") if next_entry == "query" else view._health_query()

            with pytest.raises(ReadIndexError):
                refused_query()
            assert view.rows == view.bytes == 0
        assert not index._reader_controls
        assert not index._idle_readers


def test_idle_handle_without_its_original_control_is_retired(tmp_path):
    with _open(tmp_path) as index:
        with index.snapshot() as view:
            connection = view._connection
            assert connection is not None
            assert view._health_query()
        index._reader_controls.pop(connection)
        with pytest.raises(ReadIndexError), index.snapshot():
            pytest.fail("orphaned idle handle was reconstructed")
        assert not index._reader_controls
        assert not index._idle_readers
        with pytest.raises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")


def test_post_qualification_control_cache_loss_retires_before_another_lease(tmp_path, monkeypatch):
    native = sqlite3.connect
    armed = False

    class CachedRollback(sqlite3.Connection):
        def executescript(self, sql):
            if armed and sql == "ROLLBACK":
                return self.execute(sql)
            return super().executescript(sql)

    def connect(*args, **kwargs):
        if str(args[0]).endswith("?mode=ro"):
            kwargs["factory"] = CachedRollback
        return native(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    with _open(tmp_path) as index:
        with index.snapshot() as view:
            connection = view._connection
            assert connection is not None
            assert view._health_query()
        armed = True
        with index.snapshot() as view:
            assert view._health_query()
        with pytest.raises(ReadIndexError), index.snapshot() as affected:
            assert affected._health_query()
        assert affected._connection is None
        assert affected._control is None
        assert not index._reader_controls
        assert not index._idle_readers
        with pytest.raises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")
        armed = False
        with index.snapshot() as fresh:
            assert fresh._connection is not connection
            assert fresh._health_query()


def test_fresh_cohort_never_reuses_prior_visibility_or_its_memo(tmp_path):
    with _open(tmp_path) as index:
        with index.snapshot(visibility=ReadVisibility.capture()) as first:
            assert first.query("SELECT index_visible(?)", ("reader-new-secret",)) == ((1,),)
        register_secret("reader-new-secret")
        with index.snapshot(visibility=ReadVisibility.capture()) as second:
            assert second.query("SELECT index_visible(?)", ("reader-new-secret",)) == ((0,),)


def test_failed_native_close_retains_control_metadata_until_actual_retry(tmp_path, monkeypatch):
    native = sqlite3.connect

    class FailedClose(sqlite3.Connection):
        failed = False

        def close(self):
            if not self.failed:
                self.failed = True
                msg = "owned reader close failure"
                raise sqlite3.OperationalError(msg)
            return super().close()

    index = _open(tmp_path)

    def connect(*args, **kwargs):
        return native(*args, **kwargs, factory=FailedClose)

    monkeypatch.setattr(sqlite3, "connect", connect)
    retained = []

    def refused_lease():
        with index.snapshot() as view:
            retained.append(view._connection)
            view.query("COMMIT")

    with pytest.raises(ReadIndexError):
        refused_lease()
    connection = retained[0]
    assert index._closed
    assert index._idle_readers == [connection]
    assert connection in index._reader_controls
    assert index._lock >= 0
    index.close()
    assert not index._reader_controls
    assert not index._idle_readers
    assert index._lock == -1
