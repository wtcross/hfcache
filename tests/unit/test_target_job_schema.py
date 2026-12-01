"""INV-025/026: schema 19 preserves populated claims and seals one immutable destination."""

import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

import hfcache.read_database as database
from hfcache.errors import RequestError, SafetyError
from hfcache.job_action_models import JobRetrySubmission
from hfcache.job_controller import JobController
from hfcache.job_identity import JobCommand
from hfcache.job_models import TargetJobSubmission, TargetVerificationSubmission
from hfcache.job_protocol import OutcomePayload, ResolvedPayload, WorkerClaim
from hfcache.job_state import JobState
from hfcache.job_target import NativeTargetRegistration
from hfcache.library_state import LibraryState
from hfcache.read_database import ReadIndexConstraintError
from hfcache.reporting import RepositoryRunResult
from hfcache.scoped_job_schema import SCOPED_JOB_SCHEMA
from hfcache.storage_job_scope import admitted_job_storage_spec, job_storage_scope_view
from hfcache.storage_models import (
    BindStorageTarget,
    EditStorageTarget,
    RegisterStorageTarget,
    SavePlacementLibraryEntry,
)
from hfcache.storage_provider_state import StorageProviderState
from hfcache.storage_state import TargetState
from hfcache.target_job_schema import TARGET_JOB_SCHEMA, target_job_schema_current
from tests.fixtures import examples
from tests.fixtures.storage_examples import OTHER_ARCHIVE, policy
from tests.unit.test_job_attempt_schema import _all
from tests.unit.test_job_controller import (
    KEY,
    _checkpoint,
    _claim,
    _domain_result,
    _report,
    _started,
    _worker,
)
from tests.unit.test_job_recovery import _joined_failure
from tests.unit.test_job_state import WRITER, _open
from tests.unit.test_library_state import ADMIN, DATASET, MODEL
from tests.unit.test_storage_provider_inventory import (
    SCOPE,
    commit_identity,
    known_original,  # noqa: F401 - actual native provider identity fixture
    publication,
)
from tests.unit.test_storage_provider_state import admitted, provider, submission  # noqa: F401


def test_populated_schema18_rebuild_preserves_global_uncertainty_and_all_evidence(
    tmp_path, monkeypatch
):
    companion = tmp_path / "companion"
    companion.touch(mode=0o600)
    with monkeypatch.context() as old:
        old.setattr(database, "MIGRATIONS", database.MIGRATIONS[:18])
        with _open(tmp_path) as (index, library, jobs):
            targets = TargetState(index, library.bootstrap, policy())
            target = targets.create(
                RegisterStorageTarget(
                    name="Second", binding_id="second", expected_archive_id=OTHER_ARCHIVE
                ),
                ADMIN,
            )
            provider = StorageProviderState(targets)
            operation = provider.admit(
                target.target_id, submission(target), ADMIN, "pending-target"
            )
            controller = JobController(
                jobs, worker_secret=KEY, intent_lock_path=companion, authorize=lambda _p, _c: True
            )
            try:
                with _worker(companion) as (child, peer):
                    context = index, library, jobs, controller, companion, child, peer
                    lease = _joined_failure(context)
                    retried = _claim(controller, peer).lease
                    assert lease.scope.job_id == retried.scope.job_id
                    _started(context, retried)
                    future = datetime.now(UTC) + timedelta(hours=1)
                    controller._clock = lambda: future
                    assert controller.mark_suspect() == 1
            finally:
                controller.close()
            assert job_storage_scope_view(index, lease.scope.job_id).bound is False
            assert operation.state == "queued"
            image = index.path
    with closing(sqlite3.connect(image, isolation_level=None)) as native:
        native.execute("PRAGMA foreign_keys=ON")
        before = _all(native)
        schema = dict(native.execute("SELECT name,sql FROM sqlite_schema"))
        native.execute("BEGIN IMMEDIATE")
        for sql in TARGET_JOB_SCHEMA:
            native.execute(sql)
        assert native.execute("PRAGMA foreign_key_check").fetchall() == []
        native.execute("COMMIT")
        after = dict(native.execute("SELECT name,sql FROM sqlite_schema"))
        changed = {name for name in after if schema[name] != after[name]}
        assert changed == {
            "job_specifications",
            "job_attempts",
            "attempt_begin_claimed",
            "job_storage_scope_seal",
            "job_storage_scope_insert",
            "job_storage_scope_capture",
        }
        assert set(schema) == set(after)
        assert before == _all(native)
        assert native.execute(
            "SELECT attempt_number,state FROM job_attempts ORDER BY 1"
        ).fetchall() == [
            (1, "stopped"),
            (2, "uncertain"),
        ]
        assert target_job_schema_current(native, 19)
        _upgrade_with_uncertain_predecessor(native, before)


