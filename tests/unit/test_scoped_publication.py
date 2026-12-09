"""Exercise the joined native publication against an initialized local archive."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import scoped_publication, scoped_sync_run, scoped_workspace
from hfcache.config import ApplicationConfig, HubConfig, RepositoryConfig, StorageConfig
from hfcache.errors import SafetyError
from hfcache.hub import TreeEntry
from hfcache.identity import RunId, TransactionId
from hfcache.job_effect_protocol import (
    PublicationAuthorization,
    PublicationPermit,
    WorkerAdoptPrepared,
    WorkerEffectPins,
)
from hfcache.job_effect_recovery import PhysicalInspection, observe_workspace
from hfcache.job_execution import (
    ExecutionHooks,
    ExecutionProgress,
    LibraryMetadataEntry,
    LibraryMetadataSnapshot,
    execution_hooks,
)
from hfcache.job_protocol import JobProtocolError, canonical_bytes
from hfcache.job_publication_guard import CatalogSample, PublicationGuardReply
from hfcache.job_recovery import RecoveryCheckpoint, reconcile_attempt
from hfcache.locking import exclusive_lock
from hfcache.models import dump
from hfcache.paths import ArchiveLayout
from hfcache.preflight import storage_checks
from hfcache.publication import create_staging, read_reference
from hfcache.recovery import plan_recovery
from hfcache.scoped_preparation import encode_plan, plan_digest
from hfcache.scoped_publication_inventory import JournalInventory, JournalOwner, run_transaction_id
from hfcache.scoped_workspace import PreparedPayload
from hfcache.storage import parse_mount_table
from hfcache.transactions import open_transaction, read_journal
from tests.unit.test_scoped_domain import _plan
from tests.unit.test_scoped_workspace import _pinned, _proposal, _real_scope, _receipt
from tests.unit.test_verification import ARCHIVE_ID, nfs_line
from tests.unit.test_verification import layout as archive  # noqa: F401


def _inputs(root):
    data = b"joined native foreground publication"
    digest = hashlib.sha256(data).hexdigest()
    plan = replace(
        _plan(),
        scope=_real_scope(root),
        publication_enrollment="5" * 64,
        members=(
            TreeEntry(
                "data[1].bin", len(data), git_oid="d" * 40, lfs_sha256=digest, lfs_pointer_size=128
            ),
        ),
    )
    return plan, data


def _joined(layout, plan, data, fingerprint):
    digest = hashlib.sha256(data).hexdigest()
    tx = TransactionId(plan.transaction_id)
    journal = open_transaction(
        layout,
        transaction_id=tx,
        operation="publication",
        run_id=RunId(plan.scope.run_id),
        archive_id=ARCHIVE_ID,
        config_fingerprint=fingerprint,
        repository_type=plan.scope.repository_type,
        repository_id=plan.scope.repository_id,
        commit_sha=plan.scope.commit_sha,
    )
    stage = create_staging(layout, tx)
    journal.checkpoint(
        "staging_created",
        staging_path=str(layout.archive_relative(stage.directory)),
        prepared_plan_sha256=plan_digest(plan),
        publication_enrollment=plan.publication_enrollment,
    )
    (stage.directory / "scoped-plan.json").write_bytes(encode_plan(plan))
    spool = stage.directory / "scoped-payload"
    spool.write_bytes(data)
    st, directory = spool.stat(), stage.directory.stat()
    payload = PreparedPayload(
        st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_size
    )
    joins = ("7" * 64, "8" * 64)
    closed = canonical_bytes(
        {
            "plan_digest": plan_digest(plan),
            "payload": asdict(payload),
            "hashes": [digest],
            "joins": list(joins),
            "allocator": "6" * 64,
            "directory": [directory.st_dev, directory.st_ino],
        }
    )
    (stage.directory / "scoped-closed.json").write_bytes(closed)
    receipt = _receipt(
        plan, hashlib.sha256(closed).hexdigest(), joins=joins, read=len(data), objects=1
    )
    receipt = receipt.model_copy(
        update={
            "publication": PublicationAuthorization(
                enrollment=plan.publication_enrollment, challenge="2" * 32
            )
        }
    )
    (stage.directory / "scoped-receipt.json").write_bytes(canonical_bytes(receipt))
    permit = PublicationPermit.for_request(
        WorkerAdoptPrepared(
            schema_version=5,
            action="adopt_prepared",
            role="writer",
            capability="2" * 64,
            receipt=receipt,
        )
    )
    return plan, stage, data, receipt, permit


def _config(layout, plan):
    return ApplicationConfig(
        schema_version=1,
        hub=HubConfig(),
        storage=StorageConfig.model_validate(
            {
                "archive_root": str(layout.root),
                "archive_id": ARCHIVE_ID,
                "publication_mode": "hardlink",
                "minimum_free_space_gib": 0,
                "minimum_free_space_percent": 0,
            }
        ),
        repositories=(
            RepositoryConfig(type=plan.scope.repository_type, id=plan.scope.repository_id),
        ),
    )


def _inventory(plan, config):
    owner = JournalOwner(
        config_fingerprint=config.fingerprint(),
        transaction_id=plan.transaction_id,
        run_id=plan.scope.run_id,
        repository_type=plan.scope.repository_type,
        repository_id=plan.scope.repository_id,
        commit_sha=plan.scope.commit_sha,
        plan_digest=plan_digest(plan),
        publication_enrollment=plan.publication_enrollment,
    )
    return JournalInventory(request_digest="2" * 64, validation_operation="f" * 32, owners=(owner,))


def _exercise(path, conflict):  # noqa: PLR0915 - follow both journals through the same attempt
    layout = ArchiveLayout(Path(path))
    with _pinned(layout) as root, pytest.MonkeyPatch.context() as patch:
        plan, data = _inputs(root)
        initial = _receipt(plan, "d" * 64, ("7" * 64, "8" * 64), len(data), 1)
        slot = WorkerEffectPins(
            schema_version=4,
            action="effect_pins",
            role="writer",
            scope=initial.scope,
            capability="2" * 64,
            phase="transfer",
            intent_digest=initial.intent_digest,
            plan_digest=initial.plan_digest,
            challenge="2" * 32,
        )
        capacities, checkpoints, periods = [], [], []

        def require_phase(phase, *, intent_digest, plan_digest):
            assert (phase, intent_digest, plan_digest) == (
                "transfer",
                receipt.intent_digest,
                receipt.plan_digest,
            )
            root.revalidate()

        attempt = SimpleNamespace(
            claim=SimpleNamespace(grant=SimpleNamespace(scope=initial.scope)),
            allocator_identity=initial.allocator_identity,
            slot_request=lambda: slot,
            require_phase=require_phase,
            check_capacity=lambda _root, *, remaining_bytes: capacities.append(remaining_bytes),
        )
        patch.setattr(
            scoped_workspace, "_require_original", lambda _attempt, _root, _plan: root.revalidate()
        )

        @contextmanager
        def guard(_peer, request):
            assert request.slot == slot
            assert request.permit == permit
            assert request.checkpoint == checkpoints[-1]
            assert checkpoints[-1].phase == "publishing"
            periods.append(request.stage)
            stale = periods == ["references", "catalog"]
            if request.stage == "catalog":
                assert request.catalog_version == (1 if stale else 2)
            if conflict and not stale and request.stage == "catalog":
                (stage.directory / "unexplained").write_bytes(b"preserve")
            yield PublicationGuardReply(
                state="resample" if stale else "ready",
                request_digest=request.digest,
                challenge="4" * 32,
                catalog_version=2 if request.stage == "catalog" else 1,
            )

        patch.setattr(scoped_publication, "hold_publication", guard)

        def sample(_peer, request):
            version = len(periods)
            entry = LibraryMetadataEntry(
                repository_type=cast("Any", plan.scope.repository_type),
                repository_id=plan.scope.repository_id,
                version=version,
                enabled=True,
                revision=f"branch-{version}",
                tags=(),
            )
            return CatalogSample(
                request_digest=request.model_copy(update={"stage": "sample"}).digest,
                catalog_version=version,
                metadata=LibraryMetadataSnapshot(
                    schema_version=1, observed_at=datetime.now(UTC), entries=(entry,)
                ),
            )

        patch.setattr(scoped_publication, "sample_catalog", sample)
        config = _config(layout, plan)
        started = datetime.now(UTC)
        recorded = []
        progress: list[ExecutionProgress] = []
        hooks = ExecutionHooks(
            config_fingerprint=config.fingerprint(),
            transaction=recorded.append,
            managed_repositories=(),
            pinned_shas={},
            metadata=LibraryMetadataSnapshot(schema_version=1, observed_at=started, entries=()),
            resolved=lambda *_args: None,
            checkpoint=checkpoints.append,
            progress=progress.append,
        )
        inventory = _inventory(plan, config)
        patch.setattr(scoped_sync_run, "original_inventory", lambda *_args: inventory)
        patch.setattr(
            scoped_sync_run,
            "storage_checks",
            lambda layout, **kwargs: storage_checks(
                layout, table=parse_mount_table(nfs_line(str(layout.root))), **kwargs
            ),
        )
        with execution_hooks(hooks):
            original_run = scoped_sync_run.begin_scoped_run(
                cast("Any", None),
                cast("Any", attempt),
                cast("Any", root),
                plan,
                config,
                hooks=hooks,
            )
            assert recorded == [run_transaction_id(plan.transaction_id)]
            plan, stage, data, receipt, permit = _joined(layout, plan, data, config.fingerprint())
            hooks.record_progress(
                ExecutionProgress(
                    plan.scope.repository_type,
                    plan.scope.repository_id,
                    "verification_read_bytes",
                    receipt.hashed_bytes,
                    None,
                )
            )

            def run():
                return scoped_publication.publish_joined(
                    cast("Any", None),
                    cast("Any", attempt),
                    cast("Any", root),
                    plan,
                    config,
                    hooks=hooks,
                    run=original_run,
                    receipt=receipt,
                    permit=permit,
                    started=started,
                )

            if conflict:
                with pytest.raises(JobProtocolError):
                    run()
                assert (stage.directory / "unexplained").read_bytes() == b"preserve"
                assert (stage.directory / "scoped-payload").read_bytes() == data
                assert plan_recovery(layout, stale_staging_age_hours=0).blocked
            else:
                manifest = run()
                reads = [event for event in progress if event.metric == "verification_read_bytes"]
                assert sum(event.delta for event in reads) == receipt.hashed_bytes + len(data)
                assert [event.total for event in reads if event.total is not None] == [
                    sum(event.delta for event in reads)
                ]
                ref = read_reference(layout, layout.repository(plan.scope.identity).current_ref)
                assert ref.publication_id == manifest.publication_id
                assert (layout.published / ref.tree / plan.members[0].path).read_bytes() == data
                assert not stage.directory.exists()
                assert original_run.transaction.journal.state == "committed"
                assert len(original_run.transaction.journal.checkpoints) == 7
                (report,) = layout.runs.glob(f"*-{plan.scope.run_id}.json")
                actual = json.loads(report.read_bytes())
                assert actual["repositories"][0]["publication_id"] == manifest.publication_id
                assert actual["totals"]["published_bytes"] == len(data)
                assert (
                    json.loads(layout.repositories_catalog.read_bytes())["repositories"][0][
                        "requested_revision"
                    ]
                    == "branch-2"
                )
                assert (
                    json.loads(layout.repositories_catalog.read_bytes())["repositories"][0][
                        "repository_id"
                    ]
                    == plan.scope.repository_id
                )
                journal = read_journal(
                    layout, layout.journal(TransactionId(plan.transaction_id))
                ).journal
                assert journal.state == "committed"
                assert len(journal.checkpoints) == 10
                assert checkpoints[-1].manifest_sha256 == hashlib.sha256(dump(manifest)).hexdigest()
                assert set(recorded) == {
                    plan.transaction_id,
                    run_transaction_id(plan.transaction_id),
                }
                _observe_completed(root, plan, receipt, checkpoints, config)
        assert [entry.phase for entry in checkpoints] == (
            ["prepared", "publishing"] if conflict else ["prepared", "publishing", "committed"]
        )
        assert capacities == sorted(capacities, reverse=True)
        assert periods == ["references", "catalog", "catalog"]


def _observe_completed(root, plan, receipt, checkpoints, config):
    layout = ArchiveLayout(root.path)
    transactions = sorted((plan.transaction_id, run_transaction_id(plan.transaction_id)))
    inspection = PhysicalInspection(
        proposal=_proposal(plan).model_copy(
            update={"publication_enrollment": plan.publication_enrollment}
        ),
        authorized=True,
        prepared_digest=receipt.digest,
        prepared_json=canonical_bytes(receipt).decode(),
    )
    with exclusive_lock(root.path.parent / "observer.lock", command="recover", wait_seconds=0):

        def reconcile():
            return reconcile_attempt(
                layout,
                archive_id=plan.scope.archive_id,
                domain_run_id=plan.scope.run_id,
                transactions=tuple(transactions),
                config_fingerprint=config.fingerprint(),
                checkpoints=tuple(RecoveryCheckpoint(0, c) for c in checkpoints),
            )

        def observe(decision, effect=inspection):
            return observe_workspace(root, effect, plan.scope.run_id, decision)

        decision = reconcile()
        assert decision.disposition == "complete", decision.evidence
        observed = observe(decision)
        assert observed.state == "published"
        assert observed.receipt_digest == receipt.digest
        assert (
            observe(replace(decision, publications=decision.publications[:-1])).state == "uncertain"
        )
        wrong = receipt.model_copy(
            update={"publication": receipt.publication.model_copy(update={"challenge": "1" * 32})}
        )
        assert (
            observe(
                decision,
                inspection.model_copy(
                    update={
                        "prepared_digest": wrong.digest,
                        "prepared_json": canonical_bytes(wrong).decode(),
                    }
                ),
            ).state
            == "uncertain"
        )
        reference = read_reference(layout, layout.repository(plan.scope.identity).current_ref)
        (layout.published / reference.tree / plan.members[0].path).chmod(0o600)
        (layout.published / reference.tree / plan.members[0].path).write_bytes(
            b"x" * len(b"joined native foreground publication")
        )
        changed = reconcile()
        assert changed.disposition == "hold"
        assert observe(changed).state == "uncertain"


@pytest.mark.parametrize(
    "changed",
    [
        "none",
        "missing owner",
        "wrong fingerprint",
        "wrong enrollment",
        "own journal",
        "other filename",
        "missing directory",
    ],
)
def test_scoped_preflight_checks_the_original_sibling(archive, changed):  # noqa: F811
    with _pinned(archive) as root:
        plan, _ = _inputs(root)
        config = _config(archive, plan)
        inventory = _inventory(plan, config)
        (own,) = inventory.owners
        sibling = own.model_copy(
            update={
                "transaction_id": "e" * 32,
                "run_id": "a" * 32,
                "repository_id": "fixture/sibling",
                "plan_digest": "c" * 64,
            }
        )
        entry = own if changed == "own journal" else sibling
        txn = open_transaction(
            archive,
            transaction_id=TransactionId(entry.transaction_id),
            operation="publication",
            run_id=RunId(entry.run_id),
            archive_id=plan.scope.archive_id,
            config_fingerprint=config.fingerprint(),
            repository_type=entry.repository_type,
            repository_id=entry.repository_id,
            commit_sha=entry.commit_sha,
        )
        txn.checkpoint(
            "staging_created",
            prepared_plan_sha256=entry.plan_digest,
            publication_enrollment=entry.publication_enrollment,
        )
        if changed == "wrong fingerprint":
            sibling = sibling.model_copy(update={"config_fingerprint": "9" * 64})
        if changed == "wrong enrollment":
            sibling = sibling.model_copy(update={"publication_enrollment": "b" * 64})
        if changed == "other filename":
            txn.path.rename(archive.journal(TransactionId("2" * 32)))
        if changed == "missing directory":
            archive.transactions.rename(archive.transactions.with_name("preserved-transactions"))
        observation = inventory.model_copy(
            update={"owners": (own,) if changed == "missing owner" else (own, sibling)}
        )
        if changed == "none":
            assert scoped_sync_run._inspect_journals(archive, plan, observation, 24) == (
                [sibling.transaction_id],
                [],
            )
        else:
            with pytest.raises((SafetyError, OSError)):
                scoped_sync_run._inspect_journals(archive, plan, observation, 24)


@pytest.mark.parametrize(
    "change", ["before scan", "after scan", "unattributed", "unrelated change", "new validation"]
)
def test_scoped_preflight_resamples_a_changing_sibling_roster(archive, monkeypatch, change):  # noqa: F811
    with _pinned(archive) as root:
        plan, _ = _inputs(root)
        config = _config(archive, plan)
        original = _inventory(plan, config)
        (own,) = original.owners
        sibling = own.model_copy(
            update={
                "transaction_id": "e" * 32,
                "run_id": "a" * 32,
                "repository_id": "fixture/sibling",
                "plan_digest": "c" * 64,
            }
        )
        updated = original.model_copy(update={"owners": (own, sibling)})
        if change == "new validation":
            updated = updated.model_copy(update={"validation_operation": "d" * 32})
        if change == "unrelated change":
            other = sibling.model_copy(update={"transaction_id": "f" * 32})
            updated = updated.model_copy(update={"owners": (own, other)})
        samples = []
        recorded = []

        def sample(_peer, _slot):
            inventory = original if not samples or change == "unattributed" else updated
            samples.append(inventory)
            if len(samples) == (2 if change == "after scan" else 1):
                open_transaction(
                    archive,
                    transaction_id=TransactionId(sibling.transaction_id),
                    operation="publication",
                    run_id=RunId(sibling.run_id),
                    archive_id=plan.scope.archive_id,
                    config_fingerprint=sibling.config_fingerprint,
                    repository_type=sibling.repository_type,
                    repository_id=sibling.repository_id,
                    commit_sha=sibling.commit_sha,
                ).checkpoint(
                    "staging_created",
                    prepared_plan_sha256=sibling.plan_digest,
                    publication_enrollment=sibling.publication_enrollment,
                )
            return inventory

        monkeypatch.setattr(scoped_sync_run, "original_inventory", sample)
        monkeypatch.setattr(
            scoped_sync_run,
            "storage_checks",
            lambda layout, **kwargs: storage_checks(
                layout, table=parse_mount_table(nfs_line(str(layout.root))), **kwargs
            ),
        )
        attempt = SimpleNamespace(
            slot_request=lambda: SimpleNamespace(plan_digest=own.plan_digest),
            check_capacity=lambda *_args, **_kwargs: None,
        )
        hooks = ExecutionHooks(
            config_fingerprint=config.fingerprint(),
            transaction=recorded.append,
            managed_repositories=(),
            pinned_shas={},
            metadata=LibraryMetadataSnapshot(
                schema_version=1, observed_at=datetime.now(UTC), entries=()
            ),
            resolved=lambda *_args: None,
            checkpoint=lambda _checkpoint: None,
        )

        def begin():
            return scoped_sync_run.begin_scoped_run(
                cast("Any", None),
                cast("Any", attempt),
                cast("Any", root),
                plan,
                config,
                hooks=hooks,
            )

        with execution_hooks(hooks):
            if change in {"unattributed", "unrelated change", "new validation"}:
                with pytest.raises(JobProtocolError):
                    begin()
                assert recorded == [sibling.transaction_id]
                assert len(samples) <= 2
            else:
                run = begin()
                assert recorded == [sibling.transaction_id, run_transaction_id(plan.transaction_id)]
                assert run.transaction.journal.checkpoints[-1].evidence[
                    "active_scoped_transaction_ids"
                ] == [sibling.transaction_id]
                assert len(samples) == 3


@pytest.mark.parametrize("conflict", [False, True])
def test_joined_writer_publishes_or_preserves_original_workspace(archive, conflict):  # noqa: F811
    script = (
        "from tests.unit.test_scoped_publication import _exercise; import sys; "
        "_exercise(sys.argv[1], sys.argv[2]=='1')"
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(archive.root), str(int(conflict))],
        capture_output=True,
        check=False,
        timeout=70,
        start_new_session=True,
    )
    assert result.returncode == 0, result.stderr.decode()


def test_original_socket_and_sql_guard_retains_the_kernel_range_on_lost_ack(tmp_path):
    result = subprocess.run(
        [sys.executable, "-B", "-m", "tests.fixtures.scoped_guard_run", str(tmp_path)],
        start_new_session=True,
        capture_output=True,
        check=False,
        timeout=45,
    )
    assert result.returncode == 0, result.stderr.decode()
