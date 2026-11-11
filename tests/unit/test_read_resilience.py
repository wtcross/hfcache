"""INV-024: populated SQLite failure, interruption and same-lineage backup drills."""

import json
import os
import resource
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

import hfcache.read_database as database
from hfcache.identity import RunId
from hfcache.paths import ArchiveLayout
from hfcache.read_database import ReadIndex, ReadIndexError, Statement
from hfcache.read_health import CollectorProgress, record_collector_progress
from hfcache.read_ingest import import_catalog, record_health
from hfcache.reporting import RunReport
from hfcache.server_config import InstalledPolicy, ReadIndexConfig
from tests.fixtures import examples
from tests.unit import test_read_ingest as ingest
from tests.web_functional_fixture import snapshot, write_model

policy = ingest.policy
CRASH_EXIT = 73
_PROBE = "CREATE TABLE resilience_probe(id INTEGER PRIMARY KEY,body BLOB NOT NULL) STRICT"


def _open(directory, policy, **updates):
    config = ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(directory), **updates}
    )
    return ReadIndex(config, archive_root=policy.root, archive_id=policy.archive_id)


def _seed(index, catalog):
    generation = import_catalog(index, catalog)
    record_health(index, "available", observed_at=catalog.observed_at)
    record_collector_progress(
        index, CollectorProgress("idle", last_complete_scan=catalog.observed_at)
    )
    index.submit((Statement(_PROBE),)).result(timeout=5)
    return generation


def _observations(index):
    with index.snapshot() as sql:
        rows = tuple(
            (table, sql.query("SELECT * FROM " + table + " ORDER BY 1"))
            for table in (
                "controller",
                "target_health",
                "collector_progress",
                "storage_observations",
            )
        )
    return ingest._visible(index), rows


def _logical(connection):
    tables = connection.execute(
        "SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name"
    ).fetchall()
    result = {
        "application_id": connection.execute("PRAGMA application_id").fetchone(),
        "user_version": connection.execute("PRAGMA user_version").fetchone(),
    }
    for (table,) in tables:
        escaped = table.replace('"', '""')
        rows = connection.execute(f'SELECT * FROM "{escaped}"').fetchall()
        result[table] = tuple(sorted(rows, key=repr))
    return result


def _reader(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None)


def _new_destination(path):
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)
    return sqlite3.connect(path, isolation_level=None)


def _files(directory):
    return {
        file.name: (file.stat().st_ino, file.stat().st_mode, file.read_bytes())
        for file in directory.iterdir()
    }


def test_full_catalog_sqlite_full_preserves_selection_and_recovers_on_reopen(
    tmp_path, policy, monkeypatch
):
    baseline = ingest._collect(policy)
    directory = tmp_path / "index"
    with _open(directory, policy) as index:
        _seed(index, baseline)
        original = _observations(index)
    report = RunReport.model_validate(
        examples.run_report().model_dump(mode="json")
        | {
            "run_id": "3" * 32,
            "warnings": ["x" * 200_000],
            "outcome": "success_with_warnings",
        }
    )
    write_model(
        ArchiveLayout(policy.root).run_report(report.started_at, RunId(report.run_id)), report
    )
    candidate = ingest._collect(policy)
    archive = snapshot(policy.root, fixture_root=tmp_path)
    observed_errors = []
    original_settings, original_failure = database._settings, database._sql_failure

    def limited(connection, config, *, writer):
        original_settings(connection, config, writer=writer)
        if writer:
            pages = connection.execute("PRAGMA page_count").fetchone()[0]
            connection.execute(f"PRAGMA max_page_count={pages}")

    def classified(error):
        observed_errors.append(error.sqlite_errorname)
        return original_failure(error)

    with monkeypatch.context() as fault:
        fault.setattr(database, "_settings", limited)
        fault.setattr(database, "_sql_failure", classified)
        with _open(directory, policy) as index:
            with pytest.raises(ReadIndexError) as failed:
                import_catalog(index, candidate, batch_statements=16)
            assert failed.value.problems[0].code == "HFAPI023"
            assert "SQLITE_FULL" in observed_errors
            assert _observations(index) == original
    with _open(directory, policy) as index:
        assert _observations(index) == original
        assert import_catalog(index, candidate) > original[0][0]
        assert "3" * 32 in {
            row[0]
            for row in index.submit(
                (
                    Statement(
                        "SELECT run_id FROM catalog_reports WHERE catalog_generation="
                        "(SELECT projection_generation FROM controller)"
                    ),
                )
            ).result(timeout=5)
        }
    assert snapshot(policy.root, fixture_root=tmp_path) == archive


