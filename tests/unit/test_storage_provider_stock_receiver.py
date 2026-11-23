"""Actual stock transport descriptors and refusal tests, independent of installed qualification."""

import array
import contextlib
import fcntl
import hashlib
import json
import multiprocessing
import os
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import host_peer, host_protocol
from hfcache import storage_provider_stock_broker as broker
from hfcache import storage_provider_stock_observer as observer
from hfcache import storage_provider_stock_phase as phase
from hfcache import storage_provider_stock_selection as selection
from hfcache import storage_provider_stock_wire as wire
from hfcache.host_protocol import LivePeer
from hfcache.storage_provider_rootless_phase import RootlessPhaseError
from hfcache.storage_provider_stock_broker import _wait_exit
from hfcache.storage_provider_stock_phase import StockPhaseChannel
from hfcache.storage_provider_stock_wire import StockRegistrationError


@contextlib.contextmanager
def local_channels():
    # The deployment constructor separately requires an enrolled SELinux peer and unit.
    # Exercise real SO_PEERPIDFD/SCM_PIDFD in this unprivileged test process.
    with contextlib.ExitStack() as owners:
        result = []
        for endpoint in socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET):
            channel = object.__new__(wire.StockChannel)
            channel.connection = endpoint
            channel.peer = LivePeer(endpoint)
            wire.configure(endpoint)
            owners.enter_context(channel)
            result.append(channel)
        yield result


