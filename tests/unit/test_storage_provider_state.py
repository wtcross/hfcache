"""INV-026: real SQLite provider admission; no host or executor acceptance."""

import hashlib
import json
import sqlite3
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from hfcache.errors import OperationError, RequestError
from hfcache.models import format_timestamp, serialize
from hfcache.read_database import MIGRATIONS, ReadIndexError
from hfcache.storage_models import (
    ApprovedStorageBinding,
    EditStorageTarget,
    RegisterStorageTarget,
    SelectDefaultStorageTarget,
    StorageProviderPolicy,
    storage_spec_digest,
)
from hfcache.storage_provider_contract import (
    StorageInitializationConfirmation,
    StorageProviderObservation,
    StorageProviderSubmission,
)
from hfcache.storage_provider_schema import (
    MAX_PROVIDER_BYTES,
    MAX_PROVIDER_OPERATIONS,
    MAX_PROVIDER_PENDING,
    PROVIDER_EVIDENCE_RESERVATION,
    PROVIDER_LEGACY_REVIEW_BYTES,
    PROVIDER_ROW_OVERHEAD,
    PROVIDER_USAGE_SQL,
)
from hfcache.storage_provider_state import (
    ProviderLimits,
    StorageProviderState,
    has_legacy_provider_execution_hold,
    validate_storage_provider_state,
)
from hfcache.storage_state import TargetState
from tests.fixtures.storage_examples import OTHER_ARCHIVE, bootstrap, legacy, migrate, policy
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_job_scope import upgrade

if TYPE_CHECKING:
    from hfcache.storage_provider_contract import StorageProviderAction


def apply_provider_schema(owner):
    # Thin actual-SQLite predecessor12/13/14 fixture; use registered15 exactly.
    assert len(MIGRATIONS) >= 15
    migration = MIGRATIONS[14]
    owner.connection.execute("BEGIN")
    try:
        for sql in migration.statements:
            owner.connection.execute(sql)
        owner.connection.execute(
            "INSERT INTO read_index_schema VALUES(15,?)", (migration.checksum,)
        )
        owner.connection.execute("COMMIT")
    except BaseException:
        owner.connection.execute("ROLLBACK")
        raise


@pytest.fixture
def provider(tmp_path):
    config = bootstrap(tmp_path / "absent-archive")
    owner = migrate(legacy(tmp_path / "state.sqlite", config), config)
    upgrade(owner)
    apply_provider_schema(owner)
    targets = TargetState(owner.index, config, policy())
    target = targets.create(
        RegisterStorageTarget(
            name="Second", binding_id="second", expected_archive_id=OTHER_ARCHIVE
        ),
        ADMIN,
    )
    try:
        yield owner, config, targets, target, StorageProviderState(targets)
    finally:
        owner.connection.close()


@pytest.fixture
def legacy_provider(tmp_path, request):
    config = bootstrap(tmp_path / "absent-archive")
    owner = migrate(legacy(tmp_path / "legacy.sqlite", config), config)
    try:
        upgrade(owner)
        targets = TargetState(owner.index, config, policy())
        target = targets.create(
            RegisterStorageTarget(
                name="Second", binding_id="second", expected_archive_id=OTHER_ARCHIVE
            ),
            ADMIN,
        )
        old_state = getattr(request, "param", "queued")
        owner.connection.execute(
            "INSERT INTO storage_provider_operations VALUES(?,?,1,'validate','queued',?,?)",
            (
                "a" * 32,
                target.target_id,
                "2026-11-14T00:00:00.000000Z",
                "2026-11-14T00:00:00.000000Z",
            ),
        )
        if old_state == "uncertain":
            owner.connection.execute("UPDATE storage_provider_operations SET state='running'")
        if old_state != "queued":
            owner.connection.execute("UPDATE storage_provider_operations SET state=?", (old_state,))
        original = owner.query("SELECT * FROM storage_provider_operations")
        apply_provider_schema(owner)
        yield owner, config, targets, target, StorageProviderState(targets), original
    finally:
        owner.connection.close()


