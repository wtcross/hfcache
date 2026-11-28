"""WEB-003 synthetic wire oracle from original serializers, never schema synthesis.

Only an owned temporary tree is read/written. There is no Hub, manager, archive
initialization, authentication claim or installed acceptance in these factories.
IR names are used solely to select/measure coverage, never to create values.
"""

import json
import time
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from pydantic import BaseModel, TypeAdapter

from hfcache.api.command_models import CommandModel
from hfcache.api.intent_routes import projection
from hfcache.archive import InitializationResult
from hfcache.card_models import RepositoryCardRead
from hfcache.catalog_query_models import (
    CatalogCoverage,
    CatalogDetailPayload,
    CatalogEntry,
    CatalogFacetPayload,
    CatalogFacetValue,
    CatalogQuery,
    CatalogSearchPayload,
    CatalogVariantsPayload,
    ObservationSummary,
    QualifiedVariant,
)
from hfcache.catalog_refresh_models import (
    CatalogRefreshResult,
    PublicationRefresh,
    RepositoryRefresh,
    refresh_counts,
    refresh_state,
)
from hfcache.client_models import (
    Acceptance,
    Capabilities,
    ClientEvent,
    ClientEvents,
    ClientIndexedRead,
    ClientLinks,
    ClientOperation,
    ClientProblem,
    ClientRead,
)
from hfcache.client_qualified_models import ClientQualifiedRead
from hfcache.config import ApplicationConfig, RepositoryConfig
from hfcache.config_models import (
    ConfigApplicationSubmission,
    ConfigPreviewReference,
    ManagedEditRequest,
)
from hfcache.errors import Problem
from hfcache.hashing import ObjectIdentity
from hfcache.host_actions_models import HostActionRequest, ObserverStopRequest
from hfcache.identity import CommitSha, PublicationId, RunId, TransactionId
from hfcache.indexed_wire_models import _Projection, _SchemaOne
from hfcache.job_action_models import JobCancellationSubmission, JobRetrySubmission
from hfcache.job_contract import AttemptState, ItemState, JobState, LibraryVersion, ProductPolicy
from hfcache.job_identity import JobCommand
from hfcache.job_models import (
    AdmissionEventData,
    FrozenLibraryIntent,
    FrozenVerificationIntent,
    GuardedJobSubmission,
    GuardedTargetJobSubmission,
    JobAcceptance,
    JobDetail,
    JobEvent,
    JobHeader,
    JobHistory,
    JobItem,
    JobLinks,
    JobLookup,
    JobPage,
    JobPrincipal,
    JobSubmission,
    JobTerminalSummary,
    JobVerificationSubmission,
    NegotiatedJobDetail,
    SyncJobSubmission,
    TargetJobAcceptance,
    TargetJobDetail,
    TargetJobSubmission,
    TargetLibraryIntent,
    TargetLibraryJobSubmission,
    TargetVerificationIntent,
    TargetVerificationSubmission,
)
from hfcache.job_observation_models import JobEventPage, JobProgressSnapshot, JobStreamEnd
from hfcache.job_schedule_models import SaveSchedule
from hfcache.library_models import (
    LibraryEntryView,
    LibraryInterchange,
    LibraryPage,
    ProductPolicyView,
    RemoveLibraryEntry,
    SaveLibraryEntry,
    SaveProductPolicy,
)
from hfcache.metadata import QueryBounds
from hfcache.paths import ArchiveLayout
from hfcache.preflight import Check
from hfcache.qualified_read_models import (
    QualifiedRead,
    QualifiedReadProfile,
    validate_qualified_binding,
)
from hfcache.quarantine import QuarantineCleanupPlan, QuarantineFile
from hfcache.read_collection import collect_archive
from hfcache.read_database import ReadIndex
from hfcache.read_health import (
    CollectorProgress,
    read_index_health,
    record_collector_progress,
    record_storage_observation,
)
from hfcache.read_health_source import collect_storage_health, collect_verification_estimate
from hfcache.read_ingest import import_catalog, record_health
from hfcache.read_models import READ_CAPABILITIES, ReadCapability, ReadProfile
from hfcache.read_target import capture_managed
from hfcache.recovery import (
    ArchiveHealth,
    AreaFinding,
    PlannedRemediation,
    Reconciliation,
    RecoveryPlan,
)
from hfcache.repair import RepairOutcome
from hfcache.reporting import PrunedRevision, RecoveryReport, Remediation, VerificationScope
from hfcache.server_config import InstalledPolicy, ReadIndexConfig
from hfcache.services.bootstrap import validate_config
from hfcache.services.candidates import validate_candidate
from hfcache.services.commands import _planned
from hfcache.services.context import ExecutionContext, ServiceResult
from hfcache.services.indexed_queries import IndexedQueries
from hfcache.services.qualified_queries import QualifiedQueries, QualifiedResult
from hfcache.services.queries import LocalQueries, PublicationQuery, RepositoryQuery
from hfcache.storage_models import (
    ActualStoragePlacement,
    BindStorageTarget,
    EditStorageTarget,
    JobStorageScopeView,
    PlacementLibraryEntryView,
    PlacementLibraryPage,
    RegisterStorageTarget,
    SavePlacementLibraryEntry,
    SelectDefaultStorageTarget,
    StorageBindingView,
    StorageHealthView,
    StorageResourceProfileView,
    StorageTargetActions,
    StorageTargetSpecIdentity,
    StorageTargetsView,
    StorageTargetView,
)
from hfcache.storage_provider_contract import StorageProviderSubmission
from hfcache.verification import VerificationEstimate
from hfcache.wire_models import (
    IntentRetirement,
    JobReadiness,
    OriginalIntent,
    PublicIntentDisposition,
)
from hfcache.wire_registry import (
    AUTHORITIES,
    QUALIFIED_ROUTES,
    ROUTES,
    request_authorities,
    validate_payload,
)
from hfcache.wire_schema import build_contracts
from tests.fixtures import examples
from tests.fixtures.host_actions_examples import EXPECTED, host_action_examples
from tests.fixtures.job_recovery_examples import (
    job_recovery_examples,
    malformed_recovery_candidates,
    recovery_request_bodies,
)
from tests.unit import test_read_ingest as ingest
from tests.unit.test_hub import Entry, FakeApi, client
from tests.unit.test_indexed_catalog import _capture
from tests.unit.test_managed_read_ingest import owned_two_sources
from tests.web_functional_fixture import seed_archive, seed_publication, write_model


def request_samples() -> dict[str, dict[str, Any]]:
    """Hand inputs are validated/canonicalized by the original request models."""
    selector = f"model:{examples.REPOSITORY_ID}"
    candidate = "schema_version=1\n# exact literal candidate fixture\n"
    bodies: dict[str, dict[str, Any]] = {
        "IntentRetirement": {"schema_version": 1, "confirm": "retire_unknown"},
        "ScheduleValidationRequest": {"on_calendar": "daily", "randomized_delay_sec": None},
        "ScheduleChangeRequest": {
            "action": "replace",
            "expected_revision": "a" * 64,
            "on_calendar": "daily",
            "randomized_delay_sec": None,
        },
        "ObserverStopRequest": {"expected": EXPECTED},
        "SyncSubmission": {"selectors": [selector]},
        "PlanSubmission": {"selectors": [selector]},
        "DiagnosticsSubmission": {"read_only": True},
        "VerificationSubmission": {"mode": "new", "run_id": examples.RUN},
        "ValidationSubmission": {},
        "CatalogRefreshSubmission": {"selectors": [selector]},
        "PruneSubmission": {"selectors": [selector]},
        "PurgeSubmission": {"selectors": [selector]},
        "RecoverySubmission": {},
        "QuarantineSubmission": {"transaction_ids": [examples.TRANSACTION]},
        "RepairSubmission": {"revision": selector + "@" + examples.SHA},
        "InitializationSubmission": {
            "archive_root": "/tmp/hfcache-wire-fixture",
            "archive_id": examples.ARCHIVE_ID,
            "confirm": True,
        },
        "InstalledPlan": {"selectors": [selector]},
        "LiteralCandidatePlan": {"candidate": candidate, "selectors": [selector]},
        "InstalledValidation": {},
        "LiteralCandidateValidation": {"candidate": candidate},
        "ManagedValidationRequest": {
            "managed": managed_request().model_dump(mode="json", exclude_none=True)
        },
        "ManagedPlanRequest": {
            "managed": managed_request().model_dump(mode="json", exclude_none=True)
        },
        "ConfigApplicationSubmission": {
            "managed": managed_request().model_dump(mode="json", exclude_none=True),
            "preview": {"operation_id": examples.RUN, "key": "owned-preview"},
        },
        "ReadOnlyDiagnostics": {"read_only": True},
        "ProbeDiagnostics": {"read_only": False},
        "NewVerification": {"mode": "new", "run_id": examples.RUN},
        "FullVerification": {"mode": "full"},
        "RevisionVerification": {"mode": "revision", "revision": selector + "@" + examples.SHA},
        "SaveLibraryEntry": {
            "expected_version": 0,
            "repository": {"type": "model", "id": examples.REPOSITORY_ID, "tags": ["coding"]},
        },
        "RemoveLibraryEntry": {
            "expected_version": 2,
            "repository_type": "model",
            "repository_id": examples.REPOSITORY_ID,
        },
        "SaveProductPolicy": {"expected_version": 1, "policy": {"maximum_revisions": 5}},
        "LibraryInterchange": {
            "schema_version": 1,
            "policy": {"publication_mode": "copy"},
            "repositories": [{"type": "model", "id": examples.REPOSITORY_ID}],
        },
        "JobSubmission": {"schema_version": 1, "namespace": "jobs-v1", "selectors": [selector]},
        "GuardedJobSubmission": {
            "schema_version": 2,
            "namespace": "jobs-v1",
            "selectors": [selector],
            "expected_entries": [{"selector": selector, "version": 1}],
            "expected_policy_version": None,
        },
        "SyncJobSubmission": {"schema_version": 1, "namespace": "jobs-v1", "selectors": [selector]},
        "JobVerificationSubmission": {
            "schema_version": 1,
            "namespace": "jobs-v1",
            "mode": "revision",
            "revision": selector + "@" + examples.SHA,
        },
        "TargetJobSubmission": {
            "schema_version": 2,
            "namespace": "jobs-v2",
            "selectors": [selector],
        },
        "TargetVerificationSubmission": {
            "schema_version": 2,
            "namespace": "jobs-v2",
            "mode": "revision",
            "target_id": "second",
            "revision": selector + "@" + examples.SHA,
            "publication_id": examples.PUBLICATION,
        },
        "RegisterStorageTarget": {
            "name": "Owned second target",
            "expected_archive_id": "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d",
            "binding_id": "archive-b",
        },
        "EditStorageTarget": {
            "expected_version": 2,
            "name": "Renamed target",
            "desired_state": "draining",
        },
        "BindStorageTarget": {
            "expected_version": 1,
            "expected_spec_version": 1,
            "binding_id": "archive-a",
        },
        "SelectDefaultStorageTarget": {
            "expected_version": 1,
            "target_id": "second",
            "expected_target_version": 2,
        },
        "SavePlacementLibraryEntry": {
            "expected_version": 2,
            "repository": {"type": "model", "id": examples.REPOSITORY_ID},
            "desired_target_id": "second",
            "expected_target_version": 2,
        },
        "StorageProviderSubmission": {
            "expected_version": 2,
            "expected_spec_version": 1,
            "action": "initialize",
            "initialize_confirmation": {
                "target_id": "owned-test-target",
                "spec_version": 1,
                "spec_digest": "a" * 64,
                "archive_id": examples.ARCHIVE_ID,
                "confirm_empty_owned_root": True,
            },
        },
    }
    guarded_target = bodies["TargetJobSubmission"] | {
        "expected_entries": [{"selector": selector, "version": 1}],
        "expected_target_id": "second",
        "expected_archive_id": examples.ARCHIVE_ID,
        "expected_spec_version": 1,
        "expected_spec_digest": examples.FINGERPRINT,
    }
    bodies["GuardedTargetJobSubmission"] = bodies["TargetLibraryJobSubmission"] = guarded_target
    bodies.update(recovery_request_bodies())
    result = {}
    for name, model in request_authorities().items():
        parsed = model.model_validate(bodies[name])
        if isinstance(
            parsed,
            (
                IntentRetirement,
                SaveLibraryEntry,
                RemoveLibraryEntry,
                SaveProductPolicy,
                LibraryInterchange,
                JobSubmission,
                GuardedJobSubmission,
                SyncJobSubmission,
                JobVerificationSubmission,
                TargetJobSubmission,
                GuardedTargetJobSubmission,
                TargetLibraryJobSubmission,
                TargetVerificationSubmission,
                JobCancellationSubmission,
                JobRetrySubmission,
                SaveSchedule,
                RegisterStorageTarget,
                EditStorageTarget,
                BindStorageTarget,
                SelectDefaultStorageTarget,
                SavePlacementLibraryEntry,
                StorageProviderSubmission,
            ),
        ):
            body = parsed.model_dump(mode="json")
        elif isinstance(parsed, (CommandModel, ConfigApplicationSubmission, HostActionRequest)):
            body = parsed.canonical_body()
        else:
            message = "request authority is not an original command model"
            raise TypeError(message)
        if name in {"ManagedValidationRequest", "ManagedPlanRequest"}:
            body = parsed.model_dump(mode="json", exclude_none=True)
        if name == "ValidationSubmission":
            # client.validate_installed sends {}, never explicit candidate:null.
            body = {}
        result["Request" + name] = body
        result["Request" + type(parsed).__name__] = body
    return result


