"""Real original-peer pidfds and process-group evidence; no host mutation."""

import os
import socket
import sqlite3
import subprocess
import sys
from contextlib import closing, contextmanager

import pytest

from hfcache import job_process
from hfcache.job_process import PeerProcess, observed_process_identity, require_clean_inheritance
from hfcache.job_protocol import JobProtocolError, WorkerIdentity
from tests.unit.test_job_protocol import INSTANCE

_WORKER = """
import json,os,socket,subprocess,sys
from hfcache.job_inheritance import require_clean_inheritance
require_clean_inheritance()
from hfcache.job_process import observed_identity
assert 'sqlite3' not in sys.modules
assert 'hfcache.read_database' not in sys.modules
assert 'hfcache.job_state' not in sys.modules
identity=observed_identity('2'*32)
connection=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
connection.connect(sys.argv[1])
print(identity.model_dump_json(),flush=True)
if len(sys.argv)>2:
 child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'],
 stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True)
 print(child.pid,flush=True)
sys.stdin.readline()
connection.close()
"""


@contextmanager
def _peer(tmp_path):
    path = tmp_path / "peer.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen(1)
        listener.settimeout(5)
        child = subprocess.Popen(
            [sys.executable, "-c", _WORKER, str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
        )
        assert child.stdout is not None
        assert child.stdin is not None
        try:
            connection, _ = listener.accept()
            with connection:
                identity = WorkerIdentity.model_validate_json(child.stdout.readline())
                yield connection, identity, child
        finally:
            if child.poll() is None:
                child.terminate()
            child.communicate(timeout=5)


def test_peer_process_checks_kernel_uid_pid_birth_and_owned_session(tmp_path):
    with _peer(tmp_path) as (connection, identity, child):
        assert identity.pid == child.pid == identity.session_id == identity.process_group
        with pytest.raises(JobProtocolError):
            PeerProcess.from_socket(
                connection, instance_id=INSTANCE, expected_uid=os.geteuid() + 1, advertised=identity
            )
        with pytest.raises(JobProtocolError):
            PeerProcess.from_socket(
                connection,
                instance_id=INSTANCE,
                expected_uid=os.geteuid(),
                advertised=identity.model_copy(update={"start_ticks": identity.start_ticks + 1}),
            )
        with PeerProcess.from_socket(
            connection, instance_id=INSTANCE, expected_uid=os.geteuid(), advertised=identity
        ) as peer:
            peer.check()
            with peer.retain() as retained:
                assert retained.identity == identity
                assert not os.get_inheritable(retained._pidfd)
                assert retained.stop_proof() is None


def test_socket_loss_does_not_prove_stopped_and_original_exit_does(tmp_path):
    with (
        _peer(tmp_path) as (connection, identity, child),
        PeerProcess.from_socket(
            connection, instance_id=INSTANCE, expected_uid=os.geteuid(), advertised=identity
        ) as peer,
    ):
        connection.shutdown(socket.SHUT_RDWR)
        assert peer.stop_proof() is None
        assert child.stdin is not None
        child.stdin.write(b"finish\n")
        child.stdin.flush()
        child.communicate(timeout=5)
        proof = peer.stop_proof()
        assert proof is not None
        assert proof.worker == identity
        assert proof.coverage == "original-process-and-session-group"
        with pytest.raises(JobProtocolError):
            peer.check()


def test_extra_inherited_database_descriptor_refuses_before_any_database_open(tmp_path):
    database = tmp_path / "owned-controller.sqlite"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("BEGIN")
        connection.execute("CREATE TABLE controller_authority (value TEXT)")
        connection.execute(
            "INSERT INTO controller_authority VALUES (?)", ("private-owned-fixture",)
        )
    descriptor = os.open(database, os.O_RDONLY)
    code = """
from hfcache.job_inheritance import require_clean_inheritance
try:
 require_clean_inheritance()
except Exception:
 print('refused unknown inherited descriptor')
 raise SystemExit(20)
raise SystemExit(99)
"""
    try:
        child = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            pass_fds=(descriptor,),
            start_new_session=True,
            timeout=5,
            check=False,
        )
    finally:
        os.close(descriptor)
    assert child.returncode == 20
    assert child.stdout == "refused unknown inherited descriptor\n"
    assert str(database) not in child.stderr


def test_clean_bootstrap_imports_receive_no_sql_modules_or_extra_descriptors():
    code = """
import sys
from hfcache.job_inheritance import require_clean_inheritance
require_clean_inheritance()
from hfcache.job_ipc import JobClient
assert 'sqlite3' not in sys.modules
assert 'hfcache.read_database' not in sys.modules
assert 'hfcache.job_state' not in sys.modules
assert 'hfcache.library_state' not in sys.modules
print('clean private worker imports')
"""
    child = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        start_new_session=True,
        timeout=5,
        check=False,
    )
    assert child.returncode == 0, child.stderr
    assert child.stdout == "clean private worker imports\n"


