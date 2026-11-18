"""Closed manifest3 data vectors; no Root/SQL/native/NFS qualification."""

import json
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any, cast

import pytest

from hfcache import storage_provider_context_manifest as codec
from hfcache.storage_provider_intake import decode_execution_intake
from tests.fixtures.examples import storage_provider_context_manifest_document

GOLDEN = Path("tests/fixtures/schemas/private/storage-provider-context-manifest.json")


def document() -> dict[str, Any]:
    return cast("dict[str, Any]", storage_provider_context_manifest_document())


def test_manifest3_golden_preserves_exact_outer2_lf_and_inner1():
    value = document()
    raw = codec.encode_context_manifest(value)
    assert GOLDEN.read_bytes() == raw
    parsed = codec.decode_context_manifest(raw)
    outer = value["intake_json"].encode()
    assert outer.endswith(b"\n")
    assert parsed.intake == decode_execution_intake(len(outer).to_bytes(4, "big") + outer)
    assert parsed.intake.canonical_bytes == outer
    assert parsed.canonical_bytes == raw
    assert parsed.phase == "validate"
    assert parsed.creation_evidence is None
    assert json.loads(parsed.validation_policy_bytes) == value["validation_policy"]
    assert not any(hasattr(parsed, key) for key in ("validate", "commit_guard", "ready", "issuer"))
    with pytest.raises(FrozenInstanceError):
        cast("Any", parsed).phase = "initialize-parent"


@pytest.mark.parametrize(
    "key", ["message_json", "inventory", "inventory_digest", "qualified", "issuer"]
)
def test_context_manifest_has_no_independent_intent_or_authority_fields(key):
    value = document()
    value[key] = None
    with pytest.raises(codec.ProviderContextManifestError):
        codec.encode_context_manifest(value)


@pytest.mark.parametrize(
    "mutation",
    [
        "version-bool",
        "intake-no-lf",
        "policy-bool",
        "policy-digest",
        "parent-pid-bool",
        "child-zero",
        "lock-path",
        "lock-mode",
        "wrong-phase",
        "creation",
        "missing",
    ],
)
def test_closed_fields_never_coerce_or_supply_phase_authority(mutation):
    value = document()
    if mutation == "version-bool":
        value["schema_version"] = True
    elif mutation == "intake-no-lf":
        value["intake_json"] = value["intake_json"].rstrip()
    elif mutation == "policy-bool":
        value["validation_policy"]["version"] = True
    elif mutation == "policy-digest":
        value["validation_policy_digest"] = "f" * 64
    elif mutation == "parent-pid-bool":
        value["parent"]["pid"] = True
    elif mutation == "child-zero":
        value["child"]["uid"] = 0
    elif mutation == "lock-path":
        value["lock"]["path"] = "/run/hfcache/../original.lock"
    elif mutation == "lock-mode":
        value["lock"]["parent_mode"] = 0o10000
    elif mutation == "wrong-phase":
        value["phase"] = "initialize-archive"
    elif mutation == "creation":
        value["creation"] = {"ready": True}
    elif mutation == "missing":
        del value["parent"]
    with pytest.raises(codec.ProviderContextManifestError):
        codec.encode_context_manifest(value)


def test_canonical_shape_and_duplicate_keys_are_strict():
    raw = codec.encode_context_manifest(document())
    for bad in [
        b" " + raw,
        raw.rstrip(),
        raw.replace(b'"schema_version": 3', b'"schema_version": 3, "schema_version": 3'),
        b"[" * 2000 + b"]" * 2000,
    ]:
        with pytest.raises(codec.ProviderContextManifestError):
            codec.decode_context_manifest(bad)


def test_size_bound_precedes_json_allocation(monkeypatch):
    def denied(*_args, **_kwargs):
        pytest.fail("oversized manifest reached JSON allocation")

    monkeypatch.setattr(codec.json, "loads", denied)
    with pytest.raises(codec.ProviderContextManifestError):
        codec.decode_context_manifest(b"x" * (codec.MAX_CONTEXT_MANIFEST_BYTES + 1))
