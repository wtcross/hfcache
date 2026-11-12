"""Closed jobs-v1 JSON export without weakening legacy wire authorities."""

import copy
import json
from enum import StrEnum
from typing import Annotated

import pytest
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from hfcache.job_contract import AttemptState, ItemState, JobState
from hfcache.job_identity import JobCommand
from hfcache.job_measurements import JobMeasurement, MeasurementBatch
from hfcache.job_models import (
    AdmissionEventData,
    FrozenJobIntent,
    JobEvent,
    JobVerificationSubmission,
)
from hfcache.job_observation_models import JobAttemptObservation, JobEventPage, JobProgressSnapshot
from hfcache.wire_audit import AUDITED_HOOKS, AUDITED_SOURCES
from hfcache.wire_registry import DURABLE_JOB_ROUTES, validate_payload
from hfcache.wire_schema import Exporter, build_contracts, check_json_schema, hook_identity
from tests.fixtures.examples import EXAMPLES
from tests.web_wire_corpus import (
    _durable_job_samples,
    malformed_serialized_corpus,
    serialized_corpus,
)


def test_registered_job_routes_have_distinct_acceptance_and_exact_read_commands():
    assert {
        (r.method, r.path, r.response_kind, r.success, r.commands, r.cursor)
        for r in DURABLE_JOB_ROUTES
    } == {
        ("POST", "/api/v2/jobs/syncs", "job_acceptance", "JobAcceptance", ("sync",), "none"),
        ("POST", "/api/v2/jobs/plans", "job_acceptance", "JobAcceptance", ("plan",), "none"),
        (
            "POST",
            "/api/v2/jobs/verifications",
            "job_acceptance",
            "JobAcceptance",
            ("verify",),
            "none",
        ),
        ("GET", "/api/v2/jobs", "read", "JobPage", ("jobs list",), "none"),
        ("GET", "/api/v2/jobs/lookup", "read", "JobLookup", ("jobs lookup",), "none"),
        ("GET", "/api/v2/jobs/{job_id}", "read", "JobDetail", ("jobs show",), "none"),
        ("GET", "/api/v2/jobs/{job_id}/history", "read", "JobHistory", ("jobs history",), "none"),
        (
            "GET",
            "/api/v2/jobs/{job_id}/progress",
            "read",
            "JobProgressSnapshot",
            ("jobs progress",),
            "none",
        ),
        ("GET", "/api/v2/jobs/{job_id}/events", "read", "JobEventPage", ("jobs events",), "none"),
        ("GET", "/api/v2/jobs/{job_id}/events/stream", "job_stream", "JobEvent", (), "none"),
        ("GET", "/api/v2/jobs/{job_id}/result", "read", "RunResultPayload", ("sync",), "none"),
        ("GET", "/api/v2/jobs/{job_id}/result", "read", "PlanPayload", ("plan",), "none"),
        (
            "GET",
            "/api/v2/jobs/{job_id}/result",
            "read",
            "VerificationResultPayload",
            ("verify --revision",),
            "none",
        ),
        (
            "POST",
            "/api/v2/jobs/cancellations",
            "read",
            "JobCancellationAcceptance",
            ("jobs cancel",),
            "none",
        ),
        (
            "GET",
            "/api/v2/jobs/cancellations/keys",
            "read",
            "JobCancellationAcceptance",
            ("jobs cancellation lookup",),
            "none",
        ),
        ("POST", "/api/v2/jobs/retries", "job_acceptance", "JobAcceptance", ("sync",), "none"),
        ("GET", "/api/v2/jobs/retries/keys", "read", "JobLookup", ("jobs retry lookup",), "none"),
        (
            "GET",
            "/api/v2/jobs/{job_id}/outcome",
            "read",
            "JobAggregateOutcome",
            ("jobs outcome",),
            "none",
        ),
        (
            "GET",
            "/api/v2/jobs/{job_id}/attempts/{attempt_id}/result",
            "read",
            "RunResultPayload",
            ("sync",),
            "none",
        ),
        (
            "GET",
            "/api/v2/jobs/{job_id}/attempts/{attempt_id}/result",
            "read",
            "PlanPayload",
            ("plan",),
            "none",
        ),
        (
            "GET",
            "/api/v2/jobs/{job_id}/attempts/{attempt_id}/result",
            "read",
            "VerificationResultPayload",
            ("verify --revision",),
            "none",
        ),
    }


def test_only_the_four_pinned_str_enums_lower_to_exact_json_literals():
    definitions = build_contracts()["definitions"]
    for authority in (JobCommand, JobState, ItemState, AttemptState):
        node = definitions[authority.__name__]
        assert node["kind"] == "union"
        assert [choice["value"] for choice in node["choices"]] == [
            member.value for member in authority
        ]

    class Unreviewed(StrEnum):
        SHELL = "shell"

    with pytest.raises(ValueError, match="Unaudited enum authority"):
        Exporter().authority("Unreviewed", Unreviewed)


