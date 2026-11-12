"""INV-025: actual SQLite online images and noncreating selected-state opens."""

import hashlib
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

import hfcache.read_database as database
from hfcache.authority_fencing import AuthorityMaintenanceGuard, unavailable
from hfcache.database_backup import (
    DatabaseBackups,
    verify_backup,
    verify_live_replica,
    verify_unselected_replica,
)
from hfcache.errors import OperationError
from hfcache.read_database import ReadIndex, ReadIndexError
from hfcache.server_config import ReadIndexConfig
from tests.fixtures import examples
from tests.fixtures.authority_import_process import bootstrap, guard, settings
from tests.unit import test_database_restore_schema as restore_schema
from tests.unit.test_database_authority_fencing import interlocks, qualification
from tests.unit.test_job_state import _admit, _open

actual_migrations = restore_schema.actual_migrations
selected = restore_schema.selected


@pytest.mark.parametrize("missing", ["directory", "main", "lock"])
def test_selected_missing_state_never_creates_a_replacement(tmp_path, missing):
    settings = ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(tmp_path / "database")}
    )
    assert settings.directory is not None
    if missing != "directory":
        with _open(tmp_path) as (_index, library, _jobs):
            archive_id, archive_root = (
                library.bootstrap.storage.archive_id,
                library.bootstrap.storage.archive_root,
            )
        (settings.directory / ("read-index.sqlite" if missing == "main" else ".owner.lock")).rename(
            tmp_path / ("preserved-" + missing)
        )
    else:
        archive_id, archive_root = examples.ARCHIVE_ID, tmp_path / "unavailable-archive"
    before = {
        str(p.relative_to(tmp_path)): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()
    }
    with pytest.raises(ReadIndexError):
        ReadIndex(settings, archive_root=archive_root, archive_id=archive_id, require_existing=True)
    assert {
        str(p.relative_to(tmp_path)): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()
    } == before
    assert not archive_root.exists()


def test_native_backup_pins_owned_jobs_while_source_writer_continues(tmp_path):
    copying, release = threading.Event(), threading.Event()
    with _open(tmp_path) as (index, _library, jobs):
        old = _admit(jobs, "before-snapshot")
        image = tmp_path / "backup" / "database.sqlite"

        def checkpoint(phase):
            if phase == "backup_started":
                copying.set()
                assert release.wait(5)

        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(index.backup, image, checkpoint=checkpoint)
            try:
                assert copying.wait(5)
                newer = _admit(jobs, "after-snapshot")
                assert (
                    newer.job.job_id == old.job.job_id
                )  # Coalescing adds a distinct durable binding.
                assert index.metrics()["active_readers"] == 1
            finally:
                release.set()
            result = pending.result(timeout=10)
        assert result.sha256 == hashlib.sha256(image.read_bytes()).hexdigest()
        assert result.size_bytes == image.stat().st_size
        assert image.stat().st_mode & 0o777 == 0o600
        with closing(sqlite3.connect(image)) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
            assert connection.execute("SELECT COUNT(*) FROM job_bindings").fetchone() == (1,)
        with index.snapshot() as view:
            assert view.query("SELECT COUNT(*) FROM job_bindings") == ((2,),)
        assert index.metrics()["active_readers"] == 0
        with pytest.raises(ReadIndexError):
            index.backup(image)
        _admit(jobs, "source-survives-refused-backup")


def test_failed_backup_preserves_partial_image_and_source_owner(tmp_path):
    with _open(tmp_path) as (index, _library, jobs):
        accepted = _admit(jobs)
        destination = tmp_path / "backup" / "partial.sqlite"

        def checkpoint(phase):
            if phase == "backup_progress":
                raise InterruptedError

        with pytest.raises(ReadIndexError):
            index.backup(destination, checkpoint=checkpoint)
        assert destination.exists()
        assert index.metrics()["active_readers"] == 0
        assert jobs.get(accepted.job.job_id).job.state.value == "queued"
        assert _admit(jobs).job.job_id == accepted.job.job_id
        assert _admit(jobs, "writer-after-interruption").job.job_id == accepted.job.job_id


