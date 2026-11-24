"""Native enrollment in the public API unit and the protected system broker."""

# Inspect the original selected manager bus, not a second transport.
# ruff: noqa: SLF001
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import _bounded, _directory, _local, _stamp
from hfcache.storage_provider_issuer_artifact import INSTALLED_ENTRY
from hfcache.storage_provider_issuer_service import (
    _SERVICE,
    _UNIT,
    _exec_start,
    _need,
    _property,
    _property_value,
    _unit_path,
)
from hfcache.storage_provider_transport import ProtectedProviderPeer, _process, _read_proc, _start

if TYPE_CHECKING:
    from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
    from hfcache.storage_provider_bus import ProtectedSystemManagerBus
    from hfcache.storage_provider_issuer_artifact import (
        InstalledIssuerPrincipal,
        ProtectedProviderIssuerArtifact,
    )

API_UNIT = "hfcache-api.service"
BROKER_UNIT = "hfcache-storage-provider.service"
SYSTEM = Path("/etc/systemd/system")
DROPIN = SYSTEM / (API_UNIT + ".d") / "60-storage-provider.conf"
PREFIX = Path("/opt/hfcache")
_SOURCES = Path("/etc/hfcache/storage-provider/broker-sources.json")
_FILTER_MODE = 2
_MAXIMUM = 1048576
_CGROUP = Path("/sys/fs/cgroup/system.slice")
_BROKER_ARGV = (
    "/usr/bin/python3",
    "-I",
    "-S",
    "-B",
    "/usr/local/libexec/hfcache-storage-provider-broker",
)
_BROKER_CAPS = sum(1 << bit for bit in (1, 5, 6, 7, 8, 19, 21))


def _capabilities(pid: int, allowed: int) -> None:
    fields = dict(
        line.split(b":", 1) for line in _read_proc(Path(f"/proc/{pid}/status")).splitlines()
    )
    _need(all(int(fields[k], 16) == allowed for k in (b"CapPrm", b"CapEff", b"CapBnd")))
    _need(all(int(fields[k], 16) == 0 for k in (b"CapInh", b"CapAmb")))
    _need(int(fields[b"NoNewPrivs"]) == 1 and int(fields[b"Seccomp"]) == _FILTER_MODE)


def _regular(path: Path, maximum: int, *, modes: tuple[int, ...] = (0o444, 0o644)) -> bytes:
    _local(path)
    parent = _directory(path.parent, owner_uid=0)
    try:
        fd = os.open(
            path.name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
        )
        try:
            initial = os.fstat(fd)
            _need(stat.S_ISREG(initial.st_mode) and initial.st_uid == initial.st_gid == 0)
            _need(stat.S_IMODE(initial.st_mode) in modes and initial.st_nlink == 1)
            _need(0 < initial.st_size <= maximum)
            body = _bounded(fd, maximum)
            _need(len(body) == initial.st_size and _stamp(initial) == _stamp(os.fstat(fd)))
            _need(
                _stamp(initial) == _stamp(os.stat(path.name, dir_fd=parent, follow_symlinks=False))
            )
            return body
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def _selected_unit(unit: str, fragment: object, expected: str) -> None:
    """Accept the installed regular unit or its exact indexed release symlink."""
    role = Path("packaging/systemd") / unit
    current = PREFIX / "current"
    # The release selector and an optional unit symlink are the only links in scope.
    _local(PREFIX)
    _local(SYSTEM)
    parent = _directory(PREFIX, owner_uid=0)
    try:
        selector = os.readlink("current", dir_fd=parent)
        _need(re.fullmatch(r"releases/[A-Za-z0-9][A-Za-z0-9._+-]{0,126}", selector))
        release = PREFIX / selector / role
        actual = SYSTEM / unit
        expected_bytes = _regular(release, 65536)
        _need(hashlib.sha256(expected_bytes).hexdigest() == expected)
        _need(fragment in {str(actual), str(current / role), str(release)})
        system = _directory(SYSTEM, owner_uid=0)
        try:
            link = os.stat(unit, dir_fd=system, follow_symlinks=False)
            if stat.S_ISLNK(link.st_mode):
                _need(link.st_uid == 0 and os.readlink(unit, dir_fd=system) == str(current / role))
            else:
                _need(_regular(actual, 65536) == expected_bytes)
            _need(_stamp(os.stat(unit, dir_fd=system, follow_symlinks=False)) == _stamp(link))
        finally:
            os.close(system)
        _need(selector == os.readlink("current", dir_fd=parent))
    finally:
        os.close(parent)


def _unit_files(
    bus: ProtectedSystemManagerBus, path: bytes, unit: str, digest: str, dropin: Path | None
) -> None:
    _need(_property(bus, path, _UNIT, "Id", "s") == unit)
    _need(_property(bus, path, _UNIT, "LoadState", "s") == "loaded")
    _need(_property(bus, path, _UNIT, "NeedDaemonReload", "b") is False)
    _selected_unit(unit, _property(bus, path, _UNIT, "FragmentPath", "s"), digest)
    with _property_value(bus, path, _UNIT, "DropInPaths", "as") as reply:
        library = bus._library
        _need(library.enter(reply, "a", "s"))
        if dropin is not None:
            _need(library.read(reply, "s") == str(dropin))
        _need(library.api.sd_bus_message_at_end(reply, 0) == 1)
        library.exit(reply)


