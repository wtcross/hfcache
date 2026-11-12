"""INV-025: native SQLite claim seals, exact messages and stopped-owner fences."""

import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

import hfcache.read_database as database
from hfcache.job_attempt_schema import (
    JOB_ATTEMPT_SCHEMA,
    MAX_ACK_BYTES,
    MAX_CHECKPOINT_BYTES,
    MAX_MESSAGE_BYTES,
    MAX_METADATA_BYTES,
)
from hfcache.read_database import DATABASE_NAME, Migration, ReadIndex
from hfcache.reporting import Envelope, EnvelopeProblem, RepositoryRunResult
from hfcache.server_config import ReadIndexConfig
from tests.fixtures import examples
from tests.unit.test_job_schema import (
    FIRST_FIVE,
    NOW,
    _admit,
    _binding,
    _event,
    _item,
    _json,
    _pending,
    _specification,
)

LATER = "2026-11-11T10:01:00.000000Z"
SIXTH = "5a081e61d1f184a9ffcea0140b3fb3c9b34620498cc4d92005a5e4e09849a8b4"
TABLES = (
    "execution_incarnations",
    "execution_epochs",
    "execution_control",
    "job_attempts",
    "job_attempt_seals",
    "job_worker_messages",
    "job_stop_evidence",
    "job_attempt_results",
    "job_attempt_transactions",
    "job_attempt_checkpoints",
)


def _id(number):
    return f"{number:032x}"


def _digest(body):
    return hashlib.sha256(body.encode()).hexdigest()


@pytest.fixture
def db(tmp_path, monkeypatch):
    settings = ReadIndexConfig.model_validate(
        {
            "profile": "indexed",
            "directory": str(tmp_path / "database"),
        }
    )
    monkeypatch.setattr(
        database, "MIGRATIONS", (*database.MIGRATIONS[:6], Migration(JOB_ATTEMPT_SCHEMA))
    )
    with ReadIndex(settings, archive_root=tmp_path / "archive", archive_id=examples.ARCHIVE_ID):
        pass
    with closing(
        sqlite3.connect(tmp_path / "database" / DATABASE_NAME, isolation_level=None)
    ) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO product_policies VALUES(1,'hardlink',3,100,10,'{}','{}','{}')")
        conn.execute("INSERT INTO configuration_owner VALUES(1,?,1,?)", ("a" * 64, NOW))
        conn.execute("INSERT INTO repositories VALUES(1,'model','org/name','org/name')")
        conn.execute("INSERT INTO library_versions VALUES(1,1,'main',1,0,0)")
        conn.execute("INSERT INTO library_tags VALUES(1,1,'initial','initial')")
        conn.execute("INSERT INTO library_dependencies VALUES(1,1,0,'org/dependency')")
        conn.execute("INSERT INTO library_heads VALUES(1,1)")
        conn.commit()
        yield conn
        conn.rollback()


def _insert(db, table, values):
    db.execute(
        "INSERT INTO "
        + table
        + "("
        + ",".join(values)
        + ") VALUES("
        + ",".join("?" for _ in values)
        + ")",
        tuple(values.values()),
    )


def _all(db):
    names = [row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")]
    return {
        name: sorted(db.execute('SELECT * FROM "' + name + '"').fetchall(), key=repr)
        for name in names
    }


def _refuse(db, action):
    before = _all(db)
    db.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.IntegrityError):  # noqa: PT012 - deferred native COMMIT failure
            action()
            db.commit()
    finally:
        db.rollback()
    assert _all(db) == before


def _incarnation(db, number, role, **changes):
    controller_id = db.execute("SELECT controller_id FROM controller").fetchone()[0]
    row = {
        "incarnation_id": _id(number),
        "controller_id": controller_id,
        "role": role,
        "uid": 1000,
        "pid": 1000 + number,
        "boot_id": examples.ARCHIVE_ID,
        "start_ticks": 12345,
        "session_id": 1000,
        "process_group": 1000,
        "registered_at": NOW,
    } | changes
    _insert(db, "execution_incarnations", row)
    return row


def _activate(db, mode="running"):
    for number, role in ((1, "controller"), (2, "writer"), (3, "verifier")):
        _incarnation(db, number, role)
    db.execute("UPDATE execution_control SET current_incarnation_id=?,mode=?", (_id(1), mode))


