"""AD-17: reuse a live original maintenance flock without a second open owner."""

import fcntl
import os
import subprocess
import sys
from contextlib import contextmanager
from contextvars import Context

import pytest

from hfcache import locking, preflight
from hfcache.errors import SafetyError
from hfcache.job_recovery import reconcile_attempt
from hfcache.locking import borrow_exclusive_lock, require_archive_lock
from hfcache.paths import ArchiveLayout
from tests.fixtures import examples
from tests.unit.test_library_state import _bootstrap

COMPETING_OWNER = """
import fcntl, os, sys
descriptor = os.open(sys.argv[1], os.O_RDONLY)
try:
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(11)
finally:
    os.close(descriptor)
"""


@pytest.fixture
def held(tmp_path):
    path = tmp_path / "hfcache.lock"
    path.write_bytes(b"maintenance-owned")
    path.chmod(0o600)
    descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    state = {"active": True}

    @contextmanager
    def validity():
        if not state["active"]:
            message = "transition has been revoked"
            raise SafetyError.single(message, code="HFAPI023")
        yield

    try:
        yield path, descriptor, validity, state
    finally:
        state["active"] = False
        os.close(descriptor)


def _compete(path):
    return subprocess.run(
        [sys.executable, "-I", "-c", COMPETING_OWNER, str(path)],
        capture_output=True,
        check=False,
        timeout=10,
    ).returncode


def test_external_flock_allows_only_readonly_reconciliation(tmp_path):
    path = tmp_path / "hfcache.lock"
    path.touch(mode=0o600)
    script = """
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_RDONLY)
fcntl.flock(fd, fcntl.LOCK_EX)
print(fd, flush=True)
sys.stdin.read()
"""
    with subprocess.Popen(
        [sys.executable, "-I", "-c", script, str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        assert process.stdout is not None
        assert process.stdin is not None
        try:
            assert int(process.stdout.readline()) >= 0
            info = path.stat()
            with locking.observe_recovery_flock(path, process.pid, lambda: None):
                decision = reconcile_attempt(
                    ArchiveLayout(tmp_path),
                    archive_id=examples.ARCHIVE_ID,
                    domain_run_id="d" * 32,
                    config_fingerprint="c" * 64,
                    transactions=(),
                    checkpoints=(),
                )
                assert decision.disposition == "retry_ready"
                locking.require_archive_lock_inode(path, (info.st_dev, info.st_ino))
                with pytest.raises(SafetyError):
                    require_archive_lock()
                assert _compete(path) == 11
            assert _compete(path) == 11
        finally:
            process.stdin.close()


def test_actual_process_exclusion_survives_borrowed_scope_and_record_stays_unchanged(held):
    path, descriptor, validity, state = held
    capability = borrow_exclusive_lock(path, descriptor, validity=validity)
    assert _compete(path) == 11
    with capability.hold(path):
        original_owner = require_archive_lock()
        assert require_archive_lock(expected=original_owner) is original_owner
        assert _compete(path) == 11
    assert _compete(path) == 11
    assert path.read_bytes() == b"maintenance-owned"
    assert os.fstat(descriptor).st_ino == path.stat().st_ino
    with pytest.raises(SafetyError):
        require_archive_lock(expected=original_owner)
    state["active"] = False
    with pytest.raises(SafetyError), capability.hold(path):
        pytest.fail("revoked transition supplied an archive capability")
    assert _compete(path) == 11


def test_only_restore_proof_can_reenter_the_same_original_borrowed_loan(held):
    path, descriptor, validity, state = held
    original = borrow_exclusive_lock(path, descriptor, validity=validity)
    other = borrow_exclusive_lock(path, descriptor, validity=validity)
    info = path.stat()
    inode = info.st_dev, info.st_ino
    with original.hold(path):
        restore = locking.capture_archive_lock_check(path, inode, restore_loan=original)
        producer = locking.capture_archive_lock_check(path, inode)
        Context().run(producer)
        with pytest.raises(SafetyError, match="HFMNT010"):
            Context().run(restore)
        with pytest.raises(SafetyError, match="HFMNT010"):
            locking.capture_archive_lock_check(path, inode, restore_loan=other)

    assert _compete(path) == 11
    with pytest.raises(SafetyError, match="HFMNT010"):
        restore()
    with other.hold(path), pytest.raises(SafetyError, match="HFMNT010"):
        restore()

    with original.hold(path):
        restore()
        with pytest.raises(SafetyError, match="HFMNT010"):
            Context().run(producer)
        with pytest.raises(SafetyError, match="HFMNT010"):
            producer()
    state["active"] = False
    with pytest.raises(SafetyError), original.hold(path):
        pytest.fail("a revoked original loan was accepted")
    assert _compete(path) == 11


@pytest.mark.parametrize("kind", ["unlocked", "shared", "wrong-path", "replaced", "closed"])
def test_missing_original_kernel_ownership_never_acquires_or_creates_a_substitute(held, kind):
    path, descriptor, validity, _state = held
    supplied = descriptor
    if kind == "unlocked":
        fcntl.flock(descriptor, fcntl.LOCK_UN)
    elif kind == "shared":
        fcntl.flock(descriptor, fcntl.LOCK_SH)
    elif kind == "wrong-path":
        path = path.with_name("absent.lock")
    elif kind == "replaced":
        path.rename(path.with_name("retained-original.lock"))
        path.write_bytes(b"new inode must remain unmodified")
        path.chmod(0o600)
    else:
        supplied = os.dup(descriptor)
        os.close(supplied)
    before = path.read_bytes() if path.exists() else None
    with pytest.raises(SafetyError):
        borrow_exclusive_lock(path, supplied, validity=validity)
    assert (path.read_bytes() if path.exists() else None) == before
    if kind in {"unlocked", "wrong-path", "replaced", "closed"} and path.exists():
        assert _compete(path) == (11 if kind == "closed" else 0)


def test_borrowed_preflight_reuses_original_lock_and_keeps_the_storage_gate(held, monkeypatch):
    path, descriptor, validity, _state = held
    monkeypatch.setattr(locking, "LOCK_DIRECTORY", path.parent)
    bootstrap = _bootstrap(path.parent / "absent-archive")
    capability = borrow_exclusive_lock(path, descriptor, validity=validity)
    calls = []

    def refuse_storage(layout, **kwargs):
        calls.append((layout.root, require_archive_lock(), kwargs["storage"]))
        assert _compete(path) == 11
        message = "the real storage gate is still required"
        raise SafetyError.single(message, code="HFMNT006")

    monkeypatch.setattr(preflight, "require_storage_safety", refuse_storage)
    with (
        pytest.raises(SafetyError, match="storage gate"),
        preflight.guarded(
            ArchiveLayout(bootstrap.storage.archive_root),
            storage=bootstrap.storage,
            command="owned recovery",
            lock_wait_seconds=0,
            borrowed_lock=capability,
        ),
    ):
        pytest.fail("a borrowed lock bypassed storage preflight")
    assert len(calls) == 1
    assert path.read_bytes() == b"maintenance-owned"
    assert not bootstrap.storage.archive_root.exists()
    assert _compete(path) == 11
