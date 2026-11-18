"""INV025/026 real protected metadata-only migration15; no Root/NFS/profile proof."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

import hfcache.read_database as database
from hfcache.authority_guard import read_barrier
from hfcache.authority_selection import identity_digest
from hfcache.database_admin import main as admin_main
from hfcache.database_backup import verify_backup
from hfcache.database_upgrade_models import UpgradeRootProposal
from hfcache.read_database import ReadIndex, ReadIndexError
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from hfcache.storage_provider_schema import STORAGE_PROVIDER_SCHEMA
from hfcache.storage_provider_state import StorageProviderState, validate_storage_provider_state
from hfcache.storage_state import TargetState
from tests.fixtures.authority_import_process import bootstrap, settings
from tests.fixtures.database_admin_process import OwnedFactory, invoke, seed, workflow
from tests.fixtures.database_upgrade_process import freeze, prepare, publish
from tests.fixtures.storage_examples import policy
from tests.fixtures.storage_provider_migration_process import current_marker, selected_schema14
from tests.unit.test_database_admin import finish_child, maintenance, owned_child
from tests.unit.test_storage_provider_original_checkpoint_sql import (
    checkpoint_facts,
    claim_original,
    insert_checkpoint,
)


def test_normal_chain_registers_existing15_only_and_preserves_accepted_prefix():
    assert len(database.MIGRATIONS) == 15
    assert database.MIGRATIONS[14].statements == STORAGE_PROVIDER_SCHEMA
    digest = hashlib.sha256(
        json.dumps([m.checksum for m in database.MIGRATIONS[:14]], separators=(",", ":")).encode()
    ).hexdigest()
    assert digest == "d9eb7bedba679c31ba7d8578f24db9318e7362991e19e44df46ff6f153f52f9d"


def test_fresh_actual_cutover_seals15_without_archive_or_provider_effects(tmp_path):
    data = seed(tmp_path)
    workflow(data)
    selected = current_marker(data).selection
    assert selected is not None
    assert selected.schema_version == 15
    image = verify_backup(
        tmp_path / "selected-image", expected=selected, bootstrap=bootstrap(tmp_path)
    )
    assert image.manifest.identity.schema_version == 15
    with ReadIndex(
        settings(tmp_path),
        archive_root=data["archive"],
        archive_id=selected.archive_id,
        require_existing=True,
        expected_schema_version=15,
    ) as index:
        validate_storage_provider_state(index)
        with index.snapshot() as view:
            assert view.query("SELECT COUNT(*) FROM storage_provider_execution_contexts") == ((0,),)
            assert view.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((0,),)
            assert view.query(
                "SELECT COUNT(*) FROM job_schedule_versions WHERE import_json IS NOT NULL"
            ) == ((1,),)
            assert view.query(
                "SELECT COUNT(*) FROM job_schedule_versions WHERE import_json IS NOT NULL "
                "AND json_extract(definition_json,'$.enabled') IS 1"
            ) == ((0,),)
    assert not data["archive"].exists()


def test_actual_selected14_refuses_ordinary_open_then_maintenance_preserves_graph(tmp_path):
    data = selected_schema14(tmp_path)
    before = current_marker(data)
    assert before.selection is not None
    assert before.selection.schema_version == 14
    lock = (tmp_path / "database/.owner.lock").stat()
    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path),
            archive_root=data["archive"],
            archive_id=before.selection.archive_id,
            require_existing=True,
            expected_schema_version=15,
        )
    status, proposal = freeze(data)
    assert status == 0
    record = UpgradeRootProposal.decode(proposal.read_bytes())
    assert record.initial_selection == before.selection
    assert prepare(data, proposal) == 0
    assert current_marker(data).phase == "frozen"
    assert publish(data, proposal) == 0
    after = current_marker(data)
    assert after.selection is not None
    assert after.selection.schema_version == 15
    assert after.selection.model_dump(exclude={"schema_version"}) == before.selection.model_dump(
        exclude={"schema_version"}
    )
    old = verify_backup(
        tmp_path / "upgrade-preimage", expected=before.selection, bootstrap=bootstrap(tmp_path)
    )
    new = verify_backup(
        tmp_path / "upgrade-final", expected=after.selection, bootstrap=bootstrap(tmp_path)
    )
    new_tables = {item.name: item for item in new.manifest.tables}
    for table in old.manifest.tables:
        if table.name != "read_index_schema":
            assert new_tables[table.name] == table
    assert (lock.st_dev, lock.st_ino) == (
        (tmp_path / "database/.owner.lock").stat().st_dev,
        (tmp_path / "database/.owner.lock").stat().st_ino,
    )
    assert (
        new.manifest.identity.migration_checksums[:14] == old.manifest.identity.migration_checksums
    )
    assert not data["archive"].exists()


def test_migration15_rollback_before_commit_retains14_frozen_and_retries_supported_route(tmp_path):
    data = selected_schema14(tmp_path)
    before = current_marker(data)
    status, proposal = freeze(data)
    assert status == 0
    preimage = (tmp_path / "upgrade-preimage/database.sqlite").read_bytes()

    observed = []

    def interrupt(phase):
        if phase == "before_migration_commit":
            observed.append(phase)
            message = "owned migration15 precommit interruption"
            raise RuntimeError(message)

    result = admin_main(
        [
            "--server-config",
            str(data["server"]),
            "upgrade-prepare",
            "--root-proposal",
            str(proposal),
            "--workspace",
            str(tmp_path / "failed-inspect"),
            "--verify-workspace",
            str(tmp_path / "failed-verify"),
        ],
        guard_factory=OwnedFactory(tmp_path),
        authority_selection_file=data["marker"],
        checkpoint=interrupt,
    )
    assert result == 20
    assert observed == ["before_migration_commit"]
    assert current_marker(data).phase == "frozen"
    assert current_marker(data).selection == before.selection
    with closing(sqlite3.connect(tmp_path / "database/read-index.sqlite")) as native:
        assert native.execute("PRAGMA user_version").fetchone() == (14,)
        assert (
            native.execute(
                "SELECT name FROM sqlite_schema WHERE name='storage_provider_execution_contexts'"
            ).fetchall()
            == []
        )
    assert (tmp_path / "upgrade-preimage/database.sqlite").read_bytes() == preimage
    assert prepare(data, proposal, suffix="-retry") == 0
    assert publish(data, proposal) == 0
    assert not data["archive"].exists()


def test_actual_process14_to15_and_predecessor_refusal_never_open_archive(tmp_path):
    environment = os.environ | {"PYTHONPATH": str(Path(__file__).parents[2] / "src")}
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "tests.fixtures.storage_provider_migration_process",
            str(tmp_path),
        ],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    receipt = json.loads(result.stdout.splitlines()[-1])
    assert receipt["before"] == 14
    assert receipt["after"] == 15
    assert receipt["old_refused"] == ["HFAPI023"]
    assert receipt["old_source"] == "23374156a69581782d2a416030df54aee2b20d6d"
    assert receipt["archive_created"] is False
    assert receipt["installed_qualification"] is False


@pytest.mark.parametrize("kind", ["backup", "restore"])
def test_registered15_actual_protected_backup_restore_retains_legacy_history_and_holds(
    tmp_path, kind
):
    data = selected_schema14(tmp_path, legacy_state="queued")
    status, upgrade_proposal = freeze(data)
    assert status == 0
    assert prepare(data, upgrade_proposal) == 0
    assert publish(data, upgrade_proposal) == 0
    selected = current_marker(data).selection
    assert selected is not None
    before = verify_backup(
        tmp_path / "upgrade-final", expected=selected, bootstrap=bootstrap(tmp_path)
    )
    assert before.manifest.identity.schema_version == 15
    output, proposal = maintenance(
        data, kind, restore_backup=tmp_path / "upgrade-final" if kind == "restore" else None
    )
    arguments = [kind, "--root-proposal", proposal, "--workspace", output / "service-replica"]
    if kind == "restore":
        arguments.extend(["--restore-workspace", output / "restore-work"])
    assert invoke(data, *arguments) == 0
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            proposal,
            "--proposal",
            output / "prepared.json",
            "--workspace",
            output / "root-final-replica",
        )
        == 0
    )
    observed = current_marker(data)
    assert observed.phase == ("restore_hold" if kind == "restore" else "selected")
    assert observed.selection == selected
    after = verify_backup(output / "final-image", expected=selected, bootstrap=bootstrap(tmp_path))
    assert after.manifest.identity.schema_version == 15
    with ReadIndex(
        settings(tmp_path),
        archive_root=data["archive"],
        archive_id=selected.archive_id,
        require_existing=True,
        expected_schema_version=15,
    ) as index:
        validate_storage_provider_state(index)
        with index.snapshot() as view:
            assert (
                view.query("SELECT * FROM storage_provider_operations ORDER BY operation_id")
                == data["legacy_operations"]
            )
            assert view.query("SELECT * FROM storage_provider_legacy_operations") == (
                ("e" * 32, "legacy-unqualified"),
            )
            assert view.query("SELECT COUNT(*) FROM storage_provider_execution_contexts") == ((0,),)
            if kind == "restore":
                assert view.query("SELECT state FROM database_restores") == (("held",),)
    assert not data["archive"].exists()


def test_registered15_cannot_silently_restore_retained14_preimage(tmp_path):
    data = selected_schema14(tmp_path)
    status, proposal = freeze(data)
    assert status == 0
    assert prepare(data, proposal) == 0
    assert publish(data, proposal) == 0
    selected = current_marker(data)
    output = tmp_path / "old-restore"
    output.mkdir(mode=0o700)
    status = invoke(
        data,
        "freeze",
        "--kind",
        "restore",
        "--transition-id",
        "8" * 32,
        "--cutover-proposal",
        data["root_proposal"],
        "--final-backup",
        output / "final-image",
        "--service-proposal",
        output / "prepared.json",
        "--workspace",
        output / "root-replica",
        "--restore-backup",
        tmp_path / "upgrade-preimage",
        "--current-backup",
        output / "current-image",
        "--release-backup",
        output / "release-image",
        "--release-proposal",
        output / "released.json",
    )
    assert status != 0
    assert current_marker(data) == selected
    with closing(sqlite3.connect(tmp_path / "database/read-index.sqlite")) as native:
        assert native.execute("PRAGMA user_version").fetchone() == (15,)
    assert not data["archive"].exists()


def test_live_original14_sql_startup_owner_blocks_upgrade_until_actual_join(tmp_path):
    data = selected_schema14(tmp_path)
    before = current_marker(data)
    child, identity = owned_child(data, "hold-selected", "--schema-prefix", "14")
    try:
        status, proposal = freeze(data)
        assert status != 0
        assert child.poll() is None
        assert current_marker(data) == before
        assert not proposal.exists()
    finally:
        finish_child(child)
    assert child.returncode == 0
    # Supply the actual joined original process identity to the owned-only fence.
    root = tmp_path
    status = invoke(
        data,
        "upgrade-freeze",
        "--transition-id",
        "a" * 32,
        "--cutover-proposal",
        data["root_proposal"],
        "--preimage",
        root / "upgrade-preimage",
        "--final-backup",
        root / "upgrade-final",
        "--service-proposal",
        root / "upgrade-prepared.json",
        "--workspace",
        root / "upgrade-root-inspection",
        members=(identity,),
    )
    assert status == 0
    assert prepare(data, proposal) == 0
    assert publish(data, proposal) == 0
    final = current_marker(data)
    assert final.selection is not None
    assert final.selection.schema_version == 15
    assert not data["archive"].exists()


@pytest.mark.parametrize("kind", ["backup", "restore"])
def test_native_registered15_checkpoint_row_survives_protected_backup_restore(tmp_path, kind):
    data = seed(tmp_path)
    workflow(data)
    selected = current_marker(data).selection
    assert selected is not None
    config = bootstrap(tmp_path)
    barrier = read_barrier(data["marker"])
    assert barrier is not None
    scope = ProviderInventoryScope(
        selected.controller_id, identity_digest(selected), barrier.digest
    )
    with ReadIndex(
        settings(tmp_path),
        archive_root=data["archive"],
        archive_id=selected.archive_id,
        require_existing=True,
        expected_schema_version=15,
    ) as index:
        targets = TargetState(index, config, policy())
        state = StorageProviderState(targets)
        _, _, operation = claim_original((index, config, targets, None, state))
        facts = checkpoint_facts(
            state, operation, controller_id=selected.controller_id, scope=scope
        )
        insert_checkpoint(state, facts)
        with index.snapshot() as view:
            original = view.query("SELECT * FROM storage_provider_original_checkpoints")
            assert len(original) == 1
        validate_storage_provider_state(index)
    # Actual private maintenance builds fresh15 backup before any restore.
    output, proposal = maintenance(data, "backup", transition="7" * 32)
    assert (
        invoke(
            data, "backup", "--root-proposal", proposal, "--workspace", output / "service-replica"
        )
        == 0
    )
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            proposal,
            "--proposal",
            output / "prepared.json",
            "--workspace",
            output / "root-final-replica",
        )
        == 0
    )
    saved = verify_backup(output / "final-image", expected=selected, bootstrap=config)
    assert (
        next(
            t for t in saved.manifest.tables if t.name == "storage_provider_original_checkpoints"
        ).row_count
        == 1
    )
    if kind == "restore":
        restored, root_proposal = maintenance(
            data, "restore", restore_backup=output / "final-image", transition="6" * 32
        )
        assert (
            invoke(
                data,
                "restore",
                "--root-proposal",
                root_proposal,
                "--workspace",
                restored / "service-replica",
                "--restore-workspace",
                restored / "restore-work",
            )
            == 0
        )
        assert (
            invoke(
                data,
                "publish",
                "--root-proposal",
                root_proposal,
                "--proposal",
                restored / "prepared.json",
                "--workspace",
                restored / "root-final-replica",
            )
            == 0
        )
        assert current_marker(data).phase == "restore_hold"
    with ReadIndex(
        settings(tmp_path),
        archive_root=data["archive"],
        archive_id=selected.archive_id,
        require_existing=True,
        expected_schema_version=15,
    ) as index:
        validate_storage_provider_state(index)
        with index.snapshot() as view:
            assert view.query("SELECT * FROM storage_provider_original_checkpoints") == original
    assert not data["archive"].exists()
