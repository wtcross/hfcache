"""Actual CLI jobs commands preserve typed HTTP admission and evidence (INV-006/025)."""

import json
import subprocess
import sys

import httpx
import pytest
import typer
from typer.testing import CliRunner

from hfcache import cli_client
from hfcache.cli import app
from hfcache.client import ApiClient
from hfcache.redaction import register_secret
from tests.unit.test_client_jobs import (
    ARCHIVE,
    BASE,
    BODY,
    JOB,
    OTHER,
    REQUEST,
    ROOT,
    RUN,
    SELECTOR,
    TOKEN,
    _accepted,
    _detail,
    _header,
    _history,
    _read,
    _response,
)


@pytest.fixture
def remote(tmp_path, monkeypatch):
    token = tmp_path / "api.token"
    token.write_text(TOKEN)
    token.chmod(0o600)
    settings = tmp_path / "client.toml"
    settings.write_text(
        "\n".join(
            [
                "schema_version = 1",
                "api_url = " + json.dumps(BASE),
                "api_token_file = " + json.dumps(str(token)),
                "expected_archive_id = " + json.dumps(ARCHIVE),
                "read_retries = 0",
                "",
            ]
        )
    )

    class Remote:
        def __init__(self):
            self.requests = []
            self.constructed = []
            self.chronology = []
            self.reply = self.unexpected

        def unexpected(self, request):
            pytest.fail("unexpected API request: " + request.method + " " + request.url.path)

        def exchange(self, request):
            self.requests.append(request)
            self.chronology.append(("request", request.method))
            return self.reply(request)

        def client(self, config):
            self.constructed.append(config)
            return ApiClient(
                config, transport=httpx.MockTransport(self.exchange), sleep=lambda _: None
            )

        def invoke(self, command, *, global_args=(), json_output=True):
            args = ["--no-color", "--client-config", str(settings), *global_args]
            if json_output:
                args.append("--json")
            return CliRunner().invoke(app, [*args, *command])

    fixture = Remote()
    original_echo = typer.echo

    def echo(*args, **kwargs):
        if kwargs.get("err") and args:
            fixture.chronology.append(("stderr", str(args[0])))
        return original_echo(*args, **kwargs)

    monkeypatch.setattr(typer, "echo", echo)
    monkeypatch.setattr(cli_client, "ApiClient", fixture.client)
    return fixture


def _ack(command="sync", *, created=True, coalesced=False, state="queued"):
    payload = _accepted(command=command, created=created, coalesced=coalesced, state=state)
    return _response(payload, status=202, headers={"Location": payload["links"]["status"]})


@pytest.mark.parametrize(
    "command",
    [["jobs", "--help"], ["jobs", "submit", "--help"], ["jobs", "submit", "sync", "--help"]],
)
def test_help_is_part_of_actual_root_graph_and_opens_no_client(remote, command):
    result = remote.invoke(command, json_output=False)
    assert result.exit_code == 0, result.output
    assert "Usage:" in result.stdout
    assert not remote.constructed
    assert not remote.requests
    assert "\x1b" not in result.stdout


@pytest.mark.parametrize("command", ["sync", "plan"])
@pytest.mark.parametrize("detach", [False, True])
@pytest.mark.parametrize("quiet", [False, True])
def test_submit_json_is_admission_only_with_handles_before_one_post(remote, command, detach, quiet):
    remote.reply = lambda _request: _ack(command)
    flags = (["--detach"] if detach else []) + (["--quiet"] if quiet else [])
    result = remote.invoke(["jobs", "submit", command, SELECTOR, SELECTOR], global_args=flags)
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert set(payload) == {"schema_version", "kind", "idempotency_key", "acceptance"}
    assert payload["schema_version"] == 1
    assert payload["kind"] == "job_admission"
    assert payload["acceptance"] == _accepted(command=command)
    assert "outcome" not in payload
    assert "exit_code" not in payload
    assert payload["idempotency_key"] in result.stderr
    assert JOB in result.stderr
    assert "Operation:" not in result.stderr
    assert len(remote.requests) == 1
    request = remote.requests[0]
    assert request.method == "POST"
    assert request.url.path == "/management" + ROOT + ("/syncs" if command == "sync" else "/plans")
    assert json.loads(request.content) == BODY
    assert request.headers["authorization"] == "Bearer " + TOKEN
    assert request.headers["idempotency-key"] == payload["idempotency_key"]
    key_event = ("stderr", "Idempotency key: " + payload["idempotency_key"])
    assert remote.chronology.index(key_event) < remote.chronology.index(("request", "POST"))
    assert remote.chronology.index(("stderr", "Job: " + JOB)) > remote.chronology.index(
        ("request", "POST")
    )


