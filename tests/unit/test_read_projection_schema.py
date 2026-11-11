"""Real SQLite witnesses for the normalized read projection (INV-024)."""

import hashlib
import json

import pytest

import hfcache.read_database as database
from hfcache.manifests import RevisionManifest
from hfcache.models import Reference, dump, format_timestamp
from hfcache.read_database import ReadIndex, ReadIndexError, Statement
from hfcache.read_projection import ManifestParts, ReportParts, decimal_bytes
from hfcache.reporting import RunReport
from hfcache.server_config import ReadIndexConfig
from tests.fixtures import examples

NOW = "2026-07-25T10:00:00.000000Z"
ARCHIVE = examples.ARCHIVE_ID
REPO = examples.REPOSITORY_ID
SHA = examples.SHA
SECOND_TARGET_ARCHIVE = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d"
LARGE_BYTES = 2**63 + 1
REPORT_RUN = examples.RUN
TIED_RUN = "f" * 32
VERIFICATION_DIGEST = "a" * 64
CARD_DIGEST = "b" * 64


def _open_index(tmp_path):
    config = ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(tmp_path / "index")}
    )
    return ReadIndex(config, archive_root=tmp_path / "archive", archive_id=ARCHIVE)


def _write(index, *statements):
    return index.submit(statements).result(timeout=5)


def _generation(number, target, state):
    complete = state == "ready"
    return Statement(
        "INSERT INTO catalog_generations(catalog_generation,target_id,state,policy_fingerprint,"
        "curation_fingerprint,coverage,created_at,reconciled_at,inventory_at,policy_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            number,
            target,
            state,
            examples.FINGERPRINT,
            "c" * 64,
            "incomplete",
            NOW,
            NOW if complete else None,
            NOW if complete else None,
            NOW,
        ),
    )


def _manifests():
    original = examples.manifest()
    files = (
        original.files[0].model_copy(update={"size": LARGE_BYTES}),
        original.files[1],
    )
    original = RevisionManifest.model_validate(
        original.model_dump()
        | {
            "files": files,
            "total_bytes": sum(file.size for file in files),
            # A stable ordinal preserves two declarations with the same sort key.
            "dependencies": (
                original.dependencies[0],
                original.dependencies[0].model_copy(update={"confidence": "medium"}),
            ),
        }
    )
    repaired = examples.repair_manifest().model_copy(
        update={
            "files": original.files,
            "total_bytes": original.total_bytes,
            "dependencies": original.dependencies,
        }
    )
    dataset = examples.manifest().model_copy(
        update={
            "repository_type": "dataset",
            "tree": examples.TREE.replace("/models/", "/datasets/"),
        }
    )
    other = examples.manifest().model_copy(
        update={
            "commit_sha": examples.OTHER_SHA,
            "publication_id": "4" * 32,
            "publication_generation": 10,
            "hub_endpoint": "https://previous.example",
            "tree": examples.TREE.replace(SHA, examples.OTHER_SHA).replace(
                examples.PUBLICATION, "4" * 32
            ),
        }
    )
    return original, repaired, dataset, other


def _manifest_statements(publication_key, target, repository_key, revision_key, manifest):
    manifest_path = (
        f"published/manifests/{manifest.repository_type}s/{manifest.repository_id}/"
        f"{manifest.commit_sha}/{manifest.publication_id}.json"
    )
    parts = ManifestParts.parse(dump(manifest), manifest_path)
    yield Statement(
        "INSERT INTO publication_evidence VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            publication_key,
            target,
            repository_key,
            revision_key,
            manifest.commit_sha,
            manifest.publication_id,
            decimal_bytes(manifest.publication_generation),
            parts.digest,
            manifest_path,
            manifest.tree,
            decimal_bytes(manifest.total_bytes),
            manifest.file_count,
            len(manifest.dependencies),
            parts.header_json,
        ),
    )
    for values in parts.file_values():
        yield Statement("INSERT INTO manifest_files VALUES(?,?,?,?,?)", (publication_key, *values))
    for values in parts.dependency_values():
        yield Statement(
            "INSERT INTO manifest_dependencies VALUES(?,?,?)", (publication_key, *values)
        )


