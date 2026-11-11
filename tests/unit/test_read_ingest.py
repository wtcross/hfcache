"""INV-024: project owned legacy metadata and preserve selection across interrupted imports."""

import hashlib
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from shutil import copytree

import pytest

from hfcache.catalog_capture import extract_publication
from hfcache.catalog_cards import capture_repository_card
from hfcache.catalog_extractors import SourceAccess
from hfcache.catalog_models import PublicationObservation, RepositoryTagSnapshot
from hfcache.errors import HfcacheError
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity, RunId, TransactionId
from hfcache.manifests import RepairProvenance, RevisionManifest
from hfcache.metadata import MetadataReader, QueryBounds
from hfcache.models import Reference
from hfcache.paths import ArchiveLayout
from hfcache.publication import PUBLISHED_DIRECTORY_MODE, PUBLISHED_FILE_MODE
from hfcache.read_collection import collect_archive
from hfcache.read_database import ReadIndex, ReadIndexError
from hfcache.read_ingest import import_catalog, record_health
from hfcache.read_projection import placement_page, selected_generation
from hfcache.repair import retirement_record
from hfcache.reporting import VerificationCatalog
from hfcache.server_config import InstalledPolicy, ReadIndexConfig
from hfcache.services.queries import LocalQueries
from hfcache.transactions import CHECKPOINTS, open_transaction
from tests.fixtures import examples
from tests.web_functional_fixture import seed_archive, seed_publication, snapshot, write_model

MODEL = RepositoryIdentity.of("model", "fixture/model")
UNMANAGED = RepositoryIdentity.of("dataset", "fixture/unmanaged")
FIXTURE_TIME = datetime(2026, 11, 10, 12, tzinfo=UTC)
BOUNDS = QueryBounds(
    maximum_entries=4096,
    maximum_artifact_bytes=1024 * 1024,
    maximum_total_bytes=8 * 1024 * 1024,
)
CRASH_EXIT = 73
BATCH_STATEMENTS = 16


@pytest.fixture
def policy(tmp_path):
    source = tmp_path / "source"
    source.mkdir(mode=0o700)
    fixture = seed_archive(source, fixture_root=tmp_path)
    return InstalledPolicy(
        Path(fixture["archive_config"]), Path(fixture["archive_root"]), fixture["archive_id"]
    )


def _index(directory, policy):
    config = ReadIndexConfig.model_validate({"profile": "indexed", "directory": str(directory)})
    return ReadIndex(config, archive_root=policy.root, archive_id=policy.archive_id)


def _collect(policy, bounds=BOUNDS):
    return collect_archive(policy, bounds, deadline=time.monotonic() + 10, require_nfs=False)


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _visible(index):
    """Compare logical SQL evidence independently of allocated row IDs and import time."""
    with index.snapshot() as sql:
        generation = selected_generation(sql)
        placements = placement_page(sql, 100)
        publications = sql.query(
            """SELECT r.repository_type,r.repository_id,p.commit_sha,p.publication_id,
                      p.manifest_path,p.manifest_digest,cp.is_current
               FROM catalog_publications cp JOIN publication_evidence p USING(publication_key)
               JOIN repositories r ON r.repository_key=p.repository_key
               WHERE cp.catalog_generation=? AND cp.retained=1
               ORDER BY r.repository_type,r.repository_id,p.commit_sha,p.publication_id""",
            (generation,),
        )
        files = sql.query(
            """SELECT p.manifest_path,f.path,f.size_bytes,f.sha256
               FROM catalog_publications cp JOIN publication_evidence p USING(publication_key)
               JOIN manifest_files f USING(publication_key)
               WHERE cp.catalog_generation=? AND cp.retained=1
               ORDER BY p.manifest_path,f.path""",
            (generation,),
        )
        reports = sql.query(
            """SELECT run_id,report_type,source_name,source_digest
               FROM catalog_reports JOIN report_evidence USING(target_id,run_id,source_name)
               WHERE catalog_generation=? ORDER BY run_id""",
            (generation,),
        )
    return generation, (placements, publications, files, reports)


def _add_publication(policy, number=12):
    queries = LocalQueries(policy.snapshot().config)
    return seed_publication(
        queries, MODEL.type, MODEL.id, number, generation=number - 10, readme=True
    )


