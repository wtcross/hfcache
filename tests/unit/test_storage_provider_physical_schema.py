"""Schema 17 direct SQLite physical-identity boundaries."""

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest

from hfcache.database_backup import _metadata
from hfcache.errors import OperationError
from hfcache.read_database import APPLICATION_ID, MIGRATIONS, ReadIndex, ReadIndexError, _migrate
from hfcache.storage_provider_inventory import identity_values, original_checkpoint_values
from hfcache.storage_provider_physical_schema import has_physical_id_schema
from tests.fixtures.authority_import_process import bootstrap, settings
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_provider_inventory import commit_identity, publication
from tests.unit.test_storage_provider_original_checkpoint_sql import (
    checkpoint_facts,
    claim_original,
)
from tests.unit.test_storage_provider_state import (  # noqa: F401 - shared fixture
    provider,
    submission,
)

NFS_ID = "nfs4:0000000000000001:0000000000000002"
OTHER_NFS_ID = "nfs4:0000000000000003:0000000000000004"
_EVIDENCE = "storage_provider_identity_evidence"
_CHECKPOINTS = "storage_provider_original_checkpoints"


@pytest.fixture
def schema17(provider):  # noqa: F811 - same-named upstream fixture
    _apply_schema(provider[0].connection, through=17)
    assert has_physical_id_schema(provider[0].connection)
    return provider


def _apply_schema(connection, *, through):
    connection.execute("BEGIN IMMEDIATE")
    current = connection.execute("SELECT MAX(version) FROM read_index_schema").fetchone()[0]
    for version in range(current + 1, through + 1):
        migration = MIGRATIONS[version - 1]
        for sql in migration.statements:
            connection.execute(sql)
        connection.execute(
            "INSERT INTO read_index_schema VALUES(?,?)", (version, migration.checksum)
        )
    connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
    connection.execute(f"PRAGMA user_version={through}")
    connection.execute("COMMIT")


def _insert(connection, table, row):
    sql = "INSERT INTO " + table + " VALUES(" + ",".join("?" for _ in row) + ")"
    connection.execute(sql, row)


def _replace_checkpoint_fsid(values, filesystem_id):
    row = list(values)
    body = json.loads(row[11])
    body["identity"]["filesystem_id"] = filesystem_id
    row[7] = filesystem_id
    row[11] = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return row


@pytest.mark.parametrize(
    "invalid",
    [
        "0x0",
        "0x01",
        "0xA",
        "0x1\0bad",
        "0x12345678901234567",
        NFS_ID.upper(),
        NFS_ID[:-1],
        NFS_ID + "\0extra",
        NFS_ID.replace(":0", "-0"),
        "nfs4:000000000000000g:0000000000000002",
    ],
)
def test_direct_sql_checks_closed_id_grammar_independently_of_codec(schema17, invalid):
    owner, state, operation = claim_original(schema17)
    exact = original_checkpoint_values(checkpoint_facts(state, operation), "d" * 64)
    row = _replace_checkpoint_fsid(exact, invalid)
    with pytest.raises(sqlite3.IntegrityError):
        _insert(owner.connection, _CHECKPOINTS, row)
    assert not owner.query("SELECT * FROM " + _CHECKPOINTS)
    _insert(owner.connection, _CHECKPOINTS, exact)
    assert owner.query("SELECT filesystem_id FROM " + _CHECKPOINTS) == (("0x11",),)


@pytest.mark.parametrize(
    ("original", "candidate", "accepted"),
    [
        (NFS_ID, "0x22", False),
        ("0x11", NFS_ID, False),
        (NFS_ID, OTHER_NFS_ID, True),
        ("0x11", "0x22", True),
    ],
)
def test_direct_sql_requires_comparable_scopes_across_distinct_targets(
    schema17, original, candidate, accepted
):
    owner, state, operation = claim_original(schema17)
    checkpoint = checkpoint_facts(state, operation, physical=(original, "9"))
    _insert(owner.connection, _CHECKPOINTS, original_checkpoint_values(checkpoint, "d" * 64))
    proof, custody = publication(state, operation, "1" * 32, physical=(original, "9"))
    commit_identity(state, operation, proof, custody)
    target = schema17[3]
    second = state.admit(target.target_id, submission(target), ADMIN, "next-target")
    request = state.request(second.operation_id)
    assert state.claim(second.operation_id, "2" * 32, request.digest) is not None
    proof, _ = publication(state, second, "2" * 32, physical=(candidate, "10"))
    row = identity_values(proof.facts, "e" * 64)
    if accepted:
        _insert(owner.connection, _EVIDENCE, row)
    else:
        with pytest.raises(sqlite3.IntegrityError, match="incomparable filesystem"):
            _insert(owner.connection, _EVIDENCE, row)
    assert owner.query("SELECT COUNT(*) FROM " + _EVIDENCE) == ((2 if accepted else 1,),)
    assert has_physical_id_schema(owner.connection)


