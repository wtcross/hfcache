"""Jobs-v1 clients preserve authority and never replay uncertainty (INV-006/025)."""

import copy
import hashlib
import json
import subprocess
import sys
from typing import Any, cast

import httpx
import pytest

from hfcache.client import ApiClient
from hfcache.client_config import ClientConfig
from hfcache.client_errors import (
    ClientConnectionError,
    ClientMetadataError,
    ClientProtocolError,
    RemoteApiError,
    UncertainSubmission,
)
from hfcache.client_jobs import DurableJobClient
from hfcache.job_models import FrozenVerificationIntent, JobSubmission, JobVerificationSubmission
from hfcache.redaction import register_secret
from tests.fixtures import examples

TOKEN = "jobs_reader_9876543210zyxwvutsrqponmlkjihgfedcbaZYXWVU"
BASE = "https://archive.example/management"
ARCHIVE = examples.ARCHIVE_ID
OTHER_ARCHIVE = "00000000-0000-0000-0000-000000000001"
JOB = "c" * 32
OTHER = "d" * 32
REQUEST = "a" * 32
RUN = "b" * 32
TIME = "2026-11-11T18:00:00.000000Z"
ROOT = "/api/v2/jobs"
SELECTOR = "model:organization/model-name"
BODY = {"schema_version": 1, "namespace": "jobs-v1", "selectors": [SELECTOR]}
REVISION = SELECTOR + "@" + "a" * 40
VERIFY_BODY = {
    "schema_version": 1,
    "namespace": "jobs-v1",
    "mode": "revision",
    "revision": REVISION,
}


def _intent(*, command="sync") -> dict[str, Any]:
    policy = {
        "publication_mode": "hardlink",
        "maximum_revisions": 3,
        "minimum_free_space_gib": 100,
        "minimum_free_space_percent": 10,
        "sync": {
            "max_workers": 4,
            "continue_on_repository_error": True,
            "lock_wait_seconds": 3600,
            "stale_staging_age_hours": 24,
            "dependency_policy": "warn",
        },
        "verification": {
            "algorithm": "sha256",
            "hash_new_content": True,
            "lock_wait_seconds": 86400,
        },
        "repair": {"retired_instance_grace_hours": 168},
    }
    repository = {
        "type": "model",
        "id": "organization/model-name",
        "revision": "main",
        "enabled": True,
        "tags": ["coding"],
        "declared_dependencies": [],
    }
    return {
        "schema_version": 1,
        "namespace": "jobs-v1",
        "command": command,
        "request": copy.deepcopy(VERIFY_BODY if command == "verify" else BODY),
        "target_id": "default",
        "archive_id": ARCHIVE,
        "authority_digest": "e" * 64,
        "policy_version": 3,
        "policy": policy,
        "entries": [] if command == "verify" else [{"version": 2, "repository": repository}],
        "managed_repositories": (
            [] if command == "verify" else ["organization/model-name", "organization/other-model"]
        ),
    }