def _seed_adjuncts(policy):
    manifest = _add_publication(policy)
    queries = LocalQueries(policy.snapshot().config)
    layout = queries.layout
    seed_publication(queries, UNMANAGED.type, UNMANAGED.id, 31)
    with policy.path.open("a", encoding="utf-8") as stream:
        stream.write(
            '\n[[repositories]]\ntype="model"\nid="fixture/unpublished"\n'
            'enabled=false\ntags=["owned-configured-only"]\n'
        )
    for path in layout.published.rglob("*"):
        path.chmod(PUBLISHED_DIRECTORY_MODE if path.is_dir() else PUBLISHED_FILE_MODE)

    repository = layout.repository(MODEL)
    sha, publication = CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    manifest_path = repository.manifest(sha, publication)
    manifest_digest = _digest(manifest_path)
    access = SourceAccess(layout, manifest)
    extracted = extract_publication(access)
    observation = PublicationObservation(
        archive_id=policy.archive_id,
        repository_type=MODEL.type,
        repository_id=MODEL.id,
        commit_sha=sha,
        publication_id=publication,
        publication_generation=manifest.publication_generation,
        manifest_path=str(layout.archive_relative(manifest_path)),
        manifest_digest=manifest_digest,
        observed_at=FIXTURE_TIME,
        status=extracted.status,
        sources=extracted.sources,
        variants=extracted.variants,
        dataset_formats=extracted.dataset_formats,
        diagnostics=extracted.diagnostics,
    )
    card = capture_repository_card(access, manifest_digest, archive_id=policy.archive_id)
    write_model(repository.observation(sha, publication), observation)
    write_model(repository.card(sha, publication), card)
    write_model(
        layout.repository(UNMANAGED).tag_snapshot,
        RepositoryTagSnapshot(
            archive_id=policy.archive_id,
            repository_type=UNMANAGED.type,
            repository_id=UNMANAGED.id,
            tags=("owned-prior-curation",),
            observed_at=FIXTURE_TIME,
            curation_fingerprint=policy.snapshot().config.curation_fingerprint(),
        ),
    )
    verification = VerificationCatalog.model_validate(
        examples.verification_catalog().model_dump(mode="json")
        | {
            "last_full_verification": None,
            "repositories": [
                {
                    "repository_type": MODEL.type,
                    "repository_id": MODEL.id,
                    "revisions": [
                        {
                            "commit_sha": sha,
                            "publication_id": publication,
                            "outcome": "clean",
                            "verified_at": FIXTURE_TIME.isoformat().replace("+00:00", "Z"),
                        }
                    ],
                }
            ],
        }
    )
    write_model(layout.verification_catalog, verification)
    return manifest, observation, card


def _seed_repair_grace(policy):
    """Write the ordinary AD-13 artifacts for a committed repair in reader grace."""
    layout = ArchiveLayout(policy.root)
    repository = layout.repository(MODEL)
    reference = Reference.model_validate_json(repository.current_ref.read_bytes())
    sha, retired = CommitSha(reference.commit_sha), PublicationId(reference.publication_id)
    old_path = repository.manifest(sha, retired)
    old_bytes = old_path.read_bytes()
    original = RevisionManifest.model_validate_json(old_bytes)
    replacement = PublicationId("a" * 32)
    transaction_id = TransactionId("5" * 32)
    repaired_at = datetime.now(UTC)
    reason = "owned metadata fixture repair"
    copytree(repository.instance(sha, retired), repository.instance(sha, replacement))
    repaired = original.model_copy(
        update={
            "publication_id": replacement,
            "tree": str(repository.manifest_tree_field(sha, replacement)),
            "published_at": repaired_at,
            "verified_at": repaired_at,
            "verification": original.verification.model_copy(update={"verified_at": repaired_at}),
            "repair": RepairProvenance(
                reason=reason,
                repair_of=retired,
                repair_of_manifest=str(layout.archive_relative(old_path)),
                repaired_at=repaired_at,
                transaction_id=transaction_id,
            ),
        }
    )
    write_model(repository.manifest(sha, replacement), repaired)
    switched = reference.model_copy(
        update={
            "publication_id": replacement,
            "tree": str(repository.tree_reference(sha, replacement)),
            "manifest": str(repository.manifest_reference(sha, replacement)),
            "updated_at": repaired_at,
        }
    )
    write_model(repository.revision_ref(sha), switched)
    write_model(repository.current_ref, switched)
    retired_path = repository.retirement_record(sha, retired)
    record = retirement_record(
        layout,
        repository,
        identity=MODEL,
        commit_sha=sha,
        evidence=("owned synthetic repair evidence",),
        generation=original.publication_generation,
        reason=reason,
        replacement_id=replacement,
        retired_id=retired,
        retired_at=repaired_at,
        grace_hours=24,
        transaction_id=transaction_id,
    )
    write_model(retired_path, record)
    repository.retired_manifest(sha, retired).write_bytes(old_bytes)
    transaction = open_transaction(
        layout,
        transaction_id=transaction_id,
        operation="repair",
        run_id=RunId("6" * 32),
        archive_id=policy.archive_id,
        config_fingerprint=policy.snapshot().fingerprint,
        repository_type=MODEL.type,
        repository_id=MODEL.id,
        commit_sha=sha,
        publication_id=retired,
    )
    evidence = {
        "evidence_preserved": {
            "corrupt_instance": original.tree,
            "original_manifest": str(layout.archive_relative(old_path)),
        },
        "revision_ref_switched": {
            "publication_id": replacement,
            "revision_ref_path": str(layout.archive_relative(repository.revision_ref(sha))),
        },
        "retirement_record_written": {
            "retirement_record_path": str(layout.archive_relative(retired_path)),
        },
    }
    for checkpoint in CHECKPOINTS["repair"]:
        transaction.checkpoint(checkpoint, **evidence.get(checkpoint, {}))
        if checkpoint == "repair_committed":
            break
    return original, repaired


