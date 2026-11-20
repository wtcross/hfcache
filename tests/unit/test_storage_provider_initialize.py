"""INV-026/ADR175: owned POSIX creation/transactions, never NFS qualification."""

import errno
import hashlib
import json
import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from hfcache import archive, storage
from hfcache import storage_provider_initialize as initialize
from hfcache.errors import SafetyError
from hfcache.library_models import ProductPolicyView
from hfcache.locking import exclusive_lock, require_archive_lock
from hfcache.models import serialize
from hfcache.paths import ArchiveLayout
from hfcache.storage_models import StorageProviderPolicy
from hfcache.storage_provider_contract import StorageProviderRequest
from hfcache.storage_provider_identity import StoragePhysicalIdentity
from hfcache.storage_provider_initialize import (
    CreatedArchiveChild,
    create_storage_archive_child,
    initialize_storage_provider,
    storage_initialization_control_mountpoint,
)
from tests.unit.test_preflight_sentinel_gate import _snapshot
from tests.unit.test_storage_provider_contract import _policy, _request_payload
from tests.unit.test_storage_provider_identity import fixture_mount_id
from tests.unit.test_storage_provider_payload import bound_guard


def test_private_creation_facts_are_versioned_canonical_golden_data():
    from tests.fixtures.examples import storage_created_child  # noqa: PLC0415 - private golden

    expected = storage_created_child()
    raw = (
        Path(__file__).parents[1] / "fixtures/schemas/private/storage-created-child.json"
    ).read_bytes()
    assert expected.evidence == raw
    assert CreatedArchiveChild.from_evidence(raw) == expected
    assert expected.schema_version == 1


class Interrupted(BaseException):
    """Crash vector: unlike OSError this preserves atomic-write temporaries."""


@dataclass
class LocalCreationCustody:
    """Local live capability seam only; no actual broker/host drain claim."""

    operation_id: str
    request_digest: str
    creation_evidence: bytes
    creation_digest: str
    token: object
    depth: int = 0
    revoked: bool = False

    def validate(self):
        require_archive_lock(expected=self.token)
        if self.revoked:
            message = "local custody revoked"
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


@pytest.fixture
def scope(tmp_path, monkeypatch):
    def prepare(*, relative="secondary", local_final=False):
        value = _policy(allow_initialization=True).model_dump(mode="json")
        base = tmp_path / "managed"
        base.mkdir(exist_ok=True)
        value["managed_mount_base"] = str(base)
        value["bindings"][1]["archive_subdirectory"] = relative
        policy = StorageProviderPolicy.model_validate(value)
        request = StorageProviderRequest.model_validate(
            _request_payload(action="initialize", policy=policy)
        )
        derived = storage_initialization_control_mountpoint(request)
        assert derived == base / ".provider-control-secondary"
        control = derived
        if local_final:
            # Unit vector for the control alias only: the final child stays at
            # its real inode/path while kernel table vectors change phases.
            # No mount or actual NFS proof is claimed by this POSIX rehearsal.
            control = base
            monkeypatch.setattr(
                initialize, "storage_initialization_control_mountpoint", lambda _: base
            )
        else:
            control.mkdir()
        (control / "unrelated.bin").write_bytes(b"unrelated export content\n")
        tables = {}
        reads = []

        def phase(*, final=False, keep_control=False):
            point = base / request.target_id if final else control
            export = "/approved/" + relative if final else "/approved"
            observed = point.stat()
            device = f"{os.major(observed.st_dev)}:{os.minor(observed.st_dev)}"
            row = (
                f"{fixture_mount_id(point)} 1 {device} / {point} rw,nosuid,nodev,noexec - nfs4 "
                f"nas.example.test:{export} rw,hard,addr=192.0.2.1,proto=tcp,local_lock=none\n"
            )
            if keep_control:
                row += (
                    f"11 1 {device} / {control} rw,nosuid,nodev,noexec - nfs4 "
                    "nas.example.test:/approved rw,hard,addr=192.0.2.1,proto=tcp\n"
                )
            raw = ("1 0 8:1 / / rw - xfs /dev/fixture rw\n" + row).encode()
            tables.update({"/proc/1/mountinfo": raw, "/proc/self/mountinfo": raw})

        def mountinfo(path):
            reads.append(str(path))
            return tables[str(path)]

        monkeypatch.setattr("hfcache.storage_provider_identity._mountinfo", mountinfo)
        device = f"{os.major(control.stat().st_dev)}:{os.minor(control.stat().st_dev)}"
        monkeypatch.setattr(
            "hfcache.storage_provider_identity._read_volume_table",
            f"NV SERVER PORT DEV FSID FSC\nv4 c0000201 801 {device} f:9 no\n".encode,
        )
        monkeypatch.setattr(
            storage,
            "read_mount_table",
            lambda: storage.parse_mount_table(tables["/proc/self/mountinfo"].decode()),
        )
        phase()
        return request, control, phase, tables, reads

    with exclusive_lock(
        tmp_path / "global.lock", command="initialization unit vector", wait_seconds=0
    ):
        yield prepare


