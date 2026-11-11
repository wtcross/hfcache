"""Executable lifecycle/intent fixtures for INV-025; no new execution authority."""

import hashlib
from itertools import product

import pytest
from pydantic import ValidationError

from hfcache.api.operations import OperationReceipt, ResultReference
from hfcache.config_models import ConfigApplicationOutcome
from hfcache.host_actions_models import ObserverStopOutcome, ScheduleChangeOutcome
from hfcache.job_contract import (
    ATTEMPT_TRANSITIONS,
    ITEM_TRANSITIONS,
    JOB_TRANSITIONS,
    AttemptState,
    ItemState,
    JobState,
    LegacyJobEvidence,
    ResolvedItem,
    SyncIntent,
    legacy_evidence,
    require_transition,
)
from hfcache.models import dump
from hfcache.reporting import Envelope, EnvelopeProblem
from tests.fixtures import examples


@pytest.mark.parametrize(
    ("states", "transitions"),
    [
        (JobState, JOB_TRANSITIONS),
        (ItemState, ITEM_TRANSITIONS),
        (AttemptState, ATTEMPT_TRANSITIONS),
    ],
)
def test_closed_lifecycles_and_terminal_absorption(states, transitions):
    assert set(transitions) == set(states)
    for current, target in product(states, repeat=2):
        if target in transitions[current]:
            require_transition(current, target)
        else:
            with pytest.raises(ValueError, match="invalid lifecycle"):
                require_transition(current, target)
    for terminal in ("succeeded", "failed"):
        assert not transitions[states(terminal)]


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (JobState.QUEUED, ItemState.RESOLVING),
        (AttemptState.RUNNING, JobState.SUCCEEDED),
        (ItemState.PUBLISHING, AttemptState.UNCERTAIN),
    ],
)
def test_equal_string_values_do_not_cross_entity_boundaries(current, target):
    with pytest.raises(ValueError, match="different entities"):
        require_transition(current, target)


def test_publication_and_cancellation_require_reconciliation():
    for phase in (ItemState.PREPARED, ItemState.PUBLISHING):
        for target in (ItemState.CANCELLED, ItemState.SUCCEEDED):
            with pytest.raises(ValueError, match="invalid lifecycle"):
                require_transition(phase, target)
    require_transition(JobState.RUNNING, JobState.CANCEL_REQUESTED)
    require_transition(JobState.CANCEL_REQUESTED, JobState.SUCCEEDED)
    require_transition(AttemptState.STOPPING, AttemptState.UNCERTAIN)


@pytest.mark.parametrize("namespace", ["legacy-receipt-v1", "", "jobs-v2", None, 1])
def test_legacy_and_future_namespaces_cannot_supply_runnable_commands(namespace):
    with pytest.raises(ValidationError):
        SyncIntent.model_validate(examples.sync_intent().to_payload() | {"namespace": namespace})


@pytest.mark.parametrize("field", ["token", "credential_name", "endpoint", "archive_root", "shell"])
@pytest.mark.parametrize("location", ["root", "policy", "repository"])
def test_secret_and_host_authority_fields_are_never_command_inputs(field, location):
    payload = examples.sync_intent().to_payload()
    destination = {
        "root": payload,
        "policy": payload["policy"],
        "repository": payload["entries"][0]["repository"],
    }[location]
    destination[field] = "forbidden-value"
    with pytest.raises(ValidationError):
        SyncIntent.model_validate(payload)


@pytest.mark.parametrize("mutation", ["empty", "duplicate", "disabled", "version", "schema"])
def test_intent_scope_is_nonempty_unique_enabled_and_strict(mutation):
    payload = examples.sync_intent().to_payload()
    if mutation == "empty":
        payload["entries"] = []
    elif mutation == "duplicate":
        payload["entries"].append(payload["entries"][0])
    elif mutation == "disabled":
        payload["entries"][0]["repository"]["enabled"] = False
    elif mutation == "version":
        payload["entries"][0]["version"] = True
    else:
        payload["schema_version"] = True
    with pytest.raises(ValidationError):
        SyncIntent.model_validate(payload)


