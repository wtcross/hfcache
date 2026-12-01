"""Real selected schema12 upgrade barriers, images and immutable graph checks."""

import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError

import hfcache.authority_import as authority_module
import hfcache.read_database as database
from hfcache.authority_guard import read_barrier
from hfcache.authority_import import AuthorityImport
from hfcache.authority_selection import decode_marker
from hfcache.database_admin import main as admin_main
from hfcache.database_backup import (
    _ImageIndex,
    inspect_native_replica,
    seal_replica_backup,
    verify_backup,
)
from hfcache.database_backup_models import BackupManifest
from hfcache.database_restore import _operational_budget
from hfcache.database_upgrade_models import UpgradeRootProposal, UpgradeServiceProposal
from hfcache.errors import HfcacheError
from hfcache.job_capacity_schema import CAPACITY_USAGE_SQL
from hfcache.job_state import job_usage_sql
from hfcache.library_state import LibraryState
from hfcache.read_database import Migration, ReadIndex, ReadIndexError
from hfcache.scoped_job_schema import SCOPED_GRANT_BYTES
from tests.fixtures import examples
from tests.fixtures.authority_import_process import ADMIN, bootstrap, settings
from tests.fixtures.database_admin_process import OwnedFactory
from tests.fixtures.database_upgrade_process import (
    freeze,
    old_source_startup,
    predecessor_backup_freeze,
    prepare,
    publish,
    selected_schema12,
)


def marker(path):
    witness = read_barrier(path)
    assert witness is not None
    result = decode_marker(witness)
    assert result.selection is not None
    return result


def test_every_owned_forward_migration_requires_live_qualification(tmp_path, monkeypatch):
    config = bootstrap(tmp_path)
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
    ) as index:
        LibraryState(index, config).initialize(ADMIN)
    original = database.MIGRATIONS
    monkeypatch.setattr(
        database,
        "MIGRATIONS",
        (*original, Migration(("CREATE TABLE upgrade_guard_probe(value TEXT) STRICT",))),
    )
    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
        )
    directory = settings(tmp_path).directory
    assert directory is not None
    with closing(sqlite3.connect(directory / "read-index.sqlite")) as view:
        assert view.execute("PRAGMA user_version").fetchone() == (len(original),)
        assert (
            view.execute("SELECT 1 FROM sqlite_schema WHERE name='upgrade_guard_probe'").fetchone()
            is None
        )


def test_real_accepted12_upgrade_retains_complete_graph_and_requalifies_marker(tmp_path):
    assert len(database.MIGRATIONS) > 12, "requires the real appended target migration"
    data = selected_schema12(tmp_path)
    before = marker(data["marker"])
    assert before.selection is not None
    old_lock = (tmp_path / "database/.owner.lock").stat()
    status, proposal_path = freeze(data)
    assert status == 0
    root = UpgradeRootProposal.decode(proposal_path.read_bytes())
    held = marker(data["marker"])
    assert held.phase == "frozen"
    assert held.selection == before.selection
    old = verify_backup(
        tmp_path / "upgrade-preimage", expected=before.selection, bootstrap=bootstrap(tmp_path)
    )
    assert old.manifest.identity.schema_version == 12
    assert prepare(data, proposal_path) == 0
    assert marker(data["marker"]) == held
    assert publish(data, proposal_path) == 0
    after = marker(data["marker"])
    assert after.phase == "selected"
    assert after.selection is not None
    assert after.selection.schema_version == len(database.MIGRATIONS)
    assert after.selection.model_dump(exclude={"schema_version"}) == before.selection.model_dump(
        exclude={"schema_version"}
    )
    assert (old_lock.st_dev, old_lock.st_ino) == (
        (tmp_path / "database/.owner.lock").stat().st_dev,
        (tmp_path / "database/.owner.lock").stat().st_ino,
    )
    final = verify_backup(
        tmp_path / "upgrade-final", expected=after.selection, bootstrap=bootstrap(tmp_path)
    )
    old_tables = {table.name: table for table in root.preimage_manifest.tables}
    new_tables = {table.name: table for table in final.manifest.tables}
    assert all(
        new_tables[name] == table
        for name, table in old_tables.items()
        if name != "read_index_schema"
    )
    assert not data["archive"].exists()
    assert publish(data, proposal_path, suffix="-repeat") == 0


def test_new_binary_cannot_bypass_old_marker_before_upgrade(tmp_path):
    assert len(database.MIGRATIONS) > 12, "requires the real appended target migration"
    data = selected_schema12(tmp_path)
    config = bootstrap(tmp_path)
    with pytest.raises(HfcacheError):
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            expected_schema_version=len(database.MIGRATIONS),
            require_existing=True,
        )
    observed = marker(data["marker"])
    assert observed.selection is not None
    assert observed.selection.schema_version == 12