def _claim(  # noqa: PLR0913 - independent claim-boundary fixture dimensions
    db, number=1, *, command="sync", count=1, missing=None, commit=True, **changes
):
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if command == "verify":
        specification = _json(
            {
                "schema_version": 1,
                "namespace": "jobs-v1",
                "command": "verify",
                "request": {"revision": "model:org/name@" + examples.SHA},
                "entries": [],
            }
        )
        job_id, specification = _pending(
            db, number, command=command, item_count=0, specification=specification
        )
        _specification(db, job_id, specification)
        _binding(db, job_id, key_digest=f"{number:064x}")
        _event(db, job_id)
    elif count == 2:
        db.execute("INSERT INTO repositories VALUES(2,'dataset','org/name','org/name')")
        db.execute("INSERT INTO library_versions VALUES(2,1,'main',1,0,1)")
        db.execute("INSERT INTO library_heads VALUES(2,1)")
        specification = {
            "schema_version": 1,
            "namespace": "jobs-v1",
            "command": "sync",
            "entries": [
                {
                    "version": 1,
                    "repository": {
                        "type": repository_type,
                        "id": "org/name",
                        "revision": "main",
                        "enabled": True,
                        "tags": ["initial"] if repository_type == "model" else [],
                        "declared_dependencies": ["org/dependency"]
                        if repository_type == "model"
                        else [],
                    },
                }
                for repository_type in ("model", "dataset")
            ],
        }
        job_id, specification = _pending(
            db, number, item_count=2, specification=_json(specification)
        )
        _specification(db, job_id, specification)
        _item(db, job_id)
        _item(db, job_id, ordinal=1, repository_key=2)
        _binding(db, job_id, key_digest=f"{number:064x}")
        _event(db, job_id)
    else:
        job_id = _admit(db, number, command=command, item_count=1 if command == "sync" else 0)
    execution, epoch, controller_incarnation = db.execute(
        "SELECT execution_id,claim_epoch,current_incarnation_id FROM execution_control"
    ).fetchone()
    controller_id, digest = db.execute(
        "SELECT c.controller_id,j.intent_digest FROM controller c,jobs j WHERE j.job_id=?",
        (job_id,),
    ).fetchone()
    metadata = _json(
        {"schema_version": 1, "entries": [{"type": "model", "id": "org/name", "version": 1}]}
    )
    row = {
        "attempt_id": _id(100 + number),
        "job_id": job_id,
        "command": command,
        "attempt_number": 1,
        "execution_id": execution,
        "epoch": epoch + 1,
        "controller_id": controller_id,
        "controller_incarnation_id": controller_incarnation,
        "worker_incarnation_id": _id(3 if command == "verify" else 2),
        "target_id": "default",
        "archive_id": examples.ARCHIVE_ID,
        "specification_digest": digest,
        "domain_run_id": _id(200 + number),
        "config_fingerprint": "d" * 64,
        "token_digest": "e" * 64,
        "metadata_json": None if command == "verify" else metadata,
        "metadata_digest": None if command == "verify" else _digest(metadata),
        "metadata_observed_at": None if command == "verify" else NOW,
        "state": "claimed",
        "state_version": 1,
        "last_sequence": 0,
        "heartbeat_sequence": 0,
        "heartbeat_at": NOW,
        "lease_deadline": LATER,
        "created_at": NOW,
        "claim_sealed": 0,
    } | changes
    _insert(db, "job_attempts", row)
    if missing != "epoch":
        db.execute("UPDATE execution_control SET claim_epoch=claim_epoch+1")
    if missing != "job-running":
        db.execute(
            "UPDATE jobs SET state='running',state_version=state_version+1 WHERE job_id=?",
            (job_id,),
        )
    if missing != "event":
        event = _json(
            {
                "schema_version": 1,
                "job_id": job_id,
                "sequence": 2,
                "kind": "attempt",
                "at": NOW,
                "data": {"attempt_id": row["attempt_id"], "epoch": row["epoch"]},
            }
        )
        _event(db, job_id, 2, "attempt", event=event)
    if missing != "seal":
        db.execute("INSERT INTO job_attempt_seals VALUES(?,1)", (row["attempt_id"],))
    if commit:
        db.commit()
    return row


def _message(db, attempt, *, sequence=None, kind="heartbeat", ordinal=None, **changes):
    if sequence is None:
        sequence = (
            db.execute(
                "SELECT last_sequence FROM job_attempts WHERE attempt_id=?",
                (attempt["attempt_id"],),
            ).fetchone()[0]
            + 1
        )
    payload = _json({"kind": kind, "ordinal": ordinal})
    row = {
        "message_id": _id(1000 + attempt["epoch"] * 100 + sequence),
        "attempt_id": attempt["attempt_id"],
        "sequence": sequence,
        "job_id": attempt["job_id"],
        "execution_id": attempt["execution_id"],
        "epoch": attempt["epoch"],
        "worker_incarnation_id": attempt["worker_incarnation_id"],
        "target_id": "default",
        "archive_id": examples.ARCHIVE_ID,
        "item_ordinal": ordinal,
        "kind": kind,
        "payload_digest": _digest(payload),
        "payload_json": payload,
        "ack_json": _json({"sequence": sequence, "accepted": True}),
        "received_at": NOW,
    } | changes
    _insert(db, "job_worker_messages", row)
    return row


def _started(db, attempt):
    message = _message(db, attempt, kind="started")
    db.execute(
        "UPDATE job_attempts SET state='running',state_version=state_version+1 WHERE attempt_id=?",
        (attempt["attempt_id"],),
    )
    return message


def _checkpoint(db, attempt, message, phase, *, ordinal=0, **changes):
    row = {
        "checkpoint_id": _id(10000 + message["sequence"] * 100 + (ordinal or 0)),
        "message_id": message["message_id"],
        "attempt_id": attempt["attempt_id"],
        "sequence": message["sequence"],
        "job_id": attempt["job_id"],
        "ordinal": ordinal,
        "phase": phase,
        "commit_sha": examples.SHA,
        "publication_id": None,
        "manifest_digest": None,
        "transaction_id": None,
        "retained": 0,
        "evidence_json": _json({"source": "owned native evidence fixture"}),
    } | changes
    _insert(db, "job_attempt_checkpoints", row)
    return row


