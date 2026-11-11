"""Exact evidence and a bounded selected placement page (INV-024)."""

import hashlib
import json

import pytest

import hfcache.read_projection as projection
from hfcache.catalog_models import variant_identity
from hfcache.errors import IntegrityError
from hfcache.identity import RepositoryIdentity
from hfcache.manifests import RevisionManifest
from hfcache.models import dump
from hfcache.read_database import ReadIndexError, Statement
from hfcache.read_projection import CardParts, ManifestParts, ObservationParts, ReportParts
from hfcache.reporting import RecoveryReport
from tests.fixtures import examples
from tests.unit import test_read_projection_schema as schema

index = schema.index


@pytest.fixture
def manifest():
    return ManifestParts.parse(dump(examples.manifest()), examples.MANIFEST_PATH)


def test_manifest_split_preserves_original_digest_and_exact_validated_content():
    raw = dump(examples.manifest()) + b"\n "
    parts = ManifestParts.parse(raw, examples.MANIFEST_PATH)
    header = json.loads(parts.header_json)
    assert not {"files", "dependencies"} & header.keys()
    rebuilt = RevisionManifest.model_validate(
        header
        | {
            "files": [json.loads(entry) for _, _, _, entry in parts.file_values()],
            "dependencies": [json.loads(entry) for _, entry in parts.dependency_values()],
        }
    )
    assert parts.digest == hashlib.sha256(raw).hexdigest()
    assert parts.digest != hashlib.sha256(dump(rebuilt)).hexdigest()
    assert rebuilt == examples.manifest()


@pytest.mark.parametrize("mutation", ["duplicate", "future", "tree", "path", "surrogate"])
def test_manifest_parser_refuses_ambiguous_or_wrong_evidence(mutation):
    raw = dump(examples.manifest())
    path = examples.MANIFEST_PATH
    if mutation == "duplicate":
        raw = b'{"schema_version":1,' + raw[1:]
    elif mutation == "future":
        raw = dump(examples.manifest().model_copy(update={"schema_version": 2}))
    elif mutation == "tree":
        raw = dump(examples.manifest().model_copy(update={"tree": "wrong/tree"}))
    elif mutation == "surrogate":
        raw = json.dumps(
            examples.manifest().model_dump(mode="json") | {"requested_revision": "\ud800"},
            ensure_ascii=True,
        ).encode()
    else:
        path = "wrong/manifest.json"
    with pytest.raises(IntegrityError):
        ManifestParts.parse(raw, path)


def test_bounded_source_and_exact_numeric_and_folded_values(monkeypatch):
    raw = dump(examples.manifest())
    monkeypatch.setattr(projection, "MAXIMUM_EVIDENCE_BYTES", len(raw) - 1)
    with pytest.raises(ReadIndexError) as held:
        ManifestParts.parse(raw, examples.MANIFEST_PATH)
    assert held.value.problems[0].code == "HFAPI005"
    assert projection.decimal_bytes(2**64 + 1) == "18446744073709551617"
    for invalid in (True, -1):
        with pytest.raises(IntegrityError):
            projection.decimal_bytes(invalid)
    folded = projection.repository_values(RepositoryIdentity.of("model", "Org/STRASSE"))
    assert folded == ("model", "Org/STRASSE", "org/strasse")
    assert "Straße".casefold() in folded[2]


@pytest.mark.parametrize(
    ("status", "extractor", "coverage", "eligible"),
    [
        ("complete", "static-1", "usable", 1),
        ("partial", "static-1", "partial", 1),
        ("unsupported", "static-1", "unsupported", 0),
        ("failed", "static-1", "failed", 0),
        ("complete", "static-next", "unsupported", 0),
    ],
)
def test_bound_observations_distinguish_coverage_from_known_matches(
    manifest, status, extractor, coverage, eligible
):
    source = examples.publication_observation()
    variant = source.variants[0]
    variant = variant.model_copy(
        update={"variant_id": variant_identity(variant.members, extractor)}
    )
    raw = dump(
        source.model_copy(
            update={"status": status, "extractor_version": extractor, "variants": (variant,)}
        )
    )
    parts = ObservationParts.parse(raw, manifest, examples.ARCHIVE_ID)
    assert parts.coverage == coverage
    assert parts.digest == hashlib.sha256(raw).hexdigest()
    assert "variants" not in json.loads(parts.header_json)
    assert next(parts.variant_values())[:7] == (
        variant.variant_id,
        eligible,
        "safetensors",
        None,
        "awq",
        4,
        variant.total_bytes,
    )


@pytest.mark.parametrize("mutation", ["digest", "instance", "member", "source", "source_path"])
def test_observation_refuses_cross_artifact_or_wrong_manifest_membership(manifest, mutation):
    source = examples.publication_observation()
    variant = source.variants[0]
    if mutation == "digest":
        source = source.model_copy(update={"manifest_digest": "f" * 64})
    elif mutation == "instance":
        source = source.model_copy(update={"publication_id": examples.REPLACEMENT})
    elif mutation == "member":
        members = (variant.members[0].model_copy(update={"size_bytes": 1}),)
        source = source.model_copy(
            update={
                "variants": (
                    variant.model_copy(
                        update={
                            "members": members,
                            "total_bytes": 1,
                            "variant_id": variant_identity(members),
                        }
                    ),
                )
            }
        )
    elif mutation == "source":
        source = source.model_copy(
            update={
                "sources": (
                    source.sources[0].model_copy(
                        update={
                            "sha256": "f" * 64,
                        }
                    ),
                )
            }
        )
    else:
        source = source.model_copy(
            update={
                "variants": (
                    variant.model_copy(
                        update={
                            "source_paths": ("unknown.json",),
                        }
                    ),
                )
            }
        )
    with pytest.raises(IntegrityError):
        ObservationParts.parse(dump(source), manifest, examples.ARCHIVE_ID)


