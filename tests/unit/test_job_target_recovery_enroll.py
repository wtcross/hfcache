"""Native enrollment accepts only the registered API peer and retired worker unit (INV-025)."""

import os
import subprocess
import sys
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from hfcache import job_target_recovery_enroll as enroll
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import JobProtocolError, WorkerIdentity
from hfcache.job_target_recovery import ObservedRecoveryOrigin, RecoveryGrant

_ATTEMPT = "a" * 32


@pytest.mark.parametrize("changed", ["none", "controller", "attempt", "worker"])
def test_private_origin_joins_real_socket_peer_and_actual_process_birth(
    tmp_path, monkeypatch, changed
):
    """Use a separate Python process and real SO_PEERPIDFD, independently of the host deployment."""
    endpoint = tmp_path / "writer.sock"
    program = """
import os, socket, sys, time
from hfcache.job_ipc import receive_message, send_message
from hfcache.job_process import observed_identity
from hfcache.job_protocol import decode_message
from hfcache.job_target_recovery import OriginLookup, ObservedRecoveryOrigin

attempt = 'a' * 32
worker = observed_identity('b'*32)
with socket.socket(socket.AF_UNIX) as listener:
    listener.bind(sys.argv[1])
    os.chmod(sys.argv[1], 0o600)
    listener.settimeout(5)
    listener.listen(1)
    print('ready', flush=True)
    conn, _ = listener.accept()
    with conn:
        conn.settimeout(5)
        if sys.argv[2] != 'controller':
            req = decode_message(OriginLookup, receive_message(conn, deadline=time.monotonic()+5))
            assert req.attempt_id == attempt
            send_message(conn, ObservedRecoveryOrigin(schema_version=1, execution_id='c'*32,
                attempt_id=attempt if sys.argv[2]!='attempt' else 'd'*32,
                boot_id=worker.boot_id, selection_digest='e'*64, controller_pid=os.getpid(),
                controller_start_ticks=worker.start_ticks, worker=worker,
                worker_pid=worker.pid,
                worker_start_ticks=worker.start_ticks+(sys.argv[2]=='worker'),
                worker_cgroup='/sys/fs/cgroup/original.slice/writer.service',
                worker_cgroup_device=9,worker_cgroup_inode=11,qualification_digest='f'*64))
            conn.recv(1)
"""
    # Overlayfs in a CI checkout isn't part of the installed native local-mount profile.
    monkeypatch.setattr(enroll, "_local", lambda _path: None)
    with subprocess.Popen(
        [sys.executable, "-c", program, str(endpoint), changed],
        stdout=subprocess.PIPE,
        start_new_session=True,
        text=True,
    ) as source:
        assert source.stdout is not None
        assert source.stdout.readline().strip() == "ready"
        pid = os.getpid() if changed == "controller" else source.pid
        controller = enroll.UnitBirth(observed_process_identity(_ATTEMPT, pid), "/unused", 1, 1)
        if changed == "none":
            reply = enroll._origin(endpoint, controller, _ATTEMPT, os.getegid())
            assert reply.worker.pid == source.pid
            assert reply.execution_id == "c" * 32
        else:
            with pytest.raises(JobProtocolError):
                enroll._origin(endpoint, controller, _ATTEMPT, os.getegid())
        assert source.wait(timeout=10) == 0


def test_retirement_refuses_same_empty_inode_and_allows_recreated_unit(tmp_path, monkeypatch):
    cohort = tmp_path / "worker.slice"
    cohort.mkdir()
    worker = cohort / "worker.service"
    worker.mkdir()
    old = worker.stat()
    monkeypatch.setattr(enroll, "nondelegated_group", lambda path: path.stat())
    with pytest.raises(JobProtocolError):
        enroll._retired(cohort, worker, old.st_dev, old.st_ino)
    # The selected API keeps this actual original directory inode pinned across retirement.
    pin = os.open(worker, os.O_DIRECTORY)
    try:
        worker.rmdir()
        enroll._retired(cohort, worker, old.st_dev, old.st_ino)
        worker.mkdir()
        assert worker.stat().st_ino != old.st_ino
        enroll._retired(cohort, worker, old.st_dev, old.st_ino)
    finally:
        os.close(pin)


