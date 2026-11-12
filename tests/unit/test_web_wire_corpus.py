"""Independent original-model corpus coverage and disposable-factory boundaries."""

import json
import socket
from functools import partial
from importlib import import_module
from tempfile import TemporaryDirectory

import pytest
from pydantic import BaseModel, TypeAdapter

from hfcache import archive
from hfcache.indexed_wire_models import _Projection, _SchemaOne
from hfcache.job_contract import AttemptState
from hfcache.read_models import ReadCapability
from hfcache.wire_registry import AUTHORITIES, ROUTES, request_authorities, validate_payload
from hfcache.wire_schema import build_contracts
from tests import web_wire_corpus


@pytest.fixture(scope="module")
def corpus():
    return web_wire_corpus.serialized_corpus()


@pytest.fixture(scope="module")
def original_models():
    models = {}
    for module in (
        "hfcache.card_models",
        "hfcache.catalog_models",
        "hfcache.catalog_query_models",
        "hfcache.catalog_refresh_models",
        "hfcache.client_models",
        "hfcache.read_models",
        "hfcache.indexed_wire_models",
        "hfcache.host_models",
        "hfcache.host_actions_models",
        "hfcache.config_models",
        "hfcache.config",
        "hfcache.job_contract",
        "hfcache.library_models",
        "hfcache.job_models",
        "hfcache.job_measurements",
        "hfcache.job_observation_models",
        "hfcache.job_action_models",
        "hfcache.job_recovery_models",
        "hfcache.job_schedule_models",
        "hfcache.models",
        "hfcache.manifests",
        "hfcache.reporting",
        "hfcache.wire_models",
        "hfcache.ui_models",
    ):
        for value in vars(import_module(module)).values():
            if isinstance(value, type) and issubclass(value, BaseModel):
                models[value.__name__] = value
                models["Request" + value.__name__] = value
    for name, model in request_authorities().items():
        models["Request" + name] = model
        models["Request" + model.__name__] = model
    return models


def test_original_serializer_corpus_covers_every_public_named_definition(corpus):
    assert len(corpus) == 936
    assert len({entry["case_id"] for entry in corpus}) == len(corpus)
    names = {entry["definition"] for entry in corpus}
    assert len(names) == 282
    assert names == build_contracts()["definitions"].keys()
    assert names.isdisjoint({"OperationReceipt", "ResultReference", "TransactionJournal"})
    for entry in corpus:
        assert entry.keys() == {"case_id", "definition", "value"}
        assert json.loads(json.dumps(entry["value"], allow_nan=False)) == entry["value"]


def test_host_models_keep_original_authorities_and_real_nested_unit_examples(
    corpus, original_models
):
    host_names = {
        "HostBinding",
        "HostPermissions",
        "HostPermissionReasons",
        "HostUnitState",
        "HostSyncSchedule",
        "HostFacts",
        "HostStatus",
    }
    assert host_names <= {entry["definition"] for entry in corpus}
    for name in host_names:
        assert original_models[name].__module__ == "hfcache.host_models"
        assert original_models[name].__name__ == name
    facts = next(entry["value"] for entry in corpus if entry["definition"] == "HostFacts")
    assert facts["units"].keys() == {
        "hfcache-sync.service",
        "hfcache-verify.service",
        "hfcache-sync.timer",
        "hfcache-verify.timer",
    }
    unit_examples = [entry["value"] for entry in corpus if entry["definition"] == "HostUnitState"]
    assert all(unit in unit_examples for unit in facts["units"].values())


def test_every_serialized_example_still_validates_with_its_original_python_authority(
    corpus, original_models
):
    for entry in corpus:
        name, value = entry["definition"], entry["value"]
        if name in {"ReadCapability", "_Projection", "_SchemaOne", "AttemptState"}:
            alias = {
                "ReadCapability": ReadCapability,
                "_Projection": _Projection,
                "_SchemaOne": _SchemaOne,
                "AttemptState": AttemptState,
            }[name]
            decoded = TypeAdapter(alias).validate_python(value)
        else:
            decoded = (
                validate_payload(name, value)
                if name in AUTHORITIES
                else web_wire_corpus._validate_original(original_models[name], value)
            )
        # Request omission is intentional; output serializers must remain exact.
        if not name.startswith("Request"):
            serialized = (
                decoded.model_dump(mode="json") if isinstance(decoded, BaseModel) else decoded
            )
            assert serialized == value, entry["case_id"]


def test_mode_fixture_inventory_and_original_canonical_request_bodies_are_complete():
    modes = web_wire_corpus.covered_route_modes()
    assert len(modes) == 112
    assert modes == {(route.method, route.path, route.mode) for route in ROUTES}
    bodies = web_wire_corpus.request_samples()
    for name, model in request_authorities().items():
        model.model_validate(bodies["Request" + name])
    assert bodies["RequestInstalledValidation"] == {}
    assert bodies["RequestValidationSubmission"] == {}
    candidate = bodies["RequestLiteralCandidateValidation"]["candidate"]
    assert candidate.endswith("\n")
    assert bodies["RequestLiteralCandidatePlan"]["candidate"] == candidate
    assert bodies["RequestFullVerification"] == {
        "mode": "full",
        "revision": None,
        "run_id": None,
    }


