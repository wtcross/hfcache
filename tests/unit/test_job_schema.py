"""Native SQLite admission seals, immutable intent and history fences (INV-025)."""

import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

import hfcache.read_database as database
from hfcache.job_contract import JOB_TRANSITIONS, ItemState, JobState
from hfcache.job_identity import JobCommand
from hfcache.job_schema import JOB_SCHEMA
from hfcache.read_database import DATABASE_NAME, ReadIndex
from hfcache.server_config import ReadIndexConfig
from tests.fixtures import examples

# This fixture deliberately executes immutable migration6, before the guarded
# retained/preflight edges introduced in migration7. Pin its accepted contract.
_MIGRATION_SIX_ITEM_EDGES = {
    "queued": {"resolving", "cancelled"},
    "resolving": {"transferring", "failed", "cancelled", "needs_attention"},
    "transferring": {"prepared", "failed", "cancelled", "needs_attention"},
    "prepared": {"publishing", "reconciling", "needs_attention"},
    "publishing": {"reconciling", "needs_attention"},
    "reconciling": {"succeeded", "failed", "cancelled", "needs_attention"},
    "needs_attention": {"resolving", "transferring", "reconciling", "failed", "cancelled"},
    "succeeded": set(),
    "failed": set(),
    "cancelled": set(),
}

NOW = "2026-11-11T10:00:00.000000Z"
PRINCIPAL = ("basic", "rest-writer", "schema-test-administrator")
FIRST_FIVE = (
    "24f545774f71744375c7a6aacf6389209bc602a7d2994a7af711c0e7d4d00847",
    "e8e00ffca45ad8cef9de658ec76c2608e163630aa68f186bc64b7c28a1e5b9b9",
    "5abd4194b5d228fae1b3a96f0d2e440b77296c10a741f19c48c9dc78843e3730",
    "a2824ffd5ea495c622eab0dbc2ebb060cad6eada0661e215eeb8bf9c64d45afa",
    "651ecc0b33cce90836052dc4ab4d7cc1da0643bc46ceeb1e9fd75a01fe50aabf",
)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@pytest.fixture
def db(tmp_path, monkeypatch):
    settings = ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(tmp_path / "database")}
    )
    with monkeypatch.context() as baseline:
        baseline.setattr(database, "MIGRATIONS", database.MIGRATIONS[:5])
        with ReadIndex(settings, archive_root=tmp_path / "archive", archive_id=examples.ARCHIVE_ID):
            pass
    with closing(
        sqlite3.connect(tmp_path / "database" / DATABASE_NAME, isolation_level=None)
    ) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("BEGIN IMMEDIATE")
        for statement in JOB_SCHEMA:
            conn.execute(statement)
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


def _pending(db, number=1, *, command="sync", item_count=1, specification=None, **changes):
    job_id = f"{number:032x}"
    if specification is None:
        specification = _json(
            {
                "schema_version": 1,
                "namespace": "jobs-v1",
                "command": command,
                "entries": [
                    {
                        "version": 1,
                        "repository": {
                            "type": "model",
                            "id": "org/name",
                            "revision": "main",
                            "enabled": True,
                            "tags": ["initial"],
                            "declared_dependencies": ["org/dependency"],
                        },
                    }
                ],
            }
        )
    row = {
        "job_id": job_id,
        "command": command,
        "state": "queued",
        "principal_method": PRINCIPAL[0],
        "principal_class": PRINCIPAL[1],
        "principal_subject": PRINCIPAL[2],
        "authority_digest": "a" * 64,
        "target_id": "default",
        "policy_version": 1,
        "intent_digest": hashlib.sha256(specification.encode()).hexdigest(),
        "created_at": NOW,
        "item_count": item_count,
        "specification_bytes": len(specification.encode()),
        "reserved_bytes": 100_000,
    } | changes
    db.execute(
        "INSERT INTO jobs(" + ",".join(row) + ") VALUES(" + ",".join("?" for _ in row) + ")",
        tuple(row.values()),
    )
    return job_id, specification


def _specification(db, job_id, specification, **changes):
    command, digest = db.execute(
        "SELECT command,intent_digest FROM jobs WHERE job_id=?", (job_id,)
    ).fetchone()
    row = {
        "job_id": job_id,
        "command": command,
        "intent_digest": digest,
        "schema_version": 1,
        "specification": specification,
    } | changes
    db.execute("INSERT INTO job_specifications VALUES(?,?,?,?,?)", tuple(row.values()))


