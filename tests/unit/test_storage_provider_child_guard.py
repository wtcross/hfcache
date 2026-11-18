"""Inherited kernel/process source vectors; login fixtures are not root qualification."""

import fcntl
import inspect
import json
import os
import stat
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from typing import Any, cast

import pytest

from hfcache import storage_provider_child_guard as child
from hfcache.errors import SafetyError
from hfcache.job_contract import ProductPolicy
from hfcache.library_models import ProductPolicyView
from hfcache.models import serialize
from hfcache.storage_mounts import parse_mountinfo
from hfcache.storage_provider_contract import StorageProviderRequest
from hfcache.storage_provider_identity import StoragePhysicalIdentity
from hfcache.storage_provider_payload import (
    ProviderValidationGuard,
    storage_validation_inventory_digest,
    storage_validation_policy_digest,
)
from hfcache.storage_provider_protocol import decode_request, encode_request
from tests.fixtures.examples import storage_created_child, storage_provider_initialization_request

SCHEMAS = Path(__file__).parents[1] / "fixtures/schemas"
CONTROLLER = "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90"


@pytest.fixture
def scope(tmp_path):
    body = json.loads((SCHEMAS / "storage-provider-request.json").read_bytes())
    request = StorageProviderRequest.model_validate(body)
    message = decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": CONTROLLER,
                "operation_id": request.operation_id,
                "owner_id": "a" * 32,
                "request_digest": request.digest,
                "command": "execute",
                "request": body,
            }
        )
    )
    policy = ProductPolicyView(
        version=body["product_policy_version"],
        policy=ProductPolicy.model_validate(body["product_policy"])
        if "product_policy" in body
        else ProductPolicy(),
    )
    inventory = (
        StoragePhysicalIdentity(
            "other", "2ca0c2ab-4665-4afa-ad02-bc8591f92a0e", "192.0.2.1", "0x123", 123
        ),
    )
    path = tmp_path / "original.lock"
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    held, directory = os.fstat(descriptor), path.parent.stat()
    namespace = child._namespace("self")
    value = {
        "schema_version": 1,
        "message_json": message.canonical_bytes.decode(),
        "validation_policy": policy.model_dump(mode="json"),
        "validation_policy_digest": storage_validation_policy_digest(policy),
        "inventory_digest": storage_validation_inventory_digest(inventory),
        "inventory": [
            {
                "target_id": "other",
                "archive_id": inventory[0].archive_id,
                "endpoint": "192.0.2.1",
                "filesystem_id": "0x123",
                "root_inode": "123",
            }
        ],
        "parent": {
            "pid": os.getpid(),
            "start_ticks": child._start(os.getpid()),
            "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "pid_namespace_device": namespace[0],
            "pid_namespace_inode": namespace[1],
        },
        "child": {"uid": max(1, os.getuid()), "gid": max(1, os.getgid())},
        "lock": {
            "path": str(path),
            "device": held.st_dev,
            "inode": held.st_ino,
            "uid": held.st_uid,
            "gid": held.st_gid,
            "parent_device": directory.st_dev,
            "parent_inode": directory.st_ino,
            "parent_uid": directory.st_uid,
            "parent_gid": directory.st_gid,
            "parent_mode": stat.S_IMODE(directory.st_mode),
        },
    }
    try:
        yield value, message, policy, inventory, descriptor
    finally:
        os.close(descriptor)


def _decoded(scope, value=None):
    value, message, policy, inventory, _ = scope if value is None else (value, *scope[1:])
    return child._decode_manifest(serialize(value).encode(), message, policy, inventory)


def test_pure_manifest_binds_complete_envelope_policy_and_inventory(scope):
    manifest = _decoded(scope)
    assert manifest.message.canonical_bytes == scope[1].canonical_bytes
    assert manifest.validation_policy_digest == storage_validation_policy_digest(scope[2])
    assert manifest.inventory_digest == storage_validation_inventory_digest(scope[3])
    assert manifest.lock_path.name == "original.lock"
    with pytest.raises(SafetyError):
        child._decode_manifest(
            serialize(scope[0]).encode(),
            scope[1],
            ProductPolicyView(
                version=scope[2].version,
                policy=scope[2].policy.model_copy(
                    update={
                        "maximum_revisions": 5 if scope[2].policy.maximum_revisions == 3 else 3,
                    }
                ),
            ),
            scope[3],
        )
    with pytest.raises(SafetyError):
        child._decode_manifest(serialize(scope[0]).encode(), scope[1], scope[2], ())