def _digest(intent):
    raw = json.dumps(
        intent, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    return hashlib.sha256(b"hfcache\0jobs\0specification\0v1\0" + raw.encode()).hexdigest()


def _header(*, identifier=JOB, command="sync", state="queued", intent=None) -> dict[str, Any]:
    specification = _intent(command=command) if intent is None else intent
    terminal = None
    if state in {"succeeded", "failed", "cancelled"}:
        terminal = {
            "state": state,
            "completed_at": TIME,
            "domain_run_id": None if state == "cancelled" else RUN,
            "exit_code": None if state == "cancelled" else (0 if state == "succeeded" else 30),
            "result_digest": None if state == "cancelled" else "f" * 64,
            "report": None,
            "transaction_ids": [],
        }
    return {
        "job_id": identifier,
        "command": command,
        "state": state,
        "principal": {
            "authentication_method": "bearer",
            "credential_class": "rest-writer",
            "subject": "credential-class:rest-writer",
        },
        "created_at": TIME,
        "intent_digest": _digest(specification),
        "policy_version": 3,
        "item_count": 1 if command == "sync" else 0,
        "event_sequence": 1,
        "history_expired": False,
        "terminal": terminal,
    }


def _accepted(
    *, command="sync", created=True, coalesced=False, state="queued", prefix="/management"
):
    location = prefix + ROOT + "/" + JOB
    return {
        "schema_version": 1,
        "namespace": "jobs-v1",
        "request_id": REQUEST,
        "archive_id": ARCHIVE,
        "job": _header(command=command, state=state),
        "created": created,
        "coalesced": coalesced,
        "links": {"status": location, "history": location + "/history"},
    }


def _read(command, data, *, archive=ARCHIVE, cursor=None) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "request_id": REQUEST,
        "archive_id": archive,
        "config_fingerprint": None,
        "next_cursor": cursor,
        "envelope": {
            "schema_version": 1,
            "command": command,
            "started_at": TIME,
            "completed_at": TIME,
            "run_id": RUN,
            "exit_code": 0,
            "outcome": "success",
            "warnings": [],
            "errors": [],
            "data": data,
        },
    }


def _detail(*, command="sync") -> dict[str, Any]:
    intent = _intent(command=command)
    return {
        "job": _header(command=command, intent=intent),
        "intent": intent,
        "items": (
            [
                {
                    "ordinal": 0,
                    "configuration": copy.deepcopy(intent["entries"][0]),
                    "state": "queued",
                    "commit_sha": None,
                }
            ]
            if command == "sync"
            else []
        ),
    }


def _history() -> dict[str, Any]:
    return {
        "job_id": JOB,
        "expired": False,
        "summary": None,
        "events": [
            {
                "schema_version": 1,
                "job_id": JOB,
                "sequence": 1,
                "kind": "admitted",
                "at": TIME,
                "data": {
                    "command": "sync",
                    "item_count": 1,
                    "selected_repositories": 1,
                    "policy_version": 3,
                },
            }
        ],
    }


def _response(payload, *, status=200, headers=None):
    return httpx.Response(status, json=payload, headers=headers)


@pytest.fixture
def configured(tmp_path):
    credential = tmp_path / "api-token"
    credential.write_text(TOKEN)
    credential.chmod(0o600)
    return ClientConfig(
        schema_version=1,
        api_url=BASE,
        api_token_file=credential,
        expected_archive_id=ARCHIVE,
        read_retries=2,
    )


def test_wrapper_borrows_owner_without_requests_or_additional_transport(configured):
    class Transport(httpx.BaseTransport):
        closed = False

        def handle_request(self, request):
            pytest.fail("wrapper constructor contacted the API")

        def close(self):
            self.closed = True

    transport = Transport()
    with ApiClient(configured, transport=transport) as api:
        DurableJobClient(api)
        assert not transport.closed
    assert transport.closed


@pytest.mark.parametrize("command", ["sync", "plan", "verify"])
def test_one_post_freezes_typed_body_and_exposes_same_key_before_transmission(configured, command):
    keys, sent = [], []
    original = VERIFY_BODY if command == "verify" else BODY
    model = JobVerificationSubmission if command == "verify" else JobSubmission
    body = model.model_validate_json(json.dumps(original))

    def remember(key):
        keys.append(key)
        if command == "verify":
            object.__setattr__(body, "revision", SELECTOR + "@" + "b" * 40)
        else:
            object.__setattr__(body, "selectors", ("model:changed/after-freeze",))

    def respond(request):
        sent.append(request)
        assert keys == [request.headers["idempotency-key"]]
        assert json.loads(request.content) == original
        assert request.headers["authorization"] == "Bearer " + TOKEN
        assert request.headers["accept-encoding"] == "identity"
        assert request.headers["content-type"] == "application/json"
        assert request.url.query == b""
        accepted = _accepted(command=command)
        return _response(accepted, status=202, headers={"Location": accepted["links"]["status"]})

    with ApiClient(configured, transport=httpx.MockTransport(respond)) as api:
        submission = DurableJobClient(api).submit(command, body, on_key=remember)
    assert len(sent) == 1
    suffix = {"sync": "/syncs", "plan": "/plans", "verify": "/verifications"}[command]
    assert sent[0].url.path == "/management" + ROOT + suffix
    assert submission.key == keys[0]
    assert submission.acceptance.job.job_id == JOB
    assert submission.acceptance.job.item_count == (1 if command == "sync" else 0)