@dataclass
class OwnedLegacyReview:
    """Live SQL-seam test capability; supplies no installed fencing/inventory proof."""

    operation_id: str
    decision: str = "retained-inert"
    fence_digest: str = "d" * 64
    effect_inventory_digest: str = "e" * 64
    valid: bool = True
    guard_valid: bool = True
    validations: int = 0
    guards: int = 0

    def validate(self):
        self.validations += 1
        if not self.valid:
            raise OperationError(code="HFAPI023", status_code=503)

    @contextmanager
    def commit_guard(self):
        if not self.guard_valid:
            raise OperationError(code="HFAPI023", status_code=503)
        self.guards += 1
        yield


def submission(target, action: StorageProviderAction = "validate"):
    return StorageProviderSubmission(
        expected_version=target.version, expected_spec_version=target.spec_version, action=action
    )


def admitted(provider, key="provider-test", action: StorageProviderAction = "validate"):
    _, _, _, target, state = provider
    return state.admit(target.target_id, submission(target, action), ADMIN, key)


def edit(targets, target, state):
    return targets.edit(
        target.target_id,
        EditStorageTarget(
            expected_version=target.version,
            name=target.name,
            desired_state=state,
        ),
        ADMIN,
    )


def freeze(owner, targets):
    # Actual native authority-state transition, not a host maintenance proof.
    owner.connection.execute(
        "INSERT INTO authority_state SELECT 1,NULL,archive_id,controller_id,lock_inode,?,"
        "'frozen',1,NULL,1,?,?,? FROM controller WHERE singleton=1",
        (targets.bootstrap_digest, "d" * 32, "e" * 64, format_timestamp(datetime.now(UTC))),
    )


@dataclass
class OwnedStoppedCustody:
    """Test capability for SQL seam behavior; never represents installed stop proof."""

    operation_id: str
    owner_id: str
    request_digest: str
    evidence_digest: str = "f" * 64
    valid: bool = True
    guards: int = 0

    def validate(self):
        if not self.valid:
            raise OperationError(code="HFAPI023", status_code=503)

    @contextmanager
    def commit_guard(self):
        self.validate()
        self.guards += 1
        yield
        self.validate()


def finish(state, op, owner="1" * 32, *, custody=None):
    request = state.request(op.operation_id)
    observation = StorageProviderObservation(
        observed_at=datetime.now(UTC),
        status="unmounted" if request.action == "unmount" else "ready",
        archive_id=request.spec.archive_id,
        evidence_digest="a" * 64,
    )
    return state.finish(
        op.operation_id,
        owner,
        request.digest,
        observation,
        custody=custody or OwnedStoppedCustody(op.operation_id, owner, request.digest),
        succeeded=True,
    )


def test_atomic_exact_scope_and_principal_scoped_replay_before_mutable_heads(provider):
    owner, config, targets, target, state = provider
    body = submission(target)
    accepted = admitted(provider)
    request = state.request(accepted.operation_id)
    assert request.spec == targets.get_spec(target.target_id)
    assert request.policy == policy()
    assert (request.product_policy_version, request.publication_mode) == (1, "hardlink")
    captured_product = request.product_policy
    assert captured_product.minimum_free_space_gib == config.storage.minimum_free_space_gib
    assert captured_product.minimum_free_space_percent == config.storage.minimum_free_space_percent
    renamed = targets.edit(
        target.target_id,
        EditStorageTarget(expected_version=target.version, name="Renamed", desired_state="enabled"),
        ADMIN,
    )
    defaults = targets.list()
    targets.set_default(
        SelectDefaultStorageTarget(
            expected_version=defaults.default_version,
            target_id=target.target_id,
            expected_target_version=renamed.version,
        ),
        ADMIN,
    )
    owner.connection.execute(
        "INSERT INTO product_policies SELECT 2,'copy',maximum_revisions,"
        "17,23,sync_json,"
        "verification_json,repair_json FROM product_policies WHERE version=1"
    )
    owner.connection.execute("UPDATE configuration_owner SET policy_version=2")
    replay = StorageProviderState(TargetState(owner.index, config))
    assert replay.admit(target.target_id, body, ADMIN, "provider-test") == accepted
    assert replay.request(accepted.operation_id) == request
    with pytest.raises(RequestError) as error:
        replay.admit(
            target.target_id, body.model_copy(update={"action": "realize"}), ADMIN, "provider-test"
        )
    assert error.value.status_code == 409
    second = state.admit(
        target.target_id,
        submission(renamed),
        replace(ADMIN, subject="other-human"),
        "provider-test",
    )
    assert second.operation_id != accepted.operation_id
    assert second.product_policy_version == 2
    assert second.publication_mode == "copy"
    assert state.request(second.operation_id).product_policy.minimum_free_space_gib == 17
    assert state.request(second.operation_id).product_policy.minimum_free_space_percent == 23
    assert replay.request(accepted.operation_id).product_policy == captured_product
    assert not config.storage.archive_root.exists()
    validate_storage_provider_state(owner.index)


