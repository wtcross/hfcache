"""Owned ASGI send/disconnect boundaries for finite durable job streams (INV-025)."""

import asyncio
import json
from dataclasses import replace
from typing import Any

import pytest

from hfcache.api.job_streams import (
    JobStreamLimits,
    JobStreamResponse,
    JobStreams,
    prepare_job_round,
)
from hfcache.errors import OperationError, RequestError, SafetyError
from hfcache.job_models import JobEvent
from hfcache.job_observation_models import JobEventCursor, JobEventPage, JobProgressSnapshot
from hfcache.redaction import register_secret
from tests.unit.test_client_jobs import ARCHIVE, JOB, RUN, TIME, _header, _history


def snapshot_body() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "archive_id": ARCHIVE,
        "execution_id": None,
        "observed_at": TIME,
        "job": _header(),
        "items": [
            {
                "ordinal": 0,
                "repository_type": "model",
                "repository_id": "organization/model-name",
                "configuration_version": 2,
                "state": "queued",
                "commit_sha": None,
            }
        ],
        "attempt": None,
        "measurements": [],
        "pruned_through": 0,
    }


def snapshot(values=None):
    return JobProgressSnapshot.model_validate_json(json.dumps(values or snapshot_body()))


def make_loader(value=None, *, replay=False, resync=None, limits=None):
    value = value or snapshot()
    limits = limits or JobStreamLimits()
    event = JobEvent.model_validate_json(json.dumps(_history()["events"][0]))

    async def load(cursor):
        scoped = cursor or JobEventCursor(JOB, value.execution_id, value.job.event_sequence)
        selected = (event,) if replay and scoped.sequence == 0 and resync is None else ()
        page = JobEventPage(
            schema_version=1,
            job_id=JOB,
            execution_id=value.execution_id,
            after=scoped.sequence,
            pruned_through=0,
            latest_sequence=value.job.event_sequence,
            history_expired=False,
            events=selected,
            next_after=None,
            resync=resync,
        )
        return prepare_job_round(value, page, scoped, limits)

    return load


async def never_disconnect() -> dict[str, object]:
    return await asyncio.Future[dict[str, object]]()


def short_limits(**values):
    return JobStreamLimits(
        duration_seconds=0.15, send_seconds=0.05, poll_seconds=0.01, comment_seconds=0.02, **values
    )


def test_finite_stream_has_no_cache_length_or_event_id_on_controls_and_joins_every_task():
    async def exercise():
        limits = short_limits()
        owner = JobStreams(limits)
        sent = []

        async def send(message):
            sent.append(message)

        await JobStreamResponse(owner, make_loader(limits=limits), None)({}, never_disconnect, send)
        assert owner.active == 0
        assert not owner.tasks
        headers = dict(sent[0]["headers"])
        assert headers[b"content-type"].startswith(b"text/event-stream")
        assert headers[b"cache-control"] == b"no-store"
        assert b"content-length" not in headers
        frames = [message["body"] for message in sent if message["type"] == "http.response.body"]
        assert frames[0].startswith(b"event: snapshot\n")
        assert any(frame == b": keepalive\n\n" for frame in frames)
        assert any(b'"reason":"duration"' in frame for frame in frames)
        assert all(b"\nid:" not in frame for frame in frames)
        assert sent[-1] == {"type": "http.response.body", "body": b"", "more_body": False}

    asyncio.run(exercise())


def test_replay_uses_durable_scoped_id_and_event_budget_never_advances_control_id():
    async def exercise():
        limits = short_limits(max_events=1)
        owner = JobStreams(limits)
        sent = []

        async def send(message):
            sent.append(message)

        cursor = JobEventCursor(JOB, None, 0)
        await JobStreamResponse(owner, make_loader(replay=True, limits=limits), cursor)(
            {}, never_disconnect, send
        )
        body = b"".join(message.get("body", b"") for message in sent)
        assert body.count(b"event: job\n") == 1
        assert ("id: " + str(JobEventCursor(JOB, None, 1)) + "\n").encode() in body
        assert b'"reason":"events"' in body
        assert body.count(b"\nid:") == 1
        assert owner.active == 0

    asyncio.run(exercise())


def test_changed_execution_reports_resync_without_an_event_id_or_terminal_claim():
    async def exercise():
        limits = short_limits()
        owner = JobStreams(limits)
        sent = []

        async def send(message):
            sent.append(message)

        cursor = JobEventCursor(JOB, "e" * 32, 1)
        await JobStreamResponse(owner, make_loader(resync="epoch_changed", limits=limits), cursor)(
            {}, never_disconnect, send
        )
        body = b"".join(message.get("body", b"") for message in sent)
        assert b"event: resync\n" in body
        assert b'"resync":"epoch_changed"' in body
        assert b"\nid:" not in body
        assert b"event: end\n" not in body
        assert owner.active == 0

    asyncio.run(exercise())


