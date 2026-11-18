"""Protected ordinary managed-mount input preparation and abort (ADR180)."""

# Captured child modules share these fixed private process and binding checks.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import types
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, cast

ORDINARY_EFFECT_KIND = "storage-provider-ordinary-mount-program"
ORDINARY_EFFECT_STAGE = "storage_provider_helper_effect_stage.py"
ORDINARY_EFFECT_PHASE = "mount-archive"
ORDINARY_EFFECT_BACKEND = "linux-nfs4.2-tcp-sys-v1"
ORDINARY_EFFECT_LIBC = "/usr/lib64/libc.so.6"
ORDINARY_EFFECT_HELPERS = (
    "authority_guard",
    "storage_mounts",
    "storage_provider_protocol",
    "storage_provider_bootstrap",
    "storage_provider_cgroup",
    "storage_provider_helper_cgroup",
    "storage_provider_helper_filter",
    "storage_provider_nfs4_arguments",
    "storage_provider_nfs4_syscall",
    "storage_provider_helper_stage",
)
MAX_EFFECT_PROFILE_BYTES = 16 * 1024
MAX_EFFECT_SOURCE_BYTES = 2 * 1024 * 1024
MAX_EFFECT_TOTAL_BYTES = 8 * 1024 * 1024
MAX_ORDINARY_PREPARATION_BYTES = 4 * 1024 * 1024
ORDINARY_PREPARATION_KIND = "storage-provider-ordinary-mount-preparation"
_EXTRA_SOURCES = ORDINARY_EFFECT_HELPERS[-2:]
_PREPARATION_FIELDS = {
    "schema_version",
    "kind",
    "launch",
    "extra_helpers",
    "boot_id",
    "epoch_digest",
    "intake_digest",
    "admission_digest",
}
_LAUNCH_FIELDS = {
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
_DONOR_FIELDS = {"pid", "start_ticks", "pidfd", "lock_fd"}
_TARGET_FIELDS = {"fd", "path", "identity", "parent_identity", "mount_id"}
_ENTRY_SLOTS = ("--launch-fd", "--stage-fd", "--attachment-fd", "--effect-fd", "--status-fd")
_LOCAL_FILESYSTEMS = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_MAX_MOUNTINFO_BYTES = 1024 * 1024
_MAX_FDINFO_BYTES = 16384
_MIN_FD = 3
_MAX_FD = 1048575
_FIELDS = {
    "schema_version",
    "kind",
    "phase",
    "controller_id",
    "selection_digest",
    "profile",
    "backend_profile",
    "libc_sha256",
    "stage",
    "helpers",
}
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
_DIGEST = r"[a-f0-9]{64}"
_SOURCE_PATH = r"/[A-Za-z0-9_./-]{1,4094}"


class HelperEffectSourceError(ValueError):
    """Fixed refusal without protected source paths or native details."""

    def __init__(self) -> None:
        super().__init__("provider-helper-effect-source-unverified")


def _need(condition: object) -> None:
    if not condition:
        raise HelperEffectSourceError


def _unique(values: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in values:
        _need(key not in result)
        result[key] = value
    return result


def _text(value: object, pattern: str) -> str:
    _need(type(value) is str and re.fullmatch(pattern, value) is not None)
    return cast("str", value)


def _canonical(value: object) -> bytes:
    return (
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        + "\n"
    ).encode()


@dataclass(frozen=True, slots=True)
class HelperEffectSource:
    name: str
    path: str
    sha256: str


@dataclass(frozen=True, slots=True)
class HelperEffectSourceProfile:
    controller_id: str
    selection_digest: str
    profile: str
    libc_sha256: str
    stage: HelperEffectSource
    helpers: tuple[HelperEffectSource, ...]


def _source(name: str, filename: str, value: object) -> HelperEffectSource:
    _need(type(value) is dict and set(value) == {"path", "sha256"})
    row = cast("dict[str, object]", value)
    path = _text(row["path"], _SOURCE_PATH)
    parsed = PurePosixPath(path)
    _need(parsed.is_absolute() and not path.startswith("//") and path == str(parsed))
    _need(parsed.name == filename and ".." not in parsed.parts)
    return HelperEffectSource(name, path, _text(row["sha256"], _DIGEST))


def decode_effect_source_profile(raw: bytes) -> HelperEffectSourceProfile:
    """Parse one closed ordinary mount profile workspace-independent and inertly."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_EFFECT_PROFILE_BYTES)
        value = json.loads(raw, object_pairs_hook=_unique)
        _need(type(value) is dict and set(value) == _FIELDS)
        _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
        _need(type(value["kind"]) is str and value["kind"] == ORDINARY_EFFECT_KIND)
        _need(type(value["phase"]) is str and value["phase"] == ORDINARY_EFFECT_PHASE)
        _need(type(value["profile"]) is str and value["profile"] in {"native", "rootless"})
        _need(
            type(value["backend_profile"]) is str
            and value["backend_profile"] == ORDINARY_EFFECT_BACKEND
        )
        entries = value["helpers"]
        _need(type(entries) is dict and set(entries) == set(ORDINARY_EFFECT_HELPERS))
        stage = _source("stage", ORDINARY_EFFECT_STAGE, value["stage"])
        helpers = tuple(
            _source(name, name + ".py", entries[name]) for name in ORDINARY_EFFECT_HELPERS
        )
        _need(len({item.path for item in (stage, *helpers)}) == 1 + len(helpers))
        _need(_canonical(value) == raw)
        return HelperEffectSourceProfile(
            _text(value["controller_id"], _UUID),
            _text(value["selection_digest"], _DIGEST),
            value["profile"],
            _text(value["libc_sha256"], _DIGEST),
            stage,
            helpers,
        )
    except (ValueError, TypeError, RecursionError):
        raise HelperEffectSourceError from None


def require_effect_source_closure(
    raw: bytes, stage: bytes, helpers: dict[str, bytes]
) -> HelperEffectSourceProfile:
    """Verify every ordered source role before a caller considers compilation."""
    profile = decode_effect_source_profile(raw)
    _need(type(helpers) is dict and set(helpers) == set(ORDINARY_EFFECT_HELPERS))
    total = len(raw)
    for source, body in (
        (profile.stage, stage),
        *((source, helpers[source.name]) for source in profile.helpers),
    ):
        _need(type(body) is bytes and 0 < len(body) <= MAX_EFFECT_SOURCE_BYTES)
        total += len(body)
        _need(total <= MAX_EFFECT_TOTAL_BYTES)
        _need(hashlib.sha256(body).hexdigest() == source.sha256)
    return profile


def _fd(value: object) -> int:
    _need(type(value) is int and _MIN_FD <= value <= _MAX_FD)
    return cast("int", value)


def _helper_slots(value: object, names: tuple[str, ...]) -> dict[str, dict[str, object]]:
    _need(type(value) is dict and set(value) == set(names))
    slots = cast("dict[str, dict[str, object]]", value)
    for entry in slots.values():
        _need(type(entry) is dict and set(entry) == {"fd", "sha256"})
        _fd(entry["fd"])
        _text(entry["sha256"], _DIGEST)
    return slots


def decode_ordinary_preparation(raw: bytes) -> dict[str, Any]:
    """Decode closed inert input data before any borrowed source is compiled."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_ORDINARY_PREPARATION_BYTES)
        value = json.loads(raw, object_pairs_hook=_unique)
        _need(type(value) is dict and set(value) == _PREPARATION_FIELDS)
        _need(_canonical(value) == raw and type(value["schema_version"]) is int)
        _need(value["schema_version"] == 1 and value["kind"] == ORDINARY_PREPARATION_KIND)
        _text(value["boot_id"], _UUID)
        for name in ("epoch_digest", "admission_digest", "intake_digest"):
            _text(value[name], _DIGEST)
        launch = value["launch"]
        _need(type(launch) is dict and set(launch) == _LAUNCH_FIELDS)
        _need(type(launch["schema_version"]) is int and launch["schema_version"] == 1)
        _need(launch["phase"] == ORDINARY_EFFECT_PHASE)
        _need(type(launch["donor"]) is dict and set(launch["donor"]) == _DONOR_FIELDS)
        _need(type(launch["target"]) is dict and set(launch["target"]) == _TARGET_FIELDS)
        _fd(launch["stage_fd"])
        _fd(launch["program_fd"])
        _fd(launch["pin_fd"])
        _fd(launch["donor"]["pidfd"])
        _fd(launch["donor"]["lock_fd"])
        _fd(launch["target"]["fd"])
        _text(launch["program_sha256"], _DIGEST)
        _helper_slots(launch["helpers"], ORDINARY_EFFECT_HELPERS[:-2])
        _helper_slots(value["extra_helpers"], _EXTRA_SOURCES)
        return cast("dict[str, Any]", value)
    except (KeyError, OSError, TypeError, ValueError, RecursionError):
        raise HelperEffectSourceError from None


def encode_ordinary_preparation(value: dict[str, object]) -> bytes:
    raw = _canonical(value)
    decode_ordinary_preparation(raw)
    return raw


def _root_owner(info: os.stat_result) -> None:
    _need(info.st_uid == 0)


def _read_fixed(path: Path, bound: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(bound + 1)
    _need(0 < len(data) <= bound)
    return data


def _local_input(fd: int, inode: int) -> None:
    rows = _read_fixed(Path(f"/proc/self/fdinfo/{fd}"), _MAX_FDINFO_BYTES).splitlines()
    mounts = [row.split()[1] for row in rows if row.startswith(b"mnt_id:")]
    _need(len(mounts) == 1 and mounts[0].isdigit())
    _need([row.split()[1] for row in rows if row.startswith(b"ino:")] == [str(inode).encode()])
    records = _read_fixed(Path("/proc/self/mountinfo"), _MAX_MOUNTINFO_BYTES).splitlines()
    matches = [
        row.partition(b" - ")[2].split()[0] for row in records if row.split()[0] == mounts[0]
    ]
    _need(len(matches) == 1 and matches[0].decode("ascii") in _LOCAL_FILESYSTEMS)


def _file_stamp(info: os.stat_result) -> tuple[int, ...]:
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


def _protected_input(fd: int, bound: int) -> bytes:
    before = os.fstat(fd)
    _root_owner(before)
    _need(stat.S_ISREG(before.st_mode) and before.st_nlink == 1)
    _need(stat.S_IMODE(before.st_mode) in {0o400, 0o440} and 0 < before.st_size <= bound)
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    _need(flags & os.O_ACCMODE == os.O_RDONLY and not flags & os.O_PATH)
    _local_input(fd, before.st_ino)
    raw = os.pread(fd, bound + 1, 0)
    _need(len(raw) == before.st_size and _file_stamp(os.fstat(fd)) == _file_stamp(before))
    return raw


def _control_pipe(fd: int, access: int) -> tuple[int, int]:
    info = os.fstat(fd)
    _root_owner(info)
    _need(stat.S_ISFIFO(info.st_mode))
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    _need(flags & os.O_ACCMODE == access and not flags & os.O_PATH)
    return info.st_dev, info.st_ino


def _entry_descriptors(argv: list[str]) -> tuple[int, int, int, int, int]:
    _need(len(argv) == 2 * len(_ENTRY_SLOTS) and tuple(argv[::2]) == _ENTRY_SLOTS)
    values = tuple(_fd(int(_text(value, r"[1-9][0-9]{0,6}"))) for value in argv[1::2])
    _need(len(set(values)) == len(_ENTRY_SLOTS))
    return cast("tuple[int, int, int, int, int]", values)


def _source_capture(
    document: dict[str, Any], external: tuple[int, int, int, int, int]
) -> tuple[HelperEffectSourceProfile, dict[str, bytes], set[int]]:
    launch, stage_fd = document["launch"], external[1]
    _need(launch["stage_fd"] == stage_fd and __file__ == f"/proc/self/fd/{stage_fd}")
    slots = launch["helpers"] | document["extra_helpers"]
    descriptors = (
        *external,
        launch["program_fd"],
        launch["pin_fd"],
        launch["donor"]["pidfd"],
        launch["target"]["fd"],
        *(slots[name]["fd"] for name in ORDINARY_EFFECT_HELPERS),
    )
    _need(len(set(descriptors)) == len(descriptors))
    config = _protected_input(launch["program_fd"], MAX_EFFECT_PROFILE_BYTES)
    _need(hashlib.sha256(config).hexdigest() == launch["program_sha256"])
    profile = decode_effect_source_profile(config)
    sources = (
        ("stage", stage_fd, profile.stage),
        *((role.name, slots[role.name]["fd"], role) for role in profile.helpers),
    )
    bodies = {}
    identities = set()
    metadata_slots = external[0], launch["program_fd"]
    for fd in metadata_slots:
        info = os.fstat(fd)
        identities.add((info.st_dev, info.st_ino))
    _need(len(identities) == len(metadata_slots))
    total = len(config)
    for name, fd, role in sources:
        if name != "stage":
            _need(slots[name]["sha256"] == role.sha256)
        _need(str(Path(f"/proc/self/fd/{fd}").readlink()) == role.path)
        body = _protected_input(fd, MAX_EFFECT_SOURCE_BYTES)
        info = os.fstat(fd)
        identity = info.st_dev, info.st_ino
        _need(identity not in identities)
        identities.add(identity)
        total += len(body)
        _need(total <= MAX_EFFECT_TOTAL_BYTES and hashlib.sha256(body).hexdigest() == role.sha256)
        bodies[name] = body
    return (
        profile,
        {name: bodies[name] for name in ORDINARY_EFFECT_HELPERS},
        {0, 1, 2, *descriptors},
    )


def _load_preparation_helpers(bodies: dict[str, bytes]) -> dict[str, types.ModuleType]:
    _need(set(bodies) == set(ORDINARY_EFFECT_HELPERS))
    _need(not any(name == "hfcache" or name.startswith("hfcache.") for name in sys.modules))
    package = types.ModuleType("hfcache")
    package.__path__ = []
    sys.modules["hfcache"] = package
    result = {}
    for name in ORDINARY_EFFECT_HELPERS:
        module = types.ModuleType("hfcache." + name)
        module.__file__, module.__package__ = "<ordinary-captured-" + name + ">", "hfcache"
        sys.modules[module.__name__] = module
        setattr(package, name, module)
        exec(compile(bodies[name], module.__file__, "exec"), module.__dict__)  # noqa: S102 - verified closed bodies
        result[name] = module
    return result


def _validate_work(
    document: dict[str, Any],
    profile: HelperEffectSourceProfile,
    modules: dict[str, types.ModuleType],
    external: tuple[int, int, int, int, int],
) -> None:
    launch_fd, _, attachment, effect, status = external
    utils = modules["storage_provider_helper_stage"]
    launch = utils.require_stage_descriptors(
        _canonical(document["launch"]),
        launch_fd=launch_fd,
        attachment_fd=attachment,
        effect_fd=effect,
        ready_fd=status,
    )
    bootstrap = modules["storage_provider_bootstrap"].ProtectedProviderBootstrap(
        Path(launch["bootstrap_path"])
    )
    _need(hashlib.sha256(bootstrap._file.body).hexdigest() == launch["bootstrap_sha256"])
    settings = bootstrap.settings
    _need(
        (profile.controller_id, profile.selection_digest, profile.profile)
        == (settings.scope.controller_id, settings.selection_digest, settings.profile)
    )
    _need(settings.boot_id == document["boot_id"])
    _need(hashlib.sha256(bootstrap.admission_epoch()).hexdigest() == document["epoch_digest"])
    message = utils._canonical_message(launch, modules["storage_provider_protocol"])
    _need(message.request is not None and message.request.action == "realize")
    _need(message.request.target_id != "default")
    operation = bootstrap.authorize(message)
    utils._group(launch, modules)
    utils._pin(launch, bootstrap, modules)
    utils._target(launch, operation, modules)
    _need(hashlib.sha256(bootstrap.admission_epoch()).hexdigest() == document["epoch_digest"])


def _require_isolated_root() -> None:
    _need(os.getresuid() == (0, 0, 0))
    _need(sys.flags.isolated == 1 and sys.flags.no_site == 1 and sys.dont_write_bytecode)


def main(argv: list[str] | None = None) -> int:
    """Emit P for restricted preparation, then accept only abort EOF."""
    try:
        _require_isolated_root()
        external = _entry_descriptors(sys.argv[1:] if argv is None else argv)
        launch_fd, _, attachment, effect, status = external
        identities = (
            _control_pipe(attachment, os.O_RDONLY),
            _control_pipe(effect, os.O_RDONLY),
            _control_pipe(status, os.O_WRONLY),
        )
        _need(len(set(identities)) == len(identities))
        os.set_blocking(status, False)
        attached = os.read(attachment, 1)
        if not attached:
            return 0  # No preparation or stopped proof was emitted.
        _need(attached == b"1" and not os.read(attachment, 1))
        document = decode_ordinary_preparation(
            _protected_input(launch_fd, MAX_ORDINARY_PREPARATION_BYTES)
        )
        profile, bodies, descriptors = _source_capture(document, external)
        modules = _load_preparation_helpers(bodies)
        _validate_work(document, profile, modules, external)
        utils = modules["storage_provider_helper_stage"]
        utils._fd_inventory(descriptors)
        utils._no_shared_writes()
        pin = document["launch"]["pin_fd"]
        identity = _file_stamp(os.fstat(pin))[:6]
        modules["storage_provider_helper_filter"].restrict_helper(
            pin_fd=pin, output_fds=(status,), effect="prepare"
        )
        _need(_file_stamp(os.fstat(pin))[:6] == identity)
        _need(os.write(status, b"P") == 1)
        _need(not os.read(effect, 1))
        _need(_file_stamp(os.fstat(pin))[:6] == identity)
    except Exception:  # noqa: BLE001 - fixed private refusal and no diagnostic path disclosure
        return 70
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