def test_card_source_binding_and_inert_presentation_are_both_required(manifest):
    absent = examples.repository_card()
    assert CardParts.parse(dump(absent), manifest, examples.ARCHIVE_ID).card == absent
    source = manifest.manifest
    readme = source.files[0].model_copy(update={"path": "README.md"})
    revised = source.model_copy(update={"files": (readme, source.files[1])})
    with_readme = ManifestParts.parse(dump(revised), manifest.manifest_path)

    def card(markdown):
        return absent.model_copy(
            update={
                "manifest_digest": with_readme.digest,
                "source_path": "README.md",
                "expected_source_sha256": readme.sha256,
                "state": "present",
                "markdown": markdown,
                "presentation_sha256": hashlib.sha256(markdown.encode()).hexdigest(),
                "diagnostics": (),
            }
        )

    present = card("Hello.\n")
    assert CardParts.parse(dump(present), with_readme, examples.ARCHIVE_ID).card == present
    with pytest.raises(IntegrityError):
        CardParts.parse(
            dump(card("![remote](https://example.invalid/image.png)\n")),
            with_readme,
            examples.ARCHIVE_ID,
        )
    with pytest.raises(IntegrityError):
        CardParts.parse(dump(present), manifest, examples.ARCHIVE_ID)


@pytest.mark.parametrize("kind", ["run", "verification", "recovery"])
def test_report_parts_preserve_family_order_and_exact_file_identity(kind):
    report = examples.run_report()
    collection = "repositories"
    if kind == "verification":
        report = examples.verification_report()
        collection = "findings"
    elif kind == "recovery":
        report = RecoveryReport.model_validate(
            report.model_dump(exclude={"repositories", "totals"}) | {"command": "recover"}
        )
        collection = "remediations"
    filename = report.started_at.strftime("%Y%m%dT%H%M%SZ") + f"-{report.run_id}.json"
    raw = dump(report)
    parts = ReportParts.parse(raw, kind, filename, report.archive_id)
    assert parts.digest == hashlib.sha256(raw).hexdigest()
    assert parts.source_name == filename
    header = json.loads(parts.header_json)
    entries = tuple(parts.entry_values())
    assert collection not in header
    assert tuple(ordinal for ordinal, _ in entries) == tuple(range(len(entries)))
    assert (
        type(report).model_validate(
            header | {collection: [json.loads(entry) for _, entry in entries]}
        )
        == report
    )
    with pytest.raises(IntegrityError):
        ReportParts.parse(raw, kind, "wrong.json", report.archive_id)


def test_selected_placement_page_preserves_unknown_and_empty_distinctions(index):
    with index.snapshot() as snapshot:
        rows = projection.placement_page(snapshot, 4)
        assert snapshot.statements == 2
    assert [
        (r.identity.selector, r.configured, r.enabled, r.archived, r.tag_origin, r.tags)
        for r in rows
    ] == [
        (f"dataset:{examples.REPOSITORY_ID}", False, None, True, "last_observed", ("strasse",)),
        ("model:organization/disabled", True, False, False, "configured", ()),
        (f"model:{examples.REPOSITORY_ID}", True, True, True, "configured", ("production",)),
        ("model:organization/unknown", False, None, None, "unknown", ()),
    ]
    index.submit(
        (Statement("DELETE FROM tag_sets WHERE catalog_generation=2 AND repository_key=3"),)
    ).result(timeout=5)
    with index.snapshot() as snapshot, pytest.raises(ReadIndexError, match="provenance"):
        projection.placement_page(snapshot, 4)


def test_current_reference_cannot_substitute_repair_predecessor(manifest):
    retained = examples.reference()
    original, current = manifest.reference_values(dump(retained))
    assert current is None
    assert json.loads(original) == retained.model_dump(mode="json")
    wrong = retained.model_copy(update={"publication_id": examples.REPLACEMENT})
    with pytest.raises(IntegrityError):
        manifest.reference_values(dump(retained), dump(wrong))
    with pytest.raises(IntegrityError):
        manifest.reference_values(dump(wrong))


def test_report_refuses_exponent_overflow_in_arbitrary_evidence():
    source = examples.run_report()
    payload = source.model_dump(mode="json", exclude={"repositories", "totals"}) | {
        "command": "recover",
        "remediations": [
            {
                "transaction_id": examples.TRANSACTION,
                "outcome": "pending",
                "reason": "owned",
                "remedy": "preserve",
                "evidence": {"measurement": 7.5},
            }
        ],
    }
    filename = source.started_at.strftime("%Y%m%dT%H%M%SZ") + f"-{source.run_id}.json"
    raw = json.dumps(payload, separators=(",", ":")).encode()
    assert b'"measurement":7.5' in raw
    assert ReportParts.parse(raw, "recovery", filename, source.archive_id).kind == "recovery"
    with pytest.raises(IntegrityError):
        ReportParts.parse(
            raw.replace(b'"measurement":7.5', b'"measurement":1e999'),
            "recovery",
            filename,
            source.archive_id,
        )


def test_dangling_selection_refuses_instead_of_returning_empty(index):
    # Deliberate fixture fault: bypass the selected-row DDL guard and move the
    # currently selected empty catalog. The reader must also validate scope.
    schema._write(
        index,
        schema._generation(5, "default", "ready"),
        Statement("UPDATE controller SET projection_generation=5"),
        Statement("DROP TRIGGER keep_selected_catalog_ready"),
        Statement("UPDATE catalog_generations SET catalog_generation=6 WHERE catalog_generation=5"),
    )
    with index.snapshot() as snapshot, pytest.raises(ReadIndexError, match="inconsistent"):
        projection.placement_page(snapshot, 4)
