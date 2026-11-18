"""An original checkpoint binds observed facts to one exact validation claim."""

from __future__ import annotations

import hashlib
import io
import json
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from hfcache import storage_mounts, storage_provider_context_manifest
from hfcache import storage_provider_stage as stage
from hfcache.storage_models import StorageProviderPolicy, storage_spec_digest
from hfcache.storage_provider_context_manifest import (
    OriginalCheckpointInputError,
    ProviderContextManifestError,
    decode_context_manifest,
    decode_original_checkpoint_input,
    encode_original_checkpoint_input,
)
from hfcache.storage_provider_contract import StorageProviderRequest
from hfcache.storage_provider_inventory_codec import canonical
from hfcache.storage_provider_original_checkpoint import (
    MAX_ORIGINAL_CHECKPOINT_BYTES,
    OriginalCheckpointError,
    OriginalCheckpointReply,
    bind_original_checkpoint_result,
    decode_original_checkpoint,
    decode_original_checkpoint_reply,
    encode_original_checkpoint,
    encode_original_checkpoint_reply,
)
from hfcache.storage_provider_protocol import _canonical as canonical_reply_evidence
from hfcache.storage_provider_protocol import decode_reply, encode_reply
from tests.fixtures.examples import (
    PROVIDER_INVENTORY_AT,
    storage_provider_context_manifest_document,
    storage_provider_identity_document,
    storage_provider_launch,
    storage_provider_request,
)

if TYPE_CHECKING:
    from types import ModuleType


def checkpoint_document(*, original=True, action="validate", server=None):
    request = storage_provider_request()
    raw = request.model_dump(mode="json")
    raw["action"] = action
    if original or server is not None:
        policy = raw["policy"]
        spec = raw["spec"]
        snapshot = spec["snapshot"]
        if original:
            policy["original_binding_id"] = spec["binding_id"]
            spec["original_root"] = "/srv/example/adopted"
            raw["target_id"] = snapshot["target_id"] = "default"
        if server is not None:
            policy["bindings"][0]["nfs"]["server"] = server
            snapshot["binding"]["server"] = server
        policy_digest = StorageProviderPolicy.model_validate(policy).digest
        raw["provider_policy_digest"] = snapshot["provider_policy_digest"] = policy_digest
        raw["spec_digest"] = storage_spec_digest(type(request.spec).model_validate(spec))
    request = StorageProviderRequest.model_validate(raw)
    document, message = storage_provider_identity_document(request)
    receipt = json.loads(document["receipt_json"])
    identity = json.loads(receipt["evidence_json"])["identity"]
    return {
        "schema_version": 1,
        "kind": "storage-provider-original-checkpoint",
        "controller_id": message.controller_id,
        "selection_digest": document["selection_digest"],
        "epoch_digest": document["epoch_digest"],
        "boot_id": document["boot_id"],
        "operation_id": message.operation_id,
        "owner_id": message.owner_id,
        "request_digest": message.request_digest,
        "observed_at": PROVIDER_INVENTORY_AT,
        "identity": identity,
        "inspection": {
            "pid": 1024,
            "start_ticks": 40000,
            "cgroup": "/system.slice/hfcache-storage-provider.service/"
            f"payload-{message.operation_id}-original-checkpoint",
        },
    }, message


def test_checkpoint_preserves_original_identity_and_exact_claim():
    document, message = checkpoint_document()
    raw = encode_original_checkpoint(document, message=message)
    observed = decode_original_checkpoint(raw, message=message)
    assert message.request is not None
    assert observed.physical_core == (message.request.archive_id, "192.0.2.4", "0x22", "10")
    assert observed.message == message
    assert observed.scope.selection_digest == document["selection_digest"]
    assert (
        observed.digest
        == hashlib.sha256(b"hfcache-storage-provider-original-checkpoint-v1\0" + raw).hexdigest()
    )
    with pytest.raises(OriginalCheckpointError):
        decode_original_checkpoint(raw, message=replace(message, owner_id="3" * 32))