def _item(db, job_id, **changes):
    row = {
        "job_id": job_id,
        "ordinal": 0,
        "repository_key": 1,
        "configuration_version": 1,
        "desired_revision": "main",
        "state": "queued",
        "commit_sha": None,
    } | changes
    db.execute("INSERT INTO job_items VALUES(?,?,?,?,?,?,?)", tuple(row.values()))


def _binding(db, job_id, *, key_digest="b" * 64, **changes):
    (command,) = db.execute("SELECT command FROM jobs WHERE job_id=?", (job_id,)).fetchone()
    row = {
        "principal_method": PRINCIPAL[0],
        "principal_class": PRINCIPAL[1],
        "principal_subject": PRINCIPAL[2],
        "key_digest": key_digest,
        "request_digest": "c" * 64,
        "command": command,
        "job_id": job_id,
        "created_at": NOW,
        "namespace": "jobs-v1",
    } | changes
    db.execute("INSERT INTO job_bindings VALUES(?,?,?,?,?,?,?,?,?)", tuple(row.values()))


def _event(db, job_id, sequence=1, kind="admitted", *, event=None, **changes):
    body = {"schema_version": 1, "job_id": job_id, "sequence": sequence, "kind": kind, "at": NOW}
    if sequence == 1:
        command, item_count, policy_version = db.execute(
            "SELECT command,item_count,policy_version FROM jobs WHERE job_id=?", (job_id,)
        ).fetchone()
        (selected,) = db.execute(
            "SELECT json_array_length(specification,'$.entries') FROM job_specifications "
            "WHERE job_id=?",
            (job_id,),
        ).fetchone() or (0,)
        body["data"] = {
            "command": command,
            "item_count": item_count,
            "policy_version": policy_version,
            "selected_repositories": selected,
        }
    row = {
        "job_id": job_id,
        "sequence": sequence,
        "schema_version": 1,
        "kind": kind,
        "occurred_at": NOW,
        "event": _json(body) if event is None else event,
    } | changes
    db.execute("INSERT INTO job_events VALUES(?,?,?,?,?,?)", tuple(row.values()))


def _admit(db, number=1, *, command="sync", item_count=1):
    job_id, specification = _pending(db, number, command=command, item_count=item_count)
    _specification(db, job_id, specification)
    if item_count:
        _item(db, job_id)
    _binding(db, job_id, key_digest=f"{number:064x}")
    _event(db, job_id)
    return job_id


def _state(db, job_id, state):
    terminal = state in {"succeeded", "failed", "cancelled"}
    summary = _json({"state": state, "completed_at": NOW}) if terminal else None
    db.execute(
        "UPDATE jobs SET state=?,state_version=state_version+(state<>?),"
        "cancellation_requested=MAX(cancellation_requested,?),terminal_at=?,terminal_summary=? "
        "WHERE job_id=?",
        (
            state,
            state,
            int(state in {"cancel_requested", "cancelled"}),
            NOW if terminal else None,
            summary,
            job_id,
        ),
    )


def _reach_job_state(db, job_id, state):
    if state == "queued":
        return
    if state == "cancelled":
        _state(db, job_id, state)
        return
    _state(db, job_id, "running")
    if state != "running":
        _state(db, job_id, state)


def test_append_preserves_all_five_accepted_migration_checksums(db):
    assert tuple(migration.checksum for migration in database.MIGRATIONS[:5]) == FIRST_FIVE
    assert db.execute(
        "SELECT version,checksum FROM read_index_schema ORDER BY version"
    ).fetchall() == (list(enumerate(FIRST_FIVE, 1)))
    assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
    assert db.execute("PRAGMA synchronous").fetchone() == (2,)
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("missing", ["specification", "item", "binding", "event"])
def test_native_commit_refuses_incomplete_admission_and_rollback_leaves_no_job(db, missing):
    db.execute("BEGIN IMMEDIATE")
    job_id, specification = _pending(db)
    if missing != "specification":
        _specification(db, job_id, specification)
    if missing != "item":
        _item(db, job_id)
    if missing != "binding":
        _binding(db, job_id)
    if missing != "event":
        with pytest.raises(sqlite3.IntegrityError):
            _event(db, job_id)
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        db.commit()
    assert db.in_transaction
    db.rollback()
    for table in (
        "jobs",
        "job_items",
        "job_specifications",
        "job_bindings",
        "job_events",
        "job_admission_seals",
    ):
        assert db.execute("SELECT count(*) FROM " + table).fetchone() == (0,)


