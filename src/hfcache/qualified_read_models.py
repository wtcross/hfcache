"""Closed read schema 3 for selected storage targets and published exports (INV-026)."""

from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, field_validator, model_validator

from hfcache.card_models import RepositoryCardRead
from hfcache.catalog_query_models import (
    CatalogEntry,
    CatalogFacetPayload,
    CatalogPayload,
    CatalogSearchPayload,
    CatalogVariantsPayload,
    Facet,
    ObservationSummary,
)
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity
from hfcache.indexed_wire_models import (
    IndexedArchiveObserved,
    IndexedArchiveUnobserved,
    IndexedEstimatePayload,
    IndexedHealthPayload,
    IndexedLibraryRow,
    IndexedManifestDependenciesPayload,
    IndexedManifestFilesPayload,
    IndexedManifestHeaderPayload,
    IndexedRecoveryReportPayload,
    IndexedRunReportPayload,
    IndexedStorageObservation,
    IndexedVerificationReportPayload,
)
from hfcache.models import (
    ArchiveIdField,
    CommitShaField,
    Generation,
    PublicationIdField,
    RepositoryIdField,
    RepositoryTypeField,
    RunIdField,
    Sha256,
    Timestamp,
    as_tuple,
)
from hfcache.paths import ArchiveLayout
from hfcache.read_models import READ_CAPABILITIES, ReadCapability, ReadModel, ReadObservation
from hfcache.reporting import Envelope  # noqa: TC001 - Pydantic field
from hfcache.target_identity import MAX_STORAGE_TARGETS, TargetId
from hfcache.wire_models import (
    ReferencePayload,
    RepositoryPayload,
    RepositoryStatusPayload,
    RevisionPayload,
    VerificationState,
)


def _invalid() -> ValueError:
    return ValueError("Qualified read identity or coverage is inconsistent")


def _three(value: object) -> Literal[3]:
    if type(value) is not int or value != 3:  # noqa: PLR2004 - negotiated read schema
        raise _invalid()
    return 3


_Schema = Annotated[Literal[3], BeforeValidator(_three)]
_MAX_REPOSITORIES = 100
_MAX_PLACEMENTS = 1024
_MAX_PAGE = 10_000


