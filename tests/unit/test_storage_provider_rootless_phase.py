"""Offline structural checks for the read-only rootless phase consumer."""

import json
import os
import stat
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from hfcache import storage_provider_rootless_phase as phase
from hfcache.storage_provider_transport import ProtectedProviderPeer


def sample():
    labels = ("cgroup", "ipc", "mnt", "net", "pid", "user", "uts")
    peer = ProtectedProviderPeer(
        "rootless",
        "1" * 64,
        "1" * 36,
        "2" * 64,
        1000,
        1000,
        os.getpid(),
        73,
        "/test/api",
        tuple((n, 4, i + 10) for i, n in enumerate(labels)),
        (1000,),
        b"system_u:system_r:hfcache_archive_writer_t:s0:c12,c13",
    )
    source = "/run/hfcache-storage-provider/api"
    locks = (
        ("/owned/api.lock", (42, 81, stat.S_IFREG | 0o600, 1000, 1000, 1)),
        ("/owned/.owner.lock", (42, 82, stat.S_IFREG | 0o600, 1000, 1000, 1)),
    )
    binding = phase.PhaseBinding(
        "4" * 64,
        Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        peer.controller_id,
        peer.selection_digest,
        "3" * 32,
        "5" * 32,
        os.getpid(),
        42,
        "6" * 64,
        time.clock_gettime_ns(time.CLOCK_BOOTTIME) + 10**10,
        (4, 203),
        source,
        locks,
        "7" * 64,
        "8" * 64,
        "9" * 64,
    )
    endpoint = (42, 63, stat.S_IFSOCK | 0o660, 0, 1000, 1, 2300)
    kernel = {
        "birth": peer.start_ticks,
        "pid": peer.pid,
        "uids": [1000] * 4,
        "gids": [1000] * 4,
        "groups": [1000],
        "caps": dict.fromkeys(("CapEff", "CapPrm", "CapInh", "CapAmb", "CapBnd"), 0),
        "no_new_privs": 1,
        "seccomp": 2,
        "cgroup": peer.cgroup,
        "nspid": [peer.pid, 1],
        "namespaces": [list(z) for z in peer.namespaces],
        "context": peer.security_label.decode(),
        "maps": {key: [[0, 524288, 981], [981, 1000, 1]] for key in ("uid_map", "gid_map")},
        "host_namespace": list(binding.host_mount_namespace),
        "projection": {
            "host": source,
            "container": source,
            "directory": [42, 23],
            "projected_directory": [42, 23],
            "directory_mode": 0o750,
            "directory_owner": [0, 1000],
            "projected_directory_owner": [0, 1000],
            "host_id": 210,
            "container_id": 320,
            "host_root": "/",
            "host_mount_point": "/run",
            "projected_root": "/hfcache-storage-provider/api",
            "expected_root": "/hfcache-storage-provider/api",
            "device": [0, 42],
            "projected_device": [0, 42],
            "filesystem": "tmpfs",
            "projected_filesystem": "tmpfs",
            "source": "tmpfs",
            "projected_source": "tmpfs",
            "projected_flags": ["ro", "nodev"],
            "readonly": True,
        },
        "socket": {"host": list(endpoint), "container": list(endpoint)},
        "locks": [
            {
                "name": n,
                "host": list(row),
                "container": list(row),
                "donor_fd": slot,
                "fdinfo": {
                    "flags": os.O_RDWR,
                    "inode": row[1],
                    "mount_id": 45,
                    "flock": ["FLOCK", "ADVISORY", "WRITE", peer.pid, 0, 42, row[1], 0, "EOF"],
                },
            }
            for slot, (n, row) in enumerate(locks, 3)
        ],
        "witness": {
            "context": "system_u:system_r:hfcache_storage_provider_witness_t:s0",
            "source_sha256": binding.witness_source,
            "executable_sha256": binding.witness_executable_sha256,
            "unit_sha256": binding.witness_unit_sha256,
            "invocation": "8" * 32,
            "pid": 43,
            "caps": [0] * 5,
        },
    }
    return peer, binding, endpoint, kernel


def test_selected_phase_scope_and_pidfd():
    peer, binding, endpoint, kernel = sample()
    assert binding.scope(peer)["api_pid"] == os.getpid()
    phase.validate_kernel(kernel, peer, binding, endpoint)
    pin = os.pidfd_open(os.getpid())
    try:
        assert phase.live_pidfd(pin, os.getpid()) == [os.fstat(pin).st_dev, os.fstat(pin).st_ino]
        with pytest.raises(phase.RootlessPhaseError):
            phase.live_pidfd(pin, os.getpid() + 1)
    finally:
        os.close(pin)
    with pytest.raises(phase.RootlessPhaseError):
        replace(binding, host_projection="/run/other").scope(peer)


def test_stock_phase_requires_exclusive_creator_record_on_each_original_named_inode():
    peer, binding, endpoint, kernel = sample()
    locks: object = kernel["locks"]
    assert isinstance(locks, list)
    for row in locks:
        assert isinstance(row, dict)
        row.pop("donor_fd")
        evidence = row.pop("fdinfo")
        row.update(mount_id=evidence["mount_id"], flock=evidence["flock"])
    phase.validate_kernel(kernel, peer, binding, endpoint, stock=True)
    with pytest.raises(phase.RootlessPhaseError):
        phase.validate_kernel(kernel, peer, binding, endpoint)
    first_original_lock = locks[0]
    assert isinstance(first_original_lock, dict)
    creator_record = first_original_lock["flock"]
    assert isinstance(creator_record, list)
    different_pid: int = peer.pid + 1
    creator_record[3] = different_pid
    with pytest.raises(phase.RootlessPhaseError):
        phase.validate_kernel(kernel, peer, binding, endpoint, stock=True)


