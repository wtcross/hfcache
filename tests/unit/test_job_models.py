"""INV-025: jobs-v1 resources preserve frozen scope, identity and truthful outcomes."""

import json
from copy import deepcopy
from typing import Any

import pytest
from pydantic import ValidationError

from hfcache.api.auth import AdminCapability, AuthenticationMethod, CredentialClass, Principal
from hfcache.job_contract import ItemState, JobState
from hfcache.job_identity import JobCommand, principal_values, request_digest
from hfcache.job_models import (
    FrozenLibraryIntent,
    JobAcceptance,
    JobDetail,
    JobEvent,
    JobHeader,
    JobHistory,
    JobItem,
    JobPrincipal,
    JobSubmission,
    JobTerminalSummary,
)
from tests.fixtures import examples

AT = "2026-11-11T12:00:00Z"
LATER = "2026-11-11T12:01:00Z"
SELECTORS = ["dataset:org/shared", "model:org/shared"]
REQUEST_DIGEST = "ced225e5e7c024b652ca21ecc81237357356809a67b8db2b525a89a8eea6d206"


def submission() -> dict[str, Any]:
    return {"schema_version": 1, "namespace": "jobs-v1", "selectors": list(SELECTORS)}


def intent(command="sync") -> dict[str, Any]:
    return {
        "schema_version": 1,
        "namespace": "jobs-v1",
        "command": command,
        "request": submission(),
        "target_id": "default",
        "archive_id": examples.ARCHIVE_ID,
        "authority_digest": examples.FINGERPRINT,
        "policy_version": 4,
        "policy": {"maximum_revisions": 5},
        "entries": [
            {
                "version": 7,
                "repository": {
                    "type": "model",
                    "id": "org/shared",
                    "revision": "release",
                    "enabled": True,
                    "tags": ["coding"],
                },
            },
            {
                "version": 3,
                "repository": {
                    "type": "dataset",
                    "id": "org/shared",
                    "revision": "main",
                    "enabled": True,
                },
            },
        ],
        # Disabled/unselected managed repositories still protect maintenance scope.
        "managed_repositories": ["org/disabled", "org/shared"],
    }


def principal() -> dict[str, Any]:
    return {
        "authentication_method": "basic",
        "credential_class": "rest-writer",
        "subject": "stable-admin-v1",
    }


def summary(state="succeeded") -> dict[str, Any]:
    return {
        "state": state,
        "completed_at": LATER,
        "domain_run_id": examples.RUN,
        "exit_code": 0 if state == "succeeded" else 30,
        "result_digest": examples.DIGEST,
        "report": "reports/runs/" + examples.RUN + ".json",
        "transaction_ids": [examples.TRANSACTION],
    }


def header(command="sync", *, state="queued") -> dict[str, Any]:
    return {
        "job_id": examples.RUN,
        "command": command,
        "state": state,
        "principal": principal(),
        "created_at": AT,
        "intent_digest": examples.DIGEST,
        "policy_version": 4,
        "item_count": 2 if command == "sync" else 0,
        "event_sequence": 1,
        "history_expired": False,
        "terminal": summary(state) if state in {"succeeded", "failed", "cancelled"} else None,
    }


def detail(command="sync") -> dict[str, Any]:
    specification = intent(command)
    return {
        "job": header(command),
        "intent": specification,
        "items": [
            {"ordinal": ordinal, "configuration": entry, "state": "queued", "commit_sha": None}
            for ordinal, entry in enumerate(specification["entries"])
        ]
        if command == "sync"
        else [],
    }


def event(sequence=1, *, job_id=examples.RUN) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "job_id": job_id,
        "sequence": sequence,
        "kind": "admitted",
        "at": AT,
        "data": {
            "command": "sync",
            "item_count": 2,
            "selected_repositories": 2,
            "policy_version": 4,
        },
    }


def acceptance() -> dict[str, Any]:
    base = "/management/api/v2/jobs/" + examples.RUN
    return {
        "schema_version": 1,
        "namespace": "jobs-v1",
        "request_id": "owned-admission-request",
        "archive_id": examples.ARCHIVE_ID,
        "job": header(),
        "created": True,
        "coalesced": False,
        "links": {"status": base, "history": base + "/history"},
    }


