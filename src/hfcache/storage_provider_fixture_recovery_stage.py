"""Closed recovery launches and fixed captured unmount child entry (INV026, ADR180/181).

Python3.12 stdlib only before every protected source is captured. Launch facts
grant no parent release, installed profile, initialization, drain or adoption.
"""

# Pure guards are reused only from the completely captured protected namespace.
# ruff: noqa: SLF001

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import time
import types
from ipaddress import IPv4Address
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn, cast

MAX_RECOVERY_LAUNCH_BYTES = 256 * 1024
_UNMOUNT_VERSION = 2
_RECONCILED_VERSION = 3
_MAX_ADMISSION = 16 * 1024
_MAX_FD = 1048575
_MAX_INTEGER = 2**64 - 1
_MAX_PID = 2**31 - 1
_MAX_UID = 2**32 - 2
_DIGEST = r"[a-f0-9]{64}"
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_PROFILE = "linux-nfs4.2-tcp-sys-v1"
_HELPERS = (
    "authority_guard",
    "storage_mounts",
    "storage_provider_protocol",
    "storage_provider_bootstrap",
    "storage_provider_cgroup",
    "storage_provider_helper_cgroup",
    "storage_provider_helper_filter",
    "storage_provider_nfs4_arguments",
    "storage_provider_nfs4_syscall",
    "storage_provider_fixture_plan",
    "storage_provider_journal",
    "storage_provider_fixture_journal",
    "storage_provider_fixture_outcome",
    "storage_provider_helper_stage",
    "storage_provider_fixture_recovery_filter",
)
_PHASES = frozenset({"mount-export", "mount-archive", "unmount-export", "unmount-archive"})
_FIELDS = {
    "schema_version",
    "kind",
    "scope",
    "old_admission_json",
    "approval_fd",
    "approval_sha256",
    "plan_fd",
    "plan_sha256",
    "program_fd",
    "program_sha256",
    "helpers",
    "original_pin_fd",
    "recovery_pin_fd",
    "old_owner_pidfd",
    "old_owner",
    "supervisor",
    "target",
    "mount",
    "prepared_ipv4",
    "cgroup",
}
_TARGET_FIELDS = {
    "plan_id",
    "plan_sha256",
    "attempt_id",
    "admission_sha256",
    "binding_index",
    "mountpoint",
    "managed_base",
    "ancestry",
    "target",
    "target_metadata",
    "host_mount",
    "executor_mount",
    "geometry_digest",
    "process_root_identity",
}
_MOUNT_FIELDS = {
    "mount_id",
    "parent_id",
    "device",
    "root",
    "mount_point",
    "filesystem_type",
    "source",
    "options",
    "super_options",
    "optional_fields",
}
_REQUIRED = frozenset({"hard", "nodev", "noexec", "nosuid", "rw", "vers=4.2"})
_LOCAL = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_PARENT_PATH_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_LISTING_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# Fixed Linux x86_64 backend: fdinfo reports the implicit kernel O_LARGEFILE bit
# even though Python's userspace os.O_LARGEFILE constant is zero.
_KERNEL_LARGEFILE = 0o100000
_IPV4_PARTS = 4
_IPV4_OCTET = 255
_MAX_EXPORT = 1024
_DEVICE_FIELDS = 2
_MAX_MOUNT_TEXT = 4096
_MAX_OPTIONS = 64
_MAX_OPTION_TEXT = 256
_MAX_ANCESTRY = 64
_MIN_MOUNT_PREFIX = 10
_MIN_MOUNT_SUFFIX = 3
_SOURCE_PAIR = 2
_RESULT_FRAME = 2052
_FRAME_PREFIX = 4
_MIN_MOUNT_FIELDS = 6
_MIN_MOUNT_TAIL = 3
_LOCK_MODE = 0o600
_CONTROL_COUNT = 4
_CUSTODY_ROOT = Path("/var/tmp")  # noqa: S108 - fixed protected ADR181 custody root


class FixtureRecoveryStageError(ValueError):
    """Fixed refusal without input, source, protected path or native text."""


def _need(value: object) -> None:
    if not value:
        raise FixtureRecoveryStageError


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def _object(value: object, fields: set[str]) -> dict[str, Any]:
    _need(type(value) is dict and set(value) == fields)
    return cast("dict[str, Any]", value)


def _integer(value: object, minimum: int = 0, maximum: int = _MAX_INTEGER) -> int:
    _need(type(value) is int and minimum <= value <= maximum)
    return cast("int", value)


def _text(value: object, pattern: str, maximum: int) -> str:
    _need(type(value) is str and len(value) <= maximum and re.fullmatch(pattern, value))
    return cast("str", value)


def _descriptor(value: object) -> int:
    return _integer(value, 3, _MAX_FD)


def _digest(value: object) -> str:
    return _text(value, _DIGEST, 64)


def _path(value: object, *, root: bool = False) -> str:
    text = _text(value, r"/[A-Za-z0-9_./-]*", 4095)
    _need(str(PurePosixPath(text)) == text and ".." not in PurePosixPath(text).parts)
    _need(root or text != "/")
    return text


def _identity(value: object, count: int = 5) -> None:
    _need(type(value) is list and len(value) == count)
    values = cast("list[int]", value)
    for number in values:
        _integer(number)
    _need(stat.S_ISDIR(values[2]) and not values[2] & (0o022 | stat.S_ISVTX) and values[3] == 0)
    _integer(values[4], 0, _MAX_UID)


