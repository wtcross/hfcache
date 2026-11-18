"""Closed provider intent and honest queue observations (INV-026, ADR172)."""

import hashlib
import json
from pathlib import PurePosixPath

import pytest
from pydantic import ValidationError

from hfcache.job_contract import ProductPolicy
from hfcache.models import dump
from hfcache.storage_models import BoundStorageSpec, StorageProviderPolicy, storage_spec_digest
from hfcache.storage_provider_contract import (
    StorageInitializationConfirmation,
    StorageProviderObservation,
    StorageProviderOperationView,
    StorageProviderRequest,
    StorageProviderSubmission,
    require_storage_provider_binding,
    storage_provider_archive_binding,
    storage_provider_mountpoint,
    storage_provider_request_digest,
    storage_provider_submission_digest,
)

ARCHIVE_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
OTHER_ARCHIVE_ID = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d"
OPERATION_ID = "1" * 32
NOW = "2026-11-16T00:00:00.000000Z"
LATER = "2026-11-16T00:00:01.000000Z"
FINISHED = "2026-11-16T00:00:02.000000Z"


def _policy(*, allow_initialization=False):
    return StorageProviderPolicy.model_validate(
        {
            "schema_version": 1,
            "version": 2,
            "managed_mount_base": "/run/hfcache-provider/mounts",
            "original_binding_id": "original-source",
            "bindings": [
                {
                    "binding_id": binding_id,
                    "name": binding_id,
                    "nfs": {
                        "server": "nas.example.test",
                        "export": export,
                        "mount_options": ["hard", "nodev", "noexec", "nosuid", "rw"],
                    },
                    "capacity_domain": "same-nas",
                    "capacity_policy_version": 3,
                    "allow_initialization": allow_initialization
                    and binding_id != "original-source",
                }
                for binding_id, export in (
                    ("original-source", "/original"),
                    ("approved-share", "/approved"),
                )
            ],
        }
    )


def _spec(policy=None, *, original=False):
    policy = policy or _policy()
    binding = policy.binding("original-source" if original else "approved-share")
    return BoundStorageSpec.model_validate(
        {
            "kind": "host-nfs-v1",
            "binding_id": binding.binding_id,
            "original_root": "/srv/original-archive" if original else None,
            "snapshot": {
                "target_id": "default" if original else "secondary",
                "spec_version": 4,
                "archive_id": ARCHIVE_ID,
                "provider": "host-nfs-v1",
                "provider_version": 1,
                "provider_policy_version": policy.version,
                "provider_policy_digest": policy.digest,
                "binding": binding.nfs.to_payload(),
                "capacity_domain": binding.capacity_domain,
                "capacity_policy_version": binding.capacity_policy_version,
            },
        }
    )


def _confirmation(spec=None):
    spec = spec or _spec()
    return {
        "target_id": spec.target_id,
        "spec_version": spec.spec_version,
        "spec_digest": storage_spec_digest(spec),
        "archive_id": spec.archive_id,
        "confirm_empty_owned_root": True,
    }


def _request_payload(*, action="validate", original=False, policy=None):
    policy = policy or _policy(allow_initialization=action == "initialize")
    spec = _spec(policy, original=original)
    return {
        "schema_version": 1,
        "operation_id": OPERATION_ID,
        "target_id": spec.target_id,
        "spec_version": spec.spec_version,
        "spec_digest": storage_spec_digest(spec),
        "provider_policy_version": policy.version,
        "provider_policy_digest": policy.digest,
        "product_policy_version": 5,
        "product_policy": ProductPolicy().model_dump(mode="json"),
        "publication_mode": "hardlink",
        "action": action,
        "spec": spec.to_payload(),
        "policy": policy.to_payload(),
        "initialize_confirmation": _confirmation(spec) if action == "initialize" else None,
    }


