"""INV-025: exact telemetry and explicit replay gaps never invent outcomes."""

import json
from copy import deepcopy

import pytest
from pydantic import TypeAdapter, ValidationError

from hfcache.job_measurements import (
    ByteCounter,
    JobMeasurement,
    MeasurementBatch,
    ProgressEventData,
)
from hfcache.job_models import JobEvent
from hfcache.job_observation_models import JobEventCursor, JobEventPage, JobProgressSnapshot
from tests.fixtures import examples
from tests.unit.test_job_models import AT, LATER, detail, event

ATTEMPT = "b" * 32
EXECUTION = "c" * 32


def measurement(*, ordinal=0, metric="transferred_bytes", value="1", total=None):
    return {"item_ordinal": ordinal, "metric": metric, "value": value, "total": total}


def snapshot():
    original = detail()
    return {
        "schema_version": 1,
        "archive_id": examples.ARCHIVE_ID,
        "execution_id": EXECUTION,
        "observed_at": AT,
        "job": original["job"],
        "items": [
            {
                "ordinal": item["ordinal"],
                "repository_type": item["configuration"]["repository"]["type"],
                "repository_id": item["configuration"]["repository"]["id"],
                "configuration_version": item["configuration"]["version"],
                "state": item["state"],
                "commit_sha": item["commit_sha"],
            }
            for item in original["items"]
        ],
        "attempt": {
            "attempt_id": ATTEMPT,
            "execution_id": EXECUTION,
            "epoch": 1,
            "worker_role": "writer",
            "domain_run_id": examples.RUN,
            "config_fingerprint": examples.FINGERPRINT,
            "state": "claimed",
            "last_sequence": 0,
            "heartbeat_at": AT,
            "lease_deadline": LATER,
        },
        "measurements": [],
        "pruned_through": 0,
    }


def page():
    return {
        "schema_version": 1,
        "job_id": examples.RUN,
        "execution_id": EXECUTION,
        "after": 0,
        "pruned_through": 0,
        "latest_sequence": 2,
        "history_expired": False,
        "events": [event()],
        "next_after": 1,
        "resync": None,
    }


@pytest.mark.parametrize("value", ["0", "1", str(2**53 + 1), str(2**64 - 1)])
def test_byte_counter_json_roundtrip_preserves_original_decimal_text(value):
    adapter = TypeAdapter(ByteCounter)
    assert adapter.validate_json(json.dumps(value)) == value
    current = JobMeasurement.model_validate_json(json.dumps(measurement(value=value)))
    assert json.loads(current.model_dump_json())["value"] == value
    assert current.total is None


@pytest.mark.parametrize(
    "value",
    [0, True, 1.0, None, "", "00", "+1", "-1", "1.0", "1e3", str(2**64), "9" * 21, "1\n", "\uff11"],
)
def test_byte_counter_never_coerces_rounds_wraps_or_accepts_noncanonical_text(value):
    with pytest.raises(ValidationError):
        TypeAdapter(ByteCounter).validate_json(json.dumps(value))


@pytest.mark.parametrize(
    ("metric", "value", "total"),
    [
        ("transferred_bytes", "1", "1"),
        ("verification_read_bytes", "1", "0"),
        ("verification_read_bytes", "1", "2"),
    ],
)
def test_estimated_or_inconsistent_totals_cannot_become_completion_denominators(
    metric, value, total
):
    with pytest.raises(ValidationError):
        JobMeasurement.model_validate_json(
            json.dumps(measurement(metric=metric, value=value, total=total))
        )


def test_complete_empty_content_read_is_real_work_scope_without_terminal_authority():
    value = JobMeasurement.model_validate_json(
        json.dumps(measurement(metric="verification_read_bytes", value="0", total="0"))
    )
    assert value.value == value.total == "0"
    assert "state" not in value.model_dump()


