"""Closed stdlib provider wire values confer no host/SQL custody (INV-026)."""

import ast
import hashlib
import json
import shutil
import struct
import subprocess
import sys
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError

from hfcache.models import dump
from hfcache.storage_provider_contract import (
    StorageProviderRequest,
    storage_provider_archive_binding,
    storage_provider_mountpoint,
)
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    MAX_JSON_DEPTH,
    MAX_REPLY_BYTES,
    MAX_REQUEST_BYTES,
    ProviderProtocolError,
    TrustedProviderScope,
    authorize_provider_control,
    authorize_provider_message,
    decode_provider_request,
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
    reply_payload_size,
    request_payload_size,
    require_reply_scope,
)

CONTROLLER_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
OWNER_ID = "a" * 32
NOW = "2026-11-16T00:00:02.000000Z"
SCHEMAS = Path(__file__).parents[1] / "fixtures/schemas"


def _golden(name):
    return json.loads((SCHEMAS / f"{name}.json").read_bytes())


def _canonical(value):
    return (
        json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, separators=(",", ": "))
        + "\n"
    ).encode()


def _rehash(body):
    policy = body["policy"]
    for binding in policy["bindings"]:
        if binding.get("archive_subdirectory") is None:
            binding.pop("archive_subdirectory", None)
        if binding.get("allow_initialization") is False:
            binding.pop("allow_initialization", None)
    digest = hashlib.sha256(b"hfcache-storage-policy-v1\0" + _canonical(policy)).hexdigest()
    body["provider_policy_digest"] = digest
    body["spec"]["snapshot"]["provider_policy_digest"] = digest
    spec_digest = hashlib.sha256(
        b"hfcache-storage-spec-v1\0" + _canonical(body["spec"])
    ).hexdigest()
    body["spec_digest"] = spec_digest
    if body.get("initialize_confirmation"):
        body["initialize_confirmation"]["spec_digest"] = spec_digest
    return body


def _message(body=None, *, command="execute") -> dict[str, Any]:
    body = _golden("storage-provider-request") if body is None else body
    result = {
        "schema_version": 1,
        "controller_id": CONTROLLER_ID,
        "operation_id": body["operation_id"],
        "owner_id": OWNER_ID,
        "request_digest": hashlib.sha256(
            b"hfcache-storage-provider-request-v1\0" + _canonical(body)
        ).hexdigest(),
        "command": command,
    }
    if command == "execute":
        result["request"] = body
    return result


def _scope(body=None):
    body = _golden("storage-provider-request") if body is None else body
    return TrustedProviderScope(
        controller_id=CONTROLLER_ID,
        original_root="/srv/original",
        original_archive_id=CONTROLLER_ID,
        approved_policies=((body["provider_policy_version"], body["provider_policy_digest"]),),
    )


def _frame(value):
    data = json.dumps(value).encode()
    return struct.pack("!I", len(data)) + data


def _receipt(message=None) -> dict[str, Any]:
    source = _message() if message is None else message
    result = {k: v for k, v in source.items() if k != "request"}
    result.update(
        phase="observed",
        observed_at=NOW,
        observation=_golden("storage-provider-operation")["observation"],
    )
    return result


@pytest.mark.parametrize(
    "name", ["storage-provider-request", "storage-provider-initialize-request"]
)
def test_standalone_private_request_matches_exact_pydantic_golden_bytes(name):
    raw = (SCHEMAS / f"{name}.json").read_bytes()
    typed = StorageProviderRequest.model_validate_json(raw)
    standalone = decode_provider_request(raw)
    assert standalone.canonical_bytes == dump(typed) == raw
    assert standalone.digest == typed.digest
    assert standalone.product_policy_bytes == typed.product_policy_bytes
    envelope = decode_request(encode_request(_message(json.loads(raw))))
    approved = authorize_provider_message(envelope, _scope(json.loads(raw)))
    assert approved.mountpoint == str(storage_provider_mountpoint(typed.spec, typed.policy))
    assert approved.export == storage_provider_archive_binding(typed.spec, typed.policy).export
    assert approved.mount_options == typed.spec.snapshot.binding.mount_options
    if name == "storage-provider-initialize-request":
        assert (
            standalone.policy_bytes
            == (SCHEMAS / "storage-provider-policy-subdirectory.json").read_bytes()
        )


