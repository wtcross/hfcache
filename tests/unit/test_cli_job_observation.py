"""Actual GET-only CLI observation preserves original domain outcomes (INV-025)."""

import hashlib
import json
import sys

import httpx
import pytest

from hfcache import cli_client
from hfcache.client import ApiClient
from tests.unit.test_cli_jobs import remote as remote  # noqa: PLC0414 - shared protected fixture
from tests.unit.test_client_jobs import JOB, ROOT, TIME, _read, _response
from tests.unit.test_job_action_client import aggregate_body
from tests.unit.test_job_observation_client import (
    EXECUTION,
    _page,
    progress_body,
    terminal_fixture,
)


@pytest.mark.parametrize("command", ["progress", "events", "result", "watch"])
def test_observation_help_opens_no_client_or_credentials(remote, command):
    result = remote.invoke(["jobs", command, "--help"], json_output=False)
    assert result.exit_code == 0, result.output
    assert "Usage:" in result.stdout
    assert remote.constructed == remote.requests == []


def test_progress_json_preserves_exact_decimal_bytes_and_metadata_envelope(remote):
    state = progress_body(sequence=3, execution=EXECUTION, state="running")
    state["measurements"] = [
        {
            "item_ordinal": 0,
            "metric": "transferred_bytes",
            "value": "18446744073709551615",
            "total": None,
        }
    ]
    original = _read("jobs progress", state)
    remote.reply = lambda _request: _response(original)
    result = remote.invoke(["jobs", "progress", JOB])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == original["envelope"]
    assert [(value.method, value.url.path) for value in remote.requests] == [
        ("GET", "/management" + ROOT + "/" + JOB + "/progress")
    ]
    assert "18446744073709551615" in result.stdout
    assert "Idempotency key" not in result.stderr


