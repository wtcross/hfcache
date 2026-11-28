"""Independent original-model corpus coverage and disposable-factory boundaries."""

import json
import socket
from functools import partial
from importlib import import_module
from tempfile import TemporaryDirectory

import pytest
from pydantic import BaseModel, TypeAdapter

from hfcache import archive
from hfcache.client_qualified_models import ClientQualifiedRead
from hfcache.indexed_wire_models import (
    IndexedManifestFilesPayload,
    IndexedRunReportPayload,
    _Projection,
    _SchemaOne,
)
from hfcache.job_contract import AttemptState
from hfcache.qualified_read_models import QualifiedLibraryPayload, validate_qualified_binding
from hfcache.read_models import ReadCapability
from hfcache.wire_registry import (
    AUTHORITIES,
    QUALIFIED_ROUTES,
    ROUTES,
    request_authorities,
    validate_payload,
)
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
        "hfcache.client_qualified_models",
        "hfcache.read_models",
        "hfcache.indexed_wire_models",
        "hfcache.qualified_read_models",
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
        "hfcache.storage_models",
        "hfcache.storage_provider_contract",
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
    assert len(corpus) == 1194
    assert len({entry["case_id"] for entry in corpus}) == len(corpus)
    names = {entry["definition"] for entry in corpus}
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


def test_qualified_routes_have_independent_selected_sql_responses(corpus):
    frames = [entry for entry in corpus if entry["definition"] == "ClientQualifiedRead"]
    for route in QUALIFIED_ROUTES:
        samples = [entry for entry in corpus if entry["case_id"].endswith("-" + route.id)]
        assert samples, route.id
        for entry in samples:
            if route.response_kind == "raw":
                assert entry["definition"] == route.success
            else:
                assert entry in frames
                frame = ClientQualifiedRead.model_validate(entry["value"])
                assert frame.envelope.command in route.commands
                assert route.success is not None
                validate_qualified_binding(
                    frame, validate_payload(route.success, frame.envelope.data)
                )


def test_qualified_library_retains_per_target_local_evidence_during_outage(corpus):
    first, current, stale = [
        ClientQualifiedRead.model_validate(entry["value"])
        for entry in corpus
        if entry["case_id"].endswith("-qualified_library")
    ]
    original, second = first.observation.targets
    assert original.catalog_generation is not None
    assert second.catalog_generation is None
    assert [item.state for item in current.observation.targets] == [
        "current_as_observed",
        "current_as_observed",
    ]
    assert [item.state for item in stale.observation.targets] == ["current_as_observed", "stale"]
    live_library = QualifiedLibraryPayload.model_validate(current.envelope.data)
    stale_library = QualifiedLibraryPayload.model_validate(stale.envelope.data)
    (row,) = stale_library.rows
    live = {item.locator: item for item in live_library.rows[0].placements}
    assert set(live) == {item.locator for item in row.placements}
    colliding = [item for item in row.placements if item.locator.commit_sha == f"{11:040x}"]
    assert {item.verification_state for item in colliding} == {"verified", "failed"}
    assert {item.locator.target_id: item.availability for item in colliding} == {
        "default": "last_observed",
        second.target_id: "unavailable",
    }
    (entry,) = stale_library.search.entries
    representative = next(p for p in colliding if p.locator == entry.representative_locator)
    assert representative.membership == "retained"
    peer = next(p for p in colliding if p.locator.target_id != representative.locator.target_id)
    changed = stale_library.model_dump(mode="json")
    member = next(
        m
        for m in changed["rows"][0]["members"]
        if m["target_id"] == representative.locator.target_id
    )
    member["representative_revision"]["verification_state"] = peer.verification_state
    with pytest.raises(ValueError, match="Qualified read identity"):
        QualifiedLibraryPayload.model_validate(changed)
    member["representative_revision"]["verification_state"] = representative.verification_state
    member["current_revision"] = None
    QualifiedLibraryPayload.model_validate(changed)
    assert member["status"]["verification_state"] != representative.verification_state
    member["status"]["verification_state"] = representative.verification_state
    with pytest.raises(ValueError, match="Qualified read identity"):
        QualifiedLibraryPayload.model_validate(changed)
    member["status"] = None
    QualifiedLibraryPayload.model_validate(changed)


@pytest.mark.parametrize(
    ("route_id", "definition"),
    [
        ("qualified_files", "IndexedManifestFilesPayload"),
        ("qualified_report", "IndexedReportPayload"),
    ],
)
def test_qualified_collisions_refuse_valid_evidence_from_the_wrong_target(
    corpus, route_id, definition
):
    frames = {}
    for entry in corpus:
        if entry["case_id"].endswith("-" + route_id):
            frame = ClientQualifiedRead.model_validate(entry["value"])
            if route_id != "qualified_report" or frame.envelope.run_id == "1" * 32:
                frames.setdefault(frame.observation.targets[0].target_id, frame)
    assert len(frames) == 2
    original = frames.pop("default")
    (other,) = frames.values()
    left = validate_payload(definition, original.envelope.data)
    right = validate_payload(definition, other.envelope.data)
    if route_id == "qualified_files":
        assert isinstance(left, IndexedManifestFilesPayload)
        assert isinstance(right, IndexedManifestFilesPayload)
        assert original.publication is not None
        assert other.publication is not None
        assert original.publication.commit_sha == other.publication.commit_sha
        assert original.publication.publication_id == other.publication.publication_id
        assert original.publication.export.archive_id != other.publication.export.archive_id
        assert left.entries != right.entries
    else:
        assert isinstance(left, IndexedRunReportPayload)
        assert isinstance(right, IndexedRunReportPayload)
    assert left.source_digest != right.source_digest
    with pytest.raises(ValueError, match="Qualified read identity"):
        validate_qualified_binding(original, right)
    with pytest.raises(ValueError, match="Qualified read identity"):
        validate_qualified_binding(other, left)