def test_default_omission_and_missing_optional_fields_match_pydantic_canonicalization():
    body = _golden("storage-provider-request")
    for binding in body["policy"]["bindings"]:
        binding.update(archive_subdirectory=None, allow_initialization=False)
    body.pop("initialize_confirmation")
    body["spec"].pop("original_root")
    standalone = decode_provider_request(_canonical(body))
    typed = StorageProviderRequest.model_validate(body)
    assert standalone.canonical_bytes == dump(typed)
    assert standalone.digest == typed.digest


@pytest.mark.parametrize("command", ["observe", "drain"])
def test_observe_and_drain_are_bodyless_and_cannot_derive_new_effects(command):
    wire = _message(command=command)
    message = decode_request(encode_request(wire))
    authorized = authorize_provider_message(message, _scope())
    assert message.request is None
    assert (
        authorized.mountpoint,
        authorized.server,
        authorized.export,
        authorized.mount_options,
    ) == (None, None, None, ())
    for body in [None, {}, _golden("storage-provider-request")]:
        with pytest.raises(ProviderProtocolError):
            encode_request(wire | {"request": body})


def test_private_values_cannot_be_mutated_into_backend_plans():
    source = _message()
    message = decode_request(encode_request(source))
    assert message.request is not None
    original = message.request.canonical_bytes
    source["request"]["policy"]["managed_mount_base"] = "/etc"
    assert message.request.canonical_bytes == original
    with pytest.raises(FrozenInstanceError):
        message.command = "drain"  # pyrefly: ignore[read-only] - exercise frozen DTO
    forged = replace(message, request=replace(message.request, managed_mount_base="/etc"))
    with pytest.raises(ProviderProtocolError):
        authorize_provider_message(forged, _scope())
    with pytest.raises(ProviderProtocolError):
        encode_request(forged)


def test_remade_hashes_do_not_turn_unapproved_policy_into_protected_authority():
    old_scope = _scope()
    body = _golden("storage-provider-request")
    body["policy"]["managed_mount_base"] = "/etc/attacker"
    _rehash(body)
    # A syntactically valid new policy is still not an independently approved one.
    StorageProviderRequest.model_validate(body)
    message = decode_request(encode_request(_message(body)))
    with pytest.raises(ProviderProtocolError, match="unapproved-scope"):
        authorize_provider_message(message, old_scope)


@pytest.mark.parametrize("field", ["qualified", "trusted_scope", "approved_policies", "permission"])
def test_json_flags_and_extra_scope_fields_never_supply_approval(field):
    wire = _message()
    with pytest.raises(ProviderProtocolError):
        decode_request(_frame(wire | {field: False}))


def test_constructor_only_scope_is_immutable_and_rejects_mutable_approvals():
    body = _golden("storage-provider-request")
    with pytest.raises(ProviderProtocolError):
        TrustedProviderScope(
            CONTROLLER_ID,
            "/srv/original",
            CONTROLLER_ID,
            cast("tuple[tuple[int, str], ...]", [[1, body["provider_policy_digest"]]]),
        )
    with pytest.raises(ProviderProtocolError):
        TrustedProviderScope(
            CONTROLLER_ID, "/srv/original", CONTROLLER_ID, ((True, body["provider_policy_digest"]),)
        )
    with pytest.raises(ProviderProtocolError):
        TrustedProviderScope(
            CONTROLLER_ID,
            "/srv/original",
            CONTROLLER_ID,
            ((1, body["provider_policy_digest"]), (1, "0" * 64)),
        )
    scope = _scope()
    with pytest.raises(FrozenInstanceError):
        scope.original_root = "/etc"  # pyrefly: ignore[read-only] - exercise frozen bootstrap DTO


def test_explicit_copy_mode_is_not_silently_selected_or_rejected():
    hardlink = _golden("storage-provider-request")
    copied = dict(hardlink) | {
        "publication_mode": "copy",
        "product_policy": hardlink["product_policy"] | {"publication_mode": "copy"},
    }
    decoded = decode_provider_request(_canonical(copied))
    assert decoded.publication_mode == "copy"
    assert decoded.digest == StorageProviderRequest.model_validate(copied).digest
    assert decoded.digest != decode_provider_request(_canonical(hardlink)).digest
    with pytest.raises(ProviderProtocolError):
        decode_provider_request(_canonical(copied | {"publication_mode": "automatic"}))


