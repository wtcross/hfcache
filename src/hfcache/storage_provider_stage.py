"""Fixed Python3.12/stdlib two-gate privilege drop for the provider (INV-026).

Install/capture this file as Root-owned code before execution. The qualified Root
launcher supplies only inherited descriptors; HTTP and provider wire requests do
not supply a program or launch document. No application module is imported here.
The separately approved application interpreter is exec'd only after privilege
drop and the supervisor's second gate. Cohort custody belongs to that supervisor.
"""

from __future__ import annotations

import argparse
import ctypes
import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import types
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

_MAX_LAUNCH_BYTES = 16384
_MAX_DESCRIPTOR = 1048575
_MIN_DESCRIPTOR = 3
_MAX_DESCRIPTOR_DIGITS = 7
_PR_SET_KEEPCAPS = 8
_PR_SET_NO_NEW_PRIVS = 38
_PR_CAP_AMBIENT = 47
_PR_CAP_AMBIENT_CLEAR_ALL = 4
_CAPABILITY_VERSION_3 = 0x20080522
_MAX_UID = 2**32 - 2
_MAX_SOURCE_BYTES = 2 * 1024 * 1024
_MAX_SOURCE_TOTAL = 8 * 1024 * 1024
_MAX_MANIFEST_BYTES = 4 * 1024 * 1024
_MAX_CREATION_BYTES = 32768
_MAX_MOUNT_BYTES = 1024 * 1024
_MAX_PROC_BYTES = 65536
_MAX_READ_PATHS = 32
_LAUNCH_VERSION = 2
_PHASE_VERSION = 2
_CONTEXT_LAUNCH_VERSION = 3
_CHECKPOINT_LAUNCH_VERSION = 4
_LOCAL_FILESYSTEMS = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_HELPERS = ("storage_provider_protocol", "storage_mounts", "storage_provider_sandbox")
_CONTEXT_HELPERS = (
    *_HELPERS,
    "storage_provider_inventory_codec",
    "storage_provider_intake",
    "storage_provider_creation",
    "storage_provider_context_manifest",
)
_LAUNCH_FIELDS = frozenset(
    {
        "schema_version",
        "uid",
        "gid",
        "interpreter",
        "manifest_fd",
        "lock_fd",
        "parent_pidfd",
        "read_paths",
        "helpers",
    }
)


class ProviderStageError(ValueError):
    """Closed refusal; never disclose Root inputs or application exception values."""


def _need(value: object) -> None:
    if not value:
        raise ProviderStageError


