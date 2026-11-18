"""Source/exclusion owned-local vectors, never Root/old-actor/native proof."""

from __future__ import annotations

import fcntl
import gc
import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_initial_transition_native as module
from hfcache.storage_provider_fixture_outcome import FixtureOutcomeScope
from hfcache.storage_provider_fixture_recovery import (
    FixtureRecoveryError,
    ProtectedFixtureRecoveryApproval,
    ProtectedFixtureRecoveryOwner,
    RecoveryAbsence,
    RecoveryControllerFence,
    _Descriptors,
)

_ROOT = Path(__file__).parents[2]


def approval_data():
    return {
        "schema_version": 1,
        "kind": "operator-fixture-initial-capture-approval",
        "recovery_approval_sha256": "1" * 64,
        "failed_capture_sha256": "2" * 64,
        "failed_actor": {"pid": 1234, "start_ticks": 5678},
        "transition_capture_sha256": "3" * 64,
        "old_broker_disposition": "restored-zero",
    }


def test_approval_is_closed_inert_data_and_has_no_native_methods():
    value = module.decode_initial_capture_approval(module._canonical(approval_data()))
    assert value.failed_actor.pid == 1234
    assert not hasattr(value, "validate")
    assert not hasattr(value, "commit_guard")
    assert not hasattr(value, "fence")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("kind", "other"),
        ("recovery_approval_sha256", "A" * 64),
        ("failed_capture_sha256", 1),
        ("failed_actor", {"pid": True, "start_ticks": 2}),
        ("failed_actor", {"pid": 1, "start_ticks": 2}),
        ("failed_actor", {"pid": 1234, "start_ticks": False}),
        ("failed_actor", {"pid": 1234, "start_ticks": 2, "fd": 4}),
        ("transition_capture_sha256", "0" * 63),
        ("old_broker_disposition", True),
        ("old_broker_disposition", "thaw-any"),
        ("pid", 4),
        ("path", "/anything"),
        ("skip_lock", True),
    ],
)
def test_approval_refuses_selectors_bool_int_coercion_and_unknowns(key, value):
    body = approval_data()
    body[key] = value
    with pytest.raises(module.InitialCaptureTransitionError):
        module.decode_initial_capture_approval(module._canonical(body))


def test_approval_refuses_noncanonical_duplicate_and_oversized():
    body = module._canonical(approval_data())
    for bad in (
        body + b" ",
        body.replace(b'"schema_version":1', b'"schema_version":1,"schema_version":1'),
        b"x" * 16385,
    ):
        with pytest.raises(module.InitialCaptureTransitionError):
            module.decode_initial_capture_approval(bad)


def test_retained_one_approval_is_data_only_and_prepare_refuses_before_exclusion(
    tmp_path, local_qualification, monkeypatch
):
    recovery = local_recovery(tmp_path)
    approval = object.__new__(module.ProtectedInitialCaptureTransitionApproval)
    _Descriptors.__init__(approval)
    approval.recovery = recovery
    approval.data = cast("Any", SimpleNamespace(old_broker_disposition="retained-one"))
    approval.validate_actor = lambda: None
    with pytest.raises(module.InitialCaptureTransitionError) as caught:
        module.ProtectedInitialCaptureTransition.prepare(approval)
    parent = caught.value.retained
    assert type(parent) is module.ProtectedInitialCaptureTransition
    assert parent._exclusion is None
    assert not (tmp_path / module.TRANSITION_LOCK_NAME).exists()


def test_protected_entries_refuse_login_before_any_open(monkeypatch):
    assert os.geteuid() != 0
    recovery = object.__new__(ProtectedFixtureRecoveryApproval)
    monkeypatch.setattr(
        os, "open", lambda *_args, **_kwargs: pytest.fail("open before Root refusal")
    )
    with pytest.raises(module.InitialCaptureTransitionError) as caught:
        module.ProtectedInitialCaptureTransitionApproval(recovery)
    assert type(caught.value.retained) is module.ProtectedInitialCaptureTransitionApproval
    with pytest.raises(module.InitialCaptureTransitionError) as caught:
        module.ProtectedInitialCaptureExclusion.acquire(recovery)
    assert type(caught.value.retained) is module.ProtectedInitialCaptureExclusion


@pytest.fixture
def local_qualification(monkeypatch):
    # These are explicit metadata/Root qualification substitutes only; actual
    # owned FDs/flock/fork and production wrappers still execute below.
    native_fstat, native_stat = os.fstat, os.stat

    def projected(info):
        values = {name: getattr(info, name) for name in dir(info) if name.startswith("st_")}
        values.update(st_uid=0, st_gid=0)
        return cast("Any", SimpleNamespace(**values))

    monkeypatch.setattr(module, "_root", lambda: None)
    monkeypatch.setattr(os, "fstat", lambda descriptor: projected(native_fstat(descriptor)))
    monkeypatch.setattr(os, "stat", lambda *args, **kwargs: projected(native_stat(*args, **kwargs)))
    return native_fstat


def local_recovery(tmp_path, rid="a" * 32, *, max_files=1024):
    plan = json.loads(
        (_ROOT / "tests/fixtures/schemas/private/storage-provider-fixture-plan.json").read_bytes()
    )
    plan["limits"]["max_files"] = max_files
    plan_raw = module._canonical(plan)
    path = tmp_path / "plan.json"
    if not path.exists():
        path.write_bytes(plan_raw)
        path.chmod(0o400)
    recovery = object.__new__(ProtectedFixtureRecoveryApproval)
    _Descriptors.__init__(recovery)
    recovery.base = tmp_path
    recovery.directory = tmp_path / "recovery" / rid
    recovery.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    recovery.old_plan_path, recovery.old_plan_digest = path, hashlib.sha256(plan_raw).hexdigest()
    recovery.recovery_lock_path = tmp_path / "recovery.lock"
    recovery.data = cast("Any", SimpleNamespace(plan_id=plan["plan_id"], recovery_id=rid))
    recovery.validate = lambda: None
    return recovery


def cleanup_local(owner):
    # Explicit test-owned descriptors only; no production early-release API.
    for descriptor in tuple(owner._owned):
        os.close(descriptor)
        owner._owned.pop(descriptor)


def contender(path):
    script = (
        "import os,fcntl,sys; f=os.open(sys.argv[1],os.O_RDWR);\n"
        "try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)\n"
        "except BlockingIOError: sys.exit(7)\n"
    )
    return subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", script, str(path)], check=False
    ).returncode


