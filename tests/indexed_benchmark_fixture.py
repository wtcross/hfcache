"""Deterministic synthetic projection scale fixture, never physical archive proof."""

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hfcache.catalog_models import (
    ModelVariant,
    PublicationObservation,
    VariantMember,
    variant_identity,
)
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity
from hfcache.manifests import FileEntry, RevisionManifest
from hfcache.models import Reference, dump, format_timestamp
from hfcache.paths import ArchiveLayout
from hfcache.read_database import ReadIndex, Statement
from hfcache.read_health import CollectorProgress, record_collector_progress
from hfcache.read_ingest import record_health
from hfcache.read_projection import (
    ManifestParts,
    ObservationParts,
    decimal_bytes,
    repository_values,
)
from hfcache.server_config import ReadIndexConfig
from tests.fixtures import examples

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

ARCHIVE_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
ENDPOINT = "https://huggingface.co"
BATCH_SIZE = 256
FACETS = ("tag", "format", "quantization_method", "quantization")
UNICODE_FILE = "maßstab-ﬁxture.safetensors"


@dataclass(frozen=True)
class CorpusSpec:
    repositories: int = 64
    files_per_publication: int = 34
    retained_publications: int = 3

    def __post_init__(self) -> None:
        if (
            not 8 <= self.repositories <= 100000
            or not 2 <= self.files_per_publication <= 4096
            or self.retained_publications != 3
        ):
            message = "unsupported owned benchmark corpus bounds"
            raise ValueError(message)


@dataclass(frozen=True)
class BenchmarkFixture:
    workspace: Path
    spec: CorpusSpec
    facts: dict[str, Any]

    @property
    def archive_root(self) -> Path:
        return self.workspace / "archive-source-absent"

    @property
    def directory(self) -> Path:
        return self.workspace / "index"

    def settings(self) -> ReadIndexConfig:
        return ReadIndexConfig.model_validate(
            {"profile": "indexed", "directory": str(self.directory), "readers": 20}
        )

    def open(self) -> ReadIndex:
        return ReadIndex(self.settings(), archive_root=self.archive_root, archive_id=ARCHIVE_ID)


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _identity(number: int) -> RepositoryIdentity:
    # Every tenth pair deliberately shares a display ID across model/dataset.
    kind = "dataset" if number % 10 == 0 else "model"
    named = number - 1 if number % 10 == 0 and number else number
    return RepositoryIdentity.of(kind, f"benchmark/fixture-{named:05d}")


def _parts(
    identity: RepositoryIdentity,
    number: int,
    generation: int,
    spec: CorpusSpec,
    *,
    repair: bool = False,
) -> tuple[ManifestParts, ObservationParts]:
    sha = hashlib.sha1(
        f"revision:{number}:{generation}".encode(), usedforsecurity=False
    ).hexdigest()
    publication = hashlib.md5(
        f"publication:{number}:{generation}:{repair}".encode(), usedforsecurity=False
    ).hexdigest()
    template = examples.manifest().model_dump()
    source = examples.manifest().files[0].model_dump()
    files = []
    for ordinal in range(spec.files_per_publication):
        size = 1048576 + ordinal
        edge = number == min(7777, spec.repositories - 2)
        if edge and ordinal == 1:
            size = 2**63 + 17
        path = (
            UNICODE_FILE
            if edge and ordinal == spec.files_per_publication - 1
            else f"file-{ordinal:04d}.safetensors"
        )
        files.append(FileEntry.model_validate(source | {"path": path, "size": size}))
    total = sum(item.size for item in files)
    repository = ArchiveLayout(Path("/projection")).repository(identity)
    previous = hashlib.md5(
        f"publication:{number}:{generation}:False".encode(), usedforsecurity=False
    ).hexdigest()
    manifest = RevisionManifest.model_validate(
        template
        | {
            "repository_type": identity.type,
            "repository_id": identity.id,
            "commit_sha": sha,
            "publication_id": publication,
            "publication_generation": generation,
            "tree": str(repository.manifest_tree_field(CommitSha(sha), PublicationId(publication))),
            "files": files,
            "file_count": len(files),
            "total_bytes": total,
            "dependencies": [],
            "repair": {
                "reason": "synthetic same-SHA repair example",
                "repair_of": previous,
                "repair_of_manifest": (
                    f"published/manifests/{identity.type}s/{identity.id}/{sha}/{previous}.json"
                ),
                "repaired_at": template["published_at"],
                "transaction_id": "d" * 32,
            }
            if repair
            else None,
            "verification": template["verification"]
            | {"hashed_objects": len(files), "hashed_bytes": total, "reused_digests": 0},
        }
    )
    path = f"published/manifests/{identity.type}s/{identity.id}/{sha}/{publication}.json"
    parts = ManifestParts.parse(dump(manifest), path)
    variants = []
    if identity.type == "model":
        for ordinal, role in (
            ((0, "primary"), (1, "auxiliary")) if number % 10 == 1 else ((0, "primary"),)
        ):
            member = VariantMember(path=files[ordinal].path, size_bytes=files[ordinal].size)
            variants.append(
                ModelVariant(
                    variant_id=variant_identity(
                        (member,), "future-1" if number % 37 == 0 else "static-1"
                    ),
                    format="safetensors",
                    quantization=None,
                    quantization_method="gptq",
                    bits=8,
                    role=role,
                    members=(member,),
                    total_bytes=member.size_bytes,
                    completeness="complete",
                    evidence="header",
                    source_paths=(member.path,),
                )
            )
    observation = PublicationObservation(
        archive_id=ARCHIVE_ID,
        repository_type=identity.type,
        repository_id=identity.id,
        commit_sha=sha,
        publication_id=publication,
        publication_generation=generation,
        manifest_path=path,
        manifest_digest=parts.digest,
        extractor_version="future-1" if number % 37 == 0 else "static-1",
        observed_at=examples.at("2026-11-10T12:00:00Z"),
        status="partial" if number % 31 == 0 else "complete",
        variants=tuple(sorted(variants, key=lambda item: item.variant_id)),
        dataset_formats=("parquet",) if identity.type == "dataset" else (),
    )
    return parts, ObservationParts.parse(dump(observation), parts, ARCHIVE_ID)


