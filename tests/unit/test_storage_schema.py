"""INV-026: immutable adoption and native storage authority constraints."""

import sqlite3

import pytest

from hfcache.errors import OperationError
from hfcache.read_database import Statement
from hfcache.storage_models import RegisterStorageTarget, UnboundStorageSpec
from hfcache.storage_schema import LEGACY_TARGET_TABLES, STORAGE_SCHEMA, seed_storage_adoption
from hfcache.storage_state import TargetState, validate_storage_authority
from tests.fixtures import examples
from tests.fixtures.storage_examples import NOW, OTHER_ARCHIVE, bootstrap, legacy, migrate, policy
from tests.unit.test_library_state import ADMIN
from tests.unit.test_read_projection_schema import _generation, _manifest_statements, _member


def _image(owner):
    """Capture every old row, sequence and accepted SQL definition before migration."""
    tables = owner.query("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")
    return (
        {name: owner.query(f'SELECT * FROM "{name}"') for (name,) in tables},
        owner.query("SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name"),
    )


def _publication(owner, target):
    owner.connection.execute(
        "INSERT INTO upstream_repositories VALUES(1,1,'https://huggingface.co')"
    )
    owner.connection.execute("INSERT INTO revisions VALUES(1,1,1,?)", (examples.SHA,))
    statements = (
        _generation(1, target, "ready"),
        Statement("INSERT INTO placements VALUES(1,?,1,'archived','{}')", (target,)),
        *_manifest_statements(1, target, 1, 1, examples.manifest()),
        _member(1, 1, examples.manifest(), current=True),
    )
    for statement in statements:
        owner.connection.execute(statement.sql, statement.parameters)


@pytest.mark.parametrize("with_publication", [False, True])
def test_unsupported_secondary_legacy_target_refuses_exactly_without_any_row_rewrite(
    tmp_path, with_publication
):
    config = bootstrap(tmp_path / "absent-archive")
    owner = legacy(tmp_path / "state.sqlite", config)
    try:
        owner.connection.execute("INSERT INTO targets VALUES('secondary',?,0)", (OTHER_ARCHIVE,))
        if with_publication:
            _publication(owner, "secondary")
        before = _image(owner)
        with pytest.raises(ValueError, match="unsupported legacy storage targets"):
            migrate(owner, config)
        assert _image(owner) == before
        assert owner.query("SELECT name FROM sqlite_schema WHERE name='storage_targets'") == ()
        assert owner.query("SELECT MAX(version) FROM read_index_schema") == ((12,),)
        assert not config.storage.archive_root.exists()
    finally:
        owner.connection.close()


@pytest.mark.parametrize(("column", "value"), [("archive_id", OTHER_ARCHIVE), ("enabled", 0)])
def test_adoption_requires_exact_original_legacy_identity_and_compatibility_bit(
    tmp_path, column, value
):
    config = bootstrap(tmp_path / "absent-archive")
    owner = legacy(tmp_path / "state.sqlite", config)
    try:
        owner.connection.execute("PRAGMA ignore_check_constraints=ON")
        owner.connection.execute(
            f"UPDATE targets SET {column}=? WHERE target_id='default'", (value,)
        )
        owner.connection.execute("PRAGMA ignore_check_constraints=OFF")
        before = _image(owner)
        with pytest.raises(ValueError, match="unsupported legacy storage targets"):
            migrate(owner, config)
        assert _image(owner) == before
        assert owner.query("SELECT MAX(version) FROM read_index_schema") == ((12,),)
        assert not config.storage.archive_root.exists()
    finally:
        owner.connection.close()


@pytest.mark.parametrize("evidence", ["catalog", "health", "publication"])
def test_orphan_secondary_legacy_evidence_refuses_preserving_original_image(tmp_path, evidence):
    config = bootstrap(tmp_path / "absent-archive")
    owner = legacy(tmp_path / "state.sqlite", config)
    try:
        owner.connection.execute("PRAGMA foreign_keys=OFF")
        if evidence == "publication":
            _publication(owner, "secondary")
        elif evidence == "catalog":
            statement = _generation(1, "secondary", "ready")
            owner.connection.execute(statement.sql, statement.parameters)
        else:
            owner.connection.execute(
                "INSERT INTO target_health VALUES('secondary',1,?,'available','{}',NULL)",
                (NOW,),
            )
        owner.connection.execute("PRAGMA foreign_keys=ON")
        before = _image(owner)
        with pytest.raises(ValueError, match="unsupported legacy target evidence"):
            migrate(owner, config)
        assert _image(owner) == before
        assert owner.query("SELECT MAX(version) FROM read_index_schema") == ((12,),)
        assert not config.storage.archive_root.exists()
    finally:
        owner.connection.close()