def test_actual_archive_layout_preserves_publication_report_and_adjunct_provenance(
    tmp_path, policy
):
    manifest, observation, card = _seed_adjuncts(policy)
    layout = ArchiveLayout(policy.root)
    before = snapshot(policy.root, fixture_root=tmp_path)
    config_before = policy.path.read_bytes()
    with _index(tmp_path / "index", policy) as index:
        generation = import_catalog(index, _collect(policy))
        assert generation == _visible(index)[0]
        _, (placements, publications, files, reports) = _visible(index)
        assert len(publications) == 4
        assert all(digest == _digest(policy.root / path) for *_, path, digest, _ in publications)
        assert len(reports) == 2
        assert {kind for _, kind, _, _ in reports} == {"run", "verification"}
        assert all(digest == _digest(layout.runs / name) for _, _, name, digest in reports)
        current = next(row for row in publications if row[1] == MODEL.id and row[-1] == 1)
        assert current[2:4] == (manifest.commit_sha, manifest.publication_id)
        assert [row[1:] for row in files if row[0] == current[4]] == [
            (entry.path, str(entry.size), entry.sha256) for entry in manifest.files
        ]
        by_identity = {row.identity: row for row in placements}
        assert by_identity[MODEL].configured
        assert by_identity[MODEL].enabled is False
        assert by_identity[MODEL].tags == ("functional",)
        assert by_identity[UNMANAGED].archived is True
        assert by_identity[UNMANAGED].tag_origin == "last_observed"
        assert by_identity[UNMANAGED].tags == ("owned-prior-curation",)
        unpublished = by_identity[RepositoryIdentity.of("model", "fixture/unpublished")]
        assert unpublished.configured
        assert unpublished.archived is False
        _assert_current_adjuncts(index, layout, manifest, observation, card)
    assert snapshot(policy.root, fixture_root=tmp_path) == before
    assert policy.path.read_bytes() == config_before


def _assert_current_adjuncts(index, layout, manifest, observation, card):
    repository = layout.repository(MODEL)
    sha, publication = CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    observation_digest = _digest(repository.observation(sha, publication))
    card_digest = _digest(repository.card(sha, publication))
    verification_digest = _digest(layout.verification_catalog)
    with index.snapshot() as sql:
        generation = selected_generation(sql)
        key = sql.query(
            "SELECT publication_key FROM publication_evidence "
            "WHERE commit_sha=? AND publication_id=?",
            (sha, publication),
        )[0][0]
        assert sql.query(
            """SELECT observation_digest,extractor_version FROM publication_observations
               WHERE catalog_generation=? AND publication_key=?""",
            (generation, key),
        ) == ((observation_digest, observation.extractor_version),)
        assert sql.query(
            """SELECT v.variant_id FROM variants v
               WHERE v.catalog_generation=? AND v.publication_key=? ORDER BY v.variant_id""",
            (generation, key),
        ) == tuple(
            (variant.variant_id,)
            for variant in sorted(observation.variants, key=lambda v: v.variant_id)
        )
        assert sql.query(
            """SELECT e.source_digest,e.state FROM card_observations c
               JOIN card_evidence e USING(publication_key,source_digest)
               WHERE c.catalog_generation=? AND c.publication_key=?""",
            (generation, key),
        ) == ((card_digest, card.state),)
        assert sql.query(
            """SELECT v.state,v.source_digest FROM publication_verification p
               JOIN verification_evidence v USING(publication_key,source_digest)
               WHERE p.catalog_generation=? AND p.publication_key=?""",
            (generation, key),
        ) == (("verified", verification_digest),)