def _view_payload():
    request = StorageProviderRequest.model_validate(_request_payload())
    return {
        "schema_version": 1,
        "operation_id": request.operation_id,
        "target_id": request.target_id,
        "archive_id": request.spec.archive_id,
        "spec_version": request.spec_version,
        "spec_digest": request.spec_digest,
        "provider_policy_version": request.provider_policy_version,
        "provider_policy_digest": request.provider_policy_digest,
        "product_policy_version": request.product_policy_version,
        "publication_mode": request.publication_mode,
        "action": request.action,
        "state": "queued",
        "created_at": NOW,
        "updated_at": NOW,
    }


@pytest.mark.parametrize("action", ["validate", "realize", "initialize", "unmount"])
def test_private_requests_freeze_exact_scope_and_round_trip(action):
    request = StorageProviderRequest.model_validate(_request_payload(action=action))
    assert request == StorageProviderRequest.model_validate_json(dump(request))
    assert request.digest == storage_provider_request_digest(request)
    assert request.spec_digest == storage_spec_digest(request.spec)
    assert request.provider_policy_digest == request.policy.digest
    with pytest.raises(ValidationError, match="frozen"):
        request.target_id = "replacement"  # pyrefly: ignore[read-only] - exercise runtime refusal


def test_explicit_confirmation_cannot_override_missing_protected_initialization_permission():
    policy = _policy(allow_initialization=False)
    payload = _request_payload(action="initialize", policy=policy)
    with pytest.raises(ValidationError, match="does not permit initialization"):
        StorageProviderRequest.model_validate(payload)


def test_protected_subdirectory_is_mounted_as_archive_root_without_retargeting_old_scope():
    original = _policy()
    old_spec = _spec(original)
    value = original.model_dump(mode="json")
    value["version"] += 1
    value["bindings"][1]["archive_subdirectory"] = ".owned-stage3-fixture"
    selected = StorageProviderPolicy.model_validate(value)
    spec = _spec(selected)
    assert storage_provider_mountpoint(spec, selected) == storage_provider_mountpoint(
        old_spec, original
    )
    assert (
        storage_provider_archive_binding(spec, selected).export == "/approved/.owned-stage3-fixture"
    )
    assert storage_provider_archive_binding(old_spec, original).export == "/approved"
    assert spec.snapshot.binding.export == "/approved"
    assert selected.digest != original.digest
    with pytest.raises(ValueError, match="exact protected policy"):
        storage_provider_archive_binding(old_spec, selected)


def test_product_policy_version_and_explicit_publication_mode_are_frozen():
    payload = _request_payload()
    hardlink = StorageProviderRequest.model_validate(payload)
    copy = StorageProviderRequest.model_validate(
        payload
        | {
            "publication_mode": "copy",
            "product_policy": payload["product_policy"] | {"publication_mode": "copy"},
        }
    )
    revised = StorageProviderRequest.model_validate(payload | {"product_policy_version": 6})
    assert hardlink.publication_mode == "hardlink"
    assert copy.publication_mode == "copy"
    assert len({hardlink.digest, copy.digest, revised.digest}) == 3
    for field in ["product_policy_version", "product_policy", "publication_mode"]:
        incomplete = payload.copy()
        del incomplete[field]
        with pytest.raises(ValidationError, match="Field required"):
            StorageProviderRequest.model_validate(incomplete)
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(payload | {"publication_mode": "automatic"})
    with pytest.raises(ValidationError):
        StorageProviderOperationView.model_validate(_view_payload() | {"publication_mode": "auto"})


@pytest.mark.parametrize("value", [True, "5", 0, -1, 9_007_199_254_740_992])
def test_product_policy_version_is_strict_and_bounded(value):
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(
            _request_payload() | {"product_policy_version": value}
        )
    with pytest.raises(ValidationError):
        StorageProviderOperationView.model_validate(
            _view_payload() | {"product_policy_version": value}
        )


@pytest.mark.parametrize(
    "field",
    ["name", "is_default", "mountpoint", "archive_root", "command", "options", "credentials"],
)
def test_http_and_private_requests_reject_authority_fields(field):
    with pytest.raises(ValidationError, match="Extra inputs"):
        StorageProviderSubmission.model_validate(
            {"expected_version": 1, "expected_spec_version": 4, "action": "validate", field: "x"}
        )
    with pytest.raises(ValidationError, match="Extra inputs"):
        StorageProviderRequest.model_validate(_request_payload() | {field: "x"})


