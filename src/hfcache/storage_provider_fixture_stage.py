"""Closed fixture launches and fixed captured child entry (INV026, ADR180/181).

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

MAX_FIXTURE_LAUNCH_BYTES = 256 * 1024
_UNMOUNT_VERSION = 2
_RECONCILED_VERSION = 3
_ARCHIVE_VERSION = 4
_SELECTED_VERSION = 5
_SELECTED_PLAN_VERSION = 3
_EXPORT_PROBE_PLAN_VERSION = 4
# The fixed stage verifies these before compiling the protected plan decoder.
_EXPORT_PROBE_BINDING = (
    "nas.lab.cross.solutions",
    "/mnt/tank/huggingface-archive-test-1/read-only-test",
    "nas-lab-tank-test-shared",
    1,
)
_ARCHIVE_MOUNTS = frozenset({"mount-archive", "unmount-archive"})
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
)
_PHASES = frozenset({"mount-export", "mount-archive", "unmount-export", "unmount-archive"})
_FIELDS = {
    "schema_version",
    "kind",
    "phase",
    "admission_json",
    "plan_fd",
    "plan_sha256",
    "program_fd",
    "program_sha256",
    "stage_fd",
    "pin_fd",
    "donor",
    "target",
    "cgroup",
    "helpers",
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
_CONTROL_COUNT = 5
_CUSTODY_ROOT = Path("/var/tmp")  # noqa: S108 - fixed protected ADR181 custody root


class FixtureStageError(ValueError):
    """Fixed refusal without input, source, protected path or native text."""


def _need(value: object) -> None:
    if not value:
        raise FixtureStageError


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


def _archive(value: object, admission: dict[str, Any]) -> None:
    fields = {
        "intent_sha256",
        "control_capture_sha256",
        "creation_sha256",
        "creator_fenced_event_sha256",
        "control_absence_sha256",
    }
    row = _object(value, fields | {"prepared_ipv4", "created_inode"})
    for field in fields:
        _digest(row[field])
    address = row["prepared_ipv4"]
    _need(type(address) is str and str(IPv4Address(address)) == address)
    _need(int(IPv4Address(address)) != 0)
    _integer(row["created_inode"], 1)
    binding = admission["binding"]
    _need(binding["server"] == "nas.lab.cross.solutions")
    _need(
        binding["export"]
        in (
            ("/mnt/tank/huggingface-archive-test-1", "/mnt/tank/huggingface-archive-test-3"),
            ("/mnt/tank/huggingface-archive-test-2", "/mnt/tank/huggingface-archive-test-4"),
        )[admission["binding_index"]]
    )
    _need(
        (binding["capacity_domain"], binding["capacity_policy_version"])
        == ("nas-lab-tank-test-shared", 1)
    )


def _launch_binding(launch: dict[str, Any], admission: dict[str, Any]) -> types.SimpleNamespace:
    """Derive the child source from the admitted leaf, never a supplied path."""
    binding = admission["binding"]
    export = binding["export"]
    if launch["schema_version"] == _ARCHIVE_VERSION:
        export += "/" + admission["child_name"]
    return types.SimpleNamespace(
        server=binding["server"], export=export, mount_options=tuple(binding["mount_options"])
    )


def _unmount(
    value: object, body: dict[str, Any], admission_digest: str, launch: dict[str, Any]
) -> dict[str, Any]:
    version = launch["schema_version"]
    archive = version == _ARCHIVE_VERSION
    _need(version in {_UNMOUNT_VERSION, _RECONCILED_VERSION, _ARCHIVE_VERSION, _SELECTED_VERSION})
    captured = version == _UNMOUNT_VERSION or (
        version in {_ARCHIVE_VERSION, _SELECTED_VERSION}
        and type(value) is dict
        and "capture_sha256" in value
    )
    provenance = {"capture_sha256"} if captured else {"resource_kind", "custody_sha256"}
    row = _object(value, {"scope", "prepared_ipv4", "mount", "root", "execution_id"} | provenance)
    scope = _object(
        row["scope"],
        {
            "plan_id",
            "plan_sha256",
            "attempt_id",
            "admission_sha256",
            "launch_sha256",
            "binding_index",
            "phase",
        },
    )
    for name in ("plan_id", "plan_sha256", "attempt_id", "binding_index"):
        _need(type(scope[name]) is type(body[name]) and scope[name] == body[name])
    _need(scope["admission_sha256"] == admission_digest)
    _need(scope["phase"] == ("mount-archive" if archive else "mount-export"))
    _digest(scope["launch_sha256"])
    if captured:
        _digest(row["capture_sha256"])
    else:
        _need(row["resource_kind"] == "reconciled-mount" and row["root"] is None)
        _digest(row["custody_sha256"])
    _text(row["execution_id"], r"[0-9a-f]{32}", 32)
    address = row["prepared_ipv4"]
    _need(type(address) is str)
    _need(str(IPv4Address(address)) == address and int(IPv4Address(address)) != 0)
    mount = _mount(row["mount"], nfs=True)
    _need(mount["mount_point"] == body["target"])
    binding = _launch_binding(launch, body)
    _need(mount["source"] == binding.server + ":" + binding.export)
    if archive:
        _need(address == launch["archive"]["prepared_ipv4"])
    _need("addr=" + address in mount["super_options"])
    if captured:
        root = _object(row["root"], {"flags", "mount_id", "inode"})
        _need(
            type(root["flags"]) is int
            and root["flags"] == os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC
        )
        _need(_integer(root["mount_id"], 1) == mount["mount_id"])
        _integer(root["inode"], 1)
        if archive:
            _need(root["inode"] == launch["archive"]["created_inode"])
    return row


def decode_fixture_launch(raw: bytes) -> dict[str, Any]:  # noqa: PLR0915 - closed versioned fields
    """Closed launch1/2/3/4 fields; input data carries no H grant."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_FIXTURE_LAUNCH_BYTES)
        parsed = json.loads(raw, object_pairs_hook=_unique)
        _need(type(parsed) is dict)
        version = _integer(parsed.get("schema_version"), 1, _SELECTED_VERSION)
        row = _object(
            parsed,
            _FIELDS
            | ({"unmount"} if version > 1 else set())
            | ({"archive"} if version == _ARCHIVE_VERSION else set())
            | ({"selected_original"} if version == _SELECTED_VERSION else set()),
        )
        _need(_canonical(row) + b"\n" == raw)
        _need(row["kind"] == "operator-fixture-helper-launch")
        _need(type(row["phase"]) is str and row["phase"] in _PHASES)
        if version == _RECONCILED_VERSION:
            _need(row["phase"] == "unmount-export")
        body, digest = _admission(row["admission_json"])
        _need(_digest(row["plan_sha256"]) == body["plan_sha256"])
        _need(_digest(row["program_sha256"]) == body["program_profile_sha256"])
        donor = _object(row["donor"], {"pid", "start_ticks", "pidfd", "lock_fd"})
        _need(type(donor["pid"]) is int and donor["pid"] == body["owner"]["pid"])
        _need(
            type(donor["start_ticks"]) is int
            and donor["start_ticks"] == body["owner"]["start_ticks"]
        )
        _need(type(donor["lock_fd"]) is int and donor["lock_fd"] == body["lease"]["descriptor"])
        _target(row["target"], body, digest)
        cleanup = None
        if version == _ARCHIVE_VERSION:
            _need(row["phase"] in _ARCHIVE_MOUNTS)
            _archive(row["archive"], body)
        if version > 1:
            unmount_phase = "unmount-archive" if version == _ARCHIVE_VERSION else "unmount-export"
            if row["phase"] == unmount_phase:
                cleanup = _unmount(row["unmount"], body, digest, row)
                _need(cleanup["mount"]["mount_id"] != row["target"]["facts"]["target"]["mount_id"])
            else:
                _need(row["unmount"] is None)
        cgroup = f"/system.slice/hfcache-storage-provider-test-{body['plan_id']}.service/"
        suffix = f"fixture-{body['attempt_id']}-{row['phase']}"
        if cleanup is not None:
            suffix += "-" + cleanup["execution_id"]
        _need(row["cgroup"] == cgroup + suffix)
        helpers = _object(row["helpers"], set(_HELPERS))
        descriptors = [
            row["plan_fd"],
            row["program_fd"],
            row["stage_fd"],
            row["pin_fd"],
            donor["pidfd"],
            row["target"]["fd"],
        ]
        if version == _SELECTED_VERSION:
            _need(row["phase"] in {"mount-export", "unmount-export"} and body["binding_index"] == 0)
            pin = _object(
                row["selected_original"],
                {"pin_fd", "approval_sha256", "fdinfo_sha256", "endpoint", "filesystem_id"},
            )
            _digest(pin["approval_sha256"])
            _digest(pin["fdinfo_sha256"])
            _text(pin["filesystem_id"], r"nfs4:[0-9a-f]{16}:[0-9a-f]{16}", 38)
            _need(
                type(pin["endpoint"]) is str
                and str(IPv4Address(pin["endpoint"])) == pin["endpoint"]
            )
            descriptors.append(pin["pin_fd"])
        for name in _HELPERS:
            source = _object(helpers[name], {"fd", "sha256"})
            _digest(source["sha256"])
            descriptors.append(source["fd"])
        for descriptor in descriptors:
            _descriptor(descriptor)
        _need(len(set(descriptors)) == len(descriptors))
    except (ValueError, UnicodeError, TypeError, RecursionError, KeyError):
        raise FixtureStageError from None
    else:
        return row