def test_existing_and_coalesced_bindings_keep_identity_without_new_key(configured):
    sent = []
    replies = iter(
        [
            _accepted(created=True),
            _accepted(created=False, coalesced=True),
            _accepted(created=False, state="succeeded"),
        ]
    )

    def respond(request):
        sent.append(request.headers["idempotency-key"])
        accepted = next(replies)
        return _response(accepted, status=202, headers={"Location": accepted["links"]["status"]})

    body = JobSubmission.model_validate_json(json.dumps(BODY))
    with ApiClient(configured, transport=httpx.MockTransport(respond)) as api:
        client = DurableJobClient(api)
        first = client.submit("sync", body, key="original")
        second = client.submit("sync", body, key="coalesced")
        third = client.submit("sync", body, key="original")
    assert sent == ["original", "coalesced", "original"]
    assert {value.acceptance.job.job_id for value in (first, second, third)} == {JOB}
    assert third.acceptance.job.terminal is not None
    assert third.acceptance.job.terminal.exit_code == 0


@pytest.mark.parametrize("command", ["sync", "verify"])
def test_lost_post_response_retains_key_and_new_namespace_without_retry(configured, command):
    sent = []

    def lost(request):
        sent.append(request)
        raise httpx.ReadError(TOKEN + " private transport detail", request=request)

    body = (
        JobVerificationSubmission.model_validate_json(json.dumps(VERIFY_BODY))
        if command == "verify"
        else JobSubmission.model_validate_json(json.dumps(BODY))
    )
    with (
        ApiClient(configured, transport=httpx.MockTransport(lost), sleep=lambda _: None) as api,
        pytest.raises(UncertainSubmission) as caught,
    ):
        DurableJobClient(api).submit(command, body, key="retained")
    assert len(sent) == 1
    assert caught.value.key == "retained"
    assert caught.value.route == ROOT + ("/verifications" if command == "verify" else "/syncs")
    assert caught.value.operation_id is None
    assert TOKEN not in str(caught.value)


def test_verification_detail_retains_exact_revision_without_library_items(configured):
    detail = _detail(command="verify")
    payload = _read("jobs show", detail)
    sent = []

    def respond(request):
        sent.append(request)
        return _response(payload)

    with ApiClient(configured, transport=httpx.MockTransport(respond)) as api:
        observed = DurableJobClient(api).detail(JOB)
    assert observed.data.job.job_id == JOB
    assert observed.data.job.item_count == 0
    assert isinstance(observed.data.intent, FrozenVerificationIntent)
    assert observed.data.intent.request.revision == REVISION
    assert observed.data.intent.entries == observed.data.intent.managed_repositories == ()
    assert observed.data.items == ()
    assert observed.response.model_dump(mode="json") == payload
    assert [request.method for request in sent] == ["GET"]