def test_two_real_sql_admissions_with_same_key_converge(provider, monkeypatch):
    owner, _, _, target, state = provider
    barrier = Barrier(2)
    original = state._write

    def racing(units, **kwargs):
        barrier.wait(timeout=5)
        return original(units, **kwargs)

    monkeypatch.setattr(state, "_write", racing)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(state.admit, target.target_id, submission(target), ADMIN, "racing-key")
            for _ in range(2)
        ]
        values = [future.result(timeout=10) for future in futures]
    assert values[0] == values[1]
    assert owner.query("SELECT COUNT(*) FROM storage_provider_operations") == ((1,),)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_admission_seals") == ((1,),)


@pytest.mark.parametrize("changed", ["target", "product-policy"])
def test_cas_change_between_capture_and_commit_rolls_back_whole_admission(
    provider, monkeypatch, changed
):
    owner, _, targets, target, state = provider
    original = state._write

    def stale(units, **kwargs):
        if changed == "target":
            targets.edit(
                target.target_id,
                EditStorageTarget(
                    expected_version=target.version,
                    name="Concurrent rename",
                    desired_state="enabled",
                ),
                ADMIN,
            )
        else:
            owner.connection.execute(
                "INSERT INTO product_policies SELECT 2,'copy',maximum_revisions,"
                "minimum_free_space_gib,minimum_free_space_percent,sync_json,"
                "verification_json,repair_json FROM product_policies WHERE version=1"
            )
            owner.connection.execute("UPDATE configuration_owner SET policy_version=2")
        return original(units, **kwargs)

    monkeypatch.setattr(state, "_write", stale)
    with pytest.raises(RequestError) as error:
        admitted(provider)
    assert error.value.status_code == 409
    assert owner.query("SELECT COUNT(*) FROM storage_provider_operations") == ((0,),)


def test_unknown_commit_never_reclassified_as_rollback_or_replayed(provider, monkeypatch):
    _, _, _, _, state = provider
    original = state.index.submit

    def unknown(*args, **kwargs):
        future = original(*args, **kwargs)
        future.result()

        uncertain = Future()
        uncertain.set_exception(ReadIndexError.single("lost acknowledgement", code="HFAPI023"))
        return uncertain

    monkeypatch.setattr(state.index, "submit", unknown)
    with pytest.raises(OperationError) as error:
        admitted(provider)
    assert error.value.status_code == 503


