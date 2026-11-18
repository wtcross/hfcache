"""Parent-only native custody for the original archive flock (INV-026)."""

# The lease and its native owner join exact private objects inside the Root TCB.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import os
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.authority_guard import MAXIMUM_SELECTION_BYTES
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES
from hfcache.storage_provider_bootstrap import (
    ARCHIVE_LOCK_MODE,
    MAX_BOOTSTRAP_BYTES,
    MAX_FDINFO_BYTES,
    ProtectedProviderBootstrap,
    ProviderArchiveLease,
    ProviderBootstrapError,
    _need,
    _require_flock,
    _require_host_namespace_numbers,
    _require_host_proc_views,
    _require_local_mount,
    _selected_marker,
    _stamp,
)
from hfcache.storage_provider_descriptors import DescriptorCustody

if TYPE_CHECKING:
    from collections.abc import Generator

_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_OPEN_LOCK = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class ProviderArchiveLeaseCustodyError(ProviderBootstrapError):
    """Retain the actual owner when native release cannot be confirmed."""

    def __init__(self, owner: _OriginalArchiveLeaseCustody) -> None:
        self.owner = owner
        super().__init__(
            "provider-lock-release-unknown"
            if owner._release_unknown
            else "provider-lock-close-unresolved"
        )


class _OriginalArchiveLeaseCustody:
    """Track the parent and the exact original OFD throughout their lifetime."""

    def __init__(self, bootstrap: ProtectedProviderBootstrap) -> None:
        _need(type(bootstrap) is ProtectedProviderBootstrap)
        self.bootstrap, self._pid = bootstrap, os.getpid()
        self._native = DescriptorCustody(self)
        self._parent = self._original = -1
        self._lease: ProviderArchiveLease | None = None
        self._guards = 0
        self._closing = self._closed = self._release_unknown = False

    def _require_process(self) -> None:
        _need(os.getpid() == self._pid, "provider-lock-expired")

    def _absolute_open(self, path: Path, flags: int) -> int:
        self._native._before_allocation()
        try:
            descriptor = os.open(path, flags)
            self._native.adopt(descriptor)
            self._native._role(descriptor, flags)
        except BaseException:
            self._native.opaque()
            raise
        return descriptor

    @contextmanager
    def _temporary(self) -> Generator[None]:
        # Track known sibling cleanup even if an inner open cannot return its FD.
        inherited = frozenset(self._native._anchors)
        try:
            yield
        finally:
            self._native.close_many(
                tuple(fd for fd in self._native._anchors if fd not in inherited)
            )

    def _directory(self, path: Path, *, owner_uid: int) -> int:
        descriptor = self._absolute_open(Path("/"), _DIRECTORY)
        for component in path.parts[1:]:
            child = self._native.open(component, _DIRECTORY, directory=descriptor)
            info = self._native.stat(child)
            _need(
                info.st_uid in {0, owner_uid}
                and (
                    not info.st_mode & 0o022
                    or (info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX))
                )
            )
            self._native.close(descriptor)
            descriptor = child
        return descriptor

    def _read_proc(self, path: Path, maximum: int) -> bytes:
        with self._temporary():
            descriptor = self._absolute_open(path, _READ)
            return self._native.read(descriptor, maximum)

    def _read_proc_text(self, path: Path) -> str:
        return self._read_proc(path, 4096).decode("ascii")

    def _mountinfo(self) -> bytes:
        return self._read_proc(Path("/proc/self/mountinfo"), MAX_MOUNTINFO_BYTES)

    def _require_source(
        self, path: Path, body: bytes, identity: tuple[int, ...], maximum: int
    ) -> None:
        with self._temporary():
            parent = self._directory(path.parent, owner_uid=0)
            descriptor = self._native.open(path.name, _READ, directory=parent)
            _need(_stamp(self._native.stat(descriptor)) == identity)
            _need(self._native.read(descriptor, maximum) == body)
            _need(
                _stamp(self._native.stat(descriptor))
                == _stamp(self._native.named_stat(path.name, directory=parent))
                == identity
            )
            current = self._directory(path.parent, owner_uid=0)
            _need(_stamp(self._native.stat(parent))[:5] == _stamp(self._native.stat(current))[:5])

    def _require_policy(self, *, selected: bool) -> None:
        settings, approval = self.bootstrap.settings, self.bootstrap._file
        _require_host_namespace_numbers(settings)
        _require_host_proc_views(
            self._read_proc_text(Path("/proc/self/uid_map")),
            self._read_proc_text(Path("/proc/sys/kernel/random/boot_id")),
            settings,
        )
        mountinfo = self._mountinfo()
        _require_local_mount(approval.path, mountinfo)
        self._require_source(approval.path, approval.body, approval.identity, MAX_BOOTSTRAP_BYTES)
        if selected:
            barrier = self.bootstrap._barrier
            if barrier is None:
                raise ProviderBootstrapError
            _need(barrier.path == settings.authority_marker)
            _require_local_mount(barrier.path, mountinfo)
            self._require_source(
                barrier.path, barrier.body, barrier.metadata, MAXIMUM_SELECTION_BYTES
            )
            _selected_marker(barrier.body, settings)

    def acquire(self) -> ProviderArchiveLease:
        self._require_process()
        self._native.require_known()
        _need(self._lease is None and not self._closing)
        settings, path = self.bootstrap.settings, self.bootstrap.settings.archive_lock
        _need(settings.archive_mode == "manual-writer", "provider-write-profile-required")
        self._require_policy(selected=True)
        _require_local_mount(path, self._mountinfo())
        self._parent = self._directory(path.parent, owner_uid=settings.service_uid)
        self._original = self._native.open(path.name, _OPEN_LOCK, directory=self._parent)
        info = self._native.stat(self._original)
        _need(
            stat.S_ISREG(info.st_mode)
            and (info.st_uid, info.st_gid) == (settings.service_uid, settings.service_gid)
            and stat.S_IMODE(info.st_mode) == ARCHIVE_LOCK_MODE
            and info.st_nlink == 1
            and (info.st_dev, info.st_ino)
            == (settings.archive_lock_device, settings.archive_lock_inode)
        )
        self._native.prove(self._original)
        try:
            fcntl.flock(self._original, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._native.prove(self._original)
            reason = "provider-archive-busy"
            raise ProviderBootstrapError(reason) from None
        except BaseException:
            self._native.opaque()
            raise
        self._native.prove(self._original)
        lease = ProviderArchiveLease(
            self.bootstrap,
            self._original,
            _stamp(info),
            _stamp(self._native.stat(self._parent))[:5],
        )
        self._lease, lease._custody = lease, self
        lease.validate()
        return lease

    def _require_binding(self, lease: ProviderArchiveLease) -> None:
        self._require_process()
        _need(
            type(lease) is ProviderArchiveLease
            and lease is self._lease
            and lease._custody is self
            and lease._bootstrap is self.bootstrap
            and lease._descriptor == self._original
            and lease._pid == self._pid,
            "provider-lock-owner-unverified",
        )

    def _require_active(self, lease: ProviderArchiveLease) -> None:
        self._require_binding(lease)
        self._native.require_known()
        _need(lease._active and not self._closing, "provider-lock-expired")

    @contextmanager
    def guard(self, lease: ProviderArchiveLease, *, selected: bool) -> Generator[None]:
        self._require_binding(lease)  # Before an inherited lock.
        with lease._lock:
            self._require_active(lease)
            self._guards += 1
            try:
                self._require_lock(lease, selected=selected)
                yield
            finally:
                self._guards -= 1

    def _require_lock(self, lease: ProviderArchiveLease, *, selected: bool) -> None:
        path = self.bootstrap.settings.archive_lock
        self._require_policy(selected=selected)
        _require_local_mount(path, self._mountinfo())
        with self._temporary():
            parent = self._directory(path.parent, owner_uid=self.bootstrap.settings.service_uid)
            _need(
                _stamp(self._native.stat(parent))[:5]
                == _stamp(self._native.stat(self._parent))[:5]
                == lease._parent_identity
            )
            named = self._native.named_stat(path.name, directory=parent)
            held = self._native.stat(self._original)
            _need(_stamp(held)[:6] == lease._identity[:6] == _stamp(named)[:6])
            raw = self._read_proc(Path(f"/proc/self/fdinfo/{self._original}"), MAX_FDINFO_BYTES)
            _require_flock(raw, held, self._pid)
            self._native.prove(self._original)

    def require_release(self, lease: ProviderArchiveLease) -> None:
        self._require_binding(lease)
        _need(lease._lock.acquire(blocking=False), "provider-lock-active-borrow")
        try:
            self._require_active(lease)
            _need(self._guards == 0, "provider-lock-active-borrow")
            _need({self._parent, self._original} <= self._native._anchors.keys())
        finally:
            lease._lock.release()

    def require_closed(self, lease: ProviderArchiveLease) -> None:
        self._require_binding(lease)
        _need(
            self._closed and self._closing and not lease._active and not self._native._slots,
            "provider-lock-close-unresolved",
        )

    def finish(self) -> None:
        self._require_process()
        _need(not self._closing, "provider-lock-expired")
        lease = self._lease
        if lease is None:
            self._finish_pins()
            return
        if not lease._lock.acquire(blocking=False):
            self._closing, lease._active = True, False
            self._native._hold()
            raise ProviderArchiveLeaseCustodyError(self)
        try:
            self._finish_pins()
        finally:
            lease._lock.release()

    def _finish_pins(self) -> None:
        _need(not self._closing, "provider-lock-expired")
        self._closing = True
        if self._lease is not None:
            self._lease._active = False
        try:
            _need(self._guards == 0, "provider-lock-active-borrow")
            self._close_pins()
        except BaseException as error:
            self._native._hold()
            raise ProviderArchiveLeaseCustodyError(self) from error
        self._closed = True

    def _close_pins(self) -> None:
        self._native.close_many(tuple(fd for fd in self._native._anchors if fd != self._original))
        self._native.require_known()
        if self._original < 0:
            _need(not self._native._slots)
            return
        anchor = self._native._anchors.get(self._original)
        _need(anchor is not None and set(self._native._slots) == {self._original, anchor})
        try:
            self._native.close(self._original)  # The private last OFD alias closes last.
        except BaseException:
            self._release_unknown = (
                self._original not in self._native._uncertain
                and self._original not in self._native._slots
                and anchor not in self._native._slots
            )
            raise
