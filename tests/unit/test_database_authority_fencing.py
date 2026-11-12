"""INV-025: live original interlocks and actual child stop, never stored permission."""

import fcntl
import os
import subprocess
import sys
import threading

import pytest

from hfcache.authority_fencing import (
    AuthorityMaintenanceGuard,
    CgroupFenceProvider,
    ExternalFence,
    TransitionInterlock,
)
from hfcache.errors import OperationError
from hfcache.job_process import observed_process_identity

IDENTITY = "1" * 64


def interlocks(root):
    values = []
    for role in ("legacy", "worker", "startup", "archive"):
        path = root / (role + ".lock")
        path.write_bytes(b"original")
        path.chmod(0o600)
        values.append(TransitionInterlock(role, path))
    return tuple(values)


def qualification(request):
    # Only the exact finite child cohort owned by this fixture is qualified.
    return ExternalFence(request.digest, "2" * 64, "3" * 32, "owned-process-fixture", "4" * 64)


def test_missing_provider_and_original_lock_refuse_without_creation(tmp_path):
    locks = interlocks(tmp_path)
    before = {p.name: (p.stat().st_ino, p.read_bytes()) for p in tmp_path.iterdir()}
    with (
        pytest.raises(OperationError),
        AuthorityMaintenanceGuard(locks, ()).hold("restore", IDENTITY),
    ):
        pytest.fail("absent protected provider")
    locks[0].path.unlink()
    with (
        pytest.raises(OperationError),
        AuthorityMaintenanceGuard(locks, (), qualify=qualification).hold("restore", IDENTITY),
    ):
        pytest.fail("missing original interlock")
    assert not locks[0].path.exists()
    assert all(
        (tmp_path / name).read_bytes() == held[1]
        for name, held in before.items()
        if (tmp_path / name).exists()
    )


def test_actual_live_child_refuses_then_waited_child_and_live_commit_guard_pass(tmp_path):
    locks = interlocks(tmp_path)
    child = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"],
        stdin=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        member = observed_process_identity("5" * 32, child.pid)
        factory = AuthorityMaintenanceGuard(locks, (member,), qualify=qualification)
        with pytest.raises(OperationError), factory.hold("restore", IDENTITY):
            pytest.fail("living old publisher")
        assert child.poll() is None
        child.communicate(timeout=5)
        assert child.returncode == 0
        with factory.hold("restore", IDENTITY) as live:
            proof = live.validate()
            with live.commit_guard(proof):
                assert len(live.digest) == 64
        with pytest.raises(OperationError), live.commit_guard(proof):
            pytest.fail("serialized proof revived a closed guard")
    finally:
        if child.poll() is None:
            child.communicate(timeout=5)


def test_interlock_replacement_and_changed_provider_revoke_old_proof(tmp_path):
    locks = interlocks(tmp_path)
    with AuthorityMaintenanceGuard(locks, (), qualify=qualification).hold(
        "select", IDENTITY
    ) as live:
        proof = live.validate()
        original = locks[0].path.with_suffix(".preserved")
        locks[0].path.rename(original)
        locks[0].path.write_bytes(b"replacement")
        locks[0].path.chmod(0o600)
        with pytest.raises(OperationError):
            live.validate()
        with pytest.raises(OperationError), live.commit_guard(proof):
            pytest.fail("revoked proof accepted")
        assert original.read_bytes() == b"original"


def test_commit_guard_blocks_revocation_until_native_unit_finishes(tmp_path):
    locks = interlocks(tmp_path)
    revoked = threading.Event()
    with AuthorityMaintenanceGuard(locks, (), qualify=qualification).hold(
        "select", IDENTITY
    ) as live:
        proof = live.validate()
        with live.commit_guard(proof):
            worker = threading.Thread(target=lambda: (live.revoke(), revoked.set()))
            worker.start()
            assert not revoked.wait(0.02)
        worker.join(timeout=5)
        assert revoked.is_set()


def test_production_provider_rejects_unprotected_descriptor_and_symlink(tmp_path):
    path = tmp_path / "qualification.json"
    path.write_text('{"schema_version":1,"stopped":true}')
    path.chmod(0o600)
    with pytest.raises(OperationError):
        CgroupFenceProvider(path, identity_digest=IDENTITY)
    link = tmp_path / "qualification-link.json"
    link.symlink_to(path)
    with pytest.raises(OperationError):
        CgroupFenceProvider(link, identity_digest=IDENTITY)
    assert path.read_text() == '{"schema_version":1,"stopped":true}'


class HeldStartup:
    def __init__(self, path, descriptor):
        self.path, self.descriptor = path, descriptor
        info = os.fstat(descriptor)
        self.device, self.inode = info.st_dev, info.st_ino
        self.active = True

    def validate(self):
        if not self.active:
            raise OperationError(
                code="HFAPI023", status_code=503, message="expired fixture startup"
            )


def test_borrowed_startup_requires_actual_original_flock_and_keeps_original_held(tmp_path):
    locks = interlocks(tmp_path)
    startup = next(lock.path for lock in locks if lock.role == "startup")
    descriptor = os.open(startup, os.O_RDWR)
    try:
        borrowed = HeldStartup(startup, descriptor)
        factory = AuthorityMaintenanceGuard(
            locks, (), qualify=qualification, borrowed_startup=borrowed
        )
        with pytest.raises(OperationError), factory.hold("runtime_start", IDENTITY):
            pytest.fail("an unlocked descriptor cannot become proof by reacquisition")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with factory.hold("runtime_start", IDENTITY) as live:
            assert live.qualification == "owned-process-fixture"
            assert live.profile_digest == "2" * 64
            live.validate()
        contender = os.open(startup, os.O_RDWR)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(contender)
        assert os.fstat(descriptor).st_ino == borrowed.inode
        borrowed.active = False
        with pytest.raises(OperationError), factory.hold("runtime_start", IDENTITY):
            pytest.fail("revoked original lifetime token")
    finally:
        os.close(descriptor)