def _descriptor(value: str) -> int:
    _need(value.isascii() and value.isdecimal() and len(value) <= _MAX_DESCRIPTOR_DIGITS)
    result = int(value)
    _need(_MIN_DESCRIPTOR <= result <= _MAX_DESCRIPTOR)
    return result


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _metadata(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_uid,
        info.st_gid,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def decode_launch(raw: bytes) -> dict[str, object]:
    """Pure internal grammar. Decoded values alone grant no launch authority."""
    _need(type(raw) is bytes and 0 < len(raw) <= _MAX_LAUNCH_BYTES)
    value = json.loads(raw, object_pairs_hook=_unique)
    _need(type(value) is dict and set(value) == _LAUNCH_FIELDS)
    _need(
        type(value["schema_version"]) is int
        and value["schema_version"]
        in {_LAUNCH_VERSION, _CONTEXT_LAUNCH_VERSION, _CHECKPOINT_LAUNCH_VERSION}
    )
    for name in ("uid", "gid"):
        _need(type(value[name]) is int and 1 <= value[name] <= _MAX_UID)
    interpreter = value["interpreter"]
    _need(type(interpreter) is str and 1 < len(interpreter) <= 4096)  # noqa: PLR2004 - protected path bound
    _need(re.fullmatch(r"/[A-Za-z0-9_./-]+", interpreter) is not None)
    _need(
        str(Path(interpreter)) == interpreter
        and not {".", ".."}.intersection(Path(interpreter).parts)
    )
    descriptors = []
    for name in ("manifest_fd", "lock_fd", "parent_pidfd"):
        number = value[name]
        _need(type(number) is int and _MIN_DESCRIPTOR <= number <= _MAX_DESCRIPTOR)
        descriptors.append(number)
    paths = value["read_paths"]
    _need(type(paths) is list and 0 < len(paths) <= _MAX_READ_PATHS)
    for path in paths:
        _need(type(path) is str and 1 < len(path) <= 4096)  # noqa: PLR2004 - protected path bound
        _need(re.fullmatch(r"/[A-Za-z0-9_./-]+", path) is not None)
        _need(str(Path(path)) == path and not {".", ".."}.intersection(Path(path).parts))
    _need(paths == sorted(set(paths)))
    helpers = value["helpers"]
    names = _helper_names(value)
    _need(type(helpers) is dict and set(helpers) == set(names))
    for name in names:
        helper = helpers[name]
        _need(type(helper) is dict and set(helper) == {"fd", "sha256"})
        _need(type(helper["fd"]) is int and _MIN_DESCRIPTOR <= helper["fd"] <= _MAX_DESCRIPTOR)
        _need(type(helper["sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}", helper["sha256"]))
        descriptors.append(helper["fd"])
    _need(len(set(descriptors)) == len(descriptors))
    canonical = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
    _need(raw == canonical)
    return cast("dict[str, object]", value)


def _helper_names(launch: dict[str, object]) -> tuple[str, ...]:
    version = launch["schema_version"]
    _need(
        type(version) is int
        and version in {_LAUNCH_VERSION, _CONTEXT_LAUNCH_VERSION, _CHECKPOINT_LAUNCH_VERSION}
    )
    return _HELPERS if version == _LAUNCH_VERSION else _CONTEXT_HELPERS


def _local_descriptor(descriptor: int) -> None:
    with Path(f"/proc/self/fdinfo/{descriptor}").open("rb") as stream:
        info = stream.read(_MAX_PROC_BYTES + 1)
    _need(len(info) <= _MAX_PROC_BYTES)
    identifiers = re.findall(rb"^mnt_id:\s+([1-9][0-9]*)$", info, re.MULTILINE)
    _need(len(identifiers) == 1)
    with Path("/proc/self/mountinfo").open("rb") as stream:
        rows = stream.read(_MAX_MOUNT_BYTES + 1)
    _need(len(rows) <= _MAX_MOUNT_BYTES)
    matching = [line for line in rows.splitlines() if line.partition(b" ")[0] == identifiers[0]]
    _need(len(matching) == 1)
    filesystem = matching[0].partition(b" - ")[2].partition(b" ")[0].decode("ascii")
    _need(filesystem in _LOCAL_FILESYSTEMS)


def _protected_bytes(descriptor: int, maximum: int) -> bytes:
    _local_descriptor(descriptor)
    info = os.fstat(descriptor)
    _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1)
    _need(stat.S_IMODE(info.st_mode) in {0o400, 0o440})
    _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY)
    _need(0 < info.st_size <= maximum)
    raw = os.pread(descriptor, maximum + 1, 0)
    _need(_metadata(os.fstat(descriptor)) == _metadata(info))
    _need(len(raw) == info.st_size)
    return raw


def _launch(descriptor: int) -> dict[str, object]:
    return decode_launch(_protected_bytes(descriptor, _MAX_LAUNCH_BYTES))