def _member(generation, publication, manifest, *, current):
    manifest_path = (
        f"published/manifests/{manifest.repository_type}s/{manifest.repository_id}/"
        f"{manifest.commit_sha}/{manifest.publication_id}.json"
    )
    parts = ManifestParts.parse(dump(manifest), manifest_path)
    retained = Reference(
        commit_sha=manifest.commit_sha,
        manifest=manifest_path.removeprefix("published/"),
        publication_generation=manifest.publication_generation,
        publication_id=manifest.publication_id,
        repository_id=manifest.repository_id,
        repository_type=manifest.repository_type,
        tree=manifest.tree.removeprefix("published/"),
        updated_at=examples.at(NOW),
    )
    current_ref = retained.model_copy(update={"updated_at": examples.at("2026-07-25T10:00:01Z")})
    retained_json, current_json = parts.reference_values(
        dump(retained),
        dump(current_ref) if current else None,
    )
    return Statement(
        "INSERT INTO catalog_publications SELECT ?,publication_key,target_id,repository_key,"
        "commit_sha,publication_generation,1,?,?,? FROM publication_evidence "
        "WHERE publication_key=?",
        (generation, int(current), retained_json, current_json, publication),
    )


def _report_statements(report, kind, collection):
    filename = report.started_at.strftime("%Y%m%dT%H%M%SZ") + f"-{report.run_id}.json"
    parts = ReportParts.parse(dump(report), kind, filename, ARCHIVE)
    entries = tuple(parts.entry_values())
    assert collection not in json.loads(parts.header_json)
    yield Statement(
        "INSERT INTO report_evidence VALUES('default',?,?,?,?,?,?,?,?)",
        (
            report.run_id,
            kind,
            filename,
            format_timestamp(report.started_at),
            NOW,
            parts.digest,
            parts.header_json,
            len(entries),
        ),
    )
    for ordinal, entry in entries:
        yield Statement(
            "INSERT INTO report_entries VALUES('default',?,?,?)",
            (report.run_id, ordinal, entry),
        )


@pytest.fixture
def index(tmp_path):
    with _open_index(tmp_path) as index:
        original, repaired, dataset, other = _manifests()
        report = examples.run_report()
        tied = report.model_copy(
            update={
                "run_id": TIED_RUN,
                "started_at": report.started_at.replace(microsecond=100_000),
            }
        )
        verification = examples.verification_report().model_copy(update={"run_id": "e" * 32})
        _write(
            index,
            Statement("INSERT INTO targets VALUES('shadow',?,0)", (SECOND_TARGET_ARCHIVE,)),
            _generation(1, "default", "ready"),
            _generation(2, "default", "ready"),
            _generation(3, "shadow", "ready"),
            _generation(4, "default", "staging"),
            Statement(
                "INSERT INTO repositories VALUES(1,'model',?,?),(2,'dataset',?,?),"
                "(3,'model','organization/disabled','organization/disabled'),"
                "(4,'model','organization/unknown','organization/unknown')",
                (REPO, REPO.casefold(), REPO, REPO.casefold()),
            ),
            Statement(
                "INSERT INTO upstream_repositories VALUES"
                "(1,1,'https://huggingface.co'),(2,2,'https://huggingface.co'),"
                "(3,3,'https://huggingface.co'),(4,1,'https://previous.example')"
            ),
            Statement(
                "INSERT INTO revisions VALUES(1,1,1,?),(2,2,2,?),(3,1,4,?)",
                (SHA, SHA, examples.OTHER_SHA),
            ),
            Statement(
                "INSERT INTO placements VALUES(1,'default',1,'archived','{}'),"
                "(2,'default',1,'archived','{}'),(2,'default',2,'archived','{}'),"
                "(2,'default',3,'unpublished','{}'),(2,'default',4,'unknown','{}'),"
                "(3,'shadow',1,'archived','{}')"
            ),
            Statement("INSERT INTO configured_intent VALUES(2,1,1,0,1,'{}'),(2,3,3,1,0,'{}')"),
            Statement(
                "INSERT INTO tag_sets VALUES(2,1,'configured',NULL),"
                "(2,2,'last_observed',?),(2,3,'configured',NULL),(2,4,'unknown',NULL)",
                (NOW,),
            ),
            Statement(
                "INSERT INTO tags VALUES(2,1,'configured','production','production'),"
                "(2,2,'last_observed','strasse','strasse')"
            ),
            *_manifest_statements(1, "default", 1, 1, original),
            *_manifest_statements(2, "default", 1, 1, repaired),
            *_manifest_statements(3, "default", 2, 2, dataset),
            *_manifest_statements(4, "shadow", 1, 1, original),
            *_manifest_statements(5, "default", 1, 3, other),
            _member(1, 1, original, current=True),
            _member(2, 2, repaired, current=True),
            _member(2, 3, dataset, current=True),
            _member(3, 4, original, current=True),
            _member(2, 5, other, current=False),
            Statement(
                "INSERT INTO publication_observations SELECT 1,publication_key,"
                "manifest_digest,'unsupported','static-next',?,NULL,'{}' "
                "FROM publication_evidence WHERE publication_key=1",
                (NOW,),
            ),
            Statement(
                "INSERT INTO publication_observations SELECT 2,publication_key,manifest_digest,"
                "CASE publication_key WHEN 3 THEN 'missing' ELSE 'partial' END,"
                "CASE publication_key WHEN 3 THEN NULL ELSE 'static-1' END,"
                "CASE publication_key WHEN 3 THEN NULL ELSE ? END,NULL,"
                "CASE publication_key WHEN 3 THEN NULL ELSE '{}' END "
                "FROM publication_evidence WHERE publication_key IN (2,3,5)",
                (NOW,),
            ),
            Statement(
                "INSERT INTO variants VALUES(1,1,?,0,'gguf','Q4_K','ggml',4,12,'{}'),"
                "(2,2,?,1,'gguf','Q4_K','ggml',4,12,'{}')",
                ("0" * 64, "0" * 64),
            ),
            Statement(
                "INSERT INTO card_evidence SELECT publication_key,manifest_digest,?,"
                "'present',?,'{}' FROM publication_evidence WHERE publication_key=1",
                (CARD_DIGEST, NOW),
            ),
            Statement("INSERT INTO card_observations VALUES(1,1,?),(2,2,NULL)", (CARD_DIGEST,)),
            Statement(
                "INSERT INTO verification_evidence VALUES(1,?,'verified',?)",
                (VERIFICATION_DIGEST, NOW),
            ),
            Statement("INSERT INTO publication_verification VALUES(1,1,?)", (VERIFICATION_DIGEST,)),
            *_report_statements(report, "run", "repositories"),
            *_report_statements(tied, "run", "repositories"),
            *_report_statements(verification, "verification", "findings"),
            Statement(
                "INSERT INTO target_health VALUES('default',1,?,'available','{}',NULL)", (NOW,)
            ),
            Statement("UPDATE controller SET projection_generation=2"),
        )
        yield index