def test_claim_custody_uncertainty_and_frozen_completion_retain_one_slot(provider):
    owner, _, targets, target, state = provider
    first, second = admitted(provider), admitted(provider, "second-key")
    request = state.request(first.operation_id)
    assert state.claim(first.operation_id, "1" * 32, request.digest) == request
    draining = edit(targets, target, "draining")
    with pytest.raises(RequestError):
        edit(targets, draining, "disabled")
    assert (
        state.claim(second.operation_id, "2" * 32, state.request(second.operation_id).digest)
        is None
    )
    freeze(owner, targets)
    uncertain = state.mark_uncertain(first.operation_id, "1" * 32, request.digest)
    assert uncertain.state == "uncertain"
    assert uncertain.completed_at is None
    assert (
        state.claim(second.operation_id, "2" * 32, state.request(second.operation_id).digest)
        is None
    )
    custody = OwnedStoppedCustody(first.operation_id, "1" * 32, request.digest)
    completed = finish(state, first, custody=custody)
    assert completed.state == "succeeded"
    assert custody.guards == 1
    assert targets.get(target.target_id).health.status == "ready"
    assert (
        state.claim(second.operation_id, "2" * 32, state.request(second.operation_id).digest)
        is None
    )
    validate_storage_provider_state(owner.index)


def test_pending_unmount_blocks_reenable_until_exact_stopped_outcome(provider):
    _, _, targets, target, state = provider
    target = edit(targets, edit(targets, target, "draining"), "disabled")
    op = state.admit(target.target_id, submission(target, "unmount"), ADMIN, "unmount-key")
    with pytest.raises(RequestError):
        edit(targets, target, "enabled")
    request = state.request(op.operation_id)
    assert state.claim(op.operation_id, "1" * 32, request.digest) == request
    assert finish(state, op).observation.status == "unmounted"
    assert edit(targets, target, "enabled").desired_state == "enabled"


def test_terminal_outcome_requires_exact_live_custody_capability(provider):
    owner, _, _, _, state = provider
    op = admitted(provider)
    request = state.request(op.operation_id)
    state.claim(op.operation_id, "1" * 32, request.digest)
    for proof in [
        OwnedStoppedCustody(op.operation_id, "2" * 32, request.digest),
        OwnedStoppedCustody(op.operation_id, "1" * 32, request.digest, valid=False),
    ]:
        with pytest.raises((OperationError, RequestError)):
            finish(state, op, custody=proof)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_results") == ((0,),)
    assert state.get(op.operation_id).state == "running"


@pytest.mark.parametrize(
    "limits",
    [ProviderLimits(max_operations=1), ProviderLimits(max_pending=1), ProviderLimits(max_bytes=1)],
)
def test_finite_service_budget_refuses_without_partial_rows(provider, limits):
    owner, _, targets, _, _state = provider
    admitted(provider)
    bounded = StorageProviderState(targets, limits=limits)
    with pytest.raises(OperationError) as error:
        bounded.admit(provider[3].target_id, submission(provider[3]), ADMIN, "overflow")
    assert error.value.status_code == 503
    assert owner.query("SELECT COUNT(*) FROM storage_provider_operations") == ((1,),)


def test_initialization_is_separate_and_policy_denied_without_any_effect(provider):
    _, config, _, target, state = provider

    spec = state.targets.get_spec(target.target_id)
    body = submission(target).model_copy(
        update={
            "action": "initialize",
            "initialize_confirmation": StorageInitializationConfirmation(
                target_id=target.target_id,
                spec_version=1,
                spec_digest=storage_spec_digest(spec),
                archive_id=target.archive_id,
                confirm_empty_owned_root=True,
            ),
        }
    )
    with pytest.raises(RequestError):
        state.admit(target.target_id, body, ADMIN, "initialization-key")
    assert not config.storage.archive_root.exists()


def test_admission_claim_and_observation_do_not_open_archive_or_policy_files(provider, monkeypatch):
    _, config, _, _, state = provider

    def refuse(*_args, **_kwargs):
        pytest.fail("SQL-only provider state attempted ordinary filesystem or mount-table access")

    with monkeypatch.context() as blocked:
        blocked.setattr(Path, "open", refuse)
        blocked.setattr("hfcache.storage.read_mount_table", refuse)
        op = admitted(provider)
        request = state.request(op.operation_id)
        assert state.claim(op.operation_id, "1" * 32, request.digest) == request
        assert state.get(op.operation_id).state == "running"
    assert not config.storage.archive_root.exists()