def test_progress_event_is_typed_and_preserves_values_above_browser_number_precision():
    body = event(2)
    body.update(
        kind="progress",
        data={
            "attempt_id": ATTEMPT,
            "epoch": 1,
            "measurements": [measurement(value=str(2**64 - 1))],
        },
    )
    current = JobEvent.model_validate_json(json.dumps(body))
    assert isinstance(current.data, ProgressEventData)
    assert current.data.measurements[0].value == str(2**64 - 1)
    assert current.model_dump(mode="json")["data"] == body["data"]
    body["kind"] = "phase"
    with pytest.raises(ValidationError):
        JobEvent.model_validate_json(json.dumps(body))


@pytest.mark.parametrize(
    "values",
    [[], [measurement(), measurement()], [measurement(ordinal=1), measurement()]],
)
def test_batches_are_nonempty_unique_and_ordered_for_immutable_message_identity(values):
    with pytest.raises(ValidationError):
        MeasurementBatch.model_validate_json(json.dumps({"measurements": values}))


def test_snapshot_keeps_simultaneous_prefetch_and_hashing_in_separate_exact_scopes():
    body = snapshot()
    body["measurements"] = [
        measurement(metric="verification_read_bytes", value="5", total="5"),
        measurement(ordinal=1, value=str(2**53 + 1)),
    ]
    current = JobProgressSnapshot.model_validate_json(json.dumps(body))
    assert [value.item_ordinal for value in current.measurements] == [0, 1]
    assert current.job.terminal is None
    assert current.measurements[1].total is None


@pytest.mark.parametrize(
    "change",
    [
        {"pruned_through": 2},
        {"attempt": None, "measurements": [measurement()]},
        {"measurements": [measurement(ordinal=None)]},
        {"measurements": [measurement(ordinal=2)]},
        {"items": []},
    ],
)
def test_snapshot_refuses_incoherent_identity_membership_and_retention(change):
    with pytest.raises(ValidationError):
        JobProgressSnapshot.model_validate_json(json.dumps(snapshot() | change))


def test_snapshot_refuses_wrong_worker_role_or_impossible_heartbeat_window():
    body = snapshot()
    for change in ({"worker_role": "verifier"}, {"heartbeat_at": LATER, "lease_deadline": AT}):
        changed = deepcopy(body)
        changed["attempt"].update(change)
        with pytest.raises(ValidationError):
            JobProgressSnapshot.model_validate_json(json.dumps(changed))


@pytest.mark.parametrize("reason", ["retention_gap", "history_expired", "epoch_changed"])
def test_resync_is_explicit_and_never_returns_a_pretend_complete_event_page(reason):
    body = page() | {"resync": reason, "events": [], "next_after": None}
    if reason == "history_expired":
        body.update(history_expired=True, pruned_through=body["latest_sequence"])
    elif reason == "retention_gap":
        body["pruned_through"] = 1
    current = JobEventPage.model_validate_json(json.dumps(body))
    assert current.resync == reason
    with pytest.raises(ValidationError):
        JobEventPage.model_validate_json(json.dumps(body | {"events": [event()]}))


@pytest.mark.parametrize(
    "change",
    [
        {"events": []},
        {"next_after": None},
        {"events": [event(2)], "next_after": None},
        {"events": [event(job_id="d" * 32)]},
        {"after": 3},
        {"pruned_through": 1},
    ],
)
def test_event_pages_cannot_hide_holes_change_scope_or_skip_unread_events(change):
    with pytest.raises(ValidationError):
        JobEventPage.model_validate_json(json.dumps(page() | change))


@pytest.mark.parametrize("execution", [None, EXECUTION])
def test_cursor_binds_job_execution_epoch_and_exact_sequence(execution):
    cursor = JobEventCursor(examples.RUN, execution, 9007199254740991)
    assert JobEventCursor.parse(str(cursor)) == cursor
    assert (JobEventCursor(examples.RUN, "e" * 32, 1)) != JobEventCursor(examples.RUN, execution, 1)


@pytest.mark.parametrize(
    "value",
    [
        examples.RUN + ":1",
        examples.RUN + ":unclaimed:01",
        examples.RUN + ":unclaimed:1\n",
        examples.RUN + ":unclaimed:9007199254740992",
        "https://example.invalid/1",
    ],
)
def test_cursor_cannot_coerce_or_escape_its_closed_scope(value):
    with pytest.raises(ValueError, match="invalid job event cursor"):
        JobEventCursor.parse(value)