def encode_fixture_launch(value: dict[str, Any]) -> bytes:
    try:
        raw = _canonical(value) + b"\n"
        decode_fixture_launch(raw)
    except (ValueError, UnicodeError, TypeError, RecursionError, KeyError):
        raise FixtureStageError from None
    else:
        return raw


def require_fixture_stage_descriptors(  # noqa: PLR0913 - exact independent inherited/control roles
    launch: dict[str, Any],
    *,
    launch_fd: int,
    stage_fd: int,
    attachment_fd: int,
    effect_fd: int,
    ready_fd: int,
    result_fd: int,
    ack_fd: int,
) -> None:
    """Process-local numeric roles only, never live source or pipe custody."""
    decoded = decode_fixture_launch(encode_fixture_launch(launch))
    _need(stage_fd == decoded["stage_fd"])
    external = (launch_fd, attachment_fd, effect_fd, ready_fd, result_fd, ack_fd)
    for descriptor in external:
        _descriptor(descriptor)
    inherited = {decoded[key] for key in ("plan_fd", "program_fd", "stage_fd", "pin_fd")}
    inherited.update((decoded["donor"]["pidfd"], decoded["target"]["fd"]))
    inherited.update(row["fd"] for row in decoded["helpers"].values())
    if decoded["schema_version"] == _SELECTED_VERSION:
        inherited.add(decoded["selected_original"]["pin_fd"])
    _need(len(set(external)) == len(external) and not inherited.intersection(external))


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


