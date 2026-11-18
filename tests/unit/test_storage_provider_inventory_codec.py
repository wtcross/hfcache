"""INV-026: private data grammars, not live NFS/native publication authority."""

import copy
import hashlib
import json
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from hfcache.models import serialize
from hfcache.storage_provider_inventory_codec import (
    MAX_CONTEXT_BYTES,
    MAX_IDENTITY_BYTES,
    ProviderInventoryError,
    canonical,
    decode_execution_context,
    decode_identity_evidence,
    encode_execution_context,
    encode_identity_evidence,
    require_context_message,
)
from tests.fixtures.examples import (
    PROVIDER_INVENTORY_AT,
    PROVIDER_INVENTORY_CONTROLLER,
    storage_provider_execution_context,
    storage_provider_identity_evidence,
)
from tests.fixtures.examples import (
    storage_provider_context_document as context_document,
)
from tests.fixtures.examples import (
    storage_provider_identity_document as identity_document,
)

# Retained aliases used by the separate SQL fixtures.
CONTROLLER = PROVIDER_INVENTORY_CONTROLLER
AT = PROVIDER_INVENTORY_AT


def edit_native(document, change):
    value = copy.deepcopy(document)
    receipt = json.loads(value["receipt_json"])
    evidence = json.loads(receipt["evidence_json"])
    change(evidence)
    raw = serialize(evidence).encode()
    receipt["evidence_json"] = raw.decode()
    receipt["evidence_digest"] = hashlib.sha256(raw).hexdigest()
    receipt["observation"]["evidence_digest"] = hashlib.sha256(
        b"hfcache-storage-validation-v1\0" + raw
    ).hexdigest()
    value["receipt_json"] = serialize(receipt)
    return value


@pytest.mark.parametrize("ready", [True, False])
def test_identity_data_binds_actual_private_native_body_not_public_health(ready):
    value, message = identity_document(ready=ready)
    raw = encode_identity_evidence(value, message=message)
    evidence = decode_identity_evidence(raw, message=message)
    assert message.request is not None
    assert evidence.physical_core == (message.request.archive_id, "192.0.2.4", "0x22", "10")
    assert evidence.receipt.evidence_bytes is not None
    assert "message_json" not in json.loads(raw)
    assert len(raw) < MAX_IDENTITY_BYTES


def test_server_filesystem_id_preserves_both_limbs_and_rejects_mixed_provenance():
    fsid = "nfs4:0000000000000000:ffffffffffffffff"
    document, message = identity_document(physical=(fsid, "10"))
    assert decode_identity_evidence(canonical(document), message=message).filesystem_id == fsid
    owner = {
        "target_id": "default",
        "archive_id": "abababab-abab-4bab-8bab-abababababab",
        "endpoint": "192.0.2.5",
        "filesystem_id": "0x1",
        "root_inode": "20",
    }
    document, message = identity_document(physical=(fsid, "10"), inventory=[owner])
    with pytest.raises(ProviderInventoryError):
        decode_identity_evidence(canonical(document), message=message)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", True),
        ("boot_id", "wrong"),
        ("epoch_digest", "wrong"),
        ("selection_digest", 1),
        ("receipt_json", {}),
        ("extra", True),
    ],
)
def test_identity_closed_outer_grammar(field, value):
    document, message = identity_document()
    document[field] = value
    with pytest.raises(ProviderInventoryError):
        decode_identity_evidence(canonical(document), message=message)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("archive_id", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        ("target_id", "other"),
        ("request_digest", "a" * 64),
        ("root_inode", "18446744073709551616"),
        ("root_inode", "010"),
        ("filesystem_id", "0x00"),
        ("filesystem_id", "nfs4:0:1"),
        ("filesystem_id", "nfs4:0000000000000000:FFFFFFFFFFFFFFFF"),
        ("endpoint", "192.000.2.4"),
        ("source", "nas.invalid:/other"),
        ("mount_root", "/other"),
        ("host_mount_id", True),
        ("host_options", ["rw", "rw"]),
        ("extra", 1),
    ],
)
def test_identity_rehashed_native_facts_must_match_exact_scope(field, value):
    document, message = identity_document()
    document = edit_native(document, lambda body: body["identity"].__setitem__(field, value))
    with pytest.raises(ProviderInventoryError):
        decode_identity_evidence(canonical(document), message=message)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("identity_current", False),
        ("identity_current", 1),
        ("spec_digest", "a" * 64),
        ("inventory_digest", "a" * 64),
        ("ready", False),
        ("validation_policy_digest", "a" * 64),
        ("probe_scope_entered", False),
        ("checks", []),
    ],
)
def test_identity_rehashed_native_validation_binding(field, value):
    document, message = identity_document()
    document = edit_native(document, lambda body: body.__setitem__(field, value))
    with pytest.raises(ProviderInventoryError):
        decode_identity_evidence(canonical(document), message=message)