@pytest.mark.parametrize("where", ["outer", "parent", "child", "lock"])
def test_manifest_extra_authority_flags_refused(scope, where):
    value = scope[0]
    target = value if where == "outer" else value[where]
    target["qualified"] = True
    with pytest.raises(SafetyError):
        _decoded(scope)


@pytest.mark.parametrize(
    "field", ["pid", "start_ticks", "pid_namespace_device", "pid_namespace_inode"]
)
def test_manifest_versions_and_process_identities_never_coerce_booleans(scope, field):
    scope[0]["parent"][field] = True
    with pytest.raises(SafetyError):
        _decoded(scope)


def test_manifest_policy_version_is_not_a_boolean_alias_for_one(scope):
    scope[0]["validation_policy"]["version"] = True
    with pytest.raises(ValueError, match="version"):
        _decoded(scope)


@pytest.mark.parametrize("where", ["child", "lock"])
def test_manifest_credential_ids_are_strict(scope, where):
    scope[0][where]["uid"] = False
    with pytest.raises(SafetyError):
        _decoded(scope)


@pytest.mark.parametrize(
    "path", ["/", "relative", "/a/../b", "/a//b", "/a/./b", "/a/", "/a/space path"]
)
def test_manifest_cannot_supply_arbitrary_or_noncanonical_lock_path(scope, path):
    scope[0]["lock"]["path"] = path
    with pytest.raises(SafetyError):
        _decoded(scope)


def test_manifest_duplicate_keys_and_wrong_message_bytes_refused(scope):
    with pytest.raises(SafetyError):
        child._decode_manifest(b'{"schema_version":1,"schema_version":1}', *scope[1:4])
    scope[0]["message_json"] += " "
    with pytest.raises(SafetyError):
        _decoded(scope)


def test_private_input_reader_returns_immutable_complete_facts_without_a_guard(scope):
    raw = serialize(scope[0]).encode()
    inputs = child._inputs(raw)
    assert inputs.message == scope[1]
    assert inputs.validation_policy == scope[2]
    assert inputs.inventory == scope[3]
    assert not isinstance(inputs, ProviderValidationGuard)
    with pytest.raises(FrozenInstanceError):
        inputs.inventory = ()  # pyrefly: ignore[read-only] - hostile mutation vector
    assert child._decode_manifest(raw, inputs.message, inputs.validation_policy, inputs.inventory)


def _initialization_phase(scope, phase):
    request = storage_provider_initialization_request()
    message = decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": CONTROLLER,
                "operation_id": request.operation_id,
                "owner_id": "a" * 32,
                "request_digest": request.digest,
                "command": "execute",
                "request": request.model_dump(mode="json"),
            }
        )
    )
    value = dict(scope[0])
    value.update(
        schema_version=2, message_json=message.canonical_bytes.decode(), phase=phase, creation=None
    )
    if phase != "initialize-parent":
        created = storage_created_child()
        value["creation"] = {"evidence_json": created.evidence.decode(), "digest": created.digest}
    return value, message


@pytest.mark.parametrize(
    "phase", ["initialize-parent", "initialize-archive", "initialize-validate"]
)
def test_phase_inputs_preserve_exact_initialize_request_and_creation_facts(scope, phase):
    value, message = _initialization_phase(scope, phase)
    raw = serialize(value).encode()
    inputs = child._inputs(raw)
    manifest = child._decode_manifest(raw, message, scope[2], scope[3])
    assert inputs.phase == manifest.phase == phase
    assert inputs.message == manifest.message == message
    assert message.request is not None
    assert message.request.action == "initialize"
    assert inputs.creation_evidence == manifest.creation_evidence
    if phase != "initialize-parent":
        assert inputs.creation_evidence == storage_created_child().evidence
    # Decoding facts does not produce a live inherited guard or creation grant.
    assert not isinstance(inputs, ProviderValidationGuard)


@pytest.mark.parametrize("phase", ["validate", "initialize-parent", "initialize-archive"])
def test_old_manifest_cannot_authorize_initialize_or_accept_a_phase_override(scope, phase):
    value, message = _initialization_phase(scope, phase)
    value["schema_version"] = 1
    value.pop("phase")
    value.pop("creation")
    with pytest.raises(SafetyError):
        child._decode_manifest(serialize(value).encode(), message, scope[2], scope[3])