def test_enum_json_schema_metadata_is_pinned_and_changed_hook_is_refused(monkeypatch):
    schema = TypeAdapter(JobCommand).core_schema
    function = schema["metadata"]["pydantic_js_functions"][0]
    identity, _ = hook_identity(function)
    monkeypatch.setitem(AUDITED_HOOKS, identity, "0" * 64)
    with pytest.raises(ValueError, match="changed enum JSON Schema hook"):
        Exporter().authority("JobCommand", JobCommand)


@pytest.mark.parametrize(
    "module",
    [
        "hfcache.job_models",
        "hfcache.job_identity",
        "hfcache.api.durable_jobs",
        "hfcache.job_measurements",
        "hfcache.job_observation_models",
        "hfcache.job_action_models",
        "hfcache.job_recovery_models",
        "hfcache.job_schedule_models",
        "hfcache.api.job_schedules",
    ],
)
def test_new_job_route_model_and_enum_source_drift_refuses_export(monkeypatch, module):
    assert module in AUDITED_SOURCES
    monkeypatch.setitem(AUDITED_SOURCES, module, "0" * 64)
    with pytest.raises(ValueError, match="Changed audited source module " + module):
        build_contracts()


def test_exclusive_integer_ordinal_is_preserved_and_unsupported_float_exclusion_refuses():
    item = build_contracts()["definitions"]["JobItem"]
    ordinal = next(field["node"] for field in item["fields"] if field["name"] == "ordinal")
    assert ordinal["minimum"] == "0"
    assert ordinal["maximum"] == "99"
    with pytest.raises(ValueError, match="Only integral exclusive bounds"):
        Exporter().authority("UnreviewedFloat", Annotated[float, Field(lt=1.5)])


def test_new_enum_bearing_oracle_uses_the_actual_strict_json_boundary():
    value = {"command": "sync", "item_count": 1, "selected_repositories": 1, "policy_version": 1}
    with pytest.raises(ValidationError, match="instance of JobCommand"):
        AdmissionEventData.model_validate(value)
    assert AdmissionEventData.model_validate_json(json.dumps(value)).command is JobCommand.SYNC
    for sample in _durable_job_samples():
        if type(sample).__name__ in {
            "JobAcceptance",
            "JobHeader",
            "JobDetail",
            "JobPage",
            "JobLookup",
            "JobHistory",
            "JobProgressSnapshot",
            "JobEventPage",
            "JobStreamEnd",
        }:
            value = sample.model_dump(mode="json")
            decoded = validate_payload(type(sample).__name__, value)
            assert isinstance(decoded, BaseModel)
            assert decoded.model_dump(mode="json") == value


def test_each_new_semantic_hook_has_an_independent_original_model_negative():
    negatives = malformed_serialized_corpus()
    definitions = {entry["definition"] for entry in negatives}
    assert {
        "JobSubmission",
        "RequestJobSubmission",
        "JobVerificationSubmission",
        "RequestJobVerificationSubmission",
        "FrozenVerificationIntent",
        "AdmissionEventData",
        "JobEvent",
        "FrozenLibraryIntent",
        "JobPrincipal",
        "JobTerminalSummary",
        "JobHeader",
        "JobDetail",
        "JobHistory",
        "JobAcceptance",
        "JobMeasurement",
        "ProgressEventData",
        "JobAttemptObservation",
        "JobProgressSnapshot",
        "JobEventPage",
    } <= definitions
    assert any(
        entry["definition"] == "JobTerminalSummary"
        and isinstance(entry["value"], dict)
        and entry["value"].get("exit_code") == 1
        for entry in negatives
    )
    assert any(
        entry["definition"] == "JobAcceptance"
        and isinstance(entry["value"], dict)
        and entry["value"].get("created") is True
        and entry["value"].get("coalesced") is True
        for entry in negatives
    )


@pytest.mark.parametrize("target", ["missing", "extra", "changed-target", "unknown-path"])
def test_frozen_intent_tagged_union_is_an_exact_audited_core_authority(target):
    whole = copy.deepcopy(TypeAdapter(FrozenJobIntent).core_schema)
    assert whole["type"] == "definitions"
    held = whole["schema"]
    assert held["type"] == "tagged-union"
    choices = held["choices"]
    path = "JobDetail.intent"
    if target == "missing":
        del choices["verify"]
    if target == "extra":
        choices["shell"] = choices["sync"]
    if target == "changed-target":
        choices["verify"] = choices["sync"]
    if target == "unknown-path":
        path = "Unreviewed.intent"
    with pytest.raises(ValueError, match="Only the closed"):
        Exporter().node(dict(held), path=path)