def test_first_event_atomically_seals_complete_admission_and_survives_reconnect(db):
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    assert db.execute("SELECT admission_sealed,event_sequence FROM jobs").fetchone() == (1, 1)
    assert db.execute("SELECT job_id,sealed FROM job_admission_seals").fetchone() == (job_id, 1)
    db.commit()
    path = db.execute("PRAGMA database_list").fetchone()[2]
    with closing(sqlite3.connect(path)) as reconnected:
        assert reconnected.execute("SELECT job_id,event_sequence FROM jobs").fetchone() == (
            job_id,
            1,
        )
        assert reconnected.execute("PRAGMA foreign_key_check").fetchall() == []


def test_rollback_after_complete_seal_retains_no_admission(db):
    db.execute("BEGIN IMMEDIATE")
    _admit(db)
    db.rollback()
    assert db.execute("SELECT count(*) FROM jobs").fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM job_admission_seals").fetchone() == (0,)


@pytest.mark.parametrize("command", list(JobCommand))
def test_closed_commands_match_pure_contract_and_plan_can_have_no_items(db, command):
    db.execute("BEGIN IMMEDIATE")
    _admit(db, command=command.value, item_count=0)
    db.commit()


@pytest.mark.parametrize("command", ["init", "host", "shell", "install", "helper", "unknown"])
def test_unapproved_command_authority_is_not_representable(db, command):
    with pytest.raises(sqlite3.IntegrityError):
        _pending(db, command=command)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("job_id", "g" * 32),
        ("authority_digest", "A" * 64),
        ("intent_digest", "a\0" + "a" * 62),
        ("target_id", "missing"),
        ("policy_version", 2),
        ("item_count", 101),
        ("specification_bytes", 8388609),
        ("reserved_bytes", -1),
        ("state", "running"),
        ("state_version", 2),
        ("admission_sealed", 1),
        ("event_sequence", 1),
        ("cancellation_requested", 1),
        ("history_expired", 1),
        ("principal_class", "mcp-reader"),
        ("principal_subject", "private subject"),
        ("principal_method", "other"),
    ],
)
def test_native_admission_types_bounds_identity_and_foreign_keys(db, field, value):
    with pytest.raises(sqlite3.IntegrityError):
        _pending(db, **{field: value})


@pytest.mark.parametrize(
    "body",
    [
        "not-json",
        "[]",
        "null",
        "{}",
        '{"schema_version":1.0,"namespace":"jobs-v1","command":"sync"}',
        '{"schema_version":true,"namespace":"jobs-v1","command":"sync"}',
        '{"schema_version":2,"namespace":"jobs-v1","command":"sync"}',
        '{"schema_version":1,"namespace":"legacy-receipt-v1","command":"sync"}',
        '{"schema_version":1,"namespace":"jobs-v1","command":"shell"}',
    ],
)
def test_specification_requires_explicit_integer_version_namespace_and_command(db, body):
    db.execute("BEGIN IMMEDIATE")
    job_id, _ = _pending(db, specification=body)
    with pytest.raises(sqlite3.IntegrityError):
        _specification(db, job_id, body)
    db.rollback()


@pytest.mark.parametrize(
    "change", [{"command": "plan"}, {"intent_digest": "d" * 64}, {"schema_version": 2}]
)
def test_specification_foreign_identity_must_match_parent(db, change):
    db.execute("BEGIN IMMEDIATE")
    job_id, specification = _pending(db)
    with pytest.raises(sqlite3.IntegrityError):
        _specification(db, job_id, specification, **change)
    db.rollback()


@pytest.mark.parametrize(
    "change",
    [
        {"ordinal": 1},
        {"configuration_version": 2},
        {"repository_key": 2},
        {"desired_revision": "moved"},
        {"state": "resolving"},
        {"commit_sha": "F" * 40},
    ],
)
def test_item_matches_exact_configuration_and_bounded_initial_scope(db, change):
    db.execute("BEGIN IMMEDIATE")
    job_id, _ = _pending(db)
    with pytest.raises(sqlite3.IntegrityError):
        _item(db, job_id, **change)
    db.rollback()