def _protected_bytes(descriptor: int, maximum: int) -> bytes:
    before = os.fstat(descriptor)
    _need(stat.S_ISREG(before.st_mode) and before.st_uid == 0 and before.st_nlink == 1)
    _need(stat.S_IMODE(before.st_mode) in {0o400, 0o440})
    _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY)
    _need(0 < before.st_size <= maximum)
    _, mount_id, inode = _fdinfo(descriptor)
    _need(inode == before.st_ino)
    found = []
    for line in _read(Path("/proc/self/mountinfo"), _MAX_MOUNTS).splitlines():
        fields = line.split()
        _need(len(fields) >= _MIN_MOUNT_PREFIX)
        if fields[0] == str(mount_id).encode():
            suffix = line.partition(b" - ")[2].split()
            _need(len(suffix) >= _MIN_MOUNT_SUFFIX)
            found.append(suffix[0].decode("ascii"))
    _need(len(found) == 1 and found[0] in _LOCAL)
    raw = os.pread(descriptor, maximum + 1, 0)
    _need(len(raw) == before.st_size and _metadata(os.fstat(descriptor)) == _metadata(before))
    return raw


def _source_name(descriptor: int, expected: str) -> None:
    path = Path(_path(expected))
    _need(Path(f"/proc/self/fd/{descriptor}").readlink() == path)
    parent = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for component in path.parts[1:-1]:
            child = os.open(
                component, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent
            )
            previous, parent = parent, child
            os.close(previous)
            info = os.fstat(parent)
            _need(
                info.st_uid == 0
                and (
                    not info.st_mode & 0o022
                    or (
                        Path(f"/proc/self/fd/{parent}").readlink() == _CUSTODY_ROOT
                        and info.st_mode & stat.S_ISVTX
                    )
                )
            )
        _need(
            _metadata(os.stat(path.name, dir_fd=parent, follow_symlinks=False))
            == _metadata(os.fstat(descriptor))
        )
    finally:
        os.close(parent)


def _program(raw: bytes) -> dict[str, Any]:
    _need(0 < len(raw) <= _MAX_ADMISSION)
    row = _object(
        json.loads(raw, object_pairs_hook=_unique),
        {"schema_version", "backend_profile", "libc_sha256", "stage_sha256", "helpers"},
    )
    _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
    _need(row["backend_profile"] == _PROFILE)
    _digest(row["libc_sha256"])
    _digest(row["stage_sha256"])
    helpers = _object(row["helpers"], set(_HELPERS))
    for name in _HELPERS:
        _digest(helpers[name])
    return row


def _export_probe_plan(row: dict[str, Any]) -> None:
    _need(len(row["bindings"]) == 1)
    binding = row["bindings"][0]
    _need(
        (
            binding["server"],
            binding["export"],
            binding["capacity_domain"],
            binding["capacity_policy_version"],
        )
        == _EXPORT_PROBE_BINDING
    )
    _need(row["limits"]["max_attempts"] == row["limits"]["max_bytes"] == 1)
    probe = _object(
        row["export_probe"], {"server_ipv4", "client_ipv4", "server_fsid", "root_inode"}
    )
    for field in ("server_ipv4", "client_ipv4"):
        address = _text(probe[field], r"[0-9.]+", 15)
        try:
            parsed = IPv4Address(address)
        except ValueError:
            raise FixtureStageError from None
        _need(str(parsed) == address and int(parsed) != 0)
    _text(probe["server_fsid"], r"nfs4:[0-9a-f]{16}:[0-9a-f]{16}", 38)
    _integer(probe["root_inode"], 1)


def _plan(raw: bytes) -> dict[str, Any]:
    """Validate the closed control or payload plan before compiling helper sources."""
    _need(0 < len(raw) <= _MAX_ADMISSION)
    value = json.loads(raw, object_pairs_hook=_unique)
    _need(type(value) is dict)
    version = value.get("schema_version")
    _need(
        type(version) is int
        and version in {1, 2, _SELECTED_PLAN_VERSION, _EXPORT_PROBE_PLAN_VERSION}
    )
    fields = {
        "schema_version",
        "plan_id",
        "boot_id",
        "backend_profile",
        "program_profile_sha256",
        "service_uid",
        "service_gid",
        "bindings",
        "limits",
    }
    if version in {2, _EXPORT_PROBE_PLAN_VERSION}:
        fields.add("payload_artifact_sha256")
    if version == _SELECTED_PLAN_VERSION:
        fields.add("selected_original_sha256")
    elif version == _EXPORT_PROBE_PLAN_VERSION:
        fields.add("export_probe")
    row = _object(value, fields)
    if "payload_artifact_sha256" in row:
        _digest(row["payload_artifact_sha256"])
    elif version == _SELECTED_PLAN_VERSION:
        _digest(row["selected_original_sha256"])
        _need(type(row["bindings"]) is list and len(row["bindings"]) == 1)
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
    if version == _EXPORT_PROBE_PLAN_VERSION:
        _export_probe_plan(row)
    return row


