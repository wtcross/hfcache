"""Real SQLite claim preparation for the dedicated inspection message."""

# The shared pytest fixture retains its imported name.
# ruff: noqa: F811

from datetime import datetime

import pytest

from hfcache.authority_runtime import AuthorityRuntime
from hfcache.authority_selection import decode_marker, identity_digest
from hfcache.errors import RequestError, SafetyError
from hfcache.library_state import LibraryState
from hfcache.storage_models import BindStorageTarget
from hfcache.storage_provider_intake import decode_checkpoint_intake, decode_execution_intake
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from hfcache.storage_provider_state import StorageProviderState
from hfcache.storage_provider_transport import ProviderBrokerSession
from hfcache.storage_state import TargetState
from tests.fixtures.storage_examples import bootstrap, policy
from tests.unit.test_authority_owner_loans import owners
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_provider_inventory import commit_identity, publication
from tests.unit.test_storage_provider_inventory_codec import AT
from tests.unit.test_storage_provider_original_checkpoint_sql import (
    checkpoint_facts,
    insert_checkpoint,
)
from tests.unit.test_storage_provider_state import (  # noqa: F401 - loaded pytest fixture
    provider,
    submission,
)
from tests.unit.test_storage_provider_transport import reply

OWNER = "1" * 32


def admitted_original(provider):
    _, _, targets, _, state = provider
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
    return state.admit("default", submission(target), ADMIN, "original-checkpoint-offer")


def current_scope(state):
    ((controller_id,),) = state._query("SELECT controller_id FROM controller WHERE singleton=1")
    return ProviderInventoryScope(controller_id, "b" * 64, "c" * 64)


def test_original_checkpoint_packet_requires_exact_committed_original_claim(provider):
    _, _, _, _, state = provider
    operation = admitted_original(provider)
    operation_id = operation.operation_id
    frozen = state.request(operation_id)
    scope = current_scope(state)
    stale = ProviderInventoryScope("22222222-2222-4222-8222-222222222222", "b" * 64, "c" * 64)
    assert stale.controller_id != scope.controller_id
    assert state.claim_original_checkpoint(operation_id, OWNER, frozen.digest, scope=stale) is None
    assert state.get(operation_id).state == "queued"
    frame = state.claim_original_checkpoint(operation_id, OWNER, frozen.digest, scope=scope)
    assert frame is not None
    read = decode_checkpoint_intake(frame)
    assert read.message.operation_id == operation_id
    assert read.message.owner_id == OWNER
    assert read.message.request_digest == frozen.digest
    assert read.message.request is not None
    assert read.message.request.spec_version == frozen.spec.snapshot.spec_version
    assert state.get(operation_id).state == "running"
    assert state.execution_context(operation_id) is None
    assert state.claim_original_checkpoint(operation_id, OWNER, frozen.digest, scope=scope) == frame
    assert (
        state.claim_original_checkpoint(operation_id, "2" * 32, frozen.digest, scope=scope) is None
    )
    facts = checkpoint_facts(state, operation, scope=scope, controller_id=scope.controller_id)
    insert_checkpoint(state, facts)
    assert state.claim_original_checkpoint(operation_id, OWNER, frozen.digest, scope=scope) is None
    assert state.get(operation_id).state == "running"


def test_checkpoint_does_not_claim_a_managed_target(provider):
    _, _, _, target, state = provider
    operation = state.admit(target.target_id, submission(target), ADMIN, "managed-operation")
    request = state.request(operation.operation_id)
    with pytest.raises(RequestError):
        state.claim_original_checkpoint(
            operation.operation_id, OWNER, request.digest, scope=current_scope(state)
        )
    assert state.get(operation.operation_id).state == "queued"


def test_serial_dispatch_waits_for_original_and_keeps_active_claim_exclusive(provider):
    owner, _, targets, target, state = provider
    state._clock = lambda: datetime.fromisoformat(AT.replace("Z", "+00:00"))
    remote = state.admit(target.target_id, submission(target), ADMIN, "first-managed-operation")
    assert state.next_queued_request() is None
    assert state.get(remote.operation_id).state == "queued"

    original = admitted_original(provider)
    expected = state.request(original.operation_id)
    assert state.next_queued_request() == expected
    assert owner.query("SELECT COUNT(*) FROM storage_provider_claims") == ((0,),)
    assert state.claim(original.operation_id, OWNER, expected.digest) == expected
    assert state.next_queued_request() is None

    proof, custody = publication(state, original, OWNER, physical=("0x11", "9"))
    commit_identity(state, original, proof, custody)
    pending = state.next_queued_request()
    assert pending == state.request(remote.operation_id)
    assert pending is not None
    remote_owner = "2" * 32
    assert state.claim(remote.operation_id, remote_owner, pending.digest) == pending
    later = state.admit(
        "default", submission(targets.get("default")), ADMIN, "later-original-validation"
    )
    assert (
        state.mark_uncertain(remote.operation_id, remote_owner, pending.digest).state == "uncertain"
    )
    assert state.next_queued_request() is None
    assert state.get(later.operation_id).state == "queued"
    assert owner.query("SELECT COUNT(*) FROM storage_provider_claims") == ((2,),)