def test_actual_fixed_plan_lock_excludes_other_rid_and_process(tmp_path, local_qualification):
    first = local_recovery(tmp_path)
    owner = module.ProtectedInitialCaptureExclusion.acquire(first)
    try:
        owner.validate()
        path = tmp_path / module.TRANSITION_LOCK_NAME
        assert contender(path) == 7
        second = local_recovery(tmp_path, "b" * 32)
        with pytest.raises(module.InitialCaptureTransitionError) as caught:
            module.ProtectedInitialCaptureExclusion.acquire(second)
        other = caught.value.retained
        assert type(other) is module.ProtectedInitialCaptureExclusion
        assert other.approval.base == owner.approval.base
        cleanup_local(other)
        assert contender(path) == 7
        with pytest.raises(module.InitialCaptureTransitionError), owner.commit_guard(None):
            pytest.fail("unbound None holder admitted")
    finally:
        cleanup_local(owner)
    assert contender(path) == 0


def test_full_future_budget_refuses_before_lock_creation(tmp_path, local_qualification):
    recovery = local_recovery(tmp_path, max_files=45)
    with pytest.raises(module.InitialCaptureTransitionError) as caught:
        module.ProtectedInitialCaptureExclusion.acquire(recovery)
    assert not (tmp_path / module.TRANSITION_LOCK_NAME).exists()
    cleanup_local(caught.value.retained)


def test_same_inode_different_ofd_loss_is_sticky_before_guard_or_proc(
    tmp_path, local_qualification, monkeypatch
):
    recovery = local_recovery(tmp_path)
    owner = module.ProtectedInitialCaptureExclusion.acquire(recovery)
    slot = owner._descriptor
    original = local_qualification(slot)
    os.close(slot)
    replacement = os.open(tmp_path / module.TRANSITION_LOCK_NAME, os.O_RDWR | os.O_CLOEXEC)
    assert replacement == slot
    try:
        assert local_qualification(slot).st_ino == original.st_ino
        with pytest.raises(module.InitialCaptureTransitionError):
            owner.validate()
        assert owner._failed
        assert slot in owner._uncertain
        assert slot not in owner._owned
        owner._fdinfo = lambda *_args, **_kwargs: pytest.fail("fresh proc after uncertainty")
        with (
            pytest.raises((module.InitialCaptureTransitionError, FixtureRecoveryError)),
            owner.commit_guard(object()),
        ):
            pytest.fail("uncertain guard succeeded")
        with pytest.raises((module.InitialCaptureTransitionError, FixtureRecoveryError)):
            owner.validate()
        assert local_qualification(slot).st_ino == original.st_ino
    finally:
        cleanup_local(owner)
        os.close(replacement)  # Only this test owns the foreign replacement.


@pytest.mark.parametrize("ordinary", [False, True])
def test_outer_retained_owner_keeps_child_exclusion_after_partial_failure_and_gc(
    tmp_path, local_qualification, monkeypatch, ordinary
):
    recovery = local_recovery(tmp_path)
    references = []

    def fail(child, _parent):
        references.append(weakref.ref(child))
        raise OSError

    if ordinary:
        monkeypatch.setattr(ProtectedFixtureRecoveryOwner, "_host", lambda _self: None)
        monkeypatch.setattr(ProtectedFixtureRecoveryOwner, "_capacity", lambda _self: None)
        monkeypatch.setattr(
            ProtectedFixtureRecoveryOwner,
            "_read_original",
            lambda _self: cast(
                "Any",
                SimpleNamespace(
                    scope=FixtureOutcomeScope(
                        "012345abcdef", "1" * 64, "a" * 32, "2" * 64, "3" * 64, 0, "mount-export"
                    )
                ),
            ),
        )
        monkeypatch.setattr(module.ProtectedInitialCaptureExclusion, "_bind_recovery_owner", fail)

        def create():
            return ProtectedFixtureRecoveryOwner.capture(recovery)
    else:
        approval = object.__new__(module.ProtectedInitialCaptureTransitionApproval)
        _Descriptors.__init__(approval)
        approval.recovery = recovery
        approval.data = cast("Any", SimpleNamespace(old_broker_disposition="restored-zero"))
        approval.validate_actor = lambda: None
        monkeypatch.setattr(module.ProtectedInitialCaptureExclusion, "_bind_transition", fail)

        def create():
            return module.ProtectedInitialCaptureTransition.prepare(approval)

    parent = None
    try:
        create()
    except (module.InitialCaptureTransitionError, FixtureRecoveryError) as error:
        parent = error.retained
    assert parent is not None
    gc.collect()
    child = references[0]()
    assert child is not None
    assert (
        cast("Any", parent)._transition_exclusion if ordinary else cast("Any", parent)._exclusion
    ) is child
    assert local_qualification(child._descriptor).st_ino > 0
    assert contender(tmp_path / module.TRANSITION_LOCK_NAME) == 7
    cleanup_local(child)


def test_actual_fork_refuses_before_inherited_locked_mutex(tmp_path, local_qualification):
    recovery = local_recovery(tmp_path)
    owner = module.ProtectedInitialCaptureExclusion.acquire(recovery)
    owner._mutex.acquire()
    try:
        pid = os.fork()
        if pid == 0:
            try:
                owner.validate()
            except (module.InitialCaptureTransitionError, FixtureRecoveryError):
                os._exit(0)
            os._exit(4)
        assert os.waitpid(pid, 0)[1] == 0
    finally:
        owner._mutex.release()
        cleanup_local(owner)


