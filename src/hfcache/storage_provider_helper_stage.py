"""Closed privileged-helper launch grammar (INV-026, decision180).

Python3.12 stdlib TCB. This module imports no application package. Parsed launch
data is inert: protected source/program, target/address, live pin/cohort and drain
custody remain separate prerequisites. The effect entry is not activated by
format acceptance. Unprivileged payload launch2 remains independent.
"""

# Captured helpers share this fixed Root composition, never a wire object surface.
# ruff: noqa: SLF001

from __future__ import annotations

import argparse
import ctypes
import fcntl
import hashlib
import json
import os
import re
import socket
import stat
import sys
import types
from ipaddress import IPv4Address
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn, cast

MAX_HELPER_LAUNCH_BYTES = 4 * 1024 * 1024
_MAX_MESSAGE_BYTES = 2 * 1024 * 1024
_MAX_FD = 1048575
_MIN_FD = 3
_MAX_PID = 2**31 - 1
_MAX_INTEGER = 2**64 - 1
_IDENTITY_FIELDS = 5
_MAX_CGROUP_BYTES = 512
_MAX_MODE = 0o177777
_MAX_PRINCIPAL = 2**32 - 2
_DIGEST = r"[a-f0-9]{64}"
_HELPERS = (
    "authority_guard",
    "storage_mounts",
    "storage_provider_protocol",
    "storage_provider_bootstrap",
    "storage_provider_cgroup",
    "storage_provider_helper_cgroup",
    "storage_provider_helper_filter",
    "storage_provider_nfs4_arguments",
)
_PHASES = frozenset({"mount-archive", "mount-control", "unmount-control", "unmount-archive"})
_FIELDS = frozenset(
    {
        "schema_version",
        "phase",
        "message_json",
        "bootstrap_path",
        "bootstrap_sha256",
        "program_fd",
        "program_sha256",
        "stage_fd",
        "pin_fd",
        "donor",
        "target",
        "cgroup",
        "helpers",
    }
)


class ProviderHelperStageError(ValueError):
    """Fixed private refusal; supplied source/path/exception text stays private."""


def _need(value: object) -> None:
    if not value:
        raise ProviderHelperStageError


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _integer(value: object, *, minimum: int = 0, maximum: int = _MAX_INTEGER) -> int:
    _need(type(value) is int and minimum <= value <= maximum)
    return cast("int", value)


def _descriptor(value: object) -> int:
    return _integer(value, minimum=_MIN_FD, maximum=_MAX_FD)


def _digest(value: object) -> str:
    _need(type(value) is str and re.fullmatch(_DIGEST, value))
    return cast("str", value)


def _path(value: object) -> str:
    _need(type(value) is str and re.fullmatch(r"/[A-Za-z0-9_./-]{1,4094}", value))
    text = cast("str", value)
    path = PurePosixPath(text)
    _need(str(path) == text and text != "/" and not {".", ".."}.intersection(path.parts))
    return text


def _object(value: object, fields: set[str]) -> dict[str, object]:
    _need(type(value) is dict and set(value) == fields)
    return cast("dict[str, object]", value)


def _directory_identity(value: object) -> None:
    _need(type(value) is list and len(value) == _IDENTITY_FIELDS)
    row = cast("list[object]", value)
    values = tuple(_integer(number) for number in row)
    _need(
        values[1] > 0
        and values[2] <= _MAX_MODE
        and stat.S_ISDIR(values[2])
        and not values[2] & (0o022 | stat.S_ISVTX)
    )
    _need(values[3] == 0 and values[4] <= _MAX_PRINCIPAL)


