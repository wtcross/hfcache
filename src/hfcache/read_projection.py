"""Normalize validated metadata and read derived placement identities (INV-024).

The pure splitters accept bounded source bytes, not an archive or a Hub client.
Source digests are private evidence; transport projection and redaction remain
separate. JSON evidence is never queried as an SQLite floating-point number.
"""

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Self

from hfcache.catalog_cards import validate_card_presentation
from hfcache.catalog_extractors import ExtractionBudget
from hfcache.catalog_models import (
    EXTRACTOR_VERSION,
    MAXIMUM_CARD_SOURCE_BYTES,
    PublicationObservation,
    RepositoryCard,
)
from hfcache.catalog_parsing import ExtractionError
from hfcache.catalog_storage import _constant, _json_structure, _pairs, parse_record
from hfcache.errors import IntegrityError
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity, RunId
from hfcache.manifests import RevisionManifest
from hfcache.models import SCHEMA_VERSION, Reference, VersionedModel
from hfcache.paths import ArchiveLayout
from hfcache.read_database import ReadIndexError
from hfcache.reporting import RecoveryReport, RunReport, VerificationReport
from hfcache.services.catalog_queries import _eligible

if TYPE_CHECKING:
    from collections.abc import Iterator

    from hfcache.read_database import ReadSnapshot, SQLValue

MAXIMUM_EVIDENCE_BYTES = 64 * 1024 * 1024
MAXIMUM_PLACEMENT_PAGE = 100
# This layout is used only for lexical locator derivation; no path is opened.
_LAYOUT = ArchiveLayout(root=Path("/projection"))
ReportKind = Literal["run", "recovery", "verification"]
Report = RunReport | RecoveryReport | VerificationReport
_REPORT_MODELS = {"run": RunReport, "recovery": RecoveryReport, "verification": VerificationReport}
_REPORT_COLLECTIONS = {
    "run": "repositories",
    "recovery": "remediations",
    "verification": "findings",
}


def _bounded(raw: bytes) -> None:
    if type(raw) is not bytes or not 1 <= len(raw) <= MAXIMUM_EVIDENCE_BYTES:
        message = "read-index evidence is missing or exceeds its byte bound"
        raise ReadIndexError.single(message, code="HFAPI005")


def _binding_error() -> IntegrityError:
    return IntegrityError.single("read-index evidence identity disagrees", code="HFVER008")


def _finite_number(raw: str) -> float:
    number = float(raw)
    if not math.isfinite(number):
        message = "read-index source contains a nonfinite number"
        raise ValueError(message)
    return number


def _check_utf8(payload: object) -> None:
    # Structure is already bounded. Reject escaped surrogates in keys/strings
    # before a later evidence serializer can fail or change the content.
    pending = [payload]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            value.encode("utf-8")
        elif isinstance(value, dict):
            pending.extend(value)
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)


def _load_source[ModelT: VersionedModel](model: type[ModelT], raw: bytes) -> ModelT:
    _bounded(raw)
    _json_structure(raw)
    try:
        payload = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_constant=_constant,
            parse_float=_finite_number,
        )
        _check_utf8(payload)
        if (
            not isinstance(payload, dict)
            or type(payload.get("schema_version")) is not int
            or payload["schema_version"] != SCHEMA_VERSION
        ):
            raise _binding_error()
        return model.model_validate(payload)
    except ValueError, RecursionError:
        raise _binding_error() from None


def decimal_bytes(value: int) -> str:
    """Store exact unbounded byte counts independently of SQLite INTEGER limits."""
    if type(value) is not int or value < 0:
        raise _binding_error()
    return str(value)


def repository_values(identity: RepositoryIdentity) -> tuple[str, str, str]:
    """Retain type/ID identity and the legacy Python casefold search key."""
    return identity.type, identity.id, identity.id.casefold()