@pytest.mark.parametrize(
    ("created", "coalesced", "state", "label"),
    [
        (True, False, "queued", "Accepted"),
        (False, True, "queued", "Coalesced with"),
        (False, False, "succeeded", "Existing"),
    ],
)
def test_human_admission_identifies_created_existing_or_coalesced_job(
    remote, created, coalesced, state, label
):
    remote.reply = lambda _request: _ack(created=created, coalesced=coalesced, state=state)
    result = remote.invoke(
        ["jobs", "submit", "sync", SELECTOR],
        json_output=False,
        global_args=["--idempotency-key", "same-key"],
    )
    assert result.exit_code == 0, result.output
    assert result.stdout == f"{label} job {JOB} ({state})\n"
    assert "Idempotency key: same-key" in result.stderr
    assert "Job: " + JOB in result.stderr
    assert len(remote.requests) == 1


def test_quiet_human_admission_still_retains_safety_handles(remote):
    remote.reply = lambda _request: _ack()
    result = remote.invoke(["jobs", "submit", "sync"], json_output=False, global_args=["--quiet"])
    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert "Idempotency key:" in result.stderr
    assert "Job: " + JOB in result.stderr
    assert json.loads(remote.requests[0].content)["selectors"] == []


@pytest.mark.parametrize("fault", ["lost-ack", "malformed", "server-error"])
def test_lost_acknowledgement_retains_one_post_and_fresh_list_discovers_same_job(remote, fault):
    def respond(request):
        if request.method == "POST":
            if fault == "lost-ack":
                raise httpx.ReadError(TOKEN + " private transport detail", request=request)
            if fault == "malformed":
                return httpx.Response(
                    202, content=b'{"truncated":', headers={"content-type": "application/json"}
                )
            return _response(
                {"request_id": REQUEST, "code": "HFAPI008", "message": TOKEN, "exit_code": 20},
                status=500,
            )
        return _response(_read("jobs list", {"jobs": [_header()], "next_cursor": None}))

    remote.reply = respond
    uncertain = remote.invoke(
        ["jobs", "submit", "sync", SELECTOR],
        global_args=["--quiet", "--idempotency-key", "original"],
    )
    assert uncertain.exit_code == 20
    failure = json.loads(uncertain.stdout)
    assert failure["errors"][0]["code"] == ("HFAPI008" if fault == "server-error" else "HFAPI020")
    assert failure["data"]["idempotency_key"] == "original"
    assert failure["data"]["route"] == ROOT + "/syncs"
    assert failure["data"]["work_may_continue"] is True
    assert "continue" in uncertain.stderr.lower()
    assert TOKEN not in uncertain.output
    found = remote.invoke(["jobs", "list"])
    assert found.exit_code == 0, found.output
    assert json.loads(found.stdout)["data"]["jobs"][0]["job_id"] == JOB
    assert [request.method for request in remote.requests] == ["POST", "GET"]
    assert len(remote.constructed) == 2


@pytest.mark.parametrize(
    ("args", "command", "data"),
    [
        (
            ["jobs", "list", "--limit", "1", "--after", OTHER],
            "jobs list",
            {"jobs": [_header()], "next_cursor": JOB},
        ),
        (["jobs", "show", JOB], "jobs show", _detail()),
        (["jobs", "history", JOB], "jobs history", _history()),
        (["jobs", "lookup", "original"], "jobs lookup", {"job": _header()}),
    ],
)
def test_json_reads_preserve_exact_server_envelope_and_only_get(remote, args, command, data):
    payload = _read(command, data)
    remote.reply = lambda _request: _response(payload)
    result = remote.invoke(args)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == payload["envelope"]
    assert result.stderr == ""
    assert len(remote.requests) == 1
    assert remote.requests[0].method == "GET"
    assert remote.requests[0].url.path.startswith("/management" + ROOT)
    if command == "jobs list":
        assert dict(remote.requests[0].url.params) == {"limit": "1", "after": OTHER}
    elif command == "jobs lookup":
        assert remote.requests[0].url.query == b""
        assert remote.requests[0].headers["idempotency-key"] == "original"


