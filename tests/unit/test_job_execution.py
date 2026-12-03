"""Frozen worker inputs reuse real ingestion, ownership and offline verification."""

import json
import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from hfcache import locking, storage
from hfcache.archive import initialize_archive
from hfcache.catalog_storage import read_tag_snapshot
from hfcache.config import ApplicationConfig, RepositoryConfig, validate_config_mapping
from hfcache.credentials import ResolvedToken, TokenSource
from hfcache.errors import IntegrityError, SafetyError, SynchronizationError
from hfcache.hashing import sha256_file
from hfcache.hub import HubClient, delete_cache_revision
from hfcache.identity import CommitSha, TransactionId, new_run_id
from hfcache.job_contract import LibraryVersion, ProductPolicy
from hfcache.job_execution import (
    ExecutionCheckpoint,
    ExecutionControlLost,
    ExecutionHooks,
    LibraryMetadataEntry,
    LibraryMetadataSnapshot,
    acknowledge_resolution,
    acknowledge_transaction,
    execution_fingerprint,
    execution_hooks,
    materialize,
)
from hfcache.job_models import (
    FrozenLibraryIntent,
    FrozenVerificationIntent,
    JobSubmission,
    JobVerificationSubmission,
)
from hfcache.logging import reset
from hfcache.manifests import RevisionManifest
from hfcache.paths import ArchiveLayout, RepositoryLayout
from hfcache.publication import read_reference
from hfcache.reporting import RepositoriesCatalog
from hfcache.services.commands import CommandServices
from hfcache.services.context import ExecutionContext
from hfcache.services.requests import VerificationRequest
from hfcache.storage import parse_mount_table, read_model
from hfcache.sync import synchronize_repository
from hfcache.transactions import read_journal
from tests.fixtures.builders import nfs_line
from tests.unit.test_synchronize import (
    ARCHIVE_ID,
    CONTENT,
    DATASET,
    MODEL,
    SHA_A,
    SHA_B,
    FakeHub,
    Info,
)
from tests.unit.test_verification import publish


@dataclass
class PinnedHub(FakeHub):
    resolutions: list[tuple[str, str]] = field(default_factory=list)

    def repo_info(self, repo_id, *, repo_type, revision, token=None):
        self.resolutions.append((f"{repo_type}:{repo_id}", revision))
        return Info(
            sha=revision if revision in self.revisions else self.heads[f"{repo_type}:{repo_id}"]
        )


@pytest.fixture
def owned(tmp_path, monkeypatch):
    reset()
    root = tmp_path / "archive"
    root.mkdir()
    mount = tmp_path / "mountinfo"
    mount.write_text(nfs_line(str(root)))
    monkeypatch.setattr(storage, "MOUNT_TABLE", mount)
    monkeypatch.setattr(locking, "LOCK_DIRECTORY", tmp_path / "run")
    layout = ArchiveLayout(root)
    initialize_archive(layout, archive_id=ARCHIVE_ID, table=parse_mount_table(mount.read_text()))
    bootstrap = validate_config_mapping(
        {
            "schema_version": 1,
            "storage": {
                "archive_root": str(root),
                "archive_id": ARCHIVE_ID,
                "minimum_free_space_gib": 0,
                "minimum_free_space_percent": 0,
            },
            "sync": {"lock_wait_seconds": 0},
        }
    )
    policy = ProductPolicy(
        minimum_free_space_gib=0,
        minimum_free_space_percent=0,
        sync=bootstrap.sync,
    )
    repository = RepositoryConfig(type="model", id=MODEL.id, tags=("frozen",))
    intent = FrozenLibraryIntent(
        schema_version=1,
        namespace="jobs-v1",
        command="sync",
        request=JobSubmission(schema_version=1, namespace="jobs-v1", selectors=(MODEL.selector,)),
        target_id="default",
        archive_id=ARCHIVE_ID,
        authority_digest="a" * 64,
        policy_version=1,
        policy=policy,
        entries=(LibraryVersion(version=1, repository=repository),),
        managed_repositories=tuple(sorted((MODEL.id, DATASET.id))),
    )
    config = materialize(intent, bootstrap)
    metadata = LibraryMetadataSnapshot(
        schema_version=1,
        observed_at=datetime.now(UTC),
        entries=(
            LibraryMetadataEntry(
                repository_type="model",
                repository_id=MODEL.id,
                version=2,
                enabled=False,
                revision="future",
                tags=("current",),
            ),
            LibraryMetadataEntry(
                repository_type="dataset",
                repository_id=DATASET.id,
                version=3,
                enabled=False,
                revision="other",
                tags=("unselected",),
            ),
        ),
    )
    hub = PinnedHub(
        revisions={SHA_A: dict(CONTENT), SHA_B: {**CONTENT, "new.txt": b"changed"}},
        heads={MODEL.selector: SHA_B, DATASET.selector: SHA_B},
    )
    client = HubClient(api=hub, token=ResolvedToken(source=TokenSource.NONE))
    monkeypatch.setattr("hfcache.services.commands.HubClient.of", lambda *_args, **_kwargs: client)
    yield layout, bootstrap, intent, config, metadata, hub, client
    reset()


