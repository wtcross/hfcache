"""INV-026/ADR175: local no-follow refusal under owned FDs and mount-table fixtures."""

import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from hfcache import storage_provider_child_guard as child
from hfcache import storage_provider_initialize as initialize
from hfcache.library_models import ProductPolicyView
from hfcache.storage_provider_context_manifest import encode_context_manifest
from hfcache.storage_provider_initialization_refusal import (
    ExistingChildEvidenceError,
    bind_existing_child,
)
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import (
    decode_execution_context,
    encode_execution_context,
)
from hfcache.storage_provider_payload import storage_validation_policy_digest
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    _canonical,
    decode_reply,
    encode_reply,
)
from hfcache.storage_provider_worker import _run_phase
from tests.fixtures.examples import storage_provider_context_document
from tests.unit.test_preflight_sentinel_gate import _snapshot
from tests.unit.test_storage_provider_child_guard import scope as original_fds  # noqa: F401
from tests.unit.test_storage_provider_creation import _message
from tests.unit.test_storage_provider_initialize import scope as tree  # noqa: F401


@pytest.fixture
def registered(tree, original_fds, tmp_path, monkeypatch):  # noqa: F811
    request, root, _, tables, _ = tree(relative="owned/child")
    (root / "owned").mkdir()
    message = _message(request)
    context, _ = storage_provider_context_document()
    context.update(
        controller_id=message.controller_id,
        operation_id=message.operation_id,
        owner_id=message.owner_id,
        request_digest=message.request_digest,
    )
    context["owners"][1].update(
        target_id=request.target_id,
        archive_id=request.spec.archive_id,
        spec_version=request.spec_version,
        spec_digest=request.spec_digest,
    )
    intake = decode_execution_intake(
        encode_execution_intake(
            message, decode_execution_context(encode_execution_context(context))
        )
    )
    body, _, _, _, lock_fd = original_fds
    policy = ProductPolicyView(
        version=request.product_policy_version, policy=request.product_policy
    )
    raw = encode_context_manifest(
        {
            **{key: body[key] for key in ("parent", "child", "lock")},
            "schema_version": 3,
            "intake_json": intake.canonical_bytes.decode(),
            "validation_policy": policy.model_dump(mode="json"),
            "validation_policy_digest": storage_validation_policy_digest(policy),
            "phase": "initialize-parent",
            "creation": None,
        }
    )
    path = tmp_path / "manifest"
    path.write_bytes(raw)
    path.chmod(0o400)
    # The fixture supplies a login-owned manifest and runs donor and child in
    # one test process. All manifest recaptures, original flock checks, POSIX
    # ancestry and leaf operations remain real.
    capture = child._capture_manifest
    monkeypatch.setattr(child, "_capture_manifest", lambda fd: capture(fd, owner_uid=os.getuid()))
    monkeypatch.setattr(child, "_parent", lambda *_: None)
    monkeypatch.setattr(child, "_child", lambda *_: None)
    inputs = child._inputs(raw)
    pidfd = os.pidfd_open(os.getpid())
    try:
        with path.open("rb") as stream:
            guard = child.load_inherited_provider_guard(
                stream.fileno(),
                lock_fd,
                pidfd,
                expected_request=message,
                validation_policy=inputs.validation_policy,
                inventory=inputs.inventory,
                expected_intake=intake,
            )
        try:
            yield request, root, inputs, guard, tables
        finally:
            guard.close()
    finally:
        os.close(pidfd)


def _receipt(case):
    request, _, inputs, guard, _ = case
    outcome = _run_phase(request, inputs, guard)
    message = inputs.message
    return decode_reply(
        encode_reply(
            {
                "schema_version": 1,
                "controller_id": message.controller_id,
                "operation_id": message.operation_id,
                "owner_id": message.owner_id,
                "request_digest": message.request_digest,
                "command": message.command,
                **outcome,
            }
        )
    )


