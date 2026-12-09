"""Publish a joined native Sync through its original target and SQL grants (decision 184)."""

from __future__ import annotations

import hashlib
import os
from contextlib import ExitStack
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from hfcache.dependencies import detect_dependencies
from hfcache.identity import CommitSha, TransactionId, new_publication_id
from hfcache.job_protocol import JobProtocolError
from hfcache.job_publication_guard import PublicationGuardRequest, hold_publication, sample_catalog
from hfcache.metadata import MetadataReader
from hfcache.models import dump
from hfcache.paths import ArchiveLayout
from hfcache.publication import PUBLISHED_FILE_MODE, next_generation, rebuild_catalog
from hfcache.publication_pins import file_version
from hfcache.scoped_cache import materialize_joined
from hfcache.scoped_sync_run import ScopedRun, finish_scoped_run, result_for_run
from hfcache.scoped_workspace import adopting_payload, finish_adopted_workspace
from hfcache.sync import (
    Timeline,
    _commit_publication_references,
    _prepare_publication,
    _publication_checkpoint,
    build_manifest,
)
from hfcache.transactions import Transaction, read_journal

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.config import ApplicationConfig
    from hfcache.job_effect_protocol import EffectPreparationReceipt, PublicationPermit
    from hfcache.job_effect_target import ScopedTargetAttempt
    from hfcache.job_execution import ExecutionHooks
    from hfcache.job_scoped_peer import ScopedCustodianPeer
    from hfcache.job_target_execution import PinnedJobRoot
    from hfcache.manifests import RevisionManifest
    from hfcache.scoped_preparation import ScopedSyncPlan


def _commit_catalog(  # noqa: PLR0913 - sealed request, original journal and bounded capacity
    peer: ScopedCustodianPeer,
    request: PublicationGuardRequest,
    transaction: Transaction,
    *,
    run: ScopedRun,
    maximum_bytes: int,
    require_original: Callable[[], None],
) -> None:
    layout = transaction.layout
    staging = layout.staging_for(TransactionId(transaction.journal.transaction_id))
    destination = layout.repositories_catalog
    reader = MetadataReader(layout.root)
    # Multiple publishers can finish while a large catalog is read. Each retry
    # rebuilds only this derived artifact, never the repository's pointers.
    for _ in range(12):
        require_original()
        sample = sample_catalog(peer, request)
        encoded = dump(
            rebuild_catalog(layout, generated_at=datetime.now(UTC), observed=sample.metadata)
        )
        if len(encoded) > maximum_bytes:
            raise JobProtocolError
        expected_hash = hashlib.sha256(encoded).hexdigest()
        name = f"catalog-{sample.catalog_version}.json"
        with ExitStack() as resources:
            original = reader.open(staging.directory, directory=True)
            resources.callback(os.close, original)
            parent = reader.open(destination.parent, directory=True)
            resources.callback(os.close, parent)
            fd = os.open(
                name,
                os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW,
                PUBLISHED_FILE_MODE,
                dir_fd=original,
            )
            stream = resources.enter_context(os.fdopen(fd, "w+b"))
            stream.write(encoded)
            stream.flush()
            os.fchmod(fd, PUBLISHED_FILE_MODE)
            os.fsync(fd)
            os.fsync(original)
            version = file_version(os.fstat(fd))
            stream.seek(0)
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected_hash:
                raise JobProtocolError
            catalog_request = request.model_copy(
                update={
                    "stage": "catalog",
                    "catalog_version": sample.catalog_version,
                    "catalog_sample": sample.digest,
                }
            )
            with hold_publication(peer, catalog_request) as held:
                if (
                    file_version(os.fstat(fd)) != version
                    or file_version(os.stat(name, dir_fd=original, follow_symlinks=False))
                    != version
                ):
                    raise JobProtocolError
                require_original()
                if held.state == "resample":
                    os.unlink(name, dir_fd=original)
                    os.fsync(original)
                    continue
                os.replace(name, destination.name, src_dir_fd=original, dst_dir_fd=parent)
                os.fsync(parent)
                os.fsync(original)
                transaction.checkpoint(
                    "catalog_rebuilt",
                    catalog_path=str(layout.archive_relative(destination)),
                    catalog_sha256=expected_hash,
                    catalog_sample_sha256=sample.digest,
                )
                run.transaction.checkpoint(
                    "catalog_rebuilt",
                    catalog_path=str(layout.archive_relative(destination)),
                    catalog_sha256=expected_hash,
                    catalog_sample_sha256=sample.digest,
                )
                return
    raise JobProtocolError


