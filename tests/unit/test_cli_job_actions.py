"""Action CLI uses exact keys and truthful aggregate output, never POST replay (INV-025)."""

import json

import httpx
import pytest

from tests.unit.test_cli_jobs import remote as remote  # noqa: PLC0414 - shared protected fixture
from tests.unit.test_client_jobs import JOB, ROOT, _accepted, _read, _response
from tests.unit.test_job_action_client import ACTION, KEY, cancel_read, compact_cancelled


@pytest.mark.parametrize(
    "command",
    ["cancel", "retry-failed", "cancellation-lookup", "retry-lookup", "outcome", "attempt-result"],
)
def test_action_help_opens_no_client_or_credential(remote, command):
    result = remote.invoke(["jobs", command, "--help"])
    assert result.exit_code == 0, result.output
    assert remote.constructed == remote.requests == []


def test_cancel_reports_request_and_keeps_original_key_before_one_post(remote):
    remote.reply = lambda _request: _response(cancel_read())
    result = remote.invoke(["jobs", "cancel", JOB], global_args=["--idempotency-key", KEY])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["command"] == "jobs cancel"
    assert payload["data"]["job"]["state"] == "cancel_requested"
    assert payload["data"]["action_id"] == ACTION
    assert "Idempotency key: " + KEY in result.stderr
    assert "does not prove running work stopped" in result.stderr
    assert [request.method for request in remote.requests] == ["POST"]
    assert remote.requests[0].url.path == "/management" + ROOT + "/cancellations"


def test_cancel_unknown_response_retains_key_then_lookup_get_does_not_replay(remote):
    def lost(request):
        message = "owned cancellation reply dropped"
        raise httpx.ReadError(message, request=request)

    remote.reply = lost
    result = remote.invoke(["jobs", "cancel", JOB], global_args=["--idempotency-key", KEY])
    assert result.exit_code == 20, result.output
    assert "HFAPI020" in result.stderr
    assert KEY in result.stderr
    remote.reply = lambda _request: _response(
        cancel_read(command="jobs cancellation lookup", state="cancelled")
    )
    observed = remote.invoke(["jobs", "cancellation-lookup", KEY])
    assert observed.exit_code == 0, observed.output
    assert json.loads(observed.stdout)["data"]["action_id"] == ACTION
    assert [request.method for request in remote.requests] == ["POST", "GET"]


def test_retry_failed_is_a_linked_admission_not_a_new_latest_ref_request(remote):
    accepted = _accepted()
    child = "a" * 32
    accepted["job"]["job_id"] = child
    accepted["links"] = {
        "status": "/management" + ROOT + "/" + child,
        "history": "/management" + ROOT + "/" + child + "/history",
    }
    remote.reply = lambda _request: _response(
        accepted, status=202, headers={"Location": accepted["links"]["status"]}
    )
    result = remote.invoke(["jobs", "retry-failed", JOB], global_args=["--idempotency-key", KEY])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["acceptance"]["job"]["job_id"] == child
    assert json.loads(remote.requests[0].content) == {
        "schema_version": 1,
        "namespace": "jobs-v1",
        "source_job_id": JOB,
    }
    assert len(remote.requests) == 1


def test_compact_cancelled_watch_is_explicit_metadata_without_a_domain_result(remote):
    snapshot, outcome = compact_cancelled()

    def reply(request):
        assert request.method == "GET"
        if request.url.path.endswith("/progress"):
            return _response(_read("jobs progress", snapshot))
        assert request.url.path.endswith("/outcome")
        return _response(_read("jobs outcome", outcome))

    remote.reply = reply
    result = remote.invoke(["jobs", "watch", JOB])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["command"] == "jobs outcome"
    assert payload["data"]["state"] == "cancelled"
    assert payload["data"]["original_availability"] == "not_produced"
    assert payload["data"]["attempts"] == []
    assert "no whole-job original result" in result.stderr
    assert "not a domain exit" in result.stderr
    assert not any(request.url.path.endswith("/result") for request in remote.requests)


@pytest.mark.parametrize("command", ["cancel", "retry-failed"])
def test_nonwaiting_control_refuses_wait_timeout_before_connect(remote, command):
    result = remote.invoke(["jobs", command, JOB], global_args=["--wait-timeout", "3"])
    assert result.exit_code == 10, result.output
    assert remote.constructed == remote.requests == []


@pytest.mark.parametrize(
    "command", ["cancellation-lookup", "retry-lookup", "outcome", "attempt-result"]
)
def test_control_reads_refuse_submission_flags_before_connect(remote, command):
    arguments = ["jobs", command, JOB] + ([ACTION] if command == "attempt-result" else [])
    result = remote.invoke(arguments, global_args=["--idempotency-key", KEY])
    assert result.exit_code == 10, result.output
    assert remote.constructed == remote.requests == []
