"""Fixed REST route/mode authorities without transport startup (decision 145).

Request DTOs are lazy export-only imports. Operation results bind the original
public receipt route and command; they never select a replay target (INV-013).
"""

import json
from dataclasses import dataclass, replace
from importlib import import_module
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field, create_model

from hfcache import indexed_wire_models as indexed_payloads
from hfcache import qualified_read_models as qualified_payloads
from hfcache import ui_models
from hfcache import wire_models as payloads
from hfcache.card_models import RepositoryCardRead
from hfcache.catalog_query_models import (
    CatalogDetailPayload,
    CatalogFacetPayload,
    CatalogSearchPayload,
    CatalogVariantsPayload,
)
from hfcache.catalog_refresh_models import CatalogRefreshResult
from hfcache.client_models import (
    Acceptance,
    Capabilities,
    ClientEvents,
    ClientIndexedRead,
    ClientProblem,
    ClientRead,
)
from hfcache.client_qualified_models import ClientQualifiedRead
from hfcache.config_models import (
    ConfigApplicationOutcome,
    ConfigRead,
    ManagedAssessment,
    ManagedValidation,
)
from hfcache.host_actions_models import (
    HostJournalPage,
    HostObserverStatus,
    ObserverStopOutcome,
    ScheduleChangeOutcome,
    ScheduleValidation,
)
from hfcache.host_models import HostStatus
from hfcache.job_action_models import JobCancellationAcceptance
from hfcache.job_contract import ItemState, JobState
from hfcache.job_identity import JobCommand
from hfcache.job_models import (
    JobAcceptance,
    JobDetail,
    JobEvent,
    JobHeader,
    JobHistory,
    JobLookup,
    JobPage,
    NegotiatedJobDetail,
    TargetJobAcceptance,
)
from hfcache.job_observation_models import JobEventPage, JobProgressSnapshot, JobStreamEnd
from hfcache.job_recovery_models import JobAggregateOutcome
from hfcache.job_schedule_models import JobSchedule, JobSchedulePage, ScheduleDecisionPage
from hfcache.library_models import (
    LibraryEntryView,
    LibraryInterchange,
    LibraryPage,
    ProductPolicyView,
)
from hfcache.read_models import ReadProfile
from hfcache.reporting import RunReport, VerificationReport
from hfcache.storage_models import (
    JobStorageScopeView,
    PlacementLibraryEntryView,
    PlacementLibraryPage,
    StorageResourceProfileView,
    StorageTargetActions,
    StorageTargetSpecIdentity,
    StorageTargetsView,
    StorageTargetView,
)
from hfcache.storage_provider_contract import StorageProviderOperationView


@dataclass(frozen=True, slots=True)
class FlatExtension:
    """Reuse final report models while declaring the existing flat locator field."""

    base: type[BaseModel]
    locator: str = "report"


AUTHORITIES: dict[str, Any] = {
    "ClientRead": ClientRead,
    "ClientIndexedRead": ClientIndexedRead,
    "ReadProfile": ReadProfile,
    "QualifiedReadProfile": qualified_payloads.QualifiedReadProfile,
    "ClientQualifiedRead": ClientQualifiedRead,
    "Acceptance": Acceptance,
    "ApiProblem": ClientProblem,
    "Capabilities": Capabilities,
    "HostStatus": HostStatus,
    "HostObserverStatus": HostObserverStatus,
    "HostJournalPage": HostJournalPage,
    "ObserverStopOutcome": ObserverStopOutcome,
    "ScheduleChangeOutcome": ScheduleChangeOutcome,
    "ScheduleValidation": ScheduleValidation,
    "RepositoryCardRead": RepositoryCardRead,
    "ConfigRead": ConfigRead,
    "ConfigApplicationOutcome": ConfigApplicationOutcome,
    "ManagedValidation": ManagedValidation,
    "ManagedAssessment": ManagedAssessment,
    "PlanResultPayload": payloads.PlanPayload | ManagedAssessment,
    "ClientEvents": ClientEvents,
    "HealthPayload": payloads.ReadyHealthPayload | payloads.UnavailableHealthPayload,
    "CatalogSearchPayload": CatalogSearchPayload,
    "CatalogFacetPayload": CatalogFacetPayload,
    "CatalogDetailPayload": CatalogDetailPayload,
    "CatalogVariantsPayload": CatalogVariantsPayload,
    "CatalogRefreshResult": CatalogRefreshResult,
    "RunResultPayload": FlatExtension(RunReport),
    "VerificationResultPayload": FlatExtension(VerificationReport),
    "VerificationReport": VerificationReport,
    "IndexedReportPayload": indexed_payloads.IndexedReportPayload,
    "LibraryEntryView": LibraryEntryView,
    "LibraryInterchange": LibraryInterchange,
    "LibraryPage": LibraryPage,
    "ProductPolicyView": ProductPolicyView,
    "JobCommand": JobCommand,
    "JobState": JobState,
    "ItemState": ItemState,
    "JobAcceptance": JobAcceptance,
    "JobDetail": JobDetail,
    "NegotiatedJobDetail": NegotiatedJobDetail,
    "TargetJobAcceptance": TargetJobAcceptance,
    "JobEvent": JobEvent,
    "JobHeader": JobHeader,
    "JobHistory": JobHistory,
    "JobLookup": JobLookup,
    "JobPage": JobPage,
    "JobProgressSnapshot": JobProgressSnapshot,
    "JobEventPage": JobEventPage,
    "JobStreamEnd": JobStreamEnd,
    "JobCancellationAcceptance": JobCancellationAcceptance,
    "JobAggregateOutcome": JobAggregateOutcome,
    "JobSchedule": JobSchedule,
    "JobSchedulePage": JobSchedulePage,
    "ScheduleDecisionPage": ScheduleDecisionPage,
    "StorageTargetView": StorageTargetView,
    "StorageTargetSpecIdentity": StorageTargetSpecIdentity,
    "StorageTargetActions": StorageTargetActions,
    "StorageTargetsView": StorageTargetsView,
    "StorageResourceProfileView": StorageResourceProfileView,
    "StorageProviderOperationView": StorageProviderOperationView,
    "PlacementLibraryEntryView": PlacementLibraryEntryView,
    "PlacementLibraryPage": PlacementLibraryPage,
    "JobStorageScopeView": JobStorageScopeView,
}
AUTHORITIES.update(
    (name, value)
    for name, value in vars(qualified_payloads).items()
    if name.startswith("Qualified") and name.endswith("Payload")
)
AUTHORITIES.update(
    (name, value)
    for name, value in vars(indexed_payloads).items()
    if name.startswith("Indexed")
    and isinstance(value, type)
    and issubclass(value, BaseModel)
    and value.__module__ == indexed_payloads.__name__
)
AUTHORITIES.update(
    (name, value)
    for name, value in vars(payloads).items()
    if isinstance(value, type)
    and issubclass(value, BaseModel)
    and value.__module__ == payloads.__name__
    and name != "IntentRetirement"
)
AUTHORITIES.update(
    (name, value)
    for name, value in vars(ui_models).items()
    if name.startswith("Ui")
    and name != "UiModel"
    and isinstance(value, type)
    and issubclass(value, BaseModel)
)