@pytest.mark.parametrize(
    ("path", "changed"),
    [
        (("birth",), 44),
        (("uids", 0), False),
        (("nspid", -1), 2),
        (("caps", "CapAmb"), 1),
        (("namespaces", 0, 2), 999),
        (("maps", "uid_map"), [[0, 1000, 982]]),
        (("socket", "container", 1), 0),
        (("projection", "projected_root"), "/unrelated"),
        (("projection", "projected_device"), [0, 8]),
        (("projection", "projected_flags"), ["rw"]),
        (("projection", "projected_directory_owner"), [7, 1000]),
        (("locks", 1, "fdinfo", "flock", 3), 99),
        (("locks", 0, "fdinfo", "flags"), os.O_RDONLY),
        (("witness", "context"), "system_u:system_r:unconfined_service_t:s0"),
        (("witness", "source_sha256"), "0" * 64),
        (("witness", "unit_sha256"), "0" * 64),
        (("witness", "executable_sha256"), "0" * 64),
    ],
)
def test_changed_manager_observation_refuses(path: tuple[str | int, ...], changed: object):
    peer, binding, endpoint, kernel = sample()
    cursor: object = kernel
    for part in path[:-1]:
        if isinstance(part, int):
            assert isinstance(cursor, list)
            cursor = cursor[part]
        else:
            assert isinstance(cursor, dict)
            cursor = cursor[part]
    leaf = path[-1]
    if isinstance(leaf, int):
        assert isinstance(cursor, list)
        cursor[leaf] = changed
    else:
        assert isinstance(cursor, dict)
        cursor[leaf] = changed
    with pytest.raises(ValueError, match=r"unverified|refused"):
        phase.validate_kernel(kernel, peer, binding, endpoint)


def _fixture_stamp(fd: int, path: Path, role: str) -> tuple[int, ...]:
    assert path.name == f"phase-{role}"
    assert Path("/proc/self/fd", str(fd)).readlink() == path
    st = os.fstat(fd)
    return st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_gid, st.st_nlink


@pytest.mark.parametrize("fault", ["valid", "mac", "nonce", "stale", "expiry"])
def test_phase_response_ownership(tmp_path, monkeypatch, fault):
    peer, binding, endpoint, kernel = sample()
    # Only exercise framing here. Separate live acceptance owns the SELinux,
    # inherited direction, named entries and independently selected generation.
    channel = object.__new__(phase.ManagerPhaseChannel)
    channel.binding = binding
    channel.expected = peer
    channel.scope = phase.hash_bytes(phase.encode(binding.scope(peer)))
    channel.owner = os.getpid()
    channel.offset = channel.count = 0
    channel.phase = "fresh"
    channel.failed = False
    channel.deadline = None
    channel.key = os.urandom(32)
    channel._serial = threading.Lock()
    req = tmp_path / "phase-request"
    rep = tmp_path / "phase-reply"
    with req.open("x+b", buffering=0) as r, rep.open("x+b", buffering=0) as w:
        channel.request_fd, channel.reply_fd = r.fileno(), w.fileno()
        channel.inputs = ((channel.request_fd, req, "request"), (channel.reply_fd, rep, "reply"))
        channel.stamps = tuple(_fixture_stamp(*entry) for entry in channel.inputs)
        monkeypatch.setattr(channel, "_verify", _fixture_stamp)
        pin = os.pidfd_open(os.getpid())
        raw_pread = os.pread

        def response(fd, size, offset):
            if fd != w.fileno():
                return raw_pread(fd, size, offset)
            request = json.loads(req.read_bytes())["request"]
            if fault == "nonce":
                request["nonce"] = "f" * 32
            body = {"request": request, "kernel": kernel}
            signature = phase.mac(channel.key, b"reply", body)
            return (
                phase.encode({"body": body, "mac": "0" * 64 if fault == "mac" else signature})
                + b"\n"
            )

        monkeypatch.setattr(phase.os, "pread", response)
        try:
            now = time.monotonic()
            deadline = now + 1.0
            if fault == "stale":
                deadline = now - 1.0
            if fault == "expiry":
                channel.binding = replace(binding, expires_boottime_ns=0)
            if fault == "valid":
                assert (
                    channel.observe(
                        phase="before-intake", api_pidfd=pin, endpoint=endpoint, deadline=deadline
                    )
                    == kernel
                )
                assert channel.phase == "open"
                assert not channel.failed
                with pytest.raises(phase.RootlessPhaseError):
                    channel.observe(
                        phase="after-intake",
                        api_pidfd=pin,
                        endpoint=endpoint,
                        deadline=deadline + 2,
                    )
            else:
                with pytest.raises(phase.RootlessPhaseError):
                    channel.observe(
                        phase="before-intake", api_pidfd=pin, endpoint=endpoint, deadline=deadline
                    )
            assert channel.failed
            assert phase.live_pidfd(pin, peer.pid)
        finally:
            os.close(pin)