@pytest.mark.parametrize("fault", ["entry_budget", "malformed_ref", "wrong_sentinel"])
def test_failed_collection_never_erases_prior_rows(tmp_path, policy, fault):
    layout = ArchiveLayout(policy.root)
    with _index(tmp_path / "index", policy) as index:
        import_catalog(index, _collect(policy))
        selected = _visible(index)
        bounds = BOUNDS
        if fault == "entry_budget":
            bounds = QueryBounds(
                maximum_entries=1,
                maximum_artifact_bytes=1024 * 1024,
                maximum_total_bytes=8 * 1024 * 1024,
            )
        elif fault == "malformed_ref":
            layout.repository(MODEL).current_ref.write_bytes(b'{"broken":')
        else:
            sentinel = examples.sentinel().model_copy(
                update={"archive_id": "eabff8c1-de5d-4b66-8d28-5e0f817afaea"}
            )
            write_model(layout.sentinel, sentinel)
        with pytest.raises(HfcacheError):
            _collect(policy, bounds)
        assert _visible(index) == selected


def test_missing_initial_archive_never_selects_a_successful_empty_catalog(tmp_path, policy):
    layout = ArchiveLayout(policy.root)
    layout.sentinel.rename(tmp_path / "preserved-sentinel")
    with _index(tmp_path / "index", policy) as index:
        with pytest.raises(HfcacheError):
            _collect(policy)
        with index.snapshot() as sql, pytest.raises(ReadIndexError) as caught:
            placement_page(sql, 100)
        assert caught.value.problems[0].code == "HFAPI009"


def test_unchanged_complete_scan_preserves_generation_and_evidence(tmp_path, policy):
    with _index(tmp_path / "index", policy) as index:
        generation = import_catalog(index, _collect(policy))
        original = _visible(index)
        assert import_catalog(index, _collect(policy)) == generation
        assert _visible(index) == original


def test_archive_removed_during_scan_preserves_prior_rows_and_marks_unavailable(
    tmp_path, policy, monkeypatch
):
    layout = ArchiveLayout(policy.root)
    offline = tmp_path / "offline-archive"
    with _index(tmp_path / "index", policy) as index:
        import_catalog(index, _collect(policy))
        selected = _visible(index)
        original = MetadataReader.read

        def remove_after_sentinel(reader, path, **kwargs):
            raw = original(reader, path, **kwargs)
            if path == layout.sentinel and not offline.exists():
                policy.root.rename(offline)
                assert _visible(index) == selected
            return raw

        monkeypatch.setattr(MetadataReader, "read", remove_after_sentinel)
        with pytest.raises(HfcacheError):
            _collect(policy)
        assert offline.is_dir()
        assert not policy.root.exists()
        record_health(index, "unavailable", observed_at=FIXTURE_TIME, reason="archive_unavailable")
        assert _visible(index) == selected
        with index.snapshot() as sql:
            assert sql.query("SELECT state FROM target_health WHERE target_id='default'") == (
                ("unavailable",),
            )


def test_source_reference_change_during_scan_refuses_mixed_generation(
    tmp_path, policy, monkeypatch
):
    current_path = ArchiveLayout(policy.root).repository(MODEL).current_ref
    previous_reference = current_path.read_bytes()
    _add_publication(policy)
    replacement_reference = current_path.read_bytes()
    assert previous_reference != replacement_reference
    with _index(tmp_path / "index", policy) as index:
        import_catalog(index, _collect(policy))
        selected = _visible(index)
        original = MetadataReader.read
        changed = False

        def switch_after_read(reader, path, **kwargs):
            nonlocal changed
            raw = original(reader, path, **kwargs)
            if path == current_path and not changed:
                current_path.write_bytes(previous_reference)
                changed = True
            return raw

        monkeypatch.setattr(MetadataReader, "read", switch_after_read)
        with pytest.raises(HfcacheError):
            _collect(policy)
        assert changed
        assert _visible(index) == selected


