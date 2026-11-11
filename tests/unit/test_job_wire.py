"""Closed jobs-v1 JSON export without weakening legacy wire authorities."""

import json
from enum import StrEnum
from typing import Annotated

import pytest
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from hfcache.job_contract import ItemState, JobState
from hfcache.job_identity import JobCommand
from hfcache.job_models import AdmissionEventData
from hfcache.wire_audit import AUDITED_HOOKS, AUDITED_SOURCES
from hfcache.wire_registry import DURABLE_JOB_ROUTES, validate_payload
from hfcache.wire_schema import Exporter, build_contracts, hook_identity
from tests.web_wire_corpus import _durable_job_samples, malformed_serialized_corpus


def test_registered_job_routes_have_distinct_acceptance_and_exact_read_commands():
    assert {
        (r.method, r.path, r.response_kind, r.success, r.commands, r.cursor)
        for r in DURABLE_JOB_ROUTES
    } == {
        ("POST", "/api/v2/jobs/syncs", "job_acceptance", "JobAcceptance", ("sync",), "none"),
        ("POST", "/api/v2/jobs/plans", "job_acceptance", "JobAcceptance", ("plan",), "none"),
        ("GET", "/api/v2/jobs", "read", "JobPage", ("jobs list",), "none"),
        ("GET", "/api/v2/jobs/lookup", "read", "JobLookup", ("jobs lookup",), "none"),
        ("GET", "/api/v2/jobs/{job_id}", "read", "JobDetail", ("jobs show",), "none"),
        ("GET", "/api/v2/jobs/{job_id}/history", "read", "JobHistory", ("jobs history",), "none"),
    }


def test_only_the_three_pinned_str_enums_lower_to_exact_json_literals():
    definitions = build_contracts()["definitions"]
    for authority in (JobCommand, JobState, ItemState):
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
    "module", ["hfcache.job_models", "hfcache.job_identity", "hfcache.api.durable_jobs"]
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
        "FrozenLibraryIntent",
        "JobPrincipal",
        "JobTerminalSummary",
        "JobHeader",
        "JobDetail",
        "JobHistory",
        "JobAcceptance",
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