@pytest.mark.parametrize(
    "table",
    [
        "jobs",
        "job_items",
        "job_specifications",
        "job_bindings",
        "job_events",
        "job_admission_seals",
    ],
)
def test_admitted_identity_evidence_cannot_be_deleted(db, table):
    db.execute("BEGIN IMMEDIATE")
    _admit(db)
    db.commit()
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM " + table)


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("job_specifications", "specification"),
        ("job_bindings", "request_digest"),
        ("job_events", "event"),
        ("job_admission_seals", "sealed"),
    ],
)
def test_admitted_immutable_rows_reject_even_same_value_updates(db, table, column):
    db.execute("BEGIN IMMEDIATE")
    _admit(db)
    db.commit()
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE " + table + " SET " + column + "=" + column)


def test_items_and_specifications_cannot_be_added_after_seal(db):
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    db.commit()
    with pytest.raises(sqlite3.IntegrityError):
        _item(db, job_id)
    with pytest.raises(sqlite3.IntegrityError):
        _specification(
            db, job_id, _json({"schema_version": 1, "namespace": "jobs-v1", "command": "sync"})
        )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE jobs SET admission_sealed=0")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("job_number", 2),
        ("job_id", "f" * 32),
        ("command", "plan"),
        ("principal_method", "bearer"),
        ("principal_class", "rest-reader"),
        ("principal_subject", "another-administrator"),
        ("authority_digest", "b" * 64),
        ("target_id", "another"),
        ("policy_version", 2),
        ("intent_digest", "b" * 64),
        ("created_at", "later"),
        ("item_count", 0),
        ("specification_bytes", 100),
        ("reserved_bytes", 0),
    ],
)
def test_every_job_admission_identity_field_is_immutable(db, field, value):
    db.execute("BEGIN IMMEDIATE")
    _admit(db)
    db.commit()
    with pytest.raises(sqlite3.IntegrityError, match="immutable job admission identity"):
        db.execute("UPDATE jobs SET " + field + "=?", (value,))


def test_lifecycle_cannot_start_before_atomic_admission_is_sealed(db):
    db.execute("BEGIN IMMEDIATE")
    job_id, specification = _pending(db)
    _specification(db, job_id, specification)
    _item(db, job_id)
    _binding(db, job_id)
    with pytest.raises(sqlite3.IntegrityError):
        _state(db, job_id, "running")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE job_items SET state='resolving'")
    _event(db, job_id)
    db.commit()


def test_duplicate_queued_frozen_intent_cannot_seal_but_running_work_is_not_coalesced(db):
    db.execute("BEGIN IMMEDIATE")
    first = _admit(db)
    db.commit()
    db.execute("BEGIN IMMEDIATE")
    second, specification = _pending(db, 2)
    _specification(db, second, specification)
    _item(db, second)
    _binding(db, second, key_digest="d" * 64)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _event(db, second)
    assert db.execute(
        "SELECT event_sequence,admission_sealed FROM jobs WHERE job_id=?", (second,)
    ).fetchone() == (0, 0)
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        db.commit()
    db.rollback()
    db.execute("BEGIN IMMEDIATE")
    _state(db, first, "running")
    _admit(db, 2)
    db.commit()
    assert db.execute("SELECT state FROM jobs ORDER BY job_number").fetchall() == [
        ("running",),
        ("queued",),
    ]


def test_queued_coalescing_identity_is_scoped_to_the_exact_principal(db):
    db.execute("BEGIN IMMEDIATE")
    _admit(db)
    second, specification = _pending(db, 2, principal_subject="another-administrator")
    _specification(db, second, specification)
    _item(db, second)
    _binding(db, second, key_digest="d" * 64, principal_subject="another-administrator")
    _event(db, second)
    db.commit()
    assert db.execute("SELECT count(*) FROM jobs WHERE admission_sealed=1").fetchone() == (2,)


def test_item_ordinals_must_form_the_whole_declared_initial_scope(db):
    db.execute("BEGIN IMMEDIATE")
    job_id, specification = _pending(db, item_count=2)
    _specification(db, job_id, specification)
    _item(db, job_id, ordinal=1)
    _binding(db, job_id)
    with pytest.raises(sqlite3.IntegrityError):
        _event(db, job_id)
    db.rollback()