def _binding(value: object) -> None:
    row = _object(
        value, {"server", "export", "mount_options", "capacity_domain", "capacity_policy_version"}
    )
    server = _text(row["server"], r"[a-z0-9.-]+", 253)
    labels = server.split(".")
    _need(all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", item) for item in labels))
    if re.fullmatch(r"[0-9.]+", server):
        _need(
            len(labels) == _IPV4_PARTS
            and all(str(int(item)) == item and 0 <= int(item) <= _IPV4_OCTET for item in labels)
        )
        _need(any(int(item) for item in labels))
    _path(row["export"])
    _need(len(row["export"]) <= _MAX_EXPORT)
    options = row["mount_options"]
    _need(type(options) is list and all(type(item) is str for item in options))
    _need(
        options == sorted(set(options)) and _REQUIRED <= set(options) <= _REQUIRED | {"nconnect=4"}
    )
    _text(row["capacity_domain"], r"[a-z0-9][a-z0-9-]{0,63}", 64)
    _integer(row["capacity_policy_version"], 1, 9_007_199_254_740_991)


def _admission(value: object) -> tuple[dict[str, Any], str]:
    _need(type(value) is str)
    raw = cast("str", value).encode("utf-8")
    _need(0 < len(raw) <= _MAX_ADMISSION)
    envelope = _object(json.loads(raw, object_pairs_hook=_unique), {"body", "sha256"})
    _need(_canonical(envelope) == raw)
    body = _object(
        envelope["body"],
        {
            "schema_version",
            "kind",
            "plan_id",
            "plan_sha256",
            "program_profile_sha256",
            "boot_id",
            "attempt_id",
            "binding_index",
            "binding",
            "target",
            "child_name",
            "archive_id",
            "owner",
            "lease",
            "event_limit",
            "event_bytes",
            "reservation_bytes",
        },
    )
    digest = hashlib.sha256(_canonical(body)).hexdigest()
    _need(_digest(envelope["sha256"]) == digest)
    _need(type(body["schema_version"]) is int and body["schema_version"] == 1)
    _need(body["kind"] == "operator-fixture-admission")
    plan_id = _text(body["plan_id"], r"[0-9a-f]{12}", 12)
    _digest(body["plan_sha256"])
    _digest(body["program_profile_sha256"])
    _text(body["boot_id"], _UUID, 36)
    _text(body["attempt_id"], r"[0-9a-f]{32}", 32)
    index = _integer(body["binding_index"], 0, 1)
    _binding(body["binding"])
    _need(body["target"] == f"/run/hfcache-stage3-fixture-{plan_id}/managed/binding-{index}")
    _text(body["child_name"], r"\.hfcache-stage3-" + plan_id + "-" + r"[0-9a-f]{32}", 64)
    _text(body["archive_id"], _UUID, 36)
    owner = _object(body["owner"], {"pid", "start_ticks"})
    _integer(owner["pid"], 2, _MAX_PID)
    _integer(owner["start_ticks"], 1)
    lease = _object(
        body["lease"],
        {
            "device",
            "inode",
            "mode",
            "uid",
            "gid",
            "nlink",
            "descriptor",
            "fdinfo_sha256",
            "parent_identity",
        },
    )
    _integer(lease["device"], 1)
    _integer(lease["inode"], 1)
    _need(type(lease["mode"]) is int and lease["mode"] == stat.S_IFREG | 0o600)
    _need(type(lease["nlink"]) is int and lease["nlink"] == 1)
    _integer(lease["uid"], 1, _MAX_UID)
    _integer(lease["gid"], 1, _MAX_UID)
    _descriptor(lease["descriptor"])
    _digest(lease["fdinfo_sha256"])
    _identity(lease["parent_identity"])
    for name, expected in (
        ("event_limit", 96),
        ("event_bytes", 16384),
        ("reservation_bytes", 97 * 16384),
    ):
        _need(type(body[name]) is int and body[name] == expected)
    return body, digest


def _directory_fact(value: object) -> dict[str, Any]:
    row = _object(value, {"name", "identity", "mount_id", "flags"})
    name = _text(row["name"], r"/|[A-Za-z0-9_.-]+", 255)
    _need(name not in {".", ".."})
    _identity(row["identity"])
    _integer(row["mount_id"], 1)
    _need(type(row["flags"]) is int and row["flags"] == _PARENT_PATH_FLAGS)
    return row


def _mount(value: object, *, nfs: bool = False) -> dict[str, Any]:
    row = _object(value, _MOUNT_FIELDS)
    _integer(row["mount_id"], 1)
    _integer(row["parent_id"], 1)
    _need(type(row["device"]) is list and len(row["device"]) == _DEVICE_FIELDS)
    for number in row["device"]:
        _integer(number)
    _path(row["root"], root=True)
    _path(row["mount_point"], root=True)
    _need(type(row["filesystem_type"]) is str)
    _need(row["filesystem_type"] == "nfs4" if nfs else row["filesystem_type"] in _LOCAL)
    _need(
        type(row["source"]) is str
        and 0 < len(row["source"]) <= _MAX_MOUNT_TEXT
        and "\0" not in row["source"]
    )
    for name in ("options", "super_options", "optional_fields"):
        entries = row[name]
        _need(type(entries) is list and len(entries) <= _MAX_OPTIONS)
        _need(
            all(
                type(item) is str and 0 < len(item) <= _MAX_OPTION_TEXT and "\0" not in item
                for item in entries
            )
        )
        _need(len(set(entries)) == len(entries))
    return row


def _target(value: object, body: dict[str, Any], admission_digest: str) -> None:
    row = _object(value, {"fd", "facts"})
    _descriptor(row["fd"])
    facts = _object(row["facts"], _TARGET_FIELDS)
    for name in ("plan_id", "plan_sha256", "attempt_id", "binding_index"):
        _need(type(facts[name]) is type(body[name]) and facts[name] == body[name])
    _need(facts["admission_sha256"] == admission_digest)
    _need(facts["mountpoint"] == body["target"])
    base = str(PurePosixPath(body["target"]).parent)
    _need(facts["managed_base"] == base)
    ancestry = facts["ancestry"]
    names = [str(item) for item in reversed(PurePosixPath(base).parents)] + [base]
    _need(type(ancestry) is list and len(ancestry) == len(names) and len(names) <= _MAX_ANCESTRY)
    for name, entry in zip(names, ancestry, strict=True):
        _need(_directory_fact(entry)["name"] == (PurePosixPath(name).name or "/"))
    target = _directory_fact(facts["target"])
    _need(target["name"] == PurePosixPath(body["target"]).name)
    _need(len({tuple(entry["identity"][:2]) for entry in (*ancestry, target)}) == len(ancestry) + 1)
    metadata = facts["target_metadata"]
    _identity(metadata, 9)
    _need(metadata[:5] == target["identity"] and metadata[5] >= 1)
    _need(_mount(facts["host_mount"]) == _mount(facts["executor_mount"]))
    _digest(facts["geometry_digest"])
    _identity(facts["process_root_identity"], 6)
    _need(facts["process_root_identity"][:5] == ancestry[0]["identity"])


_RECOVERY_SCOPE_FIELDS = {"old_scope", "recovery_id", "execution_id", "cleanup_number"}
_OLD_SCOPE_FIELDS = {
    "plan_id",
    "plan_sha256",
    "attempt_id",
    "admission_sha256",
    "launch_sha256",
    "binding_index",
    "phase",
}


def _recovery_scope(value: object, body: dict[str, Any], digest: str) -> dict[str, Any]:
    scope = _object(value, _RECOVERY_SCOPE_FIELDS)
    old = _object(scope["old_scope"], _OLD_SCOPE_FIELDS)
    for name in ("plan_id", "plan_sha256", "attempt_id", "binding_index"):
        _need(type(old[name]) is type(body[name]) and old[name] == body[name])
    _need(old["admission_sha256"] == digest and old["phase"] == "mount-export")
    _digest(old["launch_sha256"])
    _text(scope["recovery_id"], r"[a-f0-9]{32}", 32)
    _text(scope["execution_id"], r"[a-f0-9]{32}", 32)
    _integer(scope["cleanup_number"], 2, 3)
    return scope


def decode_recovery_launch(raw: bytes) -> dict[str, Any]:
    """Strict recovery-launch1 data only; parsed facts never construct an owner."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_RECOVERY_LAUNCH_BYTES)
        row = _object(json.loads(raw, object_pairs_hook=_unique), _FIELDS)
        _need(_canonical(row) + b"\n" == raw)
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["kind"] == "operator-fixture-recovery-launch")
        body, digest = _admission(row["old_admission_json"])
        scope = _recovery_scope(row["scope"], body, digest)
        _need(_digest(row["plan_sha256"]) == body["plan_sha256"])
        _digest(row["approval_sha256"])
        _digest(row["program_sha256"])
        old = _object(
            row["old_owner"],
            {
                "pid",
                "start_ticks",
                "flock_creator_pid",
                "broker_cgroup",
                "broker_identity",
                "parent_cgroup",
                "parent_identity",
            },
        )
        _need(type(old["pid"]) is int and old["pid"] == body["owner"]["pid"])
        _need(
            type(old["start_ticks"]) is int and old["start_ticks"] == body["owner"]["start_ticks"]
        )
        _need(type(old["flock_creator_pid"]) is int and old["flock_creator_pid"] == old["pid"])
        parent = f"/system.slice/hfcache-storage-provider-test-{body['plan_id']}.service"
        _need(old["parent_cgroup"] == parent and old["broker_cgroup"] == parent + "/broker")
        _identity(old["broker_identity"])
        _identity(old["parent_identity"])
        supervisor = _object(
            row["supervisor"], {"pid", "start_ticks", "original_pin_fd", "recovery_pin_fd", "pidfd"}
        )
        _integer(supervisor["pid"], 2, _MAX_PID)
        _integer(supervisor["start_ticks"], 1)
        _need(supervisor["pid"] != old["pid"])
        for name in ("original_pin_fd", "recovery_pin_fd", "pidfd"):
            _descriptor(supervisor[name])
        _need(supervisor["original_pin_fd"] != supervisor["recovery_pin_fd"])
        _target(row["target"], body, digest)
        mounted = _mount(row["mount"], nfs=True)
        _need(mounted["mount_point"] == body["target"])
        _need(mounted["source"] == body["binding"]["server"] + ":" + body["binding"]["export"])
        address = row["prepared_ipv4"]
        _need(
            type(address) is str
            and str(IPv4Address(address)) == address
            and int(IPv4Address(address)) != 0
        )
        _need(
            [value for value in mounted["super_options"] if value.startswith("addr=")]
            == ["addr=" + address]
        )
        _need(mounted["mount_id"] != row["target"]["facts"]["target"]["mount_id"])
        _need(
            row["cgroup"]
            == parent + "/recovery-" + scope["recovery_id"] + "-" + scope["execution_id"]
        )
        helpers = _object(row["helpers"], set(_HELPERS))
        descriptors = [
            row["approval_fd"],
            row["plan_fd"],
            row["program_fd"],
            row["original_pin_fd"],
            row["recovery_pin_fd"],
            row["old_owner_pidfd"],
            supervisor["pidfd"],
            row["target"]["fd"],
        ]
        for name in _HELPERS:
            item = _object(helpers[name], {"fd", "sha256"})
            descriptors.append(item["fd"])
            _digest(item["sha256"])
        for descriptor in descriptors:
            _descriptor(descriptor)
        _need(len(descriptors) == len(set(descriptors)))
    except (UnicodeError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise FixtureRecoveryStageError from None
    else:
        return row


def encode_recovery_launch(value: dict[str, Any]) -> bytes:
    raw = _canonical(value) + b"\n"
    decode_recovery_launch(raw)
    return raw


def require_recovery_stage_descriptors(  # noqa: PLR0913 - six fixed inherited FD roles
    launch: dict[str, Any],
    *,
    launch_fd: int,
    stage_fd: int,
    attachment_fd: int,
    effect_fd: int,
    ready_fd: int,
    result_fd: int,
) -> None:
    decode_recovery_launch(encode_recovery_launch(launch))
    descriptors = [
        launch_fd,
        stage_fd,
        attachment_fd,
        effect_fd,
        ready_fd,
        result_fd,
        launch["approval_fd"],
        launch["plan_fd"],
        launch["program_fd"],
        launch["original_pin_fd"],
        launch["recovery_pin_fd"],
        launch["old_owner_pidfd"],
        launch["supervisor"]["pidfd"],
        launch["target"]["fd"],
        *(launch["helpers"][name]["fd"] for name in _HELPERS),
    ]
    for descriptor in descriptors:
        _descriptor(descriptor)
    _need(len(descriptors) == len(set(descriptors)))


def encode_recovery_outcome(
    scope: dict[str, Any], launch_sha256: str, status: str, errno: int | None
) -> bytes:
    """Closed raw unmount outcome; no mounted root, fence or absence capability."""
    row = {
        "schema_version": 1,
        "kind": "operator-fixture-recovery-outcome",
        "scope": scope,
        "launch_sha256": launch_sha256,
        "status": status,
        "errno": errno,
    }
    raw = _canonical(row) + b"\n"
    frame = len(raw).to_bytes(4, "big") + raw
    decode_recovery_outcome(frame)
    return frame


def decode_recovery_outcome(frame: bytes) -> dict[str, Any]:
    try:
        _need(type(frame) is bytes and _FRAME_PREFIX < len(frame) <= _RESULT_FRAME)
        size, raw = int.from_bytes(frame[:4], "big"), frame[4:]
        _need(size == len(raw))
        row = _object(
            json.loads(raw, object_pairs_hook=_unique),
            {"schema_version", "kind", "scope", "launch_sha256", "status", "errno"},
        )
        _need(_canonical(row) + b"\n" == raw)
        _need(
            type(row["schema_version"]) is int
            and row["schema_version"] == 1
            and row["kind"] == "operator-fixture-recovery-outcome"
        )
        scope = _object(row["scope"], _RECOVERY_SCOPE_FIELDS)
        old = _object(scope["old_scope"], _OLD_SCOPE_FIELDS)
        _text(old["plan_id"], r"[a-f0-9]{12}", 12)
        for name in ("plan_sha256", "admission_sha256", "launch_sha256"):
            _digest(old[name])
        _text(old["attempt_id"], r"[a-f0-9]{32}", 32)
        _integer(old["binding_index"], 0, 1)
        _need(old["phase"] == "mount-export")
        for name in ("recovery_id", "execution_id"):
            _text(scope[name], r"[a-f0-9]{32}", 32)
        _integer(scope["cleanup_number"], 2, 3)
        _digest(row["launch_sha256"])
        _need(row["status"] in {"returned-ok", "returned-error", "unknown"})
        if row["status"] == "returned-error":
            _integer(row["errno"], 1, 4095)
        else:
            _need(row["errno"] is None)
    except (UnicodeError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise FixtureRecoveryStageError from None
    else:
        return row


_MAX_SOURCE = 2 * 1024 * 1024
_MAX_TOTAL = 8 * 1024 * 1024
_MAX_PROC = 65536
_MAX_MOUNTS = 1024 * 1024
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


def _read(path: Path, maximum: int = _MAX_PROC) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    _need(0 < len(raw) <= maximum)
    return raw


def _metadata(info: os.stat_result) -> tuple[int, ...]:
    return tuple(getattr(info, field) for field in _METADATA)


def _fdinfo(descriptor: int) -> tuple[int, int, int]:
    fields = {}
    for line in _read(Path(f"/proc/self/fdinfo/{descriptor}")).splitlines():
        key, separator, value = line.partition(b":")
        _need(separator and key and key not in fields)
        fields[key] = value.strip()
    result = []
    for key, pattern, base in (
        (b"flags", rb"[0-7]{1,24}", 8),
        (b"mnt_id", rb"[1-9][0-9]{0,19}", 10),
        (b"ino", rb"[1-9][0-9]{0,19}", 10),
    ):
        _need(re.fullmatch(pattern, fields.get(key, b"")))
        result.append(int(fields[key], base))
    return result[0], result[1], result[2]


_TEMPORARY_HELD: dict[int, object] = {}
_TEMPORARY_UNCERTAIN: set[int] = set()


def _local_binding(descriptor: int, allowed: frozenset[str] = _LOCAL) -> tuple[int, int, int]:
    facts = _fdinfo(descriptor)
    filesystems = []
    for line in _read(Path("/proc/self/mountinfo"), _MAX_MOUNTS).splitlines():
        left, separator, right = line.partition(b" - ")
        fields, suffix = left.split(), right.split()
        _need(separator and len(fields) >= _MIN_MOUNT_FIELDS and len(suffix) >= _MIN_MOUNT_TAIL)
        if fields[0] == str(facts[1]).encode():
            filesystems.append(suffix[0].decode("ascii"))
    _need(len(filesystems) == 1 and filesystems[0] in allowed)
    return facts


class _TemporaryFd:
    """First-metadata custody; unknown allocations stay owned until process exit."""

    def __init__(self, descriptor: int) -> None:
        self.descriptor = descriptor
        self.identity: tuple[int, ...] | None = None
        self.facts: tuple[int, int, int] | None = None
        _TEMPORARY_HELD[descriptor] = self  # Actual allocation BEFORE fallible metadata.

    def qualify(self, allowed: frozenset[str] = _LOCAL) -> os.stat_result:
        try:
            self.facts = _local_binding(self.descriptor, allowed)
            info = os.fstat(self.descriptor)
            _need(info.st_ino == self.facts[2])
            self.identity = _metadata(info)[:6]
        except BaseException:
            _TEMPORARY_UNCERTAIN.add(self.descriptor)
            raise
        return info

    def close(self) -> None:
        descriptor = self.descriptor
        if descriptor < 0 or self.identity is None:
            return  # Unqualified numeric slots are never closed/retried.
        try:
            _need(_fdinfo(descriptor) == self.facts)
            _need(_metadata(os.fstat(descriptor))[:6] == self.identity)
            self.descriptor = -1  # Never retry if close completed before a Python failure.
            os.close(descriptor)
        except BaseException:
            self.descriptor = -1
            _TEMPORARY_UNCERTAIN.add(descriptor)
            raise
        else:
            _TEMPORARY_HELD.pop(descriptor)


def _close_temporaries(values: list[_TemporaryFd]) -> None:
    error: BaseException | None = None
    for value in reversed(values):
        try:
            value.close()
        except BaseException as failure:  # noqa: BLE001 - finite known siblings still drain once
            error = failure
    if error is not None:
        raise FixtureRecoveryStageError from None


def _source_name(descriptor: int, expected: str) -> None:
    path = Path(_path(expected))
    _need(not _TEMPORARY_UNCERTAIN)
    _need(Path(f"/proc/self/fd/{descriptor}").readlink() == path)
    held = []
    try:
        root = _TemporaryFd(os.open("/", _PARENT_PATH_FLAGS))
        held.append(root)
        root.qualify()
        parent = root.descriptor
        for component in path.parts[1:-1]:
            child = _TemporaryFd(os.open(component, _PARENT_PATH_FLAGS, dir_fd=parent))
            held.append(child)
            info = child.qualify()  # Actual local mount BEFORE directory getattr.
            _need(
                info.st_uid == 0
                and (
                    not info.st_mode & 0o022
                    or (
                        Path(f"/proc/self/fd/{child.descriptor}").readlink() == _CUSTODY_ROOT
                        and info.st_mode & stat.S_ISVTX
                    )
                )
            )
            parent = child.descriptor
        final = _TemporaryFd(
            os.open(path.name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
        )
        held.append(final)
        info = final.qualify()
        _need(_metadata(info) == _metadata(os.fstat(descriptor)))
    finally:
        _close_temporaries(held)


def _plan(raw: bytes) -> dict[str, Any]:
    """Validate closed plan1 before any namespace helper source is compiled."""
    _need(0 < len(raw) <= _MAX_ADMISSION)
    row = _object(
        json.loads(raw, object_pairs_hook=_unique),
        {
            "schema_version",
            "plan_id",
            "boot_id",
            "backend_profile",
            "program_profile_sha256",
            "service_uid",
            "service_gid",
            "bindings",
            "limits",
        },
    )
    _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
    _text(row["plan_id"], r"[0-9a-f]{12}", 12)
    _text(row["boot_id"], _UUID, 36)
    _need(row["backend_profile"] == _PROFILE)
    _digest(row["program_profile_sha256"])
    _integer(row["service_uid"], 1, _MAX_UID)
    _integer(row["service_gid"], 1, _MAX_UID)
    bindings = row["bindings"]
    _need(type(bindings) is list and 1 <= len(bindings) <= _SOURCE_PAIR)
    for item in bindings:
        _binding(item)
    keys = [(item["server"], item["export"]) for item in bindings]
    _need(keys == sorted(set(keys)))
    _need(
        len({(item["capacity_domain"], item["capacity_policy_version"]) for item in bindings}) == 1
    )
    for left in bindings:
        for right in bindings:
            if left is not right and left["server"] == right["server"]:
                _need(not PurePosixPath(left["export"]).is_relative_to(right["export"]))
    limits = _object(row["limits"], {"max_bytes", "max_files", "max_attempts", "max_custody_bytes"})
    for name, maximum in (
        ("max_bytes", 64 * 1024 * 1024),
        ("max_files", 1024),
        ("max_attempts", 32),
        ("max_custody_bytes", 16 * 1024 * 1024),
    ):
        _integer(limits[name], 1, maximum)
    return row


def _load_helpers(captured: dict[str, bytes]) -> dict[str, types.ModuleType]:
    _need(set(captured) == {"approval", "plan", "program", "stage", *_HELPERS})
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
        exec(compile(captured[name], module.__file__, "exec"), module.__dict__)  # noqa: S102 - all sources captured/hash-bound first
        modules[name] = module
    return modules


def _pre_host_view() -> None:
    """Host foundation before interpreting namespace-relative Root ownership."""
    _need(os.getresuid() == (0, 0, 0))
    _need(_read(Path("/proc/self/uid_map")).split() == [b"0", b"0", b"4294967295"])
    for name in (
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
    ):
        identities = []
        for who in ("1", "self", "thread-self"):
            info = Path(f"/proc/{who}/ns/{name}").stat()
            identities.append((info.st_dev, info.st_ino))
        _need(len(set(identities)) == 1)
    identities = []
    held = []
    try:
        for path in ("/", "/proc/1/root", "/proc/self/root", "/proc/thread-self/root"):
            captured = _TemporaryFd(os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC))
            held.append(captured)
            info = captured.qualify()
            _need(info.st_uid == 0 and not info.st_mode & (0o022 | stat.S_ISVTX))
            if captured.facts is None:
                raise FixtureRecoveryStageError
            identities.append((*_metadata(info)[:5], captured.facts[1]))
    finally:
        _close_temporaries(held)
    _need(len(set(identities)) == 1)


def _mount_value(row: Any) -> tuple[object, ...]:  # noqa: ANN401 - captured MountRecord
    return (
        row.mount_id,
        row.parent_id,
        row.device,
        str(row.root),
        str(row.mount_point),
        row.filesystem_type,
        row.source,
        row.options,
        row.super_options,
        row.optional_fields,
    )


def _mount_projection(row: Any) -> dict[str, object]:  # noqa: ANN401 - captured MountRecord
    return {
        "mount_id": row.mount_id,
        "parent_id": row.parent_id,
        "device": list(row.device),
        "root": str(row.root),
        "mount_point": str(row.mount_point),
        "filesystem_type": row.filesystem_type,
        "source": row.source,
        "options": list(row.options),
        "super_options": list(row.super_options),
        "optional_fields": list(row.optional_fields),
    }


def _protected_bytes(descriptor: int, maximum: int) -> bytes:
    _, _, inode = _local_binding(descriptor)
    before = os.fstat(descriptor)
    _need(
        before.st_ino == inode
        and stat.S_ISREG(before.st_mode)
        and before.st_uid == 0
        and before.st_nlink == 1
    )
    _need(stat.S_IMODE(before.st_mode) in {0o400, 0o440})
    _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY)
    _need(0 < before.st_size <= maximum)
    raw = bytearray()
    while len(raw) <= maximum:
        part = os.pread(descriptor, min(65536, maximum + 1 - len(raw)), len(raw))
        if not part:
            break
        raw.extend(part)
    _need(len(raw) == before.st_size and _metadata(os.fstat(descriptor)) == _metadata(before))
    return bytes(raw)


def _program(raw: bytes) -> dict[str, Any]:
    _need(0 < len(raw) <= _MAX_ADMISSION)
    row = _object(
        json.loads(raw, object_pairs_hook=_unique),
        {"schema_version", "kind", "backend_profile", "libc_sha256", "stage_sha256", "helpers"},
    )
    _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
    _need(row["kind"] == "operator-fixture-recovery-program" and row["backend_profile"] == _PROFILE)
    _digest(row["libc_sha256"])
    _digest(row["stage_sha256"])
    helpers = _object(row["helpers"], set(_HELPERS))
    for name in _HELPERS:
        _digest(helpers[name])
    return row


def decode_recovery_approval(raw: bytes) -> dict[str, Any]:
    """Independent protected approval data, never a native recovery owner/grant."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= _MAX_ADMISSION)
        row = _object(
            json.loads(raw, object_pairs_hook=_unique),
            {
                "schema_version",
                "kind",
                "plan_id",
                "recovery_id",
                "plan_sha256",
                "capture_sha256",
                "attempt_id",
                "admission_sha256",
                "old_pid",
                "old_start_ticks",
                "program_sha256",
                "libc_sha256",
            },
        )
        _need(_canonical(row) + b"\n" == raw)
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["kind"] == "operator-fixture-recovery-approval")
        _text(row["plan_id"], r"[a-f0-9]{12}", 12)
        for key in ("recovery_id", "attempt_id"):
            _text(row[key], r"[a-f0-9]{32}", 32)
        for key in (
            "plan_sha256",
            "capture_sha256",
            "admission_sha256",
            "program_sha256",
            "libc_sha256",
        ):
            _digest(row[key])
        _integer(row["old_pid"], 2, _MAX_PID)
        _integer(row["old_start_ticks"], 1)
    except (UnicodeError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise FixtureRecoveryStageError from None
    else:
        return row


def _approval_join(
    approval: dict[str, Any], launch: dict[str, Any], profile: dict[str, Any]
) -> None:
    old = launch["scope"]["old_scope"]
    for key in ("plan_id", "plan_sha256", "attempt_id", "admission_sha256"):
        _need(approval[key] == old[key])
    _need(approval["recovery_id"] == launch["scope"]["recovery_id"])
    _need(approval["old_pid"] == launch["old_owner"]["pid"])
    _need(approval["old_start_ticks"] == launch["old_owner"]["start_ticks"])
    _need(approval["program_sha256"] == launch["program_sha256"])
    _need(approval["libc_sha256"] == profile["libc_sha256"])


def _capture_sources(launch: dict[str, Any], stage_fd: int) -> dict[str, bytes]:
    _need(__file__ == f"/proc/self/fd/{stage_fd}")
    approval_raw = _protected_bytes(launch["approval_fd"], _MAX_ADMISSION)
    _need(hashlib.sha256(approval_raw).hexdigest() == launch["approval_sha256"])
    recovery_approval = decode_recovery_approval(approval_raw)
    plan_raw = _protected_bytes(launch["plan_fd"], _MAX_ADMISSION)
    _need(hashlib.sha256(plan_raw).hexdigest() == launch["plan_sha256"])
    plan = _plan(plan_raw)
    body, digest = _admission(launch["old_admission_json"])
    _recovery_scope(launch["scope"], body, digest)
    _need(plan["plan_id"] == body["plan_id"] and plan["boot_id"] == body["boot_id"])
    _need(plan["program_profile_sha256"] == body["program_profile_sha256"])
    _need(body["binding_index"] < len(plan["bindings"]))
    _need(plan["bindings"][body["binding_index"]] == body["binding"])
    _need(_read(Path("/proc/sys/kernel/random/boot_id")).strip().decode("ascii") == plan["boot_id"])
    custody = _CUSTODY_ROOT / ("hfcache-stage3-fixture-" + plan["plan_id"])
    recovery = custody / "recovery" / launch["scope"]["recovery_id"]
    _source_name(launch["approval_fd"], str(recovery / "approval.json"))
    _source_name(launch["plan_fd"], str(custody / "plan.json"))
    budget = min(_MAX_TOTAL, plan["limits"]["max_custody_bytes"])
    total = len(approval_raw) + len(plan_raw)
    _need(total < budget)
    program_raw = _protected_bytes(launch["program_fd"], min(_MAX_ADMISSION, budget - total))
    _need(hashlib.sha256(program_raw).hexdigest() == launch["program_sha256"])
    profile = _program(program_raw)
    _approval_join(recovery_approval, launch, profile)
    _source_name(launch["program_fd"], str(recovery / "program.json"))
    captured = {"approval": approval_raw, "plan": plan_raw, "program": program_raw}
    physical = {
        (os.fstat(launch[key]).st_dev, os.fstat(launch[key]).st_ino)
        for key in ("approval_fd", "plan_fd", "program_fd")
    }
    _need(len(physical) == _SOURCE_PAIR + 1)
    total += len(program_raw)
    for name, descriptor, digest, filename in (
        ("stage", stage_fd, profile["stage_sha256"], "recovery-stage.py"),
        *(
            (name, launch["helpers"][name]["fd"], profile["helpers"][name], name + ".py")
            for name in _HELPERS
        ),
    ):
        if name != "stage":
            _need(launch["helpers"][name]["sha256"] == digest)
        _need(total < budget)
        raw = _protected_bytes(descriptor, min(_MAX_SOURCE, budget - total))
        _need(hashlib.sha256(raw).hexdigest() == digest)
        _source_name(descriptor, str(recovery / "sources" / filename))
        info = os.fstat(descriptor)
        identity = info.st_dev, info.st_ino
        _need(identity not in physical)
        physical.add(identity)
        captured[name] = raw
        total += len(raw)
    return captured


class _KernelViews:
    """Actual pre-drop live proc/cgroup handles, never copied stopped authority."""

    def __init__(self, launch: dict[str, Any]) -> None:
        self.descriptors: dict[str, int] = {}
        self.identities: dict[int, tuple[int, ...] | None] = {}
        parent = "/sys/fs/cgroup" + launch["old_owner"]["broker_cgroup"]
        for name, path in (
            ("host", "/proc/1/mountinfo"),
            ("self", "/proc/self/mountinfo"),
            ("frozen", parent + "/cgroup.events"),
        ):
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            self.descriptors[name] = descriptor
            self.identities[descriptor] = None  # No close of an unqualified slot on failure.
            _local_binding(descriptor, frozenset({"proc", "cgroup2"}))
            info = os.fstat(descriptor)
            self.identities[descriptor] = _metadata(info)[:6]
            _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0)
            _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY)

    def read(self, name: str, maximum: int) -> bytes:
        descriptor = self.descriptors[name]
        _need(self.identities[descriptor] is not None)
        _need(_metadata(os.fstat(descriptor))[:6] == self.identities[descriptor])
        raw = bytearray()
        while len(raw) <= maximum:
            part = os.pread(descriptor, min(65536, maximum + 1 - len(raw)), len(raw))
            if not part:
                break
            raw.extend(part)
        _need(0 < len(raw) <= maximum)
        _need(_metadata(os.fstat(descriptor))[:6] == self.identities[descriptor])
        return bytes(raw)

    def frozen(self) -> None:
        values = {}
        for line in self.read("frozen", _MAX_PROC).splitlines():
            key, value = line.split()
            _need(key not in values)
            values[key] = value
        _need(values.get(b"frozen") == b"1")