def _capture_sources(launch: dict[str, Any], stage_fd: int) -> dict[str, bytes]:
    """Every actual plan/profile/stage/helper captured before any compilation."""
    _need(stage_fd == launch["stage_fd"] and __file__ == f"/proc/self/fd/{stage_fd}")
    plan_raw = _protected_bytes(launch["plan_fd"], _MAX_ADMISSION)
    _need(hashlib.sha256(plan_raw).hexdigest() == launch["plan_sha256"])
    plan = _plan(plan_raw)
    if plan["schema_version"] == _EXPORT_PROBE_PLAN_VERSION:
        _need(launch["phase"] in {"mount-export", "unmount-export"})
        _need(launch["schema_version"] not in {_ARCHIVE_VERSION, _SELECTED_VERSION})
        if launch["phase"] == "unmount-export":
            _need(launch["unmount"]["prepared_ipv4"] == plan["export_probe"]["server_ipv4"])
    budget = min(_MAX_TOTAL, plan["limits"]["max_custody_bytes"])
    _need(len(plan_raw) < budget)
    plan_id = _text(plan["plan_id"], r"[0-9a-f]{12}", 12)
    _need(_read(Path("/proc/sys/kernel/random/boot_id")).strip().decode("ascii") == plan["boot_id"])
    custody = _CUSTODY_ROOT / ("hfcache-stage3-fixture-" + plan_id)
    _source_name(launch["plan_fd"], str(Path(f"/proc/self/fd/{launch['plan_fd']}").readlink()))
    profile_raw = _protected_bytes(
        launch["program_fd"], min(_MAX_ADMISSION, budget - len(plan_raw))
    )
    _need(hashlib.sha256(profile_raw).hexdigest() == launch["program_sha256"])
    profile = _program(profile_raw)
    _need(plan["program_profile_sha256"] == launch["program_sha256"])
    admission, _ = _admission(launch["admission_json"])
    _need((admission["plan_id"], admission["boot_id"]) == (plan_id, plan["boot_id"]))
    _need(admission["binding_index"] < len(plan["bindings"]))
    _need(admission["binding"] == plan["bindings"][admission["binding_index"]])
    _need(
        (admission["lease"]["uid"], admission["lease"]["gid"])
        == (plan["service_uid"], plan["service_gid"])
    )
    _source_name(launch["program_fd"], str(custody / "program.json"))
    captured = {"plan": plan_raw, "program": profile_raw}
    physical = {
        (os.fstat(launch[key]).st_dev, os.fstat(launch[key]).st_ino)
        for key in ("plan_fd", "program_fd")
    }
    _need(len(physical) == _SOURCE_PAIR)
    total = len(plan_raw) + len(profile_raw)
    sources = (
        ("stage", stage_fd, profile["stage_sha256"], "fixture-stage.py"),
        *(
            (name, launch["helpers"][name]["fd"], profile["helpers"][name], name + ".py")
            for name in _HELPERS
        ),
    )
    for name, descriptor, expected, filename in sources:
        if name != "stage":
            _need(launch["helpers"][name]["sha256"] == expected)
        _need(total < budget)
        raw = _protected_bytes(descriptor, min(_MAX_SOURCE, budget - total))
        _need(hashlib.sha256(raw).hexdigest() == expected)
        _source_name(descriptor, str(custody / "sources" / filename))
        info = os.fstat(descriptor)
        key = info.st_dev, info.st_ino
        _need(key not in physical)
        physical.add(key)
        total += len(raw)
        _need(total <= budget)
        captured[name] = raw
    return captured


def _load_helpers(captured: dict[str, bytes]) -> dict[str, types.ModuleType]:
    _need(set(captured) == {"plan", "program", "stage", *_HELPERS})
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
    for path in ("/", "/proc/1/root", "/proc/self/root", "/proc/thread-self/root"):
        descriptor = os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            info = os.fstat(descriptor)
            _need(info.st_uid == 0 and not info.st_mode & (0o022 | stat.S_ISVTX))
            identities.append((*_metadata(info)[:5], _fdinfo(descriptor)[1]))
        finally:
            os.close(descriptor)
    _need(len(set(identities)) == 1)


def _selected(
    launch: dict[str, Any], captured: dict[str, bytes], modules: dict[str, types.ModuleType]
) -> tuple[Any, Any]:
    approval = modules["storage_provider_fixture_plan"].decode_operator_fixture_plan(
        captured["plan"]
    )
    record = modules["storage_provider_fixture_journal"].decode_fixture_admission(
        launch["admission_json"].encode()
    )
    body, digest = _admission(launch["admission_json"])
    _need(record.body == launch["admission_json"].encode() and record.digest == digest)
    _need(
        (approval.plan_id, approval.program_profile_sha256, approval.boot_id)
        == (record.plan_id, launch["program_sha256"], body["boot_id"])
    )
    _need(record.plan_sha256 == launch["plan_sha256"])
    _need(
        _read(Path("/proc/sys/kernel/random/boot_id")).strip().decode("ascii") == approval.boot_id
    )
    binding = approval.bindings[record.binding_index]
    expected = {
        "server": binding.server,
        "export": binding.export,
        "mount_options": list(binding.mount_options),
        "capacity_domain": binding.capacity_domain,
        "capacity_policy_version": binding.capacity_policy_version,
    }
    _need(body["binding"] == expected)
    _need(
        (body["lease"]["uid"], body["lease"]["gid"]) == (approval.service_uid, approval.service_gid)
    )
    selected = approval.selected_original_sha256
    _need((selected is not None) == (launch["schema_version"] == _SELECTED_VERSION))
    if selected is not None:
        _need(launch["selected_original"]["approval_sha256"] == selected)
    _entry_unmount(launch)  # Closed effect/launch-version pairing, never ordinary launch1 unmount.
    if launch["schema_version"] == _ARCHIVE_VERSION:
        _need(modules["storage_provider_fixture_plan"].site_archive_payload(approval))
    return approval, record


def _entry_unmount(launch: dict[str, Any]) -> bool:
    version = launch["schema_version"]
    _need(type(version) is int)
    if version == _ARCHIVE_VERSION:
        _need(launch["phase"] in _ARCHIVE_MOUNTS)
        return launch["phase"] == "unmount-archive"
    if launch["phase"] == "mount-export":
        _need(version in {1, _UNMOUNT_VERSION, _SELECTED_VERSION})
        return False
    _need(
        launch["phase"] == "unmount-export"
        and version in {_UNMOUNT_VERSION, _RECONCILED_VERSION, _SELECTED_VERSION}
    )
    return True


