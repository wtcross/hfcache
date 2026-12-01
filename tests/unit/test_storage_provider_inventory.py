"""INV-026: private immutable history on real SQLite; no Root/NFS qualification."""

# The shared imported fixture registers its exact name.
# ruff: noqa: F811

import json
import sqlite3
from datetime import datetime
from typing import Any, cast

import pytest

from hfcache.errors import OperationError, RequestError
from hfcache.job_effect_admission import validated_target_operation
from hfcache.job_target import PhysicalOwner, TargetExecutionFacts
from hfcache.read_database import ReadIndexConstraintError
from hfcache.storage_models import (
    BindStorageTarget,
    EditStorageTarget,
    RegisterStorageTarget,
    SelectDefaultStorageTarget,
)
from hfcache.storage_provider_contract import StorageProviderObservation
from hfcache.storage_provider_inventory import (
    _PUBLICATION_KEY,
    ProviderIdentityPublication,
    build_provider_context,
    context_insert,
    identity_insert,
    inventory_cas,
)
from hfcache.storage_provider_inventory_codec import (
    ProviderInventoryError,
    ProviderInventoryScope,
    decode_identity_evidence,
)
from hfcache.storage_provider_schema import PROVIDER_EVIDENCE_RESERVATION, PROVIDER_USAGE_SQL
from hfcache.storage_provider_state import validate_storage_provider_state
from tests.fixtures.storage_examples import SQLiteIndex
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_provider_inventory_codec import AT, CONTROLLER, identity_document
from tests.unit.test_storage_provider_state import (
    OwnedStoppedCustody,
    admitted,
    freeze,
    provider,  # noqa: F401 - shared actual SQLite fixture
    submission,
)

SCOPE = ProviderInventoryScope(CONTROLLER, "4" * 64, "5" * 64)


def publication(state, operation, owner, *, physical=("0x22", "10"), context=None):
    request = state.request(operation.operation_id)
    inventory = json.loads(context.inventory_bytes) if context is not None else None
    document, message = identity_document(
        request, owner_id=owner, physical=physical, inventory=inventory
    )
    facts = decode_identity_evidence(
        json.dumps(document, sort_keys=True, separators=(",", ":")).encode() + b"\n",
        message=message,
    )
    custody = OwnedStoppedCustody(request.operation_id, owner, request.digest)
    # Explicit test-owned private constructor exercises SQL only. There is no
    # production factory or authenticated native/compound bridge in this slice.
    return ProviderIdentityPublication(facts, custody, _key=_PUBLICATION_KEY), custody


def commit_identity(state, operation, proof, custody, *, succeeded=True):
    observed = proof.facts.receipt.observation_bytes
    assert observed is not None
    observation = StorageProviderObservation.model_validate_json(observed)
    return state.finish(
        operation.operation_id,
        proof.facts.message.owner_id,
        state.request(operation.operation_id).digest,
        observation,
        custody=custody,
        succeeded=succeeded,
        identity=proof,
        error_code=None if succeeded else "HFDEP008",
    )


@pytest.fixture
def known_original(provider):
    owner, _, targets, _, state = provider
    state._clock = lambda: datetime.fromisoformat(AT.replace("Z", "+00:00"))
    original = targets.get("default")
    original = targets.bind(
        "default",
        BindStorageTarget(
            expected_version=original.version,
            expected_spec_version=original.spec_version,
            binding_id="original",
        ),
        ADMIN,
    )
    operation = state.admit("default", submission(original), ADMIN, "original-identity")
    request = state.request(operation.operation_id)
    assert state.claim(operation.operation_id, "1" * 32, request.digest) is not None
    proof, custody = publication(state, operation, "1" * 32, physical=("0x11", "9"))
    commit_identity(state, operation, proof, custody)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((1,),)
    return provider


def test_unknown_original_cannot_be_inferred_empty_and_no_claim_is_published(provider):
    owner, config, _, _, state = provider
    operation = admitted(provider)
    with pytest.raises(OperationError):
        state.claim_with_context(
            operation.operation_id,
            "2" * 32,
            state.request(operation.operation_id).digest,
            scope=SCOPE,
        )
    assert owner.query("SELECT COUNT(*) FROM storage_provider_claims") == ((0,),)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_execution_contexts") == ((0,),)
    assert not config.storage.archive_root.exists()


