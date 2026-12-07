"""One canonical instance of every durable format, built from the models.

These back the golden fixtures in `tests/fixtures/schemas/`. Values match the
worked examples in `docs/schemas.md` wherever that document has one, so a
fixture that stops matching the published example is a real drift and not a
cosmetic one.

Kept as functions rather than module constants so a test that mutates a returned
structure cannot affect another test, and so a model whose validators reject a
value fails inside the test that asked for it.
"""

import json
import stat
from dataclasses import asdict
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Any, cast

from hfcache.api.auth import CredentialClass
from hfcache.api.basic import ProtectedAdministratorRecord
from hfcache.api.intents import IntentDisposition, IntentState
from hfcache.api.operations import OperationEvent, OperationReceipt, ResultReference
from hfcache.authority_models import (
    ImportDelegation,
    ImportInventory,
    LegacyRecord,
    SelectionIdentity,
    canonical,
    value_digest,
)
from hfcache.authority_selection import AuthorityMarker
from hfcache.authority_sources import HostAttestation, SourcePlan
from hfcache.card_models import RepositoryCardRead
from hfcache.catalog_models import (
    ModelVariant,
    PublicationObservation,
    RepositoryCard,
    RepositoryTagSnapshot,
    SourceObservation,
    VariantMember,
    variant_identity,
)
from hfcache.config import RepositoryConfig
from hfcache.config_models import (
    EDITABLE_FIELDS,
    PROTECTED_FIELDS,
    ConfigApplicationOutcome,
    ConfigRead,
    ManagedAssessment,
    ManagedValidation,
)
from hfcache.database_backup_models import BackupManifest, BackupTable, DatabaseIdentity
from hfcache.database_restore_models import RestoreOriginal, RestorePrepared
from hfcache.database_upgrade_models import UpgradeRootProposal, UpgradeServiceProposal
from hfcache.job_contract import ItemState, JobState, LibraryVersion, ProductPolicy, SyncIntent
from hfcache.job_execution import LibraryMetadataEntry, LibraryMetadataSnapshot
from hfcache.job_identity import JobCommand
from hfcache.job_measurements import JobMeasurement, ProgressEventData
from hfcache.job_models import (
    AdmissionEventData,
    AttemptEventData,
    AttentionEventData,
    FrozenLibraryIntent,
    FrozenVerificationIntent,
    JobEvent,
    JobHeader,
    JobPrincipal,
    JobSubmission,
    JobTerminalSummary,
    JobVerificationSubmission,
    OutcomeEventData,
    PhaseEventData,
)
from hfcache.job_observation_models import (
    JobAttemptObservation,
    JobEventPage,
    JobObservedItem,
    JobProgressSnapshot,
    JobStreamEnd,
)
from hfcache.job_protocol import AttemptScope, ReportAck
from hfcache.job_recovery_models import FrozenAttemptWork
from hfcache.library_models import LibraryInterchange
from hfcache.manifests import (
    DependencyObservation,
    FileEntry,
    FileProvenance,
    HashReuse,
    RepairProvenance,
    RevisionManifest,
    UpstreamIdentifiers,
    VerificationSummary,
)
from hfcache.models import (
    ArchiveSentinel,
    Checkpoint,
    Provenance,
    PrunedRevisionRecord,
    PrunePlan,
    PruneSelection,
    PurgePlan,
    Reference,
    RepairCleanup,
    RepairRetirementRecord,
    RevisionSummary,
    TransactionJournal,
    dump,
    serialize,
)
from hfcache.preflight import CHECK_ORDER
from hfcache.reporting import (
    CatalogRevision,
    CurrentRevision,
    Finding,
    FullVerificationSummary,
    OutstandingFailure,
    RepositoriesCatalog,
    RepositoryCatalogEntry,
    RepositoryRunResult,
    RepositoryVerificationEntry,
    RunReport,
    RunTotals,
    VerificationCatalog,
    VerificationReport,
    VerificationRevisionEntry,
    VerificationScope,
)
from hfcache.scheduled_client import ScheduledObservation
from hfcache.storage_models import (
    ApprovedStorageBinding,
    BoundStorageSpec,
    StorageProviderPolicy,
    storage_spec_digest,
)
from hfcache.storage_provider_contract import (
    StorageInitializationConfirmation,
    StorageProviderObservation,
    StorageProviderOperationView,
    StorageProviderRequest,
)
from hfcache.storage_provider_protocol import (
    ProviderMessage,
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
)
from hfcache.target_contract import NfsBinding, TargetSnapshot
from tests.fixtures.database_admin_examples import (
    database_root_proposal,
    database_service_proposal,
    database_source_backup_manifest,
)
from tests.fixtures.host_examples import host_status
from tests.fixtures.job_recovery_examples import job_recovery_examples
from tests.fixtures.ui_examples import ui_asset_manifest, ui_bootstrap

ARCHIVE_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
PROVIDER_INVENTORY_CONTROLLER = "11111111-1111-4111-8111-111111111111"
PROVIDER_INVENTORY_BOOT = "22222222-2222-4222-8222-222222222222"
PROVIDER_INVENTORY_AT = "2027-01-01T00:00:00.000000Z"
SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER_SHA = "fedcba9876543210fedcba9876543210fedcba98"
PUBLICATION = "9f14c0b7a2d4423fa0e6b1c8d95e3f27"
REPLACEMENT = "1a2b3c4d5e6f70819a2b3c4d5e6f7081"
TRANSACTION = "e5f60718293a4b5c6d7e8f90a1b2c3d4"
RUN = "4c1e8a55b0d24f1e9a3c7d2b6f80e114"
PLAN = "b71d0e4a3c8f42d190a6c5b3e7f18d24"
FINGERPRINT = "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90"
DIGEST = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
OTHER_DIGEST = "5f2c8a1d0b7e4936ac5182d4e7f0913b6c8d5a2f1e0b9c8d7a6f5e4d3c2b1a09"
MANIFEST_DIGEST = "7d2b6f80e1144c1e8a55b0d24f1e9a3c7d2b6f80e1144c1e8a55b0d24f1e9a3c"

REPOSITORY_ID = "organization/model-name"
TREE = f"published/repos/models/{REPOSITORY_ID}/revisions/{SHA}/{PUBLICATION}"
MANIFEST_PATH = f"published/manifests/models/{REPOSITORY_ID}/{SHA}/{PUBLICATION}.json"
REFERENCE_TREE = f"repos/models/{REPOSITORY_ID}/revisions/{SHA}/{PUBLICATION}"
REFERENCE_MANIFEST = f"manifests/models/{REPOSITORY_ID}/{SHA}/{PUBLICATION}.json"


def at(text: str) -> datetime:
    """Parse a durable timestamp for use as a model input."""
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def sentinel() -> ArchiveSentinel:
    """`docs/schemas.md` §2."""
    return ArchiveSentinel(
        archive_id=ARCHIVE_ID,
        created_at=at("2026-07-24T20:57:31.123456Z"),
        created_by=Provenance(
            application_version="1.0.0", hostname="hfcachewriter.lab.example.com"
        ),
    )


def manifest() -> RevisionManifest:
    """`docs/schemas.md` §3, extended with a second file to exercise ordering."""
    return RevisionManifest(
        application_version="1.0.0",
        commit_sha=SHA,
        dependencies=(
            DependencyObservation(
                confidence="high",
                declared=False,
                detected_id="meta-llama/Llama-3.1-8B",
                managed=False,
                source_field="base_model",
                source_file="README.md",
            ),
        ),
        download_completed_at=at("2026-07-24T20:41:02.556000Z"),
        download_started_at=at("2026-07-24T20:38:17.004000Z"),
        file_count=2,
        files=(
            FileEntry(
                path="config.json",
                provenance=FileProvenance(
                    cache_root="canonical",
                    hash_reused_from=None,
                    hashed=True,
                    source="hub_download",
                ),
                sha256=DIGEST,
                size=812,
                upstream=UpstreamIdentifiers(
                    git_oid="b6fc4c620b67d95f953a5c1c1230aaab5db5a1b0",
                    lfs_sha256=None,
                    xet_hash=None,
                ),
            ),
            FileEntry(
                path="model.safetensors",
                provenance=FileProvenance(
                    cache_root="canonical",
                    hash_reused_from=HashReuse(commit_sha=OTHER_SHA, publication_id=REPLACEMENT),
                    hashed=False,
                    source="cache_reuse",
                ),
                sha256=OTHER_DIGEST,
                size=486123092,
                upstream=UpstreamIdentifiers(
                    git_oid=None,
                    lfs_sha256=OTHER_DIGEST,
                    xet_hash=None,
                ),
            ),
        ),
        first_observed_at=at("2026-07-24T20:38:11.882000Z"),
        hub_endpoint="https://huggingface.co",
        huggingface_hub_version="1.24.0",
        publication_generation=1,
        publication_id=PUBLICATION,
        publication_mode="hardlink",
        published_at=at("2026-07-24T20:41:44.310000Z"),
        python_version="3.14.6",
        repair=None,
        repository_id=REPOSITORY_ID,
        repository_type="model",
        requested_revision="main",
        total_bytes=486123904,
        tree=TREE,
        verification=VerificationSummary(
            algorithm="sha256",
            completeness_checked=True,
            hashed_bytes=812,
            hashed_objects=1,
            outcome="verified",
            reused_digests=1,
            verified_at=at("2026-07-24T20:41:39.771000Z"),
        ),
        verified_at=at("2026-07-24T20:41:39.771000Z"),
    )


def repair_manifest() -> RevisionManifest:
    """A repair instance: same expected content, new publication id (`FS-07`)."""
    original = manifest()
    return original.model_copy(
        update={
            "publication_id": REPLACEMENT,
            "tree": TREE.replace(PUBLICATION, REPLACEMENT),
            "repair": RepairProvenance(
                reason="HFVER001 digest mismatch on model.safetensors",
                repair_of=PUBLICATION,
                repair_of_manifest=MANIFEST_PATH,
                repaired_at=at("2026-07-25T09:14:02.000000Z"),
                transaction_id=TRANSACTION,
            ),
        }
    )


def reference() -> Reference:
    """`docs/schemas.md` §4.1 — the only published-relative paths in the archive."""
    return Reference(
        commit_sha=SHA,
        manifest=REFERENCE_MANIFEST,
        publication_generation=1,
        publication_id=PUBLICATION,
        repository_id=REPOSITORY_ID,
        repository_type="model",
        tree=REFERENCE_TREE,
        updated_at=at("2026-07-24T20:41:44.902000Z"),
    )


def repositories_catalog() -> RepositoriesCatalog:
    """`docs/schemas.md` §5.1."""
    return RepositoriesCatalog(
        generated_at=at("2026-07-24T20:41:45.010000Z"),
        repositories=(
            RepositoryCatalogEntry(
                current=CurrentRevision(
                    commit_sha=SHA, publication_generation=1, publication_id=PUBLICATION
                ),
                enabled=True,
                first_published_at=at("2026-07-24T20:41:44.310000Z"),
                last_published_at=at("2026-07-24T20:41:44.310000Z"),
                last_run_status="published",
                last_seen_at=at("2026-07-24T20:41:44.310000Z"),
                managed=True,
                repository_id=REPOSITORY_ID,
                repository_type="model",
                requested_revision="main",
                revisions=(
                    CatalogRevision(
                        commit_sha=SHA,
                        file_count=2,
                        publication_generation=1,
                        publication_id=PUBLICATION,
                        published_at=at("2026-07-24T20:41:44.310000Z"),
                        total_bytes=486123904,
                        verification_state="verified",
                    ),
                ),
                upstream_state="ok",
                warnings=("HFDEP001",),
            ),
        ),
    )


def verification_catalog() -> VerificationCatalog:
    """`docs/schemas.md` §5.2."""
    return VerificationCatalog(
        generated_at=at("2026-07-24T21:10:03.400000Z"),
        last_full_verification=FullVerificationSummary(
            completed_at=at("2026-07-24T21:09:58.220000Z"),
            duration_seconds=612.4,
            outcome="clean",
            report=f"runs/20260724T205931Z-{RUN}.json",
            started_at=at("2026-07-24T20:59:45.800000Z"),
            throughput_bytes_per_second=794000000.0,
            unique_bytes=486123904,
            unique_objects=14,
        ),
        outstanding_failures=(),
        repositories=(
            RepositoryVerificationEntry(
                repository_id=REPOSITORY_ID,
                repository_type="model",
                revisions=(
                    VerificationRevisionEntry(
                        commit_sha=SHA,
                        outcome="clean",
                        publication_id=PUBLICATION,
                        verified_at=at("2026-07-24T21:09:58.220000Z"),
                    ),
                ),
            ),
        ),
    )


def degraded_verification_catalog() -> VerificationCatalog:
    """The same catalog once a finding is outstanding."""
    return verification_catalog().model_copy(
        update={
            "outstanding_failures": (
                OutstandingFailure(
                    commit_sha=SHA,
                    first_seen_at=at("2026-07-24T21:09:58.220000Z"),
                    kind="digest_mismatch",
                    path="model.safetensors",
                    publication_id=PUBLICATION,
                    repository_id=REPOSITORY_ID,
                    repository_type="model",
                ),
            )
        }
    )


def run_report() -> RunReport:
    """`docs/schemas.md` §6."""
    return RunReport(
        application_version="1.0.0",
        archive_id=ARCHIVE_ID,
        command="sync",
        completed_at=at("2026-07-24T20:41:46.002000Z"),
        config_fingerprint=FINGERPRINT,
        errors=(),
        exit_code=0,
        hostname="hfcachewriter.lab.example.com",
        huggingface_hub_version="1.24.0",
        invocation_mode="systemd",
        outcome="success",
        python_version="3.14.6",
        repositories=(
            RepositoryRunResult(
                downloaded_bytes=486123904,
                duration_seconds=207.3,
                errors=(),
                file_count=2,
                hashed_bytes=486123904,
                publication_generation=1,
                publication_id=PUBLICATION,
                pruned=None,
                repository_id=REPOSITORY_ID,
                repository_type="model",
                requested_revision="main",
                resolved_commit_sha=SHA,
                reused_bytes=0,
                status="published",
                warnings=(),
            ),
        ),
        run_id=RUN,
        started_at=at("2026-07-24T20:38:11.500000Z"),
        totals=RunTotals(
            downloaded_bytes=486123904,
            hashed_bytes=486123904,
            published_bytes=486123904,
            pruned_logical_bytes=0,
            reused_bytes=0,
            xet_cache_peak_bytes=12884901888,
        ),
        warnings=(),
    )


def verification_report() -> VerificationReport:
    """`docs/schemas.md` §7, in the failing state the example shows."""
    return VerificationReport(
        application_version="1.0.0",
        archive_id=ARCHIVE_ID,
        command="verify --full",
        completed_at=at("2026-07-24T21:09:58.220000Z"),
        config_fingerprint=FINGERPRINT,
        errors=("HFVER001",),
        exit_code=40,
        findings=(
            Finding(
                commit_sha=SHA,
                expected=DIGEST,
                kind="digest_mismatch",
                observed=OTHER_DIGEST,
                path="model.safetensors",
                publication_id=PUBLICATION,
                repository_id=REPOSITORY_ID,
                repository_type="model",
            ),
        ),
        hostname="hfcachewriter.lab.example.com",
        huggingface_hub_version="1.24.0",
        invocation_mode="interactive",
        mode="full",
        outcome="failed",
        python_version="3.14.6",
        run_id=RUN,
        scope=VerificationScope(
            repositories=2, revisions=7, unique_bytes_read=486123904, unique_objects_read=14
        ),
        started_at=at("2026-07-24T20:59:45.800000Z"),
        throughput_bytes_per_second=794000000.0,
        verification_outcome="failed",
        warnings=(),
    )


