"""INV-026: native provider seals, exclusion and permanent evidence on real SQLite."""

# The imported pytest fixture registers its exact name; test parameters consume it.
# ruff: noqa: F811

import hashlib
import sqlite3
from datetime import UTC, datetime

import pytest

from hfcache.errors import OperationError
from hfcache.job_controller import JobController
from hfcache.job_identity import JobCommand
from hfcache.job_protocol import WorkerClaim
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.models import format_timestamp, serialize
from hfcache.read_database import ReadIndexConstraintError
from hfcache.storage_models import RegisterStorageTarget
from hfcache.storage_provider_state import (
    StorageProviderState,
    has_legacy_provider_execution_hold,
    validate_storage_provider_state,
)
from hfcache.storage_state import TargetState
from tests.fixtures.storage_examples import NOW, OTHER_ARCHIVE, bootstrap, legacy, migrate, policy
from tests.unit.test_job_controller import _worker
from tests.unit.test_job_state import REQUEST
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_job_scope import upgrade
from tests.unit.test_storage_provider_state import (
    OwnedLegacyReview,
    admitted,
    apply_provider_schema,
    finish,
    legacy_provider,  # noqa: F401 - shared real predecessor SQLite fixture
    provider,  # noqa: F401 - shared actual SQLite fixture
)


def test_future_operation_cannot_commit_without_exact_request_seal(provider):
    owner, _, _, target, _ = provider
    owner.connection.execute("BEGIN")
    try:
        owner.connection.execute(
            "INSERT INTO storage_provider_operations VALUES(?,?,1,'validate','queued',?,?)",
            ("a" * 32, target.target_id, NOW, NOW),
        )
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            owner.connection.execute("COMMIT")
    finally:
        owner.connection.execute("ROLLBACK")
    assert owner.query("SELECT COUNT(*) FROM storage_provider_operations") == ((0,),)


@pytest.mark.parametrize("state", ["queued", "running", "uncertain", "failed"])
def test_old_operations_are_preserved_unqualified_and_active_history_holds(tmp_path, state):
    config = bootstrap(tmp_path / "absent-archive")
    owner = migrate(legacy(tmp_path / "old.sqlite", config), config)
    upgrade(owner)
    try:
        targets = TargetState(owner.index, config, policy())
        target = targets.create(
            RegisterStorageTarget(
                name="Second", binding_id="second", expected_archive_id=OTHER_ARCHIVE
            ),
            ADMIN,
        )
        owner.connection.execute(
            "INSERT INTO storage_provider_operations VALUES(?,?,1,'validate','queued',?,?)",
            ("a" * 32, target.target_id, NOW, NOW),
        )
        if state == "uncertain":
            owner.connection.execute("UPDATE storage_provider_operations SET state='running'")
        if state != "queued":
            owner.connection.execute("UPDATE storage_provider_operations SET state=?", (state,))
        before = owner.query("SELECT * FROM storage_provider_operations")
        apply_provider_schema(owner)
        assert owner.query("SELECT * FROM storage_provider_operations") == before
        assert owner.query("SELECT * FROM storage_provider_legacy_operations") == (
            ("a" * 32, "legacy-unqualified"),
        )
        with pytest.raises(sqlite3.IntegrityError):
            owner.connection.execute("UPDATE storage_provider_operations SET state='running'")
        validate_storage_provider_state(owner.index)
        assert has_legacy_provider_execution_hold(owner.index) is (state != "failed")
        assert not config.storage.archive_root.exists()
    finally:
        owner.connection.close()


@pytest.mark.parametrize(
    "table",
    ["storage_provider_requests", "storage_provider_admission_seals", "storage_provider_claims"],
)
def test_exact_request_claim_and_seal_cannot_be_rewritten_deleted_or_replaced(provider, table):
    owner, _, _, _, state = provider
    op = admitted(provider)
    state.claim(op.operation_id, "1" * 32, state.request(op.operation_id).digest)
    before = owner.query("SELECT * FROM " + table)
    for sql in [
        "UPDATE " + table + " SET operation_id=operation_id",
        "DELETE FROM " + table,
        "INSERT OR REPLACE INTO " + table + " SELECT * FROM " + table,
    ]:
        with pytest.raises(sqlite3.IntegrityError):
            owner.connection.execute(sql)
    assert owner.query("SELECT * FROM " + table) == before


