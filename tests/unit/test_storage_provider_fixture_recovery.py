"""Owned local FD/ledger vectors, never Root/freezer/NFS recovery qualification."""

# Exact private runtime types are imported by the tests that exercise receivers.
# ruff: noqa: PLC0415

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_recovery as module
from hfcache.storage_provider_fixture_outcome import FixtureOutcomeScope
from hfcache.storage_provider_fixture_recovery import (
    FixtureRecoveryError,
    ProtectedFixtureRecoveryApproval,
    ProtectedFixtureRecoveryOwner,
    RecoveryScope,
    _Descriptors,
    decode_recovery_approval,
)


def approval_value() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "kind": "operator-fixture-recovery-approval",
        "plan_id": "012345abcdef",
        "recovery_id": "a" * 32,
        "plan_sha256": "1" * 64,
        "capture_sha256": "2" * 64,
        "attempt_id": "b" * 32,
        "admission_sha256": "3" * 64,
        "old_pid": 1234,
        "old_start_ticks": 5678,
        "program_sha256": "4" * 64,
        "libc_sha256": "5" * 64,
    }


def test_closed_approval_is_only_data_and_rids_do_not_select_lock_identity():
    first = decode_recovery_approval(module._canonical(approval_value()))
    second = replace(first, recovery_id="c" * 32)
    assert first.plan_id == second.plan_id
    assert first.recovery_id != second.recovery_id
    assert not hasattr(first, "validate")
    assert not hasattr(first, "commit_guard")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", True),
        ("schema_version", 2),
        ("kind", "ordinary-provider"),
        ("plan_id", "x" * 12),
        ("recovery_id", "a" * 31),
        ("attempt_id", 1),
        ("old_pid", True),
        ("old_pid", 1),
        ("old_start_ticks", 1.0),
        ("program_sha256", "A" * 64),
        ("libc_sha256", "x"),
        ("fd", 4),
        ("target", "/anything"),
        ("allow_recovery", True),
    ],
)
def test_approval_cannot_supply_selectors_flags_or_coercion(field, value):
    body = approval_value()
    body[field] = value
    with pytest.raises(FixtureRecoveryError):
        decode_recovery_approval(module._canonical(body))


def test_approval_canonical_duplicate_and_bound_refusal():
    raw = module._canonical(approval_value())
    for changed in (
        raw + b" ",
        raw.replace(b'"schema_version":1', b'"schema_version":1,"schema_version":1'),
        json.dumps(approval_value(), indent=2).encode(),
        b"x" * (module.MAX_RECOVERY_APPROVAL_BYTES + 1),
    ):
        with pytest.raises(FixtureRecoveryError):
            decode_recovery_approval(changed)


def test_native_root_entry_refuses_login_before_any_open(monkeypatch):
    assert os.geteuid() != 0
    monkeypatch.setattr(os, "open", lambda *_a, **_kw: pytest.fail("open before Root refusal"))
    with pytest.raises(FixtureRecoveryError) as failure:
        ProtectedFixtureRecoveryApproval(Path("/var/tmp/irrelevant"))
    assert type(failure.value.retained) is ProtectedFixtureRecoveryApproval
    approval = object.__new__(ProtectedFixtureRecoveryApproval)
    with pytest.raises(FixtureRecoveryError) as failure:
        ProtectedFixtureRecoveryOwner.capture(approval)
    assert type(failure.value.retained) is ProtectedFixtureRecoveryOwner
    assert not failure.value.retained._owned


@pytest.fixture
def local_approval(tmp_path, monkeypatch):
    """Explicit Root/local-path qualification substitute; actual FD capture only."""
    bodies = approval_value()
    old, program = b"old protected plan data", b"new protected program data"
    bodies["plan_sha256"] = hashlib.sha256(old).hexdigest()
    bodies["program_sha256"] = hashlib.sha256(program).hexdigest()
    files = {}
    base = Path("/var/tmp/hfcache-stage3-fixture-012345abcdef")
    for rid in ("a" * 32, "c" * 32):
        value = dict(bodies, recovery_id=rid)
        for logical, raw in (
            (base / "recovery" / rid / "approval.json", module._canonical(value)),
            (base / "recovery" / rid / "program.json", program),
            (base / "plan.json", old),
        ):
            actual = tmp_path / (hashlib.sha256(str(logical).encode()).hexdigest() + ".json")
            if not actual.exists():
                actual.write_bytes(raw)
                actual.chmod(0o400)
            else:
                assert actual.read_bytes() == raw
            files[logical] = actual
    monkeypatch.setattr(module, "_root", lambda: None)

    def qualified_open(owner, path, **_kwargs):
        assert path in files
        fd = owner._allocate(os.open, files[path], os.O_RDONLY | os.O_CLOEXEC)
        owner._known(fd)
        return fd, (module._identity(files[path].stat()),)

    monkeypatch.setattr(ProtectedFixtureRecoveryApproval, "_open_path", qualified_open)
    a = ProtectedFixtureRecoveryApproval(base / "recovery" / ("a" * 32) / "approval.json")
    b = ProtectedFixtureRecoveryApproval(base / "recovery" / ("c" * 32) / "approval.json")
    return SimpleNamespace(first=a, second=b, files=files, tmp_path=tmp_path)


def test_actual_approval_metadata_and_shared_plan_lock_path(local_approval):
    h = local_approval
    a, b = h.first, h.second
    assert a.recovery_lock_path == b.recovery_lock_path == a.base / "recovery.lock"
    assert a.directory != b.directory
    assert len(a.file_identity) == 9
    assert a.file_identity == module._stamp(h.files[a.path].stat())
    a.validate()
    h.files[a.path].touch()
    with pytest.raises(FixtureRecoveryError):
        a.validate()


def test_approval_commit_guard_is_pure_and_fork_refuses_before_mutex(local_approval, monkeypatch):
    a = local_approval.first
    monkeypatch.setattr(os, "open", lambda *_a, **_kw: pytest.fail("pure guard opened"))
    with a.commit_guard():
        pass
    read, write = os.pipe()
    child = os.fork()
    if child == 0:
        os.close(read)
        try:

            class Forbidden:
                def __enter__(self):
                    os.write(write, b"M")
                    return self

                def __exit__(self, *_args):
                    return False

            a._mutex = cast("Any", Forbidden())
            try:
                with a.commit_guard():
                    pass
            except FixtureRecoveryError:
                os.write(write, b"P")
            os._exit(0)
        except BaseException:  # noqa: BLE001 - child reports without parent cleanup
            os._exit(2)
    os.close(write)
    try:
        assert os.read(read, 8) == b"P"
        assert os.waitpid(child, 0)[1] == 0
    finally:
        os.close(read)


@pytest.mark.parametrize("failure", [RuntimeError, KeyboardInterrupt])
def test_close_ambiguity_quarantines_reused_slot_and_never_retries(tmp_path, monkeypatch, failure):
    owner = _Descriptors()
    path, replacement = tmp_path / "held", tmp_path / "replacement"
    path.write_bytes(b"original")
    replacement.write_bytes(b"replacement")
    fd = owner._allocate(os.open, path, os.O_RDONLY | os.O_CLOEXEC)
    owner._known(fd)
    native_close, native_open = os.close, os.open
    attempts = []

    def ambiguous(descriptor):
        attempts.append(descriptor)
        native_close(descriptor)
        opened = native_open(replacement, os.O_RDONLY | os.O_CLOEXEC)
        if opened != descriptor:
            os.dup2(opened, descriptor, inheritable=False)
            native_close(opened)
        raise failure

    monkeypatch.setattr(os, "close", ambiguous)
    try:
        with pytest.raises(FixtureRecoveryError) as error:
            owner._retire((fd,))
        assert error.value.retained is owner
        assert owner._uncertain == (fd,)
        assert os.fstat(fd).st_ino == replacement.stat().st_ino
        monkeypatch.setattr(
            os, "open", lambda *_a, **_kw: pytest.fail("fresh open after uncertainty")
        )
        with pytest.raises(FixtureRecoveryError):
            owner._allocate(os.open, path, os.O_RDONLY)
        assert attempts == [fd]
    finally:
        native_close(fd)