def _envelope(value: object) -> dict[str, object]:
    message = value
    _need(type(message) is str and 0 < len(message.encode()) <= _MAX_MESSAGE_BYTES)
    envelope = json.loads(cast("str", message), object_pairs_hook=_unique)
    _need(
        type(envelope) is dict
        and set(envelope)
        == {
            "schema_version",
            "controller_id",
            "operation_id",
            "owner_id",
            "request_digest",
            "command",
            "request",
        }
    )
    _need(type(envelope["schema_version"]) is int and envelope["schema_version"] == 1)
    _need(envelope["command"] == "execute" and type(envelope["request"]) is dict)
    for field in ("operation_id", "owner_id"):
        _need(type(envelope[field]) is str and re.fullmatch(r"[a-f0-9]{32}", envelope[field]))
    _digest(envelope["request_digest"])
    _need(
        type(envelope["controller_id"]) is str
        and re.fullmatch(
            r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}",
            envelope["controller_id"],
        )
    )
    _need(
        json.dumps(
            envelope,
            sort_keys=True,
            indent=2,
            separators=(",", ": "),
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
        == message
    )
    return cast("dict[str, object]", envelope)


def _target_scope(phase: object, request: dict[str, object], target: dict[str, object]) -> None:
    target_id = request.get("target_id")
    if type(target_id) is not str or target_id == "default":
        raise ProviderHelperStageError
    policy = request.get("policy")
    if type(policy) is not dict:
        raise ProviderHelperStageError
    base = _path(policy.get("managed_mount_base"))
    action = request.get("action")
    if phase in {"mount-control", "unmount-control"}:
        _need(action == "initialize")
        _need(target["path"] == base + "/.provider-control-" + target_id)
    else:
        _need(
            (phase == "mount-archive" and action in {"realize", "initialize"})
            or (phase == "unmount-archive" and action == "unmount")
        )
        _need(target["path"] == base + "/" + target_id)


def decode_helper_launch(raw: bytes) -> dict[str, object]:
    """Strict bounded canonical private grammar; never launch/effect authority."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_HELPER_LAUNCH_BYTES)
        value = json.loads(raw, object_pairs_hook=_unique)
        _need(type(value) is dict and set(value) == _FIELDS)
        data = cast("dict[str, object]", value)
        _need(type(data["schema_version"]) is int and data["schema_version"] == 1)
        _need(type(data["phase"]) is str and data["phase"] in _PHASES)
        envelope = _envelope(data["message_json"])
        _path(data["bootstrap_path"])
        _digest(data["bootstrap_sha256"])
        _digest(data["program_sha256"])
        descriptors = [_descriptor(data[name]) for name in ("program_fd", "stage_fd", "pin_fd")]
        donor = _object(data["donor"], {"pid", "start_ticks", "pidfd", "lock_fd"})
        _integer(donor["pid"], minimum=2, maximum=_MAX_PID)
        _integer(donor["start_ticks"], minimum=1)
        descriptors.append(_descriptor(donor["pidfd"]))
        _descriptor(donor["lock_fd"])  # Different process/table; not in child slot uniqueness.
        target = _object(data["target"], {"fd", "path", "identity", "parent_identity", "mount_id"})
        descriptors.append(_descriptor(target["fd"]))
        _path(target["path"])
        _target_scope(data["phase"], cast("dict[str, object]", envelope["request"]), target)
        _directory_identity(target["identity"])
        _directory_identity(target["parent_identity"])
        _integer(target["mount_id"], minimum=1)
        helpers = _object(data["helpers"], set(_HELPERS))
        for name in _HELPERS:
            entry = _object(helpers[name], {"fd", "sha256"})
            descriptors.append(_descriptor(entry["fd"]))
            _digest(entry["sha256"])
        _need(len(set(descriptors)) == len(descriptors))
        cgroup = data["cgroup"]
        _need(type(cgroup) is str and len(cgroup) <= _MAX_CGROUP_BYTES)
        _need(
            re.fullmatch(
                r"/system\.slice/hfcache-storage-provider(?:-test-[a-f0-9]{12})?\.service/"
                r"helper-[a-f0-9]{32}-(?:mount-archive|mount-control|unmount-control|unmount-archive)",
                cast("str", cgroup),
            )
        )
        _need(cast("str", cgroup).endswith("-" + cast("str", data["phase"])))
        _need(
            cast("str", cgroup)
            .rsplit("/helper-", 1)[1]
            .startswith(str(envelope.get("operation_id")) + "-")
        )
        canonical = (
            json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
        ).encode()
        _need(raw == canonical)
    except (UnicodeError, ValueError, TypeError, RecursionError):
        raise ProviderHelperStageError from None
    else:
        return data


def encode_helper_launch(value: dict[str, object]) -> bytes:
    """Canonicalize a complete producer value; no coercion/defaults or effects."""
    try:
        raw = (
            json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
        ).encode()
        decode_helper_launch(raw)
    except (UnicodeError, ValueError, TypeError, RecursionError):
        raise ProviderHelperStageError from None
    else:
        return raw


def require_stage_descriptors(
    raw: bytes, *, launch_fd: int, attachment_fd: int, effect_fd: int, ready_fd: int
) -> dict[str, object]:
    """Bind the fixed entry's external slots without granting any live custody."""
    value = decode_helper_launch(raw)
    donor = cast("dict[str, object]", value["donor"])
    target = cast("dict[str, object]", value["target"])
    helpers = cast("dict[str, dict[str, object]]", value["helpers"])
    descriptors = [
        *(_descriptor(value[name]) for name in ("program_fd", "stage_fd", "pin_fd")),
        _descriptor(donor["pidfd"]),
        _descriptor(target["fd"]),
        *(_descriptor(helpers[name]["fd"]) for name in _HELPERS),
        *(_descriptor(number) for number in (launch_fd, attachment_fd, effect_fd, ready_fd)),
    ]
    _need(len(set(descriptors)) == len(descriptors))
    return value


_MAX_SOURCE_BYTES = 2 * 1024 * 1024
_MAX_PROGRAM_BYTES = 16 * 1024
_MAX_SOURCE_TOTAL = 8 * 1024 * 1024
_MAX_PROC_BYTES = 65536
_MAX_MOUNT_BYTES = 1024 * 1024
_LOCAL_FILESYSTEMS = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_BACKEND = "linux-nfs4.2-tcp-sys-v1"
_MIN_MOUNT_FIELDS, _MIN_MOUNT_AFTER = 10, 3
_CONTROL_PIPES = 3
_MAX_CGROUP_FILES = 4096
_MAX_DNS_ANSWERS, _NFS_PORT, _SOCKADDR_LENGTH = 256, 2049, 2
_MIN_MAP_FIELDS, _MAP_PERMISSIONS = 5, 4
_SYS_ADMIN, _MAX_CAPABILITY = 21, 63
_NAMESPACES = (
    "pid",
    "pid_for_children",
    "mnt",
    "cgroup",
    "user",
    "net",
    "ipc",
    "uts",
    "time",
    "time_for_children",
)
_METADATA = (
    "st_dev",
    "st_ino",
    "st_mode",
    "st_uid",
    "st_gid",
    "st_nlink",
    "st_size",
    "st_mtime_ns",
    "st_ctime_ns",
)


def _read(path: Path, maximum: int = _MAX_PROC_BYTES) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    _need(0 < len(raw) <= maximum)
    return raw


def _metadata(info: os.stat_result) -> tuple[int, ...]:
    return tuple(getattr(info, field) for field in _METADATA)


def _fdinfo(descriptor: int) -> tuple[int, int, int]:
    raw = _read(Path(f"/proc/self/fdinfo/{descriptor}"))
    fields = {}
    for line in raw.splitlines():
        key, separator, value = line.partition(b":")
        _need(separator and key and key not in fields)
        fields[key] = value.strip()
    results = []
    for key, pattern, base in (
        (b"flags", rb"[0-7]{1,24}", 8),
        (b"mnt_id", rb"[1-9][0-9]{0,19}", 10),
        (b"ino", rb"[1-9][0-9]{0,19}", 10),
    ):
        value = fields.get(key, b"")
        _need(re.fullmatch(pattern, value))
        results.append(int(value, base))
    return results[0], results[1], results[2]


def _local_descriptor(descriptor: int) -> None:
    _, mount_id, inode = _fdinfo(descriptor)
    _need(inode == os.fstat(descriptor).st_ino)
    matches = []
    for line in _read(Path("/proc/self/mountinfo"), _MAX_MOUNT_BYTES).splitlines():
        fields = line.split()
        _need(len(fields) >= _MIN_MOUNT_FIELDS)
        if fields[0] == str(mount_id).encode():
            after = line.partition(b" - ")[2].split()
            _need(len(after) >= _MIN_MOUNT_AFTER)
            matches.append(after[0].decode("ascii"))
    _need(len(matches) == 1 and matches[0] in _LOCAL_FILESYSTEMS)


def _protected_bytes(descriptor: int, maximum: int) -> bytes:
    info = os.fstat(descriptor)
    _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1)
    _need(stat.S_IMODE(info.st_mode) in {0o400, 0o440})
    _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY)
    _need(0 < info.st_size <= maximum)
    _local_descriptor(descriptor)
    raw = os.pread(descriptor, maximum + 1, 0)
    _need(len(raw) == info.st_size and _metadata(os.fstat(descriptor)) == _metadata(info))
    return raw


