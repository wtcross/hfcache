"""Reconcile immutable Sync preparation and read-only Verify against real filesystem identity."""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

import pytest

from hfcache.config import ApplicationConfig, HubConfig, RepositoryConfig, StorageConfig
from hfcache.credentials import ResolvedToken, TokenSource
from hfcache.hub import HubClient, RepositoryFacts
from hfcache.identity import CommitSha, RunId, TransactionId
from hfcache.job_contract import LibraryVersion, ProductPolicy
from hfcache.job_effect_protocol import (
    EffectPlanningTicket,
    EffectPreparationReceipt,
    EffectProposal,
    WorkerEffectPlan,
)
from hfcache.job_identity import specification_digest
from hfcache.job_models import TargetJobSubmission, TargetLibraryIntent
from hfcache.job_protocol import JobProtocolError, TargetAttemptScope, canonical_bytes
from hfcache.job_target import AttemptTarget, PhysicalOwner, TargetExecutionFacts
from hfcache.models import dump
from hfcache.paths import RepositoryLayout
from hfcache.publication import create_staging
from hfcache.scoped_preparation import (
    ScopedSyncPlan,
    ScopedVerifyPlan,
    encode_plan,
    pin_verification,
    plan_digest,
    plan_scoped_work,
)
from hfcache.scoped_workspace import (
    PreparedPayload,
    inspect_scoped_workspace,
    verify_result_digest,
)
from hfcache.storage_models import BoundStorageSpec, storage_spec_digest
from hfcache.transactions import open_transaction
from hfcache.verification import resolve_revision
from tests.unit.test_scoped_domain import _A, _B, _plan
from tests.unit.test_storage_provider_contract import _policy, _spec
from tests.unit.test_verification import ARCHIVE_ID, FINGERPRINT, MODEL, SHA_A, publish
from tests.unit.test_verification import (
    layout as archive,  # noqa: F401 - initialized real local archive
)


@dataclass(frozen=True)
class _LocalRoot:
    path: Path
    descriptor: int

    def revalidate(self) -> None:
        assert os.path.samestat(os.fstat(self.descriptor), self.path.lstat())


