"""Actual original Linux FLOCK/OFD custody and ordered scope exclusions (decision 184)."""

import fcntl
import os
import subprocess
import sys
import threading
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest

from hfcache.archive_scope import ArchiveScopeOwner
from hfcache.archive_scope_locks import ScopeBusyError, repository_range
from hfcache.authority_fencing import AuthorityMaintenanceGuard
from hfcache.errors import OperationError
from hfcache.identity import RepositoryIdentity
from hfcache.job_protocol import JobProtocolError, TargetAttemptScope
from hfcache.job_target import AttemptTarget
from hfcache.job_target_recovery import WorkerUnitPin
from tests.unit.test_database_authority_fencing import IDENTITY, interlocks, qualification
from tests.unit.test_job_controller import _worker

_EXECUTION = "1" * 32
_ARCHIVE = "00112233-4455-4677-8899-aabbccddeeff"
_REPO = RepositoryIdentity.of("model", "org/one")


def _checked():
    pass


def _scope(target="default", archive=_ARCHIVE):
    return TargetAttemptScope(
        controller_id=_ARCHIVE,
        execution_id=_EXECUTION,
        target_id="default",
        archive_id=_ARCHIVE,
        job_id=uuid4().hex,
        attempt_id=uuid4().hex,
        epoch=1,
        worker_incarnation_id="2" * 32,
        item_ordinal=0,
        target=AttemptTarget(
            target_id=target, archive_id=archive, spec_version=1, snapshot_digest="c" * 64
        ),
    )


def _reserve(owner, repository=_REPO, scope=None):
    return owner.reserve(scope or _scope(), repository, check_target=_checked, check_claim=_checked)


def _state(root):
    return {p.name: (p.stat().st_dev, p.stat().st_ino, p.read_bytes()) for p in root.iterdir()}


@pytest.fixture
def custody(tmp_path):
    files = interlocks(tmp_path)
    before = _state(tmp_path)
    factory = AuthorityMaintenanceGuard(files, (), qualify=qualification)
    with factory.hold("scope_enter", IDENTITY) as guard:
        owner = ArchiveScopeOwner.acquire(guard, execution_id=_EXECUTION, check_drained=_checked)
        with pytest.raises(ScopeBusyError):
            ArchiveScopeOwner.acquire(guard, execution_id=_EXECUTION, check_drained=_checked)
    yield owner, factory
    with factory.with_archive(owner.transition_interlock()).hold("scope_leave", IDENTITY) as guard:
        owner.fallback(guard, check_drained=_checked)
        owner.close(guard, check_drained=_checked)
    assert _state(tmp_path) == before


def _contender(path, offset):
    # A separate interpreter with no inherited authority uses the actual lock syscalls.
    script = """
import fcntl, os, struct, sys
fd = os.open(sys.argv[1], os.O_RDWR)
try:
    offset = int(sys.argv[2])
    if offset < 0:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        fl = struct.pack('@hhqqi0q', fcntl.F_WRLCK, os.SEEK_SET, offset, 1, 0)
        fcntl.fcntl(fd, getattr(fcntl, "F_OFD_SETLK", 37), fl)
except BlockingIOError:
    sys.exit(73)
"""
    return subprocess.run(
        [sys.executable, "-ISBc", script, str(path), str(offset)], check=False
    ).returncode


def test_kernel_conflicts_and_concurrent_repositories(custody):
    owner, _factory = custody
    interlock = owner.transition_interlock()
    one = _reserve(owner)
    allied = _scope().model_copy(update={"epoch": 9})
    with pytest.raises(ScopeBusyError):
        _reserve(owner, RepositoryIdentity.of("model", "ORG/ONE"), allied)
    assert _contender(interlock.path, -1) == 73
    offset = repository_range(one.scope.target, _REPO)
    assert _contender(interlock.path, offset) == 73
    with pytest.raises(ScopeBusyError):
        _reserve(owner, None)
    other = _reserve(owner, RepositoryIdentity.of("dataset", "org/two"))
    separate = _reserve(owner, None, _scope("second", str(uuid4())))
    with pytest.raises(ScopeBusyError):
        _reserve(owner, _REPO, separate.scope.model_copy(update={"attempt_id": uuid4().hex}))
    for grant in (one, other, separate):
        grant.issue()
    with one.target_commit(), pytest.raises(ScopeBusyError), other.target_commit():
        pytest.fail("overlapping target commits")
    with other.target_commit():
        pass
    one.retire(_checked)
    assert _contender(interlock.path, offset) == 0
    assert _contender(interlock.path, -1) == 73
    other.retire(_checked)
    separate.retire(_checked)