def test_protected_approval_real_current_source_binding_all32_and_drift_is_sticky(
    tmp_path, local_qualification, monkeypatch
):
    recovery = local_recovery(tmp_path)
    previous_raw = b"unit-only-failed-source-metadata-substitute\n"
    recovery.body = b"unit-only-existing-recovery-approval-substitute\n"
    recovery.digest = hashlib.sha256(recovery.body).hexdigest()
    plan = json.loads(recovery.old_plan_path.read_bytes())
    plan["boot_id"] = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    recovery.old_plan_path.chmod(0o600)
    recovery.old_plan_path.write_bytes(module._canonical(plan))
    recovery.old_plan_path.chmod(0o400)
    recovery.old_plan_digest = hashlib.sha256(recovery.old_plan_path.read_bytes()).hexdigest()

    def put(path, body):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(body)
        path.chmod(0o400)

    put(recovery.directory / "capture-r3.json", previous_raw)

    # Explicit failed-actor source qualification substitute. The entire current
    # 32-body protected file/hash/canonical/ancestry proof below stays real.
    def failed_source(owner):
        file = owner._source_file(recovery.directory / "capture-r3.json", 65536)
        assert file.digest == owner.data.failed_capture_sha256
        return file, ()

    monkeypatch.setattr(
        module.ProtectedInitialCaptureTransitionApproval, "_failed_source", failed_source
    )
    sources = {}
    for name in module.TRANSITION_SOURCE_ORDER:
        body = (Path(module.__file__).parent / (name + ".py")).read_bytes()
        put(recovery.directory / "tcb-initial-transition" / (name + ".py"), body)
        sources[name] = {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    current_runner = b"# unit-only captured source; never executed\n"
    put(recovery.directory / "runner-initial-transition.py", current_runner)
    capture = {
        "schema_version": 1,
        "kind": "owned-native-initial-capture-transition-source",
        "plan_id": recovery.data.plan_id,
        "recovery_id": recovery.data.recovery_id,
        "base": str(recovery.directory),
        "unit": (
            f"hfcache-storage-initial-transition-test-{recovery.data.plan_id}-"
            f"{recovery.data.recovery_id}.service"
        ),
        "load_order": list(module.TRANSITION_SOURCE_ORDER),
        "sources": sources,
        "runner_sha256": hashlib.sha256(current_runner).hexdigest(),
        "recovery_approval_sha256": recovery.digest,
        "failed_capture_sha256": hashlib.sha256(previous_raw).hexdigest(),
        "old_broker_disposition": "restored-zero",
    }
    put(recovery.directory / "capture-initial-transition.json", module._canonical(capture))
    row = approval_data()
    row.update(
        recovery_approval_sha256=recovery.digest,
        failed_capture_sha256=capture["failed_capture_sha256"],
        transition_capture_sha256=hashlib.sha256(module._canonical(capture)).hexdigest(),
    )
    put(recovery.directory / "initial-capture-transition-approval.json", module._canonical(row))
    approval = module.ProtectedInitialCaptureTransitionApproval(recovery)
    assert len(approval._transition_files) == 33
    assert approval._failed_files == ()
    approval.validate()
    changed = (
        recovery.directory / "tcb-initial-transition/storage_provider_fixture_initial_transition.py"
    )
    changed.chmod(0o600)
    changed.write_bytes(changed.read_bytes() + b"\n")
    changed.chmod(0o400)
    with pytest.raises(module.InitialCaptureTransitionError):
        approval.validate()
    assert approval._failed
    approval._source_file = lambda *_args, **_kwargs: pytest.fail("fresh source after drift")
    with pytest.raises((module.InitialCaptureTransitionError, FixtureRecoveryError)):
        approval.validate()


def before_data():
    return json.loads(
        (_ROOT / "tests/fixtures/schemas/private/initial-capture-before.json").read_bytes()
    )


def test_before_golden_closed_domain_and_no_native_capability():
    raw = (_ROOT / "tests/fixtures/schemas/private/initial-capture-before.json").read_bytes()
    decoded = module.decode_initial_capture_before(raw)
    assert module.encode_initial_capture_before(before_data()) == raw
    assert (
        decoded.digest
        == hashlib.sha256(b"hfcache-fixture-initial-capture-before-v1\0" + raw).hexdigest()
    )
    assert decoded.digest != hashlib.sha256(raw).hexdigest()
    assert not hasattr(decoded, "validate")
    assert not hasattr(decoded, "commit_guard")
    assert not hasattr(decoded, "fence")


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema_version",), True),
        (("old_broker", "frozen"), True),
        (("failed_cgroup", "frozen"), False),
        (("partial_record", "sequence"), 2),
        (("counters", "recovery_helpers_used"), 1),
        (("source", "unit"), "foreign.service"),
        (("underlay", "flags"), os.O_RDONLY),
        (("inherited_recovery_pin", "creator_pid"), 1234),
        (("mount", "mount_point"), "/run/foreign"),
    ],
)
def test_before_refuses_coercion_wrong_scope_and_invented_native_facts(path, value):
    row = before_data()
    parent = row
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    with pytest.raises(module.InitialCaptureTransitionError):
        module.decode_initial_capture_before(module._canonical(row))


def fdinfo(flags, *, pos=0, mount=71, inode=123, extra=b""):
    return f"pos:\t{pos}\nflags:\t{flags:o}\nmnt_id:\t{mount}\nino:\t{inode}\n".encode() + extra


def test_fd_role_parser_handles_actual_hex_padding_and_opposite_freeze_roles():
    device = os.makedev(253, 0)
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    pin = module._ExpectedActorDescriptor(
        "original-pin", "/fixed/fixture.lock", 71, 123, flags, creator=307744, device=device
    )
    raw = fdinfo(
        flags | 0o100000, extra=b"lock:\t1: FLOCK  ADVISORY  WRITE 307744 fd:00:123 0 EOF\n"
    )
    assert module._classify_actor_descriptor(5, pin.target, raw, (pin,)).role == "original-pin"
    path = "/sys/fs/cgroup/system.slice/owned/broker/cgroup.freeze"
    rd = module._ExpectedActorDescriptor(
        "broker-freeze-read", path, 40, 456, os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    )
    wr = module._ExpectedActorDescriptor(
        "broker-freeze-write", path, 40, 456, rd.flags | os.O_WRONLY, position=1
    )
    assert (
        module._classify_actor_descriptor(
            28, path, fdinfo(wr.flags, pos=1, mount=40, inode=456), (rd, wr)
        ).role
        == wr.role
    )
    assert (
        module._classify_actor_descriptor(
            29, path, fdinfo(rd.flags, mount=40, inode=456), (rd, wr)
        ).role
        == rd.role
    )
    with pytest.raises(module.InitialCaptureTransitionError):
        module._classify_actor_descriptor(28, path, fdinfo(wr.flags, mount=40, inode=456), (rd, wr))


@pytest.mark.parametrize("change", ["mount", "creator", "extra", "flags", "alias"])
def test_fd_role_parser_refuses_remote_reference_unknown_control_or_creator(change):
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    expected = module._ExpectedActorDescriptor(
        "original-pin",
        "/fixed/fixture.lock",
        71,
        123,
        flags,
        creator=307744,
        device=os.makedev(253, 0),
    )
    lock = b"lock:\t1: FLOCK  ADVISORY  WRITE 307744 fd:00:123 0 EOF\n"
    raw = fdinfo(flags, extra=lock)
    path = expected.target
    if change == "mount":
        raw = fdinfo(flags, mount=850, extra=lock)
    elif change == "creator":
        raw = raw.replace(b"307744", b"376403")
    elif change == "extra":
        raw += b"Pid:\t307744\n"
    elif change == "flags":
        raw = fdinfo(flags | os.O_APPEND, extra=lock)
    else:
        path = "/fixed/fixture.lock (deleted)"
    with pytest.raises((module.InitialCaptureTransitionError, FixtureRecoveryError)):
        module._classify_actor_descriptor(5, path, raw, (expected,))