class QualifiedReadProfile(ReadModel):
    schema_version: _Schema
    profile: Literal["target-qualified"]
    read_schema_version: _Schema
    controller_id: ArchiveIdField
    original_archive_id: ArchiveIdField
    original_target_id: Literal["default"]
    capabilities: Annotated[
        tuple[ReadCapability, ...], BeforeValidator(as_tuple), Field(min_length=7, max_length=7)
    ]

    @field_validator("capabilities")
    @classmethod
    def exact_capabilities(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if value != READ_CAPABILITIES:
            raise _invalid()
        return value


class TargetCatalogObservation(ReadObservation):
    target_id: TargetId  # pyrefly: ignore[bad-override]


class QualifiedTargetObservation(TargetCatalogObservation):
    storage_observation: IndexedStorageObservation


class QualifiedObservation(ReadModel):
    controller_id: ArchiveIdField
    original_archive_id: ArchiveIdField
    catalog_identity: Sha256
    targets: Annotated[
        tuple[QualifiedTargetObservation, ...],
        BeforeValidator(as_tuple),
        Field(min_length=1, max_length=MAX_STORAGE_TARGETS),
    ]

    @model_validator(mode="after")
    def selected_targets(self) -> Self:
        ids = tuple(item.target_id for item in self.targets)
        if (
            ids != tuple(sorted(set(ids)))
            or len({item.archive_id for item in self.targets}) != len(ids)
            or any(
                item.controller_id != self.controller_id
                or (item.target_id == "default") != (item.archive_id == self.original_archive_id)
                or (item.catalog_generation is None and item.observed_at.inventory is not None)
                for item in self.targets
            )
        ):
            raise _invalid()
        return self


class PublishedExport(ReadModel):
    archive_id: ArchiveIdField
    subtree: Literal["published"]


class PublicationLocator(ReadModel):
    target_id: TargetId
    export: PublishedExport
    repository_type: RepositoryTypeField
    repository_id: RepositoryIdField
    commit_sha: CommitShaField
    publication_id: PublicationIdField
    publication_generation: Generation
    manifest_digest: Sha256
    tree: str
    manifest: str

    @model_validator(mode="after")
    def published_paths(self) -> Self:
        layout = ArchiveLayout(Path("/")).repository(
            RepositoryIdentity.of(self.repository_type, self.repository_id)
        )
        sha, publication = CommitSha(self.commit_sha), PublicationId(self.publication_id)
        if self.tree != str(layout.tree_reference(sha, publication)) or self.manifest != str(
            layout.manifest_reference(sha, publication)
        ):
            raise _invalid()
        return self


class QualifiedRead(ReadModel):
    schema_version: _Schema
    request_id: Annotated[str, Field(min_length=1, max_length=256)]
    observation: QualifiedObservation
    envelope: Envelope
    next_cursor: Annotated[str, Field(min_length=1, max_length=256)] | None
    publication: PublicationLocator | None

    @model_validator(mode="after")
    def usable_scope(self) -> Self:
        selected = self.observation.targets
        if not any(item.catalog_generation is not None for item in selected):
            raise _invalid()
        if self.publication is not None and (
            len(selected) != 1
            or selected[0].target_id != self.publication.target_id
            or selected[0].archive_id != self.publication.export.archive_id
        ):
            raise _invalid()
        return self


class QualifiedPlacement(ReadModel):
    locator: PublicationLocator
    membership: Literal["current", "retained", "repair_grace"]
    verification_state: VerificationState
    observed_at: Timestamp | None
    availability: Literal["unknown", "last_observed", "unavailable"]


_Placements = Annotated[
    tuple[QualifiedPlacement, ...], BeforeValidator(as_tuple), Field(max_length=_MAX_PLACEMENTS)
]


class _RepositoryGroup(ReadModel):
    repository_type: RepositoryTypeField
    repository_id: RepositoryIdField
    desired_target_id: TargetId | None


class QualifiedCatalogEntry(CatalogEntry):
    desired_target_id: TargetId | None
    placements: _Placements
    representative_locator: PublicationLocator | None

    @model_validator(mode="after")
    def observed_members(self) -> Self:
        locators = [item.locator for item in self.placements]
        keys = [(item.target_id, item.commit_sha, item.publication_id) for item in locators]
        current = [
            item.locator.target_id for item in self.placements if item.membership == "current"
        ]
        rep, locator = self.representative_variant, self.representative_locator
        if (
            self.configured != (self.desired_target_id is not None)
            or self.archived != bool(self.placements)
            or keys != sorted(set(keys))
            or len(set(current)) != len(current)
            or any(
                (item.repository_type, item.repository_id)
                != (self.repository_type, self.repository_id)
                for item in locators
            )
            or (rep is None) != (locator is None)
            or (
                rep is not None
                and locator is not None
                and (
                    locator not in locators
                    or (rep.commit_sha, rep.publication_id, rep.publication_generation)
                    != (locator.commit_sha, locator.publication_id, locator.publication_generation)
                )
            )
        ):
            raise _invalid()
        return self


class QualifiedCatalogSearchPayload(CatalogSearchPayload):
    entries: Annotated[
        tuple[QualifiedCatalogEntry, ...],
        BeforeValidator(as_tuple),
        Field(max_length=_MAX_REPOSITORIES),
    ]

    @model_validator(mode="after")
    def bounded_placements(self) -> Self:
        if sum(len(item.placements) for item in self.entries) > _MAX_PLACEMENTS:
            raise _invalid()
        return self


class LocatedObservation(ReadModel):
    locator: PublicationLocator
    observation: ObservationSummary

    @model_validator(mode="after")
    def publication_identity(self) -> Self:
        source, item = self.locator, self.observation
        if (source.commit_sha, source.publication_id, source.publication_generation) != (
            item.commit_sha,
            item.publication_id,
            item.publication_generation,
        ):
            raise _invalid()
        return self


class QualifiedCatalogDetailPayload(CatalogPayload):
    entry: QualifiedCatalogEntry
    observations: Annotated[
        tuple[LocatedObservation, ...], BeforeValidator(as_tuple), Field(max_length=64)
    ]

    @model_validator(mode="after")
    def distinct_observations(self) -> Self:
        located = {item.locator for item in self.entry.placements}
        keys = [item.locator for item in self.observations]
        if len(keys) != len(set(keys)) or not located.issuperset(keys):
            raise _invalid()
        return self


class QualifiedLibraryMember(IndexedLibraryRow):
    target_id: TargetId


class QualifiedLibraryRow(_RepositoryGroup):
    placements: _Placements
    members: Annotated[
        tuple[QualifiedLibraryMember, ...],
        BeforeValidator(as_tuple),
        Field(max_length=MAX_STORAGE_TARGETS),
    ]


class QualifiedLibraryPayload(ReadModel):
    search: QualifiedCatalogSearchPayload
    facets: dict[Facet, CatalogFacetPayload]
    rows: Annotated[
        tuple[QualifiedLibraryRow, ...],
        BeforeValidator(as_tuple),
        Field(max_length=_MAX_REPOSITORIES),
    ]

    @model_validator(mode="after")
    def same_page(self) -> Self:
        if len(self.rows) != len(self.search.entries) or any(
            panel.facet != facet
            or panel.catalog_identity != self.search.catalog_identity
            or panel.coverage != self.search.coverage
            for facet, panel in self.facets.items()
        ):
            raise _invalid()
        for group, entry in zip(self.rows, self.search.entries, strict=True):
            if (
                group.repository_type,
                group.repository_id,
                group.desired_target_id,
                group.placements,
            ) != (
                entry.repository_type,
                entry.repository_id,
                entry.desired_target_id,
                entry.placements,
            ):
                raise _invalid()
            ids = [item.target_id for item in group.members]
            if ids != sorted({item.locator.target_id for item in group.placements}):
                raise _invalid()
            for item in group.members:
                own = [p for p in group.placements if p.locator.target_id == item.target_id]
                current = [p for p in own if p.membership == "current"]
                if item.inventory is not None and (
                    item.inventory.enabled != entry.enabled
                    or item.inventory.managed != entry.configured
                    or item.inventory.retained_revisions != len(own)
                    or item.inventory.current_commit_sha
                    != (current[0].locator.commit_sha if current else None)
                    or item.inventory.current_publication_id
                    != (current[0].locator.publication_id if current else None)
                ):
                    raise _invalid()
                if (
                    current
                    and item.status is not None
                    and item.status.verification_state != current[0].verification_state
                ):
                    raise _invalid()
                if item.representative_revision is not None:
                    representative = next(
                        (p for p in own if p.locator == entry.representative_locator), None
                    )
                    if (
                        representative is None
                        or not _same_revision(representative.locator, item.representative_revision)
                        or representative.verification_state
                        != item.representative_revision.verification_state
                    ):
                        raise _invalid()
                if (item.repository_type, item.repository_id) != (
                    group.repository_type,
                    group.repository_id,
                ) or (
                    item.current_revision is not None
                    and (
                        not current
                        or not _same_revision(current[0].locator, item.current_revision)
                        or current[0].verification_state != item.current_revision.verification_state
                    )
                ):
                    raise _invalid()
        return self


def _same_revision(locator: PublicationLocator, revision: RevisionPayload) -> bool:
    return (
        revision.repository_type,
        revision.repository_id,
        revision.commit_sha,
        revision.publication_id,
        revision.publication_generation,
    ) == (
        locator.repository_type,
        locator.repository_id,
        locator.commit_sha,
        locator.publication_id,
        locator.publication_generation,
    )


class QualifiedStatusMember(ReadModel):
    target_id: TargetId
    status: RepositoryStatusPayload


class QualifiedStatusRow(_RepositoryGroup):
    members: Annotated[
        tuple[QualifiedStatusMember, ...],
        BeforeValidator(as_tuple),
        Field(max_length=MAX_STORAGE_TARGETS),
    ]


class QualifiedArchive(ReadModel):
    target_id: TargetId
    archive: IndexedArchiveObserved | IndexedArchiveUnobserved

    @model_validator(mode="after")
    def hidden_archive_root(self) -> Self:
        if self.archive.root is not None:
            raise _invalid()
        return self


class QualifiedStatusPayload(ReadModel):
    archives: Annotated[
        tuple[QualifiedArchive, ...],
        BeforeValidator(as_tuple),
        Field(max_length=MAX_STORAGE_TARGETS),
    ]
    repositories: Annotated[
        tuple[QualifiedStatusRow, ...],
        BeforeValidator(as_tuple),
        Field(max_length=_MAX_REPOSITORIES),
    ]


class QualifiedInventoryMember(ReadModel):
    target_id: TargetId
    inventory: RepositoryPayload


class QualifiedInventoryRow(_RepositoryGroup):
    members: Annotated[
        tuple[QualifiedInventoryMember, ...],
        BeforeValidator(as_tuple),
        Field(max_length=MAX_STORAGE_TARGETS),
    ]


class QualifiedRepositoriesPayload(ReadModel):
    repositories: Annotated[
        tuple[QualifiedInventoryRow, ...],
        BeforeValidator(as_tuple),
        Field(max_length=_MAX_REPOSITORIES),
    ]


class QualifiedRevision(ReadModel):
    locator: PublicationLocator
    revision: RevisionPayload
    membership: Literal["current", "retained"]

    @model_validator(mode="after")
    def exact_revision(self) -> Self:
        if not _same_revision(self.locator, self.revision):
            raise _invalid()
        return self


class QualifiedRevisionsPayload(ReadModel):
    revisions: Annotated[
        tuple[QualifiedRevision, ...], BeforeValidator(as_tuple), Field(max_length=_MAX_PAGE)
    ]


class QualifiedRun(ReadModel):
    target_id: TargetId
    run_id: RunIdField
    source_name: Annotated[str, Field(pattern=r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{32}\.json$")]

    @model_validator(mode="after")
    def report_identity(self) -> Self:
        if not self.source_name.endswith(f"-{self.run_id}.json"):
            raise _invalid()
        return self


class QualifiedRunsPayload(ReadModel):
    runs: Annotated[
        tuple[QualifiedRun, ...], BeforeValidator(as_tuple), Field(max_length=_MAX_PAGE)
    ]


def _catalog_binding(
    targets: dict[str, QualifiedTargetObservation], entry: QualifiedCatalogEntry
) -> None:
    for placement in entry.placements:
        _located(targets, placement.locator)
        observation = targets[placement.locator.target_id]
        if placement.observed_at != observation.last_complete_reconciliation:
            raise _invalid()


def _located(targets: dict[str, QualifiedTargetObservation], locator: PublicationLocator) -> None:
    target = targets.get(locator.target_id)
    if (
        target is None
        or target.catalog_generation is None
        or target.archive_id != locator.export.archive_id
    ):
        raise _invalid()


def _groups(
    targets: dict[str, QualifiedTargetObservation],
    groups: tuple[QualifiedStatusRow, ...] | tuple[QualifiedInventoryRow, ...],
) -> None:
    identities = [(group.repository_type, group.repository_id) for group in groups]
    if identities != sorted(set(identities)):
        raise _invalid()
    for group in groups:
        members = [item.target_id for item in group.members]
        if members != sorted(set(members)) or (
            isinstance(group, QualifiedInventoryRow) and not members
        ):
            raise _invalid()
        for item in group.members:
            record = item.status if isinstance(item, QualifiedStatusMember) else item.inventory
            target = targets.get(item.target_id)
            if (
                target is None
                or target.catalog_generation is None
                or record.managed != (group.desired_target_id is not None)
                or record.managed != (record.enabled is not None)
                or (record.repository_type, record.repository_id)
                != (group.repository_type, group.repository_id)
                or record.retained_revisions < 1
            ):
                raise _invalid()


def _exact_artifact(frame: QualifiedRead, payload: object) -> None:
    locator = frame.publication
    if locator is None:
        raise _invalid()
    if isinstance(payload, ReferencePayload):
        subject = payload.reference
        if subject.tree != locator.tree or subject.manifest != locator.manifest:
            raise _invalid()
    elif isinstance(payload, RepositoryCardRead):
        subject = payload
        if (
            subject.manifest_path != "published/" + locator.manifest
            or subject.archive_id != locator.export.archive_id
            or subject.manifest_digest != locator.manifest_digest
        ):
            raise _invalid()
    elif isinstance(
        payload,
        (
            IndexedManifestHeaderPayload,
            IndexedManifestFilesPayload,
            IndexedManifestDependenciesPayload,
        ),
    ):
        subject = payload.manifest
        if (
            subject.tree != "published/" + locator.tree
            or payload.source_digest != locator.manifest_digest
        ):
            raise _invalid()
    else:
        raise _invalid()
    if (
        subject.repository_type,
        subject.repository_id,
        subject.commit_sha,
        subject.publication_id,
        subject.publication_generation,
    ) != (
        locator.repository_type,
        locator.repository_id,
        locator.commit_sha,
        locator.publication_id,
        locator.publication_generation,
    ):
        raise _invalid()


def _catalog_page_binding(
    frame: QualifiedRead, catalog: CatalogPayload, targets: dict[str, QualifiedTargetObservation]
) -> None:
    if catalog.catalog_identity != frame.observation.catalog_identity:
        raise _invalid()
    if isinstance(catalog, QualifiedCatalogSearchPayload):
        for entry in catalog.entries:
            _catalog_binding(targets, entry)
    elif isinstance(catalog, QualifiedCatalogDetailPayload):
        _catalog_binding(targets, catalog.entry)
        if frame.publication is not None and (
            frame.publication not in {p.locator for p in catalog.entry.placements}
            or any(item.locator != frame.publication for item in catalog.observations)
        ):
            raise _invalid()
        return
    elif isinstance(catalog, CatalogVariantsPayload):
        if len(targets) != 1 or (
            frame.publication is not None
            and any(
                (item.commit_sha, item.publication_id, item.publication_generation)
                != (
                    frame.publication.commit_sha,
                    frame.publication.publication_id,
                    frame.publication.publication_generation,
                )
                for item in catalog.entries
            )
        ):
            raise _invalid()
        return
    elif not isinstance(catalog, CatalogFacetPayload):
        raise _invalid()
    if frame.publication is not None:
        raise _invalid()


def _inventory_page_binding(
    payload: QualifiedStatusPayload
    | QualifiedRepositoriesPayload
    | QualifiedRevisionsPayload
    | QualifiedRunsPayload,
    targets: dict[str, QualifiedTargetObservation],
) -> None:
    if isinstance(payload, QualifiedStatusPayload):
        _groups(targets, payload.repositories)
        if [row.target_id for row in payload.archives] != list(targets) or any(
            row.archive.archive_id != targets[row.target_id].archive_id
            or row.archive.storage_observation != targets[row.target_id].storage_observation
            for row in payload.archives
        ):
            raise _invalid()
    elif isinstance(payload, QualifiedRepositoriesPayload):
        _groups(targets, payload.repositories)
    elif isinstance(payload, QualifiedRevisionsPayload):
        keys = []
        current = set()
        for revision in payload.revisions:
            source = revision.locator
            _located(targets, source)
            group = (source.repository_type, source.repository_id, source.target_id)
            keys.append((*group, source.publication_generation, source.commit_sha))
            if revision.membership == "current":
                if group in current:
                    raise _invalid()
                current.add(group)
        if keys != sorted(set(keys)):
            raise _invalid()
    elif isinstance(payload, QualifiedRunsPayload):
        keys = [(item.source_name, item.target_id) for item in payload.runs]
        ordered = sorted(
            sorted(set(keys), key=lambda pair: pair[1]), key=lambda pair: pair[0], reverse=True
        )
        if keys != ordered or any(
            item.target_id not in targets or targets[item.target_id].catalog_generation is None
            for item in payload.runs
        ):
            raise _invalid()


def validate_qualified_binding(frame: QualifiedRead, payload: object) -> None:
    """Bind the independently validated route payload to its enclosing selected snapshot."""
    targets = {item.target_id: item for item in frame.observation.targets}
    catalog = payload.search if isinstance(payload, QualifiedLibraryPayload) else payload
    if isinstance(catalog, CatalogPayload):
        _catalog_page_binding(frame, catalog, targets)
        return
    if isinstance(
        payload,
        (
            QualifiedStatusPayload,
            QualifiedRepositoriesPayload,
            QualifiedRevisionsPayload,
            QualifiedRunsPayload,
        ),
    ):
        _inventory_page_binding(payload, targets)
    elif isinstance(
        payload,
        (IndexedRunReportPayload, IndexedRecoveryReportPayload, IndexedVerificationReportPayload),
    ):
        if (
            len(targets) != 1
            or payload.report.archive_id != frame.observation.targets[0].archive_id
            or payload.report.run_id != frame.envelope.run_id
        ):
            raise _invalid()
    elif isinstance(payload, IndexedHealthPayload):
        target = frame.observation.targets[0]
        if (
            len(targets) != 1
            or payload.archive.archive_id != target.archive_id
            or payload.archive.root is not None
            or payload.archive.storage_observation != target.storage_observation
        ):
            raise _invalid()
    elif isinstance(payload, IndexedEstimatePayload):
        if len(targets) != 1:
            raise _invalid()
    else:
        _exact_artifact(frame, payload)
        return
    if frame.publication is not None:
        raise _invalid()
