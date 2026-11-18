"""Anchored first writability probe for a selected, already-owned original."""

from __future__ import annotations

import errno
import os
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.paths import ArchiveLayout
from hfcache.storage import _exercise_writability
from hfcache.storage_provider_first_mkdir_evidence import KIND, MAX_FIRST_MKDIR_BYTES, reserved_leaf
from hfcache.storage_provider_identity import _require_descriptor_mount
from hfcache.storage_provider_protocol import _canonical

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.errors import Problem
    from hfcache.storage_provider_identity import InspectedStorageIdentity

_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_MAX_KERNEL_NUMBER = 2**64


def _require(condition: object) -> None:
    if not condition:
        raise FirstMkdirUnknownError


def _directory(info: os.stat_result) -> tuple[int, int, int, int, int]:
    _require(stat.S_ISDIR(info.st_mode))
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid


def _absent(descriptor: int, name: str) -> None:
    try:
        os.stat(name, dir_fd=descriptor, follow_symlinks=False)
    except FileNotFoundError as exc:
        _require(exc.errno == errno.ENOENT)
    else:
        raise FirstMkdirUnknownError


@dataclass(frozen=True, slots=True)
class FirstMkdirScope:
    """Per-operation leaf reservation bound to a selected original validation."""

    request_digest: str
    context_digest: str
    approval_digest: str

    def name(self) -> str:
        return reserved_leaf(self.request_digest, self.context_digest, self.approval_digest)


class FirstMkdirUnknownError(Exception):
    """Do not emit a normal stopped observation for ambiguous probe custody."""


class FirstMkdirReadOnlyError(Exception):
    """Raw EROFS, a stable pinned parent and no remaining reserved entry."""

    def __init__(self, evidence: bytes) -> None:
        self.evidence = evidence
        super().__init__("selected-first-mkdir-erofs")


def selected_first_writability(  # noqa: PLR0915 - keep the single pinned syscall and immediate postconditions together
    scope: FirstMkdirScope,
    identity: InspectedStorageIdentity,
    *,
    mounted_id: int,
    revalidate: Callable[[], None],
) -> list[Problem]:
    """Replace only the first mkdir of the existing writability check.

    Call inside the selected worker's retained identity and original guard.
    Proven EROFS interrupts the normal storage checks; unknown state is held.
    A successful mkdir runs the ordinary writability exercise in that one name.
    """
    name = scope.name()
    mount = identity.executor_mount.mount
    _require(
        identity.request_digest == scope.request_digest and identity.physical.target_id == "default"
    )
    _require(type(mounted_id) is int and 0 < mounted_id < _MAX_KERNEL_NUMBER)
    _require(identity.host_mount.mount == mount and mount.mount_id == mounted_id)
    revalidate()
    layout = ArchiveLayout(identity.root)
    directory = layout.health / name
    where = str(layout.archive_relative(directory))
    root = identity.descriptor
    _require_descriptor_mount(root, mounted_id)
    device, inode, *_ = _directory(os.fstat(root))
    _require(
        (os.major(device), os.minor(device)) == mount.device
        and inode == identity.physical.root_inode
    )
    with ExitStack() as owned:
        store = os.open(layout.store.name, _FLAGS, dir_fd=root)
        owned.callback(os.close, store)
        health = os.open(layout.health.name, _FLAGS, dir_fd=store)
        owned.callback(os.close, health)
        parents = ((root, layout.store.name, store), (store, layout.health.name, health))
        captured = tuple(_directory(os.fstat(fd)) for _, _, fd in parents)

        def current() -> None:
            revalidate()
            for (parent, leaf, fd), stamp in zip(parents, captured, strict=True):
                _require_descriptor_mount(fd, mounted_id)
                _require(stamp[0] == device and stamp == _directory(os.fstat(fd)))
                _require(stamp == _directory(os.stat(leaf, dir_fd=parent, follow_symlinks=False)))

        current()
        before = os.fstat(health)
        _absent(health, name)
        try:
            os.mkdir(name, 0o700, dir_fd=health)
        except OSError as exc:
            if exc.errno != errno.EROFS:
                raise FirstMkdirUnknownError from exc
            current()
            _absent(health, name)
            after = os.fstat(health)
            _require(
                (before.st_ctime_ns, before.st_mtime_ns) == (after.st_ctime_ns, after.st_mtime_ns)
            )
            facts = identity.physical
            evidence = {
                "schema_version": 1,
                "kind": KIND,
                "request_digest": scope.request_digest,
                "context_digest": scope.context_digest,
                "approval_digest": scope.approval_digest,
                "target_id": facts.target_id,
                "archive_id": facts.archive_id,
                "sentinel_sha256": identity.sentinel_sha256,
                "endpoint": facts.endpoint,
                "filesystem_id": facts.filesystem_id,
                "root_inode": str(inode),
                "mount_id": mounted_id,
                "device": list(mount.device),
                "store_inode": str(captured[0][1]),
                "health_inode": str(captured[1][1]),
                "name": name,
                "syscall": "mkdirat",
                "mode": 0o700,
                "errno": errno.EROFS,
                "absent_before": True,
                "absent_after": True,
            }
            encoded = _canonical(evidence)
            _require(len(encoded) <= MAX_FIRST_MKDIR_BYTES)
            raise FirstMkdirReadOnlyError(encoded) from None
        current()
        created = os.open(name, _FLAGS, dir_fd=health)
        owned.callback(os.close, created)
        _require_descriptor_mount(created, mounted_id)
        stamp = _directory(os.fstat(created))
        _require(stamp == _directory(os.stat(name, dir_fd=health, follow_symlinks=False)))
        # Use the existing atomic publication exercise on the open directory,
        # independent of a rename of its public path. Never recursively remove
        # entries found at the operation-derived name.
        with os.scandir(created) as entries:
            _require(next(entries, None) is None)
        problems = _exercise_writability(Path(f"/proc/self/fd/{created}"), where, "HFMNT008")
        current()
        _require(stamp == _directory(os.stat(name, dir_fd=health, follow_symlinks=False)))
        _require(not problems)
        os.rmdir(name, dir_fd=health)  # Fails closed if any unexplained entry remains.
        _absent(health, name)
        current()
        return []
