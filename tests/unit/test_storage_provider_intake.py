"""Private intake data vectors; no transport, peer, Root or NFS qualification."""

import hashlib
import json
import os
import struct
import subprocess
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from typing import Any, cast

import pytest

from hfcache import storage_provider_intake as module
from hfcache.storage_provider_intake import (
    MAX_EXECUTION_INTAKE_BYTES,
    ProviderExecutionIntake,
    ProviderIntakeError,
    decode_execution_intake,
    encode_execution_intake,
    execution_intake_payload_size,
)
from hfcache.storage_provider_inventory_codec import (
    MAX_CONTEXT_BYTES,
    canonical,
    decode_execution_context,
    encode_execution_context,
)
from hfcache.storage_provider_protocol import (
    MAX_REQUEST_BYTES,
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
)
from tests.fixtures.examples import (
    storage_provider_context_document,
    storage_provider_execution_intake,
    storage_provider_identity_document,
)

GOLDEN = Path("tests/fixtures/schemas/private/storage-provider-execution-intake.json")


def frame(raw):
    return struct.pack("!I", len(raw)) + raw


def source():
    value, message = storage_provider_context_document()
    return message, decode_execution_context(encode_execution_context(value))


def test_intake2_preserves_exact_inner1_bytes_and_private_golden():
    message, context = source()
    actual = encode_execution_intake(message, context)
    body = canonical(storage_provider_execution_intake())
    assert actual == frame(body)
    assert GOLDEN.read_bytes() == body
    parsed = decode_execution_intake(actual)
    assert type(parsed) is ProviderExecutionIntake
    assert parsed.message == message
    assert parsed.context == context
    assert parsed.message.canonical_bytes == message.canonical_bytes
    assert parsed.context.canonical_bytes == context.canonical_bytes
    assert parsed.canonical_bytes == body
    assert (
        parsed.digest
        == hashlib.sha256(b"hfcache-storage-provider-execution-intake-v2\0" + body).hexdigest()
    )
    assert parsed.digest == "4ed5041124d18c1e706d51f3e75d38caf4daa22f8776d5021b55b278a96c10e0"
    assert actual[:4] == (4940).to_bytes(4, "big")
    assert encode_execution_intake(parsed.message, parsed.context) == actual
    assert not hasattr(parsed, "validate")
    assert not hasattr(parsed, "commit_guard")
    with pytest.raises(FrozenInstanceError):
        cast("Any", parsed).digest = "0" * 64


def test_exact_existing_context_and_reply1_golden_bytes_are_unchanged():
    message, context = source()
    private = GOLDEN.parent
    assert (
        private / "storage-provider-execution-context.json"
    ).read_bytes() == context.canonical_bytes
    evidence, receipt_message = storage_provider_identity_document()
    receipt_raw = evidence["receipt_json"].encode()
    receipt = decode_reply(frame(receipt_raw))
    before = encode_reply(receipt)
    decode_execution_intake(encode_execution_intake(message, context))
    assert encode_reply(receipt) == before == frame(receipt_raw)
    assert encode_request(receipt_message)[4:] == receipt_message.canonical_bytes


@pytest.mark.parametrize("field", ["controller_id", "operation_id", "owner_id", "request_digest"])
def test_context_scope_cannot_retarget_immutable_inner_message(field):
    value, message = storage_provider_context_document()
    value[field] = (
        "33333333-3333-4333-8333-333333333333"
        if field == "controller_id"
        else "9" * (64 if field == "request_digest" else 32)
    )
    context = decode_execution_context(encode_execution_context(value))
    with pytest.raises(ProviderIntakeError):
        encode_execution_intake(message, context)
    outer = storage_provider_execution_intake()
    outer["context_json"] = context.canonical_bytes.decode()
    with pytest.raises(ProviderIntakeError):
        decode_execution_intake(frame(canonical(outer)))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("archive_id", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
        ("spec_version", 9),
        ("spec_digest", "9" * 64),
    ],
)
def test_candidate_archive_and_spec_stay_exact(field, value):
    context, message = storage_provider_context_document()
    context["owners"][1][field] = value
    outer = storage_provider_execution_intake()
    outer["context_json"] = encode_execution_context(context).decode()
    with pytest.raises(ProviderIntakeError):
        decode_execution_intake(frame(canonical(outer)))
    with pytest.raises(ProviderIntakeError):
        encode_execution_intake(
            message, decode_execution_context(encode_execution_context(context))
        )