def prune_plan() -> PrunePlan:
    """`docs/schemas.md` §8: six retained, the lowest generation selected."""
    retained = tuple(
        RevisionSummary(commit_sha=sha, publication_generation=generation)
        for generation, sha in enumerate(
            (
                SHA,
                "1234567890abcdef1234567890abcdef12345678",
                "2345678901abcdef2345678901abcdef23456789",
                "3456789012abcdef3456789012abcdef3456789a",
                "456789013abcdef0456789013abcdef0456789ab",
                OTHER_SHA,
            ),
            start=1,
        )
    )
    return PrunePlan(
        cache_revisions_to_delete=(SHA,),
        current=RevisionSummary(commit_sha=OTHER_SHA, publication_generation=6),
        generated_at=at("2026-07-24T21:20:00.000000Z"),
        plan_id=PLAN,
        reason="sixth_unique_revision_published",
        repository_id=REPOSITORY_ID,
        repository_type="model",
        retained=retained,
        selected=PruneSelection(
            commit_sha=SHA,
            file_count=2,
            logical_bytes=486123904,
            manifest=MANIFEST_PATH,
            publication_generation=1,
            publication_id=PUBLICATION,
            tree=TREE,
        ),
        unique_bytes_released_estimate=486123904,
    )


def purge_plan() -> PurgePlan:
    """`docs/schemas.md` §8.1: one complete unmanaged repository."""
    selected = prune_plan().selected
    return PurgePlan(
        cache_revisions_to_delete=(selected.commit_sha,),
        current=RevisionSummary(
            commit_sha=selected.commit_sha,
            publication_generation=selected.publication_generation,
        ),
        generated_at=at("2026-08-15T21:00:00.000000Z"),
        plan_id=PLAN,
        reason="operator_requested_repository_purge",
        repository_id=REPOSITORY_ID,
        repository_type="model",
        revisions=(selected,),
        unique_bytes_released_estimate=selected.logical_bytes,
    )


def pruned_record() -> PrunedRevisionRecord:
    """`docs/schemas.md` §9.1."""
    plan = prune_plan()
    return PrunedRevisionRecord(
        commit_sha=SHA,
        file_count=2,
        logical_bytes=486123904,
        manifest_archived_at=at("2026-07-24T21:20:04.000000Z"),
        plan_id=PLAN,
        publication_generation=1,
        publication_id=PUBLICATION,
        pruned_at=at("2026-07-24T21:20:05.000000Z"),
        reason="sixth_unique_revision_published",
        repository_id=REPOSITORY_ID,
        repository_type="model",
        retained_after=plan.retained[1:],
        transaction_id=TRANSACTION,
        tree=TREE,
    )


def repair_retirement() -> RepairRetirementRecord:
    """`docs/schemas.md` §9.2."""
    return RepairRetirementRecord(
        cleanup=RepairCleanup(completed_at=None, quarantine_path=None, state="pending"),
        commit_sha=SHA,
        evidence=("HFVER001 model.safetensors",),
        grace_expires_at=at("2026-08-01T09:14:02.000000Z"),
        publication_generation=1,
        reason="HFVER001 digest mismatch on model.safetensors",
        replacement_publication_id=REPLACEMENT,
        replacement_tree=TREE.replace(PUBLICATION, REPLACEMENT),
        repository_id=REPOSITORY_ID,
        repository_type="model",
        retired_at=at("2026-07-25T09:14:02.000000Z"),
        retired_publication_id=PUBLICATION,
        retired_tree=TREE,
        transaction_id=TRANSACTION,
    )


def journal() -> TransactionJournal:
    """`docs/schemas.md` §10."""
    return TransactionJournal(
        archive_id=ARCHIVE_ID,
        checkpoints=(
            Checkpoint(
                evidence={"file_count": 2, "path": TREE},
                name="revision_tree_renamed",
                recorded_at=at("2026-07-24T20:41:44.310000Z"),
                sequence=1,
            ),
            Checkpoint(
                evidence={"path": MANIFEST_PATH, "sha256": MANIFEST_DIGEST},
                name="manifest_published",
                recorded_at=at("2026-07-24T20:41:44.610000Z"),
                sequence=2,
            ),
        ),
        commit_sha=SHA,
        completed_at=None,
        config_fingerprint=FINGERPRINT,
        created_at=at("2026-07-24T20:38:11.600000Z"),
        error=None,
        last_checkpoint_at=at("2026-07-24T20:41:44.610000Z"),
        operation="publication",
        publication_id=PUBLICATION,
        repository_id=REPOSITORY_ID,
        repository_type="model",
        run_id=RUN,
        state="open",
        transaction_id=TRANSACTION,
    )


def operation_event() -> OperationEvent:

    return OperationEvent(
        sequence=1,
        at=at("2026-10-17T12:00:00.000000Z"),
        kind="operation.admitted",
        message="Admission recorded",
    )


def operation_result_reference() -> ResultReference:

    return ResultReference(operation_id="a" * 32, sha256="b" * 64, bytes=512)


def operation_receipt() -> OperationReceipt:

    return OperationReceipt(
        operation_id="a" * 32,
        principal=CredentialClass.REST_WRITER,
        key_digest="c" * 64,
        request_digest="d" * 64,
        route="/api/v1/sync",
        archive_id=ARCHIVE_ID,
        config_fingerprint=FINGERPRINT,
        state="queued",
        created_at=at("2026-10-17T12:00:00.000000Z"),
        updated_at=at("2026-10-17T12:00:00.000000Z"),
        events=(operation_event(),),
        next_event_sequence=2,
    )


def scheduled_observation() -> ScheduledObservation:
    """Private API-014 observation schema is independent of archive formats."""
    return ScheduledObservation(
        schema_version=1,
        command="sync",
        endpoint="unix:/run/hfcache/api.sock",
        archive_id=ARCHIVE_ID,
        principal="rest-writer",
        idempotency_key="a" * 32,
        operation_id="b" * 32,
    )


def protected_administrator() -> ProtectedAdministratorRecord:
    """Independent credential schema 1; inert all-zero salt/hash, no password preimage."""
    return ProtectedAdministratorRecord(
        schema_version=1,
        subject="archive-admin",
        username="administrator",
        password_hash="$argon2id$v=19$m=65536,t=3,p=1$"
        "AAAAAAAAAAAAAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
    )


def tag_snapshot() -> RepositoryTagSnapshot:
    return RepositoryTagSnapshot(
        archive_id=ARCHIVE_ID,
        repository_type="model",
        repository_id=REPOSITORY_ID,
        tags=("coding", "project:assistant"),
        observed_at=at("2026-10-19T12:00:00.000000Z"),
        curation_fingerprint=FINGERPRINT,
    )


def publication_observation() -> PublicationObservation:
    members = (VariantMember(path="model.safetensors", size_bytes=486123092),)
    variant = ModelVariant(
        variant_id=variant_identity(members),
        format="safetensors",
        quantization_method="awq",
        bits=4,
        group_size=128,
        role="primary",
        members=members,
        total_bytes=486123092,
        completeness="complete",
        evidence="declaration",
        source_paths=("config.json",),
    )
    return PublicationObservation(
        archive_id=ARCHIVE_ID,
        repository_type="model",
        repository_id=REPOSITORY_ID,
        commit_sha=SHA,
        publication_id=PUBLICATION,
        publication_generation=1,
        manifest_path=f"published/manifests/models/{REPOSITORY_ID}/{SHA}/{PUBLICATION}.json",
        manifest_digest=sha256(dump(manifest())).hexdigest(),
        observed_at=at("2026-10-19T12:00:00.000000Z"),
        status="complete",
        sources=(
            SourceObservation(
                path="config.json",
                sha256=DIGEST,
                field="task",
                values=("text-generation",),
                evidence="declaration",
            ),
        ),
        variants=(variant,),
    )


def repository_card() -> RepositoryCard:
    """Schema18.1 absent README still binds the exact authoritative fixture manifest."""
    return RepositoryCard(
        archive_id=ARCHIVE_ID,
        repository_type="model",
        repository_id=REPOSITORY_ID,
        commit_sha=SHA,
        publication_id=PUBLICATION,
        publication_generation=1,
        manifest_path=f"published/manifests/models/{REPOSITORY_ID}/{SHA}/{PUBLICATION}.json",
        manifest_digest=sha256(dump(manifest())).hexdigest(),
        source_path=None,
        expected_source_sha256=None,
        captured_at=at("2026-10-25T12:00:00.000000Z"),
        state="absent",
        markdown=None,
        presentation_sha256=None,
        diagnostics=("readme_absent",),
    )


def repository_card_read() -> RepositoryCardRead:
    """Public projection of actual absent-README fixture authority; not a durable format."""
    return RepositoryCardRead.model_validate(repository_card().to_payload())


def configuration_read() -> ConfigRead:
    """Independent nonsecret schema1 example, never an installed configuration."""
    return ConfigRead.model_validate(
        {
            "schema_version": 1,
            "archive_id": ARCHIVE_ID,
            "base_revision": "a" * 64,
            "editable": {
                "storage": {
                    "publication_mode": "hardlink",
                    "minimum_free_space_gib": 100,
                    "minimum_free_space_percent": 10,
                    "maximum_revisions": 3,
                },
                "sync": {
                    "max_workers": 4,
                    "lock_wait_seconds": 3600,
                    "continue_on_repository_error": True,
                    "dependency_policy": "warn",
                    "stale_staging_age_hours": 24,
                },
                "verification": {"lock_wait_seconds": 86400},
                "repair": {"retired_instance_grace_hours": 168},
                "repositories": [{"type": "model", "id": REPOSITORY_ID, "tags": ["coding"]}],
            },
            "editable_fields": EDITABLE_FIELDS,
            "protected_fields": [
                {"field": field, "description": description}
                for field, description in PROTECTED_FIELDS
            ],
        }
    )


def managed_validation() -> ManagedValidation:
    return ManagedValidation(
        schema_version=1,
        archive_id=ARCHIVE_ID,
        base_revision="a" * 64,
        candidate_revision="b" * 64,
        required_selectors=(),
        valid=True,
    )


def managed_assessment() -> ManagedAssessment:
    return ManagedAssessment(
        schema_version=1,
        archive_id=ARCHIVE_ID,
        base_revision="a" * 64,
        candidate_revision="b" * 64,
        required_selectors=(),
        complete=True,
        sizing=None,
    )


def configuration_application_outcome() -> ConfigApplicationOutcome:
    return ConfigApplicationOutcome(
        schema_version=1,
        archive_id=ARCHIVE_ID,
        operation_id=RUN,
        request_digest="c" * 64,
        base_revision="a" * 64,
        candidate_revision="b" * 64,
        config_fingerprint=FINGERPRINT,
        state="confirmed",
        pending=False,
    )


def intent_dispositions() -> IntentState:
    return IntentState(
        schema_version=1,
        archive_id=ARCHIVE_ID,
        entries=(
            IntentDisposition(
                disposition_id="c" * 32,
                principal=CredentialClass.REST_WRITER,
                key_digest="a" * 64,
                state="not_admitted",
                route="/api/v1/syncs",
                request_digest="b" * 64,
                created_at=datetime(2026, 11, 3, 12, tzinfo=UTC),
                reason="permission_denied",
                review=None,
            ),
        ),
    )


def sync_intent() -> SyncIntent:
    return SyncIntent(
        namespace="jobs-v1",
        command="sync",
        authority_digest=FINGERPRINT,
        policy_version=1,
        policy=ProductPolicy(),
        entries=(
            LibraryVersion(
                version=1,
                repository=RepositoryConfig(type="model", id=REPOSITORY_ID, tags=("coding",)),
            ),
        ),
    )


def library_interchange() -> LibraryInterchange:
    return LibraryInterchange(
        schema_version=1,
        policy=ProductPolicy(),
        repositories=(RepositoryConfig(type="model", id=REPOSITORY_ID, tags=("coding",)),),
    )


def library_job_intent() -> FrozenLibraryIntent:
    selected = sync_intent()
    return FrozenLibraryIntent(
        schema_version=1,
        namespace="jobs-v1",
        command="sync",
        request=JobSubmission(
            schema_version=1, namespace="jobs-v1", selectors=(f"model:{REPOSITORY_ID}",)
        ),
        target_id="default",
        archive_id=ARCHIVE_ID,
        authority_digest=selected.authority_digest,
        policy_version=selected.policy_version,
        policy=selected.policy,
        entries=selected.entries,
        managed_repositories=(REPOSITORY_ID,),
    )


def job_admission_event() -> JobEvent:
    return JobEvent(
        schema_version=1,
        job_id=RUN,
        sequence=1,
        kind="admitted",
        at=at("2026-11-11T12:00:00Z"),
        data=AdmissionEventData(
            command=JobCommand.SYNC,
            item_count=1,
            selected_repositories=1,
            policy_version=1,
        ),
    )


def verification_job_intent() -> FrozenVerificationIntent:
    selected = sync_intent()
    return FrozenVerificationIntent(
        schema_version=1,
        namespace="jobs-v1",
        command="verify",
        request=JobVerificationSubmission(
            schema_version=1,
            namespace="jobs-v1",
            mode="revision",
            revision=f"model:{REPOSITORY_ID}@{SHA}",
        ),
        target_id="default",
        archive_id=ARCHIVE_ID,
        authority_digest=selected.authority_digest,
        policy_version=selected.policy_version,
        policy=selected.policy,
    )


def job_attempt_event() -> JobEvent:
    return JobEvent(
        schema_version=1,
        job_id=RUN,
        sequence=2,
        kind="attempt",
        at=at("2026-11-11T12:00:01Z"),
        data=AttemptEventData(
            attempt_id="e" * 32, epoch=1, worker_role="writer", domain_run_id=PLAN, action="claimed"
        ),
    )


def job_phase_event() -> JobEvent:
    return JobEvent(
        schema_version=1,
        job_id=RUN,
        sequence=3,
        kind="phase",
        at=at("2026-11-11T12:00:02Z"),
        data=PhaseEventData(
            attempt_id="e" * 32,
            epoch=1,
            item_ordinal=0,
            phase="prepared",
            commit_sha=SHA,
            publication_id=PUBLICATION,
        ),
    )


def job_outcome_event() -> JobEvent:
    summary = JobTerminalSummary(
        state="succeeded",
        completed_at=at("2026-11-11T12:01:00Z"),
        domain_run_id=PLAN,
        exit_code=0,
        result_digest=DIGEST,
        report="runs/owned-job-result.json",
        transaction_ids=(TRANSACTION,),
    )
    return JobEvent(
        schema_version=1,
        job_id=RUN,
        sequence=4,
        kind="outcome",
        at=summary.completed_at,
        data=OutcomeEventData(attempt_id="e" * 32, epoch=1, summary=summary),
    )


def job_attention_event() -> JobEvent:
    return JobEvent(
        schema_version=1,
        job_id=RUN,
        sequence=4,
        kind="attention",
        at=at("2026-11-11T12:00:03Z"),
        data=AttentionEventData(attempt_id="e" * 32, epoch=1, reason="control_lost"),
    )