def test_selector_normalization_has_an_independent_request_digest_golden():
    request = JobSubmission.model_validate(
        submission() | {"selectors": ["model:org/shared", "dataset:org/shared", "model:org/shared"]}
    )
    assert request.selectors == tuple(SELECTORS)
    assert request.to_payload() == submission()
    assert request_digest(JobCommand.SYNC, request.to_payload()) == REQUEST_DIGEST
    reordered = {"selectors": SELECTORS, "namespace": "jobs-v1", "schema_version": 1}
    assert request_digest(JobCommand.SYNC, reordered) == REQUEST_DIGEST
    assert request_digest(JobCommand.PLAN, request.to_payload()) != REQUEST_DIGEST
    assert request_digest(JobCommand.SYNC, submission() | {"selectors": []}) != REQUEST_DIGEST
    with pytest.raises(ValidationError, match="frozen"):
        setattr(request, "selectors", ())  # noqa: B010 - exercise the frozen runtime boundary


@pytest.mark.parametrize(
    "selector",
    [
        "model:org/shared@" + examples.SHA,
        "https://huggingface.co/org/shared",
        "/srv/hfcache/model",
        "model:org/../shared",
        "unknown:org/shared",
        "model:org/shared\n",
        7,
    ],
)
def test_submission_cannot_select_revision_paths_or_execution_authority(selector):
    with pytest.raises(ValidationError):
        JobSubmission.model_validate(submission() | {"selectors": [selector]})


@pytest.mark.parametrize("factory", [submission, intent, acceptance, event])
@pytest.mark.parametrize("schema", [None, True, 1.0, "1", 0, 2])
def test_each_versioned_wire_resource_requires_literal_schema_one(factory, schema):
    model = {
        submission: JobSubmission,
        intent: FrozenLibraryIntent,
        acceptance: JobAcceptance,
        event: JobEvent,
    }[factory]
    body = factory()
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps(body | {"schema_version": schema}))
    body.pop("schema_version")
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps(body))


@pytest.mark.parametrize("factory", [submission, intent, acceptance])
@pytest.mark.parametrize("namespace", [None, "legacy-receipt-v1", "jobs-v2", "", 1])
def test_jobs_v1_never_accepts_legacy_or_future_namespaces(factory, namespace):
    model = {submission: JobSubmission, intent: FrozenLibraryIntent, acceptance: JobAcceptance}[
        factory
    ]
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps(factory() | {"namespace": namespace}))
    body = factory()
    body.pop("namespace")
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps(body))


def test_frozen_scope_keeps_configuration_order_and_all_managed_identities():
    resource = FrozenLibraryIntent.model_validate(intent())
    assert [entry.repository.selector for entry in resource.entries] == list(reversed(SELECTORS))
    assert [entry.version for entry in resource.entries] == [7, 3]
    assert resource.managed_repositories == ("org/disabled", "org/shared")
    assert resource.policy.maximum_revisions == 5
    assert resource.policy_version == 4
    assert FrozenLibraryIntent.model_validate_json(resource.to_json()) == resource
    with pytest.raises(ValidationError, match="frozen"):
        setattr(resource.entries[0], "version", 8)  # noqa: B010 - frozen runtime boundary


@pytest.mark.parametrize(
    "mutation",
    [
        "empty",
        "duplicate",
        "disabled",
        "missing-selected",
        "extra-selected",
        "managed-missing",
        "managed-duplicate",
        "managed-unsorted",
    ],
)
def test_frozen_scope_refuses_ambiguous_or_unprotected_selection(mutation):
    body = intent()
    if mutation == "empty":
        body["entries"] = []
    elif mutation == "duplicate":
        body["entries"].append(deepcopy(body["entries"][0]))
    elif mutation == "disabled":
        body["entries"][1]["repository"]["enabled"] = False
    elif mutation == "missing-selected":
        body["entries"].pop()
    elif mutation == "extra-selected":
        body["request"]["selectors"].append("model:org/other")
    elif mutation == "managed-missing":
        body["managed_repositories"] = ["org/disabled"]
    elif mutation == "managed-duplicate":
        body["managed_repositories"].append("org/shared")
    else:
        body["managed_repositories"].reverse()
    with pytest.raises(ValidationError, match=r"frozen Library job scope|too_short"):
        FrozenLibraryIntent.model_validate(body)