def hooks_for(owned, *, resolved=None, checkpoint=None, transaction=None, pins=None):
    _, _, intent, config, metadata, _, _ = owned
    return ExecutionHooks(
        config.fingerprint(),
        intent.managed_repositories,
        {MODEL.selector: SHA_A} if pins is None else pins,
        metadata,
        resolved or (lambda *_: None),
        checkpoint or (lambda *_: None),
        transaction,
    )


def service(owned, hooks):
    return CommandServices(
        owned[3],
        ExecutionContext.create(),
        execution=hooks,
        curation_source=lambda: pytest.fail("SQL worker reloaded TOML curation"),
    )


def test_materialization_uses_only_actual_frozen_entries_and_protected_bootstrap(owned):
    _, bootstrap, intent, config, metadata, _, _ = owned
    assert config.repositories == tuple(entry.repository for entry in intent.entries)
    assert config.repositories[0].revision == "main"
    assert config.storage.archive_root == bootstrap.storage.archive_root
    assert config.hub == bootstrap.hub
    assert config.storage.maximum_revisions == intent.policy.maximum_revisions
    assert config.repositories[0].tags == ("frozen",)
    assert metadata.entries[0].tags == ("current",)
    assert materialize(intent, bootstrap).fingerprint() == config.fingerprint()
    snapshot_config = ApplicationConfig(
        schema_version=1,
        storage=bootstrap.storage,
        repositories=tuple(
            RepositoryConfig(
                type=entry.repository_type,
                id=entry.repository_id,
                enabled=entry.enabled,
                revision=entry.revision,
                tags=entry.tags,
            )
            for entry in metadata.entries
        ),
    )
    assert metadata.curation_fingerprint() == snapshot_config.curation_fingerprint()