def _geometry(
    launch: dict[str, Any], modules: dict[str, types.ModuleType], views: _KernelViews
) -> tuple[tuple[Any, ...], ...]:
    mounts, legacy = modules["storage_mounts"], modules["storage_provider_helper_stage"]
    facts, mounted_value = launch["target"]["facts"], launch["mount"]
    body, _ = _admission(launch["old_admission_json"])
    binding = types.SimpleNamespace(
        server=body["binding"]["server"],
        export=body["binding"]["export"],
        mount_options=tuple(body["binding"]["mount_options"]),
    )
    snapshots = tuple(
        mounts.parse_mountinfo(views.read(name, _MAX_MOUNTS)) for name in ("host", "self")
    )
    _need(snapshots[0] == snapshots[1])
    chains = []
    point = PurePosixPath(facts["mountpoint"])
    for rows in snapshots:
        exact = [row for row in rows if row.mount_point == point]
        _need(len(exact) == 1 and _mount_projection(exact[0]) == mounted_value)
        mounted = exact[0]
        _need(
            not any(
                row.mount_id != mounted.mount_id
                and (
                    row.mount_point.is_relative_to(point)
                    or (
                        row.device == mounted.device
                        and (
                            row.root.is_relative_to(mounted.root)
                            or mounted.root.is_relative_to(row.root)
                        )
                    )
                )
                for row in rows
            )
        )
        _need(
            mounts.verify_nfs_mount(
                rows, binding, str(point), expected_root=mounted_value["root"]
            ).mount
            == mounted
        )
        _need(
            [item for item in mounted.super_options if item.startswith("addr=")]
            == ["addr=" + launch["prepared_ipv4"]]
        )
        chains.append(
            legacy._target_lineage(
                tuple(row for row in rows if row.mount_id != mounted.mount_id), point
            )
        )
    digest = hashlib.sha256(
        b"hfcache-fixture-target-geometry-v1\0"
        + json.dumps(
            [[_mount_value(row) for row in chain] for chain in chains], separators=(",", ":")
        ).encode()
    ).hexdigest()
    _need(digest == facts["geometry_digest"])
    _need(
        _mount_projection(chains[0][-1]) == facts["host_mount"]
        and _mount_projection(chains[1][-1]) == facts["executor_mount"]
    )
    views.frozen()
    return snapshots