def _helpers(launch: dict[str, object], *, stage_bytes: int = 0) -> dict[str, types.ModuleType]:
    """Capture every Root-owned source before compiling any of it; no import path."""
    entries = cast("dict[str, dict[str, object]]", launch["helpers"])
    names = _helper_names(launch)
    if launch["schema_version"] != _LAUNCH_VERSION:
        _need(type(stage_bytes) is int and 0 < stage_bytes <= _MAX_SOURCE_BYTES)
    total = stage_bytes
    captured = {}
    for name in names:
        entry = entries[name]
        _need(total < _MAX_SOURCE_TOTAL)
        raw = _protected_bytes(
            cast("int", entry["fd"]), min(_MAX_SOURCE_BYTES, _MAX_SOURCE_TOTAL - total)
        )
        _need(hashlib.sha256(raw).hexdigest() == entry["sha256"])
        captured[name] = raw
        total += len(raw)
        _need(total <= _MAX_SOURCE_TOTAL)
    package = None
    if launch["schema_version"] != _LAUNCH_VERSION:
        _need(not any(name == "hfcache" or name.startswith("hfcache.") for name in sys.modules))
        package = types.ModuleType("hfcache")
        package.__path__ = []
        sys.modules["hfcache"] = package
    modules = {}
    for name in names:
        identity = "hfcache." + name if package is not None else "_hfcache_storage_tcb_" + name
        _need(identity not in sys.modules)
        module = types.ModuleType(identity)
        module.__file__ = "<Root-captured-" + name + ">"
        if package is not None:
            module.__package__ = "hfcache"
            setattr(package, name, module)
        sys.modules[identity] = module
        # Only captured, hash-matched Root-owned stdlib sources. Never app code.
        exec(compile(captured[name], module.__file__, "exec"), module.__dict__)  # noqa: S102
        modules[name] = module
    return modules


def _creation_binding(value: object) -> None:
    _need(type(value) is dict and set(value) == {"evidence_json", "digest"})
    creation = cast("dict[str, object]", value)
    _need(type(creation["evidence_json"]) is str)
    raw = cast("str", creation["evidence_json"]).encode()
    _need(0 < len(raw) <= _MAX_CREATION_BYTES)
    _need(
        hashlib.sha256(b"hfcache-storage-created-child-v1\0" + raw).hexdigest()
        == creation["digest"]
    )


def _manifest_scope(
    raw: bytes, launch: dict[str, object], modules: dict[str, types.ModuleType]
) -> tuple[Any, str, int, int | None]:
    if launch["schema_version"] == _CHECKPOINT_LAUNCH_VERSION:
        sealed = modules["storage_provider_context_manifest"].decode_original_checkpoint_input(raw)
        _need(json.loads(sealed.child_bytes) == {"uid": launch["uid"], "gid": launch["gid"]})
        request = sealed.message.request
        _need(request is not None and request.original_root is not None)
        return request, "original-checkpoint", json.loads(sealed.parent_bytes)["pid"], None
    if launch["schema_version"] == _CONTEXT_LAUNCH_VERSION:
        manifest = modules["storage_provider_context_manifest"].decode_context_manifest(raw)
        _need(json.loads(manifest.child_bytes) == {"uid": launch["uid"], "gid": launch["gid"]})
        message = manifest.intake.message
        _need(message.command == "execute" and message.request is not None)
        return (
            message.request,
            manifest.phase,
            json.loads(manifest.parent_bytes)["pid"],
            manifest.mounted_id,
        )
    _need(type(launch["schema_version"]) is int and launch["schema_version"] == _LAUNCH_VERSION)
    body = json.loads(raw, object_pairs_hook=_unique)
    _need(type(body) is dict and type(body.get("schema_version")) is int)
    _need(body["schema_version"] in {1, _PHASE_VERSION})
    fields = {
        "schema_version",
        "message_json",
        "validation_policy",
        "validation_policy_digest",
        "inventory",
        "inventory_digest",
        "parent",
        "child",
        "lock",
    }
    if body["schema_version"] == _PHASE_VERSION:
        fields |= {"phase", "creation"}
    _need(set(body) == fields)
    _need(type(body["message_json"]) is str)
    _need(body["child"] == {"uid": launch["uid"], "gid": launch["gid"]})
    wire = body["message_json"].encode()
    message = modules["storage_provider_protocol"].decode_request(
        len(wire).to_bytes(4, "big") + wire
    )
    request = message.request
    _need(message.command == "execute" and request is not None)
    phase = "validate"
    if body["schema_version"] == 1:
        _need(request.action in {"validate", "realize"})
    else:
        phase = body["phase"]
        _need(
            type(phase) is str
            and phase in {"initialize-parent", "initialize-archive", "initialize-validate"}
        )
        _need(request.action == "initialize" and request.target_id != "default")
        _need(request.original_root is None and request.archive_subdirectory is not None)
        if phase == "initialize-parent":
            _need(body["creation"] is None)
        else:
            _creation_binding(body["creation"])
    donor = body["parent"]["pid"]
    _need(type(donor) is int and donor > 0)
    return request, phase, donor, None