@dataclass(frozen=True, slots=True)
class Route:
    id: str
    method: str
    path: str
    mode: str
    response_kind: str
    commands: tuple[str, ...]
    success: str | None
    failure: tuple[str, ...] = ("EmptyPayload",)
    cursor: str = "none"
    binding_ids: tuple[str, ...] = ()
    request_body: str | None = None
    query_group: str = "none"


@dataclass(frozen=True, slots=True)
class ResultRoute:
    origin_path: str
    commands: tuple[str, ...]
    success: str
    failure: tuple[str, ...]
    binding_ids: tuple[str, ...] = ("operation.result",)


PREFIX = "/api/v1"


def _read(  # noqa: PLR0913 - fixed route declaration grammar
    name: str,
    path: str,
    command: str,
    model: str,
    *,
    paged: bool = False,
    query: str = "none",
    bindings: tuple[str, ...] = (),
    failures: tuple[str, ...] = ("EmptyPayload",),
) -> Route:
    return Route(
        name,
        "GET",
        PREFIX + path,
        "default",
        "read",
        (command,),
        model,
        failures,
        "opaque" if paged else "none",
        bindings,
        query_group=query,
    )


READ_ROUTES = (
    Route(
        "ui_bootstrap",
        "GET",
        "/ui/bootstrap.json",
        "default",
        "ui_bootstrap",
        (),
        "UiBootstrap",
        failure=(),
        binding_ids=("ui.bootstrap",),
    ),
    Route(
        "job_readiness", "GET", PREFIX + "/jobs/readiness", "default", "raw", (), "JobReadiness", ()
    ),
    Route(
        "original_intent",
        "GET",
        PREFIX + "/operations/intent",
        "default",
        "raw",
        (),
        "OriginalIntent",
        (),
    ),
    Route(
        "retire_intent",
        "POST",
        PREFIX + "/operations/intent/retire",
        "default",
        "raw",
        (),
        "OriginalIntent",
        (),
        request_body="IntentRetirement",
    ),
    _read("version", "/version", "version", "VersionPayload"),
    _read("capabilities", "/capabilities", "capabilities", "Capabilities"),
    _read("health", "/health", "health", "HealthPayload"),
    _read("host_status", "/host/status", "host status", "HostStatus", bindings=("host.status",)),
    _read(
        "host_observer",
        "/host/sync-observer",
        "host observer status",
        "HostObserverStatus",
        bindings=("host.observer",),
    ),
    _read(
        "schedule_outcome",
        "/host/sync-schedule/changes/{operation_id}",
        "host schedule outcome",
        "ScheduleChangeOutcome",
        bindings=("host.outcome",),
    ),
    _read(
        "observer_outcome",
        "/host/sync-observer/stops/{operation_id}",
        "host observer outcome",
        "ObserverStopOutcome",
        bindings=("host.outcome",),
    ),
    _read(
        "host_journal",
        "/host/journal",
        "host journal",
        "HostJournalPage",
        paged=True,
        query="journal",
        bindings=("host.journal",),
    ),
    _read("config_read", "/config", "config read", "ConfigRead"),
    _read(
        "config_outcome",
        "/config/applications/{operation_id}",
        "config outcome",
        "ConfigApplicationOutcome",
    ),
    _read(
        "inspection",
        "/archive/inspection",
        "archive init",
        "InspectionPayload",
        failures=("InspectionPayload", "EmptyPayload"),
    ),
    _read("status", "/status", "status", "StatusPayload", paged=True, query="inventory"),
    _read(
        "repositories",
        "/repositories",
        "list",
        "RepositoriesPayload",
        paged=True,
        query="inventory",
    ),
    _read(
        "revisions",
        "/repositories/revisions",
        "list",
        "RevisionsPayload",
        paged=True,
        query="inventory",
    ),
    _read("estimate", "/verification/estimate", "verify --estimate", "EstimatePayload"),
    _read("runs", "/runs", "runs", "RunsPayload", paged=True, query="page"),
    _read("report", "/runs/{run_id}", "runs read", "ReportPayload", bindings=("run.report",)),
    _read(
        "reference",
        "/repositories/{repository_type}/{namespace}/{name}/references/{revision}",
        "reference read",
        "ReferencePayload",
        bindings=("publication.reference",),
    ),
    _read(
        "manifest",
        "/repositories/{repository_type}/{namespace}/{name}/manifests/{commit_sha}/{publication_id}",
        "manifest read",
        "ManifestPayload",
        bindings=("publication.manifest",),
    ),
    _read(
        "repository_card",
        "/repositories/{repository_type}/{namespace}/{name}/publications/{commit_sha}/{publication_id}/card",
        "card read",
        "RepositoryCardRead",
        bindings=("publication.card",),
    ),
    _read(
        "operations",
        "/operations",
        "operations list",
        "OperationsPayload",
        paged=True,
        query="page",
    ),
    _read(
        "operation_lookup",
        "/operations/lookup",
        "operations lookup",
        "OperationPayload",
        bindings=("operation.identity",),
    ),
    _read(
        "operation",
        "/operations/{operation_id}",
        "operations show",
        "OperationPayload",
        bindings=("operation.identity",),
    ),
    _read(
        "operation_events",
        "/operations/{operation_id}/events",
        "operations events",
        "ClientEvents",
        query="events",
        bindings=("operation.events",),
    ),
    Route(
        "operation_result",
        "GET",
        PREFIX + "/operations/{operation_id}/result",
        "by_original_operation",
        "operation_result",
        (),
        None,
        (),
        binding_ids=("operation.result",),
    ),
    _read(
        "catalog_search",
        "/catalog/search",
        "catalog.search",
        "CatalogSearchPayload",
        paged=True,
        query="catalog",
        bindings=("catalog.response",),
    ),
    _read(
        "catalog_facets",
        "/catalog/facets",
        "catalog.facets",
        "CatalogFacetPayload",
        paged=True,
        query="facets",
        bindings=("catalog.response", "catalog.facet"),
    ),
    _read(
        "catalog_detail",
        "/catalog/repositories/{repository_type}/{namespace}/{name}",
        "catalog.detail",
        "CatalogDetailPayload",
        query="exact",
        bindings=("catalog.response", "catalog.publication"),
    ),
    _read(
        "catalog_variants",
        "/catalog/repositories/{repository_type}/{namespace}/{name}/variants",
        "catalog.variants",
        "CatalogVariantsPayload",
        paged=True,
        query="variants",
        bindings=("catalog.response", "catalog.publication"),
    ),
)