@pytest.mark.parametrize("change", [None, "kind", "custody_digest", "phase", "date", "message"])
def test_observed_reply_requires_the_exact_checkpoint_and_custody_projection(change):
    document, message = checkpoint_document()
    facts = decode_original_checkpoint(
        encode_original_checkpoint(document, message=message), message=message
    )
    proof = OriginalCheckpointReply(facts, "c" * 64)
    body = json.loads(encode_original_checkpoint_reply(proof))
    reply: dict[str, object] = {
        "schema_version": 1,
        "controller_id": message.controller_id,
        "operation_id": message.operation_id,
        "owner_id": message.owner_id,
        "request_digest": message.request_digest,
        "command": "execute",
        "phase": "observed",
        "observed_at": facts.observed_at,
    }
    if change == "kind":
        body["kind"] = "storage-provider-ready"
    elif change == "custody_digest":
        body["custody_digest"] = "q" * 64
    elif change == "phase":
        reply["phase"] = "accepted"
    elif change == "date":
        reply["observed_at"] = "2020-01-01T00:00:00.000000Z"
    elif change == "message":
        reply["message"] = "host path"
    raw = canonical_reply_evidence(body)
    reply.update(evidence_json=raw.decode(), evidence_digest=hashlib.sha256(raw).hexdigest())
    receipt = decode_reply(encode_reply(reply))
    if change is None:
        assert decode_original_checkpoint_reply(receipt, message=message) == proof
    else:
        with pytest.raises(OriginalCheckpointError):
            decode_original_checkpoint_reply(receipt, message=message)


@pytest.mark.parametrize("scope", [{"original": False}, {"action": "realize"}])
def test_checkpoint_refuses_nonoriginal_or_other_actions(scope):
    document, message = checkpoint_document(**scope)
    with pytest.raises(OriginalCheckpointError):
        encode_original_checkpoint(document, message=message)


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row.update(ready=True),
        lambda row: row.update(schema_version=True),
        lambda row: row.update(observed_at="2026-11-12T00:00:00Z"),
        lambda row: row.update(selection_digest="x" * 64),
        lambda row: row.update(request_digest="1" * 64),
        lambda row: row["identity"].update(archive_id="1" * 36),
        lambda row: row["identity"].update(source="nas.example.test:/other"),
        lambda row: row["identity"].update(endpoint="192.0.2.6"),
        lambda row: row["inspection"].update(cgroup="/user.slice/other"),
        lambda row: row["inspection"].update(pid=1),
        lambda row: row["inspection"].update(start_ticks=True),
        lambda row: row["inspection"].update(fenced=True),
    ],
)
def test_checkpoint_refuses_changed_scope_and_outcome_fields(change):
    document, message = checkpoint_document()
    change(document)
    with pytest.raises(OriginalCheckpointError):
        encode_original_checkpoint(document, message=message)


def test_original_checkpoint_refuses_wrong_numeric_server_even_with_matching_mount_views():
    document, message = checkpoint_document(server="192.0.2.5")
    with pytest.raises(OriginalCheckpointError):
        encode_original_checkpoint(document, message=message)


def test_original_checkpoint_strict_canonical_bound():
    document, message = checkpoint_document()
    original = canonical(document)
    for invalid in (
        original + b"\n",
        original.replace(b'"schema_version":1', b'"schema_version":1,"schema_version":1'),
        b" " * (MAX_ORIGINAL_CHECKPOINT_BYTES + 1),
    ):
        with pytest.raises(OriginalCheckpointError):
            decode_original_checkpoint(invalid, message=message)


def test_original_checkpoint_golden():
    document, message = checkpoint_document()
    golden = Path("tests/fixtures/schemas/private/storage-provider-original-checkpoint.json")
    assert golden.read_bytes() == encode_original_checkpoint(document, message=message)


def checkpoint_input(*, original=True):
    document, message = checkpoint_document(original=original)
    metadata = storage_provider_context_manifest_document()
    parent = metadata["parent"]
    assert isinstance(parent, dict)
    parent["boot_id"] = document["boot_id"]
    return {
        "schema_version": 1,
        "kind": "storage-provider-original-checkpoint-input",
        "message_json": message.canonical_bytes.decode(),
        "selection_digest": document["selection_digest"],
        "epoch_digest": document["epoch_digest"],
        **{key: metadata[key] for key in ("parent", "child", "lock")},
    }, message


