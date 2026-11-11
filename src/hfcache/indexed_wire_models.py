"""Exact schema-2 payload projections for independently decoded indexed reads."""

from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from hfcache.catalog_query_models import (  # noqa: TC001 - Pydantic resolves fields at runtime
    CatalogFacetPayload,
    CatalogSearchPayload,
    Facet,
)
from hfcache.client_models import exact_version
from hfcache.manifests import (  # noqa: TC001 - Pydantic resolves fields at runtime
    DependencyObservation,
    FileEntry,
    RepairProvenance,
    VerificationSummary,
)
from hfcache.models import (
    ArchiveIdField,
    ByteCount,
    CommitShaField,
    DurableModel,
    Generation,
    PublicationIdField,
    RepositoryIdField,
    RepositoryTypeField,
    Sha256,
    Timestamp,
    VersionedModel,
    as_tuple,
)
from hfcache.paths import find_path_collisions
from hfcache.reporting import (
    Finding,
    FullVerificationSummary,
    Remediation,
    RepositoryRunResult,
    RunEnvelope,
    RunTotals,
    VerificationScope,
)
from hfcache.wire_models import (
    AreaFindingPayload,
    Count,
    EstimatePayload,
    RepositoryPayload,
    RepositoryStatusPayload,
    RevisionPayload,
    Strings,
    VerificationState,
)

_MAX_PAGE = 10000
_CAPABILITIES = ("inventory", "metadata", "reports", "verification", "policy", "health")


def _invalid() -> ValueError:
    return ValueError("Indexed projection identity or coverage is inconsistent")


def _true(value: object) -> Literal[True]:
    if value is not True:
        raise _invalid()
    return True


type _Projection = Annotated[Literal[True], BeforeValidator(_true)]
type _SchemaOne = Annotated[Literal[1], BeforeValidator(exact_version)]


class IndexedLibraryStatus(DurableModel):
    """Only bounded status facts used by Library rows, without retained collections."""

    last_run_status: str | None
    verification_state: VerificationState


class IndexedLibraryRow(DurableModel):
    repository_type: RepositoryTypeField
    repository_id: RepositoryIdField
    inventory: RepositoryPayload | None
    status: IndexedLibraryStatus | None
    current_revision: RevisionPayload | None
    representative_revision: RevisionPayload | None

    @model_validator(mode="after")
    def coherent_identity(self) -> Self:
        identity = self.repository_type, self.repository_id
        for value in (self.inventory, self.current_revision, self.representative_revision):
            if value is not None and (value.repository_type, value.repository_id) != identity:
                raise _invalid()
        if self.inventory is not None and (
            (self.inventory.current_commit_sha is None)
            != (self.inventory.current_publication_id is None)
            or self.inventory.managed != (self.inventory.enabled is not None)
        ):
            raise _invalid()
        if (
            self.inventory is not None
            and self.inventory.current_commit_sha is not None
            and not self.inventory.retained_revisions
        ):
            raise _invalid()
        if (
            self.current_revision is not None
            and self.status is not None
            and (self.current_revision.verification_state != self.status.verification_state)
        ):
            raise _invalid()
        if (
            self.current_revision is not None
            and self.representative_revision is not None
            and (
                (self.current_revision.commit_sha, self.current_revision.publication_id)
                == (
                    self.representative_revision.commit_sha,
                    self.representative_revision.publication_id,
                )
                and self.current_revision != self.representative_revision
            )
        ):
            raise _invalid()
        if self.current_revision is not None and (
            self.inventory is None
            or (self.current_revision.commit_sha, self.current_revision.publication_id)
            != (self.inventory.current_commit_sha, self.inventory.current_publication_id)
        ):
            raise _invalid()
        return self