REQUEST_MODELS = (
    {
        name: "hfcache.api.command_models:" + name
        for name in (
            "SyncSubmission",
            "PlanSubmission",
            "DiagnosticsSubmission",
            "VerificationSubmission",
            "ValidationSubmission",
            "CatalogRefreshSubmission",
        )
    }
    | {
        name: "hfcache.api.maintenance_models:" + name
        for name in (
            "PruneSubmission",
            "PurgeSubmission",
            "RecoverySubmission",
            "QuarantineSubmission",
            "RepairSubmission",
            "InitializationSubmission",
        )
    }
    | {"IntentRetirement": "hfcache.wire_models:IntentRetirement"}
    | {"ConfigApplicationSubmission": "hfcache.config_models:ConfigApplicationSubmission"}
    | {
        name: "hfcache.job_models:" + name
        for name in (
            "JobSubmission",
            "GuardedJobSubmission",
            "SyncJobSubmission",
            "JobVerificationSubmission",
            "TargetJobSubmission",
            "GuardedTargetJobSubmission",
            "TargetLibraryJobSubmission",
            "TargetVerificationSubmission",
        )
    }
    | {
        name: "hfcache.job_action_models:" + name
        for name in ("JobCancellationSubmission", "JobRetrySubmission")
    }
    | {"SaveSchedule": "hfcache.job_schedule_models:SaveSchedule"}
    | {"StorageProviderSubmission": "hfcache.storage_provider_contract:StorageProviderSubmission"}
    | {
        name: "hfcache.library_models:" + name
        for name in (
            "SaveLibraryEntry",
            "RemoveLibraryEntry",
            "SaveProductPolicy",
            "LibraryInterchange",
        )
    }
    | {
        name: "hfcache.host_actions_models:" + name
        for name in ("ScheduleValidationRequest", "ScheduleChangeRequest", "ObserverStopRequest")
    }
    | {
        name: "hfcache.storage_models:" + name
        for name in (
            "RegisterStorageTarget",
            "EditStorageTarget",
            "BindStorageTarget",
            "SelectDefaultStorageTarget",
            "SavePlacementLibraryEntry",
        )
    }
)


