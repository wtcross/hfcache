"""INV-026/ADR-176: native provider graph proofs precede runtime and recovery use."""

import os
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

import hfcache.authority_runtime as runtime_module
import hfcache.database_admin as admin_module
import hfcache.database_backup as backup_module
import hfcache.read_database as database
from hfcache.authority_runtime import AuthorityRuntime
from hfcache.database_backup import DatabaseBackups, _owned_proofs, verify_backup
from hfcache.database_restore import _operational_budget
from hfcache.errors import OperationError
from hfcache.job_state import JobLimits, JobState, job_usage_sql
from hfcache.read_database import ReadIndexError, Statement
from hfcache.storage_models import RegisterStorageTarget
from hfcache.storage_provider_schema import (
    MAX_PROVIDER_OPERATIONS,
    PROVIDER_LEGACY_REVIEW_BYTES,
    PROVIDER_QUALIFIED_USAGE_SQL,
    PROVIDER_ROW_OVERHEAD,
    PROVIDER_USAGE_SQL,
)
from hfcache.storage_provider_state import StorageProviderState
from hfcache.storage_state import TargetState
from tests.fixtures.storage_examples import NOW, OTHER_ARCHIVE, policy
from tests.unit.test_job_state import _admit, _basic, _open
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_provider_state import submission

if TYPE_CHECKING:
    from hfcache.api.auth import CredentialRegistry
    from hfcache.api.lifecycle import HeldInstanceLock
    from hfcache.authority_fencing import TransitionGuard
    from hfcache.authority_guard import AuthorityBarrier
    from hfcache.authority_selection import AuthorityMarker
    from hfcache.database_admin import _Settings
    from hfcache.server_config import InstalledPolicy, ServerConfig


def rows(index, sql, parameters=()):
    with index.snapshot() as view:
        return view.query(sql, parameters)


@contextmanager
def historical_prefix(monkeypatch, version):
    """Retain the exact accepted prefix only while creating old native fixtures."""
    chain = database.MIGRATIONS[:version]
    assert len(database.MIGRATIONS) >= 19
    with monkeypatch.context() as predecessor:
        predecessor.setattr(database, "MIGRATIONS", chain)
        predecessor.setattr(backup_module, "MIGRATIONS", chain)
        predecessor.setattr(runtime_module, "MIGRATIONS", chain)
        yield chain


@pytest.fixture(params=[15, 16, 17, 18, 19])
def schema(request):
    return request.param


@pytest.fixture
def provider_store(tmp_path, monkeypatch, schema):
    assert len(database.MIGRATIONS) >= 19
    with historical_prefix(monkeypatch, schema), _open(tmp_path) as (index, library, _jobs):
        targets = TargetState(index, library.bootstrap, policy())
        target = targets.create(
            RegisterStorageTarget(
                name="Second", binding_id="second", expected_archive_id=OTHER_ARCHIVE
            ),
            ADMIN,
        )
        state = StorageProviderState(targets)
        operation = state.admit(target.target_id, submission(target), ADMIN, "recovery-intent")
        yield index, library, target, state, operation
        assert not library.bootstrap.storage.archive_root.exists()


def corrupt_qualified_graph(index, corruption):
    # Deliberately damaged owned SQLite fixtures model offline/corrupt native images.
    table = (
        "storage_provider_admission_seals"
        if corruption == "missing-seal"
        else "storage_provider_requests"
    )
    triggers = rows(
        index, "SELECT name FROM sqlite_schema WHERE type='trigger' AND tbl_name=?", (table,)
    )
    units = [Statement('DROP TRIGGER "' + name.replace('"', '""') + '"') for (name,) in triggers]
    if corruption == "missing-seal":
        units.append(Statement("DELETE FROM storage_provider_admission_seals"))
    else:
        units.append(
            Statement("UPDATE storage_provider_requests SET request_digest=?", ("f" * 64,))
        )
    index.submit(tuple(units)).result()