def test_factory_needs_no_network_or_archive_initialization_and_cleans_its_tree(
    tmp_path, monkeypatch
):
    created = []

    def owned_temporary(*, prefix):
        temporary = TemporaryDirectory(prefix=prefix, dir=tmp_path)
        created.append(temporary.name)
        return temporary

    def forbidden(*args, **kwargs):
        pytest.fail("Original serializer corpus attempted network or archive initialization")

    monkeypatch.setattr(web_wire_corpus, "TemporaryDirectory", owned_temporary)
    monkeypatch.setattr(archive, "initialize_archive", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    assert len(web_wire_corpus.serialized_corpus()) == 936
    assert len(created) == 1
    assert not any(tmp_path.iterdir())


def test_differential_negative_corpus_contains_only_original_authority_refusals(original_models):
    entries = web_wire_corpus.malformed_serialized_corpus()
    assert len(entries) == 2000
    assert len({entry["case_id"] for entry in entries}) == len(entries)
    assert {entry["definition"] for entry in entries} == build_contracts()["definitions"].keys()
    identities = set()
    for entry in entries:
        name, value = entry["definition"], entry["value"]
        identities.add(json.dumps([name, value], sort_keys=True))
        if name in {"ReadCapability", "_Projection", "_SchemaOne", "AttemptState"}:
            alias = {
                "ReadCapability": ReadCapability,
                "_Projection": _Projection,
                "_SchemaOne": _SchemaOne,
                "AttemptState": AttemptState,
            }[name]
            validate = TypeAdapter(alias).validate_python
        else:
            validate = (
                partial(validate_payload, name)
                if name in AUTHORITIES
                else partial(web_wire_corpus._validate_original, original_models[name])
            )
        with pytest.raises((ValueError, TypeError)):
            validate(value)
    assert len(identities) == len(entries)
    # Accepted original cases must never become negatives merely for coverage.
    assert json.dumps(["EmptyPayload", {}], sort_keys=True) not in identities
    assert (
        json.dumps(["RequestSyncSubmission", {"selectors": []}], sort_keys=True) not in identities
    )
    assert any(
        entry["definition"] == "ClientOperation"
        and isinstance(entry["value"], dict)
        and entry["value"].get("transaction_ids") == [None]
        for entry in entries
    )
    assert any(
        entry["definition"] == "IndexedManifestFilesPayload"
        and isinstance(entry["value"], dict)
        and type(entry["value"].get("projection")) is int
        and entry["value"]["projection"] == 1
        for entry in entries
    )


def test_library_semantic_negatives_remain_present_under_the_shared_corpus_budget():
    entries = web_wire_corpus.malformed_serialized_corpus()
    for definition, field, invalid in (
        ("VerificationConfig", "hash_new_content", False),
        ("RequestVerificationConfig", "hash_new_content", False),
        ("RepairConfig", "retired_instance_grace_hours", 167),
        ("RequestRepairConfig", "retired_instance_grace_hours", 167),
        ("ProductPolicy", "maximum_revisions", 4),
        ("RequestProductPolicy", "maximum_revisions", 4),
    ):
        assert any(
            entry["definition"] == definition
            and isinstance(entry["value"], dict)
            and entry["value"].get(field) == invalid
            for entry in entries
        ), (definition, field)
    for definition in ("LibraryInterchange", "RequestLibraryInterchange"):
        assert any(
            entry["definition"] == definition
            and isinstance(entry["value"], dict)
            and "schema_version" not in entry["value"]
            for entry in entries
        )
        assert any(
            entry["definition"] == definition
            and isinstance(entry["value"], dict)
            and isinstance(entry["value"].get("repositories"), list)
            and len(entry["value"]["repositories"]) == 2
            and entry["value"]["repositories"][0]["id"] == entry["value"]["repositories"][1]["id"]
            for entry in entries
        )


def test_observation_semantic_negatives_survive_the_bounded_differential_corpus():
    entries = web_wire_corpus.malformed_serialized_corpus()
    for invalid in ("18446744073709551616", "1\n", "\uff11"):
        assert any(
            row["definition"] == "JobMeasurement"
            and isinstance(row["value"], dict)
            and row["value"].get("value") == invalid
            for row in entries
        ), invalid
    assert any(
        row["definition"] == "JobMeasurement"
        and isinstance(row["value"], dict)
        and row["value"].get("metric") == "transferred_bytes"
        and row["value"].get("total") is not None
        for row in entries
    )
    for definition in (
        "ProgressEventData",
        "JobAttemptObservation",
        "JobProgressSnapshot",
        "JobEventPage",
    ):
        assert any(row["definition"] == definition for row in entries), definition
