"""Strict standalone identity and evidence descriptor boundaries."""

import hashlib
import json

import pytest
from pydantic import ValidationError

from hfcache.authority_models import (
    ImportDelegation,
    SelectionIdentity,
    decode_json,
    identity_digest,
    value_digest,
)
from hfcache.authority_sources import SourcePlan


def identity():
    return SelectionIdentity(
        archive_id="d772a32c-9efb-456f-bd35-0ac64b3a77f1",
        controller_id="8ef986aa-86ed-49b4-8e9d-8af1fd2afca1",
        lock_inode="42",
        bootstrap_digest="a" * 64,
        generation="b" * 32,
        schema_version=11,
        verification_digest="c" * 64,
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("archive_id", "D772A32C-9EFB-456F-BD35-0AC64B3A77F1"),
        ("generation", "b" * 31 + "\n"),
        ("generation", "B" * 32),
        ("schema_version", True),
        ("schema_version", 10),
        ("schema_version", "11"),
        ("lock_inode", "0"),
        ("lock_inode", "042"),
        ("lock_inode", "42\n"),
        ("lock_inode", str(2**64)),
        ("verification_digest", "c" * 63),
    ],
)
def test_identity_rejects_noncanonical_binding(field, value):
    with pytest.raises(ValidationError):
        SelectionIdentity.model_validate(identity().model_dump() | {field: value})


def test_selection_identity_roundtrip_and_marker_digest_have_one_vocabulary():
    value = identity()
    assert value.revalidated() == value
    expected = hashlib.sha256(
        json.dumps(
            value.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()
    ).hexdigest()
    assert identity_digest(value) == expected
    assert (
        SelectionIdentity.model_validate(value.model_dump() | {"schema_version": 12}).schema_version
        == 12
    )


@pytest.mark.parametrize(
    "raw",
    [
        '{"a":1,"a":2}',
        '{"n":NaN}',
        '{"n":Infinity}',
        '{"n":1e999}',
        b"\xff",
        b"\xff\xfe{\x00}\x00",
        "[" * 66 + "0" + "]" * 66,
        '"\\ud800"',
    ],
)
def test_private_json_rejects_ambiguous_nonfinite_non_utf8_or_deep_evidence(raw):
    with pytest.raises((ValueError, UnicodeError)):
        decode_json(raw)


@pytest.mark.parametrize(
    "body",
    [
        {"configuration": "/owned/config.toml"},
        {"schema_version": 2, "configuration": "/owned/config.toml"},
        {"schema_version": True, "configuration": "/owned/config.toml"},
        {"schema_version": 1, "configuration": "/owned/config.toml", "permission": True},
    ],
)
def test_source_plan_requires_exact_standalone_schema(body):
    with pytest.raises(ValidationError):
        SourcePlan.model_validate(body)


@pytest.mark.parametrize(
    "change",
    [
        {"subject": "different"},
        {"grant": "schedule-write"},
        {"password_hash": "forbidden"},
        {"schema_version": 2},
        {"source_reference": "/owned/admin\n.json"},
    ],
)
def test_delegation_is_a_closed_public_identity_projection_without_credentials(change):
    projection = {
        "authentication_method": "basic",
        "credential_class": "rest-writer",
        "subject": "actual-admin",
        "source_reference": "/owned/admin.json",
        "grant": "config-write/import",
    }
    body = {
        "schema_version": 1,
        "root_proposal_digest": "d" * 64,
        "root_guard_digest": "e" * 64,
        "subject": projection["subject"],
        "source_reference": projection["source_reference"],
        "grant": projection["grant"],
        "identity_projection_digest": value_digest(projection),
    }
    assert ImportDelegation.decode(json.dumps(body)).public_projection() == projection
    with pytest.raises(ValidationError):
        ImportDelegation.model_validate(body | change)