def test_wrong_or_incomplete_terminal_observation_cannot_commit(provider):
    owner, _, _, _, state = provider
    op = admitted(provider)
    request = state.request(op.operation_id)
    state.claim(op.operation_id, "1" * 32, request.digest)
    proof = OwnedStoppedCustody(op.operation_id, "1" * 32, request.digest)
    for archive_id, evidence_digest in [
        ("11111111-2222-3333-4444-555555555555", "a" * 64),
        (op.archive_id, None),
    ]:
        if evidence_digest is None:
            with pytest.raises(ValidationError, match="outcome evidence"):
                StorageProviderObservation(
                    observed_at=datetime.now(UTC),
                    status="ready",
                    archive_id=archive_id,
                    evidence_digest=evidence_digest,
                )
            continue
        observation = StorageProviderObservation(
            observed_at=datetime.now(UTC),
            status="ready",
            archive_id=archive_id,
            evidence_digest=evidence_digest,
        )
        with pytest.raises(RequestError):
            state.finish(
                op.operation_id,
                "1" * 32,
                request.digest,
                observation,
                custody=proof,
                succeeded=True,
            )
    assert owner.query("SELECT COUNT(*) FROM storage_provider_results") == ((0,),)
    assert state.get(op.operation_id).state == "running"


def test_new_validation_freezes_original_policy_after_new_registration_policy(provider):
    owner, config, targets, target, state = provider
    accepted = admitted(provider)
    frozen = state.request(accepted.operation_id)
    later_policy = policy().model_copy(update={"version": 2})
    later_targets = TargetState(owner.index, config, later_policy)
    later_target = later_targets.create(
        RegisterStorageTarget(
            name="Third",
            binding_id="third",
            expected_archive_id="58ca70ad-5c3d-4d79-8703-bbeb1740b62f",
        ),
        ADMIN,
    )
    later = StorageProviderState(later_targets)
    assert later.admit(target.target_id, submission(target), ADMIN, "provider-test") == accepted
    next_op = later.admit(target.target_id, submission(target), ADMIN, "another-validation")
    next_request = later.request(next_op.operation_id)
    assert next_request.spec == frozen.spec
    assert next_request.policy == frozen.policy == policy()
    assert next_request.provider_policy_version == 1
    other = later.admit(later_target.target_id, submission(later_target), ADMIN, "third-validation")
    assert later.request(other.operation_id).provider_policy_version == 2
    assert state.request(accepted.operation_id) == frozen
    assert owner.query("SELECT version FROM storage_provider_policies ORDER BY version") == (
        (1,),
        (2,),
    )
    assert targets.get_spec(target.target_id) == frozen.spec
    assert not config.storage.archive_root.exists()


