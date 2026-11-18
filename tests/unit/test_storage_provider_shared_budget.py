"""Real SQLite shared job/provider reservations; no archive or host execution."""

# The shared pytest fixture is registered by import and consumed by parameter name.
# ruff: noqa: F811

from dataclasses import replace

import pytest

import hfcache.job_state as job_module
from hfcache.errors import OperationError
from hfcache.job_action_models import JobCancellationSubmission
from hfcache.job_identity import JobCommand
from hfcache.job_models import JobSubmission
from hfcache.job_state import JobLimits, JobState, job_usage_sql
from hfcache.library_state import LibraryState
from hfcache.storage_provider_schema import (
    MAX_ORIGINAL_CHECKPOINT_BYTES,
    MAX_PROVIDER_CONTEXT_BYTES,
    MAX_PROVIDER_IDENTITY_BYTES,
    PROVIDER_PRIVATE_ROW_BYTES,
    PROVIDER_USAGE_SQL,
)
from hfcache.storage_provider_state import ProviderLimits, StorageProviderState
from hfcache.storage_sql import STORAGE_PROVIDER_VERSION, has_job_storage, has_storage_provider
from hfcache.storage_state import TargetState
from tests.fixtures.storage_examples import bootstrap, legacy, migrate
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_job_scope import upgrade
from tests.unit.test_storage_provider_state import (
    apply_provider_schema,
    finish,
    provider,  # noqa: F401 - shared actual SQLite fixture
    submission,
)

# Retain the original tight mixed-job boundary while reserving all three
# immutable private bodies. These fixture limits never change production caps.
PRIVATE_ALLOWANCE = (
    MAX_PROVIDER_IDENTITY_BYTES
    + MAX_PROVIDER_CONTEXT_BYTES
    + MAX_ORIGINAL_CHECKPOINT_BYTES
    + 3 * PROVIDER_PRIVATE_ROW_BYTES
)
SHARED_CAP = 256000 + PRIVATE_ALLOWANCE
LIMITS = JobLimits(max_bytes=SHARED_CAP, max_result_bytes=4096, max_event_bytes=4096)
USAGE = job_usage_sql(storage_owned=True, provider_owned=True)


def jobs_for(provider, limits=LIMITS):
    owner, config, _, _, _ = provider
    return JobState(LibraryState(owner.index, config), limits=limits)


def admit_job(jobs, key, *, selected=False):
    selectors = ("model:" + jobs.library.bootstrap.repositories[0].id,) if selected else ()
    return jobs.admit(
        JobCommand.PLAN,
        JobSubmission(schema_version=1, namespace="jobs-v1", selectors=selectors),
        ADMIN,
        key,
    )


def used(owner):
    return owner.query("SELECT " + USAGE)[0][0]


def assert_full(action):
    with pytest.raises(OperationError) as caught:
        action()
    assert caught.value.problems[0].code == "HFAPI005"
    assert caught.value.status_code == 503


def test_historical_budget_expressions_are_unchanged():
    original = job_module._USAGE
    assert job_usage_sql(storage_owned=False) == original
    assert job_usage_sql(storage_owned=False, provider_owned=False) == original
    original14 = (
        "(" + original + "+(SELECT COALESCE(SUM(1024+length(CAST(snapshot_json AS BLOB))),0) "
        "FROM job_storage_scopes))"
    )
    assert job_usage_sql(storage_owned=True) == original14
    assert job_usage_sql(storage_owned=True, provider_owned=False) == original14
    assert "(" + original14 + "+" + PROVIDER_USAGE_SQL + ")" == USAGE
    assert STORAGE_PROVIDER_VERSION == 15


@pytest.mark.parametrize("version", [12, 13, 14, 15])
def test_schema_witness_and_usage_execute_on_real_historical_images(tmp_path, version):
    config = bootstrap(tmp_path / "absent-archive")
    owner = legacy(tmp_path / "state.sqlite", config)
    try:
        if version >= 13:
            migrate(owner, config)
        if version >= 14:
            upgrade(owner)
        if version >= 15:
            apply_provider_schema(owner)
        with owner.index.snapshot() as snapshot:
            storage_owned = has_job_storage(snapshot)
            provider_owned = has_storage_provider(snapshot)
            assert storage_owned is (version >= 14)
            assert provider_owned is (version >= 15)
            assert (
                snapshot.query(
                    "SELECT "
                    + job_usage_sql(storage_owned=storage_owned, provider_owned=provider_owned)
                )[0][0]
                >= 0
            )
        assert not config.storage.archive_root.exists()
    finally:
        owner.connection.close()


