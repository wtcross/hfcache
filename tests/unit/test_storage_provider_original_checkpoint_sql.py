"""Original-checkpoint SQL facts: no Root publication/profile or archive effects."""

# Imported pytest fixture retains its exact registration name.
# ruff: noqa: F811

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

import pytest

from hfcache.errors import OperationError, RequestError
from hfcache.models import serialize
from hfcache.read_database import ReadIndexConstraintError, Statement
from hfcache.storage_models import BindStorageTarget
from hfcache.storage_provider_inventory import original_checkpoint_values
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from hfcache.storage_provider_original_checkpoint import (
    OriginalCheckpointReply,
    decode_original_checkpoint,
    encode_original_checkpoint,
)
from hfcache.storage_provider_protocol import decode_request, encode_request
from hfcache.storage_provider_schema import (
    MAX_ORIGINAL_CHECKPOINT_BYTES,
    PROVIDER_EVIDENCE_RESERVATION,
    PROVIDER_PRIVATE_ROW_BYTES,
    PROVIDER_ROW_OVERHEAD,
    PROVIDER_USAGE_SQL,
    provider_future_bytes_sql,
)
from hfcache.storage_provider_state import ProviderLimits, validate_storage_provider_state
from hfcache.storage_provider_transport import (
    OriginalCheckpointPublication,
    ProviderBrokerSession,
    ProviderTransportError,
    _ClientPin,
)
from tests.fixtures.examples import storage_provider_identity_document
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_provider_inventory import SCOPE, commit_identity, publication
from tests.unit.test_storage_provider_inventory_codec import AT
from tests.unit.test_storage_provider_state import (  # noqa: F401 - shared real SQLite fixture
    provider,
    submission,
)

TABLE = "storage_provider_original_checkpoints"


def checkpoint_facts(  # noqa: PLR0913 - exact independent canonical factual bindings
    state, operation, owner_id="1" * 32, *, physical=("0x11", "9"), controller_id=None, scope=None
):
    request = state.request(operation.operation_id)
    document, message = storage_provider_identity_document(
        request, owner_id=owner_id, physical=physical
    )
    if controller_id is not None:
        envelope = json.loads(message.canonical_bytes)
        envelope["controller_id"] = controller_id
        message = decode_request(encode_request(envelope))
    native = json.loads(json.loads(document["receipt_json"])["evidence_json"])
    scope = scope or ProviderInventoryScope(
        message.controller_id, document["selection_digest"], document["epoch_digest"]
    )
    value = {
        "schema_version": 1,
        "kind": "storage-provider-original-checkpoint",
        "controller_id": message.controller_id,
        "selection_digest": scope.selection_digest,
        "epoch_digest": scope.epoch_digest,
        "boot_id": document["boot_id"],
        "operation_id": message.operation_id,
        "owner_id": message.owner_id,
        "request_digest": message.request_digest,
        "observed_at": AT,
        "identity": native["identity"],
        "inspection": {
            "pid": 1024,
            "start_ticks": 40000,
            "cgroup": "/system.slice/hfcache-storage-provider.service/payload-"
            + message.operation_id
            + "-original-checkpoint",
        },
    }
    return decode_original_checkpoint(
        encode_original_checkpoint(value, message=message), message=message
    )


def insert_checkpoint(state, facts):
    # Trusted owned SQL fixture data only. No production/native grant factory exists.
    values = original_checkpoint_values(facts, "d" * 64)
    state.index.submit(
        (
            Statement(
                "INSERT INTO " + TABLE + " VALUES(" + ",".join("?" for _ in values) + ")", values
            ),
        )
    ).result()
    return values


def claim_original(provider, *, key="initial-original", owner_id="1" * 32):
    owner, _, targets, _, state = provider
    state._clock = lambda: datetime.fromisoformat(AT.replace("Z", "+00:00"))
    target = targets.get("default")
    if not target.bound:
        target = targets.bind(
            "default",
            BindStorageTarget(
                expected_version=target.version,
                expected_spec_version=target.spec_version,
                binding_id="original",
            ),
            ADMIN,
        )
    operation = state.admit("default", submission(target), ADMIN, key)
    request = state.request(operation.operation_id)
    assert state.claim(operation.operation_id, owner_id, request.digest) is not None
    return owner, state, operation


