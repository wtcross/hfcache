"""Actual TCP action acknowledgement, authority and compact cancellation (INV-025)."""

import asyncio

import httpx
import pytest

from hfcache.client_errors import UncertainSubmission
from hfcache.client_jobs import DurableJobClient
from hfcache.job_identity import JobCommand
from hfcache.job_models import JobSubmission
from tests.unit.test_durable_jobs_api import (
    BODY,
    MCP_TOKEN,
    READER_TOKEN,
    ROOT,
    WRITER,
    _application,
    _client,
    _headers,
    _tcp,
)
from tests.unit.test_durable_jobs_api import account as account  # noqa: PLC0414 - register fixture
from tests.unit.test_durable_jobs_api import (
    authority as authority,  # noqa: PLC0414 - register fixture
)
from tests.unit.test_durable_jobs_api import (
    library_configured as library_configured,  # noqa: PLC0414 - register fixture
)


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_tcp_cancel_before_attempt_lost_ack_is_found_by_a_fresh_get_only_client(authority, prefix):
    settings, app = _application(authority, prefix=prefix)
    job = authority.jobs.admit(
        JobCommand.SYNC, JobSubmission.model_validate(BODY), WRITER, "owned-cancel-source"
    ).job
    requests, dropped = [], []

    async def lose_ack(scope, receive, send):
        selected = (
            scope["type"] == "http"
            and scope["method"] == "POST"
            and scope["path"].endswith(ROOT + "/cancellations")
        )
        if scope["type"] == "http":
            requests.append((scope["method"], scope["path"]))
        dropping = False

        async def observed(message):
            nonlocal dropping
            if (
                selected
                and not dropped
                and message["type"] == "http.response.start"
                and message["status"] == 200
            ):
                assert authority.jobs.get(job.job_id).job.state.value == "cancelled"
                dropped.append(True)
                dropping = True
            if not dropping or message["type"] == "http.response.start":
                await send(message)

        await app(scope, receive, observed)

    async def journey(address):
        def cancel_and_reconnect():
            with (
                _client(authority.server, address + prefix) as api,
                pytest.raises(UncertainSubmission) as caught,
            ):
                DurableJobClient(api).cancel(job.job_id, key="owned-cancel-ack")
            assert caught.value.key == "owned-cancel-ack"
            assert caught.value.route == ROOT + "/cancellations"
            assert sum(method == "POST" for method, _ in requests) == 1
            with _client(authority.server, address + prefix) as api:
                fresh = DurableJobClient(api)
                accepted = fresh.cancellation_by_key("owned-cancel-ack").data
                assert accepted.job.job_id == job.job_id
                assert accepted.job.state.value == "cancelled"
                outcome = fresh.observe_terminal(job.job_id)
                assert outcome.original is None
                assert outcome.outcome.data.state.value == "cancelled"
                assert outcome.outcome.data.original_availability == "not_produced"
                assert outcome.outcome.data.attempts == ()
                assert fresh.detail(job.job_id).data.intent == authority.jobs.get(job.job_id).intent
            assert sum(method == "POST" for method, _ in requests) == 1

        await asyncio.to_thread(cancel_and_reconnect)

    asyncio.run(_tcp(settings, lose_ack, journey))
    assert dropped == [True]
    assert len(authority.jobs.list().jobs) == 1


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_tcp_control_keys_are_principal_scoped_and_duplicate_cancellation_has_one_transition(
    authority, prefix
):
    settings, app = _application(authority, prefix=prefix)

    async def journey(address):
        async with httpx.AsyncClient(
            base_url=address + prefix, trust_env=False, timeout=3
        ) as client:
            admitted = await client.post(
                ROOT + "/syncs",
                json=BODY,
                headers=_headers(authority.token) | {"Idempotency-Key": "owned-action-source"},
            )
            job_id = admitted.json()["job"]["job_id"]
            body = {"schema_version": 1, "namespace": "jobs-v1", "job_id": job_id}
            headers = _headers(authority.token) | {"Idempotency-Key": "owned-cancel-key"}
            cancelled = await client.post(ROOT + "/cancellations", json=body, headers=headers)
            assert cancelled.status_code == 200, cancelled.text
            first = cancelled.json()["envelope"]["data"]
            sequence = first["job"]["event_sequence"]
            duplicate = await client.post(ROOT + "/cancellations", json=body, headers=headers)
            assert duplicate.status_code == 200
            assert duplicate.json()["envelope"]["data"] == first
            conflict = await client.post(
                ROOT + "/cancellations", json=body | {"job_id": "f" * 32}, headers=headers
            )
            assert conflict.status_code == 409, conflict.text
            assert conflict.json()["code"] == "HFAPI012"
            reader = await client.get(
                ROOT + "/cancellations/keys",
                headers=_headers(READER_TOKEN) | {"Idempotency-Key": "owned-cancel-key"},
            )
            assert reader.status_code == 404
            original = await client.get(
                ROOT + "/" + job_id + "/progress", headers=_headers(READER_TOKEN)
            )
            assert original.json()["envelope"]["data"]["job"]["event_sequence"] == sequence
            result = await client.get(
                ROOT + "/" + job_id + "/result", headers=_headers(READER_TOKEN)
            )
            assert result.status_code == 409
            assert result.json()["code"] == "HFAPI015"
            assert original.headers["cache-control"] == "no-store"

    asyncio.run(_tcp(settings, app, journey))


@pytest.mark.parametrize("action", ["cancellations", "retries"])
def test_tcp_action_authorization_and_closed_body_precede_sql_changes(authority, action):
    settings, app = _application(authority)

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, trust_env=False, timeout=3) as client:
            for token, expected_status in [(READER_TOKEN, 403), (MCP_TOKEN, 401)]:
                denied = await client.post(
                    ROOT + "/" + action,
                    content=b"{invalid",
                    headers=_headers(token)
                    | {"Content-Type": "application/json", "Idempotency-Key": "owned-denied"},
                )
                assert denied.status_code == expected_status
            malformed = await client.post(
                ROOT + "/" + action,
                json={
                    "schema_version": 1,
                    "namespace": "jobs-v1",
                    "job_id" if action == "cancellations" else "source_job_id": "f" * 32,
                    "revision": "new-head",
                },
                headers=_headers(authority.token) | {"Idempotency-Key": "owned-invalid-scope"},
            )
            assert malformed.status_code == 422
            assert not authority.jobs.list().jobs

    asyncio.run(_tcp(settings, app, journey))