def managed_request() -> ManagedEditRequest:
    """Hand-authored edit vocabulary exercises every strict nested request table."""
    return ManagedEditRequest.model_validate(
        {
            "base_revision": "a" * 64,
            "edits": [
                {
                    "kind": "repository-upsert",
                    "repository": {
                        "id": examples.REPOSITORY_ID,
                        "type": "model",
                        "tags": ["coding"],
                    },
                },
                {
                    "kind": "repository-remove",
                    "repository_type": "dataset",
                    "repository_id": "organization/removed",
                },
                {
                    "kind": "settings-replace",
                    "settings": {
                        "storage": {"maximum_revisions": 5},
                        "sync": {"max_workers": 2},
                        "verification": {"lock_wait_seconds": 0},
                        "repair": {"retired_instance_grace_hours": 168},
                    },
                },
            ],
        }
    )


def _library_samples() -> list[BaseModel]:
    """Actual resource DTO serializers, with hand-authored product intent only."""
    repository = RepositoryConfig(
        type="model",
        id=examples.REPOSITORY_ID,
        tags=("coding",),
        declared_dependencies=("organization/dependency",),
    )
    policy = ProductPolicy(publication_mode="copy", maximum_revisions=5)
    entry = LibraryEntryView(version=2, repository=repository, removed=False)
    return [
        entry,
        LibraryEntryView(version=3, repository=repository, removed=True),
        LibraryPage(entries=(entry,), next_cursor=repository.selector),
        LibraryPage(entries=(), next_cursor=None),
        ProductPolicyView(version=2, policy=policy),
        LibraryInterchange(schema_version=1, policy=policy, repositories=(repository,)),
    ]


def _storage_samples() -> list[BaseModel]:
    """Hand-authored original DTOs; no provider, mount or observation is executed."""
    archive_b = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d"
    binding_a = StorageBindingView(
        binding_id="archive-a",
        name="Approved A",
        server="nas.example.com",
        export="/exports/archive-a",
        capacity_domain="shared-nas",
    )
    binding_b = StorageBindingView.model_validate(
        binding_a.model_dump()
        | {"binding_id": "archive-b", "name": "Approved B", "export": "/exports/archive-b"}
    )
    unchecked = StorageHealthView(
        status="unchecked",
        observed_at=None,
        provider_operation_id=None,
        error_code=None,
        message=None,
    )
    original = StorageTargetView(
        target_id="default",
        archive_id=examples.ARCHIVE_ID,
        version=1,
        spec_version=1,
        name="Original adopted archive",
        desired_state="enabled",
        original=True,
        is_default=True,
        bound=False,
        binding=None,
        provider_policy_version=None,
        capacity_domain="original-unknown",
        capacity_policy_version=1,
        health=unchecked,
    )
    second = StorageTargetView.model_validate(
        original.model_dump()
        | {
            "target_id": "second",
            "archive_id": archive_b,
            "version": 2,
            "name": "Second target",
            "original": False,
            "is_default": False,
            "bound": True,
            "binding": binding_b,
            "provider_policy_version": 1,
            "capacity_domain": "shared-nas",
        }
    )
    profile = StorageResourceProfileView(
        schema_version=1,
        profile="storage-targets-v1",
        controller_id="4eb7f311-6d50-4a5a-a941-04d407d918ab",
        original_archive_id=examples.ARCHIVE_ID,
        original_target_id="default",
        registration_available=True,
        library_destinations_available=True,
        provider_operations_available=False,
        target_aware_execution_available=False,
        provider_policy_version=1,
    )
    first_copy = ActualStoragePlacement(
        target_id="default",
        archive_id=examples.ARCHIVE_ID,
        commit_sha=examples.SHA,
        publication_id=examples.PUBLICATION,
        manifest_digest=examples.FINGERPRINT,
        membership="current",
        observed_at=examples.at("2026-11-14T12:00:00Z"),
        availability="last_observed",
    )
    second_copy = ActualStoragePlacement.model_validate(
        first_copy.model_dump()
        | {"target_id": "second", "archive_id": archive_b, "publication_id": "e" * 32}
    )
    entry = PlacementLibraryEntryView(
        version=3,
        repository=RepositoryConfig(type="model", id=examples.REPOSITORY_ID),
        removed=False,
        desired_target_id="second",
        actual_placements=(first_copy, second_copy),
    )
    scope = JobStorageScopeView(
        job_id=examples.RUN,
        target_id="default",
        archive_id=examples.ARCHIVE_ID,
        spec_version=1,
        snapshot_digest=examples.FINGERPRINT,
        bound=False,
        binding_id=None,
        provider_policy_version=None,
        capacity_domain="original-unknown",
        capacity_policy_version=1,
        provenance="adopted-history",
        recorded_at=examples.at("2026-11-14T12:00:00Z"),
    )
    return [
        StorageTargetActions(
            target_id=second.target_id,
            archive_id=second.archive_id,
            version=second.version,
            spec_version=second.spec_version,
            spec_digest="e" * 64,
            initialize_available=False,
        ),
        StorageTargetSpecIdentity(
            target_id=second.target_id,
            archive_id=second.archive_id,
            version=second.version,
            spec_version=second.spec_version,
            spec_digest="e" * 64,
        ),
        StorageTargetsView(
            targets=(original, second),
            default_target_id="default",
            default_version=1,
            approved_bindings=(binding_a, binding_b),
        ),
        profile,
        StorageResourceProfileView.model_validate(
            profile.model_dump()
            | {"registration_available": False, "provider_policy_version": None}
        ),
        PlacementLibraryPage(entries=(entry,), next_cursor=entry.repository.selector),
        PlacementLibraryPage(entries=(), next_cursor=None),
        PlacementLibraryEntryView.model_validate(entry.model_dump() | {"removed": True}),
        scope,
        JobStorageScopeView.model_validate(
            scope.model_dump()
            | {
                "target_id": "second",
                "archive_id": archive_b,
                "bound": True,
                "binding_id": "archive-b",
                "provider_policy_version": 1,
                "capacity_domain": "shared-nas",
                "provenance": "admitted",
            }
        ),
        StorageBindingView.model_validate(binding_b.model_dump() | {"binding_id": "0"}),
        StorageBindingView.model_validate(binding_b.model_dump() | {"binding_id": "a" * 64}),
    ]


_SECOND_ARCHIVE = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d"


def _target_job_samples(legacy: list[BaseModel]) -> list[BaseModel]:
    samples: list[BaseModel] = []
    for sequence, detail in enumerate(
        (entry for entry in legacy if isinstance(entry, JobDetail)), 1
    ):
        frozen = detail.intent
        job = detail.job.model_copy(update={"job_id": str(sequence) * 32})
        scope = JobStorageScopeView(
            job_id=job.job_id,
            target_id="second",
            archive_id=_SECOND_ARCHIVE,
            spec_version=1,
            snapshot_digest="8" * 64,
            bound=True,
            binding_id="archive-b",
            provider_policy_version=1,
            capacity_domain="shared-nas",
            capacity_policy_version=1,
            provenance="admitted",
            recorded_at=job.created_at,
        )
        common = {
            "schema_version": 2,
            "namespace": "jobs-v2",
            "command": frozen.command,
            "target_id": scope.target_id,
            "archive_id": scope.archive_id,
            "storage_spec_version": scope.spec_version,
            "storage_snapshot_digest": scope.snapshot_digest,
            "authority_digest": frozen.authority_digest,
            "policy_version": frozen.policy_version,
            "policy": frozen.policy,
        }
        if isinstance(frozen, FrozenVerificationIntent):
            request = TargetVerificationSubmission(
                schema_version=2,
                namespace="jobs-v2",
                mode="revision",
                target_id=scope.target_id,
                revision=frozen.request.revision,
                publication_id=examples.PUBLICATION,
            )
            intent = TargetVerificationIntent.model_validate(common | {"request": request})
        else:
            request = TargetJobSubmission(
                schema_version=2, namespace="jobs-v2", selectors=frozen.request.selectors
            )
            intent = TargetLibraryIntent.model_validate(
                common
                | {
                    "request": request,
                    "entries": frozen.entries,
                    "managed_repositories": frozen.managed_repositories,
                }
            )
        samples.extend(
            (
                NegotiatedJobDetail(
                    root=TargetJobDetail(job=job, intent=intent, items=detail.items)
                ),
                NegotiatedJobDetail(root=detail),
            )
        )
        location = "/management/api/v3/jobs/" + job.job_id
        for created, coalesced in ((True, False), (False, True), (False, False)):
            samples.append(
                TargetJobAcceptance(
                    schema_version=2,
                    namespace="jobs-v2",
                    request_id=examples.PLAN,
                    archive_id=scope.archive_id,
                    original_archive_id=examples.ARCHIVE_ID,
                    storage=scope,
                    job=job,
                    created=created,
                    coalesced=coalesced,
                    links=JobLinks(status=location, history=location + "/history"),
                )
            )
    return samples