def library_metadata_snapshot() -> LibraryMetadataSnapshot:
    return LibraryMetadataSnapshot(
        schema_version=1,
        observed_at=at("2026-11-11T12:00:00Z"),
        entries=(
            LibraryMetadataEntry(
                repository_type="model",
                repository_id=REPOSITORY_ID,
                version=1,
                enabled=True,
                revision="main",
                tags=("coding",),
            ),
        ),
    )


def job_report_ack() -> ReportAck:
    return ReportAck(
        schema_version=1,
        scope=AttemptScope(
            controller_id="f527c70c-6a62-4e9c-b99a-5e35a19df1f3",
            execution_id="1" * 32,
            target_id="default",
            archive_id=ARCHIVE_ID,
            job_id=RUN,
            attempt_id="e" * 32,
            epoch=1,
            worker_incarnation_id="2" * 32,
        ),
        sequence=1,
        payload_digest=DIGEST,
        control="continue",
    )


def job_progress_event() -> JobEvent:
    return JobEvent(
        schema_version=1,
        job_id=RUN,
        sequence=3,
        kind="progress",
        at=at("2026-11-11T12:00:02Z"),
        data=ProgressEventData(
            attempt_id="e" * 32,
            epoch=1,
            measurements=(
                JobMeasurement(
                    item_ordinal=0,
                    metric="transferred_bytes",
                    value="18446744073709551615",
                    total=None,
                ),
                JobMeasurement(
                    item_ordinal=0,
                    metric="verification_read_bytes",
                    value="9007199254740993",
                    total="9007199254740993",
                ),
            ),
        ),
    )


def job_progress_snapshot() -> JobProgressSnapshot:
    selected = library_job_intent()
    entry = selected.entries[0]
    progress = job_progress_event().data
    assert isinstance(progress, ProgressEventData)
    return JobProgressSnapshot(
        schema_version=1,
        archive_id=ARCHIVE_ID,
        execution_id="1" * 32,
        observed_at=at("2026-11-11T12:00:03Z"),
        job=JobHeader(
            job_id=RUN,
            command=JobCommand.SYNC,
            state=JobState.RUNNING,
            principal=JobPrincipal(
                authentication_method="bearer",
                credential_class="rest-writer",
                subject="credential-class:rest-writer",
            ),
            created_at=at("2026-11-11T12:00:00Z"),
            intent_digest=DIGEST,
            policy_version=selected.policy_version,
            item_count=1,
            event_sequence=3,
            history_expired=False,
            terminal=None,
        ),
        items=(
            JobObservedItem(
                ordinal=0,
                repository_type=entry.repository.type,
                repository_id=entry.repository.id,
                configuration_version=entry.version,
                state=ItemState.TRANSFERRING,
                commit_sha=SHA,
            ),
        ),
        attempt=JobAttemptObservation(
            attempt_id="e" * 32,
            execution_id="1" * 32,
            epoch=1,
            worker_role="writer",
            domain_run_id=PLAN,
            config_fingerprint=FINGERPRINT,
            state="running",
            last_sequence=5,
            heartbeat_at=at("2026-11-11T12:00:02.000001Z"),
            lease_deadline=at("2026-11-11T12:00:02.000002Z"),
        ),
        measurements=progress.measurements,
        pruned_through=0,
    )


def job_event_page() -> JobEventPage:
    return JobEventPage(
        schema_version=1,
        job_id=RUN,
        execution_id="1" * 32,
        after=0,
        pruned_through=0,
        latest_sequence=3,
        history_expired=False,
        events=(job_admission_event(), job_attempt_event(), job_progress_event()),
        next_after=None,
        resync=None,
    )


def job_stream_end() -> JobStreamEnd:
    return JobStreamEnd(schema_version=1, job_id=RUN, reason="duration")


def frozen_attempt_work() -> FrozenAttemptWork:
    return FrozenAttemptWork(schema_version=1, command="sync", selected_ordinals=(0,))


def job_aggregate_outcome():
    return job_recovery_examples(job_progress_snapshot().job)[1]


def job_schedules():
    return job_recovery_examples(job_progress_snapshot().job)[3]


def job_schedule_decisions():
    return job_recovery_examples(job_progress_snapshot().job)[4]


def job_cancellation_event():
    return job_recovery_examples(job_progress_snapshot().job)[5]


def job_recovery_event():
    return job_recovery_examples(job_progress_snapshot().job)[6]


def authority_source_plan() -> SourcePlan:
    """Private inert source paths; reading a descriptor never authorizes cutover."""
    return SourcePlan(
        schema_version=1,
        configuration="/owned/archive.toml",
        api_operations="/owned/operations",
    )


def authority_delegation() -> ImportDelegation:
    projection = {
        "authentication_method": "basic",
        "credential_class": "rest-writer",
        "subject": "archive-admin",
        "source_reference": "/owned/administrator.json",
        "grant": "config-write/import",
    }
    return ImportDelegation(
        schema_version=1,
        root_proposal_digest="a" * 64,
        root_guard_digest="b" * 64,
        subject="archive-admin",
        source_reference=projection["source_reference"],
        grant="config-write/import",
        identity_projection_digest=value_digest(projection),
    )


def authority_legacy_record() -> LegacyRecord:
    original = operation_receipt()
    raw = dump(original)
    return LegacyRecord(
        schema_version=1,
        family="api_operation",
        source_id="/owned/operations",
        original_id=original.operation_id,
        source_version=1,
        source_digest=sha256(raw).hexdigest(),
        byte_count=len(raw),
        raw_text=raw.decode(),
        original_state=original.state,
        outcome="unknown",
        principal_class="rest-writer",
        key_digest=original.key_digest,
        request_digest=original.request_digest,
        route=original.route,
        metadata_json="{}",
    )


def authority_import_inventory() -> ImportInventory:
    """Canonical evidence shape; its stored readiness is never live permission."""
    record = authority_legacy_record()
    plan = authority_source_plan().model_dump(mode="json")
    return ImportInventory(
        schema_version=1,
        archive_id=ARCHIVE_ID,
        records=(record,),
        configuration_json=canonical(library_interchange().model_dump(mode="json")),
        source_plan_json=canonical(plan),
        file_manifest_json="{}",
        sources_digest=value_digest(
            {"records": [record.evidence_digest()], "files": {}, "plan": plan}
        ),
        total_bytes=record.byte_count,
        ready=True,
    )


def authority_marker() -> AuthorityMarker:
    """Independent marker schema1 binds the current native schema explicitly."""
    return AuthorityMarker(
        schema_version=1,
        phase="selected",
        transition_id="a" * 32,
        selection=SelectionIdentity(
            archive_id=ARCHIVE_ID,
            controller_id="ea85f73b-8abc-408d-9bb6-243453214001",
            lock_inode="42",
            bootstrap_digest="b" * 64,
            generation="c" * 32,
            schema_version=12,
            verification_digest="d" * 64,
        ),
        restore_id=None,
        execution_id=None,
    )


def authority_host_attestation() -> HostAttestation:
    """An inert protected-export shape, without a credential or host capability."""
    return HostAttestation(
        schema_version=1,
        profile_digest="a" * 64,
        source_digest="b" * 64,
        export_digest="c" * 64,
        backup_digest="d" * 64,
        source_file="/owned/original/host-operation.json",
        backup_file="/owned/backup/host-operation.json",
        backup_reference="owned-host-backup/operation",
        attestation_digest="e" * 64,
    )


def database_backup_manifest() -> BackupManifest:
    """Inert pre-import read-schema4 metadata; verification still needs its image."""
    return BackupManifest(
        schema_version=1,
        backup_id="1" * 32,
        created_at=at("2026-11-12T00:00:00.000000Z"),
        identity=DatabaseIdentity(
            archive_id=ARCHIVE_ID,
            controller_id="11111111-2222-3333-4444-555555555555",
            lock_inode="12345",
            owner_device=None,
            bootstrap_digest="2" * 64,
            schema_version=4,
            migration_checksums=(
                "24f545774f71744375c7a6aacf6389209bc602a7d2994a7af711c0e7d4d00847",
                "e8e00ffca45ad8cef9de658ec76c2608e163630aa68f186bc64b7c28a1e5b9b9",
                "5abd4194b5d228fae1b3a96f0d2e440b77296c10a741f19c48c9dc78843e3730",
                "a2824ffd5ea495c622eab0dbc2ebb060cad6eada0661e215eeb8bf9c64d45afa",
            ),
        ),
        selection=None,
        generation=None,
        maintenance_digest=None,
        execution_id=None,
        claim_epoch=0,
        image_name="database.sqlite",
        image_sha256="3" * 64,
        image_size_bytes=4096,
        schema_digest="4" * 64,
        logical_digest="5" * 64,
        tables=(BackupTable(name="controller", row_count=1, sha256="6" * 64),),
    )


def storage_provider_policy() -> StorageProviderPolicy:
    """Inert approved client bindings; two exports share one capacity domain."""
    return StorageProviderPolicy(
        schema_version=1,
        version=1,
        managed_mount_base="/var/lib/hfcache/storage-targets",
        original_binding_id=None,
        bindings=tuple(
            ApprovedStorageBinding(
                binding_id=f"test-{number}",
                name=f"Development {number}",
                nfs=NfsBinding(
                    server="nas.example.test",
                    export=f"/archive-test-{number}",
                    mount_options=("hard", "nodev", "noexec", "nosuid", "rw"),
                ),
                capacity_domain="shared-nas",
                capacity_policy_version=1,
            )
            for number in (1, 2)
        ),
    )


def storage_provider_subdirectory_policy() -> StorageProviderPolicy:
    value = storage_provider_policy().model_dump(mode="json")
    value["version"] = 2
    value["bindings"][0].update(
        archive_subdirectory=".owned-development-archive", allow_initialization=True
    )
    return StorageProviderPolicy.model_validate(value)


def storage_provider_request(
    *, initialize: bool = False, policy: StorageProviderPolicy | None = None
) -> StorageProviderRequest:
    if policy is None:
        policy = storage_provider_subdirectory_policy() if initialize else storage_provider_policy()
    binding = policy.bindings[0]
    spec = BoundStorageSpec(
        kind="host-nfs-v1",
        binding_id=binding.binding_id,
        snapshot=TargetSnapshot(
            target_id="development-archive",
            spec_version=1,
            archive_id="2ca0c2ab-4665-4afa-ad02-bc8591f92a0d",
            provider="host-nfs-v1",
            provider_version=1,
            provider_policy_version=policy.version,
            provider_policy_digest=policy.digest,
            binding=binding.nfs,
            capacity_domain=binding.capacity_domain,
            capacity_policy_version=binding.capacity_policy_version,
        ),
    )
    confirmation = (
        StorageInitializationConfirmation(
            target_id=spec.target_id,
            spec_version=spec.spec_version,
            spec_digest=storage_spec_digest(spec),
            archive_id=spec.archive_id,
            confirm_empty_owned_root=True,
        )
        if initialize
        else None
    )
    return StorageProviderRequest(
        schema_version=1,
        operation_id="1" * 32,
        target_id=spec.target_id,
        spec_version=spec.spec_version,
        spec_digest=storage_spec_digest(spec),
        provider_policy_version=policy.version,
        provider_policy_digest=policy.digest,
        product_policy_version=1,
        product_policy=ProductPolicy(),
        publication_mode="hardlink",
        action="initialize" if initialize else "validate",
        spec=spec,
        policy=policy,
        initialize_confirmation=confirmation,
    )


def storage_provider_initialization_request() -> StorageProviderRequest:
    return storage_provider_request(initialize=True)


def storage_created_child():
    """Deterministic private creation facts; never actual initialization permission."""
    from hfcache.storage_provider_initialize import (  # noqa: PLC0415 - private fixture only
        CreatedArchiveChild,
        storage_initialization_control_mountpoint,
    )

    request = storage_provider_initialization_request()
    binding = request.policy.binding(request.spec.binding_id)
    assert binding.archive_subdirectory is not None
    return CreatedArchiveChild(
        operation_id=request.operation_id,
        request_digest=request.digest,
        target_id=request.target_id,
        archive_id=request.spec.archive_id,
        parent_mountpoint=str(storage_initialization_control_mountpoint(request)),
        parent_source=binding.nfs.server + ":" + binding.nfs.export,
        archive_subdirectory=binding.archive_subdirectory,
        creation_nonce="a" * 64,
        endpoint="192.0.2.10",
        filesystem_id="0x1234",
        parent_device=42,
        parent_inode=100,
        child_inode=101,
        child_uid=1000,
        child_gid=1000,
        child_ctime_ns=1700000000000000000,
        child_mtime_ns=1700000000000000000,
        parent_host_mount_id=10,
        parent_executor_mount_id=11,
    )


def storage_provider_launch() -> dict[str, object]:
    """Internal sandboxed launch example, never public or stopped authority."""
    return {
        "schema_version": 2,
        "uid": 1000,
        "gid": 1000,
        "interpreter": "/opt/hfcache/.venv/bin/python3.14",
        "manifest_fd": 10,
        "lock_fd": 11,
        "parent_pidfd": 12,
        "read_paths": ["/opt/hfcache/.venv", "/usr"],
        "helpers": {
            "storage_provider_protocol": {"fd": 13, "sha256": "a" * 64},
            "storage_mounts": {"fd": 14, "sha256": "b" * 64},
            "storage_provider_sandbox": {"fd": 15, "sha256": "c" * 64},
        },
    }


def storage_provider_helper_launch(
    *, policy: StorageProviderPolicy | None = None
) -> dict[str, object]:
    """Private privileged launch grammar; descriptor facts confer no authority."""
    import json  # noqa: PLC0415 - private stdlib example only

    from hfcache.storage_provider_protocol import (  # noqa: PLC0415
        decode_provider_request,
        decode_request,
        encode_request,
    )

    request = storage_provider_request(policy=policy).model_copy(update={"action": "realize"})
    raw = dump(request)
    body = json.loads(raw)
    native = decode_provider_request(raw)
    message = decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
                "operation_id": native.operation_id,
                "owner_id": "a" * 32,
                "request_digest": native.digest,
                "command": "execute",
                "request": body,
            }
        )
    )
    names = (
        "authority_guard",
        "storage_mounts",
        "storage_provider_protocol",
        "storage_provider_bootstrap",
        "storage_provider_cgroup",
        "storage_provider_helper_cgroup",
        "storage_provider_helper_filter",
        "storage_provider_nfs4_arguments",
    )
    return {
        "schema_version": 1,
        "phase": "mount-archive",
        "message_json": message.canonical_bytes.decode(),
        "bootstrap_path": "/etc/hfcache/storage-provider.json",
        "bootstrap_sha256": "a" * 64,
        "program_fd": 3,
        "program_sha256": "b" * 64,
        "stage_fd": 4,
        "pin_fd": 5,
        "donor": {"pid": 12345, "start_ticks": 101, "pidfd": 6, "lock_fd": 7},
        "target": {
            "fd": 8,
            "path": str(body["policy"]["managed_mount_base"]) + "/" + native.target_id,
            "identity": [1, 100, 0o40755, 0, 0],
            "parent_identity": [1, 50, 0o40755, 0, 0],
            "mount_id": 10,
        },
        "cgroup": "/system.slice/hfcache-storage-provider.service/helper-"
        + native.operation_id
        + "-mount-archive",
        "helpers": {
            name: {"fd": number + 9, "sha256": str(number) * 64}
            for number, name in enumerate(names)
        },
    }


