"""INV-025: selected reads use SQL intent, with SQL-free archive observation."""

import dataclasses
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hfcache.config import RepositoryConfig
from hfcache.database_policy import DatabasePolicy
from hfcache.errors import ConfigurationError, OperationError
from hfcache.library_models import RemoveLibraryEntry, SaveLibraryEntry, SaveProductPolicy
from hfcache.library_state import LibraryState
from hfcache.read_collection import collect_archive
from hfcache.read_database import ReadIndexError
from hfcache.read_health import record_storage_observation
from hfcache.read_health_source import StorageObservation
from hfcache.read_ingest import import_catalog
from hfcache.read_projection import selected_generation
from tests.unit.test_library_state import ADMIN
from tests.unit.test_read_ingest import BOUNDS, _index
from tests.unit.test_read_ingest import policy as policy  # noqa: PLC0414 - shared pytest fixture


@pytest.fixture
def owned(policy, tmp_path):
    bootstrap = policy.snapshot().config
    with _index(tmp_path / "database", policy) as index:
        library = LibraryState(index, bootstrap)
        library.initialize(ADMIN)
        yield index, library, policy, DatabasePolicy(library, policy)


def _edit(library, **changes):
    current = library.list_entries()[0]
    return library.save(
        SaveLibraryEntry(
            expected_version=current.version,
            repository=RepositoryConfig.model_validate(
                current.repository.model_dump(mode="json") | changes
            ),
        ),
        ADMIN,
    )


def _collect(frozen):
    return collect_archive(frozen, BOUNDS, deadline=time.monotonic() + 10, require_nfs=False)


def test_save_changes_current_policy_without_toml_or_archive_access(owned, monkeypatch):
    index, library, installed, selected = owned
    original = installed.path.read_bytes()
    archive = installed.root
    opening = Path.open

    def protected_open(path, *args, **kwargs):
        assert not path.is_relative_to(archive), "Product reads must not touch archive storage"
        return opening(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", protected_open)
    saved = _edit(library, revision="new-head", tags=["saved"], enabled=False)
    policy = library.policy()
    library.save_policy(
        SaveProductPolicy(
            expected_version=policy.version,
            policy=policy.policy.model_copy(update={"maximum_revisions": 5}),
        ),
        ADMIN,
    )
    actual = selected.snapshot()
    assert saved.repository in actual.config.repositories
    assert actual.config.storage.maximum_revisions == 5
    assert actual.config.hub == library.bootstrap.hub
    assert actual.config.storage.archive_root == archive
    assert actual.config.storage.archive_id == installed.archive_id
    assert actual.fingerprint == actual.config.fingerprint()
    assert installed.path.read_bytes() == original
    assert index.metrics()["active_readers"] == 0


def test_removed_product_entry_stays_removed_even_when_legacy_toml_retains_it(owned):
    _, library, installed, selected = owned
    current = library.list_entries()[0]
    library.remove(
        RemoveLibraryEntry(
            expected_version=current.version,
            repository_type=current.repository.type,
            repository_id=current.repository.id,
        ),
        ADMIN,
    )
    assert current.repository in installed.snapshot().config.repositories
    assert current.repository not in selected.snapshot().config.repositories
    assert library.get(current.repository.type, current.repository.id).removed


def test_frozen_archive_collection_has_no_database_or_legacy_config_capability(owned, monkeypatch):
    index, _, _, selected = owned
    frozen = selected.capture()
    assert {field.name for field in dataclasses.fields(frozen)} == {
        "root",
        "archive_id",
        "policy",
        "product_witness",
    }

    def forbidden(*_args, **_kwargs):
        message = "Filesystem source observation attempted SQL or legacy TOML"
        raise AssertionError(message)

    with monkeypatch.context() as isolated:
        isolated.setattr(index, "snapshot", forbidden)
        isolated.setattr("hfcache.read_collection._config", forbidden)
        catalog = _collect(frozen)
    assert catalog.product_witness == frozen.product_witness
    generation = import_catalog(index, catalog)
    with index.snapshot() as snapshot:
        assert selected_generation(snapshot) == generation


def test_edit_during_catalog_staging_refuses_native_selection_and_preserves_previous(owned):
    index, library, _, selected = owned
    original = import_catalog(index, _collect(selected.capture()))
    _edit(library, tags=["before-scan"])
    catalog = _collect(selected.capture())

    def change_before_commit(name, _ordinal):
        if name == "before_promote":
            _edit(library, tags=["after-scan"])

    with pytest.raises(ReadIndexError):
        import_catalog(index, catalog, checkpoint=change_before_commit)
    with index.snapshot() as snapshot:
        assert selected_generation(snapshot) == original
    fresh = import_catalog(index, _collect(selected.capture()))
    assert fresh != original
    assert library.list_entries()[0].repository.tags == ("after-scan",)


def test_same_catalog_refresh_and_health_cannot_stamp_a_superseded_product_snapshot(owned):
    index, library, _, selected = owned
    catalog = _collect(selected.capture())
    generation = import_catalog(index, catalog)
    _edit(library, revision="newer")
    with pytest.raises(ReadIndexError):
        import_catalog(index, catalog)
    with pytest.raises(ReadIndexError):
        record_storage_observation(
            index,
            "health",
            generation,
            observation=StorageObservation(datetime.now(UTC), {"example": True}),
            product_witness=catalog.product_witness,
        )
    with index.snapshot() as snapshot:
        assert snapshot.query("SELECT COUNT(*) FROM storage_observations") == ((0,),)
        assert selected_generation(snapshot) == generation


def test_unstable_product_capture_is_bounded_and_preserves_edits(owned, monkeypatch):
    _, library, _, selected = owned
    export = library.export_authority_projection
    count = 0

    def racing_export():
        nonlocal count
        result = export()
        count += 1
        _edit(library, revision=f"changed-{count}")
        return result

    monkeypatch.setattr(library, "export_authority_projection", racing_export)
    with pytest.raises(OperationError, match="snapshot changed"):
        selected.snapshot()
    assert count == 3
    assert library.list_entries()[0].repository.revision == "changed-3"


def test_protected_bootstrap_change_refuses_even_with_healthy_product_sql(owned):
    _, _, installed, selected = owned
    raw = installed.path.read_text()
    # The protected endpoint is outside Library product ownership.
    assert "[hub]" not in raw
    installed.path.write_text(raw + '\n[hub]\nendpoint="https://different.invalid"\n')
    with pytest.raises(ConfigurationError):
        selected.snapshot()
