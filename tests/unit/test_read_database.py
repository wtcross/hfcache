"""INV-024: real SQLite isolation, owner exclusion and preserved storage failure."""

import sqlite3
import subprocess
import sys
import time
from contextlib import closing, contextmanager

import pytest
from pydantic import ValidationError

import hfcache.read_database as database
from hfcache.read_database import (
    Migration,
    ReadIndex,
    ReadIndexConstraintError,
    ReadIndexError,
    Statement,
)
from hfcache.server_config import ReadIndexConfig, validate_server_config_mapping
from hfcache.storage import parse_mount_table

ARCHIVE_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
OTHER_ARCHIVE = "eabff8c1-de5d-4b66-8d28-5e0f817afaea"


@pytest.fixture(autouse=True)
def foundation_only(monkeypatch):
    # Exercise the ownership layer without inventing ready projection rows.
    # The normalized schema, real v1→v2 migration and pointer constraints have
    # independent fixtures in test_read_projection_schema.py.
    monkeypatch.setattr(database, "MIGRATIONS", database.MIGRATIONS[:1])


def settings(tmp_path, **updates):
    return ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(tmp_path / "index"), **updates}
    )


def open_index(tmp_path, **updates):
    return ReadIndex(
        settings(tmp_path, **updates), archive_root=tmp_path / "archive", archive_id=ARCHIVE_ID
    )


def generation(index):
    with index.snapshot() as snapshot:
        return snapshot.query("SELECT projection_generation FROM controller")[0][0]


def set_generation(index, value):
    return index.submit(
        (Statement("UPDATE controller SET projection_generation=? WHERE singleton=1", (value,)),)
    ).result(timeout=5)


def files(root):
    return {
        path.name: (path.stat().st_mode, path.stat().st_ino, path.read_bytes())
        for path in root.iterdir()
    }


def payload_schema(monkeypatch):
    monkeypatch.setattr(
        database,
        "MIGRATIONS",
        (
            *database.MIGRATIONS,
            Migration(
                ("CREATE TABLE test_payload(id INTEGER PRIMARY KEY, body BLOB NOT NULL) STRICT",)
            ),
        ),
    )


def test_real_file_restart_settings_bound_values_and_private_sidecars(tmp_path):
    config = settings(tmp_path)
    with open_index(tmp_path) as index:
        assert index.root == config.directory
        assert index.runtime["sqlite_version"] == sqlite3.sqlite_version
        assert index.runtime["sqlite_source_id"]
        assert index.runtime["journal_mode"] == "wal"
        assert index.runtime["foreign_keys"] == 1
        assert index.runtime["synchronous"] == 2
        assert index.runtime["busy_timeout_ms"] == 250
        assert index.runtime["wal_autocheckpoint"] == 0
        assert generation(index) == 0
        controller_id = index.runtime["controller_id"]
        assert (index.root / database.DATABASE_NAME).is_file()
        assert index.root.stat().st_mode & 0o777 == 0o700
        for path in index.root.iterdir():
            assert path.stat().st_mode & 0o777 == 0o600
            assert path.stat().st_nlink == 1
        set_generation(index, 17)
        with index.snapshot() as snapshot:
            assert not hasattr(snapshot, "submit")
            assert snapshot.query("SELECT ?", ("' UNION SELECT 'untrusted",)) == (
                ("' UNION SELECT 'untrusted",),
            )
    with open_index(tmp_path) as index:
        assert index.runtime["controller_id"] == controller_id
        assert generation(index) == 17
    assert not (tmp_path / "archive").exists()


def test_read_snapshot_remains_coherent_across_writer_commit(tmp_path):
    with open_index(tmp_path) as index:
        set_generation(index, 10)
        with index.snapshot() as snapshot:
            assert snapshot.query("SELECT projection_generation FROM controller") == ((10,),)
            set_generation(index, 11)
            assert snapshot.query("SELECT projection_generation FROM controller") == ((10,),)
        assert generation(index) == 11