def _target_guard(
    launch: dict[str, Any], modules: dict[str, types.ModuleType], views: _KernelViews
) -> None:
    facts, target = launch["target"]["facts"], launch["target"]
    before = _geometry(launch, modules, views)
    entry = facts["target"]
    _need(
        _fdinfo(target["fd"])
        == (entry["flags"] & ~os.O_CLOEXEC, entry["mount_id"], entry["identity"][1])
    )
    _need(_metadata(os.fstat(target["fd"])) == tuple(facts["target_metadata"]))
    legacy = modules["storage_provider_helper_stage"]
    _need(tuple(facts["process_root_identity"]) == legacy._root_identity("/"))
    _need(not _TEMPORARY_UNCERTAIN)
    held = []
    try:
        current = _TemporaryFd(os.open("/", _PARENT_PATH_FLAGS))
        held.append(current)
        for entry, component in zip(
            facts["ancestry"], (None, *Path(facts["mountpoint"]).parent.parts[1:]), strict=True
        ):
            if component is not None:
                current = _TemporaryFd(
                    os.open(component, _PARENT_PATH_FLAGS, dir_fd=current.descriptor)
                )
                held.append(current)
            _need(
                _fdinfo(current.descriptor)
                == (entry["flags"], entry["mount_id"], entry["identity"][1])
            )
            _need(_metadata(current.qualify())[:5] == tuple(entry["identity"]))
    finally:
        _close_temporaries(held)
    _need(_geometry(launch, modules, views) == before)


