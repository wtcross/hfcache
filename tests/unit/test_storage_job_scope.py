"""INV-026: actual SQLite job admission scope, migration and bounded proofs."""

import json
import sqlite3
import time
from contextlib import contextmanager
from typing import cast

import pytest

from hfcache.errors import OperationError, RequestError
from hfcache.job_identity import JobCommand
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.read_database import ReadIndex, ReadIndexConstraintError, ReadSnapshot, Statement
from hfcache.server_config import ReadIndexConfig
from hfcache.storage_job_schema import JOB_STORAGE_SCHEMA, seed_job_storage_scopes
from hfcache.storage_job_scope import (
    capture_job_storage_scope,
    job_storage_scope_view,
    validate_job_storage_scopes,
)
from hfcache.storage_models import (
    BindStorageTarget,
    EditStorageTarget,
    RegisterStorageTarget,
    SelectDefaultStorageTarget,
)
from hfcache.storage_state import TargetState
from tests.fixtures.storage_examples import OTHER_ARCHIVE, bootstrap, legacy, migrate, policy
from tests.unit.test_job_state import REQUEST, WRITER, _terminal
from tests.unit.test_library_state import ADMIN


def upgrade(owner):
    conn = owner.connection
    conn.execute("BEGIN")
    try:
        for sql in JOB_STORAGE_SCHEMA:
            conn.execute(sql)
        seed_job_storage_scopes(conn)
        conn.execute("INSERT INTO read_index_schema VALUES(14,?)", ("b" * 64,))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


@pytest.fixture
def scope(tmp_path):
    config = bootstrap(tmp_path / "absent-archive")
    owner = migrate(legacy(tmp_path / "state.sqlite", config), config)
    upgrade(owner)
    try:
        yield owner, config, JobState(LibraryState(owner.index, config))
    finally:
        owner.connection.close()


def admit(jobs, key="scope-job"):
    return jobs.admit(JobCommand.SYNC, REQUEST, WRITER, key).job.job_id


def test_historical_adoption_preserves_old_rows_sql_sequence_and_frozen_json(tmp_path):
    config = bootstrap(tmp_path / "absent-archive")
    owner = legacy(tmp_path / "old.sqlite", config)
    try:
        identifier = admit(JobState(LibraryState(owner.index, config)))
        migrate(owner, config)
        tables = [
            name for (name,) in owner.query("SELECT name FROM sqlite_schema WHERE type='table'")
        ]
        before = {name: owner.query(f'SELECT * FROM "{name}"') for name in tables}
        old_sql = owner.query("SELECT name,sql FROM sqlite_schema ORDER BY name")
        upgrade(owner)
        for name in tables:
            if name == "read_index_schema":
                assert (
                    owner.query("SELECT * FROM read_index_schema WHERE version<=13") == before[name]
                )
            else:
                assert owner.query(f'SELECT * FROM "{name}"') == before[name]
        assert all(
            row in owner.query("SELECT name,sql FROM sqlite_schema ORDER BY name")
            for row in old_sql
        )
        view = job_storage_scope_view(owner.index, identifier)
        assert view.provenance == "adopted-history"
        assert view.spec_version == 1
        assert not view.bound
        assert "archive_root" not in view.model_dump_json()
        validate_job_storage_scopes(owner.index)
        assert not config.storage.archive_root.exists()
    finally:
        owner.connection.close()


def test_new_admission_is_atomic_and_names_defaults_do_not_retarget_scope(scope):
    owner, config, jobs = scope
    captured = capture_job_storage_scope(owner.index)
    identifier = admit(jobs)
    view = job_storage_scope_view(owner.index, identifier)
    assert view.provenance == "admitted"
    assert view.snapshot_digest == captured.snapshot_digest
    assert view.recorded_at == jobs.get(identifier).job.created_at
    assert owner.query("SELECT byte_count FROM job_storage_scopes") == ((captured.byte_count,),)
    target_state = TargetState(owner.index, config, policy())
    original = target_state.get("default")
    target_state.edit(
        "default",
        EditStorageTarget(
            expected_version=original.version, name="Renamed original", desired_state="enabled"
        ),
        ADMIN,
    )
    second = target_state.create(
        RegisterStorageTarget(name="Other", expected_archive_id=OTHER_ARCHIVE, binding_id="second"),
        ADMIN,
    )
    target_state.set_default(
        SelectDefaultStorageTarget(
            expected_version=1, target_id=second.target_id, expected_target_version=second.version
        ),
        ADMIN,
    )
    assert capture_job_storage_scope(owner.index).snapshot_digest == captured.snapshot_digest
    assert job_storage_scope_view(owner.index, identifier).target_id == "default"
    assert owner.query("SELECT 1 WHERE " + captured.guard_sql, captured.guard_parameters) == ((1,),)
    validate_job_storage_scopes(owner.index)


