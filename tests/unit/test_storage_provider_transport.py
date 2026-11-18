"""Real local sockets/process credentials; no installed broker/NFS qualification."""

import base64
import errno
import json
import os
import select
import selectors
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from hfcache import storage_provider_bootstrap as bootstrap_module
from hfcache import storage_provider_owner_registration as registration
from hfcache import storage_provider_transport as ipc
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from hfcache.storage_provider_protocol import (
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
)
from tests.fixtures import examples

CHILD = r"""
import array,base64,ctypes,json,os,socket,struct,sys,threading,select
libc=ctypes.CDLL(None,use_errno=True)
if libc.prctl(38,1,0,0,0): raise SystemExit(70)
print('READY',flush=True)
command=json.loads(sys.stdin.readline())
frame=base64.b64decode(command['frame'])
if command['mode'].startswith('session'):
 sys.path.insert(0,sys.argv[2])
 import hfcache
 hfcache.__path__.append(sys.argv[3])
 from hfcache import storage_provider_transport as ipc
 endpoint=ipc._Endpoint(__import__('pathlib').Path(sys.argv[1]),owner=os.getuid(),gid=os.getgid())
 deadline=0.1 if command['mode']=='session-timeout' else 2
 session=ipc.ProviderBrokerSession(endpoint,server_uid=os.getuid(),timeout=deadline)
 if command['mode']=='session-fork':
  entered,release=threading.Event(),threading.Event()
  def hold():
   with session._mutex:entered.set();release.wait(3)
  t=threading.Thread(target=hold);t.start();assert entered.wait(2)
  r,w=os.pipe();pid=os.fork()
  if not pid:
   try:
    with session.borrow_server():pass
   except ipc.ProviderTransportError:os.write(w,b'R');os._exit(0)
   os._exit(2)
  try:
   assert select.select([r],[],[],2)[0]
   assert os.read(r,1)==b'R' and os.waitpid(pid,0)[1]==0
  finally:release.set();t.join(2);session.close();os.close(r);os.close(w)
  print('FORK-REFUSED',flush=True);raise SystemExit(0)
 try:
  try:
   if command['mode']=='session-execution':
    intake=ipc.decode_execution_intake(frame)
    result=session.exchange_execution(intake.message,intake.context)
   elif command['mode']=='session-committed-execution':
    result=session.exchange_committed_execution(frame)
   elif command['mode']=='session-replace':
    from hfcache import storage_provider_inventory_codec as codec
    intake=ipc.decode_execution_intake(frame)
    first=session.exchange_execution(intake.message,intake.context)
    print(base64.b64encode(ipc.encode_reply(first)).decode(),flush=True)
    value=json.loads(intake.context.canonical_bytes)
    value['owners'][0]['identity']['evidence_digest']='c'*64
    changed=codec.decode_execution_context(codec.encode_execution_context(value))
    result=session.exchange_execution(intake.message,changed)
   else:result=session.exchange(ipc.decode_request(frame))
   print(base64.b64encode(ipc.encode_reply(result)).decode(),flush=True)
  except (OSError,ValueError):
   try:
    with session.borrow_server():print('UNSAFE',flush=True)
   except ipc.ProviderTransportError:print('POISONED',flush=True)
 finally:session.close()
 raise SystemExit(0)
s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
s.settimeout(3)
s.connect(sys.argv[1])
if command['mode']=='split-inherited':
 s.sendall(frame[:4]);frame=frame[4:]
if command['mode'] in {'inherited','split-inherited'}:
 p=os.fork()
 if p:
  os.waitpid(p,0)
  s.close()
  print('DONE',flush=True)
  raise SystemExit(0)
if command['mode']=='slow':
 s.sendall(frame[:1])
elif command['mode']=='rights':
 fd=os.open('/dev/null',os.O_RDONLY)
 try:s.sendmsg([frame],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',[fd]))])
 finally:os.close(fd)
else:s.sendall(frame)
try:
 header=s.recv(4)
 if not header: print('CLOSED',flush=True)
 else:
  while len(header)<4:header+=s.recv(4-len(header))
  n=struct.unpack('!I',header)[0];body=b''
  while len(body)<n:
   part=s.recv(n-len(body))
   if not part:raise EOFError()
   body+=part
  print(base64.b64encode(header+body).decode(),flush=True)
except (OSError,EOFError): print('CLOSED',flush=True)
finally:s.close()
"""