def _original_body(*, action="validate", root="/srv/original"):
    body = _golden("storage-provider-request")
    body["policy"]["original_binding_id"] = body["spec"]["binding_id"]
    body["target_id"] = body["spec"]["snapshot"]["target_id"] = "default"
    body["spec"]["snapshot"]["archive_id"] = CONTROLLER_ID
    body["spec"]["original_root"] = root
    body["action"] = action
    return _rehash(body)


def test_original_root_uuid_and_unmount_are_protected_even_for_approved_policy():
    body = _original_body()
    scope = _scope(body)
    message = decode_request(encode_request(_message(body)))
    assert authorize_provider_message(message, scope).mountpoint == "/srv/original"
    changed = _original_body(root="/srv/different")
    with pytest.raises(ProviderProtocolError, match="unapproved-scope"):
        authorize_provider_message(decode_request(encode_request(_message(changed))), scope)
    unmount = _original_body(action="unmount")
    with pytest.raises(ProviderProtocolError, match="original-target-refused"):
        authorize_provider_message(decode_request(encode_request(_message(unmount))), scope)
    changed = _original_body()
    changed["spec"]["snapshot"]["archive_id"] = "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d"
    _rehash(changed)
    with pytest.raises(ProviderProtocolError, match="unapproved-scope"):
        authorize_provider_message(decode_request(encode_request(_message(changed))), scope)


def test_initialization_needs_real_boolean_permission_and_exact_confirmation():
    for flag in [False, 0, 1, "true", None]:
        body = _golden("storage-provider-initialize-request")
        body["policy"]["bindings"][0]["allow_initialization"] = flag
        _rehash(body)
        with pytest.raises(ProviderProtocolError):
            decode_request(_frame(_message(body)))
    for field, value in [
        ("target_id", "other"),
        ("spec_version", 2),
        ("spec_digest", "0" * 64),
        ("archive_id", CONTROLLER_ID),
        ("confirm_empty_owned_root", 1),
    ]:
        body = _golden("storage-provider-initialize-request")
        body["initialize_confirmation"][field] = value
        with pytest.raises(ProviderProtocolError):
            decode_request(_frame(_message(body)))


def test_initialize_control_is_internal_parent_derivation_of_same_approved_request():
    body = _golden("storage-provider-initialize-request")
    message = decode_request(encode_request(_message(body)))
    scope = _scope(body)
    archive = authorize_provider_message(message, scope)
    control = authorize_provider_control(message, scope)
    assert type(control) is type(archive)
    assert control.message is message
    assert control.message.canonical_bytes == archive.message.canonical_bytes
    assert (
        control.mountpoint
        == "/var/lib/hfcache/storage-targets/.provider-control-development-archive"
    )
    assert control.mountpoint != archive.mountpoint
    assert control.export == "/archive-test-1"
    assert archive.export == "/archive-test-1/.owned-development-archive"
    assert control.server == archive.server
    assert control.mount_options == archive.mount_options


@pytest.mark.parametrize("action", ["validate", "realize", "unmount"])
def test_control_derivation_refuses_unrelated_actions_even_with_protected_init_permission(action):
    body = _golden("storage-provider-initialize-request")
    body["action"] = action
    body["initialize_confirmation"] = None
    message = decode_request(encode_request(_message(body)))
    with pytest.raises(ProviderProtocolError, match="unapproved-scope"):
        authorize_provider_control(message, _scope(body))


@pytest.mark.parametrize("command", ["observe", "drain"])
def test_control_derivation_refuses_effect_free_wire_commands(command):
    body = _golden("storage-provider-initialize-request")
    message = decode_request(encode_request(_message(body, command=command)))
    with pytest.raises(ProviderProtocolError, match="unapproved-scope"):
        authorize_provider_control(message, _scope(body))


def test_control_requires_selected_archive_child_and_refuses_original_target():
    body = _golden("storage-provider-initialize-request")
    body["policy"]["bindings"][0].pop("archive_subdirectory")
    _rehash(body)
    message = decode_request(encode_request(_message(body)))
    with pytest.raises(ProviderProtocolError, match="unapproved-scope"):
        authorize_provider_control(message, _scope(body))
    original = _original_body()
    original_message = decode_request(encode_request(_message(original)))
    with pytest.raises(ProviderProtocolError, match="unapproved-scope"):
        authorize_provider_control(original_message, _scope(original))


