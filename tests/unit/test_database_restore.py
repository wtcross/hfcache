"""INV-025: actual same-lineage SQLite handoff and conservative artifact release."""

import hashlib
import os
import subprocess
import sys
from contextlib import contextmanager

import pytest

from hfcache.authority_fencing import canonical_digest, unavailable
from hfcache.authority_models import identity_digest as selection_identity_digest
from hfcache.database_backup import DatabaseBackups, verify_backup
from hfcache.database_restore import (
    DatabaseRestore,
    assert_complete_restored_authority,
    assert_complete_restored_authority_view,
    assert_no_restore_holds,
    assert_no_restore_holds_view,
    validate_restore_marker,
)
from hfcache.errors import OperationError
from hfcache.job_models import JobCommand
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.paths import ArchiveLayout
from hfcache.read_database import DATABASE_NAME, ReadIndex, ReadIndexError, Statement
from tests.fixtures.authority_import_process import guard, settings
from tests.fixtures.examples import sentinel
from tests.unit.test_database_restore_schema import actual_migrations, rows, selected
from tests.unit.test_job_controller import _claim, _worker
from tests.unit.test_job_state import REQUEST, WRITER

# Imported fixtures retain their real source/native implementation.
_FIXTURES = actual_migrations, selected


class SourceClosedBarrier:
    """Actual pinned owned marker plus live fence; source-only constructor capability."""

    def __init__(self, path, selection, live):
        self.path, self.selection, self.live = path, selection, live
        self.transition_id = "e" * 32
        if not path.exists():
            path.write_text(self.transition_id + "\n")
            path.chmod(0o600)
        self.inode = path.stat().st_ino
        self.raw = path.read_bytes()
        self.proofs = {}

    def validate(self, identity_digest: str) -> str:
        if (
            identity_digest != selection_identity_digest(self.selection)
            or self.path.stat().st_ino != self.inode
            or self.path.read_bytes() != self.raw
        ):
            raise unavailable()
        live_proof = self.live.validate()
        proof = canonical_digest([live_proof, self.raw.hex(), self.inode])
        self.proofs[proof] = live_proof
        return proof

    @contextmanager
    def commit_guard(self, proof_digest: str):
        if proof_digest not in self.proofs:
            raise unavailable()
        with self.live.commit_guard(self.proofs[proof_digest]):
            yield


def create_owned_target(config):
    """A new owned ordinary-file fixture, never archive init or an existing archive."""
    layout = ArchiveLayout(config.storage.archive_root)
    layout.root.mkdir(mode=0o755)
    for spec in layout.required_directories():
        spec.path.mkdir(mode=spec.mode, parents=True, exist_ok=True)
    layout.sentinel.write_text(
        sentinel().model_copy(update={"archive_id": config.storage.archive_id}).model_dump_json()
    )
    return layout


@contextmanager
def restored_case(  # noqa: PLR0913 - independent real failure dimensions
    selected, tmp_path, *, queued=True, gap=False, target=True, current=True
):
    """Reusable native restore fixture, including preserved keys and a truthful graph gap."""
    index, service, identity, controller = selected
    config = service.library.bootstrap
    if target:
        create_owned_target(config)
    admission = (
        JobState(service.library).admit(JobCommand.SYNC, REQUEST, WRITER, "preserved-original-key")
        if queued
        else None
    )
    service.freeze(identity)
    backups = DatabaseBackups(
        index, bootstrap_digest=identity.bootstrap_digest, selection=identity, bootstrap=config
    )
    backups.create(tmp_path / "restore-backup")
    original = verify_backup(tmp_path / "restore-backup", bootstrap=config)
    if gap:
        # Accepted permanent bindings remain authority even if work coalesces.
        service.select(identity)
        JobState(service.library).admit(JobCommand.SYNC, REQUEST, WRITER, "newer-permanent-key")
        service.freeze(identity)
    controller.close()
    with guard(tmp_path).hold("restore", selection_identity_digest(identity)) as live:
        fresh = None
        if current:
            backups.create(tmp_path / "restore-current", guard=live)
            fresh = verify_backup(tmp_path / "restore-current", bootstrap=config)
        owner = index.root / ".owner.lock"
        owner_identity = owner.stat().st_dev, owner.stat().st_ino
        index.close()
        barrier = SourceClosedBarrier(tmp_path / "closed-marker", identity, live)
        restore = DatabaseRestore(settings(tmp_path), config, identity, guard=live, barrier=barrier)
        receipt = restore.restore(original, current=fresh)
        assert (owner.stat().st_dev, owner.stat().st_ino) == owner_identity
        with ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
            expected_schema_version=12,
        ) as restored:
            yield restored, restore, receipt, identity, admission, live