def _bad_acceptance(payload, kind):
    bearer_reader = {
        "authentication_method": "bearer",
        "credential_class": "rest-reader",
        "subject": "credential-class:rest-reader",
    }
    basic_writer = {
        "authentication_method": "basic",
        "credential_class": "rest-writer",
        "subject": "operator",
    }
    updates = {
        "namespace": [(("namespace",), "legacy-receipt-v1")],
        "boolean-version": [(("schema_version",), True)],
        "float-version": [(("schema_version",), 1.0)],
        "wrong-command": [(("job", "command"), "plan"), (("job", "item_count"), 0)],
        "wrong-principal": [(("job", "principal"), basic_writer)],
        "reader-sync": [(("job", "principal"), bearer_reader)],
        "new-running": [(("job", "state"), "running")],
        "new-sequence": [(("job", "event_sequence"), 2)],
        "new-expired": [(("job", "history_expired"), True)],
        "scope-count": [(("job", "item_count"), 2)],
        "unknown-field": [(("token",), TOKEN)],
        "request-identity": [(("request_id",), "not-a-request-id")],
        "archive": [(("archive_id",), OTHER_ARCHIVE)],
        "status-link": [(("links", "status"), "/other" + ROOT + "/" + JOB)],
        "history-link": [(("links", "history"), payload["links"]["history"] + "/elsewhere")],
        "credential": [(("job", "principal"), basic_writer | {"subject": TOKEN})],
    }
    if kind == "missing-version":
        payload.pop("schema_version")
    else:
        for path, value in updates[kind]:
            target = payload
            for component in path[:-1]:
                target = target[component]
            target[path[-1]] = value
    return payload


@pytest.mark.parametrize(
    "kind",
    [
        "namespace",
        "missing-version",
        "boolean-version",
        "float-version",
        "wrong-command",
        "wrong-principal",
        "reader-sync",
        "new-running",
        "new-sequence",
        "new-expired",
        "scope-count",
        "unknown-field",
        "request-identity",
        "archive",
        "status-link",
        "history-link",
        "credential",
    ],
)
def test_bad_acknowledgement_is_uncertain_once_without_echo(configured, kind):
    sent = []

    def respond(request):
        sent.append(request)
        payload = _bad_acceptance(_accepted(), kind)
        return _response(payload, status=202, headers={"Location": _accepted()["links"]["status"]})

    with (
        ApiClient(configured, transport=httpx.MockTransport(respond)) as api,
        pytest.raises(UncertainSubmission) as caught,
    ):
        DurableJobClient(api).submit(
            "sync", JobSubmission.model_validate_json(json.dumps(BODY)), key="same"
        )
    assert len(sent) == 1
    assert caught.value.key == "same"
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize(
    "locations",
    [[], ["https://other.example/job"], ["/wrong"], ["/management" + ROOT + "/" + JOB] * 2],
)
def test_location_is_exact_single_projected_job_path(configured, locations):
    sent = []

    def respond(request):
        sent.append(request)
        return _response(
            _accepted(), status=202, headers=[("Location", value) for value in locations]
        )

    with (
        ApiClient(configured, transport=httpx.MockTransport(respond)) as api,
        pytest.raises(UncertainSubmission),
    ):
        DurableJobClient(api).submit(
            "sync", JobSubmission.model_validate_json(json.dumps(BODY)), key="same"
        )
    assert len(sent) == 1


@pytest.mark.parametrize(
    "kind", ["command", "key", "credential-key", "namespace", "schema", "selector"]
)
def test_bad_local_input_does_not_call_key_callback_or_send(configured, kind):
    sent, keys = [], []

    def unexpected(request):
        sent.append(request)
        pytest.fail("invalid local job intent was transmitted")

    command, key = "sync", "safe"
    body = JobSubmission.model_validate_json(json.dumps(BODY))
    if kind == "command":
        command = "shell"
    elif kind == "key":
        key = "invalid key"
    elif kind == "credential-key":
        key = TOKEN
    elif kind == "namespace":
        body = body.model_copy(update={"namespace": "legacy"})
    elif kind == "schema":
        body = body.model_copy(update={"schema_version": True})
    else:
        body = body.model_copy(update={"selectors": ["model:organization/" + TOKEN]})
    with (
        ApiClient(configured, transport=httpx.MockTransport(unexpected)) as api,
        pytest.raises(ClientProtocolError),
    ):
        DurableJobClient(api).submit(cast("Any", command), body, key=key, on_key=keys.append)
    assert sent == keys == []