def guard_for(request, others=()):
    return bound_guard(
        request,
        ProductPolicyView(version=request.product_policy_version, policy=request.product_policy),
        others,
    )


def create(request, *, guard=None, others=()):
    return create_storage_archive_child(
        request,
        guard=guard if guard is not None else guard_for(request, others),
        other_identities=others,
    )


def final_scope(scope):
    request, control, phase, tables, reads = scope(local_final=True)
    guard = guard_for(request)
    created = create(request, guard=guard)
    phase(final=True)
    custody = LocalCreationCustody(
        request.operation_id,
        request.digest,
        created.evidence,
        created.digest,
        require_archive_lock(),
    )
    return request, control, created, guard, custody, tables, reads


def finish(request, guard, custody, *, others=()):
    return initialize_storage_provider(
        request, guard=guard, creation_custody=custody, other_identities=others
    )


def test_exclusive_owned_child_preserves_unrelated_export_and_binds_canonical_facts(
    scope, monkeypatch
):
    request, control, _, _, reads = scope()
    guard = guard_for(request)
    actual = os.mkdir
    calls = []

    def mkdir(path, *args, **kwargs):
        calls.append((path, guard.depth, len(reads)))
        assert guard.depth == 1
        require_archive_lock(expected=guard.token)
        return actual(path, *args, **kwargs)

    monkeypatch.setattr(initialize.os, "mkdir", mkdir)
    facts = create(request, guard=guard)
    child = control / "secondary"
    assert calls == [("secondary", 1, calls[0][2])]
    assert calls[0][2] >= 4
    assert child.stat().st_mode & 0o777 == 0o750
    assert facts.child_inode == child.stat().st_ino
    assert facts.child_ctime_ns == child.stat().st_ctime_ns
    assert facts.child_mtime_ns == child.stat().st_mtime_ns
    assert facts.parent_inode == control.stat().st_ino
    assert facts.request_digest == request.digest
    assert facts.parent_source == "nas.example.test:/approved"
    assert facts.evidence == serialize(json.loads(facts.evidence)).encode()
    assert CreatedArchiveChild.from_evidence(facts.evidence) == facts
    assert (
        facts.digest
        == hashlib.sha256(b"hfcache-storage-created-child-v1\0" + facts.evidence).hexdigest()
    )
    assert tuple(child.iterdir()) == ()
    assert (control / "unrelated.bin").read_bytes() == b"unrelated export content\n"


def test_existing_intermediate_parent_is_read_only_and_final_leaf_only_is_created(scope):
    request, control, *_ = scope(relative="existing/new-owned")
    parent = control / "existing"
    parent.mkdir()
    (parent / "keep.bin").write_bytes(b"retain")
    facts = create(request)
    assert facts.child_inode == (parent / "new-owned").stat().st_ino
    assert (parent / "keep.bin").read_bytes() == b"retain"