def open_runtime(index, library, monkeypatch):
    settings = SimpleNamespace(
        worker_secret=None,
        qualification_file=None,
        writer_uid=os.geteuid(),
        verifier_uid=os.geteuid(),
    )
    server = SimpleNamespace(read_index=index.config, authority=SimpleNamespace(jobs=settings))
    marker = SimpleNamespace(
        selection=SimpleNamespace(schema_version=index.runtime["schema_version"])
    )
    barrier = SimpleNamespace(validate=lambda: None)
    installed = SimpleNamespace(snapshot=lambda: SimpleNamespace(config=library.bootstrap))
    runtime = AuthorityRuntime(
        cast("ServerConfig", server),
        cast("InstalledPolicy", installed),
        (cast("AuthorityBarrier", barrier), cast("AuthorityMarker", marker)),
        basic=None,
        credentials=cast("CredentialRegistry", None),
        startup_lock=cast("HeldInstanceLock", barrier),
    )
    monkeypatch.setattr(runtime_module, "ReadIndex", lambda *_args, **_kwargs: index)
    monkeypatch.setattr(runtime_module, "validate_bootstrap_paths", lambda *_args: None)
    monkeypatch.setattr(
        runtime_module, "source_path", lambda *_args: index.root.parent / "unread-worker-key"
    )
    runtime.open()


@pytest.mark.parametrize("corruption", ["missing-seal", "wrong-digest"])
@pytest.mark.parametrize("entry", ["backup", "runtime", "maintenance"])
def test_schema15_malformed_qualified_graph_refuses_before_use(
    provider_store, tmp_path, monkeypatch, corruption, entry
):
    index, library, _target, _state, _operation = provider_store
    corrupt_qualified_graph(index, corruption)
    if entry == "backup":
        image = tmp_path / "images" / "damaged.sqlite"
        index.backup(image)

        def invoke():
            _owned_proofs(image, library.bootstrap, time.monotonic() + 30)
    elif entry == "runtime":
        # Any accidental advance past the proof fails at the first loaded service.
        monkeypatch.setattr(runtime_module, "LibraryState", lambda *_args: pytest.fail("started"))

        def invoke():
            open_runtime(index, library, monkeypatch)
    else:
        settings = SimpleNamespace(
            role=lambda **_kwargs: None,
            server=SimpleNamespace(read_index=index.config),
            bootstrap=library.bootstrap,
            checkpoint=None,
        )
        monkeypatch.setattr(admin_module, "ReadIndex", lambda *_args, **_kwargs: index)

        def invoke():
            admin_module._open_index(
                cast("_Settings", settings), live=cast("TransitionGuard", None)
            )

    with pytest.raises(OperationError) as caught:
        invoke()
    assert caught.value.problems[0].code == "HFAPI023"
    if entry != "backup":
        # Proof failure relinquishes the returned native SQL owner, never a listener.
        with pytest.raises(ReadIndexError), index.snapshot():
            pytest.fail("closed SQL owner was usable")


def test_schema15_backup_roundtrip_preserves_qualified_request(provider_store, tmp_path):
    index, library, _target, state, operation = provider_store
    original = state.request(operation.operation_id)
    bundle = tmp_path / "provider-backup"
    manifest = DatabaseBackups(
        index, bootstrap_digest=library.bootstrap_digest, bootstrap=library.bootstrap
    ).create(bundle)
    verified = verify_backup(bundle, bootstrap=library.bootstrap)
    assert verified.manifest == manifest
    assert verify_backup(bundle).manifest == manifest
    assert manifest.identity.schema_version == index.runtime["schema_version"]
    assert {table.name for table in manifest.tables}.issuperset(
        {"storage_provider_requests", "storage_provider_claims", "storage_provider_results"}
    )
    with closing(sqlite3.connect(bundle / "database.sqlite")) as connection:
        assert connection.execute(
            "SELECT request_digest FROM storage_provider_requests WHERE operation_id=?",
            (operation.operation_id,),
        ).fetchone() == (original.digest,)


def test_schema14_backup_and_restore_budget_need_no_provider_tables(tmp_path, monkeypatch):
    with historical_prefix(monkeypatch, 14), _open(tmp_path) as (index, library, jobs):
        accepted = _admit(jobs)
        assert index.runtime["schema_version"] == 14
        assert not rows(index, "SELECT 1 FROM sqlite_schema WHERE name='storage_provider_requests'")
        bundle = tmp_path / "historical14"
        DatabaseBackups(
            index, bootstrap_digest=library.bootstrap_digest, bootstrap=library.bootstrap
        ).create(bundle)
        assert (
            verify_backup(bundle, bootstrap=library.bootstrap).manifest.identity.schema_version
            == 14
        )
        with closing(sqlite3.connect(bundle / "database.sqlite")) as connection:
            expected = connection.execute(
                "SELECT " + job_usage_sql(storage_owned=True, provider_owned=False)
            ).fetchone()[0]
            _operational_budget(connection, expected)
            with pytest.raises(type(backup_module.unavailable())):
                _operational_budget(connection, expected - 1)
            assert connection.execute("SELECT job_id FROM jobs").fetchone() == (
                accepted.job.job_id,
            )
        assert not library.bootstrap.storage.archive_root.exists()