def test_key_callback_refusal_precedes_the_only_post(configured):
    def forbidden(request):
        pytest.fail("callback refusal transmitted job")

    def abort(key):
        raise KeyboardInterrupt

    with (
        ApiClient(configured, transport=httpx.MockTransport(forbidden)) as api,
        pytest.raises(KeyboardInterrupt),
    ):
        DurableJobClient(api).submit(
            "sync", JobSubmission.model_validate_json(json.dumps(BODY)), on_key=abort
        )


def test_valid_remote_conflict_retains_server_code_and_original_submission_identity(configured):
    sent = []

    def refused(request):
        sent.append(request)
        return _response(
            {"request_id": REQUEST, "code": "HFAPI012", "message": TOKEN, "exit_code": 10},
            status=409,
        )

    with (
        ApiClient(configured, transport=httpx.MockTransport(refused)) as api,
        pytest.raises(RemoteApiError) as caught,
    ):
        DurableJobClient(api).submit(
            "sync", JobSubmission.model_validate_json(json.dumps(BODY)), key="original"
        )
    assert len(sent) == 1
    assert caught.value.code == "HFAPI012"
    assert caught.value.key == "original"
    assert caught.value.route == ROOT + "/syncs"
    assert TOKEN not in str(caught.value)


def test_typed_reads_retain_exact_server_metadata_and_never_post(configured):
    sent = []
    payloads = [
        _read("jobs list", {"jobs": [_header()], "next_cursor": JOB}),
        _read("jobs show", _detail()),
        _read("jobs history", _history()),
        _read("jobs lookup", {"job": _header()}),
    ]

    def respond(request):
        sent.append(request)
        return _response(payloads[len(sent) - 1])

    with ApiClient(configured, transport=httpx.MockTransport(respond)) as api:
        client = DurableJobClient(api)
        page = client.list(limit=1, after=OTHER)
        detail = client.detail(JOB)
        history = client.history(JOB)
        lookup = client.lookup("original")
    assert page.data.next_cursor == JOB
    assert detail.data.intent.managed_repositories == (
        "organization/model-name",
        "organization/other-model",
    )
    assert history.data.events[0].kind == "admitted"
    assert lookup.data.job_id == JOB
    for result, original in zip((page, detail, history, lookup), payloads, strict=True):
        assert result.response.model_dump(mode="json") == original
    assert [request.method for request in sent] == ["GET"] * 4
    assert dict(sent[0].url.params) == {"limit": "1", "after": OTHER}
    assert sent[-1].headers["idempotency-key"] == "original"
    assert sent[-1].url.query == b""


@pytest.mark.parametrize("kind", ["digest", "policy", "target", "identity", "scope", "bootstrap"])
def test_detail_independently_verifies_frozen_specification_and_path_identity(configured, kind):
    detail = _detail()
    if kind == "digest":
        detail["job"]["intent_digest"] = "1" * 64
    elif kind == "policy":
        detail["intent"]["policy"]["maximum_revisions"] = 7
    elif kind == "target":
        detail["intent"]["archive_id"] = OTHER_ARCHIVE
        detail["job"]["intent_digest"] = _digest(detail["intent"])
    elif kind == "identity":
        detail["job"]["job_id"] = OTHER
    elif kind == "scope":
        detail["items"][0]["configuration"]["version"] = 4
    else:
        detail["intent"]["endpoint"] = "https://unapproved.example"
    with (
        ApiClient(
            configured,
            transport=httpx.MockTransport(lambda _request: _response(_read("jobs show", detail))),
        ) as api,
        pytest.raises(ClientProtocolError),
    ):
        DurableJobClient(api).detail(JOB)


