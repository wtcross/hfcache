"""Actual owned native handoff crash; never inject a result or stopped-owner proof."""

import argparse
import os
from pathlib import Path

import hfcache.authority_import as authority_module
import hfcache.database_backup as backup_module
import hfcache.database_restore as restore_module
import hfcache.read_database as database
from hfcache.authority_models import identity_digest
from hfcache.database_backup import DatabaseBackups, verify_backup
from hfcache.database_restore import DatabaseRestore
from hfcache.database_restore_schema import DATABASE_RESTORE_SCHEMA
from hfcache.job_bootstrap import bootstrap_digest
from hfcache.read_database import ReadIndex
from tests.fixtures.authority_import_process import bootstrap, guard, settings
from tests.unit.test_database_restore import SourceClosedBarrier


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("checkpoint")
    args = parser.parse_args()
    # This process rehearses the accepted schema12 handoff, including its real
    # migration boundary. Every current-schema consumer must use that same
    # historical chain; production restore continues requiring its full chain.
    chain = database.MIGRATIONS[:12]
    if len(chain) != 12 or chain[-1].statements != DATABASE_RESTORE_SCHEMA:
        message = "historical restore fixture requires the accepted schema12 prefix"
        raise RuntimeError(message)
    for module in (database, backup_module, authority_module, restore_module):
        vars(module)["MIGRATIONS"] = chain
    config = bootstrap(args.root)
    if args.checkpoint == "lineage_before_commit":
        commits = 0

        def migration_checkpoint(phase):
            nonlocal commits
            if phase == "before_migration_commit":
                commits += 1
                if commits == 2:
                    os._exit(73)

        with (
            guard(args.root).hold("migrate", bootstrap_digest(config)) as live,
            ReadIndex(
                settings(args.root),
                archive_root=config.storage.archive_root,
                archive_id=config.storage.archive_id,
                require_existing=True,
                migration_guard=live,
                checkpoint=migration_checkpoint,
            ),
        ):
            raise RuntimeError
        return
    original = verify_backup(args.root / "restore-backup", bootstrap=config)
    selection = original.manifest.selection
    if selection is None:
        message = "selected fixture required"
        raise ValueError(message)
    with guard(args.root).hold("restore", identity_digest(selection)) as live:
        with ReadIndex(
            settings(args.root),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
            expected_schema_version=12,
        ) as index:
            DatabaseBackups(
                index,
                bootstrap_digest=selection.bootstrap_digest,
                selection=selection,
                bootstrap=config,
            ).create(args.root / "restore-current", guard=live)
        current = verify_backup(args.root / "restore-current", bootstrap=config)
        barrier = SourceClosedBarrier(args.root / "closed-marker", selection, live)
        service = DatabaseRestore(
            settings(args.root), config, selection, guard=live, barrier=barrier
        )

        def checkpoint(phase):
            if phase == args.checkpoint:
                os._exit(73)

        service.restore(original, current=current, checkpoint=checkpoint)
    message = "owned crash checkpoint was not reached"
    raise RuntimeError(message)


if __name__ == "__main__":
    main()