def test_events_reports_explicit_gap_without_submission_or_cursor_guess(remote):
    page = _page(0, sequence=4, execution=EXECUTION, resync="retention_gap")
    page["pruned_through"] = 3
    original = _read("jobs events", page)
    remote.reply = lambda _request: _response(original)
    result = remote.invoke(
        ["jobs", "events", JOB, "--after", "0", "--limit", "2", "--epoch", EXECUTION]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == original["envelope"]
    assert len(remote.requests) == 1
    request = remote.requests[0]
    assert request.method == "GET"
    assert dict(request.url.params) == {"after": "0", "limit": "2", "epoch": EXECUTION}
    assert "idempotency-key" not in request.headers


def _original_failure(command, exit_code, code):
    state, original = terminal_fixture(command)
    envelope = original["envelope"]
    envelope["exit_code"] = exit_code
    envelope["errors"][0]["code"] = code
    state["job"]["terminal"]["exit_code"] = exit_code
    state["job"]["terminal"]["result_digest"] = hashlib.sha256(
        json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    return state, original


@pytest.mark.parametrize("action", ["result", "watch"])
@pytest.mark.parametrize(
    ("command", "exit_code", "code"),
    [("plan", 10, "HFARG002"), ("sync", 30, "HFHUB001"), ("verify", 40, "HFVER006")],
)
def test_original_failed_result_retains_run_command_errors_and_exit_class(
    remote, action, command, exit_code, code
):
    state, original = _original_failure(command, exit_code, code)

    def reply(request):
        if request.url.path.endswith("/progress"):
            return _response(_read("jobs progress", state))
        if request.url.path.endswith("/outcome"):
            return _response(_read("jobs outcome", aggregate_body(state)))
        assert request.url.path.endswith("/result")
        return _response(original)

    remote.reply = reply
    result = remote.invoke(["jobs", action, JOB])
    assert result.exit_code == exit_code, result.output
    assert json.loads(result.stdout) == original["envelope"]
    assert code in result.stderr
    assert all(request.method == "GET" for request in remote.requests)
    assert all(
        request.url.path.startswith("/management" + ROOT + "/" + JOB + "/")
        for request in remote.requests
    )
    assert not any("idempotency-key" in request.headers for request in remote.requests)
    if action == "watch":
        assert "Job: " + JOB in result.stderr


def test_watch_uses_one_deadline_and_retains_job_without_post(remote, monkeypatch):
    clock = [0.0]

    def client(config):
        return ApiClient(
            config,
            transport=httpx.MockTransport(remote.exchange),
            monotonic=lambda: clock[0],
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        )

    monkeypatch.setattr(cli_client, "ApiClient", client)

    def reply(request):
        if request.url.path.endswith("/events"):
            return _response(_read("jobs events", _page(1)))
        assert request.url.path.endswith("/progress")
        return _response(_read("jobs progress", progress_body()))

    remote.reply = reply
    result = remote.invoke(["jobs", "watch", JOB], global_args=["--wait-timeout", "0.5"])
    assert result.exit_code == 20, result.output
    assert clock[0] == 0.5
    assert "Job: " + JOB in result.stderr
    assert json.loads(result.stdout)["data"]["job_id"] == JOB
    assert all(request.method == "GET" for request in remote.requests)
    assert not any(request.url.path.endswith("/result") for request in remote.requests)


def test_interactive_watch_prints_typed_item_phase_only_to_stderr(remote, monkeypatch):
    terminal, original = terminal_fixture()
    terminal["job"]["event_sequence"] = 5
    terminal["attempt"]["last_sequence"] = 2
    running = progress_body(sequence=3, execution=EXECUTION, state="running")
    running["attempt"]["last_sequence"] = 1
    reads = 0
    attempt = terminal["attempt"]
    events = [
        {
            "schema_version": 1,
            "job_id": JOB,
            "sequence": 4,
            "kind": "phase",
            "at": TIME,
            "data": {
                "attempt_id": attempt["attempt_id"],
                "epoch": attempt["epoch"],
                "item_ordinal": 0,
                "phase": "failed",
                "commit_sha": None,
                "publication_id": None,
            },
        },
        {
            "schema_version": 1,
            "job_id": JOB,
            "sequence": 5,
            "kind": "outcome",
            "at": TIME,
            "data": {
                "attempt_id": attempt["attempt_id"],
                "epoch": attempt["epoch"],
                "summary": terminal["job"]["terminal"],
            },
        },
    ]

    def reply(request):
        nonlocal reads
        # CliRunner owns these streams; only this invocation reports a terminal.
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
        monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
        if request.url.path.endswith("/progress"):
            reads += 1
            return _response(_read("jobs progress", running if reads == 1 else terminal))
        if request.url.path.endswith("/events"):
            return _response(
                _read("jobs events", _page(3, sequence=5, execution=EXECUTION, events=events))
            )
        if request.url.path.endswith("/outcome"):
            return _response(_read("jobs outcome", aggregate_body(terminal)))
        assert request.url.path.endswith("/result")
        return _response(original)

    remote.reply = reply
    result = remote.invoke(["jobs", "watch", JOB])
    assert result.exit_code == 10, result.output
    assert json.loads(result.stdout) == original["envelope"]
    assert "[4] item 1: failed" in result.stderr
    assert all(request.method == "GET" for request in remote.requests)


@pytest.mark.parametrize("action", ["progress", "events", "result", "watch"])
@pytest.mark.parametrize("flag", [["--detach"], ["--idempotency-key", "new-work"]])
def test_observation_refuses_submission_flags_before_connect(remote, action, flag):
    result = remote.invoke(["jobs", action, JOB], global_args=flag)
    assert result.exit_code == 10, result.output
    assert remote.constructed == remote.requests == []


@pytest.mark.parametrize("action", ["progress", "events", "result"])
def test_nonwaiting_reads_refuse_timeout_before_connect(remote, action):
    result = remote.invoke(["jobs", action, JOB], global_args=["--wait-timeout", "2"])
    assert result.exit_code == 10, result.output
    assert remote.constructed == remote.requests == []
