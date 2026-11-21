"""Bind a PID 1 supplied deployment receipt to the selected stock registration runtime."""

from __future__ import annotations

import fcntl
import hashlib
import os
import stat
import time
from pathlib import Path

from hfcache import host_peer, host_policy
from hfcache.storage_provider_bootstrap import _directory, _local, _stamp
from hfcache.storage_provider_stock_wire import require

_BROKER_FILES = {
    "custody-helper-stat",
    "custody-helper-cgroup",
    "custody-host-pidns",
    "custody-host-mountns",
}
_DEPLOYMENT = "stock-deployment"
_READ_MODE = 0o644


def _deployment_slot(*, broker: bool) -> int:
    expected = {_DEPLOYMENT} | (_BROKER_FILES if broker else set())
    names = os.environ.get("LISTEN_FDNAMES", "").split(":")
    require(
        os.environ.get("LISTEN_PID") == str(os.getpid())
        and os.environ.get("LISTEN_FDS") == str(len(expected))
        and len(names) == len(expected)
        and set(names) == expected
    )
    fd = 3 + names.index(_DEPLOYMENT)
    os.set_inheritable(fd, False)  # noqa: FBT003 - positional-only system call
    return fd


def _deployment_receipt(fd: int) -> bytes:
    path = host_policy.DEPLOYMENT
    _local(path)
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    require(flags & os.O_ACCMODE == os.O_RDONLY and not flags & os.O_PATH)
    before = os.fstat(fd)
    require(
        stat.S_ISREG(before.st_mode)
        and stat.S_IMODE(before.st_mode) == _READ_MODE
        and before.st_uid == before.st_gid == 0
        and before.st_nlink == 1
        and 0 < before.st_size <= host_policy.MAX_METADATA_BYTES
    )
    require(Path(f"/proc/self/fd/{fd}").readlink() == path)
    label = host_policy.SELINUX_LABELS["configuration"].encode()
    fields = os.getxattr(fd, "security.selinux").removesuffix(b"\0").split(b":", 3)
    require(fields[0] and fields[1:] == [b"object_r", label, b"s0"])
    parent = _directory(path.parent, owner_uid=0, search_only=True)
    try:
        require(_stamp(os.stat(path.name, dir_fd=parent, follow_symlinks=False)) == _stamp(before))
        body = os.pread(fd, before.st_size + 1, 0)
        require(len(body) == before.st_size and _stamp(os.fstat(fd)) == _stamp(before))
        require(_stamp(os.stat(path.name, dir_fd=parent, follow_symlinks=False)) == _stamp(before))
        return body
    finally:
        os.close(parent)


def _stock_runtime(release: Path, deployment: dict) -> None:
    relative = "rendered/runtime.json"
    _local(release / relative)
    body = host_peer._indexed(  # noqa: SLF001 - same rootless release index as the ordinary helper
        release,
        relative,
        deployment,
        host_peer._Budget(time.monotonic() + 2, 1, host_peer.MAX_READ),  # noqa: SLF001
    )
    runtime = host_policy._json(body)  # noqa: SLF001 - refuse duplicate metadata fields
    evidence = deployment["profile_evidence"]
    principal = deployment["api_principal"]
    require(
        host_peer._rootless_runtime_mode(runtime) == "manual-writer"  # noqa: SLF001 - closed versioned ABI
        and runtime.get("provider_api_projection") is True
        and runtime.get("provider_owner_registration") is True
        and runtime.get("provider_custody_profile") == host_policy.STOCK_CUSTODY_PROFILE
        and runtime["service_uid"] == principal["host_uid"]
        and runtime["service_gid"] == principal["host_gid"]
        and runtime["app_image"] == "sha256:" + evidence["app_image_sha256"]
        and runtime["caddy_image"] == "sha256:" + evidence["caddy_image_sha256"]
        and hashlib.sha256(body).hexdigest() == evidence["runtime_profile_sha256"]
    )


def selected_release(*, broker: bool) -> tuple[Path, dict, str]:
    """Independently join this actor's installed receipt, current selector and protected runtime."""
    fd = _deployment_slot(broker=broker)
    body = _deployment_receipt(fd)
    deployment = host_policy._deployment(body)  # noqa: SLF001 - canonical closed receipt
    require(
        deployment["profile"] == "rootless"
        and deployment["profile_evidence"].get("archive_mode") == "manual-writer"
        and "release_id" in deployment["release"]
    )
    release = host_peer._selected(deployment)  # noqa: SLF001 - same physical release identity
    require(Path(__file__).parent == release / "src/hfcache")
    _local(host_peer.PREFIX)
    parent = _directory(host_peer.PREFIX, owner_uid=0, search_only=True)
    try:
        selector = os.stat("current", dir_fd=parent, follow_symlinks=False)
        require(stat.S_ISLNK(selector.st_mode) and selector.st_uid == selector.st_gid == 0)
        require(os.readlink("current", dir_fd=parent) == deployment["release"]["selector_target"])
        _stock_runtime(release, deployment)
        require(_deployment_receipt(fd) == body)
        require(
            _stamp(os.stat("current", dir_fd=parent, follow_symlinks=False)) == _stamp(selector)
        )
    finally:
        os.close(parent)
    return release, deployment, hashlib.sha256(body).hexdigest()


def witness_sources(release: Path) -> dict[str, str]:
    """Measure the observer's protected source, installed unit and host interpreter."""
    template = "hfcache-stock-rootless-observer@.service"
    interpreter = Path("/usr/bin/python3.12")
    paths = {
        "source_sha256": release / "src/hfcache/storage_provider_stock_observer.py",
        "executable_sha256": interpreter,
        "unit_sha256": Path("/etc/systemd/system") / template,
        "release_unit": release / "packaging/systemd" / template,
    }
    maximum = 32 << 20
    budget = host_peer._Budget(time.monotonic() + 2, len(paths), maximum + 3 * host_peer.MAX_READ)  # noqa: SLF001
    result = {}
    require(os.path.samestat(Path("/proc/self/exe").stat(), interpreter.stat()))
    for key, path in paths.items():
        _local(path)
        body = host_peer._read(  # noqa: SLF001 - original protected local files
            path,
            budget,
            maximum=maximum if path == interpreter else host_peer.MAX_READ,
            protected=True,
        )
        result[key] = hashlib.sha256(body).hexdigest()
    require(result.pop("release_unit") == result["unit_sha256"])
    return result