def _write_error_child():
    arguments = json.loads(sys.stdin.read())
    policy = InstalledPolicy(
        Path(arguments["policy"]), Path(arguments["archive"]), arguments["archive_id"]
    )
    errors = []
    original = database._sql_failure

    def classified(error):
        errors.append(error.sqlite_errorname)
        return original(error)

    database._sql_failure = classified
    with _open(Path(arguments["index"]), policy) as index:
        original_limits = resource.getrlimit(resource.RLIMIT_FSIZE)
        largest = max(path.stat().st_size for path in index.root.iterdir())
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (largest + 65536, original_limits[1]))
        first = index.submit(
            (Statement("INSERT INTO resilience_probe VALUES(1,?)", (b"x" * 2_000_000,)),)
        )
        queued = index.submit((Statement("SELECT projection_generation FROM controller"),))
        failed = None
        try:
            first.result(timeout=5)
        except ReadIndexError as error:
            failed = error.problems[0].code
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, original_limits)
        queued_result = queued.result(timeout=5)
        assert first.done()
        assert queued.done()
        index.submit(
            (Statement("INSERT INTO resilience_probe VALUES(2,?)", (b"recovered",)),)
        ).result(timeout=5)
        with index.snapshot() as sql:
            retained = sql.query("SELECT id,body FROM resilience_probe ORDER BY id")
        sys.stdout.write(
            json.dumps(
                {
                    "error": failed,
                    "sqlite_errors": errors,
                    "generation": queued_result[0][0],
                    "retained": [(number, body.decode()) for number, body in retained],
                }
            )
        )


def test_os_file_size_write_error_finalizes_owned_futures_and_preserves_full_catalog(
    tmp_path, policy
):
    baseline = ingest._collect(policy)
    directory = tmp_path / "index"
    with _open(directory, policy) as index:
        _seed(index, baseline)
        expected = _observations(index)
    archive = snapshot(policy.root, fixture_root=tmp_path)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from tests.unit.test_read_resilience import _write_error_child; _write_error_child()",
        ],
        input=json.dumps(
            {
                "policy": str(policy.path),
                "archive": str(policy.root),
                "archive_id": policy.archive_id,
                "index": str(directory),
            }
        ),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    outcome = json.loads(result.stdout)
    assert outcome["error"] == "HFAPI023"
    assert any(name.startswith("SQLITE_IOERR") for name in outcome["sqlite_errors"])
    assert outcome["generation"] == expected[0][0]
    assert outcome["retained"] == [[2, "recovered"]]
    (tmp_path / "write-error-evidence.json").write_text(result.stdout)
    with _open(directory, policy) as restarted:
        assert _observations(restarted) == expected
    assert snapshot(policy.root, fixture_root=tmp_path) == archive


def test_cancelled_full_catalog_reader_does_not_block_writer_or_leak_capacity(tmp_path, policy):
    catalog = ingest._collect(policy)
    directory = tmp_path / "index"
    with _open(directory, policy) as index:
        _seed(index, catalog)
        expected = _observations(index)
    with _open(directory, policy, query_timeout_ms=100, readers=2) as index:
        entered = threading.Event()

        def costly():
            try:
                with index.snapshot() as sql:
                    entered.set()
                    sql.query(
                        "WITH RECURSIVE n(v) AS(VALUES(1) UNION ALL SELECT v+1 FROM n "
                        "WHERE v<1000000000) SELECT sum(v) FROM n"
                    )
            except ReadIndexError as refused:
                return refused.problems[0].code
            return None

        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(costly)
            assert entered.wait(5)
            assert (
                index.submit(
                    (Statement("INSERT INTO resilience_probe VALUES(1,?)", (b"writer continued",)),)
                ).result(timeout=5)
                == ()
            )
            assert pending.result(timeout=5) == "HFAPI005"
        assert index.metrics()["active_readers"] == 0
        assert _observations(index) == expected


