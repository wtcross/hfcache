"""Hand-authored original authority examples, independent of exported wire IR."""

import hashlib
import json
from typing import TYPE_CHECKING

from hfcache.job_action_models import JobCancellationAcceptance
from hfcache.job_models import JobEvent, JobHeader
from hfcache.job_recovery_models import JobAggregateOutcome
from hfcache.job_schedule_models import JobSchedulePage, ScheduleDecisionPage

if TYPE_CHECKING:
    from hfcache.job_contract import JobModel

JOB = "a" * 32
ATTEMPT = "b" * 32
TIME = "2026-11-11T12:00:00Z"


def schedule_definition() -> dict:
    return {
        "schema_version": 1,
        "command": "sync",
        "request": {"schema_version": 1, "namespace": "jobs-v1", "selectors": []},
        "calendar": {
            "cadence": "weekly",
            "local_time": "01:30",
            "weekdays": [1, 7],
            "timezone": "America/New_York",
            "gap_policy": "skip",
            "fold_policy": "first",
            "misfire_policy": "latest",
        },
        "enabled": False,
        "paused": True,
    }


def recovery_request_bodies() -> dict[str, dict]:
    return {
        "JobCancellationSubmission": {"schema_version": 1, "namespace": "jobs-v1", "job_id": JOB},
        "JobRetrySubmission": {"schema_version": 1, "namespace": "jobs-v1", "source_job_id": JOB},
        "SaveSchedule": {
            "schema_version": 1,
            "expected_version": 0,
            "definition": schedule_definition(),
        },
    }


def job_recovery_examples(header: JobHeader) -> list[JobModel]:
    """Cover originals, recovered evidence, cancellation and disabled provenance."""
    whole = {
        "schema_version": 1,
        "job_id": JOB,
        "retry_of": None,
        "command": "sync",
        "state": "succeeded",
        "completed_at": TIME,
        "original_availability": "whole_job",
        "items": [
            {
                "ordinal": 0,
                "state": "succeeded",
                "commit_sha": "1" * 40,
                "publication_id": None,
                "attempt_id": ATTEMPT,
                "source": "original_attempt",
                "evidence_digest": "2" * 64,
            }
        ],
        "attempts": [
            {
                "attempt_id": ATTEMPT,
                "attempt_number": 1,
                "execution_id": "c" * 32,
                "epoch": 1,
                "domain_run_id": "d" * 32,
                "config_fingerprint": "3" * 64,
                "state": "succeeded",
                "work": {
                    "schema_version": 1,
                    "command": "sync",
                    "selected_ordinals": [0],
                },
                "original_result_digest": "4" * 64,
                "report": "runs/original.json",
            }
        ],
        "reconciliation_digest": None,
    }
    source = "# imported disabled schedule\nOnCalendar=Sat *-*-* 02:30:00\n# café\n"
    schedule = {
        "schema_version": 1,
        "schedule_id": "e" * 32,
        "version": 1,
        "principal": header.principal.model_dump(mode="json"),
        "created_at": TIME,
        "updated_at": TIME,
        "consumed_through": TIME,
        "definition": schedule_definition(),
        "imported": None,
        "deleted": False,
    }
    imported = schedule | {
        "schedule_id": "f" * 32,
        "definition": None,
        "imported": {
            "schema_version": 1,
            "source_id": "owned-legacy-timer",
            "raw_calendar": "Sat *-*-* 02:30:00",
            "raw_source": source,
            "source_digest": hashlib.sha256(source.encode()).hexdigest(),
        },
    }
    cancelled = whole | {
        "state": "cancelled",
        "original_availability": "not_produced",
        "attempts": [],
        "items": [
            {
                "ordinal": 0,
                "state": "cancelled",
                "commit_sha": None,
                "publication_id": None,
                "attempt_id": None,
                "source": "unresolved",
                "evidence_digest": None,
            }
        ],
    }
    return [
        JobCancellationAcceptance(schema_version=1, action_id="9" * 32, job=header),
        JobAggregateOutcome.model_validate_json(json.dumps(whole)),
        JobAggregateOutcome.model_validate_json(json.dumps(cancelled)),
        JobSchedulePage.model_validate_json(
            json.dumps({"schema_version": 1, "schedules": [schedule, imported]})
        ),
        ScheduleDecisionPage.model_validate_json(
            json.dumps(
                {
                    "schema_version": 1,
                    "decisions": [
                        {
                            "schema_version": 1,
                            "schedule_id": "e" * 32,
                            "version": 1,
                            "due_at": TIME,
                            "covered_from": "2026-11-10T12:00:00Z",
                            "covered_through": TIME,
                            "kind": "admitted",
                            "job_id": JOB,
                            "intent_digest": "5" * 64,
                            "qualification_generation": "8" * 32,
                        }
                    ],
                }
            )
        ),
        JobEvent.model_validate_json(
            json.dumps(
                {
                    "schema_version": 1,
                    "job_id": JOB,
                    "sequence": 2,
                    "kind": "cancellation",
                    "at": TIME,
                    "data": {"action_id": "9" * 32, "state": "cancel_requested"},
                }
            )
        ),
        JobEvent.model_validate_json(
            json.dumps(
                {
                    "schema_version": 1,
                    "job_id": JOB,
                    "sequence": 3,
                    "kind": "recovery",
                    "at": TIME,
                    "data": {
                        "attempt_id": ATTEMPT,
                        "epoch": 1,
                        "action": "hold",
                        "evidence_digest": None,
                    },
                }
            )
        ),
    ]


def malformed_recovery_candidates(name, value):
    """Independent contradictions exercise each added semantic source hook."""
    if not isinstance(value, dict):
        return
    if name in {"FrozenAttemptWork", "RequestFrozenAttemptWork"}:
        for selected in ([], [0, 0], [1, 0], None):
            yield value | {"command": "sync", "selected_ordinals": selected}
    if name == "JobAggregateItem":
        yield value | {"source": "exact_publication", "publication_id": None}
        yield value | {"source": "unresolved", "evidence_digest": "a" * 64}
    if name == "JobAggregateAttempt":
        yield value | {"report": "runs/original.json", "original_result_digest": None}
    if name == "JobAggregateOutcome":
        yield value | {"retry_of": value["job_id"]}
        yield value | {"completed_at": None}
        yield value | {"original_availability": "not_produced"}
    if name in {"ScheduleCalendar", "RequestScheduleCalendar"}:
        for calendar in (
            {"local_time": "24:00"},
            {"weekdays": [7, 1]},
            {"timezone": "localtime"},
            {"timezone": "right/UTC"},
        ):
            yield value | calendar
    if name == "ImportedSchedule":
        yield value | {"source_digest": "0" * 64}
    if name == "JobSchedule":
        yield value | {"definition": None, "imported": None}
    if name == "ScheduleDecision":
        yield value | {"covered_from": value["due_at"]}
        yield value | {"job_id": None}