def test_real_restore_holds_every_queued_job_and_releases_only_equal_authority(selected, tmp_path):
    with restored_case(selected, tmp_path) as (index, restore, receipt, identity, admission, _live):
        assert admission is not None
        original = rows(
            index, "SELECT old_execution_id,execution_id,claim_highwater FROM database_restores"
        )[0]
        assert original[0] != original[1] == receipt.execution_id
        assert rows(index, "SELECT job_id,original_state FROM database_restore_jobs") == (
            (admission.job.job_id, "queued"),
        )
        with pytest.raises(OperationError):
            assert_no_restore_holds(index)
        with index.snapshot() as view:
            with pytest.raises(OperationError):
                assert_no_restore_holds_view(view)
            assert_complete_restored_authority_view(view)
        validate_restore_marker(
            index,
            restore_id=receipt.restore_id,
            execution_id=receipt.execution_id,
            generation_id=identity.generation,
        )
        state = JobState(LibraryState(index, restore.bootstrap))
        assert state.lookup(WRITER, "preserved-original-key").job_id == admission.job.job_id
        result = restore.reconcile(index, receipt.restore_id)
        assert result.state == "reconciled"
        assert result.pending_jobs == 0
        assert_no_restore_holds(index)
        assert rows(index, "SELECT mode,claim_epoch FROM execution_control") == (
            ("paused", receipt.claim_highwater),
        )
        assert rows(index, "SELECT phase,admission_frozen FROM authority_state") == (
            ("selected", 0),
        )
        assert rows(index, "SELECT COUNT(*) FROM job_attempt_results") == ((0,),)
        assert (receipt.workspace / "original" / DATABASE_NAME).is_file()


@pytest.mark.parametrize("queued", [False, True])
def test_older_backup_never_releases_lost_authority_even_with_empty_backlog(
    selected, tmp_path, queued
):
    with restored_case(selected, tmp_path, queued=queued, gap=True) as (
        index,
        restore,
        receipt,
        _identity,
        _admission,
        _live,
    ):
        with pytest.raises(OperationError):
            assert_complete_restored_authority(index)
        status = restore.reconcile(index, receipt.restore_id)
        assert status.state == "held"
        assert not status.full_authority_preserved
        assert rows(index, "SELECT COUNT(*) FROM database_restore_completions") == ((0,),)
        with pytest.raises(OperationError):
            assert_no_restore_holds(index)


def test_missing_current_image_is_global_hold_even_with_no_jobs(selected, tmp_path):
    with restored_case(selected, tmp_path, queued=False, current=False) as (
        index,
        restore,
        receipt,
        _identity,
        _admission,
        _live,
    ):
        assert restore.reconcile(index, receipt.restore_id).state == "held"
        with pytest.raises(OperationError):
            assert_complete_restored_authority(index)


def test_missing_target_can_be_repaired_without_erasing_attention_history(selected, tmp_path):
    with restored_case(selected, tmp_path, target=False) as (
        index,
        restore,
        receipt,
        _identity,
        _admission,
        _live,
    ):
        status = restore.reconcile(index, receipt.restore_id)
        assert status.state == "held"
        assert status.attention_jobs == 1
        before = rows(
            index,
            "SELECT decision_number,disposition,evidence_json FROM database_restore_decisions",
        )
        create_owned_target(restore.bootstrap)
        status = restore.reconcile(index, receipt.restore_id)
        assert status.state == "reconciled"
        after = rows(
            index,
            "SELECT decision_number,disposition,evidence_json FROM database_restore_decisions "
            "ORDER BY decision_number",
        )
        assert after[0] == before[0]
        assert [row[:2] for row in after] == [(1, "attention"), (2, "queued_safe")]