def request_authorities() -> dict[str, type[BaseModel]]:
    """Resolve schema-only DTOs deliberately during full development export."""
    result = {}
    for name, source in REQUEST_MODELS.items():
        module, attribute = source.split(":")
        model = getattr(import_module(module), attribute)
        if not isinstance(model, type) or not issubclass(model, BaseModel):
            message = "Request authority is not a Pydantic model"
            raise TypeError(message)
        result[name] = model
    commands = import_module("hfcache.api.command_models")
    result["InstalledPlan"] = result["SyncSubmission"]
    result["LiteralCandidatePlan"] = create_model(
        "LiteralCandidatePlan",
        __base__=result["SyncSubmission"],
        candidate=(commands.CandidateText, ...),
    )
    result["InstalledValidation"] = commands.InstalledValidationSubmission
    result["LiteralCandidateValidation"] = commands.CandidatePayload
    result["ManagedValidationRequest"] = create_model(
        "ManagedValidationRequest",
        __base__=commands.CommandModel,
        managed=(commands.ManagedEditRequest, ...),
    )
    result["ManagedPlanRequest"] = create_model(
        "ManagedPlanRequest",
        __base__=result["ManagedValidationRequest"],
        selectors=(
            Annotated[tuple[str, ...], BeforeValidator(payloads.as_tuple), Field(max_length=0)],
            (),
        ),
    )
    for name, read_only in (
        ("ReadOnlyDiagnostics", Literal[True]),
        ("ProbeDiagnostics", Literal[False]),
    ):
        result[name] = create_model(
            name, __base__=result["DiagnosticsSubmission"], read_only=(read_only, ...)
        )
    for mode, mode_type in (
        ("new", Literal["new"]),
        ("full", Literal["full"]),
        ("revision", Literal["revision"]),
    ):
        fields: dict[str, Any] = {"mode": (mode_type, ...)}
        fields["revision"] = (
            (str, Field(max_length=256)) if mode == "revision" else (type(None), None)
        )
        if mode != "new":
            fields["run_id"] = (type(None), None)
        result[mode.title() + "Verification"] = create_model(
            mode.title() + "Verification",
            __base__=result["VerificationSubmission"],
            **fields,
        )
    return result


_JOBS = (
    (
        "schedule_change",
        "/host/sync-schedule/changes",
        "host schedule change",
        "ScheduleChangeRequest",
        "ScheduleChangeOutcome",
        ("ScheduleChangeOutcome",),
    ),
    (
        "observer_stop",
        "/host/sync-observer/stops",
        "host observer stop",
        "ObserverStopRequest",
        "ObserverStopOutcome",
        ("ObserverStopOutcome",),
    ),
    (
        "config_apply",
        "/config/applications",
        "config apply",
        "ConfigApplicationSubmission",
        "ConfigApplicationOutcome",
        ("ConfigApplicationOutcome",),
    ),
    ("sync", "/syncs", "sync", "SyncSubmission", "RunResultPayload", ("RunResultPayload",)),
    ("plan", "/plans", "plan", "PlanSubmission", "PlanResultPayload", ("PlanResultPayload",)),
    (
        "diagnostics",
        "/diagnostics",
        "doctor",
        "DiagnosticsSubmission",
        "DiagnosticsPayload",
        ("DiagnosticsPayload",),
    ),
    (
        "verification",
        "/verifications",
        "verify",
        "VerificationSubmission",
        "VerificationResultPayload",
        ("VerificationResultPayload", "VerificationReport"),
    ),
    ("prune_preview", "/prune-plans", "prune --dry-run", "PruneSubmission", "PrunePayload", ()),
    ("prune_apply", "/prunes", "prune --apply", "PruneSubmission", "PrunePayload", ()),
    ("purge_preview", "/purge-plans", "purge --dry-run", "PurgeSubmission", "PurgePayload", ()),
    ("purge_apply", "/purges", "purge --apply", "PurgeSubmission", "PurgePayload", ()),
    (
        "recovery_preview",
        "/recovery-plans",
        "recover --dry-run",
        "RecoverySubmission",
        "RecoveryPlanPayload",
        ("RecoveryPlanPayload",),
    ),
    (
        "recovery_apply",
        "/recoveries",
        "recover --apply",
        "RecoverySubmission",
        "RecoveryAppliedPayload",
        ("RecoveryPlanPayload", "RecoveryAppliedPayload"),
    ),
    (
        "quarantine_preview",
        "/quarantine-plans",
        "quarantine --dry-run",
        "QuarantineSubmission",
        "QuarantinePayload",
        (),
    ),
    (
        "quarantine_apply",
        "/quarantine-cleanups",
        "quarantine --apply",
        "QuarantineSubmission",
        "QuarantinePayload",
        (),
    ),
    ("repair", "/repairs", "repair", "RepairSubmission", "RepairPayload", ()),
    (
        "initialization",
        "/archive/initializations",
        "archive init",
        "InitializationSubmission",
        "InitializationPayload",
        ("InspectionPayload",),
    ),
    (
        "catalog_refresh",
        "/catalog/refreshes",
        "catalog refresh",
        "CatalogRefreshSubmission",
        "CatalogRefreshResult",
        ("CatalogRefreshResult",),
    ),
)