def test_complete_manifest_covers_real_owned_graph_and_preselection_identity(tmp_path):
    with _open(tmp_path) as (index, library, jobs):
        accepted = _admit(jobs)
        bundle = tmp_path / "sealed-backup"
        manifest = DatabaseBackups(
            index, bootstrap_digest=library.bootstrap_digest, bootstrap=library.bootstrap
        ).create(bundle)
        assert manifest.selection is None
        assert manifest.generation is None
        assert manifest.maintenance_digest is None
        assert manifest.identity.lock_inode == str((index.root / ".owner.lock").stat().st_ino)
        assert {table.name for table in manifest.tables}.issuperset(
            {
                "job_admission_seals",
                "job_worker_messages",
                "library_versions",
                "job_schedule_versions",
            }
        )
        assert next(table.row_count for table in manifest.tables if table.name == "jobs") == 1
        verified = verify_backup(bundle, bootstrap=library.bootstrap)
        assert verified.manifest == manifest
        assert jobs.get(accepted.job.job_id).job.state.value == "queued"


def test_backup_manifest_native_future_schema_and_image_tamper_refuse(tmp_path):
    with _open(tmp_path) as (index, library, _jobs):
        bundle = tmp_path / "backup"
        DatabaseBackups(index, bootstrap_digest=library.bootstrap_digest).create(bundle)
        raw = json.loads((bundle / "manifest.json").read_bytes())
        image = bundle / "database.sqlite"
        with closing(sqlite3.connect(image)) as connection:
            connection.execute("PRAGMA user_version=999")
        # Even a matching recomputed file hash does not admit an unknown native schema.
        raw["image_sha256"] = hashlib.sha256(image.read_bytes()).hexdigest()
        (bundle / "manifest.json").write_text(json.dumps(raw))
        with pytest.raises(type(unavailable())):
            verify_backup(bundle, bootstrap=library.bootstrap)
        assert image.exists()


def test_missing_manifest_cannot_turn_completed_image_into_accepted_backup(tmp_path):
    with _open(tmp_path) as (index, library, _jobs):
        bundle = tmp_path / "incomplete"

        def fail(phase):
            if phase == "backup_before_manifest":
                raise InterruptedError

        with pytest.raises(type(unavailable())):
            DatabaseBackups(index, bootstrap_digest=library.bootstrap_digest).create(
                bundle, checkpoint=fail
            )
        assert (bundle / "database.sqlite").is_file()
        assert not (bundle / "manifest.json").exists()
        with pytest.raises(type(unavailable())):
            verify_backup(bundle)


def test_root_initial_absent_proof_has_no_fake_controller_and_creates_no_database(tmp_path):
    config = restore_schema.bootstrap(tmp_path)
    factory = AuthorityMaintenanceGuard(interlocks(tmp_path), (), qualify=qualification)
    with factory.hold("freeze_bootstrap", "e" * 64) as live:
        proof = verify_unselected_replica(
            tmp_path / "database",
            bootstrap=config,
            guard=live,
            workspace=tmp_path / "unused-replica",
        )
        assert proof.state == "absent"
        assert proof.identity is None
    assert not (tmp_path / "database").exists()
    assert not (tmp_path / "unused-replica").exists()


def test_root_unselected_replica_preserves_wal_and_owner_without_migrating_source(tmp_path):
    config = restore_schema.bootstrap(tmp_path)
    with ReadIndex(
        restore_schema.settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
    ) as index:
        controller_id = index.runtime["controller_id"]
    before = {p.name: (p.stat().st_ino, p.read_bytes()) for p in index.root.iterdir()}
    with restore_schema.guard(tmp_path).hold("freeze_bootstrap", "e" * 64) as live:
        proof = verify_unselected_replica(
            index.root, bootstrap=config, guard=live, workspace=tmp_path / "root-replica"
        )
    assert proof.state == "existing_unselected"
    assert proof.identity is not None
    assert proof.identity.controller_id == controller_id
    assert {p.name: (p.stat().st_ino, p.read_bytes()) for p in index.root.iterdir()} == before