def test_context_atomically_claims_and_freezes_every_owner(known_original):
    owner, config, _, target, state = known_original
    operation = admitted(known_original)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    assert context is not None
    assert {row.target_id for row in context.owners} == {"default", target.target_id}
    owners = {row.target_id: row for row in context.owners}
    assert owners["default"].identity is not None
    assert owners[target.target_id].identity is None
    assert state.get(operation.operation_id).state == "running"
    assert state.execution_context(operation.operation_id) == context
    assert (
        state.claim_with_context(
            operation.operation_id,
            "2" * 32,
            state.request(operation.operation_id).digest,
            scope=SCOPE,
        )
        == context
    )
    assert (
        state.claim_with_context(
            operation.operation_id,
            "3" * 32,
            state.request(operation.operation_id).digest,
            scope=SCOPE,
        )
        is None
    )
    validate_storage_provider_state(owner.index)
    assert not config.storage.archive_root.exists()


def test_generic_protocol_data_and_public_health_cannot_publish_identity(known_original):
    _, _, _, _, state = known_original
    operation = admitted(known_original)
    request = state.request(operation.operation_id)
    state.claim(operation.operation_id, "2" * 32, request.digest)
    document, message = identity_document(request)
    facts = decode_identity_evidence(
        json.dumps(document, sort_keys=True, separators=(",", ":")).encode() + b"\n",
        message=message,
    )
    custody = OwnedStoppedCustody(operation.operation_id, "2" * 32, request.digest)
    for supplied in (custody, document, True):
        with pytest.raises(RequestError):
            state.record_identity_checkpoint(supplied)
        with pytest.raises(ProviderInventoryError):
            identity_insert(cast("Any", supplied))
    with pytest.raises(ProviderInventoryError):
        ProviderIdentityPublication(facts, custody, _key=object())


def test_checkpoint_retains_lane_and_private_history_without_ready(known_original):
    owner, _, _, _, state = known_original
    operation = admitted(known_original)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    proof, _ = publication(state, operation, "2" * 32, context=context)
    state.record_identity_checkpoint(proof)
    state.record_identity_checkpoint(proof)
    assert state.get(operation.operation_id).state == "running"
    assert state.get(operation.operation_id).observation is None
    assert owner.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((2,),)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_results") == ((1,),)
    assert owner.query(
        "SELECT status FROM storage_target_observations WHERE provider_operation_id=?",
        (operation.operation_id,),
    ) == (("checking",),)
    validate_storage_provider_state(owner.index)


def test_private_native_inventory_and_epoch_must_match_frozen_claim(known_original):
    owner, _, _, _, state = known_original
    operation = admitted(known_original)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    assert context is not None
    proof, _ = publication(state, operation, "2" * 32)
    with pytest.raises(RequestError):
        state.record_identity_checkpoint(proof)
    document, message = identity_document(
        state.request(operation.operation_id), inventory=json.loads(context.inventory_bytes)
    )
    document["epoch_digest"] = "e" * 64
    facts = decode_identity_evidence(
        json.dumps(document, sort_keys=True, separators=(",", ":")).encode() + b"\n",
        message=message,
    )
    stale = ProviderIdentityPublication(
        facts,
        OwnedStoppedCustody(operation.operation_id, "2" * 32, message.request_digest),
        _key=_PUBLICATION_KEY,
    )
    with pytest.raises(RequestError):
        state.record_identity_checkpoint(stale)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((1,),)


def test_qualified_success_requires_private_identity_and_commits_it_atomically(known_original):
    owner, _, _, _, state = known_original
    operation = admitted(known_original)
    request = state.request(operation.operation_id)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, request.digest, scope=SCOPE
    )
    proof, custody = publication(state, operation, "2" * 32, context=context)
    observation = StorageProviderObservation.model_validate_json(
        proof.facts.receipt.observation_bytes or b"null"
    )
    with pytest.raises(RequestError):
        state.finish(
            operation.operation_id,
            "2" * 32,
            request.digest,
            observation,
            custody=custody,
            succeeded=True,
        )
    assert state.get(operation.operation_id).state == "running"
    committed = commit_identity(state, operation, proof, custody)
    assert committed.state == "succeeded"
    assert owner.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((2,),)
    assert state.targets.get(operation.target_id).health.status == "ready"
    validate_storage_provider_state(owner.index)