def storage_provider_identity_document(
    request=None, *, owner_id="2" * 32, physical=("0x22", "10"), ready=True, inventory=None
) -> tuple[dict[str, Any], ProviderMessage]:
    """Synthetic private format data; never native custody or a publication capability."""
    request = request or storage_provider_request()
    message = decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": PROVIDER_INVENTORY_CONTROLLER,
                "operation_id": request.operation_id,
                "owner_id": owner_id,
                "request_digest": request.digest,
                "command": "execute",
                "request": request.model_dump(mode="json"),
            }
        )
    )
    native = message.request
    assert native is not None
    export = native.parent_export
    if native.archive_subdirectory is not None:
        export = export.rstrip("/") + "/" + native.archive_subdirectory
    identity = {
        "request_digest": native.digest,
        "target_id": native.target_id,
        "archive_id": native.archive_id,
        "endpoint": "192.0.2.4",
        "filesystem_id": physical[0],
        "root_inode": physical[1],
        "device": "42",
        "sentinel_sha256": "3" * 64,
        "host_mount_id": 41,
        "executor_mount_id": 41,
        "source": native.server + ":" + export,
        "mount_root": "/",
        "host_options": ["rw", "nosuid", "nodev", "noexec"],
        "host_super_options": ["rw", "vers=4.2", "hard", "proto=tcp", "sec=sys", "addr=192.0.2.4"],
        "executor_options": ["rw", "nosuid", "nodev", "noexec"],
        "executor_super_options": [
            "rw",
            "vers=4.2",
            "hard",
            "proto=tcp",
            "sec=sys",
            "addr=192.0.2.4",
        ],
    }
    policy = {
        "version": native.product_policy_version,
        "policy": json.loads(native.product_policy_bytes),
    }
    spec = request.spec.snapshot
    inventory = inventory if inventory is not None else []
    body: dict[str, Any] = {
        "schema_version": 1,
        "operation_id": native.operation_id,
        "request_digest": native.digest,
        "target_id": native.target_id,
        "spec_version": native.spec_version,
        "spec_digest": native.spec_digest,
        "provider_policy_version": native.provider_policy_version,
        "provider_policy_digest": native.provider_policy_digest,
        "capacity_domain": spec.capacity_domain,
        "capacity_policy_version": spec.capacity_policy_version,
        "validation_policy": policy,
        "validation_policy_digest": sha256(
            b"hfcache-storage-validation-policy-v1\0" + serialize(policy).encode()
        ).hexdigest(),
        "publication_mode": native.publication_mode,
        "minimum_free_space_gib": policy["policy"]["minimum_free_space_gib"],
        "minimum_free_space_percent": policy["policy"]["minimum_free_space_percent"],
        "needed_bytes": 0,
        "probe_scope_entered": True,
        "inventory": inventory,
        "inventory_digest": sha256(
            b"hfcache-storage-validation-inventory-v1\0" + serialize(inventory).encode()
        ).hexdigest(),
        "identity": identity,
        "checks": [
            {
                "name": name,
                "outcome": "pass",
                "problem_codes": [],
                "warning_codes": [],
                "blocking_code": None,
            }
            for name in CHECK_ORDER[1:12]
        ],
        "identity_current": True,
        "completed_revalidations": 3,
        "error_codes": [] if ready else ["HFDEP008"],
        "ready": ready,
    }
    evidence = serialize(body).encode()
    if not ready:
        body["checks"][-1].update(outcome="fail", problem_codes=["HFDEP008"])
        evidence = serialize(body).encode()
    receipt = decode_reply(
        encode_reply(
            {
                "schema_version": 1,
                "controller_id": PROVIDER_INVENTORY_CONTROLLER,
                "operation_id": native.operation_id,
                "owner_id": owner_id,
                "request_digest": native.digest,
                "command": "execute",
                "phase": "observed",
                "observed_at": PROVIDER_INVENTORY_AT,
                "observation": {
                    "observed_at": PROVIDER_INVENTORY_AT,
                    "status": "ready" if ready else "unavailable",
                    "archive_id": native.archive_id,
                    "evidence_digest": sha256(
                        b"hfcache-storage-validation-v1\0" + evidence
                    ).hexdigest(),
                },
                "evidence_json": evidence.decode(),
                "evidence_digest": sha256(evidence).hexdigest(),
            }
        )
    )
    return {
        "schema_version": 1,
        "receipt_json": receipt.canonical_bytes.decode(),
        "selection_digest": "4" * 64,
        "epoch_digest": "5" * 64,
        "boot_id": PROVIDER_INVENTORY_BOOT,
    }, message


def storage_provider_context_document() -> tuple[dict[str, Any], ProviderMessage]:
    _, message = storage_provider_identity_document()
    request = message.request
    assert request is not None
    facts = [
        {
            "target_id": "default",
            "archive_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            "endpoint": "192.0.2.4",
            "filesystem_id": "0x11",
            "root_inode": "9",
        }
    ]
    return {
        "schema_version": 1,
        "controller_id": PROVIDER_INVENTORY_CONTROLLER,
        "selection_digest": "4" * 64,
        "epoch_digest": "5" * 64,
        "operation_id": message.operation_id,
        "owner_id": message.owner_id,
        "request_digest": message.request_digest,
        "owners": [
            {
                "target_id": "default",
                "archive_id": facts[0]["archive_id"],
                "original": True,
                "spec_version": 2,
                "spec_digest": "a" * 64,
                "possibly_realized": True,
                "identity": {
                    "endpoint": "192.0.2.4",
                    "filesystem_id": "0x11",
                    "root_inode": "9",
                    "evidence_digest": "b" * 64,
                },
            },
            {
                "target_id": request.target_id,
                "archive_id": request.archive_id,
                "original": False,
                "spec_version": request.spec_version,
                "spec_digest": request.spec_digest,
                "possibly_realized": False,
                "identity": None,
            },
        ],
        "inventory_digest": sha256(
            b"hfcache-storage-validation-inventory-v1\0" + serialize(facts).encode()
        ).hexdigest(),
    }, message


def storage_provider_ordinary_unmount_program_v2() -> dict[str, Any]:
    # Dependency digests in the example are synthetic approval inputs apart
    # from the captured bootstrap verifier and the version-specific stage.
    from hfcache import storage_provider_helper_effect_stage as verifier  # noqa: PLC0415
    from hfcache import storage_provider_helper_ordinary_unmount_stage_v2 as stage  # noqa: PLC0415
    from hfcache.storage_provider_helper_ordinary_unmount_program import (  # noqa: PLC0415
        ORDINARY_UNMOUNT_EFFECT_STAGE_V2_SHA256,
    )

    names = (*verifier.ORDINARY_EFFECT_HELPERS, *stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE)
    base = "/opt/hfcache/storage-provider/"
    return {
        "schema_version": 2,
        "kind": stage.EFFECT_PROGRAM_KIND,
        "phase": "unmount-archive",
        "controller_id": "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
        "selection_digest": "a" * 64,
        "profile": "native",
        "backend_profile": verifier.ORDINARY_EFFECT_BACKEND,
        "libc_sha256": "b" * 64,
        "stage": {
            "path": base + stage.EFFECT_STAGE_FILENAME,
            "sha256": ORDINARY_UNMOUNT_EFFECT_STAGE_V2_SHA256,
        },
        "helpers": {
            name: {
                "path": base + name + ".py",
                "sha256": stage._VERIFIER_SHA256 if name == stage._VERIFIER_ROLE else "c" * 64,
            }
            for name in names
        },
    }


def storage_provider_failed_realization_cleanup_program(
    *, prelaunch: bool = False
) -> dict[str, Any]:
    """Example protected cleanup approval with synthetic dependency paths."""
    from hfcache import storage_provider_failed_realization_stage as stage  # noqa: PLC0415
    from hfcache import storage_provider_helper_effect_stage as verifier  # noqa: PLC0415
    from hfcache.storage_provider_failed_realization_program import (  # noqa: PLC0415
        _ORIGINAL_CLEANUP_STAGE_SHA256,
        FAILED_REALIZATION_CLEANUP_STAGE_SHA256,
    )

    names = (*verifier.ORDINARY_EFFECT_HELPERS, *stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE)
    pinned = {
        stage._RESULT_ROLE: stage._RESULT_SHA256,
        stage._GEOMETRY_ROLE: stage._GEOMETRY_SHA256,
        stage._VERIFIER_ROLE: stage._VERIFIER_SHA256,
    }
    base = "/opt/hfcache/storage-provider/"
    return {
        "schema_version": 2 if prelaunch else 1,
        "kind": stage.EFFECT_PROGRAM_KIND,
        "phase": stage.PHASE,
        "controller_id": "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
        "selection_digest": "a" * 64,
        "profile": "native",
        "backend_profile": verifier.ORDINARY_EFFECT_BACKEND,
        "libc_sha256": "b" * 64,
        "stage": {
            "path": base + stage.EFFECT_STAGE_FILENAME,
            "sha256": FAILED_REALIZATION_CLEANUP_STAGE_SHA256
            if prelaunch
            else _ORIGINAL_CLEANUP_STAGE_SHA256,
        },
        "helpers": {
            name: {"path": base + name + ".py", "sha256": pinned.get(name, "c" * 64)}
            for name in names
        },
    }


def storage_provider_failed_realization_cleanup_launch() -> dict[str, Any]:
    """Complete, inert first-realization cleanup launch under the original request."""
    from hfcache import storage_provider_failed_realization_stage as stage  # noqa: PLC0415
    from hfcache import storage_provider_helper_effect_stage as verifier  # noqa: PLC0415
    from hfcache import storage_provider_journal as journal  # noqa: PLC0415
    from hfcache import storage_provider_protocol as protocol  # noqa: PLC0415

    profile = storage_provider_failed_realization_cleanup_program()
    policy = storage_provider_policy().model_dump(mode="json")
    policy["bindings"][0]["nfs"]["mount_options"].append("vers=4.2")
    launch: dict[str, Any] = dict(
        storage_provider_helper_launch(policy=StorageProviderPolicy.model_validate(policy))
    )
    msg = json.loads(launch["message_json"])
    operation = msg["operation_id"]
    launch.update(
        phase=stage.PHASE,
        cgroup=f"/system.slice/hfcache-storage-provider.service/helper-{operation}-{stage.PHASE}",
        program_sha256=sha256(verifier._canonical(profile)).hexdigest(),
        bootstrap_sha256=sha256(b"owned bootstrap example").hexdigest(),
    )
    for name, slot in launch["helpers"].items():
        slot["sha256"] = profile["helpers"][name]["sha256"]
    underlay = [[71, 1, [253, 1], "/", "/", "xfs", "/dev/example", ["rw"], ["rw"], []]]
    underlay_digest = sha256(
        b"hfcache-helper-target-geometry-v1\0"
        + json.dumps([underlay, underlay], separators=(",", ":")).encode()
    ).hexdigest()
    retained = {
        "schema_version": 1,
        "kind": stage._RETAINED,
        "admission_digest": "1" * 64,
        "context_digest": "2" * 64,
        "mount_dispatch_digest": "3" * 64,
        "validation_event_digest": "4" * 64,
        "validation_report_digest": "5" * 64,
        "mount_id": 42,
        "underlay_geometry_digest": underlay_digest,
        "program_digest": launch["program_sha256"],
    }
    evidence = protocol._canonical(retained)
    del msg["request"]
    receipt = protocol.decode_reply(
        protocol.encode_reply(
            msg
            | {
                "phase": "running",
                "observed_at": PROVIDER_INVENTORY_AT,
                "message": stage._RETAINED,
                "evidence_json": evidence.decode(),
                "evidence_digest": sha256(evidence).hexdigest(),
            }
        )
    )
    event = {
        "admission_digest": retained["admission_digest"],
        "previous_digest": retained["validation_event_digest"],
        "sequence": 3,
        "receipt": json.loads(receipt.canonical_bytes),
    }
    extra = (*verifier._EXTRA_SOURCES, *stage._EFFECT_ONLY_ROLES, stage._VERIFIER_ROLE)
    point = launch["target"]["path"]
    request_data = json.loads(launch["message_json"])["request"]
    binding = request_data["spec"]["snapshot"]["binding"]
    local_path = PurePosixPath(point).parent
    directories = ["/", *local_path.parts[1:]]
    ancestry = [
        [name, [2049, i, 0o40755, 0, 0], 71, 0o12600000] for i, name in enumerate(directories, 1)
    ]
    launch["target"].update(mount_id=71, parent_identity=ancestry[-1][1])
    return {
        "schema_version": 1,
        "kind": stage.EFFECT_LAUNCH_KIND,
        "launch": launch,
        "extra_helpers": {
            name: {"fd": i, "sha256": profile["helpers"][name]["sha256"]}
            for i, name in enumerate(extra, 32)
        },
        "boot_id": "00000000-0000-4000-8000-000000000000",
        "intake_digest": "6" * 64,
        "epoch_digest": sha256(b"owned selected epoch").hexdigest(),
        "mounted": [
            42,
            71,
            [0, 42],
            "/",
            point,
            "nfs4",
            binding["server"] + ":" + binding["export"],
            ["rw", "nosuid", "nodev", "noexec"],
            ["rw", "hard", "vers=4.2", "proto=tcp", "sec=sys", "addr=192.0.2.1"],
            [],
        ],
        "underlay": underlay,
        "ancestry": ancestry,
        "approved_ipv4": "192.0.2.1",
        "retained_sequence": 3,
        "retained_json": receipt.canonical_bytes.decode(),
        "retained_digest": sha256(journal._canonical(event)).hexdigest(),
        **{
            field: retained[field]
            for field in (
                "admission_digest",
                "context_digest",
                "mount_dispatch_digest",
                "validation_event_digest",
                "validation_report_digest",
                "underlay_geometry_digest",
            )
        },
    }


