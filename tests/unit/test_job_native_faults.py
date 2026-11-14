"""Actual SQLite pressure cannot partially admit or acknowledge durable work."""

import sqlite3
import threading
import time
from contextlib import contextmanager
from functools import partial

import pytest

from hfcache.errors import HfcacheError
from hfcache.job_controller import JobController
from hfcache.job_identity import JobCommand
from hfcache.job_protocol import Claimed, ResolvedPayload, WorkerReport
from hfcache.job_state import Admission, JobState
from hfcache.library_state import LibraryState
from hfcache.read_database import ReadIndex, Statement
from hfcache.server_config import ReadIndexConfig
from tests.fixtures import examples
from tests.unit.test_database_job_process import wait_for
from tests.unit.test_job_controller import KEY, _claim, _report, _started, _worker
from tests.unit.test_job_progress_schema import progress
from tests.unit.test_job_state import REQUEST, WRITER, _admit, _basic
from tests.unit.test_library_state import ADMIN, MODEL, _bootstrap, _edit, _logical, _rows


@contextmanager
def native_context(root, monkeypatch):
    """Limit actual SQLite pages on the owning thread; never synthesize errors."""
    full = threading.Event()
    error_codes = []
    native = sqlite3.connect

    class CapacityConnection(sqlite3.Connection):
        def set_authorizer(self, authorizer_callback):
            self.fixture_authorizer = authorizer_callback
            return super().set_authorizer(authorizer_callback)

        def capacity(self):
            # Owned fault fixture only: preserve the native page-limit injection
            # before BEGIN, and restore the exact production authorizer before SQL.
            callback = getattr(self, "fixture_authorizer", None)
            super().set_authorizer(None)
            try:
                pages = super().execute("PRAGMA page_count").fetchone()[0]
                limit = pages if full.is_set() else 2_147_483_647
                super().execute(f"PRAGMA max_page_count={limit}")
            finally:
                super().set_authorizer(callback)

        def execute(self, sql, *args, **kwargs):
            if sql == "BEGIN IMMEDIATE":
                self.capacity()
            try:
                return super().execute(sql, *args, **kwargs)
            except sqlite3.Error as error:
                error_codes.append(error.sqlite_errorcode)
                raise

        def executescript(self, sql, *args, **kwargs):
            if sql == "BEGIN IMMEDIATE":
                self.capacity()
            try:
                return super().executescript(sql, *args, **kwargs)
            except sqlite3.Error as error:
                error_codes.append(error.sqlite_errorcode)
                raise

    def connect(*args, **kwargs):
        return native(*args, **kwargs, factory=CapacityConnection)

    monkeypatch.setattr(sqlite3, "connect", connect)
    bootstrap = _bootstrap(root / "unavailable-archive")
    settings = ReadIndexConfig.model_validate(
        {
            "profile": "indexed",
            "directory": str(root / "database"),
            "readers": 16,
            "writer_queue": 1,
            "busy_timeout_ms": 1000,
            "query_timeout_ms": 10000,
            "wal_limit_bytes": 1_048_576,
        }
    )
    companion = root / "companion"
    companion.touch(mode=0o600)
    with ReadIndex(
        settings,
        archive_root=bootstrap.storage.archive_root,
        archive_id=bootstrap.storage.archive_id,
    ) as index:
        library = LibraryState(index, bootstrap)
        library.initialize(ADMIN)
        jobs = JobState(library)
        controller = JobController(
            jobs,
            worker_secret=KEY,
            intent_lock_path=companion,
            authorize=lambda _principal, _command: True,
        )
        try:
            with _worker(companion) as (child, peer):
                yield (index, library, jobs, controller, companion, child, peer), full, error_codes
        finally:
            full.clear()
            controller.close()