@pytest.mark.parametrize("state", ["empty", "content", "file", "symlink"])
def test_existing_leaf_is_never_adopted_or_cleaned_even_empty(scope, state):
    request, control, *_ = scope()
    leaf = control / "secondary"
    if state in {"empty", "content"}:
        leaf.mkdir()
        if state == "content":
            (leaf / "unknown.bin").write_bytes(b"unknown")
    elif state == "file":
        leaf.write_bytes(b"unknown")
    else:
        leaf.symlink_to("unrelated.bin")
    before = _snapshot(control)
    with pytest.raises(SafetyError) as failure:
        create(request)
    assert failure.value.problems[0].code == "HFMNT014"
    assert _snapshot(control) == before


@pytest.mark.parametrize("state", ["missing", "symlink"])
def test_unknown_intermediate_parent_is_not_created_or_followed(scope, state):
    request, control, *_ = scope(relative="existing/new-owned")
    if state == "symlink":
        (control / "existing").symlink_to(control, target_is_directory=True)
    before = _snapshot(control)
    with pytest.raises(SafetyError):
        create(request)
    assert _snapshot(control) == before


@pytest.mark.parametrize(
    "change",
    [
        lambda raw: raw.splitlines()[0] + b"\n",
        lambda raw: raw.replace(b"nas.example.test:/approved", b"wrong.example.test:/approved"),
        lambda raw: raw.replace(b" - nfs4 ", b" - xfs "),
        lambda raw: raw.replace(b"rw,hard,", b"rw,soft,"),
        lambda raw: raw.replace(b"rw,nosuid,nodev,noexec", b"ro,nosuid,nodev,noexec"),
    ],
)
def test_unproved_parent_mount_prevents_any_target_io(scope, monkeypatch, change):
    request, control, _, tables, _ = scope()
    before = _snapshot(control)
    tables.update({name: change(raw) for name, raw in tables.items()})
    monkeypatch.setattr(
        "hfcache.storage_provider_identity._open_root", lambda _: pytest.fail("unproved target IO")
    )
    with pytest.raises(SafetyError):
        create(request)
    assert _snapshot(control) == before


@pytest.mark.parametrize("action", ["validate", "realize", "unmount"])
def test_other_actions_never_create_or_initialize_from_missing_sentinel(scope, action):
    request, control, *_ = scope()
    wrong = request.model_copy(update={"action": action, "initialize_confirmation": None})
    before = _snapshot(control)
    with pytest.raises(SafetyError):
        create(wrong)
    assert _snapshot(control) == before


@pytest.mark.parametrize(
    "change",
    [
        {"initialize_confirmation": None},
        {"spec_digest": "0" * 64},
        {"publication_mode": "copy"},
    ],
)
def test_forged_model_copy_cannot_bypass_full_exact_confirmation_scope(scope, change):
    request, control, *_ = scope()
    before = _snapshot(control)
    with pytest.raises(SafetyError):
        create(request.model_copy(update=change))
    assert _snapshot(control) == before


def test_full_inventory_and_live_global_guard_are_required_before_writes(scope):
    request, control, *_ = scope()
    before = _snapshot(control)
    for invalid in (True, {}, object()):
        with pytest.raises(SafetyError):
            create(request, guard=invalid)
    other = StoragePhysicalIdentity("peer", request.spec.archive_id, "192.0.2.2", "0x123", 42)
    with pytest.raises(SafetyError) as failure:
        create(request, others=(other,))
    assert failure.value.problems[0].code == "HFMNT017"
    guard = guard_for(request)
    guard.inventory_digest = "0" * 64
    with pytest.raises(SafetyError):
        create(request, guard=guard)
    assert _snapshot(control) == before


def test_creation_fsync_failure_preserves_owned_child_and_retry_does_not_adopt_it(
    scope, monkeypatch
):
    request, control, *_ = scope()
    original = os.fsync

    def fail(_descriptor):
        raise OSError(errno.EIO, "owned fault vector")

    monkeypatch.setattr(initialize.os, "fsync", fail)
    with pytest.raises(SafetyError) as failure:
        create(request)
    assert failure.value.problems[0].code == "HFMNT008"
    child = control / "secondary"
    assert child.is_dir()
    assert not tuple(child.iterdir())
    monkeypatch.setattr(initialize.os, "fsync", original)
    before = _snapshot(control)
    with pytest.raises(SafetyError) as failure:
        create(request)
    assert failure.value.problems[0].code == "HFMNT014"
    assert _snapshot(control) == before