def _durable_job_samples() -> list[BaseModel]:
    """Original typed resources for admission, observation and preserved outcomes."""
    repository = RepositoryConfig(
        type="model",
        id=examples.REPOSITORY_ID,
        revision="moving-branch",
        tags=("coding",),
        declared_dependencies=("org/optional-dependency",),
    )
    version = LibraryVersion(version=2, repository=repository)
    policy = ProductPolicy(publication_mode="copy", maximum_revisions=5)
    submission = JobSubmission(
        schema_version=1, namespace="jobs-v1", selectors=(repository.selector,)
    )
    principal = JobPrincipal(
        authentication_method="basic",
        credential_class="rest-writer",
        subject="wire-job-administrator",
    )
    intent = FrozenLibraryIntent(
        schema_version=1,
        namespace="jobs-v1",
        command="sync",
        request=submission,
        target_id="default",
        archive_id=examples.ARCHIVE_ID,
        authority_digest="a" * 64,
        policy_version=3,
        policy=policy,
        entries=(version,),
        managed_repositories=tuple(sorted((repository.id, "org/optional-dependency"))),
    )

    def header(
        command=JobCommand.SYNC, state=JobState.QUEUED, terminal=None, *, job_id=examples.RUN
    ):
        return JobHeader(
            job_id=job_id,
            command=command,
            state=state,
            principal=principal,
            created_at=datetime(2026, 11, 11, 12, tzinfo=UTC),
            intent_digest="b" * 64,
            policy_version=3,
            item_count=1 if command is JobCommand.SYNC else 0,
            event_sequence=1,
            history_expired=False,
            terminal=terminal,
        )

    queued = header()
    item = JobItem(ordinal=0, configuration=version, state=ItemState.QUEUED, commit_sha=None)
    plan_intent = FrozenLibraryIntent.model_validate(intent.model_dump() | {"command": "plan"})
    plan = header(JobCommand.PLAN, job_id=examples.PLAN)
    verification = JobVerificationSubmission(
        schema_version=1,
        namespace="jobs-v1",
        mode="revision",
        revision=f"dataset:{examples.REPOSITORY_ID}@{examples.SHA}",
    )
    verification_intent = FrozenVerificationIntent(
        schema_version=1,
        namespace="jobs-v1",
        command="verify",
        request=verification,
        target_id="default",
        archive_id=examples.ARCHIVE_ID,
        authority_digest=intent.authority_digest,
        policy_version=3,
        policy=policy,
    )
    verify = header(JobCommand.VERIFY, job_id="e" * 32)
    event = JobEvent(
        schema_version=1,
        job_id=queued.job_id,
        sequence=1,
        kind="admitted",
        at=datetime(2026, 11, 11, 12, tzinfo=UTC),
        data=AdmissionEventData(
            command=JobCommand.SYNC, item_count=1, selected_repositories=1, policy_version=3
        ),
    )
    summaries = [
        JobTerminalSummary(
            state="succeeded",
            completed_at=datetime(2026, 11, 11, 12, 1, tzinfo=UTC),
            domain_run_id=examples.PLAN,
            exit_code=0,
            result_digest="c" * 64,
            report="runs/owned-job-result.json",
            transaction_ids=(examples.TRANSACTION,),
        ),
        JobTerminalSummary(
            state="failed",
            completed_at=datetime(2026, 11, 11, 12, 1, tzinfo=UTC),
            domain_run_id=examples.PLAN,
            exit_code=40,
            result_digest="d" * 64,
        ),
        JobTerminalSummary(
            state="cancelled",
            completed_at=datetime(2026, 11, 11, 12, 1, tzinfo=UTC),
            domain_run_id=None,
            exit_code=None,
            result_digest=None,
        ),
        JobTerminalSummary(
            state="cancelled",
            completed_at=datetime(2026, 11, 11, 12, 1, tzinfo=UTC),
            domain_run_id=examples.PLAN,
            exit_code=0,
            result_digest="e" * 64,
        ),
    ]
    samples: list[BaseModel] = [
        examples.job_progress_event(),
        examples.job_progress_snapshot(),
        examples.job_event_page(),
        examples.job_stream_end(),
        JobDetail(job=queued, intent=intent, items=(item,)),
        JobDetail(job=plan, intent=plan_intent, items=()),
        JobDetail(job=verify, intent=verification_intent, items=()),
        verification,
        JobEvent(
            schema_version=1,
            job_id=verify.job_id,
            sequence=1,
            kind="admitted",
            at=datetime(2026, 11, 11, 12, tzinfo=UTC),
            data=AdmissionEventData(
                command=JobCommand.VERIFY, item_count=0, selected_repositories=0, policy_version=3
            ),
        ),
        examples.job_attempt_event(),
        examples.job_phase_event(),
        examples.job_outcome_event(),
        examples.job_attention_event(),
        JobSubmission(schema_version=1, namespace="jobs-v1"),
        JobPrincipal(
            authentication_method="bearer",
            credential_class="rest-writer",
            subject="credential-class:rest-writer",
        ),
        JobPrincipal(
            authentication_method="bearer",
            credential_class="rest-reader",
            subject="credential-class:rest-reader",
        ),
        JobPage(jobs=(queued, plan, verify), next_cursor=plan.job_id),
        JobPage(jobs=(), next_cursor=None),
        JobLookup(job=queued),
        JobHistory(job_id=queued.job_id, events=(event,), expired=False, summary=None),
    ]
    for summary in summaries:
        samples.append(header(state=JobState(summary.state), terminal=summary))
        samples.append(JobHistory(job_id=queued.job_id, events=(), expired=True, summary=summary))
    samples.extend(
        header(state=state)
        for state in (JobState.RUNNING, JobState.CANCEL_REQUESTED, JobState.NEEDS_ATTENTION)
    )
    for job in (queued, plan, verify):
        for created, coalesced in ((True, False), (False, True), (False, False)):
            location = "/management/api/v2/jobs/" + job.job_id
            samples.append(
                JobAcceptance(
                    schema_version=1,
                    namespace="jobs-v1",
                    request_id=examples.PLAN,
                    archive_id=examples.ARCHIVE_ID,
                    job=job,
                    created=created,
                    coalesced=coalesced,
                    links=JobLinks(status=location, history=location + "/history"),
                )
            )
    # Independent public variants exercise every new enum/optional payload branch.
    for action in ("claimed", "started", "stopping", "stopped", "uncertain"):
        for role in ("writer", "verifier"):
            sample = examples.job_attempt_event()
            samples.append(
                type(sample).model_validate(
                    sample.model_dump()
                    | {"data": sample.data.model_dump() | {"action": action, "worker_role": role}}
                )
            )
    for phase in (
        "resolving",
        "transferring",
        "prepared",
        "publishing",
        "reconciling",
        "verifying",
        "succeeded",
        "failed",
        "cancelled",
        "needs_attention",
    ):
        sample = examples.job_phase_event()
        samples.append(
            type(sample).model_validate(
                sample.model_dump()
                | {
                    "data": sample.data.model_dump()
                    | {
                        "phase": phase,
                        "item_ordinal": None,
                        "commit_sha": None,
                        "publication_id": None,
                    }
                }
            )
        )
    for reason in (
        "control_lost",
        "outcome_ambiguous",
        "worker_unavailable",
        "lease_suspect",
        "authorization",
        "evidence_unsafe",
    ):
        sample = examples.job_attention_event()
        samples.append(
            type(sample).model_validate(
                sample.model_dump() | {"data": sample.data.model_dump() | {"reason": reason}}
            )
        )
    samples.extend(_job_observation_samples())
    return samples


def _job_observation_samples() -> list[BaseModel]:
    """Independent complete, partial, resnapshot and role-specific originals."""
    snapshot = examples.job_progress_snapshot()
    body = snapshot.model_dump(mode="json")
    page = examples.job_event_page()
    pages = page.model_dump(mode="json")
    samples: list[BaseModel] = [
        JobEventPage.model_validate_json(
            json.dumps(pages | {"events": pages["events"][:1], "next_after": 1})
        ),
        JobEventPage.model_validate_json(json.dumps(pages | {"after": 3, "events": []})),
        JobEventPage.model_validate_json(
            json.dumps(pages | {"pruned_through": 1, "events": [], "resync": "retention_gap"})
        ),
        JobEventPage.model_validate_json(
            json.dumps(
                pages
                | {
                    "pruned_through": 3,
                    "history_expired": True,
                    "events": [],
                    "resync": "history_expired",
                }
            )
        ),
        JobEventPage.model_validate_json(
            json.dumps(pages | {"events": [], "resync": "epoch_changed"})
        ),
        JobProgressSnapshot.model_validate_json(
            json.dumps(body | {"measurements": [body["measurements"][0] | {"value": "0"}]})
        ),
        JobProgressSnapshot.model_validate_json(
            json.dumps(body | {"measurements": [], "attempt": None})
        ),
        JobProgressSnapshot.model_validate_json(
            json.dumps(
                body
                | {
                    "job": body["job"] | {"command": "verify", "item_count": 0},
                    "items": [],
                    "attempt": body["attempt"] | {"worker_role": "verifier"},
                    "measurements": [body["measurements"][1] | {"item_ordinal": None}],
                }
            )
        ),
    ]
    samples.extend(
        JobStreamEnd(schema_version=1, job_id=examples.RUN, reason=reason)
        for reason in ("events", "bytes", "shutdown", "terminal")
    )
    return samples


def _operation(route: str = "/api/v1/syncs") -> ClientOperation:
    return ClientOperation(
        schema_version=1,
        operation_id=examples.RUN,
        principal="rest-writer",
        route=route,
        archive_id=examples.ARCHIVE_ID,
        config_fingerprint=examples.FINGERPRINT,
        state="queued",
        created_at="2026-10-20T12:00:00Z",
        updated_at="2026-10-20T12:00:00Z",
        completed_at=None,
        domain_run_id=None,
        transaction_ids=(),
        next_event_sequence=1,
        result_recorded=False,
    )