def _resolve(db, attempt, ordinal=0):
    message = _message(db, attempt, kind="resolved", ordinal=ordinal)
    db.execute(
        "UPDATE job_items SET state='resolving',commit_sha=? WHERE job_id=? AND ordinal=?",
        (examples.SHA, attempt["job_id"], ordinal),
    )
    _checkpoint(db, attempt, message, "resolving", ordinal=ordinal)
    return message


def _phase(db, attempt, phase, *, ordinal=0, retained=False, **evidence):
    message = _message(db, attempt, kind="checkpoint", ordinal=ordinal)
    changes = {}
    if phase in {"prepared", "publishing", "reconciling", "succeeded"}:
        changes = {
            "publication_id": examples.PUBLICATION,
            "manifest_digest": examples.MANIFEST_DIGEST,
            "transaction_id": None if retained else examples.TRANSACTION,
            "retained": int(retained),
        }
    checkpoint = _checkpoint(db, attempt, message, phase, ordinal=ordinal, **(changes | evidence))
    db.execute(
        "UPDATE job_items SET state=? WHERE job_id=? AND ordinal=?",
        (phase, attempt["job_id"], ordinal),
    )
    return checkpoint


def _stop_proof(db, attempt, **changes):
    row = {
        "attempt_id": attempt["attempt_id"],
        "worker_incarnation_id": attempt["worker_incarnation_id"],
        "controller_incarnation_id": db.execute(
            "SELECT current_incarnation_id FROM execution_control"
        ).fetchone()[0],
        "observed_at": LATER,
        "proof_digest": "f" * 64,
        "proof_json": _json({"kernel_exit_observed": True, "descendants": []}),
        "descendants_stopped": 1,
    } | changes
    _insert(db, "job_stop_evidence", row)
    return row


def _result(db, attempt, *, failed=False, repositories=None, preflight=False):
    _message(db, attempt, kind="outcome")
    envelope = Envelope(
        command="verify --revision" if attempt["command"] == "verify" else attempt["command"],
        completed_at=LATER,
        started_at=NOW,
        run_id=attempt["domain_run_id"],
        outcome="failed" if failed else "success",
        exit_code=30 if failed else 0,
        errors=(EnvelopeProblem(code="HFSYN001", message="owned failure"),) if failed else (),
        data={} if preflight else {"repositories": repositories or []},
    )
    body = envelope.to_json()
    row = {
        "attempt_id": attempt["attempt_id"],
        "result": body,
        "digest": _digest(body),
        "byte_count": len(body.encode()),
        "domain_run_id": attempt["domain_run_id"],
        "exit_code": envelope.exit_code,
    }
    _insert(db, "job_attempt_results", row)
    return row


def _latest_message(db):
    cursor = db.execute("SELECT * FROM job_worker_messages ORDER BY sequence DESC LIMIT 1")
    return dict(zip((column[0] for column in cursor.description), cursor.fetchone(), strict=True))


def _finish(db, attempt, result):
    state = "succeeded" if result["exit_code"] == 0 else "failed"
    db.execute(
        "INSERT INTO job_results VALUES(?,?,?,?)",
        (attempt["job_id"], result["result"], result["digest"], result["byte_count"]),
    )
    summary = _json(
        {
            "state": state,
            "completed_at": LATER,
            "domain_run_id": attempt["domain_run_id"],
            "exit_code": result["exit_code"],
            "result_digest": result["digest"],
        }
    )
    db.execute(
        "UPDATE jobs SET state=?,state_version=state_version+1,terminal_at=?,terminal_summary=? "
        "WHERE job_id=?",
        (state, LATER, summary, attempt["job_id"]),
    )
    db.execute(
        "UPDATE job_attempts SET state=?,state_version=state_version+1 WHERE attempt_id=?",
        (state, attempt["attempt_id"]),
    )


def test_seventh_migration_preserves_all_six_accepted_checksums_and_initial_pause(db):
    expected = (*FIRST_FIVE, SIXTH)
    assert tuple(migration.checksum for migration in database.MIGRATIONS[:6]) == expected
    assert db.execute(
        "SELECT version,checksum FROM read_index_schema ORDER BY version"
    ).fetchall() == [*enumerate(expected, 1), (7, Migration(JOB_ATTEMPT_SCHEMA).checksum)]
    assert db.execute(
        "SELECT current_incarnation_id,claim_epoch,mode FROM execution_control"
    ).fetchall() == [(None, 0, "paused")]
    assert db.execute("SELECT reason FROM execution_epochs").fetchall() == [("initial",)]
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("mode", ["paused", "draining"])
def test_claim_never_implicitly_resumes_a_paused_or_draining_controller(db, mode):
    _activate(db, mode)
    _refuse(db, lambda: _claim(db, commit=False))