def test_schema15_restore_budget_includes_qualified_future_reservation(provider_store, tmp_path):
    index, library, _target, _state, _operation = provider_store
    base = job_usage_sql(storage_owned=True, provider_owned=False)
    ((base_bytes, provider_bytes),) = rows(
        index, "SELECT " + base + "," + PROVIDER_QUALIFIED_USAGE_SQL
    )
    assert provider_bytes > 0
    total = base_bytes + provider_bytes
    image = tmp_path / "images" / "qualified.sqlite"
    index.backup(image)
    with closing(sqlite3.connect(image)) as connection:
        _operational_budget(connection, total)
        with pytest.raises(type(backup_module.unavailable())):
            _operational_budget(connection, total - 1)
    _owned_proofs(image, library.bootstrap, time.monotonic() + 30)


def test_schema15_bootstrapless_backup_create_rejects_qualified_graph(provider_store, tmp_path):
    index, library, _target, _state, _operation = provider_store
    corrupt_qualified_graph(index, "wrong-digest")
    with pytest.raises(OperationError) as caught:
        DatabaseBackups(index, bootstrap_digest=library.bootstrap_digest).create(
            tmp_path / "native-only-damaged"
        )
    assert caught.value.problems[0].code == "HFAPI023"


def test_schema15_bootstrapless_backup_verify_rejects_qualified_graph(provider_store, tmp_path):
    index, library, _target, _state, _operation = provider_store
    bundle = tmp_path / "native-only-verify"
    original = DatabaseBackups(index, bootstrap_digest=library.bootstrap_digest).create(bundle)
    image = bundle / "database.sqlite"
    with closing(sqlite3.connect(image)) as connection:
        triggers = connection.execute(
            "SELECT name,sql FROM sqlite_schema WHERE type='trigger' "
            "AND tbl_name='storage_provider_requests'"
        ).fetchall()
        for name, _sql in triggers:
            connection.execute('DROP TRIGGER "' + name.replace('"', '""') + '"')
        connection.execute("UPDATE storage_provider_requests SET request_digest=?", ("f" * 64,))
        for _name, sql in triggers:
            connection.execute(sql)
        connection.commit()
    # Recompute every native hash/metadata fact to isolate the missing SQL proof.
    metadata = backup_module._metadata(
        image, library.bootstrap_digest, deadline=time.monotonic() + 30
    )
    resealed = original.model_copy(
        update={
            "schema_digest": metadata.schema_digest,
            "logical_digest": metadata.logical_digest,
            "tables": metadata.tables,
            "image_sha256": backup_module._image_hash(image),
            "image_size_bytes": image.stat().st_size,
        }
    )
    (bundle / "manifest.json").write_text(resealed.model_dump_json())
    with pytest.raises(OperationError) as caught:
        verify_backup(bundle)
    assert caught.value.problems[0].code == "HFAPI023"