def test_empty_caller_selection_freezes_explicit_entries_instead_of_an_implicit_wildcard():
    body = intent()
    body["request"]["selectors"] = []
    resource = FrozenLibraryIntent.model_validate(body)
    assert len(resource.entries) == 2
    assert resource.request.selectors == ()
    assert resource.managed_repositories == ("org/disabled", "org/shared")


def test_raw_selector_bound_cannot_be_bypassed_by_duplicate_canonicalization():
    with pytest.raises(ValidationError, match="too_long"):
        JobSubmission.model_validate(submission() | {"selectors": [SELECTORS[0]] * 101})


@pytest.mark.parametrize("change", [{"command": "shell"}, {"target_id": "unapproved-host"}])
def test_frozen_scope_does_not_grant_an_unapproved_command_or_target(change):
    with pytest.raises(ValidationError):
        FrozenLibraryIntent.model_validate(intent() | change)


def test_all_managed_repository_snapshot_has_a_hard_bound():
    body = intent()
    body["managed_repositories"] = [f"org/repository-{ordinal:05}" for ordinal in range(10001)]
    with pytest.raises(ValidationError, match="too_long"):
        FrozenLibraryIntent.model_validate(body)


@pytest.mark.parametrize("location", ["intent", "request", "policy", "repository"])
@pytest.mark.parametrize(
    "field", ["token", "credential_name", "archive_root", "endpoint", "database", "shell"]
)
def test_frozen_specification_rejects_protected_fields_without_echo(location, field):
    body = intent()
    destination = {
        "intent": body,
        "request": body["request"],
        "policy": body["policy"],
        "repository": body["entries"][0]["repository"],
    }[location]
    marker = "private-protected-input"
    destination[field] = marker
    with pytest.raises(ValidationError) as caught:
        FrozenLibraryIntent.model_validate_json(json.dumps(body))
    assert marker not in str(caught.value)


def test_stable_principal_projection_excludes_credentials_and_mutable_grants():
    original = Principal(
        CredentialClass.REST_WRITER,
        authentication_method=AuthenticationMethod.BASIC,
        subject="stable-admin-v1",
        admin_capabilities=frozenset(AdminCapability),
    )
    rotated = Principal(
        CredentialClass.REST_WRITER,
        authentication_method=AuthenticationMethod.BASIC,
        subject="stable-admin-v1",
    )
    assert principal_values(original) == principal_values(rotated)
    values = principal_values(original)
    projected = JobPrincipal.model_validate(
        {"authentication_method": values[0], "credential_class": values[1], "subject": values[2]}
    )
    assert projected.to_payload() == principal()
    assert set(projected.to_payload()) == {"authentication_method", "credential_class", "subject"}
    bearer = JobPrincipal.model_validate(
        {
            "authentication_method": "bearer",
            "credential_class": "rest-reader",
            "subject": "credential-class:rest-reader",
        }
    )
    assert bearer != projected


@pytest.mark.parametrize(
    "change",
    [
        {"authentication_method": "cookie"},
        {"credential_class": "mcp-reader"},
        {"credential_class": "rest-reader"},
        {"subject": "person name"},
        {"subject": ""},
        {"subject": "é"},
        {"authentication_method": "bearer"},
        {"password": "private-identity-input"},
    ],
)
def test_principal_identity_cannot_impersonate_another_authentication_boundary(change):
    with pytest.raises(ValidationError) as caught:
        JobPrincipal.model_validate(principal() | change)
    assert "private-identity-input" not in str(caught.value)


@pytest.mark.parametrize("state", ["queued", "running", "cancel_requested", "needs_attention"])
def test_active_header_cannot_claim_a_terminal_outcome(state):
    body = header(state=state)
    assert JobHeader.model_validate_json(json.dumps(body)).terminal is None
    with pytest.raises(ValidationError, match="terminal summary"):
        JobHeader.model_validate_json(json.dumps(body | {"terminal": summary()}))