def test_only_same_principal_command_can_gain_a_permanent_binding_while_queued(db):
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    _binding(db, job_id, key_digest="d" * 64)
    for change in (
        {"command": "plan"},
        {"principal_subject": "another-administrator"},
        {"namespace": "legacy-v1"},
    ):
        with pytest.raises(sqlite3.IntegrityError):
            _binding(db, job_id, key_digest="e" * 64, **change)
    _state(db, job_id, "running")
    with pytest.raises(sqlite3.IntegrityError):
        _binding(db, job_id, key_digest="f" * 64)
    db.commit()
    assert db.execute("SELECT count(*) FROM job_bindings").fetchone() == (2,)


@pytest.mark.parametrize(
    ("sequence", "kind"),
    [(1, "admitted"), (2, "admitted"), (3, "phase"), (0, "phase"), (2, "shell")],
)
def test_event_sequence_and_kind_are_monotone_and_closed(db, sequence, kind):
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    with pytest.raises(sqlite3.IntegrityError):
        _event(db, job_id, sequence, kind)
    db.rollback()


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": 1.0},
        {"schema_version": True},
        {"schema_version": 2},
        {"job_id": "f" * 32},
        {"sequence": 2.0},
        {"kind": "outcome"},
        {"at": "another-time"},
        {"schema_version": None},
    ],
)
def test_event_json_types_and_exact_identity_match_native_columns(db, change):
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    body = {
        "schema_version": 1,
        "job_id": job_id,
        "sequence": 2,
        "kind": "phase",
        "at": NOW,
    } | change
    with pytest.raises(sqlite3.IntegrityError):
        _event(db, job_id, 2, "phase", event=_json(body))
    db.rollback()


@pytest.mark.parametrize(
    "change",
    [
        {"command": "plan"},
        {"command": 1},
        {"command": None},
        {"item_count": 0},
        {"item_count": 1.0},
        {"item_count": True},
        {"item_count": None},
        {"policy_version": 2},
        {"policy_version": 1.0},
        {"policy_version": True},
        {"policy_version": None},
        {"selected_repositories": 0},
        {"selected_repositories": 2},
        {"selected_repositories": 1.0},
        {"selected_repositories": True},
        {"selected_repositories": None},
    ],
)
def test_first_event_metadata_is_typed_and_matches_the_atomic_admission(db, change):
    db.execute("BEGIN IMMEDIATE")
    job_id, specification = _pending(db)
    _specification(db, job_id, specification)
    _item(db, job_id)
    _binding(db, job_id)
    data = {
        "command": "sync",
        "item_count": 1,
        "policy_version": 1,
        "selected_repositories": 1,
    } | change
    event = {
        "schema_version": 1,
        "job_id": job_id,
        "sequence": 1,
        "kind": "admitted",
        "at": NOW,
        "data": data,
    }
    with pytest.raises(sqlite3.IntegrityError):
        _event(db, job_id, event=_json(event))
    assert db.execute("SELECT admission_sealed,event_sequence FROM jobs").fetchone() == (0, 0)
    assert db.execute("SELECT count(*) FROM job_events").fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM job_admission_seals").fetchone() == (0,)
    db.rollback()


@pytest.mark.parametrize("entries", [None, {}, "not-an-array"])
def test_first_event_requires_a_frozen_entries_array_for_selected_scope(db, entries):
    db.execute("BEGIN IMMEDIATE")
    specification = _json(
        {"schema_version": 1, "namespace": "jobs-v1", "command": "sync", "entries": entries}
    )
    job_id, _ = _pending(db, specification=specification)
    _specification(db, job_id, specification)
    _item(db, job_id)
    _binding(db, job_id)
    with pytest.raises(sqlite3.IntegrityError):
        _event(db, job_id)
    db.rollback()


@pytest.mark.parametrize("event", ["not-json", "[]", "null", "{}"])
def test_first_event_malformed_or_missing_metadata_is_a_native_constraint_refusal(db, event):
    db.execute("BEGIN IMMEDIATE")
    job_id, specification = _pending(db)
    _specification(db, job_id, specification)
    _item(db, job_id)
    _binding(db, job_id)
    with pytest.raises(sqlite3.IntegrityError):
        _event(db, job_id, event=event)
    db.rollback()


def test_event_append_alone_advances_counter_and_manual_counter_mutation_fails(db):
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    _event(db, job_id, 2, "phase")
    assert db.execute("SELECT event_sequence FROM jobs").fetchone() == (2,)
    for counter in (0, 1, 2, 3):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE jobs SET event_sequence=?", (counter,))
    db.commit()