def storage_provider_failed_realization_stopped(*, prelaunch=False):
    """Inert history for the managed target in the private inventory example."""
    from hfcache.storage_provider_inventory_codec import (  # noqa: PLC0415
        decode_execution_context,
        encode_execution_context,
    )

    request = storage_provider_request().model_copy(update={"action": "realize"})
    context_value, _ = storage_provider_context_document()
    context_value["request_digest"] = request.digest
    context = decode_execution_context(encode_execution_context(context_value))
    result, message = storage_provider_identity_document(
        request, inventory=json.loads(context.inventory_bytes)
    )
    receipt = json.loads(result["receipt_json"])
    evidence = json.loads(receipt["evidence_json"])
    del evidence["identity"]
    evidence.update(
        ready=False,
        identity_current=False,
        probe_scope_entered=False,
        completed_revalidations=0,
        checks=[],
        error_codes=["HFMNT007"],
    )
    evidence_bytes = serialize(evidence).encode()
    receipt["observation"].update(
        status="unavailable",
        archive_id=None,
        evidence_digest=sha256(b"hfcache-storage-validation-v1\0" + evidence_bytes).hexdigest(),
    )
    receipt.update(
        evidence_json=evidence_bytes.decode(), evidence_digest=sha256(evidence_bytes).hexdigest()
    )
    service = "/system.slice/hfcache-storage-provider.service"

    def role(name: str, pid: int) -> dict[str, object]:
        return {"cgroup": f"{service}/{name}", "pid": pid, "start_ticks": 40000 + pid}

    mount_id = 42
    validation = {
        "schema_version": 1,
        "kind": "storage-provider-stopped-outcome",
        "boot_id": result["boot_id"],
        "context_digest": context.digest,
        "journal_sequence": 2,
        "journal_event_digest": "2" * 64,
        "receipt_json": serialize(receipt),
        "payload": role(f"payload-{request.operation_id}-validate", 2049),
        "ordinary": {
            "mount_id": mount_id,
            "dispatch_digest": "1" * 64,
            "helper": role(f"helper-{request.operation_id}-mount-archive", 2048),
        },
    }
    if prelaunch:
        from hfcache.storage_provider_failed_realization_stopped import (  # noqa: PLC0415
            prelaunch_receipt,
        )

        receipt = json.loads(
            prelaunch_receipt(
                message, context.digest, dict(validation["ordinary"]), receipt["observed_at"]
            ).canonical_bytes
        )
        validation.update(kind="ordinary-validation-not-started", receipt_json=serialize(receipt))
        del validation["payload"]
    cleanup = {
        "mount_launch_digest": "a" * 64,
        "retained_digest": "3" * 64,
        "dispatch_digest": "4" * 64,
        "program_digest": "b" * 64,
        "launch_digest": "c" * 64,
        "underlay_geometry_digest": "d" * 64,
        "return_digest": "e" * 64,
        "fence_digest": "f" * 64,
        "helper": role(f"helper-{request.operation_id}-unmount-failed-realization", 2050),
    }
    closure = serialize(
        {
            "schema_version": 1,
            "kind": "ordinary-failed-realization-absence",
            "mount_id": mount_id,
            "validation_event_digest": validation["journal_event_digest"],
            "result": "returned-ok",
            **{
                name: cleanup[name]
                for name in ("retained_digest", "dispatch_digest", "return_digest", "fence_digest")
            },
        }
    )
    terminal = receipt | {
        "evidence_json": closure,
        "evidence_digest": sha256(closure.encode()).hexdigest(),
    }
    return (
        {
            "schema_version": 2 if prelaunch else 1,
            "kind": "storage-provider-failed-realization-stopped-outcome",
            "journal_sequence": 5,
            "journal_event_digest": "5" * 64,
            "validation_json": serialize(validation),
            "cleanup": cleanup,
            "receipt_json": serialize(terminal),
        },
        context,
        message,
    )


def storage_provider_identity_evidence() -> dict[str, Any]:
    """Canonical private identity-evidence1 example, without live authority."""
    return storage_provider_identity_document()[0]


def storage_provider_execution_context() -> dict[str, Any]:
    """Canonical private context1 example, without completeness authority."""
    return storage_provider_context_document()[0]


def storage_provider_operation() -> StorageProviderOperationView:
    request = storage_provider_request()
    return StorageProviderOperationView(
        schema_version=1,
        operation_id=request.operation_id,
        target_id=request.target_id,
        archive_id=request.spec.archive_id,
        spec_version=request.spec_version,
        spec_digest=request.spec_digest,
        provider_policy_version=request.provider_policy_version,
        provider_policy_digest=request.provider_policy_digest,
        product_policy_version=request.product_policy_version,
        publication_mode=request.publication_mode,
        action=request.action,
        state="succeeded",
        created_at=at("2026-11-16T00:00:00.000000Z"),
        started_at=at("2026-11-16T00:00:01.000000Z"),
        updated_at=at("2026-11-16T00:00:02.000000Z"),
        completed_at=at("2026-11-16T00:00:02.000000Z"),
        observation=StorageProviderObservation(
            observed_at=at("2026-11-16T00:00:02.000000Z"),
            status="ready",
            archive_id=request.spec.archive_id,
            evidence_digest="2" * 64,
        ),
    )


def database_upgrade_root_proposal() -> UpgradeRootProposal:
    """Inert grammar fixture; hashes are examples, not a qualified SQL image."""
    selection = authority_marker().selection
    assert selection is not None
    checksums = tuple(f"{number:064x}" for number in range(1, 15))
    preimage = database_backup_manifest().model_copy(
        update={
            "identity": DatabaseIdentity(
                archive_id=selection.archive_id,
                controller_id=selection.controller_id,
                lock_inode=selection.lock_inode,
                owner_device="1",
                bootstrap_digest=selection.bootstrap_digest,
                schema_version=12,
                migration_checksums=checksums[:12],
            ),
            "selection": selection,
            "generation": selection.generation,
        }
    )
    preimage = BackupManifest.model_validate_json(preimage.model_dump_json())
    return UpgradeRootProposal(
        schema_version=1,
        transition_id="e" * 32,
        server_config_digest="1" * 64,
        bootstrap_digest=selection.bootstrap_digest,
        database_directory="/owned/service/database",
        database_owner_uid=1000,
        database_owner_gid=1000,
        cutover_proposal="/owned/root/cutover.proposal.json",
        cutover_proposal_digest="2" * 64,
        initial_selection=selection,
        preimage_bundle="/owned/root/preimage",
        preimage_manifest=preimage,
        preimage_manifest_digest="3" * 64,
        target_checksums=checksums,
        final_backup="/owned/service/upgraded-backup",
        service_proposal="/owned/service/upgraded.proposal.json",
        qualification_profile_digest="4" * 64,
        root_guard_digest="5" * 64,
    )


def database_upgrade_service_proposal() -> UpgradeServiceProposal:
    root = database_upgrade_root_proposal()
    return UpgradeServiceProposal(
        schema_version=1,
        root_proposal="/owned/root/upgrade.proposal.json",
        root_proposal_digest="6" * 64,
        transition_id=root.transition_id,
        publication_id="f" * 32,
        selection=root.initial_selection.model_copy(update={"schema_version": 14}).revalidated(),
        final_backup=root.final_backup,
        final_manifest_digest="7" * 64,
        service_guard_digest="8" * 64,
    )


def database_restore_prepared() -> RestorePrepared:
    return RestorePrepared(
        schema_version=1,
        restore_id="7" * 32,
        generation="8" * 32,
        execution_id="9" * 32,
        claim_highwater=42,
        pending_jobs=1,
        selection_digest="a" * 64,
        transition_id="b" * 32,
        backup_digest="c" * 64,
        owner_device="1",
        image_sha256="d" * 64,
        originals=(
            RestoreOriginal(
                name="read-index.sqlite", device=1, inode=12345, size=4096, sha256="e" * 64
            ),
        ),
    )


EXAMPLES = {
    "storage-provider-policy": storage_provider_policy,
    "storage-provider-policy-subdirectory": storage_provider_subdirectory_policy,
    "storage-provider-request": storage_provider_request,
    "storage-provider-initialize-request": storage_provider_initialization_request,
    "storage-provider-operation": storage_provider_operation,
    "database-upgrade-root-proposal": database_upgrade_root_proposal,
    "database-upgrade-service-proposal": database_upgrade_service_proposal,
    "database-source-backup-manifest": database_source_backup_manifest,
    "database-root-proposal": database_root_proposal,
    "database-service-proposal": database_service_proposal,
    "database-backup-manifest": database_backup_manifest,
    "database-restore-prepared": database_restore_prepared,
    "authority-source-plan": authority_source_plan,
    "authority-delegation": authority_delegation,
    "authority-legacy-record": authority_legacy_record,
    "authority-import-inventory": authority_import_inventory,
    "authority-marker": authority_marker,
    "authority-host-attestation": authority_host_attestation,
    "frozen-attempt-work": frozen_attempt_work,
    "job-aggregate-outcome": job_aggregate_outcome,
    "job-schedules": job_schedules,
    "job-schedule-decisions": job_schedule_decisions,
    "job-cancellation-event": job_cancellation_event,
    "job-recovery-event": job_recovery_event,
    "job-progress-event": job_progress_event,
    "job-progress-snapshot": job_progress_snapshot,
    "job-event-page": job_event_page,
    "job-stream-end": job_stream_end,
    "library-metadata-snapshot": library_metadata_snapshot,
    "job-report-ack": job_report_ack,
    "verification-job-intent": verification_job_intent,
    "job-attempt-event": job_attempt_event,
    "job-phase-event": job_phase_event,
    "job-outcome-event": job_outcome_event,
    "job-attention-event": job_attention_event,
    "library-job-intent": library_job_intent,
    "job-admission-event": job_admission_event,
    "library-interchange": library_interchange,
    "sync-intent": sync_intent,
    "intent-dispositions": intent_dispositions,
    "host-status": host_status,
    "ui-asset-manifest": ui_asset_manifest,
    "ui-bootstrap": ui_bootstrap,
    "protected-administrator": protected_administrator,
    "repository-tag-snapshot": tag_snapshot,
    "publication-observation": publication_observation,
    "repository-card": repository_card,
    "operation-event": operation_event,
    "operation-result-reference": operation_result_reference,
    "operation-receipt": operation_receipt,
    "journal": journal,
    "manifest": manifest,
    "prune-plan": prune_plan,
    "pruned-record": pruned_record,
    "purge-plan": purge_plan,
    "reference": reference,
    "repair-manifest": repair_manifest,
    "repair-retirement": repair_retirement,
    "repositories-catalog": repositories_catalog,
    "run-report": run_report,
    "sentinel": sentinel,
    "verification-catalog": verification_catalog,
    "verification-catalog-degraded": degraded_verification_catalog,
    "verification-report": verification_report,
}
"""Every durable format, by fixture name (`docs/schemas.md` §11)."""


def rootless_runtime() -> dict[str, object]:
    """Independent deployment runtime2 golden; no installed or archive claim."""
    return {
        "schema_version": 2,
        "service_uid": 981,
        "service_gid": 981,
        "app_image": "sha256:" + "a" * 64,
        "caddy_image": "sha256:" + "b" * 64,
        "archive_mode": "manual-writer",
    }


def rootless_release_manifest() -> dict[str, object]:
    """Independent manifest2 golden with the fixed minimal source closure."""
    return rootless_runtime() | {
        "version": "0.3.2",
        "release_id": "0.3.2-manual-writer",
        "hostname": "writer.example.test",
        "source_commit": "c" * 40,
        "wheel_sha256": "d" * 64,
        "files": dict.fromkeys(
            (
                "src/hfcache/authority_guard.py",
                "scripts/install-container-release.py",
                "scripts/container-service.py",
                "scripts/hfcache-client",
                "packaging/systemd/hfcache.target",
                "packaging/containers/hfcache.target",
                "packaging/containers/hfcache-api.service",
                "packaging/containers/hfcache-caddy.service",
                "packaging/containers/hfcache-verification.service",
                "packaging/containers/hfcache-verification.socket",
                "packaging/containers/hfcache-containers.service.in",
                "packaging/containers/Caddyfile.in",
                "packaging/containers/server.toml.in",
                "packaging/containers/client.toml",
            ),
            "e" * 64,
        ),
    }


def storage_provider_fixture_plan() -> dict[str, object]:
    """ADR181 inert plan1 grammar; candidate NAS paths confer no mount proof."""
    options = ["hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2"]
    return {
        "schema_version": 1,
        "plan_id": "012345abcdef",
        "boot_id": "11111111-2222-4333-8444-555555555555",
        "backend_profile": "linux-nfs4.2-tcp-sys-v1",
        "program_profile_sha256": "a" * 64,
        "service_uid": 1000,
        "service_gid": 1000,
        "bindings": [
            {
                "server": "nas.lab.cross.solutions",
                "export": "/mnt/tank/huggingface-archive-test-" + str(index),
                "mount_options": list(options),
                "capacity_domain": "shared-test-nas",
                "capacity_policy_version": 1,
            }
            for index in (1, 2)
        ],
        "limits": {
            "max_bytes": 64 * 1024 * 1024,
            "max_files": 1024,
            "max_attempts": 32,
            "max_custody_bytes": 16 * 1024 * 1024,
        },
    }


def storage_provider_fixture_export_probe_plan() -> dict[str, Any]:
    """Inert plan4 data for a single direct-export diagnostic."""
    plan = cast("dict[str, Any]", storage_provider_fixture_plan())
    binding = plan["bindings"][0]
    binding.update(
        export="/mnt/tank/huggingface-archive-test-1/read-only-test",
        capacity_domain="nas-lab-tank-test-shared",
    )
    plan["limits"].update(max_bytes=1, max_attempts=1)
    plan.update(
        schema_version=4,
        payload_artifact_sha256="b" * 64,
        bindings=[binding],
        export_probe={
            "server_ipv4": "192.0.2.45",
            "client_ipv4": "192.0.2.55",
            "server_fsid": "nfs4:00000000000000ab:00000000000000cd",
            "root_inode": 9876,
        },
    )
    return plan


def storage_provider_fixture_admission() -> dict[str, Any]:
    """Private admission1 data; no current plan, lease or admission capability."""
    from hfcache.storage_provider_fixture_journal import (  # noqa: PLC0415 - data only
        ATTEMPT_RESERVATION,
        MAX_EVENT_BYTES,
        MAX_EVENTS,
    )

    return {
        "schema_version": 1,
        "kind": "operator-fixture-admission",
        "plan_id": "0123456789ab",
        "plan_sha256": "a" * 64,
        "program_profile_sha256": "b" * 64,
        "boot_id": "33333333-3333-4333-8333-333333333333",
        "attempt_id": "1" * 32,
        "binding_index": 0,
        "binding": {
            "server": "nas.lab.cross.solutions",
            "export": "/mnt/tank/huggingface-archive-test-1",
            "mount_options": ["hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2"],
            "capacity_domain": "development-nas",
            "capacity_policy_version": 1,
        },
        "target": "/run/hfcache-stage3-fixture-0123456789ab/managed/binding-0",
        "child_name": ".hfcache-stage3-0123456789ab-" + "2" * 32,
        "archive_id": "44444444-4444-4444-8444-444444444444",
        "owner": {"pid": 101, "start_ticks": 202},
        "lease": {
            "device": 1,
            "inode": 2,
            "mode": stat.S_IFREG | 0o600,
            "uid": 1000,
            "gid": 1000,
            "nlink": 1,
            "descriptor": 9,
            "fdinfo_sha256": "c" * 64,
            "parent_identity": [1, 3, stat.S_IFDIR | 0o700, 0, 0],
        },
        "event_limit": MAX_EVENTS,
        "event_bytes": MAX_EVENT_BYTES,
        "reservation_bytes": ATTEMPT_RESERVATION,
    }


def storage_provider_fixture_event() -> dict[str, Any]:
    """Private event1 data; a phase never proves dispatch, stop or reconciliation."""
    from hfcache.storage_provider_fixture_journal import (  # noqa: PLC0415 - data only
        FixtureAction,
        FixturePhase,
        FixturePhaseFacts,
        decode_fixture_admission,
        encode_fixture_admission,
    )

    admission = decode_fixture_admission(
        encode_fixture_admission(storage_provider_fixture_admission())
    )
    return {
        "schema_version": 1,
        "kind": "operator-fixture-event",
        "attempt_id": admission.attempt_id,
        "sequence": 1,
        "previous_sha256": admission.digest,
        "facts": asdict(FixturePhaseFacts(FixturePhase.PLANNED, FixtureAction.MOUNT, 1)),
    }


def storage_provider_fixture_helper_outcome() -> dict[str, object]:
    return {
        "admission_sha256": "3333333333333333333333333333333333333333333333333333333333333333",
        "attempt_id": "11111111111111111111111111111111",
        "binding_index": 0,
        "errno": None,
        "kind": "operator-fixture-helper-outcome",
        "launch_sha256": "4444444444444444444444444444444444444444444444444444444444444444",
        "mounted_root_fd": 23,
        "phase": "mount-export",
        "plan_id": "012345abcdef",
        "plan_sha256": "2222222222222222222222222222222222222222222222222222222222222222",
        "schema_version": 1,
        "status": "returned-ok",
    }


