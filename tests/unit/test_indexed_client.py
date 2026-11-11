"""Decision 167 explicit indexed readers preserve strict observations and v1 job authority."""

import copy
import json
import os

import httpx
import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from hfcache import cli, cli_client
from hfcache.client import ApiClient
from hfcache.client_config import ClientConfig, resolve_client_config
from hfcache.client_errors import ClientProtocolError
from hfcache.client_indexed import observation_notice
from hfcache.client_models import ClientIndexedRead, ClientRead
from hfcache.client_runs import read_run_report
from hfcache.models import parse_timestamp
from hfcache.read_models import READ_CAPABILITIES, ReadProfile
from hfcache.redaction import register_secret
from tests.fixtures import examples
from tests.unit.test_api_client_adversarial import BASE, _accepted, _read, _response
from tests.unit.test_cli_client_describe import _capabilities

CONTROLLER = "cae212c1-41fa-4b75-813c-117e258a43af"
FINGERPRINT = "a" * 64
TIME = "2026-11-10T12:00:00.000000Z"


@pytest.fixture
def settings(tmp_path):
    token = tmp_path / "reader.token"
    token.write_text("owned-api-token-" + "R" * 40)
    token.chmod(0o600)
    return ClientConfig(
        schema_version=1,
        read_profile="indexed",
        api_url=BASE,
        api_token_file=token,
        read_retries=0,
    )


def _profile():
    return ReadProfile(
        schema_version=2,
        profile="indexed",
        read_schema_version=2,
        controller_id=CONTROLLER,
        archive_id=examples.ARCHIVE_ID,
        target_id="default",
        capabilities=READ_CAPABILITIES,
    ).to_payload()


def _indexed(data, *, command="status", cursor=None, generation=1, state="current_as_observed"):
    payload = _read(data=data, cursor=cursor)
    payload["envelope"]["command"] = command
    return {
        "schema_version": 2,
        "request_id": payload["request_id"],
        "envelope": payload["envelope"],
        "next_cursor": cursor,
        "observation": {
            "controller_id": CONTROLLER,
            "archive_id": examples.ARCHIVE_ID,
            "target_id": "default",
            "catalog_generation": generation,
            "policy_fingerprint": FINGERPRINT,
            "curation_fingerprint": "b" * 64,
            "state": state,
            "coverage": "incomplete" if state == "stale" else "complete",
            "last_complete_reconciliation": TIME,
            "observed_at": dict.fromkeys(
                ("inventory", "metadata", "reports", "health", "policy"), TIME
            ),
        },
    }


def _status(repository_id="fixture/model"):
    return {
        "archive": {"verification": {"degraded": False}},
        "repositories": [
            {
                "repository_type": "model",
                "repository_id": repository_id,
                "managed": True,
                "enabled": False,
                "verification_state": "unverified",
            }
        ],
    }


def test_read_profile_is_explicit_in_settings_and_override(tmp_path):
    path = tmp_path / "client.toml"
    path.write_text('schema_version=1\nread_profile="indexed"\n')
    assert ClientConfig(schema_version=1).read_profile == "legacy"
    assert resolve_client_config(path).read_profile == "indexed"
    assert resolve_client_config(path, read_profile="legacy").read_profile == "legacy"
    with pytest.raises(ValidationError):
        ClientConfig.model_validate({"schema_version": 1, "read_profile": "automatic"})


def test_indexed_read_negotiates_once_and_pins_controller_with_prefix(settings):
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.path.endswith("/read-profile"):
            return _response(_profile())
        return _response(_indexed(_status()))

    with ApiClient(settings, transport=httpx.MockTransport(handle)) as client:
        assert requests == []
        first = client.read("/api/v1/status")
        second = client.read("/api/v2/status")
        assert isinstance(first, ClientIndexedRead)
        assert isinstance(second, ClientIndexedRead)
        assert second.observation == first.observation
        assert first.archive_id == examples.ARCHIVE_ID
        assert first.config_fingerprint == FINGERPRINT
    assert [row.url.path for row in requests] == [
        "/management/api/v2/read-profile",
        "/management/api/v2/status",
        "/management/api/v2/status",
    ]
    assert all(
        row.headers["authorization"].startswith("Bearer owned-api-token-") for row in requests
    )


@pytest.mark.parametrize(
    "mutation",
    [
        lambda p: p.pop("schema_version"),
        lambda p: p.update(schema_version=True),
        lambda p: p.update(read_schema_version=2.0),
        lambda p: p.update(capabilities=["catalog"]),
        lambda p: p.update(profile="legacy"),
        lambda p: p.update(extra="invalid"),
    ],
)
def test_bad_profile_refuses_before_any_indexed_read(settings, mutation):
    profile = _profile()
    mutation(profile)
    sent = []

    def handle(request):
        sent.append(request.url.path)
        return _response(profile)

    with (
        ApiClient(settings, transport=httpx.MockTransport(handle)) as client,
        pytest.raises(ClientProtocolError),
    ):
        client.read("/api/v1/status")
    assert sent == ["/management/api/v2/read-profile"]


