"""Actual local SQL restore proofs for target authority; no provider/NFS claims."""

import json
import sqlite3
from contextlib import closing

import pytest

from hfcache.authority_guard import read_barrier
from hfcache.authority_selection import decode_marker
from hfcache.database_backup import DatabaseBackups, verify_backup
from hfcache.database_restore import assert_no_restore_holds
from hfcache.errors import HfcacheError
from hfcache.job_models import JobCommand
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.read_database import MIGRATIONS, ReadIndex
from hfcache.storage_job_scope import job_storage_scope_view
from hfcache.storage_models import (
    BindStorageTarget,
    EditStorageTarget,
    RegisterStorageTarget,
    SavePlacementLibraryEntry,
    SelectDefaultStorageTarget,
    StorageProviderPolicy,
)
from hfcache.storage_state import TargetState
from tests.fixtures.authority_import_process import ADMIN, bootstrap, settings
from tests.fixtures.database_admin_process import invoke, seed, workflow
from tests.unit.test_database_admin import maintenance, synthetic_target
from tests.unit.test_job_state import REQUEST, WRITER

OTHER_ARCHIVE = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d"
STORAGE_TABLES = (
    "storage_provider_policies",
    "storage_targets",
    "storage_target_specs",
    "storage_target_versions",
    "storage_target_heads",
    "storage_default_versions",
    "storage_defaults",
    "storage_target_observations",
    "storage_provider_operations",
    "storage_selected_catalogs",
    "library_destinations",
    "job_storage_scopes",
)


def policy(root):
    """Approved inert bindings share one NAS domain; no mount is requested."""
    return StorageProviderPolicy.model_validate(
        {
            "schema_version": 1,
            "version": 1,
            "managed_mount_base": str(root / "absent-managed-targets"),
            "original_binding_id": "original",
            "bindings": [
                {
                    "binding_id": binding,
                    "name": binding,
                    "nfs": {
                        "server": "nas.metadata.fixture",
                        "export": export,
                        "mount_options": ["hard", "nodev", "noexec", "nosuid", "rw"],
                    },
                    "capacity_domain": "same-nas",
                    "capacity_policy_version": 1,
                }
                for binding, export in (("original", "/original"), ("second", "/second"))
            ],
        }
    )


def selection(data):
    witness = read_barrier(data["marker"])
    assert witness is not None
    marker = decode_marker(witness)
    assert marker.selection is not None
    return marker.selection