@pytest.mark.parametrize("missing", ["epoch", "job-running", "event", "seal"])
def test_native_commit_refuses_every_incomplete_claim_and_rolls_back_admission_too(db, missing):
    _activate(db)
    _refuse(db, lambda: _claim(db, missing=missing, commit=False))


def test_complete_claim_is_permanent_and_binds_one_operational_scope(db):
    _activate(db)
    attempt = _claim(db)
    assert db.execute(
        "SELECT state,state_version,last_sequence,claim_sealed FROM job_attempts"
    ).fetchall() == [("claimed", 1, 0, 1)]
    assert db.execute("SELECT state,event_sequence FROM jobs").fetchall() == [("running", 2)]
    assert db.execute("SELECT claim_epoch FROM execution_control").fetchone() == (1,)
    assert db.execute(
        "SELECT domain_run_id,config_fingerprint,token_digest FROM job_attempts"
    ).fetchone() == (attempt["domain_run_id"], "d" * 64, "e" * 64)
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize(
    "change",
    [
        {"uid": -1},
        {"pid": 0},
        {"start_ticks": 0},
        {"session_id": _id(10)},
        {"process_group": 0},
        {"boot_id": examples.ARCHIVE_ID.upper()},
    ],
)
def test_physical_incarnation_uses_bounded_kernel_identity_shapes(db, change):
    _refuse(db, lambda: _incarnation(db, 1, "controller", **change))


def test_repeated_physical_identity_cannot_mint_a_second_incarnation(db):
    first = _incarnation(db, 1, "controller")
    _refuse(db, lambda: _insert(db, "execution_incarnations", first | {"incarnation_id": _id(2)}))


@pytest.mark.parametrize("command", ["diagnostics", "repair"])
def test_admitted_vocabulary_does_not_grant_an_unimplemented_worker_command(db, command):
    _activate(db)
    _refuse(db, lambda: _claim(db, command=command, commit=False))


@pytest.mark.parametrize("state", ["claimed", "running", "stopping", "uncertain"])
def test_every_live_or_uncertain_attempt_excludes_another_workflow_even_after_lease_deadline(
    db, state
):
    _activate(db)
    attempt = _claim(db)
    if state in {"running", "stopping"}:
        _started(db, attempt)
    if state in {"stopping", "uncertain"}:
        db.execute("UPDATE job_attempts SET state=?,state_version=state_version+1", (state,))
    # Claim checks do not compare the clock; a very old deadline grants nothing.
    _refuse(db, lambda: _claim(db, 2, command="verify", commit=False))


@pytest.mark.parametrize(
    "change",
    [
        {"worker_incarnation_id": _id(3)},
        {"attempt_number": 2},
        {"epoch": 2},
        {"state": "running"},
        {"state_version": 2},
        {"last_sequence": 1},
        {"claim_sealed": 1},
        {"target_id": "other"},
        {"archive_id": "00000000-0000-0000-0000-000000000001"},
        {"specification_digest": "b" * 64},
        {"metadata_digest": None},
        {"metadata_json": "[]"},
        {"metadata_observed_at": None},
        {"token_digest": "not-a-digest"},
    ],
)
def test_claim_cannot_change_role_scope_identity_or_initial_state(db, change):
    _activate(db)
    _refuse(db, lambda: _claim(db, commit=False, **change))


def test_claim_epoch_cannot_advance_without_a_pending_attempt_or_reset_after_claim(db):
    _activate(db)
    _refuse(db, lambda: db.execute("UPDATE execution_control SET claim_epoch=1"))
    _claim(db)
    for value in (0, 2):
        _refuse(
            db,
            lambda value=value: db.execute("UPDATE execution_control SET claim_epoch=?", (value,)),
        )


def test_start_and_state_versions_cannot_be_invented_without_acknowledged_messages(db):
    _activate(db)
    attempt = _claim(db)
    _refuse(db, lambda: db.execute("UPDATE job_attempts SET state='running',state_version=2"))
    _message(db, attempt, kind="started")
    _refuse(db, lambda: db.execute("UPDATE job_attempts SET state='running',state_version=1"))
    db.execute("UPDATE job_attempts SET state='running',state_version=2")
    _refuse(db, lambda: db.execute("UPDATE job_attempts SET state_version=3"))


def test_same_job_cannot_get_another_attempt_even_after_kernel_stop_proof(db):
    _activate(db)
    attempt = _claim(db)
    _stop_proof(db, attempt)
    db.execute("UPDATE job_attempts SET state='stopped',state_version=state_version+1")
    _refuse(
        db, lambda: db.execute("INSERT OR REPLACE INTO job_attempts SELECT * FROM job_attempts")
    )
    assert db.execute("SELECT state FROM job_attempts").fetchone() == ("stopped",)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("execution_id", _id(99)),
        ("worker_incarnation_id", _id(3)),
        ("domain_run_id", _id(99)),
        ("config_fingerprint", "b" * 64),
        ("token_digest", "b" * 64),
        ("metadata_json", '{"entries":[]}'),
        ("metadata_digest", "b" * 64),
        ("metadata_observed_at", LATER),
        ("specification_digest", "b" * 64),
    ],
)
def test_claimed_identity_and_complete_metadata_are_immutable(db, column, value):
    _activate(db)
    _claim(db)
    _refuse(db, lambda: db.execute("UPDATE job_attempts SET " + column + "=?", (value,)))