def _fixture_pin(
    launch: dict[str, Any], modules: dict[str, types.ModuleType]
) -> tuple[bytes, tuple[int, ...]]:
    body, _ = _admission(launch["admission_json"])
    donor, pin = launch["donor"], launch["pin_fd"]
    groups, helper = modules["storage_provider_cgroup"], modules["storage_provider_helper_cgroup"]
    _need(os.getppid() == donor["pid"])
    groups._pidfd_identity(donor["pidfd"], donor["pid"])
    _need(not groups._poll(donor["pidfd"]) and groups._start(donor["pid"]) == donor["start_ticks"])
    rows = {}
    for line in _read(Path(f"/proc/{donor['pid']}/status")).decode("ascii").splitlines():
        key, separator, value = line.partition(":")
        _need(separator and key not in rows)
        rows[key] = value.split()
    _need(rows.get("Uid") == ["0"] * 4 and rows.get("NSpid") == [str(donor["pid"])])
    info = os.fstat(pin)
    lease = body["lease"]
    expected = tuple(lease[key] for key in ("device", "inode", "mode", "uid", "gid", "nlink"))
    _need(_metadata(info)[:6] == expected)
    custody = _CUSTODY_ROOT / ("hfcache-stage3-fixture-" + body["plan_id"])
    bootstrap = modules["storage_provider_bootstrap"]
    bootstrap._local(custody / "fixture.lock")
    parent = bootstrap._directory(custody, owner_uid=0)
    try:
        _need(_metadata(os.fstat(parent))[:5] == tuple(lease["parent_identity"]))
        _need(
            _metadata(os.stat("fixture.lock", dir_fd=parent, follow_symlinks=False))[:6] == expected
        )
    finally:
        os.close(parent)
    donor_raw = _read(Path(f"/proc/{donor['pid']}/fdinfo/{donor['lock_fd']}"))
    _need(hashlib.sha256(donor_raw).hexdigest() == lease["fdinfo_sha256"])
    helper._same_pin(donor_raw, _read(Path(f"/proc/self/fdinfo/{pin}")), info, donor["pid"])
    return donor_raw, expected


def _selected_pin(launch: dict[str, Any], modules: dict[str, types.ModuleType]) -> bytes:
    pin = launch["selected_original"]
    number, donor = pin["pin_fd"], launch["donor"]["pid"]
    info = os.fstat(number)
    private = os.fstat(launch["pin_fd"])
    _need(not os.path.samestat(info, private))
    saved = _read(Path(f"/proc/{donor}/fdinfo/{number}"))
    _need(hashlib.sha256(saved).hexdigest() == pin["fdinfo_sha256"])
    modules["storage_provider_helper_cgroup"]._same_pin(
        saved, _read(Path(f"/proc/self/fdinfo/{number}")), info, donor
    )
    return saved


def _selected_retained(
    launch: dict[str, Any], modules: dict[str, types.ModuleType], saved: bytes | None
) -> None:
    if saved is not None:
        number = launch["selected_original"]["pin_fd"]
        modules["storage_provider_helper_cgroup"]._same_pin(
            saved,
            _read(Path(f"/proc/self/fdinfo/{number}")),
            os.fstat(number),
            launch["donor"]["pid"],
        )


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


def _listing_role(descriptor: int, entry: dict[str, Any]) -> None:
    flags, mount_id, inode = _fdinfo(descriptor)
    _need(flags & ~_KERNEL_LARGEFILE == _LISTING_FLAGS)
    _need((mount_id, inode) == (entry["mount_id"], entry["identity"][1]))


def _fixture_target(launch: dict[str, Any], modules: dict[str, types.ModuleType]) -> None:
    legacy, mounts = modules["storage_provider_helper_stage"], modules["storage_mounts"]
    target = launch["target"]
    facts = target["facts"]
    path = Path(facts["mountpoint"])
    snapshots = tuple(
        mounts.parse_mountinfo(_read(Path(name), _MAX_MOUNTS))
        for name in ("/proc/1/mountinfo", "/proc/self/mountinfo")
    )
    chains = tuple(legacy._target_lineage(rows, PurePosixPath(path)) for rows in snapshots)
    _need(chains[0] == chains[1])
    geometry = [[_mount_value(row) for row in chain] for chain in chains]
    digest = hashlib.sha256(
        b"hfcache-fixture-target-geometry-v1\0"
        + json.dumps(geometry, separators=(",", ":")).encode()
    ).hexdigest()
    _need(digest == facts["geometry_digest"])
    _need(
        _mount_projection(chains[0][-1]) == facts["host_mount"]
        and _mount_projection(chains[1][-1]) == facts["executor_mount"]
    )
    _need(tuple(facts["process_root_identity"]) == legacy._root_identity("/"))
    descriptor = os.open("/", _PARENT_PATH_FLAGS)
    try:
        for entry, component in zip(
            (*facts["ancestry"], facts["target"]), (None, *path.parts[1:]), strict=True
        ):
            if component is not None:
                child = os.open(component, _PARENT_PATH_FLAGS, dir_fd=descriptor)
                previous, descriptor = descriptor, child
                os.close(previous)
            flags, mount_id, inode = _fdinfo(descriptor)
            _need(
                (flags, mount_id, inode)
                == (entry["flags"], entry["mount_id"], entry["identity"][1])
            )
            _need(tuple(entry["identity"]) == _metadata(os.fstat(descriptor))[:5])
        flags, mount_id, inode = _fdinfo(target["fd"])
        _need(flags == facts["target"]["flags"] & ~os.O_CLOEXEC)
        _need((mount_id, inode) == (facts["target"]["mount_id"], facts["target"]["identity"][1]))
        actual = os.fstat(target["fd"])
        _need(
            _metadata(actual) == _metadata(os.fstat(descriptor)) == tuple(facts["target_metadata"])
        )
        _need(Path(f"/proc/self/fd/{target['fd']}").readlink() == path)
        listing = os.open(".", _LISTING_FLAGS, dir_fd=target["fd"])
        try:
            _listing_role(listing, facts["target"])
            _need(_metadata(os.fstat(listing)) == tuple(facts["target_metadata"]))
            with os.scandir(listing) as entries:
                _need(next(entries, None) is None)
        finally:
            os.close(listing)
    finally:
        os.close(descriptor)
    _need(
        tuple(
            mounts.parse_mountinfo(_read(Path(name), _MAX_MOUNTS))
            for name in ("/proc/1/mountinfo", "/proc/self/mountinfo")
        )
        == snapshots
    )