def test_selected_runtime_prepares_only_the_shared_sql_owners_exact_frame(  # noqa: PLR0915 - one selected owner lifecycle
    tmp_path, monkeypatch
):
    folder = tmp_path / "owned"
    with (
        owners(folder) as (index, startup, barrier),
        owners(tmp_path / "other") as (
            other_index,
            _,
            _,
        ),
    ):
        config = bootstrap(folder / "archive")
        other_config = bootstrap(tmp_path / "other" / "archive")
        LibraryState(index, config).initialize(ADMIN)
        LibraryState(other_index, other_config).initialize(ADMIN)
        targets = TargetState(index, config, policy())
        state = StorageProviderState(targets)
        other = StorageProviderState(TargetState(other_index, other_config, policy()))
        operation = admitted_original((None, config, targets, None, state))
        frozen = state.request(operation.operation_id)
        runtime = AuthorityRuntime.__new__(AuthorityRuntime)
        runtime.index, runtime.startup_lock = index, startup
        runtime.barrier, runtime.marker = barrier, decode_marker(barrier)
        runtime._opened, runtime._closed = True, False
        with pytest.raises(SafetyError, match="HFAPI023"):
            runtime.next_storage_provider_request(other)
        assert runtime.next_storage_provider_request(state) == frozen
        with pytest.raises(SafetyError, match="HFAPI023"):
            runtime.prepare_original_storage_checkpoint(
                other, operation.operation_id, OWNER, frozen.digest
            )
        assert state.get(operation.operation_id).state == "queued"
        frame = runtime.prepare_original_storage_checkpoint(
            state, operation.operation_id, OWNER, frozen.digest
        )
        assert frame is not None
        assert decode_checkpoint_intake(frame).message.request_digest == frozen.digest
        assert state.get(operation.operation_id).state == "running"
        assert (
            runtime.prepare_original_storage_checkpoint(
                state, operation.operation_id, OWNER, frozen.digest
            )
            == frame
        )
        identity = runtime.marker.selection
        assert identity is not None
        scope = ProviderInventoryScope(
            identity.controller_id, identity_digest(identity), barrier.digest
        )
        facts = checkpoint_facts(state, operation, scope=scope, controller_id=scope.controller_id)
        insert_checkpoint(state, facts)
        complete = runtime.prepare_storage_provider_execution(
            state, operation.operation_id, OWNER, frozen.digest
        )
        assert complete is not None
        received = decode_execution_intake(complete)
        assert received.message == decode_checkpoint_intake(frame).message
        assert received.context == state.execution_context(operation.operation_id)
        (original,) = (item for item in received.context.owners if item.original)
        assert original.identity == (
            facts.endpoint,
            facts.filesystem_id,
            facts.root_inode,
            facts.digest,
        )
        session = object.__new__(ProviderBrokerSession)

        def observe_send(current, message, submitted):
            assert current is session
            assert submitted == complete
            assert message == received.message
            assert startup._loan is None
            assert index._owner_loan is None
            assert index.metrics()["active_readers"] == 0
            with index.snapshot() as snapshot:
                assert snapshot.query("SELECT COUNT(*) FROM storage_provider_operations") == ((1,),)
            return reply(message)

        # The socket exchange has a separate live process test. This probe checks
        # exactly what reaches the transport and the selected SQL loan lifetime.
        monkeypatch.setattr(ProviderBrokerSession, "_exchange_frame", observe_send)
        assert runtime.offer_storage_provider_execution(
            state, session, operation.operation_id, OWNER, frozen.digest
        ) == reply(received.message)

        observations = []

        def observe_without_loans(current, submitted):
            assert current is session
            assert submitted == complete
            assert startup._loan is None
            assert index._owner_loan is None
            assert index.metrics()["active_readers"] == 0
            observations.append(submitted)

        monkeypatch.setattr(ProviderBrokerSession, "observe_stopped_outcome", observe_without_loans)
        assert (
            runtime.acknowledge_storage_provider_outcome(
                state, session, operation.operation_id, OWNER, frozen.digest
            )
            is None
        )
        assert observations == [complete]
        assert state.get(operation.operation_id).state == "running"
