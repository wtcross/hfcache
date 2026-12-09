"""INV025/026 real protected metadata-only migrations 15 through 22; no Root/NFS/profile proof."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

import hfcache.authority_import as authority
import hfcache.database_backup as backup
import hfcache.read_database as database
from hfcache.authority_guard import read_barrier
from hfcache.authority_selection import identity_digest
from hfcache.database_admin import main as admin_main
from hfcache.database_backup import _metadata, verify_backup
from hfcache.database_upgrade_models import UpgradeRootProposal
from hfcache.errors import OperationError
from hfcache.job_capacity_schema import (
    CAPACITY_SCHEMA,
    PUBLICATION_CAPACITY_SCHEMA,
    capacity_schema_current,
)
from hfcache.read_database import ReadIndex, ReadIndexError
from hfcache.scoped_job_schema import SCOPED_JOB_SCHEMA, scoped_job_schema_current
from hfcache.storage_provider_absence_schema import REALIZATION_ABSENCE_SCHEMA
from hfcache.storage_provider_initialization_absence_schema import (
    INITIALIZATION_ABSENCE_SCHEMA,
    provider_evidence_schema_current,
)
from hfcache.storage_provider_inventory import _PUBLICATION_KEY, ProviderIdentityPublication
from hfcache.storage_provider_inventory_codec import (
    ProviderInventoryScope,
    canonical,
    decode_identity_evidence,
)
from hfcache.storage_provider_physical_schema import PHYSICAL_ID_SCHEMA
from hfcache.storage_provider_protocol import (
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
)
from hfcache.storage_provider_schema import STORAGE_PROVIDER_SCHEMA
from hfcache.storage_provider_state import StorageProviderState, validate_storage_provider_state
from hfcache.storage_state import TargetState
from tests.fixtures.authority_import_process import bootstrap, settings
from tests.fixtures.database_admin_process import OwnedFactory, invoke, seed, workflow
from tests.fixtures.database_upgrade_process import freeze, prepare, publish
from tests.fixtures.examples import storage_provider_identity_document
from tests.fixtures.storage_examples import policy
from tests.fixtures.storage_provider_migration_process import current_marker, selected_predecessor
from tests.unit.test_database_admin import finish_child, maintenance, owned_child
from tests.unit.test_storage_provider_inventory import commit_identity
from tests.unit.test_storage_provider_original_checkpoint_sql import (
    checkpoint_facts,
    claim_original,
    insert_checkpoint,
)
from tests.unit.test_storage_provider_state import OwnedStoppedCustody


def test_schema22_appends_to_exact_accepted_prefix():
    assert len(database.MIGRATIONS) == 22
    assert database.MIGRATIONS[21].statements == PUBLICATION_CAPACITY_SCHEMA
    assert database.MIGRATIONS[20].checksum == (
        "1c7723822d410bd453463dec03c8e673cdd649761b1814adaddbacf078db5ae6"
    )
    assert (
        database.MIGRATIONS[19].checksum
        == "7b98dba7404810e572a1c13f25f68894c93758c11ea8dfcaeec36b6d6a458565"
    )
    assert (
        database.MIGRATIONS[18].checksum
        == "a6af3b2a2a7445c7bcaf60e23f90b4199f3de3775d2cffd75ab67a580c6a2c8b"
    )
    assert (
        database.MIGRATIONS[17].checksum
        == "360dbee02efcf422508cc5bb20e6acd9e18976ab52f7832c8cfbf5d8d0580003"
    )
    assert database.MIGRATIONS[15].statements == REALIZATION_ABSENCE_SCHEMA
    assert database.MIGRATIONS[16].statements == PHYSICAL_ID_SCHEMA
    assert database.MIGRATIONS[17].statements == INITIALIZATION_ABSENCE_SCHEMA
    assert (
        database.MIGRATIONS[16].checksum
        == "1efbcc681c6d0e2c103d03b0e033af3b799ef6448b04a25d69d306711e8ce074"
    )
    assert (
        database.MIGRATIONS[15].checksum
        == "e5966fbe8da3e88b875d26160407e9d67a642b72aff041a98ca08445ddafe4a9"
    )
    assert (
        database.MIGRATIONS[14].checksum
        == "8b78f6901fe84172a38a03e65c26ba8f97483928ea07e077874921cee01a76fc"
    )
    assert database.MIGRATIONS[14].statements == STORAGE_PROVIDER_SCHEMA
    digest = hashlib.sha256(
        json.dumps([m.checksum for m in database.MIGRATIONS[:14]], separators=(",", ":")).encode()
    ).hexdigest()
    assert digest == "d9eb7bedba679c31ba7d8578f24db9318e7362991e19e44df46ff6f153f52f9d"


def test_fresh_actual_cutover_seals_current_without_archive_or_provider_effects(tmp_path):
    data = seed(tmp_path)
    workflow(data)
    selected = current_marker(data).selection
    assert selected is not None
    assert selected.schema_version == len(database.MIGRATIONS)
    image = verify_backup(
        tmp_path / "selected-image", expected=selected, bootstrap=bootstrap(tmp_path)
    )
    assert image.manifest.identity.schema_version == len(database.MIGRATIONS)
    with ReadIndex(
        settings(tmp_path),
        archive_root=data["archive"],
        archive_id=selected.archive_id,
        require_existing=True,
        expected_schema_version=len(database.MIGRATIONS),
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


@pytest.mark.parametrize("replace", [False, True])
def test_current_schema_keeps_registered_absence_constraints_even_if_empty(tmp_path, replace):
    config = bootstrap(tmp_path)
    options = {"archive_root": config.storage.archive_root, "archive_id": config.storage.archive_id}
    with ReadIndex(settings(tmp_path), **options) as index:
        image = index.path
    # Damage only an owned, closed test database, keeping the accepted checksum intact.
    with closing(sqlite3.connect(image)) as connection:
        connection.execute("DROP TRIGGER storage_provider_absence_scope")
        if replace:
            connection.execute(
                "CREATE TRIGGER storage_provider_absence_scope BEFORE INSERT ON "
                "storage_provider_realization_absences BEGIN SELECT 1; END"
            )
        assert connection.execute(
            "SELECT checksum FROM read_index_schema WHERE version=16"
        ).fetchone() == (database.MIGRATIONS[15].checksum,)
    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path),
            require_existing=True,
            expected_schema_version=len(database.MIGRATIONS),
            **options,
        )
    with pytest.raises(OperationError):
        _metadata(image, "a" * 64, deadline=time.monotonic() + 30)


@pytest.mark.parametrize("version", [14, 15, 16, 17, 18, 19, 20, 21])
def test_selected_predecessor_refuses_ordinary_open_then_maintenance_preserves_graph(
    tmp_path, version
):
    data = selected_predecessor(tmp_path, version=version)
    before = current_marker(data)
    assert before.selection is not None
    assert before.selection.schema_version == version
    lock = (tmp_path / "database/.owner.lock").stat()
    with pytest.raises(ReadIndexError):
        ReadIndex(
            settings(tmp_path),
            archive_root=data["archive"],
            archive_id=before.selection.archive_id,
            require_existing=True,
            expected_schema_version=len(database.MIGRATIONS),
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
    assert after.selection.schema_version == len(database.MIGRATIONS)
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
        new.manifest.identity.migration_checksums[:version]
        == old.manifest.identity.migration_checksums
    )
    assert not data["archive"].exists()


@pytest.mark.parametrize("version", [14, 17, 18, 21])
def test_migration_rollback_before_commit_preserves_frozen_predecessor_and_retries(
    tmp_path, version
):
    data = selected_predecessor(tmp_path, version=version)
    before = current_marker(data)
    status, proposal = freeze(data)
    assert status == 0
    preimage = (tmp_path / "upgrade-preimage/database.sqlite").read_bytes()

    observed = []

    def interrupt(phase):
        if phase == "before_migration_commit":
            observed.append(phase)
            message = "owned precommit interruption"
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
        assert native.execute("PRAGMA user_version").fetchone() == (version,)
        if version in {17, 18}:
            assert provider_evidence_schema_current(native, version)
            assert provider_evidence_schema_current(native, 18) == (version == 18)
        elif version == 21:
            assert capacity_schema_current(native, 21)
            assert not capacity_schema_current(native, 22)
        else:
            assert not native.execute(
                "SELECT name FROM sqlite_schema WHERE name='storage_provider_execution_contexts'"
            ).fetchall()
    assert (tmp_path / "upgrade-preimage/database.sqlite").read_bytes() == preimage
    assert prepare(data, proposal, suffix="-retry") == 0
    assert publish(data, proposal) == 0
    assert not data["archive"].exists()


def _populate_both_legacy_identity_tables(root, monkeypatch):
    data = selected_predecessor(root, version=16)
    selected = current_marker(data).selection
    barrier = read_barrier(data["marker"])
    assert selected is not None
    assert barrier is not None
    scope = ProviderInventoryScope(
        selected.controller_id, identity_digest(selected), barrier.digest
    )
    prefix = database.MIGRATIONS[:16]
    with monkeypatch.context() as predecessor:
        for module in (database, authority, backup):
            predecessor.setattr(module, "MIGRATIONS", prefix)
        config = bootstrap(root)
        with ReadIndex(
            settings(root),
            archive_root=data["archive"],
            archive_id=selected.archive_id,
            require_existing=True,
            expected_schema_version=16,
        ) as index:
            targets = TargetState(index, config, policy())
            state = StorageProviderState(targets)
            _, _, operation = claim_original((index, config, targets, None, state))
            checkpoint = checkpoint_facts(
                state, operation, controller_id=selected.controller_id, scope=scope
            )
            insert_checkpoint(state, checkpoint)
            request = state.request(operation.operation_id)
            document, message = storage_provider_identity_document(
                request,
                owner_id=checkpoint.message.owner_id,
                physical=(checkpoint.filesystem_id, checkpoint.root_inode),
            )
            envelope = json.loads(message.canonical_bytes)
            envelope["controller_id"] = scope.controller_id
            message = decode_request(encode_request(envelope))
            receipt = json.loads(document["receipt_json"])
            receipt["controller_id"] = scope.controller_id
            document.update(
                receipt_json=decode_reply(encode_reply(receipt)).canonical_bytes.decode(),
                selection_digest=scope.selection_digest,
                epoch_digest=scope.epoch_digest,
            )
            facts = decode_identity_evidence(canonical(document), message=message)
            custody = OwnedStoppedCustody(message.operation_id, message.owner_id, request.digest)
            proof = ProviderIdentityPublication(facts, custody, _key=_PUBLICATION_KEY)
            assert commit_identity(state, operation, proof, custody).state == "succeeded"
            validate_storage_provider_state(index)
    return data


_IDENTITY_TABLES = ("storage_provider_identity_evidence", "storage_provider_original_checkpoints")


def _native_catalog_and_rows(path):
    with closing(sqlite3.connect(path)) as connection:
        catalog = dict(connection.execute("SELECT name,sql FROM sqlite_schema"))
        rows = {
            table: tuple(connection.execute("SELECT * FROM " + table)) for table in _IDENTITY_TABLES
        }
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()
        return catalog, rows


def _require_migrated_catalog(before_catalog, after_catalog):
    assert before_catalog.keys() - after_catalog.keys() == {"one_active_archive_workflow"}
    changed = {
        name
        for name in before_catalog.keys() & after_catalog.keys()
        if before_catalog[name] != after_catalog[name]
    }
    assert changed == {
        *_IDENTITY_TABLES,
        "storage_provider_realization_absences",
        "storage_provider_absence_scope",
        "storage_provider_absence_result",
        "job_attempts",
        "job_specifications",
        "job_storage_scope_insert",
        "job_storage_scope_capture",
        "job_storage_scope_seal",
        "attempt_begin_claimed",
        "worker_message_admission",
    }
    added = after_catalog.keys() - before_catalog.keys()
    scheme_triggers = {table + "_filesystem_scheme" for table in _IDENTITY_TABLES}
    assert scheme_triggers <= added
    implicit = {name for name in added if after_catalog[name] is None}
    assert implicit == {
        "sqlite_autoindex_job_capacity_leaves_1",
        "sqlite_autoindex_job_capacity_pins_1",
        "sqlite_autoindex_job_capacity_retirements_2",
        "sqlite_autoindex_job_fair_visits_2",
    }
    scheduler_objects = (added - scheme_triggers - implicit) | {"worker_message_admission"}
    assert {after_catalog[name] for name in scheduler_objects} == {
        sql
        for sql in (*SCOPED_JOB_SCHEMA, *CAPACITY_SCHEMA)
        if sql.startswith("CREATE ") and not sql.startswith("CREATE TRIGGER capacity_proposal ")
    } | {PUBLICATION_CAPACITY_SCHEMA[1]}


def test_populated_schema16_rebuild_rolls_back_then_preserves_native_history(tmp_path, monkeypatch):
    data = _populate_both_legacy_identity_tables(tmp_path, monkeypatch)
    image = tmp_path / "database/read-index.sqlite"
    before = _native_catalog_and_rows(image)
    assert all(len(rows) == 1 for rows in before[1].values())
    initial = current_marker(data).selection
    assert initial is not None
    assert initial.schema_version == 16
    status, proposal = freeze(data)
    assert status == 0
    preimage = (tmp_path / "upgrade-preimage/database.sqlite").read_bytes()
    interruptions = []

    def interrupt(phase):
        if phase == "before_migration_commit":
            interruptions.append(phase)
            reason = "owned schema-17 interruption after rebuilding both tables"
            raise RuntimeError(reason)

    result = admin_main(
        [
            "--server-config",
            str(data["server"]),
            "upgrade-prepare",
            "--root-proposal",
            str(proposal),
            "--workspace",
            str(tmp_path / "fault-stage"),
            "--verify-workspace",
            str(tmp_path / "fault-verify"),
        ],
        guard_factory=OwnedFactory(tmp_path),
        authority_selection_file=data["marker"],
        checkpoint=interrupt,
    )
    assert result == 20
    assert interruptions == ["before_migration_commit"]
    marker = current_marker(data)
    assert marker.phase == "frozen"
    assert marker.selection == initial
    assert _native_catalog_and_rows(image) == before
    assert (tmp_path / "upgrade-preimage/database.sqlite").read_bytes() == preimage
    with closing(sqlite3.connect(image)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (16,)
    assert prepare(data, proposal, suffix="-retry") == 0
    assert publish(data, proposal) == 0
    selected = current_marker(data).selection
    assert selected is not None
    assert selected.schema_version == len(database.MIGRATIONS)
    after_catalog, after_rows = _native_catalog_and_rows(image)
    before_catalog, before_rows = before
    assert after_rows == before_rows
    _require_migrated_catalog(before_catalog, after_catalog)
    with closing(sqlite3.connect(image)) as connection:
        assert provider_evidence_schema_current(connection, 18)
        assert scoped_job_schema_current(connection)
        assert capacity_schema_current(connection, selected.schema_version)
    final = verify_backup(
        tmp_path / "upgrade-final", expected=selected, bootstrap=bootstrap(tmp_path)
    )
    assert final.manifest.identity.schema_version == len(database.MIGRATIONS)
    assert not data["archive"].exists()


@pytest.mark.parametrize(
    ("version", "commit"),
    [
        (14, "23374156a69581782d2a416030df54aee2b20d6d"),
        (18, "a8c6208dd11702f867639d4484860ceed781cea8"),
    ],
)
def test_actual_upgrade_and_predecessor_refusal_never_open_archive(tmp_path, version, commit):
    environment = os.environ | {"PYTHONPATH": str(Path(__file__).parents[2] / "src")}
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "tests.fixtures.storage_provider_migration_process",
            str(tmp_path),
            "--predecessor",
            str(version),
        ],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    receipt = json.loads(result.stdout.splitlines()[-1])
    assert receipt["before"] == version
    assert receipt["after"] == len(database.MIGRATIONS)
    assert receipt["old_refused"] == ["HFAPI023"]
    assert receipt["old_source"] == commit
    assert receipt["archive_created"] is False
    assert receipt["installed_qualification"] is False


@pytest.mark.parametrize("kind", ["backup", "restore"])
def test_current_registered_owner_actual_protected_backup_restore_retains_legacy_history_and_holds(
    tmp_path, kind
):
    data = selected_predecessor(tmp_path, legacy_state="queued")
    status, upgrade_proposal = freeze(data)
    assert status == 0
    assert prepare(data, upgrade_proposal) == 0
    assert publish(data, upgrade_proposal) == 0
    selected = current_marker(data).selection
    assert selected is not None
    before = verify_backup(
        tmp_path / "upgrade-final", expected=selected, bootstrap=bootstrap(tmp_path)
    )
    assert before.manifest.identity.schema_version == len(database.MIGRATIONS)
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
    assert after.manifest.identity.schema_version == len(database.MIGRATIONS)
    with ReadIndex(
        settings(tmp_path),
        archive_root=data["archive"],
        archive_id=selected.archive_id,
        require_existing=True,
        expected_schema_version=len(database.MIGRATIONS),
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


def test_current_registered_owner_cannot_silently_restore_retained14_preimage(tmp_path):
    data = selected_predecessor(tmp_path)
    predecessor = current_marker(data).selection
    assert predecessor is not None
    assert predecessor.schema_version == 14
    status, proposal = freeze(data)
    assert status == 0
    assert prepare(data, proposal) == 0
    assert publish(data, proposal) == 0
    selected = current_marker(data)
    assert selected.selection is not None
    assert selected.selection.schema_version == len(database.MIGRATIONS)
    config = bootstrap(tmp_path)
    preimage = verify_backup(tmp_path / "upgrade-preimage", expected=predecessor, bootstrap=config)
    with pytest.raises(OperationError):
        verify_backup(preimage.bundle, expected=selected.selection, bootstrap=config)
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
        preimage.bundle,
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
        assert native.execute("PRAGMA user_version").fetchone() == (len(database.MIGRATIONS),)
    assert not data["archive"].exists()


def test_live_original14_sql_startup_owner_blocks_upgrade_until_actual_join(tmp_path):
    data = selected_predecessor(tmp_path)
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
    assert final.selection.schema_version == len(database.MIGRATIONS)
    assert not data["archive"].exists()


@pytest.mark.parametrize("kind", ["backup", "restore"])
@pytest.mark.parametrize("filesystem_id", ["0x11", "nfs4:0000000000000001:0000000000000002"])
def test_current_native_checkpoint_row_survives_protected_backup_restore(
    tmp_path, kind, filesystem_id
):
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
        expected_schema_version=len(database.MIGRATIONS),
    ) as index:
        targets = TargetState(index, config, policy())
        state = StorageProviderState(targets)
        _, _, operation = claim_original((index, config, targets, None, state))
        facts = checkpoint_facts(
            state,
            operation,
            controller_id=selected.controller_id,
            scope=scope,
            physical=(filesystem_id, "9"),
        )
        insert_checkpoint(state, facts)
        with index.snapshot() as view:
            original = view.query("SELECT * FROM storage_provider_original_checkpoints")
            assert len(original) == 1
        validate_storage_provider_state(index)
    # Actual private maintenance builds a fresh current-schema backup before any restore.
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
        expected_schema_version=len(database.MIGRATIONS),
    ) as index:
        validate_storage_provider_state(index)
        with index.snapshot() as view:
            assert view.query("SELECT * FROM storage_provider_original_checkpoints") == original
    assert not data["archive"].exists()