def test_root_selected_replica_matches_actual_proposal_only_after_native_owner_closes(
    selected, tmp_path
):
    index, service, identity, controller = selected
    controller.close()
    proposal_bundle = tmp_path / "selected-proposal"
    DatabaseBackups(
        index,
        bootstrap_digest=service.library.bootstrap_digest,
        selection=identity,
        bootstrap=service.library.bootstrap,
    ).create(proposal_bundle)
    proposal = verify_backup(
        proposal_bundle, expected=identity, bootstrap=service.library.bootstrap
    )
    with service.guard.hold("publish", "e" * 64) as live:
        with pytest.raises(type(unavailable())):
            verify_live_replica(
                index.root,
                proposal,
                bootstrap=service.library.bootstrap,
                guard=live,
                workspace=tmp_path / "must-not-open",
            )
        assert not (tmp_path / "must-not-open").exists()
    index.close()
    before = {p.name: (p.stat().st_ino, p.read_bytes()) for p in index.root.iterdir()}
    with service.guard.hold("publish", "e" * 64) as live:
        proof = verify_live_replica(
            index.root,
            proposal,
            bootstrap=service.library.bootstrap,
            guard=live,
            workspace=tmp_path / "verified-replica",
        )
        assert proof.proposal_digest == proposal.manifest_digest
        assert proof.logical_digest == proposal.manifest.logical_digest
        with pytest.raises(type(unavailable())):
            verify_unselected_replica(
                index.root,
                bootstrap=service.library.bootstrap,
                guard=live,
                workspace=tmp_path / "must-not-reset-selected",
            )
    assert {p.name: (p.stat().st_ino, p.read_bytes()) for p in index.root.iterdir()} == before


def test_selected_backup_binds_actual_immutable_import_verification(selected, tmp_path):
    index, service, identity, _controller = selected
    forged = identity.model_copy(update={"verification_digest": "0" * 64})
    with pytest.raises(OperationError, match="HFAPI023"):
        DatabaseBackups(
            index,
            bootstrap_digest=identity.bootstrap_digest,
            selection=forged,
            bootstrap=service.library.bootstrap,
        ).create(tmp_path / "forged-selected")
    assert (tmp_path / "forged-selected" / "database.sqlite").is_file()
    assert not (tmp_path / "forged-selected" / "manifest.json").exists()


def test_selected_exact_schema_refuses_supported_older_image_before_migration(
    tmp_path, monkeypatch
):

    config = bootstrap(tmp_path)
    accepted = database.MIGRATIONS
    with monkeypatch.context() as scope:
        scope.setattr(database, "MIGRATIONS", accepted[:11])
        with ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
        ):
            pass
    directory = settings(tmp_path).directory
    assert directory is not None
    before = {p.name: (p.stat().st_ino, p.read_bytes()) for p in directory.iterdir()}
    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
            expected_schema_version=12,
        )
    after = {p.name: (p.stat().st_ino, p.read_bytes()) for p in directory.iterdir()}
    assert {name: value[0] for name, value in after.items()} == {
        name: value[0] for name, value in before.items()
    }
    # SQLite may update transient WAL read marks in the existing SHM file.
    assert {name: value for name, value in after.items() if not name.endswith("-shm")} == {
        name: value for name, value in before.items() if not name.endswith("-shm")
    }


def test_root_initial_proof_accepts_real_stage1_prefix_without_migration(tmp_path, monkeypatch):

    config = bootstrap(tmp_path)
    with monkeypatch.context() as scope:
        scope.setattr(database, "MIGRATIONS", database.MIGRATIONS[:4])
        with ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
        ):
            pass
    directory = settings(tmp_path).directory
    assert directory is not None
    before = {p.name: (p.stat().st_ino, p.read_bytes()) for p in directory.iterdir()}
    with guard(tmp_path).hold("freeze", "1" * 64) as live:
        result = verify_unselected_replica(
            directory, bootstrap=config, guard=live, workspace=tmp_path / "stage1-replica"
        )
    assert result.identity is not None
    assert result.identity.schema_version == 4
    assert {p.name: (p.stat().st_ino, p.read_bytes()) for p in directory.iterdir()} == before


def test_pre12_owned_state_requires_live_guard_and_pins_actual_device(tmp_path, monkeypatch):
    from hfcache.library_state import LibraryState  # noqa: PLC0415
    from tests.fixtures.authority_import_process import ADMIN  # noqa: PLC0415

    config = bootstrap(tmp_path)
    with monkeypatch.context() as scope:
        scope.setattr(database, "MIGRATIONS", database.MIGRATIONS[:10])
        with ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
        ) as index:
            LibraryState(index, config).initialize(ADMIN)
            first = index.root / ".owner.lock"
            expected = str(first.stat().st_dev), str(first.stat().st_ino)
    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
        )
    with (
        guard(tmp_path).hold("migrate", "1" * 64) as live,
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
            migration_guard=live,
        ) as index,
        index.snapshot() as view,
    ):
        assert view.query("SELECT owner_device,owner_inode FROM database_owner_lineage") == (
            expected,
        )
        assert view.query(
            "SELECT checksum FROM read_index_schema WHERE version<=10 ORDER BY version"
        ) == tuple((m.checksum,) for m in database.MIGRATIONS[:10])