@dataclass(frozen=True, slots=True)
class ManifestParts:
    manifest: RevisionManifest
    manifest_path: str
    digest: str

    @classmethod
    def parse(cls, raw: bytes, manifest_path: str) -> Self:
        manifest = _load_source(RevisionManifest, raw)
        identity = RepositoryIdentity.of(manifest.repository_type, manifest.repository_id)
        repository = _LAYOUT.repository(identity)
        sha, publication = CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
        if manifest_path != str(
            _LAYOUT.archive_relative(repository.manifest(sha, publication))
        ) or (manifest.tree != str(repository.manifest_tree_field(sha, publication))):
            raise _binding_error()
        return cls(manifest, manifest_path, hashlib.sha256(raw).hexdigest())

    @property
    def header_json(self) -> str:
        return self.manifest.model_dump_json(exclude={"files", "dependencies"})

    def file_values(self) -> Iterator[tuple[str, str, str, str]]:
        for item in self.manifest.files:
            yield item.path, decimal_bytes(item.size), item.sha256, item.model_dump_json()

    def dependency_values(self) -> Iterator[tuple[int, str]]:
        for ordinal, item in enumerate(self.manifest.dependencies):
            yield ordinal, item.model_dump_json()

    def reference_values(
        self, retained_raw: bytes, current_raw: bytes | None = None
    ) -> tuple[str, str | None]:
        """Bind both references, retaining each file's observed timestamp."""
        retained = _load_source(Reference, retained_raw)
        manifest = self.manifest
        if (
            retained.identity != manifest.identity
            or retained.commit_sha != manifest.commit_sha
            or retained.publication_id != manifest.publication_id
            or retained.publication_generation != manifest.publication_generation
            or retained.tree != manifest.tree.removeprefix("published/")
            or retained.manifest != self.manifest_path.removeprefix("published/")
        ):
            raise _binding_error()
        if current_raw is None:
            return retained.model_dump_json(), None
        current = _load_source(Reference, current_raw)
        if current.model_dump(exclude={"updated_at"}) != retained.model_dump(
            exclude={"updated_at"}
        ):
            raise _binding_error()
        return retained.model_dump_json(), current.model_dump_json()

    def check_binding(
        self, record: PublicationObservation | RepositoryCard, archive_id: str
    ) -> None:
        manifest = self.manifest
        if (
            record.archive_id != archive_id
            or record.repository_type != manifest.repository_type
            or record.repository_id != manifest.repository_id
            or record.commit_sha != manifest.commit_sha
            or record.publication_id != manifest.publication_id
            or record.publication_generation != manifest.publication_generation
            or record.manifest_path != self.manifest_path
            or record.manifest_digest != self.digest
        ):
            raise _binding_error()


@dataclass(frozen=True, slots=True)
class ObservationParts:
    observation: PublicationObservation
    digest: str

    @classmethod
    def parse(cls, raw: bytes, manifest: ManifestParts, archive_id: str) -> Self:
        _bounded(raw)
        observation = parse_record(PublicationObservation, raw)
        manifest.check_binding(observation, archive_id)
        files = {entry.path: entry for entry in manifest.manifest.files}
        if any(
            source.path not in files or source.sha256 != files[source.path].sha256
            for source in observation.sources
        ) or any(
            any(path not in files for path in variant.source_paths)
            or any(
                member.path not in files or member.size_bytes != files[member.path].size
                for member in variant.members
            )
            for variant in observation.variants
        ):
            raise _binding_error()
        return cls(observation, hashlib.sha256(raw).hexdigest())

    @property
    def coverage(self) -> Literal["usable", "partial", "unsupported", "failed"]:
        if self.observation.extractor_version != EXTRACTOR_VERSION:
            return "unsupported"
        status = self.observation.status
        return "usable" if status == "complete" else status

    @property
    def header_json(self) -> str:
        return self.observation.model_dump_json(exclude={"variants"})

    def variant_values(self) -> Iterator[tuple[SQLValue, ...]]:
        supported = self.coverage in {"usable", "partial"}
        for variant in self.observation.variants:
            yield (
                variant.variant_id,
                int(supported and _eligible(variant)),
                variant.format,
                variant.quantization,
                variant.quantization_method,
                variant.bits,
                variant.total_bytes,
                variant.model_dump_json(),
            )


@dataclass(frozen=True, slots=True)
class CardParts:
    card: RepositoryCard
    digest: str

    @classmethod
    def parse(cls, raw: bytes, manifest: ManifestParts, archive_id: str) -> Self:
        _bounded(raw)
        card = parse_record(RepositoryCard, raw)
        manifest.check_binding(card, archive_id)
        readme = next(
            (entry for entry in manifest.manifest.files if entry.path == "README.md"), None
        )
        if (readme is None) != (card.source_path is None) or (
            readme is not None and readme.sha256 != card.expected_source_sha256
        ):
            raise _binding_error()
        if card.state == "present":
            if readme is None or readme.size > MAXIMUM_CARD_SOURCE_BYTES or card.markdown is None:
                raise _binding_error()
            try:
                validate_card_presentation(card.markdown, ExtractionBudget())
            except ExtractionError as error:
                if error.reason == "work_limit":
                    message = "indexed card presentation exceeds its work bound"
                    raise ReadIndexError.single(message, code="HFAPI005") from None
                raise _binding_error() from None
        return cls(card, hashlib.sha256(raw).hexdigest())