@pytest.mark.parametrize(
    "mutation",
    [
        lambda p: p.pop("schema_version"),
        lambda p: p.update(schema_version=1),
        lambda p: p.update(schema_version=2.0),
        lambda p: p["envelope"].update(schema_version=True),
        lambda p: p["observation"].update(controller_id="f53c4e9e-cbfa-4f17-828c-d3b276e0d232"),
        lambda p: p["observation"].update(target_id="another"),
        lambda p: p.update(extra="invalid"),
    ],
)
def test_mixed_or_wrong_scope_read_refuses_without_legacy_retry(settings, mutation):
    payload = _indexed(_status())
    mutation(payload)
    sent = []

    def handle(request):
        sent.append(request.url.path)
        return _response(_profile() if request.url.path.endswith("read-profile") else payload)

    with (
        ApiClient(settings, transport=httpx.MockTransport(handle)) as client,
        pytest.raises(ClientProtocolError),
    ):
        client.read("/api/v1/status")
    assert sent == ["/management/api/v2/read-profile", "/management/api/v2/status"]


def test_indexed_selection_leaves_submission_receipts_on_v1(settings):
    sent = []

    def handle(request):
        sent.append((request.method, request.url.path))
        acceptance = _accepted()
        return _response(
            acceptance, status=202, headers={"location": acceptance["links"]["status"]}
        )

    with ApiClient(settings, transport=httpx.MockTransport(handle)) as client:
        submission = client.submit("/api/v1/syncs", {"selectors": []}, key="owned-job")
        assert submission.acceptance.schema_version == 1
    assert sent == [("POST", "/management/api/v1/syncs")]


def test_aggregate_preserves_stale_qualification_and_refuses_generation_change(settings):
    def handle(request):
        if request.url.path.endswith("read-profile"):
            return _response(_profile())
        if request.url.params.get("cursor"):
            return _response(_indexed(_status("fixture/second"), state="stale"))
        return _response(_indexed(_status(), cursor="owned-next"))

    with ApiClient(settings, transport=httpx.MockTransport(handle)) as client:
        result = cli_client.collect(client, "/api/v1/status", "repositories")
        assert isinstance(result, ClientIndexedRead)
        assert result.observation.state == "stale"
        assert result.observation.coverage == "incomplete"
        assert len(result.envelope.data["repositories"]) == 2
        assert result.next_cursor is None

    def changed(request):
        response = handle(request)
        payload = response.json()
        if request.url.params.get("cursor"):
            payload["observation"]["catalog_generation"] = 2
        return _response(payload)

    with (
        ApiClient(settings, transport=httpx.MockTransport(changed)) as client,
        pytest.raises(ClientProtocolError),
    ):
        cli_client.collect(client, "/api/v1/status", "repositories")


def test_cli_indexed_json_retains_wrapper_and_human_freshness(settings, tmp_path, monkeypatch):
    selected = tmp_path / "client.toml"
    selected.write_text('schema_version=1\nread_profile="legacy"\n')
    payload = _indexed(_status(), state="stale")

    def handle(request):
        if request.url.path.endswith("capabilities"):
            return _response(_capabilities("rest-reader"))
        return _response(_profile() if request.url.path.endswith("read-profile") else payload)

    monkeypatch.setattr(
        cli_client,
        "ApiClient",
        lambda config: ApiClient(config, transport=httpx.MockTransport(handle)),
    )
    monkeypatch.setattr(
        cli, "load_config", lambda *_a, **_k: pytest.fail("indexed CLI read local archive")
    )
    stat = os.stat

    def deny_writer_config(path, *args, **kwargs):
        if str(path) == str(cli.DEFAULT_CONFIG_PATH):
            pytest.fail("indexed CLI statted the default writer policy while parsing options")
        return stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", deny_writer_config)
    flags = [
        "--client-config",
        str(selected),
        "--api-url",
        settings.url,
        "--api-token-file",
        str(settings.api_token_file),
        "--read-profile",
        "indexed",
    ]
    machine = CliRunner().invoke(cli.app, ["--json", *flags, "status"])
    assert machine.exit_code == 0, machine.output
    assert json.loads(machine.stdout) == payload
    human = CliRunner().invoke(cli.app, [*flags, "status"])
    assert human.exit_code == 0, human.output
    assert "Indexed read observation " in human.stderr
    assert '"state":"stale"' in human.stderr
    assert "fixture/model" in human.stdout


def test_indexed_client_refuses_a_legacy_server_with_classified_error(settings):
    sent = []

    def handle(request):
        sent.append(request.url.path)
        return _response(
            {"request_id": "1" * 32, "code": "HFAPI007", "message": "Not Found", "exit_code": 10},
            status=404,
        )

    with (
        ApiClient(settings, transport=httpx.MockTransport(handle)) as client,
        pytest.raises(ClientProtocolError) as failed,
    ):
        client.read("/api/v1/status")
    assert failed.value.problems[0].code == "HFAPI018"
    assert sent == ["/management/api/v2/read-profile"]