def test_control_reapproves_complete_policy_and_canonical_request_before_deriving():
    body = _golden("storage-provider-initialize-request")
    scope = _scope(body)
    message = decode_request(encode_request(_message(body)))
    assert message.request is not None
    forged = replace(message, request=replace(message.request, parent_export="/unapproved-parent"))
    with pytest.raises(ProviderProtocolError):
        authorize_provider_control(forged, scope)
    body["policy"]["managed_mount_base"] = "/etc/attacker"
    _rehash(body)
    with pytest.raises(ProviderProtocolError, match="unapproved-scope"):
        authorize_provider_control(decode_request(encode_request(_message(body))), scope)


@pytest.mark.parametrize("location", ["envelope", "request", "policy"])
@pytest.mark.parametrize("field", ["purpose", "control_mountpoint", "initialize_control"])
def test_control_purpose_and_paths_cannot_enter_through_wire(location, field):
    body = _golden("storage-provider-initialize-request")
    wire = _message(body)
    target = wire if location == "envelope" else body if location == "request" else body["policy"]
    target[field] = "initialize-control"
    with pytest.raises(ProviderProtocolError):
        decode_request(_frame(wire))


@pytest.mark.parametrize(
    "location",
    ["schema_version", "spec_version", "provider_policy_version", "product_policy_version"],
)
def test_boolean_versions_are_refused(location):
    body = _golden("storage-provider-request")
    body[location] = True
    with pytest.raises(ProviderProtocolError):
        decode_provider_request(_canonical(body))


@pytest.mark.parametrize(
    "path",
    [
        ("policy", "schema_version"),
        ("policy", "version"),
        ("policy", "bindings", 0, "capacity_policy_version"),
        ("spec", "snapshot", "spec_version"),
        ("spec", "snapshot", "provider_version"),
        ("spec", "snapshot", "provider_policy_version"),
        ("spec", "snapshot", "capacity_policy_version"),
        ("initialize_confirmation", "spec_version"),
    ],
)
def test_nested_boolean_versions_have_the_same_strict_refusal_as_pydantic(path):
    body = _golden("storage-provider-initialize-request")
    target = body
    for component in path[:-1]:
        target = target[component]
    target[path[-1]] = True
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(body)
    with pytest.raises(ProviderProtocolError):
        decode_provider_request(_canonical(body))


@pytest.mark.parametrize("location", ["request", "spec", "snapshot", "policy", "binding", "nfs"])
def test_all_extra_private_fields_are_refused_without_echoing_values(location):
    body = _golden("storage-provider-request")
    containers = {
        "request": body,
        "spec": body["spec"],
        "snapshot": body["spec"]["snapshot"],
        "policy": body["policy"],
        "binding": body["policy"]["bindings"][0],
        "nfs": body["spec"]["snapshot"]["binding"],
    }
    containers[location]["credentials"] = "NEVER-ECHO-THIS"
    with pytest.raises(ProviderProtocolError) as raised:
        decode_provider_request(_canonical(body))
    assert "NEVER-ECHO-THIS" not in str(raised.value)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"schema_version":1,"schema_version":1}',
        b'{"x":NaN}',
        b'{"x":Infinity}',
        b'{"x":1.0}',
        b"\xff",
        b'{"x":"\\ud800"}',
        b"[]",
        b"{",
        b'{"x":' + b"9" * 129 + b"}",
    ],
)
def test_hostile_json_rejects_before_a_typed_command_exists(raw):
    with pytest.raises(ProviderProtocolError):
        decode_request(struct.pack("!I", len(raw)) + raw)


def test_deep_unknown_shapes_and_frame_boundaries_are_refused():
    raw = b'{"x":' + b"[" * (MAX_JSON_DEPTH + 1) + b"0" + b"]" * (MAX_JSON_DEPTH + 1) + b"}"
    with pytest.raises(ProviderProtocolError):
        decode_request(struct.pack("!I", len(raw)) + raw)
    good = encode_request(_message())
    for raw in [
        b"",
        good[:3],
        good[:-1],
        good + b"garbage",
        struct.pack("!I", 0),
        struct.pack("!I", MAX_REQUEST_BYTES + 1),
    ]:
        with pytest.raises(ProviderProtocolError, match="invalid-frame"):
            decode_request(raw)
    with pytest.raises(ProviderProtocolError, match="invalid-frame"):
        decode_reply(struct.pack("!I", MAX_REPLY_BYTES + 1))