def test_native_capacity_reserves_accepted_completion_and_lowered_limits(  # noqa: PLR0915 - finite native pressure followed by exact reservation/terminal proof
    provider, tmp_path
):
    owner, config, _, _, _ = provider
    original = policy()
    large_policy = StorageProviderPolicy.model_validate(
        original.model_dump(mode="json")
        | {
            "version": 2,
            "bindings": [binding.model_dump(mode="json") for binding in original.bindings]
            + [
                ApprovedStorageBinding.model_validate(
                    {
                        "binding_id": f"bulk-{number:03d}",
                        "name": "owned padding binding",
                        "nfs": {
                            "server": "nas.fixture",
                            "export": f"/bulk-{number:03d}/" + "x" * 960,
                            "mount_options": ["hard", "nodev", "noexec", "nosuid", "rw"],
                        },
                        "capacity_domain": "same-nas",
                        "capacity_policy_version": 1,
                    }
                ).model_dump(mode="json")
                for number in range(253)
            ],
        }
    )
    targets = TargetState(owner.index, config, large_policy)
    target = targets.create(
        RegisterStorageTarget(
            name="Capacity",
            binding_id="third",
            expected_archive_id="58ca70ad-5c3d-4d79-8703-bbeb1740b62f",
        ),
        ADMIN,
    )
    state = StorageProviderState(targets)
    history = 0
    pending_charge = None
    while True:
        used = owner.query("SELECT " + PROVIDER_USAGE_SQL)[0][0]
        if pending_charge is not None and MAX_PROVIDER_BYTES - used < 6 * pending_charge:
            break
        assert history < 512, "the finite synthetic policy must reach native capacity"
        op = state.admit(target.target_id, submission(target), ADMIN, f"history-{history}")
        request = state.request(op.operation_id)
        raw = owner.query(
            "SELECT request_json FROM storage_provider_requests WHERE operation_id=?",
            (op.operation_id,),
        )[0][0]
        pending_charge = len(raw.encode()) + PROVIDER_ROW_OVERHEAD + PROVIDER_EVIDENCE_RESERVATION
        owner_id = f"{history + 1:032x}"
        state.claim(op.operation_id, owner_id, request.digest)
        finish(state, op, owner_id)
        history += 1
    accepted = state.admit(target.target_id, submission(target), ADMIN, "reserved-owner")
    request = state.request(accepted.operation_id)
    owner_id = "f" * 32
    state.claim(accepted.operation_id, owner_id, request.digest)
    more = 0
    while True:
        try:
            state.admit(target.target_id, submission(target), ADMIN, f"queued-{more}")
        except OperationError as error:
            refusal_status = error.status_code
            break
        more += 1
        assert more < MAX_PROVIDER_PENDING
    before = owner.query("SELECT " + PROVIDER_USAGE_SQL)[0][0]
    assert refusal_status == 503
    count = owner.query("SELECT COUNT(*) FROM storage_provider_operations")[0][0]
    assert 0 < more + 1 < MAX_PROVIDER_PENDING
    assert MAX_PROVIDER_BYTES - before < pending_charge
    # Bypass service checks: native triggers must also reserve the whole request.
    overflow = request.model_copy(update={"operation_id": "e" * 32})
    raw = serialize(overflow.model_dump(mode="json"))
    actor, digest, version = owner.query(
        "SELECT principal_actor,submission_digest,expected_target_version "
        "FROM storage_provider_requests WHERE operation_id=?",
        (accepted.operation_id,),
    )[0]
    now = format_timestamp(datetime.now(UTC))
    owner.connection.execute("BEGIN")
    try:
        with pytest.raises(sqlite3.IntegrityError):  # noqa: PT012 - native atomic unit may fail before its deferred COMMIT
            owner.connection.execute(
                "INSERT INTO storage_provider_operations VALUES(?,?,1,'validate','queued',?,?)",
                (overflow.operation_id, target.target_id, now, now),
            )
            owner.connection.execute(
                "INSERT INTO storage_provider_requests VALUES(?,?,?,?,?,?,?)",
                (
                    overflow.operation_id,
                    overflow.digest,
                    raw,
                    actor,
                    hashlib.sha256(b"native-overflow").hexdigest(),
                    digest,
                    version,
                ),
            )
            owner.connection.execute("COMMIT")
    finally:
        owner.connection.execute("ROLLBACK")
    assert owner.query("SELECT COUNT(*) FROM storage_provider_operations") == ((count,),)
    assert owner.query("SELECT " + PROVIDER_USAGE_SQL) == ((before,),)
    lower = StorageProviderState(targets, limits=ProviderLimits(max_bytes=before - 1))
    with pytest.raises(OperationError):
        lower.admit(target.target_id, submission(target), ADMIN, "lower-limit-admission")
    message = "🦆" * 1024
    assert (
        lower.mark_uncertain(accepted.operation_id, owner_id, request.digest, message=message).state
        == "uncertain"
    )
    assert owner.query("SELECT " + PROVIDER_USAGE_SQL) == ((before,),)
    observation = StorageProviderObservation(
        observed_at=datetime.now(UTC),
        status="ready",
        archive_id=target.archive_id,
        evidence_digest="a" * 64,
    )
    done = lower.finish(
        accepted.operation_id,
        owner_id,
        request.digest,
        observation,
        custody=OwnedStoppedCustody(accepted.operation_id, owner_id, request.digest),
        succeeded=True,
        message=message,
    )
    after = owner.query("SELECT " + PROVIDER_USAGE_SQL)[0][0]
    assert done.state == "succeeded"
    assert after < before <= MAX_PROVIDER_BYTES
    assert owner.query("SELECT COUNT(*) FROM storage_provider_operations") == ((count,),)
    validate_storage_provider_state(owner.index)
    (tmp_path / "near-capacity.json").write_text(
        json.dumps(
            {
                "native_limit": MAX_PROVIDER_BYTES,
                "history": history,
                "other_pending": more,
                "reserved_usage_before": before,
                "usage_after_terminal": after,
                "request_and_reservation": pending_charge,
                "current_limit_lowered_to": before - 1,
                "native_overflow_rolled_back": True,
                "uncertainty_kept_total_reservation": True,
                "accepted_completion_recorded": True,
                "history_deleted": False,
            },
            indent=2,
        )
        + "\n"
    )


