"""Real TCP/SQLite observation authentication, replay and released read leases (INV-025)."""

import asyncio
import json

import httpx
import pytest

from hfcache.api.job_streams import JobStreamLimits
from hfcache.job_observation_models import JobEventCursor
from tests.intent_fixtures import create_app
from tests.unit.test_durable_jobs_api import (
    BODY,
    MCP_TOKEN,
    READER_TOKEN,
    ROOT,
    _headers,
    _tcp,
)
from tests.unit.test_durable_jobs_api import (
    account as account,  # noqa: PLC0414 - register shared fixtures
)
from tests.unit.test_durable_jobs_api import (
    authority as authority,  # noqa: PLC0414 - register shared fixtures
)
from tests.unit.test_durable_jobs_api import (
    library_configured as library_configured,  # noqa: PLC0414 - register shared fixtures
)


def _app(remote, prefix="", **limits):
    server = remote.server.model_copy(
        update={"listener": remote.server.listener.model_copy(update={"root_path": prefix})}
    )
    application = create_app(
        server,
        instance_lock_path=server.state_directory.parent / "observation-daemon.lock",
        library_state=remote.library,
        job_state=remote.jobs,
        job_stream_limits=JobStreamLimits(
            duration_seconds=0.2,
            send_seconds=0.1,
            poll_seconds=0.02,
            comment_seconds=0.04,
            **limits,
        ),
    )
    return server, application


def _frames(body):
    records = []
    for frame in body.split("\n\n"):
        if not frame or frame.startswith(":"):
            continue
        fields = dict(line.split(": ", 1) for line in frame.splitlines())
        records.append((fields["event"], fields.get("id"), json.loads(fields["data"])))
    return records


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_tcp_reader_and_basic_reconnect_share_exact_events_and_no_pinned_sql(authority, prefix):  # noqa: PLR0915 - one owned TCP reconnect and lease journey
    server, app = _app(authority, prefix)

    async def journey(address):
        async with httpx.AsyncClient(base_url=address + prefix, timeout=3) as client:
            admitted = await client.post(
                ROOT + "/syncs",
                json=BODY,
                headers=_headers(authority.token) | {"Idempotency-Key": "owned-observation"},
            )
            assert admitted.status_code == 202
            identifier = admitted.json()["job"]["job_id"]
            base = ROOT + "/" + identifier
            reader = _headers(READER_TOKEN)
            progress = await client.get(base + "/progress", headers=reader)
            assert progress.status_code == 200
            observed = progress.json()["envelope"]
            assert observed["command"] == "jobs progress"
            assert observed["data"]["job"]["job_id"] == identifier
            assert observed["data"]["measurements"] == []
            assert observed["data"]["execution_id"] is None
            basic = await client.get(base + "/progress", headers=authority.basic)
            assert basic.status_code == 200
            assert basic.json()["envelope"]["data"]["job"] == observed["data"]["job"]
            page = await client.get(
                base + "/events", params={"after": "0", "epoch": "unclaimed"}, headers=reader
            )
            assert page.status_code == 200
            assert page.json()["envelope"]["data"]["resync"] is None
            assert [event["kind"] for event in page.json()["envelope"]["data"]["events"]] == [
                "admitted"
            ]
            replay = await client.get(
                base + "/events/stream",
                headers=reader
                | {
                    "Last-Event-ID": str(JobEventCursor(identifier, None, 0)),
                },
            )
            assert replay.status_code == 200
            assert replay.headers["cache-control"] == "no-store"
            assert replay.headers["x-content-type-options"] == "nosniff"
            frames = _frames(replay.text)
            jobs = [(cursor, value) for kind, cursor, value in frames if kind == "job"]
            assert jobs == [
                (
                    str(JobEventCursor(identifier, None, 1)),
                    page.json()["envelope"]["data"]["events"][0],
                )
            ]
            assert all(cursor is None for kind, cursor, _ in frames if kind != "job")
            async with client.stream("GET", base + "/events/stream", headers=reader) as stream:
                assert stream.status_code == 200
                iterator = stream.aiter_lines()
                assert await anext(iterator) == "event: snapshot"
                # The connection remains open while independent SQL and HTTP work commits.
                for _ in range(20):
                    if (
                        app.state.pool.inflight == 0
                        and authority.library.index.metrics()["active_readers"] == 0
                    ):
                        break
                    await asyncio.sleep(0.005)
                assert app.state.job_streams.active == 1
                assert app.state.pool.inflight == 0
                assert authority.library.index.metrics()["active_readers"] == 0
                second = await client.post(
                    ROOT + "/plans",
                    json=BODY,
                    headers=reader
                    | {
                        "Idempotency-Key": "independent-plan-during-open-stream",
                    },
                )
                assert second.status_code == 202
                assert second.json()["job"]["job_id"] != identifier
                await stream.aclose()
            for _ in range(40):
                if app.state.job_streams.active == 0:
                    break
                await asyncio.sleep(0.01)
            assert app.state.job_streams.active == 0
            assert not app.state.job_streams.tasks
            pending = await client.get(base + "/result", headers=reader)
            assert pending.status_code == 409
            assert pending.json()["code"] == "HFAPI015"

    asyncio.run(_tcp(server, app, journey))
    assert app.state.job_streams is None