def test_migrates_real_v1_and_reopens_without_a_catalog(tmp_path, monkeypatch):
    migrations = database.MIGRATIONS
    with monkeypatch.context() as original:
        original.setattr(database, "MIGRATIONS", migrations[:1])
        with _open_index(tmp_path) as before, before.snapshot() as snapshot:
            controller = snapshot.query("SELECT controller_id,lock_inode FROM controller")
            assert snapshot.query("SELECT version,checksum FROM read_index_schema") == (
                (1, migrations[0].checksum),
            )
    for _ in range(2):
        with _open_index(tmp_path) as after, after.snapshot() as snapshot:
            assert snapshot.query("SELECT controller_id,lock_inode FROM controller") == controller
            assert snapshot.query(
                "SELECT version,checksum FROM read_index_schema ORDER BY version"
            ) == tuple(
                (number, migration.checksum) for number, migration in enumerate(migrations, 1)
            )
            assert snapshot.query("SELECT target_id,archive_id,enabled FROM targets") == (
                ("default", ARCHIVE, 1),
            )
            with pytest.raises(ReadIndexError, match="initializing"):
                snapshot.require_generation()


def test_identity_membership_provenance_and_independent_health(index):
    with index.snapshot() as snapshot:
        generation = snapshot.require_generation()
        assert generation == 2
        assert snapshot.query(
            "SELECT repository_type,repository_id,p.target_id,publication_id,"
            "e.publication_generation FROM placements p JOIN repositories USING(repository_key) "
            "JOIN catalog_publications cp USING(catalog_generation,repository_key) "
            "JOIN publication_evidence e USING(publication_key) "
            "WHERE p.catalog_generation=? AND cp.is_current=1 ORDER BY repository_type",
            (generation,),
        ) == (
            ("dataset", REPO, "default", examples.PUBLICATION, "1"),
            ("model", REPO, "default", examples.REPLACEMENT, "1"),
        )
        assert snapshot.query(
            "SELECT target_id,publication_id,publication_generation FROM publication_evidence "
            "WHERE repository_key=1 AND commit_sha=? ORDER BY target_id,publication_key",
            (SHA,),
        ) == (
            ("default", examples.PUBLICATION, "1"),
            ("default", examples.REPLACEMENT, "1"),
            ("shadow", examples.PUBLICATION, "1"),
        )
        assert snapshot.query(
            "SELECT p.repository_key,p.archive_state,i.enabled,t.origin,t.observed_at "
            "FROM placements p LEFT JOIN configured_intent i "
            "USING(catalog_generation,repository_key) "
            "JOIN tag_sets t USING(catalog_generation,repository_key) "
            "WHERE p.catalog_generation=? ORDER BY p.repository_key",
            (generation,),
        ) == (
            (1, "archived", 1, "configured", None),
            (2, "archived", None, "last_observed", NOW),
            (3, "unpublished", 0, "configured", None),
            (4, "unknown", None, "unknown", None),
        )
        assert snapshot.query(
            "SELECT repository_key,tag FROM tags WHERE catalog_generation=? "
            "AND instr(folded_tag,?)>0",
            (generation, "ß".casefold()),
        ) == ((2, "strasse"),)
        assert snapshot.query(
            "SELECT coverage FROM publication_observations WHERE catalog_generation=? "
            "ORDER BY publication_key",
            (generation,),
        ) == (("partial",), ("missing",), ("partial",))
        assert snapshot.query(
            "SELECT p.publication_id FROM catalog_publications cp JOIN publication_evidence p "
            "USING(publication_key) WHERE cp.catalog_generation=? AND cp.repository_key=1 "
            "AND cp.retained=1 ORDER BY length(cp.publication_generation),"
            "cp.publication_generation,cp.commit_sha,cp.publication_key",
            (generation,),
        ) == ((examples.REPLACEMENT,), ("4" * 32,))
        assert snapshot.query(
            "SELECT p.publication_id, v.state FROM catalog_publications cp "
            "JOIN publication_evidence p USING(publication_key) "
            "LEFT JOIN publication_verification pv USING(catalog_generation,publication_key) "
            "LEFT JOIN verification_evidence v USING(publication_key,source_digest) "
            "WHERE cp.repository_key=1 AND cp.is_current=1 ORDER BY cp.catalog_generation",
        ) == (
            (examples.PUBLICATION, "verified"),
            (examples.REPLACEMENT, None),
            (examples.PUBLICATION, None),
        )
    _write(
        index, Statement("UPDATE target_health SET health_generation=2 WHERE target_id='default'")
    )
    with index.snapshot() as snapshot:
        assert snapshot.require_generation() == generation
        assert snapshot.query("SELECT health_generation FROM target_health") == ((2,),)