def test_length_headers_are_validated_before_a_socket_owner_reads_the_body():
    assert request_payload_size(struct.pack("!I", MAX_REQUEST_BYTES)) == MAX_REQUEST_BYTES
    assert reply_payload_size(struct.pack("!I", MAX_REPLY_BYTES)) == MAX_REPLY_BYTES
    for function, maximum in [
        (request_payload_size, MAX_REQUEST_BYTES),
        (reply_payload_size, MAX_REPLY_BYTES),
    ]:
        for header in [
            b"",
            b"\x00" * 3,
            b"\x00" * 5,
            struct.pack("!I", 0),
            struct.pack("!I", maximum + 1),
        ]:
            with pytest.raises(ProviderProtocolError, match="invalid-frame"):
                function(header)


def test_fully_selected_safe_profile_and_unicode_display_metadata_match_pydantic():
    body = _golden("storage-provider-request")
    options = ["hard", "nconnect=4", "nodev", "noexec", "nosuid", "rw", "vers=4.2"]
    body["policy"]["bindings"][0]["name"] = "Approved é\nmetadata"
    body["policy"]["bindings"][0]["nfs"]["mount_options"] = options
    body["spec"]["snapshot"]["binding"]["mount_options"] = options
    _rehash(body)
    typed = StorageProviderRequest.model_validate(body)
    standalone = decode_provider_request(_canonical(body))
    assert standalone.canonical_bytes == dump(typed)
    assert standalone.digest == typed.digest


@pytest.mark.parametrize("server", ["NAS.example.test", "user@nas", "01.2.3.4", "999.2.3.4", "a."])
def test_server_grammar_matches_the_application_validator(server):
    body = _golden("storage-provider-request")
    body["policy"]["bindings"][0]["nfs"]["server"] = server
    body["spec"]["snapshot"]["binding"]["server"] = server
    _rehash(body)
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(body)
    with pytest.raises(ProviderProtocolError):
        decode_provider_request(_canonical(body))


@pytest.mark.parametrize("option", ["ro", "soft", "exec", "nolock", "vers=3", "rw,soft"])
def test_arbitrary_or_unsafe_mount_options_fail_both_decoders(option):
    body = _golden("storage-provider-request")
    options = ["hard", "nodev", "noexec", "nosuid", "rw", option]
    body["policy"]["bindings"][0]["nfs"]["mount_options"] = options
    body["spec"]["snapshot"]["binding"]["mount_options"] = options
    _rehash(body)
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(body)
    with pytest.raises(ProviderProtocolError):
        decode_provider_request(_canonical(body))


@pytest.mark.parametrize(
    "root", ["relative", "/", "//tmp", "/tmp//targets", "/tmp/../targets", "/tmp/\n"]
)
def test_protected_mount_base_still_requires_canonical_absolute_path(root):
    body = _golden("storage-provider-request")
    body["policy"]["managed_mount_base"] = root
    _rehash(body)
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(body)
    with pytest.raises(ProviderProtocolError):
        decode_provider_request(_canonical(body))


@pytest.mark.parametrize("child", ["../x", "/x", "x//y", "x/.", "x/", "é", "a" * 256])
def test_protected_archive_child_still_requires_bounded_relative_path(child):
    body = _golden("storage-provider-initialize-request")
    body["policy"]["bindings"][0]["archive_subdirectory"] = child
    _rehash(body)
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(body)
    with pytest.raises(ProviderProtocolError):
        decode_provider_request(_canonical(body))


@pytest.mark.parametrize("field", ["command", "credentials", "options", "path"])
def test_request_policy_cannot_smuggle_arbitrary_effect_fields(field):
    body = _golden("storage-provider-request")
    body["policy"]["bindings"][0][field] = "forbidden"
    _rehash(body)
    with pytest.raises(ProviderProtocolError):
        decode_provider_request(_canonical(body))


def test_native_receipts_do_not_invent_sql_state_or_stopped_custody():
    source = _message()
    receipt = decode_reply(encode_reply(_receipt(source)))
    request = decode_request(encode_request(source))
    require_reply_scope(request, receipt)
    assert receipt.phase == "observed"
    for field in [
        "state",
        "created_at",
        "completed_at",
        "stopped",
        "qualified",
        "permissions",
        "operation",
    ]:
        with pytest.raises(ProviderProtocolError):
            encode_reply(_receipt(source) | {field: True})
        changed = _receipt(source)
        changed["observation"][field] = False
        with pytest.raises(ProviderProtocolError):
            encode_reply(changed)
    wrong = _receipt(source) | {"owner_id": "b" * 32}
    with pytest.raises(ProviderProtocolError, match="scope-mismatch"):
        require_reply_scope(request, decode_reply(encode_reply(wrong)))
    wrong = _receipt(source)
    wrong["observation"]["archive_id"] = CONTROLLER_ID
    with pytest.raises(ProviderProtocolError, match="scope-mismatch"):
        require_reply_scope(request, decode_reply(encode_reply(wrong)))