@pytest.mark.parametrize("state", ["succeeded", "failed", "cancelled"])
def test_terminal_header_requires_its_own_exact_terminal_classification(state):
    body = header(state=state)
    parsed = JobHeader.model_validate_json(json.dumps(body))
    assert parsed.state == JobState(state)
    assert parsed.terminal is not None
    assert parsed.terminal.state == state
    with pytest.raises(ValidationError, match="terminal summary"):
        JobHeader.model_validate_json(json.dumps(body | {"terminal": None}))
    different = "failed" if state == "succeeded" else "succeeded"
    with pytest.raises(ValidationError, match="terminal summary"):
        JobHeader.model_validate_json(json.dumps(body | {"terminal": summary(different)}))


@pytest.mark.parametrize("command", ["sync", "plan"])
def test_detail_aligns_items_with_frozen_scope_and_plan_has_no_fake_transfer_items(command):
    parsed = JobDetail.model_validate_json(json.dumps(detail(command)))
    expected = 2 if command == "sync" else 0
    assert parsed.job.command == JobCommand(command)
    assert len(parsed.intent.entries) == 2
    assert parsed.job.item_count == len(parsed.items) == expected
    assert all(item.state == ItemState.QUEUED and item.commit_sha is None for item in parsed.items)
    assert JobDetail.model_validate_json(parsed.to_json()) == parsed


@pytest.mark.parametrize(
    "mutation", ["command", "policy", "count", "missing", "order", "ordinal", "version", "revision"]
)
def test_detail_refuses_scope_or_configuration_retargeting(mutation):
    body = detail()
    if mutation == "command":
        body["job"]["command"] = "plan"
    elif mutation == "policy":
        body["job"]["policy_version"] += 1
    elif mutation == "count":
        body["job"]["item_count"] = 1
    elif mutation == "missing":
        body["items"].pop()
    elif mutation == "order":
        body["items"].reverse()
    elif mutation == "ordinal":
        body["items"][1]["ordinal"] = 0
    elif mutation == "version":
        body["items"][0]["configuration"] = deepcopy(body["items"][0]["configuration"])
        body["items"][0]["configuration"]["version"] += 1
    else:
        body["items"][0]["configuration"] = deepcopy(body["items"][0]["configuration"])
        body["items"][0]["configuration"]["repository"]["revision"] = "new-head"
    with pytest.raises(ValidationError, match="immutable admission scope"):
        JobDetail.model_validate_json(json.dumps(body))


def test_plan_rejects_sync_execution_items_even_when_the_saved_scope_is_nonempty():
    body = detail("plan")
    body["items"] = detail()["items"]
    body["job"]["item_count"] = len(body["items"])
    with pytest.raises(ValidationError, match="immutable admission scope"):
        JobDetail.model_validate_json(json.dumps(body))


@pytest.mark.parametrize("mutation", ["duplicate", "reverse", "other-job"])
def test_history_refuses_duplicate_reordered_or_cross_job_events(mutation):
    events = [event(), event(2)]
    if mutation == "duplicate":
        events[1]["sequence"] = 1
    elif mutation == "reverse":
        events.reverse()
    else:
        events[1]["job_id"] = examples.PLAN
    with pytest.raises(ValidationError, match="event identity or order"):
        JobHistory.model_validate_json(
            json.dumps(
                {"job_id": examples.RUN, "events": events, "expired": False, "summary": None}
            )
        )


def test_history_preserves_explicit_retention_gap_and_terminal_summary():
    parsed = JobHistory.model_validate_json(
        json.dumps(
            {"job_id": examples.RUN, "events": [event(3)], "expired": True, "summary": summary()}
        )
    )
    assert parsed.expired
    assert [value.sequence for value in parsed.events] == [3]
    assert parsed.summary is not None
    assert parsed.summary.result_digest == examples.DIGEST


@pytest.mark.parametrize("sequence", [True, 1.0, "1", 0, 9007199254740992])
def test_event_sequence_cannot_coerce_or_overflow_a_browser_integer(sequence):
    with pytest.raises(ValidationError):
        JobEvent.model_validate_json(json.dumps(event(sequence)))


