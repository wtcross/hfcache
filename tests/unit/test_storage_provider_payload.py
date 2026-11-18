"""INV-026: local POSIX probes with mount-table vectors, never NFS acceptance."""

# Pytest registers the imported local identity fixture by its exact parameter name.
# ruff: noqa: F811

import errno
import hashlib
import json
import os
import sqlite3
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass, replace
from itertools import pairwise

import pytest

from hfcache import storage
from hfcache.errors import SafetyError
from hfcache.job_contract import ProductPolicy
from hfcache.library_models import ProductPolicyView
from hfcache.locking import exclusive_lock, require_archive_lock
from hfcache.models import dump, serialize
from hfcache.paths import ArchiveLayout
from hfcache.storage_provider_contract import StorageProviderRequest
from hfcache.storage_provider_identity import StoragePhysicalIdentity
from hfcache.storage_provider_inventory_codec import (
    decode_identity_evidence,
    encode_identity_evidence,
)
from hfcache.storage_provider_payload import (
    storage_validation_inventory_digest,
    storage_validation_policy_digest,
    validate_storage_provider,
    validation_storage_config,
)
from hfcache.storage_provider_protocol import (
    MAX_EVIDENCE_BYTES,
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
)
from tests.fixtures import examples
from tests.unit.test_preflight_sentinel_gate import _snapshot
from tests.unit.test_storage_provider_contract import _request_payload
from tests.unit.test_storage_provider_identity import target  # noqa: F401 - actual owned FS/vector


@dataclass
class OwnedGlobalGuard:
    """Actual owned local flock context; no installed provider/host qualification."""

    operation_id: str
    request_digest: str
    validation_policy_digest: str
    inventory_digest: str
    token: object
    depth: int = 0
    validations: int = 0
    revoked: bool = False

    def validate(self):
        require_archive_lock(expected=self.token)
        self.validations += 1
        if self.revoked:
            message = "owned test guard revoked"
            raise SafetyError.single(message, code="HFMNT010")

    @contextmanager
    def commit_guard(self):
        self.validate()
        self.depth += 1
        try:
            yield
        finally:
            self.depth -= 1
            self.validate()


def bound_guard(request, policy, others):
    return OwnedGlobalGuard(
        request.operation_id,
        request.digest,
        storage_validation_policy_digest(policy),
        storage_validation_inventory_digest(others),
        require_archive_lock(),
    )


@pytest.fixture
def payload(target, tmp_path, monkeypatch):
    root, request, tables, reads = target
    layout = ArchiveLayout(root)
    for directory in layout.required_directories():
        directory.path.mkdir(mode=directory.mode)
    (root / "unrelated.bin").write_bytes(b"existing payload must survive validation\n")
    # These are explicit kernel-table vectors. Root/device/stat/sentinel, all
    # writable probes and fsync/link/rename operations use our real owned FS.
    monkeypatch.setattr(
        storage,
        "read_mount_table",
        lambda: storage.parse_mount_table(tables["/proc/self/mountinfo"].decode()),
    )
    policy = ProductPolicyView(
        version=request.product_policy_version,
        policy=ProductPolicy(minimum_free_space_gib=0, minimum_free_space_percent=0),
    )
    request = request.model_copy(update={"product_policy": policy.policy})
    with exclusive_lock(
        tmp_path / "owned-global.lock", command="provider unit vector", wait_seconds=0
    ):
        yield layout, request, policy, tables, reads


def execute(payload, *, request=None, policy=None, others=(), guard=None):
    _, original, original_policy, _, _ = payload
    request = request or original
    policy = policy or original_policy
    guard = guard or bound_guard(request, policy, others)
    result = validate_storage_provider(
        request, guard=guard, validation_policy=policy, other_identities=others
    )
    return result, guard


