"""Private initialization-result parity and scope; no live mount or custody proof."""

import base64
import hashlib
import json
import subprocess
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from hfcache.archive import InitializationResult
from hfcache.models import ArchiveSentinel, Provenance, dump, serialize
from hfcache.paths import ArchiveLayout
from hfcache.storage_mounts import parse_mountinfo, verify_nfs_mount
from hfcache.storage_provider_contract import (
    storage_provider_archive_binding,
    storage_provider_mountpoint,
)
from hfcache.storage_provider_creation import (
    ProviderCreationError,
    bind_initialized_archive,
    decode_initialized_archive,
    encode_initialized_archive,
)
from hfcache.storage_provider_identity import InspectedStorageIdentity, StoragePhysicalIdentity
from hfcache.storage_provider_initialize import ArchiveCreationCustody, ProviderInitializationResult
from hfcache.storage_provider_protocol import decode_provider_request
from tests.fixtures.examples import storage_created_child, storage_provider_initialization_request
from tests.unit.test_storage_provider_creation import _facts, _message

if TYPE_CHECKING:
    from hfcache.storage_provider_creation import CreatedChildFacts, InitializedIdentityFacts
    from hfcache.storage_provider_identity import _IdentityLease


def _raw(value):
    return serialize(value).encode()


def _initialization_example():
    """Deterministic model/serializer output; no live mount or identity lease."""
    request = storage_provider_initialization_request()
    created = storage_created_child()
    layout = ArchiveLayout(Path(storage_provider_mountpoint(request.spec, request.policy)))
    binding = storage_provider_archive_binding(request.spec, request.policy)
    source = binding.server + ":" + binding.export
    tables = [
        (
            "1 0 8:1 / / rw - xfs /dev/owned-format-fixture rw\n"
            f"{identifier} 1 0:42 / {layout.root} rw,nosuid,nodev,noexec - nfs4 "
            f"{source} rw,vers=4.2,hard,proto=tcp,addr={created.endpoint},local_lock=none\n"
        ).encode()
        for identifier in (10, 11)
    ]
    host, executor = (
        verify_nfs_mount(parse_mountinfo(table), binding, str(layout.root)) for table in tables
    )
    sentinel = ArchiveSentinel(
        archive_id=request.spec.archive_id,
        created_at=datetime(2026, 11, 16, tzinfo=UTC),
        created_by=Provenance(application_version="0.3.4", hostname="owned-format-fixture"),
    )
    physical = StoragePhysicalIdentity(
        request.target_id,
        request.spec.archive_id,
        created.endpoint,
        created.filesystem_id,
        created.child_inode,
    )
    identity = InspectedStorageIdentity(
        request.digest,
        layout.root,
        cast("_IdentityLease", object()),
        42,
        physical,
        hashlib.sha256(dump(sentinel)).hexdigest(),
        host,
        executor,
    )
    initialization = InitializationResult(
        layout,
        sentinel,
        tuple(
            sorted(
                str(layout.archive_relative(item.path)) for item in layout.required_directories()
            )
        ),
        adopted_published=False,
        removed_temporaries=(),
    )
    # This is the exact initializer evidence shape. Its representation reads
    # scalar data only; the deliberately absent lease cannot supply archive I/O.
    evidence = _raw(
        {
            "phase": "initialize-archive",
            "request_digest": request.digest,
            "creation_digest": created.digest,
            "creation": asdict(created),
            "identity": identity.evidence(),
            "created_directories": initialization.created_directories,
        }
    )
    return ProviderInitializationResult(initialization, physical, evidence)


def test_evidence_matches_application_models_bytes_and_domain_digest():
    application = _initialization_example()
    native = bind_initialized_archive(_message(), _facts(), application.evidence)
    assert native.evidence == application.evidence
    assert native.digest == application.evidence_digest
    assert native.creation == _facts()
    assert native.creation_digest == _facts().digest
    assert native.identity.root_inode == application.candidate_identity.root_inode
    assert native.created_directories == application.initialization.created_directories
    assert decode_initialized_archive(native.evidence) == native
    assert encode_initialized_archive(native) == native.evidence
    assert not isinstance(native, ArchiveCreationCustody)
    assert not hasattr(native, "validate")
    assert not hasattr(native.identity, "mountpoint")