@contextmanager
def hold_pressure(context, pressure, full):
    index, library, *_rest = context
    if pressure == "full":
        full.set()
        try:
            yield
        finally:
            full.clear()
    elif pressure in {"busy", "queue"}:
        blocker = sqlite3.connect(index.path, isolation_level=None)
        pending = []
        try:
            blocker.execute("BEGIN IMMEDIATE")
            if pressure == "queue":
                first = index.submit((Statement("SELECT 1"),))
                pending.append(first)
                wait_for(first.running, timeout=0.5)
                pending.append(index.submit((Statement("SELECT 2"),)))
            yield
        finally:
            blocker.execute("ROLLBACK")
            blocker.close()
            for unit in pending:
                assert unit.result(timeout=5)
    else:
        assert pressure == "wal"
        with index.snapshot() as held:
            held.query("SELECT COUNT(*) FROM library_versions")
            for number in range(1000):
                try:
                    library.save(_edit(library, revision=f"wal-pressure-{number}"), ADMIN)
                except HfcacheError as error:
                    refusal = error.problems[0].code
                    break
            else:
                pytest.fail("real pinned reader did not create bounded WAL refusal")
            assert refusal == "HFAPI009"
            yield


@pytest.mark.parametrize("boundary", ["admission", "progress"])
@pytest.mark.parametrize("pressure", ["full", "busy", "queue", "wal"])
def test_real_sqlite_pressure_preserves_durable_unit_and_exact_retry(
    tmp_path, monkeypatch, boundary, pressure
):
    with native_context(tmp_path, monkeypatch) as (context, full, error_codes):
        index, _library, jobs, controller, _companion, _child, peer = context
        admitted = _admit(jobs, "previous-acknowledged-intent")
        job = admitted.job.job_id
        intent = _rows(index, "SELECT * FROM job_specifications WHERE job_id=?", (job,))
        if boundary == "progress":
            controller.resume()
            claimed = _claim(controller, peer)
            assert isinstance(claimed, Claimed)
            lease = claimed.lease
            _started(context, lease)
            _report(
                controller,
                peer,
                lease,
                2,
                ResolvedPayload(
                    kind="resolved",
                    repository_type=MODEL[0],
                    repository_id=MODEL[1],
                    commit_sha=examples.SHA,
                ),
                ordinal=0,
            )

            def operation(number):
                report = WorkerReport(
                    schema_version=1,
                    action="report",
                    scope=lease.scope,
                    capability=lease.capability,
                    sequence=3 + number,
                    payload=progress(str(number + 1)),
                )
                return partial(controller.report, report, peer, role="writer")

        else:

            def operation(number):
                return partial(
                    jobs.admit,
                    JobCommand.SYNC,
                    REQUEST,
                    _basic(f"capacity-principal-{number}"),
                    f"capacity-key-{number}",
                )

        with hold_pressure(context, pressure, full):
            for number in range(64 if pressure == "full" else 1):
                retry = operation(number)
                before = _logical(index)
                started = time.monotonic()
                failure = None
                try:
                    retry()
                except HfcacheError as error:
                    failure = error
                if failure is not None:
                    assert failure.problems[0].code == (
                        "HFAPI023" if pressure == "full" else "HFAPI009"
                    )
                    assert time.monotonic() - started < 3
                    assert _logical(index) == before
                    break
                assert pressure == "full", "active native pressure unexpectedly accepted a unit"
            else:
                pytest.fail("actual SQLite page limit did not refuse the durable unit")
        assert jobs.lookup(WRITER, "previous-acknowledged-intent").job_id == job
        assert _rows(index, "SELECT * FROM job_specifications WHERE job_id=?", (job,)) == intent
        if pressure == "full":
            assert sqlite3.SQLITE_FULL in error_codes
        if pressure == "busy":
            assert sqlite3.SQLITE_BUSY in error_codes
        accepted = retry()
        retained = _logical(index)
        repeated = retry()
        if isinstance(accepted, Admission):
            assert isinstance(repeated, Admission)
            assert repeated.job == accepted.job
            assert not repeated.created
        else:
            assert repeated == accepted
        assert _logical(index) == retained
        assert _rows(index, "SELECT COUNT(*) FROM job_results") == ((0,),)
        assert not jobs.library.bootstrap.storage.archive_root.exists()