@pytest.mark.parametrize("continue_on_error", [False, True])
def test_real_sync_pins_sha_keeps_desired_ref_and_preserves_unselected_catalog(  # noqa: PLR0915 - one durable Sync journey
    owned, continue_on_error
):
    layout, _, _, config, metadata, hub, _ = owned
    hub.revisions[SHA_A]["README.md"] = ("---\nbase_model: " + DATASET.id + "\n---\n").encode()
    publish(layout, identity=DATASET)
    config = ApplicationConfig.model_validate(
        config.model_dump(mode="json")
        | {
            "sync": config.sync.model_dump(mode="json")
            | {"continue_on_repository_error": continue_on_error}
        }
    )
    owned = (*owned[:3], config, *owned[4:])
    phases, resolutions, transactions = [], [], []

    def checkpoint(event):
        phases.append(event)
        if event.phase == "transferring":
            with pytest.raises(SafetyError, match="HFMNT010"):
                locking.require_archive_lock()
        else:
            assert locking.require_archive_lock()
        if event.phase in {"prepared", "publishing"}:
            assert not (layout.root / event.tree_path).exists()
            pending = layout.staging / str(event.transaction_id) / "manifest.json"
            assert pending.is_file()
            assert sha256_file(pending).digest == event.manifest_sha256
        if event.phase == "committed":
            assert (layout.root / event.manifest_path).is_file()
            assert (layout.root / event.revision_ref_path).is_file()

    hooks = hooks_for(
        owned,
        checkpoint=checkpoint,
        resolved=lambda identity, sha: resolutions.append((identity.selector, sha)),
        transaction=transactions.append,
    )
    result = service(owned, hooks).synchronize()
    assert result.exit_code == 0, result.data
    assert resolutions == [(MODEL.selector, SHA_A)]
    assert hub.resolutions == [(MODEL.selector, SHA_A)]
    assert hub.downloads == [SHA_A]
    assert [event.phase for event in phases] == [
        "transferring",
        "prepared",
        "publishing",
        "committed",
    ]
    current = read_reference(layout, RepositoryLayout(layout, MODEL).current_ref)
    manifest = read_model(
        layout.published / current.manifest, RevisionManifest, code="HFVER007", error=IntegrityError
    )
    assert manifest.requested_revision == "main"
    assert any(
        dependency.detected_id == DATASET.id and dependency.managed
        for dependency in manifest.dependencies
    )
    assert current.commit_sha == SHA_A
    assert result.data["repositories"][0]["requested_revision"] == "main"
    assert result.data["config_fingerprint"] == config.fingerprint()
    catalog = read_model(
        layout.repositories_catalog, RepositoriesCatalog, code="HFVER007", error=IntegrityError
    )
    overlays = {
        f"{entry.repository_type}:{entry.repository_id}": entry for entry in catalog.repositories
    }
    assert overlays[DATASET.selector].managed
    assert overlays[DATASET.selector].enabled is False
    assert overlays[DATASET.selector].requested_revision == "other"
    assert overlays[MODEL.selector].requested_revision == "future"
    assert overlays[MODEL.selector].enabled is False
    assert metadata.entries[0].version == 2
    tags = read_tag_snapshot(layout, MODEL, ARCHIVE_ID)
    assert tags is not None
    assert tags.tags == ("current",)
    assert tags.curation_fingerprint == metadata.curation_fingerprint()
    actual_transactions = []
    for path in layout.transactions.glob("*.json"):
        journal = read_journal(layout, path).journal
        if journal.run_id == result.run_id:
            assert journal.config_fingerprint == config.fingerprint()
            actual_transactions.append(journal.transaction_id)
    assert set(transactions) == set(actual_transactions)
    assert len(transactions) == len(set(transactions)) == 2


def test_actual_retention_registers_all_transaction_identities_once_before_effects(owned):
    layout = owned[0]
    for digit in ("3", "4", "5"):
        publish(layout, commit_sha=digit * 40)
    transactions = []

    def created(identifier):
        journal = read_journal(layout, layout.journal(identifier)).journal
        assert journal.checkpoints == ()
        assert journal.state == "open"
        assert journal.config_fingerprint == owned[3].fingerprint()
        transactions.append(identifier)

    result = service(owned, hooks_for(owned, transaction=created)).synchronize()
    assert result.exit_code == 0
    assert result.data["repositories"][0]["pruned"] is not None
    journals = [
        read_journal(layout, layout.journal(identifier)).journal for identifier in transactions
    ]
    assert sorted(journal.operation for journal in journals) == ["prune", "publication", "sync"]
    assert len(transactions) == len(set(transactions)) == 3


def test_resolution_loss_precedes_retained_current_pointer_change(owned):
    layout, _, _, _, _, hub, _ = owned
    earlier = publish(layout, commit_sha=SHA_A)
    later = publish(layout, commit_sha=SHA_B)

    def lost(*_args):
        message = "owned disconnected acknowledgement"
        raise OSError(message)

    with pytest.raises(ExecutionControlLost, match="resolved revision"):
        service(owned, hooks_for(owned, resolved=lost)).synchronize()
    current = read_reference(layout, RepositoryLayout(layout, MODEL).current_ref)
    assert current.publication_id == later.publication_id
    assert hub.downloads == []
    phases = []
    result = service(owned, hooks_for(owned, checkpoint=phases.append)).synchronize()
    assert result.exit_code == 0
    assert result.data["repositories"][0]["status"] == "ref_moved_to_retained_revision"
    assert [event.phase for event in phases] == ["retained_reference", "committed"]
    assert phases[0].publication_id == earlier.publication_id
    assert phases[0].previous == (SHA_B, later.publication_id)
    assert ExecutionCheckpoint.model_validate_json(phases[0].model_dump_json()) == phases[0]
    assert all(event.transaction_id is None for event in phases)