@pytest.mark.parametrize("field", ["publication_mode", "product_policy_version", "product_policy"])
def test_http_cannot_choose_product_policy_values(field):
    with pytest.raises(ValidationError, match="Extra inputs"):
        StorageProviderSubmission.model_validate(
            {"expected_version": 1, "expected_spec_version": 4, "action": "validate", field: "x"}
        )


@pytest.mark.parametrize("action", ["mount", "shell", "adopt", "copy", "initialize-if-missing"])
def test_action_allowlist_has_no_implicit_initialization_or_shell(action):
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(_request_payload() | {"action": action})


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("target_id", "different"),
        ("spec_version", 5),
        ("spec_digest", "0" * 64),
        ("provider_policy_version", 3),
        ("provider_policy_digest", "0" * 64),
    ],
)
def test_retargeting_private_scope_is_refused(field, replacement):
    with pytest.raises(ValidationError, match="immutable spec/policy"):
        StorageProviderRequest.model_validate(_request_payload() | {field: replacement})


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("provider_policy_version", 3),
        ("provider_policy_digest", "0" * 64),
        ("capacity_domain", "fabricated-capacity"),
        ("capacity_policy_version", 4),
    ],
)
def test_valid_spec_digest_does_not_hide_policy_or_capacity_mismatch(field, replacement):
    payload = _request_payload()
    payload["spec"]["snapshot"][field] = replacement
    payload["spec_digest"] = storage_spec_digest(BoundStorageSpec.model_validate(payload["spec"]))
    with pytest.raises(ValidationError, match=r"protected policy|capacity policy"):
        StorageProviderRequest.model_validate(payload)


def test_approved_source_must_match_exactly_and_binding_ids_are_not_inferred():
    payload = _request_payload()
    payload["spec"]["snapshot"]["binding"]["export"] = "/unapproved"
    payload["spec_digest"] = storage_spec_digest(BoundStorageSpec.model_validate(payload["spec"]))
    with pytest.raises(ValidationError, match="approved binding"):
        StorageProviderRequest.model_validate(payload)
    payload = _request_payload()
    payload["spec"]["binding_id"] = "nonexistent"
    with pytest.raises(ValidationError, match="not approved"):
        StorageProviderRequest.model_validate(payload)


@pytest.mark.parametrize("where", ["spec", "snapshot", "binding", "policy"])
def test_nested_authority_cannot_be_added(where):
    payload = _request_payload()
    containers = {
        "spec": payload["spec"],
        "snapshot": payload["spec"]["snapshot"],
        "binding": payload["spec"]["snapshot"]["binding"],
        "policy": payload["policy"],
    }
    containers[where]["password"] = "DO-NOT-ECHO-SECRET"
    with pytest.raises(ValidationError, match="Extra inputs") as raised:
        StorageProviderRequest.model_validate(payload)
    assert "DO-NOT-ECHO-SECRET" not in str(raised.value)


@pytest.mark.parametrize("value", [False, 1, "true", None])
def test_initialization_requires_actual_true_not_coercion(value):
    with pytest.raises(ValidationError, match="explicit true"):
        StorageInitializationConfirmation.model_validate(
            _confirmation() | {"confirm_empty_owned_root": value}
        )


@pytest.mark.parametrize("action", ["validate", "realize", "unmount"])
def test_other_actions_refuse_initialization_confirmation(action):
    with pytest.raises(ValidationError, match="only initialize"):
        StorageProviderRequest.model_validate(
            _request_payload(action=action) | {"initialize_confirmation": _confirmation()}
        )
    with pytest.raises(ValidationError, match="only initialize"):
        StorageProviderSubmission.model_validate(
            {
                "expected_version": 1,
                "expected_spec_version": 4,
                "action": action,
                "initialize_confirmation": _confirmation(),
            }
        )