@dataclass(frozen=True, slots=True)
class ReportParts:
    report: Report
    kind: ReportKind
    source_name: str
    digest: str

    @classmethod
    def parse(cls, raw: bytes, kind: ReportKind, source_name: str, archive_id: str) -> Self:
        model = _REPORT_MODELS.get(kind)
        if model is None:
            raise _binding_error()
        report = _load_source(model, raw)
        expected = (
            "verification"
            if report.command.startswith("verify")
            else ("recovery" if report.command.startswith("recover") else "run")
        )
        if (
            kind != expected
            or report.archive_id != archive_id
            or source_name != _LAYOUT.run_report(report.started_at, RunId(report.run_id)).name
        ):
            raise _binding_error()
        return cls(report, kind, source_name, hashlib.sha256(raw).hexdigest())

    @property
    def header_json(self) -> str:
        return self.report.model_dump_json(exclude={_REPORT_COLLECTIONS[self.kind]})

    def entry_values(self) -> Iterator[tuple[int, str]]:
        if isinstance(self.report, RunReport):
            items = self.report.repositories
        elif isinstance(self.report, RecoveryReport):
            items = self.report.remediations
        else:
            items = self.report.findings
        for ordinal, item in enumerate(items):
            yield ordinal, item.model_dump_json()


@dataclass(frozen=True, slots=True)
class ProjectedPlacement:
    identity: RepositoryIdentity
    configured: bool
    enabled: bool | None
    archived: bool | None
    tag_origin: Literal["configured", "last_observed", "unknown"]
    tags: tuple[str, ...]


def selected_generation(snapshot: ReadSnapshot) -> int:
    """Resolve the current catalog and its adopted scope in one SQL snapshot."""
    rows = snapshot.query(
        """SELECT c.projection_generation,g.state,t.target_id,t.enabled,
                  t.archive_id=c.archive_id
           FROM controller c LEFT JOIN catalog_generations g
             ON g.catalog_generation=c.projection_generation
           LEFT JOIN targets t ON t.target_id=g.target_id WHERE c.singleton=1"""
    )
    if len(rows) == 1:
        generation, state, target, enabled, bound = rows[0]
        if generation == 0:
            message = "local read index is initializing"
            raise ReadIndexError.single(message, code="HFAPI009")
        if (
            type(generation) is int
            and generation > 0
            and state == "ready"
            and target == "default"
            and enabled == 1
            and bound == 1
        ):
            return generation
    message = "selected read-index catalog is unavailable or inconsistent"
    raise ReadIndexError.single(message, code="HFAPI023")


def placement_page(snapshot: ReadSnapshot, limit: int) -> tuple[ProjectedPlacement, ...]:
    """Render one bounded local placement page from the selected generation."""
    if type(limit) is not int or not 1 <= limit <= MAXIMUM_PLACEMENT_PAGE:
        message = "placement page size exceeds its bound"
        raise ReadIndexError.single(message, code="HFAPI005")
    generation = selected_generation(snapshot)
    rows = snapshot.query(
        """WITH page AS (
            SELECT p.catalog_generation,p.repository_key,r.repository_type,r.repository_id,
                   p.archive_state,i.enabled,s.origin
            FROM placements p JOIN repositories r USING(repository_key)
            LEFT JOIN configured_intent i USING(catalog_generation,repository_key)
            LEFT JOIN tag_sets s USING(catalog_generation,repository_key)
            WHERE p.catalog_generation=? AND p.target_id='default'
            ORDER BY r.repository_type,r.repository_id LIMIT ?
        ), labels AS (
            SELECT t.repository_key,json_group_array(t.tag ORDER BY t.tag) AS tags
            FROM tags t JOIN page USING(catalog_generation,repository_key)
            GROUP BY t.repository_key
        )
        SELECT p.repository_type,p.repository_id,p.archive_state,p.enabled,p.origin,l.tags
        FROM page p LEFT JOIN labels l USING(repository_key)
        ORDER BY p.repository_type,p.repository_id""",
        (generation, limit),
    )
    return tuple(_placement(row) for row in rows)


def _placement(row: tuple[SQLValue, ...]) -> ProjectedPlacement:
    kind, identifier, archived, enabled, origin, labels = row
    if origin not in {"configured", "last_observed", "unknown"} or (
        (origin == "configured") != (enabled is not None)
    ):
        message = "indexed tag provenance is unavailable or inconsistent"
        raise ReadIndexError.single(message, code="HFAPI023")
    tags = () if labels is None else tuple(json.loads(str(labels)))
    return ProjectedPlacement(
        RepositoryIdentity.of(kind, identifier),
        enabled is not None,
        None if enabled is None else enabled == 1,
        None if archived == "unknown" else archived == "archived",
        origin,
        tags,
    )