def test_every_legacy_target_bearing_table_is_in_the_adoption_evidence_proof(tmp_path):
    config = bootstrap(tmp_path / "absent-archive")
    owner = legacy(tmp_path / "state.sqlite", config)
    try:
        tables = owner.query("SELECT name FROM sqlite_schema WHERE type='table'")
        scoped = {
            name
            for (name,) in tables
            if any(row[1] == "target_id" for row in owner.query(f'PRAGMA table_info("{name}")'))
        }
        assert scoped == {"targets", *LEGACY_TARGET_TABLES}
    finally:
        owner.connection.close()


def test_unselected_original_generations_and_publication_bytes_remain_honest_history(tmp_path):
    config = bootstrap(tmp_path / "absent-archive")
    owner = legacy(tmp_path / "state.sqlite", config)
    try:
        _publication(owner, "default")
        before = _image(owner)[0]
        migrate(owner, config)
        validate_storage_authority(owner.index, config)
        assert owner.query("SELECT projection_generation FROM controller") == ((0,),)
        assert (
            TargetState(owner.index, config).actual_placements("model", examples.REPOSITORY_ID)
            == ()
        )
        for name, rows in before.items():
            query = (
                "SELECT * FROM read_index_schema WHERE version<=12"
                if name == "read_index_schema"
                else f'SELECT * FROM "{name}"'
            )
            assert owner.query(query) == rows
        assert not config.storage.archive_root.exists()
    finally:
        owner.connection.close()


@pytest.mark.parametrize(
    "corruption", ["unmapped-target", "orphan-evidence", "default-disabled", "secondary-enabled"]
)
def test_migrated_authority_rejects_reverse_legacy_identity_or_enabled_mismatch(
    tmp_path, corruption
):
    config = bootstrap(tmp_path / "absent-archive")
    owner = migrate(legacy(tmp_path / "state.sqlite", config), config)
    try:
        if corruption == "unmapped-target":
            owner.connection.execute(
                "INSERT INTO targets VALUES('secondary',?,0)", (OTHER_ARCHIVE,)
            )
        elif corruption == "orphan-evidence":
            owner.connection.execute("PRAGMA foreign_keys=OFF")
            owner.connection.execute(
                "INSERT INTO target_health VALUES('secondary',1,?,'available','{}',NULL)",
                (NOW,),
            )
            owner.connection.execute("PRAGMA foreign_keys=ON")
        elif corruption == "default-disabled":
            owner.connection.execute("PRAGMA ignore_check_constraints=ON")
            owner.connection.execute("UPDATE targets SET enabled=0 WHERE target_id='default'")
            owner.connection.execute("PRAGMA ignore_check_constraints=OFF")
        else:
            target = TargetState(owner.index, config, policy()).create(
                RegisterStorageTarget(
                    name="Second", expected_archive_id=OTHER_ARCHIVE, binding_id="second"
                ),
                ADMIN,
            )
            validate_storage_authority(owner.index, config)
            assert owner.query(
                "SELECT enabled FROM targets WHERE target_id=?", (target.target_id,)
            ) == ((0,),)
            owner.connection.execute("PRAGMA ignore_check_constraints=ON")
            owner.connection.execute(
                "UPDATE targets SET enabled=1 WHERE target_id=?", (target.target_id,)
            )
            owner.connection.execute("PRAGMA ignore_check_constraints=OFF")
        with pytest.raises(OperationError) as error:
            validate_storage_authority(owner.index, config)
        assert error.value.status_code == 503
    finally:
        owner.connection.close()