def test_db_aware_backup_pins_full_scope_while_writer_and_readers_continue(tmp_path, policy):  # noqa: PLR0915 -- one controlled backup/reopen lifecycle
    baseline = ingest._collect(policy)
    ingest._add_publication(policy)
    candidate = ingest._collect(policy)
    archive = snapshot(policy.root, fixture_root=tmp_path)
    directory, image = tmp_path / "index", tmp_path / "backup.sqlite"
    selected, continue_backup, release_readers = (
        threading.Event(),
        threading.Event(),
        threading.Event(),
    )
    reader_entered = [threading.Event() for _ in range(3)]
    with _open(directory, policy, query_timeout_ms=10000) as index:
        initial = _seed(index, baseline)
        index.submit(
            (Statement("INSERT INTO resilience_probe VALUES(1,?)", (b"x" * 400_000,)),)
        ).result(timeout=5)
        expected = _observations(index)
        owner_inode = (directory / ".owner.lock").stat().st_ino

        def reader(number):
            with index.snapshot() as sql:
                old = sql.query("SELECT projection_generation FROM controller")
                reader_entered[number].set()
                assert release_readers.wait(5)
                assert (
                    sql.query("SELECT projection_generation FROM controller")
                    == old
                    == ((initial,),)
                )

        def backup():
            with closing(_reader(index.path)) as source, closing(_new_destination(image)) as target:
                source.execute("BEGIN")
                contents = _logical(source)

                def progress(status, remaining, total):
                    if not selected.is_set():
                        assert status == sqlite3.SQLITE_OK
                        assert 0 < remaining < total
                        selected.set()
                        assert continue_backup.wait(5)

                source.backup(target, pages=1, progress=progress, sleep=0.001)
                return contents

        with ThreadPoolExecutor(max_workers=4) as pool:
            readers = [pool.submit(reader, number) for number in range(3)]
            backed_up = pool.submit(backup)
            try:
                assert all(event.wait(5) for event in reader_entered)
                assert selected.wait(5)
                assert index.metrics()["active_readers"] == 3
                assert import_catalog(index, candidate) > initial
                assert ingest._visible(index)[0] > initial
            finally:
                continue_backup.set()
                release_readers.set()
            for pending in readers:
                pending.result(timeout=5)
            contents = backed_up.result(timeout=5)
        with closing(_reader(image)) as backup_connection:
            assert _logical(backup_connection) == contents
        assert index.metrics()["active_readers"] == 0
        _refuse_backup_fresh_owner(tmp_path / "fresh-owner", image, policy)
        assert ingest._visible(index)[0] > initial

    evidence = tmp_path / "preserved-index"
    evidence.mkdir(mode=0o700)
    for path in directory.iterdir():
        if path.name != ".owner.lock":
            path.rename(evidence / path.name)
    shutil.copyfile(image, directory / database.DATABASE_NAME)
    (directory / database.DATABASE_NAME).chmod(0o600)
    assert (directory / ".owner.lock").stat().st_ino == owner_inode
    with _open(directory, policy) as reopened:
        assert _observations(reopened) == expected
        with closing(_reader(reopened.path)) as actual:
            assert _logical(actual) == contents
    assert evidence.joinpath(database.DATABASE_NAME).is_file()
    assert snapshot(policy.root, fixture_root=tmp_path) == archive