def _upgrade_with_uncertain_predecessor(native, before):
    native.execute("SAVEPOINT old_catalog")
    native.execute("DROP INDEX one_active_archive_workflow")
    assert not target_job_schema_current(native, 19)
    native.execute("ROLLBACK TO old_catalog")
    for sql in SCOPED_JOB_SCHEMA:
        native.execute(sql)
    assert native.execute("PRAGMA foreign_key_check").fetchall() == []
    assert target_job_schema_current(native, 20)
    migrated = _all(native)
    assert {name: migrated[name] for name in before} == before
    assert migrated["job_scoped_grants"] == []
    assert migrated["archive_execution_mode"] == [(1, "global", None, None)]
    assert migrated["archive_handover_hold"] == [(1, 0, None)]
    native.execute("RELEASE old_catalog")


def test_one_negotiated_library_target_is_sealed_and_mixed_selection_leaves_zero_rows(tmp_path):
    request = TargetJobSubmission(schema_version=2, namespace="jobs-v2")
    with _open(tmp_path) as (index, library, jobs):
        targets = TargetState(index, library.bootstrap, policy())
        target = targets.create(
            RegisterStorageTarget(
                name="Second", binding_id="second", expected_archive_id=OTHER_ARCHIVE
            ),
            ADMIN,
        )
        model = library.get(*MODEL)
        library.save_placement(
            SavePlacementLibraryEntry(
                expected_version=model.version,
                repository=model.repository,
                desired_target_id=target.target_id,
                expected_target_version=target.version,
            ),
            ADMIN,
        )

        def admit(key, body=request):
            return jobs.admit(
                JobCommand.SYNC, body, WRITER, key, target_execution_available=lambda _c: True
            )

        first = admit("target")
        second = admit("another-key")
        assert second.coalesced
        assert first.job.job_id == second.job.job_id
        scope = job_storage_scope_view(index, first.job.job_id)
        spec = admitted_job_storage_spec(index, first.job.job_id)
        assert scope.target_id == spec.target_id == target.target_id
        assert scope.archive_id == spec.archive_id == OTHER_ARCHIVE
        dataset = library.get(*DATASET)
        library.save_placement(
            SavePlacementLibraryEntry(
                expected_version=dataset.version,
                repository=dataset.repository.model_copy(update={"enabled": True}),
                desired_target_id="default",
                expected_target_version=1,
            ),
            ADMIN,
        )
        with pytest.raises(RequestError) as mixed:
            admit("mixed")
        assert mixed.value.status_code == 409
        with index.snapshot() as snap:
            assert snap.query("SELECT COUNT(*) FROM jobs") == ((1,),)
            assert snap.query("SELECT COUNT(*) FROM job_bindings") == ((2,),)
            assert snap.query("SELECT schema_version FROM job_specifications") == ((2,),)
            assert snap.query("SELECT COUNT(*) FROM job_items") == ((1,),)
        draining = targets.edit(
            target.target_id,
            EditStorageTarget(
                expected_version=target.version,
                name="Renamed",
                desired_state="draining",
            ),
            ADMIN,
        )
        assert admit("target").job.job_id == first.job.job_id
        with pytest.raises(RequestError):
            targets.edit(
                target.target_id,
                EditStorageTarget(
                    expected_version=draining.version,
                    name="Renamed",
                    desired_state="disabled",
                ),
                ADMIN,
            )
        assert admitted_job_storage_spec(index, first.job.job_id) == spec