def test_real_upgrade_commands_in_a_separate_process(tmp_path):
    assert len(database.MIGRATIONS) > 12, "requires the real appended target migration"
    environment = os.environ | {"PYTHONPATH": str(Path(__file__).parents[2] / "src")}
    result = subprocess.run(
        [sys.executable, "-B", "-m", "tests.fixtures.database_upgrade_process", str(tmp_path)],
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    summary = json.loads(result.stdout.splitlines()[-1])
    assert summary == {
        "status": "PASS",
        "schema_version": len(database.MIGRATIONS),
        "archive_created": False,
    }


def test_supported_prefix_inspection_and_retained_replica_do_not_grant_current_identity(
    tmp_path, monkeypatch
):
    data = selected_schema12(tmp_path)
    selected = marker(data["marker"]).selection
    assert selected is not None
    factory = OwnedFactory(tmp_path)
    with factory("inspect_upgrade", "b" * 64).hold("inspect_upgrade", "b" * 64) as live:
        replica = inspect_native_replica(
            tmp_path / "database",
            bootstrap=bootstrap(tmp_path),
            guard=live,
            workspace=tmp_path / "preimage-inspect",
        )
        image = _ImageIndex(replica.image, time.monotonic() + 60)
        service = AuthorityImport(cast("ReadIndex", image), bootstrap(tmp_path))
        monkeypatch.setattr(
            authority_module,
            "MIGRATIONS",
            (*database.MIGRATIONS, Migration(("CREATE TABLE prefix_probe(value TEXT) STRICT",))),
        )
        with pytest.raises(HfcacheError):
            service.identity()
        assert service.identity(supported_prefix=True) == selected
        retained = seal_replica_backup(
            replica,
            tmp_path / "retained-prefix",
            selection=selected,
            bootstrap=bootstrap(tmp_path),
            guard=live,
        )
        assert retained.manifest.identity == replica.metadata.identity
        assert retained.manifest.logical_digest == replica.metadata.logical_digest
        assert not data["archive"].exists()


@pytest.mark.parametrize("checkpoint", ["upgrade_schema_migrated", "upgrade_image_complete"])
def test_interrupted_service_upgrade_stays_frozen_and_retries_exactly(tmp_path, checkpoint):
    assert len(database.MIGRATIONS) > 12, "requires the real appended target migration"
    data = selected_schema12(tmp_path)
    status, proposal = freeze(data)
    assert status == 0
    preimage = (tmp_path / "upgrade-preimage/database.sqlite").read_bytes()

    def interrupt(stage):
        if stage == checkpoint:
            message = "owned upgrade interruption"
            raise RuntimeError(message)

    with pytest.raises(RuntimeError, match="owned upgrade interruption"):
        admin_main(
            [
                "--server-config",
                str(data["server"]),
                "upgrade-prepare",
                "--root-proposal",
                str(proposal),
                "--workspace",
                str(tmp_path / "interrupted-inspect"),
                "--verify-workspace",
                str(tmp_path / "interrupted-verify"),
            ],
            guard_factory=OwnedFactory(tmp_path),
            authority_selection_file=data["marker"],
            checkpoint=interrupt,
        )
    held = marker(data["marker"])
    assert held.phase == "frozen"
    assert (tmp_path / "upgrade-preimage/database.sqlite").read_bytes() == preimage
    assert prepare(data, proposal, suffix="-resume") == 0
    assert marker(data["marker"]) == held
    assert publish(data, proposal) == 0


def test_changed_original_graph_before_migration_refuses_without_retargeting(tmp_path):
    assert len(database.MIGRATIONS) > 12, "requires the real appended target migration"
    data = selected_schema12(tmp_path)
    status, proposal = freeze(data)
    assert status == 0
    with closing(sqlite3.connect(tmp_path / "database/read-index.sqlite")) as connection:
        connection.execute(
            "INSERT INTO repositories(repository_type,repository_id,folded_id) "
            "VALUES('model','owned/upgrade-drift','owned/upgrade-drift')"
        )
        connection.commit()
    assert prepare(data, proposal) != 0
    held = marker(data["marker"])
    assert held.phase == "frozen"
    with closing(sqlite3.connect(tmp_path / "database/read-index.sqlite")) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (12,)
    assert not (tmp_path / "upgrade-final").exists()


def test_actual_predecessor_source_process_refuses_new_selected_schema_before_sql(tmp_path):
    assert len(database.MIGRATIONS) > 12, "requires the real appended target migration"
    data = selected_schema12(tmp_path)
    status, proposal = freeze(data)
    assert status == 0
    assert prepare(data, proposal) == 0
    assert publish(data, proposal) == 0
    result = old_source_startup(data)
    assert result["refused_codes"] == ["HFAPI023"]
    assert result["isolated_source_only"] is True
    assert result["module_count"] > 20
    assert not data["archive"].exists()


def test_committed_intermediate_prefix_retries_remaining_actual_migrations(tmp_path):
    assert len(database.MIGRATIONS) >= 14, "requires both real appended target migrations"
    data = selected_schema12(tmp_path)
    status, proposal = freeze(data)
    assert status == 0
    commits = 0

    def interrupt(stage):
        nonlocal commits
        if stage == "before_migration_commit":
            commits += 1
            if commits == 2:
                message = "owned interruption before second suffix commit"
                raise RuntimeError(message)

    code = admin_main(
        [
            "--server-config",
            str(data["server"]),
            "upgrade-prepare",
            "--root-proposal",
            str(proposal),
            "--workspace",
            str(tmp_path / "prefix-inspect"),
            "--verify-workspace",
            str(tmp_path / "prefix-verify"),
        ],
        guard_factory=OwnedFactory(tmp_path),
        authority_selection_file=data["marker"],
        checkpoint=interrupt,
    )
    assert code != 0
    assert marker(data["marker"]).phase == "frozen"
    with closing(sqlite3.connect(tmp_path / "database/read-index.sqlite")) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (13,)
    assert prepare(data, proposal, suffix="-remainder") == 0
    assert publish(data, proposal) == 0


def test_changed_live_graph_after_service_seal_cannot_be_published(tmp_path):
    assert len(database.MIGRATIONS) > 12, "requires the real appended target migration"
    data = selected_schema12(tmp_path)
    status, proposal = freeze(data)
    assert status == 0
    assert prepare(data, proposal) == 0
    held = marker(data["marker"])
    preimage = (tmp_path / "upgrade-preimage/database.sqlite").read_bytes()
    final = (tmp_path / "upgrade-final/database.sqlite").read_bytes()
    with closing(sqlite3.connect(tmp_path / "database/read-index.sqlite")) as connection:
        connection.execute(
            "INSERT INTO repositories(repository_type,repository_id,folded_id) "
            "VALUES('model','owned/upgrade-drift','owned/upgrade-drift')"
        )
        connection.commit()
    assert publish(data, proposal) != 0
    assert marker(data["marker"]) == held
    assert (tmp_path / "upgrade-preimage/database.sqlite").read_bytes() == preimage
    assert (tmp_path / "upgrade-final/database.sqlite").read_bytes() == final


def test_old_backup_command_cannot_implicitly_upgrade_even_with_fresh_guard(tmp_path):
    assert len(database.MIGRATIONS) > 12, "requires the real appended target migration"
    data = selected_schema12(tmp_path)
    proposal = predecessor_backup_freeze(data)
    result = admin_main(
        [
            "--server-config",
            str(data["server"]),
            "backup",
            "--root-proposal",
            str(proposal),
            "--workspace",
            str(tmp_path / "new-binary-backup"),
        ],
        guard_factory=OwnedFactory(tmp_path),
        authority_selection_file=data["marker"],
    )
    assert result != 0
    assert marker(data["marker"]).phase == "frozen"
    with closing(sqlite3.connect(tmp_path / "database/read-index.sqlite")) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (12,)
    assert not (tmp_path / "old-final").exists()


def proposal_values():
    """Inert complete private shapes; these do not qualify images or authority."""
    selection = examples.authority_marker().selection
    assert selection is not None
    checksums = tuple(item.checksum for item in database.MIGRATIONS[:12])
    original = examples.database_backup_manifest()
    identity = original.identity.model_copy(
        update={
            "controller_id": selection.controller_id,
            "archive_id": selection.archive_id,
            "lock_inode": selection.lock_inode,
            "owner_device": "1",
            "bootstrap_digest": selection.bootstrap_digest,
            "schema_version": 12,
            "migration_checksums": checksums,
        }
    )
    preimage = BackupManifest.model_validate_json(
        original.model_copy(
            update={
                "identity": identity,
                "selection": selection,
                "generation": selection.generation,
            }
        ).model_dump_json()
    )
    root = UpgradeRootProposal(
        schema_version=1,
        transition_id="a" * 32,
        server_config_digest="a" * 64,
        bootstrap_digest=selection.bootstrap_digest,
        database_directory="/owned/database",
        database_owner_uid=1000,
        database_owner_gid=1000,
        cutover_proposal="/owned/original.json",
        cutover_proposal_digest="b" * 64,
        initial_selection=selection,
        preimage_bundle="/owned/preimage",
        preimage_manifest=preimage,
        preimage_manifest_digest="c" * 64,
        target_checksums=(*checksums, "e" * 64),
        final_backup="/owned/final",
        service_proposal="/owned/prepared.json",
        qualification_profile_digest="d" * 64,
        root_guard_digest="f" * 64,
    )
    service = UpgradeServiceProposal(
        schema_version=1,
        root_proposal="/owned/root.json",
        root_proposal_digest="b" * 64,
        transition_id="a" * 32,
        publication_id="e" * 32,
        selection=selection,
        final_backup="/owned/final",
        final_manifest_digest="c" * 64,
        service_guard_digest="f" * 64,
    )
    return root, service


@pytest.mark.parametrize("model_index", [0, 1])
@pytest.mark.parametrize("version", [True, False, 1.0, 0, 2, "1"])
def test_private_upgrade_versions_reject_coercion_old_and_future_shapes(model_index, version):
    value = proposal_values()[model_index]
    model = type(value)
    valid = value.model_dump(mode="json")
    assert model.model_validate_json(json.dumps(valid)) == value
    invalid = valid | {"schema_version": version}
    with pytest.raises(ValidationError):
        model.model_validate(invalid)
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps(invalid))


