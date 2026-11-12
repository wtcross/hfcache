"""Schedule CAS transmission is bounded and never grants bearer administration."""

import copy
import json

import httpx
import pytest

from hfcache.client import ApiClient
from hfcache.client_errors import ClientConnectionError, ClientProtocolError
from hfcache.client_jobs import DurableJobClient
from hfcache.job_schedule_models import SaveSchedule
from tests.unit.test_client_jobs import JOB, TIME, _read, _response
from tests.unit.test_client_jobs import configured as configured  # noqa: PLC0414 - shared fixture


def schedule_body(*, version=1, deleted=False):
    return {
        "schema_version": 1,
        "schedule_id": JOB,
        "version": version,
        "principal": {
            "authentication_method": "basic",
            "credential_class": "rest-writer",
            "subject": "owned-admin",
        },
        "created_at": TIME,
        "updated_at": TIME,
        "definition": {
            "schema_version": 1,
            "command": "sync",
            "request": {"schema_version": 1, "namespace": "jobs-v1", "selectors": []},
            "calendar": {
                "cadence": "daily",
                "local_time": "04:20",
                "weekdays": [],
                "timezone": "Etc/UTC",
                "gap_policy": "skip",
                "fold_policy": "first",
                "misfire_policy": "skip",
            },
            "enabled": False,
            "paused": True,
        },
        "imported": None,
        "deleted": deleted,
        "consumed_through": TIME,
    }


def save_request():
    return SaveSchedule.model_validate_json(
        json.dumps(
            {
                "schema_version": 1,
                "expected_version": 0,
                "definition": schedule_body()["definition"],
            }
        )
    )


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_schedule_cas_lost_ack_retains_resource_version_and_get_never_replays(configured, method):
    calls = []

    def reply(request):
        calls.append(request)
        if request.method != "GET":
            assert request.method == method
            if method == "PUT":
                assert json.loads(request.content)["expected_version"] == 0
            else:
                assert request.content == b""
                assert request.url.params["expected_version"] == "1"
            message = "owned CAS acknowledgement lost"
            raise httpx.ReadError(message, request=request)
        return _response(_read("schedules show", schedule_body(version=2, deleted=True)))

    with ApiClient(configured, transport=httpx.MockTransport(reply)) as api:
        client = DurableJobClient(api)
        action = (
            (lambda: client.save_schedule(JOB, save_request()))
            if method == "PUT"
            else (lambda: client.delete_schedule(JOB, expected_version=1))
        )
        with pytest.raises(ClientConnectionError) as caught:
            action()
        assert vars(caught.value)["schedule_id"] == JOB
        assert vars(caught.value)["expected_version"] == (0 if method == "PUT" else 1)
        assert client.schedule(JOB).data.deleted
    assert [request.method for request in calls] == [method, "GET"]
    assert all("Bearer " in request.headers["Authorization"] for request in calls)


@pytest.mark.parametrize("fault", ["version", "id", "definition", "tombstone"])
def test_schedule_write_rejects_a_foreign_or_different_cas_result(configured, fault):
    result = copy.deepcopy(schedule_body())
    if fault == "version":
        result["version"] = 2
    elif fault == "id":
        result["schedule_id"] = "f" * 32
    elif fault == "definition":
        result["definition"]["calendar"]["local_time"] = "05:20"
    else:
        result["deleted"] = True
    calls = []
    with (
        ApiClient(
            configured,
            transport=httpx.MockTransport(
                lambda request: calls.append(request) or _response(_read("schedules save", result))
            ),
        ) as api,
        pytest.raises(ClientProtocolError) as caught,
    ):
        DurableJobClient(api).save_schedule(JOB, save_request())
    assert vars(caught.value)["schedule_id"] == JOB
    assert vars(caught.value)["expected_version"] == 0
    assert len(calls) == 1


def test_schedule_invalid_version_or_id_never_transmits(configured):
    calls = []

    def refused(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        pytest.fail("Invalid local schedule version reached HTTP")

    with ApiClient(configured, transport=httpx.MockTransport(refused)) as api:
        client = DurableJobClient(api)
        for version in [True, 0, -1, 9007199254740992]:
            with pytest.raises(ClientProtocolError):
                client.delete_schedule(JOB, expected_version=version)
        with pytest.raises(ClientProtocolError):
            client.save_schedule(JOB + "\n", save_request())
    assert calls == []