@pytest.mark.parametrize("source", list(JobState))
def test_native_job_transition_edges_match_the_pure_contract(db, source):
    for ordinal, target in enumerate(JobState, 1):
        db.execute("BEGIN IMMEDIATE")
        job_id = _admit(db, ordinal)
        _reach_job_state(db, job_id, source.value)
        if target == source or target in JOB_TRANSITIONS[source]:
            _state(db, job_id, target.value)
        else:
            with pytest.raises(sqlite3.IntegrityError):
                _state(db, job_id, target.value)
        db.rollback()


@pytest.mark.parametrize("source", list(ItemState))
def test_native_item_transition_edges_match_accepted_migration_six(db, source):
    routes = {
        "queued": (),
        "resolving": ("resolving",),
        "transferring": ("resolving", "transferring"),
        "prepared": ("resolving", "transferring", "prepared"),
        "publishing": ("resolving", "transferring", "prepared", "publishing"),
        "reconciling": ("resolving", "transferring", "prepared", "reconciling"),
        "needs_attention": ("resolving", "needs_attention"),
        "succeeded": ("resolving", "transferring", "prepared", "reconciling", "succeeded"),
        "failed": ("resolving", "failed"),
        "cancelled": ("cancelled",),
    }
    for ordinal, target in enumerate(ItemState, 1):
        db.execute("BEGIN IMMEDIATE")
        _admit(db, ordinal)
        db.execute("UPDATE job_items SET commit_sha=?", ("d" * 40,))
        for state in routes[source.value]:
            db.execute("UPDATE job_items SET state=?", (state,))
        if target == source or target.value in _MIGRATION_SIX_ITEM_EDGES[source.value]:
            db.execute("UPDATE job_items SET state=?", (target.value,))
        else:
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("UPDATE job_items SET state=?", (target.value,))
        db.rollback()


def test_resolved_sha_can_only_be_set_once_and_advanced_item_states_require_it(db):
    db.execute("BEGIN IMMEDIATE")
    _admit(db)
    db.execute("UPDATE job_items SET state='resolving'")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE job_items SET state='transferring'")
    db.execute("UPDATE job_items SET commit_sha=?", ("d" * 40,))
    db.execute("UPDATE job_items SET state='transferring'")
    for sha in (None, "e" * 40):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE job_items SET commit_sha=?", (sha,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE job_items SET desired_revision='another-branch'")
    db.commit()