def _pins(
    launch: dict[str, Any], modules: dict[str, types.ModuleType]
) -> tuple[tuple[bytes, tuple[int, ...]], ...]:
    groups, helpers = modules["storage_provider_cgroup"], modules["storage_provider_helper_cgroup"]
    old, parent = launch["old_owner"], launch["supervisor"]
    _need(os.getppid() == parent["pid"])
    for identity, pidfd in ((old, launch["old_owner_pidfd"]), (parent, parent["pidfd"])):
        groups._pidfd_identity(pidfd, identity["pid"])
        _need(not groups._poll(pidfd) and groups._start(identity["pid"]) == identity["start_ticks"])
        helpers._host_namespaces(identity["pid"])
        helpers._singleton_task(identity["pid"])
    _need(
        _read(Path(f"/proc/{old['pid']}/cgroup")).strip() == ("0::" + old["broker_cgroup"]).encode()
    )
    for path_key, identity_key, members in (
        ("parent_cgroup", "parent_identity", []),
        ("broker_cgroup", "broker_identity", [str(old["pid"]).encode()]),
    ):
        descriptor, _ = groups._directory(Path("/sys/fs/cgroup" + old[path_key]))
        try:
            _need(_metadata(os.fstat(descriptor))[:5] == tuple(old[identity_key]))
            for name in ("cgroup.procs", "cgroup.threads"):
                _need(groups._at(descriptor, name).split() == members)
        finally:
            os.close(descriptor)
    body, _ = _admission(launch["old_admission_json"])
    values, physical = [], []
    for key, creator in (
        ("original_pin_fd", old["flock_creator_pid"]),
        ("recovery_pin_fd", parent["pid"]),
    ):
        descriptor = launch[key]
        raw = _read(Path(f"/proc/{parent['pid']}/fdinfo/{parent[key]}"))
        _local_binding(descriptor)
        info = os.fstat(descriptor)
        _need(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == _LOCK_MODE
        )
        _need(not fcntl.fcntl(descriptor, fcntl.F_GETFD) & fcntl.FD_CLOEXEC)
        helpers._same_pin(raw, _read(Path(f"/proc/self/fdinfo/{descriptor}")), info, creator)
        if key == "original_pin_fd":
            _need(
                (info.st_dev, info.st_ino, info.st_uid, info.st_gid)
                == (
                    body["lease"]["device"],
                    body["lease"]["inode"],
                    body["lease"]["uid"],
                    body["lease"]["gid"],
                )
            )
        else:
            _need(info.st_uid == info.st_gid == 0)
        custody = _CUSTODY_ROOT / ("hfcache-stage3-fixture-" + body["plan_id"])
        # Recovery exclusion is shared across every recovery_id for this old
        # resource; a per-rid lock would permit simultaneous rescuers.
        _source_name(
            descriptor,
            str(custody / ("fixture.lock" if key == "original_pin_fd" else "recovery.lock")),
        )
        physical.append((info.st_dev, info.st_ino))
        values.append((raw, _metadata(info)[:6]))
    _need(len(set(physical)) == _SOURCE_PAIR)
    return tuple(values)


