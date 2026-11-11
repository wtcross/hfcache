"""Decision 167: observations never impersonate live truth or empty success."""

import pytest
from pydantic import ValidationError

from hfcache.read_models import READ_CAPABILITIES, IndexedRead, ReadObservation, ReadProfile
from hfcache.services.mcp_queries import MetadataRead
from tests.fixtures import examples


def observation(**updates):
    return {
        "controller_id": examples.ARCHIVE_ID,
        "archive_id": examples.ARCHIVE_ID,
        "target_id": "default",
        "catalog_generation": 1,
        "policy_fingerprint": "a" * 64,
        "curation_fingerprint": "b" * 64,
        "state": "current_as_observed",
        "coverage": "complete",
        "last_complete_reconciliation": "2026-11-10T12:00:00Z",
        "observed_at": dict.fromkeys(
            ("inventory", "metadata", "reports", "health", "policy"), "2026-11-10T12:00:00Z"
        ),
        **updates,
    }


def test_observed_contract_roundtrip_is_independent_of_durable_schema():
    value = ReadObservation.model_validate(observation())
    assert ReadObservation.model_validate_json(value.model_dump_json()) == value
    assert value.state == "current_as_observed"
    assert value.target_id == "default"


@pytest.mark.parametrize(
    "updates",
    [
        {"target_id": "other"},
        {"catalog_generation": True},
        {"catalog_generation": 0},
        {"catalog_generation": None},
        {"state": "live_verified"},
        {"policy_fingerprint": None},
        {"curation_fingerprint": None},
        {"last_complete_reconciliation": None},
        {"state": "initializing"},
        {"coverage": "unknown"},
        {"unexpected": "accepted"},
    ],
)
def test_invalid_observation_refuses(updates):
    with pytest.raises(ValidationError):
        ReadObservation.model_validate(observation(**updates))


def envelope():
    return {
        "command": "library",
        "run_id": examples.RUN,
        "started_at": "2026-11-10T12:00:00Z",
        "completed_at": "2026-11-10T12:00:00Z",
        "outcome": "success",
        "exit_code": 0,
        "data": {},
    }


def test_initializing_and_unavailable_are_not_successful_empty_inventory():
    for state in ("initializing", "unavailable"):
        value = ReadObservation.model_validate(
            observation(
                catalog_generation=None,
                state=state,
                coverage="incomplete",
                last_complete_reconciliation=None,
            )
        )
        with pytest.raises(ValidationError, match="usable generation"):
            IndexedRead.model_validate(
                {"request_id": "owned", "observation": value, "envelope": envelope()}
            )


def test_legacy_and_indexed_wrappers_refuse_other_read_schema():
    legacy = MetadataRead.model_validate(
        {
            "request_id": "owned",
            "archive_id": examples.ARCHIVE_ID,
            "config_fingerprint": "a" * 64,
            "envelope": envelope(),
        }
    )
    indexed = IndexedRead.model_validate(
        {"request_id": "owned", "observation": observation(), "envelope": envelope()}
    )
    assert legacy.schema_version == 1
    assert indexed.schema_version == 2
    assert indexed.envelope.schema_version == legacy.envelope.schema_version == 1
    for model, valid, wrong in ((MetadataRead, legacy, 2), (IndexedRead, indexed, 1)):
        with pytest.raises(ValidationError, match="schema_version"):
            model.model_validate({**valid.model_dump(), "schema_version": wrong})
    with pytest.raises(ValidationError):
        MetadataRead.model_validate(indexed.model_dump())
    with pytest.raises(ValidationError):
        IndexedRead.model_validate(legacy.model_dump())


def test_failed_scan_can_retain_generation_without_claiming_complete_coverage():
    value = ReadObservation.model_validate(observation(state="stale", coverage="incomplete"))
    assert value.catalog_generation == 1
    assert value.last_complete_reconciliation is not None


@pytest.mark.parametrize("version", [True, False, 2.0, "2", None, 0, 1, 3])
def test_indexed_read_version_requires_exact_supported_integer(version):
    value = {"request_id": "owned", "observation": observation(), "envelope": envelope()}
    assert IndexedRead.model_validate(value).schema_version == 2
    with pytest.raises(ValidationError, match="schema_version"):
        IndexedRead.model_validate({**value, "schema_version": version})


@pytest.mark.parametrize(
    "state", ["current_as_observed", "refresh_pending", "stale", "unavailable"]
)
@pytest.mark.parametrize(
    "missing",
    [
        "policy_fingerprint",
        "curation_fingerprint",
        "last_complete_reconciliation",
        "inventory",
        "policy",
    ],
)
def test_usable_generation_always_has_imported_provenance(state, missing):
    value = observation(state=state)
    if missing in value["observed_at"]:
        value["observed_at"][missing] = None
    else:
        value[missing] = None
    with pytest.raises(ValidationError, match="Usable generation"):
        ReadObservation.model_validate(value)


@pytest.mark.parametrize("field", ["schema_version", "read_schema_version"])
@pytest.mark.parametrize("value", [True, 2.0, "2", None, 1, 3])
def test_profile_handshake_requires_exact_versions(field, value):
    profile = ReadProfile(
        schema_version=2,
        profile="indexed",
        read_schema_version=2,
        controller_id=examples.ARCHIVE_ID,
        archive_id=examples.ARCHIVE_ID,
        target_id="default",
        capabilities=READ_CAPABILITIES,
    )
    with pytest.raises(ValidationError):
        ReadProfile.model_validate(profile.model_dump(mode="json") | {field: value})


@pytest.mark.parametrize(
    "capabilities",
    [
        [],
        ["library"] * 7,
        ["catalog", "library", "inventory", "publications", "reports", "status", "estimate"],
        ["library", "catalog", "inventory", "publications", "reports", "status", "write"],
    ],
)
def test_profile_handshake_preserves_exact_ordered_capabilities(capabilities):
    profile = ReadProfile(
        schema_version=2,
        profile="indexed",
        read_schema_version=2,
        controller_id=examples.ARCHIVE_ID,
        archive_id=examples.ARCHIVE_ID,
        target_id="default",
        capabilities=READ_CAPABILITIES,
    )
    with pytest.raises(ValidationError):
        ReadProfile.model_validate(profile.model_dump(mode="json") | {"capabilities": capabilities})


@pytest.mark.parametrize("field", tuple(ReadProfile.model_fields))
def test_profile_handshake_requires_every_declared_field(field):
    payload = ReadProfile(
        schema_version=2,
        profile="indexed",
        read_schema_version=2,
        controller_id=examples.ARCHIVE_ID,
        archive_id=examples.ARCHIVE_ID,
        target_id="default",
        capabilities=READ_CAPABILITIES,
    ).to_payload()
    del payload[field]
    with pytest.raises(ValidationError):
        ReadProfile.model_validate(payload)