class IndexedLibraryPayload(DurableModel):
    search: CatalogSearchPayload
    facets: dict[Facet, CatalogFacetPayload]
    rows: Annotated[
        tuple[IndexedLibraryRow, ...], BeforeValidator(as_tuple), Field(max_length=_MAX_PAGE)
    ]

    @model_validator(mode="after")
    def coherent_panels(self) -> Self:
        keys = tuple((row.repository_type, row.repository_id) for row in self.rows)
        if keys != tuple(
            (entry.repository_type, entry.repository_id) for entry in self.search.entries
        ):
            raise _invalid()
        for row, entry in zip(self.rows, self.search.entries, strict=True):
            if row.inventory is not None and (
                row.inventory.managed != entry.configured
                or row.inventory.enabled != entry.enabled
                or (row.inventory.retained_revisions > 0) != entry.archived
            ):
                raise _invalid()
            if row.representative_revision is not None and (
                entry.representative_variant is None
                or (
                    row.representative_revision.commit_sha,
                    row.representative_revision.publication_id,
                    row.representative_revision.publication_generation,
                )
                != (
                    entry.representative_variant.commit_sha,
                    entry.representative_variant.publication_id,
                    entry.representative_variant.publication_generation,
                )
            ):
                raise _invalid()
        if any(
            panel.facet != facet
            or panel.catalog_identity != self.search.catalog_identity
            or panel.coverage != self.search.coverage
            for facet, panel in self.facets.items()
        ):
            raise _invalid()
        return self


class IndexedManifestHeader(VersionedModel):
    schema_version: _SchemaOne
    application_version: str
    commit_sha: CommitShaField
    download_completed_at: Timestamp
    download_started_at: Timestamp
    file_count: Count
    first_observed_at: Timestamp
    hub_endpoint: str
    huggingface_hub_version: str
    publication_generation: Generation
    publication_id: PublicationIdField
    publication_mode: Literal["hardlink", "copy"]
    published_at: Timestamp
    python_version: str
    repair: RepairProvenance | None
    repository_id: RepositoryIdField
    repository_type: RepositoryTypeField
    requested_revision: str
    total_bytes: ByteCount
    tree: str
    verification: VerificationSummary
    verified_at: Timestamp

    @model_validator(mode="after")
    def coherent_header(self) -> Self:
        plural = "models" if self.repository_type == "model" else "datasets"
        expected = (
            f"published/repos/{plural}/{self.repository_id}/revisions/"
            f"{self.commit_sha}/{self.publication_id}"
        )
        if (
            self.tree != expected
            or not (
                self.first_observed_at
                <= self.download_started_at
                <= self.download_completed_at
                <= self.verified_at
                <= self.published_at
            )
            or self.verification.verified_at != self.verified_at
        ):
            raise _invalid()
        return self


class IndexedManifestHeaderPayload(DurableModel):
    projection: Literal["header"]
    manifest: IndexedManifestHeader
    source_digest: Sha256
    tree_base: Literal["archive-root/"]


class IndexedManifestFilesPayload(DurableModel):
    projection: _Projection
    manifest: IndexedManifestHeader
    source_digest: Sha256
    tree_base: Literal["archive-root/"]
    collection: Literal["files"]
    entries: Annotated[
        tuple[FileEntry, ...], BeforeValidator(as_tuple), Field(max_length=_MAX_PAGE)
    ]
    total_entries: Count

    @model_validator(mode="after")
    def coherent_files(self) -> Self:
        paths = tuple(entry.path for entry in self.entries)
        if (
            paths != tuple(sorted(set(paths)))
            or bool(find_path_collisions(paths))
            or len(paths) > self.total_entries
            or self.total_entries != self.manifest.file_count
            or sum(entry.size for entry in self.entries) > self.manifest.total_bytes
        ):
            raise _invalid()
        return self