def test_owned_real_probes_require_held_guard_and_return_canonical_ready_facts(
    payload, monkeypatch
):
    layout, request, policy, _, reads = payload
    guard = bound_guard(request, policy, ())
    actual = storage._run_probe
    probes = []

    def owned_probe(probe_layout, exercise, **kwargs):
        assert guard.depth == 1
        require_archive_lock(expected=guard.token)
        assert probe_layout == layout
        probes.append((exercise.__name__, len(reads)))
        return actual(probe_layout, exercise, **kwargs)

    monkeypatch.setattr(storage, "_run_probe", owned_probe)
    result, _ = execute(payload, guard=guard)
    assert result.observation.status == "ready"
    assert result.observation.archive_id == request.spec.archive_id
    assert len(result.evidence) <= MAX_EVIDENCE_BYTES
    facts = json.loads(result.evidence)
    assert result.evidence == serialize(facts).encode()
    assert (
        result.observation.evidence_digest
        == hashlib.sha256(b"hfcache-storage-validation-v1\0" + result.evidence).hexdigest()
    )
    assert facts["request_digest"] == request.digest
    assert facts["validation_policy"]["version"] == request.product_policy_version
    assert facts["minimum_free_space_gib"] == facts["minimum_free_space_percent"] == 0
    assert facts["capacity_domain"] == request.spec.capacity_domain
    assert facts["capacity_policy_version"] == request.spec.capacity_policy_version
    assert facts["inventory"] == []
    assert facts["identity_current"] is True
    assert [name for name, _ in probes] == [
        "_exercise_writability",
        "_exercise_hardlink",
        "_exercise_directory_rename",
        "_exercise_reference_replacement",
    ]
    assert all(later[1] > earlier[1] for earlier, later in pairwise(probes))
    assert guard.depth == 0
    assert not tuple(layout.health.iterdir())
    assert (
        layout.root / "unrelated.bin"
    ).read_bytes() == b"existing payload must survive validation\n"
    assert result.candidate_identity is not None
    assert result.candidate_identity.root_inode == layout.root.stat().st_ino


@pytest.mark.parametrize(
    ("state", "code"), [("wrong", "HFMNT007"), ("missing", "HFMNT005"), ("malformed", "HFMNT006")]
)
def test_wrong_missing_malformed_sentinel_prevents_all_write_hooks_and_changes(
    payload, monkeypatch, state, code
):
    layout, _, _, _, _ = payload
    if state == "missing":
        layout.sentinel.unlink()
    elif state == "malformed":
        layout.sentinel.write_bytes(b"{not-json")
    else:
        layout.sentinel.write_bytes(
            dump(
                examples.sentinel().model_copy(
                    update={"archive_id": "11111111-1111-4111-8111-111111111111"}
                )
            )
        )
    before = _snapshot(layout.root)

    def forbidden(*_args, **_kwargs):
        pytest.fail("bad sentinel reached a writable probe")

    monkeypatch.setattr(storage, "_run_probe", forbidden)
    result, _ = execute(payload)
    assert result.observation.status == "unavailable"
    assert result.observation.archive_id is None
    assert json.loads(result.evidence)["error_codes"] == [code]
    assert _snapshot(layout.root) == before
    assert result.candidate_identity is None