def test_publication_cannot_relabel_a_known_target_with_the_new_scheme(schema17):
    owner, state, operation = claim_original(schema17)
    checkpoint = checkpoint_facts(state, operation)
    _insert(owner.connection, _CHECKPOINTS, original_checkpoint_values(checkpoint, "d" * 64))
    proof, _ = publication(state, operation, "1" * 32, physical=(NFS_ID, "9"))
    with pytest.raises(sqlite3.IntegrityError, match="exact retained native custody"):
        _insert(owner.connection, _EVIDENCE, identity_values(proof.facts, "e" * 64))
    assert not owner.query("SELECT * FROM " + _EVIDENCE)


def _change_evidence(record, table, change):
    if table == _CHECKPOINTS:
        return change(record)
    body = json.loads(record)
    receipt = json.loads(body["receipt_json"])
    receipt["evidence_json"] = change(receipt["evidence_json"])
    body["receipt_json"] = json.dumps(receipt)
    return json.dumps(body)


def _change_identity_field(record, field, value):
    native = json.loads(record)
    native["identity"][field] = value
    return json.dumps(native)


def _duplicate_fsid(record):
    native = json.dumps(json.loads(record))
    original = '"filesystem_id": "0x11"'
    assert native.count(original) == 1
    return native.replace(original, original + ', "filesystem_id": "0x44"')


def test_direct_sql_requires_nested_native_target_to_match(schema17):
    owner, state, operation = claim_original(schema17)
    proof, _ = publication(state, operation, "1" * 32, physical=("0x11", "9"))
    row = list(identity_values(proof.facts, "e" * 64))
    row[11] = _change_evidence(
        row[11],
        _EVIDENCE,
        lambda record: _change_identity_field(record, "target_id", "another-target"),
    )
    with pytest.raises(sqlite3.IntegrityError, match="native identity record"):
        _insert(owner.connection, _EVIDENCE, row)
    assert not owner.query("SELECT * FROM " + _EVIDENCE)


@pytest.mark.parametrize("table", [_EVIDENCE, _CHECKPOINTS])
@pytest.mark.parametrize("problem", ["numeric-inode", "duplicate-fsid"])
def test_schema_requires_typed_unambiguous_native_identity(schema17, table, problem):
    owner, state, operation = claim_original(schema17)
    if table == _EVIDENCE:
        proof, _ = publication(state, operation, "1" * 32, physical=("0x11", "9"))
        exact = identity_values(proof.facts, "e" * 64)
    else:
        exact = original_checkpoint_values(checkpoint_facts(state, operation), "d" * 64)
    assert exact[8] == "9"
    changed = list(exact)
    if problem == "numeric-inode":
        changed[11] = _change_evidence(
            exact[11], table, lambda record: _change_identity_field(record, "root_inode", 9)
        )
    else:
        changed[11] = _change_evidence(exact[11], table, _duplicate_fsid)
    with pytest.raises(sqlite3.IntegrityError, match="native identity record"):
        _insert(owner.connection, table, changed)

    _insert(owner.connection, table, exact)
    assert has_physical_id_schema(owner.connection)
    trigger = table + "_retain_UPDATE"
    ((ddl,),) = owner.query("SELECT sql FROM sqlite_schema WHERE name=?", (trigger,))
    owner.connection.execute("DROP TRIGGER " + trigger)
    owner.connection.execute("UPDATE " + table + " SET record_json=?", (changed[11],))
    owner.connection.execute(ddl)
    assert owner.query("SELECT root_inode FROM " + table) == (("9",),)
    assert not has_physical_id_schema(owner.connection)