def test_coherent_full_scan_retires_membership_but_preserves_report_history(tmp_path, policy):
    layout = ArchiveLayout(policy.root)
    queries = LocalQueries(policy.snapshot().config)
    seed_publication(queries, UNMANAGED.type, UNMANAGED.id, 31)
    with _index(tmp_path / "index", policy) as index:
        import_catalog(index, _collect(policy))
        first, (old_placements, _, _, old_reports) = _visible(index)
        assert any(row.identity == UNMANAGED for row in old_placements)
        layout.repository(UNMANAGED).directory.rename(tmp_path / "retired-unmanaged")
        replacement = import_catalog(index, _collect(policy))
        assert replacement > first
        selected, (placements, _, _, reports) = _visible(index)
        assert selected == replacement
        assert all(row.identity != UNMANAGED for row in placements)
        assert reports == old_reports


def test_partial_report_walk_preserves_previous_report_membership(tmp_path, policy):
    layout = ArchiveLayout(policy.root)
    with _index(tmp_path / "index", policy) as index:
        import_catalog(index, _collect(policy))
        _, (_, _, _, reports) = _visible(index)
        assert len(reports) == 2
        (layout.runs / reports[0][2]).write_bytes(b'{"broken":')
        generation = import_catalog(index, _collect(policy))
        assert _visible(index)[1][3] == reports
        with index.snapshot() as sql:
            assert sql.query(
                "SELECT reports_complete FROM catalog_imports WHERE catalog_generation=?",
                (generation,),
            ) == ((0,),)


@pytest.mark.parametrize("artifact", ["card", "technical"])
def test_corrupt_optional_observation_preserves_previous_exact_artifact(tmp_path, policy, artifact):
    manifest, _, _ = _seed_adjuncts(policy)
    layout = ArchiveLayout(policy.root)
    repository = layout.repository(MODEL)
    sha, publication = CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    path = (
        repository.card(sha, publication)
        if artifact == "card"
        else repository.observation(sha, publication)
    )
    previous_digest = _digest(path)
    with _index(tmp_path / "index", policy) as index:
        import_catalog(index, _collect(policy))
        initial = _visible(index)
        path.write_bytes(b'{"schema_version":999}')
        generation = import_catalog(index, _collect(policy))
        assert _visible(index)[1] == initial[1]
        with index.snapshot() as sql:
            assert selected_generation(sql) == generation
            assert sql.query(
                "SELECT coverage FROM catalog_generations WHERE catalog_generation=?",
                (generation,),
            ) == (("incomplete",),)
            assert sql.query(
                """SELECT f.source_kind FROM publication_source_failures f
                   JOIN publication_evidence p USING(publication_key)
                   WHERE f.catalog_generation=? AND p.commit_sha=? AND p.publication_id=?""",
                (generation, sha, publication),
            ) == ((artifact,),)
            if artifact == "card":
                query = """SELECT c.source_digest FROM card_observations c
                           JOIN publication_evidence p USING(publication_key)
                           WHERE c.catalog_generation=? AND p.commit_sha=? AND p.publication_id=?"""
            else:
                query = """SELECT o.observation_digest FROM publication_observations o
                           JOIN publication_evidence p USING(publication_key)
                           WHERE o.catalog_generation=? AND p.commit_sha=? AND p.publication_id=?"""
            assert sql.query(query, (generation, sha, publication)) == ((previous_digest,),)


def test_existing_immutable_manifest_cannot_be_redefined(tmp_path, policy):
    repository = ArchiveLayout(policy.root).repository(MODEL)
    with _index(tmp_path / "index", policy) as index:
        import_catalog(index, _collect(policy))
        initial = _visible(index)
        path = repository.manifest(CommitSha(f"{11:040x}"), PublicationId(f"{11:032x}"))
        path.write_bytes(path.read_bytes() + b"\n")
        with pytest.raises(HfcacheError):
            import_catalog(index, _collect(policy))
        assert _visible(index) == initial