def test_identity_requires_original_exact_message_not_claim_digest_alone():
    document, message = identity_document()
    with pytest.raises(ProviderInventoryError):
        decode_identity_evidence(canonical(document), message=replace(message, owner_id="e" * 32))
    with pytest.raises(TypeError):
        cast("Any", decode_identity_evidence)(canonical(document))


def test_context_complete_shape_and_exact_inner_message():
    value, message = context_document()
    context = decode_execution_context(encode_execution_context(value))
    require_context_message(context, message)
    assert len(context.owners) == 2
    assert context.owners[0].original
    assert context.owners[1].identity is None
    with pytest.raises(ProviderInventoryError):
        require_context_message(context, replace(message, owner_id="e" * 32))


@pytest.mark.parametrize(
    "change",
    [
        lambda value: value["owners"].pop(0),
        lambda value: value["owners"].reverse(),
        lambda value: value["owners"][0].update(identity=None),
        lambda value: value["owners"][1].update(possibly_realized=True),
        lambda value: value["owners"][0].update(original=1),
        lambda value: value.update(inventory_digest="a" * 64),
        lambda value: value.update(extra=True),
    ],
)
def test_context_omitted_unknown_original_or_extra_data_refuses(change):
    value, _ = context_document()
    change(value)
    with pytest.raises(ProviderInventoryError):
        decode_execution_context(canonical(value))


def test_private_documents_are_bounded_canonical_and_duplicate_key_free():
    identity, message = identity_document()
    raw = encode_identity_evidence(identity, message=message)
    for invalid in (
        raw + b" ",
        raw.replace(b'"schema_version":1', b'"schema_version":1,"schema_version":1'),
        b"x" * (MAX_IDENTITY_BYTES + 1),
    ):
        with pytest.raises(ProviderInventoryError):
            decode_identity_evidence(invalid, message=message)
    context, _ = context_document()
    raw = encode_execution_context(context)
    for invalid in (raw + b" ", b"x" * (MAX_CONTEXT_BYTES + 1)):
        with pytest.raises(ProviderInventoryError):
            decode_execution_context(invalid)


def test_private_golden_documents():
    base = Path("tests/fixtures/schemas/private")
    identity = storage_provider_identity_evidence()
    _, message = identity_document()
    context = storage_provider_execution_context()
    assert (
        base / "storage-provider-identity-evidence.json"
    ).read_bytes() == encode_identity_evidence(identity, message=message)
    assert (
        base / "storage-provider-execution-context.json"
    ).read_bytes() == encode_execution_context(context)


def test_stdlib_codec_runs_under_actual_host_python312():
    script = """import json,pathlib,sys,types
root=pathlib.Path.cwd();package=types.ModuleType('hfcache');package.__path__=[str(root/'src/hfcache')];sys.modules['hfcache']=package
from hfcache.storage_provider_inventory_codec import (
    decode_execution_context,decode_identity_evidence)
from hfcache.storage_provider_protocol import decode_request,encode_request
data=(root/'tests/fixtures/schemas/private/storage-provider-execution-context.json').read_bytes()
assert len(decode_execution_context(data).owners)==2
request=json.loads((root/'tests/fixtures/schemas/storage-provider-request.json').read_bytes())
message=decode_request(encode_request({'schema_version':1,'controller_id':'11111111-1111-4111-8111-111111111111','operation_id':request['operation_id'],'owner_id':'2'*32,'request_digest':json.loads(data)['request_digest'],'command':'execute','request':request}))
identity=(root/'tests/fixtures/schemas/private/storage-provider-identity-evidence.json').read_bytes()
assert decode_identity_evidence(identity,message=message).filesystem_id=='0x22'
assert not {'pydantic','sqlite3','hfcache.config'}.intersection(sys.modules)
"""
    completed = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", script], check=False, capture_output=True
    )
    assert completed.returncode == 0, completed.stderr