@pytest.mark.parametrize(
    ("key", "replacement"),
    [
        ("phase", "initialize-validate"),
        ("phase", True),
        ("request_digest", "a" * 64),
        ("creation_digest", "b" * 64),
        ("created_directories", []),
        ("created_directories", ["unrelated"]),
        ("schema_version", 1),
    ],
)
def test_top_level_is_exact_closed_and_bound(key, replacement):
    value = json.loads(_initialization_example().evidence)
    value[key] = replacement
    with pytest.raises(ProviderCreationError):
        bind_initialized_archive(_message(), _facts(), _raw(value))


@pytest.mark.parametrize(
    ("key", "replacement"),
    [
        ("request_digest", "a" * 64),
        ("target_id", "another-target"),
        ("archive_id", "22222222-2222-4222-8222-222222222222"),
        ("endpoint", "192.0.2.11"),
        ("filesystem_id", "0x99"),
        ("root_inode", "999"),
        ("root_inode", 101),
        ("root_inode", "0101"),
        ("device", "0"),
        ("device", "01"),
        ("device", 42),
        ("sentinel_sha256", "not-a-digest"),
        ("host_mount_id", True),
        ("executor_mount_id", 2**32),
        ("source", "nas.example.test:/archive-test-2/.owned-development-archive"),
        ("mount_root", "/alias"),
        ("mountpoint", "/unproved"),
    ],
)
def test_identity_cannot_change_created_scope_or_types(key, replacement):
    value = json.loads(_initialization_example().evidence)
    value["identity"][key] = replacement
    with pytest.raises(ProviderCreationError):
        bind_initialized_archive(_message(), _facts(), _raw(value))


@pytest.mark.parametrize(
    ("key", "replacement"),
    [
        ("host_options", ["rw", "nosuid", "nodev"]),
        ("host_options", ["ro", "nosuid", "nodev", "noexec"]),
        ("executor_options", ["rw", "nosuid", "nodev", "noexec", "rw"]),
        ("host_super_options", ["rw", "soft", "addr=192.0.2.10"]),
        ("host_super_options", ["rw", "hard", "addr=192.0.2.11"]),
        ("executor_super_options", ["rw", "hard", "proto=udp", "addr=192.0.2.10"]),
        ("executor_super_options", ["rw", "hard", "local_lock=all", "addr=192.0.2.10"]),
        ("executor_super_options", ["rw", "hard", "addr=192.0.2.10", "addr=192.0.2.10"]),
        ("host_options", "rw,nosuid,nodev,noexec"),
        ("host_super_options", []),
    ],
)
def test_options_preserve_required_semantics_and_endpoint(key, replacement):
    value = json.loads(_initialization_example().evidence)
    value["identity"][key] = replacement
    with pytest.raises(ProviderCreationError):
        bind_initialized_archive(_message(), _facts(), _raw(value))


def test_embedded_creation_must_equal_the_prior_exact_receipt():
    value = json.loads(_initialization_example().evidence)
    changed = replace(_facts(), creation_nonce="b" * 64)
    value["creation"] = asdict(changed)
    value["creation_digest"] = changed.digest
    raw = _raw(value)
    assert decode_initialized_archive(raw).creation == changed
    with pytest.raises(ProviderCreationError):
        bind_initialized_archive(_message(), _facts(), raw)


def test_directories_are_exact_fresh_set_order_and_count():
    original = json.loads(_initialization_example().evidence)
    directories = original["created_directories"]
    for changed in (
        directories[:-1],
        list(reversed(directories)),
        [*directories, "published/metadata"],
        [*directories[:-1], directories[0]],
    ):
        value = dict(original, created_directories=changed)
        with pytest.raises(ProviderCreationError):
            decode_initialized_archive(_raw(value))


def test_evidence_is_canonical_bounded_and_requires_every_existing_key():
    raw = _initialization_example().evidence
    for key in json.loads(raw):
        body = json.loads(raw)
        del body[key]
        with pytest.raises(ProviderCreationError):
            decode_initialized_archive(_raw(body))
    duplicate = raw.replace(
        b'"phase": "initialize-archive"',
        b'"phase": "initialize-archive", "phase": "initialize-archive"',
    )
    for malformed in (raw + b" ", raw.rstrip(), raw * 20, duplicate):
        with pytest.raises(ProviderCreationError):
            decode_initialized_archive(malformed)


