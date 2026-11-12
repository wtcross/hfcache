"""Independent frozen-scope and aggregate provenance refusals (INV-025)."""

import copy
import json
from typing import Any

import pytest
from pydantic import ValidationError

from hfcache.job_models import JobTerminalSummary
from hfcache.job_recovery_models import FrozenAttemptWork, JobAggregateOutcome


def aggregate() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "job_id": "a" * 32,
        "retry_of": None,
        "command": "sync",
        "state": "succeeded",
        "completed_at": "2026-11-12T12:00:00.000000Z",
        "original_availability": "whole_job",
        "items": [
            {
                "ordinal": 0,
                "state": "succeeded",
                "commit_sha": "b" * 40,
                "publication_id": "c" * 32,
                "attempt_id": "d" * 32,
                "source": "original_attempt",
                "evidence_digest": "e" * 64,
            }
        ],
        "attempts": [
            {
                "attempt_id": "d" * 32,
                "attempt_number": 1,
                "execution_id": "f" * 32,
                "epoch": 1,
                "domain_run_id": "1" * 32,
                "config_fingerprint": "4" * 64,
                "state": "succeeded",
                "work": {"schema_version": 1, "command": "sync", "selected_ordinals": [0]},
                "original_result_digest": "2" * 64,
                "report": "runs/owned.json",
            }
        ],
        "reconciliation_digest": None,
    }


def test_whole_original_and_exact_adoption_are_distinct_without_fake_domain_fields():
    original = JobAggregateOutcome.model_validate_json(json.dumps(aggregate()))
    assert original.original_availability == "whole_job"
    recovered = aggregate()
    recovered["original_availability"] = "not_produced"
    recovered["items"][0]["source"] = "exact_publication"
    recovered["attempts"][0].update(original_result_digest=None, report=None, state="stopped")
    recovered["reconciliation_digest"] = "3" * 64
    parsed = JobAggregateOutcome.model_validate_json(json.dumps(recovered))
    assert parsed.original_availability == "not_produced"
    assert {"exit_code", "domain_run_id", "result_digest"}.isdisjoint(type(parsed).model_fields)


@pytest.mark.parametrize("selected", [[], [1, 0], [0, 0], [True], [-1], [100], None])
def test_sync_work_never_turns_invalid_or_empty_selection_into_all(selected):
    with pytest.raises(ValidationError):
        FrozenAttemptWork.model_validate_json(
            json.dumps(
                {
                    "schema_version": 1,
                    "command": "sync",
                    "selected_ordinals": selected,
                }
            )
        )


@pytest.mark.parametrize("command", ["plan", "verify"])
def test_itemless_work_has_explicit_null_selection(command):
    assert FrozenAttemptWork(command=command, schema_version=1, selected_ordinals=None)
    with pytest.raises(ValidationError):
        FrozenAttemptWork(command=command, schema_version=1, selected_ordinals=(0,))


@pytest.mark.parametrize(
    "fault",
    [
        "missing_owner",
        "foreign_owner",
        "unselected",
        "no_original",
        "unresolved_publication",
        "no_publication",
        "false_not_produced",
        "partial_as_whole",
        "bad_order",
    ],
)
def test_aggregate_refuses_obvious_scope_and_provenance_contradictions(fault):
    value = copy.deepcopy(aggregate())
    item, attempt = value["items"][0], value["attempts"][0]
    if fault == "missing_owner":
        item["attempt_id"] = None
    elif fault == "foreign_owner":
        item["attempt_id"] = "9" * 32
    elif fault == "unselected":
        attempt["work"]["selected_ordinals"] = [1]
    elif fault == "no_original":
        attempt.update(original_result_digest=None, report=None)
    elif fault == "unresolved_publication":
        item.update(source="unresolved", evidence_digest=None)
    elif fault == "no_publication":
        item["source"] = "no_publication"
    elif fault == "false_not_produced":
        value["original_availability"] = "not_produced"
    elif fault == "partial_as_whole":
        item["source"] = "exact_publication"
    else:
        attempt["attempt_number"] = 2
    with pytest.raises(ValidationError):
        JobAggregateOutcome.model_validate_json(json.dumps(value))


def test_expired_original_bytes_preserve_compact_identity_and_item_provenance():
    value = aggregate()
    value["original_availability"] = "expired"
    parsed = JobAggregateOutcome.model_validate_json(json.dumps(value))
    assert parsed.attempts[0].original_result_digest == "2" * 64
    assert parsed.attempts[0].report == "runs/owned.json"
    assert parsed.items[0].source == "original_attempt"


def test_terminal_summary_refuses_mixed_original_and_reconciled_provenance():

    with pytest.raises(ValidationError):
        JobTerminalSummary.model_validate_json(
            json.dumps(
                {
                    "state": "succeeded",
                    "completed_at": "2026-11-12T00:00:00Z",
                    "domain_run_id": "1" * 32,
                    "exit_code": 0,
                    "result_digest": "2" * 64,
                    "reconciliation_digest": "3" * 64,
                }
            )
        )


@pytest.mark.parametrize("lineage", ["self", "wrong_command", "missing"])
def test_aggregate_lineage_refuses_contradictory_or_missing_parent(lineage):
    value = aggregate()
    if lineage == "self":
        value["retry_of"] = value["job_id"]
    elif lineage == "missing":
        del value["retry_of"]
    else:
        value.update(
            command="plan",
            retry_of="b" * 32,
            items=[],
            attempts=[],
            original_availability="not_produced",
        )
    with pytest.raises(ValidationError):
        JobAggregateOutcome.model_validate_json(json.dumps(value))


def test_aggregate_lineage_keeps_own_attempt_provenance():
    value = aggregate()
    value["retry_of"] = "b" * 32
    observed = JobAggregateOutcome.model_validate_json(json.dumps(value))
    assert observed.retry_of == "b" * 32
    assert observed.attempts[0].attempt_id == value["attempts"][0]["attempt_id"]