class IndexedManifestDependenciesPayload(DurableModel):
    projection: _Projection
    manifest: IndexedManifestHeader
    source_digest: Sha256
    tree_base: Literal["archive-root/"]
    collection: Literal["dependencies"]
    entries: Annotated[
        tuple[DependencyObservation, ...], BeforeValidator(as_tuple), Field(max_length=_MAX_PAGE)
    ]
    total_entries: Count

    @model_validator(mode="after")
    def coherent_dependencies(self) -> Self:
        keys = tuple(
            (entry.source_file, entry.source_field, entry.detected_id) for entry in self.entries
        )
        if keys != tuple(sorted(keys)) or len(keys) > self.total_entries:
            raise _invalid()
        return self


class _IndexedReportHeader(RunEnvelope):
    schema_version: _SchemaOne


class IndexedRunReportHeader(_IndexedReportHeader):
    totals: RunTotals


class IndexedRecoveryReportHeader(_IndexedReportHeader):
    pass


class IndexedVerificationReportHeader(_IndexedReportHeader):
    mode: Literal["new", "full", "revision"]
    scope: VerificationScope
    throughput_bytes_per_second: Annotated[float, Field(ge=0)]
    verification_outcome: Literal["clean", "failed"]


def _report_source(header: RunEnvelope, source_name: str, size: int, total: int, kind: str) -> None:
    expected = header.started_at.strftime("%Y%m%dT%H%M%SZ") + f"-{header.run_id}.json"
    actual = (
        "verification"
        if header.command.startswith("verify")
        else ("recovery" if header.command.startswith("recover") else "run")
    )
    if source_name != expected or actual != kind or size > total:
        raise _invalid()