def _program(raw: bytes) -> dict[str, Any]:
    """The same closed helper-program1 grammar, without a package import."""
    _need(type(raw) is bytes and 0 < len(raw) <= _MAX_PROGRAM_BYTES)
    value = json.loads(raw, object_pairs_hook=_unique)
    _need(
        type(value) is dict
        and set(value)
        == {
            "schema_version",
            "controller_id",
            "selection_digest",
            "profile",
            "backend_profile",
            "stage",
            "helpers",
        }
    )
    _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
    _need(
        type(value["controller_id"]) is str
        and re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", value["controller_id"])
    )
    _digest(value["selection_digest"])
    _need(type(value["profile"]) is str and value["profile"] in {"native", "rootless"})
    _need(type(value["backend_profile"]) is str and value["backend_profile"] == _BACKEND)
    helpers = _object(value["helpers"], set(_HELPERS))
    inputs = (value["stage"], *(helpers[name] for name in _HELPERS))
    paths = []
    for source in inputs:
        entry = _object(source, {"path", "sha256"})
        paths.append(_path(entry["path"]))
        _digest(entry["sha256"])
    _need(len(set(paths)) == len(paths))
    return cast("dict[str, Any]", value)


def _source_name(descriptor: int, text: str) -> None:
    path = Path(_path(text))
    _need(Path(f"/proc/self/fd/{descriptor}").readlink() == path)
    parent = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for component in path.parts[1:-1]:
            child = os.open(
                component, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent
            )
            os.close(parent)
            parent = child
            info = os.fstat(parent)
            _need(info.st_uid == 0 and (not info.st_mode & 0o022 or info.st_mode & stat.S_ISVTX))
        named = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        _need(_metadata(named) == _metadata(os.fstat(descriptor)))
    finally:
        os.close(parent)