def test_retry_capture_preserves_parent_after_original_binding_advances(scope):
    owner, config, jobs = scope
    identifier = admit(jobs)
    _terminal(owner.index, jobs, identifier, cancelled=True)
    parent = capture_job_storage_scope(owner.index, identifier)
    target_state = TargetState(owner.index, config, policy())
    target_state.bind(
        "default",
        BindStorageTarget(expected_version=1, expected_spec_version=1, binding_id="original"),
        ADMIN,
    )
    assert capture_job_storage_scope(owner.index).spec_version == 2
    retry = capture_job_storage_scope(owner.index, identifier)
    assert retry.snapshot_json == parent.snapshot_json
    assert retry.snapshot_digest == parent.snapshot_digest
    assert retry.spec_version == 1
    assert owner.query("SELECT 1 WHERE " + parent.guard_sql, parent.guard_parameters) == ((1,),)
    # A partial retry row proves the native capture independently of JobState glue.
    owner.connection.execute("BEGIN")
    try:
        owner.connection.execute(
            "INSERT INTO jobs(job_number,job_id,command,state,principal_method,principal_class,"
            "principal_subject,authority_digest,target_id,policy_version,intent_digest,created_at,"
            "item_count,specification_bytes,reserved_bytes,retry_source_job_id) "
            "SELECT job_number+1,?,command,'queued',principal_method,principal_class,"
            "principal_subject,"
            "authority_digest,target_id,policy_version,intent_digest,created_at,item_count,"
            "specification_bytes,reserved_bytes,job_id FROM jobs WHERE job_id=?",
            ("f" * 32, identifier),
        )
        assert owner.query(
            "SELECT snapshot_digest,spec_version FROM job_storage_scopes WHERE job_id=?",
            ("f" * 32,),
        ) == ((parent.snapshot_digest, 1),)
        with pytest.raises(OperationError):
            job_storage_scope_view(owner.index, "f" * 32)
    finally:
        owner.connection.execute("ROLLBACK")


def test_bound_scope_public_view_never_exposes_private_spec_or_root(scope):
    owner, config, jobs = scope
    target_state = TargetState(owner.index, config, policy())
    target_state.bind(
        "default",
        BindStorageTarget(expected_version=1, expected_spec_version=1, binding_id="original"),
        ADMIN,
    )
    view = job_storage_scope_view(owner.index, admit(jobs))
    assert view.bound
    assert view.spec_version == 2
    public = view.model_dump_json()
    for private in (
        "archive_root",
        "original_root",
        "snapshot_json",
        str(config.storage.archive_root),
    ):
        assert private not in public
    validate_job_storage_scopes(owner.index)


def test_disabled_original_blocks_new_and_retry_scope_without_following_new_default(scope):
    owner, config, jobs = scope
    identifier = admit(jobs)
    _terminal(owner.index, jobs, identifier, cancelled=True)
    captured = capture_job_storage_scope(owner.index, identifier)
    target_state = TargetState(owner.index, config, policy())
    second = target_state.create(
        RegisterStorageTarget(name="Other", expected_archive_id=OTHER_ARCHIVE, binding_id="second"),
        ADMIN,
    )
    target_state.set_default(
        SelectDefaultStorageTarget(
            expected_version=1, target_id=second.target_id, expected_target_version=1
        ),
        ADMIN,
    )
    original = target_state.edit(
        "default",
        EditStorageTarget(expected_version=1, name="Original", desired_state="draining"),
        ADMIN,
    )
    target_state.edit(
        "default",
        EditStorageTarget(
            expected_version=original.version, name="Original", desired_state="disabled"
        ),
        ADMIN,
    )
    for parent in (None, identifier):
        with pytest.raises(RequestError) as blocked:
            capture_job_storage_scope(owner.index, parent)
        assert blocked.value.status_code == 409
    assert owner.query("SELECT 1 WHERE " + captured.guard_sql, captured.guard_parameters) == ()


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("archive_id", "33333333-3333-4333-8333-333333333333"),
        ("byte_count", 1),
        ("recorded_at", "2026-11-14T00:00:00Z"),
    ],
)
def test_changed_normalized_or_provenance_fields_refuse_views_and_backup(scope, column, value):
    owner, _, jobs = scope
    identifier = admit(jobs)
    owner.connection.execute("DROP TRIGGER job_storage_scope_immutable_update")
    owner.connection.execute("PRAGMA foreign_keys=OFF")
    owner.connection.execute("PRAGMA ignore_check_constraints=ON")
    owner.connection.execute(f"UPDATE job_storage_scopes SET {column}=?", (value,))
    with pytest.raises(OperationError) as error:
        job_storage_scope_view(owner.index, identifier)
    assert error.value.status_code == 503
    with pytest.raises(OperationError):
        validate_job_storage_scopes(owner.index)