def message(command="observe"):
    request = examples.storage_provider_request()
    return decode_request(
        encode_request(
            {
                "schema_version": 1,
                "controller_id": examples.ARCHIVE_ID,
                "operation_id": request.operation_id,
                "owner_id": "2" * 32,
                "request_digest": request.digest,
                "command": command,
                **({"request": request.model_dump(mode="json")} if command == "execute" else {}),
            }
        )
    )


def reply(value):
    return decode_reply(
        encode_reply(
            {
                "schema_version": 1,
                "controller_id": value.controller_id,
                "operation_id": value.operation_id,
                "owner_id": value.owner_id,
                "request_digest": value.request_digest,
                "command": value.command,
                "phase": "running",
                "observed_at": "2026-11-16T12:00:00.000001Z",
            }
        )
    )


def line(process):
    assert select.select([process.stdout], [], [], 5)[0], "Owned IPC child failed to respond"
    return process.stdout.readline().decode().strip()


@pytest.fixture
def local_endpoint():
    # Unix path length is fixed by the kernel; do not shorten project basetemps
    # or replace real socket checks with a mocked transport.
    with tempfile.TemporaryDirectory(prefix="hfstg3-ipc-", dir="/tmp") as temporary:
        yield Path(temporary) / "provider.sock"


def _assert_native_stream_refuses_missing_pidfd(client, owner, monkeypatch):
    native_option = socket.socket.getsockopt

    def kernel_without_pidfd(channel, level, option, *args):
        if (level, option) == (socket.SOL_SOCKET, ipc._SO_PEERPIDFD):
            message = "owned test substitute for absent socket pidfd support"
            raise OSError(errno.ENOPROTOOPT, message)
        return native_option(channel, level, option, *args)

    with monkeypatch.context() as unsupported:
        unsupported.setattr(socket.socket, "getsockopt", kernel_without_pidfd)
        with pytest.raises(ipc.ProviderTransportError, match="native-peer-pidfd-unavailable"):
            client.session(timeout=2, _native_registration=owner)


def test_registered_native_stream_uses_actual_socket_pidfd_without_numeric_proc(
    local_endpoint, monkeypatch
):
    endpoint = local_endpoint
    endpoint.parent.chmod(0o750)
    registration_path = endpoint.with_name("owner-registration.sock")
    native_endpoint, native_credentials = ipc._Endpoint, ipc._credentials

    def local_path(path, *, owner, gid, _client=None):
        assert owner == 0
        return native_endpoint(path, owner=os.getuid(), gid=gid, _client=_client)

    def owned_credentials(channel):
        pid, uid, gid = native_credentials(channel)
        assert uid == os.getuid()
        return pid, 0, gid  # Only the installed Root UID role is substituted.

    def forbidden(*_args, **_kwargs):
        pytest.fail("registered native stream must not read cross-UID /proc or reopen a PID")

    monkeypatch.setattr(ipc, "_Endpoint", local_path)
    monkeypatch.setattr(registration, "_Endpoint", local_path)
    monkeypatch.setattr(ipc, "_credentials", owned_credentials)
    monkeypatch.setattr(ipc, "_start", forbidden)
    monkeypatch.setattr(ipc._ClientPin, "open_pidfd", forbidden)
    source = """import os, socket, sys
with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as registration:
 with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
  for listener, name in zip((registration, stream), sys.argv[1:], strict=True):
   listener.bind(name)
   os.chmod(name, 0o660)
   listener.listen(1)
  print('READY', flush=True)
  sys.stdin.readline()
"""
    with subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", source, str(registration_path), str(endpoint)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as child:
        assert child.stdin is not None
        assert child.stdout is not None
        assert child.stdout.readline() == "READY\n"
        owner = object.__new__(registration.ProviderOwnerRegistrationSession)
        owner._connect_registration(registration_path, timeout=2, bind_socket_peer=True)
        try:
            client = ipc.ProviderBrokerClient(endpoint)
            with pytest.raises(ipc.ProviderTransportError):
                client.session(timeout=2, _native_registration=owner)
            owner._offered = True
            owner._offered_packet = registration.ProviderOwnerRegistration(
                ProviderInventoryScope(examples.ARCHIVE_ID, "a" * 64, "b" * 64), examples.ARCHIVE_ID
            )
            wrong = ipc.ProviderBrokerClient(endpoint.with_name("other.sock"))
            with pytest.raises(ipc.ProviderTransportError):
                wrong.session(timeout=2, _native_registration=owner)
            session = client.session(timeout=2, _native_registration=owner)
            try:
                with owner.borrow_server() as (before, _), session.borrow_server() as (after, pin):
                    assert before == after == (child.pid, 0, os.getgid())
                    assert f"Pid:\t{child.pid}\n" in Path(f"/proc/self/fdinfo/{pin}").read_text()
                    assert session._start is None
                _assert_native_stream_refuses_missing_pidfd(client, owner, monkeypatch)
                child.stdin.write("exit\n")
                child.stdin.flush()
                assert child.wait(timeout=3) == 0
                with (
                    pytest.raises(ipc.ProviderTransportError, match="transport-peer-exited"),
                    session.borrow_server(),
                ):
                    pytest.fail("retired stream peer was borrowed")
            finally:
                session.close()
        finally:
            owner.close()


