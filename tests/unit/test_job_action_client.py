"""One transmitted job action remains uncertain until exact authenticated GET (INV-025)."""

import copy
import hashlib
import json
from typing import Any

import httpx
import pytest

from hfcache.client import ApiClient
from hfcache.client_errors import ClientConnectionError, ClientProtocolError, UncertainSubmission
from hfcache.client_jobs import DurableJobClient
from hfcache.job_models import JobSubmission
from tests.fixtures import examples
from tests.unit.test_client_jobs import JOB, ROOT, _accepted, _detail, _header, _read, _response
from tests.unit.test_client_jobs import configured as configured  # noqa: PLC0414 - shared fixture
from tests.unit.test_job_observation_client import progress_body, terminal_fixture

ACTION = "f" * 32
KEY = "owned-action-key"


def cancel_read(*, state="cancel_requested", command="jobs cancel", job_id=JOB):
    header = _header(state=state)
    header["job_id"] = job_id
    return _read(command, {"schema_version": 1, "action_id": ACTION, "job": header})


def test_cancel_posts_closed_identity_once_and_exact_lookup_recovers(configured):
    calls = []

    def reply(request):
        calls.append(request)
        if request.method == "POST":
            assert request.url.path == "/management" + ROOT + "/cancellations"
            assert json.loads(request.content) == {
                "schema_version": 1,
                "namespace": "jobs-v1",
                "job_id": JOB,
            }
            return _response(cancel_read())
        assert request.url.path == "/management" + ROOT + "/cancellations/keys"
        return _response(cancel_read(command="jobs cancellation lookup", state="cancelled"))

    with ApiClient(configured, transport=httpx.MockTransport(reply)) as api:
        client = DurableJobClient(api)
        result = client.cancel(JOB, key=KEY)
        assert result.key == KEY
        assert result.read.data.job.state.value == "cancel_requested"
        observed = client.cancellation_by_key(KEY)
        assert observed.data.action_id == ACTION
        assert observed.data.job.state.value == "cancelled"
    assert [request.method for request in calls] == ["POST", "GET"]
    assert all(request.headers["Idempotency-Key"] == KEY for request in calls)


@pytest.mark.parametrize("status", [201, 202])
def test_cancel_unexpected_success_status_is_uncertain_and_recovery_only_gets(configured, status):
    calls = []

    def reply(request):
        calls.append(request)
        return (
            _response(cancel_read(), status=status)
            if request.method == "POST"
            else _response(cancel_read(command="jobs cancellation lookup"))
        )

    with ApiClient(configured, transport=httpx.MockTransport(reply)) as api:
        client = DurableJobClient(api)
        with pytest.raises(UncertainSubmission) as caught:
            client.cancel(JOB, key=KEY)
        assert caught.value.key == KEY
        assert caught.value.route == ROOT + "/cancellations"
        assert client.cancellation_by_key(KEY).data.action_id == ACTION
    assert [request.method for request in calls] == ["POST", "GET"]


@pytest.mark.parametrize("fault", ["lost", "foreign", "malformed"])
def test_cancel_lost_or_unusable_ack_is_never_replayed(configured, fault):
    calls = []

    def reply(request):
        calls.append(request)
        if fault == "lost":
            msg = "owned response dropped"
            raise httpx.ReadError(msg, request=request)
        body = cancel_read(job_id="a" * 32) if fault == "foreign" else {"schema_version": 99}
        return _response(body)

    with (
        ApiClient(configured, transport=httpx.MockTransport(reply)) as api,
        pytest.raises(UncertainSubmission) as caught,
    ):
        DurableJobClient(api).cancel(JOB, key=KEY)
    assert caught.value.key == KEY
    assert len(calls) == 1


def test_normal_keyed_post_200_remains_uncertain(configured):
    calls = []
    with (
        ApiClient(
            configured,
            transport=httpx.MockTransport(
                lambda request: calls.append(request) or _response(_accepted())
            ),
        ) as api,
        pytest.raises(UncertainSubmission),
    ):
        api._exchange("POST", "/api/v1/syncs", body={}, key=KEY)
    assert len(calls) == 1