def test_repair_grace_predecessor_is_exact_evidence_outside_retained_inventory(tmp_path, policy):
    original, repaired = _seed_repair_grace(policy)
    layout = ArchiveLayout(policy.root)
    repository = layout.repository(MODEL)
    sha = CommitSha(original.commit_sha)
    retired = PublicationId(original.publication_id)
    replacement = PublicationId(repaired.publication_id)
    original_digest = _digest(repository.manifest(sha, retired))
    repaired_digest = _digest(repository.manifest(sha, replacement))
    before = snapshot(policy.root, fixture_root=tmp_path)
    with _index(tmp_path / "index", policy) as index:
        generation = import_catalog(index, _collect(policy))
        assert [row[3] for row in _visible(index)[1][1] if row[1] == MODEL.id] == [replacement]
        with index.snapshot() as sql:
            assert sql.query(
                """SELECT p.publication_id,cp.retained,cp.is_current,p.manifest_digest
                   FROM catalog_publications cp JOIN publication_evidence p USING(publication_key)
                   JOIN repositories r ON r.repository_key=p.repository_key
                   WHERE cp.catalog_generation=? AND r.repository_type=? AND r.repository_id=?
                     AND cp.commit_sha=? ORDER BY p.publication_id""",
                (generation, MODEL.type, MODEL.id, sha),
            ) == ((retired, 0, 0, original_digest), (replacement, 1, 1, repaired_digest))
            assert sql.query(
                """SELECT f.path,f.sha256 FROM manifest_files f
                   JOIN publication_evidence p USING(publication_key)
                   JOIN catalog_publications cp USING(publication_key)
                   WHERE cp.catalog_generation=? AND p.commit_sha=? AND p.publication_id=?
                   ORDER BY f.path""",
                (generation, sha, retired),
            ) == tuple((entry.path, entry.sha256) for entry in original.files)
    assert snapshot(policy.root, fixture_root=tmp_path) == before


def test_cancellation_before_promotion_preserves_prior_generation(tmp_path, policy):
    with _index(tmp_path / "index", policy) as index:
        import_catalog(index, _collect(policy))
        prior = _visible(index)
        _add_publication(policy)
        candidate = _collect(policy)
        cancelled = False

        def checkpoint(name, _ordinal):
            nonlocal cancelled
            if name == "before_promote":
                cancelled = True

        with pytest.raises(ReadIndexError) as caught:
            import_catalog(
                index,
                candidate,
                checkpoint=checkpoint,
                cancelled=lambda: cancelled,
                batch_statements=BATCH_STATEMENTS,
            )
        assert caught.value.problems[0].code == "HFAPI009"
        assert _visible(index) == prior
        assert import_catalog(index, candidate) > prior[0]


def _child_interrupt():
    config, archive, archive_id, index, event, ordinal = sys.argv[1:]
    policy = InstalledPolicy(Path(config), Path(archive), archive_id)
    wanted = (event, int(ordinal))

    def checkpoint(name, batch):
        if (name, batch) == wanted:
            os._exit(CRASH_EXIT)

    with _index(Path(index), policy) as database:
        import_catalog(
            database, _collect(policy), checkpoint=checkpoint, batch_statements=BATCH_STATEMENTS
        )


def _interrupt(policy, directory, event, ordinal):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from tests.unit.test_read_ingest import _child_interrupt; _child_interrupt()",
            str(policy.path),
            str(policy.root),
            policy.archive_id,
            str(directory),
            event,
            str(ordinal),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == CRASH_EXIT, (event, ordinal, result.stderr)


def test_process_interruption_at_every_batch_and_promotion_boundary(tmp_path, policy):
    baseline = _collect(policy)
    _add_publication(policy)
    before = snapshot(policy.root, fixture_root=tmp_path)
    candidate = _collect(policy)
    events = []
    with _index(tmp_path / "expected", policy) as index:
        import_catalog(index, baseline)
        prior_generation, prior = _visible(index)
        import_catalog(
            index,
            candidate,
            checkpoint=lambda name, ordinal: events.append((name, ordinal)),
            batch_statements=BATCH_STATEMENTS,
        )
        new_generation, expected = _visible(index)
    assert new_generation > prior_generation
    assert expected != prior
    assert {name for name, _ in events} >= {
        "before_stage",
        "after_stage",
        "before_batch",
        "after_batch",
        "before_promote",
        "after_promote",
    }
    assert len({ordinal for name, ordinal in events if name == "after_batch"}) >= 2
    assert len(set(events)) == len(events)
    for number, (event, ordinal) in enumerate(events):
        trial = tmp_path / f"trial-{number}"
        with _index(trial, policy) as index:
            import_catalog(index, baseline)
            assert _visible(index) == (prior_generation, prior)
        _interrupt(policy, trial, event, ordinal)
        with _index(trial, policy) as restarted:
            if event == "after_promote":
                assert _visible(restarted) == (new_generation, expected)
            else:
                assert _visible(restarted) == (prior_generation, prior), (event, ordinal)
            import_catalog(restarted, candidate, batch_statements=BATCH_STATEMENTS)
            assert _visible(restarted)[1] == expected, (event, ordinal)
    assert snapshot(policy.root, fixture_root=tmp_path) == before