def _publication(  # noqa: PLR0913 - complete immutable publication identity
    number: int,
    key: int,
    revision_key: int,
    parts: ManifestParts,
    observation: ObservationParts,
    *,
    retained: bool,
    current: bool,
) -> Iterator[Statement]:
    manifest = parts.manifest
    yield Statement(
        "INSERT INTO revisions VALUES(?,?,?,?) ON CONFLICT(upstream_key,commit_sha) DO NOTHING",
        (revision_key, number, number, manifest.commit_sha),
    )
    yield Statement(
        "INSERT INTO publication_evidence VALUES(?,'default',?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            key,
            number,
            revision_key,
            manifest.commit_sha,
            manifest.publication_id,
            str(manifest.publication_generation),
            parts.digest,
            parts.manifest_path,
            manifest.tree,
            decimal_bytes(manifest.total_bytes),
            manifest.file_count,
            len(manifest.dependencies),
            parts.header_json,
        ),
    )
    reference = Reference(
        repository_type=manifest.repository_type,
        repository_id=manifest.repository_id,
        commit_sha=manifest.commit_sha,
        publication_id=manifest.publication_id,
        publication_generation=manifest.publication_generation,
        tree=manifest.tree.removeprefix("published/"),
        manifest=parts.manifest_path.removeprefix("published/"),
        updated_at=manifest.published_at,
    )
    ref, cur = parts.reference_values(dump(reference), dump(reference) if current else None)
    yield Statement(
        "INSERT INTO catalog_publications VALUES(1,?,'default',?,?,?,?,?,?,?)",
        (
            key,
            number,
            manifest.commit_sha,
            str(manifest.publication_generation),
            int(retained),
            int(current),
            ref if retained else None,
            cur,
        ),
    )
    for values in parts.file_values():
        yield Statement("INSERT INTO manifest_files VALUES(?,?,?,?,?)", (key, *values))
    for values in parts.dependency_values():
        yield Statement("INSERT INTO manifest_dependencies VALUES(?,?,?)", (key, *values))
    yield Statement(
        "INSERT INTO publication_observations VALUES(1,?,?,?,?,?,?,?)",
        (
            key,
            parts.digest,
            observation.coverage,
            observation.observation.extractor_version,
            format_timestamp(observation.observation.observed_at),
            observation.digest,
            observation.header_json,
        ),
    )
    for values in observation.variant_values():
        yield Statement("INSERT INTO variants VALUES(1,?,?,?,?,?,?,?,?,?)", (key, *values))
    if observation.coverage in {"usable", "partial"}:
        for format_name in observation.observation.dataset_formats:
            yield Statement("INSERT INTO dataset_formats VALUES(1,?,?)", (key, format_name))
    yield Statement("INSERT INTO card_observations VALUES(1,?,NULL)", (key,))