@pytest.mark.parametrize("defect", ["missing_original", "unknown_original", "possible_unknown"])
def test_intake_never_relaxes_unknown_original_or_possible_owner(defect):
    context, _ = storage_provider_context_document()
    if defect == "missing_original":
        context["owners"].pop(0)
    elif defect == "unknown_original":
        context["owners"][0]["identity"] = None
    else:
        context["owners"][1]["possibly_realized"] = True
    outer = storage_provider_execution_intake()
    outer["context_json"] = canonical(context).decode()
    with pytest.raises(ProviderIntakeError):
        decode_execution_intake(frame(canonical(outer)))


@pytest.mark.parametrize("command", ["observe", "drain"])
def test_control_message1_cannot_become_execute_intake2(command):
    message, context = source()
    value = json.loads(message.canonical_bytes)
    value["command"] = command
    value.pop("request")
    control = decode_request(encode_request(value))
    with pytest.raises(ProviderIntakeError):
        encode_execution_intake(control, context)


def test_selection_epoch_bytes_are_bound_data_not_self_qualifying_authority():
    value, message = storage_provider_context_document()
    original = decode_execution_intake(
        encode_execution_intake(message, decode_execution_context(encode_execution_context(value)))
    )
    value["selection_digest"], value["epoch_digest"] = "7" * 64, "8" * 64
    changed = decode_execution_intake(
        encode_execution_intake(message, decode_execution_context(encode_execution_context(value)))
    )
    assert changed.digest != original.digest
    assert changed.context.scope != original.context.scope
    assert not hasattr(changed, "qualifies_controller")


@pytest.mark.parametrize("which", ["message", "context", "outer"])
def test_every_inner_and_outer_representation_is_exact_canonical(which):
    outer = storage_provider_execution_intake()
    if which == "outer":
        raw = json.dumps(outer, indent=2).encode() + b"\n"
    else:
        outer[which + "_json"] += " "
        raw = canonical(outer)
    with pytest.raises(ProviderIntakeError):
        decode_execution_intake(frame(raw))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda raw: raw.replace(b'"schema_version":2', b'"schema_version":true'),
        lambda raw: raw.replace(b'"schema_version":2', b'"schema_version":2.0'),
        lambda raw: raw.replace(b'"schema_version":2', b'"schema_version":1'),
        lambda raw: raw.replace(b'"schema_version":2', b'"schema_version":3'),
        lambda raw: raw.replace(b'"schema_version":2', b'"schema_version":2,"extra":null'),
        lambda raw: raw.replace(b'"schema_version":2', b'"schema_version":2,"schema_version":2'),
        lambda raw: raw.replace(b'"context_json":', b'"context_json":[] ,"extra":'),
        lambda raw: raw.replace(b'"context_json":', b'"context_json":{} ,"extra":'),
        lambda raw: raw[:-1],
        lambda raw: raw + b" ",
        lambda raw: b" " + raw,
        lambda raw: raw.replace(b"\\n", b"\\x", 1),
        lambda raw: raw.replace(b"\\n", b"\\uXXXX", 1),
    ],
)
def test_invalid_flat_grammar_refuses_before_json_allocation(monkeypatch, mutate):
    raw = mutate(canonical(storage_provider_execution_intake()))
    monkeypatch.setattr(
        module.json,
        "loads",
        lambda *_a, **_kw: pytest.fail("JSON allocation before flat-envelope refusal"),
    )
    with pytest.raises(ProviderIntakeError):
        decode_execution_intake(frame(raw))


