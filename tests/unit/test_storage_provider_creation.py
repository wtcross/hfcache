"""Native private creation facts preserve bytes, scope and no-custody boundary."""

import base64
import hashlib
import json
import subprocess
from dataclasses import asdict, replace
from pathlib import Path
from typing import cast

import pytest

from hfcache.models import serialize
from hfcache.storage_provider_creation import (
    CreatedChildFacts,
    ProviderCreationError,
    bind_created_child,
    decode_created_child,
    encode_created_child,
)
from hfcache.storage_provider_initialize import ArchiveCreationCustody, CreatedArchiveChild
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    decode_provider_request,
    decode_request,
    encode_request,
)
from tests.fixtures.examples import (
    storage_created_child,
    storage_provider_initialization_request,
    storage_provider_request,
)


def _raw(value):
    return serialize(value).encode()


def _facts():
    return decode_created_child(storage_created_child().evidence)


def _message(request=None):
    request = storage_provider_initialization_request() if request is None else request
    return decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": "11111111-1111-4111-8111-111111111111",
                "operation_id": request.operation_id,
                "owner_id": "2" * 32,
                "request_digest": request.digest,
                "command": "execute",
                "request": json.loads(request.model_dump_json()),
            }
        )
    )


def test_native_codec_preserves_application_golden_bytes_and_domain_digest():
    application = storage_created_child()
    path = Path(__file__).parents[1] / "fixtures/schemas/private/storage-created-child.json"
    raw = path.read_bytes()
    native = decode_created_child(raw)
    assert asdict(native) == asdict(application)
    assert native.evidence == application.evidence == raw
    assert native.digest == application.digest
    assert native.digest == hashlib.sha256(b"hfcache-storage-created-child-v1\0" + raw).hexdigest()
    assert encode_created_child(native) == raw
    assert CreatedArchiveChild.from_evidence(native.evidence) == application
    assert not isinstance(native, ArchiveCreationCustody)


@pytest.mark.parametrize("uid", [0, 1000, 2**64 - 1])
def test_inert_observed_uid_gid_numbers_and_ipv6_preserve_existing_schema(uid):
    application = replace(
        storage_created_child(), child_uid=uid, child_gid=uid, endpoint="2001:db8::1"
    )
    native = decode_created_child(application.evidence)
    assert native.child_uid == uid
    assert native.child_gid == uid
    assert native.evidence == application.evidence
    assert native.digest == application.digest


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("operation_id", "../escape"),
        ("operation_id", "a" * 31),
        ("request_digest", "A" * 64),
        ("creation_nonce", "a" * 63),
        ("target_id", "../escape"),
        ("target_id", "UPPER"),
        ("archive_id", "missing"),
        ("archive_id", "A" * 36),
        ("parent_mountpoint", "/"),
        ("parent_mountpoint", "/var//tmp/child"),
        ("parent_mountpoint", "/var/../tmp"),
        ("parent_mountpoint", "relative"),
        ("parent_source", "nas.example.test:/archive/../other"),
        ("parent_source", "nas..example.test:/archive"),
        ("parent_source", "256.0.0.1:/archive"),
        ("parent_source", "nas.example.test:/archive;cmd"),
        ("archive_subdirectory", "/absolute"),
        ("archive_subdirectory", ".."),
        ("archive_subdirectory", "owned//child"),
        ("archive_subdirectory", "a" * 256),
        ("endpoint", "nas.example.test"),
        ("endpoint", "2001:0db8::1"),
        ("filesystem_id", "0x0"),
        ("filesystem_id", "0xABC"),
        ("parent_device", False),
        ("parent_device", 0),
        ("child_inode", 2**64),
        ("child_ctime_ns", -1),
        ("child_uid", True),
        ("child_gid", 2**64),
        ("parent_host_mount_id", 0),
        ("parent_executor_mount_id", 1.0),
        ("extra", "not-closed"),
    ],
)
def test_native_data_rejects_ambiguous_or_malformed_fields(field, value):
    body = asdict(storage_created_child())
    body[field] = value
    with pytest.raises(ProviderCreationError):
        decode_created_child(_raw(body))


@pytest.mark.parametrize("field", list(asdict(storage_created_child())))
def test_every_existing_field_is_required(field):
    body = asdict(storage_created_child())
    del body[field]
    with pytest.raises(ProviderCreationError):
        decode_created_child(_raw(body))


def test_canonical_byte_limit_and_duplicate_keys_are_enforced():
    raw = _facts().evidence
    duplicate = raw.replace(b'"schema_version": 1', b'"schema_version": 1, "schema_version": 1')
    for malformed in (
        raw.rstrip(),
        raw + b" ",
        duplicate,
        raw * 40,
        b" " * (MAX_EVIDENCE_BYTES + 1),
    ):
        with pytest.raises(ProviderCreationError):
            decode_created_child(malformed)
    with pytest.raises(ProviderCreationError):
        decode_created_child(cast("bytes", raw.decode()))


def test_direct_fact_construction_does_not_bypass_validation_or_grant_custody():
    native = _facts()
    with pytest.raises(ProviderCreationError):
        encode_created_child(replace(native, child_inode=True))
    with pytest.raises(ProviderCreationError):
        encode_created_child(cast("CreatedChildFacts", asdict(native)))
    assert not hasattr(native, "validate")
    assert not hasattr(native, "commit_guard")


