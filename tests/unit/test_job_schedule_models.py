"""INV-025: schedule wire grammar is pure and never qualifies deployment."""

import pytest
from pydantic import ValidationError

from hfcache.job_schedule_models import ScheduleCalendar


def calendar(**changes):
    return ScheduleCalendar.model_validate(
        {
            "cadence": "daily",
            "local_time": "02:30",
            "weekdays": [],
            "timezone": "America/New_York",
            "gap_policy": "skip",
            "fold_policy": "first",
            "misfire_policy": "latest",
        }
        | changes
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"local_time": "02:30\n"},
        {"local_time": "02:30\r\n"},
        {"local_time": " 02:30"},
        {"local_time": "24:00"},
        {"local_time": "2:30"},
        {"local_time": "02:30:00"},
        {"weekdays": [1]},
        {"cadence": "weekly"},
        {"cadence": "weekly", "weekdays": [2, 1]},
        {"cadence": "weekly", "weekdays": [1, 1]},
        {"cadence": "weekly", "weekdays": [True]},
        {"timezone": "/etc/localtime"},
        {"timezone": "../UTC"},
        {"timezone": "UTC\n"},
        {"timezone": "localtime"},
        {"timezone": "POSIXRULES"},
        {"timezone": "posix/America/New_York"},
        {"timezone": "RIGHT/UTC"},
        {"gap_policy": "shift"},
        {"fold_policy": "both"},
        {"misfire_policy": "replay"},
    ],
)
def test_calendar_refuses_noncanonical_or_unbounded_intent(changes):
    with pytest.raises(ValidationError):
        calendar(**changes)


def test_unknown_runtime_timezone_remains_a_representable_held_resource():
    value = calendar(timezone="Unavailable/Owned_Fixture")
    assert ScheduleCalendar.model_validate_json(value.model_dump_json()) == value


def test_weekdays_have_explicit_iso_semantics():
    assert calendar(cadence="weekly", weekdays=[1, 7]).weekdays == (1, 7)