@pytest.mark.parametrize("phase", ["transferring", "prepared", "publishing"])
def test_control_loss_aborts_real_queue_ahead_and_joins_producer(owned, phase):
    layout, _, _, config, _, hub, _ = owned
    second = RepositoryConfig(type="dataset", id=DATASET.id)
    config = ApplicationConfig.model_validate(
        config.model_dump(mode="json")
        | {
            "repositories": [
                entry.model_dump(mode="json") for entry in (*config.repositories, second)
            ]
        }
    )
    owned = (*owned[:3], config, *owned[4:])
    messages = []

    def checkpoint(event):
        messages.append((threading.current_thread().name, event))
        if event.phase == phase:
            message = "owned control connection lost"
            raise OSError(message)

    with pytest.raises(ExecutionControlLost):
        service(owned, hooks_for(owned, checkpoint=checkpoint, pins={})).synchronize()
    assert not any(thread.name.startswith("hfcache-download") for thread in threading.enumerate())
    assert not RepositoryLayout(layout, MODEL).current_ref.exists()
    assert not RepositoryLayout(layout, DATASET).current_ref.exists()
    assert len(hub.downloads) <= 2
    if phase == "transferring":
        assert hub.downloads == []
        assert len(messages) == 1
    assert any(
        name.startswith("hfcache-download")
        for name, event in messages
        if event.phase == "transferring"
    )


def test_standalone_repository_resolution_ack_precedes_any_download(owned):
    layout, _, _, config, _, hub, client = owned
    resolutions = []
    with (
        locking.exclusive_lock(
            locking.lock_path(), command="owned standalone sync", wait_seconds=0
        ),
        execution_hooks(hooks_for(owned, resolved=lambda _identity, sha: resolutions.append(sha))),
    ):
        outcome = synchronize_repository(
            client,
            layout,
            config.repositories[0],
            config,
            run_id=new_run_id(),
            configured={MODEL.selector: config.repositories[0]},
        )
    assert resolutions == [SHA_A]
    assert outcome.result.resolved_commit_sha == SHA_A
    assert hub.downloads == [SHA_A]


def test_committed_ack_loss_preserves_actual_publication_and_journal(owned):
    layout, _, _, _, _, _, _ = owned
    observed = []

    def checkpoint(event):
        observed.append(event)
        if event.phase == "committed":
            message = "owned post-publication acknowledgement lost"
            raise OSError(message)

    with pytest.raises(ExecutionControlLost):
        service(owned, hooks_for(owned, checkpoint=checkpoint)).synchronize()
    committed = observed[-1]
    assert committed.phase == "committed"
    current = read_reference(layout, RepositoryLayout(layout, MODEL).current_ref)
    assert current.publication_id == committed.publication_id
    assert current.commit_sha == committed.commit_sha
    assert committed.transaction_id is not None
    journal = read_journal(layout, layout.journal(TransactionId(committed.transaction_id))).journal
    assert journal.state == "committed"
    assert list(layout.runs.iterdir()) == []


def test_domain_error_from_control_callback_cannot_be_repository_continuation(owned):
    layout, _, _, _, _, hub, _ = owned

    def failed(_event):
        message = "owned missing acknowledgement"
        raise SynchronizationError.single(message, code="HFSYN008")

    with pytest.raises(ExecutionControlLost):
        service(owned, hooks_for(owned, checkpoint=failed)).synchronize()
    assert hub.downloads == []
    assert not RepositoryLayout(layout, MODEL).current_ref.exists()


@pytest.mark.parametrize("command", ["sync", "plan"])
def test_complete_metadata_is_required_before_writer_execution(owned, command):
    _, _, _, _, _, hub, _ = owned
    active = service(owned, replace(hooks_for(owned), metadata=None))
    with pytest.raises(ExecutionControlLost, match="complete current Library"):
        active.synchronize() if command == "sync" else active.plan_sync()
    assert hub.resolutions == []
    assert hub.downloads == []


def test_control_loss_latches_across_callbacks_and_provenance_mismatch(owned):
    hooks = hooks_for(owned, resolved=lambda *_: (_ for _ in ()).throw(ValueError("lost")))
    with execution_hooks(hooks):
        with pytest.raises(ExecutionControlLost):
            acknowledge_resolution(MODEL, CommitSha(SHA_A))
        with pytest.raises(ExecutionControlLost, match="earlier checkpoint"):
            acknowledge_transaction(TransactionId("1" * 32))
    with (
        execution_hooks(replace(hooks_for(owned), config_fingerprint="b" * 64)),
        pytest.raises(ExecutionControlLost, match="provenance"),
    ):
        execution_fingerprint(owned[3])