def test_verify_chooses_exact_publication_on_either_target_independent_of_library(tmp_path):
    revision = f"model:{examples.REPOSITORY_ID}@{examples.SHA}"
    with _open(tmp_path) as (index, library, jobs):
        targets = TargetState(index, library.bootstrap, policy())
        original = targets.bind(
            "default",
            BindStorageTarget(expected_version=1, expected_spec_version=1, binding_id="original"),
            ADMIN,
        )
        other = targets.create(
            RegisterStorageTarget(
                name="Other", binding_id="second", expected_archive_id=OTHER_ARCHIVE
            ),
            ADMIN,
        )
        accepted = []
        for target in (original, other):
            request = TargetVerificationSubmission(
                schema_version=2,
                namespace="jobs-v2",
                mode="revision",
                revision=revision,
                target_id=target.target_id,
                publication_id=examples.PUBLICATION,
            )
            accepted.append(
                jobs.admit(
                    JobCommand.VERIFY,
                    request,
                    WRITER,
                    target.target_id,
                    target_execution_available=lambda _c: True,
                ).job
            )
            detail = jobs.get(accepted[-1].job_id)
            assert detail.intent.request == request
            assert admitted_job_storage_spec(index, detail.job.job_id).target_id == target.target_id
        assert accepted[0].intent_digest != accepted[1].intent_digest
        with pytest.raises(RequestError) as changed:
            jobs.admit(JobCommand.VERIFY, request, WRITER, original.target_id)
        assert changed.value.status_code == 409
        assert jobs.admit(JobCommand.VERIFY, request, WRITER, other.target_id).job == accepted[1]


@pytest.fixture
def two_proven_targets(known_original):  # noqa: F811 - shared pytest fixture
    return _seal_two_targets(known_original)


def _seal_two_targets(original_fixture, *, physical=("0x22", "10")):
    owner, config, targets, other, provider_state = original_fixture
    op = admitted(original_fixture)
    context = provider_state.claim_with_context(
        op.operation_id,
        "2" * 32,
        provider_state.request(op.operation_id).digest,
        scope=SCOPE,
    )
    proof, custody = publication(provider_state, op, "2" * 32, physical=physical, context=context)
    commit_identity(provider_state, op, proof, custody)
    for number, migration in enumerate(database.MIGRATIONS[15:], 16):
        owner.connection.execute("BEGIN")
        for sql in migration.statements:
            owner.connection.execute(sql)
        owner.connection.execute(
            "INSERT INTO read_index_schema VALUES(?,?)", (number, migration.checksum)
        )
        owner.connection.execute("COMMIT")
    owner.runtime = {"controller_id": owner.query("SELECT controller_id FROM controller")[0][0]}
    library = LibraryState(owner.index, config)
    return owner, JobState(library), targets, other, provider_state


def _place(library, target):
    current = library.get_placement(*MODEL)
    return library.save_placement(
        SavePlacementLibraryEntry(
            expected_version=current.version,
            repository=current.repository,
            desired_target_id=target.target_id,
            expected_target_version=target.version,
        ),
        ADMIN,
    )


def _admit_target(jobs, key, command=JobCommand.SYNC):
    return jobs.admit(
        command,
        TargetJobSubmission(schema_version=2, namespace="jobs-v2"),
        WRITER,
        key,
        target_execution_available=lambda _c: True,
    ).job


def _controller_claim(controller, jobs, job, peer):
    # Only the native SQL/intent boundary is under test. Physical launch/custody
    # and target capability negotiation are exercised by the separate worker tests.
    request = WorkerClaim(
        schema_version=2,
        action="claim",
        progress_version=1,
        recovery_version=1,
        role="writer",
        worker=peer.identity,
        binding=controller.binding,
        target_profile=NativeTargetRegistration(
            policy_digest="1" * 64, selection_digest="2" * 64, mount_namespace=1
        ),
    )
    return controller._claim(jobs.get(job.job_id), request, jobs.library.metadata_snapshot())