def test_final_phase_uses_real_sentinel_last_transaction_under_both_live_guards(scope, monkeypatch):
    request, control, created, guard, custody, _, _ = final_scope(scope)
    actual = archive.atomic_write_bytes
    events = []

    def denied_path_chmod(*args, **kwargs):
        raise PermissionError(errno.EPERM, "provider seccomp denies chmod by path")

    def sentinel_last(path, payload, **kwargs):
        assert guard.depth == custody.depth == 1
        layout = ArchiveLayout(path.parent)
        assert path == layout.sentinel
        assert not path.exists()
        for spec in layout.required_directories():
            assert spec.path.is_dir()
            assert stat.S_IMODE(spec.path.stat().st_mode) == spec.mode
        events.append("sentinel-last")
        return actual(path, payload, **kwargs)

    monkeypatch.setattr(archive, "atomic_write_bytes", sentinel_last)
    monkeypatch.setattr(os, "chmod", denied_path_chmod)
    old_umask = os.umask(0o077)
    try:
        result = finish(request, guard, custody)
    finally:
        os.umask(old_umask)
    assert events == ["sentinel-last"]
    assert result.initialization.sentinel.archive_id == request.spec.archive_id
    assert result.candidate_identity.root_inode == created.child_inode
    assert json.loads(result.evidence)["creation_digest"] == created.digest
    assert json.loads(result.evidence)["phase"] == "initialize-archive"
    assert (
        result.evidence_digest
        == hashlib.sha256(b"hfcache-storage-initialization-v1\0" + result.evidence).hexdigest()
    )
    assert guard.depth == custody.depth == 0
    assert (control / "unrelated.bin").read_bytes() == b"unrelated export content\n"


@pytest.mark.parametrize("invalid", [True, {}, None])
def test_receipt_json_or_boolean_is_not_final_initialization_custody(scope, invalid):
    request, control, _, guard, _, _, _ = final_scope(scope)
    before = _snapshot(control)
    with pytest.raises(SafetyError):
        finish(request, guard, invalid)
    assert _snapshot(control) == before


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("child_inode", 1),
        ("endpoint", "192.0.2.2"),
        ("filesystem_id", "0x1"),
        ("child_ctime_ns", 1),
        ("request_digest", "0" * 64),
    ],
)
def test_final_root_must_match_exact_creation_facts(scope, field, value):
    request, control, created, guard, custody, _, _ = final_scope(scope)
    wrong = replace(created, **{field: value})
    custody.creation_evidence, custody.creation_digest = wrong.evidence, wrong.digest
    before = _snapshot(control)
    with pytest.raises(SafetyError):
        finish(request, guard, custody)
    assert _snapshot(control) == before


@pytest.mark.parametrize("change", ["content", "sentinel", "replaced", "mode", "revoked"])
def test_changed_or_nonempty_created_root_refuses_without_cleanup(scope, change):
    request, control, _, guard, custody, _, _ = final_scope(scope)
    child = control / "secondary"
    if change == "replaced":
        child.rename(control / "original-created-child")
        child.mkdir(mode=0o750)
    elif change == "mode":
        child.chmod(0o700)
    elif change == "revoked":
        custody.revoked = True
    else:
        name = "archive.json" if change == "sentinel" else "unknown.bin"
        (child / name).write_bytes(b"unknown")
    before = _snapshot(control)
    with pytest.raises(SafetyError):
        finish(request, guard, custody)
    assert _snapshot(control) == before


def test_control_mount_must_be_released_before_final_archive_scope(scope, monkeypatch):
    request, control, _, guard, custody, tables, _ = final_scope(scope)
    current = tables["/proc/1/mountinfo"]
    device = f"{os.major(control.stat().st_dev)}:{os.minor(control.stat().st_dev)}"
    extra = (
        f"11 1 {device} / {control} rw,nosuid,nodev,noexec - nfs4 "
        "nas.example.test:/approved rw,hard,addr=192.0.2.1,proto=tcp\n"
    ).encode()
    tables.update(dict.fromkeys(tables, current + extra))
    monkeypatch.setattr(
        "hfcache.storage_provider_identity._open_root",
        lambda _: pytest.fail("control still mounted"),
    )
    with pytest.raises(SafetyError):
        finish(request, guard, custody)