def _capture_sources(launch: dict[str, Any], stage_fd: int) -> dict[str, bytes]:
    """Capture every actual input before a single protected helper is compiled."""
    _need(stage_fd == launch["stage_fd"] and __file__ == f"/proc/self/fd/{stage_fd}")
    program_fd = launch["program_fd"]
    program_body = _protected_bytes(program_fd, _MAX_PROGRAM_BYTES)
    _need(hashlib.sha256(program_body).hexdigest() == launch["program_sha256"])
    program = _program(program_body)
    _source_name(program_fd, str(Path(f"/proc/self/fd/{program_fd}").readlink()))
    captured = {"program": program_body}
    physical = {(os.fstat(program_fd).st_dev, os.fstat(program_fd).st_ino)}
    total = len(program_body)
    for name, descriptor, expected in (
        ("stage", stage_fd, program["stage"]),
        *((name, launch["helpers"][name]["fd"], program["helpers"][name]) for name in _HELPERS),
    ):
        if name != "stage":
            _need(launch["helpers"][name]["sha256"] == expected["sha256"])
        raw = _protected_bytes(descriptor, _MAX_SOURCE_BYTES)
        _need(hashlib.sha256(raw).hexdigest() == expected["sha256"])
        _source_name(descriptor, expected["path"])
        info = os.fstat(descriptor)
        identity = info.st_dev, info.st_ino
        _need(identity not in physical)
        physical.add(identity)
        total += len(raw)
        _need(total <= _MAX_SOURCE_TOTAL)
        captured[name] = raw
    return captured


def _load_helpers(captured: dict[str, bytes]) -> dict[str, types.ModuleType]:
    _need(set(captured) == {"program", "stage", *_HELPERS})
    _need(not any(name == "hfcache" or name.startswith("hfcache.") for name in sys.modules))
    package = types.ModuleType("hfcache")
    package.__path__ = []
    sys.modules["hfcache"] = package
    modules = {}
    for name in _HELPERS:
        identity = "hfcache." + name
        module = types.ModuleType(identity)
        module.__file__, module.__package__ = "<Root-captured-" + name + ">", "hfcache"
        sys.modules[identity] = module
        setattr(package, name, module)
        exec(compile(captured[name], module.__file__, "exec"), module.__dict__)  # noqa: S102 - all bodies captured/hash-matched first
        modules[name] = module
    return modules


def _pipe(descriptor: int, access: int) -> tuple[int, int]:
    info = os.fstat(descriptor)
    _need(stat.S_ISFIFO(info.st_mode) and info.st_uid == 0)
    _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == access)
    return info.st_dev, info.st_ino


def _control_pipes(attachment: int, effect: int, ready: int) -> None:
    identities = (
        _pipe(attachment, os.O_RDONLY),
        _pipe(effect, os.O_RDONLY),
        _pipe(ready, os.O_WRONLY),
    )
    _need(len(set(identities)) == _CONTROL_PIPES)
    os.set_blocking(ready, False)  # A readiness byte cannot block on a full pipe.


def _root_identity(path: str) -> tuple[int, ...]:
    descriptor = os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        info = os.fstat(descriptor)
        _need(info.st_uid == 0 and not info.st_mode & (0o022 | stat.S_ISVTX))
        return (*_metadata(info)[:5], _fdinfo(descriptor)[1])
    finally:
        os.close(descriptor)


def _host_root_view() -> None:
    own = _root_identity("/")
    for path in ("/proc/1/root", "/proc/self/root", "/proc/thread-self/root"):
        _need(_root_identity(path) == own)


def _namespace_snapshot() -> tuple[tuple[int, ...], ...]:
    result = []
    for name in _NAMESPACES:
        own = Path("/proc/self/ns/" + name).stat()
        thread = Path("/proc/thread-self/ns/" + name).stat()
        _need((own.st_dev, own.st_ino) == (thread.st_dev, thread.st_ino))
        result.append((own.st_dev, own.st_ino))
    return (*result, _root_identity("/"))


