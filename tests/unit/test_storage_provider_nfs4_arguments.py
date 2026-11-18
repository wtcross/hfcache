"""Pure mount data grants no provider effect/custody (INV-026, decision180)."""

import ast
import hashlib
import json
import subprocess
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from typing import Any, cast

import pytest

from hfcache import storage_provider_nfs4_arguments as module
from hfcache.storage_provider_nfs4_arguments import (
    MAX_NFS4_ARGUMENT_BYTES,
    NFS4_MOUNT_FLAGS,
    NFS4_PROFILE,
    Nfs4ArgumentsError,
    build_nfs4_mount_arguments,
)
from hfcache.storage_provider_protocol import (
    TrustedProviderScope,
    authorize_provider_control,
    authorize_provider_message,
    decode_provider_request,
    decode_request,
    encode_request,
)

CONTROLLER_ID = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"
OWNER_ID = "a" * 32
REQUIRED = ("hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2")
SCHEMAS = Path(__file__).parents[1] / "fixtures/schemas"


def _canonical(body):
    return (
        json.dumps(body, sort_keys=True, indent=2, ensure_ascii=False, separators=(",", ": "))
        + "\n"
    ).encode()


def _body(*, action="realize", options=REQUIRED):
    name = (
        "storage-provider-initialize-request"
        if action == "initialize"
        else "storage-provider-request"
    )
    body = json.loads((SCHEMAS / f"{name}.json").read_bytes())
    body["action"] = action
    body["spec"]["snapshot"]["binding"]["mount_options"] = sorted(options)
    for binding in body["policy"]["bindings"]:
        if binding["binding_id"] == body["spec"]["binding_id"]:
            binding["nfs"]["mount_options"] = sorted(options)
    return _rehash(body)


def _rehash(body):
    digest = hashlib.sha256(b"hfcache-storage-policy-v1\0" + _canonical(body["policy"])).hexdigest()
    body["provider_policy_digest"] = digest
    body["spec"]["snapshot"]["provider_policy_digest"] = digest
    digest = hashlib.sha256(b"hfcache-storage-spec-v1\0" + _canonical(body["spec"])).hexdigest()
    body["spec_digest"] = digest
    if body.get("initialize_confirmation"):
        body["initialize_confirmation"]["spec_digest"] = digest
    return body


def _operation(body=None, *, control=False, command="execute"):
    body = _body() if body is None else body
    request = decode_provider_request(_canonical(body))
    envelope = {
        "schema_version": 1,
        "controller_id": CONTROLLER_ID,
        "operation_id": request.operation_id,
        "owner_id": OWNER_ID,
        "request_digest": request.digest,
        "command": command,
    }
    if command == "execute":
        envelope["request"] = body
    message = decode_request(encode_request(cast("dict[str, object]", envelope)))
    scope = TrustedProviderScope(
        CONTROLLER_ID,
        "/srv/original",
        CONTROLLER_ID,
        ((request.provider_policy_version, request.provider_policy_digest),),
    )
    return (authorize_provider_control if control else authorize_provider_message)(message, scope)


def _build(operation=None, address="192.0.2.45", *, profile=NFS4_PROFILE):
    return build_nfs4_mount_arguments(
        _operation() if operation is None else operation, address, profile=profile
    )


def test_exact_frozen_derivation_separates_vfs_flags_from_closed_nfs_text():
    operation = _operation()
    actual = _build(operation)
    assert actual.profile == NFS4_PROFILE
    assert actual.source == b"nas.example.test:/archive-test-1"
    assert actual.export == b"/archive-test-1"
    assert actual.target == b"/var/lib/hfcache/storage-targets/development-archive"
    assert actual.filesystem_type == b"nfs4"
    assert actual.flags == NFS4_MOUNT_FLAGS == 14
    assert actual.data == b"vers=4.2,addr=192.0.2.45,proto=tcp,port=2049,sec=sys,hard"
    assert actual.requested_options == REQUIRED
    assert actual.requested_nconnect is None
    assert actual.purpose == "archive"
    assert actual.action == "realize"
    assert (
        actual.controller_id,
        actual.operation_id,
        actual.owner_id,
        actual.request_digest,
    ) == (
        operation.message.controller_id,
        operation.message.operation_id,
        operation.message.owner_id,
        operation.message.request_digest,
    )
    assert all(b"\0" not in item for item in (actual.source, actual.target, actual.data))
    assert _build(operation) == actual
    with pytest.raises(FrozenInstanceError):
        actual.target = b"/elsewhere"  # pyrefly: ignore[read-only] - frozen facts vector
    assert not any(
        hasattr(actual, name) for name in ("validate", "commit_guard", "release", "execute")
    )


def test_nconnect_is_preserved_only_as_a_request_not_effective_state():
    actual = _build(_operation(_body(options=(*REQUIRED, "nconnect=4"))))
    assert actual.data.endswith(b",hard,nconnect=4")
    assert actual.requested_nconnect == 4
    assert actual.requested_options == tuple(sorted((*REQUIRED, "nconnect=4")))
    assert not hasattr(actual, "effective_nconnect")