@pytest.mark.parametrize("prefix", ["", "/management"])
def test_tcp_stream_epoch_resync_and_cursor_errors_are_explicit(authority, prefix):
    server, app = _app(authority, prefix)

    async def journey(address):
        async with httpx.AsyncClient(base_url=address + prefix, timeout=3) as client:
            accepted = await client.post(
                ROOT + "/syncs",
                json=BODY,
                headers=_headers(authority.token)
                | {
                    "Idempotency-Key": "cursor-boundary",
                },
            )
            identifier = accepted.json()["job"]["job_id"]
            base = ROOT + "/" + identifier
            headers = _headers(READER_TOKEN)
            changed = await client.get(
                base + "/events", params={"after": "1", "epoch": "e" * 32}, headers=headers
            )
            assert changed.status_code == 200
            assert changed.json()["envelope"]["data"]["resync"] == "epoch_changed"
            assert changed.json()["envelope"]["data"]["events"] == []
            stream = await client.get(
                base + "/events/stream",
                headers=headers
                | {
                    "Last-Event-ID": str(JobEventCursor(identifier, "e" * 32, 1)),
                },
            )
            frames = _frames(stream.text)
            assert [kind for kind, _, _ in frames] == ["snapshot", "resync"]
            assert all(cursor is None for _, cursor, _ in frames)
            assert frames[-1][2]["resync"] == "epoch_changed"
            for cursor in [
                "invalid",
                str(JobEventCursor("f" * 32, None, 1)),
                str(JobEventCursor(identifier, None, 2)),
            ]:
                response = await client.get(
                    base + "/events/stream", headers=headers | {"Last-Event-ID": cursor}
                )
                assert response.status_code == 422
                assert response.json()["code"] == "HFAPI006"
            for query in [
                {"after": "2"},
                {"after": "01"},
                {"after": "9007199254740992"},
                {"limit": "101"},
                {"epoch": "wrong"},
            ]:
                response = await client.get(base + "/events", params=query, headers=headers)
                assert response.status_code == 422
            conflict = await client.get(
                base + "/events/stream",
                params={"after": "0"},
                headers=headers
                | {
                    "Last-Event-ID": str(JobEventCursor(identifier, None, 1)),
                },
            )
            assert conflict.status_code == 422

    asyncio.run(_tcp(server, app, journey))


@pytest.mark.parametrize("token", [None, MCP_TOKEN])
def test_observation_authentication_precedes_paths_queries_and_database_work(
    authority, monkeypatch, token
):
    server, app = _app(authority)

    def forbidden(*_args, **_kwargs):
        pytest.fail("unauthenticated or MCP credential reached job observation work")

    monkeypatch.setattr(authority.jobs, "progress_snapshot", forbidden)
    monkeypatch.setattr(authority.jobs, "events_after", forbidden)
    monkeypatch.setattr(authority.jobs, "result", forbidden)

    async def journey(address):
        async with httpx.AsyncClient(base_url=address, timeout=3) as client:
            for suffix in ["progress", "events", "events/stream", "result"]:
                response = await client.get(
                    ROOT + "/invalid-id/" + suffix,
                    params={"unexpected": "1"},
                    headers={} if token is None else _headers(token),
                )
                assert response.status_code == 401
                assert response.json()["code"] == "HFAPI001"
            assert app.state.pool.inflight == 0

    asyncio.run(_tcp(server, app, journey))