def test_state_versions_cancellation_and_terminal_summary_cannot_regress(db):
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE jobs SET state_version=state_version+1")
    _state(db, job_id, "running")
    _state(db, job_id, "cancel_requested")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE jobs SET cancellation_requested=0")
    _state(db, job_id, "cancelled")
    for sql in (
        "UPDATE jobs SET terminal_at='later'",
        "UPDATE jobs SET terminal_summary='{}'",
        "UPDATE jobs SET cancellation_requested=0",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
    db.commit()


@pytest.mark.parametrize("source", ["cancel_requested", "needs_attention"])
@pytest.mark.parametrize("terminal", ["succeeded", "failed", "cancelled"])
def test_cancellation_latch_may_clear_only_during_terminal_classification(db, source, terminal):
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    _state(db, job_id, "running")
    _state(db, job_id, "cancel_requested")
    if source == "needs_attention":
        _state(db, job_id, source)
    with pytest.raises(sqlite3.IntegrityError, match="invalid job lifecycle"):
        db.execute("UPDATE jobs SET cancellation_requested=0")
    summary = {
        "state": terminal,
        "completed_at": NOW,
        "domain_run_id": None if terminal == "cancelled" else "d" * 32,
        "exit_code": {"succeeded": 0, "failed": 40, "cancelled": None}[terminal],
        "result_digest": None if terminal == "cancelled" else "e" * 64,
        "report": None,
        "transaction_ids": [],
    }
    db.execute(
        "UPDATE jobs SET state=?,state_version=state_version+1,cancellation_requested=0,"
        "terminal_at=?,terminal_summary=?",
        (terminal, NOW, _json(summary)),
    )
    db.commit()
    assert db.execute("SELECT state,cancellation_requested FROM jobs").fetchone() == (terminal, 0)
    with pytest.raises(sqlite3.IntegrityError, match="invalid job lifecycle"):
        db.execute("UPDATE jobs SET cancellation_requested=1")


def test_result_is_bounded_immutable_and_inserted_before_terminal_outcome(db):
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    result = '{"value":"é"}'
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO job_results VALUES(?,?,?,?)", (job_id, result, "f" * 64, len(result))
        )
    db.execute(
        "INSERT INTO job_results VALUES(?,?,?,?)", (job_id, result, "f" * 64, len(result.encode()))
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE job_results SET result=result")
    _state(db, job_id, "cancelled")
    db.commit()
    db.execute("BEGIN IMMEDIATE")
    other = _admit(db, 2)
    _state(db, other, "cancelled")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO job_results VALUES(?,?,?,?)", (other, "{}", "f" * 64, 2))
    db.rollback()


def test_expiration_drops_verbose_history_only_and_cannot_revive_submission_identity(db):
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    db.execute("INSERT INTO job_results VALUES(?,?,?,?)", (job_id, "{}", "f" * 64, 2))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE jobs SET history_expired=1")
    _state(db, job_id, "cancelled")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM job_events")
    db.execute("UPDATE jobs SET history_expired=1")
    db.execute("DELETE FROM job_events")
    db.execute("DELETE FROM job_results")
    db.commit()
    assert db.execute(
        "SELECT admission_sealed,event_sequence,history_expired FROM jobs"
    ).fetchone() == (1, 1, 1)
    assert db.execute("SELECT count(*) FROM job_admission_seals").fetchone() == (1,)
    assert db.execute("SELECT count(*) FROM job_bindings").fetchone() == (1,)
    for sql in (
        "UPDATE jobs SET history_expired=0",
        "DELETE FROM job_bindings",
        "DELETE FROM job_specifications",
        "DELETE FROM job_items",
        "DELETE FROM jobs",
        "DELETE FROM job_admission_seals",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
    with pytest.raises(sqlite3.IntegrityError):
        _event(db, job_id, 2, "recovery")


def test_legacy_fences_are_permanent_separate_nonexecutable_uncertainty(db):
    row = (
        "legacy-receipt-v1",
        "legacy:rest-writer",
        "d" * 64,
        "e" * 64,
        "unknown",
        "f" * 32,
        NOW,
        '{"source":"owned-fixture"}',
    )
    db.execute("INSERT INTO job_legacy_fences VALUES(?,?,?,?,?,?,?,?)", row)
    for sql in ("UPDATE job_legacy_fences SET state='succeeded'", "DELETE FROM job_legacy_fences"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO job_legacy_fences VALUES(?,?,?,?,?,?,?,?)", ("jobs-v1", *row[1:]))
    assert db.execute("SELECT count(*) FROM jobs").fetchone() == (0,)


def test_replace_cannot_bypass_permanent_identity_or_result_immutability(db):
    assert db.execute("PRAGMA recursive_triggers").fetchone() == (0,)
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    db.execute("INSERT INTO job_results VALUES(?,?,?,?)", (job_id, "{}", "f" * 64, 2))
    fence = (
        "legacy-receipt-v1",
        "legacy:rest-writer",
        "d" * 64,
        "e" * 64,
        "unknown",
        None,
        NOW,
        "{}",
    )
    db.execute("INSERT INTO job_legacy_fences VALUES(?,?,?,?,?,?,?,?)", fence)
    db.commit()
    attempts = [
        ("INSERT OR REPLACE INTO jobs SELECT * FROM jobs", ()),
        ("INSERT OR REPLACE INTO job_specifications SELECT * FROM job_specifications", ()),
        ("INSERT OR REPLACE INTO job_items SELECT * FROM job_items", ()),
        ("INSERT OR REPLACE INTO job_bindings SELECT * FROM job_bindings", ()),
        ("INSERT OR REPLACE INTO job_events SELECT * FROM job_events", ()),
        ("INSERT OR REPLACE INTO job_admission_seals SELECT * FROM job_admission_seals", ()),
        ("INSERT OR REPLACE INTO job_results VALUES(?,?,?,?)", (job_id, "{}", "e" * 64, 2)),
        ("INSERT OR REPLACE INTO job_legacy_fences VALUES(?,?,?,?,?,?,?,?)", fence),
    ]
    for sql, parameters in attempts:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql, parameters)
    assert db.execute("SELECT digest FROM job_results").fetchone() == ("f" * 64,)
    assert db.execute("SELECT state FROM job_legacy_fences").fetchone() == ("unknown",)


def test_explicit_job_number_replacement_cannot_evict_an_existing_identity(db):
    db.execute("BEGIN IMMEDIATE")
    _admit(db)
    db.commit()
    db.execute("BEGIN IMMEDIATE")
    with pytest.raises(sqlite3.IntegrityError, match="cannot be replaced"):
        _pending(db, 2, job_number=1)
    assert db.execute("SELECT job_id FROM jobs").fetchall() == [(f"{1:032x}",)]
    db.rollback()


def test_unsealed_intent_rows_cannot_be_replaced_through_alternate_unique_keys(db):
    db.execute("BEGIN IMMEDIATE")
    job_id, specification = _pending(db, item_count=2)
    _specification(db, job_id, specification)
    _item(db, job_id)
    for sql in (
        "INSERT OR REPLACE INTO job_specifications SELECT * FROM job_specifications",
        (
            "INSERT OR REPLACE INTO job_items SELECT job_id,1,repository_key,configuration_version,"
            "desired_revision,state,commit_sha FROM job_items"
        ),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
    assert db.execute("SELECT ordinal FROM job_items").fetchall() == [(0,)]
    db.rollback()


@pytest.mark.parametrize(
    "table",
    [
        "product_policies",
        "configuration_owner",
        "library_versions",
        "library_heads",
        "library_tags",
        "library_dependencies",
        "configuration_audit",
    ],
)
def test_append_migration_closes_replace_bypasses_without_rewriting_library_history(db, table):
    db.execute(
        "INSERT INTO configuration_audit VALUES(?,?,?,?,?,?,?)",
        ("e" * 32, "fixture-administrator", NOW, "save", 1, 0, 1),
    )
    before = db.execute("SELECT * FROM " + table).fetchall()
    assert before
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT OR REPLACE INTO " + table + " SELECT * FROM " + table)
    assert db.execute("SELECT * FROM " + table).fetchall() == before


def test_json_byte_budgets_apply_to_utf8_and_allow_exact_schema_boundaries(db):
    db.execute("BEGIN IMMEDIATE")
    prefix = '{"schema_version":1,"namespace":"jobs-v1","command":"sync","entries":[{}],"padding":"'
    suffix = '"}'
    exact = prefix + "x" * (8388608 - len(prefix) - len(suffix)) + suffix
    job_id, _ = _pending(db, specification=exact)
    _specification(db, job_id, exact)
    _item(db, job_id)
    _binding(db, job_id)
    _event(db, job_id)
    prefix = '{"payload":"'
    exact = prefix + "x" * (4194304 - len(prefix) - len(suffix)) + suffix
    db.execute("INSERT INTO job_results VALUES(?,?,?,?)", (job_id, exact, "f" * 64, len(exact)))
    db.rollback()
    db.execute("BEGIN IMMEDIATE")
    job_id = _admit(db)
    oversized = '{"payload":"' + "é" * (2 * 1024 * 1024) + '"}'
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO job_results VALUES(?,?,?,?)",
            (job_id, oversized, "f" * 64, len(oversized.encode())),
        )
    body = {
        "schema_version": 1,
        "job_id": job_id,
        "sequence": 2,
        "kind": "progress",
        "at": NOW,
        "padding": "é" * (32 * 1024),
    }
    with pytest.raises(sqlite3.IntegrityError):
        _event(db, job_id, 2, "progress", event=_json(body))
    db.rollback()
    provenance = '{"source":"' + "é" * (32 * 1024) + '"}'
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO job_legacy_fences VALUES(?,?,?,?,?,?,?,?)",
            (
                "legacy-receipt-v1",
                "legacy:rest-writer",
                "d" * 64,
                "e" * 64,
                "unknown",
                None,
                NOW,
                provenance,
            ),
        )


def test_published_library_aggregates_reject_late_tag_and_dependency_inserts(db):
    for table, values in (
        ("library_tags", (1, 1, "late", "late")),
        ("library_dependencies", (1, 1, 1, "org/late")),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO " + table + " VALUES(?,?,?,?)", values)
    db.execute("BEGIN IMMEDIATE")
    db.execute("INSERT INTO library_versions VALUES(1,2,'new-branch',1,0,0)")
    db.execute("INSERT INTO library_tags VALUES(1,2,'before-head','before-head')")
    db.execute("INSERT INTO library_dependencies VALUES(1,2,0,'org/new-dependency')")
    db.execute("UPDATE library_heads SET current_version=2")
    db.commit()
    for version in (1, 2):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO library_tags VALUES(1,?,'late','late')", (version,))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO library_dependencies VALUES(1,?,99,'org/late')", (version,))