@pytest.mark.parametrize(
    "kind",
    [
        "duplicate",
        "limit",
        "cursor",
        "after",
        "outer-cursor",
        "command",
        "archive",
        "schema",
        "credential",
    ],
)
def test_list_refuses_inconsistent_or_unsafe_pages(configured, kind):
    data: dict[str, Any] = {"jobs": [_header()], "next_cursor": None}
    payload = _read("jobs list", data)
    after = None
    if kind == "duplicate":
        data["jobs"].append(_header())
    elif kind == "limit":
        data["jobs"].append(_header(identifier=OTHER))
    elif kind == "cursor":
        data["next_cursor"] = OTHER
    elif kind == "after":
        after = JOB
    elif kind == "outer-cursor":
        payload["next_cursor"] = JOB
    elif kind == "command":
        payload["envelope"]["command"] = "status"
    elif kind == "archive":
        payload["archive_id"] = OTHER_ARCHIVE
    elif kind == "schema":
        payload["schema_version"] = True
    else:
        data["jobs"][0]["principal"] = {
            "authentication_method": "basic",
            "credential_class": "rest-writer",
            "subject": TOKEN,
        }
    with (
        ApiClient(
            configured, transport=httpx.MockTransport(lambda _request: _response(payload))
        ) as api,
        pytest.raises(ClientProtocolError),
    ):
        DurableJobClient(api).list(limit=1, after=after)


@pytest.mark.parametrize("limit", [0, 101, True, 1.0, "1"])
def test_list_limit_is_strict_before_network(configured, limit):
    def forbidden(request):
        pytest.fail("invalid list limit contacted the API")

    with (
        ApiClient(configured, transport=httpx.MockTransport(forbidden)) as api,
        pytest.raises(ClientProtocolError),
    ):
        DurableJobClient(api).list(limit=limit)


@pytest.mark.parametrize("method", ["detail", "history"])
@pytest.mark.parametrize(
    "identifier", ["../status", "x?key=secret", "/api/v1/status", "not-an-id", TOKEN]
)
def test_ids_cannot_select_arbitrary_paths(configured, method, identifier):
    def forbidden(request):
        pytest.fail("invalid job ID contacted the API")

    with (
        ApiClient(configured, transport=httpx.MockTransport(forbidden)) as api,
        pytest.raises(ClientProtocolError),
    ):
        getattr(DurableJobClient(api), method)(identifier)


def test_actual_get_transport_retries_remain_bounded_and_do_not_retry_posts(configured):
    sent, pauses = [], []

    def respond(request):
        sent.append(request)
        if len(sent) < 3:
            raise httpx.ReadError(TOKEN, request=request)
        return _response(_read("jobs list", {"jobs": [], "next_cursor": None}))

    with ApiClient(configured, transport=httpx.MockTransport(respond), sleep=pauses.append) as api:
        assert DurableJobClient(api).list().data.jobs == ()
    assert len(sent) == 3
    assert pauses == [configured.poll_interval] * 2
    assert {request.method for request in sent} == {"GET"}


def test_exhausted_lookup_only_observes_and_does_not_echo_transport_details(configured):
    sent = []

    def unavailable(request):
        sent.append(request)
        raise httpx.ConnectError(TOKEN, request=request)

    with (
        ApiClient(
            configured, transport=httpx.MockTransport(unavailable), sleep=lambda _: None
        ) as api,
        pytest.raises(ClientConnectionError) as caught,
    ):
        DurableJobClient(api).lookup("original")
    assert len(sent) == 3
    assert all(
        request.method == "GET" and request.headers["idempotency-key"] == "original"
        for request in sent
    )
    assert TOKEN not in str(caught.value)


@pytest.mark.parametrize("kind", ["path", "event-identity", "event-order", "duplicate-event"])
def test_history_verifies_job_and_event_identity(configured, kind):
    payload = _history()
    if kind == "path":
        payload["job_id"] = OTHER
        payload["events"][0]["job_id"] = OTHER
    elif kind == "event-identity":
        payload["events"][0]["job_id"] = OTHER
    elif kind == "event-order":
        later = copy.deepcopy(payload["events"][0])
        later["sequence"] = 2
        payload["events"].insert(0, later)
    else:
        payload["events"].append(copy.deepcopy(payload["events"][0]))
    with (
        ApiClient(
            configured,
            transport=httpx.MockTransport(
                lambda _request: _response(_read("jobs history", payload))
            ),
        ) as api,
        pytest.raises(ClientProtocolError),
    ):
        DurableJobClient(api).history(JOB)