def test_unknown_job_is404_and_missing_schema_is503(scope, tmp_path):
    owner, _, _ = scope
    with pytest.raises(RequestError) as missing:
        job_storage_scope_view(owner.index, "0" * 32)
    assert missing.value.status_code == 404
    config = bootstrap(tmp_path / "legacy-archive")
    old = legacy(tmp_path / "legacy.sqlite", config)
    try:
        with pytest.raises(OperationError) as incompatible:
            job_storage_scope_view(old.index, "0" * 32)
        assert incompatible.value.status_code == 503
    finally:
        old.connection.close()


def test_scope_records_cannot_be_updated_deleted_or_replaced(scope):
    owner, _, jobs = scope
    admit(jobs)
    for sql in (
        "UPDATE job_storage_scopes SET provenance='adopted-history'",
        "DELETE FROM job_storage_scopes",
        "INSERT OR REPLACE INTO job_storage_scopes SELECT * FROM job_storage_scopes",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            owner.connection.execute(sql)


def test_native_seal_refuses_intent_archive_mismatch_and_rolls_back_scope(scope, monkeypatch):
    owner, config, jobs = scope
    original_submit = owner.submit

    def mismatched_intent(statements, *, guard=None):
        changed = []
        for unit in statements:
            replacement = unit
            if unit.sql.startswith("INSERT INTO job_specifications"):
                parameters = list(unit.parameters)
                original = parameters[-2]
                parameters[-2] = original.replace(config.storage.archive_id, OTHER_ARCHIVE)
                assert len(parameters[-2].encode()) == len(original.encode())
                replacement = Statement(unit.sql, tuple(parameters), unit.require_rows)
            changed.append(replacement)
        return original_submit(tuple(changed), guard=guard)

    monkeypatch.setattr(owner, "submit", mismatched_intent)
    with pytest.raises(ReadIndexConstraintError):
        admit(jobs)
    assert owner.query("SELECT COUNT(*) FROM jobs") == ((0,),)
    assert owner.query("SELECT COUNT(*) FROM job_storage_scopes") == ((0,),)


def test_valid_ten_thousand_retained_jobs_fit_the_existing_snapshot_row_budget(scope, tmp_path):
    owner, _, jobs = scope
    identifier = admit(jobs)
    conn = owner.connection
    # Native-valid complete admissions in one actual SQLite transaction; no
    # limit, trigger, FK or constraint is weakened to populate the fixture.
    conn.execute("BEGIN")
    try:
        for number in range(1, 10000):
            job_id = f"{number:032x}"
            subject = f"scope-load-{number}"
            at = f"2026-11-14T00:00:00.{number:06d}Z"
            conn.execute(
                "INSERT INTO jobs(job_number,job_id,command,state,principal_method,principal_class,"
                "principal_subject,authority_digest,target_id,policy_version,intent_digest,created_at,"
                "item_count,specification_bytes,reserved_bytes) "
                "SELECT ?,?,command,'queued','basic',"
                "principal_class,?,authority_digest,target_id,policy_version,intent_digest,?,"
                "item_count,specification_bytes,reserved_bytes FROM jobs WHERE job_id=?",
                (number + 1, job_id, subject, at, identifier),
            )
            conn.execute(
                "INSERT INTO job_specifications "
                "SELECT ?,command,intent_digest,schema_version,specification "
                "FROM job_specifications WHERE job_id=?",
                (job_id, identifier),
            )
            conn.execute(
                "INSERT INTO job_items SELECT ?,ordinal,repository_key,configuration_version,"
                "desired_revision,state,commit_sha FROM job_items WHERE job_id=?",
                (job_id, identifier),
            )
            conn.execute(
                "INSERT INTO job_bindings SELECT 'basic',principal_class,?,key_digest,"
                "request_digest,command,?,?,namespace FROM job_bindings WHERE job_id=?",
                (subject, job_id, at, identifier),
            )
            conn.execute(
                "INSERT INTO job_events SELECT ?,sequence,schema_version,kind,?,"
                "json_set(event,'$.job_id',?,'$.at',?) FROM job_events WHERE job_id=?",
                (job_id, at, job_id, at, identifier),
            )
            summary = json.dumps(
                {
                    "state": "cancelled",
                    "completed_at": at,
                    "domain_run_id": None,
                    "exit_code": None,
                    "result_digest": None,
                }
            )
            conn.execute(
                "UPDATE jobs SET state='cancelled',state_version=2,terminal_at=?,"
                "terminal_summary=? WHERE job_id=?",
                (at, summary, job_id),
            )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    _terminal(owner.index, jobs, identifier, cancelled=True)
    config = ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(tmp_path / "budget")}
    )
    views = []

    class BudgetIndex:
        @contextmanager
        def snapshot(self):
            view = ReadSnapshot(conn, config, deadline=time.monotonic() + 30)
            views.append(view)
            yield view

    validate_job_storage_scopes(cast("ReadIndex", BudgetIndex()))
    assert owner.query("SELECT COUNT(*) FROM job_storage_scopes") == ((10000,),)
    assert views[0].rows < 100
    assert views[0].bytes < config.max_result_bytes
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