def storage_provider_fixture_helper_prepared_address() -> dict[str, object]:
    return {
        "admission_sha256": "3333333333333333333333333333333333333333333333333333333333333333",
        "attempt_id": "11111111111111111111111111111111",
        "binding_index": 0,
        "kind": "operator-fixture-helper-prepared-address",
        "launch_sha256": "4444444444444444444444444444444444444444444444444444444444444444",
        "phase": "mount-export",
        "plan_id": "012345abcdef",
        "plan_sha256": "2222222222222222222222222222222222222222222222222222222222222222",
        "prepared_ipv4": "192.0.2.12",
        "schema_version": 1,
    }


def storage_provider_fixture_program() -> dict[str, Any]:
    """Private profile1 data, never protected plan, source custody or program grant."""
    from hfcache.storage_provider_fixture_program import (  # noqa: PLC0415 - data only
        FIXTURE_BACKEND_PROFILE,
        FIXTURE_HELPERS,
    )

    return {
        "schema_version": 1,
        "backend_profile": FIXTURE_BACKEND_PROFILE,
        "libc_sha256": "b" * 64,
        "stage_sha256": "a" * 64,
        "helpers": {name: sha256(name.encode()).hexdigest() for name in FIXTURE_HELPERS},
    }


def storage_provider_fixture_export_mkdir() -> dict[str, Any]:
    """Captured writer syscall on a synthetic export, without archive identity."""
    return {
        "schema_version": 1,
        "kind": "operator-fixture-export-mkdir",
        "admission_sha256": "c6aedde53223a6da7de6b127104b3ec0716003dcb9d69c82905f4d65acc09ecf",
        "control_capture_sha256": (
            "c7f0246254aac4d2f8e3e001a5d440f1a60e5dc3a6759d5bf97258ebf607323a"
        ),
        "source": "nas.lab.cross.solutions:/mnt/tank/huggingface-archive-test-1/read-only-test",
        "server_ipv4": "192.0.2.45",
        "client_ipv4": "192.0.2.55",
        "server_fsid": "nfs4:000000000000abcd:000000000000def0",
        "parent_identity": [42, 9876, stat.S_IFDIR | 0o755, 1000, 1000, 42],
        "child_identity": None,
        "child_name": ".hfcache-stage3-012345abcdef-" + "2" * 32,
        "syscall": "mkdirat",
        "mode": 0o750,
        "return_value": -1,
        "errno": 30,
        "absent_before": True,
        "absent_after": True,
    }


def storage_provider_fixture_wrong_sentinel() -> dict[str, Any]:
    """Closed inert negative evidence with a single deterministically changed UUID bit."""
    return {
        "schema_version": 1,
        "kind": "operator-fixture-wrong-sentinel-refusal",
        "archive_id": "836c0a87-2f37-4984-a23c-a59958b48819",
        "expected_archive_id": "836c0a87-2f37-4984-a23c-a59958b48818",
        "sentinel_sha256_before": "a" * 64,
        "sentinel_sha256_after": "a" * 64,
        "refusal_code": "HFMNT007",
        "skipped_writable_checks": [
            "directory_writability",
            "hardlink_capability",
            "atomic_directory_rename",
            "reference_replacement",
        ],
    }


def storage_provider_fixture_launch() -> dict[str, Any]:
    """Closed fixture launch1 facts only; FD numbers grant no actual custody."""
    import json  # noqa: PLC0415 - deterministic inert fixture construction

    from hfcache.storage_provider_fixture_journal import encode_fixture_admission  # noqa: PLC0415
    from hfcache.storage_provider_fixture_program import FIXTURE_HELPERS  # noqa: PLC0415

    body = storage_provider_fixture_admission()
    admission = encode_fixture_admission(body)
    flags = 0o12600000  # Linux O_PATH|DIRECTORY|NOFOLLOW|CLOEXEC parent facts.
    mode = stat.S_IFDIR | 0o755
    names = [
        "/",
        "/run",
        "/run/hfcache-stage3-fixture-0123456789ab",
        "/run/hfcache-stage3-fixture-0123456789ab/managed",
    ]
    ancestry = [
        {
            "name": name.rsplit("/", 1)[-1] or "/",
            "identity": [1, index + 10, mode, 0, 0],
            "mount_id": 10,
            "flags": flags,
        }
        for index, name in enumerate(names)
    ]
    target = {
        "name": "binding-0",
        "identity": [1, 14, mode, 0, 0],
        "mount_id": 10,
        "flags": flags,
    }
    mount = {
        "mount_id": 10,
        "parent_id": 9,
        "device": [0, 1],
        "root": "/",
        "mount_point": "/",
        "filesystem_type": "ext4",
        "source": "/dev/vda1",
        "options": ["rw"],
        "super_options": ["rw"],
        "optional_fields": [],
    }
    record = (10, 9, [0, 1], "/", "/", "ext4", "/dev/vda1", ["rw"], ["rw"], [])
    geometry = sha256(
        b"hfcache-fixture-target-geometry-v1\0"
        + json.dumps([[record], [record]], separators=(",", ":")).encode()
    ).hexdigest()
    admission_digest = json.loads(admission)["sha256"]
    facts = {
        "plan_id": body["plan_id"],
        "plan_sha256": body["plan_sha256"],
        "attempt_id": body["attempt_id"],
        "admission_sha256": admission_digest,
        "binding_index": body["binding_index"],
        "mountpoint": body["target"],
        "managed_base": names[-1],
        "ancestry": ancestry,
        "target": target,
        "target_metadata": [1, 14, mode, 0, 0, 2, 4096, 1, 1],
        "host_mount": mount,
        "executor_mount": dict(mount),
        "geometry_digest": geometry,
        "process_root_identity": [1, 10, mode, 0, 0, 10],
    }
    return {
        "schema_version": 1,
        "kind": "operator-fixture-helper-launch",
        "phase": "mount-export",
        "admission_json": admission.decode(),
        "plan_fd": 29,
        "plan_sha256": body["plan_sha256"],
        "program_fd": 30,
        "program_sha256": body["program_profile_sha256"],
        "stage_fd": 31,
        "pin_fd": 24,
        "donor": {"pid": 101, "start_ticks": 202, "pidfd": 23, "lock_fd": 9},
        "target": {"fd": 25, "facts": facts},
        "cgroup": (
            f"/system.slice/hfcache-storage-provider-test-{body['plan_id']}.service/"
            f"fixture-{body['attempt_id']}-mount-export"
        ),
        "helpers": {
            name: {"fd": index + 40, "sha256": sha256(name.encode()).hexdigest()}
            for index, name in enumerate(FIXTURE_HELPERS)
        },
    }


def storage_provider_fixture_launch_unmount() -> dict[str, Any]:
    """Inert fixture launch2 cleanup projection; no live claim/drain authority."""
    import json  # noqa: PLC0415 - deterministic inert fixture construction

    row = storage_provider_fixture_launch()
    original = json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    body = json.loads(row["admission_json"])["body"]
    scope = {name: body[name] for name in ("plan_id", "plan_sha256", "attempt_id", "binding_index")}
    scope.update(
        admission_sha256=row["target"]["facts"]["admission_sha256"],
        launch_sha256=sha256(original + b"\n").hexdigest(),
        phase="mount-export",
    )
    execution_id = "3" * 32
    row.update(schema_version=2, phase="unmount-export")
    row["cgroup"] = row["cgroup"].removesuffix("mount-export") + "unmount-export-" + execution_id
    row["unmount"] = {
        "scope": scope,
        "capture_sha256": "c" * 64,
        "execution_id": execution_id,
        "prepared_ipv4": "192.0.2.45",
        "mount": {
            "mount_id": 20,
            "parent_id": 10,
            "device": [0, 2],
            "root": "/",
            "mount_point": body["target"],
            "filesystem_type": "nfs4",
            "source": body["binding"]["server"] + ":" + body["binding"]["export"],
            "options": ["rw", "nosuid", "nodev", "noexec"],
            "super_options": ["rw", "vers=4.2", "hard", "proto=tcp", "addr=192.0.2.45"],
            "optional_fields": [],
        },
        "root": {"flags": 0o12200000, "mount_id": 20, "inode": 300},
    }
    return row


def storage_provider_fixture_launch_reconciled() -> dict[str, Any]:
    """Inert launch3 reconciliation facts; no captured root or actual ticket."""
    row = storage_provider_fixture_launch_unmount()
    row["schema_version"] = 3
    cleanup = row["unmount"]
    del cleanup["capture_sha256"]
    cleanup.update(resource_kind="reconciled-mount", custody_sha256="d" * 64, root=None)
    row["cgroup"] = row["cgroup"].removesuffix(cleanup["execution_id"]) + "4" * 32
    cleanup["execution_id"] = "4" * 32
    return row


def storage_provider_fixture_mounted_capture() -> dict[str, object]:
    return {
        "child_fdinfo": {"flags": 2818048, "inode": 9876, "mount_id": 42},
        "host_mountinfo_sha256": "7777777777777777777777777777777777777777777777777777777777777777",
        "kind": "operator-fixture-mounted-capture",
        "mount": {
            "device": [0, 42],
            "filesystem_type": "nfs4",
            "mount_id": 42,
            "mount_point": "/run/hfcache-stage3-fixture-012345abcdef/managed/binding-0",
            "optional_fields": [],
            "options": ["rw", "nosuid", "nodev", "noexec"],
            "parent_id": 1,
            "root": "/",
            "source": "nas.example.test:/approved/export",
            "super_options": [
                "rw",
                "vers=4.2",
                "hard",
                "proto=tcp",
                "port=2049",
                "sec=sys",
                "addr=192.0.2.12",
            ],
        },
        "outcome_sha256": "6666666666666666666666666666666666666666666666666666666666666666",
        "parent_fdinfo": {"flags": 2686976, "inode": 9876, "mount_id": 42},
        "parent_mountinfo_sha256": "7777777777777777777777777777777777777777777777777777777777777777",  # noqa: E501 - fixed SHA256 fixture bytes
        "prepared_ipv4": "192.0.2.12",
        "prepared_sha256": "5555555555555555555555555555555555555555555555555555555555555555",
        "process": {"pid": 12345, "start_ticks": 700},
        "root_descriptor": 34,
        "schema_version": 1,
        "scope": {
            "admission_sha256": "3333333333333333333333333333333333333333333333333333333333333333",
            "attempt_id": "11111111111111111111111111111111",
            "binding_index": 0,
            "launch_sha256": "4444444444444444444444444444444444444444444444444444444444444444",
            "phase": "mount-export",
            "plan_id": "012345abcdef",
            "plan_sha256": "2222222222222222222222222222222222222222222222222222222222222222",
        },
    }


def storage_provider_fixture_helper_fence() -> dict[str, Any]:
    """Inert fence1 data; no native helper, joined process or stopped proof."""
    return {
        "schema_version": 1,
        "kind": "operator-fixture-helper-fence",
        "scope": {
            "plan_id": "012345abcdef",
            "plan_sha256": "a" * 64,
            "attempt_id": "b" * 32,
            "admission_sha256": "c" * 64,
            "launch_sha256": "d" * 64,
            "binding_index": 0,
            "phase": "mount-export",
        },
        "process": {"pid": 1234, "start_ticks": 5678},
        "cohort": {
            "path": "/system.slice/hfcache-storage-provider-test-012345abcdef.service/fixture-"
            + "b" * 32
            + "-mount-export",
            "identity": [1, 2, stat.S_IFDIR | 0o700, 0, 0],
            "parent_identity": [1, 3, stat.S_IFDIR | 0o755, 0, 0],
        },
        "returncode": -9,
        "ready_eof": True,
        "result_eof": True,
    }


def storage_provider_fixture_resource_reconciliation() -> dict[str, object]:
    return {
        "schema_version": 1,
        "kind": "operator-fixture-resource-reconciliation",
        "scope": {
            "admission_sha256": "3333333333333333333333333333333333333333333333333333333333333333",
            "attempt_id": "11111111111111111111111111111111",
            "binding_index": 0,
            "launch_sha256": "4444444444444444444444444444444444444444444444444444444444444444",
            "phase": "mount-export",
            "plan_id": "012345abcdef",
            "plan_sha256": "2222222222222222222222222222222222222222222222222222222222222222",
        },
        "prepared_sha256": "fb8f2d7e7b89a5a3af7c2fb220616a1ef89dd7a258d5e3129dd796e25cc4c9f3",
        "prepared_ipv4": "192.0.2.12",
        "outcome": {
            "status": "returned-ok",
            "errno": None,
            "mounted_root_fd": None,
            "sha256": "e8d6da33ef8d99d6429fd01e5a5b0eccc3c58f70914f08bd6b4973f7745a2e8c",
        },
        "process": {"pid": 12345, "start_ticks": 700},
        "cohort": "/unit-only/fixture",
        "state": "bound",
        "underlay": {"flags": 2818048, "mount_id": 3, "inode": 1234},
        "mount": {
            "device": [0, 42],
            "filesystem_type": "nfs4",
            "mount_id": 42,
            "mount_point": "/run/hfcache-stage3-fixture-012345abcdef/managed/binding-0",
            "optional_fields": [],
            "options": ["rw", "nosuid", "nodev", "noexec"],
            "parent_id": 1,
            "root": "/",
            "source": "nas.example.test:/approved/export",
            "super_options": [
                "rw",
                "vers=4.2",
                "hard",
                "proto=tcp",
                "port=2049",
                "sec=sys",
                "addr=192.0.2.12",
            ],
        },
        "host_mountinfo_sha256": "7777777777777777777777777777777777777777777777777777777777777777",
        "parent_mountinfo_sha256": "7777777777777777777777777777777777777777777777777777777777777777",  # noqa: E501 - fixed SHA256 fixture bytes
    }


def storage_provider_fixture_resource_drain() -> dict[str, object]:
    return {
        "schema_version": 1,
        "kind": "operator-fixture-resource-drain",
        "scope": {
            "admission_sha256": "3333333333333333333333333333333333333333333333333333333333333333",
            "attempt_id": "11111111111111111111111111111111",
            "binding_index": 0,
            "launch_sha256": "4444444444444444444444444444444444444444444444444444444444444444",
            "phase": "mount-export",
            "plan_id": "012345abcdef",
            "plan_sha256": "2222222222222222222222222222222222222222222222222222222222222222",
        },
        "capture_sha256": "738440fb56af5ab782dc9cc72e465cdc1820d44ec4e25d3cc2b5554e1cd38347",
        "process": {"pid": 12345, "start_ticks": 700},
        "cohort": "/unit-only/fixture",
        "root": {"flags": 2686976, "inode": 9876, "mount_id": 42},
        "underlay": {"flags": 2818048, "inode": 1234, "mount_id": 3},
    }