@pytest.mark.parametrize(
    "child_options",
    ["close_fds=True", "close_fds=True,process_group=0", "close_fds=True,start_new_session=True"],
)
def test_living_session_descendant_blocks_proof_after_original_peer_exits(tmp_path, child_options):
    path = tmp_path / "descendant.sock"
    # The dedicated driver is a subreaper only for its own disposable descendants.
    # It reaps both children so the test leaves no orphan/zombie process behind.
    driver = """
import ctypes,json,os,signal,subprocess,sys
if ctypes.CDLL(None).prctl(36,1,0,0,0)!=0: raise SystemExit(91)
worker=subprocess.Popen([sys.executable,'-c',WORKER,sys.argv[1],'descendant'],
 stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
 start_new_session=True,close_fds=True)
descendant=None
try:
 print(worker.stdout.readline().decode().strip(),flush=True)
 descendant=int(worker.stdout.readline())
 print(descendant,flush=True)
 sys.stdin.readline()
 worker.stdin.write(b'finish\\n');worker.stdin.flush();worker.communicate(timeout=5)
 print('leader gone',flush=True)
 sys.stdin.readline()
 os.kill(descendant,signal.SIGTERM);os.waitpid(descendant,0);descendant=None
 print('descendant gone',flush=True)
 sys.stdin.readline()
finally:
 if worker.poll() is None: worker.terminate();worker.communicate(timeout=5)
 if descendant is not None:
  try: os.kill(descendant,signal.SIGTERM);os.waitpid(descendant,0)
  except ProcessLookupError: pass
""".replace(
        "WORKER",
        repr(_WORKER.replace("close_fds=True)", child_options + ")")),
    )
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen(1)
        listener.settimeout(5)
        process = subprocess.Popen(
            [sys.executable, "-c", driver, str(path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
        )
        assert process.stdout is not None
        assert process.stdin is not None
        try:
            connection, _ = listener.accept()
            with connection:
                identity = WorkerIdentity.model_validate_json(process.stdout.readline())
                assert int(process.stdout.readline()) > 0
                with PeerProcess.from_socket(
                    connection, instance_id=INSTANCE, expected_uid=os.geteuid(), advertised=identity
                ) as peer:
                    process.stdin.write(b"exit leader\n")
                    process.stdin.flush()
                    assert process.stdout.readline() == b"leader gone\n"
                    if child_options.endswith("start_new_session=True"):
                        assert peer.stop_proof() is not None  # Narrow session coverage only.
                    else:
                        assert peer.stop_proof() is None
                        assert job_process.stopped_identity(identity) is None
                    assert peer.original_group_exited() == (child_options != "close_fds=True")
                    process.stdin.write(b"stop descendant\n")
                    process.stdin.flush()
                    assert process.stdout.readline() == b"descendant gone\n"
                    assert peer.stop_proof() is not None
                    assert job_process.stopped_identity(identity) is not None
                    process.stdin.write(b"exit\n")
                    process.stdin.flush()
            stdout, stderr = process.communicate(timeout=5)
            assert process.returncode == 0, (stdout, stderr)
        finally:
            if process.poll() is None:
                process.stdin.close()
                process.stdin = None
                process.communicate(timeout=5)


@pytest.mark.parametrize("allowed", [{0, 1, 2}, frozenset({False}), frozenset({-1})])
def test_descriptor_allowlist_itself_is_strict(allowed):
    with pytest.raises(JobProtocolError):
        require_clean_inheritance(allowed)


def test_controller_identity_observation_does_not_require_changing_its_session():
    identity = observed_process_identity(INSTANCE)
    assert identity.pid == os.getpid()
    assert identity.process_group == os.getpgrp()
    assert identity.session_id == os.getsid(0)
    assert identity.uid == os.geteuid()


@pytest.mark.parametrize("options", [b"rw,hidepid=1", b"rw,hidepid=2", b"rw,hidepid=invisible"])
def test_hidden_proc_view_never_claims_complete_session_absence(monkeypatch, options):
    row = b"1 0 0:1 / /proc rw - proc proc " + options + b"\n"
    monkeypatch.setattr(job_process, "_read", lambda *_args: row)
    assert not job_process._complete_proc_view()


def test_kernel_group_permission_denial_is_unknown_not_absent(monkeypatch):
    def denied(*_args):
        raise PermissionError

    monkeypatch.setattr(job_process.os, "killpg", denied)
    assert not job_process._kernel_group_absent(123)


@pytest.mark.parametrize("mode", ["shared", "exclusive", "unlocked", "released"])
def test_exact_peer_companion_requires_a_live_shared_whole_file_lock(tmp_path, mode):
    path = tmp_path / "companion.sock"
    companion = tmp_path / "companion.intent"
    companion.touch(mode=0o600)
    info = companion.stat()
    code = """
from hfcache.job_inheritance import require_clean_inheritance
require_clean_inheritance()
import fcntl,os,socket,sys
from hfcache.job_process import observed_identity
stream=open(sys.argv[2],'rb')
mode=sys.argv[3]
if mode in {'shared','released'}:fcntl.flock(stream.fileno(),fcntl.LOCK_SH)
if mode=='exclusive':fcntl.flock(stream.fileno(),fcntl.LOCK_EX)
if mode=='released':fcntl.flock(stream.fileno(),fcntl.LOCK_UN)
connection=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
connection.connect(sys.argv[1])
print(observed_identity('2'*32).model_dump_json(),flush=True)
sys.stdin.readline()
stream.close();connection.close()
"""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen(1)
        listener.settimeout(5)
        process = subprocess.Popen(
            [sys.executable, "-c", code, str(path), str(companion), mode],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
        )
        assert process.stdout is not None
        try:
            connection, _ = listener.accept()
            with connection:
                identity = WorkerIdentity.model_validate_json(process.stdout.readline())
                with PeerProcess.from_socket(
                    connection, instance_id=INSTANCE, expected_uid=os.geteuid(), advertised=identity
                ) as peer:
                    if mode == "shared":
                        peer.require_companion(info.st_dev, info.st_ino)
                        with pytest.raises(JobProtocolError):
                            peer.require_companion(info.st_dev, info.st_ino + 1)
                    else:
                        with pytest.raises(JobProtocolError):
                            peer.require_companion(info.st_dev, info.st_ino)
        finally:
            if process.poll() is None:
                process.terminate()
            process.communicate(timeout=5)