def test_checkpoint_input_keeps_exact_original_claim_and_separates_manifest_formats():
    value, message = checkpoint_input()
    parsed = decode_original_checkpoint_input(encode_original_checkpoint_input(value))
    assert parsed.message == message
    assert parsed.scope.epoch_digest == value["epoch_digest"]
    with pytest.raises(ProviderContextManifestError):
        decode_context_manifest(parsed.canonical_bytes)
    with pytest.raises(OriginalCheckpointInputError):
        encode_original_checkpoint_input(checkpoint_input(original=False)[0])


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row.update(inventory=[]),
        lambda row: row.update(schema_version=True),
        lambda row: row.update(creation=None),
        lambda row: row.update(message_json=row["message_json"].rstrip()),
        lambda row: row["parent"].update(pid=True),
        lambda row: row["child"].update(uid=0),
        lambda row: row["lock"].update(path="/run/../tmp/redirected"),
    ],
)
def test_checkpoint_input_refuses_write_context_and_unqualified_donor_fields(change):
    value, _ = checkpoint_input()
    change(value)
    with pytest.raises(OriginalCheckpointInputError):
        encode_original_checkpoint_input(value)


def test_original_checkpoint_result_binds_exact_input_and_observed_child():
    value, _ = checkpoint_input()
    sealed = decode_original_checkpoint_input(encode_original_checkpoint_input(value))
    expected, message = checkpoint_document()
    result = {
        "schema_version": 1,
        "input_sha256": hashlib.sha256(sealed.canonical_bytes).hexdigest(),
        "observed_at": expected["observed_at"],
        "identity": expected["identity"],
    }
    raw = canonical(result)
    frame = len(raw).to_bytes(4, "big") + raw
    child = expected["inspection"]
    observed = bind_original_checkpoint_result(frame, sealed=sealed, **child)
    assert observed.canonical_bytes == encode_original_checkpoint(expected, message=message)

    altered, _ = checkpoint_input()
    altered["parent"]["pid"] += 1
    other = decode_original_checkpoint_input(encode_original_checkpoint_input(altered))
    with pytest.raises(OriginalCheckpointError):
        bind_original_checkpoint_result(frame, sealed=other, **child)
    for invalid in (frame + b"\n", frame[1:], b"\x00\x00\x00\x00"):
        with pytest.raises(OriginalCheckpointError):
            bind_original_checkpoint_result(invalid, sealed=sealed, **child)


@pytest.mark.parametrize("present", [True, False])
def test_dedicated_checkpoint_launch_never_adds_a_write_rule(monkeypatch, present):
    value, message = checkpoint_input()
    request = message.request
    assert request is not None
    assert request.original_root is not None
    point = Path(request.original_root)
    raw = encode_original_checkpoint_input(value)
    launch = storage_provider_launch()
    launch.update(value["child"])
    launch["schema_version"] = 4
    modules: dict[str, ModuleType] = {
        "storage_provider_context_manifest": storage_provider_context_manifest,
        "storage_mounts": storage_mounts,
    }
    mountinfo = (
        f"20 1 0:42 / {point} rw,nosuid,nodev,noexec - nfs4 "
        f"{request.server}:{request.parent_export} rw,vers=4.2,hard,"
        "proto=tcp,sec=sys,addr=192.0.2.4\n"
    ).encode()
    monkeypatch.setattr(stage, "_protected_bytes", lambda *_: raw)

    def opened(path, *_args, **_kwargs):
        assert path == Path("/proc/self/mountinfo")
        return io.BytesIO(mountinfo if present else b"")

    monkeypatch.setattr(Path, "open", opened)
    _, readonly, writable = stage._sandbox_inputs(launch, modules)
    assert not writable
    assert (point in readonly) is present
    launch["schema_version"] = 3
    with pytest.raises(ProviderContextManifestError):
        stage._manifest_scope(raw, launch, modules)
    with pytest.raises(OriginalCheckpointInputError):
        stage._manifest_scope(
            storage_provider_context_manifest._native(storage_provider_context_manifest_document()),
            launch | {"schema_version": 4},
            modules,
        )
