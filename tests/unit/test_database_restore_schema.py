"""INV-025: actual migration12 native holds and guarded logical epoch rotation."""

import hashlib
import json
from datetime import UTC, datetime

import pytest

import hfcache.authority_import as authority_module
import hfcache.database_backup as backup_module
import hfcache.database_restore as restore_module
import hfcache.read_database as database
from hfcache.authority_import import AuthorityImport
from hfcache.authority_models import identity_digest
from hfcache.authority_schema import AUTHORITY_SCHEMA
from hfcache.database_backup import DatabaseBackups
from hfcache.database_restore import assert_no_restore_holds
from hfcache.database_restore_schema import DATABASE_RESTORE_SCHEMA
from hfcache.errors import OperationError
from hfcache.identity import new_run_id
from hfcache.job_controller import JobController
from hfcache.job_models import JobCommand
from hfcache.job_state import JobState
from hfcache.models import format_timestamp
from hfcache.read_database import Migration, ReadIndex, ReadIndexError, Statement
from tests.fixtures.authority_import_process import (
    ADMIN,
    GENERATION,
    bootstrap,
    guard,
    settings,
    source_plan,
)
from tests.unit.test_job_state import REQUEST, WRITER


@pytest.fixture(autouse=True)
def actual_migrations(monkeypatch):
    chain = (
        *database.MIGRATIONS[:10],
        Migration(AUTHORITY_SCHEMA),
        Migration(DATABASE_RESTORE_SCHEMA),
    )
    monkeypatch.setattr(database, "MIGRATIONS", chain)
    monkeypatch.setattr(backup_module, "MIGRATIONS", chain)
    monkeypatch.setattr(authority_module, "MIGRATIONS", chain)
    monkeypatch.setattr(restore_module, "MIGRATIONS", chain)


@pytest.fixture
def selected(tmp_path):
    config = bootstrap(tmp_path)
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
    ) as index:
        service = AuthorityImport(index, config, guard(tmp_path))
        DatabaseBackups(
            index, bootstrap_digest=service.library.bootstrap_digest, bootstrap=config
        ).create(tmp_path / "preimport")
        digest = hashlib.sha256((tmp_path / "preimport" / "manifest.json").read_bytes()).hexdigest()
        captured = service.inventory(source_plan(tmp_path))
        service.begin(GENERATION, captured, backup_digest=digest)
        service.import_configuration(GENERATION, captured, ADMIN)
        service.import_sources(GENERATION, captured, ADMIN)
        identity = service.verify(GENERATION, captured, backup_digest=digest)
        service.select(identity)
        controller = JobController(
            JobState(service.library),
            worker_secret=b"owned-database-restore-secret-value",
            intent_lock_path=tmp_path / "startup.lock",
            authorize=lambda _principal, _command: True,
        )
        try:
            yield index, service, identity, controller
        finally:
            controller.close()


def rows(index, sql, parameters=()):
    with index.snapshot() as view:
        return view.query(sql, parameters)


def restore_units(index, service, identity, live, *, include_holds=True):
    proof = live.validate()
    status = service.status()
    transition = service.transition_units(
        live,
        "restore_paused",
        expected_generation=identity.generation,
        expected_state_version=status.state_version,
        expected_transition_id=status.transition_id,
        proof_digest=proof,
    )
    execution, highwater = rows(index, "SELECT execution_id,claim_epoch FROM execution_control")[0]
    jobs = rows(
        index,
        "SELECT job_id,state,intent_digest,state_version FROM jobs "
        "WHERE state NOT IN ('succeeded','failed','cancelled')",
    )
    restore_id, new_execution = new_run_id(), new_run_id()
    now = format_timestamp(datetime.now(UTC))
    data = {
        "restore_id": restore_id,
        "generation": identity.generation,
        "backup_digest": "1" * 64,
        "selection_digest": identity_digest(identity),
        "old_execution_id": execution,
        "execution_id": new_execution,
        "claim_highwater": highwater,
        "maintenance_digest": live.digest,
        "proof_digest": proof,
        "snapshot_owned_digest": "2" * 64,
        "current_owned_digest": None,
        "current_backup_digest": None,
        "expected_jobs": len(jobs),
        "created_at": now,
        "state": "held",
        "sealed": 0,
        "evidence_json": "{}",
    }
    units = [
        *transition,
        Statement(
            "INSERT INTO database_restores("
            + ",".join(data)
            + ") VALUES("
            + ",".join("?" for _ in data)
            + ")",
            tuple(data.values()),
        ),
        Statement(
            "INSERT INTO execution_epochs VALUES(?,?,?,'restore')",
            (new_execution, identity.controller_id, now),
        ),
        Statement(
            "UPDATE execution_control SET execution_id=?,claim_epoch=?,mode='paused'",
            (new_execution, highwater),
        ),
    ]
    if include_holds:
        units.extend(
            Statement(
                "INSERT INTO database_restore_jobs VALUES(?,?,?,?,?,?)",
                (
                    restore_id,
                    job_id,
                    state,
                    digest,
                    version,
                    json.dumps({"job_id": job_id, "intent_digest": digest}),
                ),
            )
            for job_id, state, digest, version in jobs
        )
    units.append(
        Statement("UPDATE database_restores SET sealed=1 WHERE restore_id=?", (restore_id,))
    )
    return restore_id, new_execution, tuple(units), proof


def test_actual_ten_migration_prefix_and_native_unsupported_rotation_refusal(selected):
    index, _service, identity, _controller = selected
    assert index.runtime["schema_version"] == 12
    assert rows(
        index, "SELECT checksum FROM read_index_schema WHERE version<=10 ORDER BY version"
    ) == tuple((migration.checksum,) for migration in database.MIGRATIONS[:10])
    old = rows(index, "SELECT execution_id,claim_epoch FROM execution_control")
    execution = new_run_id()
    with pytest.raises(ReadIndexError):
        index.submit(
            (
                Statement(
                    "INSERT INTO execution_epochs VALUES(?,?,?,'restore')",
                    (execution, identity.controller_id, format_timestamp(datetime.now(UTC))),
                ),
                Statement("UPDATE execution_control SET execution_id=?", (execution,)),
            )
        ).result()
    assert rows(index, "SELECT execution_id,claim_epoch FROM execution_control") == old
    assert rows(index, "SELECT 1 FROM execution_epochs WHERE execution_id=?", (execution,)) == ()


def test_empty_backlog_restore_still_holds_all_execution_and_admission(selected):
    index, service, identity, controller = selected
    with service.guard.hold("restore", identity_digest(identity)) as live:
        restore_id, execution, units, proof = restore_units(index, service, identity, live)
        index.submit(units, guard=lambda: live.commit_guard(proof)).result()
    assert rows(index, "SELECT execution_id,claim_epoch,mode FROM execution_control") == (
        (execution, 0, "paused"),
    )
    assert rows(index, "SELECT expected_jobs,state,sealed FROM database_restores") == (
        (0, "held", 1),
    )
    with pytest.raises(OperationError):
        assert_no_restore_holds(index)
    with pytest.raises(OperationError, match="HFAPI023"):
        controller.resume()
    assert service.status().phase == "restore_paused"
    with pytest.raises(ReadIndexError):
        JobState(service.library).admit(JobCommand.SYNC, REQUEST, WRITER, "must-stay-closed")
    with pytest.raises(ReadIndexError):
        index.submit(
            (Statement("DELETE FROM database_restores WHERE restore_id=?", (restore_id,)),)
        ).result()