def storage_provider_fixture_resource_absence() -> dict[str, object]:
    return {
        "schema_version": 1,
        "kind": "operator-fixture-resource-absence",
        "scope": {
            "admission_sha256": "3333333333333333333333333333333333333333333333333333333333333333",
            "attempt_id": "11111111111111111111111111111111",
            "binding_index": 0,
            "launch_sha256": "4444444444444444444444444444444444444444444444444444444444444444",
            "phase": "mount-export",
            "plan_id": "012345abcdef",
            "plan_sha256": "2222222222222222222222222222222222222222222222222222222222222222",
        },
        "custody_kind": "reconciled-mount",
        "custody_sha256": "a16ca77f85d19674186865ebb77011f3a78896b9d3acbd183175073828c192c0",
        "cleanup_scope": {
            "admission_sha256": "3333333333333333333333333333333333333333333333333333333333333333",
            "attempt_id": "11111111111111111111111111111111",
            "binding_index": 0,
            "launch_sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
            "phase": "unmount-export",
            "plan_id": "012345abcdef",
            "plan_sha256": "2222222222222222222222222222222222222222222222222222222222222222",
        },
        "execution_id": "99999999999999999999999999999999",
        "prepared_ipv4": "192.0.2.12",
        "outcome": None,
        "process": {"pid": 456, "start_ticks": 8765},
        "cohort": "/unit-only/cleanup",
        "underlay": {"flags": 2818048, "inode": 1234, "mount_id": 3},
        "host_mountinfo_sha256": "8888888888888888888888888888888888888888888888888888888888888888",
        "parent_mountinfo_sha256": "8888888888888888888888888888888888888888888888888888888888888888",  # noqa: E501 - fixed SHA256 fixture bytes
    }


def storage_provider_execution_intake() -> dict[str, Any]:
    """Private intake2 data, without live controller or native qualification."""
    from hfcache.storage_provider_inventory_codec import (  # noqa: PLC0415 - additive private factory
        encode_execution_context,
    )

    context, message = storage_provider_context_document()
    return {
        "schema_version": 2,
        "message_json": message.canonical_bytes.decode(),
        "context_json": encode_execution_context(context).decode(),
    }


def storage_provider_fixture_recovery_approval() -> dict[str, object]:
    """Closed recovery approval1 data; no native transfer/freeze authority."""
    return {
        "schema_version": 1,
        "kind": "operator-fixture-recovery-approval",
        "plan_id": "012345abcdef",
        "recovery_id": "a" * 32,
        "plan_sha256": "1" * 64,
        "capture_sha256": "2" * 64,
        "attempt_id": "b" * 32,
        "admission_sha256": "3" * 64,
        "old_pid": 1234,
        "old_start_ticks": 5678,
        "program_sha256": "4" * 64,
        "libc_sha256": "5" * 64,
    }


def storage_provider_fixture_recovery_event() -> dict[str, Any]:
    """Private ledger1 facts including the complete bounded prepared frame."""
    from hfcache.storage_provider_fixture_recovery_stage import (  # noqa: PLC0415 - inert grammar
        encode_recovery_prepared,
    )

    old = {
        "plan_id": "012345abcdef",
        "plan_sha256": "1" * 64,
        "attempt_id": "b" * 32,
        "admission_sha256": "3" * 64,
        "launch_sha256": "6" * 64,
        "binding_index": 0,
        "phase": "mount-export",
    }
    scope = {
        "old_scope": old,
        "recovery_id": "a" * 32,
        "execution_id": "c" * 32,
        "cleanup_number": 2,
    }
    frame = encode_recovery_prepared(scope, "7" * 64, "192.0.2.10")
    return {
        "schema_version": 1,
        "kind": "operator-fixture-recovery-event",
        "recovery_id": "a" * 32,
        "approval_sha256": "8" * 64,
        "old_scope": old,
        "sequence": 2,
        "previous_sha256": "9" * 64,
        "phase": "prepared",
        "facts": {
            "scope": scope,
            "prepared_sha256": sha256(frame).hexdigest(),
            "prepared_frame_hex": frame.hex(),
            "process": {"pid": 2345, "start_ticks": 6789},
            "cohort": "/system.slice/hfcache-storage-provider-test-012345abcdef.service/recovery-"
            + "a" * 32
            + "-"
            + "c" * 32,
            "cohort_identity": [28, 123, stat.S_IFDIR | 0o700, 0, 0],
            "parent_identity": [28, 456, stat.S_IFDIR | 0o755, 0, 0],
            "program_sha256": "4" * 64,
            "launch_sha256": "7" * 64,
        },
    }


def storage_provider_fixture_recovery_absence() -> dict[str, Any]:
    """Distinct absent ledger1 data, never an actual absence capability."""
    row = storage_provider_fixture_recovery_event()
    scope = row["facts"]["scope"]
    row.update(sequence=6, phase="absent", previous_sha256="d" * 64)
    row["facts"] = {
        "scope": scope,
        "mountinfo_sha256": "e" * 64,
        "known_mount_id": 850,
        "device": [0, 114],
        "inventory_sha256": "f" * 64,
    }
    return row