def test_initial_checkpoint_seals_complete_context_without_ready_or_claim_release(provider):
    owner, state, operation = claim_original(provider)
    with pytest.raises(OperationError):
        state.claim_with_context(
            operation.operation_id,
            "1" * 32,
            state.request(operation.operation_id).digest,
            scope=SCOPE,
        )
    facts = checkpoint_facts(state, operation)
    before = owner.query("SELECT " + PROVIDER_USAGE_SQL)[0][0]
    health_before = owner.query(
        "SELECT * FROM storage_target_observations WHERE provider_operation_id=?",
        (operation.operation_id,),
    )
    spent_sql = (
        "SELECT "
        + provider_future_bytes_sql("o.operation_id")
        + " FROM storage_provider_operations o WHERE o.operation_id=?"
    )
    spent_before = owner.query(spent_sql, (operation.operation_id,))[0][0]
    insert_checkpoint(state, facts)
    assert owner.query("SELECT " + PROVIDER_USAGE_SQL)[0][0] == before
    assert (
        owner.query(spent_sql, (operation.operation_id,))[0][0] - spent_before
        == len(facts.canonical_bytes) + PROVIDER_PRIVATE_ROW_BYTES
    )
    assert state.get(operation.operation_id).state == "running"
    assert (
        owner.query(
            "SELECT * FROM storage_target_observations WHERE provider_operation_id=?",
            (operation.operation_id,),
        )
        == health_before
    )
    context = state.claim_with_context(
        operation.operation_id, "1" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    assert context is not None
    original = next(item for item in context.owners if item.original)
    assert original.identity == ("192.0.2.4", "0x11", "9", facts.digest)
    validate_storage_provider_state(owner.index)


def test_same_claim_can_append_full_validation_after_readonly_checkpoint(provider):
    owner, state, operation = claim_original(provider)
    facts = checkpoint_facts(state, operation)
    insert_checkpoint(state, facts)
    context = state.claim_with_context(
        operation.operation_id, "1" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    assert context is not None
    full, custody = publication(state, operation, "1" * 32, physical=("0x11", "9"), context=context)
    commit_identity(state, operation, full, custody)
    assert owner.query("SELECT COUNT(*) FROM " + TABLE) == ((1,),)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((1,),)
    validate_storage_provider_state(owner.index)


@contextmanager
def local_publication(proof):
    """Owned local SQL fixture. Substitute only the Root channel qualification."""
    session = object.__new__(ProviderBrokerSession)
    session._mutex = threading.RLock()
    session._pid, session._active = os.getpid(), True
    session._checkpoint_key = object()
    session._custody = _ClientPin(session)
    publication = OriginalCheckpointPublication(session, proof, _key=session._checkpoint_key)
    session._checkpoint_publication = publication
    try:
        yield publication
    finally:
        session._active = False
        session._custody.close()


def test_original_publication_commits_only_bound_private_history(provider, monkeypatch):
    owner, state, operation = claim_original(provider)
    facts = checkpoint_facts(state, operation)
    before = state.get(operation.operation_id)
    proof = OriginalCheckpointReply(facts, "c" * 64)
    monkeypatch.setattr(
        OriginalCheckpointPublication, "validate", OriginalCheckpointPublication._require_current
    )
    with pytest.raises(OperationError):
        state.record_original_checkpoint(proof, scope=facts.scope, boot_id=facts.boot_id)
    with local_publication(proof) as publication:
        state.record_original_checkpoint(publication, scope=facts.scope, boot_id=facts.boot_id)
        with pytest.raises(ProviderTransportError), publication.commit_guard():
            pytest.fail("consumed publication allowed a second commit")
    with local_publication(proof) as duplicate:
        state.record_original_checkpoint(duplicate, scope=facts.scope, boot_id=facts.boot_id)
    with (
        local_publication(OriginalCheckpointReply(facts, "d" * 64)) as different,
        pytest.raises(RequestError),
    ):
        state.record_original_checkpoint(different, scope=facts.scope, boot_id=facts.boot_id)
    assert owner.query("SELECT * FROM " + TABLE) == (original_checkpoint_values(facts, "c" * 64),)
    assert state.get(operation.operation_id) == before
    assert state.execution_context(operation.operation_id) is None


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE " + TABLE + " SET record_digest=record_digest",
        "DELETE FROM " + TABLE,
        "INSERT OR REPLACE INTO " + TABLE + " SELECT * FROM " + TABLE,
    ],
)
def test_checkpoint_is_permanent_and_replace_refuses_even_without_recursive_triggers(provider, sql):
    owner, state, operation = claim_original(provider)
    insert_checkpoint(state, checkpoint_facts(state, operation))
    owner.connection.execute("PRAGMA recursive_triggers=OFF")
    before = owner.query("SELECT * FROM " + TABLE)
    with pytest.raises(sqlite3.IntegrityError):
        owner.connection.execute(sql)
    assert owner.query("SELECT * FROM " + TABLE) == before


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row.__setitem__(3, "not-original"),
        lambda row: row.__setitem__(4, 999),
        lambda row: row.__setitem__(5, "11111111-1111-4111-8111-111111111111"),
        lambda row: row.__setitem__(1, "2" * 32),
        lambda row: row.__setitem__(11, row[11] + " " * 16384),
    ],
)
def test_wrong_claim_spec_original_or_byte_bound_rolls_back(provider, change):
    owner, state, operation = claim_original(provider)
    values = list(original_checkpoint_values(checkpoint_facts(state, operation), "d" * 64))
    change(values)
    with pytest.raises(ReadIndexConstraintError):
        state.index.submit(
            (
                Statement(
                    "INSERT INTO " + TABLE + " VALUES(" + ",".join("?" for _ in values) + ")",
                    tuple(values),
                ),
            )
        ).result()
    assert owner.query("SELECT COUNT(*) FROM " + TABLE) == ((0,),)