def test_provider_active_prevents_native_job_insert_and_update(provider):
    owner, _, _, _, state = provider
    op = admitted(provider)
    state.claim(op.operation_id, "1" * 32, state.request(op.operation_id).digest)
    # The closed BEFORE trigger refuses even before ordinary row-shape validation.
    with pytest.raises(sqlite3.IntegrityError, match="provider owns global"):
        owner.connection.execute(
            "INSERT INTO job_attempts(attempt_id,state) VALUES(?,'claimed')", ("b" * 32,)
        )


def claimed_job(provider, tmp_path):
    """Native typed claim only: no worker/domain effects or host qualification."""
    owner, config, _, _, _ = provider
    owner.runtime = {"controller_id": owner.query("SELECT controller_id FROM controller")[0][0]}
    jobs = JobState(LibraryState(owner.index, config))
    job = jobs.admit(JobCommand.SYNC, REQUEST, ADMIN, "native-job-exclusion").job
    companion = tmp_path / "owned-companion"
    companion.touch(mode=0o600)
    controller = JobController(
        jobs,
        worker_secret=b"owned SQL test secret" * 3,
        intent_lock_path=companion,
        authorize=lambda *_args: True,
    )
    with _worker(companion) as (_child, peer):
        controller._register(peer.identity, "writer")
        controller.resume()
        request = WorkerClaim(
            schema_version=1,
            action="claim",
            progress_version=1,
            recovery_version=1,
            role="writer",
            worker=peer.identity,
            binding=controller.binding,
        )
        return controller._claim(jobs.get(job.job_id), request, jobs.library.metadata_snapshot())


def test_queued_provider_does_not_seize_slot_but_real_job_claim_excludes_provider(
    provider, tmp_path
):
    _, _, _, _, state = provider
    op = admitted(provider)
    lease = claimed_job(provider, tmp_path)
    assert lease is not None
    assert state.claim(op.operation_id, "1" * 32, state.request(op.operation_id).digest) is None


def test_real_job_claim_is_refused_while_provider_owns_slot(provider, tmp_path):
    _, _, _, _, state = provider
    op = admitted(provider)
    state.claim(op.operation_id, "1" * 32, state.request(op.operation_id).digest)
    with pytest.raises(ReadIndexConstraintError):
        claimed_job(provider, tmp_path)


def test_native_request_tampering_is_detected_before_provider_use(provider):
    owner, _, _, _, _ = provider
    admitted(provider)
    owner.connection.execute("DROP TRIGGER storage_provider_requests_retain_UPDATE")
    owner.connection.execute("UPDATE storage_provider_requests SET request_digest=?", ("f" * 64,))
    with pytest.raises(OperationError):
        validate_storage_provider_state(owner.index)


def test_uncertainty_transition_requires_its_matching_native_evidence(provider):
    owner, _, _, _, state = provider
    op = admitted(provider)
    state.claim(op.operation_id, "1" * 32, state.request(op.operation_id).digest)
    with pytest.raises(sqlite3.IntegrityError, match="custody/result"):
        owner.connection.execute("UPDATE storage_provider_operations SET state='uncertain'")
    assert state.get(op.operation_id).state == "running"


@pytest.mark.parametrize("corruption", ["uncertain-without-evidence", "queued-with-claim"])
def test_startup_refuses_malformed_ownership_graphs(provider, corruption):
    owner, _, _, _, state = provider
    op = admitted(provider)
    request = state.request(op.operation_id)
    if corruption == "uncertain-without-evidence":
        state.claim(op.operation_id, "1" * 32, request.digest)
        owner.connection.execute("DROP TRIGGER storage_provider_state_scope")
        owner.connection.execute("UPDATE storage_provider_operations SET state='uncertain'")
    else:
        owner.connection.execute("DROP TRIGGER storage_provider_claim_start")
        owner.connection.execute(
            "INSERT INTO storage_provider_claims VALUES(?,?,?,?)",
            (op.operation_id, "1" * 32, request.digest, format_timestamp(datetime.now(UTC))),
        )
    with pytest.raises(OperationError):
        validate_storage_provider_state(owner.index)


