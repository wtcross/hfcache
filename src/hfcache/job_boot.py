"""Read the live boot UUID for native job and cohort identity (INV-025)."""

import os
import stat
from pathlib import Path
from uuid import UUID

from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, MountRecord, parse_mountinfo

_KERNEL_BOOT = Path("/proc/sys/kernel/random/boot_id")
_PROJECTED_BOOT = Path("/run/hfcache-storage-provider/boot-id")
_FLAGS = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK


def _require(condition: object) -> None:
    if not condition:
        message = "unproved kernel boot identity"
        raise ValueError(message)


def _bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        value = stream.read(limit + 1)
    _require(len(value) <= limit)
    return value


def _uuid(raw: bytes) -> str:
    value = str(UUID(raw.decode("ascii").rstrip("\n")))
    _require(raw == (value + "\n").encode("ascii"))
    return value


def _mount() -> MountRecord:
    rows = parse_mountinfo(_bounded(Path("/proc/self/mountinfo"), MAX_MOUNTINFO_BYTES))
    matches = [row for row in rows if row.mount_point == _PROJECTED_BOOT]
    _require(len(matches) == 1)
    row = matches[0]
    _require(
        row.root == Path("/sys/kernel/random/boot_id")
        and row.filesystem_type == row.source == "proc"
        and {"ro", "nosuid", "nodev", "noexec"}.issubset(row.options)
        and "rw" not in row.options
    )
    return row


def _projected() -> str:
    # Only the selected stock public API needs this one read-only kernel file.
    # The retained descriptor must be the specific procfs mount seen in the table.
    mount = _mount()
    descriptor = os.open(_PROJECTED_BOOT, _FLAGS)
    try:
        info = os.fstat(descriptor)
        _require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == 0
            and not info.st_mode & 0o222
            and (os.major(info.st_dev), os.minor(info.st_dev)) == mount.device
        )
        actual = [
            line.split()
            for line in _bounded(Path(f"/proc/self/fdinfo/{descriptor}"), 16384).splitlines()
            if line.startswith(b"mnt_id:")
        ]
        _require(actual == [[b"mnt_id:", str(mount.mount_id).encode("ascii")]])
        first = os.read(descriptor, 128)
        _require(
            first == os.pread(descriptor, 128, 0)
            and mount == _mount()
            and os.path.samestat(info, _PROJECTED_BOOT.stat(follow_symlinks=False))
        )
        return _uuid(first)
    finally:
        os.close(descriptor)


def current_boot_id() -> str:
    """Use the live kernel directly or its exact stock native API projection."""
    try:
        direct = _uuid(_bounded(_KERNEL_BOOT, 128))
    except FileNotFoundError, PermissionError:
        direct = None
    if direct is not None:
        try:
            _PROJECTED_BOOT.lstat()
        except FileNotFoundError, PermissionError:
            return direct

    from hfcache.native_provider_startup import in_native_provider_service  # noqa: PLC0415

    if not in_native_provider_service():
        if direct is None:
            message = "live kernel boot UUID unavailable"
            raise ValueError(message)
        return direct
    projected = _projected()
    _require(direct is None or direct == projected)
    return projected