def test_atomic_write_unit_rolls_back_before_later_success(tmp_path):
    with open_index(tmp_path) as index:
        with pytest.raises(ReadIndexError) as caught:
            index.submit(
                (
                    Statement("UPDATE controller SET projection_generation=9"),
                    Statement("UPDATE controller SET projection_generation=-1"),
                )
            ).result(timeout=5)
        assert caught.value.problems[0].code == "HFAPI023"
        assert generation(index) == 0
        set_generation(index, 3)
        assert generation(index) == 3


def test_required_result_rolls_back_prior_write_and_owner_remains_healthy(tmp_path):
    with open_index(tmp_path) as index:
        with pytest.raises(ReadIndexError) as caught:
            index.submit(
                (
                    Statement("UPDATE controller SET projection_generation=9"),
                    Statement(
                        "SELECT 1 FROM controller WHERE projection_generation=8", require_rows=True
                    ),
                )
            ).result(timeout=5)
        assert caught.value.problems[0].code == "HFAPI023"
        assert not isinstance(caught.value, ReadIndexConstraintError)
        assert generation(index) == 0
        # A required condition observes the same transaction's writes, and a
        # refused unit does not poison the owner or change legacy empty reads.
        rows = index.submit(
            (
                Statement("UPDATE controller SET projection_generation=3"),
                Statement("SELECT projection_generation FROM controller", require_rows=True),
                Statement("SELECT 1 WHERE 0"),
            )
        ).result(timeout=5)
        assert rows == ((3,),)
        assert generation(index) == 3


def test_required_result_rolls_back_a_successful_returning_prefix(tmp_path):
    with open_index(tmp_path) as index:
        with pytest.raises(ReadIndexError):
            index.submit(
                (
                    Statement("UPDATE controller SET projection_generation=7 RETURNING singleton"),
                    Statement(
                        "UPDATE controller SET projection_generation=8 "
                        "WHERE singleton=2 RETURNING singleton",
                        require_rows=True,
                    ),
                )
            ).result(timeout=5)
        assert generation(index) == 0


def test_second_controller_refuses_without_discarding_first_owner(tmp_path):
    with open_index(tmp_path) as index:
        set_generation(index, 2)
        with pytest.raises(ReadIndexError) as caught:
            open_index(tmp_path)
        assert caught.value.problems[0].code == "HFAPI023"
        assert generation(index) == 2
        set_generation(index, 3)
        assert generation(index) == 3