class _ReportSource(DurableModel):
    projection: _Projection
    source_name: Annotated[str, Field(pattern=r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{32}\.json$")]
    source_digest: Sha256
    total_entries: Count


class IndexedRunReportPayload(_ReportSource):
    report_type: Literal["run"]
    report: IndexedRunReportHeader
    collection: Literal["repositories"]
    entries: Annotated[
        tuple[RepositoryRunResult, ...], BeforeValidator(as_tuple), Field(max_length=_MAX_PAGE)
    ]

    @model_validator(mode="after")
    def coherent_run(self) -> Self:
        _report_source(self.report, self.source_name, len(self.entries), self.total_entries, "run")
        keys = tuple((entry.repository_type, entry.repository_id) for entry in self.entries)
        if keys != tuple(sorted(set(keys))):
            raise _invalid()
        return self


class IndexedRecoveryReportPayload(_ReportSource):
    report_type: Literal["recovery"]
    report: IndexedRecoveryReportHeader
    collection: Literal["remediations"]
    entries: Annotated[
        tuple[Remediation, ...], BeforeValidator(as_tuple), Field(max_length=_MAX_PAGE)
    ]

    @model_validator(mode="after")
    def coherent_recovery(self) -> Self:
        _report_source(
            self.report, self.source_name, len(self.entries), self.total_entries, "recovery"
        )
        keys = tuple(entry.transaction_id for entry in self.entries)
        if keys != tuple(sorted(set(keys))):
            raise _invalid()
        return self


class IndexedVerificationReportPayload(_ReportSource):
    report_type: Literal["verification"]
    report: IndexedVerificationReportHeader
    collection: Literal["findings"]
    entries: Annotated[tuple[Finding, ...], BeforeValidator(as_tuple), Field(max_length=_MAX_PAGE)]

    @model_validator(mode="after")
    def coherent_verification(self) -> Self:
        _report_source(
            self.report, self.source_name, len(self.entries), self.total_entries, "verification"
        )
        keys = tuple(entry.sort_key for entry in self.entries)
        if keys != tuple(sorted(keys)) or (self.report.verification_outcome == "failed") != bool(
            self.total_entries
        ):
            raise _invalid()
        return self


type IndexedReportPayload = (
    IndexedRunReportPayload | IndexedRecoveryReportPayload | IndexedVerificationReportPayload
)


class IndexedStorageObservation(DurableModel):
    state: Literal["available", "stale", "unavailable"]
    reason: (
        Literal[
            "source_incomplete",
            "source_unavailable",
            "collection_timeout",
            "not_observed",
            "withheld",
        ]
        | None
    )
    observed_at: Timestamp | None
    attempt_at: Timestamp | None
    catalog_generation: Annotated[int, Field(ge=1)] | None

    @model_validator(mode="after")
    def coherent_storage(self) -> Self:
        if (self.observed_at is None) != (self.catalog_generation is None):
            raise _invalid()
        if self.state == "available" and (
            self.observed_at is None or self.attempt_at is None or self.reason is not None
        ):
            raise _invalid()
        if self.state == "stale" and self.observed_at is None:
            raise _invalid()
        return self


class IndexedVerificationUnavailable(DurableModel):
    state: Literal["unavailable"]
    degraded: None
    last_full_verification: None


class IndexedVerificationObserved(DurableModel):
    state: Literal["available", "stale"]
    source_digest: Sha256
    generated_at: Timestamp
    degraded: bool
    last_full_verification: FullVerificationSummary | None
    outstanding_failures: Count


class _IndexedArchive(DurableModel):
    archive_id: ArchiveIdField
    root: str | None
    storage_observation: IndexedStorageObservation
    verification: IndexedVerificationUnavailable | IndexedVerificationObserved


class IndexedArchiveUnobserved(_IndexedArchive):
    reachable: None

    @model_validator(mode="after")
    def coherent_unobserved(self) -> Self:
        if self.storage_observation.state != "unavailable":
            raise _invalid()
        return self


class IndexedArchiveObserved(_IndexedArchive):
    reachable: _Projection | None
    available_bytes: ByteCount
    available_gib: float
    headroom_bytes: int
    reserve_bytes: ByteCount
    total_bytes: ByteCount
    deferred_cleanup: Count
    findings: Annotated[tuple[AreaFindingPayload, ...], BeforeValidator(as_tuple)]
    unfinished_transactions: Count
    unknown_entries: Strings
    quarantined_bytes: ByteCount

    @model_validator(mode="after")
    def coherent_reachability(self) -> Self:
        if (self.reachable is True) != (self.storage_observation.state == "available"):
            raise _invalid()
        return self


class IndexedCollector(DurableModel):
    state: Literal["initializing", "available", "unavailable", "incomplete"]
    reason: (
        Literal[
            "initializing",
            "import_failed",
            "source_incomplete",
            "source_unavailable",
            "collection_timeout",
        ]
        | None
    )
    phase: Literal["idle", "collecting", "staging", "health", "estimate", "backoff", "blocked"]
    health_generation: Count
    heartbeat_generation: Count
    heartbeat_at: Timestamp | None
    pending_domains: Annotated[
        tuple[Literal["inventory", "metadata", "reports", "verification", "policy", "health"], ...],
        BeforeValidator(as_tuple),
        Field(max_length=len(_CAPABILITIES)),
    ]
    pending_repository_count: Annotated[int, Field(ge=0, le=32)] | None
    failed_attempts: Annotated[int, Field(ge=0, le=64)]
    writer_queue_depth: Annotated[int, Field(ge=0, le=128)]
    last_attempt_at: Timestamp | None
    last_complete_scan: Timestamp | None

    @model_validator(mode="after")
    def coherent_progress(self) -> Self:
        if self.pending_domains != tuple(sorted(set(self.pending_domains))) or (
            not self.pending_domains and self.pending_repository_count != 0
        ):
            raise _invalid()
        return self


class IndexedHealthPayload(DurableModel):
    archive: IndexedArchiveUnobserved | IndexedArchiveObserved
    collector: IndexedCollector


class IndexedStatusPayload(DurableModel):
    archive: IndexedArchiveUnobserved | IndexedArchiveObserved
    repositories: Annotated[tuple[RepositoryStatusPayload, ...], BeforeValidator(as_tuple)]


class IndexedEstimatePayload(EstimatePayload):
    storage_observation: IndexedStorageObservation