def test_expired_history_keeps_compact_terminal_outcome_and_no_replay(configured):
    header = _header(state="succeeded")
    header["history_expired"] = True
    history = {"job_id": JOB, "events": [], "expired": True, "summary": header["terminal"]}
    replies = iter([_read("jobs lookup", {"job": header}), _read("jobs history", history)])
    sent = []

    def respond(request):
        sent.append(request)
        return _response(next(replies))

    with ApiClient(configured, transport=httpx.MockTransport(respond)) as api:
        client = DurableJobClient(api)
        looked = client.lookup("old-key").data
        retained = client.history(JOB).data
        assert looked.terminal is not None
        assert retained.summary is not None
        assert looked.terminal.domain_run_id == RUN
        assert retained.summary.domain_run_id == RUN
    assert [request.method for request in sent] == ["GET", "GET"]


@pytest.mark.parametrize("kind", ["state", "terminal", "sequence", "identity", "expiry"])
def test_observation_cannot_regress_retained_identity_or_terminal_evidence(configured, kind):
    old = _header(state="succeeded")
    old["event_sequence"] = 3
    old["history_expired"] = True
    new = copy.deepcopy(old)
    if kind == "state":
        new["state"] = "queued"
        new["terminal"] = None
    elif kind == "terminal":
        new["terminal"]["result_digest"] = "0" * 64
    elif kind == "sequence":
        new["event_sequence"] = 2
    elif kind == "identity":
        new["intent_digest"] = "0" * 64
    else:
        new["history_expired"] = False
    replies = iter([old, new])
    with ApiClient(
        configured,
        transport=httpx.MockTransport(
            lambda _request: _response(_read("jobs lookup", {"job": next(replies)}))
        ),
    ) as api:
        client = DurableJobClient(api)
        client.lookup("original")
        with pytest.raises(ClientProtocolError):
            client.lookup("original")


def test_failed_metadata_envelope_keeps_its_exact_server_evidence(configured):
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
    with (
        ApiClient(
            configured, transport=httpx.MockTransport(lambda _request: _response(payload))
        ) as api,
        pytest.raises(ClientMetadataError) as caught,
    ):
        DurableJobClient(api).list()
    assert caught.value.envelope.model_dump(mode="json") == payload["envelope"]


@pytest.mark.parametrize(
    "raw", [b'{"schema_version":1,"schema_version":1}', b'{"unfinished":', b"[]"]
)
def test_malformed_http_json_after_post_is_uncertain_once(configured, raw):
    sent = []

    def respond(request):
        sent.append(request)
        return httpx.Response(202, content=raw, headers={"content-type": "application/json"})

    with (
        ApiClient(configured, transport=httpx.MockTransport(respond)) as api,
        pytest.raises(UncertainSubmission),
    ):
        DurableJobClient(api).submit(
            "sync", JobSubmission.model_validate_json(json.dumps(BODY)), key="original"
        )
    assert len(sent) == 1


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_actual_http_response_byte_bound_never_becomes_partial_success(configured, method):
    config = configured.model_copy(update={"max_response_bytes": 1024})
    sent = []

    def respond(request):
        sent.append(request)
        return _response({"oversized": "x" * 4096}, status=202 if method == "POST" else 200)

    with ApiClient(config, transport=httpx.MockTransport(respond)) as api:
        client = DurableJobClient(api)
        body = JobSubmission.model_validate_json(json.dumps(BODY))
        action = (
            client.list if method == "GET" else lambda: client.submit("sync", body, key="original")
        )
        with pytest.raises(UncertainSubmission if method == "POST" else ClientProtocolError):
            action()
    assert len(sent) == 1