@pytest.mark.parametrize("attack", ["phase", "digest", "scope", "parent-context"])
def test_phase_context_cannot_change_without_exact_root_scope(scope, attack):
    value, message = _initialization_phase(scope, "initialize-archive")
    if attack == "phase":
        value["phase"] = "arbitrary-command"
    elif attack == "digest":
        value["creation"]["digest"] = "0" * 64
    elif attack == "scope":
        evidence = json.loads(value["creation"]["evidence_json"])
        evidence["archive_id"] = "11111111-1111-4111-8111-111111111111"
        value["creation"]["evidence_json"] = serialize(evidence)
    else:
        value["phase"] = "initialize-parent"
    with pytest.raises((SafetyError, ValueError)):
        child._decode_manifest(serialize(value).encode(), message, scope[2], scope[3])


@pytest.mark.parametrize("view", ["host", "executor"])
def test_creation_delegation_refuses_control_mount_or_descendant_in_either_view(monkeypatch, view):
    point = Path("/owned/managed/.provider-control-example")
    original = child._read
    table = (
        f"1 0 8:1 / / rw - xfs root rw\n2 1 0:2 / {point}/child rw - nfs4 nas:/approved rw\n"
    ).encode()

    def source(path, maximum=child._PROC_BYTES):
        if str(path) in {"/proc/1/mountinfo", "/proc/self/mountinfo"}:
            if (str(path) == "/proc/1/mountinfo") == (view == "host"):
                return table
            return b"1 0 8:1 / / rw - xfs root rw\n"
        return original(path, maximum)

    monkeypatch.setattr(child, "_read", source)
    with pytest.raises(SafetyError):
        child._control_scope_absent(point)


@pytest.mark.parametrize("field", ["validation_policy", "inventory", "message_json"])
def test_manifest_facts_cannot_change_without_matching_full_scope(scope, field):
    if field == "validation_policy":
        scope[0][field]["policy"]["minimum_free_space_gib"] = 7
    elif field == "inventory":
        scope[0][field][0]["endpoint"] = "192.0.2.2"
    else:
        body = json.loads(scope[0][field])
        body["owner_id"] = "b" * 32
        scope[0][field] = serialize(body)
    with pytest.raises(SafetyError):
        _decoded(scope)


def test_private_login_manifest_capture_binds_fd_mode_inode_and_bytes(scope, tmp_path):
    path = tmp_path / "owned-manifest.json"
    path.write_text(serialize(scope[0]))
    path.chmod(0o400)
    descriptor = os.open(path, os.O_RDONLY)
    try:
        capture = child._capture_manifest(descriptor, owner_uid=os.getuid())
        assert capture[1] == serialize(scope[0]).encode()
        os.link(path, tmp_path / "other-link")
        with pytest.raises(SafetyError):
            child._capture_manifest(descriptor, owner_uid=os.getuid())
    finally:
        os.close(descriptor)


@pytest.mark.parametrize("mode", [0o600, 0o640, 0o444, 0o200])
def test_private_manifest_rejects_mutable_or_unapproved_file_mode(scope, tmp_path, mode):
    path = tmp_path / "manifest.json"
    path.write_text(serialize(scope[0]))
    descriptor = os.open(path, os.O_RDONLY)
    path.chmod(mode)
    try:
        with pytest.raises(SafetyError):
            child._capture_manifest(descriptor, owner_uid=os.getuid())
    finally:
        os.close(descriptor)