def _refuse_backup_fresh_owner(directory, image, policy):
    directory.mkdir(mode=0o700)
    shutil.copyfile(image, directory / database.DATABASE_NAME)
    (directory / database.DATABASE_NAME).chmod(0o600)
    owner = os.open(directory / ".owner.lock", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(owner)
    previous = _files(directory)
    with pytest.raises(ReadIndexError) as caught:
        _open(directory, policy)
    assert caught.value.problems[0].code == "HFAPI023"
    assert _files(directory) == previous


def _backup_interrupt_child():
    source_path, destination, marker = map(Path, sys.argv[1:])
    with closing(_reader(source_path)) as source, closing(_new_destination(destination)) as target:
        source.execute("BEGIN")
        source.execute("SELECT projection_generation FROM controller").fetchall()

        def progress(status, remaining, total):
            assert status == sqlite3.SQLITE_OK
            assert 0 < remaining < total
            marker.write_text(json.dumps({"remaining_pages": remaining, "total_pages": total}))
            os._exit(CRASH_EXIT)

        source.backup(target, pages=1, progress=progress, sleep=0.001)


def test_interrupted_backup_preserves_source_and_incomplete_image_without_claiming_catalog(
    tmp_path, policy
):
    catalog = ingest._collect(policy)
    archive = snapshot(policy.root, fixture_root=tmp_path)
    destination = tmp_path / "interrupted-backup"
    destination.mkdir(mode=0o700)
    image = destination / database.DATABASE_NAME
    marker = tmp_path / "backup-interruption.json"
    with _open(tmp_path / "index", policy) as index:
        _seed(index, catalog)
        index.submit(
            (Statement("INSERT INTO resilience_probe VALUES(1,?)", (b"x" * 400_000,)),)
        ).result(timeout=5)
        expected = _observations(index)
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from tests.unit.test_read_resilience import _backup_interrupt_child; "
                    "_backup_interrupt_child()"
                ),
                str(index.path),
                str(image),
                str(marker),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert result.returncode == CRASH_EXIT, result.stderr
        progress = json.loads(marker.read_text())
        assert 0 < progress["remaining_pages"] < progress["total_pages"]
        before = _files(destination)
        with pytest.raises(ReadIndexError) as caught:
            _open(destination, policy)
        assert caught.value.problems[0].code == "HFAPI023"
        assert _files(destination) == before
        assert _observations(index) == expected
        index.submit(
            (Statement("INSERT INTO resilience_probe VALUES(2,?)", (b"source survived",)),)
        ).result(timeout=5)
        assert _observations(index) == expected
    assert snapshot(policy.root, fixture_root=tmp_path) == archive


def test_separate_rebuild_interruption_preserves_original_unknown_state_then_retries(
    tmp_path, policy
):
    baseline = ingest._collect(policy)
    original, rebuilt = tmp_path / "original-index", tmp_path / "rebuilt-index"
    with _open(original, policy) as index:
        _seed(index, baseline)
        expected = _observations(index)
    unknown = original / "operator-evidence"
    unknown.write_bytes(b"unexplained operator history; never discard\n")
    unknown.chmod(0o600)
    retained = _files(original)
    ingest._add_publication(policy)
    candidate = ingest._collect(policy)
    archive = snapshot(policy.root, fixture_root=tmp_path)
    ingest._interrupt(policy, rebuilt, "after_batch", 1)
    assert _files(original) == retained
    with pytest.raises(ReadIndexError) as caught:
        _open(original, policy)
    assert caught.value.problems[0].code == "HFAPI023"
    assert _files(original) == retained
    with _open(rebuilt, policy) as index:
        with index.snapshot() as sql:
            assert sql.query("SELECT projection_generation FROM controller") == ((0,),)
            with pytest.raises(ReadIndexError) as unavailable:
                sql.require_generation()
        assert unavailable.value.problems[0].code == "HFAPI009"
        assert import_catalog(index, candidate, batch_statements=16) > 0
        current = ingest._visible(index)
        assert current[1] != expected[0][1]
    # The drained WAL is empty. Immutable forensic inspection of this closed,
    # owned fixture avoids even SQLite's normal transient SHM read-mark writes.
    assert retained[database.DATABASE_NAME + "-wal"][2] == b""
    uri = (original / database.DATABASE_NAME).as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as source:
        assert source.execute("SELECT * FROM controller").fetchall() == list(expected[1][0][1])
    assert unknown.read_bytes() == retained[unknown.name][2]
    assert _files(original) == retained
    assert snapshot(policy.root, fixture_root=tmp_path) == archive


def test_populated_wal_pressure_bounds_writes_then_recovers_after_concurrent_readers(
    tmp_path, policy
):
    catalog = ingest._collect(policy)
    directory = tmp_path / "index"
    ready, release = threading.Event(), threading.Event()
    with _open(directory, policy) as index:
        _seed(index, catalog)
        expected = _observations(index)
    with _open(directory, policy, wal_limit_bytes=1048576, query_timeout_ms=10000) as index:

        def pinned():
            with index.snapshot() as sql:
                assert sql.require_generation() == expected[0][0]
                assert sql.query("SELECT count(*) FROM resilience_probe") == ((0,),)
                ready.set()
                assert release.wait(5)
                assert sql.require_generation() == expected[0][0]
                assert sql.query("SELECT count(*) FROM resilience_probe") == ((0,),)

        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(pinned)
            try:
                assert ready.wait(5)
                for number in range(20):
                    try:
                        index.submit(
                            (
                                Statement(
                                    "INSERT INTO resilience_probe VALUES(?,?)",
                                    (number, b"x" * 200_000),
                                ),
                            )
                        ).result(timeout=5)
                    except ReadIndexError as error:
                        refusal = error.problems[0].code
                        break
                else:
                    pytest.fail("pinned reader did not bound full-schema WAL growth")
                assert refusal == "HFAPI009"
                # At most one bounded accepted write can cross the configured threshold.
                assert (directory / (database.DATABASE_NAME + "-wal")).stat().st_size < 1_400_000
                assert _observations(index) == expected
            finally:
                release.set()
            pending.result(timeout=5)
        assert index.metrics()["active_readers"] == 0
        index.submit(
            (Statement("INSERT INTO resilience_probe VALUES(99,?)", (b"after drain",)),)
        ).result(timeout=5)
        assert (directory / (database.DATABASE_NAME + "-wal")).stat().st_size < 1048576
        assert _observations(index) == expected
    with _open(directory, policy) as restarted:
        assert _observations(restarted) == expected
        with restarted.snapshot() as sql:
            assert sql.query("SELECT body FROM resilience_probe WHERE id=99") == (
                (b"after drain",),
            )