def _group(
    launch: dict[str, Any], modules: dict[str, types.ModuleType]
) -> tuple[tuple[int, ...], ...]:
    groups = modules["storage_provider_cgroup"]
    helpers = modules["storage_provider_helper_cgroup"]
    groups.ProtectedProviderCgroupParent._mount_proof()
    helpers._host_namespaces(os.getpid())
    helpers._singleton_task(os.getpid())
    _host_root_view()
    _need(_read(Path("/proc/self/cgroup")).strip() == ("0::" + launch["cgroup"]).encode())
    descriptor, _ = groups._directory(Path("/sys/fs/cgroup" + launch["cgroup"]))
    try:
        _need(groups._at(descriptor, "cgroup.type").strip() == b"domain")
        for key in ("cgroup.procs", "cgroup.threads"):
            _need(groups._at(descriptor, key).split() == [str(os.getpid()).encode()])
        with os.scandir(Path("/sys/fs/cgroup" + launch["cgroup"])) as entries:
            for count, entry in enumerate(entries):
                _need(count < _MAX_CGROUP_FILES and not entry.is_dir(follow_symlinks=False))
    finally:
        os.close(descriptor)
    return _namespace_snapshot()


def _pin(
    launch: dict[str, Any],
    bootstrap: Any,  # noqa: ANN401 - concrete type exists only in the captured helper namespace
    modules: dict[str, types.ModuleType],
) -> tuple[bytes, tuple[int, ...]]:
    donor, pin = launch["donor"], launch["pin_fd"]
    groups, helpers = modules["storage_provider_cgroup"], modules["storage_provider_helper_cgroup"]
    _need(os.getppid() == donor["pid"])
    groups._pidfd_identity(donor["pidfd"], donor["pid"])
    _need(not groups._poll(donor["pidfd"]) and groups._start(donor["pid"]) == donor["start_ticks"])
    donor_status = {}
    for line in _read(Path(f"/proc/{donor['pid']}/status")).decode().splitlines():
        key, _, value = line.partition(":")
        _need(key not in donor_status)
        donor_status[key] = value.split()
    _need(donor_status.get("Uid") == ["0"] * 4 and donor_status.get("NSpid") == [str(donor["pid"])])
    info = os.fstat(pin)
    settings = bootstrap.settings
    _need((info.st_dev, info.st_ino) == (settings.archive_lock_device, settings.archive_lock_inode))
    _need(
        (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode), info.st_nlink)
        == (settings.service_uid, settings.service_gid, 0o600, 1)
    )
    parent = modules["storage_provider_bootstrap"]._directory(
        settings.archive_lock.parent, owner_uid=settings.service_uid
    )
    try:
        named = os.stat(settings.archive_lock.name, dir_fd=parent, follow_symlinks=False)
        _need(_metadata(named)[:6] == _metadata(info)[:6])
    finally:
        os.close(parent)
    donor_raw = _read(Path(f"/proc/{donor['pid']}/fdinfo/{donor['lock_fd']}"))
    inherited = _read(Path(f"/proc/self/fdinfo/{pin}"))
    helpers._same_pin(donor_raw, inherited, info, donor["pid"])
    return donor_raw, _metadata(info)[:6]


def _target_lineage(rows: tuple[Any, ...], target: PurePosixPath) -> tuple[Any, ...]:
    _need(not any(row.mount_point.is_relative_to(target) for row in rows))
    ancestors = [row for row in rows if target.is_relative_to(row.mount_point)]
    _need(ancestors and len({row.mount_point for row in ancestors}) == len(ancestors))
    _need(all(row.filesystem_type in _LOCAL_FILESYSTEMS for row in ancestors))
    visible = max(ancestors, key=lambda row: len(row.mount_point.parts))
    by_id = {row.mount_id: row for row in rows}
    chain = []
    current = visible.mount_id
    while current in by_id:
        _need(not any(row.mount_id == current for row in chain))
        row = by_id[current]
        _need(target.is_relative_to(row.mount_point) and row.filesystem_type in _LOCAL_FILESYSTEMS)
        chain.append(row)
        current = row.parent_id
    _need(chain[-1].mount_point == PurePosixPath("/"))
    _need({row.mount_id for row in ancestors} == {row.mount_id for row in chain})
    physical = visible.root / target.relative_to(visible.mount_point)
    _need(
        not any(
            row.mount_id != visible.mount_id
            and row.device == visible.device
            and (row.root.is_relative_to(physical) or physical.is_relative_to(row.root))
            for row in rows
        )
    )
    return tuple(reversed(chain))