def test_existing_full_original_compatibility_cannot_be_replaced_by_conflicting_checkpoint(
    provider,
):
    owner, state, first = claim_original(provider)
    full, custody = publication(state, first, "1" * 32, physical=("0x11", "9"))
    commit_identity(state, first, full, custody)
    _, _, next_op = claim_original(provider, key="next-original", owner_id="2" * 32)
    with pytest.raises(ReadIndexConstraintError):
        insert_checkpoint(
            state, checkpoint_facts(state, next_op, "2" * 32, physical=("0x11", "99"))
        )
    assert owner.query("SELECT COUNT(*) FROM " + TABLE) == ((0,),)
    compatible = checkpoint_facts(state, next_op, "2" * 32)
    insert_checkpoint(state, compatible)
    context = state.claim_with_context(
        next_op.operation_id, "2" * 32, state.request(next_op.operation_id).digest, scope=SCOPE
    )
    assert context is not None
    assert next(item for item in context.owners if item.original).identity[3] == compatible.digest
    validate_storage_provider_state(owner.index)


def test_structural_backup_graph_detects_canonical_checkpoint_tampering(provider):
    owner, state, operation = claim_original(provider)
    insert_checkpoint(state, checkpoint_facts(state, operation))
    owner.connection.execute("DROP TRIGGER " + TABLE + "_retain_UPDATE")
    owner.connection.execute("UPDATE " + TABLE + " SET record_digest=?", ("f" * 64,))
    with pytest.raises(OperationError):
        validate_storage_provider_state(owner.index)


def test_full_validation_cannot_alias_original_checkpoint_fsid_across_targets(provider):
    owner, state, operation = claim_original(provider)
    facts = checkpoint_facts(state, operation)
    insert_checkpoint(state, facts)
    context = state.claim_with_context(
        operation.operation_id, "1" * 32, state.request(operation.operation_id).digest, scope=SCOPE
    )
    assert context is not None
    full, custody = publication(state, operation, "1" * 32, physical=("0x11", "9"), context=context)
    commit_identity(state, operation, full, custody)
    target = provider[3]
    other = state.admit(target.target_id, submission(target), ADMIN, "other-fsid")
    assert (
        state.claim(other.operation_id, "2" * 32, state.request(other.operation_id).digest)
        is not None
    )
    conflicting, _ = publication(state, other, "2" * 32, physical=("0x11", "99"))
    with pytest.raises(RequestError) as refused:
        state.record_identity_checkpoint(conflicting)
    assert refused.value.problems[0].code == "HFAPI007"
    assert owner.query("SELECT COUNT(*) FROM storage_provider_identity_evidence") == ((1,),)


def test_checkpoint_reservation_is_charged_before_new_admission(provider):
    owner, state, operation = claim_original(provider)
    used = owner.query("SELECT " + PROVIDER_USAGE_SQL)[0][0]
    request = state.request(operation.operation_id)
    addition = (
        PROVIDER_ROW_OVERHEAD
        + len(serialize(request.model_dump(mode="json")).encode())
        + PROVIDER_EVIDENCE_RESERVATION
    )
    before = owner.query("SELECT COUNT(*) FROM storage_provider_operations")
    state.limits = ProviderLimits(
        max_bytes=used + addition - MAX_ORIGINAL_CHECKPOINT_BYTES - PROVIDER_PRIVATE_ROW_BYTES
    )
    with pytest.raises(OperationError) as rejected:
        state.admit(
            "default", submission(state.targets.get("default")), ADMIN, "needs-checkpoint-reserve"
        )
    assert rejected.value.problems[0].code == "HFAPI005"
    assert owner.query("SELECT COUNT(*) FROM storage_provider_operations") == before
    state.limits = ProviderLimits(max_bytes=used + addition)
    admitted = state.admit(
        "default", submission(state.targets.get("default")), ADMIN, "exact-checkpoint-reserve"
    )
    assert admitted.operation_id != operation.operation_id


def test_checkpoint_graph_rejects_rewritten_claim_clock_without_relabeling_history(provider):
    owner, state, operation = claim_original(provider)
    insert_checkpoint(state, checkpoint_facts(state, operation))
    owner.connection.execute("DROP TRIGGER storage_provider_claims_retain_UPDATE")
    owner.connection.execute(
        "UPDATE storage_provider_claims SET claimed_at='2026-12-01T00:00:00.000000Z'"
    )
    with pytest.raises(OperationError):
        validate_storage_provider_state(owner.index)