def _rows(spec: CorpusSpec, now: str, digest: Any) -> Iterator[Statement]:
    yield Statement(
        "INSERT INTO catalog_generations VALUES(1,'default','staging',"
        "?,?,'complete',?,NULL,NULL,NULL,NULL,?)",
        ("a" * 64, "b" * 64, now, now),
    )
    yield Statement("INSERT INTO catalog_imports VALUES(1,?,1,1,1,NULL)", ("c" * 64,))
    configuration_order = 0
    for offset in range(spec.repositories):
        number = offset + 1
        identity = _identity(offset)
        configured = offset % 7 != 0
        archived = offset % 100 != 99
        enabled = offset % 4 != 0 if configured else None
        repaired = archived and offset == 3
        publications = []
        if archived:
            publications.extend(
                _parts(identity, offset, ordinal, spec)
                for ordinal in range(1, spec.retained_publications + 1)
            )
            if repaired:
                publications.append(_parts(identity, offset, 3, spec, repair=True))
        current = publications[-1][0].manifest if publications else None
        status = {
            "repository_type": identity.type,
            "repository_id": identity.id,
            "managed": configured,
            "enabled": enabled,
            "current_commit_sha": current.commit_sha if current else None,
            "current_publication_generation": 3 if current else None,
            "last_run_status": None,
            "requested_revision": "main" if configured else None,
            "retained_generations": [1, 2, 3] if archived else [],
            "retained_revisions": 3 if archived else 0,
            "upstream_state": "unknown",
        }
        yield Statement(
            "INSERT INTO repositories VALUES(?,?,?,?)", (number, *repository_values(identity))
        )
        yield Statement(
            "INSERT INTO upstream_repositories VALUES(?,?,?)", (number, number, ENDPOINT)
        )
        yield Statement(
            "INSERT INTO placements VALUES(1,'default',?,?,?)",
            (number, "archived" if archived else "unpublished", _json(status)),
        )
        labels = ("benchmark", f"cohort-{offset % 20:02d}")
        if configured:
            yield Statement(
                "INSERT INTO configured_intent VALUES(1,?,?,?,?,?)",
                (
                    number,
                    number,
                    configuration_order,
                    int(bool(enabled)),
                    _json(
                        {
                            "type": identity.type,
                            "id": identity.id,
                            "revision": "main",
                            "enabled": enabled,
                            "tags": labels,
                        }
                    ),
                ),
            )
            configuration_order += 1
        known = configured or offset % 13 != 0
        origin = "configured" if configured else "last_observed" if known else "unknown"
        yield Statement(
            "INSERT INTO tag_sets VALUES(1,?,?,?)", (number, origin, now if known else None)
        )
        if known:
            yield Statement("INSERT INTO tag_source_versions VALUES(1,?,?)", (number, "b" * 64))
            for label in labels:
                yield Statement(
                    "INSERT INTO tags VALUES(1,?,?,?,?)", (number, origin, label, label.casefold())
                )
        for ordinal, (parts, observation) in enumerate(publications, 1):
            old_repaired = repaired and ordinal == 3
            key = number * 10 + ordinal
            revision_key = number * 10 + (3 if repaired and ordinal == 4 else ordinal)
            digest.update(parts.digest.encode())
            yield from _publication(
                number,
                key,
                revision_key,
                parts,
                observation,
                retained=not old_repaired,
                current=ordinal == len(publications),
            )
    yield Statement(
        "UPDATE catalog_generations SET state='ready',reconciled_at=?,inventory_at=?,"
        "metadata_at=?,reports_at=? WHERE catalog_generation=1",
        (now, now, now, now),
    )
    yield Statement("UPDATE controller SET projection_generation=1 WHERE singleton=1")