def test_native_duplicate_keeps_original_ack_and_acceptance_marker_without_a_second_transition(db):
    _activate(db)
    attempt = _claim(db)
    first = _started(db, attempt)
    original = _all(db)
    duplicate = first | {
        "message_id": _id(9999),
        "ack_json": '{"replacement":true}',
        "received_at": LATER,
    }
    _insert(db, "job_worker_messages", duplicate)
    assert _all(db) == original
    assert db.execute(
        "SELECT COUNT(*) FROM job_worker_messages WHERE message_id=?", (_id(9999),)
    ).fetchone() == (0,)
    assert db.execute("SELECT ack_json FROM job_worker_messages").fetchone() == (first["ack_json"],)
    # OR REPLACE cannot turn an exact transport retry into evidence replacement.
    columns = ",".join(duplicate)
    db.execute(
        "INSERT OR REPLACE INTO job_worker_messages("
        + columns
        + ") VALUES("
        + ",".join("?" for _ in duplicate)
        + ")",
        tuple(duplicate.values()),
    )
    assert _all(db) == original


@pytest.mark.parametrize(
    "change",
    [
        {"sequence": 3},
        {"epoch": 2},
        {"execution_id": _id(99)},
        {"job_id": _id(99)},
        {"worker_incarnation_id": _id(3)},
        {"archive_id": "00000000-0000-0000-0000-000000000001"},
        {"target_id": "other"},
        {"item_ordinal": 99},
        {"kind": "kernel_stopped"},
        {"payload_json": '{"token":"raw-capability"}'},
        {"payload_json": '{"capability":"raw-token"}'},
    ],
)
def test_new_messages_require_current_sealed_scope_and_exact_next_sequence(db, change):
    _activate(db)
    attempt = _claim(db)
    _refuse(db, lambda: _message(db, attempt, **change))


def test_conflicting_duplicate_and_reused_marker_never_advance_sequence(db):
    _activate(db)
    attempt = _claim(db)
    first = _message(db, attempt)
    _refuse(db, lambda: _insert(db, "job_worker_messages", first | {"payload_digest": "b" * 64}))
    _refuse(db, lambda: _message(db, attempt, message_id=first["message_id"]))
    _refuse(db, lambda: db.execute("UPDATE job_attempts SET last_sequence=last_sequence+1"))