def _sandbox_inputs(
    launch: dict[str, object], modules: dict[str, types.ModuleType]
) -> tuple[tuple[Path, ...], tuple[Path, ...], tuple[Path, ...]]:
    raw = _protected_bytes(cast("int", launch["manifest_fd"]), _MAX_MANIFEST_BYTES)
    request, phase, donor, mounted_id = _manifest_scope(raw, launch, modules)
    point = Path(request.original_root or (request.managed_mount_base + "/" + request.target_id))
    if phase == "initialize-parent":
        point = Path(request.managed_mount_base) / (".provider-control-" + request.target_id)
    read_paths = tuple(Path(value) for value in cast("list[str]", launch["read_paths"]))
    base = Path(request.managed_mount_base)
    _need(
        all(
            not path.is_relative_to(base)
            and not base.is_relative_to(path)
            and not path.is_relative_to(point)
            and not point.is_relative_to(path)
            for path in read_paths
        )
    )
    expected = types.SimpleNamespace(
        server=request.server,
        export=request.parent_export
        + (
            "/" + request.archive_subdirectory
            if request.archive_subdirectory and phase != "initialize-parent"
            else ""
        ),
        mount_options=request.mount_options,
    )
    mounts = modules["storage_mounts"]
    with Path("/proc/self/mountinfo").open("rb") as stream:
        rows = stream.read(_MAX_MOUNT_BYTES + 1)
    _need(len(rows) <= _MAX_MOUNT_BYTES)
    writable = ()
    target_readonly = ()
    try:
        proof = mounts.verify_nfs_mount(
            mounts.parse_mountinfo(rows),
            mountpoint=str(point),
            expected=expected,
            allow_autofs_stack=request.original_root is not None,
        )
        _need(
            mounted_id is None
            or (proof.mount.mount_id == mounted_id and proof.mount.filesystem_type == "nfs4")
        )
    except mounts.MountProofError:
        _need(mounted_id is None)
        # An active ordinary witness must still match before any readiness.
        # No approved mount grants no write rule. The actual worker reports the
        # binding refusal without touching a local fallback or writable probe.
    else:
        volume_table = Path(f"/proc/{os.getpid()}/net/nfsfs/volumes")
        if phase == "original-checkpoint":
            target_readonly = (volume_table, point)
        else:
            target_readonly = (volume_table,)
            writable = (point,)
    readonly = (
        Path(f"/proc/{os.getpid()}"),
        Path(f"/proc/{donor}/stat"),
        Path(f"/proc/{donor}/status"),
        Path("/proc/1/mountinfo"),
        Path("/proc/sys/kernel/random/boot_id"),
        Path("/dev/urandom"),
        *target_readonly,
    )
    return read_paths, readonly, writable


def _payload_entry(payload: tuple[int, ...], *, checkpoint: bool) -> tuple[str, str]:
    if checkpoint:
        for descriptor in payload:
            fcntl.fcntl(descriptor, fcntl.F_SETFD, 0)
        return "hfcache.storage_provider_checkpoint_worker", "C"
    for descriptor in payload:
        os.set_inheritable(descriptor, True)  # noqa: FBT003 - positional-only OS API
    return "hfcache.storage_provider_worker", "C.UTF-8"


class _CapabilityHeader(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]


class _CapabilityData(ctypes.Structure):
    _fields_ = [
        ("effective", ctypes.c_uint32),
        ("permitted", ctypes.c_uint32),
        ("inheritable", ctypes.c_uint32),
    ]


def _drop(uid: int, gid: int) -> None:
    library = ctypes.CDLL(None, use_errno=True)
    _need(library.prctl(_PR_SET_KEEPCAPS, 0, 0, 0, 0) == 0)
    _need(library.prctl(_PR_CAP_AMBIENT, _PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0) == 0)
    _need(library.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) == 0)
    os.setgroups([])
    os.setresgid(gid, gid, gid)
    os.setresuid(uid, uid, uid)
    header = _CapabilityHeader(_CAPABILITY_VERSION_3, 0)
    data = (_CapabilityData * 2)()
    _need(library.capset(ctypes.byref(header), ctypes.byref(data)) == 0)
    _need(os.getresuid() == (uid,) * 3 and os.getresgid() == (gid,) * 3)
    _need(not os.getgroups())