@pytest.mark.parametrize(
    ("args", "command", "data"),
    [
        (["jobs", "list"], "jobs list", {"jobs": [_header()], "next_cursor": None}),
        (["jobs", "show", JOB], "jobs show", _detail()),
        (["jobs", "history", JOB], "jobs history", _history()),
        (["jobs", "lookup", "original"], "jobs lookup", {"job": _header()}),
    ],
)
def test_human_reads_show_job_facts_without_legacy_lookup_or_execution(remote, args, command, data):
    remote.reply = lambda _request: _response(_read(command, data))
    result = remote.invoke(args, json_output=False)
    assert result.exit_code == 0, result.output
    assert JOB in result.stdout
    assert "queued" in result.stdout if command != "jobs history" else "admitted" in result.stdout
    assert result.stderr == ""
    assert [request.method for request in remote.requests] == ["GET"]


@pytest.mark.parametrize(
    "read",
    [
        ["jobs", "list"],
        ["jobs", "show", JOB],
        ["jobs", "history", JOB],
        ["jobs", "lookup", "original"],
    ],
)
@pytest.mark.parametrize(
    "flags", [["--detach"], ["--idempotency-key", "misplaced"], ["--wait-timeout", "1"]]
)
def test_submission_and_wait_flags_on_reads_refuse_before_client_or_transport(remote, read, flags):
    result = remote.invoke(read, global_args=flags)
    assert result.exit_code == 10, result.output
    assert json.loads(result.stdout)["errors"][0]["code"] == "HFARG002"
    assert not remote.constructed
    assert not remote.requests


@pytest.mark.parametrize("command", ["sync", "plan"])
@pytest.mark.parametrize("timeout", ["1", "nan", "inf", "-1"])
def test_submit_never_silently_ignores_wait_timeout(remote, command, timeout):
    result = remote.invoke(
        ["jobs", "submit", command, SELECTOR], global_args=["--wait-timeout", timeout]
    )
    assert result.exit_code == 10, result.output
    assert json.loads(result.stdout)["errors"][0]["code"] == "HFARG002"
    assert not remote.constructed
    assert not remote.requests


@pytest.mark.parametrize(
    "selectors",
    [
        [SELECTOR + "@" + "f" * 40],
        ["../state"],
        [TOKEN],
        [SELECTOR] * 101,
    ],
)
@pytest.mark.parametrize("command", ["sync", "plan"])
def test_raw_selector_validation_does_not_strip_sha_or_read_local_paths(remote, selectors, command):
    result = remote.invoke(["jobs", "submit", command, *selectors])
    assert result.exit_code == 10, result.output
    assert json.loads(result.stdout)["errors"][0]["code"] == "HFARG002"
    assert TOKEN not in result.output
    assert not remote.constructed
    assert not remote.requests


@pytest.mark.parametrize("revision", [SELECTOR, SELECTOR + "@main", "../state@" + "a" * 40])
def test_verification_requires_immutable_scope_before_client_creation(remote, revision):
    result = remote.invoke(["jobs", "submit", "verify", revision])
    assert result.exit_code == 10, result.output
    assert json.loads(result.stdout)["errors"][0]["code"] == "HFARG002"
    assert not remote.constructed
    assert not remote.requests


@pytest.mark.parametrize(
    "flags",
    [
        ["--read-profile", "wrong"],
        ["--expected-client-scope", "bad"],
        ["--config", "/nonexistent-owned-candidate.toml"],
        ["--token-file", "/nonexistent-owned-hub-token"],
    ],
)
def test_invalid_or_legacy_global_options_refuse_before_credentials(remote, flags, tmp_path):
    checked = (
        [flags[0], str(tmp_path / "unread-owned-input")]
        if flags[0] in {"--config", "--token-file"}
        else flags
    )
    result = remote.invoke(["jobs", "submit", "plan", SELECTOR], global_args=checked)
    assert result.exit_code == 10, result.output
    assert json.loads(result.stdout)["errors"][0]["code"] == "HFARG002"
    assert not remote.constructed
    assert not remote.requests


@pytest.mark.parametrize("profile", ["legacy", "indexed"])
def test_read_profile_does_not_select_legacy_jobs_or_negotiate_indexed_read_paths(remote, profile):
    remote.reply = lambda _request: _response(_read("jobs list", {"jobs": [], "next_cursor": None}))
    result = remote.invoke(["jobs", "list"], global_args=["--read-profile", profile])
    assert result.exit_code == 0, result.output
    assert remote.constructed[0].read_profile == profile
    assert [request.url.path for request in remote.requests] == ["/management" + ROOT]