def test_ordered_immutable_evidence_survives_old_membership_removal(index):
    _write(index, Statement("DELETE FROM catalog_generations WHERE catalog_generation=1"))
    with index.snapshot() as snapshot:
        assert snapshot.require_generation() == 2
        assert (
            snapshot.query(
                "SELECT publication_key FROM catalog_publications WHERE publication_key=1"
            )
            == ()
        )
        assert (
            snapshot.query(
                "SELECT publication_key FROM publication_observations WHERE publication_key=1"
            )
            == ()
        )
        original = _manifests()[0]
        header, total, digest = snapshot.query(
            "SELECT manifest_header_json,total_bytes,manifest_digest FROM publication_evidence "
            "WHERE publication_key=1"
        )[0]
        files = snapshot.query(
            "SELECT path,size_bytes,entry_json FROM manifest_files WHERE publication_key=1 "
            "ORDER BY path"
        )
        dependencies = snapshot.query(
            "SELECT entry_json FROM manifest_dependencies WHERE publication_key=1 ORDER BY ordinal"
        )
        assert files[0][1] == str(LARGE_BYTES)
        assert total == str(original.total_bytes)
        assert digest == hashlib.sha256(dump(original)).hexdigest()
        assert (
            RevisionManifest.model_validate_json(
                json.dumps(
                    json.loads(header)
                    | {
                        "files": [json.loads(entry) for _, _, entry in files],
                        "dependencies": [json.loads(entry) for (entry,) in dependencies],
                    }
                )
            )
            == original
        )
        assert snapshot.query("SELECT state FROM card_evidence WHERE publication_key=1") == (
            ("present",),
        )
        assert snapshot.query(
            "SELECT state FROM verification_evidence WHERE publication_key=1"
        ) == (("verified",),)
        assert snapshot.query(
            "SELECT run_id FROM report_evidence WHERE target_id='default' ORDER BY source_name DESC"
        ) == (("e" * 32,), (TIED_RUN,), (REPORT_RUN,))
        report_header, report_digest, count = snapshot.query(
            "SELECT header_json,source_digest,entry_count FROM report_evidence "
            "WHERE target_id='default' AND run_id=?",
            (REPORT_RUN,),
        )[0]
        report_entries = snapshot.query(
            "SELECT entry_json FROM report_entries WHERE target_id='default' AND run_id=? "
            "ORDER BY ordinal",
            (REPORT_RUN,),
        )
        assert count == len(report_entries) == 1
        assert report_digest == hashlib.sha256(dump(examples.run_report())).hexdigest()
        assert (
            RunReport.model_validate_json(
                json.dumps(
                    json.loads(report_header)
                    | {"repositories": [json.loads(entry) for (entry,) in report_entries]}
                )
            )
            == examples.run_report()
        )