def test_adoption_preserves_every_old_table_and_sequence_without_archive_io(tmp_path):
    config = bootstrap(tmp_path / "absent-archive")
    owner = legacy(tmp_path / "state.sqlite", config)
    try:
        names = [row[0] for row in owner.query("SELECT name FROM sqlite_schema WHERE type='table'")]
        before = {name: owner.query(f'SELECT * FROM "{name}"') for name in names}
        old_sql = owner.query("SELECT name,sql FROM sqlite_schema ORDER BY name")
        migrate(owner, config)
        for name in names:
            if name == "read_index_schema":
                assert (
                    owner.query("SELECT * FROM read_index_schema WHERE version<=12") == before[name]
                )
            else:
                assert owner.query(f'SELECT * FROM "{name}"') == before[name]
        assert all(
            row in owner.query("SELECT name,sql FROM sqlite_schema ORDER BY name")
            for row in old_sql
        )
        assert not config.storage.archive_root.exists()
        assert owner.query("SELECT target_id,archive_id,original FROM storage_targets") == (
            ("default", examples.ARCHIVE_ID, 1),
        )
        assert owner.query("SELECT target_id,provenance FROM library_destinations") == (
            ("default", "adopted-history"),
        )
        service = TargetState(owner.index, config)
        assert service.get("default").health.status == "unchecked"
        spec = service.get_spec("default")
        assert isinstance(spec, UnboundStorageSpec)
        assert spec.archive_root == str(config.storage.archive_root)
    finally:
        owner.connection.close()


@pytest.mark.parametrize(
    "table",
    [
        "storage_targets",
        "storage_target_specs",
        "storage_target_versions",
        "storage_default_versions",
        "library_destinations",
    ],
)
def test_native_identity_and_history_cannot_be_deleted_or_replaced(tmp_path, table):
    config = bootstrap(tmp_path / "archive")
    owner = migrate(legacy(tmp_path / "state.sqlite", config), config)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            owner.connection.execute(f'DELETE FROM "{table}"')
        with pytest.raises(sqlite3.IntegrityError):
            owner.connection.execute(f'INSERT OR REPLACE INTO "{table}" SELECT * FROM "{table}"')
        with pytest.raises(sqlite3.IntegrityError):
            owner.connection.execute(
                "UPDATE targets SET archive_id=? WHERE target_id='default'",
                ("2ca0c2ab-4665-4afa-ad02-bc8591f92a0d",),
            )
    finally:
        owner.connection.close()


def test_wrong_adoption_rolls_back_and_preserves_original_schema(tmp_path):
    config = bootstrap(tmp_path / "archive")
    owner = legacy(tmp_path / "state.sqlite", config)
    try:
        owner.connection.execute("BEGIN")
        for sql in STORAGE_SCHEMA:
            owner.connection.execute(sql)
        with pytest.raises(ValueError, match="original controller archive"):
            seed_storage_adoption(
                owner.connection,
                config.storage.archive_root,
                "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d",
            )
        owner.connection.execute("ROLLBACK")
        assert owner.query("SELECT name FROM sqlite_schema WHERE name='storage_targets'") == ()
        assert owner.query("SELECT MAX(version) FROM read_index_schema") == ((12,),)
    finally:
        owner.connection.close()


def test_unowned_schema13_storage_mutations_fail_natively(tmp_path):
    config = bootstrap(tmp_path / "archive")
    owner = migrate(legacy(tmp_path / "state.sqlite", config, initialize=False), config)
    try:
        # Construction can inspect honest unbound adoption; it performs no write.
        TargetState(owner.index, config)
        with pytest.raises(sqlite3.IntegrityError):
            owner.connection.execute(
                "INSERT INTO storage_provider_policies VALUES(1,?,?,?)",
                (policy().digest, policy().model_dump_json(), "2026-11-14T00:00:00Z"),
            )
        with pytest.raises(sqlite3.IntegrityError):
            owner.connection.execute(
                "INSERT INTO storage_target_versions SELECT target_id,2,spec_version,"
                "name,folded_name,desired_state,created_at,actor FROM storage_target_versions"
            )
        assert owner.query("SELECT COUNT(*) FROM storage_provider_policies") == ((0,),)
    finally:
        owner.connection.close()