@pytest.mark.parametrize("same_target", [True, False])
def test_target_pointer_ack_uses_sealed_request_order_and_archive_identity(
    two_proven_targets, tmp_path, monkeypatch, same_target
):
    # Drive the selected SQL owner with real worker receipts, independently of native mounting.
    monkeypatch.setattr(JobController, "_target_owner_current", lambda _self: True)
    owner, jobs, targets, other, _provider = two_proven_targets
    _place(jobs.library, other)
    older = _admit_target(jobs, "old-selection")
    destination = other if same_target else targets.get("default")
    first = jobs.library.get_placement(*MODEL)
    jobs.library.save_placement(
        SavePlacementLibraryEntry(
            expected_version=first.version,
            repository=first.repository.model_copy(update={"revision": "next-alias"}),
            desired_target_id=destination.target_id,
            expected_target_version=destination.version,
        ),
        ADMIN,
    )
    newer = _admit_target(jobs, "new-selection")
    assert older.job_id != newer.job_id
    companion = tmp_path / "companion"
    companion.touch(mode=0o600)
    controller = JobController(
        jobs, worker_secret=KEY, intent_lock_path=companion, authorize=lambda *_: True
    )
    try:
        with _worker(companion) as (child, peer):
            context = (owner.index, jobs.library, jobs, controller, companion, child, peer)
            controller._register(peer.identity, "writer")
            controller.resume()
            for job in (newer, older):
                lease = _controller_claim(controller, jobs, job, peer).lease
                _started(context, lease)
                _report(
                    controller,
                    peer,
                    lease,
                    2,
                    ResolvedPayload(
                        kind="resolved",
                        repository_type=MODEL[0],
                        repository_id=MODEL[1],
                        commit_sha=examples.SHA,
                    ),
                    ordinal=0,
                )
                if job == older and same_target:
                    with pytest.raises(database.ReadIndexConstraintError):
                        _report(
                            controller, peer, lease, 3, _checkpoint("retained_reference"), ordinal=0
                        )
                    assert owner.query(
                        "SELECT last_sequence FROM job_attempts WHERE attempt_id=?",
                        (lease.scope.attempt_id,),
                    ) == ((2,),)
                    break
                _report(controller, peer, lease, 3, _checkpoint("retained_reference"), ordinal=0)
                row = RepositoryRunResult(
                    repository_type=MODEL[0],
                    repository_id=MODEL[1],
                    requested_revision=lease.intent.entries[0].repository.revision,
                    resolved_commit_sha=examples.SHA,
                    publication_id=examples.PUBLICATION,
                    status="skipped",
                )
                _report(
                    controller,
                    peer,
                    lease,
                    4,
                    OutcomePayload(
                        kind="outcome", envelope=_domain_result(lease, repositories=(row,))
                    ),
                )
                assert jobs.get(job.job_id).job.state == "succeeded"
    finally:
        controller.close()