def test_effect_admission_requires_current_private_capability_evidence(known_original):
    owner, _, _, _, state = known_original
    operation = admitted(known_original)
    request = state.request(operation.operation_id)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, request.digest, scope=SCOPE
    )
    proof, custody = publication(state, operation, "2" * 32, context=context)
    physical = PhysicalOwner(
        target_id=request.target_id,
        archive_id=request.spec.archive_id,
        endpoint=proof.facts.endpoint,
        filesystem_id=proof.facts.filesystem_id,
        root_inode=int(proof.facts.root_inode),
    )
    original = PhysicalOwner(
        target_id="default",
        archive_id=state.targets.get("default").archive_id,
        endpoint=proof.facts.endpoint,
        filesystem_id="0x11",
        root_inode=9,
    )
    storage = TargetExecutionFacts(
        spec=request.spec,
        policy=request.policy,
        owners=tuple(sorted((original, physical), key=lambda o: o.target_id)),
    )
    mode, boot = request.publication_mode, proof.facts.boot_id
    assert validated_target_operation(owner.index, storage, mode, SCOPE, boot) is None
    commit_identity(state, operation, proof, custody)
    assert (
        validated_target_operation(owner.index, storage, mode, SCOPE, boot)
        == operation.operation_id
    )
    other_mode = "copy" if mode == "hardlink" else "hardlink"
    assert validated_target_operation(owner.index, storage, other_mode, SCOPE, boot) is None
    assert validated_target_operation(owner.index, storage, mode, SCOPE, "wrong-boot") is None
    changed = ProviderInventoryScope(SCOPE.controller_id, SCOPE.selection_digest, "6" * 64)
    assert validated_target_operation(owner.index, storage, mode, changed, boot) is None


def test_failure_of_final_insert_rolls_back_identity_result_health_and_lane(known_original):
    owner, _, _, _, state = known_original
    operation = admitted(known_original)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    proof, custody = publication(state, operation, "2" * 32, context=context)
    owner.connection.execute(
        "CREATE TRIGGER owned_fail BEFORE INSERT ON storage_provider_results "
        "BEGIN SELECT RAISE(ABORT,'owned failure'); END"
    )
    with pytest.raises(RequestError):
        commit_identity(state, operation, proof, custody)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((1,),)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_results") == ((1,),)
    assert state.get(operation.operation_id).state == "running"
    assert state.targets.get(operation.target_id).health.status == "checking"
    assert state.execution_context(operation.operation_id) == context


def test_cas_detects_same_count_owner_drift_and_publishes_nothing(known_original):
    owner, _, _, _, state = known_original
    operation = admitted(known_original)
    request = state.request(operation.operation_id)
    _, message = identity_document(request)
    with owner.snapshot() as snapshot:
        context = build_provider_context(snapshot, message, SCOPE)
    # Replace a retained identity's whole core without changing any row count.
    # This deliberate corruption needs dropped retention triggers; normal SQL
    # cannot do it. The CAS still detects the exact changed fact set.
    owner.connection.execute("DROP TRIGGER storage_provider_identity_evidence_retain_UPDATE")
    owner.connection.execute("UPDATE storage_provider_identity_evidence SET root_inode='99'")
    statement = inventory_cas(context)
    assert owner.query(statement.sql, statement.parameters) == ()
    with pytest.raises(ReadIndexConstraintError):
        owner.submit((statement, context_insert(context, AT))).result()
    assert owner.query("SELECT COUNT(*) FROM storage_provider_execution_contexts") == ((0,),)


