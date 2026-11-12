"""Action DTOs cannot retarget immutable jobs or assert external stop (INV-025)."""

import json

import pytest
from pydantic import ValidationError

from hfcache.job_action_models import (
    JobCancellationAcceptance,
    JobCancellationSubmission,
    JobRetrySubmission,
)
from tests.unit.test_client_jobs import JOB, _header


@pytest.mark.parametrize(
    ("model", "field"),
    [(JobCancellationSubmission, "job_id"), (JobRetrySubmission, "source_job_id")],
)
def test_control_request_is_exact_server_owned_identity(model, field):
    body = {"schema_version": 1, "namespace": "jobs-v1", field: JOB}
    assert model.model_validate(body).model_dump(mode="json") == body
    for invalid in [None, "", "../job", "A" * 32, JOB + "\n"]:
        with pytest.raises(ValidationError):
            model.model_validate(body | {field: invalid})
    for name in ["schema_version", "namespace", field]:
        with pytest.raises(ValidationError):
            model.model_validate({key: value for key, value in body.items() if key != name})
    for name, value in [("schema_version", True), ("schema_version", 2), ("namespace", "legacy")]:
        with pytest.raises(ValidationError):
            model.model_validate(body | {name: value})


@pytest.mark.parametrize(
    ("model", "field"),
    [(JobCancellationSubmission, "job_id"), (JobRetrySubmission, "source_job_id")],
)
@pytest.mark.parametrize(
    "field_name", ["selectors", "revision", "policy", "configuration", "pid", "stopped", "path"]
)
def test_control_request_refuses_replacement_scope_and_stop_claims(model, field, field_name):
    with pytest.raises(ValidationError):
        model.model_validate(
            {"schema_version": 1, "namespace": "jobs-v1", field: JOB, field_name: "caller"}
        )


def test_cancellation_acceptance_preserves_requested_and_compact_terminal_states():
    for state in ["cancel_requested", "cancelled", "succeeded"]:
        body = {"schema_version": 1, "action_id": "f" * 32, "job": _header(state=state)}
        if body["job"]["terminal"] is not None:
            body["job"]["terminal"]["reconciliation_digest"] = None
        accepted = JobCancellationAcceptance.model_validate_json(json.dumps(body))
        assert accepted.job.state.value == state
        assert accepted.model_dump(mode="json") == body
        if state == "cancelled":
            assert accepted.job.terminal is not None
            assert accepted.job.terminal.domain_run_id is None