@pytest.mark.parametrize("legacy_provider", ["queued", "running", "uncertain"], indirect=True)
def test_unreviewed_legacy_holds_both_claim_lanes_and_review_never_executes_it(
    legacy_provider, tmp_path
):
    owner, config, _, _, state, original = legacy_provider
    operation_id = original[0][0]
    operation = admitted(legacy_provider[:5])
    request = state.request(operation.operation_id)
    assert state.claim(operation.operation_id, "1" * 32, request.digest) is None
    with pytest.raises(sqlite3.IntegrityError, match="provider owns global"):
        owner.connection.execute(
            "INSERT INTO job_attempts(attempt_id,state) VALUES(?,'claimed')", ("b" * 32,)
        )
    validate_storage_provider_state(owner.index)
    state.review_legacy(operation_id, review=OwnedLegacyReview(operation_id))
    assert not has_legacy_provider_execution_hold(owner.index)
    assert state.claim(operation.operation_id, "1" * 32, request.digest) == request
    assert finish(state, operation).state == "succeeded"
    assert claimed_job(legacy_provider[:5], tmp_path) is not None
    with pytest.raises(OperationError):
        state.claim(operation_id, "2" * 32, "f" * 64)
    with pytest.raises(sqlite3.IntegrityError):
        owner.connection.execute(
            "INSERT INTO storage_provider_claims VALUES(?,?,?,?)",
            (operation_id, "3" * 32, "f" * 64, NOW),
        )
    with pytest.raises(sqlite3.IntegrityError):
        owner.connection.execute(
            "UPDATE storage_provider_operations SET state='succeeded' WHERE operation_id=?",
            (operation_id,),
        )
    assert (
        owner.query(
            "SELECT * FROM storage_provider_operations WHERE operation_id=?", (operation_id,)
        )
        == original
    )
    assert owner.query(
        "SELECT COUNT(*) FROM storage_provider_requests WHERE operation_id=?", (operation_id,)
    ) == ((0,),)
    assert owner.query(
        "SELECT COUNT(*) FROM storage_provider_results WHERE operation_id=?", (operation_id,)
    ) == ((0,),)
    validate_storage_provider_state(owner.index)
    assert not config.storage.archive_root.exists()


def test_legacy_review_native_shape_scope_and_permanent_evidence(legacy_provider):
    owner, _, _, _, state, original = legacy_provider
    operation_id = original[0][0]
    valid = (operation_id, "retained-inert", "d" * 64, "e" * 64, NOW)
    for invalid in (
        ("b" * 32, *valid[1:]),
        (operation_id, "succeeded", *valid[2:]),
        (*valid[:2], "X" * 64, *valid[3:]),
        (*valid[:3], "not-a-digest", valid[4]),
        (*valid[:4], "not-a-time"),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            owner.connection.execute(
                "INSERT INTO storage_provider_legacy_reviews VALUES(?,?,?,?,?)", invalid
            )
    state.review_legacy(operation_id, review=OwnedLegacyReview(operation_id))
    before = owner.query("SELECT * FROM storage_provider_legacy_reviews")
    for sql in (
        "UPDATE storage_provider_legacy_reviews SET decision=decision",
        "DELETE FROM storage_provider_legacy_reviews",
        (
            "INSERT OR REPLACE INTO storage_provider_legacy_reviews "
            "SELECT * FROM storage_provider_legacy_reviews"
        ),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            owner.connection.execute(sql)
    assert owner.query("SELECT * FROM storage_provider_legacy_reviews") == before
    assert owner.query("SELECT * FROM storage_provider_operations") == original


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("decision", "succeeded"),
        ("fence_digest", "X" * 64),
        ("effect_inventory_digest", "bad"),
        ("operation_id", "b" * 32),
    ],
)
def test_structural_validation_rejects_malformed_or_orphan_legacy_review(
    legacy_provider, column, value
):
    owner, _, _, _, state, original = legacy_provider
    state.review_legacy(original[0][0], review=OwnedLegacyReview(original[0][0]))
    owner.connection.execute("DROP TRIGGER storage_provider_legacy_reviews_retain_UPDATE")
    owner.connection.execute("PRAGMA ignore_check_constraints=ON")
    owner.connection.execute("PRAGMA foreign_keys=OFF")
    owner.connection.execute(
        "UPDATE storage_provider_legacy_reviews SET " + column + "=?", (value,)
    )
    with pytest.raises(OperationError):
        validate_storage_provider_state(owner.index)