def test_enroll_command_refuses_unvalidated_attempt_before_opening_or_publishing(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "hfcache.job_target_recovery_enroll",
            "authorize",
            "--bootstrap",
            str(tmp_path / "bootstrap"),
            "--attempt",
            "../attempt",
            "--observer-unit",
            "observer.service",
            "--qualification",
            str(tmp_path / "qualification"),
            "--controller-socket",
            str(tmp_path / "writer.sock"),
        ],
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 20
    assert result.stderr == b"Native job recovery enrollment refused.\n"
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("changed_origin", [False, True])
def test_authorize_joins_both_live_lookups_before_issuing_observer_specific_grant(
    tmp_path, monkeypatch, changed_origin
):
    """Exercise the packaged entry with owned role observations and no system manager."""
    controller = observed_process_identity(_ATTEMPT)
    observer = controller.model_copy(update={"pid": controller.pid + 1, "start_ticks": 276})
    worker = WorkerIdentity.model_validate(
        {**controller.model_dump(), "pid": 261, "process_group": 261, "session_id": 261}
    )
    settings = SimpleNamespace(
        selection_digest="4" * 64, service_gid=55, authority_marker=tmp_path / "marker.json"
    )
    origin = ObservedRecoveryOrigin(
        schema_version=1,
        execution_id="3" * 32,
        attempt_id=_ATTEMPT,
        boot_id=controller.boot_id,
        selection_digest=settings.selection_digest,
        controller_pid=controller.pid,
        controller_start_ticks=controller.start_ticks,
        worker_pid=worker.pid,
        worker_start_ticks=worker.start_ticks,
        worker=worker,
        qualification_digest="d" * 64,
        worker_cgroup="/sys/fs/cgroup/worker.slice/retired.service",
        worker_cgroup_device=9,
        worker_cgroup_inode=13,
    )
    observations = []

    @contextmanager
    def subject(unit, role, attempt):
        assert attempt == _ATTEMPT
        with_identity = controller if role == "controller" else observer
        yield (
            enroll.UnitBirth(with_identity, "/sys/fs/cgroup/" + unit, 9, 201),
            lambda: observations.append(role),
        )

    joined = SimpleNamespace(
        controller="api.service",
        observe=subject,
        observer=lambda unit, attempt: subject(unit, "observer", attempt),
        validate=lambda: observations.append("profile"),
        provider=SimpleNamespace(cohort_path=tmp_path),
        qualification_digest="d" * 64,
    )

    def read_origin(*_args):
        observations.append("lookup")
        if changed_origin and observations.count("lookup") == 2:
            return origin.model_copy(update={"execution_id": "5" * 32})
        return origin

    def publish(path, body, gid, validate):
        assert gid == settings.service_gid
        validate()
        with path.open("xb") as stream:
            stream.write(body)

    monkeypatch.setattr(
        enroll, "ProtectedProviderBootstrap", lambda _path: SimpleNamespace(settings=settings)
    )
    monkeypatch.setattr(enroll, "Enrollment", lambda *_args: joined)
    monkeypatch.setattr(enroll, "_origin", read_origin)
    monkeypatch.setattr(enroll, "_retired", lambda *_args: observations.append("retired"))
    monkeypatch.setattr(enroll, "stopped_identity", lambda pid: pid == worker)
    monkeypatch.setattr(enroll, "_publish", publish)
    outcome = enroll.main(
        [
            "authorize",
            "--attempt",
            _ATTEMPT,
            "--observer-unit",
            "inspect.service",
            "--qualification",
            str(tmp_path / "profile"),
            "--controller-socket",
            str(tmp_path / "writer.sock"),
        ]
    )
    assert observations == ["lookup", "profile", "retired", "controller", "observer", "lookup"]
    if changed_origin:
        assert outcome == 20
        assert list(tmp_path.iterdir()) == []
    else:
        assert outcome == 0
        output = tmp_path / f"job-recovery-{_ATTEMPT}-{observer.pid}-{observer.start_ticks}.json"
        grant = RecoveryGrant.model_validate_json(output.read_bytes())
        assert grant.execution_id == origin.execution_id
        assert grant.observer_cgroup_inode == 201
        assert grant.worker_cgroup_inode == origin.worker_cgroup_inode