def test_frozen_intent_and_once_resolved_sha_survive_later_edit():
    source = examples.sync_intent().to_payload()
    admitted = SyncIntent.model_validate(source)
    source["entries"][0]["repository"]["revision"] = "new-branch"
    source["policy"]["maximum_revisions"] = 5
    assert admitted.entries[0].repository.revision == "main"
    assert admitted.policy.maximum_revisions == 3
    item = ResolvedItem(
        job_id=examples.RUN, ordinal=0, configuration=admitted.entries[0], commit_sha=examples.SHA
    )
    assert ResolvedItem.model_validate_json(item.to_json()) == item
    with pytest.raises(ValidationError):
        setattr(item, "commit_sha", "b" * 40)  # noqa: B010 - test the runtime frozen boundary
    with pytest.raises(ValidationError):
        setattr(admitted.entries[0].repository, "tags", ())  # noqa: B010 - runtime refusal


@pytest.mark.parametrize("state", ["queued", "interrupted", "succeeded", "failed"])
def test_owned_legacy_fixture_inventory_is_history_not_execution(state):
    payload = examples.operation_receipt().to_payload()
    payload["state"] = state
    terminal = state in {"succeeded", "failed"}
    result = None
    if state != "queued":
        payload["completed_at"] = payload["updated_at"]
    if terminal:
        failed = state == "failed"
        result = Envelope(
            command="sync",
            run_id=examples.RUN,
            started_at="2026-10-17T12:00:00.000000Z",
            completed_at="2026-10-17T12:00:00.000000Z",
            exit_code=40 if failed else 0,
            outcome="failed" if failed else "success",
            errors=(EnvelopeProblem(code="HFVER007", message="integrity finding"),)
            if failed
            else (),
            data={"repositories": []},
        )
        body = dump(result)
        payload["domain_run_id"] = result.run_id
        payload["result"] = ResultReference(
            operation_id=payload["operation_id"],
            sha256=hashlib.sha256(body).hexdigest(),
            bytes=len(body),
        ).to_payload()
    receipt = OperationReceipt.model_validate(payload)
    evidence = legacy_evidence(receipt, result)
    assert evidence.outcome == (state if terminal else "unknown")
    assert evidence.operation_id == receipt.operation_id
    assert evidence.domain_run_id == receipt.domain_run_id
    assert legacy_evidence(receipt, None).outcome == "unknown"
    with pytest.raises(ValidationError):
        SyncIntent.model_validate(evidence.to_payload())
    with pytest.raises(ValidationError):
        LegacyJobEvidence.model_validate(evidence.to_payload() | {"command": "sync"})
    if result is not None:
        with pytest.raises(ValidationError):
            LegacyJobEvidence.model_validate(evidence.to_payload() | {"domain_run_id": None})
        with pytest.raises(ValueError, match="differs from exact"):
            legacy_evidence(receipt, result.model_copy(update={"run_id": "b" * 32}))


def test_owned_protected_effect_fixtures_remain_independent_and_unknown():
    configuration = ConfigApplicationOutcome.model_validate_json(
        examples.configuration_application_outcome().model_dump_json()
    )
    assert configuration.state == "confirmed"
    assert not configuration.pending
    # Generic receipt/SQL state cannot supply missing helper effect proof.
    observer = ObserverStopOutcome(
        schema_version=1,
        archive_id=examples.ARCHIVE_ID,
        operation_id=examples.RUN,
        request_digest=examples.FINGERPRINT,
        state="unknown",
        pending=True,
        expected=None,
        stop_state="unknown",
    )
    schedule = ScheduleChangeOutcome(
        schema_version=1,
        archive_id=examples.ARCHIVE_ID,
        operation_id=examples.RUN,
        request_digest=examples.FINGERPRINT,
        state="unknown",
        pending=True,
        action=None,
        expected_revision=None,
        stored_revision=None,
        file_state="unknown",
        manager_state="unknown",
        timer_was_active=None,
        timer_is_active=None,
    )
    for model in (observer, schedule):
        assert type(model).model_validate_json(model.model_dump_json()).state == "unknown"
        assert model.pending
        with pytest.raises(ValidationError):
            SyncIntent.model_validate(model.model_dump(mode="json"))


@pytest.mark.parametrize("value", [3.0, 5.0, "3", True, 4, None])
def test_policy_never_coerces_retention(value):
    payload = examples.sync_intent().to_payload()
    payload["policy"]["maximum_revisions"] = value
    with pytest.raises(ValidationError):
        SyncIntent.model_validate(payload)


def test_refused_secret_inputs_are_hidden_in_validation_text():
    payload = examples.sync_intent().to_payload() | {"token": "private-forbidden-value"}
    with pytest.raises(ValidationError) as error:
        SyncIntent.model_validate(payload)
    assert "private-forbidden-value" not in str(error.value)