def peer(process):
    uid, gid, groups, cgroup, namespaces = ipc._process(process.pid)
    label = (Path("/proc") / str(process.pid) / "attr/current").read_bytes().strip().rstrip(b"\0")
    return ipc.ProtectedProviderPeer(
        "native",
        "a" * 64,
        examples.ARCHIVE_ID,
        "b" * 64,
        uid,
        gid,
        process.pid,
        ipc._start(process.pid),
        cgroup,
        namespaces,
        groups,
        label,
    )


def child(endpoint):
    process = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            CHILD,
            str(endpoint),
            str(Path(ipc.__file__).parents[1]),
            str(Path(bootstrap_module.__file__).parent),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
        start_new_session=True,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
    )
    if line(process) != "READY":
        process.wait(timeout=5)
        assert process.stderr is not None
        reason = process.stderr.read().decode()
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        pytest.fail(reason)
    return process


def send(process, *, mode="normal", frame=None):
    process.stdin.write(
        json.dumps(
            {
                "mode": mode,
                "frame": base64.b64encode(
                    encode_request(message()) if frame is None else frame
                ).decode(),
            }
        ).encode()
        + b"\n"
    )
    process.stdin.flush()


def finish(process):
    try:
        process.wait(timeout=5)
        assert process.returncode == 0, process.stderr.read().decode()
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            stream.close()


def _stop_child(process):
    try:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()


@pytest.mark.parametrize(
    "mode", ["normal", "session", "inherited", "rights", "slow", "oversized", "invalid"]
)
def test_real_sender_credentials_frames_and_deadlines(local_endpoint, mode):
    process = child(local_endpoint)
    observed = []
    expected = peer(process)
    loop = ipc._BrokerLoop(
        ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
        (expected,),
        lambda _message: None,
        lambda value, caller: observed.append(caller.pid) or reply(value),
        timeout=0.3,
    )
    try:
        raw = None
        if mode == "oversized":
            raw = (ipc.MAX_EXECUTION_INTAKE_BYTES + 1).to_bytes(4, "big")
        elif mode == "invalid":
            raw = b"\x00\x00\x00\x02{}"
        send(process, mode=mode, frame=raw)
        result = line(process)
        if mode in {"normal", "session"}:
            assert decode_reply(base64.b64decode(result)) == reply(message())
            assert observed == [process.pid]
        else:
            assert result in {"CLOSED", "DONE"}
            assert observed == []
        finish(process)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        loop.close(timeout=3)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()
    assert not local_endpoint.exists()


@pytest.mark.parametrize("mode", ["normal", "session-timeout"])
def test_disconnected_request_never_cancels_dispatched_work(local_endpoint, mode):
    process = child(local_endpoint)
    entered, release, completed = threading.Event(), threading.Event(), threading.Event()

    def dispatch(value, _caller):
        entered.set()
        release.wait(5)
        completed.set()
        return reply(value)

    loop = None
    try:
        expected = peer(process)
        loop = ipc._BrokerLoop(
            ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
            (expected,),
            lambda _message: None,
            dispatch,
            timeout=0.2,
        )
        send(process, mode=mode)
        assert entered.wait(3)
        assert line(process) == ("POISONED" if mode == "session-timeout" else "CLOSED")
        finish(process)
        with pytest.raises(ipc.ProviderTransportError, match="transport-busy"):
            loop.close(timeout=0.1)
        assert not completed.is_set()
    finally:
        release.set()
        try:
            if loop is not None:
                loop.close(timeout=3)
        finally:
            _stop_child(process)
    assert completed.is_set()