def _catalog_samples() -> list[BaseModel]:
    observed = examples.publication_observation()
    variant = observed.variants[0]
    qualified = QualifiedVariant(
        commit_sha=examples.SHA,
        publication_id=examples.PUBLICATION,
        publication_generation=1,
        variant=variant,
    )
    coverage = CatalogCoverage(
        repositories=1,
        tags_known=1,
        tags_unknown=0,
        publications=1,
        usable=1,
        partial=0,
        unsupported=0,
        failed=0,
        missing=0,
        technical_required=False,
        incomplete=False,
    )
    entry = CatalogEntry(
        repository_type="model",
        repository_id=examples.REPOSITORY_ID,
        tags=("coding",),
        tag_origin="configured",
        tag_observed_at=None,
        curation_fingerprint=examples.FINGERPRINT,
        configured=True,
        enabled=False,
        archived=True,
        matching_variant_count=1,
        representative_variant=qualified,
        dataset_formats=(),
    )
    summary = ObservationSummary(
        commit_sha=observed.commit_sha,
        publication_id=observed.publication_id,
        publication_generation=observed.publication_generation,
        extractor_version=observed.extractor_version,
        observed_at=observed.observed_at,
        status=observed.status,
        sources=observed.sources,
        dataset_formats=observed.dataset_formats,
        diagnostics=observed.diagnostics,
    )
    common = {"catalog_identity": examples.DIGEST, "coverage": coverage}
    publication = PublicationRefresh(
        commit_sha=examples.SHA,
        publication_id=examples.PUBLICATION,
        publication_generation=1,
        write_status="written",
        observation_status="complete",
        observed_at=observed.observed_at,
        manifest_digest=examples.DIGEST,
    )
    row = RepositoryRefresh(
        repository_type="model",
        repository_id=examples.REPOSITORY_ID,
        tag_status="captured",
        technical_status="complete",
        publications=(publication,),
    )
    counts = refresh_counts((row,))
    return [
        CatalogSearchPayload(**common, total_matches=1, entries=(entry,)),
        CatalogDetailPayload(**common, entry=entry, observations=(summary,)),
        CatalogFacetPayload(
            **common,
            facet="tag",
            total_matches=1,
            entries=(CatalogFacetValue(value="coding", repository_count=1),),
        ),
        CatalogVariantsPayload(**common, total_matches=1, entries=(qualified,)),
        CatalogRefreshResult(
            state=refresh_state((row,), counts),
            archive_id=examples.ARCHIVE_ID,
            revision_scope="retained",
            tags=True,
            technical=True,
            curation_fingerprint=examples.FINGERPRINT,
            curation_observed_at=observed.observed_at,
            counts=counts,
            repositories=(row,),
        ),
    ]


