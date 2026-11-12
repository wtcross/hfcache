"""INV-025: deterministic calendar/DST/misfire calculation uses explicit UTC folds."""

from datetime import UTC, datetime

import pytest

from hfcache.errors import HfcacheError
from hfcache.job_schedules import latest_due
from tests.unit.test_job_schedule_models import calendar


def instant(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@pytest.mark.parametrize(
    ("changes", "consumed", "now", "expected"),
    [
        ({}, "2026-03-07T08:00Z", "2026-03-08T12:00Z", None),
        ({}, "2026-03-07T08:00Z", "2026-03-09T12:00Z", "2026-03-09T06:30Z"),
        ({"local_time": "01:30"}, "2026-11-01T00:00Z", "2026-11-01T07:00Z", "2026-11-01T05:30Z"),
        ({"local_time": "01:30"}, "2026-11-01T05:30Z", "2026-11-01T07:00Z", None),
        (
            {"cadence": "weekly", "weekdays": [7]},
            "2026-03-01T00:00Z",
            "2026-03-08T12:00Z",
            "2026-03-01T07:30Z",
        ),
        (
            {"timezone": "Australia/Lord_Howe", "local_time": "02:15"},
            "2026-10-03T00:00Z",
            "2026-10-04T00:00Z",
            None,
        ),
        (
            {"timezone": "Australia/Lord_Howe", "local_time": "02:15"},
            "2026-10-03T00:00Z",
            "2026-10-05T00:00Z",
            "2026-10-04T15:15Z",
        ),
        (
            {"timezone": "Australia/Lord_Howe", "local_time": "01:45"},
            "2026-04-04T00:00Z",
            "2026-04-05T00:00Z",
            "2026-04-04T14:45Z",
        ),
        (
            {"timezone": "Pacific/Apia", "local_time": "12:00"},
            "2011-12-29T23:00Z",
            "2011-12-30T23:00Z",
            "2011-12-30T22:00Z",
        ),
        ({"timezone": "UTC"}, "2000-01-01T00:00Z", "2026-11-12T03:00Z", "2026-11-12T02:30Z"),
        ({"timezone": "UTC"}, "2026-11-12T03:00Z", "2026-11-12T02:00Z", None),
    ],
)
def test_calendar_skips_gaps_chooses_first_fold_and_does_not_rewind(
    changes, consumed, now, expected
):
    result = latest_due(calendar(**changes), instant(consumed), instant(now))
    assert result == (None if expected is None else instant(expected))


def test_missing_timezone_or_naive_clock_refuses_instead_of_assuming_local_time():
    with pytest.raises(HfcacheError):
        latest_due(
            calendar(timezone="Unavailable/Owned_Fixture"),
            instant("2026-01-01T00:00Z"),
            instant("2026-02-01T00:00Z"),
        )
    naive = datetime(2026, 1, 1)  # noqa: DTZ001 - deliberate malformed clock
    with pytest.raises(HfcacheError):
        latest_due(calendar(), naive, datetime(2026, 2, 1, tzinfo=UTC))