def test_first_identity_unknown_is_never_closed_by_numeric_slot(tmp_path, monkeypatch):
    owner = _Descriptors()
    path, replacement = tmp_path / "held", tmp_path / "replacement"
    path.write_bytes(b"original")
    replacement.write_bytes(b"replacement")
    fd = owner._allocate(os.open, path, os.O_RDONLY | os.O_CLOEXEC)
    native_close, native_open = os.close, os.open
    native_close(fd)
    other = native_open(replacement, os.O_RDONLY | os.O_CLOEXEC)
    if other != fd:
        os.dup2(other, fd, inheritable=False)
        native_close(other)
    monkeypatch.setattr(os, "close", lambda *_a: pytest.fail("unknown slot retried"))
    try:
        with pytest.raises(FixtureRecoveryError):
            owner._retire((fd,))
        assert owner._uncertain == (fd,)
        assert os.fstat(fd).st_ino == replacement.stat().st_ino
    finally:
        native_close(fd)


def test_capture_failure_retains_pending_allocation_before_first_metadata(tmp_path, monkeypatch):
    path = tmp_path / "actual-owned"
    path.write_bytes(b"x")
    actual = []

    def capture(owner):
        actual.append(owner._allocate(os.open, path, os.O_RDONLY | os.O_CLOEXEC))
        raise RuntimeError

    monkeypatch.setattr(ProtectedFixtureRecoveryOwner, "_capture", capture)
    approval = object.__new__(ProtectedFixtureRecoveryApproval)
    try:
        with pytest.raises(FixtureRecoveryError) as failure:
            ProtectedFixtureRecoveryOwner.capture(approval)
        owner = failure.value.retained
        assert type(owner) is ProtectedFixtureRecoveryOwner
        assert owner._owned == {actual[0]: None}
        assert os.fstat(actual[0]).st_ino == path.stat().st_ino
    finally:
        for descriptor in actual:
            os.close(descriptor)


def test_preopened_seqfile_reader_loops_short_chunks_before_complete_table(tmp_path, monkeypatch):
    owner = _Descriptors()
    path = tmp_path / "kernel-vector"
    raw = b"full immutable metadata\n" * 30
    path.write_bytes(raw)
    descriptor = owner._allocate(os.open, path, os.O_RDONLY | os.O_CLOEXEC)
    owner._known(descriptor)
    native = os.pread
    monkeypatch.setattr(os, "pread", lambda fd, count, offset: native(fd, min(count, 7), offset))
    try:
        assert owner._pread_known(descriptor, len(raw)) == raw
        with pytest.raises(FixtureRecoveryError):
            owner._pread_known(descriptor, len(raw) - 1)
    finally:
        owner._retire((descriptor,))


def test_native_ledger_fsync_chain_and_ambiguous_publish_hold(tmp_path, monkeypatch):
    approval = object.__new__(ProtectedFixtureRecoveryApproval)
    approval.digest = "9" * 64
    owner = ProtectedFixtureRecoveryOwner(approval)
    owner.scope = RecoveryScope(
        FixtureOutcomeScope(
            "012345abcdef", "1" * 64, "a" * 32, "2" * 64, "3" * 64, 0, "mount-export"
        ),
        "b" * 32,
    )
    owner._ledger = owner._allocate(os.open, tmp_path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    owner._known(owner._ledger)
    owner._append("captured", {"inventory_sha256": "4" * 64})
    first = json.loads((tmp_path / "00000001.json").read_bytes())
    scope = {
        "old_scope": module.asdict(owner.scope.old_scope),
        "recovery_id": owner.scope.recovery_id,
        "execution_id": "d" * 32,
        "cleanup_number": 2,
    }
    owner._append("reserved", {"scope": scope})
    second = json.loads((tmp_path / "00000002.json").read_bytes())
    assert (
        second["previous_sha256"]
        == hashlib.sha256(module._DOMAIN + module._canonical(first)).hexdigest()
    )
    assert owner._events == 2
    assert not list(tmp_path.glob("*.pending"))
    native_sync = os.fsync

    def refuse(fd):
        if fd == owner._ledger:
            raise OSError
        native_sync(fd)

    monkeypatch.setattr(os, "fsync", refuse)
    try:
        with pytest.raises(FixtureRecoveryError) as error:
            owner._append("reserved", {"scope": scope})
        assert error.value.retained is owner
        assert owner._failed
        assert (tmp_path / "00000003.json.pending").exists()
        assert (tmp_path / "00000003.json").exists()
        assert owner._events == 2
    finally:
        # Explicit owned local test cleanup only; production ambiguity remains held.
        for fd in tuple(owner._owned):
            os.close(fd)


def test_actual_two_rid_recovery_locks_and_orphan_alias_share_one_kernel_exclusion(local_approval):
    h = local_approval
    lock = h.tmp_path / "shared-recovery.lock"
    lock.write_bytes(b"fixed old-plan exclusion")
    lock.chmod(0o600)
    first = ProtectedFixtureRecoveryOwner(h.first)
    second = ProtectedFixtureRecoveryOwner(h.second)

    def open_lock(owner, requested, **_kwargs):
        assert requested == h.first.recovery_lock_path == h.second.recovery_lock_path
        fd = owner._allocate(os.open, lock, os.O_RDWR | os.O_CLOEXEC)
        owner._known(fd)
        return fd, ()

    first._open_path = lambda path, **kwargs: open_lock(first, path, **kwargs)
    second._open_path = lambda path, **kwargs: open_lock(second, path, **kwargs)
    # Only Root/path/kernel lock-record qualification is substituted, not flock.
    first._pin = second._pin = lambda *_a, **_kw: b"qualified unit vector"
    try:
        first._acquire_recovery_lock()
        with pytest.raises(BlockingIOError):
            second._acquire_recovery_lock()
        inherited = os.dup(first._recovery_pin)
        first._retire((first._recovery_pin,))
        script = (
            "import fcntl,os,sys;fd=os.open(sys.argv[1],os.O_RDWR);\n"
            "try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)\n"
            "except BlockingIOError:sys.exit(7)\nsys.exit(0)"
        )
        before = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", script, str(lock)],
            capture_output=True,
            check=False,
        )
        assert before.returncode == 7
        os.close(inherited)
        after = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", script, str(lock)],
            capture_output=True,
            check=False,
        )
        assert after.returncode == 0
    finally:
        for keeper in (first, second):
            for fd in tuple(keeper._owned):
                keeper._retire((fd,))


def unit_owner():
    """Unprivileged kernel-vector owner; no Root/cgroup/mount qualification."""
    approval = object.__new__(ProtectedFixtureRecoveryApproval)
    _Descriptors.__init__(approval)
    approval.data = decode_recovery_approval(module._canonical(approval_value()))
    approval.digest = "9" * 64
    approval.program_digest = "4" * 64
    approval.directory = Path("/var/tmp") / "unit-only"
    owner = ProtectedFixtureRecoveryOwner(approval)
    owner.scope = RecoveryScope(
        FixtureOutcomeScope(
            "012345abcdef", "1" * 64, "b" * 32, "3" * 64, "6" * 64, 0, "mount-export"
        ),
        "a" * 32,
    )
    return owner