@pytest.mark.parametrize(("created", "coalesced"), [(True, False), (False, False), (False, True)])
def test_acceptance_distinguishes_creation_replay_and_safe_coalescing(created, coalesced):
    parsed = JobAcceptance.model_validate_json(
        json.dumps(acceptance() | {"created": created, "coalesced": coalesced})
    )
    assert parsed.created is created
    assert parsed.coalesced is coalesced
    assert parsed.job.job_id == examples.RUN
    assert parsed.links.status.startswith("/management/")


def test_acceptance_cannot_claim_both_new_creation_and_coalescing():
    with pytest.raises(ValidationError, match="cannot also be coalesced"):
        JobAcceptance.model_validate_json(json.dumps(acceptance() | {"coalesced": True}))


def test_acceptance_preserves_raw_unicode_root_path_in_json_links():
    body = acceptance()
    base = "/é/api/v2/jobs/" + examples.RUN
    body["links"] = {"status": base, "history": base + "/history"}
    parsed = JobAcceptance.model_validate_json(json.dumps(body, ensure_ascii=False))
    assert parsed.links.status == base
    assert parsed.links.history == base + "/history"
    assert json.loads(parsed.to_json())["links"] == body["links"]


@pytest.mark.parametrize(
    "change",
    [
        {"domain_run_id": None},
        {"exit_code": None},
        {"result_digest": None},
        {"exit_code": 30},
        {"state": "failed"},
        {"exit_code": True},
        {"exit_code": False},
        {"exit_code": 0.0},
        {"exit_code": "0"},
        {"exit_code": 15},
        {"exit_code": 99},
        {"state": "needs_attention"},
        {"completed_at": "2026-11-11T12:01:00"},
        {"domain_run_id": "invented-result-id"},
        {"result_digest": "not-a-digest"},
        {"report": "/srv/hfcache/private.json"},
        {"report": "../private.json"},
        {"transaction_ids": ["invalid-transaction"]},
    ],
)
def test_terminal_summary_cannot_invent_success_or_lose_exact_domain_evidence(change):
    with pytest.raises(ValidationError):
        JobTerminalSummary.model_validate(summary() | change)


def test_pre_execution_cancellation_does_not_invent_a_domain_run_or_result():
    body = {
        "state": "cancelled",
        "completed_at": LATER,
        "domain_run_id": None,
        "exit_code": None,
        "result_digest": None,
    }
    parsed = JobTerminalSummary.model_validate(body)
    assert parsed.domain_run_id is parsed.exit_code is parsed.result_digest is None
    for extra in (
        {"report": "reports/fabricated.json"},
        {"transaction_ids": [examples.TRANSACTION]},
    ):
        with pytest.raises(ValidationError, match="consistent domain evidence"):
            JobTerminalSummary.model_validate(body | extra)


@pytest.mark.parametrize(
    "change",
    [
        {"job_id": "not-a-run"},
        {"job_id": examples.RUN.upper()},
        {"created_at": "2026-11-11T12:00:00"},
        {"created_at": "not-a-timestamp"},
        {"intent_digest": examples.DIGEST.upper()},
        {"policy_version": True},
        {"policy_version": 0},
        {"policy_version": 9007199254740992},
        {"item_count": -1},
        {"item_count": 101},
        {"event_sequence": 0},
        {"history_expired": "false"},
    ],
)
def test_header_refuses_malformed_identity_time_and_coercive_counters(change):
    with pytest.raises(ValidationError):
        JobHeader.model_validate_json(json.dumps(header() | change))


@pytest.mark.parametrize("sha", ["main", "abcdef0", examples.SHA.upper(), "0" * 64])
def test_item_resolved_identity_is_an_exact_canonical_commit_not_a_revision(sha):
    body = detail()["items"][0] | {"commit_sha": sha}
    with pytest.raises(ValidationError):
        JobItem.model_validate_json(json.dumps(body))


def test_item_keeps_frozen_revision_separate_from_resolved_sha():
    body = detail()["items"][0] | {"state": "transferring", "commit_sha": examples.SHA}
    parsed = JobItem.model_validate_json(json.dumps(body))
    assert parsed.configuration.repository.revision == "release"
    assert parsed.configuration.version == 7
    assert parsed.commit_sha == examples.SHA