def test_ahead_cursor_failure_precedes_http200_and_releases_admission():
    async def exercise():
        owner = JobStreams(short_limits())
        sent = []

        async def load(_cursor):
            raise RequestError

        async def send(message):
            sent.append(message)

        with pytest.raises(RequestError):
            await JobStreamResponse(owner, load, JobEventCursor(JOB, None, 2))(
                {}, never_disconnect, send
            )
        assert not sent
        assert owner.active == 0
        assert not owner.tasks

    asyncio.run(exercise())


def test_connection_admission_has_no_wait_queue_and_shutdown_joins_the_original_stream():
    async def exercise():
        limits = short_limits(connections=1)
        owner = JobStreams(limits)
        entered = asyncio.Event()
        messages = []

        async def send(message):
            messages.append(message)
            if message["type"] == "http.response.start":
                entered.set()

        first = asyncio.create_task(
            JobStreamResponse(owner, make_loader(limits=limits), None)({}, never_disconnect, send)
        )
        await asyncio.wait_for(entered.wait(), 1)
        with pytest.raises(SafetyError):
            await JobStreamResponse(owner, make_loader(limits=limits), None)(
                {}, never_disconnect, send
            )
        assert owner.active == 1
        await asyncio.wait_for(owner.aclose(), 1)
        await first
        assert b'"reason":"shutdown"' in b"".join(message.get("body", b"") for message in messages)
        assert owner.active == 0
        assert not owner.tasks

    asyncio.run(exercise())


def test_blocked_network_send_is_bounded_and_cannot_retain_stream_permit():
    async def exercise():
        owner = JobStreams(short_limits())
        started = asyncio.Event()

        async def blocked(message):
            if message["type"] == "http.response.start":
                started.set()
            else:
                await asyncio.Future()

        with pytest.raises(TimeoutError):
            await JobStreamResponse(owner, make_loader(limits=owner.limits), None)(
                {}, never_disconnect, blocked
            )
        assert started.is_set()
        assert owner.active == 0
        assert not owner.tasks

    asyncio.run(exercise())


def test_late_credential_registration_withholds_already_encoded_frame_at_handoff():
    async def exercise():
        owner = JobStreams(short_limits())
        sent = []

        async def send(message):
            sent.append(message)
            if message["type"] == "http.response.start":
                register_secret(JOB)

        with pytest.raises(OperationError) as failure:
            await JobStreamResponse(owner, make_loader(limits=owner.limits), None)(
                {}, never_disconnect, send
            )
        assert failure.value.problems[0].code == "HFAPI009"
        assert not any(message.get("body") for message in sent)
        assert owner.active == 0
        assert not owner.tasks

    asyncio.run(exercise())


def test_observed_disconnect_stops_only_observation_and_joins_sender():
    async def exercise():
        owner = JobStreams(short_limits())
        disconnected = asyncio.Event()

        async def receive():
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message.get("body", b"").startswith(b"event: snapshot"):
                disconnected.set()

        await JobStreamResponse(owner, make_loader(limits=owner.limits), None)({}, receive, send)
        assert owner.active == 0
        assert not owner.tasks

    asyncio.run(exercise())


def test_maximum_exact_decimal_counter_crosses_sse_without_float_conversion():
    async def exercise():
        values = snapshot_body()
        values["job"]["state"] = "running"
        values["attempt"] = {
            "attempt_id": "f" * 32,
            "execution_id": "e" * 32,
            "epoch": 1,
            "worker_role": "writer",
            "domain_run_id": RUN,
            "config_fingerprint": "a" * 64,
            "state": "running",
            "last_sequence": 1,
            "heartbeat_at": TIME,
            "lease_deadline": TIME,
        }
        values["measurements"] = [
            {
                "item_ordinal": 0,
                "metric": "transferred_bytes",
                "value": "18446744073709551615",
                "total": None,
            }
        ]
        owner = JobStreams(short_limits())
        sent = []

        async def send(message):
            sent.append(message)

        await JobStreamResponse(owner, make_loader(snapshot(values), limits=owner.limits), None)(
            {}, never_disconnect, send
        )
        body = b"".join(message.get("body", b"") for message in sent)
        assert b'"value":"18446744073709551615"' in body
        assert b'"total":null' in body

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "changes",
    [
        {"connections": True},
        {"max_bytes": 0},
        {"duration_seconds": float("inf")},
        {"poll_seconds": 0},
    ],
)
def test_trusted_stream_overrides_cannot_disable_finite_bounds(changes):
    with pytest.raises(ValueError, match="invalid trusted job stream limits"):
        replace(JobStreamLimits(), **changes)