def test_owner_exclusion_uses_a_real_process_boundary(tmp_path):
    source = """
import json,sys
from pathlib import Path
from hfcache.read_database import ReadIndex,ReadIndexError
from hfcache.server_config import ReadIndexConfig
config = ReadIndexConfig.model_validate(json.loads(sys.stdin.read()))
try:
    with ReadIndex(config,archive_root=Path(sys.argv[1]),archive_id=sys.argv[2]):
        raise SystemExit(10)
except ReadIndexError as error:
    print(error.problems[0].code)
"""
    with open_index(tmp_path) as index:
        result = subprocess.run(
            [sys.executable, "-c", source, str(tmp_path / "archive"), ARCHIVE_ID],
            input=settings(tmp_path).model_dump_json(),
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        assert result.stdout.strip() == "HFAPI023"
        assert generation(index) == 0


@pytest.mark.parametrize(
    "mutation",
    [
        "PRAGMA application_id=7",
        "PRAGMA user_version=999",
        "UPDATE read_index_schema SET checksum='unrecognized'",
        "UPDATE controller SET archive_id='eabff8c1-de5d-4b66-8d28-5e0f817afaea'",
        "UPDATE controller SET controller_id='not-a-uuid'",
    ],
)
def test_unknown_or_mismatched_schema_is_preserved(tmp_path, mutation):
    with open_index(tmp_path) as index:
        set_generation(index, 4)
    root = tmp_path / "index"
    with closing(sqlite3.connect(root / database.DATABASE_NAME)) as connection, connection:
        connection.execute(mutation)
    before = files(root)
    with pytest.raises(ReadIndexError) as caught:
        open_index(tmp_path)
    assert caught.value.problems[0].code == "HFAPI023"
    assert files(root) == before


@pytest.mark.parametrize("content", [b"", b"not a SQLite database\x00preserve me"])
def test_unknown_empty_or_corrupt_database_is_never_reinitialized(tmp_path, content):
    root = tmp_path / "index"
    root.mkdir(mode=0o700)
    path = root / database.DATABASE_NAME
    path.write_bytes(content)
    path.chmod(0o600)
    with pytest.raises(ReadIndexError) as caught:
        open_index(tmp_path)
    assert caught.value.problems[0].code == "HFAPI023"
    assert path.read_bytes() == content


def test_forward_migration_failure_rolls_back_schema_and_identity(tmp_path, monkeypatch):
    with open_index(tmp_path) as index:
        set_generation(index, 12)
        controller_id = index.runtime["controller_id"]
    known_version = len(database.MIGRATIONS)
    monkeypatch.setattr(
        database,
        "MIGRATIONS",
        (*database.MIGRATIONS, Migration(("CREATE TABLE migration_probe(value TEXT) STRICT",))),
    )

    def interrupt(stage):
        assert stage == "before_migration_commit"
        message = "owned migration interruption"
        raise RuntimeError(message)

    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path),
            archive_root=tmp_path / "archive",
            archive_id=ARCHIVE_ID,
            checkpoint=interrupt,
        )
    with closing(sqlite3.connect((tmp_path / "index") / database.DATABASE_NAME)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (known_version,)
        assert (
            connection.execute(
                "SELECT name FROM sqlite_schema WHERE name='migration_probe'"
            ).fetchall()
            == []
        )
        assert connection.execute("SELECT controller_id FROM controller").fetchone() == (
            controller_id,
        )
    with open_index(tmp_path) as index:
        assert index.runtime["schema_version"] == known_version + 1
        assert generation(index) == 12


def test_process_death_before_forward_migration_commit_is_recoverable(tmp_path, monkeypatch):
    with open_index(tmp_path) as index:
        set_generation(index, 13)
        controller_id = index.runtime["controller_id"]
    initial_version = len(database.MIGRATIONS)
    source = """
import json,os,sys
from pathlib import Path
import hfcache.read_database as database
from hfcache.server_config import ReadIndexConfig
database.MIGRATIONS = (*database.MIGRATIONS[:1],
    database.Migration(("CREATE TABLE crash_probe(value TEXT) STRICT",)))
def die(stage):
    os._exit(73)
database.ReadIndex(ReadIndexConfig.model_validate(json.loads(sys.stdin.read())),
    archive_root=Path(sys.argv[1]),archive_id=sys.argv[2],checkpoint=die)
"""
    result = subprocess.run(
        [sys.executable, "-c", source, str(tmp_path / "archive"), ARCHIVE_ID],
        input=settings(tmp_path).model_dump_json(),
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 73
    with closing(sqlite3.connect((tmp_path / "index") / database.DATABASE_NAME)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (initial_version,)
        assert (
            connection.execute("SELECT name FROM sqlite_schema WHERE name='crash_probe'").fetchall()
            == []
        )
        assert connection.execute(
            "SELECT controller_id,projection_generation FROM controller"
        ).fetchone() == (controller_id, 13)
    monkeypatch.setattr(
        database,
        "MIGRATIONS",
        (*database.MIGRATIONS, Migration(("CREATE TABLE crash_probe(value TEXT) STRICT",))),
    )
    with open_index(tmp_path) as index:
        assert index.runtime["schema_version"] == initial_version + 1
        assert generation(index) == 13
        with index.snapshot() as snapshot:
            assert snapshot.query("SELECT count(*) FROM crash_probe") == ((0,),)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE controller SET projection_generation=99",
        "DELETE FROM controller",
        "COMMIT",
        "ROLLBACK",
        "CREATE TABLE forbidden(value TEXT)",
        "ATTACH DATABASE ':memory:' AS forbidden",
        "PRAGMA query_only=OFF",
        "PRAGMA wal_checkpoint(TRUNCATE)",
        "PRAGMA user_version=99",
        "SELECT load_extension('/no/such/owned-extension')",
    ],
)
def test_read_capability_cannot_write_attach_or_checkpoint(tmp_path, statement):
    with open_index(tmp_path) as index:
        with pytest.raises(ReadIndexError) as caught, index.snapshot() as snapshot:
            snapshot.query(statement)
        assert caught.value.problems[0].code == "HFAPI023"
        assert generation(index) == 0


def test_reader_capacity_and_aggregate_row_budget_are_bounded(tmp_path):
    with open_index(tmp_path, readers=1, max_result_rows=2) as index:
        with index.snapshot() as snapshot:
            assert snapshot.query("SELECT 1") == ((1,),)
            with pytest.raises(ReadIndexError) as caught, index.snapshot():
                pytest.fail("reader capacity must refuse before entering")
            assert caught.value.problems[0].code == "HFAPI009"
            assert snapshot.query("SELECT 2") == ((2,),)
            with pytest.raises(ReadIndexError) as caught:
                snapshot.query("SELECT 3")
            assert caught.value.problems[0].code == "HFAPI005"
        assert generation(index) == 0


def test_sql_progress_cancellation_does_not_poison_later_reads(tmp_path):
    with open_index(tmp_path, query_timeout_ms=20) as index:
        started = time.monotonic()
        with pytest.raises(ReadIndexError) as caught, index.snapshot() as snapshot:
            snapshot.query(
                "WITH RECURSIVE n(v) AS (VALUES(1) UNION ALL SELECT v+1 FROM n "
                "WHERE v<100000000) SELECT sum(v) FROM n"
            )
        assert caught.value.problems[0].code == "HFAPI005"
        assert time.monotonic() - started < 2
        assert generation(index) == 0


def test_sql_value_byte_budget_refuses_before_large_result_is_returned(tmp_path):
    with open_index(tmp_path, max_result_bytes=1024) as index:
        with pytest.raises(ReadIndexError) as caught, index.snapshot() as snapshot:
            snapshot.query("SELECT zeroblob(2048)")
        assert caught.value.problems[0].code == "HFAPI005"
        assert generation(index) == 0


def test_real_busy_lock_is_classified_and_writer_can_continue(tmp_path):
    with open_index(tmp_path, busy_timeout_ms=30) as index:
        blocker = sqlite3.connect(index.path, isolation_level=None)
        try:
            blocker.execute("BEGIN IMMEDIATE")
            started = time.monotonic()
            with pytest.raises(ReadIndexError) as caught:
                set_generation(index, 4)
            assert caught.value.problems[0].code == "HFAPI009"
            assert time.monotonic() - started < 2
            assert generation(index) == 0
        finally:
            blocker.close()
        set_generation(index, 5)
        assert generation(index) == 5


def test_pending_write_queue_has_a_hard_limit_and_drains_owned_units(tmp_path):
    with open_index(tmp_path, writer_queue=1, busy_timeout_ms=1000) as index:
        blocker = sqlite3.connect(index.path, isolation_level=None)
        try:
            blocker.execute("BEGIN IMMEDIATE")
            first = index.submit((Statement("UPDATE controller SET projection_generation=1"),))
            deadline = time.monotonic() + 0.5
            while not first.running() and not first.done() and time.monotonic() < deadline:
                time.sleep(0.001)
            assert first.running()
            second = index.submit((Statement("UPDATE controller SET projection_generation=2"),))
            with pytest.raises(ReadIndexError) as caught:
                index.submit((Statement("UPDATE controller SET projection_generation=3"),))
            assert caught.value.problems[0].code == "HFAPI009"
            blocker.execute("ROLLBACK")
            assert first.result(timeout=5) == ()
            assert second.result(timeout=5) == ()
            assert generation(index) == 2
        finally:
            blocker.close()


def test_real_sqlite_full_error_preserves_prior_commit(tmp_path, monkeypatch):
    with open_index(tmp_path) as index:
        controller_id = index.runtime["controller_id"]
        set_generation(index, 8)
    original = database._settings

    def limited(connection, config, *, writer):
        original(connection, config, writer=writer)
        if writer:
            pages = connection.execute("PRAGMA page_count").fetchone()[0]
            connection.execute(f"PRAGMA max_page_count={pages + 2}")

    monkeypatch.setattr(database, "_settings", limited)
    with open_index(tmp_path) as index:
        with pytest.raises(ReadIndexError) as caught:
            index.submit(
                (Statement("UPDATE controller SET controller_id=?", ("x" * 200_000,)),)
            ).result(timeout=5)
        assert caught.value.problems[0].code == "HFAPI023"
        assert generation(index) == 8
        with index.snapshot() as snapshot:
            assert snapshot.query("SELECT controller_id FROM controller") == ((controller_id,),)
        set_generation(index, 9)
        assert generation(index) == 9


def test_pinned_reader_checkpoint_pressure_refuses_more_writes(tmp_path, monkeypatch):
    payload_schema(monkeypatch)
    with open_index(tmp_path, wal_limit_bytes=1048576) as index:
        with index.snapshot() as snapshot:
            assert snapshot.query("SELECT count(*) FROM test_payload") == ((0,),)
            for number in range(20):
                try:
                    index.submit(
                        (
                            Statement(
                                "INSERT INTO test_payload VALUES(?,?)", (number, b"x" * 200_000)
                            ),
                        )
                    ).result(timeout=5)
                except ReadIndexError as error:
                    refusal = error.problems[0].code
                    break
            else:
                pytest.fail("pinned reader did not stop WAL growth at the configured threshold")
            assert refusal == "HFAPI009"
            assert snapshot.query("SELECT count(*) FROM test_payload") == ((0,),)
        index.submit(
            (Statement("INSERT INTO test_payload VALUES(99,?)", (b"after-drain",)),)
        ).result(timeout=5)
        with index.snapshot() as snapshot:
            assert snapshot.query("SELECT body FROM test_payload WHERE id=99") == (
                (b"after-drain",),
            )


@pytest.mark.parametrize("entry", ["unknown", "symlink", "hardlink", "wrong_mode"])
def test_unsafe_existing_entries_refuse_without_cleanup(tmp_path, entry):
    root = tmp_path / "index"
    root.mkdir(mode=0o700)
    outside = tmp_path / "unrelated"
    outside.write_bytes(b"preserve original evidence")
    outside.chmod(0o600)
    path = root / database.DATABASE_NAME
    if entry == "unknown":
        path = root / "operator-evidence"
        path.write_bytes(b"unknown, preserve")
        path.chmod(0o600)
    elif entry == "symlink":
        path.symlink_to(outside)
    elif entry == "hardlink":
        path.hardlink_to(outside)
    else:
        path.write_bytes(b"preserve")
        path.chmod(0o640)
    before = outside.read_bytes()
    with pytest.raises(ReadIndexError):
        open_index(tmp_path)
    assert path.exists()
    assert outside.read_bytes() == before


def test_wrong_directory_mode_and_symlinked_parent_are_rejected(tmp_path):
    root = tmp_path / "index"
    root.mkdir(mode=0o755)
    with pytest.raises(ReadIndexError):
        open_index(tmp_path)
    assert list(root.iterdir()) == []
    other = tmp_path / "other"
    other.mkdir(mode=0o700)
    alias = tmp_path / "alias"
    alias.symlink_to(other, target_is_directory=True)
    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path, directory=str(alias / "index")),
            archive_root=tmp_path / "archive",
            archive_id=ARCHIVE_ID,
        )
    assert list(other.iterdir()) == []