@contextmanager
def _pinned(layout):
    fd = os.open(layout.root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield _LocalRoot(layout.root, fd)
    finally:
        os.close(fd)


def _proposal(plan):
    verify = isinstance(plan, ScopedVerifyPlan)
    return EffectProposal(
        phase="verify" if verify else "transfer",
        plan_digest=plan_digest(plan),
        intent_digest=plan.scope.intent_digest,
        commit_sha=plan.scope.commit_sha,
        transaction_id=None if verify else plan.transaction_id,
        publication_id=plan.publication_id if verify else None,
        manifest_sha256=plan.manifest_sha256 if verify else None,
        workspace_bytes=0 if verify else plan.workspace_bytes,
        download_bytes=0 if verify else plan.download_bytes,
        staging_bytes=0 if verify else plan.staging_bytes,
        margin_bytes=0 if verify else plan.margin_bytes,
        total_bytes=10000000,
        free_bytes=9000000,
        allocation_unit=4096,
        reserve_bytes=4096,
        capacity_revision=0,
        root_device=plan.scope.root_device,
        root_inode=plan.scope.root_inode,
        file_slots=0 if verify else 1,
        hash_slots=1,
    )


def _receipt(plan, detail_digest, joins, read, objects):
    verify = isinstance(plan, ScopedVerifyPlan)
    scope = TargetAttemptScope(
        controller_id=ARCHIVE_ID,
        execution_id="1" * 32,
        target_id="default",
        archive_id=ARCHIVE_ID,
        job_id=plan.scope.job_id,
        attempt_id="3" * 32,
        epoch=2,
        worker_incarnation_id="2" * 32,
        target=AttemptTarget(
            target_id="default",
            archive_id=ARCHIVE_ID,
            spec_version=1,
            snapshot_digest=plan.scope.storage_digest,
        ),
    )
    return EffectPreparationReceipt(
        scope=scope,
        intent_digest=plan.scope.intent_digest,
        plan_digest=plan_digest(plan),
        phase="verify" if verify else "transfer",
        transaction_id=None if verify else plan.transaction_id,
        publication_id=plan.publication_id if verify else None,
        joins=joins,
        transferred_bytes=0 if verify else read,
        hashed_bytes=read,
        hashed_objects=objects,
        findings_count=0,
        findings_digest=hashlib.sha256(b"[]").hexdigest(),
        allocator_identity="6" * 64,
        domain_result_digest=detail_digest,
        verify_plan=encode_plan(plan).decode() if verify else None,
    )


def _real_scope(root):
    s = os.fstat(root.descriptor)
    return replace(_plan().scope, archive_id=ARCHIVE_ID, root_device=s.st_dev, root_inode=s.st_ino)


def test_inspect_sync_distinguishes_unissued_partial_closed_and_changed_original(archive):  # noqa: F811
    with _pinned(archive) as root:
        plan = replace(_plan(), scope=_real_scope(root))
        proposal = _proposal(plan)

        def inspect(receipt=None):
            return inspect_scoped_workspace(
                root, proposal, domain_run_id=plan.scope.run_id, receipt_digest=receipt
            )

        assert inspect().state == "absent"
        assert inspect("0" * 64).state == "uncertain"
        tx = TransactionId(plan.transaction_id)
        journal = open_transaction(
            archive,
            transaction_id=tx,
            operation="publication",
            run_id=RunId(plan.scope.run_id),
            archive_id=ARCHIVE_ID,
            config_fingerprint=FINGERPRINT,
            repository_type=plan.scope.repository_type,
            repository_id=plan.scope.repository_id,
            commit_sha=plan.scope.commit_sha,
        )
        assert inspect().state == "uncertain"
        staging = create_staging(archive, tx)
        journal.checkpoint(
            "staging_created",
            staging_path=str(archive.archive_relative(staging.directory)),
            prepared_plan_sha256=plan_digest(plan),
        )
        (staging.directory / "scoped-plan.json").write_bytes(encode_plan(plan))
        assert inspect().state == "partial"
        f = staging.directory / "scoped-payload"
        f.write_bytes(_A + _B)
        info = f.stat()
        payload = PreparedPayload(
            info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_size
        )
        directory = staging.directory.stat()
        joins = ("7" * 64, "8" * 64)
        record = {
            "plan_digest": plan_digest(plan),
            "payload": asdict(payload),
            "hashes": [hashlib.sha256(b).hexdigest() for b in (_A, _B)],
            "joins": joins,
            "allocator": "6" * 64,
            "directory": [directory.st_dev, directory.st_ino],
        }
        raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        (staging.directory / "scoped-closed.json").write_bytes(raw)
        receipt = _receipt(plan, hashlib.sha256(raw).hexdigest(), joins, len(_A) + len(_B), 2)
        (staging.directory / "scoped-receipt.json").write_bytes(canonical_bytes(receipt))
        closed = inspect(receipt.digest)
        assert closed.state == "closed"
        assert closed.receipt_digest == receipt.digest
        publish(archive, identity=plan.scope.identity, commit_sha="8" * 40)
        assert inspect(receipt.digest).state == "closed"
        repo = RepositoryLayout(archive=archive, identity=plan.scope.identity)
        sha = CommitSha(plan.scope.commit_sha)
        for unexpected in (
            repo.revision(sha),
            repo.revision_manifests(sha),
            repo.revision_ref(sha),
        ):
            unexpected.touch()
            assert inspect(receipt.digest).state == "uncertain"
            unexpected.unlink()
        current = repo.current_ref.read_bytes()
        repo.current_ref.write_bytes(current.replace(b"8" * 40, sha.encode()))
        assert inspect(receipt.digest).state == "uncertain"
        repo.current_ref.write_bytes(current)
        catalog = {
            "schema_version": 1,
            "generated_at": "2026-11-01T00:00:00Z",
            "repositories": [
                {
                    "repository_type": plan.scope.repository_type,
                    "repository_id": plan.scope.repository_id,
                    "revisions": [
                        {
                            "commit_sha": sha,
                            "outcome": "clean",
                            "verified_at": "2026-11-01T00:00:00Z",
                        }
                    ],
                }
            ],
        }
        archive.verification_catalog.write_text(json.dumps(catalog))
        assert inspect(receipt.digest).state == "uncertain"
        archive.verification_catalog.unlink()
        assert inspect(receipt.digest).state == "closed"
        assert inspect("9" * 64).state == "uncertain"
        (staging.directory / "unknown").touch()
        assert inspect(receipt.digest).state == "uncertain"
        (staging.directory / "unknown").unlink()
        f.write_bytes(_B + _A)
        assert inspect(receipt.digest).state == "uncertain"


def _verification_inputs(layout, root):
    target = resolve_revision(layout, MODEL, CommitSha(SHA_A)).target
    assert target is not None
    scope = replace(
        _real_scope(root), repository_type=MODEL.type, repository_id=MODEL.id, commit_sha=SHA_A
    )
    manifest = layout.published / target.reference.manifest
    info = target.tree.stat()
    plan = ScopedVerifyPlan(
        scope,
        target.reference.publication_id,
        target.reference.publication_generation,
        hashlib.sha256(manifest.read_bytes()).hexdigest(),
        hashlib.sha256(dump(target.manifest)).hexdigest(),
        hashlib.sha256(dump(target.reference)).hexdigest(),
        info.st_dev,
        info.st_ino,
    )
    return target, manifest, plan


@pytest.mark.parametrize("replace_entry", ["none", "reference", "manifest", "tree", "edit"])
def test_verifier_holds_original_objects_through_receipt(archive, replace_entry):  # noqa: F811
    publish(archive)
    with _pinned(archive) as root:
        target, manifest, plan = _verification_inputs(archive, root)
        error = nullcontext() if replace_entry == "none" else pytest.raises(JobProtocolError)
        with error, pin_verification(plan, root) as pinned:
            descriptors = tuple(
                p.descriptor for p in (pinned.reference, pinned.manifest, pinned.tree)
            )
            assert os.path.samestat(os.fstat(pinned.tree.descriptor), target.tree.lstat())
            if replace_entry == "tree":
                target.tree.rename(target.tree.with_suffix(".original"))
                target.tree.mkdir()
            elif replace_entry == "edit":
                manifest.write_bytes(manifest.read_bytes() + b"\n")
            elif replace_entry != "none":
                entry = pinned.reference if replace_entry == "reference" else pinned.manifest
                replacement = entry.path.with_suffix(".replacement")
                replacement.write_bytes(entry.path.read_bytes())
                replacement.replace(entry.path)
        for fd in descriptors:
            with pytest.raises(OSError, match="Bad file descriptor"):
                os.fstat(fd)


def test_verify_receipt_reopens_pinned_publication_and_rejects_stale_inputs(archive):  # noqa: F811
    publish(archive)
    with _pinned(archive) as root:
        target, manifest, plan = _verification_inputs(archive, root)
        scope = plan.scope
        proposal = _proposal(plan)
        total = sum(f.size for f in target.manifest.files)
        detail = verify_result_digest(
            plan,
            joined="7" * 64,
            allocator="6" * 64,
            read=total,
            objects=len(target.manifest.files),
            findings_count=0,
            findings_digest=hashlib.sha256(b"[]").hexdigest(),
        )
        receipt = _receipt(plan, detail, ("7" * 64,), total, len(target.manifest.files))
        raw = canonical_bytes(receipt)

        def inspect(data=raw, digest=receipt.digest):
            return inspect_scoped_workspace(
                root,
                proposal,
                domain_run_id=scope.run_id,
                receipt_digest=digest,
                verify_plan=encode_plan(plan),
                verify_receipt=data,
            )

        assert inspect().state == "verified_readonly"
        for count, findings, state in (
            (0, hashlib.sha256(b"[]").hexdigest(), "uncertain"),
            (1, hashlib.sha256(b"recorded_missing_finding").hexdigest(), "verified_readonly"),
        ):
            amended = receipt.model_copy(
                update={
                    "hashed_bytes": 0,
                    "hashed_objects": 0,
                    "findings_count": count,
                    "findings_digest": findings,
                    "domain_result_digest": verify_result_digest(
                        plan,
                        joined=receipt.joins[0],
                        allocator=receipt.allocator_identity,
                        read=0,
                        objects=0,
                        findings_count=count,
                        findings_digest=findings,
                    ),
                }
            )
            assert inspect(canonical_bytes(amended), amended.digest).state == state
        ref = RepositoryLayout(archive=archive, identity=MODEL).revision_ref(CommitSha(SHA_A))
        old = ref.with_suffix(".old")
        ref.rename(old)
        ref.symlink_to(old)
        assert inspect().state == "uncertain"
        ref.unlink()
        old.rename(ref)
        for approved, state in ((True, "absent"), (False, "uncertain")):
            assert (
                inspect_scoped_workspace(
                    root,
                    proposal,
                    domain_run_id=scope.run_id,
                    receipt_digest=None,
                    no_authorization=approved,
                ).state
                == state
            )
        assert (
            inspect_scoped_workspace(
                root,
                proposal,
                domain_run_id=scope.run_id,
                receipt_digest=receipt.digest,
                no_authorization=True,
            ).state
            == "uncertain"
        )
        assert inspect(raw + b"\n").state == "uncertain"
        manifest.write_bytes(manifest.read_bytes() + b"\n")
        assert inspect().state == "uncertain"


def _planning_ticket(layout, intent, case):
    policy = _policy()
    data = _spec(policy, original=True).model_dump(mode="json")
    data["snapshot"]["archive_id"] = ARCHIVE_ID
    data["original_root"] = str(layout.root)
    spec = BoundStorageSpec.model_validate(data)
    intent = intent.model_copy(
        update={
            "storage_snapshot_digest": storage_spec_digest(spec),
            "storage_spec_version": spec.spec_version,
        }
    )
    actor = {
        "instance_id": "1" * 32,
        "boot_id": ARCHIVE_ID,
        "pid": 41,
        "start_ticks": 7,
        "session_id": 41,
        "process_group": 41,
        "uid": 1000,
    }
    controller = {**actor, "instance_id": "2" * 32, "pid": 42}
    request = WorkerEffectPlan.model_validate(
        {
            "schema_version": 4,
            "action": "plan_effect",
            "role": "writer",
            "worker": actor,
            "binding": {
                "controller_id": ARCHIVE_ID,
                "execution_id": controller["instance_id"],
                "archive_id": ARCHIVE_ID,
                "target_id": "default",
            },
            "target_profile": {
                "policy_digest": policy.digest,
                "selection_digest": "3" * 64,
                "mount_namespace": 4,
            },
            "owner": {
                "process": controller,
                "selection_digest": "3" * 64,
                "transition_digest": "4" * 64,
                "archive_device": 2,
                "archive_inode": 7,
            },
        }
    )
    owner = PhysicalOwner(
        target_id=spec.target_id,
        archive_id=ARCHIVE_ID,
        endpoint="192.0.2.1",
        filesystem_id="nfs4:000000000000000a:0000000000000001",
        root_inode=layout.root.stat().st_ino,
    )
    return EffectPlanningTicket(
        schema_version=4,
        outcome="plan",
        ticket_id="8" * 32,
        request=request,
        job_id=case.scope.job_id,
        domain_run_id=case.scope.run_id,
        intent_digest=specification_digest(intent.model_dump(mode="json")),
        intent=intent,
        capacity_revision=3,
        storage=TargetExecutionFacts(spec=spec, policy=policy, owners=(owner,)),
    )


def test_cold_copy_plan_prices_remaining_capacity(archive, monkeypatch):  # noqa: F811

    repo = RepositoryConfig(id="birds/facts", type="dataset")
    policy = ProductPolicy(
        publication_mode="copy", minimum_free_space_gib=0, minimum_free_space_percent=10
    )
    config = ApplicationConfig(
        schema_version=1,
        hub=HubConfig(),
        storage=StorageConfig.model_validate(
            {
                "archive_root": str(archive.root),
                "archive_id": ARCHIVE_ID,
                "publication_mode": "copy",
                "minimum_free_space_gib": 0,
                "minimum_free_space_percent": 10,
            }
        ),
        repositories=(repo,),
    )
    intent = TargetLibraryIntent(
        schema_version=2,
        namespace="jobs-v2",
        command="sync",
        target_id="default",
        archive_id=ARCHIVE_ID,
        storage_spec_version=1,
        storage_snapshot_digest="f" * 64,
        authority_digest="e" * 64,
        policy_version=1,
        policy=policy,
        request=TargetJobSubmission(
            schema_version=2, namespace="jobs-v2", selectors=(repo.selector,)
        ),
        entries=(LibraryVersion(version=1, repository=repo),),
        managed_repositories=(repo.id,),
    )
    case = _plan()
    ticket = _planning_ticket(archive, intent, case)
    api = HubClient.of(ResolvedToken(TokenSource.NONE), endpoint=config.hub.endpoint)
    monkeypatch.setattr(
        HubClient,
        "repository",
        lambda _self, ident, _revision: RepositoryFacts(
            ident, CommitSha(case.scope.commit_sha), private=False, gated=False
        ),
    )
    monkeypatch.setattr(
        HubClient, "scoped_tree", lambda *_args, **_kwargs: nullcontext(iter(case.members))
    )
    monkeypatch.setattr(HubClient, "cold_members", lambda *_args, **_kwargs: True)
    monkeypatch.setattr("hfcache.scoped_hub.require_direct_members", lambda _plan, _client: None)
    before = set(archive.root.rglob("*"))
    with _pinned(archive) as root:
        proposal, plan = plan_scoped_work(ticket, config, root=root, client=api)
        assert isinstance(plan, ScopedSyncPlan)
        assert (proposal.plan_digest, proposal.intent_digest, proposal.capacity_revision) == (
            plan_digest(plan),
            ticket.intent_digest,
            3,
        )
        assert proposal.workspace_bytes >= sum(m.size for m in plan.members)
        assert proposal.download_bytes >= proposal.workspace_bytes
        assert proposal.staging_bytes == proposal.download_bytes
        assert proposal.margin_bytes > len(encode_plan(plan))
        assert proposal.reserve_bytes == proposal.total_bytes // 10
        assert (proposal.file_slots, proposal.hash_slots) == (1, 1)
        monkeypatch.setattr(HubClient, "cold_members", lambda *_args, **_kwargs: False)

        with pytest.raises(JobProtocolError):
            plan_scoped_work(ticket, config, root=root, client=api)
    assert set(archive.root.rglob("*")) == before