def _target(
    launch: dict[str, Any],
    operation: Any,  # noqa: ANN401 - captured protocol type, never imported from the application
    modules: dict[str, types.ModuleType],
) -> None:
    target = launch["target"]
    path = Path(target["path"])
    _need(operation.mountpoint == str(path))
    mounts = modules["storage_mounts"]
    snapshots = tuple(
        mounts.parse_mountinfo(_read(Path(name), _MAX_MOUNT_BYTES))
        for name in ("/proc/1/mountinfo", "/proc/self/mountinfo")
    )
    host, own = (_target_lineage(rows, PurePosixPath(path)) for rows in snapshots)
    _need(host == own)
    descriptor = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        components = path.parts[1:]
        for index, component in enumerate((*components, None)):
            info = os.fstat(descriptor)
            _need(
                stat.S_ISDIR(info.st_mode)
                and info.st_uid == 0
                and not info.st_mode & (0o022 | stat.S_ISVTX)
            )
            if component is None:
                break
            if index == len(components) - 1:
                _need(tuple(target["parent_identity"]) == _metadata(info)[:5])
            child = os.open(
                component,
                os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=descriptor,
            )
            os.close(descriptor)
            descriptor = child
        info = os.fstat(descriptor)
        inherited = os.fstat(target["fd"])
        _need(_metadata(info)[:5] == _metadata(inherited)[:5] == tuple(target["identity"]))
        flags, mount_id, inode = _fdinfo(target["fd"])
        # pass_fds clears the child's FD_CLOEXEC; O_PATH/path-access flags remain.
        _need(flags == os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
        _need(mount_id == target["mount_id"] == own[-1].mount_id and inode == inherited.st_ino)
        _need((os.major(inherited.st_dev), os.minor(inherited.st_dev)) == own[-1].device)
        _need(Path(f"/proc/self/fd/{target['fd']}").readlink() == path)
        listing = os.open(
            ".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=target["fd"]
        )
        try:
            _need(_metadata(os.fstat(listing)) == _metadata(inherited))
            with os.scandir(listing) as entries:
                _need(next(entries, None) is None)
        finally:
            os.close(listing)
    finally:
        os.close(descriptor)
    final = tuple(
        mounts.parse_mountinfo(_read(Path(name), _MAX_MOUNT_BYTES))
        for name in ("/proc/1/mountinfo", "/proc/self/mountinfo")
    )
    _need(final == snapshots)


def _resolve_ipv4(server: str) -> str:
    if all(character in "0123456789." for character in server):
        address = IPv4Address(server)
        _need(str(address) == server and int(address) != 0)
        return str(address)
    answers = socket.getaddrinfo(
        server, _NFS_PORT, socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP
    )
    _need(0 < len(answers) <= _MAX_DNS_ANSWERS)
    addresses = set()
    for family, kind, protocol, _canonical, endpoint in answers:
        _need(
            family == socket.AF_INET
            and kind == socket.SOCK_STREAM
            and protocol == socket.IPPROTO_TCP
        )
        _need(
            type(endpoint) is tuple
            and len(endpoint) == _SOCKADDR_LENGTH
            and endpoint[1] == _NFS_PORT
        )
        address = IPv4Address(endpoint[0])
        _need(str(address) == endpoint[0] and int(address) != 0)
        addresses.add(str(address))
    _need(len(addresses) == 1)
    return addresses.pop()


def _fd_inventory(expected: set[int]) -> None:
    # scandir owns one live temporary directory descriptor while iterating. The
    # only extra slot must identify precisely that proc FD directory; a second
    # unknown copy, ordinary inode or socket refuses rather than being closed.
    directory = Path("/proc/self/fd").stat()
    seen, temporary = set(), []
    with os.scandir("/proc/self/fd") as entries:
        for count, entry in enumerate(entries):
            _need(count <= len(expected) and entry.name.isdecimal())
            descriptor = int(entry.name)
            seen.add(descriptor)
            if descriptor not in expected:
                info = os.fstat(descriptor)
                _need(
                    stat.S_ISDIR(info.st_mode)
                    and (info.st_dev, info.st_ino) == (directory.st_dev, directory.st_ino)
                )
                _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY)
                temporary.append(descriptor)
        _need(len(temporary) == 1 and seen == expected | set(temporary))


def _no_shared_writes() -> None:
    for line in _read(Path("/proc/self/maps"), _MAX_MOUNT_BYTES).splitlines():
        fields = line.split()
        _need(len(fields) >= _MIN_MAP_FIELDS and len(fields[1]) == _MAP_PERMISSIONS)
        _need(not (fields[1][1:2] == b"w" and fields[1][3:4] == b"s"))


class _CapabilityHeader(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]