@pytest.mark.parametrize("filesystem", ["nfs", "nfs4", "cifs", "overlay", "tmpfs", "unknown"])
def test_unsupported_filesystem_refuses_before_creating_state(tmp_path, monkeypatch, filesystem):
    mounts = parse_mount_table(f"1 0 0:1 / / rw - {filesystem} fixture.invalid:/archive rw")
    monkeypatch.setattr(database, "read_mount_table", lambda: mounts)
    with pytest.raises(ReadIndexError):
        open_index(tmp_path)
    assert not (tmp_path / "index").exists()


@pytest.mark.parametrize("scope", ["inside", "ancestor", "same"])
def test_archive_overlap_refuses_without_touching_archive(tmp_path, scope):
    archive = tmp_path / "archive"
    if scope == "inside":
        root = archive / "index"
    elif scope == "ancestor":
        root = tmp_path
    else:
        root = archive
    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path, directory=str(root)), archive_root=archive, archive_id=ARCHIVE_ID
        )
    assert not archive.exists()


@pytest.mark.parametrize("version", [(3, 44, 6), (3, 46, 1), (3, 50, 7), (3, 51, 2)])
def test_unreviewed_runtime_refuses_even_older_branch_backports(tmp_path, monkeypatch, version):
    monkeypatch.setattr(sqlite3, "sqlite_version_info", version)
    with pytest.raises(ReadIndexError):
        open_index(tmp_path)
    assert not (tmp_path / "index").exists()