@pytest.mark.parametrize(
    "mapping",
    [
        {"sync": "#/$defs/FrozenLibraryIntent", "plan": "#/$defs/FrozenLibraryIntent"},
        {
            "sync": "#/$defs/FrozenLibraryIntent",
            "plan": "#/$defs/FrozenLibraryIntent",
            "verify": "#/$defs/FrozenLibraryIntent",
        },
    ],
)
def test_frozen_intent_json_schema_mapping_never_silently_accepts_drift(mapping):
    with pytest.raises(ValueError, match="Only the closed frozen job command mapping"):
        check_json_schema({"discriminator": {"propertyName": "command", "mapping": mapping}})


@pytest.mark.parametrize(
    "authority",
    [
        JobVerificationSubmission,
        AdmissionEventData,
        JobEvent,
    ],
)
def test_each_new_public_validator_is_pinned_and_drift_refuses_export(monkeypatch, authority):
    hook = {
        JobVerificationSubmission: "hfcache.job_models._verification_revision",
        AdmissionEventData: "hfcache.job_models.AdmissionEventData.selection",
        JobEvent: "hfcache.job_models.JobEvent.payload_kind",
    }[authority]
    monkeypatch.setitem(AUDITED_HOOKS, hook, "0" * 64)
    with pytest.raises(ValueError, match="Unaudited or changed wire validator: " + hook):
        build_contracts()


def test_private_restart_formats_are_golden_but_never_browser_authorities():
    definitions = build_contracts()["definitions"]
    names = {entry["definition"] for entry in serialized_corpus()}
    assert {"job-report-ack", "library-metadata-snapshot"} <= EXAMPLES.keys()
    assert {"ReportAck", "LibraryMetadataSnapshot"}.isdisjoint(definitions)
    assert {"ReportAck", "LibraryMetadataSnapshot"}.isdisjoint(names)


@pytest.mark.parametrize("value", ["0", "9007199254740993", "18446744073709551615"])
def test_original_decimal_authority_preserves_exact_u64_text(value):
    parsed = JobMeasurement.model_validate_json(
        json.dumps(
            {
                "item_ordinal": 0,
                "metric": "verification_read_bytes",
                "value": value,
                "total": value,
            }
        )
    )
    assert parsed.value == parsed.total == value


def observation_negatives():
    snapshot = EXAMPLES["job-progress-snapshot"]().model_dump(mode="json")
    page = EXAMPLES["job-event-page"]().model_dump(mode="json")
    rows = snapshot["measurements"]
    values: list[tuple[type[BaseModel], dict[str, object]]] = [
        (MeasurementBatch, {"measurements": rows[::-1]}),
        (MeasurementBatch, {"measurements": [rows[0], rows[0]]}),
        (
            JobAttemptObservation,
            snapshot["attempt"] | {"lease_deadline": "2026-11-11T12:00:02.000000Z"},
        ),
        (JobProgressSnapshot, snapshot | {"attempt": None}),
        (JobProgressSnapshot, snapshot | {"items": []}),
        (JobProgressSnapshot, snapshot | {"measurements": [rows[0] | {"item_ordinal": None}]}),
        (JobProgressSnapshot, snapshot | {"measurements": [rows[0] | {"item_ordinal": 1}]}),
        (JobEventPage, page | {"events": page["events"][::-1]}),
        (JobEventPage, page | {"events": [page["events"][1]]}),
        (JobEventPage, page | {"next_after": 1}),
        (JobEventPage, page | {"resync": "retention_gap"}),
        (JobEventPage, page | {"history_expired": True}),
        (JobEventPage, page | {"after": 4, "events": []}),
    ]
    values.extend(
        (JobMeasurement, rows[0] | {"value": invalid})
        for invalid in (
            True,
            1,
            1.5,
            "00",
            "+1",
            "1.0",
            "1e3",
            "1\n",
            "\uff11",
            "18446744073709551616",
        )
    )
    values.extend(
        [
            (JobMeasurement, rows[0] | {"total": rows[0]["value"]}),
            (JobMeasurement, rows[1] | {"total": "0"}),
        ]
    )
    return values


@pytest.mark.parametrize(("authority", "value"), observation_negatives())
def test_observation_semantics_have_independent_json_original_refusals(authority, value):
    with pytest.raises(ValidationError):
        authority.model_validate_json(json.dumps(value))


@pytest.mark.parametrize(
    "hook",
    [
        "hfcache.job_measurements.decimal_bytes",
        "hfcache.job_measurements.JobMeasurement.known_total",
        "hfcache.job_measurements.MeasurementBatch.ordered",
        "hfcache.job_observation_models.JobAttemptObservation.heartbeat_window",
        "hfcache.job_observation_models.JobProgressSnapshot.scope",
        "hfcache.job_observation_models.JobEventPage.sequence_scope",
    ],
)
def test_each_observation_semantic_pin_refuses_drift(monkeypatch, hook):
    monkeypatch.setitem(AUDITED_HOOKS, hook, "0" * 64)
    with pytest.raises(ValueError, match="Unaudited or changed wire validator"):
        build_contracts()