@pytest.mark.parametrize(
    "checkpoint", ["restore_prepared", "restore_original_moved", "restore_image_installed"]
)
def test_actual_process_crash_reopens_exact_sealed_handoff_without_new_epoch(
    selected, tmp_path, checkpoint
):
    index, service, identity, controller = selected
    config = service.library.bootstrap
    create_owned_target(config)
    admission = JobState(service.library).admit(
        JobCommand.SYNC, REQUEST, WRITER, "preserved-original-key"
    )
    service.freeze(identity)
    DatabaseBackups(
        index, bootstrap_digest=identity.bootstrap_digest, selection=identity, bootstrap=config
    ).create(tmp_path / "restore-backup")
    controller.close()
    index.close()
    owner = tmp_path / "database" / ".owner.lock"
    owner_identity = owner.stat().st_dev, owner.stat().st_ino
    old_files = {
        p.name: (p.stat().st_ino, hashlib.sha256(p.read_bytes()).hexdigest())
        for p in index.root.iterdir()
        if p.name != ".owner.lock" and not p.name.endswith("-shm")
    }
    child = subprocess.run(
        [
            sys.executable,
            "-m",
            "tests.fixtures.database_restore_process",
            str(tmp_path),
            checkpoint,
        ],
        env={**os.environ, "PYTHONPATH": "src"},
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert child.returncode == 73, child.stderr.decode()
    # Exact wait completed before any original flock/socket/state is reused.
    assert (owner.stat().st_dev, owner.stat().st_ino) == owner_identity
    (workspace,) = tmp_path.glob("restore-????????????????????????????????")
    with guard(tmp_path).hold("restore", selection_identity_digest(identity)) as live:
        barrier = SourceClosedBarrier(tmp_path / "closed-marker", identity, live)
        restore = DatabaseRestore(settings(tmp_path), config, identity, guard=live, barrier=barrier)
        receipt = restore.finish(workspace)
        repeated = restore.finish(workspace)
        assert repeated == receipt
        assert {
            name: (
                (workspace / "original" / name).stat().st_ino,
                hashlib.sha256((workspace / "original" / name).read_bytes()).hexdigest(),
            )
            for name in old_files
        } == old_files
        with ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
            expected_schema_version=12,
        ) as restored:
            assert rows(restored, "SELECT COUNT(*) FROM database_restores") == ((1,),)
            assert rows(restored, "SELECT execution_id FROM execution_control") == (
                (receipt.execution_id,),
            )
            assert rows(restored, "SELECT job_id FROM database_restore_jobs") == (
                (admission.job.job_id,),
            )
            with pytest.raises(OperationError):
                assert_no_restore_holds(restored)
            assert restore.reconcile(restored, receipt.restore_id).state == "reconciled"


def test_unfinished_artifacts_preserve_bytes_and_hold(selected, tmp_path):
    with restored_case(selected, tmp_path) as (
        index,
        restore,
        receipt,
        _identity,
        _admission,
        _live,
    ):
        layout = ArchiveLayout(restore.bootstrap.storage.archive_root)
        preserved = layout.staging / "owned-incomplete-transfer"
        preserved.mkdir()
        payload = preserved / "partial.bin"
        payload.write_bytes(b"partial transfer that must not be deleted")
        before = payload.stat().st_ino, payload.read_bytes()
        assert restore.reconcile(index, receipt.restore_id).state == "held"
        assert (payload.stat().st_ino, payload.read_bytes()) == before
        assert rows(index, "SELECT evidence_json FROM database_restore_decisions")
        assert rows(index, "SELECT COUNT(*) FROM database_restore_completions") == ((0,),)


def test_restore_rejects_replacement_owner_lock_without_touching_source(selected, tmp_path):
    index, service, identity, controller = selected
    config = service.library.bootstrap
    service.freeze(identity)
    DatabaseBackups(
        index, bootstrap_digest=identity.bootstrap_digest, selection=identity, bootstrap=config
    ).create(tmp_path / "restore-backup")
    controller.close()
    index.close()
    owner = index.root / ".owner.lock"
    owner.rename(tmp_path / "original-owner.lock")
    owner.write_bytes(b"replacement")
    owner.chmod(0o600)
    before = {p.name: (p.stat().st_ino, p.read_bytes()) for p in index.root.iterdir()}
    with guard(tmp_path).hold("restore", selection_identity_digest(identity)) as live:
        barrier = SourceClosedBarrier(tmp_path / "closed-marker", identity, live)
        restore = DatabaseRestore(settings(tmp_path), config, identity, guard=live, barrier=barrier)
        with pytest.raises(OperationError):
            restore.restore(verify_backup(tmp_path / "restore-backup", bootstrap=config))
    assert {p.name: (p.stat().st_ino, p.read_bytes()) for p in index.root.iterdir()} == before
    assert not list(tmp_path.glob("restore-????????????????????????????????"))