def test_legacy_defaults_do_not_open_or_create_any_database(tmp_path):
    config = validate_server_config_mapping(
        {"schema_version": 1, "credentials": {"writer": {"systemd_name": "rest-writer"}}}
    )
    assert config.read_index.profile == "legacy"
    assert config.read_index.directory is None
    with pytest.raises(ReadIndexError):
        ReadIndex(config.read_index, archive_root=tmp_path / "archive", archive_id=ARCHIVE_ID)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "updates",
    [
        {"profile": "indexed", "directory": None},
        {"profile": "legacy"},
        {"profile": "unknown"},
        {"directory": "relative"},
        {"directory": "/tmp/../index"},
        {"directory": "/tmp//index"},
        {"readers": True},
        {"readers": 0},
        {"readers": 33},
        {"writer_queue": 0},
        {"busy_timeout_ms": "250"},
        {"query_timeout_ms": 0},
        {"max_result_rows": 0},
        {"max_result_bytes": 1023},
        {"wal_limit_bytes": 1048575},
        {"arbitrary_sql": "forbidden"},
    ],
)
def test_read_index_settings_are_strict_and_explicit(tmp_path, updates):
    with pytest.raises((ValidationError, database.SafetyError)):
        settings(tmp_path, **updates)


def test_closed_owner_refuses_reads_and_new_write_units(tmp_path):
    index = open_index(tmp_path)
    set_generation(index, 5)
    index.close()
    with pytest.raises(ReadIndexError) as caught, index.snapshot():
        pytest.fail("closed owner admitted a reader")
    assert caught.value.problems[0].code == "HFAPI009"
    with pytest.raises(ReadIndexError) as caught:
        index.submit((Statement("SELECT 1"),))
    assert caught.value.problems[0].code == "HFAPI009"
    with open_index(tmp_path) as restarted:
        assert generation(restarted) == 5