def test_actual_inherited_flock_keeps_creator_after_child_exit(tmp_path):
    # Actual local OFD/child death only; this is no Root/R3/cgroup fence claim.
    descriptor = os.open(tmp_path / "pin", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    reader, writer = os.pipe()
    child = os.fork()
    if child == 0:
        os.close(reader)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        os.write(writer, b"L")
        os._exit(0)
    os.close(writer)
    try:
        assert os.read(reader, 1) == b"L"
        assert os.waitpid(child, 0)[1] == 0
        raw = Path(f"/proc/self/fdinfo/{descriptor}").read_bytes()
        assert f"WRITE {child} ".encode() in raw
    finally:
        os.close(reader)
        os.close(descriptor)


def local_publication_kernel(tmp_path, raw):
    # Exact concrete publisher plus real owned FS; Root/source/cgroup intake
    # is explicitly substituted, never a native fence or effect grant.
    recovery = object.__new__(ProtectedFixtureRecoveryApproval)
    _Descriptors.__init__(recovery)
    approval = object.__new__(module.ProtectedInitialCaptureTransitionApproval)
    _Descriptors.__init__(approval)
    approval.recovery = recovery
    transition = module.ProtectedInitialCaptureTransition(approval)
    kernel = module._InitialTransitionKernel(transition)
    transition._kernel = kernel
    directory = tmp_path / "publication"
    directory.mkdir(mode=0o700)
    kernel._publication_directory, _ = kernel._open_io_directory(directory)
    kernel._before_record = None
    kernel._before_file = -1
    kernel._before_body = lambda: raw
    return kernel, directory


def test_real_before_publication_is_immutable_file_and_directory_synced(
    tmp_path, local_qualification, monkeypatch
):
    raw = module.encode_initial_capture_before(before_data())
    kernel, directory = local_publication_kernel(tmp_path, raw)
    native_fsync = os.fsync
    synced = []

    def sync(descriptor):
        synced.append(descriptor)
        native_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", sync)
    try:
        kernel._publish_before_stop()
        assert kernel._before_record is not None
        assert (directory / module.PRE_STOP_NAME).read_bytes() == raw
        assert stat.S_IMODE((directory / module.PRE_STOP_NAME).stat().st_mode) == 0o400
        assert kernel._publication_directory in synced
        assert len(synced) == 2
        with pytest.raises(module.InitialCaptureTransitionError):
            kernel._publish_before_stop()
        assert (directory / module.PRE_STOP_NAME).read_bytes() == raw
    finally:
        cleanup_local(kernel)


@pytest.mark.parametrize("sync_number", [1, 2])
def test_real_before_sync_failure_keeps_pin_and_never_submits_kill(
    tmp_path, local_qualification, monkeypatch, sync_number
):
    raw = module.encode_initial_capture_before(before_data())
    kernel, directory = local_publication_kernel(tmp_path, raw)
    pin = kernel._allocate(os.open, tmp_path / "pin", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    kernel._known(pin)
    fcntl.flock(pin, fcntl.LOCK_EX)
    kernel._original_pin = pin
    kernel._failed_fence = None
    kernel._failed_stopping = False
    kernel._validate_native = lambda: None
    kill_reader, kill_writer = os.pipe()
    kernel._failed_kill = kill_writer
    native_fsync = os.fsync
    called = 0

    def sync(descriptor):
        nonlocal called
        called += 1
        if called == sync_number:
            raise OSError
        native_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", sync)
    os.set_blocking(kill_reader, False)
    try:
        with pytest.raises(module.InitialCaptureTransitionError):
            kernel.fence_failed_actor()
        assert not kernel._failed_stopping
        assert kernel._before_record is None
        assert kernel._before_file in kernel._uncertain
        assert kernel._failed
        assert pin in kernel._owned
        assert (directory / module.PRE_STOP_NAME).read_bytes() == raw
        with pytest.raises(BlockingIOError):
            os.read(kill_reader, 1)
        assert contender(tmp_path / "pin") == 7
    finally:
        # Fault slot is explicitly retained, not repaired by production. Test
        # owns it and closes it only while tearing down this synthetic scope.
        for fd in kernel._uncertain:
            os.close(fd)
        cleanup_local(kernel)
        os.close(kill_reader)
        os.close(kill_writer)


def test_native_child_registered_before_failure_and_only_outer_retained_is_needed(
    tmp_path, local_qualification, monkeypatch
):
    recovery = local_recovery(tmp_path)
    approval = object.__new__(module.ProtectedInitialCaptureTransitionApproval)
    _Descriptors.__init__(approval)
    approval.recovery = recovery
    parent = module.ProtectedInitialCaptureTransition(approval)
    parent.validate_prepared = lambda: None
    references = []

    def fail(kernel):
        references.append(weakref.ref(kernel))
        descriptor = kernel._allocate(
            os.open, tmp_path / "native-owned", os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600
        )
        kernel._known(descriptor)
        raise OSError

    monkeypatch.setattr(module._InitialTransitionKernel, "capture_failed_actor", fail)
    with pytest.raises(module.InitialCaptureTransitionError) as error:
        parent.capture_failed_actor()
    retained = error.value.retained
    gc.collect()
    assert retained is parent
    assert references[0]() is parent._kernel
    assert parent._kernel is not None
    assert parent._failed
    assert parent._kernel._failed
    assert len(parent._kernel._owned) == 1
    cleanup_local(parent._kernel)


def test_freezer_waits_for_actual_completion_and_never_thaws_on_deadline(
    tmp_path, local_qualification, monkeypatch
):
    raw = module.encode_initial_capture_before(before_data())
    kernel, _ = local_publication_kernel(tmp_path, raw)
    kernel._current = kernel._failed_process = lambda: None
    kernel._failed_frozen_requested = False
    kernel._failed_freeze_state, kernel._failed_events, kernel._failed_freeze = 1001, 1002, 1003
    requested = []
    completed = []
    kernel._write_native_control = lambda descriptor, value: requested.append((descriptor, value))
    kernel._failed_frozen = lambda: completed.append(True)
    events = iter(
        [b"populated 1\nfrozen 0\n", b"populated 1\nfrozen 0\n", b"populated 1\nfrozen 1\n"]
    )
    kernel._read_control = lambda descriptor: b"0\n" if descriptor == 1001 else next(events)
    monkeypatch.setattr(module.time, "sleep", lambda _delay: None)
    try:
        kernel._freeze_failed()
        assert requested == [(1003, b"1")]
        assert completed == [True]
        assert kernel._failed_frozen_requested
        kernel._failed_frozen_requested = False
        completed.clear()
        requested.clear()
        kernel._read_control = lambda descriptor: (
            b"0\n" if descriptor == 1001 else b"populated 1\nfrozen 0\n"
        )
        ticks = iter([0, 10])
        monkeypatch.setattr(module.time, "monotonic", lambda: next(ticks))
        with pytest.raises(module.InitialCaptureTransitionError):
            kernel._freeze_failed()
        assert requested == [(1003, b"1")]
        assert completed == []
        assert kernel._failed_frozen_requested
    finally:
        cleanup_local(kernel)


def test_empty_failed_generation_does_not_mint_fence_or_replay_stop(
    tmp_path, local_qualification, monkeypatch
):
    # Typed native method sequencing only. The real pidfd below observes an
    # owned child; control-generation substitution is explicitly not kernfs.
    raw = module.encode_initial_capture_before(before_data())
    kernel, _ = local_publication_kernel(tmp_path, raw)
    process = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", "pass"])
    descriptor = kernel._allocate(os.pidfd_open, process.pid, 0)
    kernel._known(descriptor)
    process.wait()
    kernel._failed_actor_pidfd = descriptor
    kernel._failed_stopping = True
    kernel._failed_fence = None
    kernel._failed_terminal = lambda: None
    monkeypatch.setattr(os, "write", lambda *_args: pytest.fail("stop replay"))
    try:
        assert kernel.fence_failed_actor() is None
        assert kernel._failed_fence is None
        assert descriptor in kernel._owned
    finally:
        cleanup_local(kernel)


def test_unknown_kernel_descriptor_health_refuses_before_source_or_proc(
    tmp_path, local_qualification, monkeypatch
):
    raw = module.encode_initial_capture_before(before_data())
    kernel, _ = local_publication_kernel(tmp_path, raw)
    parent = kernel.transition
    parent._source_and_exclusion_prepared = True
    exclusion = module.ProtectedInitialCaptureExclusion(kernel.approval)
    parent._exclusion = exclusion
    exclusion._holder = parent
    kernel._uncertain = (9999,)
    parent.approval.validate_actor = lambda: pytest.fail("fresh source under unknown custody")
    monkeypatch.setattr(
        os, "open", lambda *_a, **_kw: pytest.fail("fresh open under unknown custody")
    )
    try:
        with pytest.raises(FixtureRecoveryError):
            parent.validate_prepared()
    finally:
        cleanup_local(kernel)


def test_actual_partial_pair_is_preserved_with_readable_ledger_and_inputs(
    tmp_path, local_qualification
):
    raw = module.encode_initial_capture_before(before_data())
    kernel, _ = local_publication_kernel(tmp_path, raw)
    directory = tmp_path / "old-recovery"
    directory.mkdir(mode=0o700)
    ledger = directory / "ledger"
    ledger.mkdir(mode=0o700)
    (directory / "inputs").mkdir(mode=0o700)
    kernel.approval.directory = directory
    kernel.approval.digest = "b" * 64
    kernel.approval.data = cast("Any", SimpleNamespace(recovery_id="a" * 32))
    scope = before_data()["old_scope"]
    kernel.scope = module.RecoveryScope(FixtureOutcomeScope(**scope), "a" * 32)
    event = module._canonical(
        {
            "schema_version": 1,
            "kind": "operator-fixture-recovery-event",
            "recovery_id": "a" * 32,
            "approval_sha256": "b" * 64,
            "old_scope": scope,
            "sequence": 1,
            "previous_sha256": "0" * 64,
            "phase": "captured",
            "facts": {"inventory_sha256": "c" * 64},
        }
    )
    pending = ledger / "00000001.json.pending"
    pending.write_bytes(event)
    pending.chmod(0o400)
    os.link(pending, ledger / "00000001.json")
    try:
        kernel._prepare_partial_pair()
        assert kernel._partial_body == event
        assert kernel._partial_record.sequence == 1
        assert fcntl.fcntl(kernel._ledger, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY
        assert not fcntl.fcntl(kernel._ledger, fcntl.F_GETFL) & os.O_PATH
        assert not fcntl.fcntl(kernel._inputs, fcntl.F_GETFL) & os.O_PATH
        kernel._validate_partial_pair()
        assert pending.stat().st_nlink == 2
        assert pending.read_bytes() == (ledger / "00000001.json").read_bytes() == event
    finally:
        cleanup_local(kernel)


@pytest.mark.parametrize("invalid", [None, "phase", "result-null", "qualification-pid"])
def test_failed_outputs_are_actual_frozen_files_not_fd_names_alone(
    tmp_path, local_qualification, invalid
):
    raw = module.encode_initial_capture_before(before_data())
    kernel, directory = local_publication_kernel(tmp_path, raw)
    kernel._failed_pid, kernel._failed_birth = 2345, 6789
    kernel.approval.data = cast("Any", SimpleNamespace(old_pid=1234, old_start_ticks=5678))
    kernel._unit_path = Path("/sys/fs/cgroup/system.slice/owned-original.service")
    kernel._failed_unit_path = Path("/sys/fs/cgroup/system.slice/owned-r3.service")
    status = {
        "state": "held",
        "phase": "actual-native-old-owner-capture",
        "sequence": 4,
        "supervisor_pid": 2345,
        "stop_requested": False,
        "failure": "FixtureRecoveryError",
        "scope": "one failed first-share native recovery only; no new plan/SQL/Ready",
    }
    qualified = {}
    for role, pid, birth, unit in (
        ("old", 1234, 5678, kernel._unit_path.name),
        ("supervisor", 2345, 6789, kernel._failed_unit_path.name),
    ):
        properties = {
            "MainPID": str(pid),
            "ControlGroup": "/system.slice/" + unit,
            "Type": "exec",
            "Restart": "no",
            "RuntimeMaxUSec": "infinity",
            "TimeoutStopUSec": "infinity",
            "WatchdogUSec": "0",
            "SendSIGKILL": "no",
            "ActiveState": "active",
            "SubState": "running",
        }
        qualified[role] = {
            "argv": [
                "/usr/bin/systemctl",
                "show",
                unit,
                "--no-pager",
                "--property=" + ",".join(properties),
            ],
            "properties": properties,
            "pid_birth": birth,
            "raw_stdout": "".join(key + "=" + value + "\n" for key, value in properties.items()),
        }
    if invalid == "phase":
        status["phase"] = "prepare-helper-two-no-H"
    if invalid == "qualification-pid":
        qualified["supervisor"]["pid_birth"] = 6790
    bodies = {
        "observation": module._canonical(status),
        "result": b"null" if invalid == "result-null" else b"",
        "qualification": module._canonical(qualified),
    }
    kernel._diagnostic_descriptors = {}
    for role, size in (("observation", 16384), ("result", 131072), ("qualification", 32768)):
        path = directory / role
        path.write_bytes(bodies[role].ljust(size, b" "))
        path.chmod(0o600)
        descriptor, _ = kernel._open_path(path)
        kernel._diagnostic_descriptors[role] = descriptor
    try:
        if invalid is None:
            kernel._qualify_failed_outputs()
            assert len(kernel._failed_status_hashes) == 3
        else:
            with pytest.raises(module.InitialCaptureTransitionError):
                kernel._qualify_failed_outputs()
    finally:
        cleanup_local(kernel)


def old_hold_status(*, sequence=10):
    return {
        "status": "held",
        "phase": "held:prepare-cleanup-observe",
        "sequence": sequence,
        "binding_index": 0,
        "controller_pid": 1234,
        "monotonic": float(sequence),
        "failure": "controller-prerequisite-or-custody-held",
        "stop_requested": False,
        "attempts_completed": 0,
        "scope": "control NFS component only; no payload writes/SQL/full Stage3 acceptance",
    }


def test_mutable_hold_status_updates_do_not_turn_mtime_into_lost_fd(
    tmp_path, local_qualification, monkeypatch
):
    kernel, _ = local_publication_kernel(
        tmp_path, module.encode_initial_capture_before(before_data())
    )
    kernel.approval.base = tmp_path
    kernel.approval.data = cast("Any", SimpleNamespace(old_pid=1234))
    path = tmp_path / "observation.json"
    path.write_bytes(module._canonical(old_hold_status()).ljust(16384, b" "))
    path.chmod(0o600)
    writer = os.open(path, os.O_RDWR | os.O_CLOEXEC)
    native_pread = os.pread
    changed = False

    def pread(descriptor, size, offset):
        nonlocal changed
        value = native_pread(descriptor, size, offset)
        if descriptor == kernel._old_status and offset == 0 and not changed:
            changed = True
            os.pwrite(writer, module._canonical(old_hold_status(sequence=11)).ljust(16384, b" "), 0)
            os.fdatasync(writer)
        return value

    monkeypatch.setattr(os, "pread", pread)
    try:
        raw = kernel._read_old_hold_snapshot()
        assert json.loads(raw)["sequence"] == 11
        assert changed
        assert not kernel._failed
        assert not kernel._uncertain
        identity = kernel._owned[kernel._old_status]
        assert identity is not None
        assert len(identity) == 5
        kernel._validate_old_hold_snapshot(raw)
    finally:
        os.close(writer)
        cleanup_local(kernel)


def test_mutable_role_still_quarantines_observed_same_inode_descriptor_loss(
    tmp_path, local_qualification, monkeypatch
):
    kernel, _ = local_publication_kernel(
        tmp_path, module.encode_initial_capture_before(before_data())
    )
    kernel.approval.base = tmp_path
    kernel.approval.data = cast("Any", SimpleNamespace(old_pid=1234))
    path = tmp_path / "observation.json"
    path.write_bytes(module._canonical(old_hold_status()).ljust(16384, b" "))
    path.chmod(0o600)
    kernel._read_old_hold_snapshot()
    slot = kernel._old_status
    native_fstat, native_open = os.fstat, os.open
    replaced = False

    def fstat(descriptor):
        nonlocal replaced
        if descriptor == slot and not replaced:
            replaced = True
            os.close(slot)
            replacement = native_open(path, os.O_RDONLY | os.O_CLOEXEC)
            assert replacement == slot
            raise OSError
        return native_fstat(descriptor)

    monkeypatch.setattr(os, "fstat", fstat)
    try:
        with pytest.raises(module.InitialCaptureTransitionError):
            kernel._read_old_hold_snapshot()
        assert slot in kernel._uncertain
        assert native_fstat(slot).st_ino == path.stat().st_ino
        monkeypatch.setattr(
            os, "open", lambda *_a, **_k: pytest.fail("fresh open after ownership loss")
        )
        with pytest.raises(FixtureRecoveryError):
            kernel._read_old_hold_snapshot()
        assert native_fstat(slot).st_ino == path.stat().st_ino
    finally:
        os.close(slot)  # Explicit test-owned replacement, never a production retry.
        cleanup_local(kernel)


def local_oneuse_scope(tmp_path):
    # Actual objects, registry and owned exclusion. Old native actor/end/NFS
    # qualification is explicitly substituted: this is never a Root proof.
    recovery = local_recovery(tmp_path)
    approval = object.__new__(module.ProtectedInitialCaptureTransitionApproval)
    _Descriptors.__init__(approval)
    approval.recovery = recovery
    approval.data = cast("Any", SimpleNamespace(old_broker_disposition="restored-zero"))
    approval.validate_actor = lambda: None
    top = module.ProtectedInitialCaptureTransition.prepare(approval)
    top._kernel = module._InitialTransitionKernel(top)
    top._kernel._continuation_ready = lambda: None
    continuation = module.InitialCaptureContinuation(top, _key=top._continuation_key)
    top._continuation = continuation
    return top, continuation


def test_oneuse_registers_exact_new_owner_before_first_allocation_and_retains_failure(
    tmp_path, local_qualification, monkeypatch
):
    top, continuation = local_oneuse_scope(tmp_path)
    observed = []
    exclusion = top._exclusion
    assert exclusion is not None

    def capture(owner):
        assert continuation._owner is owner
        assert continuation._consumed
        assert exclusion._holder is owner
        assert not owner._owned
        descriptor = owner._allocate(
            os.open, tmp_path / "new-native-input", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600
        )
        owner._known(descriptor)
        observed.append(weakref.ref(owner))
        raise OSError

    monkeypatch.setattr(ProtectedFixtureRecoveryOwner, "_capture", capture)
    try:
        with pytest.raises(FixtureRecoveryError) as error:
            ProtectedFixtureRecoveryOwner.capture_after_initial_transition(continuation)
        retained = error.value.retained
        gc.collect()
        assert type(retained) is ProtectedFixtureRecoveryOwner
        assert observed[0]() is retained
        assert continuation._owner is retained
        assert retained._initial_continuation is continuation
        assert retained._failed
        assert top._failed
        assert len(retained._owned) == 1
        assert contender(tmp_path / module.TRANSITION_LOCK_NAME) == 7
        cleanup_local(retained)
    finally:
        cleanup_local(top._kernel)
        cleanup_local(top._exclusion)


def test_oneuse_replay_never_allocates_or_retargets_first_owner(
    tmp_path, local_qualification, monkeypatch
):
    top, continuation = local_oneuse_scope(tmp_path)
    calls = []
    exclusion = top._exclusion
    assert exclusion is not None

    def capture(owner):
        calls.append(owner)

    monkeypatch.setattr(ProtectedFixtureRecoveryOwner, "_capture", capture)
    # Physical capture completion substituted for registry-only test scope.
    monkeypatch.setattr(module.InitialCaptureContinuation, "_finish_capture", lambda *_a: None)
    try:
        first = ProtectedFixtureRecoveryOwner.capture_after_initial_transition(continuation)
        with pytest.raises(FixtureRecoveryError) as error:
            ProtectedFixtureRecoveryOwner.capture_after_initial_transition(continuation)
        assert calls == [first]
        assert continuation._owner is first
        assert exclusion._holder is first
        assert not first._failed
        assert not top._failed
        refused = error.value.retained
        assert type(refused) is ProtectedFixtureRecoveryOwner
        assert not refused._owned
        assert contender(tmp_path / module.TRANSITION_LOCK_NAME) == 7
    finally:
        cleanup_local(top._kernel)
        cleanup_local(top._exclusion)


def test_data_records_cannot_enter_oneuse_factory_before_open(monkeypatch):
    raw = module.encode_initial_capture_before(before_data())
    monkeypatch.setattr(os, "open", lambda *_a, **_k: pytest.fail("data caused allocation"))
    for value in (before_data(), raw, module.decode_initial_capture_before(raw), True, None):
        with pytest.raises(FixtureRecoveryError):
            ProtectedFixtureRecoveryOwner.capture_after_initial_transition(cast("Any", value))


def test_final_exclusion_close_exception_reports_actual_owner_held_once(
    tmp_path, local_qualification, monkeypatch
):
    # Kernel end/absence and durable journal qualification are explicit local
    # substitutes; real final metadata/lock close and slot uncertainty execute.
    recovery = local_recovery(tmp_path)
    owner = ProtectedFixtureRecoveryOwner(recovery)
    exclusion = module.ProtectedInitialCaptureExclusion.acquire(recovery)
    owner._transition_exclusion = exclusion
    exclusion._bind_recovery_owner(owner)
    for name in ("original", "recovery"):
        fd = owner._allocate(
            os.open, tmp_path / ("pin-" + name), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600
        )
        owner._known(fd)
        setattr(owner, "_" + name + "_pin", fd)
    absence = object.__new__(RecoveryAbsence)
    absence._owner = owner
    absence._raw = b"unit-only-qualified-native-absence"
    absence._execution = cast(
        "Any", SimpleNamespace(_executor=SimpleNamespace(_mutex=threading.RLock()))
    )
    fence = object.__new__(RecoveryControllerFence)
    fence._owner = owner
    fence._raw = b"unit-only-qualified-native-controller-end"
    fence.validate = lambda: None
    owner._old_fence, owner._absence = fence, absence
    monkeypatch.setattr(owner, "_absence_owned", lambda _absence: None)
    owner._old_terminal = lambda: ("removed", "removed")

    def append(_phase, _facts):
        owner._last_event_raw = b"unit-only-qualified-release-record"

    monkeypatch.setattr(owner, "_append", append)
    slot = exclusion._descriptor
    native_close = os.close
    called = []

    def close(fd):
        if fd == slot:
            called.append(fd)
            native_close(fd)
            raise RuntimeError
        native_close(fd)

    monkeypatch.setattr(os, "close", close)
    try:
        with pytest.raises(FixtureRecoveryError) as error:
            owner.close_after_recovery(absence, fence)
        assert error.value.retained is owner
        assert owner._failed
        assert exclusion._failed
        assert slot in exclusion._uncertain
        assert called == [slot]
        with pytest.raises(FixtureRecoveryError):
            owner.close_after_recovery(absence, fence)
        assert called == [slot]
    finally:
        monkeypatch.setattr(os, "close", native_close)
        cleanup_local(owner)
        cleanup_local(exclusion)


def test_native_producer_partial_head_is_seeded_once_and_real_recapture_is_durable(  # noqa: PLR0915 - ordered native/IO regression
    tmp_path, local_qualification, monkeypatch
):
    # Real native ledger producer, same-plan exclusion, actual pin OFDs and
    # file/link/fsync/publication. Host/cgroup/NFS/source qualification methods
    # alone are explicit local substitutes; this grants no Root qualification.
    top, continuation = local_oneuse_scope(tmp_path)
    kernel = top._kernel
    assert kernel is not None
    recovery = top.approval.recovery
    recovery.digest, recovery.program_digest = "b" * 64, "4" * 64
    recovery.data = cast(
        "Any", SimpleNamespace(plan_id="012345abcdef", recovery_id="a" * 32, old_pid=os.getpid())
    )
    directory = recovery.directory
    (directory / "ledger").mkdir(mode=0o700)
    (directory / "inputs").mkdir(mode=0o700)
    scope = module.RecoveryScope(FixtureOutcomeScope(**before_data()["old_scope"]), "a" * 32)
    predecessor = ProtectedFixtureRecoveryOwner(recovery)
    predecessor.scope = scope
    predecessor._ledger, _ = predecessor._open_path(directory / "ledger", directory=True)
    with pytest.raises(FixtureRecoveryError) as failed:
        predecessor._append("captured", {"inventory_sha256": "c" * 64})
    original_error = failed.value.__context__
    assert isinstance(original_error, OSError)
    assert original_error.errno == 9
    first_raw = (directory / "ledger/00000001.json").read_bytes()
    assert (directory / "ledger/00000001.json.pending").read_bytes() == first_raw
    cleanup_local(predecessor)
    kernel.scope = scope
    kernel._prepare_partial_pair()
    assert kernel._partial_record.digest != hashlib.sha256(first_raw).hexdigest()
    original = kernel._allocate(
        os.open, tmp_path / "original-pin", os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600
    )
    kernel._known(original)
    fcntl.flock(original, fcntl.LOCK_EX)
    kernel._original_pin = original
    kernel._original_identity = module._stamp(kernel._inspect(original))[:6]
    lock = tmp_path / "recovery.lock"
    lock.write_bytes(b"")
    lock.chmod(0o600)
    info = lock.stat()
    kernel._recovery_identity = module._stamp(info)[:6]
    mount = module._history._mount(before_data()["mount"])
    kernel._original = cast("Any", SimpleNamespace(scope=scope.old_scope, mount=mount))
    kernel._parent_identity = (1, 10, stat.S_IFDIR | 0o700, 0, 0)
    record = json.loads(
        (_ROOT / "tests/fixtures/schemas/private/initial-capture-transition.json").read_bytes()
    )
    record["partial_record"].update(
        ledger_sha256=kernel._partial_record.digest,
        body_sha256=hashlib.sha256(first_raw).hexdigest(),
        identity=list(kernel._partial_identity[:6]),
        size=len(first_raw),
    )
    transition_raw = module._history.encode_fixture_initial_capture_transition(record)
    kernel._transition_record = module._history.decode_fixture_initial_capture_transition(
        transition_raw
    )
    kernel._publish_sidecar(module.TRANSITION_SIDECARS[0], transition_raw)
    capture = {
        "unit": "hfcache-storage-initial-transition-test-012345abcdef-" + "a" * 32 + ".service",
        "runner_sha256": "2" * 64,
        "sources": {
            "storage_provider_fixture_recovery": {"sha256": "3" * 64},
            "storage_provider_fixture_initial_transition_native": {"sha256": "5" * 64},
        },
    }
    cast("Any", top.approval)._transition_capture = SimpleNamespace(
        body=module._canonical(capture), digest="1" * 64
    )
    owner = ProtectedFixtureRecoveryOwner(recovery)
    owner._initial_continuation = continuation
    try:
        continuation._begin_capture(owner)
        owner.scope, owner._original = scope, kernel._original
        owner._parent_identity = kernel._parent_identity
        owner._original_identity = kernel._original_identity
        owner._original_pin = owner._allocate(os.dup, original)
        owner._known(owner._original_pin)
        owner._acquire_recovery_lock()
        owner._underlay, _ = owner._open_path(tmp_path, directory=True)
        owner._ledger, _ = owner._open_io_directory(directory / "ledger")
        owner._old_inventory_digest = "d" * 64
        owner._start = owner._birth(os.getpid())
        monkeypatch.setattr(owner, "_check_frozen", lambda: None)
        table = kernel._tables()[0]
        monkeypatch.setattr(owner, "_binding", lambda: table)
        monkeypatch.setattr(owner, "_validate_captured", lambda: None)
        with pytest.raises(module.InitialCaptureTransitionError):
            continuation._accepted_owner(owner)
        continuation._seed_existing_head(owner)
        assert owner._events == 1
        assert owner._previous == kernel._partial_record.digest
        owner._append("captured", {"inventory_sha256": owner._old_inventory_digest})
        continuation._finish_capture(owner)
        continuation._accepted_owner(owner)
        second = module.decode_recovery_event((directory / "ledger/00000002.json").read_bytes())
        assert (
            json.loads(second.canonical_bytes)["previous_sha256"] == kernel._partial_record.digest
        )
        assert continuation._captured
        recap = module._history.decode_fixture_initial_capture_recaptured(
            (directory / module.TRANSITION_SIDECARS[1]).read_bytes()
        )
        assert recap.old_head.ledger_sha256 == kernel._partial_record.digest
        assert recap.new_head.ledger_sha256 == second.digest
        assert recap.new_head.body_sha256 == hashlib.sha256(second.canonical_bytes).hexdigest()
        assert recap.new_head.inventory_sha256 == "d" * 64
        assert (directory / "ledger/00000001.json").read_bytes() == first_raw
        assert (directory / "ledger/00000001.json.pending").read_bytes() == first_raw
        assert (directory / "ledger/00000001.json").stat().st_nlink == 2
        assert sorted(path.name for path in (directory / "ledger").iterdir()) == [
            "00000001.json",
            "00000001.json.pending",
            "00000002.json",
        ]
        with pytest.raises(module.InitialCaptureTransitionError):
            continuation._seed_existing_head(owner)
        assert owner._events == 2
    finally:
        cleanup_local(owner)
        cleanup_local(kernel)
        cleanup_local(top._exclusion)


def test_transition_projection_is_strict_json_and_closes_only_inherited_test_pin(
    tmp_path, local_qualification, monkeypatch
):
    # Real fixed-role publication/OFD closure; old actor/fence/NFS/HOLD proof
    # methods are explicitly substituted and supply no Root acceptance.
    data = before_data()
    kernel, directory = local_publication_kernel(
        tmp_path, module.encode_initial_capture_before(data)
    )
    kernel.approval.digest = "b" * 64
    kernel.scope = module.RecoveryScope(
        FixtureOutcomeScope(**data["old_scope"]), data["recovery_id"]
    )
    kernel._before_record = module.decode_initial_capture_before(module._canonical(data))
    kernel._original = cast("Any", SimpleNamespace(scope=kernel.scope.old_scope))
    kernel._failed_identity = tuple(data["failed_cgroup"]["identity"])
    kernel._system_slice_identity = tuple(data["failed_cgroup"]["parent_identity"])
    kernel._parent_identity = tuple(data["physical_parent_identity"])
    kernel._broker_identity = tuple(data["old_broker"]["identity"])
    kernel._failed_inventory_sha256 = "e" * 64
    kernel._old_restored = False
    kernel._freeze_state = 1001
    kernel._freeze_events = 1002
    for role in ("original", "recovery"):
        descriptor = kernel._allocate(
            os.open, tmp_path / ("pin-" + role), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600
        )
        kernel._known(descriptor)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        setattr(kernel, "_" + role + "_pin", descriptor)
    original, recovery = kernel._original_pin, kernel._recovery_pin
    fence = object.__new__(module.FailedCaptureActorFence)
    fence._digest = "a" * 64
    fence.validate = lambda: None

    def restore(_fence):
        kernel._old_restored = True

    monkeypatch.setattr(kernel, "_restore_old_hold", restore)
    monkeypatch.setattr(kernel, "_sync_preserved_pair", lambda: None)
    monkeypatch.setattr(kernel, "_old_hold", lambda: ())
    monkeypatch.setattr(kernel, "_bound_with_inherited_pin", lambda: b"unit-mount-tables")
    monkeypatch.setattr(
        kernel, "_read_control", lambda fd: b"0\n" if fd == 1001 else b"populated 1\nfrozen 0\n"
    )
    try:
        kernel._complete_transition(fence)
        record = module._history.decode_fixture_initial_capture_transition(
            (directory / module.TRANSITION_SIDECARS[0]).read_bytes()
        )
        assert record.old_broker.disposition == "restored-zero"
        assert record.old_broker.after_frozen == 0
        assert record.failed_cgroup.state == "removed"
        assert record.failed_cgroup.fence_evidence_sha256 == fence.digest
        assert kernel._recovery_pin == -1
        assert recovery not in kernel._owned
        assert original in kernel._owned
        assert contender(tmp_path / "pin-original") == 7
        assert contender(tmp_path / "pin-recovery") == 0
    finally:
        cleanup_local(kernel)