def main(argv: list[str] | None = None) -> int:
    if os.getresuid() != (0, 0, 0):
        sys.stderr.write("provider stage principal refused\n")
        return 70
    try:
        _need(Path("/proc/self/uid_map").read_bytes().split() == [b"0", b"0", b"4294967295"])
        for namespace in ("pid", "mnt"):
            _need(
                Path("/proc/self/ns/" + namespace).stat().st_ino
                == Path("/proc/thread-self/ns/" + namespace).stat().st_ino
                == Path("/proc/1/ns/" + namespace).stat().st_ino
            )
    except (OSError, ValueError):
        sys.stderr.write("provider stage principal refused\n")
        return 70
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("stage-fd", "launch-fd", "first-gate-fd", "second-gate-fd", "ready-fd"):
        parser.add_argument("--" + name, type=_descriptor, required=True)
    args = parser.parse_args(argv)
    control = (
        args.stage_fd,
        args.launch_fd,
        args.first_gate_fd,
        args.second_gate_fd,
        args.ready_fd,
    )
    remaining = list(control)
    try:
        _need(len(set(control)) == len(control))
        # Root waits before reading even the protected local launch document.
        _need(os.read(args.first_gate_fd, 1) == b"1")
        _need(__file__ == f"/proc/self/fd/{args.stage_fd}")
        stage_raw = _protected_bytes(args.stage_fd, _MAX_SOURCE_BYTES)
        launch = _launch(args.launch_fd)
        checkpoint = launch["schema_version"] == _CHECKPOINT_LAUNCH_VERSION
        payload = tuple(
            cast("int", launch[name]) for name in ("manifest_fd", "lock_fd", "parent_pidfd")
        )
        entries = cast("dict[str, dict[str, object]]", launch["helpers"])
        helpers = tuple(cast("int", entries[name]["fd"]) for name in _helper_names(launch))
        _need(len({*control, *payload, *helpers}) == len(control) + len(payload) + len(helpers))
        modules = _helpers(launch, stage_bytes=len(stage_raw))
        read_paths, readonly, writable = _sandbox_inputs(launch, modules)
        _drop(cast("int", launch["uid"]), cast("int", launch["gid"]))
        if checkpoint:
            modules["storage_provider_sandbox"].restrict_current(
                read_execute=read_paths,
                read_only=readonly,
                writable=writable,
                checkpoint_ready_fd=args.ready_fd,
            )
        else:
            modules["storage_provider_sandbox"].restrict_current(
                read_execute=read_paths, read_only=readonly, writable=writable
            )
        for descriptor in helpers:
            os.close(descriptor)
        _need(os.write(args.ready_fd, b"R") == 1)
        _need(os.read(args.second_gate_fd, 1) == b"2")
        while remaining:
            os.close(remaining.pop())
        worker, locale = _payload_entry(payload, checkpoint=checkpoint)
        interpreter = cast("str", launch["interpreter"])
        os.execve(  # noqa: S606 - protected interpreter, fixed module, already unprivileged
            interpreter,
            [
                interpreter,
                "-I",
                "-B",
                "-m",
                worker,
                "--manifest-fd",
                str(payload[0]),
                "--lock-fd",
                str(payload[1]),
                "--parent-pidfd",
                str(payload[2]),
            ],
            {
                "PATH": "/usr/bin:/bin",
                "LC_ALL": locale,
                "HOME": "/nonexistent",
                "XDG_CACHE_HOME": "/nonexistent",
                "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
                "HF_HUB_OFFLINE": "1",
                "HF_DATASETS_OFFLINE": "1",
            },
        )
    except Exception:  # noqa: BLE001 - fixed isolated TCB refusal, no protected disclosure
        sys.stderr.write("provider stage unavailable\n")
        return 70
    finally:
        for descriptor in remaining:
            with suppress(OSError):
                os.close(descriptor)
    return 70


if __name__ == "__main__":
    raise SystemExit(main())