def _self_retained(
    launch: dict[str, Any],
    modules: dict[str, types.ModuleType],
    namespaces: tuple[tuple[int, ...], ...],
    pins: tuple[tuple[bytes, tuple[int, ...]], ...],
) -> None:
    legacy = modules["storage_provider_helper_stage"]
    for key, donor, pin in (
        (
            "original_pin_fd",
            {"pid": launch["old_owner"]["pid"], "pidfd": launch["old_owner_pidfd"]},
            pins[0],
        ),
        ("recovery_pin_fd", launch["supervisor"], pins[1]),
    ):
        legacy._self_retained(
            {"cgroup": launch["cgroup"], "pin_fd": launch[key], "donor": donor},
            modules,
            namespaces,
            pin,
        )


def _hold() -> NoReturn:
    while True:
        try:
            time.sleep(1)
        except BaseException:  # noqa: BLE001, S112 - irreversible custody hold; no new effects
            continue


def encode_recovery_prepared(scope: dict[str, Any], launch_sha256: str, address: str) -> bytes:
    # Validate exact scope grammar through the same closed raw-outcome parser.
    encode_recovery_outcome(scope, launch_sha256, "unknown", None)
    _need(
        type(address) is str
        and str(IPv4Address(address)) == address
        and int(IPv4Address(address)) != 0
    )
    raw = (
        _canonical(
            {
                "schema_version": 1,
                "kind": "operator-fixture-recovery-prepared",
                "scope": scope,
                "launch_sha256": launch_sha256,
                "prepared_ipv4": address,
            }
        )
        + b"\n"
    )
    _need(len(raw) + 4 <= _RESULT_FRAME)
    return len(raw).to_bytes(4, "big") + raw