def test_outer_scoped_hooks_reach_services_without_an_explicit_field(owned):
    resolved = []
    hooks = hooks_for(owned, resolved=lambda identity, sha: resolved.append((identity, sha)))
    with execution_hooks(hooks):
        result = CommandServices(owned[3], ExecutionContext.create()).synchronize()
        assert result.exit_code == 0
        with (
            pytest.raises(ExecutionControlLost, match="cannot be nested"),
            execution_hooks(hooks_for(owned)),
        ):
            pytest.fail("different execution authority replaced active hooks")
    assert resolved == [(MODEL, SHA_A)]


def test_revision_verification_checkpoint_stays_offline_and_precedes_hashing(owned, monkeypatch):
    layout, bootstrap, intent, _, _, _, _ = owned
    reference = publish(layout)
    verification = FrozenVerificationIntent(
        schema_version=1,
        namespace="jobs-v1",
        command="verify",
        request=JobVerificationSubmission(
            schema_version=1,
            namespace="jobs-v1",
            mode="revision",
            revision=f"{MODEL.selector}@{SHA_A}",
        ),
        target_id="default",
        archive_id=ARCHIVE_ID,
        authority_digest=intent.authority_digest,
        policy_version=1,
        policy=intent.policy,
    )
    config = materialize(verification, bootstrap)
    phases = []
    hooks = ExecutionHooks(config.fingerprint(), (), {}, None, lambda *_: None, phases.append)

    def forbidden(*_args, **_kwargs):
        pytest.fail("offline verification attempted Hub/credential use")

    from hfcache.verification import verify_targets  # noqa: PLC0415 - wrap actual archive hashing

    def verify_evidence(*args, **kwargs):
        with pytest.raises(SafetyError, match="HFMNT010"):
            delete_cache_revision(layout.hub_cache, CommitSha(SHA_A))
        return verify_targets(*args, **kwargs)

    monkeypatch.setattr("hfcache.services.commands.HubClient", forbidden)
    monkeypatch.setattr("hfcache.services.commands.resolve_token", forbidden)
    monkeypatch.setattr("hfcache.services.commands.verify_targets", verify_evidence)
    result = CommandServices(config, ExecutionContext.create(), execution=hooks).verify(
        VerificationRequest(revision=f"{MODEL.selector}@{SHA_A}")
    )
    assert result.exit_code == 0
    assert len(phases) == 1
    assert phases[0].phase == "verifying"
    assert phases[0].publication_id == reference.publication_id
    assert phases[0].manifest_sha256 == sha256_file(layout.root / phases[0].manifest_path).digest


def test_verification_lost_checkpoint_stops_before_hashing(owned, monkeypatch):
    layout = owned[0]
    publish(layout)

    def failed(_checkpoint):
        assert locking.require_archive_lock()
        message = "owned verify acknowledgement lost"
        raise OSError(message)

    def no_hash(*_args, **_kwargs):
        pytest.fail("verification hashed after its identity acknowledgement failed")

    monkeypatch.setattr("hfcache.services.commands.verify_targets", no_hash)
    with pytest.raises(ExecutionControlLost):
        service(owned, hooks_for(owned, checkpoint=failed)).verify(
            VerificationRequest(revision=f"{MODEL.selector}@{SHA_A}")
        )
    assert list(layout.runs.iterdir()) == []


def test_checkpoint_roundtrip_and_phase_evidence_refuse_invented_publication():
    with pytest.raises(ValidationError, match="contradicts"):
        ExecutionCheckpoint(
            phase="prepared", repository_type="model", repository_id=MODEL.id, commit_sha=SHA_A
        )
    transfer = ExecutionCheckpoint(
        phase="transferring", repository_type="model", repository_id=MODEL.id, commit_sha=SHA_A
    )
    assert ExecutionCheckpoint.model_validate_json(transfer.model_dump_json()) == transfer
    with pytest.raises(ValidationError):
        ExecutionCheckpoint.model_validate_json(
            json.dumps(transfer.model_dump(mode="json") | {"publication_id": "1" * 32})
        )