def job_routes() -> tuple[Route, ...]:
    result = []
    for name, path, command, request, _, _ in _JOBS:
        modes = {
            "plan": ("installed", "literal_candidate", "managed"),
            "diagnostics": ("read_only", "probe"),
            "verification": ("new", "full", "revision"),
        }.get(name, ("default",))
        for mode in modes:
            commands = (f"verify --{mode}",) if name == "verification" else (command,)
            mode_request = {
                ("plan", "installed"): "InstalledPlan",
                ("plan", "literal_candidate"): "LiteralCandidatePlan",
                ("plan", "managed"): "ManagedPlanRequest",
                ("diagnostics", "read_only"): "ReadOnlyDiagnostics",
                ("diagnostics", "probe"): "ProbeDiagnostics",
                ("verification", "new"): "NewVerification",
                ("verification", "full"): "FullVerification",
                ("verification", "revision"): "RevisionVerification",
            }.get((name, mode), request)
            result.append(
                Route(
                    name,
                    "POST",
                    PREFIX + path,
                    mode,
                    "acceptance",
                    commands,
                    "Acceptance",
                    (),
                    request_body=mode_request,
                )
            )
    return tuple(result)


def _indexed(  # noqa: PLR0913 - one explicit route projection
    name: str,
    path: str,
    command: str,
    model: str,
    *,
    paged: bool = False,
    query: str = "none",
) -> Route:
    return Route(
        "indexed_" + name,
        "GET",
        "/api/v2" + path,
        "default",
        "indexed_read",
        (command,),
        model,
        (),
        "opaque" if paged else "none",
        ("indexed.response",),
        query_group=query,
    )


_INDEXED_REPOSITORY = "/repositories/{repository_type}/{namespace}/{name}"
_INDEXED_PUBLICATION = _INDEXED_REPOSITORY + "/publications/{commit_sha}/{publication_id}"
INDEXED_ROUTES = (
    Route(
        "indexed_read_profile",
        "GET",
        "/api/v2/read-profile",
        "default",
        "raw",
        (),
        "ReadProfile",
        (),
        binding_ids=("indexed.profile",),
    ),
    _indexed(
        "library",
        "/library",
        "catalog.library",
        "IndexedLibraryPayload",
        paged=True,
        query="library",
    ),
    _indexed(
        "catalog_search",
        "/catalog/search",
        "catalog.search",
        "CatalogSearchPayload",
        paged=True,
        query="catalog",
    ),
    _indexed(
        "catalog_facets",
        "/catalog/facets",
        "catalog.facets",
        "CatalogFacetPayload",
        paged=True,
        query="facets",
    ),
    _indexed(
        "catalog_detail",
        "/catalog/repositories/{repository_type}/{namespace}/{name}",
        "catalog.detail",
        "CatalogDetailPayload",
        query="exact",
    ),
    _indexed(
        "catalog_variants",
        "/catalog/repositories/{repository_type}/{namespace}/{name}/variants",
        "catalog.variants",
        "CatalogVariantsPayload",
        paged=True,
        query="variants",
    ),
    _indexed("status", "/status", "status", "IndexedStatusPayload", paged=True, query="inventory"),
    _indexed(
        "repositories",
        "/repositories",
        "list",
        "RepositoriesPayload",
        paged=True,
        query="inventory",
    ),
    _indexed(
        "revisions",
        "/repositories/revisions",
        "list",
        "RevisionsPayload",
        paged=True,
        query="inventory",
    ),
    _indexed("health", "/health", "health", "IndexedHealthPayload"),
    _indexed("estimate", "/verification/estimate", "verify --estimate", "IndexedEstimatePayload"),
    _indexed("runs", "/runs", "runs", "RunsPayload", paged=True, query="page"),
    _indexed(
        "report", "/runs/{run_id}", "runs read", "IndexedReportPayload", paged=True, query="page"
    ),
    _indexed(
        "reference",
        _INDEXED_REPOSITORY + "/references/{revision}",
        "reference read",
        "ReferencePayload",
    ),
    _indexed(
        "manifest",
        _INDEXED_REPOSITORY + "/manifests/{commit_sha}/{publication_id}",
        "manifest read",
        "IndexedManifestHeaderPayload",
    ),
    _indexed(
        "files",
        _INDEXED_PUBLICATION + "/files",
        "manifest read",
        "IndexedManifestFilesPayload",
        paged=True,
        query="page",
    ),
    _indexed(
        "dependencies",
        _INDEXED_PUBLICATION + "/dependencies",
        "manifest read",
        "IndexedManifestDependenciesPayload",
        paged=True,
        query="page",
    ),
    _indexed("repository_card", _INDEXED_PUBLICATION + "/card", "card read", "RepositoryCardRead"),
)

