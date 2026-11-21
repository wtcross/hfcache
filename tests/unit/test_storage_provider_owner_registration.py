"""Actual local peer credentials, rights and flock custody for owner registration."""

import fcntl
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from hfcache import storage_provider_owner_registration as registration
from hfcache import storage_provider_transport as ipc
from hfcache.storage_provider_installed_broker import _exited
from hfcache.storage_provider_inventory_codec import canonical

GOLDEN = Path("tests/fixtures/schemas/private/storage-provider-owner-registration.json")

# Deliberately independent of the receiver's codec and numerical FD ledger.
CHILD = """
import array, ctypes, fcntl, os, socket, sys
if ctypes.CDLL(None, use_errno=True).prctl(38, 1, 0, 0, 0):
    raise SystemExit(70)
endpoint, startup, sql, packet, mode = sys.argv[1:]
paths = (startup, sql)
originals = [os.open(path, os.O_RDWR | os.O_CLOEXEC) for path in paths]
for fd in originals:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as connection:
    connection.settimeout(3)
    connection.connect(endpoint)
    rights = originals[:]
    if mode == "swapped":
        rights.reverse()
    elif mode == "extra":
        rights.append(rights[0])
    elif mode == "reopened":
        rights[1] = os.open(paths[1], os.O_RDWR | os.O_CLOEXEC)
    data = bytes.fromhex(packet)
    if mode == "oversize":
        data += b" " * 512
    if mode == "fork":
        child = os.fork()
        if child:
            os.waitpid(child, 0)
            assert connection.recv(1) == b"x"
            raise SystemExit(0)
    if mode == "exact":
        from hfcache import storage_provider_owner_registration as registration

        registration._send_registration(
            connection, registration.ProviderOwnerRegistration.decode(data), *rights
        )
    else:
        cmsg = (socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", rights))
        connection.sendmsg([data], [cmsg])
    if mode == "fork":
        os._exit(0)
    assert connection.recv(1) == b"x"
"""


def test_registration_packet_canonical_golden():
    raw = GOLDEN.read_bytes()
    assert registration.ProviderOwnerRegistration.decode(raw).encode() == raw


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": True},
        {"kind": "storage-provider-context"},
        {"controller_id": 0},
        {"boot_id": "other"},
        {"startup_path": "/tmp/unapproved"},
        {"epoch_digest": "short"},
    ],
)
def test_registration_packet_is_closed(changes):
    value = json.loads(GOLDEN.read_bytes())
    with pytest.raises(registration.ProviderOwnerRegistrationError):
        registration.ProviderOwnerRegistration.decode(canonical(value | changes))


@pytest.mark.parametrize("mode", ["exact", "swapped", "reopened", "extra", "oversize", "fork"])
def test_owner_registration_uses_actual_packet_credentials_and_original_flocks(
    tmp_path, mode, monkeypatch
):
    paths = (tmp_path / "api.lock", tmp_path / ".owner.lock")
    for path in paths:
        path.touch(mode=0o600)
    sql_inode = paths[1].stat().st_ino
    packet = registration.ProviderOwnerRegistration.decode(GOLDEN.read_bytes())
    with (
        tempfile.TemporaryDirectory(prefix="hfstg3-owner-", dir="/tmp") as temporary,
        socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener,
    ):
        endpoint = str(Path(temporary) / "owner.sock")
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        listener.bind(endpoint)
        listener.listen(1)
        listener.settimeout(5)
        with subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                CHILD,
                endpoint,
                *map(str, paths),
                packet.encode().hex(),
                mode,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        ) as process:
            try:
                connection, _ = listener.accept()
                with connection:
                    connection.settimeout(3)
                    peer = _peer(process.pid, packet)
                    initial = set(ipc._PIN_OWNERS)
                    if mode == "exact":
                        owner = registration._receive_owner_locks(
                            connection, peer, packet, paths=paths, sql_inode=sql_inode
                        )
                        try:
                            owner.validate()
                            assert not _exited(owner._peer)
                            _check_stock_lock_descriptions(owner, monkeypatch)
                            connection.sendall(b"x")
                            assert process.wait(timeout=5) == 0
                            assert _exited(owner._peer)
                            _check_stock_lock_descriptions(owner, monkeypatch)
                            for fd, path in zip(owner._descriptors, paths, strict=True):
                                registration._require_lock(owner._peer, fd, path)
                            _ensure_locks_still_held(paths)
                        finally:
                            owner.close()
                    else:
                        with pytest.raises(registration.ProviderOwnerRegistrationError):
                            registration._receive_owner_locks(
                                connection, peer, packet, paths=paths, sql_inode=sql_inode
                            )
                        connection.sendall(b"x")
                        assert process.wait(timeout=5) == 0
                    assert initial == ipc._PIN_OWNERS
                    _ensure_locks_released(paths)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)


def _check_stock_lock_descriptions(owner, monkeypatch):
    # Keep the two real transferred OFDs and their kernel fdinfo; model only the site label.
    label = b"system_u:object_r:hfcache_stock_rootless_lock_t:s0\0"

    def actual(fd, key):
        assert fd in owner._descriptors
        assert key == "security.selinux"
        return label

    with monkeypatch.context() as capture:
        capture.setattr(os, "getxattr", actual)
        for fd in owner._descriptors:
            registration._require_lock_description(owner._peer, fd, stock=True)
        label = b"system_u:object_r:container_file_t:s0"
        for fd in owner._descriptors:
            with pytest.raises(registration.ProviderOwnerRegistrationError):
                registration._require_lock_description(owner._peer, fd, stock=True)


def _peer(pid: int, packet: registration.ProviderOwnerRegistration) -> ipc.ProtectedProviderPeer:
    uid, gid, groups, cgroup, namespaces = ipc._process(pid)
    label = (Path("/proc") / str(pid) / "attr/current").read_bytes().strip().rstrip(b"\0")
    return ipc.ProtectedProviderPeer(
        "native",
        "a" * 64,
        packet.scope.controller_id,
        packet.scope.selection_digest,
        uid,
        gid,
        pid,
        ipc._start(pid),
        cgroup,
        namespaces,
        groups,
        label,
    )


def _ensure_locks_still_held(paths: tuple[Path, Path]) -> None:
    for path in paths:
        with path.open("rb+") as stream, pytest.raises(BlockingIOError):
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _ensure_locks_released(paths: tuple[Path, Path]) -> None:
    for path in paths:
        with path.open("rb+") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