def test_legal_schema14_job_graph_above_default_admission_cap_survives_provider_upgrade(
    tmp_path, monkeypatch
):
    with historical_prefix(monkeypatch, 14), _open(tmp_path) as (index, library, _jobs):
        larger = replace(JobLimits(), max_pending=128, max_bytes=512 * 1024 * 1024)
        jobs = JobState(library, limits=larger)
        for number in range(65):
            _admit(jobs, "historical-" + str(number), principal=_basic("owner-" + str(number)))
        before = rows(index, "SELECT * FROM jobs ORDER BY job_number")
        usage = job_usage_sql(storage_owned=True, provider_owned=False)
        assert rows(index, "SELECT " + usage)[0][0] > JobLimits().max_bytes
        bundle = tmp_path / "larger-finite-history"
        manifest = DatabaseBackups(
            index, bootstrap_digest=library.bootstrap_digest, bootstrap=library.bootstrap
        ).create(bundle)
        assert verify_backup(bundle, bootstrap=library.bootstrap).manifest == manifest
        config, bootstrap_digest = library.bootstrap, library.bootstrap_digest
    # Apply registered15 only to the closed owned backup fixture, retaining the
    # genuine predecessor job rows, reservations, scope and migration lineage.
    image = bundle / "database.sqlite"
    migration = database.MIGRATIONS[14]
    with closing(sqlite3.connect(image, isolation_level=None)) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("BEGIN")
        for sql in migration.statements:
            connection.execute(sql)
        connection.execute("INSERT INTO read_index_schema VALUES(15,?)", (migration.checksum,))
        connection.execute("PRAGMA user_version=15")
        connection.execute("COMMIT")
        assert tuple(connection.execute("SELECT * FROM jobs ORDER BY job_number")) == before
    _owned_proofs(image, config, time.monotonic() + 30)
    metadata = backup_module._metadata(image, bootstrap_digest, deadline=time.monotonic() + 30)
    assert metadata.identity.schema_version == 15
    assert next(table.row_count for table in metadata.tables if table.name == "jobs") == 65
    with closing(sqlite3.connect(image)) as connection:
        assert tuple(connection.execute("SELECT * FROM jobs ORDER BY job_number")) == before
        # Restore retains its pre-existing configurable capacity refusal.
        with pytest.raises(type(backup_module.unavailable())):
            _operational_budget(connection, JobLimits().max_bytes)
        _operational_budget(connection, larger.max_bytes)
    assert not config.storage.archive_root.exists()


def test_oversized_legal_legacy_history_remains_backupable_and_structurally_restorable(
    tmp_path, monkeypatch
):
    # Legacy placeholders had no count/byte ceiling. Exceed the default shared
    # operational cap using small native rows, not a giant body or archive payload.
    with historical_prefix(monkeypatch, 14), _open(tmp_path) as (index, library, _jobs):
        image = tmp_path / "images" / "legacy.sqlite"
        index.backup(image)
        config, bootstrap_digest = library.bootstrap, library.bootstrap_digest
    count = JobLimits().max_bytes // (PROVIDER_ROW_OVERHEAD + PROVIDER_LEGACY_REVIEW_BYTES) + 1
    assert count > MAX_PROVIDER_OPERATIONS
    migration = database.MIGRATIONS[14]
    with closing(sqlite3.connect(image, isolation_level=None)) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("BEGIN")
        connection.executemany(
            "INSERT INTO storage_provider_operations VALUES(?,'default',1,'validate','queued',?,?)",
            ((f"{number:032x}", NOW, NOW) for number in range(count)),
        )
        connection.execute("COMMIT")
        connection.execute("BEGIN")
        for sql in migration.statements:
            connection.execute(sql)
        connection.execute("INSERT INTO read_index_schema VALUES(15,?)", (migration.checksum,))
        connection.execute("PRAGMA user_version=15")
        connection.execute("COMMIT")
        assert (
            connection.execute("SELECT " + PROVIDER_USAGE_SQL).fetchone()[0] > JobLimits().max_bytes
        )
        assert connection.execute("SELECT " + PROVIDER_QUALIFIED_USAGE_SQL).fetchone() == (0,)
        before = connection.execute("SELECT COUNT(*) FROM storage_provider_operations").fetchone()
        _operational_budget(connection, JobLimits().max_bytes)
    _owned_proofs(image, config, time.monotonic() + 30)
    # The native metadata proof retains every row and valid migration lineage.
    metadata = backup_module._metadata(image, bootstrap_digest, deadline=time.monotonic() + 30)
    assert (
        next(t.row_count for t in metadata.tables if t.name == "storage_provider_operations")
        == count
    )
    with closing(sqlite3.connect(image)) as connection:
        assert (
            connection.execute("SELECT COUNT(*) FROM storage_provider_operations").fetchone()
            == before
        )
        assert (
            connection.execute("SELECT COUNT(*) FROM storage_provider_legacy_operations").fetchone()
            == before
        )
        assert connection.execute("SELECT COUNT(*) FROM storage_provider_requests").fetchone() == (
            0,
        )
    assert not config.storage.archive_root.exists()