def test_closed_peer_pin_cannot_close_reused_descriptor(tmp_path):
    descriptor = os.pidfd_open(os.getpid(), 0)
    pin = ipc._PeerPin(cast("ipc.ProtectedProviderPeer", SimpleNamespace()), descriptor)
    pin.close()
    path = tmp_path / "reused"
    canary = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        assert canary == descriptor
        pin.close()
        assert os.fstat(canary).st_ino == path.stat().st_ino
        with pytest.raises(ipc.ProviderTransportError, match="transport-expired"):
            pin.validate()
        with pytest.raises(ipc.ProviderTransportError, match="transport-expired"):
            pin.clone()
    finally:
        os.close(canary)


def test_duplicate_drop_keeps_byte_accounting_and_unrelated_reused_fd(tmp_path):
    channel, other = socket.socketpair()
    descriptor = os.pidfd_open(os.getpid(), 0)
    pin = ipc._PeerPin(cast("ipc.ProtectedProviderPeer", SimpleNamespace()), descriptor)
    connection = ipc._Connection(
        1, channel, pin, time.monotonic() + 1, time.monotonic(), reserved=9
    )
    loop = object.__new__(ipc._BrokerLoop)
    loop._connections, loop._reserved = {1: connection}, 9
    loop._selector = selectors.DefaultSelector()
    loop._selector.register(channel, selectors.EVENT_READ)
    canary = -1
    try:
        loop._drop(connection)
        canary = os.open(tmp_path / "canary", os.O_CREAT | os.O_RDWR, 0o600)
        loop._drop(connection)
        assert loop._reserved == 0
        assert connection.reserved == 0
        assert os.fstat(canary).st_ino == (tmp_path / "canary").stat().st_ino
    finally:
        if canary >= 0:
            os.close(canary)
        channel.close()
        other.close()
        pin.close()
        loop._selector.close()


def test_endpoint_collision_retains_foreign_socket_without_descriptor_leak(local_endpoint):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as foreign:
        foreign.bind(str(local_endpoint))
        original = local_endpoint.stat()
        before = len(tuple(Path("/proc/self/fd").iterdir()))
        endpoint = ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid())
        with pytest.raises(OSError, match="Address already in use"):
            endpoint.bind()
        endpoint.close()
        assert len(tuple(Path("/proc/self/fd").iterdir())) == before
        assert (local_endpoint.stat().st_dev, local_endpoint.stat().st_ino) == (
            original.st_dev,
            original.st_ino,
        )


def test_public_server_refuses_unprotected_bootstrap_before_creating_endpoint(local_endpoint):
    with pytest.raises(ipc.ProviderTransportError):
        ipc.ProviderBrokerServer(
            cast("ipc.ProtectedProviderBootstrap", SimpleNamespace()),
            (),
            lambda *_args: reply(message()),
        )
    assert not local_endpoint.exists()


def test_failure_timestamp_retains_actual_microseconds():
    before = time.time()
    result = decode_reply(ipc._failure(message(), "uncertain", "HFMNT010"))
    assert result.observed_at.endswith("Z")
    assert len(result.observed_at.rsplit(".", 1)[1]) == 7
    after = time.time()
    observed = (
        datetime.strptime(result.observed_at, "%Y-%m-%dT%H:%M:%S.%fZ")
        .replace(tzinfo=UTC)
        .timestamp()
    )
    assert before - 0.000001 <= observed <= after + 0.000001


def test_actual_connected_client_fork_refuses_before_inherited_mutex(local_endpoint):
    process = child(local_endpoint)
    observed = []
    loop = None
    try:
        expected = peer(process)
        loop = ipc._BrokerLoop(
            ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
            (expected,),
            lambda _message: None,
            lambda value, _caller: observed.append(value) or reply(value),
        )
        send(process, mode="session-fork")
        assert line(process) == "FORK-REFUSED"
        finish(process)
        assert not observed
    finally:
        try:
            _stop_child(process)
        finally:
            if loop is not None:
                loop.close(timeout=3)