def test_retry_uses_only_original_job_identity_and_returns_a_distinct_child(configured):
    child = "a" * 32
    accepted = _accepted()
    accepted["job"]["job_id"] = child
    accepted["links"] = {
        "status": "/management" + ROOT + "/" + child,
        "history": "/management" + ROOT + "/" + child + "/history",
    }
    calls = []

    def reply(request):
        calls.append(request)
        if request.method == "POST":
            assert json.loads(request.content) == {
                "schema_version": 1,
                "namespace": "jobs-v1",
                "source_job_id": JOB,
            }
            return _response(
                accepted, status=202, headers={"Location": accepted["links"]["status"]}
            )
        return _response(_read("jobs retry lookup", {"job": accepted["job"]}))

    with ApiClient(configured, transport=httpx.MockTransport(reply)) as api:
        client = DurableJobClient(api)
        assert client.retry_failed(JOB, key=KEY).acceptance.job.job_id == child
        assert client.retry_by_key(KEY).data.job_id == child
    assert [request.method for request in calls] == ["POST", "GET"]
    assert [request.url.path for request in calls] == [
        "/management" + ROOT + "/retries",
        "/management" + ROOT + "/retries/keys",
    ]


@pytest.mark.parametrize("fault", ["replacement", "command", "principal"])
def test_retry_lookup_cannot_retarget_a_known_key_or_claim_foreign_admission(configured, fault):
    first, changed = _header(identifier="a" * 32), _header(identifier="a" * 32)
    if fault == "replacement":
        changed["job_id"] = "b" * 32
    elif fault == "command":
        changed = _header(identifier="a" * 32, command="plan")
    else:
        changed["principal"].update(
            credential_class="rest-reader", subject="credential-class:rest-reader"
        )
    replies = iter([first, changed])
    calls = []

    def reply(request):
        calls.append(request)
        return _response(_read("jobs retry lookup", {"job": next(replies)}))

    with ApiClient(configured, transport=httpx.MockTransport(reply)) as api:
        client = DurableJobClient(api)
        assert client.retry_by_key(KEY).data.job_id == first["job_id"]
        with pytest.raises(ClientProtocolError):
            client.retry_by_key(KEY)
    assert [request.method for request in calls] == ["GET", "GET"]