@pytest.mark.parametrize("kind", ["regular", "directory", "symlink"])
def test_registered_child_is_observed_twice_without_leaf_access_or_mkdir(
    registered, kind, monkeypatch
):
    _, root, inputs, _, _ = registered
    parent = root / "owned"
    leaf = parent / "child"
    if kind == "directory":
        leaf.mkdir()
        (leaf / "unknown").write_bytes(b"existing")
    elif kind == "symlink":
        leaf.symlink_to(root / "unrelated.bin")
    else:
        leaf.write_bytes(b"owned")
    before = _snapshot(root)
    stats = []
    actual_stat, actual_open = os.stat, os.open

    def stat(path, *args, **kwargs):
        result = actual_stat(path, *args, **kwargs)
        if path == "child":
            assert kwargs["follow_symlinks"] is False
            assert os.path.samestat(os.fstat(kwargs["dir_fd"]), parent.stat())
            stats.append((result.st_dev, result.st_ino))
        return result

    def open_(path, *args, **kwargs):
        assert path not in ("child", leaf)
        return actual_open(path, *args, **kwargs)

    with monkeypatch.context() as checks:
        checks.setattr(os, "stat", stat)
        checks.setattr(os, "open", open_)
        checks.setattr(os, "mkdir", lambda *_a, **_k: pytest.fail("mkdir attempted"))
        checks.setattr(os, "scandir", lambda *_a, **_k: pytest.fail("enumeration attempted"))
        receipt = _receipt(registered)
    assert _snapshot(root) == before
    assert (receipt.phase, receipt.error_code, receipt.message) == (
        "refused",
        "HFMNT014",
        "Initialization child already exists",
    )
    raw = receipt.evidence_bytes
    assert raw is not None
    facts = bind_existing_child(inputs.message, raw)
    assert facts.leaf_type == kind
    assert facts.control_root_inode == root.stat().st_ino
    assert facts.parent_inode == parent.stat().st_ino
    assert facts.leaf_inode == leaf.lstat().st_ino
    assert stats == [(facts.leaf_device, facts.leaf_inode)] * 2
    assert receipt.evidence_digest == hashlib.sha256(raw).hexdigest()
    assert facts.digest == hashlib.sha256(b"hfcache-storage-existing-child-v1\0" + raw).hexdigest()
    assert receipt.observation_bytes is None


@pytest.mark.parametrize("change", ["leaf", "parent", "mount", "guard", "disappear", "fifo"])
def test_changed_or_unsupported_provenance_never_attests_no_effect(registered, change, monkeypatch):
    _, root, _, guard, tables = registered
    parent = root / "owned"
    leaf = parent / "child"
    if change == "fifo":
        os.mkfifo(leaf)
    else:
        leaf.write_bytes(b"first")
    actual = os.stat
    calls = []

    def stat(path, *args, **kwargs):
        result = actual(path, *args, **kwargs)
        if path != "child" or calls:
            return result
        calls.append(True)
        if change == "leaf":
            leaf.rename(parent / "original")
            leaf.write_bytes(b"second")
        elif change == "parent":
            parent.rename(root / "original-parent")
            original_mkdir(parent)
            (parent / "child").write_bytes(b"second")
        elif change == "mount":
            tables["/proc/1/mountinfo"] += f"977 1 8:12 / {leaf} rw - xfs /dev/nested rw\n".encode()
        elif change == "guard":
            guard._active = False  # Test retirement between the observations.
        elif change == "disappear":
            leaf.unlink()
        return result

    original_mkdir = os.mkdir
    with monkeypatch.context() as checks:
        checks.setattr(os, "stat", stat)
        checks.setattr(os, "mkdir", lambda *_a, **_k: pytest.fail("mkdir attempted"))
        receipt = _receipt(registered)
    if change == "guard":
        guard._active = True  # The fixture still owns its three descriptors.
    assert calls
    assert receipt.phase == "refused"
    assert receipt.message == "Storage provider phase unavailable"
    assert receipt.evidence_bytes is None


@pytest.mark.parametrize("collision", ["absent", "late", "after-effect"])
def test_exclusive_mkdir_preserved_and_late_errors_never_become_no_effect(
    registered, collision, monkeypatch
):
    _, root, _, _, _ = registered
    actual = os.mkdir
    calls = []

    def mkdir(path, *args, **kwargs):
        calls.append(path)
        if collision == "late":
            actual(path, *args, **kwargs)  # A competing fixture creator.
        actual(path, *args, **kwargs)

    monkeypatch.setattr(os, "mkdir", mkdir)
    if collision == "after-effect":

        def fail(*_args):
            raise FileExistsError

        monkeypatch.setattr(os, "fsync", fail)
    receipt = _receipt(registered)
    assert calls == ["child"]
    assert (root / "owned" / "child").is_dir()
    if collision == "absent":
        assert receipt.phase == "running"
        assert receipt.evidence_bytes is not None
        assert initialize.CreatedArchiveChild.from_evidence(receipt.evidence_bytes).child_inode
    else:
        assert receipt.phase == "refused"
        assert receipt.message == "Storage provider phase unavailable"
        assert receipt.evidence_bytes is None