def decode_recovery_prepared(frame: bytes) -> dict[str, Any]:
    try:
        _need(
            type(frame) is bytes
            and _FRAME_PREFIX < len(frame) <= _RESULT_FRAME
            and int.from_bytes(frame[:4], "big") == len(frame) - 4
        )
        row = _object(
            json.loads(frame[4:], object_pairs_hook=_unique),
            {"schema_version", "kind", "scope", "launch_sha256", "prepared_ipv4"},
        )
        _need(
            type(row["schema_version"]) is int
            and row["schema_version"] == 1
            and row["kind"] == "operator-fixture-recovery-prepared"
        )
        _need(
            encode_recovery_prepared(row["scope"], row["launch_sha256"], row["prepared_ipv4"])
            == frame
        )
    except (UnicodeError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise FixtureRecoveryStageError from None
    else:
        return row


def _gate(descriptor: int, expected: bytes) -> bool:
    value = os.read(descriptor, 2)
    if not value:
        return False
    _need(value == expected and not os.read(descriptor, 1))
    return True


class _EntryParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message
        raise FixtureRecoveryStageError


def _argument_fd(value: str) -> int:
    _need(re.fullmatch(r"[0-9]{1,7}", value))
    return _descriptor(int(value))


def _controls(attachment: int, effect: int, ready: int, result: int) -> None:
    identities = []
    for descriptor, access in (
        (attachment, os.O_RDONLY),
        (effect, os.O_RDONLY),
        (ready, os.O_WRONLY),
        (result, os.O_WRONLY),
    ):
        info = os.fstat(descriptor)
        _need(stat.S_ISFIFO(info.st_mode) and info.st_uid == 0)
        _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == access)
        identities.append((info.st_dev, info.st_ino))
    _need(len(set(identities)) == _CONTROL_COUNT)
    os.set_blocking(ready, False)
    os.set_blocking(result, False)
    _need(os.fpathconf(result, "PC_PIPE_BUF") >= _RESULT_FRAME)


