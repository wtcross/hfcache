"""Protected local mountpoint custody before effects (INV-026, decision180).

Python3.12/stdlib only. Exact protected bootstrap/request/phase/original lease
select one managed leaf; no caller supplies a pathname. No mount, unmount,
archive initialization, cleanup or stopped-work proof is implemented here.
Loans must finish while the effect gate is closed. Closing owns only local FDs
and remains possible after coverage or authority hold, without target traversal.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, NoReturn, cast

from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, MountRecord, parse_mountinfo
from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    ProviderArchiveLease,
)
from hfcache.storage_provider_helper_cgroup import HelperPhase
from hfcache.storage_provider_protocol import (
    AuthorizedProviderOperation,
    CanonicalProviderRequest,
    ProviderMessage,
    decode_request,
    encode_request,
)

if TYPE_CHECKING:
    from collections.abc import Generator

_MAX_FDINFO_BYTES = 16384
_LOCAL_FILESYSTEMS = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_OPEN_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_CORE_FIELDS = ("st_dev", "st_ino", "st_mode", "st_uid", "st_gid")
_FULL_FIELDS = (*_CORE_FIELDS, "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")


class ProviderHelperTargetError(ValueError):
    """Fixed refusal, optionally retaining the actual owner after FD uncertainty."""

    def __init__(self, retained_target: ProtectedHelperMountTarget | None = None) -> None:
        super().__init__("provider-helper-target-unverified")
        self.retained_target = retained_target


def _need(value: object) -> None:
    if not value:
        raise ProviderHelperTargetError


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return tuple(getattr(info, field) for field in _CORE_FIELDS)


def _metadata(info: os.stat_result) -> tuple[int, ...]:
    return tuple(getattr(info, field) for field in _FULL_FIELDS)


def _require_root_owner(info: os.stat_result) -> None:
    _need(info.st_uid == 0)


def _protected_directory(info: os.stat_result) -> None:
    _need(stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o022)
    _require_root_owner(info)


def _read_proc(path: Path, maximum: int) -> bytes:
    with path.open("rb") as stream:
        value = stream.read(maximum + 1)
    _need(0 < len(value) <= maximum)
    return value


def _mount_tables() -> tuple[tuple[MountRecord, ...], tuple[MountRecord, ...]]:
    return (
        parse_mountinfo(_read_proc(Path("/proc/1/mountinfo"), MAX_MOUNTINFO_BYTES)),
        parse_mountinfo(_read_proc(Path("/proc/self/mountinfo"), MAX_MOUNTINFO_BYTES)),
    )


def _fdinfo(descriptor: int) -> tuple[int, int, int]:
    raw = _read_proc(Path(f"/proc/self/fdinfo/{descriptor}"), _MAX_FDINFO_BYTES)
    values: dict[bytes, bytes] = {}
    for line in raw.splitlines():
        key, separator, value = line.partition(b":")
        _need(separator and key and key not in values)
        values[key] = value.strip()
    _need({b"flags", b"mnt_id", b"ino"} <= values.keys())
    _need(re.fullmatch(rb"[0-7]{1,24}", values[b"flags"]))
    for field in (b"mnt_id", b"ino"):
        _need(re.fullmatch(rb"[1-9][0-9]{0,19}", values[field]))
    return int(values[b"flags"], 8), int(values[b"mnt_id"]), int(values[b"ino"])


def _overlap(left: PurePosixPath, right: PurePosixPath) -> bool:
    return left.is_relative_to(right) or right.is_relative_to(left)


def _lineage(records: tuple[MountRecord, ...], target: Path) -> tuple[MountRecord, ...]:
    point = PurePosixPath(target)
    _need(not any(row.mount_point.is_relative_to(point) for row in records))
    ancestors = [row for row in records if point.is_relative_to(row.mount_point)]
    _need(ancestors and len({row.mount_point for row in ancestors}) == len(ancestors))
    _need(all(row.filesystem_type in _LOCAL_FILESYSTEMS for row in ancestors))
    visible = max(ancestors, key=lambda row: len(row.mount_point.parts))
    by_id = {row.mount_id: row for row in records}
    chain: list[MountRecord] = []
    current = visible.mount_id
    while current in by_id:
        _need(all(row.mount_id != current for row in chain))
        row = by_id[current]
        _need(point.is_relative_to(row.mount_point) and row.filesystem_type in _LOCAL_FILESYSTEMS)
        chain.append(row)
        current = row.parent_id
    _need({row.mount_id for row in ancestors} == {row.mount_id for row in chain})
    _need(chain[-1].mount_point == PurePosixPath("/"))
    physical = visible.root / point.relative_to(visible.mount_point)
    # Hidden aliases count: another mount may expose this inode through a name
    # outside the approved managed ancestry even when it is not a visible parent.
    _need(
        not any(
            row.mount_id != visible.mount_id
            and row.device == visible.device
            and _overlap(row.root, physical)
            for row in records
        )
    )
    return tuple(reversed(chain))


def _record_value(row: MountRecord) -> tuple[object, ...]:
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


@dataclass(frozen=True, slots=True)
class HelperTargetDirectoryFacts:
    """Inert name/core metadata and actual descriptor mount/inode facts."""

    name: str
    identity: tuple[int, ...]
    mount_id: int
    flags: int


@dataclass(frozen=True, slots=True)
class HelperMountTargetFacts:
    """Bounded facts for a sealed launch; never reconstructible permission."""

    controller_id: str
    operation_id: str
    owner_id: str
    request_digest: str
    phase: HelperPhase
    mountpoint: str
    managed_base: str
    ancestry: tuple[HelperTargetDirectoryFacts, ...]
    target: HelperTargetDirectoryFacts
    target_metadata: tuple[int, ...]
    host_mount: MountRecord
    executor_mount: MountRecord
    geometry_digest: str
    process_root_identity: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class HelperMountTargetLoan:
    """Borrowed actual O_PATH descriptor plus inert facts, not an effect gate."""

    descriptor: int
    facts: HelperMountTargetFacts


class ProtectedHelperMountTarget:
    """Process-local retained target custody, usable only before mount effects."""

    def __init__(
        self,
        bootstrap: ProtectedProviderBootstrap,
        message: ProviderMessage,
        phase: HelperPhase,
        lease: ProviderArchiveLease,
    ) -> None:
        _need(type(bootstrap) is ProtectedProviderBootstrap and type(lease) is ProviderArchiveLease)
        _need(type(message) is ProviderMessage and type(phase) is HelperPhase)
        _need(phase in {HelperPhase.MOUNT_ARCHIVE, HelperPhase.MOUNT_CONTROL})
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._bootstrap, self._message, self._phase, self._lease = bootstrap, message, phase, lease
        self._owned: dict[int, tuple[int, int] | None] = {}
        self._uncertain: tuple[int, ...] = ()
        self._closed, self._ready, self._loan_active = False, False, False
        self._base_fd, self._target_fd = -1, -1
        try:
            with lease.borrow_descriptor(bootstrap=bootstrap):
                self._operation = self._authorize()
                request = self._message.request
                _need(request is not None and self._operation.mountpoint is not None)
                request = cast("CanonicalProviderRequest", request)
                self._base = Path(request.managed_mount_base)
                self._target = Path(cast("str", self._operation.mountpoint))
                _need(self._target.parent == self._base)
                self._geometry = self._geometry_now()
                self._root = self._root_view()
                self._base_fd, self._ancestry = self._walk_base()
                _need(self._ancestry[0].identity == self._root[:5])
                _need(self._ancestry[0].mount_id == self._root[5])
                self._prepare_leaf()
                self._ready = True
                self._validate_locked()
        except BaseException as error:
            try:
                self.close()
            except (OSError, ProviderHelperTargetError):
                raise ProviderHelperTargetError(self) from None
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                raise
            raise ProviderHelperTargetError from None

    @property
    def operation(self) -> AuthorizedProviderOperation:
        return self._operation

    @property
    def bootstrap(self) -> ProtectedProviderBootstrap:
        return self._bootstrap

    @property
    def lease(self) -> ProviderArchiveLease:
        return self._lease

    @property
    def phase(self) -> HelperPhase:
        return self._phase

    def _local_pid(self) -> None:
        _need(os.getpid() == self._pid)

    def _own(self, descriptor: int) -> int:
        self._owned[descriptor] = None
        try:
            info = os.fstat(descriptor)
        except OSError:
            self._owned.pop(descriptor)
            self._unknown_descriptor(descriptor)
        self._owned[descriptor] = (info.st_dev, info.st_ino)
        return descriptor

    def _unknown_descriptor(self, descriptor: int) -> NoReturn:
        self._uncertain += (descriptor,)
        self._ready = False
        raise ProviderHelperTargetError(self)

    def _drop(self, descriptor: int) -> None:
        _need(descriptor in self._owned)
        identity = self._owned.pop(descriptor)  # Never retry after close-then-raise.
        if identity is None:
            self._unknown_descriptor(descriptor)  # Initial qualification never finished.
        try:
            current = os.fstat(descriptor)
        except OSError:
            self._unknown_descriptor(descriptor)
        if (current.st_dev, current.st_ino) != identity:
            self._unknown_descriptor(descriptor)  # Do not close a replaced numeric slot.
        try:
            os.close(descriptor)
        except OSError:
            self._unknown_descriptor(descriptor)

    def _authorize(self) -> AuthorizedProviderOperation:
        _need(decode_request(encode_request(self._message)) == self._message)
        request = self._message.request
        _need(
            self._message.command == "execute"
            and request is not None
            and request.target_id != "default"
            and request.action in {"realize", "initialize"}
        )
        if self._phase is HelperPhase.MOUNT_CONTROL:
            return self._bootstrap.authorize_control(self._message)
        return self._bootstrap.authorize(self._message)

    def _geometry_now(self) -> tuple[tuple[MountRecord, ...], tuple[MountRecord, ...]]:
        self._bootstrap.validate()
        host, own = _mount_tables()
        host_chain, own_chain = _lineage(host, self._target), _lineage(own, self._target)
        _need(host_chain == own_chain)
        return host_chain, own_chain

    def _root_view(self) -> tuple[int, ...]:
        identities = []
        for path in ("/", "/proc/1/root", "/proc/self/root", "/proc/thread-self/root"):
            # Fixed proc root links are intentional kernel-view checks; all
            # provider-managed ordinary components use O_NOFOLLOW below.
            flags = os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC
            descriptor = self._own(os.open(path, flags))
            try:
                info = os.fstat(descriptor)
                _protected_directory(info)
                _, mount_id, inode = _fdinfo(descriptor)
                _need(inode == info.st_ino)
                identities.append((*_identity(info), mount_id))
            finally:
                self._drop(descriptor)
        _need(all(value == identities[0] for value in identities))
        return identities[0]

    def _directory_facts(self, descriptor: int, path: Path) -> HelperTargetDirectoryFacts:
        info = os.fstat(descriptor)
        _protected_directory(info)
        flags, mount_id, inode = _fdinfo(descriptor)
        _need(flags == _OPEN_FLAGS and inode == info.st_ino)
        records = self._geometry[1]
        applicable = [row for row in records if path.is_relative_to(row.mount_point)]
        _need(applicable)
        covering = max(applicable, key=lambda row: len(row.mount_point.parts))
        _need(mount_id == covering.mount_id)
        _need((os.major(info.st_dev), os.minor(info.st_dev)) == covering.device)
        _need(Path(f"/proc/self/fd/{descriptor}").readlink() == path)
        return HelperTargetDirectoryFacts(path.name or "/", _identity(info), mount_id, flags)

    def _walk_base(self) -> tuple[int, tuple[HelperTargetDirectoryFacts, ...]]:
        descriptor = self._own(os.open("/", _OPEN_FLAGS))
        path = Path("/")
        facts = []
        try:
            facts.append(self._directory_facts(descriptor, path))
            for name in self._base.parts[1:]:
                child = self._own(os.open(name, _OPEN_FLAGS, dir_fd=descriptor))
                try:
                    path /= name
                    current = self._directory_facts(child, path)
                    _need(
                        _identity(os.stat(name, dir_fd=descriptor, follow_symlinks=False))
                        == current.identity
                    )
                    _need(all(value.identity[:2] != current.identity[:2] for value in facts))
                    facts.append(current)
                except BaseException:
                    self._drop(child)
                    raise
                self._drop(descriptor)
                descriptor = child
            result, descriptor = descriptor, -1
            return result, tuple(facts)
        finally:
            if descriptor >= 0:
                self._drop(descriptor)

    def _empty(self) -> None:
        descriptor = self._own(
            os.open(
                ".",
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=self._target_fd,
            )
        )
        try:
            _need(_metadata(os.fstat(descriptor)) == _metadata(os.fstat(self._target_fd)))
            with os.scandir(descriptor) as entries:
                _need(next(entries, None) is None)  # At most one entry, never recursive.
        finally:
            self._drop(descriptor)

    def _prepare_leaf(self) -> None:
        self._validate_geometry()
        try:
            before = os.stat(self._target.name, dir_fd=self._base_fd, follow_symlinks=False)
        except FileNotFoundError:
            before = None
        created = before is None
        if created:
            # An EEXIST race is a refusal; never adopt the concurrent creator.
            os.mkdir(self._target.name, mode=0o755, dir_fd=self._base_fd)
            before = os.stat(self._target.name, dir_fd=self._base_fd, follow_symlinks=False)
        self._target_fd = self._own(os.open(self._target.name, _OPEN_FLAGS, dir_fd=self._base_fd))
        if before is None:
            raise ProviderHelperTargetError
        _need(_metadata(os.fstat(self._target_fd)) == _metadata(before))
        if created:
            _protected_directory(os.fstat(self._target_fd))
            # A restrictive process umask may remove read/search bits. Set only
            # our exclusive new inode to its required final0755, never an old leaf.
            descriptor = self._own(
                os.open(
                    ".",
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=self._target_fd,
                )
            )
            try:
                _need(_identity(os.fstat(descriptor)) == _identity(os.fstat(self._target_fd)))
                os.fchmod(descriptor, 0o755)
            finally:
                self._drop(descriptor)
        self._target_facts = self._directory_facts(self._target_fd, self._target)
        self._target_metadata = _metadata(os.fstat(self._target_fd))
        _need(
            all(value.identity[:2] != self._target_facts.identity[:2] for value in self._ancestry)
        )
        self._empty()
        self._validate_geometry()

    def _validate_geometry(self) -> None:
        _need(self._geometry_now() == self._geometry)
        _need(self._root_view() == self._root)

    def _validate_locked(self) -> HelperMountTargetFacts:
        _need(self._ready and not self._closed and not self._uncertain)
        _need(self._authorize() == self._operation)
        self._validate_geometry()  # Before any provider-managed ordinary traversal.
        descriptor, ancestry = self._walk_base()
        try:
            _need(ancestry == self._ancestry)
            _need(self._directory_facts(self._base_fd, self._base) == ancestry[-1])
            _need(
                _metadata(os.stat(self._target.name, dir_fd=descriptor, follow_symlinks=False))
                == self._target_metadata
            )
            _need(self._directory_facts(self._target_fd, self._target) == self._target_facts)
            _need(_metadata(os.fstat(self._target_fd)) == self._target_metadata)
            self._empty()
            _need(_metadata(os.fstat(self._target_fd)) == self._target_metadata)
        finally:
            self._drop(descriptor)
        self._validate_geometry()
        return self._facts()

    def _facts(self) -> HelperMountTargetFacts:
        body = [[_record_value(row) for row in chain] for chain in self._geometry]
        digest = hashlib.sha256(
            b"hfcache-helper-target-geometry-v1\0"
            + json.dumps(body, separators=(",", ":")).encode()
        ).hexdigest()
        return HelperMountTargetFacts(
            self._message.controller_id,
            self._message.operation_id,
            self._message.owner_id,
            self._message.request_digest,
            self._phase,
            str(self._target),
            str(self._base),
            self._ancestry,
            self._target_facts,
            self._target_metadata,
            self._geometry[0][-1],
            self._geometry[1][-1],
            digest,
            self._root,
        )

    def validate_before_effect(self) -> HelperMountTargetFacts:
        self._local_pid()  # Never enter an inherited mutex after fork.
        try:
            with self._mutex, self._lease.borrow_descriptor(bootstrap=self._bootstrap):
                return self._checked_validate()
        except (OSError, ValueError):
            raise ProviderHelperTargetError(self if self._uncertain else None) from None

    def _checked_validate(self) -> HelperMountTargetFacts:
        try:
            return self._validate_locked()
        except (OSError, ValueError):
            raise ProviderHelperTargetError(self if self._uncertain else None) from None

    @contextmanager
    def borrow_descriptor(self) -> Generator[HelperMountTargetLoan]:
        self._local_pid()
        with self._mutex, self._lease.borrow_descriptor(bootstrap=self._bootstrap):
            _need(not self._loan_active)
            facts = self._checked_validate()
            self._loan_active = True
            try:
                yield HelperMountTargetLoan(self._target_fd, facts)
            finally:
                try:
                    # Also runs when the borrowing body raises, unlike a normal
                    # post-yield check in the underlying lease context manager.
                    try:
                        self._lease.validate()
                    except (OSError, ValueError):
                        raise ProviderHelperTargetError from None
                    self._checked_validate()  # The caller must keep the effect gate closed.
                finally:
                    self._loan_active = False

    def close(self) -> None:
        self._local_pid()
        with self._mutex:
            _need(not self._loan_active)
            self._closed, self._ready = True, False
            self._base_fd, self._target_fd = -1, -1
            for descriptor in tuple(self._owned):
                try:
                    self._drop(descriptor)
                except ProviderHelperTargetError:
                    continue
            if self._uncertain:
                raise ProviderHelperTargetError(self)