def reader(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


def owned_rows(connection):
    # Closed, fixed test table identifiers, never request SQL.
    return {
        table: tuple(connection.execute("SELECT * FROM " + table + " ORDER BY 1,2"))
        for table in STORAGE_TABLES
    }


def snapshot(index, config, selected, path):
    return DatabaseBackups(
        index,
        bootstrap_digest=LibraryState(index, config).bootstrap_digest,
        selection=selected,
        bootstrap=config,
    ).create(path)


def target_graph(data, omission):
    root = data["root"]
    config = bootstrap(root)
    source = root / "target-aware-snapshot"
    with ReadIndex(
        settings(root),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        library = LibraryState(index, config)
        targets = TargetState(index, config, policy(root))
        original = targets.get("default")
        targets.bind(
            "default",
            BindStorageTarget(
                expected_version=original.version,
                expected_spec_version=original.spec_version,
                binding_id="original",
            ),
            ADMIN,
        )
        jobs = JobState(library)
        accepted = jobs.admit(JobCommand.SYNC, REQUEST, WRITER, "before-destination-change")
        job = jobs.get(accepted.job.job_id)
        old_scope = job_storage_scope_view(index, job.job.job_id)
        assert old_scope.target_id == "default"
        assert old_scope.spec_version == 2
        assert old_scope.capacity_domain == "same-nas"
        selected = selection(data)
        if omission == "target":
            snapshot(index, config, selected, source)
        second = targets.create(
            RegisterStorageTarget(
                name="Second", expected_archive_id=OTHER_ARCHIVE, binding_id="second"
            ),
            ADMIN,
        )
        defaults = targets.list()
        targets.set_default(
            SelectDefaultStorageTarget(
                expected_version=defaults.default_version,
                target_id=second.target_id,
                expected_target_version=second.version,
            ),
            ADMIN,
        )
        if omission == "destination":
            snapshot(index, config, selected, source)
        entry = library.list_placements()[0]
        library.save_placement(
            SavePlacementLibraryEntry(
                expected_version=entry.version,
                repository=entry.repository,
                desired_target_id=second.target_id,
                expected_target_version=second.version,
            ),
            ADMIN,
        )
        if omission == "version":
            snapshot(index, config, selected, source)
        second = targets.edit(
            second.target_id,
            EditStorageTarget(
                expected_version=second.version, name="Second renamed", desired_state="enabled"
            ),
            ADMIN,
        )
        assert second.spec_version == 1
        assert second.version == 2
        assert second.capacity_domain == "same-nas"
        assert second.health.status == "unchecked"
        placement = library.list_placements()[0]
        assert placement.desired_target_id == second.target_id
        assert placement.actual_placements == ()
        assert jobs.get(job.job.job_id).intent == job.intent
        assert job_storage_scope_view(index, job.job.job_id) == old_scope
        if omission is None:
            manifest = snapshot(index, config, selected, source)
            assert set(STORAGE_TABLES) <= {table.name for table in manifest.tables}
        with closing(reader(root / "database/read-index.sqlite")) as connection:
            expected_rows = owned_rows(connection)
        public_targets = targets.list()
    assert not (root / "absent-managed-targets").exists()
    assert not (root / "absent-managed-targets" / second.target_id).exists()
    return source, expected_rows, public_targets, placement, job, old_scope


@pytest.mark.parametrize("omission", [None, "target", "destination", "version"])
def test_restore_preserves_complete_target_graph_or_retains_global_hold(tmp_path, omission):
    data = seed(tmp_path)
    workflow(data)
    config = bootstrap(tmp_path)
    synthetic_target(config)
    source, expected_rows, targets, placement, job, old_scope = target_graph(data, omission)
    verified = verify_backup(source, expected=selection(data), bootstrap=config)
    assert verified.manifest.identity.schema_version == len(MIGRATIONS)
    output, proposal = maintenance(data, "restore", restore_backup=source)
    assert (
        invoke(
            data,
            "restore",
            "--root-proposal",
            proposal,
            "--restore-workspace",
            output / "restore-work",
            "--workspace",
            output / "service-held-replica",
        )
        == 0
    )
    held = json.loads((output / "prepared.json").read_bytes())
    assert (
        invoke(
            data,
            "publish",
            "--root-proposal",
            proposal,
            "--proposal",
            output / "prepared.json",
            "--workspace",
            output / "root-held-replica",
        )
        == 0
    )
    assert (
        invoke(
            data,
            "reconcile",
            "--root-proposal",
            proposal,
            "--restore-id",
            held["restore_id"],
            "--workspace",
            output / "service-release-replica",
        )
        == 0
    )
    with closing(reader(output / "current-image/database.sqlite")) as connection:
        assert owned_rows(connection) == expected_rows
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        jobs = JobState(LibraryState(index, config))
        assert jobs.get(job.job.job_id).intent == job.intent
        assert job_storage_scope_view(index, job.job.job_id) == old_scope
        if omission is None:
            read_only_targets = TargetState(index, config).list()
            assert read_only_targets.targets == targets.targets
            assert read_only_targets.default_target_id == targets.default_target_id
            assert read_only_targets.default_version == targets.default_version
            assert read_only_targets.approved_bindings == ()
            assert TargetState(index, config, policy(tmp_path)).list() == targets
            assert LibraryState(index, config).list_placements()[0] == placement
            with closing(reader(tmp_path / "database/read-index.sqlite")) as connection:
                assert owned_rows(connection) == expected_rows
            assert (output / "released.json").exists()
        else:
            assert not (output / "released.json").exists()
            witness = read_barrier(data["marker"])
            assert witness is not None
            assert decode_marker(witness).phase == "restore_hold"
            with pytest.raises(HfcacheError):
                assert_no_restore_holds(index)
            with pytest.raises(HfcacheError):
                jobs.admit(JobCommand.SYNC, REQUEST, WRITER, "must-remain-held")
            with index.snapshot() as view:
                assert view.query(
                    "SELECT state,current_owned_digest=snapshot_owned_digest FROM database_restores"
                ) == (("held", 0),)
    if omission is None:
        assert (
            invoke(
                data,
                "publish",
                "--root-proposal",
                proposal,
                "--proposal",
                output / "released.json",
                "--workspace",
                output / "root-release-replica",
            )
            == 0
        )
        witness = read_barrier(data["marker"])
        assert witness is not None
        assert decode_marker(witness).phase == "selected"
    assert not (tmp_path / "absent-managed-targets").exists()