def test_client_import_needs_no_server_or_mcp_framework():
    code = """
import importlib.abc
import sys
from typing import Any, cast
class BlockServer(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname.split('.')[0] in {'fastapi','starlette','fastmcp','uvicorn'}:
            raise ImportError('server framework was imported')
sys.meta_path.insert(0, BlockServer())
import hfcache.client_jobs
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=10, check=False
    )
    assert result.returncode == 0, result.stderr


def test_late_known_job_identifier_is_withheld_before_network(configured):
    def forbidden(request):
        pytest.fail("a credential-colliding identifier contacted the API")

    with ApiClient(configured, transport=httpx.MockTransport(forbidden)) as api:
        register_secret(JOB)
        with pytest.raises(ClientProtocolError):
            DurableJobClient(api).detail(JOB)


def test_valid_typed_body_with_known_credential_is_refused_before_key_callback(configured):
    body = JobSubmission.model_validate_json(
        json.dumps(BODY | {"selectors": ["model:organization/" + TOKEN]})
    )
    keys = []

    def forbidden(request):
        pytest.fail("a credential-bearing typed selection contacted the API")

    with (
        ApiClient(configured, transport=httpx.MockTransport(forbidden)) as api,
        pytest.raises(ClientProtocolError),
    ):
        DurableJobClient(api).submit("sync", body, on_key=keys.append)
    assert keys == []


def test_many_whole_library_reads_keep_only_finite_observation_cache(configured):
    batches = iter(
        [
            [_header(identifier=f"{number:032x}") for number in range(1, 101)],
            [_header(identifier=f"{number:032x}") for number in range(101, 201)],
        ]
    )

    def respond(request):
        return _response(_read("jobs list", {"jobs": next(batches), "next_cursor": None}))

    with ApiClient(configured, transport=httpx.MockTransport(respond)) as api:
        client = DurableJobClient(api)
        assert len(client.list().data.jobs) == 100
        assert len(client.list().data.jobs) == 100
        assert len(client._headers) == 128


@pytest.mark.parametrize("changed", [False, True])
def test_history_cannot_erase_or_change_observed_compact_terminal_outcome(configured, changed):
    terminal = _header(state="succeeded")
    history = {"job_id": JOB, "events": [], "expired": True, "summary": None}
    if changed:
        history["summary"] = _header(state="failed")["terminal"]
    replies = iter([_read("jobs lookup", {"job": terminal}), _read("jobs history", history)])
    with ApiClient(
        configured, transport=httpx.MockTransport(lambda _request: _response(next(replies)))
    ) as api:
        client = DurableJobClient(api)
        client.lookup("original")
        with pytest.raises(ClientProtocolError):
            client.history(JOB)


def test_whole_library_basic_attribution_does_not_establish_own_key_lookup(configured):
    header = _header()
    header["principal"] = {
        "authentication_method": "basic",
        "credential_class": "rest-writer",
        "subject": "operator",
    }
    replies = iter(
        [
            _read("jobs list", {"jobs": [header], "next_cursor": None}),
            _read("jobs lookup", {"job": header}),
        ]
    )
    with ApiClient(
        configured, transport=httpx.MockTransport(lambda _request: _response(next(replies)))
    ) as api:
        client = DurableJobClient(api)
        assert client.list().data.jobs[0].principal.subject == "operator"
        with pytest.raises(ClientProtocolError):
            client.lookup("original")


def test_semantically_typed_specification_over_its_own_byte_budget_is_protocol_failure(configured):
    detail = _detail()
    dependencies = ["organization/" + "x" * 88 + f"{number:05d}" for number in range(80000)]
    detail["intent"]["entries"][0]["repository"]["declared_dependencies"] = dependencies
    detail["items"][0]["configuration"]["repository"]["declared_dependencies"] = dependencies
    detail["job"]["intent_digest"] = _digest(detail["intent"])
    config = configured.model_copy(update={"max_response_bytes": 64 * 1024 * 1024})
    with (
        ApiClient(
            config,
            transport=httpx.MockTransport(lambda _request: _response(_read("jobs show", detail))),
        ) as api,
        pytest.raises(ClientProtocolError) as caught,
    ):
        DurableJobClient(api).detail(JOB)
    assert caught.value.problems[0].code == "HFAPI018"