def test_writer_returning_rows_share_a_finite_result_budget_and_rollback(tmp_path):
    with open_index(tmp_path, max_result_rows=2) as index:
        with pytest.raises(ReadIndexError) as caught:
            index.submit(
                (
                    Statement("UPDATE controller SET projection_generation=6"),
                    Statement("SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3"),
                )
            ).result(timeout=5)
        assert caught.value.problems[0].code == "HFAPI005"
        assert generation(index) == 0
        set_generation(index, 7)
        assert generation(index) == 7


@pytest.mark.parametrize("replace", [False, True])
def test_missing_or_replaced_owner_cannot_admit_second_controller(tmp_path, replace):
    with open_index(tmp_path) as index:
        set_generation(index, 2)
        lock = index.root / ".owner.lock"
        displaced = tmp_path / "displaced-owner.lock"
        lock.rename(displaced)
        if replace:
            lock.touch(mode=0o600)
        try:
            with pytest.raises(ReadIndexError):
                open_index(tmp_path)
            assert lock.exists() is replace
            with pytest.raises(ReadIndexError), index.snapshot():
                pytest.fail("owner identity changed")
        finally:
            displaced.replace(lock)
        assert generation(index) == 2


@pytest.mark.parametrize(
    "control",
    [
        "COMMIT",
        "ROLLBACK",
        "SAVEPOINT misplaced",
        "PRAGMA query_only=ON",
        "ATTACH DATABASE ':memory:' AS extra",
    ],
)
def test_write_unit_rejects_embedded_connection_or_transaction_control(tmp_path, control):
    with open_index(tmp_path) as index:
        with pytest.raises(ReadIndexError):
            index.submit(
                (Statement("UPDATE controller SET projection_generation=6"), Statement(control))
            ).result(timeout=5)
        assert generation(index) == 0
        set_generation(index, 1)
        assert generation(index) == 1