def test_actual_queued12_intent_rows_are_preserved_with_adopted14_scope(tmp_path):
    data = selected_schema12(tmp_path, queued_job=True)
    with closing(sqlite3.connect(tmp_path / "database/read-index.sqlite")) as connection:
        legacy_bytes = connection.execute(
            "SELECT (" + job_usage_sql(storage_owned=False) + ")"
        ).fetchone()[0]
        _operational_budget(connection, legacy_bytes)
    status, proposal = freeze(data)
    assert status == 0
    assert prepare(data, proposal) == 0
    assert publish(data, proposal) == 0
    with closing(sqlite3.connect(tmp_path / "database/read-index.sqlite")) as connection:
        assert (
            tuple(connection.execute("SELECT * FROM jobs ORDER BY job_id")) == data["native_jobs"]
        )
        assert (
            tuple(connection.execute("SELECT * FROM job_specifications ORDER BY job_id"))
            == data["native_specs"]
        )
        scoped = connection.execute(
            "SELECT target_id,spec_version,provenance FROM job_storage_scopes WHERE job_id=?",
            (data["native_job_id"],),
        ).fetchone()
        assert scoped == ("default", 1, "adopted-history")
        legacy_bytes = connection.execute(
            "SELECT (" + job_usage_sql(storage_owned=False) + ")"
        ).fetchone()[0]
        scope_bytes = connection.execute(
            "SELECT SUM(byte_count) FROM job_storage_scopes"
        ).fetchone()[0]
        current_bytes = connection.execute(
            "SELECT (" + job_usage_sql(storage_owned=True, scoped=True, capacity=True) + ")"
        ).fetchone()[0]
        capacity_bytes = connection.execute("SELECT " + CAPACITY_USAGE_SQL).fetchone()[0]
        assert current_bytes == legacy_bytes + scope_bytes + 2 * SCOPED_GRANT_BYTES + capacity_bytes
        assert scope_bytes > 1024
        with pytest.raises(HfcacheError):
            _operational_budget(connection, legacy_bytes)
        _operational_budget(connection, current_bytes)
    assert not data["archive"].exists()