@pytest.mark.parametrize("mutation", ["future", "application_id", "checksum", "archive", "corrupt"])
def test_populated_unrecognized_database_preserves_exact_owned_evidence(tmp_path, policy, mutation):
    catalog = ingest._collect(policy)
    directory = tmp_path / "index"
    with _open(directory, policy) as index:
        generation = _seed(index, catalog)
    archive = snapshot(policy.root, fixture_root=tmp_path)
    path = directory / database.DATABASE_NAME
    original = tmp_path / "known-good.sqlite"
    shutil.copyfile(path, original)
    original.chmod(0o600)
    mutations = {
        "future": "PRAGMA user_version=999",
        "application_id": "PRAGMA application_id=7",
        "checksum": "UPDATE read_index_schema SET checksum='unrecognized' WHERE version=4",
        "archive": "UPDATE controller SET archive_id='eabff8c1-de5d-4b66-8d28-5e0f817afaea'",
    }
    if mutation == "corrupt":
        with path.open("r+b") as stream:
            stream.write(b"corrupt SQLite!\x00")
    else:
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(mutations[mutation])
    before = _files(directory)
    with pytest.raises(ReadIndexError) as caught:
        _open(directory, policy)
    assert caught.value.problems[0].code == "HFAPI023"
    assert _files(directory) == before
    with closing(_reader(original)) as known_good:
        assert known_good.execute("SELECT projection_generation FROM controller").fetchone() == (
            generation,
        )
        assert known_good.execute("SELECT count(*) FROM catalog_publications").fetchone()[0] > 0
    assert snapshot(policy.root, fixture_root=tmp_path) == archive


def _migration_interrupt_child():
    directory, archive, archive_id = sys.argv[1:]
    migrations = (
        *database.MIGRATIONS,
        database.Migration(("CREATE TABLE interrupted_migration(value TEXT) STRICT",)),
    )

    def checkpoint(name):
        assert name == "before_migration_commit"
        os._exit(CRASH_EXIT)

    config = ReadIndexConfig.model_validate({"profile": "indexed", "directory": directory})
    with pytest.MonkeyPatch.context() as fault:
        fault.setattr(database, "MIGRATIONS", migrations)
        ReadIndex(config, archive_root=Path(archive), archive_id=archive_id, checkpoint=checkpoint)


def test_populated_forward_migration_process_crash_reopens_exact_previous_projection(
    tmp_path, policy
):
    catalog = ingest._collect(policy)
    directory = tmp_path / "index"
    with _open(directory, policy) as index:
        _seed(index, catalog)
        expected = _observations(index)
        with closing(_reader(index.path)) as connection:
            original = _logical(connection)
    archive = snapshot(policy.root, fixture_root=tmp_path)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from tests.unit.test_read_resilience import _migration_interrupt_child; "
                "_migration_interrupt_child()"
            ),
            str(directory),
            str(policy.root),
            policy.archive_id,
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == CRASH_EXIT, result.stderr
    with _open(directory, policy) as index:
        assert _observations(index) == expected
        with closing(_reader(index.path)) as connection:
            assert _logical(connection) == original
        index.submit(
            (Statement("INSERT INTO resilience_probe VALUES(1,?)", (b"post-crash writer",)),)
        ).result(timeout=5)
    assert snapshot(policy.root, fixture_root=tmp_path) == archive