def _failure(ready: int | None, phase: bytes) -> None:
    if ready is None:
        return
    try:
        _need(
            phase
            in {
                b"C",
                b"A",
                b"B",
                b"L",
                b"S",
                b"M",
                b"G",
                b"P",
                b"T",
                b"N",
                b"I",
                b"V",
                b"D",
                b"F",
                b"R",
                b"W",
                b"E",
                b"H",
                b"O",
            }
        )
        info = os.fstat(ready)
        _need(stat.S_ISFIFO(info.st_mode) and info.st_uid == 0)
        flags = fcntl.fcntl(ready, fcntl.F_GETFL)
        _need(flags & os.O_ACCMODE == os.O_WRONLY and flags & os.O_NONBLOCK)
        os.write(ready, b"F" + phase)
    except BaseException:  # noqa: BLE001, S110 - fixed best-effort diagnostic, no paths/text
        pass


def main(argv: list[str] | None = None) -> int:  # noqa: PLR0915 - fixed audited pre-effect sequence
    """Captured fixed child; parent native grant remains a separate requirement."""
    if os.getresuid() != (0, 0, 0):
        return 70
    diagnostic = None
    phase, effected = b"C", False
    try:
        _need(sys.flags.isolated == 1 and sys.flags.no_site == 1 and sys.dont_write_bytecode)
        parser = _EntryParser(allow_abbrev=False, add_help=False)
        for name in (
            "launch-fd",
            "stage-fd",
            "attachment-fd",
            "effect-fd",
            "ready-fd",
            "result-fd",
        ):
            parser.add_argument("--" + name, type=_argument_fd, required=True)
        args = parser.parse_args(argv)
        external = (
            args.launch_fd,
            args.stage_fd,
            args.attachment_fd,
            args.effect_fd,
            args.ready_fd,
            args.result_fd,
        )
        _need(len(set(external)) == len(external))
        info = os.fstat(args.ready_fd)
        _need(stat.S_ISFIFO(info.st_mode) and info.st_uid == 0)
        _need(fcntl.fcntl(args.ready_fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_WRONLY)
        os.set_blocking(args.ready_fd, False)
        diagnostic = args.ready_fd
        _controls(args.attachment_fd, args.effect_fd, args.ready_fd, args.result_fd)
        phase = b"A"
        if not _gate(args.attachment_fd, b"1"):
            return 0
        phase = b"B"
        _pre_host_view()
        phase = b"L"
        raw = _protected_bytes(args.launch_fd, MAX_RECOVERY_LAUNCH_BYTES)
        launch = decode_recovery_launch(raw)
        require_recovery_stage_descriptors(
            launch,
            launch_fd=args.launch_fd,
            stage_fd=args.stage_fd,
            attachment_fd=args.attachment_fd,
            effect_fd=args.effect_fd,
            ready_fd=args.ready_fd,
            result_fd=args.result_fd,
        )
        phase = b"S"
        captured = _capture_sources(launch, args.stage_fd)
        phase = b"M"
        modules = _load_helpers(captured)
        legacy = modules["storage_provider_helper_stage"]
        # The independently captured canonical decoders validate old data only;
        # no ordinary admission, stopped ticket or selected bootstrap is created.
        approval = modules["storage_provider_fixture_plan"].decode_operator_fixture_plan(
            captured["plan"]
        )
        record = modules["storage_provider_fixture_journal"].decode_fixture_admission(
            launch["old_admission_json"].encode()
        )
        _need(record.plan_id == approval.plan_id and record.plan_sha256 == launch["plan_sha256"])
        _need(record.digest == launch["scope"]["old_scope"]["admission_sha256"])
        phase = b"G"
        namespaces = legacy._group({"cgroup": launch["cgroup"]}, modules)
        phase = b"P"
        pins = _pins(launch, modules)
        views = _KernelViews(launch)  # Actual full-cap handles remain live after reduction.
        phase = b"T"
        _target_guard(launch, modules, views)
        phase = b"N"
        profile = _program(captured["program"])
        calls = modules["storage_provider_nfs4_syscall"].PreparedNfs4Syscalls(
            profile["libc_sha256"]
        )
        calls.prepare_unmount(protected_real_path=launch["target"]["facts"]["mountpoint"])
        expected = {
            0,
            1,
            2,
            *external,
            launch["approval_fd"],
            launch["plan_fd"],
            launch["program_fd"],
            launch["original_pin_fd"],
            launch["recovery_pin_fd"],
            launch["old_owner_pidfd"],
            launch["supervisor"]["pidfd"],
            launch["target"]["fd"],
            *(launch["helpers"][name]["fd"] for name in _HELPERS),
            *views.descriptors.values(),
            *calls.retained_descriptors,
        }
        phase = b"I"
        legacy._fd_inventory(expected)
        legacy._no_shared_writes()
        phase = b"V"
        _need(_pins(launch, modules) == pins)
        _target_guard(launch, modules, views)
        _need(legacy._group({"cgroup": launch["cgroup"]}, modules) == namespaces)
        phase = b"D"
        legacy._drop()
        phase = b"F"
        modules["storage_provider_fixture_recovery_filter"].restrict_recovery_helper(
            original_pin_fd=launch["original_pin_fd"],
            recovery_pin_fd=launch["recovery_pin_fd"],
            output_fds=tuple(sorted((args.ready_fd, args.result_fd))),
        )
        phase = b"R"
        _self_retained(launch, modules, namespaces, pins)
        _target_guard(launch, modules, views)
        legacy._fd_inventory(expected)
        legacy._no_shared_writes()
        digest = hashlib.sha256(raw).hexdigest()
        phase = b"W"
        prepared = encode_recovery_prepared(launch["scope"], digest, launch["prepared_ipv4"])
        _need(os.write(args.result_fd, prepared) == len(prepared))
        _need(os.write(args.ready_fd, b"R") == 1)
        phase = b"E"
        if not _gate(args.effect_fd, b"H"):
            _self_retained(launch, modules, namespaces, pins)
            return 0
        _self_retained(launch, modules, namespaces, pins)
        _target_guard(launch, modules, views)
        phase = b"H"
        effected = True
        returned = calls.invoke()
        phase = b"O"
        result = encode_recovery_outcome(launch["scope"], digest, returned.status, returned.errno)
        _need(os.write(args.result_fd, result) == len(result))
        _hold()
    except BaseException:  # noqa: BLE001 - effects are irreversible; retained hold after invoke
        _failure(diagnostic, phase)
        if effected:
            _hold()
        return 70


if __name__ == "__main__":
    raise SystemExit(main())