@pytest.mark.parametrize("desired", ["disabled", "retired"])
def test_offline_disabled_retired_owner_history_remains_in_inventory(known_original, desired):
    owner, _, targets, target, state = known_original
    operation = admitted(known_original)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    proof, custody = publication(state, operation, "2" * 32, context=context)
    commit_identity(state, operation, proof, custody)
    current = targets.get(target.target_id)
    current = targets.edit(
        target.target_id,
        EditStorageTarget(
            expected_version=current.version, name=current.name, desired_state="draining"
        ),
        ADMIN,
    )
    current = targets.edit(
        target.target_id,
        EditStorageTarget(
            expected_version=current.version, name=current.name, desired_state="disabled"
        ),
        ADMIN,
    )
    if desired == "retired":
        targets.edit(
            target.target_id,
            EditStorageTarget(
                expected_version=current.version, name=current.name, desired_state="retired"
            ),
            ADMIN,
        )
    third = targets.create(
        RegisterStorageTarget(
            name="Third",
            binding_id="third",
            expected_archive_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        ),
        ADMIN,
    )
    next_op = state.admit(third.target_id, submission(third), ADMIN, "third-inventory")
    next_context = state.claim_with_context(
        next_op.operation_id, "3" * 32, state.request(next_op.operation_id).digest, scope=SCOPE
    )
    assert next_context is not None
    retained = next(row for row in next_context.owners if row.target_id == target.target_id)
    assert retained.identity is not None
    assert retained.identity[1] == "0x22"
    assert owner.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((2,),)