def test_initialization_is_a_separate_full_confirmation_model():
    payload = _request_payload(action="initialize")
    with pytest.raises(ValidationError, match="only initialize"):
        StorageProviderRequest.model_validate(payload | {"initialize_confirmation": None})
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(payload | {"initialize_confirmation": True})
    with pytest.raises(ValidationError):
        StorageInitializationConfirmation.model_validate({"confirm_empty_owned_root": True})
    with pytest.raises(ValidationError, match="original target"):
        StorageProviderRequest.model_validate(_request_payload(action="initialize", original=True))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("target_id", "third"),
        ("spec_version", 5),
        ("spec_digest", "0" * 64),
        ("archive_id", OTHER_ARCHIVE_ID),
    ],
)
def test_confirmation_is_bound_to_target_spec_and_uuid(field, value):
    payload = _request_payload(action="initialize")
    confirmation = payload["initialize_confirmation"]
    assert isinstance(confirmation, dict)
    confirmation[field] = value
    with pytest.raises(ValidationError, match="exact target/spec/archive"):
        StorageProviderRequest.model_validate(payload)


def test_mountpoint_is_pure_policy_base_and_target_id_with_original_exception():
    policy = _policy()
    assert storage_provider_mountpoint(_spec(policy), policy) == PurePosixPath(
        "/run/hfcache-provider/mounts/secondary"
    )
    assert storage_provider_mountpoint(_spec(policy, original=True), policy) == PurePosixPath(
        "/srv/original-archive"
    )
    bad = _spec(policy).to_payload() | {"binding_id": "original-source"}
    with pytest.raises(ValueError, match=r"approved binding|original binding"):
        require_storage_provider_binding(BoundStorageSpec.model_validate(bad), policy)
    changed = policy.to_payload() | {"version": 3}
    with pytest.raises(ValueError, match="protected policy"):
        storage_provider_mountpoint(_spec(policy), StorageProviderPolicy.model_validate(changed))


def test_original_binding_selection_cannot_be_fabricated():
    policy = _policy()
    payload = policy.to_payload() | {"original_binding_id": None}
    other_policy = StorageProviderPolicy.model_validate(payload)
    spec = _spec(other_policy, original=True)
    with pytest.raises(ValueError, match="original binding"):
        storage_provider_mountpoint(spec, other_policy)


def test_canonical_request_and_submission_idempotency_have_distinct_scope():
    payload = _request_payload()
    request = StorageProviderRequest.model_validate(payload)
    reordered = dict(reversed(list(payload.items())))
    assert (
        request.digest == StorageProviderRequest.model_validate_json(json.dumps(reordered)).digest
    )
    assert (
        request.digest
        != StorageProviderRequest.model_validate(payload | {"operation_id": "2" * 32}).digest
    )
    submission = StorageProviderSubmission(
        expected_version=1, expected_spec_version=4, action="realize"
    )
    expected = storage_provider_submission_digest("secondary", submission)
    assert expected == storage_provider_submission_digest(
        "secondary", StorageProviderSubmission.model_validate_json(dump(submission))
    )
    assert expected != storage_provider_submission_digest("third", submission)
    changed = StorageProviderSubmission(
        expected_version=2, expected_spec_version=4, action="realize"
    )
    assert expected != storage_provider_submission_digest("secondary", changed)


def test_http_confirmation_matches_expected_version_and_digest_target_scope():
    payload = {
        "expected_version": 1,
        "expected_spec_version": 4,
        "action": "initialize",
        "initialize_confirmation": _confirmation(),
    }
    submission = StorageProviderSubmission.model_validate(payload)
    with pytest.raises(ValueError, match="submitted target"):
        storage_provider_submission_digest("third", submission)
    with pytest.raises(ValidationError, match="expected spec version"):
        StorageProviderSubmission.model_validate(payload | {"expected_spec_version": 5})
    with pytest.raises(ValidationError, match="only initialize"):
        StorageProviderSubmission.model_validate(payload | {"initialize_confirmation": None})


