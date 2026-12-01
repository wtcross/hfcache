"""Native schema-20 boundaries on jobs admitted by a selected, stopped disposable owner."""

import json
import sqlite3
from contextlib import closing

import pytest

from hfcache.job_identity import JobCommand
from hfcache.job_models import (
    JobVerificationSubmission,
    TargetJobSubmission,
    TargetVerificationSubmission,
)
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.read_database import ReadIndex
from hfcache.scoped_job_schema import (
    SCOPED_GRANT_BYTES,
    SCOPED_GRANT_INSERT_SQL,
    SCOPED_USAGE_SQL,
    scoped_job_history_current,
    scoped_job_schema_current,
)
from hfcache.storage_models import BindStorageTarget
from hfcache.storage_state import TargetState
from tests.fixtures import examples
from tests.fixtures.authority_import_process import ADMIN, bootstrap, settings
from tests.fixtures.database_admin_process import seed, workflow
from tests.unit.test_job_attempt_schema import (
    LATER,
    _activate,
    _digest,
    _id,
    _incarnation,
    _insert,
    _stop_proof,
)
from tests.unit.test_job_attempt_schema import (
    _message as _fixed_message,
)
from tests.unit.test_job_schema import NOW, _event, _json
from tests.unit.test_job_state import WRITER
from tests.unit.test_storage_database_restore import _hold_restore, policy, selection, snapshot

_HANDOVER = """UPDATE archive_execution_mode SET mode='scoped',
    execution_id=(SELECT execution_id FROM execution_control),
    controller_incarnation_id=(SELECT current_incarnation_id FROM execution_control)
    WHERE singleton=1"""
_GLOBAL = """UPDATE archive_execution_mode SET mode='global',execution_id=NULL,
    controller_incarnation_id=NULL WHERE singleton=1"""


def _message(db, attempt, **fields):
    return _fixed_message(
        db, attempt, target_id=attempt["target_id"], archive_id=attempt["archive_id"], **fields
    )


def _started(db, attempt):
    _message(db, attempt, kind="started")
    db.execute(
        "UPDATE job_attempts SET state='running',state_version=state_version+1 WHERE attempt_id=?",
        (attempt["attempt_id"],),
    )