@pytest.mark.parametrize(
    "command",
    [
        ["jobs", "show", "../escape"],
        ["jobs", "history", "bad-id"],
        ["jobs", "list", "--after", "bad-id"],
    ],
)
def test_invalid_job_ids_refuse_before_client_construction(remote, command):
    result = remote.invoke(command)
    assert result.exit_code == 10, result.output
    assert json.loads(result.stdout)["errors"][0]["code"] == "HFARG002"
    assert not remote.constructed


@pytest.mark.parametrize(
    "command", [["jobs", "lookup", TOKEN], ["jobs", "submit", "sync", SELECTOR]]
)
def test_api_credential_cannot_become_a_printed_or_transmitted_key(remote, command):
    flags = ["--idempotency-key", TOKEN] if "submit" in command else []
    result = remote.invoke(command, global_args=flags)
    assert result.exit_code == 10, result.output
    assert TOKEN not in result.output
    assert not remote.requests


def test_option_like_lookup_key_remains_one_header_on_get(remote):
    remote.reply = lambda _request: _response(_read("jobs lookup", {"job": _header()}))
    result = remote.invoke(["jobs", "lookup", "--", "-original"])
    assert result.exit_code == 0, result.output
    assert remote.requests[0].headers["idempotency-key"] == "-original"
    assert remote.requests[0].url.query == b""


def test_failed_metadata_result_is_not_renamed_or_given_a_new_run(remote):
    payload = _read("jobs list", {})
    payload["envelope"].update(
        {
            "exit_code": 10,
            "outcome": "failed",
            "errors": [
                {
                    "code": "HFARG004",
                    "message": "Unknown selection",
                    "repository": None,
                    "context": {},
                }
            ],
        }
    )
    remote.reply = lambda _request: _response(payload)
    result = remote.invoke(["jobs", "list"])
    assert result.exit_code == 10
    assert json.loads(result.stdout) == payload["envelope"]
    assert "HFARG004" in result.stderr


def test_cli_group_import_and_help_do_not_need_server_frameworks():
    code = """
import importlib.abc
import sys
class BlockServer(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname.split('.')[0] in {'fastapi','starlette','fastmcp','uvicorn'}:
            raise ImportError('server framework was imported')
sys.meta_path.insert(0, BlockServer())
from hfcache.cli import app
from typer.testing import CliRunner
result=CliRunner().invoke(app,['--no-color','jobs','--help'])
if result.exit_code:
    raise SystemExit(result.exit_code)
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=10, check=False
    )
    assert result.returncode == 0, result.stderr


def test_late_credential_collision_with_key_is_withheld_from_submission_diagnostics(remote):
    key = "late-cli-key-now-known-as-credential"

    def respond(_request):
        register_secret(key)
        return _ack()

    remote.reply = respond
    result = remote.invoke(
        ["jobs", "submit", "sync", SELECTOR], global_args=["--idempotency-key", key]
    )
    assert result.exit_code == 20
    failure = json.loads(result.stdout)
    assert failure["errors"][0]["code"] == "HFAPI020"
    assert failure["data"]["work_may_continue"] is True
    assert failure["data"]["job_id"] == JOB
    assert key not in result.stdout
    assert "Job: " + JOB in result.stderr
    assert len(remote.requests) == 1


@pytest.mark.parametrize("state", ["failed", "cancelled"])
def test_human_lookup_shows_actual_terminal_identity_without_inventing_domain_result(remote, state):
    remote.reply = lambda _request: _response(_read("jobs lookup", {"job": _header(state=state)}))
    result = remote.invoke(["jobs", "lookup", "original"], json_output=False)
    assert result.exit_code == 0, result.output
    assert state in result.stdout
    if state == "failed":
        assert RUN in result.stdout
        assert "exit code" in result.stdout
        assert "30" in result.stdout
    else:
        assert "domain run" not in result.stdout
        assert "exit code" not in result.stdout
    assert [request.method for request in remote.requests] == ["GET"]


def test_human_expired_history_keeps_the_compact_outcome(remote):
    history = {
        "job_id": JOB,
        "events": [],
        "expired": True,
        "summary": _header(state="failed")["terminal"],
    }
    remote.reply = lambda _request: _response(_read("jobs history", history))
    result = remote.invoke(["jobs", "history", JOB], json_output=False)
    assert result.exit_code == 0, result.output
    assert "expired" in result.stdout
    assert "failed" in result.stdout
    assert JOB in result.stdout
    assert [request.method for request in remote.requests] == ["GET"]