def _report_pages():
    report = examples.run_report().to_payload()
    first_row = report["repositories"][0]
    second_row = copy.deepcopy(first_row) | {"repository_id": "zz-fixture/second"}
    header = {key: value for key, value in report.items() if key != "repositories"}
    source = parse_timestamp(header["started_at"]).strftime("%Y%m%dT%H%M%SZ")
    pages = []
    for row, cursor in ((first_row, "owned-report-next"), (second_row, None)):
        payload = _indexed(
            {
                "projection": True,
                "report_type": "run",
                "report": header,
                "collection": "repositories",
                "entries": [row],
                "total_entries": 2,
                "source_name": f"{source}-{report['run_id']}.json",
                "source_digest": "c" * 64,
            },
            command="runs read",
            cursor=cursor,
        )
        payload["envelope"]["run_id"] = report["run_id"]
        pages.append(payload)
    return pages


def test_report_pages_reconstruct_durable_identity_inside_original_observation(settings):
    pages = _report_pages()

    def handle(request):
        if request.url.path.endswith("capabilities"):
            return _response(_capabilities("rest-reader"))
        if request.url.path.endswith("read-profile"):
            return _response(_profile())
        return _response(pages[1 if request.url.params.get("cursor") else 0])

    with ApiClient(settings, transport=httpx.MockTransport(handle)) as client:
        result = read_run_report(client, examples.RUN)
        assert isinstance(result, ClientIndexedRead)
        assert result.observation.catalog_generation == 1
        assert result.next_cursor is None
        assert result.envelope.run_id == examples.RUN
        assert len(result.envelope.data["report"]["repositories"]) == 2


def test_legacy_profile_strictly_refuses_schema2(settings):
    config = settings.model_copy(update={"read_profile": "legacy"})
    with (
        ApiClient(
            config, transport=httpx.MockTransport(lambda _r: _response(_indexed(_status())))
        ) as client,
        pytest.raises(ClientProtocolError),
    ):
        client.read("/api/v1/status")
    with pytest.raises(ValidationError):
        ClientRead.model_validate(_indexed(_status()))


@pytest.mark.parametrize(
    "mutation",
    [
        lambda p: p.update(report_type=[]),
        lambda p: p.update(total_entries=True),
        lambda p: p.update(source_digest="d" * 64),
        lambda p: p["report"].update(command="recover --apply"),
        lambda p: p.update(extra="invalid"),
    ],
)
def test_report_projection_refuses_changed_or_ambiguous_page_evidence(settings, mutation):
    pages = _report_pages()
    mutation(pages[1]["envelope"]["data"])

    def handle(request):
        if request.url.path.endswith("capabilities"):
            return _response(_capabilities("rest-reader"))
        if request.url.path.endswith("read-profile"):
            return _response(_profile())
        return _response(pages[1 if request.url.params.get("cursor") else 0])

    with (
        ApiClient(settings, transport=httpx.MockTransport(handle)) as client,
        pytest.raises(ClientProtocolError),
    ):
        read_run_report(client, examples.RUN)


def test_human_notice_refuses_a_secret_registered_after_the_response():
    response = ClientIndexedRead.model_validate(_indexed(_status()))
    fingerprint = response.observation.policy_fingerprint
    assert isinstance(fingerprint, str)
    register_secret(fingerprint)
    with pytest.raises(ClientProtocolError):
        observation_notice(response)


@pytest.mark.parametrize("machine", [False, True])
@pytest.mark.parametrize("future_server_time", [False, True])
def test_cli_refuses_late_sensitive_observation_without_rewriting_provenance(
    settings, tmp_path, monkeypatch, machine, future_server_time
):
    selected = tmp_path / "client.toml"
    selected.write_text('schema_version=1\nread_profile="indexed"\n')
    payload = _indexed(_status())
    if future_server_time:
        payload["envelope"].update(
            started_at="2099-01-01T00:00:00.000000Z", completed_at="2099-01-01T00:00:01.000000Z"
        )
    response = ClientIndexedRead.model_validate(payload)
    fingerprint = response.observation.policy_fingerprint
    assert isinstance(fingerprint, str)

    def completed(*_args, **_kwargs):
        register_secret(fingerprint)
        return response

    monkeypatch.setattr(cli_client, "collect", completed)
    monkeypatch.setattr(
        cli_client,
        "ApiClient",
        lambda config: ApiClient(
            config,
            transport=httpx.MockTransport(lambda _request: _response(_capabilities("rest-reader"))),
        ),
    )
    flags = [
        "--client-config",
        str(selected),
        "--api-url",
        settings.url,
        "--api-token-file",
        str(settings.api_token_file),
    ]
    result = CliRunner().invoke(cli.app, (["--json"] if machine else []) + flags + ["status"])
    assert result.exit_code == 10, result.output
    assert fingerprint not in result.output
    if machine:
        failure = json.loads(result.stdout)
        assert failure["schema_version"] == 1
        assert failure["errors"][0]["code"] == "HFAPI018"
        assert "observation" not in failure
    else:
        assert "HFAPI018" in result.stderr
        assert result.stdout == ""