def test_private_protocol_keeps_only_the_authenticated_path_descriptor(tmp_path):
    original = tmp_path / "named"
    original.touch()
    descriptor = os.open(original, os.O_PATH | os.O_CLOEXEC)
    try:
        with local_channels() as (sender, receiver):
            sent = {"kind": "selected", "attempt": "a" * 32}
            sender.send(sent, (descriptor,))
            received, (duplicate,) = receiver.receive(rights=1)
            try:
                assert received == sent
                assert duplicate != descriptor
                assert os.path.samestat(os.fstat(descriptor), os.fstat(duplicate))
                assert fcntl.fcntl(duplicate, fcntl.F_GETFL) & os.O_PATH
                assert not os.get_inheritable(duplicate)
            finally:
                os.close(duplicate)
    finally:
        os.close(descriptor)


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "short",
        "extra",
        "wrong-leaf",
        "stale-selection",
        "wrong-batch",
        "wrong-host-lock",
        "missing-identities",
        "wrong-identity",
    ],
)
def test_selected_observer_receives_exact_proc_files_and_closes_every_offer(monkeypatch, fault):
    pid = os.getpid()
    leaves = (
        "stat",
        "status",
        "cgroup",
        "cmdline",
        "uid_map",
        "gid_map",
        "mountinfo",
        "attr/current",
    )
    selection = {"kind": "select", "api_pid": pid, "attempt": "1" * 32}
    monkeypatch.setenv("LISTEN_PID", str(pid))
    monkeypatch.setenv("LISTEN_FDNAMES", "host-locks")
    monkeypatch.setenv("LISTEN_FDS", "1")
    with contextlib.ExitStack() as originals, local_channels() as (sender, receiver):
        sources = []
        for leaf in leaves:
            fd = os.open(Path("/proc", str(pid), leaf), os.O_RDONLY | os.O_CLOEXEC)
            originals.callback(os.close, fd)
            sources.append(fd)
        for batch, originals_in_batch in enumerate((sources[:4], sources[4:])):
            fds = originals_in_batch
            stamps = [[os.fstat(fd).st_dev, os.fstat(fd).st_ino] for fd in fds]
            body = selection | {"kind": "api-proc-files", "batch": batch, "identities": stamps}
            if batch == 1:
                if fault == "short":
                    fds = fds[:-1]
                elif fault == "extra":
                    # Bypass the sender-side maximum to exercise receiver truncation/refusal.
                    receiver_fds = [*fds, fds[0]]
                    sender.connection.sendmsg(
                        [wire.encode({"version": 1, "body": body})],
                        [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", receiver_fds))],
                    )
                    continue
                elif fault == "wrong-leaf":
                    fds = list(reversed(fds))
                elif fault == "stale-selection":
                    body["attempt"] = "2" * 32
                elif fault == "wrong-batch":
                    body["batch"] = True  # JSON true compares equal to integer batch 1
                elif fault == "wrong-identity":
                    stamps[0][1] += 1
                elif fault == "missing-identities":
                    del body["identities"]
            sender.send(body, tuple(fds))
        fd_directory = Path("/proc/self/fd")
        before = set(fd_directory.iterdir())
        locks = os.open("/proc/stat" if fault == "wrong-host-lock" else "/proc/locks", os.O_RDONLY)
        monkeypatch.setattr(observer, "_SYSTEMD_FD_FIRST", locks)
        with contextlib.ExitStack() as received:
            if fault is None:
                stages = []
                inputs = observer._Inputs(pid, received, receiver, selection, stages.append)
                assert stages == ["API proc descriptors"]
                assert tuple(inputs.leaves) == ("/proc/locks", *leaves)
                assert [os.fstat(inputs.leaves[leaf]).st_ino for leaf in leaves] == [
                    os.fstat(fd).st_ino for fd in sources
                ]
            else:
                with pytest.raises((RootlessPhaseError, StockRegistrationError)):
                    observer._Inputs(pid, received, receiver, selection, lambda _stage: None)
        assert set(fd_directory.iterdir()) == before


def test_private_protocol_refuses_inherited_socket_sender():
    with local_channels() as (sender, receiver):
        fd = sender.connection.fileno()
        code = (
            "import socket,sys; s=socket.socket(fileno=int(sys.argv[1]));"
            's.send(b\'{"body":{},"version":1}\')'
        )
        subprocess.run([sys.executable, "-c", code, str(fd)], pass_fds=(fd,), check=True)
        with pytest.raises(StockRegistrationError):
            receiver.receive()


def _retiring_sender(path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as connection:
        wire.configure(connection)
        connection.connect(str(path))
        channel = object.__new__(wire.StockChannel)
        channel.connection = connection
        with contextlib.closing(LivePeer(connection)) as channel.peer:
            channel.send({"kind": "retired", "attempt": "a" * 32})
            reply, fds = channel.receive()
            assert (reply, fds) == ({"kind": "retirement-observed", "attempt": "a" * 32}, ())
            channel.finish_writing()


def test_original_terminal_sender_lives_through_authentication_and_acknowledgement(
    tmp_path, monkeypatch
):
    # The spawned sender imports this test module by name under pytest's importlib mode.
    monkeypatch.syspath_prepend(str(Path(__file__).parents[2]))
    # The original peer pidfd must still be live after receiving its final packet.
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        wire.configure(listener)
        path = tmp_path / "stock-retire.sock"
        listener.bind(str(path))
        listener.listen(1)
        listener.settimeout(5)
        sender = multiprocessing.get_context("spawn").Process(target=_retiring_sender, args=(path,))
        sender.start()
        try:
            conn, _ = listener.accept()
            with conn, contextlib.closing(LivePeer(conn)) as peer:
                channel = object.__new__(wire.StockChannel)
                channel.connection, channel.peer = conn, peer
                assert channel.receive() == ({"kind": "retired", "attempt": "a" * 32}, ())
                assert sender.is_alive()
                channel.send({"kind": "retirement-observed", "attempt": "a" * 32})
                channel.wait_for_write_shutdown()
            sender.join(5)
            assert sender.exitcode == 0
        finally:
            if sender.is_alive():
                sender.kill()
            sender.join()
            sender.close()


@pytest.mark.parametrize("fault", [None, "wrong-birth", "wrong-instance", "swapped", "extra"])
def test_broker_acknowledges_only_the_matched_original_helper_files(monkeypatch, fault):
    pid = os.getpid()
    proc = Path("/proc", str(pid))
    birth = host_peer._stat_identity((proc / "stat").read_bytes(), pid)
    cgroup = (proc / "cgroup").read_text().strip().removeprefix("0::")
    monkeypatch.setattr(broker, "_HELPER_GROUP", cgroup)
    monkeypatch.setattr(host_protocol, "_require_manager_broker", lambda: None)
    instance = pid + 1 if fault == "wrong-instance" else pid
    monkeypatch.setattr(
        broker,
        "_read_proc",
        lambda *_args: (
            f"0::/system.slice/hfcache-stock-rootless-broker@{instance}.service\n".encode()
        ),
    )
    packet = {
        "kind": "helper-files",
        "challenge": "a" * 32,
        "pid": pid,
        "birth": birth + (fault == "wrong-birth"),
    }
    with (
        (proc / "stat").open("rb") as stat_file,
        (proc / "cgroup").open("rb") as cg_file,
        local_channels() as (sender, receiver),
    ):
        fds = (stat_file.fileno(), cg_file.fileno())
        if fault == "swapped":
            fds = tuple(reversed(fds))
        elif fault == "extra":
            fds = (*fds, stat_file.fileno())
        before = set(Path("/proc/self/fd").iterdir())
        sender.send(packet, fds)
        with contextlib.ExitStack() as received:
            if fault is None:
                peer = broker._receive_helper(receiver, received)
                reply, extra = sender.receive()
                assert reply == packet | {"kind": "helper-files-bound"}
                assert extra == ()
                peer.require_generation()
            else:
                with pytest.raises((host_protocol.HostProtocolError, StockRegistrationError)):
                    broker._receive_helper(receiver, received)
        assert set(Path("/proc/self/fd").iterdir()) == before


@pytest.mark.parametrize("raw", [b'{"version":2,"body":{}}', b'{"body":{},"version":true}', b"{}"])
def test_private_protocol_refuses_wrong_frame_without_retaining_rights(tmp_path, raw):
    with local_channels() as (sender, receiver), (tmp_path / "owned").open("w") as owned:
        before = set(Path("/proc/self/fd").iterdir())
        socket.send_fds(sender.connection, [raw], [owned.fileno()])
        with pytest.raises(StockRegistrationError):
            receiver.receive(rights=1)
        assert set(Path("/proc/self/fd").iterdir()) == before


def test_projected_originals_reject_a_writable_view_and_unexpected_roles(tmp_path, monkeypatch):
    parent = tmp_path / "api"
    parent.mkdir()
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as endpoint:
        endpoint.bind(str(parent / "owner-registration.sock"))
        parent_fd = os.open(parent, os.O_DIRECTORY | os.O_PATH)
        child = os.open(parent / "owner-registration.sock", os.O_PATH)
        try:
            pin = object.__new__(StockPhaseChannel)
            monkeypatch.setattr(phase, "_PARENT", parent)
            mount: dict = {"container_id": phase._mount_id(parent_fd)}
            with pytest.raises(StockRegistrationError):
                pin._projection((parent_fd, child), mount, ())
            monkeypatch.setattr(os, "fstatvfs", lambda _fd: SimpleNamespace(f_flag=os.ST_RDONLY))
            mount.update(
                directory=[parent.stat().st_dev, parent.stat().st_ino],
                directory_mode=parent.stat().st_mode & 0o7777,
            )
            info = os.fstat(child)
            actual = (*phase._stamp(info), info.st_ctime_ns)
            pin._projection((parent_fd, child), mount, actual)
            with pytest.raises(StockRegistrationError):
                pin._projection((child, parent_fd), mount, actual)
        finally:
            os.close(child)
            os.close(parent_fd)


def test_exit_check_requires_original_pidfd():
    with subprocess.Popen([sys.executable, "-c", "pass"]) as child:
        fd = os.pidfd_open(child.pid)
        try:
            _wait_exit(fd)
            assert child.wait(timeout=2) == 0
        finally:
            os.close(fd)


@pytest.mark.parametrize("broker", [True, False])
def test_role_accepts_only_its_own_pid1_deployment_slot(monkeypatch, broker):
    names = ["stock-deployment"]
    if broker:
        names = sorted(selection._BROKER_FILES) + names
    marked = []
    monkeypatch.setattr(os, "set_inheritable", lambda fd, value: marked.append((fd, value)))
    monkeypatch.setenv("LISTEN_PID", str(os.getpid()))
    monkeypatch.setenv("LISTEN_FDNAMES", ":".join(names))
    monkeypatch.setenv("LISTEN_FDS", str(len(names)))
    fd = selection._deployment_slot(broker=broker)
    assert marked == [(fd, False)]
    assert fd == 3 + names.index("stock-deployment")
    for extra in ("extra", "stock-deployment"):
        monkeypatch.setenv("LISTEN_FDNAMES", ":".join([*names, extra]))
        monkeypatch.setenv("LISTEN_FDS", str(len(names) + 1))
        with pytest.raises(StockRegistrationError):
            selection._deployment_slot(broker=broker)
    monkeypatch.setenv("LISTEN_PID", str(os.getpid() + 1))
    monkeypatch.setenv("LISTEN_FDNAMES", ":".join(names))
    monkeypatch.setenv("LISTEN_FDS", str(len(names)))
    with pytest.raises(StockRegistrationError):
        selection._deployment_slot(broker=broker)


@pytest.mark.parametrize("custody", [None, "isolated-registration-v1", "stock-registration-v1"])
def test_stock_receiver_requires_the_explicit_indexed_custody_profile(
    tmp_path, monkeypatch, custody
):
    app, caddy = "a" * 64, "c" * 64
    runtime = {
        "schema_version": 2,
        "service_uid": 981,
        "service_gid": 981,
        "app_image": "sha256:" + app,
        "caddy_image": "sha256:" + caddy,
        "archive_mode": "manual-writer",
        "provider_api_projection": True,
        "provider_owner_registration": True,
    }
    if custody is not None:
        runtime["provider_custody_profile"] = custody
    body = json.dumps(runtime).encode()
    evidence = {
        "runtime_profile_sha256": hashlib.sha256(body).hexdigest(),
        "app_image_sha256": app,
        "caddy_image_sha256": caddy,
    }
    deployment = {"profile_evidence": evidence, "api_principal": {"host_uid": 981, "host_gid": 981}}
    monkeypatch.setattr(selection, "_local", lambda _path: None)
    monkeypatch.setattr(selection.host_peer, "_indexed", lambda *_args: body)
    if custody == "stock-registration-v1":
        selection._stock_runtime(tmp_path, deployment)
        evidence["runtime_profile_sha256"] = "1" * 64
    with pytest.raises(StockRegistrationError):
        selection._stock_runtime(tmp_path, deployment)