_QUALIFIED_PAYLOADS = {
    "indexed_library": "QualifiedLibraryPayload",
    "indexed_catalog_search": "QualifiedCatalogSearchPayload",
    "indexed_catalog_detail": "QualifiedCatalogDetailPayload",
    "indexed_status": "QualifiedStatusPayload",
    "indexed_repositories": "QualifiedRepositoriesPayload",
    "indexed_revisions": "QualifiedRevisionsPayload",
    "indexed_runs": "QualifiedRunsPayload",
}

QUALIFIED_ROUTES = (
    Route(
        "qualified_read_profile",
        "GET",
        "/api/v3/reads/profile",
        "default",
        "raw",
        (),
        "QualifiedReadProfile",
        (),
        binding_ids=("qualified.profile",),
    ),
    *(
        replace(
            route,
            id=route.id.replace("indexed_", "qualified_", 1),
            path=route.path.replace("/api/v2/", "/api/v3/reads/", 1),
            response_kind="qualified_read",
            success=_QUALIFIED_PAYLOADS.get(route.id, route.success),
            binding_ids=("qualified.response",),
        )
        for route in INDEXED_ROUTES
        if route.response_kind == "indexed_read"
    ),
)


LIBRARY_RESOURCE_ROUTES = (
    Route(
        "library_entries",
        "GET",
        "/api/v2/library/entries",
        "default",
        "read",
        ("library entries",),
        "LibraryPage",
        binding_ids=("library.resource",),
        query_group="library_entries",
    ),
    Route(
        "library_entry",
        "GET",
        "/api/v2/library/entry",
        "default",
        "read",
        ("library entry",),
        "LibraryEntryView",
        binding_ids=("library.resource",),
        query_group="library_entry",
    ),
    Route(
        "library_save",
        "POST",
        "/api/v2/library/entries/save",
        "default",
        "read",
        ("library save",),
        "LibraryEntryView",
        binding_ids=("library.resource",),
        request_body="SaveLibraryEntry",
    ),
    Route(
        "library_remove",
        "POST",
        "/api/v2/library/entries/remove",
        "default",
        "read",
        ("library remove",),
        "LibraryEntryView",
        binding_ids=("library.resource",),
        request_body="RemoveLibraryEntry",
    ),
    Route(
        "library_policy",
        "GET",
        "/api/v2/library/policy",
        "default",
        "read",
        ("library policy",),
        "ProductPolicyView",
        binding_ids=("library.resource",),
    ),
    Route(
        "library_policy_save",
        "POST",
        "/api/v2/library/policy",
        "default",
        "read",
        ("library policy save",),
        "ProductPolicyView",
        binding_ids=("library.resource",),
        request_body="SaveProductPolicy",
    ),
    Route(
        "library_export",
        "GET",
        "/api/v2/library/export",
        "default",
        "read",
        ("library export",),
        "LibraryInterchange",
    ),
    Route(
        "library_import",
        "POST",
        "/api/v2/library/import",
        "default",
        "read",
        ("library import",),
        "LibraryInterchange",
        request_body="LibraryInterchange",
    ),
)


DURABLE_JOB_ROUTES = (
    Route(
        "jobs_cancel",
        "POST",
        "/api/v2/jobs/cancellations",
        "default",
        "read",
        ("jobs cancel",),
        "JobCancellationAcceptance",
        binding_ids=("job.cancellation",),
        request_body="JobCancellationSubmission",
    ),
    Route(
        "jobs_cancel_lookup",
        "GET",
        "/api/v2/jobs/cancellations/keys",
        "default",
        "read",
        ("jobs cancellation lookup",),
        "JobCancellationAcceptance",
        binding_ids=("job.cancellation",),
    ),
    Route(
        "jobs_retry",
        "POST",
        "/api/v2/jobs/retries",
        "default",
        "job_acceptance",
        ("sync",),
        "JobAcceptance",
        (),
        request_body="JobRetrySubmission",
    ),
    Route(
        "jobs_retry_lookup",
        "GET",
        "/api/v2/jobs/retries/keys",
        "default",
        "read",
        ("jobs retry lookup",),
        "JobLookup",
    ),
    Route(
        "jobs_outcome",
        "GET",
        "/api/v2/jobs/{job_id}/outcome",
        "default",
        "read",
        ("jobs outcome",),
        "JobAggregateOutcome",
        binding_ids=("job.outcome",),
    ),
    *(
        Route(
            "jobs_attempt_result",
            "GET",
            "/api/v2/jobs/{job_id}/attempts/{attempt_id}/result",
            mode,
            "read",
            (command,),
            model,
            (model, "EmptyPayload"),
            binding_ids=("job.attempt_result",),
        )
        for mode, command, model in (
            ("sync", "sync", "RunResultPayload"),
            ("plan", "plan", "PlanPayload"),
            ("verify", "verify --revision", "VerificationResultPayload"),
        )
    ),
    Route(
        "jobs_sync",
        "POST",
        "/api/v2/jobs/syncs",
        "default",
        "job_acceptance",
        ("sync",),
        "JobAcceptance",
        (),
        request_body="SyncJobSubmission",
    ),
    Route(
        "jobs_plan",
        "POST",
        "/api/v2/jobs/plans",
        "default",
        "job_acceptance",
        ("plan",),
        "JobAcceptance",
        (),
        request_body="JobSubmission",
    ),
    Route(
        "jobs_verify",
        "POST",
        "/api/v2/jobs/verifications",
        "default",
        "job_acceptance",
        ("verify",),
        "JobAcceptance",
        (),
        request_body="JobVerificationSubmission",
    ),
    Route(
        "jobs_list",
        "GET",
        "/api/v2/jobs",
        "default",
        "read",
        ("jobs list",),
        "JobPage",
        query_group="jobs_list",
    ),
    Route(
        "jobs_lookup",
        "GET",
        "/api/v2/jobs/lookup",
        "default",
        "read",
        ("jobs lookup",),
        "JobLookup",
    ),
    Route(
        "jobs_detail",
        "GET",
        "/api/v2/jobs/{job_id}",
        "default",
        "read",
        ("jobs show",),
        "JobDetail",
    ),
    Route(
        "jobs_history",
        "GET",
        "/api/v2/jobs/{job_id}/history",
        "default",
        "read",
        ("jobs history",),
        "JobHistory",
    ),
    Route(
        "jobs_progress",
        "GET",
        "/api/v2/jobs/{job_id}/progress",
        "default",
        "read",
        ("jobs progress",),
        "JobProgressSnapshot",
    ),
    Route(
        "jobs_events",
        "GET",
        "/api/v2/jobs/{job_id}/events",
        "default",
        "read",
        ("jobs events",),
        "JobEventPage",
        query_group="job_events",
    ),
    Route(
        "jobs_stream",
        "GET",
        "/api/v2/jobs/{job_id}/events/stream",
        "default",
        "job_stream",
        (),
        "JobEvent",
        (),
        query_group="job_events",
    ),
    *(
        Route(
            "jobs_result",
            "GET",
            "/api/v2/jobs/{job_id}/result",
            mode,
            "read",
            (command,),
            model,
            (model, "EmptyPayload"),
            binding_ids=("job.result",),
        )
        for mode, command, model in (
            ("sync", "sync", "RunResultPayload"),
            ("plan", "plan", "PlanPayload"),
            ("verify", "verify --revision", "VerificationResultPayload"),
        )
    ),
)