@pytest.mark.parametrize("phase", ["accepted", "running", "uncertain", "observed", "refused"])
def test_native_phase_is_separate_from_sql_lifecycle_and_kernel_custody(phase):
    value = _receipt() | {"phase": phase}
    if phase != "observed":
        value["observation"] = None
    if phase == "refused":
        value["error_code"] = "HFMNT016"
    receipt = decode_reply(encode_reply(value))
    assert receipt.phase == phase
    assert not hasattr(receipt, "stopped")
    assert not hasattr(receipt, "completed_at")


def test_native_evidence_is_bounded_canonical_bytes_with_exact_digest():
    evidence = _canonical({"kind": "identity-only", "request_digest": _message()["request_digest"]})
    value = _receipt() | {
        "evidence_json": evidence.decode(),
        "evidence_digest": hashlib.sha256(evidence).hexdigest(),
    }
    receipt = decode_reply(encode_reply(value))
    assert receipt.evidence_bytes == evidence
    assert decode_reply(encode_reply(receipt)) == receipt
    for changed in [
        value | {"evidence_digest": "0" * 64},
        value | {"evidence_digest": None},
        value | {"evidence_json": '{"compact":true}'},
        value | {"evidence_json": "x" * (MAX_EVIDENCE_BYTES + 1)},
    ]:
        with pytest.raises(ProviderProtocolError):
            encode_reply(changed)


def test_native_receipt_bounds_do_not_imply_work_finished_or_io_stopped():
    for extra in [
        {"phase": "succeeded"},
        {"phase": "refused", "observation": None},
        {"phase": "observed", "observation": None},
        {"message": "x" * 1025},
        {"error_code": "x" * 33},
        {"observed_at": "2026-11-16T00:00:02+00:00"},
    ]:
        with pytest.raises(ProviderProtocolError):
            encode_reply(_receipt() | extra)
    assert (
        decode_reply(encode_reply(_receipt() | {"phase": "uncertain", "observation": None})).phase
        == "uncertain"
    )