def test_factory_needs_no_network_or_archive_initialization_and_cleans_its_tree(
    tmp_path, monkeypatch, corpus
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
    rebuilt = web_wire_corpus.serialized_corpus()
    assert [(entry["case_id"], entry["definition"]) for entry in rebuilt] == [
        (entry["case_id"], entry["definition"]) for entry in corpus
    ]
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


def test_storage_originals_cover_public_values_and_keep_host_authority_private(
    corpus, original_models
):
    """INV-026: explicit original DTOs precede generated coverage measurement."""
    names = {
        "StorageBindingView",
        "StorageHealthView",
        "StorageTargetView",
        "StorageTargetSpecIdentity",
        "StorageTargetActions",
        "StorageTargetsView",
        "StorageResourceProfileView",
        "ActualStoragePlacement",
        "PlacementLibraryEntryView",
        "PlacementLibraryPage",
        "JobStorageScopeView",
        "RequestRegisterStorageTarget",
        "RequestEditStorageTarget",
        "RequestBindStorageTarget",
        "RequestSelectDefaultStorageTarget",
        "RequestSavePlacementLibraryEntry",
    }
    covered = {row["definition"] for row in corpus}
    assert names <= covered
    for name in names:
        assert original_models[name].__module__ == "hfcache.storage_models"
    assert covered.isdisjoint(
        {
            "StorageProviderPolicy",
            "ApprovedStorageBinding",
            "BoundStorageSpec",
            "UnboundStorageSpec",
            "TargetSnapshot",
            "JobStorageScope",
        }
    )
    entry = next(row["value"] for row in corpus if row["definition"] == "PlacementLibraryEntryView")
    copies = entry["actual_placements"]
    assert len(copies) == 2
    assert {item["target_id"] for item in copies} == {"default", "second"}
    assert len({item["commit_sha"] for item in copies}) == 1
    assert len({item["publication_id"] for item in copies}) == 2
    profile = next(
        row["value"] for row in corpus if row["definition"] == "StorageResourceProfileView"
    )
    assert profile["provider_operations_available"] is False
    assert profile["target_aware_execution_available"] is False


@pytest.mark.parametrize(
    ("definition", "field"),
    [
        ("StorageBindingView", "binding_id"),
        ("StorageTargetView", "target_id"),
        ("StorageTargetsView", "default_target_id"),
        ("ActualStoragePlacement", "target_id"),
        ("PlacementLibraryEntryView", "desired_target_id"),
        ("JobStorageScopeView", "target_id"),
        ("RequestRegisterStorageTarget", "binding_id"),
        ("RequestBindStorageTarget", "binding_id"),
        ("RequestSelectDefaultStorageTarget", "target_id"),
        ("RequestSavePlacementLibraryEntry", "desired_target_id"),
    ],
)
def test_original_storage_target_id_grammar_is_strict_and_complete(
    corpus, original_models, definition, field
):
    value = next(row["value"] for row in corpus if row["definition"] == definition)
    model = original_models[definition]
    for accepted in ("0", "a", "target-1", "a" * 64):
        decoded = model.model_validate(value | {field: accepted})
        assert decoded.model_dump(mode="json")[field] == accepted
    for invalid in (
        "",
        "-leading",
        "Upper",
        "a" * 65,
        "target\n",
        "target\r\n",
        "target\x00",
        "\uff54arget",
        "target/path",
        "..",
        "a b",
        1,
        False,
        None,
    ):
        with pytest.raises(ValueError, match="validation error"):
            model.model_validate(value | {field: invalid})


def test_storage_strict_end_unicode_and_length_refusals_reach_differential_corpus():
    entries = web_wire_corpus.malformed_serialized_corpus()
    for definition, field in (
        ("StorageBindingView", "binding_id"),
        ("StorageTargetView", "target_id"),
        ("StorageTargetsView", "default_target_id"),
        ("ActualStoragePlacement", "target_id"),
        ("PlacementLibraryEntryView", "desired_target_id"),
        ("JobStorageScopeView", "target_id"),
        ("RequestRegisterStorageTarget", "binding_id"),
        ("RequestBindStorageTarget", "binding_id"),
        ("RequestSelectDefaultStorageTarget", "target_id"),
        ("RequestSavePlacementLibraryEntry", "desired_target_id"),
    ):
        for invalid in ("target\n", "\uff41", "a" * 65):
            assert any(
                row["definition"] == definition
                and isinstance(row["value"], dict)
                and row["value"].get(field) == invalid
                for row in entries
            ), (definition, field, invalid)
