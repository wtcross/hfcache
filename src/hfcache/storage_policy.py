"""Read protected storage-provider allowlists at startup only (INV-026, ADR172).

Parsing policy never mounts, realizes or initializes storage. HTTP requests receive
only the already qualified immutable value, never a pathname or qualification flag.
"""

import json
import os
import stat
from typing import TYPE_CHECKING

from pydantic import ValidationError

from hfcache.errors import ConfigurationError, HfcacheError
from hfcache.storage import read_mount_table
from hfcache.storage_models import StorageProviderPolicy

if TYPE_CHECKING:
    from pathlib import Path

MAX_STORAGE_POLICY_BYTES = 1024 * 1024
_SERVICE_READ_ONLY_MODES = frozenset({0o440, 0o640})
_LOCAL_FILESYSTEMS = frozenset({"ext4", "xfs", "btrfs", "tmpfs", "overlay", "zfs"})


def _refuse() -> ConfigurationError:
    return ConfigurationError.single(
        "Storage provider policy is missing, unsafe, changed or invalid", code="HFCFG005"
    )


def _parent(path: Path) -> tuple[int, tuple[tuple[int, int], ...]]:
    if not path.is_absolute() or str(path) == "/" or ".." in path.parts:
        raise _refuse()
    descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    lineage = []
    try:
        root = os.fstat(descriptor)
        if root.st_uid != 0 or root.st_mode & 0o022:
            raise _refuse()  # noqa: TRY301 - close owned descriptor on custody refusal
        lineage.append((root.st_dev, root.st_ino))
        for part in path.parent.parts[1:]:
            child = os.open(
                part,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=descriptor,
            )
            os.close(descriptor)
            descriptor = child
            observed = os.fstat(descriptor)
            if observed.st_uid != 0 or observed.st_mode & 0o022:
                raise _refuse()  # noqa: TRY301 - close owned descriptor on custody refusal
            lineage.append((observed.st_dev, observed.st_ino))
        return descriptor, tuple(lineage)
    except BaseException:
        os.close(descriptor)
        raise


def _identity(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_uid,
        value.st_gid,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _constant(_value: str) -> object:
    raise ValueError


def _read(path: Path) -> bytes:
    entries = [entry for entry in read_mount_table() if path.is_relative_to(entry.mount_point)]
    if not entries:
        raise _refuse()
    mount = max(enumerate(entries), key=lambda item: (len(item[1].mount_point.parts), item[0]))[1]
    if mount.filesystem_type not in _LOCAL_FILESYSTEMS:
        raise _refuse()
    parent, lineage = _parent(path)
    descriptor = -1
    try:
        descriptor = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent
        )
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != 0
            or before.st_nlink != 1
            or stat.S_IMODE(before.st_mode) not in _SERVICE_READ_ONLY_MODES
            or not 0 < before.st_size <= MAX_STORAGE_POLICY_BYTES
        ):
            raise _refuse()
        chunks = []
        size = 0
        while block := os.read(descriptor, min(65536, MAX_STORAGE_POLICY_BYTES + 1 - size)):
            chunks.append(block)
            size += len(block)
            if size > MAX_STORAGE_POLICY_BYTES:
                raise _refuse()
        current, current_lineage = _parent(path)
        try:
            named = os.stat(path.name, dir_fd=current, follow_symlinks=False)
            if (
                current_lineage != lineage
                or _identity(before) != _identity(os.fstat(descriptor))
                or _identity(before) != _identity(named)
                or size != before.st_size
            ):
                raise _refuse()
        finally:
            os.close(current)
        return b"".join(chunks)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        os.close(parent)


def load_storage_provider_policy(path: Path) -> StorageProviderPolicy:
    """Qualify root custody and bounded exact bytes; no environment or JSON bypass."""
    try:
        value = json.loads(_read(path), object_pairs_hook=_object, parse_constant=_constant)
        return StorageProviderPolicy.model_validate(value)
    except OSError, ValueError, ValidationError, RecursionError, HfcacheError:
        raise _refuse() from None
