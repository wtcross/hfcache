"""Real SQLite regressions for bounded import and provenance guards (INV-024)."""

import time
from types import SimpleNamespace

import pytest

from hfcache import read_database
from hfcache.paths import ArchiveLayout
from hfcache.read_database import ReadIndexError, Statement
from hfcache.read_ingest import _clean_unselected, import_catalog
from tests.unit import test_read_ingest as ingest
from tests.unit import test_read_projection_schema as schema

index = schema.index
policy = ingest.policy


@pytest.mark.parametrize("previously_configured", [False, True])
def test_corrupt_unmanaged_tags_only_preserve_writer_observations(
    tmp_path, policy, previously_configured
):
    ingest._seed_adjuncts(policy)
    original = policy.path.read_text(encoding="utf-8")
    if previously_configured:
        policy.path.write_text(
            original + '\n[[repositories]]\ntype="dataset"\nid="fixture/unmanaged"\n'
            'tags=["owned-configured-only"]\n',
            encoding="utf-8",
        )
    identity = ingest.UNMANAGED
    tag_path = ArchiveLayout(policy.root).repository(identity).tag_snapshot
    with ingest._index(tmp_path / "index", policy) as index:
        first = import_catalog(index, ingest._collect(policy))
        before = next(row for row in ingest._visible(index)[1][0] if row.identity == identity)
        assert before.tag_origin == ("configured" if previously_configured else "last_observed")
        if previously_configured:
            policy.path.write_text(original, encoding="utf-8")
        tag_path.write_bytes(b'{"schema_version":999}')
        generation = import_catalog(index, ingest._collect(policy))
        assert generation > first
        row = next(row for row in ingest._visible(index)[1][0] if row.identity == identity)
        assert not row.configured
        if previously_configured:
            assert (row.tag_origin, row.tags) == ("unknown", ())
        else:
            assert (row.tag_origin, row.tags) == ("last_observed", ("owned-prior-curation",))
        with index.snapshot() as sql:
            assert sql.query(
                "SELECT repository_id FROM tag_source_failures JOIN repositories "
                "USING(repository_key) WHERE catalog_generation=?",
                (generation,),
            ) == ((identity.id,),)


def test_stale_cleanup_refuses_before_removing_selected_rows(index):
    with pytest.raises(ReadIndexError) as caught:
        _clean_unselected(index, 1, lambda: None, None)
    assert caught.value.problems[0].code == "HFAPI023"
    with index.snapshot() as sql:
        assert sql.require_generation() == 2
        assert sql.query("SELECT COUNT(*) FROM placements WHERE catalog_generation=2") == ((4,),)


def test_cleanup_batch_rechecks_selection_after_mark(index):
    schema._write(
        index,
        schema._generation(5, "default", "ready"),
        Statement("INSERT INTO placements VALUES(5,'default',1,'archived','{}')"),
    )
    selected_during_cleanup = False

    def advance_selection():
        nonlocal selected_during_cleanup
        if selected_during_cleanup:
            return
        with index.snapshot() as sql:
            state = sql.query("SELECT state FROM catalog_generations WHERE catalog_generation=5")
        if state == (("failed",),):
            schema._write(
                index,
                Statement(
                    "UPDATE catalog_generations SET state='ready' WHERE catalog_generation=5"
                ),
                Statement("UPDATE controller SET projection_generation=5"),
            )
            selected_during_cleanup = True

    with pytest.raises(ReadIndexError) as caught:
        _clean_unselected(index, 2, advance_selection, None)
    assert caught.value.problems[0].code == "HFAPI023"
    assert selected_during_cleanup
    with index.snapshot() as sql:
        assert sql.require_generation() == 5
        assert sql.query("SELECT repository_key FROM placements WHERE catalog_generation=5") == (
            (1,),
        )


def test_older_import_cannot_replace_a_newly_selected_generation(tmp_path, policy):
    with ingest._index(tmp_path / "index", policy) as index:
        first = import_catalog(index, ingest._collect(policy))
        ingest._add_publication(policy, 12)
        older = ingest._collect(policy)
        ingest._add_publication(policy, 13)
        newer = ingest._collect(policy)
        selected = None

        def interleave(name, _ordinal):
            nonlocal selected
            if name == "before_stage":
                import_catalog(index, newer)
                selected = ingest._visible(index)

        with pytest.raises(ReadIndexError) as caught:
            import_catalog(index, older, checkpoint=interleave)
        assert caught.value.problems[0].code == "HFAPI023"
        assert selected is not None
        assert selected[0] > first
        assert ingest._visible(index) == selected


def test_promotion_deadline_is_enforced_by_the_sql_writer(tmp_path, policy, monkeypatch):
    with ingest._index(tmp_path / "index", policy) as index:
        import_catalog(index, ingest._collect(policy))
        selected = ingest._visible(index)
        ingest._add_publication(policy)
        replacement = ingest._collect(policy)
        deadline = time.monotonic() + 10
        original_checkpoint = index._checkpoint
        expired_in_writer = False

        def expire_at_writer_checkpoint(connection):
            nonlocal expired_in_writer
            original_checkpoint(connection)
            patches.setattr(read_database, "time", SimpleNamespace(monotonic=lambda: deadline))
            expired_in_writer = True

        def interrupt(name, _ordinal):
            if name == "before_promote":
                patches.setattr(index, "_checkpoint", expire_at_writer_checkpoint)

        with monkeypatch.context() as patches, pytest.raises(ReadIndexError) as caught:
            import_catalog(index, replacement, checkpoint=interrupt, deadline=deadline)
        assert expired_in_writer
        assert caught.value.problems[0].code == "HFAPI005"
        assert ingest._visible(index) == selected