def test_initialize_archive_and_parent_scopes_are_distinct_exact_frozen_derivations():
    body = _body(action="initialize")
    archive = _build(_operation(body))
    parent = _build(_operation(body, control=True))
    assert archive.export == b"/archive-test-1/.owned-development-archive"
    assert parent.export == b"/archive-test-1"
    assert archive.target == b"/var/lib/hfcache/storage-targets/development-archive"
    assert (
        parent.target == b"/var/lib/hfcache/storage-targets/.provider-control-development-archive"
    )
    assert (archive.action, parent.action) == ("initialize", "initialize")
    assert (archive.purpose, parent.purpose) == ("archive", "initialize-control")
    assert archive.request_digest == parent.request_digest
    assert archive.source != parent.source
    # Data derivation deliberately gives neither creation nor control-release proof.
    assert not hasattr(archive, "creation_ticket")
    assert not hasattr(parent, "drain_fence")


def test_numeric_approved_server_cannot_be_overridden_by_prepared_address():
    body = _body()
    body["policy"]["bindings"][0]["nfs"]["server"] = "192.0.2.45"
    body["spec"]["snapshot"]["binding"]["server"] = "192.0.2.45"
    operation = _operation(_rehash(body))
    assert _build(operation).source == b"192.0.2.45:/archive-test-1"
    with pytest.raises(Nfs4ArgumentsError):
        _build(operation, "192.0.2.46")


def test_accepted_bytes_do_not_follow_later_source_mutation():
    body = _body()
    operation = _operation(body)
    before = _build(operation)
    body["policy"]["managed_mount_base"] = "/changed-current-head"
    body["spec"]["snapshot"]["binding"]["server"] = "other.example.test"
    assert _build(operation) == before


@pytest.mark.parametrize("command", ["observe", "drain"])
def test_bodyless_transport_cannot_derive_mount_arguments(command):
    with pytest.raises(Nfs4ArgumentsError):
        _build(_operation(command=command))


@pytest.mark.parametrize("action", ["validate", "unmount"])
def test_nonmount_actions_do_not_become_mount_effects(action):
    with pytest.raises(Nfs4ArgumentsError):
        _build(_operation(_body(action=action)))


def test_omitted_version_is_not_silently_pinned_or_negotiated():
    operation = _operation(_body(options=tuple(value for value in REQUIRED if value != "vers=4.2")))
    with pytest.raises(Nfs4ArgumentsError):
        _build(operation)


@pytest.mark.parametrize(
    "profile", ["", "native", "rootless", "nfs4", "linux-nfs4.1-tcp-sys-v1", None, True]
)
def test_unknown_profile_never_selects_a_fallback(profile):
    with pytest.raises(Nfs4ArgumentsError):
        _build(profile=profile)


@pytest.mark.parametrize(
    "address",
    [
        "nas.example.test",
        "192.0.2.045",
        "192.0.2.45,sec=krb5",
        "192.0.2.45\0,soft",
        "192.0.2.45\n",
        " 192.0.2.45",
        "192.0.2.45 ",
        "192.0.2.256",
        "192.0.2",
        "3221226029",
        "0xc000022d",
        "::ffff:192.0.2.45",
        "0.0.0.0",
        "",
        "9" * 4096,
        b"192.0.2.45",
        3221226029,
        True,
        None,
    ],
)
def test_prepared_address_is_one_bounded_canonical_nonany_ipv4(address):
    with pytest.raises(Nfs4ArgumentsError, match=r"^provider-nfs4-arguments-refused$") as caught:
        _build(address=address)
    assert caught.value.__cause__ is None


@pytest.mark.parametrize("address", ["192.0.2.1", "10.0.0.1", "127.0.0.1", "255.255.255.255"])
def test_parser_does_not_invent_approval_or_routability_rules(address):
    # These are lexical vectors, not approvals or network calls.
    assert _build(address=address).prepared_ipv4 == address


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mountpoint", "/srv/original"),
        ("mountpoint", "/var/lib/hfcache/storage-targets/.provider-control-development-archive"),
        ("server", "other.example.test"),
        ("export", "/archive-test-2"),
        ("export", "/archive-test-1/../other"),
        ("export", "/archive-test-1\0,soft"),
        ("mount_options", ("hard", "nodev", "noexec", "nosuid", "rw", "vers=4.1")),
        ("mount_options", (*REQUIRED, "timeo=1")),
        ("mount_options", (*REQUIRED, "retrans=1")),
        ("mount_options", (*REQUIRED, "rsize=65536")),
        ("mount_options", (*REQUIRED, "wsize=65536")),
        ("mount_options", (*REQUIRED, "sec=krb5")),
        ("mount_options", (*REQUIRED, "noresvport")),
        ("mount_options", list(REQUIRED)),
    ],
)
def test_operation_fields_cannot_be_forged_into_different_scope_or_options(field, value):
    operation = replace(_operation(), **{field: value})
    with pytest.raises(Nfs4ArgumentsError):
        _build(operation)


