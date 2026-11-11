"""INV-024: optional observations on owned storage with finite source work."""

import errno
import time
from pathlib import Path

import pytest

from hfcache.errors import IntegrityError
from hfcache.identity import CommitSha, PublicationId
from hfcache.metadata import MetadataReader, QueryBounds, QueryLimitError
from hfcache.paths import ArchiveLayout
from hfcache.read_collection import CollectionUnavailableError, _Witness, collect_archive
from hfcache.read_health_source import collect_storage_health, collect_verification_estimate
from hfcache.redaction import REDACTED
from hfcache.server_config import InstalledPolicy
from hfcache.services.queries import LocalQueries
from tests.web_functional_fixture import seed_archive, snapshot

BOUNDS = QueryBounds(4096, 1048576, 8388608)
WAIT_SECONDS = 10


@pytest.fixture
def owned_policy(tmp_path):
    source = tmp_path / "source"
    source.mkdir(mode=0o700)
    fixture = seed_archive(source, fixture_root=tmp_path)
    return InstalledPolicy(
        Path(fixture["archive_config"]), Path(fixture["archive_root"]), fixture["archive_id"]
    )


def _deadline():
    return time.monotonic() + WAIT_SECONDS


def _catalog(policy):
    return collect_archive(policy, BOUNDS, deadline=_deadline(), require_nfs=False)


def _observe(collector, policy, catalog, *, bounds=BOUNDS):
    return collector(policy, catalog, bounds, deadline=_deadline(), require_nfs=False)


def _first_retained(policy, catalog):
    collected = catalog.repositories[0]
    publication = collected.publications[0]
    assert publication.retained_json is not None
    repository = ArchiveLayout(policy.root).repository(collected.identity)
    manifest = publication.manifest.manifest
    sha, instance = CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    return repository.revision_ref(sha), repository.instance(sha, instance) / manifest.files[0].path


def test_storage_health_is_bounded_legacy_measurement_on_owned_layout(owned_policy, tmp_path):
    layout = ArchiveLayout(owned_policy.root)
    transaction = layout.staging / ("1" * 32)
    transaction.mkdir()
    evidence = layout.quarantine / "preserved"
    evidence.write_bytes(b"owned preserved evidence")
    catalog = _catalog(owned_policy)
    before = snapshot(owned_policy.root, fixture_root=tmp_path)

    observed = _observe(collect_storage_health, owned_policy, catalog)

    legacy = LocalQueries(catalog.policy.config).archive_status().data["archive"]
    assert observed.observed_at >= catalog.observed_at
    assert set(observed.payload) == {
        "available_bytes",
        "available_gib",
        "deferred_cleanup",
        "findings",
        "headroom_bytes",
        "quarantined_bytes",
        "reserve_bytes",
        "total_bytes",
        "unfinished_transactions",
        "unknown_entries",
    }
    assert observed.payload["total_bytes"] == legacy["total_bytes"]
    assert observed.payload["reserve_bytes"] == legacy["reserve_bytes"]
    assert observed.payload["quarantined_bytes"] == evidence.stat().st_size
    assert observed.payload["unfinished_transactions"] == 1
    assert observed.payload["findings"][0]["transaction_id"] == transaction.name
    assert observed.payload["unknown_entries"] == [".store/quarantine/preserved"]
    assert snapshot(owned_policy.root, fixture_root=tmp_path) == before


def test_storage_diagnostics_are_redacted_and_bounded(owned_policy):
    layout = ArchiveLayout(owned_policy.root)
    (layout.trash / ("hf_" + "A" * 32)).mkdir()
    catalog = _catalog(owned_policy)
    observed = _observe(collect_storage_health, owned_policy, catalog)
    assert observed.payload["unknown_entries"] == [REDACTED]
    for entry in range(10):
        (layout.trash / f"{entry}-{('long-' * 40)}").mkdir()
    with pytest.raises(QueryLimitError, match="payload exceeds"):
        _observe(
            collect_storage_health,
            owned_policy,
            catalog,
            bounds=QueryBounds(4096, 1024, 8388608),
        )


