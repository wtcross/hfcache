"""Observe the archive paths protected by the AD-17 serial executor (INV-014)."""

import os
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from hfcache import locking
from hfcache.config import load_config
from hfcache.hub import delete_cache_revision
from hfcache.identity import CommitSha, TransactionId
from hfcache.publication import create_staging, read_reference
from hfcache.services import commands
from hfcache.services.context import ExecutionContext
from tests.unit.test_api_commands import configured as command_archive  # noqa: F401 - fixture
from tests.unit.test_command_locking import _assert_lock_owned
from tests.unit.test_command_services import service as empty_archive  # noqa: F401 - fixture
from tests.unit.test_quarantine import begin
from tests.unit.test_synchronize import CONTENT, DATASET, MODEL, SHA_A

SELECTED = commands.SelectionRequest(selectors=(MODEL.selector,))


@contextmanager
def observed_namespace(monkeypatch, root):
    """Record successful namespace changes on the fixture archive with its actual flock.

    Resolve descriptor-relative names while their parent FDs are still live.
    Calls from every thread in the command, including the Hub producer, go
    through these wrappers. Each check opens an independent file description.
    """
    touched = set()

    def observe(original, arguments):
        def call(*args, **kwargs):
            paths = []
            for index, directory in arguments:
                path = Path(os.fsdecode(args[index]))
                descriptor = kwargs.get(directory)
                if descriptor is not None and not path.is_absolute():
                    path = Path(f"/proc/self/fd/{descriptor}").readlink() / path
                if path.is_relative_to(root):
                    paths.append(path)
            result = original(*args, **kwargs)
            if paths:
                _assert_lock_owned(locking.lock_path())
                touched.update(paths)
            return result

        return call

    with monkeypatch.context() as patch:
        single = [(0, "dir_fd")]
        pair = [(0, "src_dir_fd"), (1, "dst_dir_fd")]
        for name, arguments in (
            ("mkdir", single),
            ("rmdir", single),
            ("unlink", single),
            ("remove", single),
            ("rename", pair),
            ("replace", pair),
            ("link", [(1, "dst_dir_fd")]),
            ("symlink", [(1, "dir_fd")]),
        ):
            patch.setattr(os, name, observe(getattr(os, name), arguments))
        yield touched


def require_touches(touched, *expected):
    for resource in expected:
        assert any(path.is_relative_to(resource) for path in touched), (resource, sorted(touched))


@pytest.fixture
def serial(request):
    server, _, _, _ = request.getfixturevalue("command_archive")
    return commands.CommandServices(load_config(server.archive_config), ExecutionContext.create())


def fresh(service):
    return replace(service, context=ExecutionContext.create())


def test_sync_verify_and_refresh_touch_their_serial_resources(serial, monkeypatch):
    layout = serial.layout
    repo = layout.repository(MODEL)
    with observed_namespace(monkeypatch, layout.root) as touched:
        result = serial.synchronize(SELECTED)
        assert result.exit_code == 0, result.errors
    reference = read_reference(layout, repo.current_ref)
    require_touches(
        touched,
        layout.health,
        layout.hub_cache,
        layout.staging,
        layout.transactions,
        layout.repos,
        layout.published / reference.tree,
        layout.published / reference.manifest,
        repo.revision_ref(CommitSha(SHA_A)),
        repo.current_ref,
        layout.repositories_catalog,
        layout.root / result.data["report"],
        repo.tag_snapshot,
        layout.publication_observations,
    )

    with observed_namespace(monkeypatch, layout.root) as touched:
        verified = fresh(serial).verify(
            commands.VerificationRequest(revision=f"{MODEL.selector}@{SHA_A}")
        )
        assert verified.exit_code == 0, verified.errors
    require_touches(touched, layout.health, layout.runs, layout.verification_catalog)
    assert all(
        path.is_relative_to(layout.health)
        or path.is_relative_to(layout.runs)
        or path.is_relative_to(layout.catalog)
        for path in touched
    )

    with observed_namespace(monkeypatch, layout.root) as touched:
        refreshed = fresh(serial).refresh_catalog(commands.CatalogRefreshRequest((MODEL.selector,)))
        assert refreshed.exit_code == 0, refreshed.errors
    require_touches(touched, layout.health, repo.tag_snapshot, layout.publication_observations)
    assert all(
        path.is_relative_to(layout.health) or path.is_relative_to(layout.metadata)
        for path in touched
    )


def test_repair_owns_its_isolated_and_canonical_cache_and_replacement(serial, monkeypatch):
    layout = serial.layout
    repo = layout.repository(MODEL)
    assert serial.synchronize(SELECTED).exit_code == 0
    original = read_reference(layout, repo.current_ref)
    with observed_namespace(monkeypatch, layout.root) as touched:
        repaired = fresh(serial).repair(commands.RepairRequest(f"{MODEL.selector}@{SHA_A}"))
        assert repaired.exit_code == 0, repaired.errors
    replacement = read_reference(layout, repo.current_ref)
    assert replacement.publication_id != original.publication_id
    require_touches(
        touched,
        layout.health,
        layout.hub_cache,
        layout.repair_caches,
        layout.staging,
        layout.transactions,
        layout.published / replacement.tree,
        layout.published / replacement.manifest,
        repo.current_ref,
        repo.revision_ref(CommitSha(SHA_A)),
        layout.repositories_catalog,
        layout.repair_audit,
    )
    assert all(not path.is_relative_to(layout.published / original.tree) for path in touched)