def test_canonical_message_and_all_derived_fields_must_still_agree():
    original = _operation()
    request = original.message.request
    assert request is not None
    forged = replace(request, server="other.example.test")
    message = replace(original.message, request=forged)
    with pytest.raises(Nfs4ArgumentsError):
        _build(replace(original, message=message, server=forged.server))
    with pytest.raises(Nfs4ArgumentsError):
        _build(replace(original, message=replace(original.message, owner_id="b" * 32)))
    with pytest.raises(Nfs4ArgumentsError):
        build_nfs4_mount_arguments(cast("Any", {}), "192.0.2.45", profile=NFS4_PROFILE)


def test_original_target_is_refused_even_when_pure_derivation_would_validate_it():
    body = _body()
    body["target_id"] = "default"
    body["policy"]["original_binding_id"] = "original"
    body["spec"]["snapshot"]["target_id"] = "default"
    body["spec"]["binding_id"] = body["policy"]["original_binding_id"]
    original = json.loads(json.dumps(body["policy"]["bindings"][0]))
    original["binding_id"] = body["policy"]["original_binding_id"]
    original["nfs"]["export"] = "/original-archive"
    body["policy"]["bindings"].append(original)
    original["nfs"]["mount_options"] = list(REQUIRED)
    body["spec"]["snapshot"]["binding"] = original["nfs"]
    body["spec"]["snapshot"]["capacity_domain"] = original["capacity_domain"]
    body["spec"]["snapshot"]["capacity_policy_version"] = original["capacity_policy_version"]
    body["spec"]["original_root"] = "/srv/original"
    body["spec"]["snapshot"]["archive_id"] = CONTROLLER_ID
    body = _rehash(body)
    operation = _operation(body)
    assert operation.mountpoint == "/srv/original"
    with pytest.raises(Nfs4ArgumentsError):
        _build(operation)


def test_maximum_approved_path_grammar_stays_bounded_without_reading_targets():
    body = _body()
    body["policy"]["managed_mount_base"] = "/" + "a" * 1023
    binding = body["policy"]["bindings"][0]["nfs"]
    binding["server"] = ".".join(["a" * 63] * 3 + ["b" * 61])
    binding["export"] = "/" + "e" * 1023
    body["spec"]["snapshot"]["binding"] = dict(binding)
    actual = _build(_operation(_rehash(body)))
    assert len(actual.source) == 1278
    assert len(actual.target) == 1025 + len(body["target_id"])
    assert all(
        len(value) <= MAX_NFS4_ARGUMENT_BYTES
        for value in (actual.source, actual.target, actual.data)
    )


def test_module_import_surface_is_stdlib_and_closed_protocol_only():
    tree = ast.parse(Path(module.__file__).read_text())
    imports = {
        item.module if isinstance(item, ast.ImportFrom) else alias.name
        for item in ast.walk(tree)
        if isinstance(item, (ast.Import, ast.ImportFrom))
        for alias in item.names
    }
    assert imports == {
        "__future__",
        "dataclasses",
        "ipaddress",
        "typing",
        "hfcache.storage_provider_protocol",
    }


def test_actual_python312_stdlib_import_compile_and_argument_derivation(tmp_path):
    interpreter = Path("/usr/bin/python3.12")
    if not interpreter.exists():
        pytest.skip("Actual Python3.12 is absent")
    source = Path(module.__file__).resolve()
    operation = _operation()
    script = """
import sys,types,py_compile
package=types.ModuleType('hfcache')
package.__path__=[sys.argv[1]]
sys.modules['hfcache']=package
from hfcache.storage_provider_protocol import (
    decode_request,authorize_provider_message,TrustedProviderScope,
)
from hfcache.storage_provider_nfs4_arguments import build_nfs4_mount_arguments,NFS4_PROFILE
message=decode_request(bytes.fromhex(sys.argv[2]))
request=message.request
scope=TrustedProviderScope(message.controller_id,'/srv/original',message.controller_id,((request.provider_policy_version,request.provider_policy_digest),))
arguments=build_nfs4_mount_arguments(authorize_provider_message(message,scope),'192.0.2.45',profile=NFS4_PROFILE)
assert arguments.flags==14 and arguments.data.endswith(b',sec=sys,hard')
assert not {'pydantic','sqlite3','socket','ctypes','hfcache.config'}.intersection(sys.modules)
py_compile.compile(sys.argv[3],cfile=sys.argv[4],doraise=True)
"""
    result = subprocess.run(
        [
            str(interpreter),
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(source.parent),
            encode_request(operation.message).hex(),
            str(source),
            str(tmp_path / "arguments.pyc"),
        ],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stdout