def require_api_unit(
    bus: ProtectedSystemManagerBus,
    path: bytes,
    principal: InstalledIssuerPrincipal,
    artifact: Path | None,
) -> None:
    _need(artifact is not None)
    if artifact is None:
        msg = "native-installed-artifact-absent"
        raise ValueError(msg)
    _need(_read_proc(Path("/sys/fs/selinux/enforce"), 8).strip() == b"1")
    _unit_files(bus, path, API_UNIT, principal.api_unit_sha256, DROPIN)
    cmd = (
        f"{artifact}/bin/python3.14 -I -S -B {artifact}/{INSTALLED_ENTRY} "
        "serve --server-config /etc/hfcache/server.toml"
    )
    command = f"[Service]\nExecStart=\nExecStart={cmd}\n".encode()
    boot_file = (
        b"BindReadOnlyPaths=/proc/sys/kernel/random/boot_id:/run/hfcache-storage-provider/boot-id\n"
    )
    _need(_regular(DROPIN, 4096) in {command, command + boot_file})
    raw = _regular(_SOURCES, _MAXIMUM, modes=(0o400, 0o444, 0o600, 0o644))
    _need(hashlib.sha256(raw).hexdigest() == principal.broker_sources_sha256)
    release = json.loads(raw)["release"]
    _need(type(release) is str and re.fullmatch(r"[0-9][A-Za-z0-9.+-]*", release))
    _need(str((PREFIX / "current").readlink()) == "releases/" + release)
    public_entry = PREFIX / "releases" / release / "packaging/native/hfcache-provider-api.py"
    entry_bytes = _regular(public_entry, 65536, modes=(0o444, 0o555, 0o644, 0o755))
    _need(hashlib.sha256(entry_bytes).hexdigest() == principal.issuer_entry_sha256)
    _need(str((PREFIX / "current").readlink()) == "releases/" + release)


def independent_peer(
    bootstrap: ProtectedProviderBootstrap,
    bus: ProtectedSystemManagerBus,
    artifact: ProtectedProviderIssuerArtifact,
) -> ProtectedProviderPeer:
    """Derive the one expected peer from protected unit selection, before the listener."""
    principal = artifact.approval.installed_service
    if principal is None:
        msg = "native-installed-approval-required"
        raise ValueError(msg)
    settings = bootstrap.settings
    _need(artifact.bootstrap is bootstrap and bus.bootstrap is bootstrap)
    _need(_read_proc(Path("/sys/fs/selinux/enforce"), 8).strip() == b"1")
    _need(
        _read_proc(Path("/proc/self/cgroup")).strip() == f"0::/system.slice/{BROKER_UNIT}".encode()
    )
    with bus._mutex:
        bus.validate()
        own = _unit_path(bus, BROKER_UNIT)
        _unit_files(bus, own, BROKER_UNIT, principal.broker_unit_sha256, None)
        _need(_property(bus, own, _SERVICE, "MainPID", "u") == os.getpid())
        _need(
            _read_proc(_CGROUP / BROKER_UNIT / "cgroup.procs").split()
            == [str(os.getpid()).encode()]
        )
        _need(_exec_start(bus, own, os.getpid()) == _BROKER_ARGV)
        _need(
            _read_proc(Path("/proc/self/cmdline"))
            == b"\0".join(os.fsencode(arg) for arg in _BROKER_ARGV) + b"\0"
        )
        _need(os.getresuid() == (0, 0, 0) and os.getresgid() == (principal.gid,) * 3)
        _need(set(os.getgroups()) <= {principal.gid})
        _need(_read_proc(Path("/proc/self/attr/current")).rstrip(b"\0\n") == principal.broker_label)
        _capabilities(os.getpid(), _BROKER_CAPS)
        api = _unit_path(bus, API_UNIT)
        invocation = _property(bus, api, _UNIT, "InvocationID", "ay")
        require_api_unit(bus, api, principal, artifact.root)
        pid = _property(bus, api, _SERVICE, "MainPID", "u")
        if type(pid) is not int or pid <= 1:
            msg = "native-installed-api-unavailable"
            raise ValueError(msg)
        _need(_read_proc(_CGROUP / API_UNIT / "cgroup.procs").split() == [str(pid).encode()])
        _capabilities(pid, 0)
        uid, gid, groups, cgroup, namespaces = _process(pid)
        _need(
            (uid, gid, groups, cgroup)
            == (settings.service_uid, principal.gid, principal.groups, "/system.slice/" + API_UNIT)
        )
        _need(_read_proc(Path(f"/proc/{pid}/attr/current")).rstrip(b"\0\n") == principal.label)
        for name, device, inode in namespaces:
            host = Path("/proc/1/ns", name).stat()
            _need(((device, inode) == (host.st_dev, host.st_ino)) == (name not in {"mnt", "uts"}))
        birth = _start(pid)
        if type(invocation) is not bytes:
            msg = "native-installed-api-unavailable"
            raise ValueError(msg)
        _need(_property(bus, api, _UNIT, "InvocationID", "ay") == invocation)
        _need(_property(bus, api, _SERVICE, "MainPID", "u") == pid)
        bus.validate()
    digest = hashlib.sha256(
        artifact.approval.body + bootstrap.admission_epoch() + invocation
    ).hexdigest()
    return ProtectedProviderPeer(
        "native",
        digest,
        settings.scope.controller_id,
        settings.selection_digest,
        uid,
        gid,
        pid,
        birth,
        cgroup,
        namespaces,
        groups,
        principal.label,
    )