def test_target_configuration_is_frozen_scope_without_toml_hub_or_database_reads(
    payload, monkeypatch
):
    layout, request, policy, _, _ = payload
    config = validation_storage_config(request, policy)
    assert config.archive_root == layout.root
    assert config.archive_id == request.spec.archive_id
    assert config.publication_mode == request.publication_mode
    assert (config.minimum_free_space_gib, config.minimum_free_space_percent) == (0, 0)
    unrelated_default = layout.root.parent / "changed-default"
    unrelated_default.mkdir()
    (unrelated_default / "config.toml").write_text("mutable-default-is-not-authority")
    before = _snapshot(unrelated_default)
    monkeypatch.setenv("HFCACHE_CONFIG", str(unrelated_default / "config.toml"))

    def forbidden(*_args, **_kwargs):
        pytest.fail("payload read mutable configuration, Hub or SQL")

    monkeypatch.setattr(tomllib, "load", forbidden)
    monkeypatch.setattr(tomllib, "loads", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.setattr("hfcache.hub.HubClient", forbidden)
    result, _ = execute(payload)
    assert result.observation.status == "ready"
    assert _snapshot(unrelated_default) == before


@pytest.mark.parametrize("change", ["version", "mode", "scope", "policy-body", "inventory"])
def test_mismatched_policy_request_or_guard_scope_refuses_before_target_inspection(
    payload, monkeypatch, change
):
    _, request, policy, _, _ = payload
    guard = bound_guard(request, policy, ())
    others = ()
    if change == "version":
        policy = policy.model_copy(update={"version": policy.version + 1})
    elif change == "mode":
        policy = policy.model_copy(
            update={"policy": policy.policy.model_copy(update={"publication_mode": "copy"})}
        )
    elif change == "scope":
        guard.request_digest = "f" * 64
    elif change == "policy-body":
        policy = policy.model_copy(
            update={"policy": policy.policy.model_copy(update={"minimum_free_space_percent": 1})}
        )
    else:
        others = (
            StoragePhysicalIdentity(
                "other", "11111111-1111-4111-8111-111111111111", "192.0.2.2", "0xabcd", 1
            ),
        )

    def forbidden(*_args, **_kwargs):
        pytest.fail("scope mismatch reached target inspection")

    monkeypatch.setattr("hfcache.storage_provider_payload.inspect_storage_identity", forbidden)
    with pytest.raises(SafetyError):
        validate_storage_provider(
            request, guard=guard, validation_policy=policy, other_identities=others
        )


@pytest.mark.parametrize("guard", [True, False, {}, None])
def test_ordinary_values_cannot_supply_global_custody(payload, monkeypatch, guard):
    _, request, policy, _, _ = payload

    def forbidden(*_args, **_kwargs):
        pytest.fail("ordinary value reached target I/O")

    monkeypatch.setattr("hfcache.storage_provider_payload.inspect_storage_identity", forbidden)
    with pytest.raises(SafetyError):
        validate_storage_provider(
            request, guard=guard, validation_policy=policy, other_identities=()
        )


@pytest.mark.parametrize("action", ["initialize", "unmount"])
def test_initialization_and_unmount_require_separate_orchestration_before_target_io(
    payload, monkeypatch, action
):
    _, request, policy, _, _ = payload
    if action == "initialize":
        request = StorageProviderRequest.model_validate(_request_payload(action=action))
    else:
        request = request.model_copy(update={"action": action})
    guard = bound_guard(request, policy, ())

    def forbidden(*_args, **_kwargs):
        pytest.fail("unsupported orchestration reached target I/O")

    monkeypatch.setattr("hfcache.storage_provider_payload.inspect_storage_identity", forbidden)
    with pytest.raises(SafetyError):
        validate_storage_provider(
            request, guard=guard, validation_policy=policy, other_identities=()
        )


@pytest.mark.parametrize("change", ["sentinel", "mount"])
def test_identity_change_after_first_real_probe_stops_all_later_writes(
    payload, monkeypatch, change
):
    layout, _, _, tables, _ = payload
    actual = storage._run_probe
    entered = []

    def probe_then_change(probe_layout, exercise, **kwargs):
        entered.append(exercise.__name__)
        problems = actual(probe_layout, exercise, **kwargs)
        if change == "sentinel":
            layout.sentinel.write_bytes(b"{changed-after-first-probe")
        else:
            tables["/proc/self/mountinfo"] = tables["/proc/self/mountinfo"].replace(
                b"addr=192.0.2.1", b"addr=192.0.2.2"
            )
        return problems

    monkeypatch.setattr(storage, "_run_probe", probe_then_change)
    result, _ = execute(payload)
    assert result.observation.status == "unavailable"
    assert json.loads(result.evidence)["identity_current"] is False
    assert entered == ["_exercise_writability"]
    assert not tuple(layout.health.iterdir())


def test_explicit_copy_skips_hardlinks_without_fallback(payload, monkeypatch):
    _, request, policy, _, _ = payload
    policy = policy.model_copy(
        update={"policy": policy.policy.model_copy(update={"publication_mode": "copy"})}
    )
    request = request.model_copy(
        update={"publication_mode": "copy", "product_policy": policy.policy}
    )

    def forbidden(*_args, **_kwargs):
        pytest.fail("explicit copy attempted a hardlink")

    monkeypatch.setattr(os, "link", forbidden)
    result, _ = execute(payload, request=request, policy=policy)
    facts = json.loads(result.evidence)
    assert result.observation.status == "ready"
    assert facts["publication_mode"] == "copy"
    assert (
        next(check for check in facts["checks"] if check["name"] == "hardlink_capability")[
            "outcome"
        ]
        == "skipped"
    )


@pytest.mark.parametrize(
    "failure", ["fsync", "hardlink", "directory-rename", "reference-replacement"]
)
def test_each_required_semantic_failure_refuses_ready_and_keeps_mode(payload, monkeypatch, failure):
    actual_atomic = storage.atomic_write_bytes
    actual_rename = storage.Path.rename
    references = 0

    def io_error(*_args, **_kwargs):
        raise OSError(errno.EIO, "owned injected semantic failure")

    def rename(path, target):
        if path.name == "staging" and target.name == "published":
            io_error()
        return actual_rename(path, target)

    def reference(path, payload, **kwargs):
        nonlocal references
        if path.name == "current.json":
            references += 1
            if references == 2:
                io_error()
        return actual_atomic(path, payload, **kwargs)

    if failure == "fsync":
        monkeypatch.setattr(os, "fsync", io_error)
    elif failure == "hardlink":
        monkeypatch.setattr(os, "link", io_error)
    elif failure == "directory-rename":
        monkeypatch.setattr(storage.Path, "rename", rename)
    else:
        monkeypatch.setattr(storage, "atomic_write_bytes", reference)
    result, _ = execute(payload)
    facts = json.loads(result.evidence)
    assert result.observation.status == "unavailable"
    assert facts["publication_mode"] == "hardlink"
    assert facts["error_codes"]
    assert not tuple(payload[0].health.iterdir())


@pytest.mark.parametrize("overlap", ["uuid", "filesystem", "same-target-changed"])
def test_duplicate_or_ambiguous_ownership_refuses_before_writes(payload, monkeypatch, overlap):
    layout, request, _, _, _ = payload
    actual_fsid = os.statvfs(layout.root).f_fsid
    other = StoragePhysicalIdentity(
        request.target_id if overlap == "same-target-changed" else "other",
        request.spec.archive_id
        if overlap in {"uuid", "same-target-changed"}
        else "11111111-1111-4111-8111-111111111111",
        "192.0.2.1",
        hex(actual_fsid) if overlap != "uuid" else hex(actual_fsid ^ 1 or 2),
        layout.root.stat().st_ino + 1,
    )

    def forbidden(*_args, **_kwargs):
        pytest.fail("ambiguous owner reached write probes")

    monkeypatch.setattr(storage, "_run_probe", forbidden)
    before = _snapshot(layout.root)
    result, _ = execute(payload, others=(other,))
    assert result.observation.status == "unavailable"
    assert _snapshot(layout.root) == before


def test_live_guard_revocation_refuses_before_probe_and_preserves_fixture(payload, monkeypatch):
    layout, request, policy, _, _ = payload
    guard = bound_guard(request, policy, ())
    guard.revoked = True
    before = _snapshot(layout.root)
    with pytest.raises(SafetyError):
        execute(payload, guard=guard)
    assert _snapshot(layout.root) == before


def test_policy_reserve_failure_is_observed_without_selecting_lower_thresholds(payload):
    _, request, policy, _, _ = payload
    policy = policy.model_copy(
        update={"policy": policy.policy.model_copy(update={"minimum_free_space_gib": 1048576})}
    )
    request = request.model_copy(update={"product_policy": policy.policy})
    result, _ = execute(payload, request=request, policy=policy)
    facts = json.loads(result.evidence)
    assert result.observation.status == "unavailable"
    assert facts["minimum_free_space_gib"] == 1048576
    assert "HFMNT011" in facts["error_codes"]


def test_inventory_order_is_canonical_and_malformed_or_oversized_inventory_refuses(payload):
    first = StoragePhysicalIdentity(
        "first", "11111111-1111-4111-8111-111111111111", "192.0.2.2", "0x1234", 1
    )
    second = replace(first, target_id="second")
    assert storage_validation_inventory_digest(
        (first, second)
    ) == storage_validation_inventory_digest((second, first))
    for invalid in (
        (first, first),
        (replace(first, root_inode=0),),
        tuple(replace(first, target_id=f"owner-{i}") for i in range(256)),
    ):
        with pytest.raises(SafetyError):
            execute(payload, others=invalid)


def test_a_new_guard_cannot_substitute_a_different_body_at_the_frozen_policy_version(
    payload, monkeypatch
):
    _, request, policy, _, _ = payload
    changed = policy.model_copy(
        update={"policy": policy.policy.model_copy(update={"minimum_free_space_percent": 1})}
    )
    guard = bound_guard(request, changed, ())

    def forbidden(*_args, **_kwargs):
        pytest.fail("A substituted frozen policy reached target inspection")

    monkeypatch.setattr("hfcache.storage_provider_payload.inspect_storage_identity", forbidden)
    with pytest.raises(SafetyError):
        validate_storage_provider(
            request, guard=guard, validation_policy=changed, other_identities=()
        )


def test_capacity_failure_keeps_its_code_without_unbounded_human_path_details():
    from hfcache.errors import Problem  # noqa: PLC0415 - private evidence projection vector
    from hfcache.preflight import Check  # noqa: PLC0415
    from hfcache.storage_provider_payload import _check_facts  # noqa: PLC0415

    diagnostics = "capacity unavailable for " + "/long-owned-fixture" * 40
    checks = [Check.failed("free_space", (Problem("HFMNT011", diagnostics),))]
    facts, codes = _check_facts(checks)
    assert codes == ("HFMNT011",)
    assert facts[0]["problem_codes"] == ["HFMNT011"]
    assert "capacity_detail" not in facts[0]
    assert len(serialize(facts).encode()) < 1024


def test_bounded_payload_evidence_roundtrips_the_existing_native_receipt_codec(payload):
    _, request, _, _, _ = payload
    result, _ = execute(payload)
    observation = result.observation.model_dump(mode="json")
    reply = {
        "schema_version": 1,
        "controller_id": "11111111-1111-4111-8111-111111111111",
        "operation_id": request.operation_id,
        "owner_id": "a" * 32,
        "request_digest": request.digest,
        "command": "execute",
        "phase": "observed",
        "observed_at": observation["observed_at"],
        "observation": observation,
        "evidence_json": result.evidence.decode(),
        "evidence_digest": result.evidence_sha256,
    }
    parsed = decode_reply(encode_reply(reply))
    assert parsed.evidence_bytes == result.evidence
    assert parsed.evidence_digest == hashlib.sha256(result.evidence).hexdigest()
    assert parsed.observation_bytes is not None
    assert (
        json.loads(parsed.observation_bytes)["evidence_digest"]
        == result.observation.evidence_digest
    )
    message = decode_request(
        encode_request(
            {
                **{
                    key: reply[key]
                    for key in (
                        "schema_version",
                        "controller_id",
                        "operation_id",
                        "owner_id",
                        "request_digest",
                        "command",
                    )
                },
                "request": request.model_dump(mode="json"),
            }
        )
    )
    body: dict[str, object] = {
        "schema_version": 1,
        "selection_digest": "a" * 64,
        "epoch_digest": "b" * 64,
        "boot_id": "22222222-2222-4222-8222-222222222222",
        "receipt_json": parsed.canonical_bytes.decode(),
    }
    raw = encode_identity_evidence(body, message=message)
    assert decode_identity_evidence(raw, message=message).receipt == parsed