@pytest.mark.parametrize("observer", [False, True], ids=["local-owner", "separate-observer"])
def test_stopped_target_requires_its_proven_root_before_reconciliation(  # noqa: PLR0915 - one joined process, mount and SQL lifecycle
    tmp_path, monkeypatch, request, observer
):
    from functools import partial  # noqa: PLC0415

    from hfcache import locking, preflight  # noqa: PLC0415
    from hfcache.archive import initialize_archive  # noqa: PLC0415
    from hfcache.job_target_execution import NativeJobTargets  # noqa: PLC0415
    from hfcache.job_target_state import read_target_execution_facts  # noqa: PLC0415
    from hfcache.library_models import SaveProductPolicy  # noqa: PLC0415
    from hfcache.paths import ArchiveLayout  # noqa: PLC0415
    from hfcache.storage import parse_mount_table  # noqa: PLC0415
    from tests.unit import test_storage_provider_state as provider_fixture  # noqa: PLC0415
    from tests.unit.test_job_recovery import _fence, _stop  # noqa: PLC0415
    from tests.unit.test_job_worker import _fixture_native  # noqa: PLC0415
    from tests.unit.test_target_job_recovery_observer import (  # noqa: PLC0415
        assert_replacement_qualification,
        recover_with_observer,
    )
    from tests.unit.test_verification import nfs_line  # noqa: PLC0415

    managed = tmp_path / "managed"
    policy_value = policy().model_copy(update={"managed_mount_base": str(managed)})
    monkeypatch.setattr(provider_fixture, "policy", lambda: policy_value)
    original = request.getfixturevalue("known_original")
    _, config, _, other, _ = original
    layout = ArchiveLayout(managed / other.target_id)
    layout.root.mkdir(parents=True)
    table = parse_mount_table(nfs_line(str(layout.root)))
    initialize_archive(layout, archive_id=OTHER_ARCHIVE, table=table)
    owner, jobs, _, _, _ = _seal_two_targets(
        original, physical=(hex(os.statvfs(layout.root).f_fsid), str(layout.root.stat().st_ino))
    )
    product = jobs.library.policy()
    jobs.library.save_policy(
        SaveProductPolicy(
            expected_version=product.version,
            policy=product.policy.model_copy(
                update={"minimum_free_space_gib": 0, "minimum_free_space_percent": 0}
            ),
        ),
        ADMIN,
    )
    _place(jobs.library, other)
    job = _admit_target(jobs, "stopped-target")
    facts = read_target_execution_facts(owner.index, job.job_id)
    current_policy = policy_value.model_copy(update={"version": policy_value.version + 1})
    fixture = {
        "kernel": 2,
        "facts": facts.model_dump(mode="json"),
        "policy": current_policy.model_dump(mode="json"),
    }
    companion = tmp_path / "companion"
    companion.touch(mode=0o600)
    monkeypatch.setattr(locking, "LOCK_DIRECTORY", tmp_path / "global-lock")
    monkeypatch.setattr(preflight, "guarded", partial(preflight.guarded, table=table))
    monkeypatch.setattr(NativeJobTargets, "validate", lambda _self: None)
    native = _fixture_native(config, fixture, monkeypatch)
    controller = JobController(
        jobs,
        worker_secret=KEY,
        intent_lock_path=companion,
        authorize=lambda *_: True,
        native_targets=native,
        fencing=_fence,
    )
    try:
        with _worker(companion) as (child, peer):
            controller._register(peer.identity, "writer")
            controller.resume()
            current_only = replace(
                native.settings.scope,
                approved_policies=((current_policy.version, current_policy.digest),),
            )
            with monkeypatch.context() as revoked:
                revoked.setattr(
                    controller,
                    "native_targets",
                    replace(native, settings=replace(native.settings, scope=current_only)),
                )
                with pytest.raises(SafetyError) as unavailable:
                    _controller_claim(controller, jobs, job, peer)
                assert unavailable.value.problems[0].code == "HFMNT016"
                assert owner.query("SELECT COUNT(*) FROM job_attempts") == ((0,),)
            claimed = _controller_claim(controller, jobs, job, peer)
            assert claimed is not None
            assert controller.recover_stopped() == "hold"  # Actual worker is still alive.
            _stop(child)
            with monkeypatch.context() as outage:
                _fixture_native(config, fixture | {"underlay": True}, outage)
                if observer:
                    outage.setattr(controller, "_fencing", None)
                assert controller.recover_stopped() == "hold"
                assert owner.query("SELECT COUNT(*) FROM job_recovery_records") == ((0,),)
            if observer:
                assert owner.query("SELECT COUNT(*) FROM job_stop_evidence") == ((0,),)
                assert (
                    recover_with_observer(
                        controller, fixture, tmp_path, claimed.lease, peer.identity
                    )
                    == "retry_ready"
                )
                with _worker(companion) as (_, replacement):
                    assert_replacement_qualification(
                        controller, job.job_id, replacement, tmp_path, monkeypatch
                    )
            else:
                assert controller.recover_stopped() == "retry_ready"
            assert owner.query("SELECT target_id,archive_id,state FROM job_attempts") == (
                (other.target_id, OTHER_ARCHIVE, "stopped"),
            )
            assert not config.storage.archive_root.exists()
    finally:
        controller.close()