def test_private_rows_cannot_be_updated_deleted_replaced(known_original):
    owner, _, _, _, state = known_original
    operation = admitted(known_original)
    state.claim_with_context(
        operation.operation_id, "2" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    for table in ("storage_provider_identity_evidence", "storage_provider_execution_contexts"):
        before = owner.query("SELECT * FROM " + table)
        for sql in (
            "UPDATE " + table + " SET operation_id=operation_id",
            "DELETE FROM " + table,
            "INSERT OR REPLACE INTO " + table + " SELECT * FROM " + table,
        ):
            with pytest.raises(sqlite3.IntegrityError):
                owner.connection.execute(sql)
        assert owner.query("SELECT * FROM " + table) == before


def test_reservations_include_private_bytes_and_corrupt_history_is_refused(known_original):
    owner, _, _, _, state = known_original
    operation = admitted(known_original)
    before = owner.query("SELECT " + PROVIDER_USAGE_SQL)[0][0]
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    assert context is not None
    assert owner.query("SELECT " + PROVIDER_USAGE_SQL)[0][0] == before
    assert len(context.canonical_bytes) < PROVIDER_EVIDENCE_RESERVATION
    owner.connection.execute("DROP TRIGGER storage_provider_identity_evidence_retain_UPDATE")
    owner.connection.execute(
        "UPDATE storage_provider_identity_evidence SET record_digest=?", ("e" * 64,)
    )
    with pytest.raises(OperationError):
        validate_storage_provider_state(owner.index)


def test_possible_previous_effect_without_identity_refuses_future_context(known_original):
    owner, _, _, _, state = known_original
    operation = admitted(known_original)
    request = state.request(operation.operation_id)
    state.claim(operation.operation_id, "2" * 32, request.digest)
    state.finish(
        operation.operation_id,
        "2" * 32,
        request.digest,
        StorageProviderObservation(
            observed_at=datetime.fromisoformat(AT.replace("Z", "+00:00")), status="unavailable"
        ),
        custody=OwnedStoppedCustody(operation.operation_id, "2" * 32, request.digest),
        succeeded=False,
        error_code="HFMNT016",
    )
    later = admitted(known_original, key="after-unknown-history")
    with pytest.raises(OperationError):
        state.claim_with_context(
            later.operation_id, "3" * 32, state.request(later.operation_id).digest, scope=SCOPE
        )
    assert state.get(later.operation_id).state == "queued"
    assert owner.query("SELECT COUNT(*) FROM storage_provider_execution_contexts") == ((0,),)


def assert_physical_conflict(owner, state, operation, context, physical):
    assert context is not None
    history = "SELECT * FROM storage_provider_identity_evidence ORDER BY operation_id"
    before = owner.query(history)
    # The native codec compares the proposed identity to the exact frozen inventory.
    with pytest.raises(ProviderInventoryError):
        publication(state, operation, context.owner_id, physical=physical, context=context)

    # Omitting the inventory yields decodable evidence. The state owner checks the
    # frozen context, and SQLite independently compares the proposed physical row.
    proof, _ = publication(state, operation, context.owner_id, physical=physical)
    with pytest.raises(RequestError):
        state.record_identity_checkpoint(proof)
    insert = identity_insert(proof)
    with pytest.raises(
        sqlite3.IntegrityError, match="identity requires exact retained native custody"
    ):
        owner.connection.execute(insert.sql, insert.parameters)

    assert owner.query(history) == before
    assert state.get(operation.operation_id).state == "running"
    assert state.execution_context(operation.operation_id) == context


@pytest.mark.parametrize("physical", [("0x11", "10"), ("0x33", "99")])
def test_duplicate_or_changed_physical_core_never_advances_history(known_original, physical):
    owner, _, _, _, state = known_original
    first = admitted(known_original)
    context = state.claim_with_context(
        first.operation_id, "2" * 32, state.request(first.operation_id).digest, scope=SCOPE
    )
    proof, custody = publication(state, first, "2" * 32, context=context)
    commit_identity(state, first, proof, custody)
    later = admitted(known_original, key="physical-drift")
    context = state.claim_with_context(
        later.operation_id, "3" * 32, state.request(later.operation_id).digest, scope=SCOPE
    )
    assert_physical_conflict(owner, state, later, context, physical)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((2,),)


def test_sqlite_backup_restore_retains_private_history_and_frozen_context(known_original, tmp_path):
    owner, config, _, _, state = known_original
    operation = admitted(known_original)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    proof, custody = publication(state, operation, "2" * 32, context=context)
    commit_identity(state, operation, proof, custody)
    destination = tmp_path / "owned-backup.sqlite"
    backup = sqlite3.connect(destination)
    try:
        owner.connection.backup(backup)
    finally:
        backup.close()
    restored = SQLiteIndex(destination)
    try:
        validate_storage_provider_state(restored.index)
        for table in (
            "storage_provider_identity_evidence",
            "storage_provider_execution_contexts",
            "storage_provider_requests",
            "storage_provider_results",
        ):
            assert restored.query(
                "SELECT * FROM " + table + " ORDER BY operation_id"
            ) == owner.query("SELECT * FROM " + table + " ORDER BY operation_id")
        assert not config.storage.archive_root.exists()
    finally:
        restored.connection.close()


def test_first_identity_cannot_establish_second_owner_of_same_fsid(known_original):
    owner, _, _, _, state = known_original
    operation = admitted(known_original)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    assert_physical_conflict(owner, state, operation, context, ("0x11", "10"))
    assert owner.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((1,),)


def test_exact_claimed_identity_outcome_finishes_after_admission_freeze(known_original):
    owner, _, targets, target, state = known_original
    operation = admitted(known_original)
    later = admitted(known_original, key="accepted-before-freeze")
    request = state.request(operation.operation_id)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, request.digest, scope=SCOPE
    )
    proof, custody = publication(state, operation, "2" * 32, context=context)
    freeze(owner, targets)
    with pytest.raises(RequestError):
        state.admit(target.target_id, submission(target), ADMIN, "frozen-new-admission")
    committed = commit_identity(state, operation, proof, custody)
    assert committed.state == "succeeded"
    assert state.targets.get(target.target_id).health.status == "ready"
    assert owner.query(
        "SELECT COUNT(*) FROM storage_provider_operations WHERE state IN ('running','uncertain')"
    ) == ((0,),)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((2,),)
    later_request = state.request(later.operation_id)
    assert state.claim(later.operation_id, "3" * 32, later_request.digest) is None
    assert (
        state.claim_with_context(later.operation_id, "3" * 32, later_request.digest, scope=SCOPE)
        is None
    )
    assert state.execution_context(later.operation_id) is None
    validate_storage_provider_state(owner.index)


def test_accepted_context_stays_frozen_across_rename_and_default_change(known_original):
    _, _, targets, target, state = known_original
    operation = admitted(known_original)
    request = state.request(operation.operation_id)
    context = state.claim_with_context(
        operation.operation_id, "2" * 32, request.digest, scope=SCOPE
    )
    renamed = targets.edit(
        target.target_id,
        EditStorageTarget(
            expected_version=target.version,
            name="Renamed after acceptance",
            desired_state="enabled",
        ),
        ADMIN,
    )
    defaults = targets.list()
    targets.set_default(
        SelectDefaultStorageTarget(
            expected_version=defaults.default_version,
            target_id=renamed.target_id,
            expected_target_version=renamed.version,
        ),
        ADMIN,
    )
    assert (
        state.claim_with_context(operation.operation_id, "2" * 32, request.digest, scope=SCOPE)
        == context
    )
    assert state.request(operation.operation_id) == request