@pytest.mark.parametrize("job_id", ["../job", "A" * 32, "", JOB + "\n"])
def test_invalid_action_identity_sends_nothing(configured, job_id):
    calls = []

    def refused(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        pytest.fail("Invalid local identity reached HTTP")

    with ApiClient(configured, transport=httpx.MockTransport(refused)) as api:
        client = DurableJobClient(api)
        for action in (client.cancel, client.retry_failed):
            with pytest.raises(ClientProtocolError):
                action(job_id, key=KEY)
    assert calls == []


def aggregate_body(snapshot, *, availability="whole_job") -> dict[str, Any]:
    """Independent public aggregate fixture; no DAO/SQL projection is invoked."""
    terminal, attempt = snapshot["job"]["terminal"], snapshot["attempt"]
    original = availability in {"whole_job", "partial_only"}
    return {
        "schema_version": 1,
        "job_id": snapshot["job"]["job_id"],
        "retry_of": None,
        "command": snapshot["job"]["command"],
        "state": snapshot["job"]["state"],
        "completed_at": terminal["completed_at"] if terminal is not None else None,
        "original_availability": availability,
        "items": [
            {
                "ordinal": item["ordinal"],
                "state": item["state"],
                "commit_sha": item["commit_sha"],
                "publication_id": None,
                "attempt_id": attempt["attempt_id"] if attempt is not None and original else None,
                "source": "original_attempt" if original else "no_publication",
                "evidence_digest": "9" * 64,
            }
            for item in snapshot["items"]
        ],
        "attempts": []
        if attempt is None
        else [
            {
                "attempt_id": attempt["attempt_id"],
                "attempt_number": 1,
                "execution_id": attempt["execution_id"],
                "epoch": attempt["epoch"],
                "domain_run_id": attempt["domain_run_id"],
                "config_fingerprint": attempt["config_fingerprint"],
                "state": attempt["state"],
                "work": {
                    "schema_version": 1,
                    "command": snapshot["job"]["command"],
                    "selected_ordinals": list(range(len(snapshot["items"])))
                    if snapshot["job"]["command"] == "sync"
                    else None,
                },
                "original_result_digest": terminal["result_digest"]
                if original and terminal is not None
                else None,
                "report": terminal["report"] if original and terminal is not None else None,
            }
        ],
        "reconciliation_digest": None,
    }


def compact_cancelled():
    snapshot = progress_body(state="cancelled")
    for item in snapshot["items"]:
        item["state"] = "cancelled"
    snapshot["attempt"] = None
    snapshot["execution_id"] = None
    return snapshot, aggregate_body(snapshot, availability="not_produced")


def test_terminal_observer_accepts_cancel_before_any_attempt_without_original_get(configured):
    snapshot, outcome = compact_cancelled()
    calls, observed = [], []

    def reply(request):
        calls.append(request)
        assert request.method == "GET"
        if request.url.path.endswith("/progress"):
            return _response(_read("jobs progress", snapshot))
        assert request.url.path.endswith("/outcome")
        return _response(_read("jobs outcome", outcome))

    with ApiClient(configured, transport=httpx.MockTransport(reply)) as api:
        result = DurableJobClient(api).observe_terminal(JOB, on_outcome=observed.append)
    assert result.original is None
    assert result.outcome.data.state.value == "cancelled"
    assert result.outcome.data.attempts == ()
    assert observed == [result.outcome.data]
    assert [request.url.path.rsplit("/", 1)[1] for request in calls] == ["progress", "outcome"]


def test_terminal_observer_keeps_the_original_failed_envelope_and_one_deadline(configured):
    snapshot, original = terminal_fixture("plan")
    outcome = aggregate_body(snapshot)
    calls = []

    def reply(request):
        calls.append(request)
        if request.url.path.endswith("/progress"):
            return _response(_read("jobs progress", snapshot))
        if request.url.path.endswith("/outcome"):
            return _response(_read("jobs outcome", outcome))
        assert request.url.path.endswith("/result")
        return _response(original)

    with ApiClient(configured, transport=httpx.MockTransport(reply)) as api:
        result = DurableJobClient(api).observe_terminal(JOB)
    assert result.original is not None
    assert result.original.data.model_dump(mode="json") == original["envelope"]
    assert result.original.data.exit_code == 10
    assert all(request.method == "GET" for request in calls)


@pytest.mark.parametrize("fault", ["job", "command", "time", "pin", "reconciliation"])
def test_outcome_must_agree_with_known_terminal_identity_and_pins(configured, fault):
    snapshot, value = compact_cancelled()
    if fault == "job":
        value["job_id"] = "b" * 32
    elif fault == "command":
        value["command"] = "plan"
        value["items"] = []
    elif fault == "time":
        value["completed_at"] = "2026-11-11T18:01:00.000000Z"
    elif fault == "reconciliation":
        value["reconciliation_digest"] = "e" * 64
    else:
        snapshot["items"][0]["commit_sha"] = "c" * 40
        value["items"][0]["commit_sha"] = "d" * 40

    def reply(request):
        return _response(
            _read("jobs progress", snapshot)
            if request.url.path.endswith("/progress")
            else _read("jobs outcome", value)
        )

    with (
        ApiClient(configured, transport=httpx.MockTransport(reply)) as api,
        pytest.raises(ClientProtocolError),
    ):
        DurableJobClient(api).outcome(JOB)


@pytest.mark.parametrize("foreign_fingerprint", [False, True])
def test_partial_attempt_original_uses_its_own_fingerprint_not_the_latest_attempt(
    configured, foreign_fingerprint
):
    snapshot, original = terminal_fixture("plan")
    outcome = aggregate_body(snapshot, availability="partial_only")
    earlier = copy.deepcopy(outcome["attempts"][0])
    earlier_id = earlier["attempt_id"]
    assert isinstance(earlier_id, str)
    latest = copy.deepcopy(earlier)
    latest.update(
        attempt_id="1" * 32,
        attempt_number=2,
        epoch=2,
        domain_run_id="2" * 32,
        config_fingerprint="3" * 64,
        original_result_digest=None,
        report=None,
        state="stopped",
    )
    outcome["state"] = "cancelled"
    outcome["attempts"].append(latest)
    snapshot["job"]["state"] = "cancelled"
    snapshot["job"]["terminal"].update(
        state="cancelled", domain_run_id=None, exit_code=None, result_digest=None, report=None
    )
    snapshot["attempt"].update(
        attempt_id=latest["attempt_id"],
        state="stopped",
        epoch=2,
        domain_run_id=latest["domain_run_id"],
        config_fingerprint=latest["config_fingerprint"],
    )
    detail = _detail(command="plan")
    detail["job"] = copy.deepcopy(snapshot["job"])
    if foreign_fingerprint:
        original["config_fingerprint"] = latest["config_fingerprint"]
    calls = []

    def reply(request):
        calls.append(request)
        suffix = request.url.path.rsplit("/", 1)[-1]
        if suffix == "progress":
            return _response(_read("jobs progress", snapshot))
        if suffix == "outcome":
            return _response(_read("jobs outcome", outcome))
        if suffix == JOB:
            return _response(_read("jobs show", detail))
        assert request.url.path.endswith("/attempts/" + earlier_id + "/result")
        return _response(original)

    with ApiClient(configured, transport=httpx.MockTransport(reply)) as api:
        client = DurableJobClient(api)
        if foreign_fingerprint:
            with pytest.raises(ClientProtocolError):
                client.attempt_result(JOB, earlier_id)
        else:
            result = client.attempt_result(JOB, earlier_id)
            assert result.data.model_dump(mode="json") == original["envelope"]
            assert result.data.exit_code == 10
    assert all(request.method == "GET" for request in calls)


def test_terminal_aggregate_and_original_reads_share_the_observation_deadline(configured):
    snapshot, original = terminal_fixture("plan")
    clock, calls = [0.0], []

    def reply(request):
        calls.append(request)
        clock[0] += 0.6
        if request.url.path.endswith("/progress"):
            return _response(_read("jobs progress", snapshot))
        if request.url.path.endswith("/outcome"):
            return _response(_read("jobs outcome", aggregate_body(snapshot)))
        return _response(original)

    with ApiClient(
        configured, transport=httpx.MockTransport(reply), monotonic=lambda: clock[0]
    ) as api:
        client = DurableJobClient(api)
        with pytest.raises(ClientConnectionError) as caught:
            client.observe_terminal(JOB, timeout=1)
    assert vars(caught.value)["job_id"] == JOB
    assert [request.url.path.rsplit("/", 1)[-1] for request in calls] == ["progress", "outcome"]


@pytest.mark.parametrize("normal", [False, True])
@pytest.mark.parametrize("matching", [False, True])
def test_outcome_lineage_agrees_with_the_known_admission(configured, normal, matching):
    source = "b" * 32
    snapshot, outcome = compact_cancelled()
    expected = None if normal else source
    outcome["retry_of"] = expected if matching else (source if normal else None)

    def reply(request):
        if request.method == "POST":
            accepted = _accepted()
            return _response(
                accepted, status=202, headers={"Location": accepted["links"]["status"]}
            )
        return _response(
            _read(
                "jobs progress" if request.url.path.endswith("/progress") else "jobs outcome",
                snapshot if request.url.path.endswith("/progress") else outcome,
            )
        )

    with ApiClient(configured, transport=httpx.MockTransport(reply)) as api:
        client = DurableJobClient(api)
        if normal:
            client.submit("sync", JobSubmission(schema_version=1, namespace="jobs-v1"), key=KEY)
        else:
            client.retry_failed(source, key=KEY)
        if matching:
            assert client.outcome(JOB).data.retry_of == expected
        else:
            with pytest.raises(ClientProtocolError):
                client.outcome(JOB)


@pytest.mark.parametrize("foreign_scope", [False, True])
def test_failed_revision_attempt_preserves_missing_target_evidence_without_broadening_scope(
    configured, foreign_scope
):
    snapshot, original = terminal_fixture("verify")
    envelope = original["envelope"]
    report = examples.verification_report().model_dump(mode="json")
    report.update(
        archive_id=snapshot["archive_id"],
        config_fingerprint=snapshot["attempt"]["config_fingerprint"],
        run_id=envelope["run_id"],
        command="verify --revision",
        mode="revision",
        started_at=envelope["started_at"],
        completed_at=envelope["completed_at"],
    )
    report["scope"].update(repositories=2 if foreign_scope else 0, revisions=0)
    report["findings"][0].update(
        commit_sha=None, kind="ref_invalid", publication_id=None, path=None
    )
    envelope.update(exit_code=report["exit_code"], data=report)
    envelope["errors"][0]["code"] = "HFVER001"
    snapshot["job"]["terminal"].update(
        exit_code=envelope["exit_code"],
        result_digest=hashlib.sha256(
            json.dumps(
                envelope,
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
        ).hexdigest(),
    )
    outcome = aggregate_body(snapshot)
    detail = _detail(command="verify")
    detail["job"] = copy.deepcopy(snapshot["job"])

    def reply(request):
        suffix = request.url.path.rsplit("/", 1)[-1]
        if suffix == "progress":
            return _response(_read("jobs progress", snapshot))
        if suffix == "outcome":
            return _response(_read("jobs outcome", outcome))
        if suffix == JOB:
            return _response(_read("jobs show", detail))
        return _response(original)

    with ApiClient(configured, transport=httpx.MockTransport(reply)) as api:
        client = DurableJobClient(api)
        attempt_id = snapshot["attempt"]["attempt_id"]
        if foreign_scope:
            with pytest.raises(ClientProtocolError):
                client.attempt_result(JOB, attempt_id)
        else:
            assert client.attempt_result(JOB, attempt_id).data.model_dump(mode="json") == envelope