def test_migrated_active_legacy_holds_native_update_of_existing_real_job_attempt(tmp_path):
    config = bootstrap(tmp_path / "absent-archive")
    owner = migrate(legacy(tmp_path / "predecessor-job.sqlite", config), config)
    try:
        upgrade(owner)
        targets = TargetState(owner.index, config, policy())
        target = targets.create(
            RegisterStorageTarget(
                name="Second", binding_id="second", expected_archive_id=OTHER_ARCHIVE
            ),
            ADMIN,
        )
        assert claimed_job((owner, config, targets, target, None), tmp_path) is not None
        owner.connection.execute(
            "INSERT INTO storage_provider_operations VALUES(?,?,1,'validate','queued',?,?)",
            ("a" * 32, target.target_id, NOW, NOW),
        )
        owner.connection.execute("UPDATE storage_provider_operations SET state='running'")
        original = owner.query("SELECT * FROM storage_provider_operations")
        apply_provider_schema(owner)
        validate_storage_provider_state(owner.index)
        with pytest.raises(sqlite3.IntegrityError, match="provider owns global"):
            owner.connection.execute("UPDATE job_attempts SET state=state")
        state = StorageProviderState(targets)
        state.review_legacy("a" * 32, review=OwnedLegacyReview("a" * 32))
        owner.connection.execute("UPDATE job_attempts SET state=state")
        assert owner.query("SELECT * FROM storage_provider_operations") == original
        validate_storage_provider_state(owner.index)
    finally:
        owner.connection.close()


@pytest.mark.parametrize("change", ["reserve", "sync", "bool-int", "extra", "missing"])
def test_native_admission_requires_exact_complete_product_row(provider, change):
    owner, _, _, target, state = provider
    accepted = admitted(provider)
    request = state.request(accepted.operation_id)
    body = request.model_dump(mode="json")
    body["operation_id"] = "b" * 32
    if change == "reserve":
        body["product_policy"]["minimum_free_space_gib"] += 1
    elif change == "sync":
        body["product_policy"]["sync"]["continue_on_repository_error"] = False
    elif change == "bool-int":
        body["product_policy"]["sync"]["continue_on_repository_error"] = 1
    elif change == "extra":
        body["product_policy"]["invented_authority"] = True
    else:
        del body["product_policy"]["repair"]
    raw = serialize(body)
    digest = hashlib.sha256(b"hfcache-storage-provider-request-v1\0" + raw.encode()).hexdigest()
    actor, submission_digest, version = owner.query(
        "SELECT principal_actor,submission_digest,expected_target_version "
        "FROM storage_provider_requests WHERE operation_id=?",
        (accepted.operation_id,),
    )[0]
    owner.connection.execute("BEGIN")
    try:
        owner.connection.execute(
            "INSERT INTO storage_provider_operations VALUES(?,?,1,'validate','queued',?,?)",
            (body["operation_id"], target.target_id, NOW, NOW),
        )
        with pytest.raises(sqlite3.IntegrityError, match="exact admitted authority"):
            owner.connection.execute(
                "INSERT INTO storage_provider_requests VALUES(?,?,?,?,?,?,?)",
                (body["operation_id"], digest, raw, actor, "c" * 64, submission_digest, version),
            )
    finally:
        owner.connection.execute("ROLLBACK")
    assert owner.query("SELECT COUNT(*) FROM storage_provider_requests") == ((1,),)
    validate_storage_provider_state(owner.index)


@pytest.mark.parametrize("change", ["request-reserve", "request-sync", "stored-row"])
def test_structural_validator_joins_full_product_policy_even_with_correct_request_digest(
    provider, change
):
    owner, _, _, _, state = provider
    operation = admitted(provider)
    if change == "stored-row":
        owner.connection.execute("DROP TRIGGER preserve_product_policies_UPDATE")
        owner.connection.execute(
            "UPDATE product_policies SET minimum_free_space_gib=minimum_free_space_gib+1"
        )
    else:
        request = state.request(operation.operation_id)
        body = request.model_dump(mode="json")
        if change == "request-reserve":
            body["product_policy"]["minimum_free_space_percent"] += 1
        else:
            body["product_policy"]["sync"]["continue_on_repository_error"] = False
        raw = serialize(body)
        digest = hashlib.sha256(b"hfcache-storage-provider-request-v1\0" + raw.encode()).hexdigest()
        owner.connection.execute("DROP TRIGGER storage_provider_requests_retain_UPDATE")
        owner.connection.execute(
            "UPDATE storage_provider_requests SET request_json=?,request_digest=?", (raw, digest)
        )
    with pytest.raises(OperationError):
        validate_storage_provider_state(owner.index)