def test_provider_service_requires_registered_provider_schema_witness(tmp_path):
    config = bootstrap(tmp_path / "absent-archive")
    owner = migrate(legacy(tmp_path / "state.sqlite", config), config)
    upgrade(owner)
    try:
        targets = TargetState(owner.index, config)
        with pytest.raises(OperationError) as caught:
            StorageProviderState(targets)
        assert caught.value.problems[0].code == "HFAPI023"
        assert not config.storage.archive_root.exists()
    finally:
        owner.connection.close()


def test_queued_job_reservations_refuse_new_provider_before_either_private_cap(provider):
    owner, config, targets, target, _ = provider
    jobs = jobs_for(provider)
    assert admit_job(jobs, "first-job").created
    assert admit_job(jobs, "second-job", selected=True).created
    assert owner.query("SELECT COUNT(*) FROM jobs WHERE state='queued'") == ((2,),)
    before = used(owner)
    state = StorageProviderState(targets, job_limits=jobs.limits)
    assert state.job_limits is jobs.limits
    assert owner.query("SELECT " + PROVIDER_USAGE_SQL) == ((0,),)
    assert_full(lambda: state.admit(target.target_id, submission(target), ADMIN, "provider"))
    assert used(owner) == before < SHARED_CAP
    assert owner.query("SELECT COUNT(*) FROM storage_provider_operations") == ((0,),)
    assert not config.storage.archive_root.exists()


def test_provider_reservation_refuses_new_job_and_accepted_outcomes_keep_space(provider):
    owner, config, targets, target, _ = provider
    jobs = jobs_for(provider)
    state = StorageProviderState(targets, job_limits=jobs.limits)
    operation = state.admit(target.target_id, submission(target), ADMIN, "provider")
    first = admit_job(jobs, "first-job")
    before = used(owner)
    assert_full(lambda: admit_job(jobs, "second-job", selected=True))
    assert used(owner) == before < SHARED_CAP
    assert owner.query("SELECT COUNT(*) FROM jobs") == ((1,),)
    request = state.request(operation.operation_id)
    assert state.claim(operation.operation_id, "1" * 32, request.digest) == request
    assert used(owner) == before
    state.mark_uncertain(operation.operation_id, "1" * 32, request.digest)
    assert used(owner) == before
    cancelled = jobs.cancel(
        JobCancellationSubmission(schema_version=1, namespace="jobs-v1", job_id=first.job.job_id),
        ADMIN,
        "cancel-first",
    )
    assert cancelled.job.state.value == "cancelled"
    assert used(owner) < before
    assert admit_job(jobs, "second-job", selected=True).created
    # A deployment may lower admission limits after accepting these obligations.
    # The same immutable replay and accepted evidence still own their reservation.
    state.job_limits = replace(jobs.limits, max_bytes=1)
    state.limits = ProviderLimits(max_bytes=1)
    assert state.admit(target.target_id, submission(target), ADMIN, "provider").operation_id == (
        operation.operation_id
    )
    assert_full(lambda: state.admit(target.target_id, submission(target), ADMIN, "new-provider"))
    before_finish = used(owner)
    assert finish(state, operation).state == "succeeded"
    assert used(owner) < before_finish <= SHARED_CAP
    assert owner.query("SELECT COUNT(*) FROM jobs WHERE state='queued'") == ((1,),)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_results") == ((1,),)
    assert not config.storage.archive_root.exists()


def test_provider_rechecks_shared_cap_inside_real_write_transaction(provider, monkeypatch):
    owner, _, targets, target, _ = provider
    limits = replace(LIMITS, max_bytes=200000 + PRIVATE_ALLOWANCE)
    jobs = jobs_for(provider, limits)
    state = StorageProviderState(targets, job_limits=limits)
    actual_write = state._write
    interleaved = False

    def admit_job_before_actual_write(units, **kwargs):
        nonlocal interleaved
        if not interleaved:
            interleaved = True
            assert admit_job(jobs, "racing-job").created
        return actual_write(units, **kwargs)

    # Only schedule an actual JobState transaction after provider's read precheck;
    # the owner, schema, writes, budget predicates and rollback remain real SQLite.
    monkeypatch.setattr(state, "_write", admit_job_before_actual_write)
    assert_full(lambda: state.admit(target.target_id, submission(target), ADMIN, "racing-provider"))
    assert interleaved
    assert owner.query("SELECT COUNT(*) FROM jobs") == ((1,),)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_operations") == ((0,),)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_requests") == ((0,),)
    assert used(owner) < limits.max_bytes