_TARGET_JOB_BODIES = {
    "jobs_sync": "TargetLibraryJobSubmission",
    "jobs_plan": "TargetLibraryJobSubmission",
    "jobs_verify": "TargetVerificationSubmission",
}
_TARGET_JOB_RESULTS: dict[str | None, str | None] = {
    "JobAcceptance": "TargetJobAcceptance",
    "JobDetail": "NegotiatedJobDetail",
}
TARGET_JOB_ROUTES = tuple(
    replace(
        route,
        id="target_" + route.id,
        path=route.path.replace("/api/v2/jobs", "/api/v3/jobs"),
        request_body=_TARGET_JOB_BODIES.get(route.id, route.request_body),
        success=_TARGET_JOB_RESULTS.get(route.success, route.success),
    )
    for route in DURABLE_JOB_ROUTES
)


SCHEDULE_RESOURCE_ROUTES = (
    Route(
        "schedules_list",
        "GET",
        "/api/v2/schedules",
        "default",
        "read",
        ("schedules list",),
        "JobSchedulePage",
        query_group="schedules_list",
    ),
    Route(
        "schedules_detail",
        "GET",
        "/api/v2/schedules/{schedule_id}",
        "default",
        "read",
        ("schedules show",),
        "JobSchedule",
        binding_ids=("schedule.resource",),
    ),
    Route(
        "schedules_save",
        "PUT",
        "/api/v2/schedules/{schedule_id}",
        "default",
        "read",
        ("schedules save",),
        "JobSchedule",
        binding_ids=("schedule.resource",),
        request_body="SaveSchedule",
    ),
    Route(
        "schedules_delete",
        "DELETE",
        "/api/v2/schedules/{schedule_id}",
        "default",
        "read",
        ("schedules delete",),
        "JobSchedule",
        binding_ids=("schedule.resource",),
        query_group="schedules_delete",
    ),
    Route(
        "schedules_decisions",
        "GET",
        "/api/v2/schedules/{schedule_id}/decisions",
        "default",
        "read",
        ("schedules decisions",),
        "ScheduleDecisionPage",
        binding_ids=("schedule.decisions",),
        query_group="schedule_decisions",
    ),
)