def test_late_restore_capacity_rolls_back_candidate_and_never_moves_originals(selected, tmp_path):
    from hfcache.job_state import JobLimits  # noqa: PLC0415 - finite negative only

    index, service, identity, controller = selected
    config = service.library.bootstrap
    JobState(service.library).admit(JobCommand.SYNC, REQUEST, WRITER, "preserved-original-key")
    service.freeze(identity)
    DatabaseBackups(
        index, bootstrap_digest=identity.bootstrap_digest, selection=identity, bootstrap=config
    ).create(tmp_path / "restore-backup")
    controller.close()
    index.close()
    before = {p.name: (p.stat().st_ino, p.read_bytes()) for p in index.root.iterdir()}
    with guard(tmp_path).hold("restore", selection_identity_digest(identity)) as live:
        barrier = SourceClosedBarrier(tmp_path / "closed-marker", identity, live)
        restore = DatabaseRestore(
            settings(tmp_path),
            config,
            identity,
            guard=live,
            barrier=barrier,
            limits=JobLimits(max_bytes=1),
        )
        with pytest.raises(OperationError):
            restore.restore(verify_backup(tmp_path / "restore-backup", bootstrap=config))
    assert {p.name: (p.stat().st_ino, p.read_bytes()) for p in index.root.iterdir()} == before
    (workspace,) = tmp_path.glob("restore-????????????????????????????????")
    assert (workspace / "ready.sqlite").exists()
    assert not (workspace / "prepared.json").exists()
    assert not (workspace / "original").exists()


def test_actual_unsealed_process_interruption_stays_closed_and_preserves_partial(
    selected, tmp_path
):
    index, service, identity, controller = selected
    config = service.library.bootstrap
    service.freeze(identity)
    DatabaseBackups(
        index, bootstrap_digest=identity.bootstrap_digest, selection=identity, bootstrap=config
    ).create(tmp_path / "restore-backup")
    controller.close()
    index.close()
    before = {
        p.name: (p.stat().st_ino, p.read_bytes())
        for p in index.root.iterdir()
        if not p.name.endswith("-shm")
    }
    child = subprocess.run(
        [
            sys.executable,
            "-m",
            "tests.fixtures.database_restore_process",
            str(tmp_path),
            "restore_workspace_created",
        ],
        env={**os.environ, "PYTHONPATH": "src"},
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert child.returncode == 73, child.stderr.decode()
    (workspace,) = tmp_path.glob("restore-????????????????????????????????")
    assert list(workspace.iterdir()) == []
    with guard(tmp_path).hold("restore", selection_identity_digest(identity)) as live:
        barrier = SourceClosedBarrier(tmp_path / "closed-marker", identity, live)
        restore = DatabaseRestore(settings(tmp_path), config, identity, guard=live, barrier=barrier)
        with pytest.raises((OperationError, FileNotFoundError)):
            restore.finish(workspace)
    assert {
        p.name: (p.stat().st_ino, p.read_bytes())
        for p in index.root.iterdir()
        if not p.name.endswith("-shm")
    } == before
    assert workspace.is_dir()


def test_surviving_actual_worker_interlock_refuses_then_old_attempt_highwater_stays_held(
    selected, tmp_path
):
    index, service, identity, controller = selected
    config = service.library.bootstrap
    create_owned_target(config)
    admission = JobState(service.library).admit(
        JobCommand.SYNC, REQUEST, WRITER, "preserved-original-key"
    )
    controller.resume()
    with _worker(tmp_path / "startup.lock") as (child, peer):
        lease = _claim(controller, peer).lease
        assert lease.scope.job_id == admission.job.job_id
        assert child.poll() is None
        original_attempt = rows(
            index, "SELECT attempt_id,execution_id,epoch,claim_sealed FROM job_attempts"
        )[0]
        with (
            pytest.raises(OperationError),
            guard(tmp_path).hold("restore", selection_identity_digest(identity)),
        ):
            pytest.fail("surviving actual worker still owns the startup interlock")
        assert not list(tmp_path.glob("restore-????????????????????????????????"))
    assert child.returncode == 0
    service.freeze(identity)
    DatabaseBackups(
        index, bootstrap_digest=identity.bootstrap_digest, selection=identity, bootstrap=config
    ).create(tmp_path / "restore-backup")
    controller.close()
    with guard(tmp_path).hold("restore", selection_identity_digest(identity)) as live:
        backups = DatabaseBackups(
            index, bootstrap_digest=identity.bootstrap_digest, selection=identity, bootstrap=config
        )
        backups.create(tmp_path / "restore-current", guard=live)
        original = verify_backup(tmp_path / "restore-backup", bootstrap=config)
        current = verify_backup(tmp_path / "restore-current", bootstrap=config)
        index.close()
        barrier = SourceClosedBarrier(tmp_path / "closed-marker", identity, live)
        restore = DatabaseRestore(settings(tmp_path), config, identity, guard=live, barrier=barrier)
        receipt = restore.restore(original, current=current)
        assert receipt.claim_highwater == original_attempt[2] > 0
        with ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
            expected_schema_version=12,
        ) as restored:
            assert rows(
                restored, "SELECT attempt_id,execution_id,epoch,claim_sealed FROM job_attempts"
            ) == (original_attempt,)
            assert rows(
                restored, "SELECT execution_id,claim_epoch,mode FROM execution_control"
            ) == ((receipt.execution_id, original_attempt[2], "paused"),)
            assert receipt.execution_id != original_attempt[1]
            status = restore.reconcile(restored, receipt.restore_id)
            assert status.state == "held"
            assert status.attention_jobs == 1
            with pytest.raises(ReadIndexError):
                restored.submit(
                    (Statement("UPDATE execution_control SET mode='running'"),)
                ).result()
            assert rows(restored, "SELECT COUNT(*) FROM job_attempt_results") == ((0,),)