def test_missing_registered_or_mismatched_sealed_input_refuses_generic(registered):
    request, root, inputs, guard, _ = registered
    (root / "owned" / "child").write_bytes(b"retain")
    legacy = replace(inputs, intake=None)
    old = _run_phase(request, legacy, guard)
    assert old["error_code"] == "HFMNT014"
    assert "evidence_json" not in old
    guard._manifest = replace(guard._manifest, intake=None)
    result = _run_phase(request, inputs, guard)
    assert result["error_code"] == "HFMNT010"
    assert "evidence_json" not in result


def test_closed_codec_rejects_inconsistent_request_or_metadata(registered):
    _, root, inputs, _, _ = registered
    (root / "owned" / "child").write_bytes(b"retain")
    raw = _receipt(registered).evidence_bytes
    assert raw is not None
    value = json.loads(raw)
    for name, wrong in (
        ("kind", "other"),
        ("action", "mkdir"),
        ("schema_version", True),
        ("errno", 17),
        ("leaf_type", "fifo"),
        ("leaf_device", False),
        ("parent_device", 2**64),
        ("leaf_inode", value["parent_inode"]),
        ("leaf_device", value["leaf_device"] + 1),
        ("host_mount_id", 0),
        ("parent_inode", value["control_root_inode"]),
        ("filesystem_id", "0x00"),
        ("endpoint", "elsewhere"),
        ("endpoint", "0.0.0.0"),
        ("parent_source", "other:/export"),
        ("request_digest", "0" * 64),
        ("archive_subdirectory", "other"),
    ):
        with pytest.raises(ExistingChildEvidenceError):
            bind_existing_child(inputs.message, _canonical(value | {name: wrong}))
    for name in value:
        with pytest.raises(ExistingChildEvidenceError):
            bind_existing_child(
                inputs.message, _canonical({k: v for k, v in value.items() if k != name})
            )
    for data in (
        raw.rstrip(),
        raw + b" ",
        b" " * (MAX_EVIDENCE_BYTES + 1),
        raw.replace(b'"kind":', b'"kind":"other","kind":'),
    ):
        with pytest.raises(ExistingChildEvidenceError):
            bind_existing_child(inputs.message, data)
    original = inputs.message
    request = original.request
    assert request is not None
    for wrong in (
        replace(original, command="drain"),
        replace(original, request_digest="0" * 64),
        replace(original, request=replace(request, action="validate")),
        replace(
            original,
            request=replace(
                request,
                canonical_bytes=request.canonical_bytes.replace(
                    b'"confirm_empty_owned_root": true', b'"confirm_empty_owned_root": false'
                ),
            ),
        ),
    ):
        with pytest.raises(ExistingChildEvidenceError):
            bind_existing_child(wrong, raw)


def test_single_component_child_binds_golden_full_nfs4_identity():
    raw = (
        Path(__file__).parents[1]
        / "fixtures/schemas/private/storage-existing-initialization-child.json"
    ).read_bytes()
    facts = bind_existing_child(_message(), raw)
    assert facts.evidence == raw
    assert facts.parent_inode == facts.control_root_inode
    assert facts.host_mount_id != facts.executor_mount_id


def test_worker_refuses_divergent_confirmation_before_target_inspection(registered, monkeypatch):
    request, _, inputs, guard, _ = registered
    confirmation = request.initialize_confirmation
    assert confirmation is not None
    changed = request.model_copy(
        update={
            "initialize_confirmation": confirmation.model_copy(
                update={"confirm_empty_owned_root": False}
            )
        }
    )
    monkeypatch.setattr(initialize, "_views", lambda *_a, **_k: pytest.fail("target I/O"))
    result = _run_phase(changed, inputs, guard)
    assert result["phase"] == "refused"
    assert "evidence_json" not in result