def _source_payloads(root: Path) -> dict[str, Any]:
    config = ApplicationConfig.model_validate(
        {
            "schema_version": 1,
            "storage": {"archive_root": str(root), "archive_id": examples.ARCHIVE_ID},
            "repositories": [{"type": "model", "id": examples.REPOSITORY_ID, "enabled": False}],
        }
    )
    queries = LocalQueries(config)
    reference = examples.reference()
    repository = queries.layout.repository(reference.identity)
    for path, model in (
        (repository.current_ref, reference),
        (repository.revision_ref(CommitSha(examples.SHA)), reference),
        (
            repository.manifest(CommitSha(examples.SHA), PublicationId(examples.PUBLICATION)),
            examples.manifest(),
        ),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(model.to_json())
    repository.instance(CommitSha(examples.SHA), PublicationId(examples.PUBLICATION)).mkdir(
        parents=True
    )
    inspection = queries.inspect_archive().as_payload()
    listed = queries.list_repositories(RepositoryQuery(revisions=True)).data
    revisions = [
        {
            "repository_type": repo["repository_type"],
            "repository_id": repo["repository_id"],
            **revision,
        }
        for repo in listed["repositories"]
        for revision in repo["revisions"]
    ]
    finding = AreaFinding(
        ".store/staging",
        ".store/staging/" + examples.TRANSACTION,
        examples.TRANSACTION,
        48.0,
        stale=True,
    )
    reconciliation = Reconciliation((finding,), ("unknown-preserved",), ())
    health = ArchiveHealth(4096, 8192, 1024, reconciliation)
    summary = examples.verification_catalog().last_full_verification
    assert summary is not None
    verification = {
        "degraded": False,
        "last_full_verification": summary.model_dump(mode="json"),
        "outstanding_failures": 0,
    }
    archive = {
        "archive_id": examples.ARCHIVE_ID,
        "root": str(root),
        "reachable": True,
        **health.as_payload(),
        "verification": verification,
        "quarantined_bytes": 0,
    }
    planned = PlannedRemediation(
        examples.TRANSACTION,
        "publication",
        "open",
        "staging_created",
        "quarantine_staging",
        "owned synthetic recovery evidence",
    )
    recovery = RecoveryPlan((planned,)).as_payload()
    quarantine_file = QuarantineFile(
        "tree/model.bin",
        0,
        examples.DIGEST,
        examples.TREE + "/model.bin",
        ObjectIdentity(0, 0, 0),
        (),
        (),
    )
    quarantine = QuarantineCleanupPlan(
        TransactionId(examples.TRANSACTION),
        "model:" + examples.REPOSITORY_ID,
        ".store/quarantine/" + examples.TRANSACTION,
        TransactionId(examples.PLAN),
        (quarantine_file,),
        ("tree",),
        already_absent=False,
    ).to_dict()
    applied_quarantine = quarantine | {
        "removed_files": 1,
        "removed_directories": 1,
        "removed_logical_bytes": 0,
    }
    repaired = RepairOutcome(
        examples.SHA,
        examples.at("2026-10-28T12:00:00.000000Z"),
        examples.REPLACEMENT,
        examples.PUBLICATION,
        "audit/retired/fixture.json",
        examples.TRANSACTION,
    ).as_payload()
    initialized = InitializationResult(
        queries.layout,
        examples.sentinel(),
        ("published",),
        adopted_published=False,
        removed_temporaries=(),
    ).as_payload()
    # Existing candidate service receives literal TOML, never synthesized from IR.
    content = (
        "schema_version=1\n[storage]\narchive_root="
        + json.dumps(str(root))
        + "\narchive_id="
        + json.dumps(examples.ARCHIVE_ID)
        + "\n"
    )
    valid = validate_candidate(content, config).data
    missing_config = ApplicationConfig.model_validate(
        {
            "schema_version": 1,
            "storage": {
                "archive_root": str(root / "missing-owned-tree"),
                "archive_id": examples.ARCHIVE_ID,
            },
        }
    )
    unreachable = LocalQueries(missing_config).archive_status().data["archive"]
    planned_repository, failure = _planned(
        client(FakeApi(tree=[Entry("README.md", 0)])),
        RepositoryConfig(type="model", id=examples.REPOSITORY_ID),
        config,
        cache_dir=queries.layout.hub_cache,
    )
    if failure is not None:
        message = "offline synthetic Hub fixture refused"
        raise ValueError(message)
    diagnostics = {
        "checks": [
            Check.passed("configuration", "owned fixture").as_entry(),
            Check.skipped("write_probe", "read-only fixture").as_entry(),
        ]
    }
    return {
        "VersionPayload": queries.version().data,
        "InspectionPayload": inspection,
        "HealthPayload": {"ready": True, "policy_valid": True, "archive": inspection},
        "ReadyHealthPayload": {"ready": True, "policy_valid": True, "archive": inspection},
        "UnavailableHealthPayload": {"ready": True, "policy_valid": None, "archive": None},
        "StatusPayload": queries.archive_status().data,
        "ReachableArchivePayload": archive,
        "UnreachableArchivePayload": unreachable,
        "RepositoriesPayload": queries.list_repositories().data,
        "RevisionsPayload": {"revisions": revisions},
        "EstimatePayload": VerificationEstimate(1, 1, 1, 0, 0, None).as_payload(),
        "RunsPayload": {"runs": [examples.RUN]},
        "ReferencePayload": {
            "locator_base": "published/",
            "reference": reference.model_dump(mode="json"),
        },
        "ManifestPayload": {
            "tree_base": "archive-root/",
            "manifest": examples.manifest().model_dump(mode="json"),
        },
        "ReportPayload": {"report": examples.run_report().model_dump(mode="json")},
        "InstalledValidationPayload": validate_config(config, token_source="not-resolved").data,
        "CandidateValidPayload": valid,
        "CandidateInvalidPayload": validate_candidate("invalid=toml=content", config).data,
        "DiagnosticsPayload": diagnostics,
        "PlanPayload": {"repositories": [planned_repository]},
        "PrunePayload": {
            "plans": [examples.prune_plan().model_dump(mode="json")],
            "applied": [examples.pruned_record().model_dump(mode="json")],
        },
        "PurgePayload": {"plans": [examples.purge_plan().model_dump(mode="json")], "applied": []},
        "RecoveryPlanPayload": recovery,
        "RecoveryAppliedPayload": recovery | {"applied": 1, "report": "runs/recovery.json"},
        "QuarantinePayload": {"plans": [quarantine], "applied": [applied_quarantine]},
        "RepairPayload": repaired,
        "InitializationPayload": initialized,
        "EmptyPayload": {},
    }


def _indexed_samples(root: Path) -> list[tuple[str, BaseModel | dict[str, Any]]]:
    """Use one fresh owned source and real SQLite to serialize indexed projections."""
    workspace = root / "indexed-source"
    workspace.mkdir(mode=0o700)
    seeded = seed_archive(workspace, fixture_root=root)
    policy = InstalledPolicy(
        Path(seeded["archive_config"]), Path(seeded["archive_root"]), seeded["archive_id"]
    )
    bounds = QueryBounds(4096, 1024 * 1024, 8 * 1024 * 1024)
    settings = ReadIndexConfig.model_validate(
        {"profile": "indexed", "directory": str(root / "indexed-database")}
    )
    samples: list[tuple[str, BaseModel | dict[str, Any]]] = []
    with ReadIndex(settings, archive_root=policy.root, archive_id=policy.archive_id) as index:
        initial = read_index_health(index).observation
        samples.append((type(initial).__name__, initial))
        profile = ReadProfile(
            schema_version=2,
            profile="indexed",
            read_schema_version=2,
            controller_id=initial.controller_id,
            archive_id=initial.archive_id,
            target_id="default",
            capabilities=READ_CAPABILITIES,
        )
        samples.append(("ReadProfile", profile))
        queries = IndexedQueries(index, policy.root, 100, 8 * 1024 * 1024)

        def adopt():
            catalog = collect_archive(
                policy, bounds, deadline=time.monotonic() + 10, require_nfs=False
            )
            generation = import_catalog(index, catalog)
            record_health(index, "available", observed_at=catalog.observed_at)
            record_collector_progress(
                index, CollectorProgress("idle", last_complete_scan=catalog.observed_at)
            )
            return generation, catalog

        def record(name, response):
            samples.append((name, response.result.data))
            context = ExecutionContext(RunId(examples.RUN), datetime(2026, 10, 20, 12, tzinfo=UTC))
            envelope = response.result.envelope(
                context, completed_at=datetime(2026, 10, 20, 12, 1, tzinfo=UTC)
            )
            wrapper = ClientIndexedRead.model_validate(
                {
                    "schema_version": 2,
                    "request_id": examples.PLAN,
                    "observation": response.observation.to_payload(),
                    "envelope": envelope.to_payload(),
                    "next_cursor": response.next_cursor,
                }
            )
            samples.append(("ClientIndexedRead", wrapper))

        adopt()
        record("IndexedHealthPayload", queries.health())
        evidence, _, _ = ingest._seed_adjuncts(policy)
        recovery = RecoveryReport.model_validate(
            examples.run_report().model_dump(mode="json", exclude={"repositories", "totals"})
            | {"run_id": "3" * 32, "command": "recover --apply", "remediations": []}
        )
        source = recovery.started_at.strftime("%Y%m%dT%H%M%SZ") + f"-{recovery.run_id}.json"
        write_model(ArchiveLayout(policy.root).runs / source, recovery)
        generation, catalog = adopt()
        request = PublicationQuery(
            ingest.MODEL, CommitSha(evidence.commit_sha), PublicationId(evidence.publication_id)
        )
        for kind, observe in (
            ("health", collect_storage_health),
            ("estimate", collect_verification_estimate),
        ):
            observation = observe(
                policy, catalog, bounds, deadline=time.monotonic() + 10, require_nfs=False
            )
            record_storage_observation(index, kind, generation, observation=observation)
        record(
            "IndexedLibraryPayload", queries.library(CatalogQuery(scope="all"), ("tag", "format"))
        )
        record("IndexedManifestHeaderPayload", queries.manifest(request))
        record("IndexedManifestFilesPayload", queries.manifest_collection(request, "files"))
        record(
            "IndexedManifestDependenciesPayload",
            queries.manifest_collection(request, "dependencies"),
        )
        for run_id in ("1" * 32, "2" * 32, "3" * 32):
            record("IndexedReportPayload", queries.read_report(run_id))
        record("IndexedHealthPayload", queries.health())
        record("IndexedStatusPayload", queries.inventory(RepositoryQuery(), mode="status"))
        record("IndexedEstimatePayload", queries.estimate())
        record_health(
            index, "unavailable", observed_at=catalog.observed_at, reason="collection_timeout"
        )
        record("IndexedHealthPayload", queries.health())
        record("IndexedEstimatePayload", queries.estimate())
    return samples


def _qualified_pages(
    queries: QualifiedQueries, request: PublicationQuery, other: str, card: PublicationQuery
) -> list[tuple[str, QualifiedResult]]:
    """Exercise every qualified read spelling and each exact artifact's selected target."""
    query = CatalogQuery(repository_type="model", scope="archived")
    inventory = RepositoryQuery()
    pages = [
        ("qualified_catalog_search", queries.search(query, desired_target_id="default")),
        ("qualified_catalog_facets", queries.facets(query, "tag")),
        ("qualified_catalog_detail", queries.detail(ingest.MODEL)),
        ("qualified_status", queries.inventory(inventory, mode="status")),
        ("qualified_repositories", queries.inventory(inventory, mode="repositories")),
        ("qualified_revisions", queries.inventory(inventory, mode="revisions")),
        ("qualified_runs", queries.list_reports()),
        ("qualified_repository_card", queries.card(card, target_id="default")),
        ("qualified_catalog_variants", queries.variants(ingest.MODEL, target_id="default")),
        (
            "qualified_report",
            queries.read_report("2" * 32, target_id="default", verification_only=True),
        ),
    ]
    for target in ("default", other):
        files = queries.manifest_collection(request, "files", target_id=target, limit=1)
        pages.extend(
            (
                ("qualified_health", queries.health(target_id=target)),
                ("qualified_estimate", queries.estimate(target_id=target)),
                ("qualified_report", queries.read_report("1" * 32, target_id=target)),
                ("qualified_reference", queries.reference(ingest.MODEL, target_id=target)),
                (
                    "qualified_reference",
                    queries.reference(ingest.MODEL, request.commit_sha, target_id=target),
                ),
                ("qualified_manifest", queries.manifest(request, target_id=target)),
                ("qualified_files", files),
                (
                    "qualified_dependencies",
                    queries.manifest_collection(request, "dependencies", target_id=target),
                ),
            )
        )
        if files.next_cursor is not None:
            pages.append(
                (
                    "qualified_files",
                    queries.manifest_collection(
                        request, "files", target_id=target, limit=1, cursor=files.next_cursor
                    ),
                )
            )
    return pages


def _qualified_samples(
    root: Path,
) -> tuple[QualifiedReadProfile, list[tuple[str, QualifiedRead]]]:
    """Serialize both live and retained SQL observations of colliding local publications."""
    workspace = root / "qualified-source"
    workspace.mkdir(mode=0o700)
    seeded = seed_archive(workspace, fixture_root=root)
    policy = InstalledPolicy(
        Path(seeded["archive_config"]), Path(seeded["archive_root"]), seeded["archive_id"]
    )
    manifest, _, _ = ingest._seed_adjuncts(policy)
    card = PublicationQuery(
        ingest.MODEL, CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    )
    request = PublicationQuery(ingest.MODEL, CommitSha(f"{11:040x}"), PublicationId(f"{11:032x}"))
    with (
        pytest.MonkeyPatch.context() as patches,
        owned_two_sources(root, policy, patches) as sources,
    ):
        index, database, targets, other, _ = sources
        queries = QualifiedQueries(IndexedQueries(index, policy.root, 100, 8 * 1024 * 1024))
        profile = queries.profile()
        query = CatalogQuery(repository_type="model", scope="archived", revision_scope="retained")
        pages = []
        managed = capture_managed(database, other, targets.policy)
        managed_reads = LocalQueries(managed.policy.config)
        # The colliding managed copy remains the representative after a newer
        # publication becomes current. Its verification differs on the original.
        _capture(managed, managed_reads, managed_reads.read_manifest(request))
        seed_publication(managed_reads, ingest.MODEL.type, ingest.MODEL.id, 13, generation=2)
        for target, source in (
            ("default", database.capture()),
            (other, managed),
        ):
            catalog = ingest._collect(source)
            generation = import_catalog(index, catalog)
            record_health(index, "available", observed_at=catalog.observed_at, target_id=target)
            record_collector_progress(
                index,
                CollectorProgress("idle", last_complete_scan=catalog.observed_at),
                target_id=target,
            )
            for kind, observe in (
                ("health", collect_storage_health),
                ("estimate", collect_verification_estimate),
            ):
                observation = observe(
                    source,
                    catalog,
                    ingest.BOUNDS,
                    deadline=time.monotonic() + 10,
                    require_nfs=False,
                )
                record_storage_observation(
                    index,
                    kind,
                    generation,
                    observation=observation,
                    product_witness=catalog.product_witness,
                    managed=catalog.managed,
                    target_id=target,
                )
            pages.append(("qualified_library", queries.library(query, ("tag", "format"))))
        pages.extend(_qualified_pages(queries, request, other, card))
        record_health(
            index,
            "unavailable",
            observed_at=catalog.observed_at,
            reason="source_unavailable",
            target_id=other,
        )
        pages.append(("qualified_library", queries.library(query, ("tag", "format"))))
        pages.append(("qualified_manifest", queries.manifest(request, target_id=other)))
    context = ExecutionContext(RunId(examples.RUN), examples.at("2026-10-20T12:00:00Z"))
    frames = [
        (
            route,
            QualifiedRead(
                schema_version=3,
                request_id=examples.PLAN,
                observation=page.observation,
                publication=page.publication,
                envelope=page.result.envelope(
                    context, completed_at=examples.at("2026-10-20T12:01:00Z")
                ),
                next_cursor=page.next_cursor,
            ),
        )
        for route, page in pages
    ]
    return profile, frames


def _target_job_result(mode: str, plan: dict[str, Any]) -> ClientRead:
    """The v3 result's transport archive identifies the saved invocation's target."""
    context = ExecutionContext(RunId(examples.RUN), examples.at("2026-10-20T12:00:00Z"))
    completed = examples.at("2026-10-20T12:01:00Z")
    if mode == "plan":
        result = ServiceResult("plan", plan)
    else:
        if mode == "sync":
            report = examples.run_report().model_copy(update={"archive_id": _SECOND_ARCHIVE})
            name = "RunResultPayload"
        elif mode == "verify":
            report = examples.verification_report().model_copy(
                update={
                    "archive_id": _SECOND_ARCHIVE,
                    "command": "verify --revision",
                    "mode": "revision",
                    "errors": (),
                    "exit_code": 0,
                    "findings": (),
                    "scope": VerificationScope(repositories=1, revisions=1),
                    "outcome": "success",
                    "verification_outcome": "clean",
                }
            )
            name = "VerificationResultPayload"
        else:
            message = f"Unreviewed target job result mode {mode}"
            raise ValueError(message)
        context = ExecutionContext(RunId(report.run_id), report.started_at)
        completed = report.completed_at
        payload = report.model_dump(mode="json") | {"report": "runs/original.json"}
        validate_payload(name, payload)
        result = ServiceResult(report.command, payload)
    return ClientRead.model_validate(
        {
            "schema_version": 1,
            "request_id": examples.PLAN,
            "archive_id": _SECOND_ARCHIVE,
            "config_fingerprint": examples.FINGERPRINT,
            "envelope": result.envelope(context, completed_at=completed).model_dump(mode="json"),
            "next_cursor": None,
        }
    )


def serialized_corpus() -> list[dict[str, Any]]:  # noqa: PLR0912,PLR0915 - explicit source factories
    """Return strictly validated original serialized values for named decoders."""
    entries: list[dict[str, Any]] = []
    serial = 0

    def add(name, value, *, route_id=None):
        nonlocal serial
        serial += 1
        suffix = "" if route_id is None else f"-{route_id}"
        entries.append(
            {
                "case_id": f"source-{serial:04d}-{name}{suffix}",
                "definition": name,
                "value": json.loads(json.dumps(value)),
            }
        )

    def model(value, *, route_id=None, represented=None):
        if isinstance(value, BaseModel):
            name = type(value).__name__
            if route_id is not None or represented is None or name not in represented:
                add(name, value.model_dump(mode="json"), route_id=route_id)
                if represented is not None:
                    represented.add(name)
            for name in type(value).model_fields:
                model(getattr(value, name), represented=represented)
        elif isinstance(value, (list, tuple)):
            for item in value:
                model(item, represented=represented)
        elif isinstance(value, dict):
            for item in value.values():
                model(item, represented=represented)

    for factory in (
        examples.manifest,
        examples.repair_manifest,
        examples.reference,
        examples.run_report,
        examples.verification_report,
        examples.prune_plan,
        examples.purge_plan,
        examples.pruned_record,
        examples.verification_catalog,
        examples.ui_asset_manifest,
        examples.ui_bootstrap,
        examples.host_status,
        examples.configuration_read,
        examples.managed_validation,
        examples.managed_assessment,
        examples.configuration_application_outcome,
    ):
        model(factory())
    model(PrunedRevision(commit_sha=examples.OTHER_SHA, logical_bytes=0, publication_generation=1))
    run = examples.run_report().model_dump(mode="json")
    recovery_fields = {
        key: value for key, value in run.items() if key not in {"repositories", "totals"}
    }
    recovery_fields["command"] = "recover --apply"
    recovery_fields["remediations"] = [
        Remediation(
            outcome="applied",
            reason="fixture",
            remedy="close_journal",
            transaction_id=examples.TRANSACTION,
        ).model_dump(mode="json")
    ]
    model(RecoveryReport.model_validate(recovery_fields))
    for value in _catalog_samples():
        model(value)
    for value in _library_samples():
        model(value)
    for value in _storage_samples():
        model(value)
    durable_samples = _durable_job_samples()
    target_samples = _target_job_samples(durable_samples)
    for value in (*durable_samples, *target_samples):
        model(value)
    header = next(value for value in durable_samples if isinstance(value, JobHeader))
    for value in job_recovery_examples(header):
        model(value)
    model(examples.storage_provider_operation())
    for authority in (JobCommand, JobState, ItemState, AttemptState):
        for value in authority:
            add(authority.__name__, TypeAdapter(authority).dump_python(value, mode="json"))
    for value in host_action_examples():
        model(value)
    model(examples.repository_card_read())
    missing_card = examples.repository_card().to_payload()
    missing_card.update(
        state="not_captured",
        captured_at=None,
        presentation_version=None,
        markdown=None,
        presentation_sha256=None,
        diagnostics=[],
    )
    model(RepositoryCardRead.model_validate(missing_card))
    model(
        Capabilities(
            api_version=1,
            credential_class="rest-writer",
            capabilities=("read", "write"),
            instance_id=examples.RUN,
            reads=True,
            operations=True,
            operation_history=True,
            mcp=False,
            maintenance_enabled=False,
            max_page_size=10000,
        )
    )
    operation = _operation()
    links = ClientLinks(
        status="/api/v1/operations/" + examples.RUN,
        result="/api/v1/operations/" + examples.RUN + "/result",
        events="/api/v1/operations/" + examples.RUN + "/events",
    )
    model(
        Acceptance(
            schema_version=1,
            request_id=examples.PLAN,
            archive_id=examples.ARCHIVE_ID,
            config_fingerprint=examples.FINGERPRINT,
            operation=operation,
            created=True,
            links=links,
        )
    )
    model(
        ClientEvents(
            operation_id=examples.RUN,
            events=(
                ClientEvent(
                    schema_version=1,
                    sequence=1,
                    at="2026-10-20T12:00:00Z",
                    kind="operation.admitted",
                    message="fixture",
                ),
            ),
            next_cursor=1,
            oldest_sequence=1,
            truncated=False,
        )
    )
    problem = ClientProblem(
        request_id=examples.RUN, code="HFMNT002", message="fixture refusal", exit_code=20
    )
    model(problem)
    add("ApiProblem", problem.model_dump(mode="json"))
    with TemporaryDirectory(prefix="hfcache-wire-corpus-") as temporary:
        payloads = _source_payloads(Path(temporary))
        payloads["OperationPayload"] = {"operation": operation.model_dump(mode="json")}
        payloads["OperationsPayload"] = {"operations": [operation.model_dump(mode="json")]}
        payloads["PlanResultPayload"] = payloads["PlanPayload"]
        for name, value in payloads.items():
            decoded = validate_payload(name, value)
            add(name, value)
            model(decoded)
        for name, value in _indexed_samples(Path(temporary)):
            if isinstance(value, BaseModel):
                model(value)
            else:
                add(name, value)
                model(validate_payload(name, value))
        profile, qualified_pages = _qualified_samples(Path(temporary))
        # Every response keeps its full independent wrapper and data. Reuse
        # standalone named definitions already represented elsewhere in the corpus.
        represented = {entry["definition"] for entry in entries}
        model(profile, route_id="qualified_read_profile", represented=represented)
        qualified_routes = {route.id: route for route in QUALIFIED_ROUTES}
        assert set(qualified_routes) == {"qualified_read_profile", *(k for k, _ in qualified_pages)}
        for key, frame in qualified_pages:
            route = qualified_routes[key]
            assert route.success is not None
            assert frame.envelope.command in route.commands
            data = frame.envelope.data
            decoded = validate_payload(route.success, data)
            validate_qualified_binding(frame, decoded)
            if route.success not in represented and type(decoded).__name__ != route.success:
                add(route.success, data)
                represented.add(route.success)
            model(decoded, represented=represented)
            model(
                ClientQualifiedRead.model_validate(frame.model_dump(mode="json")),
                route_id=key,
                represented=represented,
            )
        for capability in READ_CAPABILITIES:
            add("ReadCapability", TypeAdapter(ReadCapability).validate_python(capability))
        projection_flag = True
        add("_Projection", TypeAdapter(_Projection).validate_python(projection_flag))
        add("_SchemaOne", TypeAdapter(_SchemaOne).validate_python(1))
        context = ExecutionContext(RunId(examples.RUN), datetime(2026, 10, 20, 12, tzinfo=UTC))
        envelope = ServiceResult(
            "version", payloads["VersionPayload"], warnings=(Problem("HFWRN003", "fixture"),)
        ).envelope(context, completed_at=datetime(2026, 10, 20, 12, 1, tzinfo=UTC))
        model(envelope)
        add(
            "ClientRead",
            {
                "schema_version": 1,
                "request_id": examples.PLAN,
                "archive_id": examples.ARCHIVE_ID,
                "config_fingerprint": examples.FINGERPRINT,
                "envelope": envelope.model_dump(mode="json"),
                "next_cursor": None,
            },
        )
    for name, value in request_samples().items():
        add(name, value)

    def request_model(value):
        if isinstance(value, BaseModel):
            add(
                "Request" + type(value).__name__,
                value.model_dump(
                    mode="json", exclude_none=not isinstance(value, GuardedJobSubmission)
                ),
            )
            for field in type(value).model_fields:
                request_model(getattr(value, field))
        elif isinstance(value, (list, tuple)):
            for item in value:
                request_model(item)

    request_model(managed_request())
    request_model(ConfigPreviewReference(operation_id=examples.RUN, key="owned-preview"))
    request_model(ObserverStopRequest.model_validate({"expected": EXPECTED}).expected)
    library_requests = request_samples()
    for authority in (
        SaveLibraryEntry,
        RemoveLibraryEntry,
        SaveProductPolicy,
        LibraryInterchange,
        SaveSchedule,
        GuardedJobSubmission,
    ):
        request_model(authority.model_validate(library_requests["Request" + authority.__name__]))
    provider_submission = StorageProviderSubmission.model_validate(
        library_requests["RequestStorageProviderSubmission"]
    )
    assert provider_submission.initialize_confirmation is not None
    request_model(provider_submission.initialize_confirmation)
    add("PlanResultPayload", examples.managed_assessment().model_dump(mode="json"))
    for name, report in (
        ("RunResultPayload", examples.run_report()),
        ("VerificationResultPayload", examples.verification_report()),
    ):
        value = report.model_dump(mode="json") | {"report": "runs/original.json"}
        validate_payload(name, value)
        add(name, value)

    readiness = JobReadiness(
        schema_version=1,
        archive_id=examples.ARCHIVE_ID,
        config_fingerprint=None,
        archive=None,
        hub=False,
        control=True,
        archive_writable=False,
        verification_available=None,
    )
    add("JobReadiness", readiness.model_dump(mode="json"))
    closed = examples.intent_dispositions().entries[0]
    add(
        "PublicIntentDisposition",
        PublicIntentDisposition.model_validate(closed.projection(examples.ARCHIVE_ID)).model_dump(
            mode="json"
        ),
    )
    for disposition in (None, closed):
        add(
            "OriginalIntent",
            OriginalIntent.model_validate(
                projection(examples.ARCHIVE_ID, None, disposition)
            ).model_dump(mode="json"),
        )
    first = {}
    for entry in entries:
        first.setdefault(entry["definition"], entry["value"])
    covered_route_modes()
    context = ExecutionContext(RunId(examples.RUN), datetime(2026, 10, 20, 12, tzinfo=UTC))
    for route in ROUTES:
        if route.id in qualified_routes:
            continue
        if route.response_kind == "raw":
            assert route.success is not None
            add(route.success, first[route.success])
        elif route.response_kind == "job_acceptance":
            samples = target_samples if route.success == "TargetJobAcceptance" else durable_samples
            accepted = next(
                value
                for value in samples
                if isinstance(value, (JobAcceptance, TargetJobAcceptance))
                and value.job.command.value == route.commands[0]
            )
            add(type(accepted).__name__, accepted.model_dump(mode="json"))
        elif route.response_kind == "job_stream":
            for streamed in examples.job_event_page().events:
                model(streamed)
            model(examples.job_stream_end())
        elif route.response_kind == "acceptance":
            accepted = Acceptance(
                schema_version=1,
                request_id=examples.PLAN,
                archive_id=examples.ARCHIVE_ID,
                config_fingerprint=examples.FINGERPRINT,
                operation=_operation(route.path),
                created=True,
                links=links,
            )
            add("Acceptance", accepted.model_dump(mode="json"))
        elif route.id in {"target_jobs_result", "target_jobs_attempt_result"}:
            plan = first["PlanPayload"]
            assert isinstance(plan, dict)
            response = _target_job_result(route.mode, plan)
            add("ClientRead", response.model_dump(mode="json"))
        else:
            payload = (
                first[route.success] if route.success is not None else first["RunResultPayload"]
            )
            command = route.commands[0] if route.commands else "sync"
            assert isinstance(payload, dict)
            envelope = ServiceResult(command, payload).envelope(
                context, completed_at=datetime(2026, 10, 20, 12, 1, tzinfo=UTC)
            )
            assert isinstance(payload, dict)
            body = {
                "schema_version": 1,
                "request_id": examples.PLAN,
                "archive_id": examples.ARCHIVE_ID,
                "config_fingerprint": examples.FINGERPRINT,
                "envelope": envelope.model_dump(mode="json"),
                "next_cursor": None,
            }
            if route.response_kind == "indexed_read":
                observation = ClientIndexedRead.model_validate(
                    first["ClientIndexedRead"]
                ).observation
                response = ClientIndexedRead.model_validate(
                    {
                        "schema_version": 2,
                        "request_id": examples.PLAN,
                        "observation": observation.to_payload(),
                        "envelope": envelope.to_payload(),
                        "next_cursor": None,
                    }
                )
            else:
                response = ClientRead.model_validate(body)
            add(type(response).__name__, response.model_dump(mode="json"))
    # Selection is metadata-only; no sample's fields or values come from the IR.
    allowed = build_contracts()["definitions"].keys()
    return [entry for entry in entries if entry["definition"] in allowed]


def covered_route_modes() -> set[tuple[str, str, str]]:
    """Source-known schema modes represented; this does not claim HTTP execution."""
    defaults = {
        "ui_bootstrap",
        "job_readiness",
        "original_intent",
        "retire_intent",
        "version",
        "capabilities",
        "health",
        "host_status",
        "host_observer",
        "schedule_outcome",
        "observer_outcome",
        "host_journal",
        "schedule_validate",
        "schedule_change",
        "observer_stop",
        "config_read",
        "config_outcome",
        "config_apply",
        "inspection",
        "status",
        "repositories",
        "revisions",
        "estimate",
        "runs",
        "report",
        "reference",
        "manifest",
        "repository_card",
        "operations",
        "operation_lookup",
        "operation",
        "operation_events",
        "catalog_search",
        "catalog_facets",
        "catalog_detail",
        "catalog_variants",
        "sync",
        "prune_preview",
        "prune_apply",
        "purge_preview",
        "purge_apply",
        "recovery_preview",
        "recovery_apply",
        "quarantine_preview",
        "quarantine_apply",
        "repair",
        "initialization",
        "catalog_refresh",
        "indexed_read_profile",
        "indexed_library",
        "indexed_catalog_search",
        "indexed_catalog_facets",
        "indexed_catalog_detail",
        "indexed_catalog_variants",
        "indexed_status",
        "indexed_repositories",
        "indexed_revisions",
        "indexed_health",
        "indexed_estimate",
        "indexed_runs",
        "indexed_report",
        "indexed_reference",
        "indexed_manifest",
        "indexed_files",
        "indexed_dependencies",
        "indexed_repository_card",
        "qualified_read_profile",
        "qualified_library",
        "qualified_catalog_search",
        "qualified_catalog_facets",
        "qualified_catalog_detail",
        "qualified_catalog_variants",
        "qualified_status",
        "qualified_repositories",
        "qualified_revisions",
        "qualified_health",
        "qualified_estimate",
        "qualified_runs",
        "qualified_report",
        "qualified_reference",
        "qualified_manifest",
        "qualified_files",
        "qualified_dependencies",
        "qualified_repository_card",
        "library_entries",
        "library_entry",
        "library_save",
        "library_remove",
        "library_policy",
        "library_policy_save",
        "library_export",
        "library_import",
        "jobs_sync",
        "jobs_plan",
        "jobs_verify",
        "jobs_list",
        "jobs_lookup",
        "jobs_detail",
        "jobs_history",
        "jobs_progress",
        "jobs_events",
        "jobs_stream",
        "jobs_cancel",
        "jobs_cancel_lookup",
        "jobs_retry",
        "jobs_retry_lookup",
        "jobs_outcome",
        "target_jobs_sync",
        "target_jobs_plan",
        "target_jobs_verify",
        "target_jobs_list",
        "target_jobs_lookup",
        "target_jobs_detail",
        "target_jobs_history",
        "target_jobs_progress",
        "target_jobs_events",
        "target_jobs_stream",
        "target_jobs_cancel",
        "target_jobs_cancel_lookup",
        "target_jobs_retry",
        "target_jobs_retry_lookup",
        "target_jobs_outcome",
        "schedules_list",
        "schedules_detail",
        "schedules_save",
        "schedules_delete",
        "schedules_decisions",
        "storage_profile",
        "storage_targets",
        "storage_register",
        "storage_target",
        "storage_spec_identity",
        "storage_actions",
        "storage_edit",
        "storage_bind",
        "storage_default",
        "storage_provider_submit",
        "storage_provider_observe",
        "placement_library_entries",
        "placement_library_entry",
        "placement_library_save",
        "placement_library_remove",
        "jobs_storage",
    }
    expected = {(name, "default") for name in defaults} | {
        ("operation_result", "by_original_operation"),
        ("plan", "installed"),
        ("plan", "literal_candidate"),
        ("plan", "managed"),
        ("config_validate", "installed"),
        ("config_validate", "literal_candidate"),
        ("config_validate", "managed"),
        ("diagnostics", "read_only"),
        ("diagnostics", "probe"),
        ("verification", "new"),
        ("verification", "full"),
        ("verification", "revision"),
        ("jobs_result", "sync"),
        ("jobs_result", "plan"),
        ("jobs_result", "verify"),
        ("jobs_attempt_result", "sync"),
        ("jobs_attempt_result", "plan"),
        ("jobs_attempt_result", "verify"),
        ("target_jobs_result", "sync"),
        ("target_jobs_result", "plan"),
        ("target_jobs_result", "verify"),
        ("target_jobs_attempt_result", "sync"),
        ("target_jobs_attempt_result", "plan"),
        ("target_jobs_attempt_result", "verify"),
    }
    if {(route.id, route.mode) for route in ROUTES} != expected:
        message = "Source-known route mode oracle needs explicit review"
        raise ValueError(message)
    bodies = request_samples()
    for route in ROUTES:
        if route.request_body is not None and "Request" + route.request_body not in bodies:
            message = "Missing explicit source request mode"
            raise ValueError(message)
        if route.success not in AUTHORITIES and route.success is not None:
            message = "Missing source response authority"
            raise ValueError(message)
    return {(route.method, route.path, route.mode) for route in ROUTES}


def _original_models() -> dict[str, type[BaseModel]]:
    result = {}
    for module in (
        "hfcache.card_models",
        "hfcache.catalog_models",
        "hfcache.catalog_query_models",
        "hfcache.catalog_refresh_models",
        "hfcache.client_models",
        "hfcache.client_qualified_models",
        "hfcache.read_models",
        "hfcache.indexed_wire_models",
        "hfcache.qualified_read_models",
        "hfcache.models",
        "hfcache.manifests",
        "hfcache.reporting",
        "hfcache.wire_models",
        "hfcache.ui_models",
        "hfcache.host_models",
        "hfcache.host_actions_models",
        "hfcache.config_models",
        "hfcache.config",
        "hfcache.job_contract",
        "hfcache.library_models",
        "hfcache.job_models",
        "hfcache.job_measurements",
        "hfcache.job_observation_models",
        "hfcache.job_action_models",
        "hfcache.job_recovery_models",
        "hfcache.job_schedule_models",
        "hfcache.storage_models",
        "hfcache.storage_provider_contract",
    ):
        for value in vars(import_module(module)).values():
            if isinstance(value, type) and issubclass(value, BaseModel):
                result[value.__name__] = value
                result["Request" + value.__name__] = value
    for name, model in request_authorities().items():
        result["Request" + name] = model
        result["Request" + model.__name__] = model
    return result


def _indexed_malformed_candidates(name, value):
    """Mutate exact indexed provenance using source-known fields."""
    if isinstance(value, dict):
        if name.startswith("Indexed") and value.get("projection") is True:
            yield value | {"projection": 1}
        for field in ("manifest", "report"):
            header = value.get(field)
            if name.startswith("Indexed") and isinstance(header, dict):
                yield value | {
                    field: {key: item for key, item in header.items() if key != "schema_version"}
                }
        if name == "ReadProfile":
            yield {key: item for key, item in value.items() if key != "schema_version"}
            yield value | {"capabilities": list(reversed(value["capabilities"]))}
        if name == "ClientIndexedRead":
            yield value | {"schema_version": 1}
        if name == "IndexedManifestFilesPayload" and len(value["entries"]) > 1:
            entries = [dict(entry) for entry in value["entries"]]
            entries[0]["path"], entries[1]["path"] = "SAME.txt", "same.txt"
            entries.sort(key=lambda entry: entry["path"])
            yield value | {"entries": entries}
        if name == "IndexedArchiveUnobserved":
            yield value | {
                "storage_observation": {
                    "state": "available",
                    "reason": None,
                    "catalog_generation": 1,
                    "observed_at": "2026-11-10T12:00:00.000000Z",
                    "attempt_at": "2026-11-10T12:00:00.000000Z",
                }
            }


def _qualified_malformed_candidates(name, value):
    """Mutate bindings independently of the contract IR (INV-026)."""
    if not isinstance(value, dict):
        return
    if name in {"ClientQualifiedRead", "QualifiedReadProfile"}:
        yield value | {"schema_version": 2}
    if name == "QualifiedReadProfile":
        yield value | {"capabilities": list(reversed(value["capabilities"]))}
    if name == "PublicationLocator":
        yield value | {"tree": "published/" + value["tree"]}
        yield value | {"manifest": "../" + value["manifest"]}
    if name == "PublishedExport":
        yield value | {"subtree": "refs"}
    if name == "QualifiedObservation":
        original = next(target for target in value["targets"] if target["target_id"] == "default")
        yield value | {"targets": [original, original]}
        yield value | {"original_archive_id": _SECOND_ARCHIVE}
    if name == "QualifiedCatalogEntry" and value["placements"]:
        first = value["placements"][0]
        yield value | {"placements": [first, first]}
    if name == "QualifiedLibraryPayload" and value["rows"]:
        yield value | {"rows": [value["rows"][0] | {"members": []}]}
    if name == "QualifiedRun":
        yield value | {"run_id": "d" * 32}


def _library_malformed_candidates(name, value):
    """Mutate explicit Library format, immutability and policy constraints."""
    if isinstance(value, dict):
        if name in {"LibraryInterchange", "RequestLibraryInterchange"}:
            yield {key: item for key, item in value.items() if key != "schema_version"}
            yield value | {"schema_version": 1.0}
            if value["repositories"]:
                repository = value["repositories"][0]
                yield value | {"repositories": [repository, repository | {"revision": "other"}]}
        if name in {"VerificationConfig", "RequestVerificationConfig"}:
            yield value | {"hash_new_content": False}
        if name in {"RepairConfig", "RequestRepairConfig"}:
            yield value | {"retired_instance_grace_hours": 167}
        if name in {"ProductPolicy", "RequestProductPolicy"}:
            yield value | {"maximum_revisions": 4}
        if name == "LibraryPage" and value["entries"]:
            yield value | {"entries": [value["entries"][0]] * 101}


def _storage_malformed_candidates(name, value):
    """Source-known strict storage identities and versions, without IR synthesis."""
    if not isinstance(value, dict) or name.removeprefix("Request") not in {
        "StorageBindingView",
        "StorageHealthView",
        "StorageTargetView",
        "StorageTargetSpecIdentity",
        "StorageTargetActions",
        "StorageTargetsView",
        "StorageResourceProfileView",
        "ActualStoragePlacement",
        "PlacementLibraryEntryView",
        "PlacementLibraryPage",
        "JobStorageScopeView",
        "RegisterStorageTarget",
        "EditStorageTarget",
        "BindStorageTarget",
        "SelectDefaultStorageTarget",
        "SavePlacementLibraryEntry",
    }:
        return
    for field in (
        "target_id",
        "desired_target_id",
        "binding_id",
        "capacity_domain",
        "default_target_id",
    ):
        if field in value and value[field] is not None:
            for invalid in ("target\n", "\uff41", "a" * 65, "", "Upper", "../escape"):
                yield value | {field: invalid}
    if name in {"StorageTargetSpecIdentity", "StorageTargetActions"}:
        yield value | {"spec_digest": "A" * 64}
        yield value | {"spec_digest": "a" * 63}
    if "schema_version" in value:
        yield value | {"schema_version": 1.0}
        yield value | {"schema_version": True}
    if "original_target_id" in value:
        yield value | {"original_target_id": "second"}
    for field in (
        "version",
        "spec_version",
        "default_version",
        "expected_version",
        "expected_spec_version",
        "expected_target_version",
        "capacity_policy_version",
        "provider_policy_version",
    ):
        if field in value:
            for invalid in (True, 1.0, 9_007_199_254_740_992, -1):
                yield value | {field: invalid}
    if value.get("targets"):
        yield value | {"targets": [value["targets"][0]] * 257}
    if value.get("actual_placements"):
        yield value | {"actual_placements": [value["actual_placements"][0]] * 1025}
    yield value | {"mountpoint": "/tmp/untrusted-host-path"}


def _provider_malformed_candidates(name, value):
    """Mutate original provider result and confirmation examples."""
    if not isinstance(value, dict):
        return
    if name == "StorageProviderOperationView":
        yield value | {"completed_at": None}
        yield value | {"action": "unmount"}
    if name == "StorageProviderObservation":
        yield value | {"archive_id": None, "evidence_digest": None}
    if name in {"RequestStorageProviderSubmission", "StorageProviderSubmission"}:
        yield value | {"initialize_confirmation": None}
        confirmation = value.get("initialize_confirmation")
        if isinstance(confirmation, dict):
            for invalid in (
                {"target_id": "default"},
                {"confirm_empty_owned_root": False},
                {"spec_version": value["expected_spec_version"] + 1},
            ):
                yield value | {"initialize_confirmation": confirmation | invalid}


def _malformed_candidates(name, value):
    """Independent JSON type substitutions, without consulting the exported IR."""
    yield from _indexed_malformed_candidates(name, value)
    yield from _qualified_malformed_candidates(name, value)
    yield from _library_malformed_candidates(name, value)
    yield from _storage_malformed_candidates(name, value)
    yield from _provider_malformed_candidates(name, value)
    yield from _job_malformed_candidates(name, value)
    yield from malformed_recovery_candidates(name, value)
    if name == "ClientOperation" and isinstance(value, dict):
        # Keep this original-result invariant represented under the fixed 2k budget.
        yield value | {"transaction_ids": [None]}
    yield from (None, False, [], {})
    if isinstance(value, dict):
        for field, original in value.items():
            if original is None:
                for replacement in (False, [], {}):
                    yield value | {field: replacement}
            elif isinstance(original, list) and not original:
                yield value | {field: [None]}
                yield value | {field: [{}]}
        for field in value:
            for replacement in (None, False, [], {}):
                yield value | {field: replacement}


def _validate_original(model: type[BaseModel], value: object) -> BaseModel:
    if model.__module__ in {
        "hfcache.job_models",
        "hfcache.job_measurements",
        "hfcache.job_observation_models",
        "hfcache.job_action_models",
        "hfcache.job_recovery_models",
        "hfcache.job_schedule_models",
    }:
        return model.model_validate_json(json.dumps(value, allow_nan=False))
    return model.model_validate(value)


def _job_malformed_candidates(name, value):
    """Hand mutations target each jobs-v1 semantic hook and strict format."""
    if name in {"JobCommand", "JobState", "ItemState"}:
        yield "shell"
    if not isinstance(value, dict):
        return
    if name in {
        "JobSubmission",
        "RequestJobSubmission",
        "JobVerificationSubmission",
        "RequestJobVerificationSubmission",
        "FrozenVerificationIntent",
        "FrozenLibraryIntent",
        "JobEvent",
        "JobAcceptance",
    }:
        yield {key: member for key, member in value.items() if key != "schema_version"}
        yield value | {"schema_version": 1.0}
    if name in {"JobSubmission", "RequestJobSubmission"}:
        yield value | {"selectors": ["model:org/name@" + "a" * 40]}
    yield from _target_job_malformed_candidates(name, value)
    yield from _job_execution_malformed_candidates(name, value)
    yield from _job_observation_malformed_candidates(name, value)
    if name == "FrozenLibraryIntent":
        entry = value["entries"][0]
        yield value | {"entries": [entry, entry]}
        yield value | {
            "entries": [entry | {"repository": entry["repository"] | {"enabled": False}}]
        }
        yield value | {"managed_repositories": []}
        yield value | {"managed_repositories": list(reversed(value["managed_repositories"]))}
        yield value | {"request": value["request"] | {"selectors": ["model:other/entry"]}}
    if name == "JobPrincipal":
        yield value | {"authentication_method": "basic", "credential_class": "rest-reader"}
        yield value | {"subject": "invalid subject"}
        yield value | {"authentication_method": "bearer", "subject": "wrong-bearer-subject"}
    if name == "JobTerminalSummary":
        yield value | {"exit_code": 1}
        yield value | {"exit_code": 0.0}
        yield value | {"state": "failed", "exit_code": 0}
        yield value | {"domain_run_id": None}
        yield value | {
            "state": "cancelled",
            "domain_run_id": None,
            "exit_code": None,
            "result_digest": None,
            "report": "runs/unsupported-evidence.json",
        }
    if name == "JobHeader":
        yield value | {"state": "succeeded", "terminal": None}
        yield value | {
            "state": "queued",
            "terminal": {
                "state": "cancelled",
                "completed_at": value["created_at"],
                "domain_run_id": None,
                "exit_code": None,
                "result_digest": None,
                "report": None,
                "transaction_ids": [],
            },
        }
    if name == "JobDetail":
        item = value["items"][0]
        yield value | {"items": [item | {"ordinal": 1}]}
        yield value | {"items": [item | {"configuration": item["configuration"] | {"version": 3}}]}
        yield value | {"job": value["job"] | {"policy_version": 4}}
        yield value | {"job": value["job"] | {"command": "plan"}}
    if name == "JobHistory" and value["events"]:
        event = value["events"][0]
        yield value | {"events": [event, event]}
        yield value | {"events": [event | {"job_id": "f" * 32}]}
        yield value | {"events": [event | {"sequence": 2}, event]}
    if name == "JobAcceptance":
        yield value | {"created": True, "coalesced": True}
    if name == "JobItem":
        yield value | {"ordinal": 100}


def _target_job_malformed_candidates(name, value):
    model = name.removeprefix("Request")
    if model in {
        "TargetJobSubmission",
        "GuardedTargetJobSubmission",
        "TargetLibraryJobSubmission",
        "TargetVerificationSubmission",
        "TargetLibraryIntent",
        "TargetVerificationIntent",
        "TargetJobAcceptance",
    }:
        yield value | {"namespace": "jobs-v1"}
        yield value | {"schema_version": 1}
        yield value | {"schema_version": 2.0}
    if (
        model in {"GuardedTargetJobSubmission", "TargetLibraryJobSubmission"}
        and "expected_entries" in value
    ):
        yield value | {"expected_entries": []}
        yield value | {"expected_spec_version": 0}
        yield value | {"expected_spec_digest": "A" * 64}
        yield value | {"expected_entries": [{"selector": "model:other/repo", "version": 1}]}
    if model == "TargetJobSubmission":
        yield value | {"selectors": ["model:org/name@" + "a" * 40]}
        yield value | {"target_id": "second"}
    if model == "TargetVerificationSubmission":
        yield value | {"revision": "model:org/name@main"}
        yield value | {"publication_id": "A" * 32}
        yield value | {"target_id": "../escape"}
    if model in {"TargetLibraryIntent", "TargetVerificationIntent"}:
        yield value | {"storage_spec_version": 0}
        yield value | {"storage_snapshot_digest": "F" * 64}
    if model == "TargetLibraryIntent":
        entry = value["entries"][0]
        yield value | {"entries": [entry, entry]}
        yield value | {"managed_repositories": []}
        yield value | {"request": value["request"] | {"selectors": ["model:other/entry"]}}
    if model == "TargetVerificationIntent":
        yield value | {"request": value["request"] | {"target_id": "default"}}
    if model in {"TargetJobDetail", "NegotiatedJobDetail"}:
        yield value | {"intent": value["intent"] | {"schema_version": 1}}
        yield value | {"job": value["job"] | {"policy_version": 4}}
        yield value | {"job": value["job"] | {"command": "verify"}}
        yield value | {"items": []}
    if model == "TargetJobAcceptance":
        yield value | {"archive_id": examples.ARCHIVE_ID}
        yield value | {"storage": value["storage"] | {"job_id": "f" * 32}}
        yield value | {"created": True, "coalesced": True}


def _job_execution_malformed_candidates(name, value):
    """Worker-era public shapes retain independent exact scope/kind refusals."""
    if name in {"JobVerificationSubmission", "RequestJobVerificationSubmission"}:
        for revision in (
            "model:org/name",
            "model:org/name@main",
            "model:org/name@" + "A" * 40,
            "model:org/name@" + "a" * 39,
            "model:org/name@" + "a" * 41,
            "https://example.invalid/revision",
            "model:../name@" + "a" * 40,
        ):
            yield value | {"revision": revision}
        for mode in ("new", "full", "estimate"):
            yield value | {"mode": mode}
    if name == "FrozenVerificationIntent":
        yield value | {
            "entries": [{"version": 1, "repository": {"type": "model", "id": "org/name"}}]
        }
        yield value | {"managed_repositories": ["org/name"]}
    if name == "AdmissionEventData":
        yield value | {"command": "verify", "item_count": 1, "selected_repositories": 0}
        yield value | {"command": "verify", "item_count": 0, "selected_repositories": 1}
        yield value | {"command": "sync", "selected_repositories": 0}
    if name == "JobEvent":
        for kind in ("attempt", "phase", "outcome", "attention", "progress"):
            yield value | {"kind": kind}


def _job_observation_malformed_candidates(name, value):
    """Hand originals target exact decimal, coalesced scope and replay semantics."""
    if name == "JobMeasurement":
        yield value | {"metric": "transferred_bytes", "total": value["value"]}
        yield value | {"metric": "verification_read_bytes", "total": "0", "value": "1"}
        for invalid in (
            "18446744073709551616",
            "1\n",
            "\uff11",
            "00",
            "01",
            "-1",
            0,
            True,
            -1,
            1.5,
            "+1",
            "1.0",
            "1e3",
        ):
            yield value | {"value": invalid}
    if name == "ProgressEventData":
        yield value | {"measurements": list(reversed(value["measurements"]))}
        yield value | {"measurements": [value["measurements"][0]] * 2}
        yield value | {"measurements": []}
    if name == "JobAttemptObservation":
        yield value | {"lease_deadline": "2026-11-11T12:00:02.000000Z"}
    if name == "JobProgressSnapshot":
        yield value | {"attempt": None}
        yield value | {"items": []}
        yield value | {"items": [value["items"][0] | {"ordinal": 1}]}
        yield value | {"measurements": [value["measurements"][0] | {"item_ordinal": None}]}
        yield value | {"measurements": [value["measurements"][0] | {"item_ordinal": 1}]}
        yield value | {"attempt": value["attempt"] | {"worker_role": "verifier"}}
        yield value | {"pruned_through": value["job"]["event_sequence"] + 1}
    if name == "JobEventPage":
        yield value | {"events": list(reversed(value["events"]))}
        yield value | {"events": [value["events"][0], value["events"][0]]}
        yield value | {"events": [value["events"][1]]}
        yield value | {"events": [value["events"][0] | {"job_id": "f" * 32}]}
        yield value | {"next_after": 1}
        yield value | {"resync": "retention_gap"}
        yield value | {"history_expired": True}
        yield value | {"after": 4, "events": []}


def malformed_serialized_corpus() -> list[dict[str, Any]]:
    """At most 2,000 original-authority refusals, balanced across named models.

    This is a differential test oracle: accepted mutations are omitted rather
    than relabelled invalid. The values and substitutions never come from IR.
    """
    originals = {}
    for entry in serialized_corpus():
        originals.setdefault(entry["definition"], entry["value"])
    models = _original_models()
    candidates = {
        name: iter(_malformed_candidates(name, value)) for name, value in sorted(originals.items())
    }
    result = []
    seen = set()
    while candidates and len(result) < 2000:
        for name in tuple(candidates):
            candidate = next(candidates[name], ...)
            if candidate is ...:
                del candidates[name]
                continue
            identity = json.dumps([name, candidate], sort_keys=True)
            if identity in seen:
                continue
            seen.add(identity)
            try:
                if name in {"ReadCapability", "_Projection", "_SchemaOne", "AttemptState"}:
                    alias = {
                        "ReadCapability": ReadCapability,
                        "_Projection": _Projection,
                        "_SchemaOne": _SchemaOne,
                        "AttemptState": AttemptState,
                    }[name]
                    TypeAdapter(alias).validate_python(candidate)
                elif name in AUTHORITIES:
                    validate_payload(name, candidate)
                else:
                    _validate_original(models[name], candidate)
            except ValueError, TypeError:
                result.append(
                    {
                        "case_id": f"source-negative-{len(result) + 1:04d}-{name}",
                        "definition": name,
                        "value": candidate,
                    }
                )
                if len(result) == 2000:
                    break
    return result