def test_mismatching_archive_sentinel_is_held_and_preserved_without_repair(selected, tmp_path):
    with restored_case(selected, tmp_path) as (
        index,
        restore,
        receipt,
        _identity,
        _admission,
        _live,
    ):
        path = ArchiveLayout(restore.bootstrap.storage.archive_root).sentinel
        wrong = sentinel().model_copy(update={"archive_id": "11111111-2222-3333-4444-555555555555"})
        path.write_text(wrong.model_dump_json())
        before = path.stat().st_ino, path.read_bytes()
        assert restore.reconcile(index, receipt.restore_id).state == "held"
        assert (path.stat().st_ino, path.read_bytes()) == before
        assert rows(index, "SELECT COUNT(*) FROM database_restore_completions") == ((0,),)


def test_current_reference_ahead_of_surviving_manifest_stays_held(selected, tmp_path):
    from hfcache.identity import RepositoryIdentity  # noqa: PLC0415
    from tests.fixtures.examples import reference  # noqa: PLC0415

    with restored_case(selected, tmp_path) as (
        index,
        restore,
        receipt,
        _identity,
        _admission,
        _live,
    ):
        layout = ArchiveLayout(restore.bootstrap.storage.archive_root)
        repository = layout.repository(RepositoryIdentity.of("model", "organization/one"))
        path = repository.current_ref
        path.parent.mkdir(parents=True, exist_ok=True)
        newer = reference().model_copy(update={"repository_id": "organization/one"})
        path.write_text(newer.model_dump_json())
        before = path.stat().st_ino, path.read_bytes()
        assert restore.reconcile(index, receipt.restore_id).state == "held"
        assert (path.stat().st_ino, path.read_bytes()) == before
        assert rows(index, "SELECT COUNT(*) FROM database_restore_completions") == ((0,),)


def test_actual_crash_before_lineage_commit_retains_prefix_then_fresh_guard_migrates(
    tmp_path, monkeypatch
):
    import sqlite3  # noqa: PLC0415
    from contextlib import closing  # noqa: PLC0415

    import hfcache.read_database as database  # noqa: PLC0415
    from tests.fixtures.authority_import_process import ADMIN, bootstrap  # noqa: PLC0415

    config = bootstrap(tmp_path)
    with monkeypatch.context() as scope:
        scope.setattr(database, "MIGRATIONS", database.MIGRATIONS[:10])
        with ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
        ) as index:
            LibraryState(index, config).initialize(ADMIN)
            owner = index.root / ".owner.lock"
            original = owner.stat().st_dev, owner.stat().st_ino
    child = subprocess.run(
        [
            sys.executable,
            "-m",
            "tests.fixtures.database_restore_process",
            str(tmp_path),
            "lineage_before_commit",
        ],
        env={**os.environ, "PYTHONPATH": "src"},
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert child.returncode == 73, child.stderr.decode()
    assert (owner.stat().st_dev, owner.stat().st_ino) == original
    with closing(sqlite3.connect(index.path.as_uri() + "?mode=ro", uri=True)) as native:
        assert native.execute("PRAGMA user_version").fetchone() == (11,)
        assert (
            native.execute(
                "SELECT 1 FROM sqlite_schema WHERE name='database_owner_lineage'"
            ).fetchall()
            == []
        )
    with (
        guard(tmp_path).hold("migrate", "1" * 64) as live,
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
            migration_guard=live,
        ) as reopened,
    ):
        assert rows(reopened, "SELECT owner_device,owner_inode FROM database_owner_lineage") == (
            (str(original[0]), str(original[1])),
        )