@pytest.mark.parametrize("checkpoint", ["before_write", "before_rename", "after_rename"])
def test_archive_transaction_crash_preserves_partial_artifacts_and_refuses_automatic_retry(
    scope, monkeypatch, checkpoint
):
    request, control, _, guard, custody, _, _ = final_scope(scope)
    actual = archive.atomic_write_bytes

    def interrupted(path, payload, **kwargs):
        def crash(point):
            if point == checkpoint:
                raise Interrupted(point)

        return actual(path, payload, checkpoint=crash, **kwargs)

    monkeypatch.setattr(archive, "atomic_write_bytes", interrupted)
    with pytest.raises(Interrupted, match=checkpoint):
        finish(request, guard, custody)
    child = control / "secondary"
    assert all(spec.path.is_dir() for spec in ArchiveLayout(child).required_directories())
    if checkpoint == "before_rename":
        assert any(storage.is_temporary_sibling(p.name) for p in child.iterdir())
    before = _snapshot(control)
    with pytest.raises(SafetyError):
        finish(request, guard, custody)
    assert _snapshot(control) == before


@pytest.mark.parametrize(
    "mutation",
    [
        lambda value: value.update(extra=True),
        lambda value: value.pop("schema_version"),
        lambda value: value.update(schema_version=2),
        lambda value: value.update(schema_version=True),
        lambda value: value.update(child_inode=True),
        lambda value: value.update(child_gid=-1),
        lambda value: value.update(creation_nonce="bad"),
        lambda value: value.pop("child_uid"),
    ],
)
def test_creation_evidence_is_closed_canonical_bounded_data(scope, mutation):
    request, *_ = scope()
    created = create(request)
    value = json.loads(created.evidence)
    mutation(value)
    with pytest.raises(SafetyError):
        CreatedArchiveChild.from_evidence(serialize(value).encode())
    with pytest.raises(SafetyError):
        CreatedArchiveChild.from_evidence(created.evidence + b" ")


def test_guard_revoked_after_mkdir_preserves_child_and_blocks_later_write_group(scope, monkeypatch):
    request, control, *_ = scope()
    guard = guard_for(request)
    actual = os.mkdir

    def revoke(path, *args, **kwargs):
        actual(path, *args, **kwargs)
        guard.revoked = True

    monkeypatch.setattr(initialize.os, "mkdir", revoke)
    monkeypatch.setattr(
        initialize.os, "fchmod", lambda *_: pytest.fail("revoked guard reached chmod")
    )
    with pytest.raises(SafetyError):
        create(request, guard=guard)
    assert (control / "secondary").is_dir()


def test_changed_parent_mount_after_creation_is_retained_and_never_reported_as_owned(
    scope, monkeypatch
):
    request, control, _, tables, _ = scope()
    actual = os.fsync
    calls = []

    def changed(descriptor):
        actual(descriptor)
        calls.append(descriptor)
        tables.update(
            {
                name: raw.replace(f"{fixture_mount_id(control)} 1 ".encode(), b"20 1 ")
                for name, raw in tables.items()
            }
        )

    monkeypatch.setattr(initialize.os, "fsync", changed)
    with pytest.raises(SafetyError):
        create(request)
    assert calls
    assert (control / "secondary").is_dir()


def test_guard_loss_after_real_sentinel_commit_preserves_identity_but_never_returns_success(
    scope, monkeypatch
):
    request, control, _, guard, custody, _, _ = final_scope(scope)
    actual = archive.initialize_archive

    def revoked(*args, **kwargs):
        result = actual(*args, **kwargs)
        guard.revoked = True
        return result

    monkeypatch.setattr(archive, "initialize_archive", revoked)
    with pytest.raises(SafetyError):
        finish(request, guard, custody)
    assert ArchiveLayout(control / "secondary").sentinel.is_file()
    assert guard.depth == custody.depth == 0
