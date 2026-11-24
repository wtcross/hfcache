"""The original API keeps its flock while the actual offline observer inspects managed media."""

import fcntl
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import nullcontext
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import locking
from hfcache.job_ipc import receive_message
from hfcache.job_process import PeerProcess, observed_identity, observed_process_identity
from hfcache.job_protocol import JobProtocolError, decode_message
from hfcache.job_target_recovery import (
    GrantWitness,
    ObservedRecoveryOrigin,
    RecoveryGrant,
    RecoveryGrantReference,
    RecoveryHello,
    RemoteInspection,
    WorkerUnitPin,
    grant_name,
)
from tests.unit.test_job_recovery import _fence

if TYPE_CHECKING:
    from hfcache.authority_fencing import TransitionGuard


def assert_replacement_qualification(controller, job, peer, tmp_path, monkeypatch):
    # A real stopped-decision row must continue joining its original protected
    # profile even when the still-running controller can authenticate a new peer.
    body = controller._query("SELECT proof_json FROM job_recovery_records WHERE job_id=?", (job,))[
        0
    ][0]
    reference = RecoveryGrantReference.model_validate(json.loads(body)["stopped_target_grant"])
    assert reference.qualification_digest == "a" * 64
    checked = []
    profile = SimpleNamespace(qualification_digest=reference.qualification_digest)

    def witness(_native, attempt, _path, _original, *, observer_pid, observer_start):
        assert (observer_pid, observer_start) == (
            reference.observer_pid,
            reference.observer_start_ticks,
        )
        old = controller._attempt(attempt)
        return SimpleNamespace(
            digest=reference.sha256,
            provider=profile,
            grant=SimpleNamespace(execution_id=old["execution_id"]),
            replacement=lambda current: checked.append(current.identity) is None,
        )

    monkeypatch.setattr(controller, "_target_owner_current", lambda: True)
    monkeypatch.setattr(controller, "recovery_qualification", tmp_path / "qualification")
    monkeypatch.setattr("hfcache.job_target_recovery.GrantWitness", witness)
    assert controller._recovery_allowed(job, peer=peer)
    profile.qualification_digest = "c" * 64
    assert not controller._recovery_allowed(job, peer=peer)
    assert checked == [peer.identity]


def test_original_unit_rename_is_not_retirement(tmp_path):
    path = tmp_path / "worker.service"
    path.mkdir()
    (path / "cgroup.events").touch()
    pin = WorkerUnitPin.__new__(WorkerUnitPin)
    pin.fd = os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    info = os.fstat(pin.fd)
    pin.origin = cast(
        "ObservedRecoveryOrigin",
        SimpleNamespace(
            worker_cgroup=str(path),
            worker_cgroup_device=info.st_dev,
            worker_cgroup_inode=info.st_ino,
        ),
    )
    try:
        moved = path.with_name("worker.service (deleted)")
        path.rename(moved)
        with pytest.raises(JobProtocolError):
            pin.require_retired()
        moved.rename(path)
        (path / "cgroup.events").unlink()
        path.rmdir()
        pin.require_retired()
    finally:
        pin.close()


def recover_with_observer(controller, fixture, tmp_path, lease, worker):
    """Only the deployment's root/cgroup/NFS enrollment is synthetic in the owned process test."""
    config = controller.jobs.library.bootstrap
    config_path = tmp_path / "observer.toml"
    config_path.write_text(
        "schema_version=1\n[storage]\narchive_root="
        + json.dumps(str(config.storage.archive_root))
        + "\narchive_id="
        + json.dumps(config.storage.archive_id)
        + "\n"
    )
    path = tmp_path / "observe.sock"
    manifest = tmp_path / "observer.json"
    policy_file = tmp_path / "policy.json"
    manifest.write_text(
        json.dumps(
            {
                "target": fixture,
                "controller": controller.binding.controller_id,
                "marker": str(tmp_path / "authority.json"),
                "policy_file": str(policy_file),
                "lock_directory": str(locking.LOCK_DIRECTORY),
            }
        )
    )
    issuer = observed_process_identity(lease.scope.execution_id)
    lock = locking.lock_path()
    with (
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener,
        lock.open("rb") as held,
    ):
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen(1)
        listener.settimeout(10)
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        owner = locking.borrow_exclusive_lock(lock, held.fileno(), validity=nullcontext)
        with subprocess.Popen(
            [
                sys.executable,
                "-m",
                "tests.fixtures.target_recovery_observer",
                str(manifest),
                "--attempt",
                lease.scope.attempt_id,
                "--config",
                str(config_path),
                "--storage-policy",
                str(policy_file),
                "--controller-socket",
                str(path),
                "--lock-directory",
                str(lock.parent),
            ],
            start_new_session=True,
        ) as runner:
            try:
                observer = observed_identity("f" * 32, runner.pid)
                grant = RecoveryGrant(
                    schema_version=1,
                    selection_digest="b" * 64,
                    execution_id=lease.scope.execution_id,
                    attempt_id=lease.scope.attempt_id,
                    boot_id=issuer.boot_id,
                    controller_pid=issuer.pid,
                    controller_start_ticks=issuer.start_ticks,
                    worker_pid=worker.pid,
                    worker_start_ticks=worker.start_ticks,
                    worker_cgroup="/owned/retired",
                    worker_cgroup_device=1,
                    worker_cgroup_inode=2,
                    observer_pid=observer.pid,
                    observer_start_ticks=observer.start_ticks,
                    observer_cgroup="/owned/observer",
                    observer_cgroup_device=1,
                    observer_cgroup_inode=3,
                )
                body = grant.model_dump_json().encode()
                file = tmp_path / grant_name(
                    lease.scope.attempt_id, runner.pid, observer.start_ticks
                )
                file.write_bytes(body)
                file.chmod(0o440)
                witness = cast(
                    "GrantWitness",
                    SimpleNamespace(
                        grant=grant,
                        digest=hashlib.sha256(body).hexdigest(),
                        provider=SimpleNamespace(qualification_digest="a" * 64),
                        worker=worker,
                        observer_group=tmp_path / "closed-observer",
                        observer=lambda _: None,
                        fence=lambda: _fence(worker),
                    ),
                )
                transition = cast("TransitionGuard", SimpleNamespace(validate=owner.revalidate))
                with listener.accept()[0] as channel, owner.hold(lock):
                    hello = decode_message(
                        RecoveryHello,
                        receive_message(channel, maximum=4096, deadline=time.monotonic() + 10),
                    )
                    assert hello.attempt_id == grant.attempt_id
                    with PeerProcess.from_socket(
                        channel,
                        instance_id=hello.observer.instance_id,
                        expected_uid=os.geteuid(),
                        advertised=hello.observer,
                    ) as peer:
                        remote = RemoteInspection(
                            channel, peer, witness, transition, owner.revalidate
                        )
                        try:
                            result = controller.recover_stopped(archive_lock=owner, remote=remote)
                            remote.finish(result)
                        finally:
                            remote.join()
                assert runner.wait(timeout=10) == 0
                assert lock.stat().st_ino == os.fstat(held.fileno()).st_ino
                return result
            finally:
                if runner.poll() is None:
                    runner.kill()