def test_opath_directory_enumeration_tracks_actual_readable_duplicate(tmp_path):
    (tmp_path / "one").write_bytes(b"1")
    owner = _Descriptors()
    fd = owner._allocate(os.open, tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    owner._known(fd)
    try:
        assert owner._list(fd) == ("one",)
        assert set(owner._owned) == {fd}
        assert not owner._uncertain
    finally:
        owner._retire((fd,))


@pytest.mark.parametrize(
    ("procs", "threads"), [(b"1 2", b"1"), (b"1234", b"1235"), (b"", b""), (b"1234 1234", b"1234")]
)
def test_old_actor_is_derived_from_both_fixed_broker_censuses(procs, threads):
    owner = unit_owner()
    owner._broker_procs, owner._broker_threads = 10, 11
    owner._original = cast(
        "Any", SimpleNamespace(admission=SimpleNamespace(process_id=1234, process_start=5678))
    )
    owner._read_control = lambda descriptor: procs if descriptor == 10 else threads
    with pytest.raises(FixtureRecoveryError):
        owner._derive_old_pid()
    owner._read_control = lambda descriptor: b"1234\n"  # noqa: ARG005 - exact substituted method signature
    assert owner._derive_old_pid() == 1234
    owner._original.admission.process_start = 5679
    with pytest.raises(FixtureRecoveryError):
        owner._derive_old_pid()


def test_actual_freeze_completion_waits_and_duplicate_events_refuse(monkeypatch):
    owner = unit_owner()
    owner._original_pin, owner._recovery_pin, owner._freeze_events = 10, 11, 12
    owner._original_identity = owner._recovery_identity = (1, 2, stat.S_IFREG | 0o600, 0, 0, 1)
    checks, sleeps = [], []
    owner._check_old_process = lambda: checks.append("live-exact-actor")
    owner._pin = lambda *_args, **_kwargs: b"unit qualified pin"
    owner._check_frozen = lambda: checks.append("actual-frozen")
    raw = iter([b"populated 1\nfrozen 0\n", b"populated 1\nfrozen 0\n", b"populated 1\nfrozen 1\n"])
    owner._read_control = lambda descriptor: next(raw)  # noqa: ARG005 - exact substituted method signature
    monkeypatch.setattr(module.time, "sleep", sleeps.append)
    owner._wait_frozen()
    assert checks == ["live-exact-actor"] * 3 + ["actual-frozen"]
    assert sleeps == [0.01, 0.01]
    with pytest.raises(FixtureRecoveryError):
        owner._events_dict(b"populated 1\nfrozen 0\nfrozen 1\n")
    monotonic = iter([0, 6])
    monkeypatch.setattr(module.time, "monotonic", lambda: next(monotonic))
    owner._read_control = lambda descriptor: b"populated 1\nfrozen 0\n"  # noqa: ARG005 - exact substituted method signature
    owner._frozen = True
    with pytest.raises(FixtureRecoveryError):
        owner._wait_frozen()
    assert owner._frozen  # Never auto-thaw or pretend a timeout stopped anyone.


@pytest.mark.parametrize(
    "state", ["empty", "removed", "mixed", "other-error", "populated", "duplicate"]
)
def test_pinned_kernel_generation_requires_complete_consistent_proof(tmp_path, monkeypatch, state):
    owner = unit_owner()
    fd = owner._allocate(os.open, tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    owner._known(fd)

    def controls(descriptor, *_args, **_kwargs):
        if state == "removed" or (state == "mixed" and descriptor == 12):
            raise OSError(module.errno.ENODEV, "unit substituted removed kernfs")
        if state == "other-error":
            raise OSError(module.errno.EIO, "unit substituted unknown kernfs")
        if descriptor == 12:
            if state == "duplicate":
                return b"populated 0\npopulated 1\n"
            return b"populated " + (b"1" if state == "populated" else b"0") + b"\nfrozen 0\n"
        return b""

    # Only exact protected kernel control identities/reads substituted. The
    # directory FD is real and every production decision below remains active.
    native_matches = owner._matches
    owner._matches = lambda descriptor: native_matches(descriptor) if descriptor == fd else None
    owner._pread_known = controls
    try:
        if state in {"empty", "removed"}:
            assert owner._control_generation(fd, 10, 11, 12) == state
        else:
            with pytest.raises(FixtureRecoveryError):
                owner._control_generation(fd, 10, 11, 12)
    finally:
        owner._retire((fd,))


def test_recovery_exclusion_survives_actual_supervisor_exit_and_orphan_pin(tmp_path):
    """Actual owned child keeps both OFDs after donor exit; no cgroup claim."""
    original, recovery = tmp_path / "original.lock", tmp_path / "recovery.lock"
    original.write_bytes(b"old-plan")
    recovery.write_bytes(b"old-plan-recovery")
    donor = r"""
import fcntl,os,sys
fds=[os.open(path,os.O_RDWR) for path in sys.argv[1:3]]
for fd in fds:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
child=os.fork()
if child==0:
 os.write(1,(str(os.getpid())+'\n').encode())
 os.read(0,1)
 os._exit(0)
os._exit(0)
"""
    process = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", donor, str(original), str(recovery)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert process.stdout is not None
    assert process.stdin is not None
    orphan = int(process.stdout.readline())
    assert process.wait(timeout=5) == 0
    pidfd = os.pidfd_open(orphan)
    try:
        for path in (original, recovery):
            contender = os.open(path, os.O_RDWR | os.O_CLOEXEC)
            try:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(contender)
        process.stdin.close()
        poller = module.select.poll()
        poller.register(pidfd, module.select.POLLIN)
        assert poller.poll(5000)
        for path in (original, recovery):
            contender = os.open(path, os.O_RDWR | os.O_CLOEXEC)
            try:
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(contender)
    finally:
        os.close(pidfd)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()


@pytest.fixture
def owned_transition_exclusion(tmp_path, monkeypatch):
    """Root/source/ancestry admission qualification substitute, real local OFD.

    The exact production owner, descriptor tracker, fixed filename, FLOCK,
    identity validation and binding run. No Root/native actor/NFS authority
    is claimed, and production acquisition/gates are unchanged.
    """
    from hfcache.storage_provider_fixture_initial_transition_native import (
        TRANSITION_LOCK_NAME,
        ProtectedInitialCaptureExclusion,
    )

    retained = []
    native_close = os.close
    directory = tmp_path / "owned-transition-exclusion"
    directory.mkdir(mode=0o700)

    def acquire(exclusion):
        retained.append(exclusion)  # Before the first actual allocation.
        exclusion._directory = exclusion._allocate(
            os.open, directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        exclusion._known(exclusion._directory)
        exclusion._directory_identity = module._identity(os.fstat(exclusion._directory))
        exclusion._descriptor = exclusion._allocate(
            os.open,
            TRANSITION_LOCK_NAME,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
            0o600,
            dir_fd=exclusion._directory,
        )
        info = exclusion._known(exclusion._descriptor)
        exclusion._identity = module._stamp(info)[:6]
        fcntl.flock(exclusion._descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        exclusion._locked = True
        os.fsync(exclusion._descriptor)
        os.fsync(exclusion._directory)
        exclusion.validate()

    monkeypatch.setattr(ProtectedInitialCaptureExclusion, "_acquire", acquire)

    def bind(owner):
        exclusion = ProtectedInitialCaptureExclusion(owner.approval)
        owner._transition_exclusion = exclusion
        exclusion._acquire_for_recovery_owner(owner)
        return exclusion

    yield bind
    for exclusion in retained:
        for fd in tuple(exclusion._owned):
            native_close(fd)  # Known, test-owned descriptors only.
            exclusion._owned.pop(fd)


@pytest.fixture
def native_receivers(tmp_path, owned_transition_exclusion):  # noqa: PLR0915 - explicit actual private roles, kernel qualification substituted
    """Real Popen/ledger/native-type receivers; Root+cgroup proof substituted.

    No actual recovery helper, namespace, freeze, H, mount or NFS proof.
    """
    from hfcache.storage_provider_fixture_recovery_cgroup import FixtureRecoveryCohort
    from hfcache.storage_provider_fixture_recovery_executor import (
        FixtureRecoveryExecution,
        ProtectedFixtureRecoveryExecutor,
    )

    owner = unit_owner()
    owned_transition_exclusion(owner)
    owner._ledger = owner._allocate(os.open, tmp_path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    owner._known(owner._ledger)
    owner._parent_identity = (1, 3, stat.S_IFDIR | 0o755, 0, 0)
    owner._validate_captured = lambda: None  # explicit protected Root kernel proof substitute
    owner._retained_checks = lambda: None
    executor = object.__new__(ProtectedFixtureRecoveryExecutor)
    executor._owner_key, executor._pid, executor._mutex = object(), os.getpid(), threading.RLock()
    executor.owner, executor._executions = owner, []
    from hfcache.storage_provider_fixture_recovery_cgroup import (
        ProtectedFixtureRecoveryCgroupParent,
    )
    from hfcache.storage_provider_fixture_recovery_program import ProtectedFixtureRecoveryProgram

    program = object.__new__(ProtectedFixtureRecoveryProgram)
    program._pid, program._mutex = os.getpid(), threading.RLock()
    program._owned, program._uncertain_descriptors = {}, ()
    program._failed = program._closed = program._borrowed = False
    program._digest = owner.approval.program_digest
    executor.program = program
    parent = object.__new__(ProtectedFixtureRecoveryCgroupParent)
    parent.owner, parent._pid = owner, os.getpid()
    parent._descriptor, parent._kernel_owner = -1, None
    parent._uncertain, parent._closed = (), False
    executor.parent = parent
    execution = FixtureRecoveryExecution(executor, 1)
    executor._current = execution
    executor._executions.append(execution)
    execution._scope = owner._register_execution(execution, _key=executor._owner_key)
    process = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", "import sys;sys.stdin.buffer.read()"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    execution._process = process
    execution._birth = owner._birth(process.pid)
    group = object.__new__(FixtureRecoveryCohort)
    group._leader, group._start_ticks, group.scope = process, execution._birth, execution.scope
    group._cohort_identity, group._parent_identity = (
        (1, 2, stat.S_IFDIR | 0o700, 0, 0),
        owner._parent_identity,
    )
    group.cgroup = (
        "/system.slice/hfcache-storage-provider-test-012345abcdef.service/recovery-"
        + owner.scope.recovery_id
        + "-"
        + execution.execution_id
    )
    group._token, group._fenced = object(), False
    group._parent, group.execution = executor.parent, execution
    group._owned, group._gate_identities = {}, {}
    group._uncertain_descriptors = ()
    execution._group = group
    execution._launch_sha256 = "7" * 64
    from hfcache.storage_provider_fixture_recovery_stage import encode_recovery_prepared

    execution._prepared_frame = encode_recovery_prepared(
        module.asdict(execution.scope), execution._launch_sha256, "192.0.2.10"
    )
    execution._native_prepared = True
    yield SimpleNamespace(
        owner=owner,
        executor=executor,
        execution=execution,
        process=process,
        group=group,
        directory=tmp_path,
    )
    if process.stdin is not None:
        process.stdin.close()
    if process.poll() is None:
        process.kill()
    process.wait(timeout=5)
    for stream in (process.stdout, process.stderr):
        if stream is not None:
            stream.close()
    for fd in tuple(owner._owned):
        os.close(fd)


def unit_join_and_fence(h):
    """Actual owned Popen join+EOF; exact cgroup qualification substitute only."""
    from hfcache.storage_provider_fixture_recovery_cgroup import FixtureRecoveryFence

    if h.process.stdin is not None:
        h.process.stdin.close()
    assert h.process.wait(timeout=5) == 0
    assert h.process.stdout is not None
    assert h.process.stderr is not None
    assert h.process.stdout.read() == h.process.stderr.read() == b""
    h.execution._ready_eof = h.execution._result_eof = True
    h.group._fenced = True  # unit substitute; not a real kernel removal claim
    fence = FixtureRecoveryFence(h.group, h.group._token)
    h.execution._fence = fence
    h.owner._record_fenced(h.execution, fence, _key=h.executor._owner_key)
    return fence


def test_native_receivers_persist_full_frames_process_birth_and_program(native_receivers):
    from hfcache.storage_provider_fixture_recovery_executor import FixtureRecoveryDispatch
    from hfcache.storage_provider_fixture_recovery_stage import encode_recovery_outcome

    h = native_receivers
    h.owner._record_prepared(h.execution, _key=h.executor._owner_key)
    dispatch = FixtureRecoveryDispatch(h.execution, _key=h.executor._owner_key)
    h.execution._dispatch = dispatch
    h.owner._record_dispatching(dispatch, _key=h.executor._owner_key)
    h.execution._effect_attempted = True  # no H or effects; private receiver vector only
    h.execution._outcome_frame = encode_recovery_outcome(
        module.asdict(h.execution.scope), h.execution._launch_sha256, "returned-error", 16
    )
    h.owner._record_returned(h.execution, _key=h.executor._owner_key)
    fence = unit_join_and_fence(h)
    records = [
        module.decode_recovery_event(path.read_bytes())
        for path in sorted(h.directory.glob("*.json"))
    ]
    assert [record.phase for record in records] == [
        "reserved",
        "prepared",
        "dispatching",
        "returned",
        "fenced",
    ]
    for record in records[1:]:
        facts = json.loads(record.facts_json)
        assert facts["process"] == {"pid": h.process.pid, "start_ticks": h.execution._birth}
        assert facts["program_sha256"] == h.owner.approval.program_digest
        assert facts["launch_sha256"] == h.execution._launch_sha256
        assert facts["cohort"] == fence.cgroup
    prepared = json.loads(records[1].facts_json)
    assert bytes.fromhex(prepared["prepared_frame_hex"]) == h.execution._prepared_frame
    returned = json.loads(records[3].facts_json)
    assert bytes.fromhex(returned["outcome_frame_hex"]) == h.execution._outcome_frame
    bad = json.loads(records[1].canonical_bytes)
    bad["facts"]["prepared_frame_hex"] = h.execution._outcome_frame.hex()
    with pytest.raises(FixtureRecoveryError):
        module.decode_recovery_event(module._canonical(bad))


def test_dispatch_does_not_reopen_mount_scope_while_awaiting_result(native_receivers, monkeypatch):
    from hfcache.storage_provider_fixture_recovery_executor import FixtureRecoveryDispatch

    h = native_receivers
    h.owner._record_prepared(h.execution, _key=h.executor._owner_key)
    dispatch = FixtureRecoveryDispatch(h.execution, _key=h.executor._owner_key)
    h.execution._dispatch = dispatch
    h.owner._record_dispatching(dispatch, _key=h.executor._owner_key)
    h.execution._dispatch_recorded = True
    h.execution._effect_attempted = True
    h.owner._frozen = h.owner._abandoned_removed = True

    changing = False

    def verify_scope():
        if changing:
            raise FixtureRecoveryError(h.owner)

    monkeypatch.setattr(h.owner, "_validate_transition_exclusion", verify_scope)
    with h.owner.effect_guard(dispatch):
        # This represents the expected removal during the already authorized send.
        changing = True
    h.owner.validate_retained(h.execution)

    h.execution._dispatch_recorded = False
    with pytest.raises(FixtureRecoveryError):
        h.owner.validate_retained(h.execution)
    h.execution._dispatch_recorded = True

    h.execution._outcome = {"status": "returned-ok", "errno": None}
    with pytest.raises(FixtureRecoveryError):
        h.owner.validate_retained(h.execution)
    changing = False
    h.owner.validate_retained(h.execution)


def test_actual_execution_uncertainty_blocks_owner_before_fresh_kernel_opens(
    native_receivers, monkeypatch
):
    h = native_receivers
    h.execution._uncertain = (91,)
    monkeypatch.setattr(
        os, "open", lambda *_args, **_kwargs: pytest.fail("fresh metadata after native uncertainty")
    )
    h.owner._validate_captured = lambda: pytest.fail("fresh kernel proof after uncertainty")
    with pytest.raises(ValueError, match="provider-cohort-unverified"):
        h.owner.validate_before_effect(h.execution)
    with pytest.raises(ValueError, match="provider-cohort-unverified"):
        h.owner.validate_retained(h.execution)
    with (
        pytest.raises(ValueError, match="provider-cohort-unverified"),
        h.owner.borrow_unmount_inputs(h.execution),
    ):
        pass


@pytest.mark.parametrize("uncertain", ["new", "prior"])
def test_registration_uncertainty_precedes_continuation_metadata(
    native_receivers, monkeypatch, uncertain
):
    from hfcache.storage_provider_fixture_initial_transition_native import (
        InitialCaptureContinuation,
    )
    from hfcache.storage_provider_fixture_recovery_executor import FixtureRecoveryExecution

    h = native_receivers
    h.owner._active = None
    candidate = FixtureRecoveryExecution(h.executor, 1)
    (candidate if uncertain == "new" else h.execution)._uncertain = (91,)
    forbidden = object.__new__(InitialCaptureContinuation)
    # Uninitialized real type is a refusal witness, never a substitute grant.
    monkeypatch.setattr(
        forbidden,
        "_accepted_owner",
        lambda *_args: pytest.fail("continuation opened before known FD proof"),
    )
    h.owner._initial_continuation = forbidden
    monkeypatch.setattr(
        os, "open", lambda *_a, **_kw: pytest.fail("fresh metadata after uncertainty")
    )
    with pytest.raises(ValueError, match="provider-cohort-unverified"):
        h.owner._register_execution(candidate, _key=h.executor._owner_key)
    assert h.owner._executions == [h.execution]


def test_bound_after_real_join_keeps_owner_for_second_and_last_cleanup(native_receivers):
    from hfcache.storage_provider_fixture_recovery_executor import FixtureRecoveryExecution

    h = native_receivers
    fence = unit_join_and_fence(h)
    h.owner._original = cast(
        "Any",
        SimpleNamespace(mount=SimpleNamespace(mount_point=module.PurePosixPath("/unit-owned"))),
    )
    h.owner._tables = lambda: (
        b"stable local table",
        (cast("Any", SimpleNamespace(mount_point=module.PurePosixPath("/unit-owned"))),),
    )
    h.owner._binding = lambda **_kwargs: b"stable local table"
    assert h.owner.observe_absence(h.execution, fence) is None
    assert h.owner._absence is None
    assert not h.owner._failed
    second = FixtureRecoveryExecution(h.executor, 1)
    h.executor._executions.append(second)
    h.executor._current = second
    second._scope = h.owner._register_execution(second, _key=h.executor._owner_key)
    assert second.scope.cleanup_number == 3
    h.owner._active = None  # no actual second process; capacity boundary only
    third = FixtureRecoveryExecution(h.executor, 1)
    h.executor._executions.append(third)
    with pytest.raises(FixtureRecoveryError):
        h.owner._register_execution(third, _key=h.executor._owner_key)
    assert len(h.owner._executions) == 2


@pytest.fixture
def terminal_owner(native_receivers, tmp_path, monkeypatch):  # noqa: PLR0915 - explicit native control fixture
    """Actual owned process/pidfd/locks; cgroup and absence predicates substituted."""
    h = native_receivers
    owner = h.owner
    owner._original = cast(
        "Any",
        SimpleNamespace(
            mount=SimpleNamespace(
                mount_point=module.PurePosixPath("/unit-owned"), mount_id=850, device=(0, 114)
            )
        ),
    )
    owner._old_inventory_digest = "8" * 64
    owner._tables = lambda: (b"unit stable absent local table", ())
    owner._binding = lambda **_kwargs: b"unit stable absent local table"
    old = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", "import sys;sys.stdin.buffer.read()"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    owner.approval.data = replace(
        owner.approval.data, old_pid=old.pid, old_start_ticks=owner._birth(old.pid)
    )
    owner._old_pidfd = owner._allocate(os.pidfd_open, old.pid)
    owner._known(owner._old_pidfd)
    directory = tmp_path / "native-control-vectors"
    directory.mkdir()
    owner._unit_path = directory / "owned-unit"
    owner._unit_path.mkdir()
    owner._broker_path = owner._unit_path / "broker"
    owner._broker_path.mkdir()
    native_identity = module._identity
    roots = {
        (path.stat().st_dev, path.stat().st_ino) for path in (owner._unit_path, owner._broker_path)
    }

    def qualified_identity(info):
        row = native_identity(info)
        return (*row[:3], 0, 0) if row[:2] in roots else row

    monkeypatch.setattr(
        module, "_identity", qualified_identity
    )  # explicit Root metadata projection substitute
    owner._system_slice = owner._allocate(
        os.open, directory, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC
    )
    owner._known(owner._system_slice)
    owner._system_slice_identity = module._identity(os.fstat(owner._system_slice))
    for name, path in (("parent", owner._unit_path), ("broker", owner._broker_path)):
        fd = owner._allocate(os.open, path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        owner._known(fd)
        setattr(owner, "_" + name, fd)
        setattr(owner, "_" + name + "_identity", module._identity(os.fstat(fd)))
    for attribute, path, raw in (
        ("_parent_procs", owner._unit_path / "cgroup.procs", b""),
        ("_parent_threads", owner._unit_path / "cgroup.threads", b""),
        ("_parent_events", owner._unit_path / "cgroup.events", b"populated 0\nfrozen 0\n"),
        ("_broker_procs", owner._broker_path / "cgroup.procs", b""),
        ("_broker_threads", owner._broker_path / "cgroup.threads", b""),
        ("_freeze_events", owner._broker_path / "cgroup.events", b"populated 0\nfrozen 0\n"),
        ("_old_kill", owner._broker_path / "cgroup.kill", b""),
    ):
        path.write_bytes(raw)
        fd = owner._allocate(os.open, path, os.O_RDWR | os.O_CLOEXEC)
        owner._known(fd)
        owner._owned[fd] = module._identity(os.fstat(fd))  # substituted kernfs CORE identity
        setattr(owner, attribute, fd)
    pins = []
    for role in ("original", "recovery"):
        path = directory / (role + ".lock")
        path.write_bytes(b"fixed owned lock")
        fd = owner._allocate(os.open, path, os.O_RDWR | os.O_CLOEXEC)
        owner._known(fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        setattr(owner, "_" + role + "_pin", fd)
        pins.append((fd, path))
    owner._host = lambda: None  # exact protected namespace/Root qualification substitute
    owner._abandoned_removed = True
    h.group._parent_identity = owner._parent_identity
    fence = unit_join_and_fence(h)
    absence = owner.observe_absence(h.execution, fence)
    assert absence is not None
    h.old, h.absence, h.pins = old, absence, pins
    yield h
    if old.stdin is not None and not old.stdin.closed:
        old.stdin.close()
    if old.poll() is None:
        old.kill()
    old.wait(timeout=5)
    for stream in (old.stdout, old.stderr):
        if stream is not None:
            stream.close()


def test_nonchild_pidfd_not_timeout_or_unit_status_authorizes_terminal_close(terminal_owner):
    h = terminal_owner
    owner = h.owner
    assert owner.fence_old_controller(h.absence) is None
    assert owner.fence_old_controller(h.absence) is None
    assert h.old.poll() is None
    assert (owner._broker_path / "cgroup.kill").read_bytes() == b"1"
    for _fd, path in h.pins:
        contender = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(contender)
    assert h.old.stdin is not None
    h.old.stdin.close()
    assert h.old.wait(timeout=5) == 0
    fence = owner.fence_old_controller(h.absence)
    assert type(fence) is module.RecoveryControllerFence
    assert owner.fence_old_controller(h.absence) is fence
    assert (owner._broker_path / "cgroup.kill").read_bytes() == b"1"
    owner.close_after_recovery(h.absence, fence)
    assert owner._closed
    assert not owner._owned
    assert not owner._uncertain
    record = module.decode_recovery_event(owner._release_raw)
    assert record.phase == "release-authorized"
    for _fd, path in h.pins:
        contender = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        try:
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(contender)


def test_terminal_unknown_close_keeps_both_pins_after_durable_release_record(
    terminal_owner, monkeypatch
):
    h = terminal_owner
    owner = h.owner
    assert owner.fence_old_controller(h.absence) is None
    assert h.old.stdin is not None
    h.old.stdin.close()
    h.old.wait(timeout=5)
    fence = owner.fence_old_controller(h.absence)
    assert fence is not None
    native = os.close
    ambiguous = owner._parent_procs

    def fail_once(fd):
        native(fd)
        if fd == ambiguous:
            raise KeyboardInterrupt

    monkeypatch.setattr(os, "close", fail_once)
    with pytest.raises(FixtureRecoveryError):
        owner.close_after_recovery(h.absence, fence)
    assert owner._failed
    assert not owner._closed
    assert ambiguous in owner._uncertain
    assert set(owner._owned) == {fd for fd, _path in h.pins}
    assert module.decode_recovery_event(owner._release_raw).phase == "release-authorized"
    monkeypatch.setattr(os, "close", native)
    for _fd, path in h.pins:
        contender = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            native(contender)


@pytest.fixture
def binding_vectors():
    """Complete mount-table data vectors, no real mount/NFS observation."""
    from hfcache.storage_mounts import MountRecord

    owner = unit_owner()
    point = module.PurePosixPath("/run/hfcache-stage3-fixture-012345abcdef/managed/binding-0")
    local = MountRecord(
        45,
        44,
        (0, 27),
        module.PurePosixPath("/"),
        module.PurePosixPath("/"),
        "tmpfs",
        "tmpfs",
        ("rw",),
        ("rw",),
        (),
    )
    mounted = MountRecord(
        850,
        45,
        (0, 114),
        module.PurePosixPath("/"),
        point,
        "nfs4",
        "nas.lab.cross.solutions:/mnt/tank/huggingface-archive-test-1",
        ("rw", "nosuid", "nodev", "noexec"),
        ("rw", "vers=4.2", "hard", "proto=tcp", "sec=sys", "addr=192.168.10.4"),
        (),
    )
    binding = SimpleNamespace(
        server="nas.lab.cross.solutions",
        export="/mnt/tank/huggingface-archive-test-1",
        mount_options=("hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2"),
    )
    geometry = [[module._record_value(local)], [module._record_value(local)]]
    digest = hashlib.sha256(
        b"hfcache-fixture-target-geometry-v1\0"
        + json.dumps(geometry, separators=(",", ":")).encode()
    ).hexdigest()
    owner._original = cast(
        "Any",
        SimpleNamespace(
            mount=mounted,
            prepared_ipv4="192.168.10.4",
            approval=SimpleNamespace(bindings=(binding,)),
            facts_json=module._canonical({"geometry_digest": digest}),
        ),
    )
    owner._original_pin, owner._recovery_pin = 10, 11
    owner._original_identity = owner._recovery_identity = (1, 2, stat.S_IFREG | 0o600, 0, 0, 1)
    owner._pin = lambda *_args, **_kwargs: b"unit qualified original/exclusive pin"
    owner._check_underlay = lambda: None  # real underlay custody tested separately, no NFS effect
    return SimpleNamespace(owner=owner, local=local, mounted=mounted)


def test_complete_before_after_views_match_exact_binding_and_absence(binding_vectors):
    h = binding_vectors
    h.owner._tables = lambda **_kwargs: (b"bound", (h.local, h.mounted))
    assert h.owner._binding() == b"bound"
    h.owner._tables = lambda **_kwargs: (b"absent", (h.local,))
    assert h.owner._binding(absent=True) == b"absent"
    views = iter([(b"first", (h.local, h.mounted)), (b"changed", (h.local, h.mounted))])
    h.owner._tables = lambda **_kwargs: next(views)
    with pytest.raises(FixtureRecoveryError):
        h.owner._binding()


@pytest.mark.parametrize(
    "variant", ["known-id", "known-device", "moved-source", "ip-alias", "descendant", "replacement"]
)
def test_absence_refuses_moved_hidden_alias_device_and_replacement(binding_vectors, variant):
    h = binding_vectors
    if variant == "known-id":
        extra = replace(
            h.local, mount_id=850, parent_id=45, mount_point=module.PurePosixPath("/elsewhere")
        )
    elif variant == "known-device":
        extra = replace(
            h.local,
            mount_id=851,
            device=(0, 114),
            parent_id=45,
            mount_point=module.PurePosixPath("/elsewhere"),
        )
    elif variant in {"moved-source", "ip-alias"}:
        extra = replace(
            h.mounted, mount_id=851, device=(0, 115), mount_point=module.PurePosixPath("/elsewhere")
        )
        if variant == "ip-alias":
            extra = replace(extra, source="192.168.10.4:/mnt/tank/huggingface-archive-test-1")
    else:
        point = (
            h.mounted.mount_point / "child" if variant == "descendant" else h.mounted.mount_point
        )
        extra = replace(h.local, mount_id=851, device=(0, 115), parent_id=45, mount_point=point)
    h.owner._tables = lambda **_kwargs: (b"vector", (h.local, extra))
    with pytest.raises(FixtureRecoveryError):
        h.owner._binding(absent=True)


def test_old_inventory_rejects_owned_nfs_reference_before_any_getattr(binding_vectors, monkeypatch):
    owner = binding_vectors.owner
    owner._check_frozen = owner._check_old_process = lambda: None
    owner._tables = lambda **_kwargs: (b"stable", (binding_vectors.local, binding_vectors.mounted))
    owner._list = lambda _path: ("3",)
    owner._fdinfo = lambda _descriptor, **_kwargs: (
        b"pos:\t0\nflags:\t012600000\nmnt_id:\t850\nino:\t34\n"
    )
    monkeypatch.setattr(os, "fstat", lambda *_args: pytest.fail("NFS getattr"))
    monkeypatch.setattr(os, "readlink", lambda *_args: pytest.fail("unknown reference traversed"))
    with pytest.raises(FixtureRecoveryError):
        owner._old_inventory()


def test_generic_local_fd_metadata_is_distinct_from_opath_only_underlay_codec(tmp_path):
    path = tmp_path / "owned.lock"
    path.write_bytes(b"lock")
    with path.open("r+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        raw = Path(f"/proc/self/fdinfo/{stream.fileno()}").read_bytes()
        facts = module._fd_metadata(raw)
        assert facts.inode == path.stat().st_ino
        assert facts.flags & os.O_ACCMODE == os.O_RDWR
        with pytest.raises(ValueError, match="operator-fixture-mounted-metadata-unverified"):
            module.decode_fixture_mounted_fdinfo(raw)
        with pytest.raises(FixtureRecoveryError):
            module._fd_metadata(raw + b"mnt_id:\t1\n")


@pytest.mark.parametrize("matching", [True, False])
def test_capture_kernel_pid_is_derived_before_pidfd_allocation(
    tmp_path, monkeypatch, matching, owned_transition_exclusion
):
    """Protected geometry substituted; real local FDs and census ordering."""
    owner = unit_owner()
    owner.approval.data = replace(
        owner.approval.data, old_pid=os.getpid(), old_start_ticks=owner._birth(os.getpid())
    )
    owner.approval.validate = lambda: None
    owner._host = owner._capacity = lambda: None
    unit = tmp_path / "unit"
    unit.mkdir()
    broker = unit / "broker"
    broker.mkdir()
    for parent in (unit, broker):
        for role in ("cgroup.procs", "cgroup.threads", "cgroup.events"):
            raw = (
                (str(os.getpid() if matching else os.getpid() + 1) + "\n").encode()
                if parent == broker and role != "cgroup.events"
                else b""
            )
            (parent / role).write_bytes(raw)
    original = SimpleNamespace(
        scope=owner.scope.old_scope,
        parent_identity=module._identity(unit.stat()),
        admission=SimpleNamespace(
            process_id=os.getpid(), process_start=owner.approval.data.old_start_ticks
        ),
    )
    owner._read_original = lambda: cast("Any", original)
    logical_unit = Path(
        "/sys/fs/cgroup/system.slice/hfcache-storage-provider-test-012345abcdef.service"
    )
    (tmp_path / "mountinfo").write_bytes(b"owned kernel view vector")

    def opened(path, **kwargs):
        if str(path).startswith("/proc/"):
            actual = tmp_path / "mountinfo"
        else:
            actual = (
                tmp_path
                if path == logical_unit.parent
                else unit
                if path == logical_unit
                else broker
                if path == logical_unit / "broker"
                else unit / path.relative_to(logical_unit)
            )
        directory = kwargs.get("directory", False)
        flags = os.O_PATH | os.O_DIRECTORY if directory else os.O_RDONLY
        fd = owner._allocate(os.open, actual, flags | os.O_CLOEXEC)
        owner._known(fd)
        return fd, ()

    owner._open_path = opened
    owner._tables = lambda **_kwargs: (b"qualified kernel vector", ())
    owner._local_mount = lambda *_args, **_kwargs: cast(
        "Any",
        SimpleNamespace(
            filesystem_type="cgroup2",
            mount_point=module.PurePosixPath("/sys/fs/cgroup"),
            root=module.PurePosixPath("/"),
        ),
    )
    pidfd_calls = []

    def stop_at_pidfd(pid, flags=0):
        pidfd_calls.append((pid, flags))
        message = "unit stops before actual pidfd transfer"
        raise RuntimeError(message)

    monkeypatch.setattr(os, "pidfd_open", stop_at_pidfd)
    try:
        with pytest.raises(FixtureRecoveryError):
            owner._capture()
        assert pidfd_calls == ([(os.getpid(), 0)] if matching else [])
    finally:
        for fd in owner._owned:
            os.close(fd)


def test_fresh_full_capacity_charges_history_and_refuses_other_rid(tmp_path):
    owner = unit_owner()
    owner.approval.base = owner.approval.directory = tmp_path
    for index in range(3):
        (tmp_path / f"history-{index}").write_bytes(b"x" * 17)
    # ADR181:43 future roles/1,110,040B plus three16KiB sidecars and
    # the one fixed transition-lock name, each charged exactly once.
    future_files, future_bytes = 47, 1159192
    limits = SimpleNamespace(max_files=3 + future_files, max_custody_bytes=51 + future_bytes)
    owner._original = cast(
        "Any", SimpleNamespace(approval=SimpleNamespace(limits=limits, service_uid=os.getuid()))
    )

    def opened(path, **_kwargs):
        fd = owner._allocate(os.open, path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        owner._known(fd)
        return fd, ()

    owner._open_path = opened
    owner._tables = lambda **_kwargs: (b"unit local geometry", ())
    owner._local_mount = lambda *_args, **_kwargs: cast("Any", None)
    try:
        owner._capacity()
        assert (owner._reserved_bytes, owner._reserved_files) == (future_bytes, future_files)
        limits.max_files -= 1
        with pytest.raises(FixtureRecoveryError):
            owner._capacity()
        limits.max_files += 1
        limits.max_custody_bytes -= 1
        with pytest.raises(FixtureRecoveryError):
            owner._capacity()
        assert sorted(path.name for path in tmp_path.iterdir()) == [
            "history-0",
            "history-1",
            "history-2",
        ]
    finally:
        for fd in tuple(owner._owned):
            owner._retire((fd,))
    # The captured native budget may not be reset merely by choosing a new RID.
    # Directory Root/local qualification is a unit substitute, not actual Root.
    limits.max_custody_bytes += 1
    recovery = tmp_path / "recovery"
    recovery.mkdir()
    (recovery / ("c" * 32)).mkdir()
    native = os.stat

    def root_directory(path, **kwargs):
        info = native(path, **kwargs)
        if stat.S_ISDIR(info.st_mode):
            return cast("Any", SimpleNamespace(st_mode=info.st_mode, st_uid=0))
        return info

    from unittest.mock import patch

    with patch.object(os, "stat", root_directory), pytest.raises(FixtureRecoveryError):
        owner._capacity()


@pytest.mark.parametrize("when", ["match", "after-read", "first-identity"])
def test_observed_actual_fd_reuse_quarantines_before_fresh_metadata(tmp_path, monkeypatch, when):
    owner = _Descriptors()
    first, replacement = tmp_path / "first", tmp_path / "replacement"
    first.write_bytes(b"known bytes")
    replacement.write_bytes(b"replacement bytes")
    fd = owner._allocate(os.open, first, os.O_RDONLY | os.O_CLOEXEC)
    other = os.open(replacement, os.O_RDONLY | os.O_CLOEXEC)
    native_close, native_fstat = os.close, os.fstat

    def replace_slot():
        os.dup2(other, fd, inheritable=False)

    if when != "first-identity":
        owner._known(fd)
    if when == "after-read":
        native_read = os.pread

        def read_then_reuse(descriptor, count, offset):
            raw = native_read(descriptor, count, offset)
            replace_slot()
            return raw

        monkeypatch.setattr(os, "pread", read_then_reuse)
    elif when == "first-identity":

        def ambiguous(descriptor):
            if descriptor == fd:
                replace_slot()
                raise KeyboardInterrupt
            return native_fstat(descriptor)

        monkeypatch.setattr(os, "fstat", ambiguous)
    else:
        replace_slot()
    try:
        action = (
            (lambda: owner._pread_known(fd, 128))
            if when == "after-read"
            else (lambda: owner._known(fd))
            if when == "first-identity"
            else (lambda: owner._matches(fd))
        )
        with pytest.raises(FixtureRecoveryError):
            action()
        assert owner._failed
        assert owner._uncertain == (fd,)
        assert fd not in owner._owned
        assert native_fstat(fd).st_ino == replacement.stat().st_ino
        monkeypatch.setattr(
            os, "open", lambda *_args, **_kwargs: pytest.fail("fresh FD after observed reuse")
        )
        with pytest.raises(FixtureRecoveryError):
            owner._allocate(os.open, first, os.O_RDONLY)
        monkeypatch.setattr(
            os, "close", lambda *_args: pytest.fail("quarantined slot numerically retried")
        )
        with pytest.raises(FixtureRecoveryError):
            owner._retire((fd,))
    finally:
        native_close(fd)
        native_close(other)


def test_generic_read_error_holds_but_exact_kernel_removed_generation_is_distinct(
    tmp_path, monkeypatch
):
    path = tmp_path / "local-control-vector"
    path.write_bytes(b"owned data")
    owner = _Descriptors()
    fd = owner._allocate(os.open, path, os.O_RDONLY | os.O_CLOEXEC)
    owner._known(fd)

    def removed(*_args):
        raise OSError(module.errno.ENODEV, "unit substituted exact kernfs removal")

    monkeypatch.setattr(os, "pread", removed)
    try:
        with pytest.raises(OSError, match="unit substituted exact kernfs removal") as error:
            owner._pread_known(fd, 128, _removed_generation=True)
        assert error.value.errno == module.errno.ENODEV
        assert not owner._failed
        assert not owner._uncertain
        with pytest.raises(FixtureRecoveryError):
            owner._pread_known(fd, 128)
        assert owner._failed
        assert fd not in owner._owned
        assert owner._uncertain == (fd,)
    finally:
        os.close(fd)  # explicit owned unit fixture; production quarantined FD is not retried


@pytest.mark.parametrize(
    ("name", "phase"),
    [
        ("approval", None),
        ("event", "prepared"),
        ("absence", "absent"),
        ("controller-fence", "old-fenced"),
        ("release", "release-authorized"),
    ],
)
def test_private_recovery_golden_bytes_are_canonical_inert_data(name, phase):
    path = (
        Path(__file__).parents[1]
        / "fixtures"
        / "schemas"
        / "private"
        / ("operator-fixture-recovery-" + name + ".json")
    )
    raw = path.read_bytes()
    row = json.loads(raw)
    assert module._canonical(row) == raw
    if phase is None:
        value = module.decode_recovery_approval(raw)
        assert type(value) is module.RecoveryApprovalData
    else:
        value = module.decode_recovery_event(raw)
        assert type(value) is module.RecoveryEventRecord
        assert value.phase == phase
        assert value.canonical_bytes == raw
    assert not hasattr(value, "validate")
    assert not hasattr(value, "commit_guard")


@pytest.mark.parametrize(
    "change",
    [
        "unknown",
        "sequence-bool",
        "sequence-zero",
        "scope-drift",
        "frame-sha",
        "frame-body",
        "oversize",
        "duplicate",
    ],
)
def test_closed_event_grammar_rejects_mutation_and_frame_scope_drift(change):
    path = (
        Path(__file__).parents[1]
        / "fixtures"
        / "schemas"
        / "private"
        / "operator-fixture-recovery-event.json"
    )
    raw = path.read_bytes()
    row = json.loads(raw)
    if change == "unknown":
        row["facts"]["grant_effect"] = True
    elif change == "sequence-bool":
        row["sequence"] = True
    elif change == "sequence-zero":
        row["sequence"] = 0
    elif change == "scope-drift":
        row["facts"]["scope"]["execution_id"] = "d" * 32
    elif change == "frame-sha":
        row["facts"]["prepared_sha256"] = "0" * 64
    elif change == "frame-body":
        row["facts"]["prepared_frame_hex"] = "00"
    elif change == "oversize":
        row["facts"]["prepared_frame_hex"] = "ab" * module.MAX_RECOVERY_EVENT_BYTES
    else:
        raw = raw.replace(b'"sequence":2', b'"sequence":2,"sequence":2')
    if change != "duplicate":
        raw = module._canonical(row)
    with pytest.raises(FixtureRecoveryError):
        module.decode_recovery_event(raw)


def test_later_fstat_loss_preserves_same_inode_replacement_ofd(monkeypatch):
    """Actual readonly proc inode; second metadata failure after OFD reuse."""
    owner = _Descriptors()
    path = Path("/proc/1/stat")
    native_stat, native_close, native_open = os.fstat, os.close, os.open
    calls, replacement = 0, -1

    def failing_later(descriptor):
        nonlocal calls, replacement
        if os.readlink(f"/proc/self/fd/{descriptor}") == str(path):  # noqa: PTH115 - actual proc link text
            calls += 1
            if calls == 2:
                native_close(descriptor)
                replacement = native_open(
                    path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
                )
                if replacement != descriptor:
                    os.dup2(replacement, descriptor, inheritable=False)
                    native_close(replacement)
                    replacement = descriptor
                raise OSError(module.errno.EIO, "owned same-inode later metadata vector")
        return native_stat(descriptor)

    monkeypatch.setattr(os, "fstat", failing_later)
    try:

        def inspect_later():
            descriptor, _ = owner._open_path(path, kernel=True)
            owner._inspect(descriptor)

        with pytest.raises(FixtureRecoveryError):
            inspect_later()
        assert replacement >= 0
        assert replacement in owner._uncertain
        assert owner._failed
        assert native_stat(replacement).st_ino == path.stat().st_ino
        monkeypatch.setattr(
            os, "open", lambda *_args, **_kwargs: pytest.fail("fresh FD after metadata loss")
        )
        with pytest.raises(FixtureRecoveryError):
            owner._allocate(os.open, path, os.O_RDONLY)
    finally:
        monkeypatch.setattr(os, "fstat", native_stat)
        if replacement >= 0:
            native_close(replacement)
        for fd in owner._owned:
            native_close(fd)


@pytest.mark.parametrize("operation", ["pread", "read"])
def test_actual_read_failure_quarantines_same_inode_new_ofd_before_cleanup(monkeypatch, operation):
    owner = _Descriptors()
    path = Path("/proc/1/stat")
    native_close, native_open = os.close, os.open
    replacement = -1
    fd = -1
    if operation == "pread":
        fd = owner._allocate(os.open, path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        owner._known(fd)

    def failed_read(descriptor, *_args):
        nonlocal replacement
        native_close(descriptor)
        replacement = native_open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        if replacement != descriptor:
            os.dup2(replacement, descriptor, inheritable=False)
            native_close(replacement)
            replacement = descriptor
        raise OSError(module.errno.EIO, "owned same-inode read ambiguity vector")

    monkeypatch.setattr(os, operation, failed_read)
    try:
        action = (
            (lambda: owner._pread_known(fd, 8192))
            if operation == "pread"
            else (lambda: owner._read_proc(path, 8192))
        )
        with pytest.raises(FixtureRecoveryError):
            action()
        assert replacement >= 0
        assert replacement in owner._uncertain
        assert owner._failed
        assert os.fstat(replacement).st_ino == path.stat().st_ino
    finally:
        if replacement >= 0:
            native_close(replacement)
        for descriptor in owner._owned:
            native_close(descriptor)


def test_directory_enumeration_failure_preserves_same_inode_listing_replacement(
    tmp_path, monkeypatch
):
    owner = _Descriptors()
    parent = owner._allocate(os.open, tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    owner._known(parent)
    native_close, native_open = os.close, os.open
    replacement = -1

    def failed_listing(descriptor):
        nonlocal replacement
        native_close(descriptor)
        replacement = native_open(tmp_path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        if replacement != descriptor:
            os.dup2(replacement, descriptor, inheritable=False)
            native_close(replacement)
            replacement = descriptor
        raise OSError(module.errno.EIO, "owned same-inode enumeration ambiguity")

    monkeypatch.setattr(os, "listdir", failed_listing)
    try:
        with pytest.raises(FixtureRecoveryError):
            owner._list(parent)
        assert replacement in owner._uncertain
        assert owner._failed
        assert os.fstat(replacement).st_ino == tmp_path.stat().st_ino
        assert parent in owner._owned
    finally:
        if replacement >= 0:
            native_close(replacement)
        for descriptor in owner._owned:
            native_close(descriptor)


def test_failed_relative_allocation_quarantines_operated_parent_before_cleanup(tmp_path):
    owner = _Descriptors()
    parent = owner._allocate(os.open, tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    owner._known(parent)
    replacement = -1

    def failed_open(_path, _flags, *, dir_fd):
        nonlocal replacement
        os.close(dir_fd)
        replacement = os.open(tmp_path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        if replacement != dir_fd:
            os.dup2(replacement, dir_fd, inheritable=False)
            os.close(replacement)
            replacement = dir_fd
        raise OSError(module.errno.EIO, "owned relative-open operand ambiguity")

    try:
        with pytest.raises(FixtureRecoveryError):
            owner._allocate(failed_open, "child", os.O_RDONLY, dir_fd=parent)
        assert replacement == parent
        assert parent in owner._uncertain
        assert parent not in owner._owned
        assert owner._opaque
        assert os.fstat(replacement).st_ino == tmp_path.stat().st_ino
        with pytest.raises(FixtureRecoveryError):
            owner._retire((parent,))
        assert os.fstat(replacement).st_ino == tmp_path.stat().st_ino
    finally:
        if replacement >= 0:
            os.close(replacement)