@pytest.mark.parametrize(
    ("sql", "parameters"),
    [
        ("UPDATE targets SET enabled=1 WHERE target_id='shadow'", ()),
        ("INSERT INTO placements VALUES(1,'shadow',2,'unpublished','{}')", ()),
        ("UPDATE configured_intent SET upstream_key=2 WHERE repository_key=1", ()),
        (
            (
                "INSERT INTO publication_evidence "
                "SELECT 99,target_id,repository_key,2,commit_sha,?,"
                "publication_generation,manifest_digest,manifest_path,tree,total_bytes,file_count,"
                "dependency_count,manifest_header_json FROM publication_evidence "
                "WHERE publication_key=4"
            ),
            ("f" * 32,),
        ),
        ("INSERT INTO catalog_publications VALUES(2,4,'default',1,?,'1',0,0,NULL,NULL)", (SHA,)),
        ("UPDATE catalog_publications SET is_current=1 WHERE publication_key=5", ()),
        (
            "INSERT INTO catalog_publications VALUES(2,1,'default',1,?,'1',1,0,'{}',NULL)",
            (SHA,),
        ),
        (
            "UPDATE publication_observations SET manifest_digest=? WHERE publication_key=2",
            ("f" * 64,),
        ),
        (
            "INSERT INTO card_evidence VALUES(1,?,?,'present',?,'{}')",
            ("f" * 64, "e" * 64, NOW),
        ),
        ("UPDATE card_observations SET source_digest=? WHERE publication_key=2", (CARD_DIGEST,)),
        ("INSERT INTO publication_verification VALUES(2,2,?)", (VERIFICATION_DIGEST,)),
        ("INSERT INTO variants VALUES(3,4,?,0,'gguf',NULL,NULL,NULL,NULL,'{}')", ("1" * 64,)),
        ("UPDATE variants SET total_bytes=NULL WHERE eligible=1", ()),
        ("INSERT INTO tags VALUES(2,4,'last_observed','invented','invented')", ()),
        ("INSERT INTO manifest_files VALUES(1,'new-path','01',?,'{}')", ("0" * 64,)),
        ("INSERT INTO report_entries VALUES('shadow',?,0,'{}')", (REPORT_RUN,)),
    ],
)
def test_constraints_refuse_mismatched_target_instance_evidence_and_intent(index, sql, parameters):
    with pytest.raises(ReadIndexError, match="HFAPI023"):
        _write(index, Statement(sql, parameters))


@pytest.mark.parametrize("generation", [0, 1, 3, 4, 999])
def test_pointer_refuses_disabled_staged_or_missing_generation(index, generation):
    with pytest.raises(ReadIndexError, match="HFAPI023"):
        _write(index, Statement("UPDATE controller SET projection_generation=?", (generation,)))
    with index.snapshot() as snapshot:
        assert snapshot.require_generation() == 2


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM catalog_generations WHERE catalog_generation=2",
        "UPDATE catalog_generations SET state='failed' WHERE catalog_generation=2",
    ],
)
def test_selected_generation_cannot_be_removed_or_demoted(index, sql):
    with pytest.raises(ReadIndexError, match="HFAPI023"):
        _write(index, Statement(sql))