@pytest.mark.parametrize("value", [True, "1", 0, -1, 9_007_199_254_740_992])
def test_optimistic_versions_are_strict_bounded_integers(value):
    with pytest.raises(ValidationError):
        StorageProviderSubmission(
            expected_version=value, expected_spec_version=4, action="validate"
        )


def test_public_observations_round_trip_without_private_host_authority():
    payload = _view_payload()
    view = StorageProviderOperationView.model_validate(payload)
    assert view == StorageProviderOperationView.model_validate_json(dump(view))
    for field in ["policy", "spec", "mountpoint", "credentials"]:
        with pytest.raises(ValidationError, match="Extra inputs"):
            StorageProviderOperationView.model_validate(payload | {field: "forbidden"})
    assert not {"policy", "spec", "mountpoint"} & set(view.to_payload())


@pytest.mark.parametrize("state", ["running", "uncertain"])
def test_running_or_uncertain_is_never_terminal_just_because_time_passed(state):
    payload = _view_payload() | {"state": state, "started_at": LATER, "updated_at": FINISHED}
    assert StorageProviderOperationView.model_validate(payload).completed_at is None
    with pytest.raises(ValidationError, match="start/completion"):
        StorageProviderOperationView.model_validate(payload | {"completed_at": FINISHED})
    with pytest.raises(ValidationError, match="start/completion"):
        StorageProviderOperationView.model_validate(payload | {"started_at": None})


@pytest.mark.parametrize("state", ["cancelled", "failed"])
def test_terminal_queue_failure_or_cancellation_can_precede_executor_start(state):
    payload = _view_payload() | {
        "state": state,
        "updated_at": FINISHED,
        "completed_at": FINISHED,
    }
    assert StorageProviderOperationView.model_validate(payload).started_at is None
    with pytest.raises(ValidationError, match="start/completion"):
        StorageProviderOperationView.model_validate(payload | {"completed_at": None})


def test_succeeded_requires_matching_observation_and_actual_evidence_identity():
    observation = {
        "observed_at": FINISHED,
        "status": "ready",
        "archive_id": ARCHIVE_ID,
        "evidence_digest": "a" * 64,
    }
    payload = _view_payload() | {
        "state": "succeeded",
        "started_at": LATER,
        "completed_at": FINISHED,
        "updated_at": FINISHED,
        "observation": observation,
    }
    assert StorageProviderOperationView.model_validate(payload).state == "succeeded"
    for field, value in [("archive_id", OTHER_ARCHIVE_ID), ("evidence_digest", None)]:
        changed = payload | {"observation": observation | {field: value}}
        with pytest.raises(ValidationError, match=r"scope|outcome evidence"):
            StorageProviderOperationView.model_validate(changed)
    with pytest.raises(ValidationError, match="outcome evidence"):
        StorageProviderOperationView.model_validate(payload | {"observation": None})
    with pytest.raises(ValidationError, match="outcome evidence"):
        StorageProviderOperationView.model_validate(payload | {"error_code": "HFAPI023"})
    unmount = payload | {"action": "unmount"}
    with pytest.raises(ValidationError, match="outcome evidence"):
        StorageProviderOperationView.model_validate(unmount)
    unmount["observation"] = observation | {"status": "unmounted", "archive_id": None}
    observed = StorageProviderOperationView.model_validate(unmount).observation
    assert observed is not None
    assert observed.status == "unmounted"


def test_ready_needs_uuid_but_unavailable_can_report_wrong_observed_uuid():
    with pytest.raises(ValidationError, match="observed archive UUID"):
        StorageProviderObservation.model_validate({"observed_at": NOW, "status": "ready"})
    with pytest.raises(ValidationError, match="evidence"):
        StorageProviderObservation.model_validate(
            {"observed_at": NOW, "status": "ready", "archive_id": ARCHIVE_ID}
        )
    observation = StorageProviderObservation.model_validate(
        {"observed_at": LATER, "status": "unavailable", "archive_id": OTHER_ARCHIVE_ID}
    )
    view = StorageProviderOperationView.model_validate(
        _view_payload()
        | {
            "state": "running",
            "started_at": LATER,
            "updated_at": FINISHED,
            "observation": observation,
        }
    )
    assert view.observation is not None
    assert view.observation.archive_id == OTHER_ARCHIVE_ID