def storage_provider_fixture_recovery_controller_fence() -> dict[str, Any]:
    """Old actor pidfd/generation facts, never a joined helper/SQL proof."""
    import json  # noqa: PLC0415 - deterministic inert digest

    absence = storage_provider_fixture_recovery_absence()
    raw = (
        json.dumps(absence, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    ).encode()
    row = storage_provider_fixture_recovery_event()
    row.update(sequence=8, phase="old-fenced", previous_sha256="0" * 64)
    row["facts"] = {
        "old_owner": {"pid": 1234, "start_ticks": 5678},
        "parent_identity": [28, 456, stat.S_IFDIR | 0o755, 0, 0],
        "broker_identity": [28, 789, stat.S_IFDIR | 0o700, 0, 0],
        "parent_state": "removed",
        "broker_state": "removed",
        "absence_sha256": sha256(raw).hexdigest(),
    }
    return row


def storage_provider_fixture_recovery_release() -> dict[str, Any]:
    """Release authorization data; only actual owner closes original OFDs."""
    import json  # noqa: PLC0415 - deterministic inert digests

    absence = storage_provider_fixture_recovery_absence()
    fence = storage_provider_fixture_recovery_controller_fence()
    absent_raw = (
        json.dumps(absence, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    ).encode()
    fence_raw = (
        json.dumps(fence, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
    ).encode()
    row = storage_provider_fixture_recovery_event()
    row.update(
        sequence=9,
        phase="release-authorized",
        previous_sha256=sha256(b"hfcache-fixture-recovery-ledger-v1\0" + fence_raw).hexdigest(),
    )
    row["facts"] = {
        "absence_sha256": sha256(absent_raw).hexdigest(),
        "old_fence_sha256": sha256(fence_raw).hexdigest(),
    }
    return row


def storage_provider_fixture_recovery_program() -> dict[str, Any]:
    """Closed recovery-program1 data only; no source or two-lock custody."""
    row = storage_provider_fixture_program()
    row["kind"] = "operator-fixture-recovery-program"
    row["helpers"]["storage_provider_fixture_recovery_filter"] = "e" * 64
    return row


def storage_provider_fixture_recovery_launch() -> dict[str, Any]:
    """Inert recovery launch1; no old-controller, lock or native helper authority."""
    import json  # noqa: PLC0415 - deterministic inert fixture

    from hfcache.storage_provider_fixture_program import FIXTURE_HELPERS  # noqa: PLC0415

    old = storage_provider_fixture_launch_unmount()
    body = json.loads(old["admission_json"])["body"]
    mode = stat.S_IFDIR | 0o755
    parent = "/system.slice/hfcache-storage-provider-test-" + body["plan_id"] + ".service"
    scope = {
        "old_scope": old["unmount"]["scope"],
        "recovery_id": "9" * 32,
        "execution_id": "8" * 32,
        "cleanup_number": 2,
    }
    return {
        "schema_version": 1,
        "kind": "operator-fixture-recovery-launch",
        "scope": scope,
        "old_admission_json": old["admission_json"],
        "approval_fd": 10,
        "approval_sha256": "d" * 64,
        "plan_fd": 3,
        "plan_sha256": body["plan_sha256"],
        "program_fd": 4,
        "program_sha256": "e" * 64,
        "helpers": {
            name: {"fd": 30 + index, "sha256": sha256(name.encode()).hexdigest()}
            for index, name in enumerate(
                (*FIXTURE_HELPERS, "storage_provider_fixture_recovery_filter")
            )
        },
        "original_pin_fd": 5,
        "recovery_pin_fd": 6,
        "old_owner_pidfd": 7,
        "old_owner": {
            "pid": body["owner"]["pid"],
            "start_ticks": body["owner"]["start_ticks"],
            "flock_creator_pid": body["owner"]["pid"],
            "broker_cgroup": parent + "/broker",
            "broker_identity": [1, 11, mode, 0, 0],
            "parent_cgroup": parent,
            "parent_identity": [1, 10, mode, 0, 0],
        },
        "supervisor": {
            "pid": body["owner"]["pid"] + 1,
            "start_ticks": 777,
            "original_pin_fd": 5,
            "recovery_pin_fd": 6,
            "pidfd": 9,
        },
        "target": {"fd": 8, "facts": old["target"]["facts"]},
        "mount": old["unmount"]["mount"],
        "prepared_ipv4": old["unmount"]["prepared_ipv4"],
        "cgroup": parent + "/recovery-" + scope["recovery_id"] + "-" + scope["execution_id"],
    }


def storage_provider_fixture_recovery_prepared() -> dict[str, Any]:
    """Private prepared1 data; readiness alone never opens an effect gate."""
    launch = storage_provider_fixture_recovery_launch()
    return {
        "schema_version": 1,
        "kind": "operator-fixture-recovery-prepared",
        "scope": launch["scope"],
        "launch_sha256": "a" * 64,
        "prepared_ipv4": launch["prepared_ipv4"],
    }


def storage_provider_fixture_recovery_outcome() -> dict[str, Any]:
    """Raw recovery unmount1 result only, never a fence or absence proof."""
    return {
        "schema_version": 1,
        "kind": "operator-fixture-recovery-outcome",
        "scope": storage_provider_fixture_recovery_launch()["scope"],
        "launch_sha256": "a" * 64,
        "status": "returned-ok",
        "errno": None,
    }


def storage_provider_fixture_initial_capture_transition() -> dict[str, Any]:
    """Inert transition1 example; none of these facts supplies native custody."""
    prior = storage_provider_fixture_resource_reconciliation()
    directory = stat.S_IFDIR | 0o700
    lock = stat.S_IFREG | 0o600
    return {
        "schema_version": 1,
        "kind": "operator-fixture-initial-capture-transition",
        "recovery_id": "a" * 32,
        "approval_sha256": "b" * 64,
        "old_scope": prior["scope"],
        "original_process": {"pid": 1234, "start_ticks": 5678},
        "failed_process": {"pid": 2345, "start_ticks": 6789},
        "transition_process": {"pid": 3456, "start_ticks": 7890},
        "failed_source": {
            "capture_sha256": "1" * 64,
            "runner_sha256": "2" * 64,
            "owner_sha256": "3" * 64,
            "program_sha256": "4" * 64,
            "unit": "hfcache-storage-provider-test-012345abcdef.service",
        },
        "failed_cgroup": {
            "path": "/system.slice/hfcache-recovery-unit-example.service",
            "identity": [1, 21, directory, 0, 0],
            "parent_identity": [1, 20, directory, 0, 0],
            "state": "removed",
            "fence_evidence_sha256": "5" * 64,
        },
        "physical_parent_identity": [1, 10, directory, 0, 0],
        "partial_record": {
            "sequence": 1,
            "ledger_sha256": "6" * 64,
            "body_sha256": "7" * 64,
            "size": 2345,
            "identity": [1, 30, stat.S_IFREG | 0o400, 0, 0, 2],
            "names": ["00000001.json", "00000001.json.pending"],
        },
        "original_pin": {
            "identity": [1, 40, lock, 1000, 1000, 1],
            "creator_pid": 1234,
            "fdinfo_sha256": "8" * 64,
        },
        "inherited_recovery_pin": {
            "identity": [1, 41, lock, 0, 0, 1],
            "creator_pid": 2345,
            "fdinfo_sha256": "9" * 64,
        },
        "transition_lock": {
            "identity": [1, 42, lock, 0, 0, 1],
            "creator_pid": 3456,
            "fdinfo_sha256": "a" * 64,
        },
        "old_broker": {
            "identity": [1, 11, directory, 0, 0],
            "disposition": "retained-one",
            "before_frozen": 1,
            "after_frozen": 1,
            "hold_source_sha256": "c" * 64,
        },
        "mount": prior["mount"],
        "views": {"host_sha256": "d" * 64, "self_sha256": "e" * 64},
        "fd_census": {"failed_sha256": "f" * 64, "original_sha256": "0" * 64},
        "counters": {
            "ledger_events_used": 1,
            "max_ledger_events": 32,
            "recovery_helpers_used": 0,
            "max_recovery_helpers": 2,
        },
    }


def storage_provider_fixture_initial_capture_recaptured() -> dict[str, Any]:
    """Inert recaptured1 example; cross-record and actual-handle joins stay native."""
    prior = storage_provider_fixture_initial_capture_transition()
    body = (
        json.dumps(prior, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()
    return {
        "schema_version": 1,
        "kind": "operator-fixture-initial-capture-recaptured",
        "recovery_id": prior["recovery_id"],
        "approval_sha256": prior["approval_sha256"],
        "old_scope": prior["old_scope"],
        "transition_sha256": sha256(
            b"hfcache-fixture-initial-capture-transition-v1\0" + body
        ).hexdigest(),
        "process": prior["transition_process"],
        "source": prior["failed_source"],
        "old_head": {"sequence": 1, "ledger_sha256": prior["partial_record"]["ledger_sha256"]},
        "new_head": {
            "sequence": 2,
            "ledger_sha256": "1" * 64,
            "body_sha256": "2" * 64,
            "inventory_sha256": "3" * 64,
        },
        "original_pin": prior["original_pin"],
        "recovery_pin": {
            "identity": prior["inherited_recovery_pin"]["identity"],
            "creator_pid": prior["transition_process"]["pid"],
            "fdinfo_sha256": "4" * 64,
        },
        "transition_lock": prior["transition_lock"],
        "mount": prior["mount"],
        "views": prior["views"],
        "counters": {
            "ledger_events_used": 2,
            "max_ledger_events": 32,
            "recovery_helpers_used": 0,
            "max_recovery_helpers": 2,
        },
    }


def storage_provider_context_sidecar() -> dict[str, Any]:
    """Private linked native history data; not live peer/SQL/effect custody."""
    from hfcache.storage_provider_context_sidecar import (  # noqa: PLC0415
        ProviderJournalReceiver,
        encode_context_sidecar,
    )
    from hfcache.storage_provider_intake import (  # noqa: PLC0415
        decode_execution_intake,
        encode_execution_intake,
    )
    from hfcache.storage_provider_inventory_codec import (  # noqa: PLC0415
        canonical,
        decode_execution_context,
        encode_execution_context,
    )

    document, message = storage_provider_context_document()
    selection = {
        "controller_id": message.controller_id,
        "archive_id": message.controller_id,
        "lock_inode": "100",
        "bootstrap_digest": "b" * 64,
        "verification_digest": "c" * 64,
        "generation": "e" * 32,
        "schema_version": 17,
    }
    selected = canonical(
        {
            "schema_version": 1,
            "phase": "selected",
            "selection": selection,
            "transition_id": "d" * 32,
            "restore_id": None,
            "execution_id": "f" * 32,
        }
    )
    selection_digest = sha256(canonical(selection).rstrip(b"\n")).hexdigest()
    document.update(selection_digest=selection_digest, epoch_digest=sha256(selected).hexdigest())
    context = decode_execution_context(encode_execution_context(document))
    intake = decode_execution_intake(encode_execution_intake(message, context))
    boot = "33333333-3333-4333-8333-333333333333"
    names = ("cgroup", "ipc", "mnt", "net", "pid", "user", "uts")
    peer = canonical(
        {
            "profile": "native",
            "qualification_digest": "a" * 64,
            "controller_id": message.controller_id,
            "selection_digest": selection_digest,
            "epoch_digest": context.scope.epoch_digest,
            "boot_id": boot,
            "pid": 111,
            "start_ticks": 1,
            "uid": 1000,
            "gid": 1000,
            "groups": [1000],
            "cgroup": "/example.service",
            "namespaces": [[name, 1, index + 1] for index, name in enumerate(names)],
            "security_label_base64": "dGVzdF91OnRlc3Rfcjp0ZXN0X3Q6czA=",
            "endpoint_identity": [1, 2, 0o140660, 0, 1000, 1],
            "receiver_process": [222, 2],
            "receiver_namespaces": [[name, 2, index + 1] for index, name in enumerate(names)],
        }
    )
    admission = {
        "schema_version": 1,
        "message": json.loads(message.canonical_bytes),
        "selected_epoch": selected.decode(),
        "selection_digest": selection_digest,
        "boot_id": boot,
        "process_id": 222,
        "process_start": 2,
        "event_limit": 32,
    }
    admission_digest = sha256(canonical(admission).rstrip(b"\n")).hexdigest()
    return json.loads(
        encode_context_sidecar(
            admission_digest=admission_digest,
            intake=intake,
            peer_binding=peer,
            receiver=ProviderJournalReceiver(
                222, 2, boot, selection_digest, context.scope.epoch_digest
            ),
        )
    )


def storage_provider_context_manifest_document() -> dict[str, object]:
    """Private manifest3 example data; no Root/SQL issuer or inherited guard."""
    from hfcache import (  # noqa: PLC0415 - additive private data factory
        storage_provider_inventory_codec as native_codec,
    )

    _, message = storage_provider_context_document()
    request = message.request
    assert request is not None
    policy = {
        "version": request.product_policy_version,
        "policy": json.loads(request.product_policy_bytes),
    }
    return {
        "schema_version": 3,
        "intake_json": native_codec.canonical(storage_provider_execution_intake()).decode(),
        "validation_policy": policy,
        "validation_policy_digest": sha256(
            b"hfcache-storage-validation-policy-v1\0" + native_codec._native(policy)
        ).hexdigest(),
        "parent": {
            "pid": 123,
            "start_ticks": 45,
            "boot_id": "11111111-1111-4111-8111-111111111111",
            "pid_namespace_device": 4,
            "pid_namespace_inode": 5,
        },
        "child": {"uid": 1000, "gid": 1000},
        "lock": {
            "path": "/run/hfcache/authority/archive.lock",
            "device": 6,
            "inode": 7,
            "uid": 1000,
            "gid": 1000,
            "parent_device": 8,
            "parent_inode": 9,
            "parent_mode": 448,
            "parent_uid": 1000,
            "parent_gid": 1000,
        },
        "phase": "validate",
        "creation": None,
    }


def storage_provider_context_launch() -> dict[str, Any]:
    """Private launch3 data; no issuer, lease or effect authority."""
    value: dict[str, Any] = dict(storage_provider_launch())
    value["schema_version"] = 3
    names = (
        "storage_provider_protocol",
        "storage_mounts",
        "storage_provider_sandbox",
        "storage_provider_inventory_codec",
        "storage_provider_intake",
        "storage_provider_creation",
        "storage_provider_context_manifest",
    )
    value["helpers"] = {
        name: {"fd": 13 + index, "sha256": "abcdef0"[index] * 64}
        for index, name in enumerate(names)
    }
    return value


def storage_provider_context_program() -> dict[str, Any]:
    """Private program2 profile data; actual protected custody stays separate."""
    launch = storage_provider_context_launch()
    base = "/opt/hfcache/provider-context/"
    return {
        "schema_version": 2,
        "controller_id": "11111111-1111-4111-8111-111111111111",
        "selection_digest": "b" * 64,
        "profile": "native",
        "stage": {"path": base + "stage.py", "sha256": "f" * 64},
        "interpreter": launch["interpreter"],
        "read_paths": launch["read_paths"],
        "helpers": {
            name: {"path": base + name + ".py", "sha256": row["sha256"]}
            for name, row in launch["helpers"].items()
        },
    }


def storage_provider_fixture_initial_capture_before() -> dict[str, Any]:
    """Inert pre-stop native evidence; never a live owner/fence/continuation."""
    prior = storage_provider_fixture_initial_capture_transition()
    names = (
        "schema_version",
        "recovery_id",
        "approval_sha256",
        "old_scope",
        "original_process",
        "failed_process",
        "transition_process",
        "physical_parent_identity",
        "partial_record",
        "original_pin",
        "inherited_recovery_pin",
        "transition_lock",
        "mount",
        "views",
        "counters",
    )
    value = {name: prior[name] for name in names}
    value["kind"] = "operator-fixture-initial-capture-before"
    plan_id, recovery_id = value["old_scope"]["plan_id"], value["recovery_id"]
    failed_unit = f"hfcache-storage-recovery-test-{plan_id}-{recovery_id}-r3.service"
    value["failed_source"] = {**prior["failed_source"], "unit": failed_unit}
    value["source"] = {
        **value["failed_source"],
        "unit": f"hfcache-storage-initial-transition-test-{plan_id}-{recovery_id}.service",
    }
    value["failed_cgroup"] = {
        "path": "/system.slice/" + failed_unit,
        "identity": prior["failed_cgroup"]["identity"],
        "parent_identity": prior["failed_cgroup"]["parent_identity"],
        "frozen": 1,
    }
    value["old_broker"] = {
        "identity": prior["old_broker"]["identity"],
        "frozen": 1,
        "hold_source_sha256": prior["old_broker"]["hold_source_sha256"],
    }
    value["underlay"] = {"identity": [1, 50, 16877, 0, 0], "mount_id": 1, "flags": 2818048}
    value["fd_census"] = {**prior["fd_census"], "maps_sha256": "9" * 64}
    return value


def storage_provider_issuer_artifact_manifest() -> dict[str, Any]:
    """Private native artifact declaration data, not installed file custody."""
    roles = ("libc", "libdl", "libgcc_s", "libm", "libpthread", "librt", "libutil", "loader")
    return {
        "schema_version": 1,
        "kind": "storage-provider-issuer-artifact",
        "runtime_profile": "cpython-3.14.6-cs10-x86_64-c-v1",
        "wheel_sha256": "d" * 64,
        "lock_sha256": "e" * 64,
        "entries": [
            {"path": "bin", "mode": 0o755},
            {"path": "bin/python3.14", "mode": 0o555, "bytes": 1024, "sha256": "d" * 64},
        ],
        "os_loader": {
            "profile": "cs10-x86_64-c-v1",
            "files": {
                role: {"bytes": 1024, "sha256": "01234567"[index] * 64}
                for index, role in enumerate(roles)
            },
            "links": {"lib64": "usr/lib64", "libgcc_s": "libgcc_s-14-20260629.so.1"},
            "cache": {"bytes": 12, "sha256": "f" * 64},
        },
    }


def storage_provider_issuer_artifact_approval() -> dict[str, Any]:
    """Private approval data; cannot construct a protected artifact owner."""
    manifest = storage_provider_issuer_artifact_manifest()
    raw = (json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n").encode()
    return {
        "schema_version": 1,
        "kind": "storage-provider-issuer-artifact-approval",
        "controller_id": "11111111-1111-4111-8111-111111111111",
        "selection_digest": "b" * 64,
        "profile": "native",
        "artifact_sha256": sha256(raw).hexdigest(),
    }


def storage_provider_issuer_artifact_manifest_v2() -> dict[str, Any]:
    """The July schema example uses synthetic library and cache records."""
    manifest = storage_provider_issuer_artifact_manifest()
    manifest["schema_version"] = 2
    loader = manifest["os_loader"]
    loader["profile"] = "cs10-x86_64-c-20260724-v1"
    loader["links"]["libgcc_s"] = "libgcc_s-14-20260724.so.1"
    return manifest


def storage_provider_issuer_artifact_manifest_v3() -> dict[str, Any]:
    """Synthetic June loader with the separately captured NSS dependency."""
    manifest = storage_provider_issuer_artifact_manifest()
    manifest["schema_version"] = 3
    loader = manifest["os_loader"]
    loader["profile"] = "cs10-x86_64-c-20260629-nss-systemd-v1"
    loader["files"]["nss_systemd"] = {"bytes": 1024, "sha256": "8" * 64}
    loader["files"]["libcap"] = {"bytes": 1024, "sha256": "9" * 64}
    loader["links"]["libcap"] = "libcap.so.2.69"
    return manifest


def storage_provider_systemd_issuer_artifact_approval() -> dict[str, Any]:
    """Schema-2 issuer selection for one disposable native service."""
    return storage_provider_issuer_artifact_approval() | {
        "schema_version": 2,
        "systemd_principal": {
            "unit": "hfcache-api-test-123456789abc.service",
            "service_gid": 981,
            "supplementary_groups": "primary-gid-only",
            "epoch_sha256": "a" * 64,
        },
    }


def storage_provider_original_checkpoint_input() -> dict[str, Any]:
    """Inert original inspection input; no live issuer, lock or claim authority."""
    request = storage_provider_request()
    value = request.model_dump(mode="json")
    value["action"] = "validate"
    spec, policy = value["spec"], value["policy"]
    policy["original_binding_id"] = spec["binding_id"]
    spec["original_root"] = "/srv/example/adopted"
    value["target_id"] = spec["snapshot"]["target_id"] = "default"
    digest = StorageProviderPolicy.model_validate(policy).digest
    value["provider_policy_digest"] = spec["snapshot"]["provider_policy_digest"] = digest
    value["spec_digest"] = storage_spec_digest(type(request.spec).model_validate(spec))
    request = StorageProviderRequest.model_validate(value)
    identity, message = storage_provider_identity_document(request)
    metadata = storage_provider_context_manifest_document()
    parent = metadata["parent"]
    assert isinstance(parent, dict)
    parent["boot_id"] = identity["boot_id"]
    return {
        "schema_version": 1,
        "kind": "storage-provider-original-checkpoint-input",
        "message_json": message.canonical_bytes.decode(),
        "selection_digest": identity["selection_digest"],
        "epoch_digest": identity["epoch_digest"],
        **{key: metadata[key] for key in ("parent", "child", "lock")},
    }


def storage_provider_original_probe_formats() -> tuple[
    dict[str, Any], dict[str, Any], dict[str, Any]
]:
    """Three linked private goldens on an inert adopted scope; no native custody."""
    from hfcache.storage_provider_first_mkdir_evidence import reserved_leaf  # noqa: PLC0415
    from hfcache.storage_provider_intake import encode_execution_intake  # noqa: PLC0415
    from hfcache.storage_provider_inventory_codec import (  # noqa: PLC0415
        canonical,
        decode_execution_context,
        encode_execution_context,
    )

    checkpoint = storage_provider_original_checkpoint_input()
    wire = checkpoint["message_json"].encode()
    message = decode_request(len(wire).to_bytes(4, "big") + wire)
    request = message.request
    assert request is not None
    context, _ = storage_provider_context_document()
    original = context["owners"][0]
    original.update(
        archive_id=request.archive_id,
        spec_version=request.spec_version,
        spec_digest=request.spec_digest,
    )
    physical = original["identity"]
    core = {
        "target_id": "default",
        "archive_id": request.archive_id,
        "endpoint": physical["endpoint"],
        "filesystem_id": physical["filesystem_id"],
        "root_inode": physical["root_inode"],
    }
    context.update(
        request_digest=request.digest,
        operation_id=message.operation_id,
        owner_id=message.owner_id,
        controller_id=message.controller_id,
        owners=[original],
        inventory_digest=sha256(
            b"hfcache-storage-validation-inventory-v1\0" + serialize([core]).encode()
        ).hexdigest(),
    )
    frozen = decode_execution_context(encode_execution_context(context))
    grant = {"archive_id": request.archive_id, "sentinel_sha256": "3" * 64}
    program = storage_provider_context_program() | {
        "schema_version": 3,
        "controller_id": message.controller_id,
        "selection_digest": frozen.scope.selection_digest,
        "original_first_mkdir": grant,
    }
    approval = sha256(canonical(program)).hexdigest()
    manifest = storage_provider_context_manifest_document() | {
        "intake_json": encode_execution_intake(message, frozen)[4:].decode(),
        "original_first_mkdir": grant | {"approval_sha256": approval},
    }
    evidence = {
        "schema_version": 1,
        "kind": "storage-provider-first-mkdir-refusal",
        "request_digest": request.digest,
        "context_digest": frozen.digest,
        "approval_digest": approval,
        **core,
        "sentinel_sha256": grant["sentinel_sha256"],
        "mount_id": 41,
        "device": [0, 42],
        "store_inode": "10",
        "health_inode": "11",
        "name": reserved_leaf(request.digest, frozen.digest, approval),
        "syscall": "mkdirat",
        "mode": 0o700,
        "errno": 30,
        "absent_before": True,
        "absent_after": True,
    }
    return program, manifest, evidence


def storage_provider_original_checkpoint_launch() -> dict[str, Any]:
    """Inert launch4 data; only the future qualified live producer can seal it."""
    value = storage_provider_context_launch()
    value["schema_version"] = 4
    return value


def storage_provider_portable_acquisition() -> dict[str, Any]:
    """Inert protected v4 example. NAS and client inode namespaces differ."""
    from hfcache.storage_provider_protocol import PORTABLE_EXPORT, PORTABLE_SERVER  # noqa: PLC0415

    package_id, active = "a" * 12, "b" * 12
    child = f".hfcache-stage3-portable-{package_id}-{'c' * 32}"
    export = f"{PORTABLE_EXPORT}/{child}"
    source = f"{PORTABLE_SERVER}:{export}"
    package = {
        "child_name": child,
        "archive_id": ARCHIVE_ID,
        "package_name": child[1:] + ".tar",
        "package_sha256": "1" * 64,
        "sentinel_sha256": "2" * 64,
        "owner_uid": 981,
        "owner_gid": 981,
    }
    policy = storage_provider_policy().model_dump(mode="json")
    binding = policy["bindings"][0]
    policy.update(original_binding_id=binding["binding_id"], bindings=[binding])
    binding["capacity_domain"] = "nas-lab-tank-test-shared"
    binding["nfs"].update(server=PORTABLE_SERVER, export=export)
    binding["nfs"]["mount_options"].append("vers=4.2")
    capture = storage_provider_fixture_mounted_capture()
    cast("dict[str, object]", capture["mount"])["source"] = source
    return {
        "schema_version": 4,
        "kind": "selected-disposable-original-acquisition",
        "active_plan_id": active,
        "policy": policy,
        "boot_id": "11111111-1111-4111-8111-111111111111",
        "controller_id": "22222222-2222-4222-8222-222222222222",
        "selection_digest": "4" * 64,
        "original_archive_id": ARCHIVE_ID,
        "package": package,
        "installation": {
            "schema_version": 1,
            "kind": "operator-portable-fixture-installation",
            "source": source,
            "root_inode": "654",
            "package": dict(package),
        },
        "control_volume": {
            "capture_json": json.dumps(capture, sort_keys=True, indent=2) + "\n",
            "volume_table": "NV SERVER PORT DEV FSID FSC\nv4 c000020c 801 0:42 a123:beef no\n",
        },
    }
