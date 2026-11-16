"""One canonical instance of every durable format, built from the models.

These back the golden fixtures in `tests/fixtures/schemas/`. Values match the
worked examples in `docs/schemas.md` wherever that document has one, so a
fixture that stops matching the published example is a real drift and not a
cosmetic one.

Kept as functions rather than module constants so a test that mutates a returned
structure cannot affect another test, and so a model whose validators reject a
value fails inside the test that asked for it.
"""

from datetime import UTC, datetime
from hashlib import sha256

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
)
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
from hfcache.storage_models import ApprovedStorageBinding, StorageProviderPolicy
from hfcache.target_contract import NfsBinding
from tests.fixtures.database_admin_examples import (
    database_root_proposal,
    database_service_proposal,
    database_source_backup_manifest,
)
from tests.fixtures.host_examples import host_status
from tests.fixtures.job_recovery_examples import job_recovery_examples
from tests.fixtures.ui_examples import ui_asset_manifest, ui_bootstrap

ARCHIVE_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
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