def test_direct_encoding_refuses_nonprimitive_values_before_any_deepcopy():
    class Unexpected:
        def __deepcopy__(self, _memo):
            pytest.fail("Unvalidated creation facts invoked arbitrary object copying")

    forged = replace(_facts(), target_id=cast("str", Unexpected()))
    with pytest.raises(ProviderCreationError):
        encode_created_child(forged)


def test_binding_accepts_actual_native_message_or_request_and_bytes_or_facts():
    native = _facts()
    message = _message()
    assert message.request is not None
    assert bind_created_child(message, native) == native
    assert bind_created_child(message.request, native.evidence) == native


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("operation_id", "3" * 32),
        ("request_digest", "b" * 64),
        ("target_id", "different-target"),
        ("archive_id", "22222222-2222-4222-8222-222222222222"),
        ("parent_mountpoint", "/var/lib/hfcache/storage-targets/.provider-control-other"),
        ("parent_source", "nas.example.test:/archive-test-2"),
        ("archive_subdirectory", ".owned-other"),
    ],
)
def test_frozen_request_binding_rejects_different_but_well_formed_scope(field, value):
    native = replace(_facts(), **{field: value})
    with pytest.raises(ProviderCreationError):
        bind_created_child(_message(), native)


def test_request_binding_revalidates_native_accessors_instead_of_trusting_dataclass_fields():
    message = _message()
    assert message.request is not None
    for changed in (
        replace(message.request, digest="a" * 64),
        replace(message.request, target_id="default"),
        replace(message.request, archive_subdirectory=None),
        replace(message.request, original_root="/srv/hfcache"),
    ):
        with pytest.raises(ProviderCreationError):
            bind_created_child(changed, _facts())
    with pytest.raises(ProviderCreationError):
        bind_created_child(replace(message, command="observe"), _facts())


def test_valid_noninitialization_request_never_binds_creation_evidence():
    message = _message(storage_provider_request())
    assert message.request is not None
    native = replace(_facts(), request_digest=message.request.digest)
    with pytest.raises(ProviderCreationError):
        bind_created_child(message, native)


def test_literal_server_must_match_the_recorded_endpoint_without_dns_io():
    body = json.loads(storage_provider_initialization_request().model_dump_json())
    body["policy"]["bindings"][0]["nfs"]["server"] = "192.0.2.10"
    body["spec"]["snapshot"]["binding"]["server"] = "192.0.2.10"
    digest = hashlib.sha256(b"hfcache-storage-policy-v1\0" + _raw(body["policy"])).hexdigest()
    body["provider_policy_digest"] = digest
    body["spec"]["snapshot"]["provider_policy_digest"] = digest
    body["spec_digest"] = hashlib.sha256(
        b"hfcache-storage-spec-v1\0" + _raw(body["spec"])
    ).hexdigest()
    body["initialize_confirmation"]["spec_digest"] = body["spec_digest"]
    request = decode_provider_request(_raw(body))
    facts = replace(
        _facts(), parent_source="192.0.2.10:/archive-test-1", request_digest=request.digest
    )
    assert bind_created_child(request, facts) == facts
    with pytest.raises(ProviderCreationError):
        bind_created_child(request, replace(facts, endpoint="192.0.2.11"))


def test_native_request_decoder_requires_confirmation_and_protected_initialization_permission():
    original = storage_provider_initialization_request()
    for permission in ("confirmation", "initialization-permission"):
        body = json.loads(original.model_dump_json())
        if permission == "confirmation":
            body["initialize_confirmation"] = None
        else:
            # Omitted permission is false. Keep every policy/spec/confirmation
            # digest consistent so the refusal exercises permission itself.
            del body["policy"]["bindings"][0]["allow_initialization"]
            policy_digest = hashlib.sha256(
                b"hfcache-storage-policy-v1\0" + _raw(body["policy"])
            ).hexdigest()
            body["provider_policy_digest"] = policy_digest
            body["spec"]["snapshot"]["provider_policy_digest"] = policy_digest
            body["spec_digest"] = hashlib.sha256(
                b"hfcache-storage-spec-v1\0" + _raw(body["spec"])
            ).hexdigest()
            body["initialize_confirmation"]["spec_digest"] = body["spec_digest"]
        # Invalid request bytes cannot become a trusted native request at all.
        with pytest.raises(ValueError, match="invalid-request"):
            decode_provider_request(_raw(body))


def test_python312_import_and_decode_never_load_application_or_sql_dependencies():
    interpreter = Path("/usr/bin/python3.12")
    if not interpreter.is_file():
        pytest.skip("Actual Python3.12 absent; compatibility check remains required")
    source = Path(__file__).parents[2] / "src/hfcache"
    script = """
import base64,json,sys,types
package=types.ModuleType('hfcache');package.__path__=[sys.argv[1]];sys.modules['hfcache']=package
from hfcache.storage_provider_creation import decode_created_child
facts=decode_created_child(base64.b64decode(sys.argv[2],validate=True))
forbidden={'sqlite3','pydantic','hfcache.archive','hfcache.config','hfcache.models'}
assert not forbidden.intersection(sys.modules)
print(json.dumps({'digest':facts.digest,'target_id':facts.target_id,'schema_version':facts.schema_version}))
"""
    result = subprocess.run(
        [
            str(interpreter),
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(source),
            base64.b64encode(_facts().evidence).decode(),
        ],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "digest": _facts().digest,
        "target_id": _facts().target_id,
        "schema_version": 1,
    }