def seed_index(
    index: ReadIndex,
    spec: CorpusSpec,
    *,
    progress: Callable[[int], None] | None = None,
    mark_available: bool = True,
) -> dict[str, Any]:
    """Seed one initially empty index through its existing app-owned writer."""
    with index.snapshot() as reader:
        if (
            reader.query("SELECT projection_generation FROM controller WHERE singleton=1")[0][0]
            != 0
            or reader.query("SELECT count(*) FROM repositories")[0][0]
        ):
            message = "benchmark requires an initially empty projection"
            raise ValueError(message)
    digest = hashlib.sha256()
    units, statements, serialized_bytes = 0, 0, 0
    started = time.monotonic()
    batch = []
    for statement in _rows(spec, format_timestamp(datetime.now(UTC)), digest):
        batch.append(statement)
        serialized_bytes += statement.size_bytes
        if len(batch) >= BATCH_SIZE:
            index.submit(tuple(batch)).result(timeout=30)
            units += 1
            statements += len(batch)
            batch = []
            if progress is not None and units % 100 == 0:
                progress(statements)
    if batch:
        index.submit(tuple(batch)).result(timeout=30)
        units += 1
        statements += len(batch)
    instant = datetime.now(UTC)
    if mark_available:
        record_health(index, "available", observed_at=instant)
        record_collector_progress(
            index, CollectorProgress("idle", last_complete_scan=instant), now=instant
        )
    tables = (
        "repositories",
        "placements",
        "configured_intent",
        "catalog_publications",
        "publication_evidence",
        "manifest_files",
        "variants",
        "dataset_formats",
        "tags",
    )
    with index.snapshot() as reader:
        selected = reader.query("SELECT projection_generation FROM controller WHERE singleton=1")[
            0
        ][0]
    counts = {}
    for table in tables:
        if table == "manifest_files":
            # Each fresh snapshot retains the normal one-second request deadline.
            # Controlled publication keys are positive and no larger than 10*N+4.
            counts[table] = 0
            for lower in range(0, spec.repositories * 10 + 5, BATCH_SIZE):
                with index.snapshot() as reader:
                    counts[table] += reader.query(
                        "SELECT count(*) FROM manifest_files "
                        "WHERE publication_key>=? AND publication_key<?",
                        (lower, lower + BATCH_SIZE),
                    )[0][0]
        else:
            with index.snapshot() as reader:
                counts[table] = reader.query("SELECT count(*) FROM " + table)[0][0]
    for name, sql in {
        "retained_publications": "SELECT count(*) FROM catalog_publications WHERE retained=1",
        "repair_predecessors": "SELECT count(*) FROM catalog_publications WHERE retained=0",
        "eligible_variants": "SELECT count(*) FROM variants WHERE eligible=1",
        "configured_only": "SELECT count(*) FROM placements WHERE archive_state='unpublished'",
        "disabled": "SELECT count(*) FROM configured_intent WHERE enabled=0",
        "unmanaged": (
            "SELECT count(*) FROM placements p WHERE p.catalog_generation=1 AND NOT EXISTS("
            "SELECT 1 FROM configured_intent c WHERE c.catalog_generation=p.catalog_generation "
            "AND c.repository_key=p.repository_key)"
        ),
        "partial_observations": (
            "SELECT count(*) FROM publication_observations WHERE coverage='partial'"
        ),
        "unsupported_observations": (
            "SELECT count(*) FROM publication_observations WHERE coverage='unsupported'"
        ),
    }.items():
        with index.snapshot() as reader:
            counts[name] = reader.query(sql)[0][0]
    with index.snapshot() as reader:
        final_selected = reader.query(
            "SELECT projection_generation FROM controller WHERE singleton=1"
        )[0][0]
    if selected != final_selected:
        message = "benchmark generation changed during bounded diagnostic counts"
        raise ValueError(message)
    anchor, _ = _parts(_identity(1), 1, 3, spec)
    return {
        "spec": {
            "repositories": spec.repositories,
            "files_per_publication": spec.files_per_publication,
            "retained_publications": spec.retained_publications,
        },
        "counts": counts,
        "validated_manifest_sha256_chain": digest.hexdigest(),
        "seed_seconds": time.monotonic() - started,
        "writer_units": units,
        "writer_statements": statements,
        "submitted_sql_bytes": serialized_bytes,
        "anchor": {
            "identity": anchor.manifest.identity.selector,
            "manifest_digest": anchor.digest,
            "manifest_path": anchor.manifest_path,
            "header": json.loads(anchor.header_json),
            "files": [entry.to_payload() for entry in anchor.manifest.files],
        },
        "sqlite_runtime": index.runtime,
        "synthetic_source": (
            "validated deterministic metadata only; payload files are not materialized or verified"
        ),
    }


def create_fixture(
    workspace: Path, spec: CorpusSpec, *, progress: Callable[[int], None] | None = None
) -> BenchmarkFixture:
    """Create a new owned index; never replace or initialize an archive root."""
    workspace = workspace.absolute()
    workspace.mkdir(mode=0o700, parents=False, exist_ok=False)
    fixture = BenchmarkFixture(workspace, spec, {})
    with fixture.open() as index:
        facts = seed_index(index, spec, progress=progress)
    facts["files"] = {
        path.name: path.stat().st_size for path in fixture.directory.iterdir() if path.is_file()
    }
    (workspace / "corpus.json").write_text(json.dumps(facts, indent=2, sort_keys=True) + "\n")
    return BenchmarkFixture(workspace, spec, facts)