def test_reader_deadline_applies_even_when_next_statement_is_short(tmp_path):
    with open_index(tmp_path, query_timeout_ms=50) as index:
        with pytest.raises(ReadIndexError) as held, index.snapshot() as snapshot:  # noqa: PT012 - age a real snapshot
            assert snapshot.query("SELECT 1") == ((1,),)
            assert index.metrics()["active_readers"] == 1
            time.sleep(0.07)
            snapshot.query("SELECT 2")
        assert held.value.problems[0].code == "HFAPI005"
        assert index.metrics()["active_readers"] == 0


def test_future_schema_in_crash_retained_wal_preserves_durable_bytes(tmp_path):
    with open_index(tmp_path) as index:
        set_generation(index, 4)
        path = index.path
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import os, sqlite3, sys; "
                "c=sqlite3.connect(sys.argv[1],isolation_level=None); "
                "c.execute('PRAGMA wal_autocheckpoint=0'); "
                "c.execute('PRAGMA user_version=999'); os._exit(73)"
            ),
            str(path),
        ],
        check=False,
        timeout=5,
    )
    assert child.returncode == 73
    before = files(path.parent)
    assert before[database.DATABASE_NAME + "-wal"][2]
    with pytest.raises(ReadIndexError) as held:
        open_index(tmp_path)
    assert held.value.problems[0].code == "HFAPI023"
    after = files(path.parent)
    assert set(before) == set(after)
    # SQLite can update transient SHM read marks, never checkpoint the durable WAL.
    assert {k: v for k, v in before.items() if not k.endswith("-shm")} == {
        k: v for k, v in after.items() if not k.endswith("-shm")
    }


def test_migration_sql_is_cancelled_within_separate_startup_budget(tmp_path, monkeypatch):
    with open_index(tmp_path) as index:
        identity = index.runtime["controller_id"]
        set_generation(index, 3)
    prior = database.MIGRATIONS
    migration = Migration(
        (
            "CREATE TABLE costly(value INTEGER NOT NULL) STRICT",
            (
                "INSERT INTO costly WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL "
                "SELECT i+1 FROM n WHERE i<100000000) SELECT i FROM n"
            ),
        )
    )
    monkeypatch.setattr(database, "MIGRATIONS", (*prior, migration))
    with pytest.raises(ReadIndexError) as held:
        open_index(tmp_path, startup_timeout_ms=25)
    assert held.value.problems[0].code == "HFAPI005"
    monkeypatch.setattr(database, "MIGRATIONS", prior)
    with open_index(tmp_path) as index:
        assert index.runtime["controller_id"] == identity
        assert generation(index) == 3
        with index.snapshot() as snapshot:
            assert not snapshot.query("SELECT 1 FROM sqlite_schema WHERE name='costly'")