@pytest.mark.parametrize(
    ("query", "parameters", "index_name"),
    [
        (
            (
                "SELECT p.repository_key FROM repositories r JOIN placements p "
                "USING(repository_key) "
                "WHERE r.repository_type=? AND r.repository_id=? AND p.catalog_generation=? "
                "AND p.target_id=?"
            ),
            ("model", REPO, 2, "default"),
            "sqlite_autoindex_repositories_1",
        ),
        (
            (
                "SELECT repository_key FROM placements WHERE catalog_generation=? "
                "AND archive_state='archived' ORDER BY repository_key"
            ),
            (2,),
            "placement_scope",
        ),
        (
            (
                "SELECT publication_key FROM catalog_publications WHERE catalog_generation=? "
                "AND repository_key=? AND retained=1 ORDER BY length(publication_generation),"
                "publication_generation,commit_sha,publication_key LIMIT 20"
            ),
            (2, 1),
            "publication_page",
        ),
        (
            (
                "SELECT publication_key FROM catalog_publications WHERE catalog_generation=? "
                "AND repository_key=? AND retained=1 AND commit_sha=?"
            ),
            (2, 1, SHA),
            "retained_sha",
        ),
        (
            (
                "SELECT publication_key FROM variants WHERE catalog_generation=? AND eligible=1 "
                "AND format=? AND quantization=? AND quantization_method=? AND bits=? "
                "AND total_bytes<=?"
            ),
            (2, "gguf", "Q4_K", "ggml", 4, 100),
            "variant_filters",
        ),
        (
            "SELECT repository_key FROM tags WHERE catalog_generation=? AND tag=? AND origin=?",
            (2, "strasse", "last_observed"),
            "tag_filter",
        ),
        (
            (
                "SELECT path FROM manifest_files WHERE publication_key=? AND path>? "
                "ORDER BY path LIMIT 20"
            ),
            (2, ""),
            "PRIMARY KEY",
        ),
        (
            (
                "SELECT ordinal FROM report_entries WHERE target_id=? AND run_id=? AND ordinal>? "
                "ORDER BY ordinal LIMIT 20"
            ),
            ("default", REPORT_RUN, -1),
            "PRIMARY KEY",
        ),
        (
            (
                "SELECT run_id FROM report_evidence WHERE target_id=? AND source_name<? "
                "ORDER BY source_name DESC LIMIT 20"
            ),
            ("default", "99999999"),
            "report_page",
        ),
    ],
)
def test_representative_page_and_filter_plans_use_indexes(index, query, parameters, index_name):
    with index.snapshot() as snapshot:
        details = tuple(
            detail for *_, detail in snapshot.query("EXPLAIN QUERY PLAN " + query, parameters)
        )
        assert any("SEARCH" in detail and index_name in detail for detail in details), details
        assert not any("TEMP B-TREE" in detail for detail in details), details


def test_current_and_retained_reference_observation_times_remain_distinct(index):
    with index.snapshot() as snapshot:
        retained, current = snapshot.query(
            "SELECT reference_json,current_reference_json FROM catalog_publications "
            "WHERE catalog_generation=2 AND publication_key=2"
        )[0]
    old = Reference.model_validate_json(retained)
    new = Reference.model_validate_json(current)
    assert old.updated_at != new.updated_at
    assert old.model_dump(exclude={"updated_at"}) == new.model_dump(exclude={"updated_at"})


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE publication_evidence SET manifest_digest='"
        + "f" * 64
        + "' WHERE publication_key=1",
        "UPDATE manifest_files SET size_bytes='1' WHERE publication_key=1",
        "UPDATE report_evidence SET entry_count=0",
        "UPDATE verification_evidence SET state='failed'",
    ],
)
def test_immutable_evidence_refuses_in_place_updates(index, sql):
    with pytest.raises(ReadIndexError):
        _write(index, Statement(sql))


def test_selected_empty_generation_cannot_be_renumbered(index):
    _write(
        index,
        _generation(5, "default", "ready"),
        Statement("UPDATE controller SET projection_generation=5"),
    )
    with pytest.raises(ReadIndexError):
        _write(
            index,
            Statement(
                "UPDATE catalog_generations SET catalog_generation=6 WHERE catalog_generation=5"
            ),
        )
    with index.snapshot() as snapshot:
        assert snapshot.require_generation() == 5


@pytest.mark.parametrize(
    ("sql", "value"),
    [
        (
            "INSERT INTO report_evidence VALUES('default',?,'run','nul.json','time','time',"
            "'" + "f" * 64 + "','{}',0)",
            "a" * 32 + "\x00tail",
        ),
        ("INSERT INTO manifest_files VALUES(1,'new-file',?,'" + "f" * 64 + "','{}')", "1\x00tail"),
    ],
)
def test_sql_identity_and_decimal_checks_refuse_nul_suffixes(index, sql, value):
    with pytest.raises(ReadIndexError):
        _write(index, Statement(sql, (value,)))