class _CapabilityData(ctypes.Structure):
    _fields_ = [
        ("effective", ctypes.c_uint32),
        ("permitted", ctypes.c_uint32),
        ("inheritable", ctypes.c_uint32),
    ]


def _drop() -> None:
    library = ctypes.CDLL(None, use_errno=True)
    library.prctl.argtypes = [
        ctypes.c_int,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
    ]
    library.prctl.restype = ctypes.c_int
    library.capset.argtypes = [ctypes.POINTER(_CapabilityHeader), ctypes.POINTER(_CapabilityData)]
    library.capset.restype = ctypes.c_int
    maximum = int(_read(Path("/proc/sys/kernel/cap_last_cap")).strip())
    _need(_SYS_ADMIN <= maximum <= _MAX_CAPABILITY)
    os.setgroups([])
    os.setresgid(0, 0, 0)
    _need(library.prctl(47, 4, 0, 0, 0) == 0)  # Clear ambient before dropping SETPCAP.
    for capability in range(maximum + 1):
        if capability != _SYS_ADMIN:
            _need(library.prctl(24, capability, 0, 0, 0) == 0)
    header = _CapabilityHeader(0x20080522, 0)
    values = (_CapabilityData * 2)()
    values[0].effective = values[0].permitted = 1 << _SYS_ADMIN
    _need(library.capset(ctypes.byref(header), values) == 0)
    _need(library.prctl(38, 1, 0, 0, 0) == 0)


def _self_retained(
    launch: dict[str, Any],
    modules: dict[str, types.ModuleType],
    namespaces: tuple[tuple[int, ...], ...],
    pin: tuple[bytes, tuple[int, ...]],
) -> None:
    groups, helpers = modules["storage_provider_cgroup"], modules["storage_provider_helper_cgroup"]
    donor_raw, identity = pin
    _need(_namespace_snapshot() == namespaces)
    _need(_read(Path("/proc/self/cgroup")).strip() == ("0::" + launch["cgroup"]).encode())
    helpers._singleton_task(os.getpid())
    helpers._privileged_status(_read(Path("/proc/self/status")), os.getpid())
    donor = launch["donor"]
    _need(not groups._poll(donor["pidfd"]))
    groups._pidfd_identity(donor["pidfd"], donor["pid"])
    info = os.fstat(launch["pin_fd"])
    _need(_metadata(info)[:6] == identity)
    helpers._same_pin(
        donor_raw, _read(Path(f"/proc/self/fdinfo/{launch['pin_fd']}")), info, donor["pid"]
    )


def _argument_fd(value: str) -> int:
    _need(re.fullmatch(r"[1-9][0-9]{0,6}", value))
    number = _descriptor(int(value))
    _need(str(number) == value)
    return number


def _canonical_message(launch: dict[str, Any], protocol: types.ModuleType) -> Any:  # noqa: ANN401 - captured type
    # message_json is unframed canonical JSON. Only encode_request constructs
    # the private frame consumed by decode_request; do not feed raw JSON to it.
    message = protocol.decode_request(protocol.encode_request(_envelope(launch["message_json"])))
    _need(message.canonical_bytes.decode("utf-8") == launch["message_json"])
    return message


def _effect_abort(descriptor: int) -> None:
    """One bounded read: EOF is abort, every attempted effect byte refuses."""
    _need(not os.read(descriptor, 1))


_FAILURE_PHASES = {
    b"C": "control-pipes",
    b"A": "attachment",
    b"L": "launch",
    b"S": "source-capture",
    b"M": "captured-modules",
    b"B": "bootstrap",
    b"Q": "program-request-scope",
    b"G": "cohort-root-namespace",
    b"P": "original-pin-donor",
    b"T": "target",
    b"N": "address-arguments",
    b"I": "descriptor-mapping-inventory",
    b"V": "fresh-pre-drop-checks",
    b"D": "capability-drop",
    b"F": "filter-install",
    b"R": "restricted-self-checks",
    b"W": "prepared-byte-write",
    b"E": "effect-abort-gate",
    b"Z": "post-abort-self-checks",
}


def _report_failure(descriptor: int | None, phase: bytes) -> None:
    """Best-effort fixed private F+phase receipt, never error text or authority."""
    if descriptor is None or type(phase) is not bytes or phase not in _FAILURE_PHASES:
        return
    try:
        _pipe(descriptor, os.O_WRONLY)
        _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_NONBLOCK)
        os.write(descriptor, b"F" + phase)  # At most one atomic nonblocking two-byte attempt.
    except (OSError, ValueError):
        pass  # Failure to record cannot authorize retries or disclose diagnostics.


class _EntryParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message  # The fixed entry never echoes supplied arguments or paths.
        raise ProviderHelperStageError