@pytest.mark.parametrize("damage", ["missing", "device"])
def test_already12_missing_or_wrong_device_lineage_never_reinitializes(tmp_path, damage):
    config = bootstrap(tmp_path)
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
    ) as index:
        main, directory = index.path, index.root
    # Deliberately corrupt only this owned offline fixture. No production
    # bypass/repair option exists; reopening must retain these diagnostic bytes.
    with closing(sqlite3.connect(main)) as connection:
        if damage == "missing":
            connection.execute("DROP TRIGGER database_owner_lineage_delete")
            connection.execute("DELETE FROM database_owner_lineage")
        else:
            connection.execute("DROP TRIGGER database_owner_lineage_update")
            connection.execute(
                "UPDATE database_owner_lineage SET owner_device="
                "CAST(CAST(owner_device AS INTEGER)+1 AS TEXT)"
            )
        connection.commit()
    before = {
        p.name: (p.stat().st_ino, p.read_bytes())
        for p in directory.iterdir()
        if not p.name.endswith("-shm")
    }
    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
            expected_schema_version=12,
        )
    assert {
        p.name: (p.stat().st_ino, p.read_bytes())
        for p in directory.iterdir()
        if not p.name.endswith("-shm")
    } == before


def test_native_backup_capacity_refusal_preserves_partial_image_and_source(tmp_path, monkeypatch):
    with _open(tmp_path) as (index, _library, jobs):
        admitted = _admit(jobs)
        monkeypatch.setattr(database, "MAX_BACKUP_BYTES", 4096)
        image = tmp_path / "bounded-image" / "database.sqlite"
        with pytest.raises(ReadIndexError) as held:
            index.backup(image)
        assert held.value.problems[0].code == "HFAPI005"
        assert image.exists()
        original = image.stat().st_ino, image.read_bytes()
        with pytest.raises(ReadIndexError):
            index.backup(image)
        assert (image.stat().st_ino, image.read_bytes()) == original
        assert jobs.get(admitted.job.job_id).job.job_id == admitted.job.job_id


def test_logical_backup_capacity_refusal_never_seals_partial_manifest(tmp_path, monkeypatch):
    import hfcache.database_backup as backups  # noqa: PLC0415

    with _open(tmp_path) as (index, library, jobs):
        admitted = _admit(jobs)
        monkeypatch.setattr(backups, "MAX_BACKUP_ROWS", 1)
        bundle = tmp_path / "bounded-bundle"
        with pytest.raises(OperationError):
            DatabaseBackups(
                index, bootstrap_digest=library.bootstrap_digest, bootstrap=library.bootstrap
            ).create(bundle)
        assert (bundle / "database.sqlite").is_file()
        assert not (bundle / "manifest.json").exists()
        assert jobs.get(admitted.job.job_id).job.job_id == admitted.job.job_id


def test_interrupted_pre12_freeze_metadata_requires_fresh_guard(tmp_path, monkeypatch):
    from hfcache.authority_import import AuthorityImport  # noqa: PLC0415

    config = bootstrap(tmp_path)
    with monkeypatch.context() as scope:
        scope.setattr(database, "MIGRATIONS", database.MIGRATIONS[:11])
        with ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
        ) as index:
            AuthorityImport(index, config, guard(tmp_path)).freeze()
            with index.snapshot() as view:
                assert view.query("SELECT COUNT(*) FROM authority_state") == ((1,),)
                assert view.query("SELECT COUNT(*) FROM authority_runs") == ((0,),)
                assert view.query("SELECT COUNT(*) FROM configuration_owner") == ((0,),)
                assert view.query("SELECT COUNT(*) FROM jobs") == ((0,),)
    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
        )
    with (
        guard(tmp_path).hold("migrate", "1" * 64) as live,
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
            migration_guard=live,
        ) as index,
        index.snapshot() as view,
    ):
        assert view.query("SELECT phase,generation FROM authority_state") == (("frozen", None),)
        assert view.query("SELECT COUNT(*) FROM database_owner_lineage") == ((1,),)