def test_private_manifest_rejects_write_capable_descriptor(scope, tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text(serialize(scope[0]))
    descriptor = os.open(path, os.O_RDWR)
    path.chmod(0o400)
    try:
        with pytest.raises(SafetyError):
            child._capture_manifest(descriptor, owner_uid=os.getuid())
    finally:
        os.close(descriptor)


def test_public_factory_has_no_uid_or_trust_override_and_refuses_login_manifest(scope, tmp_path):
    assert list(inspect.signature(child.load_inherited_provider_guard).parameters) == [
        "manifest_fd",
        "lock_fd",
        "parent_pidfd",
        "expected_request",
        "validation_policy",
        "inventory",
        "expected_intake",
    ]
    if os.getuid() == 0:
        pytest.skip("login-only refusal vector, never root qualification")
    path = tmp_path / "owned-manifest.json"
    path.write_text(serialize(scope[0]))
    path.chmod(0o400)
    descriptor = os.open(path, os.O_RDONLY)
    pidfd = os.pidfd_open(os.getpid())
    before = len(list(Path("/proc/self/fd").iterdir()))
    try:
        with pytest.raises(SafetyError):
            child.load_inherited_provider_guard(
                descriptor,
                scope[4],
                pidfd,
                expected_request=scope[1],
                validation_policy=scope[2],
                inventory=scope[3],
            )
        with pytest.raises(SafetyError):
            child.read_inherited_provider_inputs(descriptor)
        assert len(list(Path("/proc/self/fd").iterdir())) == before
    finally:
        os.close(pidfd)
        os.close(descriptor)


def test_actual_inherited_parent_flock_and_pidfd_private_login_process_vector(scope):
    """Real parent PID differs from child PID; deliberately not root qualification."""
    manifest = _decoded(scope)
    pidfd = os.pidfd_open(os.getpid())
    reader, writer = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(reader)
        try:
            child._parent(manifest, pidfd, owner_uid=os.getuid())
            child._lock(manifest, scope[4])
            os.write(writer, b"parent-flock-and-pidfd-proved")
        except BaseException:  # noqa: BLE001 - report child-only vector failure before _exit
            os.write(writer, b"refused")
        finally:
            os._exit(0)
    os.close(writer)
    try:
        assert os.read(reader, 128) == b"parent-flock-and-pidfd-proved"
        assert os.waitpid(pid, 0)[1] == 0
    finally:
        os.close(reader)
        os.close(pidfd)


def test_private_kernel_lock_rejects_replaced_path_and_freed_original(scope):
    manifest = _decoded(scope)
    child._lock(manifest, scope[4])
    original = manifest.lock_path.with_suffix(".retained")
    manifest.lock_path.rename(original)
    manifest.lock_path.write_bytes(b"replacement")
    manifest.lock_path.chmod(0o600)
    with pytest.raises(SafetyError):
        child._lock(manifest, scope[4])
    manifest.lock_path.unlink()
    original.rename(manifest.lock_path)
    fcntl.flock(scope[4], fcntl.LOCK_UN)
    with pytest.raises(SafetyError):
        child._lock(manifest, scope[4])


def test_private_lock_refuses_wrong_owner_pid_even_when_same_inode_is_held(scope):
    manifest = _decoded(scope)
    with pytest.raises(SafetyError):
        child._lock(replace(manifest, parent_pid=manifest.parent_pid + 1), scope[4])


def test_private_pidfd_refuses_non_pidfd_and_process_start_mismatch(scope):
    manifest = _decoded(scope)
    with pytest.raises(SafetyError):
        child._parent(manifest, scope[4], owner_uid=os.getuid())
    pidfd = os.pidfd_open(os.getpid())
    try:
        with pytest.raises(SafetyError):
            child._parent(
                replace(manifest, parent_start=manifest.parent_start + 1),
                pidfd,
                owner_uid=os.getuid(),
            )
    finally:
        os.close(pidfd)


def test_parent_pidfd_proof_does_not_dereference_foreign_root_namespace(scope, monkeypatch):
    manifest = _decoded(scope)
    pidfd = os.pidfd_open(os.getpid())
    monkeypatch.setattr(
        child, "_namespace", lambda _: pytest.fail("Root namespace symlink is inaccessible")
    )
    try:
        child._parent(manifest, pidfd, owner_uid=os.getuid())
    finally:
        os.close(pidfd)


def test_pinned_lock_metadata_traverses_search_only_ancestor_without_listing(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("This permission regression requires an unprivileged caller")
    outer = tmp_path / "search-only"
    outer.mkdir()
    inner = outer / "lock-parent"
    inner.mkdir()
    expected = inner.stat()
    outer.chmod(0o111)
    try:
        descriptor = child._directory(inner)
        try:
            observed = os.fstat(descriptor)
            assert (observed.st_dev, observed.st_ino) == (expected.st_dev, expected.st_ino)
        finally:
            os.close(descriptor)
    finally:
        outer.chmod(0o700)


@pytest.mark.parametrize("nspid", [[], ["1"], ["123", "1"]])
def test_parent_pidfd_proof_refuses_foreign_proc_pid_namespace(scope, monkeypatch, nspid):
    manifest = _decoded(scope)
    pidfd = os.pidfd_open(os.getpid())
    actual_status = child._status(os.getpid())
    actual_status["NSpid"] = nspid
    monkeypatch.setattr(child, "_status", lambda _: actual_status)
    try:
        with pytest.raises(SafetyError):
            child._parent(manifest, pidfd, owner_uid=os.getuid())
    finally:
        os.close(pidfd)


def test_actual_pidfd_reports_donor_exit_in_private_login_vector(scope):
    reader, writer = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(writer)
        os.read(reader, 1)
        os._exit(0)
    os.close(reader)
    pidfd = os.pidfd_open(pid)
    manifest = replace(_decoded(scope), parent_pid=pid, parent_start=child._start(pid))
    try:
        child._parent(manifest, pidfd, owner_uid=os.getuid())
        os.write(writer, b"x")
        assert os.waitpid(pid, 0)[1] == 0
        with pytest.raises(SafetyError):
            child._parent(manifest, pidfd, owner_uid=os.getuid())
    finally:
        os.close(writer)
        os.close(pidfd)


def test_private_directory_refuses_nonlocal_mount_before_any_path_open(scope, monkeypatch):
    records = parse_mountinfo(b"1 0 0:8 / / rw - nfs4 nas.example.test:/parent rw,hard\n")
    monkeypatch.setattr(child, "_mounts", lambda: records)
    monkeypatch.setattr(child.os, "open", lambda *_a, **_k: pytest.fail("ordinary path I/O"))
    with pytest.raises(SafetyError):
        child._directory(_decoded(scope).lock_path.parent)


def test_private_manifest_refuses_nonlocal_fd_before_fstat_or_data_read(scope, monkeypatch):
    records = parse_mountinfo(b"99 0 0:8 / / rw - nfs4 nas.example.test:/parent rw,hard\n")
    monkeypatch.setattr(child, "_mounts", lambda: records)
    monkeypatch.setattr(child, "_fdinfo", lambda _: b"mnt_id:\t99\n")
    monkeypatch.setattr(child.os, "fstat", lambda *_: pytest.fail("nonlocal FD metadata access"))
    with pytest.raises(SafetyError):
        child._capture_manifest(scope[4], owner_uid=os.getuid())


def _status_vector(manifest):
    uid, gid = manifest.child_ids
    return {
        "Uid": [str(uid)] * 4,
        "Gid": [str(gid)] * 4,
        "Groups": [],
        "NoNewPrivs": ["1"],
        **{key: ["0000000000000000"] for key in ("CapEff", "CapPrm", "CapInh", "CapAmb")},
    }


@pytest.mark.parametrize(
    "changed", ["Uid", "Gid", "Groups", "NoNewPrivs", "CapEff", "CapPrm", "CapInh", "CapAmb"]
)
def test_private_child_credential_vectors_refuse_privilege(scope, monkeypatch, changed):
    manifest = _decoded(scope)
    values = _status_vector(manifest)
    values[changed] = ["0"] if changed in {"Uid", "Gid", "Groups", "NoNewPrivs"} else ["1"]
    monkeypatch.setattr(child, "_status", lambda _: values)
    monkeypatch.setattr(child.os, "getresuid", lambda: (manifest.child_ids[0],) * 3)
    monkeypatch.setattr(child.os, "getresgid", lambda: (manifest.child_ids[1],) * 3)
    with pytest.raises(SafetyError):
        child._child(manifest)


def test_guard_process_local_lifecycle_checks_before_mutex_and_fd_reuse(scope, monkeypatch):
    """Private lifecycle vectors do not create a public qualified capability."""
    descriptors = cast("tuple[int, int, int]", tuple(os.dup(scope[4]) for _ in range(3)))
    guard = child.InheritedProviderValidationGuard(
        _decoded(scope), descriptors, ((), b""), _key=child._KEY
    )
    assert isinstance(guard, ProviderValidationGuard)
    checked = []
    monkeypatch.setattr(guard, "_validate", lambda: checked.append("validated"))
    with guard.commit_guard():
        assert checked == ["validated"]
    assert checked == ["validated", "validated"]
    assert guard.operation_id == scope[1].operation_id
    assert guard.request_digest == scope[1].request_digest
    with pytest.raises(AttributeError):
        cast("Any", guard).request_digest = "0" * 64
    original_close = os.close

    def close(descriptor):
        assert not guard._active
        original_close(descriptor)

    monkeypatch.setattr(child.os, "close", close)
    guard.close()
    with pytest.raises(SafetyError):
        guard.validate()
    assert not guard._active
    for descriptor in descriptors:
        with pytest.raises(OSError, match="Bad file descriptor"):
            os.fstat(descriptor)

    class NeverMutex:
        def __enter__(self):
            pytest.fail("fork copy touched an inherited mutex")

        def __exit__(self, *_):
            return False

    guard._mutex = cast("Any", NeverMutex())
    guard._pid = -1
    with pytest.raises(SafetyError):
        guard.validate()


def test_direct_constructor_cannot_grant_capability(scope):
    with pytest.raises(SafetyError):
        child.InheritedProviderValidationGuard(_decoded(scope), (0, 1, 2), ((), b""), _key=object())