def main(argv: list[str] | None = None) -> int:  # noqa: PLR0915 - explicit fixed diagnostic/guard sequence
    """Fixed PREPARED/abort entry only; every attempted effect remains refused."""
    if os.getresuid() != (0, 0, 0):
        return 70
    diagnostic = None
    phase = b"C"
    try:
        _need(sys.flags.isolated == 1 and sys.flags.no_site == 1 and sys.dont_write_bytecode)
        parser = _EntryParser(allow_abbrev=False, add_help=False)
        for name in ("launch-fd", "stage-fd", "attachment-fd", "effect-fd", "ready-fd"):
            parser.add_argument("--" + name, type=_argument_fd, required=True)
        args = parser.parse_args(argv)
        external = (
            args.launch_fd,
            args.stage_fd,
            args.attachment_fd,
            args.effect_fd,
            args.ready_fd,
        )
        _need(len(set(external)) == len(external))
        _pipe(args.ready_fd, os.O_WRONLY)
        os.set_blocking(args.ready_fd, False)
        diagnostic = args.ready_fd  # Only an actual qualified Root writer can receive F+phase.
        _control_pipes(args.attachment_fd, args.effect_fd, args.ready_fd)
        phase = b"A"
        attachment = os.read(args.attachment_fd, 1)
        if not attachment:
            return 0  # EOF is clean abort, never a process-stop/effect assertion.
        _need(attachment == b"1")
        phase = b"L"
        raw = _protected_bytes(args.launch_fd, MAX_HELPER_LAUNCH_BYTES)
        launch = cast(
            "dict[str, Any]",
            require_stage_descriptors(
                raw,
                launch_fd=args.launch_fd,
                attachment_fd=args.attachment_fd,
                effect_fd=args.effect_fd,
                ready_fd=args.ready_fd,
            ),
        )
        _need(launch["phase"] in {"mount-archive", "mount-control"})
        phase = b"S"
        captured = _capture_sources(launch, args.stage_fd)
        phase = b"M"
        modules = _load_helpers(captured)
        phase = b"B"
        bootstrap = modules["storage_provider_bootstrap"].ProtectedProviderBootstrap(
            Path(launch["bootstrap_path"])
        )
        _need(hashlib.sha256(bootstrap._file.body).hexdigest() == launch["bootstrap_sha256"])
        phase = b"Q"
        program = _program(captured["program"])
        _need(
            (program["controller_id"], program["selection_digest"], program["profile"])
            == (
                bootstrap.settings.scope.controller_id,
                bootstrap.settings.selection_digest,
                bootstrap.settings.profile,
            )
        )
        message = _canonical_message(launch, modules["storage_provider_protocol"])
        operation = (
            bootstrap.authorize_control(message)
            if launch["phase"] == "mount-control"
            else bootstrap.authorize(message)
        )
        phase = b"G"
        namespaces = _group(launch, modules)
        phase = b"P"
        pin = _pin(launch, bootstrap, modules)
        phase = b"T"
        _target(launch, operation, modules)
        phase = b"N"
        address = _resolve_ipv4(operation.server)
        arguments = modules["storage_provider_nfs4_arguments"].build_nfs4_mount_arguments(
            operation, address, profile=program["backend_profile"]
        )
        _need(arguments.target.decode("ascii") == launch["target"]["path"])
        phase = b"I"
        expected = {
            0,
            1,
            2,
            *external,
            launch["program_fd"],
            launch["pin_fd"],
            launch["donor"]["pidfd"],
            launch["target"]["fd"],
            *(launch["helpers"][name]["fd"] for name in _HELPERS),
        }
        _fd_inventory(expected)
        _no_shared_writes()
        phase = b"V"
        # Last full-capability child check; parent must recheck before release.
        bootstrap.validate()
        _target(launch, operation, modules)  # DNS may have blocked; no stale local-target check.
        _need(_group(launch, modules) == namespaces)
        phase = b"D"
        _drop()
        phase = b"F"
        modules["storage_provider_helper_filter"].restrict_helper(
            pin_fd=launch["pin_fd"], output_fds=(args.ready_fd,), effect="mount"
        )
        phase = b"R"
        _self_retained(launch, modules, namespaces, pin)
        _fd_inventory(expected)
        _no_shared_writes()
        phase = b"W"
        _need(os.write(args.ready_fd, b"R") == 1)
        phase = b"E"
        _effect_abort(args.effect_fd)
        phase = b"Z"
        _self_retained(launch, modules, namespaces, pin)
    except Exception:  # noqa: BLE001 - fixed isolated refusal without protected diagnostics
        _report_failure(diagnostic, phase)
        return 70
    else:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