def test_legacy_review_requires_exact_live_capability_and_preserves_original(legacy_provider):
    owner, _, _, _, state, original = legacy_provider
    operation_id = original[0][0]
    assert has_legacy_provider_execution_hold(owner.index)
    for review in (
        True,
        {"operation_id": operation_id, "decision": "retained-inert"},
        OwnedLegacyReview("b" * 32),
        OwnedLegacyReview(operation_id, decision="succeeded"),
        OwnedLegacyReview(operation_id, fence_digest="X" * 64),
        OwnedLegacyReview(operation_id, valid=False),
        OwnedLegacyReview(operation_id, guard_valid=False),
    ):
        with pytest.raises((OperationError, RequestError)):
            state.review_legacy(operation_id, review=review)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_legacy_reviews") == ((0,),)
    before = owner.query("SELECT " + PROVIDER_USAGE_SQL)
    review = OwnedLegacyReview(operation_id)
    state.review_legacy(operation_id, review=review)
    assert (review.validations, review.guards) == (1, 1)
    assert owner.query("SELECT " + PROVIDER_USAGE_SQL) == before
    assert not has_legacy_provider_execution_hold(owner.index)
    state.review_legacy(operation_id, review=review)
    assert (review.validations, review.guards) == (2, 1)
    with pytest.raises(OperationError):
        state.review_legacy(operation_id, review=OwnedLegacyReview(operation_id, valid=False))
    with pytest.raises(RequestError):
        state.review_legacy(
            operation_id, review=OwnedLegacyReview(operation_id, fence_digest="f" * 64)
        )
    assert owner.query("SELECT * FROM storage_provider_operations") == original
    assert owner.query("SELECT COUNT(*) FROM storage_provider_requests") == ((0,),)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_results") == ((0,),)
    with pytest.raises(OperationError):
        state.request(operation_id)
    validate_storage_provider_state(owner.index)