def test_prune_and_purge_hold_the_same_owner_through_cache_trash_and_audit(
    serial, request, monkeypatch
):
    _, layout, hub, _ = request.getfixturevalue("command_archive")
    repo = layout.repository(MODEL)
    for generation in range(1, 5):
        sha = str(generation) * 40
        hub.revisions[sha] = dict(CONTENT)
        hub.heads[MODEL.selector] = sha
        assert fresh(serial).synchronize(SELECTED).exit_code == 0
    # The same SHA may survive in another repository's SDK cache alone. The
    # archive holds both immutable publications regardless of prior cache GC.
    with locking.exclusive_lock(locking.lock_path(), command="fixture cache gc", wait_seconds=0):
        delete_cache_revision(layout.hub_cache, CommitSha(SHA_A))
    dataset = commands.SelectionRequest(selectors=(DATASET.selector,))
    assert fresh(serial).synchronize(dataset).exit_code == 0
    (other_snapshot,) = layout.hub_cache.glob(f"*/snapshots/{SHA_A}")
    assert other_snapshot.parent.parent.name.startswith("datasets--")
    other = read_reference(layout, layout.repository(DATASET).current_ref)
    config = serial.config.model_copy(
        update={"storage": serial.config.storage.model_copy(update={"maximum_revisions": 3})}
    )
    prune = replace(fresh(serial), config=config)
    with observed_namespace(monkeypatch, layout.root) as touched:
        result = prune.prune(commands.MaintenanceRequest(apply=True, selectors=SELECTED.selectors))
        assert result.exit_code == 0, result.errors
    require_touches(
        touched,
        layout.health,
        layout.transactions,
        layout.hub_cache,
        layout.trash,
        repo.revision_ref(CommitSha(SHA_A)),
        other_snapshot,
        layout.pruned_audit,
        layout.repositories_catalog,
    )

    assert not other_snapshot.exists()
    assert (layout.published / other.tree / "weights.bin").read_bytes() == CONTENT["weights.bin"]

    unmanaged = serial.config.model_copy(update={"repositories": ()})
    purge = replace(fresh(serial), config=unmanaged)
    with observed_namespace(monkeypatch, layout.root) as touched:
        result = purge.purge(commands.MaintenanceRequest(apply=True, selectors=SELECTED.selectors))
        assert result.exit_code == 0, result.errors
    require_touches(
        touched,
        layout.health,
        layout.transactions,
        layout.hub_cache,
        layout.trash,
        repo.refs,
        repo.manifests,
        layout.pruned_audit,
        layout.repositories_catalog,
    )
    assert not repo.directory.exists()


def test_recovery_and_explicit_quarantine_cleanup_own_exact_named_effects(serial, monkeypatch):
    layout = serial.layout
    transaction = begin(layout)
    identifier = TransactionId(transaction.journal.transaction_id)
    staging = create_staging(layout, identifier)
    transaction.checkpoint(
        "staging_created", staging_path=str(layout.archive_relative(staging.directory))
    )
    os.utime(staging.directory, (1, 1))
    with observed_namespace(monkeypatch, layout.root) as touched:
        result = fresh(serial).recover(commands.MaintenanceRequest(apply=True))
        assert result.exit_code == 0, result.errors
    require_touches(
        touched,
        layout.health,
        layout.journal(identifier),
        staging.directory,
        layout.quarantine_for(identifier),
        layout.root / result.data["report"],
    )
    with observed_namespace(monkeypatch, layout.root) as touched:
        result = fresh(serial).quarantine(commands.QuarantineRequest((identifier,), apply=True))
        assert result.exit_code == 0, result.errors
    require_touches(touched, layout.health, layout.quarantine_for(identifier))
    assert all(
        path.is_relative_to(layout.health) or path.is_relative_to(layout.quarantine_for(identifier))
        for path in touched
    )


def test_initialization_and_diagnostics_hold_the_original_flock_only_for_effects(
    request, monkeypatch
):
    service = request.getfixturevalue("empty_archive")
    layout = service.layout
    monkeypatch.setattr(commands, "hub_checks", lambda *_: [])
    with observed_namespace(monkeypatch, layout.root) as touched:
        inspected = service.initialize_archive(
            commands.InitializationRequest(layout.root, inspect=True)
        )
        assert inspected.exit_code == 0
        assert touched == set()
        initialized = service.initialize_archive(
            commands.InitializationRequest(layout.root, confirm=True)
        )
        assert initialized.exit_code == 0, initialized.errors
    require_touches(
        touched,
        layout.sentinel,
        layout.health,
        layout.hub_cache,
        layout.staging,
        layout.transactions,
        layout.runs,
        layout.audit,
        layout.catalog,
    )
    with observed_namespace(monkeypatch, layout.root) as touched:
        result = fresh(service).diagnose(commands.DoctorRequest(read_only=True))
        assert result.exit_code == 0
        assert touched == set()
        result = fresh(service).diagnose(commands.DoctorRequest())
        assert result.exit_code == 0
    require_touches(touched, layout.health)
    assert all(path.is_relative_to(layout.health) for path in touched)