def test_interrupted_root_proposal_requires_explicit_exact_freeze_repair(tmp_path):
    data = selected_schema12(tmp_path)
    before = marker(data["marker"])

    def interrupt(stage):
        if stage == "upgrade_root_proposal_complete":
            message = "owned freeze interruption"
            raise RuntimeError(message)

    with pytest.raises(RuntimeError, match="owned freeze interruption"):
        admin_main(
            [
                "--server-config",
                str(data["server"]),
                "upgrade-freeze",
                "--transition-id",
                "a" * 32,
                "--cutover-proposal",
                str(data["root_proposal"]),
                "--preimage",
                str(tmp_path / "upgrade-preimage"),
                "--final-backup",
                str(tmp_path / "upgrade-final"),
                "--service-proposal",
                str(tmp_path / "upgrade-prepared.json"),
                "--workspace",
                str(tmp_path / "upgrade-root-inspection"),
            ],
            guard_factory=OwnedFactory(tmp_path),
            authority_selection_file=data["marker"],
            checkpoint=interrupt,
        )
    assert marker(data["marker"]) == before
    proposal = tmp_path / (".authority.json." + "a" * 32 + ".proposal")
    retained = (tmp_path / "upgrade-preimage/database.sqlite").read_bytes()
    assert (
        admin_main(
            [
                "--server-config",
                str(data["server"]),
                "upgrade-repair-freeze",
                "--root-proposal",
                str(proposal),
                "--workspace",
                str(tmp_path / "repair-inspect"),
            ],
            guard_factory=OwnedFactory(tmp_path),
            authority_selection_file=data["marker"],
        )
        == 0
    )
    assert marker(data["marker"]).phase == "frozen"
    assert (tmp_path / "upgrade-preimage/database.sqlite").read_bytes() == retained
    assert prepare(data, proposal) == 0
    assert publish(data, proposal) == 0