def _admitted(root, *, provider_policy=None):
    data = seed(root)
    workflow(data)
    config = bootstrap(root)
    with ReadIndex(
        settings(root),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        jobs = JobState(LibraryState(index, config))
        TargetState(index, config, provider_policy or policy(root)).bind(
            "default",
            BindStorageTarget(expected_version=1, expected_spec_version=1, binding_id="original"),
            ADMIN,
        )
        entry = jobs.library.list_placements()[0].repository.identity
        bodies = [
            TargetJobSubmission(schema_version=2, namespace="jobs-v2", selectors=(entry.selector,)),
            *(
                TargetVerificationSubmission(
                    schema_version=2,
                    namespace="jobs-v2",
                    mode="revision",
                    target_id="default",
                    revision=f"model:{repo}@{examples.SHA}",
                    publication_id=examples.PUBLICATION,
                )
                for repo in ("distinct/repository", entry.id.upper(), "third/repository")
            ),
            JobVerificationSubmission(
                schema_version=1,
                namespace="jobs-v1",
                mode="revision",
                revision=f"model:legacy/repository@{examples.SHA}",
            ),
        ]
        return data, [
            jobs.admit(
                JobCommand.SYNC if i == 0 else JobCommand.VERIFY,
                body,
                WRITER,
                f"scoped-sql-{i}",
                target_execution_available=lambda _command: True,
            ).job.job_id
            for i, body in enumerate(bodies)
        ]


def _begin(db, job, worker, *, grant=True, allocation=None):
    command, digest, target, archive, events = db.execute(
        "SELECT j.command,j.intent_digest,s.target_id,s.archive_id,j.event_sequence "
        "FROM jobs j JOIN job_storage_scopes s USING(job_id) WHERE j.job_id=?",
        (job,),
    ).fetchone()
    execution, current, controller = db.execute(
        "SELECT execution_id,claim_epoch,current_incarnation_id FROM execution_control"
    ).fetchone()
    epoch = current + 1
    attempt = _id(500 + epoch)
    row = {
        "attempt_id": attempt,
        "job_id": job,
        "command": command,
        "attempt_number": 1,
        "epoch": epoch,
        "execution_id": execution,
        "target_id": target,
        "archive_id": archive,
        "controller_id": db.execute("SELECT controller_id FROM controller").fetchone()[0],
        "controller_incarnation_id": controller,
        "worker_incarnation_id": _id(worker),
        "domain_run_id": _id(600 + epoch),
        "specification_digest": digest,
        "token_digest": "e" * 64,
        "config_fingerprint": "d" * 64,
        "heartbeat_at": NOW,
        "lease_deadline": LATER,
        "created_at": NOW,
    }
    if command == "sync":
        row.update(metadata_json="{}", metadata_digest=_digest("{}"), metadata_observed_at=NOW)
    _insert(db, "job_attempts", row)
    work = _json(
        {
            "schema_version": 1,
            "command": command,
            "selected_ordinals": [0] if command == "sync" else None,
        }
    )
    db.execute("INSERT INTO job_attempt_work VALUES(?,?,?)", (attempt, work, _digest(work)))
    if grant:
        assert db.execute(SCOPED_GRANT_INSERT_SQL, (attempt,)).rowcount == 1
    if allocation is not None:
        for unit in allocation(row):
            db.execute(unit.sql, unit.parameters)
    db.execute("UPDATE execution_control SET claim_epoch=claim_epoch+1")
    db.execute(
        "UPDATE jobs SET state='running',state_version=state_version+1 WHERE job_id=?", (job,)
    )
    event = _json(
        {
            "schema_version": 1,
            "job_id": job,
            "sequence": events + 1,
            "kind": "attempt",
            "at": NOW,
            "data": {
                "attempt_id": attempt,
                "epoch": epoch,
                "worker_role": "writer" if command == "sync" else "verifier",
                "domain_run_id": row["domain_run_id"],
                "action": "claimed",
            },
        }
    )
    _event(db, job, events + 1, "attempt", event=event)
    db.execute("INSERT INTO job_attempt_seals VALUES(?,1)", (attempt,))
    return row


def _assert_admission_held(db):
    for table in (
        "jobs",
        "job_attempts",
        "storage_provider_requests",
        "storage_provider_operations",
        "storage_provider_claims",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="handover admission held"):
            db.execute(f"INSERT INTO {table} DEFAULT VALUES")
    before = db.execute("SELECT * FROM job_bindings ORDER BY job_id").fetchall()
    assert before
    with pytest.raises(sqlite3.IntegrityError, match="handover admission held"):
        db.execute(
            "INSERT INTO job_bindings SELECT principal_method,principal_class,"
            "principal_subject,?,request_digest,command,job_id,created_at,namespace "
            "FROM job_bindings LIMIT 1",
            ("c" * 64,),
        )
    assert db.execute("SELECT * FROM job_bindings ORDER BY job_id").fetchall() == before


def _handover(db):
    with db:
        _activate(db, mode="paused")
        with pytest.raises(sqlite3.IntegrityError, match="drained selected owner"):
            db.execute(_HANDOVER)
        db.execute("UPDATE archive_handover_hold SET held=1")
        _assert_admission_held(db)
        db.execute(_HANDOVER)
        db.execute(_GLOBAL)
        db.execute(_HANDOVER)
        db.execute("UPDATE archive_handover_hold SET held=0")
        with pytest.raises(sqlite3.IntegrityError, match="provider execution requires global"):
            db.execute("INSERT INTO storage_provider_claims DEFAULT VALUES")
        db.execute("UPDATE execution_control SET mode='running'")
        _incarnation(db, 4, "verifier")
        _incarnation(db, 5, "verifier", pid=1002)


def test_accepted_delivery_survives_reopen_and_keeps_admission_held(tmp_path):
    _admitted(tmp_path)
    path = tmp_path / "database/read-index.sqlite"
    reserve = "UPDATE archive_handover_hold SET held=1,delivery_digest=?"
    digest = "f1" * 32
    with closing(sqlite3.connect(path)) as db, db:
        _activate(db, mode="running")
        with pytest.raises(sqlite3.IntegrityError, match="handover hold requires"):
            db.execute(reserve, (digest,))
        db.execute("UPDATE execution_control SET mode='draining'")
        for invalid in ("g" * 64, "A" * 64, "a" * 63, "a" * 65, "a" * 64 + "\x00x", "a" * 63 + "é"):
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                db.execute(reserve, (invalid,))
        with pytest.raises(sqlite3.IntegrityError, match="handover hold requires"):
            db.execute("UPDATE archive_handover_hold SET delivery_digest=?", (digest,))
        db.execute("UPDATE archive_handover_hold SET held=1")
        with pytest.raises(sqlite3.IntegrityError, match="handover hold requires"):
            db.execute(reserve, (digest,))
        db.execute("UPDATE archive_handover_hold SET held=0")
        db.execute(reserve, (digest,))
        with pytest.raises(sqlite3.IntegrityError, match="handover hold requires"):
            db.execute("UPDATE archive_handover_hold SET held=0,delivery_digest=NULL")
        db.execute(_HANDOVER)
        db.execute(_GLOBAL)
        db.execute("UPDATE archive_handover_hold SET held=0 WHERE delivery_digest=?", (digest,))
    with closing(sqlite3.connect(path)) as db, db:
        assert scoped_job_schema_current(db)
        assert db.execute("SELECT * FROM archive_handover_hold").fetchall() == [(1, 0, digest)]
        _assert_admission_held(db)
        with pytest.raises(sqlite3.IntegrityError, match="handover admission held"):
            db.execute("UPDATE execution_control SET mode='running'")
        with pytest.raises(sqlite3.IntegrityError, match="handover hold requires"):
            db.execute(reserve, ("a" * 64,))
        clear = (
            "UPDATE archive_handover_hold SET delivery_digest=NULL "
            "WHERE held=0 AND delivery_digest=?"
        )
        assert db.execute(clear, ("b" * 64,)).rowcount == 0
        assert db.execute(clear, (digest,)).rowcount == 1
        assert db.execute(clear, (digest,)).rowcount == 0
        db.execute("UPDATE execution_control SET mode='running'")
        assert db.execute("SELECT * FROM archive_handover_hold").fetchall() == [(1, 0, None)]


def _check_database(db, sync, same):
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA recursive_triggers=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    assert scoped_job_schema_current(db)
    assert db.execute("SELECT mode,execution_id FROM archive_execution_mode").fetchone() == (
        "global",
        None,
    )
    assert (
        db.execute(
            "SELECT repository_id FROM scoped_job_candidates WHERE job_id=?", (sync,)
        ).fetchone()
        == db.execute(
            "SELECT repository_id FROM scoped_job_candidates WHERE job_id=?", (same,)
        ).fetchone()
    )


def test_scoped_grants_keep_queue_epoch_independent_and_preserve_original_conflicts(tmp_path):
    _, (sync, verify, same, third, legacy) = _admitted(tmp_path)
    with closing(sqlite3.connect(tmp_path / "database/read-index.sqlite")) as db:
        _check_database(db, sync, same)
        _handover(db)
        for candidate, worker in ((sync, 2), (legacy, 4)):
            with pytest.raises(sqlite3.IntegrityError, match="requires its sealed grant"), db:
                _begin(db, candidate, worker, grant=False)
        with db:
            first = _begin(db, sync, 2)
            _started(db, first)
        with pytest.raises(sqlite3.IntegrityError), db:
            _begin(db, same, 4)
        with pytest.raises(sqlite3.IntegrityError), db:
            _begin(db, third, 4, grant=False)
        with db:
            second = _begin(db, verify, 3)
            _started(db, second)
            heartbeat = _message(db, first)
            _message(db, second)
            _insert(db, "job_worker_messages", heartbeat)
        assert db.execute(
            "SELECT epoch,last_sequence FROM job_attempts ORDER BY epoch"
        ).fetchall() == [(1, 2), (2, 2)]
        with pytest.raises(sqlite3.IntegrityError), db:
            _begin(db, third, 5)
        with pytest.raises(sqlite3.IntegrityError), db:
            _begin(db, third, 3)
        _check_report_subsets(db, first, second)
        assert scoped_job_history_current(db)
        assert db.execute("SELECT " + SCOPED_USAGE_SQL).fetchone() == (4 * SCOPED_GRANT_BYTES,)
        with pytest.raises(sqlite3.IntegrityError), db:
            _message(db, first, epoch=2)
        with pytest.raises(sqlite3.IntegrityError), db:
            _message(db, first, ordinal=1)
        with pytest.raises(sqlite3.IntegrityError), db:
            _message(
                db,
                first,
                kind="progress",
                payload_json=json.dumps({"measurements": [{"item_ordinal": 1}]}),
            )
        with pytest.raises(sqlite3.IntegrityError), db:
            _message(
                db,
                first,
                kind="resolved",
                ordinal=0,
                payload_json=json.dumps(
                    {"repository_type": "model", "repository_id": "wrong/repo"}
                ),
            )
        with pytest.raises(sqlite3.IntegrityError), db:
            db.execute(
                "UPDATE job_scoped_grants SET epoch=2 WHERE attempt_id=?", (first["attempt_id"],)
            )
        with db:
            db.execute(
                "UPDATE job_attempts SET state='uncertain',state_version=state_version+1 "
                "WHERE attempt_id=?",
                (first["attempt_id"],),
            )
        with pytest.raises(sqlite3.IntegrityError), db:
            _begin(db, same, 4)
        with pytest.raises(sqlite3.IntegrityError), db:
            db.execute(_GLOBAL)
        assert db.execute("SELECT COUNT(*) FROM active_scoped_job_grants").fetchone() == (2,)
        _return_global(db, first, second, legacy)
        db.execute("DROP TRIGGER preserve_job_scoped_grants_UPDATE")
        db.execute("UPDATE job_scoped_grants SET repository_id='other/falsified'")
        assert not scoped_job_history_current(db)
        db.execute("DROP TRIGGER archive_mode_provider_claim")
        assert not scoped_job_schema_current(db)


def _check_report_subsets(db, first, second):
    repo_type, repo = db.execute(
        "SELECT repository_type,repository_id FROM job_scoped_grants WHERE attempt_id=?",
        (first["attempt_id"],),
    ).fetchone()
    second_repo = db.execute(
        "SELECT repository_id FROM job_scoped_grants WHERE attempt_id=?", (second["attempt_id"],)
    ).fetchone()[0]
    checkpoint = {"repository_type": repo_type, "repository_id": repo, "commit_sha": examples.SHA}
    with db:
        _message(db, first, kind="resolved", ordinal=0, payload_json=_json(checkpoint))
        _message(
            db, first, kind="checkpoint", ordinal=0, payload_json=_json({"checkpoint": checkpoint})
        )
        _message(
            db,
            second,
            kind="checkpoint",
            payload_json=_json(
                {
                    "checkpoint": checkpoint
                    | {"repository_id": second_repo, "publication_id": examples.PUBLICATION}
                }
            ),
        )
    for fields in (
        {
            "kind": "checkpoint",
            "ordinal": 0,
            "payload_json": _json({"checkpoint": checkpoint | {"repository_id": second_repo}}),
        },
        {
            "kind": "outcome",
            "payload_json": _json(
                {
                    "envelope": {
                        "data": {"repositories": [checkpoint | {"repository_id": second_repo}]}
                    }
                }
            ),
        },
    ):
        with pytest.raises(sqlite3.IntegrityError), db:
            _message(db, first, **fields)
    with pytest.raises(sqlite3.IntegrityError), db:
        _message(
            db,
            second,
            kind="checkpoint",
            payload_json=_json(
                {
                    "checkpoint": checkpoint
                    | {"repository_id": second_repo, "publication_id": "0" * 32}
                }
            ),
        )


def _return_global(db, first, second, pending):
    with db:
        db.execute("UPDATE execution_control SET mode='draining'")
        _message(db, first)
        _incarnation(db, 6, "controller")
        db.execute("UPDATE execution_control SET mode='paused',current_incarnation_id=?", (_id(6),))
        assert db.execute("SELECT held FROM archive_handover_hold").fetchone() == (1,)
        assert db.execute("SELECT COUNT(*) FROM active_scoped_job_grants").fetchone() == (0,)
        with pytest.raises(sqlite3.IntegrityError):
            _message(db, first)
        with pytest.raises(sqlite3.IntegrityError, match="handover hold requires"):
            db.execute("UPDATE archive_handover_hold SET held=0")
        with pytest.raises(sqlite3.IntegrityError, match="drained selected owner"):
            db.execute(_GLOBAL)
        db.execute(
            "UPDATE job_attempts SET state='stopping',state_version=state_version+1 "
            "WHERE attempt_id=?",
            (second["attempt_id"],),
        )
        for previous in (first, second):
            _stop_proof(db, previous)
            db.execute(
                "UPDATE job_attempts SET state='stopped',state_version=state_version+1 "
                "WHERE attempt_id=?",
                (previous["attempt_id"],),
            )
        with pytest.raises(sqlite3.IntegrityError, match="drained selected owner"):
            db.execute(_HANDOVER)
        db.execute(_GLOBAL)
        assert db.execute("SELECT held FROM archive_handover_hold").fetchone() == (1,)
        with pytest.raises(sqlite3.IntegrityError, match="handover admission held"):
            db.execute("UPDATE execution_control SET mode='running'")
        db.execute("UPDATE archive_handover_hold SET held=0")
        db.execute("UPDATE execution_control SET mode='running'")
        original = _begin(db, pending, 4, grant=False)
        _started(db, original)
        with pytest.raises(sqlite3.IntegrityError):
            _message(db, first)
        assert db.execute("SELECT COUNT(*) FROM active_scoped_job_grants").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM job_scoped_grants").fetchone() == (2,)


def test_restore_preserves_prior_scoped_mode_without_reopening_dispatch(tmp_path):
    data, jobs = _admitted(tmp_path)
    path = tmp_path / "database/read-index.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        _activate(db, mode="paused")
        db.execute("UPDATE archive_handover_hold SET held=1,delivery_digest=?", ("d" * 64,))
        db.execute(_HANDOVER)
        db.execute("UPDATE archive_handover_hold SET held=0")
        previous = db.execute("SELECT * FROM archive_execution_mode").fetchone()
    config = bootstrap(tmp_path)
    source = tmp_path / "scoped-source"
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        snapshot(index, config, selection(data), source)
    _hold_restore(data, source)
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("SELECT * FROM archive_execution_mode").fetchone() == previous
        assert db.execute(
            "SELECT COUNT(*) FROM database_restores WHERE state='held'"
        ).fetchone() == (1,)
        state = db.execute(
            "SELECT execution_id,current_incarnation_id,mode FROM execution_control"
        ).fetchone()
        assert db.execute("SELECT delivery_digest FROM archive_handover_hold").fetchone() == (
            "d" * 64,
        )
        with pytest.raises(sqlite3.IntegrityError, match="handover hold requires"):
            db.execute("UPDATE archive_handover_hold SET delivery_digest=NULL")
        assert previous is not None
        assert state is not None
        assert state[0] != previous[2]
        assert state[1] != previous[3]
        assert state[2] == "paused"
        assert {row[0] for row in db.execute("SELECT job_id FROM jobs")} == set(jobs)
        with pytest.raises(sqlite3.IntegrityError, match="handover admission held"):
            db.execute("INSERT INTO jobs DEFAULT VALUES")
        with pytest.raises(sqlite3.IntegrityError, match="handover hold requires"):
            db.execute("UPDATE archive_handover_hold SET held=1")
        with pytest.raises(sqlite3.IntegrityError, match="drained selected owner"):
            db.execute(_GLOBAL)