@pytest.mark.parametrize(
    "raw",
    [
        b'{"context_json":' + b"[" * 512 + b"]" * 512 + b"}",
        b'{"' + b"x" * (512 * 1024) + b'":0}',
        b'{"context_json":"'
        + b"x" * (2 * MAX_CONTEXT_BYTES + 1)
        + b'","message_json":"","schema_version":2}\n',
        b'{"context_json":"x\n","message_json":"","schema_version":2}\n',
        b'{"context_json":"\\',
        b'{"context_json":"\\u12',
    ],
)
def test_outer_tree_key_and_string_ceilings_precede_json_decoder(monkeypatch, raw):
    monkeypatch.setattr(
        module.json, "loads", lambda *_a, **_kw: pytest.fail("unbounded outer value allocated")
    )
    with pytest.raises(ProviderIntakeError):
        decode_execution_intake(frame(raw))


def test_flat_scan_accepts_exact_maximum_encoded_string_boundary():
    # Small pure scanner vector proves the closing quote's width is included.
    assert module._string_end(b'"\\"\\""', 0, 2) == 6
    with pytest.raises(ProviderIntakeError):
        module._string_end(b'"\\"\\"x"', 0, 2)


@pytest.mark.parametrize("raw", [b"\xff", b"\xed\xa0\x80"])
def test_invalid_utf8_or_surrogates_cannot_enter_canonical_inner_text(raw):
    payload = b'{"context_json":"' + raw + b'","message_json":"","schema_version":2}\n'
    with pytest.raises(ProviderIntakeError):
        decode_execution_intake(frame(payload))


def test_inner_duplicate_keys_and_forged_typed_projections_refuse():
    message, context = source()
    outer = storage_provider_execution_intake()
    outer["message_json"] = message.canonical_bytes.decode().replace(
        '"schema_version": 1', '"schema_version": 1, "schema_version": 1', 1
    )
    with pytest.raises(ProviderIntakeError):
        decode_execution_intake(frame(canonical(outer)))
    for changed in (replace(message, owner_id="7" * 32), cast("Any", object())):
        with pytest.raises(ProviderIntakeError):
            encode_execution_intake(changed, context)
    with pytest.raises(ProviderIntakeError):
        encode_execution_intake(message, replace(context, digest="7" * 64))


def test_frame_header_caps_truncation_and_trailing_bytes():
    assert MAX_EXECUTION_INTAKE_BYTES == 2 * (MAX_REQUEST_BYTES + MAX_CONTEXT_BYTES) + 4096
    assert (
        execution_intake_payload_size(struct.pack("!I", MAX_EXECUTION_INTAKE_BYTES))
        == MAX_EXECUTION_INTAKE_BYTES
    )
    for header in (
        b"",
        b"123",
        b"12345",
        bytes(4),
        struct.pack("!I", MAX_EXECUTION_INTAKE_BYTES + 1),
    ):
        with pytest.raises(ProviderIntakeError):
            execution_intake_payload_size(header)
    actual = encode_execution_intake(*source())
    for bad in (b"", actual[:3], actual[:-1], actual + b"x", b"\0\0\0\1x"):
        with pytest.raises(ProviderIntakeError):
            decode_execution_intake(bad)


def test_data_decoding_opens_no_files_or_sockets(monkeypatch):
    actual = encode_execution_intake(*source())
    monkeypatch.setattr(os, "open", lambda *_a, **_kw: pytest.fail("data codec opened host path"))
    assert decode_execution_intake(actual).message.command == "execute"


def test_actual_python312_stdlib_import_and_exact_byte_vector():
    script = """import pathlib,sys,types
root=pathlib.Path.cwd();package=types.ModuleType('hfcache');package.__path__=[str(root/'src/hfcache')];sys.modules['hfcache']=package
from hfcache.storage_provider_intake import decode_execution_intake,encode_execution_intake
raw=(root/'tests/fixtures/schemas/private/storage-provider-execution-intake.json').read_bytes()
value=decode_execution_intake(len(raw).to_bytes(4,'big')+raw)
assert encode_execution_intake(value.message,value.context)==len(raw).to_bytes(4,'big')+raw
assert not {'pydantic','sqlite3','hfcache.config','socket'}.intersection(sys.modules)
"""
    completed = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", script], capture_output=True, check=False
    )
    assert completed.returncode == 0, completed.stderr