@pytest.mark.parametrize("state", ["failed", "cancelled"])
@pytest.mark.parametrize("status", ["ready", "unmounted"])
def test_terminal_failure_cannot_report_a_successful_storage_observation(state, status):
    payload = _view_payload() | {
        "state": state,
        "updated_at": FINISHED,
        "completed_at": FINISHED,
        "observation": {
            "observed_at": FINISHED,
            "status": status,
            "archive_id": ARCHIVE_ID,
            "evidence_digest": "a" * 64,
        },
    }
    with pytest.raises(ValidationError, match="successful observation"):
        StorageProviderOperationView.model_validate(payload)


def test_public_observation_time_order_and_bounds_are_enforced():
    payload = _view_payload()
    with pytest.raises(ValidationError, match="start/completion"):
        StorageProviderOperationView.model_validate(payload | {"started_at": NOW})
    with pytest.raises(ValidationError, match="timestamps"):
        StorageProviderOperationView.model_validate(payload | {"created_at": LATER})
    with pytest.raises(ValidationError, match="observation"):
        StorageProviderOperationView.model_validate(
            payload | {"observation": {"observed_at": NOW, "status": "unavailable"}}
        )
    with pytest.raises(ValidationError):
        StorageProviderOperationView.model_validate(payload | {"state": "timed_out"})
    with pytest.raises(ValidationError):
        StorageProviderOperationView.model_validate(payload | {"message": "x" * 1025})


def test_inline_wire_golden_submission_and_provider_request_identity():
    """Keep format goldens in this owned module without editing shared fixtures."""
    submission = StorageProviderSubmission(
        expected_version=1, expected_spec_version=4, action="validate"
    )
    assert dump(submission).decode() == (
        '{\n  "action": "validate",\n  "expected_spec_version": 4,\n'
        '  "expected_version": 1,\n  "initialize_confirmation": null\n}\n'
    )
    request = StorageProviderRequest.model_validate(_request_payload())
    assert request.digest == "03141b6c0f7c94071afcf4a3bb616f34dd88385e730c81c9923221a02045cc8c"
    assert storage_provider_submission_digest("secondary", submission) == (
        "87991a53167d6bb77a9e34ebfb1bfbb91e1ee17472ca0ebab830be235dd30781"
    )
    initialize = StorageProviderRequest.model_validate(_request_payload(action="initialize"))
    assert initialize.digest == "a93708883bc77996414cab93c41a064ee03f381131ddd78086a304661ead6cb5"
    view = StorageProviderOperationView.model_validate(_view_payload())
    assert hashlib.sha256(dump(view)).hexdigest() == (
        "dfa82224cca8c61feba730cdf5f4558474eeacefc6692cedc38f5f30d14d092b"
    )


@pytest.mark.parametrize("group", [None, "sync", "verification", "repair"])
def test_provider_product_policy_snapshot_requires_complete_closed_body(group):
    payload = _request_payload()
    policy = payload["product_policy"]
    selected = policy if group is None else policy[group]
    omitted = next(iter(selected))
    del selected[omitted]
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(payload)
    payload = _request_payload()
    selected = payload["product_policy"] if group is None else payload["product_policy"][group]
    selected["credential"] = "NEVER-AUTHORITY"
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(payload)


def test_product_body_is_digest_bound_and_cannot_disagree_with_duplicate_mode():
    payload = _request_payload()
    original = StorageProviderRequest.model_validate(payload)
    policy = original.product_policy.model_copy(update={"minimum_free_space_gib": 123})
    changed = StorageProviderRequest.model_validate(payload | {"product_policy": policy})
    assert changed.product_policy_bytes == dump(policy)
    assert changed.digest != original.digest
    assert changed.spec_digest == original.spec_digest
    assert changed.provider_policy_digest == original.provider_policy_digest
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(payload | {"publication_mode": "copy"})