def test_estimate_matches_legacy_and_opens_publication_objects_for_metadata_only(
    owned_policy, monkeypatch
):
    catalog = _catalog(owned_policy)
    expected = LocalQueries(catalog.policy.config).estimate_verification().data
    published_files = {
        owned_policy.root / publication.manifest.manifest.tree / entry.path
        for repository in catalog.repositories
        for publication in repository.publications
        if publication.retained_json is not None
        for entry in publication.manifest.manifest.files
    }
    opened_objects = set()
    original_open = MetadataReader.open

    def metadata_only(self, path, *, directory=False, metadata_only=False):
        if path in published_files:
            assert metadata_only
            assert not directory
            opened_objects.add(path)
        return original_open(self, path, directory=directory, metadata_only=metadata_only)

    monkeypatch.setattr(MetadataReader, "open", metadata_only)
    observed = _observe(collect_verification_estimate, owned_policy, catalog)
    assert observed.observed_at >= catalog.observed_at
    assert observed.payload == expected
    assert observed.payload["unique_objects"] > 0
    assert opened_objects == published_files


def test_invalid_verification_source_cannot_produce_estimate(owned_policy):
    catalog = _catalog(owned_policy)
    path = ArchiveLayout(owned_policy.root).verification_catalog
    path.write_bytes(b"malformed verification evidence")
    with pytest.raises(IntegrityError):
        _observe(collect_verification_estimate, owned_policy, catalog)
    incomplete = _catalog(owned_policy)
    assert not incomplete.verification_complete
    with pytest.raises(IntegrityError):
        _observe(collect_verification_estimate, owned_policy, incomplete)
    assert _observe(collect_storage_health, owned_policy, incomplete).payload["total_bytes"] > 0


def test_estimate_requires_retained_reference_to_match_selected_catalog(owned_policy):
    catalog = _catalog(owned_policy)
    retained, _ = _first_retained(owned_policy, catalog)
    retained.unlink()
    with pytest.raises(IntegrityError):
        _observe(collect_verification_estimate, owned_policy, catalog)
    assert _observe(collect_storage_health, owned_policy, catalog).payload["total_bytes"] > 0


def test_missing_file_is_counted_but_source_error_refuses_estimate(owned_policy, monkeypatch):
    catalog = _catalog(owned_policy)
    _, published_file = _first_retained(owned_policy, catalog)
    original_probe = _Witness._probe

    def failed_probe(self, path):
        if path == published_file:
            raise OSError(errno.ESTALE, "owned stale-handle injection")
        return original_probe(self, path)

    with monkeypatch.context() as scoped:
        scoped.setattr(_Witness, "_probe", failed_probe)
        with pytest.raises(CollectionUnavailableError):
            _observe(collect_verification_estimate, owned_policy, catalog)

    published_file.parent.chmod(0o700)
    published_file.unlink()
    observed = _observe(collect_verification_estimate, owned_policy, catalog)
    assert observed.payload["unreadable_objects"] == 1
    assert observed.payload == LocalQueries(catalog.policy.config).estimate_verification().data


@pytest.mark.parametrize("collector", [collect_storage_health, collect_verification_estimate])
def test_optional_source_deadline_work_and_identity_are_enforced(owned_policy, collector):
    catalog = _catalog(owned_policy)
    with pytest.raises(QueryLimitError):
        collector(owned_policy, catalog, BOUNDS, deadline=time.monotonic(), require_nfs=False)
    with pytest.raises(QueryLimitError):
        _observe(collector, owned_policy, catalog, bounds=QueryBounds(1, 1048576, 8388608))
    owned_policy.root.rename(owned_policy.root.with_name("moved"))
    with pytest.raises(CollectionUnavailableError):
        _observe(collector, owned_policy, catalog)