@pytest.mark.parametrize("table", [_EVIDENCE, _CHECKPOINTS])
@pytest.mark.parametrize("before_migration", [False, True])
def test_image_and_migration_refuse_plausible_fsid_outside_native_evidence(
    provider,  # noqa: F811 - same-named upstream fixture
    table,
    before_migration,
):
    _apply_schema(provider[0].connection, through=16 if before_migration else 17)
    owner, state, operation = claim_original(provider)
    if table == _EVIDENCE:
        proof, custody = publication(state, operation, "1" * 32, physical=("0x11", "9"))
        commit_identity(state, operation, proof, custody)
        other_table = _CHECKPOINTS
    else:
        checkpoint = checkpoint_facts(state, operation)
        _insert(owner.connection, _CHECKPOINTS, original_checkpoint_values(checkpoint, "d" * 64))
        other_table = _EVIDENCE
    assert owner.query("SELECT filesystem_id FROM " + table) == (("0x11",),)
    assert not owner.query("SELECT * FROM " + other_table)
    if not before_migration:
        assert has_physical_id_schema(owner.connection)
    trigger = table + "_retain_UPDATE"
    ((ddl,),) = owner.query("SELECT sql FROM sqlite_schema WHERE name=?", (trigger,))
    before_json = owner.query("SELECT record_json FROM " + table)
    owner.connection.execute("DROP TRIGGER " + trigger)
    owner.connection.execute("UPDATE " + table + " SET filesystem_id='0x44'")
    owner.connection.execute(ddl)
    assert owner.query("SELECT record_json FROM " + table) == before_json
    assert owner.query("SELECT filesystem_id FROM " + table) == (("0x44",),)
    assert not owner.query("PRAGMA foreign_key_check")
    if not before_migration:
        assert not has_physical_id_schema(owner.connection)
        ((_, _, filename),) = owner.query("PRAGMA database_list")
        ((digest,),) = owner.query("SELECT bootstrap_digest FROM configuration_owner")
        with pytest.raises(OperationError):
            _metadata(Path(filename), digest, deadline=time.monotonic() + 10)
        return

    connection = owner.connection
    before = tuple(connection.iterdump())
    ((archive_id, lock_inode),) = owner.query("SELECT archive_id,lock_inode FROM controller")
    with pytest.raises(ReadIndexError):
        _migrate(
            connection,
            created=False,
            archive_id=archive_id,
            lock_inode=lock_inode,
            owner_device="1",
            archive_root=provider[1].storage.archive_root,
            checkpoint=None,
        )
    assert not connection.in_transaction
    assert owner.query("PRAGMA user_version") == ((16,),)
    assert tuple(connection.iterdump()) == before


@pytest.mark.parametrize(
    ("column", "corrupt"),
    [
        ("root_inode", "164"),
        ("filesystem_id", "0x0001"),
    ],
)
def test_catalog_proof_checks_restored_physical_rows_even_with_exact_ddl(schema17, column, corrupt):
    owner, state, operation = claim_original(schema17)
    checkpoint = checkpoint_facts(state, operation)
    _insert(owner.connection, _CHECKPOINTS, original_checkpoint_values(checkpoint, "d" * 64))
    proof, custody = publication(state, operation, "1" * 32, physical=("0x11", "9"))
    commit_identity(state, operation, proof, custody)
    assert has_physical_id_schema(owner.connection)
    trigger = _EVIDENCE + "_retain_UPDATE"
    ((statement,),) = owner.query("SELECT sql FROM sqlite_schema WHERE name=?", (trigger,))
    owner.connection.execute("PRAGMA ignore_check_constraints=ON")
    owner.connection.execute("DROP TRIGGER " + trigger)
    owner.connection.execute("UPDATE " + _EVIDENCE + " SET " + column + "=?", (corrupt,))
    owner.connection.execute(statement)
    owner.connection.execute("PRAGMA ignore_check_constraints=OFF")
    assert owner.query("SELECT sql FROM sqlite_schema WHERE name=?", (trigger,)) == ((statement,),)
    assert not has_physical_id_schema(owner.connection)


@pytest.mark.parametrize("tamper", ["remove", "replace"])
def test_writer_and_image_refuse_missing_schema17_physical_scope(tmp_path, tamper):
    config = bootstrap(tmp_path)
    options = {
        "archive_root": config.storage.archive_root,
        "archive_id": config.storage.archive_id,
    }
    with ReadIndex(settings(tmp_path), **options) as index:
        image = index.path
    name = _EVIDENCE + "_filesystem_scheme"
    with closing(sqlite3.connect(image)) as connection:
        connection.execute("DROP TRIGGER " + name)
        if tamper == "replace":
            connection.execute(
                "CREATE TRIGGER " + name + " BEFORE INSERT ON " + _EVIDENCE + " BEGIN SELECT 1; END"
            )
        assert not has_physical_id_schema(connection)
        assert connection.execute(
            "SELECT checksum FROM read_index_schema WHERE version=17"
        ).fetchone() == (MIGRATIONS[16].checksum,)
    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path),
            require_existing=True,
            expected_schema_version=len(MIGRATIONS),
            **options,
        )
    with pytest.raises(OperationError):
        _metadata(image, "a" * 64, deadline=time.monotonic() + 10)