def _unmount_geometry(
    launch: dict[str, Any], modules: dict[str, types.ModuleType]
) -> tuple[tuple[Any, ...], ...]:
    """Local mount-table observations only; copied drained facts grant nothing."""
    legacy, mounts = modules["storage_provider_helper_stage"], modules["storage_mounts"]
    facts, cleanup = launch["target"]["facts"], launch["unmount"]
    path = PurePosixPath(facts["mountpoint"])
    body, _ = _admission(launch["admission_json"])
    binding = _launch_binding(launch, body)
    snapshots = tuple(
        mounts.parse_mountinfo(_read(Path(name), _MAX_MOUNTS))
        for name in ("/proc/1/mountinfo", "/proc/self/mountinfo")
    )
    chains = []
    for rows in snapshots:
        exact = [row for row in rows if row.mount_point == path]
        _need(len(exact) == 1 and _mount_projection(exact[0]) == cleanup["mount"])
        mounted = exact[0]
        _need(
            not any(
                row.mount_id != mounted.mount_id
                and (
                    row.mount_point.is_relative_to(path)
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
        verified = mounts.verify_nfs_mount(
            rows, binding, str(path), expected_root=cleanup["mount"]["root"]
        ).mount
        _need(verified == mounted and "addr=" + cleanup["prepared_ipv4"] in mounted.super_options)
        # Exclude only this exact retained mount to compare its local underlay
        # geometry. Any replacement, descendant or stacked row already refuses.
        local = tuple(row for row in rows if row.mount_id != mounted.mount_id)
        chains.append(legacy._target_lineage(local, path))
    _need(chains[0] == chains[1])
    geometry = [[_mount_value(row) for row in chain] for chain in chains]
    digest = hashlib.sha256(
        b"hfcache-fixture-target-geometry-v1\0"
        + json.dumps(geometry, separators=(",", ":")).encode()
    ).hexdigest()
    _need(digest == facts["geometry_digest"])
    _need(
        _mount_projection(chains[0][-1]) == facts["host_mount"]
        and _mount_projection(chains[1][-1]) == facts["executor_mount"]
    )
    return snapshots


def _fixture_unmount_target(launch: dict[str, Any], modules: dict[str, types.ModuleType]) -> None:
    """Retained local underlay and ancestors only, never open/stat/list NFS leaf."""
    legacy = modules["storage_provider_helper_stage"]
    target, facts = launch["target"], launch["target"]["facts"]
    snapshots = _unmount_geometry(launch, modules)
    if (selected := launch.get("selected_original")) is not None:
        mount = launch["unmount"]["mount"]
        major, minor = mount["device"]
        volumes = Path("/proc/self/net/nfsfs/volumes")
        descriptor = os.open(volumes, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            info = os.fstat(descriptor)
            _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o222)
            _need(info.st_dev == Path("/proc/self/mountinfo").stat().st_dev)
            mounts = modules["storage_mounts"]
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                table = stream.read(mounts.MAX_NFS_VOLUME_BYTES + 1)
            source = (
                IPv4Address(selected["endpoint"]).packed.hex().encode("ascii"),
                f"{major}:{minor}".encode("ascii"),
            )
            _need(mounts.nfs_volume_id(table, source) == selected["filesystem_id"])
        finally:
            os.close(descriptor)
    flags, mount_id, inode = _fdinfo(target["fd"])
    entry = facts["target"]
    _need(flags == entry["flags"] & ~os.O_CLOEXEC)
    _need((mount_id, inode) == (entry["mount_id"], entry["identity"][1]))
    _need(_metadata(os.fstat(target["fd"])) == tuple(facts["target_metadata"]))
    _need(tuple(facts["process_root_identity"]) == legacy._root_identity("/"))
    descriptor = os.open("/", _PARENT_PATH_FLAGS)
    try:
        components = Path(facts["mountpoint"]).parent.parts[1:]
        for entry, component in zip(facts["ancestry"], (None, *components), strict=True):
            if component is not None:
                child = os.open(component, _PARENT_PATH_FLAGS, dir_fd=descriptor)
                previous, descriptor = descriptor, child
                os.close(previous)
            _need(_fdinfo(descriptor) == (entry["flags"], entry["mount_id"], entry["identity"][1]))
            _need(_metadata(os.fstat(descriptor))[:5] == tuple(entry["identity"]))
    finally:
        os.close(descriptor)
    _need(_unmount_geometry(launch, modules) == snapshots)


def _hold() -> NoReturn:
    """Irrevocable post-effect hold: no opens, effects, retries or self-release."""
    while True:
        try:
            time.sleep(1)
        except BaseException:  # noqa: BLE001, S112 - never self-release or emit text from hold
            continue


def _write_frame(descriptor: int, frame: bytes) -> None:
    _need(0 < len(frame) <= _RESULT_FRAME)
    _need(os.write(descriptor, frame) == len(frame))


def _gate(descriptor: int, expected: bytes) -> bool:
    """One exact byte and EOF; no closure proof is inferred from a timeout."""
    value = os.read(descriptor, 2)
    if not value:
        return False
    _need(value == expected and not os.read(descriptor, 1))
    return True


class _EntryParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message
        raise FixtureStageError


_FAILURE_PHASES = frozenset(b"CALSMBQGPTNDVFIREHWOZ")


def _failure(ready: int | None, phase: bytes) -> None:
    if ready is None:
        return
    try:
        _need(len(phase) == 1 and phase[0] in _FAILURE_PHASES)
        info = os.fstat(ready)
        _need(stat.S_ISFIFO(info.st_mode) and info.st_uid == 0)
        flags = fcntl.fcntl(ready, fcntl.F_GETFL)
        _need(flags & os.O_ACCMODE == os.O_WRONLY and flags & os.O_NONBLOCK)
        os.write(ready, b"F" + phase)  # One bounded attempt; never retry diagnostic output.
    except BaseException:  # noqa: BLE001, S110 - failed diagnostic cannot release custody
        pass


def _argument_fd(value: str) -> int:
    _need(re.fullmatch(r"[0-9]{1,7}", value))
    return _descriptor(int(value))


def _controls(attachment: int, effect: int, ready: int, result: int, ack: int) -> None:
    identities = []
    for descriptor, access in (
        (attachment, os.O_RDONLY),
        (effect, os.O_RDONLY),
        (ready, os.O_WRONLY),
        (result, os.O_WRONLY),
        (ack, os.O_RDONLY),
    ):
        info = os.fstat(descriptor)
        _need(stat.S_ISFIFO(info.st_mode) and info.st_uid == 0)
        _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == access)
        identities.append((info.st_dev, info.st_ino))
    _need(len(set(identities)) == _CONTROL_COUNT)
    os.set_blocking(ready, False)
    os.set_blocking(result, False)
    _need(os.fpathconf(result, "PC_PIPE_BUF") >= _RESULT_FRAME)


def _mounted_root(
    launch: dict[str, Any], address: str, modules: dict[str, types.ModuleType]
) -> int | None:
    """Acquire only the worker's O_PATH root; all potentially blocking work stays here."""
    path = launch["target"]["facts"]["mountpoint"]
    # Register/retain an acquired FD even when subsequent local observation fails.
    descriptor = os.open(path, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    legacy, mounts = modules["storage_provider_helper_stage"], modules["storage_mounts"]
    flags, mount_id, inode = legacy._fdinfo(descriptor)
    _need(flags == _PARENT_PATH_FLAGS)
    if launch["schema_version"] == _ARCHIVE_VERSION:
        _need(inode == launch["archive"]["created_inode"])
    _need(mount_id != launch["target"]["facts"]["target"]["mount_id"])
    rows = mounts.parse_mountinfo(_read(Path("/proc/self/mountinfo"), _MAX_MOUNTS))
    exact = [row for row in rows if row.mount_id == mount_id and str(row.mount_point) == path]
    _need(len(exact) == 1 and exact[0].filesystem_type == "nfs4")
    body, _ = _admission(launch["admission_json"])
    binding = _launch_binding(launch, body)
    proof = mounts.verify_nfs_mount(rows, binding, path)
    _need(proof.mount.mount_id == mount_id)
    _need("addr=" + address in proof.mount.super_options)
    return descriptor


def _prepare_native(
    launch: dict[str, Any],
    approval: Any,  # noqa: ANN401 - exact type exists only in captured namespace
    record: Any,  # noqa: ANN401 - exact type exists only in captured namespace
    profile: dict[str, Any],
    modules: dict[str, types.ModuleType],
) -> tuple[str, Any]:
    """Prepare one phase-specific ABI; actual parent grant and guards stay separate."""
    unmount = _entry_unmount(launch)
    backend = modules["storage_provider_nfs4_syscall"]
    binding = approval.bindings[record.binding_index]
    if unmount:
        address = launch["unmount"]["prepared_ipv4"]
        calls = backend.PreparedNfs4Syscalls(profile["libc_sha256"])
        calls.prepare_unmount(
            protected_real_path=(
                f"/run/hfcache-stage3-fixture-{record.plan_id}/managed/"
                f"binding-{record.binding_index}"
            )
        )
    else:
        export = binding.export
        address = modules["storage_provider_helper_stage"]._resolve_ipv4(binding.server)
        if approval.export_probe is not None:
            _need(address == approval.export_probe.server_ipv4)
        if launch["schema_version"] == _ARCHIVE_VERSION:
            export += "/" + record.child_name
            _need(address == launch["archive"]["prepared_ipv4"])
        calls = backend.PreparedNfs4Syscalls(profile["libc_sha256"])
        calls.prepare_mount(
            backend.Nfs4BackendBinding(binding.server, export, address, binding.mount_options),
            target_descriptor=launch["target"]["fd"],
        )
    return address, calls


def main(argv: list[str] | None = None) -> int:  # noqa: PLR0912, PLR0915 - fixed explicit guarded phase sequence
    """Fixed mount/unmount entry; parent release requires its distinct actual grant."""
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
            "ack-fd",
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
            args.ack_fd,
        )
        _need(len(set(external)) == len(external))
        info = os.fstat(args.ready_fd)
        _need(stat.S_ISFIFO(info.st_mode) and info.st_uid == 0)
        _need(fcntl.fcntl(args.ready_fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_WRONLY)
        os.set_blocking(args.ready_fd, False)
        diagnostic = args.ready_fd
        _controls(args.attachment_fd, args.effect_fd, args.ready_fd, args.result_fd, args.ack_fd)
        phase = b"A"
        if not _gate(args.attachment_fd, b"1"):
            return 0
        phase = b"B"
        _pre_host_view()
        phase = b"L"
        raw = _protected_bytes(args.launch_fd, MAX_FIXTURE_LAUNCH_BYTES)
        launch = decode_fixture_launch(raw)
        require_fixture_stage_descriptors(
            launch,
            launch_fd=args.launch_fd,
            stage_fd=args.stage_fd,
            attachment_fd=args.attachment_fd,
            effect_fd=args.effect_fd,
            ready_fd=args.ready_fd,
            result_fd=args.result_fd,
            ack_fd=args.ack_fd,
        )
        unmount = _entry_unmount(launch)
        phase = b"S"
        captured = _capture_sources(launch, args.stage_fd)
        phase = b"M"
        modules = _load_helpers(captured)
        legacy = modules["storage_provider_helper_stage"]
        phase = b"B"
        approval, record = _selected(launch, captured, modules)
        profile = _program(captured["program"])
        phase = b"G"
        namespaces = legacy._group(launch, modules)
        phase = b"P"
        pin = _fixture_pin(launch, modules)
        selected = launch.get("selected_original")
        saved_pin = _selected_pin(launch, modules) if selected is not None else None
        phase = b"T"
        target_guard = _fixture_unmount_target if unmount else _fixture_target
        target_guard(launch, modules)
        phase = b"N"
        address, calls = _prepare_native(launch, approval, record, profile, modules)
        phase = b"I"
        expected = {
            0,
            1,
            2,
            *external,
            launch["plan_fd"],
            launch["program_fd"],
            launch["pin_fd"],
            launch["donor"]["pidfd"],
            launch["target"]["fd"],
            *(launch["helpers"][name]["fd"] for name in _HELPERS),
            *calls.retained_descriptors,
        }
        if selected is not None:
            _need(address == selected["endpoint"])
            expected.add(selected["pin_fd"])
        legacy._fd_inventory(expected)
        legacy._no_shared_writes()
        phase = b"V"
        _selected(launch, captured, modules)
        target_guard(launch, modules)
        _need(legacy._group(launch, modules) == namespaces)
        phase = b"D"
        legacy._drop()
        phase = b"F"
        modules["storage_provider_helper_filter"].restrict_helper(
            pin_fd=launch["pin_fd"],
            output_fds=tuple(sorted((args.ready_fd, args.result_fd))),
            effect="unmount" if unmount else "mount",
            selected_pin_fd=None if selected is None else selected["pin_fd"],
        )
        phase = b"R"
        legacy._self_retained(launch, modules, namespaces, pin)
        _selected_retained(launch, modules, saved_pin)
        if unmount:
            target_guard(launch, modules)  # Local-only restricted readiness observation.
        legacy._fd_inventory(expected)
        legacy._no_shared_writes()
        outcomes = modules["storage_provider_fixture_outcome"]
        scope_values = (
            record.plan_id,
            record.plan_sha256,
            record.attempt_id,
            record.digest,
            hashlib.sha256(raw).hexdigest(),
            record.binding_index,
            launch["phase"],
        )
        scope = outcomes.FixtureOutcomeScope(*scope_values)
        phase = b"W"
        _write_frame(
            args.result_fd,
            outcomes.encode_fixture_helper_prepared_address(
                outcomes.FixtureHelperPreparedAddress(scope, address)
            ),
        )
        _need(os.write(args.ready_fd, b"R") == 1)
        phase = b"E"
        if not _gate(args.effect_fd, b"H"):
            legacy._self_retained(launch, modules, namespaces, pin)
            return 0
        legacy._self_retained(launch, modules, namespaces, pin)
        _selected_retained(launch, modules, saved_pin)
        if unmount:
            target_guard(launch, modules)  # Local-only fresh binding after exact H, before syscall.
        phase = b"H"
        effected = True  # Unknown exceptions after this point never self-release.
        returned = calls.invoke()
        phase = b"O"
        mounted = None
        if not unmount and returned.status == "returned-ok":
            try:
                mounted = _mounted_root(launch, address, modules)
            except BaseException:  # noqa: BLE001 - raw success stays success; capture remains unavailable
                mounted = None
        _write_frame(
            args.result_fd,
            outcomes.encode_fixture_helper_outcome(
                outcomes.FixtureHelperOutcome(
                    *scope_values, returned.status, returned.errno, mounted
                )
            ),
        )
        if unmount or returned.status != "returned-ok" or mounted is None:
            _hold()
        phase = b"Z"
        if not _gate(args.ack_fd, b"A"):
            _hold()
        legacy._self_retained(launch, modules, namespaces, pin)
    except BaseException:  # noqa: BLE001 - fixed diagnostic only; never native/source/path text
        _failure(diagnostic, phase)
        if effected:
            _hold()
        return 70
    return 0  # Exact A is meaningful only through the future qualified parent grant.


if __name__ == "__main__":
    raise SystemExit(main())