def publish_joined(  # noqa: PLR0913 - original issuer, joined data, frozen intent and target
    peer: ScopedCustodianPeer,
    attempt: ScopedTargetAttempt,
    root: PinnedJobRoot,
    plan: ScopedSyncPlan,
    config: ApplicationConfig,
    *,
    hooks: ExecutionHooks,
    run: ScopedRun,
    receipt: EffectPreparationReceipt,
    permit: PublicationPermit,
    started: datetime,
) -> RevisionManifest:
    layout = ArchiveLayout(root.path)
    transaction_id = TransactionId(plan.transaction_id)
    identity = plan.scope.identity
    sha = CommitSha(plan.scope.commit_sha)
    staging = layout.staging_for(transaction_id)
    if len(config.repositories) != 1:
        raise JobProtocolError
    repository = config.repositories[0]
    if (repository.type, repository.id, repository.revision) != (
        identity.type,
        identity.id,
        plan.desired_revision,
    ):
        raise JobProtocolError

    def current() -> None:
        hooks.require_control()
        attempt.require_phase(
            "transfer", intent_digest=receipt.intent_digest, plan_digest=receipt.plan_digest
        )
        root.revalidate()

    with adopting_payload(attempt, root, plan, receipt, permit) as (fd, payload, hashes):
        transaction = Transaction(layout, read_journal(layout, layout.journal(transaction_id)))
        attempt.check_capacity(
            root, remaining_bytes=plan.download_bytes + plan.staging_bytes + plan.margin_bytes
        )

        def cache_ready() -> None:
            current()
            transaction.checkpoint(
                "download_completed", commit_sha=sha, downloaded_bytes=receipt.transferred_bytes
            )

        snapshot, hashed = materialize_joined(
            plan,
            layout.hub_cache,
            fd,
            payload,
            hashes,
            require_original=current,
            cache_ready=cache_ready,
            joined_hash_bytes=receipt.hashed_bytes,
        )
    downloaded_at = transaction.journal.checkpoints[1].recorded_at
    transaction.checkpoint(
        "content_hashed",
        hashed_objects=hashed.hashed_objects,
        hashed_bytes=hashed.hashed_bytes,
        reused_digests=hashed.reused_digests,
    )
    verified_at = datetime.now(UTC)
    current()
    attempt.check_capacity(root, remaining_bytes=plan.staging_bytes + plan.margin_bytes)
    manifest = build_manifest(
        identity=identity,
        requested_revision=plan.desired_revision,
        commit_sha=sha,
        publication_id=new_publication_id(),
        publication_generation=next_generation(layout, identity, sha),
        publication_mode=config.storage.publication_mode,
        tree=plan.members,
        hashed=hashed,
        layout=layout.repository(identity),
        hub_endpoint=plan.endpoint,
        timeline=Timeline(started, started, downloaded_at, verified_at, datetime.now(UTC)),
        dependencies=detect_dependencies(
            snapshot, declared=repository.declared_dependencies, managed=hooks.managed_repositories
        ),
    )
    with ExitStack() as pins:
        prepared = _prepare_publication(
            layout,
            transaction,
            identity=identity,
            snapshot=snapshot,
            manifest=manifest,
            hashed=hashed,
            staging=staging,
            publication_mode=config.storage.publication_mode,
            cache_root=layout.hub_cache,
            pins=pins,
        )
        checkpoint = _publication_checkpoint(
            layout,
            manifest,
            phase="prepared",
            transaction_id=transaction_id,
            manifest_digest=prepared.comparison.manifest_sha256,
        ).model_copy(update={"phase": "publishing"})
        request = PublicationGuardRequest(
            stage="references", slot=attempt.slot_request(), permit=permit, checkpoint=checkpoint
        )
        with hold_publication(peer, request):
            current()
            _commit_publication_references(prepared)
    current()
    attempt.check_capacity(root, remaining_bytes=plan.margin_bytes)
    result = result_for_run(run, manifest, receipt)
    run.transaction.checkpoint(
        "repositories_processed", statuses={identity.selector: result.status}
    )
    _commit_catalog(
        peer,
        request,
        transaction,
        run=run,
        maximum_bytes=plan.margin_bytes,
        require_original=current,
    )
    finish_adopted_workspace(root, plan, receipt, permit, manifest, require_original=current)
    transaction.checkpoint(
        "publication_committed",
        state="committed",
        joined_preparation_sha256=receipt.digest,
        joined_domain_sha256=receipt.domain_result_digest,
        staging_absent=str(layout.archive_relative(staging.directory)),
    )
    transaction.commit()
    current()
    hooks.checkpoint(
        _publication_checkpoint(layout, manifest, phase="committed", transaction_id=transaction_id)
    )
    current()
    finish_scoped_run(run, config, manifest, result)
    current()
    return manifest
