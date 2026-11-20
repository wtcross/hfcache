"""INV-026: new and previously frozen initialize requests on real SQLite."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from hfcache.errors import OperationError, RequestError
from hfcache.storage_models import RegisterStorageTarget, StorageProviderPolicy
from hfcache.storage_provider_contract import StorageProviderSubmission
from hfcache.storage_provider_state import StorageProviderState, validate_storage_provider_state
from hfcache.storage_state import TargetState
from tests.fixtures.storage_examples import policy
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_provider_inventory import SCOPE, commit_identity, publication
from tests.unit.test_storage_provider_original_checkpoint_sql import claim_original
from tests.unit.test_storage_provider_physical_schema import _apply_schema
from tests.unit.test_storage_provider_state import provider, submission  # noqa: F401

_ARCHIVE = "907cdaef-94ff-41b3-92b6-b4dcabfb060c"


def _target(owner, config, *, whole_export=False):
    current = policy().model_dump(mode="json")
    current["version"] = 2
    binding = current["bindings"][2]
    binding["allow_initialization"] = True
    if not whole_export:
        binding["archive_subdirectory"] = "owned/third"
    targets = TargetState(owner.index, config, StorageProviderPolicy.model_validate(current))
    target = targets.create(
        RegisterStorageTarget(name="Third", expected_archive_id=_ARCHIVE, binding_id="third"), ADMIN
    )
    spec = targets.spec_identity(target.target_id)
    body = StorageProviderSubmission.model_validate(
        {
            "action": "initialize",
            "expected_version": spec.version,
            "expected_spec_version": spec.spec_version,
            "initialize_confirmation": spec.model_dump(exclude={"version"})
            | {"confirm_empty_owned_root": True},
        }
    )
    return targets, target, body


@pytest.mark.parametrize("reason", ["whole-export", "known-owner", "retired-policy"])
def test_prior_initialize_stays_unclaimed_and_other_target_runs(provider, reason):  # noqa: F811
    owner, config, _, unrelated, _ = provider
    _apply_schema(owner.connection, through=17)
    _, original_state, original = claim_original(provider)
    commit_identity(original_state, original, *publication(original_state, original, "1" * 32))
    targets, target, body = _target(owner, config, whole_export=reason == "whole-export")
    prior = StorageProviderState(targets, clock=original_state._clock)
    if reason == "known-owner":
        first = prior.admit(target.target_id, submission(target), ADMIN, "observed-managed")
        assert prior.claim(first.operation_id, "2" * 32, prior.request(first.operation_id).digest)
        commit_identity(
            prior,
            first,
            *publication(prior, first, "2" * 32, physical=("0x44", "512")),
        )
    # Give retained submissions distinct order in the real SQL FIFO.
    prior = StorageProviderState(targets)
    pending = prior.admit(target.target_id, body, ADMIN, "predecessor-init")
    frozen = prior.request(pending.operation_id)
    following = prior.admit(target.target_id, submission(target), ADMIN, "following-validate")
    other = prior.admit(unrelated.target_id, submission(unrelated), ADMIN, "other-target")
    _apply_schema(owner.connection, through=18)
    current = StorageProviderState(targets)
    pair = (frozen.provider_policy_version, frozen.provider_policy_digest)
    policies = ((policy().version, policy().digest),) if reason == "retired-policy" else (pair,)
    assert current.admit(target.target_id, body, ADMIN, "predecessor-init") == pending
    assert current.next_queued_request(initialization_policies=policies) == current.request(
        other.operation_id
    )
    assert (
        current.claim_with_context(
            pending.operation_id,
            "3" * 32,
            frozen.digest,
            scope=SCOPE,
            initialization_policies=lambda: policies,
        )
        is None
    )
    if reason == "retired-policy":
        with pytest.raises(OperationError) as unavailable:
            current.admit(
                target.target_id, body, ADMIN, "new-policy", require_new_admission=lambda: policies
            )
        assert unavailable.value.status_code == 503
        assert current.next_queued_request(initialization_policies=(*policies, pair)) == frozen
    else:
        assert current.claim(pending.operation_id, "3" * 32, frozen.digest) is None
        with pytest.raises(RequestError) as error:
            current.admit(target.target_id, body, ADMIN, "new-key")
        assert error.value.status_code == (422 if reason == "whole-export" else 409)
    assert current.claim(other.operation_id, "4" * 32, current.request(other.operation_id).digest)
    assert current._unclaimed_request(pending.operation_id, frozen.digest)
    assert current.get(following.operation_id).state == "queued"
    assert current.request(pending.operation_id) == frozen
    validate_storage_provider_state(owner.index)


def test_two_fresh_initializations_race_in_one_admission_transaction(provider, monkeypatch):  # noqa: F811
    owner, config, _, _, _ = provider
    _apply_schema(owner.connection, through=18)
    targets, target, body = _target(owner, config)
    state = StorageProviderState(targets)
    barrier = Barrier(2)
    write = state._write

    def ready_to_commit(units, **kwargs):
        barrier.wait(timeout=5)
        return write(units, **kwargs)

    def submit(key):
        try:
            return state.admit(target.target_id, body, ADMIN, key)
        except RequestError as error:
            return error.status_code

    monkeypatch.setattr(state, "_write", ready_to_commit)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(submit, ("first", "second")))
    assert results.count(409) == 1
    assert owner.query("SELECT state FROM storage_provider_operations") == (("queued",),)
    assert owner.query("SELECT COUNT(*) FROM storage_provider_requests") == ((1,),)
    assert not owner.query("SELECT 1 FROM storage_provider_claims")
