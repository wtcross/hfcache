"""INV-018/024: removing current Library tags cannot manufacture a writer observation."""

from hfcache.catalog_models import RepositoryTagSnapshot
from hfcache.library_models import RemoveLibraryEntry
from hfcache.paths import ArchiveLayout
from hfcache.qualified_read_models import QualifiedCatalogDetailPayload
from hfcache.read_ingest import import_catalog
from hfcache.read_target import capture_managed
from hfcache.services.indexed_queries import IndexedQueries
from hfcache.services.qualified_queries import QualifiedQueries
from tests.fixtures import examples
from tests.unit.test_library_state import ADMIN
from tests.unit.test_managed_read_ingest import _collect
from tests.unit.test_managed_read_ingest import two_sources as two_sources  # noqa: PLC0414
from tests.unit.test_read_ingest import MODEL
from tests.unit.test_read_ingest import policy as policy  # noqa: PLC0414
from tests.web_functional_fixture import write_model


def test_removed_tags_require_an_actual_writer_snapshot_on_a_selected_target(two_sources):
    index, database, targets, secondary, _ = two_sources
    managed = capture_managed(database, secondary, targets.policy)
    snapshot = RepositoryTagSnapshot(
        archive_id=managed.archive_id,
        repository_type=MODEL.type,
        repository_id=MODEL.id,
        tags=("writer-observed",),
        observed_at=examples.at("2026-01-01T00:00:00.000000Z"),
        curation_fingerprint=managed.policy.config.curation_fingerprint(),
    )
    write_model(ArchiveLayout(managed.root).repository(MODEL).tag_snapshot, snapshot)
    import_catalog(index, _collect(managed))
    import_catalog(index, _collect(database.capture()))
    reads = QualifiedQueries(IndexedQueries(index, database.root, 100, 8 * 1024 * 1024))

    def entry(target=None):
        result = reads.detail(MODEL, target_id=target)
        return QualifiedCatalogDetailPayload.model_validate(result.result.data).entry

    before = entry()
    assert (before.tag_origin, before.tags) == ("configured", ("functional",))
    current = database.library.get_placement(MODEL.type, MODEL.id)
    database.library.remove_placement(
        RemoveLibraryEntry(
            expected_version=current.version, repository_type=MODEL.type, repository_id=MODEL.id
        ),
        ADMIN,
    )

    original = entry("default")
    assert (original.tag_origin, original.tags, original.tag_observed_at) == ("unknown", (), None)
    for observed in (entry(secondary), entry()):
        assert (observed.tag_origin, observed.tags, observed.tag_observed_at) == (
            "last_observed",
            snapshot.tags,
            snapshot.observed_at,
        )