def test_stopped_inspection_keeps_the_repository_range_and_requires_original_retirement(
    custody, tmp_path_factory, monkeypatch
):
    owner, _factory = custody
    scratch = tmp_path_factory.mktemp("retired-slot")
    path = scratch / "unit"
    path.mkdir()
    companion = scratch / "companion"
    companion.touch(mode=0o600)
    original = object.__new__(WorkerUnitPin)
    original.fd = os.open(path, os.O_PATH | os.O_DIRECTORY)

    # The source fixture supplies the manager's live cgroup projection.
    # Exit, deletion of the pinned directory, pidfds and archive ranges are real.
    def observed(pin, peer):
        peer.check()
        assert os.path.samestat(os.fstat(pin.fd), path.stat())

    monkeypatch.setattr(WorkerUnitPin, "require_live", observed)
    try:
        with _worker(companion) as (child, peer):
            scope = _scope().model_copy(update={"worker_incarnation_id": peer.identity.instance_id})
            stamp = os.fstat(original.fd)
            original.origin = cast(
                "Any",
                SimpleNamespace(
                    worker=peer.identity,
                    attempt_id=scope.attempt_id,
                    execution_id=scope.execution_id,
                    selection_digest=owner.identity.selection_digest,
                    controller_pid=os.getpid(),
                    controller_start_ticks=owner.identity.process.start_ticks,
                    worker_cgroup=str(path),
                    worker_cgroup_device=stamp.st_dev,
                    worker_cgroup_inode=stamp.st_ino,
                ),
            )
            grant = _reserve(owner, scope=scope)
            grant.attach_producer(peer, original)
            grant.issue()
            with pytest.raises(OperationError), grant.inspect_stopped_producer(peer, original):
                pytest.fail("live original was observed as retired")
            child.terminate()
            child.wait(timeout=10)
            with pytest.raises(JobProtocolError), grant.inspect_stopped_producer(peer, original):
                pytest.fail("the original directory still exists")
            path.rmdir()
            path.mkdir()
            second = _reserve(owner, RepositoryIdentity.of("dataset", "org/other"))
            second.issue()
            offset = repository_range(scope.target, _REPO)
            with grant.inspect_stopped_producer(peer, original) as check:
                check()
                with pytest.raises(OperationError), grant.inspect_stopped_producer(peer, original):
                    pytest.fail("two observers entered one reservation")
                assert _contender(owner.transition_interlock().path, offset) == 73
                second.retire(_checked)
                assert _contender(owner.transition_interlock().path, offset) == 73
            with pytest.raises(OperationError):
                check()
            grant.retire(_checked)
            assert _contender(owner.transition_interlock().path, offset) == 0
    finally:
        original.close()


def test_legacy_before_transition_and_same_description_fallback(tmp_path):
    files = interlocks(tmp_path)
    factory = AuthorityMaintenanceGuard(files, (), qualify=qualification)
    path = next(row.path for row in files if row.role == "archive")
    with path.open("rb") as legacy:
        fcntl.flock(legacy, fcntl.LOCK_EX)
        with pytest.raises(OperationError), factory.hold("scope_enter", IDENTITY):
            pytest.fail("legacy still owns original")
    with factory.hold("scope_enter", IDENTITY) as first:
        owner = ArchiveScopeOwner.acquire(first, execution_id=_EXECUTION, check_drained=_checked)
    with pytest.raises(OperationError), factory.hold("scope_leave", IDENTITY):
        pytest.fail("reopening the original cannot regain the same OFD")
    alias = owner.transition_interlock()
    with factory.with_archive(alias).hold("scope_leave", IDENTITY) as last:
        owner.fallback(last, check_drained=_checked)
        with pytest.raises(OperationError):
            _reserve(owner)
        assert _contender(path, -1) == 73
        owner.close(last, check_drained=_checked)
        assert _contender(path, -1) == 73
    assert _contender(path, -1) == 0


def test_uncertain_commit_and_unknown_drain_keep_original_claims(custody):
    owner, factory = custody
    grant = _reserve(owner)
    grant.issue()

    def unknown():
        message = "outcome unknown"
        raise RuntimeError(message)

    with pytest.raises(RuntimeError), grant.target_commit():
        unknown()
    with pytest.raises(OperationError):
        grant.revalidate()
    with pytest.raises(OperationError):
        grant.abandon_unissued(_checked)
    with pytest.raises(RuntimeError):
        grant.retire(unknown)
    assert (
        _contender(owner.transition_interlock().path, repository_range(grant.scope.target, _REPO))
        == 73
    )
    with factory.with_archive(owner.transition_interlock()).hold("scope_leave", IDENTITY) as guard:
        with pytest.raises(OperationError):
            owner.fallback(guard, check_drained=_checked)
        with pytest.raises(OperationError):
            _reserve(owner, RepositoryIdentity.of("model", "org/other"))
    grant.retire(_checked)


def test_pid_and_thread_boundaries_and_definite_rollback(custody):
    owner, _factory = custody
    grant = _reserve(owner)
    results = []
    listener = threading.Thread(
        target=lambda: (grant.revalidate(), results.append(grant.current()))
    )
    listener.start()
    listener.join(5)
    assert results == [True]
    child = os.fork()
    if child == 0:
        try:
            owner.revalidate()
        except OperationError:
            os._exit(int(grant.current()))
        os._exit(2)
    assert os.waitpid(child, 0) == (child, 0)
    assert grant.current()
    grant.abandon_unissued(_checked)
    assert not grant.current()
    with pytest.raises(OperationError):
        grant.issue()