def test_codec_has_no_application_or_effect_imports_or_calls():
    source = Path(__file__).parents[2] / "src/hfcache/storage_provider_protocol.py"
    tree = ast.parse(source.read_text(), feature_version=(3, 12))
    allowed = {"__future__", "dataclasses", "datetime", "hashlib", "json", "re", "struct", "typing"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(item.name in allowed for item in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.module in allowed
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in {"open", "eval", "exec", "__import__"}


def test_capture_loads_under_isolated_platform_python_without_application_imports():
    source = Path(__file__).parents[2] / "src/hfcache/storage_provider_protocol.py"
    ast.parse(source.read_text(), feature_version=(3, 12))
    interpreter = shutil.which("python3.12") or sys.executable
    code = """
import importlib.util,json,sys
spec=importlib.util.spec_from_file_location('captured_provider',sys.argv[1])
module=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=module
spec.loader.exec_module(module)
message=module.decode_request(sys.stdin.buffer.read())
assert not any(n.split('.')[0] in {'hfcache','pydantic'} for n in sys.modules)
print(json.dumps({'version':list(sys.version_info[:2]),'request_digest':message.request_digest}))
"""
    result = subprocess.run(
        [interpreter, "-I", "-S", "-c", code, str(source)],
        input=encode_request(_message()),
        capture_output=True,
        check=True,
    )
    payload = json.loads(result.stdout)
    assert payload["request_digest"] == _message()["request_digest"]
    if shutil.which("python3.12"):
        assert payload["version"] == [3, 12]


_PRODUCT_INVALID = [
    (("maximum_revisions",), True),
    (("maximum_revisions",), 4),
    (("minimum_free_space_gib",), True),
    (("minimum_free_space_gib",), "100"),
    (("minimum_free_space_gib",), -1),
    (("minimum_free_space_gib",), 1048577),
    (("minimum_free_space_percent",), False),
    (("minimum_free_space_percent",), 101),
    (("publication_mode",), "automatic"),
    (("sync", "max_workers"), True),
    (("sync", "max_workers"), 0),
    (("sync", "max_workers"), 33),
    (("sync", "lock_wait_seconds"), False),
    (("sync", "lock_wait_seconds"), 86401),
    (("sync", "continue_on_repository_error"), 1),
    (("sync", "dependency_policy"), "strict"),
    (("sync", "stale_staging_age_hours"), 0),
    (("sync", "stale_staging_age_hours"), 8761),
    (("verification", "algorithm"), "md5"),
    (("verification", "hash_new_content"), False),
    (("verification", "hash_new_content"), 1),
    (("verification", "lock_wait_seconds"), True),
    (("verification", "lock_wait_seconds"), 604801),
    (("repair", "retired_instance_grace_hours"), True),
    (("repair", "retired_instance_grace_hours"), 167),
    (("repair", "retired_instance_grace_hours"), 8761),
]


@pytest.mark.parametrize(("path", "replacement"), _PRODUCT_INVALID)
def test_product_policy_manual_codec_matches_strict_model_invalid_values(path, replacement):
    body = _golden("storage-provider-request")
    selected = body["product_policy"]
    for component in path[:-1]:
        selected = selected[component]
    selected[path[-1]] = replacement
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(body)
    with pytest.raises(ProviderProtocolError):
        decode_provider_request(_canonical(body))


@pytest.mark.parametrize("group", [None, "sync", "verification", "repair"])
@pytest.mark.parametrize("corruption", ["missing", "extra"])
def test_product_policy_codec_requires_exact_complete_shape(group, corruption):
    body = _golden("storage-provider-request")
    selected = body["product_policy"] if group is None else body["product_policy"][group]
    if corruption == "missing":
        selected.pop(next(iter(selected)))
    else:
        selected["root_authority"] = "NEVER-ECHO-THIS"
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(body)
    with pytest.raises(ProviderProtocolError) as error:
        decode_provider_request(_canonical(body))
    assert "NEVER-ECHO-THIS" not in str(error.value)


def test_product_policy_duplicate_mode_and_protected_provider_approval_are_separate():
    body = _golden("storage-provider-request")
    original = decode_provider_request(_canonical(body))
    body["product_policy"]["minimum_free_space_gib"] = 7
    body["product_policy"]["minimum_free_space_percent"] = 3
    body["product_policy_version"] += 1
    changed = decode_provider_request(_canonical(body))
    assert changed.digest != original.digest
    assert changed.policy_bytes == original.policy_bytes
    assert changed.spec_digest == original.spec_digest
    assert authorize_provider_message(decode_request(encode_request(_message(body))), _scope(body))
    body["publication_mode"] = "copy"
    with pytest.raises(ProviderProtocolError):
        decode_provider_request(_canonical(body))
    with pytest.raises(ValidationError):
        StorageProviderRequest.model_validate(body)


def test_full_product_policy_boundary_values_roundtrip_without_new_provider_approval():
    body = _golden("storage-provider-request")
    body["publication_mode"] = "copy"
    body["product_policy"] = {
        "publication_mode": "copy",
        "maximum_revisions": 5,
        "minimum_free_space_gib": 1048576,
        "minimum_free_space_percent": 100,
        "sync": {
            "max_workers": 32,
            "lock_wait_seconds": 86400,
            "continue_on_repository_error": False,
            "dependency_policy": "warn",
            "stale_staging_age_hours": 8760,
        },
        "verification": {
            "algorithm": "sha256",
            "hash_new_content": True,
            "lock_wait_seconds": 604800,
        },
        "repair": {"retired_instance_grace_hours": 8760},
    }
    typed = StorageProviderRequest.model_validate(body)
    standalone = decode_provider_request(_canonical(body))
    assert standalone.canonical_bytes == dump(typed)
    assert standalone.product_policy_bytes == dump(typed.product_policy)
    assert authorize_provider_message(decode_request(encode_request(_message(body))), _scope(body))


def test_control_factory_rejects_forged_product_accessor_without_rewriting_control_scope():
    body = _golden("storage-provider-initialize-request")
    message = decode_request(encode_request(_message(body)))
    assert message.request is not None
    changed_policy = body["product_policy"] | {"minimum_free_space_gib": 0}
    forged = replace(
        message, request=replace(message.request, product_policy_bytes=_canonical(changed_policy))
    )
    with pytest.raises(ProviderProtocolError):
        authorize_provider_control(forged, _scope(body))