@pytest.mark.parametrize("kind", ["unique", "trigger"])
def test_native_integrity_rejection_marks_only_a_proven_rolled_back_unit(
    tmp_path, monkeypatch, kind
):
    if kind == "trigger":
        monkeypatch.setattr(
            database,
            "MIGRATIONS",
            (
                *database.MIGRATIONS,
                Migration(
                    (
                        (
                            "CREATE TRIGGER reject_reserved_generation BEFORE UPDATE "
                            "OF projection_generation ON controller "
                            "WHEN NEW.projection_generation=42 BEGIN "
                            "SELECT RAISE(ABORT,'owned reserved generation'); END"
                        ),
                    )
                ),
            ),
        )
    reject = (
        "INSERT INTO controller SELECT * FROM controller"
        if kind == "unique"
        else "UPDATE controller SET projection_generation=42"
    )
    with open_index(tmp_path) as index:
        with pytest.raises(ReadIndexConstraintError) as caught:
            index.submit(
                (
                    Statement("UPDATE controller SET projection_generation=5"),
                    Statement(reject),
                )
            ).result(timeout=5)
        assert caught.value.problems[0].code == "HFAPI023"
        assert isinstance(caught.value, ReadIndexError)
        assert generation(index) == 0
        set_generation(index, 7)
        assert generation(index) == 7
    with open_index(tmp_path) as reopened:
        assert generation(reopened) == 7


@pytest.mark.parametrize("failure_kind", ["sqlite", "foreign-marker"])
def test_post_commit_guard_integrity_error_never_claims_constraint_rollback(tmp_path, failure_kind):
    @contextmanager
    def uncertain_exit():
        yield
        message = "owned post-COMMIT guard failure"
        if failure_kind == "sqlite":
            raise sqlite3.IntegrityError(message)
        raise ReadIndexConstraintError.single(message, code="HFAPI023")

    with open_index(tmp_path) as index:
        with pytest.raises(ReadIndexError) as caught:
            index.submit(
                (Statement("UPDATE controller SET projection_generation=8"),),
                guard=uncertain_exit,
            ).result(timeout=5)
        assert not isinstance(caught.value, ReadIndexConstraintError)
        assert caught.value.problems[0].code == "HFAPI023"
        assert generation(index) == 8
    with open_index(tmp_path) as reopened:
        assert generation(reopened) == 8
        set_generation(reopened, 9)
        assert generation(reopened) == 9


def test_failed_integrity_rollback_never_grants_known_constraint_classification(
    tmp_path, monkeypatch
):
    with open_index(tmp_path) as index:
        original = database._WriterControl.transaction

        def fail_rollback(control, operation):
            if operation == "ROLLBACK":
                message = "owned rollback control failure"
                raise sqlite3.OperationalError(message)
            return original(control, operation)

        monkeypatch.setattr(database._WriterControl, "transaction", fail_rollback)
        with pytest.raises(ReadIndexError) as caught:
            index.submit(
                (
                    Statement("UPDATE controller SET projection_generation=9"),
                    Statement("UPDATE controller SET projection_generation=-1"),
                )
            ).result(timeout=5)
        assert not isinstance(caught.value, ReadIndexConstraintError)
        assert caught.value.problems[0].code == "HFAPI023"
    monkeypatch.setattr(database._WriterControl, "transaction", original)
    with open_index(tmp_path) as reopened:
        assert generation(reopened) == 0


def test_preunit_control_transaction_is_never_marked_as_a_unit_constraint(tmp_path, monkeypatch):
    with open_index(tmp_path) as index:
        original = database.ReadIndex._checkpoint

        def fail_before_unit(_index, control):
            control.transaction("BEGIN")
            control.connection.execute("UPDATE controller SET projection_generation=9")
            message = "owned pre-unit control failure"
            raise sqlite3.IntegrityError(message)

        monkeypatch.setattr(database.ReadIndex, "_checkpoint", fail_before_unit)
        with pytest.raises(ReadIndexError) as caught:
            set_generation(index, 3)
        assert not isinstance(caught.value, ReadIndexConstraintError)
        assert caught.value.problems[0].code == "HFAPI023"
        assert generation(index) == 0
        monkeypatch.setattr(database.ReadIndex, "_checkpoint", original)
        set_generation(index, 7)
        assert generation(index) == 7