@pytest.mark.parametrize("field", ["metadata", "payload", "ack", "checkpoint"])
def test_raw_evidence_limits_measure_utf8_bytes_and_rollback_the_complete_unit(db, field):
    _activate(db)
    if field == "metadata":
        huge = _json({"label": "x" * MAX_METADATA_BYTES})
        _refuse(
            db, lambda: _claim(db, commit=False, metadata_json=huge, metadata_digest=_digest(huge))
        )
        return
    attempt = _claim(db)
    if field == "payload":
        huge = _json({"payload": "x" * MAX_MESSAGE_BYTES})
        _refuse(db, lambda: _message(db, attempt, payload_json=huge, payload_digest=_digest(huge)))
    elif field == "ack":
        huge = _json({"label": "é" * (MAX_ACK_BYTES // 2)})
        assert len(huge) < MAX_ACK_BYTES < len(huge.encode())
        _refuse(db, lambda: _message(db, attempt, ack_json=huge))
    else:
        _started(db, attempt)
        _resolve(db, attempt)
        message = _message(db, attempt, kind="resolved", ordinal=0)
        huge = _json({"evidence": "x" * MAX_CHECKPOINT_BYTES})
        _refuse(db, lambda: _checkpoint(db, attempt, message, "resolving", evidence_json=huge))


def test_physical_controller_adoption_retains_logical_scope_and_pending_acknowledgements(db):
    _activate(db)
    attempt = _claim(db)
    first = _started(db, attempt)
    _incarnation(db, 4, "controller")
    db.execute("UPDATE execution_control SET current_incarnation_id=?,mode='draining'", (_id(4),))
    _insert(db, "job_worker_messages", first | {"message_id": _id(9999)})
    _message(db, attempt)
    assert db.execute(
        "SELECT controller_incarnation_id,last_sequence FROM job_attempts"
    ).fetchone() == (_id(1), 2)
    assert db.execute(
        "SELECT current_incarnation_id,claim_epoch FROM execution_control"
    ).fetchone() == (_id(4), 1)
    _refuse(
        db, lambda: db.execute("UPDATE execution_control SET current_incarnation_id=?", (_id(2),))
    )


def test_heartbeats_follow_accepted_messages_and_do_not_release_uncertain_ownership(db):
    _activate(db)
    attempt = _claim(db)
    _refuse(
        db,
        lambda: db.execute(
            "UPDATE job_attempts SET heartbeat_sequence=1,heartbeat_at=?,lease_deadline=?",
            (LATER, LATER),
        ),
    )
    _message(db, attempt)
    db.execute(
        "UPDATE job_attempts SET heartbeat_sequence=1,heartbeat_at=?,lease_deadline=?",
        (LATER, LATER),
    )
    _refuse(
        db,
        lambda: db.execute(
            "UPDATE job_attempts SET heartbeat_sequence=1,heartbeat_at=?,lease_deadline=?",
            (LATER, LATER),
        ),
    )
    db.execute("UPDATE job_attempts SET state='uncertain',state_version=state_version+1")
    _message(db, attempt)
    _refuse(
        db,
        lambda: db.execute("UPDATE job_attempts SET state='running',state_version=state_version+1"),
    )
    _refuse(db, lambda: _claim(db, 2, commit=False))


def test_stop_requires_scoped_controller_fact_and_cannot_be_asserted_by_worker(db):
    _activate(db)
    attempt = _claim(db)
    _incarnation(db, 4, "writer")
    _refuse(
        db,
        lambda: db.execute("UPDATE job_attempts SET state='stopped',state_version=state_version+1"),
    )
    _refuse(db, lambda: _stop_proof(db, attempt, worker_incarnation_id=_id(4)))
    _refuse(db, lambda: _stop_proof(db, attempt, controller_incarnation_id=_id(2)))
    _refuse(db, lambda: _stop_proof(db, attempt, descendants_stopped=0))
    _refuse(db, lambda: _message(db, attempt, kind="stopped"))
    _stop_proof(db, attempt)
    db.execute("UPDATE job_attempts SET state='stopped',state_version=state_version+1")
    _refuse(db, lambda: _message(db, attempt))
    _refuse(
        db,
        lambda: db.execute("UPDATE job_attempts SET state='running',state_version=state_version+1"),
    )


@pytest.mark.parametrize("command", ["plan", "verify"])
def test_plan_and_revision_verifier_claim_zero_execution_items_with_separate_roles(db, command):
    _activate(db)
    attempt = _claim(db, command=command)
    _started(db, attempt)
    assert db.execute("SELECT COUNT(*) FROM job_items").fetchone() == (0,)
    if command == "verify":
        assert (
            attempt["metadata_json"]
            is attempt["metadata_digest"]
            is attempt["metadata_observed_at"]
            is None
        )
        message = _message(db, attempt, kind="checkpoint")
        checkpoint = _checkpoint(
            db,
            attempt,
            message,
            "verifying",
            ordinal=None,
            publication_id=examples.PUBLICATION,
            manifest_digest=examples.MANIFEST_DIGEST,
        )
        assert checkpoint["ordinal"] is None
        _refuse(
            db,
            lambda: _checkpoint(
                db,
                attempt,
                message,
                "verifying",
                ordinal=None,
                checkpoint_id=_id(9999),
                commit_sha=examples.OTHER_SHA,
                publication_id=examples.PUBLICATION,
                manifest_digest=examples.MANIFEST_DIGEST,
            ),
        )
    else:
        message = _message(db, attempt, kind="checkpoint")
        _refuse(
            db,
            lambda: _checkpoint(
                db,
                attempt,
                message,
                "verifying",
                ordinal=None,
                publication_id=examples.PUBLICATION,
                manifest_digest=examples.MANIFEST_DIGEST,
            ),
        )


def test_sync_resolution_is_once_sha_and_retained_path_has_no_fabricated_transfer(db):
    _activate(db)
    attempt = _claim(db)
    _started(db, attempt)
    _resolve(db, attempt)
    _refuse(db, lambda: db.execute("UPDATE job_items SET commit_sha=?", (examples.OTHER_SHA,)))
    _refuse(db, lambda: db.execute("UPDATE job_items SET state='reconciling'"))
    _phase(db, attempt, "reconciling", retained=True)
    assert db.execute("SELECT state,commit_sha FROM job_items").fetchone() == (
        "reconciling",
        examples.SHA,
    )
    assert db.execute(
        "SELECT phase,retained FROM job_attempt_checkpoints ORDER BY sequence"
    ).fetchall() == [("resolving", 0), ("reconciling", 1)]


def test_nonnumeric_job_identity_keeps_complete_claim_checkpoint_outcome_graph_valid(db):
    _activate(db)
    attempt = _claim(db, number=0xABCDEF)
    assert not attempt["job_id"].isdecimal()
    _started(db, attempt)
    _resolve(db, attempt)
    _phase(db, attempt, "reconciling", retained=True)
    repositories = [
        RepositoryRunResult(
            repository_type="model",
            repository_id="org/name",
            requested_revision="main",
            resolved_commit_sha=examples.SHA,
            publication_id=examples.PUBLICATION,
            status="skipped",
        ).to_payload()
    ]
    result = _result(db, attempt, repositories=repositories)
    _checkpoint(
        db,
        attempt,
        _latest_message(db),
        "succeeded",
        retained=1,
        publication_id=examples.PUBLICATION,
        manifest_digest=examples.MANIFEST_DIGEST,
    )
    db.execute("UPDATE job_items SET state='succeeded' WHERE job_id=?", (attempt["job_id"],))
    _finish(db, attempt, result)
    db.commit()
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert db.execute("SELECT state FROM jobs WHERE job_id=?", (attempt["job_id"],)).fetchone() == (
        "succeeded",
    )


def test_failed_stop_on_error_can_classify_unstarted_missing_sibling_without_fake_sha(db):
    _activate(db)
    attempt = _claim(db, count=2)
    _started(db, attempt)
    repositories = [
        RepositoryRunResult(
            repository_type="model",
            repository_id="org/name",
            requested_revision="main",
            status="failed",
            errors=("HFSYN001",),
        ).to_payload()
    ]
    result = _result(db, attempt, failed=True, repositories=repositories)
    message = _latest_message(db)
    for ordinal in (0, 1):
        _checkpoint(db, attempt, message, "failed", ordinal=ordinal, commit_sha=None)
        db.execute(
            "UPDATE job_items SET state='failed' WHERE job_id=? AND ordinal=?",
            (attempt["job_id"], ordinal),
        )
    _finish(db, attempt, result)
    db.commit()
    assert db.execute("SELECT state,commit_sha FROM job_items ORDER BY ordinal").fetchall() == [
        ("failed", None),
        ("failed", None),
    ]
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_prepared_publishing_and_reconciling_require_exact_immutable_publication_evidence(db):
    _activate(db)
    attempt = _claim(db)
    _started(db, attempt)
    _resolve(db, attempt)
    _phase(db, attempt, "transferring")
    _refuse(db, lambda: db.execute("UPDATE job_items SET state='prepared'"))
    _message(db, attempt, kind="transaction")
    db.execute(
        "INSERT INTO job_attempt_transactions VALUES(?,?)",
        (attempt["attempt_id"], examples.TRANSACTION),
    )
    _phase(db, attempt, "prepared")
    _refuse(db, lambda: db.execute("UPDATE job_items SET state='publishing'"))
    _phase(db, attempt, "publishing")
    _phase(db, attempt, "reconciling")
    message = _message(db, attempt, kind="checkpoint", ordinal=0)
    _refuse(
        db,
        lambda: _checkpoint(
            db,
            attempt,
            message,
            "reconciling",
            publication_id=examples.REPLACEMENT,
            manifest_digest=examples.MANIFEST_DIGEST,
            transaction_id=examples.TRANSACTION,
        ),
    )


@pytest.mark.parametrize("command", ["plan", "verify"])
@pytest.mark.parametrize("failed", [False, True])
def test_attempt_terminal_release_requires_matching_observed_and_final_domain_result(
    db, command, failed
):
    _activate(db)
    attempt = _claim(db, command=command)
    _started(db, attempt)
    if command == "verify":
        message = _message(db, attempt, kind="checkpoint")
        _checkpoint(
            db,
            attempt,
            message,
            "verifying",
            ordinal=None,
            publication_id=examples.PUBLICATION,
            manifest_digest=examples.MANIFEST_DIGEST,
        )
    _refuse(
        db,
        lambda: db.execute(
            "UPDATE job_attempts SET state=?,state_version=state_version+1",
            ("failed" if failed else "succeeded",),
        ),
    )
    result = _result(db, attempt, failed=failed)
    _refuse(
        db,
        lambda: db.execute(
            "UPDATE job_attempts SET state=?,state_version=state_version+1",
            ("failed" if failed else "succeeded",),
        ),
    )
    _finish(db, attempt, result)
    assert db.execute("SELECT state FROM job_attempts").fetchone() == (
        "failed" if failed else "succeeded",
    )
    _refuse(db, lambda: _message(db, attempt))


def test_failed_prepared_outcome_is_observable_without_releasing_ownership(db):
    _activate(db)
    attempt = _claim(db)
    _started(db, attempt)
    _resolve(db, attempt)
    _phase(db, attempt, "transferring")
    _message(db, attempt, kind="transaction")
    db.execute(
        "INSERT INTO job_attempt_transactions VALUES(?,?)",
        (attempt["attempt_id"], examples.TRANSACTION),
    )
    _phase(db, attempt, "prepared")
    result = _result(db, attempt, failed=True)
    db.execute("UPDATE job_attempts SET state='uncertain',state_version=state_version+1")
    assert db.execute("SELECT digest FROM job_attempt_results").fetchone() == (result["digest"],)
    _refuse(db, lambda: _finish(db, attempt, result))
    _refuse(db, lambda: _claim(db, 2, command="verify", commit=False))


def test_whole_command_preflight_failure_preserves_no_sha_and_no_fake_resolving_phase(db):
    _activate(db)
    attempt = _claim(db)
    _started(db, attempt)
    result = _result(db, attempt, failed=True, preflight=True)
    message = _latest_message(db)
    _checkpoint(db, attempt, message, "failed", commit_sha=None)
    db.execute("UPDATE job_items SET state='failed' WHERE job_id=?", (attempt["job_id"],))
    _finish(db, attempt, result)
    assert db.execute("SELECT state,commit_sha FROM job_items").fetchall() == [("failed", None)]
    assert db.execute("SELECT phase,commit_sha FROM job_attempt_checkpoints").fetchall() == [
        ("failed", None)
    ]
    assert json.loads(db.execute("SELECT result FROM job_results").fetchone()[0])["data"] == {}


def test_successful_command_cannot_fabricate_a_preflight_failure_or_unknown_sha_checkpoint(db):
    _activate(db)
    attempt = _claim(db)
    _started(db, attempt)
    _result(db, attempt, preflight=True)
    message = _latest_message(db)
    _refuse(db, lambda: _checkpoint(db, attempt, message, "failed", commit_sha=None))
    _refuse(db, lambda: db.execute("UPDATE job_items SET state='failed'"))


def test_one_outcome_preserves_successful_same_name_sibling_and_failed_parent(db):
    _activate(db)
    attempt = _claim(db, count=2)
    _started(db, attempt)
    _resolve(db, attempt, ordinal=0)
    _phase(db, attempt, "reconciling", ordinal=0, retained=True)
    _resolve(db, attempt, ordinal=1)
    _phase(
        db,
        attempt,
        "reconciling",
        ordinal=1,
        retained=True,
        publication_id=examples.REPLACEMENT,
        manifest_digest=examples.OTHER_DIGEST,
    )
    repositories = [
        RepositoryRunResult(
            repository_type="model",
            repository_id="org/name",
            requested_revision="main",
            resolved_commit_sha=examples.SHA,
            publication_id=examples.PUBLICATION,
            status="skipped",
        ).to_payload(),
        RepositoryRunResult(
            repository_type="dataset",
            repository_id="org/name",
            requested_revision="main",
            resolved_commit_sha=examples.SHA,
            publication_id=examples.REPLACEMENT,
            status="failed",
            errors=("HFSYN001",),
        ).to_payload(),
    ]
    result = _result(db, attempt, failed=True, repositories=repositories)
    message = _latest_message(db)
    _refuse(
        db,
        lambda: _checkpoint(
            db,
            attempt,
            message,
            "failed",
            ordinal=0,
            publication_id=examples.PUBLICATION,
            manifest_digest=examples.MANIFEST_DIGEST,
        ),
    )
    _checkpoint(
        db,
        attempt,
        message,
        "succeeded",
        ordinal=0,
        retained=1,
        publication_id=examples.PUBLICATION,
        manifest_digest=examples.MANIFEST_DIGEST,
    )
    _checkpoint(
        db,
        attempt,
        message,
        "failed",
        ordinal=1,
        publication_id=examples.REPLACEMENT,
        manifest_digest=examples.OTHER_DIGEST,
    )
    db.execute(
        "UPDATE job_items SET state='succeeded' WHERE job_id=? AND ordinal=0", (attempt["job_id"],)
    )
    db.execute(
        "UPDATE job_items SET state='failed' WHERE job_id=? AND ordinal=1", (attempt["job_id"],)
    )
    _finish(db, attempt, result)
    assert db.execute("SELECT state FROM job_items ORDER BY ordinal").fetchall() == [
        ("succeeded",),
        ("failed",),
    ]
    assert db.execute("SELECT state FROM jobs").fetchone() == ("failed",)
    assert db.execute(
        "SELECT COUNT(*) FROM job_attempt_checkpoints WHERE sequence=?", (message["sequence"],)
    ).fetchone() == (2,)


def test_verifier_success_requires_exact_pre_hash_publication_checkpoint(db):
    _activate(db)
    attempt = _claim(db, command="verify")
    _started(db, attempt)
    result = _result(db, attempt)
    _refuse(db, lambda: _finish(db, attempt, result))


def test_original_logical_execution_registry_survives_unselected_restore_generation(db):
    _activate(db)
    attempt = _claim(db)
    controller = db.execute("SELECT controller_id FROM controller").fetchone()[0]
    db.execute(
        "INSERT INTO execution_epochs VALUES(?,?,?,'restore')", (_id(999), controller, LATER)
    )
    _refuse(db, lambda: db.execute("UPDATE execution_control SET execution_id=?", (_id(999),)))
    assert db.execute("SELECT execution_id FROM job_attempts").fetchone() == (
        attempt["execution_id"],
    )
    assert db.execute("SELECT COUNT(*) FROM execution_epochs").fetchone() == (2,)
    _refuse(
        db,
        lambda: db.execute(
            "DELETE FROM execution_epochs WHERE execution_id=?", (attempt["execution_id"],)
        ),
    )


@pytest.mark.parametrize("table", TABLES)
def test_permanent_execution_rows_cannot_be_deleted_or_replaced(db, table):
    _activate(db)
    attempt = _claim(db)
    _started(db, attempt)
    _resolve(db, attempt)
    _stop_proof(db, attempt)
    _message(db, attempt, kind="transaction")
    db.execute(
        "INSERT INTO job_attempt_transactions VALUES(?,?)",
        (attempt["attempt_id"], examples.TRANSACTION),
    )
    _result(db, attempt, failed=True)
    _refuse(db, lambda: db.execute("DELETE FROM " + table))
    if table == "job_worker_messages":
        _refuse(db, lambda: db.execute("UPDATE job_worker_messages SET ack_json='{}'"))
    else:
        _refuse(
            db, lambda: db.execute("INSERT OR REPLACE INTO " + table + " SELECT * FROM " + table)
        )
