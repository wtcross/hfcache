"""Actual stock transport descriptors and refusal tests, independent of installed qualification."""

import contextlib
import fcntl
import hashlib
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import storage_provider_stock_phase as phase
from hfcache import storage_provider_stock_selection as selection
from hfcache import storage_provider_stock_wire as wire
from hfcache.host_protocol import LivePeer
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