def test_over_new_count_and_byte_limits_legacy_history_is_structurally_valid(tmp_path):
    config = bootstrap(tmp_path / "absent-archive")
    owner = migrate(legacy(tmp_path / "large-legacy.sqlite", config), config)
    upgrade(owner)
    targets = TargetState(owner.index, config, policy())
    target = targets.create(
        RegisterStorageTarget(
            name="Second", binding_id="second", expected_archive_id=OTHER_ARCHIVE
        ),
        ADMIN,
    )
    count = MAX_PROVIDER_BYTES // (PROVIDER_ROW_OVERHEAD + PROVIDER_LEGACY_REVIEW_BYTES) + 1
    assert count > MAX_PROVIDER_OPERATIONS
    owner.connection.execute("BEGIN")
    owner.connection.executemany(
        "INSERT INTO storage_provider_operations VALUES(?,?,1,'validate','queued',?,?)",
        (
            (
                f"{number:032x}",
                target.target_id,
                "2026-11-14T00:00:00.000000Z",
                "2026-11-14T00:00:00.000000Z",
            )
            for number in range(count)
        ),
    )
    owner.connection.execute("COMMIT")
    try:
        apply_provider_schema(owner)
        state = StorageProviderState(targets)
        before = owner.query("SELECT " + PROVIDER_USAGE_SQL)
        assert before[0][0] > MAX_PROVIDER_BYTES
        validate_storage_provider_state(owner.index)
        with pytest.raises(OperationError) as caught:
            state.admit(target.target_id, submission(target), ADMIN, "over-limit")
        assert caught.value.problems[0].code == "HFAPI005"
        operation_id = "0" * 32
        original = owner.query(
            "SELECT * FROM storage_provider_operations WHERE operation_id=?", (operation_id,)
        )
        state.review_legacy(operation_id, review=OwnedLegacyReview(operation_id))
        assert owner.query("SELECT " + PROVIDER_USAGE_SQL) == before
        assert owner.query("SELECT COUNT(*) FROM storage_provider_operations") == ((count,),)
        assert (
            owner.query(
                "SELECT * FROM storage_provider_operations WHERE operation_id=?", (operation_id,)
            )
            == original
        )
        assert has_legacy_provider_execution_hold(owner.index)
        validate_storage_provider_state(owner.index)
        assert not config.storage.archive_root.exists()
    finally:
        owner.connection.close()


def test_legacy_review_records_during_freeze_without_thawing_execution(legacy_provider):
    owner, config, targets, target, state, original = legacy_provider
    operation = admitted(legacy_provider[:5])
    request = state.request(operation.operation_id)
    freeze(owner, targets)
    # A fresh maintenance reader needs neither writable/selected authority nor
    # a current provider policy to record this protected historical decision.
    reviewer = StorageProviderState(TargetState(owner.index, config))
    reviewer.review_legacy(original[0][0], review=OwnedLegacyReview(original[0][0]))
    assert not has_legacy_provider_execution_hold(owner.index)
    assert state.claim(operation.operation_id, "1" * 32, request.digest) is None
    with pytest.raises((OperationError, RequestError)):
        state.admit(target.target_id, submission(target), ADMIN, "new-while-frozen")
    with pytest.raises(sqlite3.IntegrityError):
        owner.connection.execute(
            "INSERT INTO job_attempts(attempt_id,state) VALUES(?,'claimed')", ("b" * 32,)
        )
    assert owner.query("SELECT phase FROM authority_state") == (("frozen",),)
    assert (
        owner.query(
            "SELECT * FROM storage_provider_operations WHERE operation_id=?", (original[0][0],)
        )
        == original
    )
    validate_storage_provider_state(owner.index)


def test_full_product_capture_preserves_values_across_sql_json_key_order(provider):
    owner, _, _, target, state = provider
    # Actual immutable new product row: nested object order differs from the
    # canonical request without changing any node, type or policy meaning.
    rows = owner.query(
        "SELECT sync_json,verification_json,repair_json FROM product_policies WHERE version=1"
    )[0]
    reordered = tuple(json.dumps(dict(reversed(tuple(json.loads(raw).items())))) for raw in rows)
    owner.connection.execute(
        "INSERT INTO product_policies SELECT 2,publication_mode,maximum_revisions,"
        "minimum_free_space_gib,minimum_free_space_percent,?,?,? "
        "FROM product_policies WHERE version=1",
        reordered,
    )
    owner.connection.execute("UPDATE configuration_owner SET policy_version=2")
    accepted = state.admit(target.target_id, submission(target), ADMIN, "unordered-product-json")
    request = state.request(accepted.operation_id)
    assert request.product_policy_version == 2
    assert request.product_policy.sync.model_dump(mode="json") == json.loads(rows[0])
    assert json.loads(request.product_policy_bytes)["verification"] == json.loads(rows[1])
    validate_storage_provider_state(owner.index)