def test_option_order_is_preserved_in_evidence_instead_of_resorted():
    body = json.loads(_initialization_example().evidence)
    body["identity"]["host_options"] = list(reversed(body["identity"]["host_options"]))
    raw = _raw(body)
    result = bind_initialized_archive(_message(), _facts(), raw)
    assert result.evidence == raw


@pytest.mark.parametrize("field", ["phase", "creation", "identity", "created_directories"])
def test_direct_encoding_refuses_nonprimitive_values_before_object_hooks(field):
    class Unexpected:
        def __eq__(self, _other):
            pytest.fail("Unvalidated result invoked arbitrary comparison")

        def __deepcopy__(self, _memo):
            pytest.fail("Unvalidated result invoked arbitrary copying")

        def __hash__(self):
            return 0

        @property
        def digest(self):
            pytest.fail("Unvalidated result invoked arbitrary digest code")

    native = decode_initialized_archive(_initialization_example().evidence)
    value = (
        (Unexpected(), *native.created_directories[1:])
        if field == "created_directories"
        else Unexpected()
    )
    if field == "phase":
        forged = replace(native, phase=cast("str", value))
    elif field == "creation":
        forged = replace(native, creation=cast("CreatedChildFacts", value))
    elif field == "identity":
        forged = replace(native, identity=cast("InitializedIdentityFacts", value))
    else:
        forged = replace(native, created_directories=cast("tuple[str, ...]", value))
    with pytest.raises(ProviderCreationError):
        encode_initialized_archive(forged)


def test_frozen_explicit_mount_options_are_required_in_both_views():
    request_body = json.loads(storage_provider_initialization_request().model_dump_json())
    options = sorted([*request_body["spec"]["snapshot"]["binding"]["mount_options"], "nconnect=4"])
    request_body["policy"]["bindings"][0]["nfs"]["mount_options"] = options
    request_body["spec"]["snapshot"]["binding"]["mount_options"] = options
    policy_digest = hashlib.sha256(
        b"hfcache-storage-policy-v1\0" + _raw(request_body["policy"])
    ).hexdigest()
    request_body["provider_policy_digest"] = policy_digest
    request_body["spec"]["snapshot"]["provider_policy_digest"] = policy_digest
    request_body["spec_digest"] = hashlib.sha256(
        b"hfcache-storage-spec-v1\0" + _raw(request_body["spec"])
    ).hexdigest()
    request_body["initialize_confirmation"]["spec_digest"] = request_body["spec_digest"]
    native_request = decode_provider_request(_raw(request_body))
    created = replace(_facts(), request_digest=native_request.digest)
    body = json.loads(_initialization_example().evidence)
    body.update(
        request_digest=native_request.digest,
        creation=asdict(created),
        creation_digest=created.digest,
    )
    body["identity"]["request_digest"] = native_request.digest
    # Common safe defaults alone cannot establish an explicit frozen option.
    assert decode_initialized_archive(_raw(body)).creation == created
    with pytest.raises(ProviderCreationError):
        bind_initialized_archive(native_request, created, _raw(body))
    body["identity"]["host_super_options"].append("nconnect=4")
    with pytest.raises(ProviderCreationError):
        bind_initialized_archive(native_request, created, _raw(body))
    body["identity"]["executor_super_options"].append("nconnect=4")
    assert bind_initialized_archive(native_request, created, _raw(body)).creation == created


def test_python312_decode_does_not_load_application_or_sql():
    interpreter = Path("/usr/bin/python3.12")
    if not interpreter.is_file():
        pytest.skip("Actual Python3.12 absent; compatibility check remains required")
    source = Path(__file__).parents[2] / "src/hfcache"
    script = """
import base64,json,sys,types
package=types.ModuleType('hfcache');package.__path__=[sys.argv[1]];sys.modules['hfcache']=package
from hfcache.storage_provider_creation import decode_initialized_archive
result=decode_initialized_archive(base64.b64decode(sys.argv[2],validate=True))
forbidden={'sqlite3','pydantic','hfcache.archive','hfcache.config','hfcache.models'}
assert not forbidden.intersection(sys.modules)
print(json.dumps({'digest':result.digest,'phase':result.phase,'directories':len(result.created_directories)}))
"""
    evidence = _initialization_example().evidence
    result = subprocess.run(
        [
            str(interpreter),
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(source),
            base64.b64encode(evidence).decode(),
        ],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "digest": _initialization_example().evidence_digest,
        "phase": "initialize-archive",
        "directories": 16,
    }