def test_failed_target_job_retries_its_original_versions_sha_and_target_after_move(
    two_proven_targets, tmp_path, monkeypatch
):
    # This test drives a SQL claim directly, bypassing the installed broker handoff.
    monkeypatch.setattr(JobController, "_target_owner_current", lambda _self: True)
    owner, jobs, targets, other, _provider = two_proven_targets
    original = targets.get("default")
    frozen = _place(jobs.library, other)
    job = _admit_target(jobs, "failed-source")
    companion = tmp_path / "companion"
    companion.touch(mode=0o600)
    controller = JobController(
        jobs, worker_secret=KEY, intent_lock_path=companion, authorize=lambda *_: True
    )
    try:
        with _worker(companion) as (child, peer):
            controller._register(peer.identity, "writer")
            controller.resume()
            for attempt in range(1, 4):
                claimed = _controller_claim(controller, jobs, job, peer)
                assert claimed is not None
                lease = claimed.lease
                _started(
                    (owner.index, jobs.library, jobs, controller, companion, child, peer), lease
                )
                if attempt > 1:
                    assert lease.resolved[0].commit_sha == examples.SHA
                _report(
                    controller,
                    peer,
                    lease,
                    2,
                    ResolvedPayload(
                        kind="resolved",
                        repository_type=MODEL[0],
                        repository_id=MODEL[1],
                        commit_sha=examples.SHA,
                    ),
                    ordinal=0,
                )
                failure = RepositoryRunResult(
                    repository_type=MODEL[0],
                    repository_id=MODEL[1],
                    requested_revision=frozen.repository.revision,
                    resolved_commit_sha=examples.SHA,
                    status="failed",
                    errors=("HFSYN001",),
                )
                _report(
                    controller,
                    peer,
                    lease,
                    3,
                    OutcomePayload(
                        kind="outcome",
                        envelope=_domain_result(lease, repositories=(failure,), failed=True),
                    ),
                )
        assert jobs.get(job.job_id).job.state == "failed"
        _place(jobs.library, original)
        request = JobRetrySubmission(
            schema_version=1, namespace="jobs-v1", source_job_id=job.job_id
        )
        retried = jobs.retry_failed(
            request, WRITER, "retry-source", target_execution_available=lambda _c: True
        ).job
        detail = jobs.get(retried.job_id)
        assert detail.items[0].configuration.version == frozen.version
        assert detail.items[0].commit_sha == examples.SHA
        assert detail.intent.target_id == other.target_id
        assert admitted_job_storage_spec(owner.index, retried.job_id) == admitted_job_storage_spec(
            owner.index, job.job_id
        )
        assert jobs.retry_failed(request, WRITER, "retry-source").job == retried
    finally:
        controller.close()


@pytest.mark.parametrize("provider_first", [False, True])
def test_two_targets_share_one_job_and_provider_claim_slot(
    two_proven_targets, tmp_path, provider_first
):
    owner, jobs, targets, other, provider_state = two_proven_targets
    original = targets.get("default")
    original_job = _admit_target(jobs, "original", JobCommand.PLAN)
    _place(jobs.library, other)
    other_job = _admit_target(jobs, "other", JobCommand.PLAN)
    operation = provider_state.admit(original.target_id, submission(original), ADMIN, "provider")
    digest = provider_state.request(operation.operation_id).digest
    companion = tmp_path / "companion"
    companion.touch(mode=0o600)
    controller = JobController(
        jobs, worker_secret=KEY, intent_lock_path=companion, authorize=lambda *_: True
    )
    try:
        with _worker(companion) as (_child, peer):
            controller._register(peer.identity, "writer")
            controller.resume()
            if provider_first:
                assert provider_state.claim(operation.operation_id, "3" * 32, digest) is not None
                assert _claim(controller, peer).reason == "busy"
                with pytest.raises(ReadIndexConstraintError):
                    _controller_claim(controller, jobs, other_job, peer)
                assert owner.query("SELECT COUNT(*) FROM job_attempts") == ((0,),)
            else:
                claimed = _controller_claim(controller, jobs, other_job, peer)
                assert claimed is not None
                assert claimed.lease.intent.target_id == other.target_id
                assert _controller_claim(controller, jobs, original_job, peer) is None
                assert provider_state.claim(operation.operation_id, "3" * 32, digest) is None
                assert owner.query("SELECT target_id,archive_id FROM job_attempts") == (
                    (other.target_id, other.archive_id),
                )
    finally:
        controller.close()


def test_library_move_after_capture_cannot_seal_old_or_new_destination(tmp_path, monkeypatch):
    with _open(tmp_path) as (index, library, jobs):
        targets = TargetState(index, library.bootstrap, policy())
        target = targets.create(
            RegisterStorageTarget(
                name="Second", binding_id="second", expected_archive_id=OTHER_ARCHIVE
            ),
            ADMIN,
        )
        _place(library, target)
        capture = jobs._capture_target_intent

        def concurrent_edit(command, request):
            frozen = capture(command, request)
            _place(library, targets.get("default"))
            return frozen

        monkeypatch.setattr(jobs, "_capture_target_intent", concurrent_edit)
        with pytest.raises(RequestError) as stale:
            _admit_target(jobs, "stale-membership", JobCommand.PLAN)
        assert stale.value.status_code == 409
        with index.snapshot() as snapshot:
            assert snapshot.query(
                "SELECT (SELECT COUNT(*) FROM jobs),(SELECT COUNT(*) FROM job_bindings),"
                "(SELECT COUNT(*) FROM job_storage_scopes)"
            ) == ((0, 0, 0),)