STORAGE_RESOURCE_ROUTES = tuple(
    Route(
        name,
        method,
        path,
        "default",
        "read",
        (command,),
        model,
        request_body=body,
        query_group=query,
    )
    for name, method, path, command, model, body, query in (
        (
            "storage_profile",
            "GET",
            "/api/v3/storage-targets/profile",
            "storage profile",
            "StorageResourceProfileView",
            None,
            "none",
        ),
        (
            "storage_targets",
            "GET",
            "/api/v3/storage-targets",
            "storage targets",
            "StorageTargetsView",
            None,
            "none",
        ),
        (
            "storage_register",
            "POST",
            "/api/v3/storage-targets",
            "storage register",
            "StorageTargetView",
            "RegisterStorageTarget",
            "none",
        ),
        (
            "storage_target",
            "GET",
            "/api/v3/storage-targets/{target_id}",
            "storage target",
            "StorageTargetView",
            None,
            "none",
        ),
        (
            "storage_spec_identity",
            "GET",
            "/api/v3/storage-targets/{target_id}/spec-identity",
            "storage spec identity",
            "StorageTargetSpecIdentity",
            None,
            "none",
        ),
        (
            "storage_actions",
            "GET",
            "/api/v3/storage-targets/{target_id}/actions",
            "storage target actions",
            "StorageTargetActions",
            None,
            "none",
        ),
        (
            "storage_edit",
            "POST",
            "/api/v3/storage-targets/{target_id}/edit",
            "storage edit",
            "StorageTargetView",
            "EditStorageTarget",
            "none",
        ),
        (
            "storage_bind",
            "POST",
            "/api/v3/storage-targets/{target_id}/bind",
            "storage bind",
            "StorageTargetView",
            "BindStorageTarget",
            "none",
        ),
        (
            "storage_default",
            "POST",
            "/api/v3/storage-targets/default",
            "storage default",
            "StorageTargetsView",
            "SelectDefaultStorageTarget",
            "none",
        ),
        (
            "storage_provider_submit",
            "POST",
            "/api/v3/storage-targets/{target_id}/operations",
            "storage provider admit",
            "StorageProviderOperationView",
            "StorageProviderSubmission",
            "none",
        ),
        (
            "storage_provider_observe",
            "GET",
            "/api/v3/storage-operations/{operation_id}",
            "storage provider operation",
            "StorageProviderOperationView",
            None,
            "none",
        ),
        (
            "placement_library_entries",
            "GET",
            "/api/v3/library/entries",
            "placement library entries",
            "PlacementLibraryPage",
            None,
            "library_entries",
        ),
        (
            "placement_library_entry",
            "GET",
            "/api/v3/library/entry",
            "placement library entry",
            "PlacementLibraryEntryView",
            None,
            "library_entry",
        ),
        (
            "placement_library_save",
            "POST",
            "/api/v3/library/entries/save",
            "placement library save",
            "PlacementLibraryEntryView",
            "SavePlacementLibraryEntry",
            "none",
        ),
        (
            "placement_library_remove",
            "POST",
            "/api/v3/library/entries/remove",
            "placement library remove",
            "PlacementLibraryEntryView",
            "RemoveLibraryEntry",
            "none",
        ),
        (
            "jobs_storage",
            "GET",
            "/api/v3/jobs/{job_id}/storage",
            "jobs storage",
            "JobStorageScopeView",
            None,
            "none",
        ),
    )
)


ROUTES = (
    READ_ROUTES
    + INDEXED_ROUTES
    + QUALIFIED_ROUTES
    + LIBRARY_RESOURCE_ROUTES
    + DURABLE_JOB_ROUTES
    + TARGET_JOB_ROUTES
    + SCHEDULE_RESOURCE_ROUTES
    + STORAGE_RESOURCE_ROUTES
    + job_routes()
    + (
        Route(
            "schedule_validate",
            "POST",
            PREFIX + "/host/sync-schedule/validations",
            "default",
            "read",
            ("host schedule validate",),
            "ScheduleValidation",
            binding_ids=("host.validation",),
            request_body="ScheduleValidationRequest",
        ),
        Route(
            "config_validate",
            "POST",
            PREFIX + "/config/validate",
            "installed",
            "read",
            ("config validate",),
            "InstalledValidationPayload",
            request_body="InstalledValidation",
        ),
        Route(
            "config_validate",
            "POST",
            PREFIX + "/config/validate",
            "literal_candidate",
            "read",
            ("config validate",),
            "CandidateValidPayload",
            ("CandidateInvalidPayload",),
            request_body="LiteralCandidateValidation",
        ),
        Route(
            "config_validate",
            "POST",
            PREFIX + "/config/validate",
            "managed",
            "read",
            ("config validate",),
            "ManagedValidation",
            request_body="ManagedValidationRequest",
        ),
    )
)
RESULT_ROUTES = tuple(
    ResultRoute(
        PREFIX + path,
        (f"verify --{mode}" if name == "verification" else command,),
        success,
        (*failure, "EmptyPayload"),
    )
    for name, path, command, _, success, failure in _JOBS
    for mode in (("new", "full", "revision") if name == "verification" else ("default",))
)


def validate_payload(name: str, value: object) -> object:
    """Independent Python model authority for serializer/oracle tests."""
    from pydantic import TypeAdapter  # noqa: PLC0415 - preserve cheap pure registry import

    authority = AUTHORITIES[name]
    if isinstance(authority, FlatExtension):
        if not isinstance(value, dict) or authority.locator not in value:
            message = "Missing report locator"
            raise ValueError(message)
        locator = TypeAdapter(payloads.ArchivePath).validate_python(value[authority.locator])
        base = authority.base.model_validate(
            {key: item for key, item in value.items() if key != authority.locator}
        )
        return base.model_dump(mode="json") | {authority.locator: locator}
    if isinstance(authority, type) and authority.__module__ in {
        "hfcache.job_models",
        "hfcache.job_observation_models",
        "hfcache.job_action_models",
        "hfcache.job_recovery_models",
        "hfcache.job_schedule_models",
    }:
        # Strict enum-bearing resources are validated in their actual JSON wire mode.
        return TypeAdapter(authority).validate_json(json.dumps(value, allow_nan=False))
    return TypeAdapter(authority).validate_python(value)
