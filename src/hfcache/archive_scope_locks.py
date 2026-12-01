"""Single-host kernel ranges inside the enrolled AD-17 archive flock (decision 184)."""

import errno
import fcntl
import hashlib
import os
import struct
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.authority_fencing import unavailable
from hfcache.errors import OperationError

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.identity import RepositoryIdentity
    from hfcache.job_target import AttemptTarget

# Linux's native 64-bit struct flock. The final alignment pads to sizeof(struct flock).
_FLOCK = struct.Struct("@hhqqi0q")
OWNER = 0
GLOBAL = 1
_RANGE_BITS = 59
_MAX_FDINFO = 16384
_LOCK_FIELDS = 9
_allocation = threading.RLock()
_owned: set[int] = set()


def _child() -> None:
    # fork inherits open descriptions even when CLOEXEC is set. Never unlock an
    # alias: closing only the child's copy leaves the parent's ownership intact.
    try:
        for descriptor in _owned:
            os.close(descriptor)
        _owned.clear()
    finally:
        _allocation.release()


os.register_at_fork(
    before=_allocation.acquire, after_in_parent=_allocation.release, after_in_child=_child
)


def retain(open_descriptor: Callable[[], int]) -> int:
    with _allocation:
        descriptor = open_descriptor()
        _owned.add(descriptor)
        return descriptor


def close(descriptor: int) -> None:
    with _allocation:
        if descriptor not in _owned:
            raise unavailable()
        _owned.remove(descriptor)
        os.close(descriptor)


def _key(rank: int, *parts: str) -> int:
    # Fixed disjoint rank bands. A hash collision only adds exclusion.
    digest = hashlib.sha256(b"\0".join(part.encode("ascii") for part in parts)).digest()
    return (rank << _RANGE_BITS) | (int.from_bytes(digest[:8], "big") >> (64 - _RANGE_BITS))


def target_range(target: AttemptTarget) -> int:
    return _key(1, target.target_id, target.archive_id)


def repository_range(target: AttemptTarget, repository: RepositoryIdentity) -> int:
    return _key(2, target.target_id, target.archive_id, repository.type, repository.id.casefold())


def commit_range(target: AttemptTarget) -> int:
    return _key(3, target.target_id, target.archive_id)


def _operation(descriptor: int, offset: int, kind: int) -> None:
    fcntl.fcntl(
        descriptor, getattr(fcntl, "F_OFD_SETLK", 37), _FLOCK.pack(kind, os.SEEK_SET, offset, 1, 0)
    )


def require_ranges(descriptor: int, expected: dict[int, int]) -> None:
    info = os.fstat(descriptor)
    with Path(f"/proc/self/fdinfo/{descriptor}").open("rb") as stream:
        body = stream.read(_MAX_FDINFO + 1)
    if len(body) > _MAX_FDINFO:
        raise unavailable()
    ranges = {}
    for line in body.splitlines():
        fields = line.split()
        if (
            len(fields) != _LOCK_FIELDS
            or fields[0] != b"lock:"
            or fields[2:4] != [b"OFDLCK", b"ADVISORY"]
        ):
            continue
        major, minor, inode = fields[6].split(b":")
        if (
            fields[5] != b"-1"
            or (int(major, 16), int(minor, 16), int(inode))
            != (os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)
            or fields[7] != fields[8]
        ):
            raise unavailable()
        ranges[int(fields[7])] = {b"WRITE": fcntl.F_WRLCK, b"READ": fcntl.F_RDLCK}[fields[4]]
    if ranges != expected:
        raise unavailable()


class KernelRanges:
    """A separate description for each grant; closing another job cannot release it."""

    def __init__(self, original: int) -> None:
        # /proc/self/fd/N opens the pinned local inode on a new struct file.
        # This is for independent byte guards only. It never reacquires the original flock.
        self.fd = retain(lambda: os.open(f"/proc/self/fd/{original}", os.O_RDWR | os.O_CLOEXEC))
        self._expected: dict[int, int] = {}

    def acquire(self, offset: int, *, exclusive: bool) -> None:
        if self.fd < 0 or offset <= max(self._expected, default=-1):
            raise unavailable()
        kind = fcntl.F_WRLCK if exclusive else fcntl.F_RDLCK
        try:
            _operation(self.fd, offset, kind)
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EAGAIN}:
                raise ScopeBusyError from None
            raise unavailable() from error
        self._expected[offset] = kind

    def require(self) -> None:
        if self.fd < 0 or not self._expected:
            raise unavailable()
        require_ranges(self.fd, self._expected)

    def release_last(self, offset: int) -> None:
        self.require()
        if offset != max(self._expected):
            raise unavailable()
        _operation(self.fd, offset, fcntl.F_UNLCK)
        del self._expected[offset]

    def close(self) -> None:
        fd, self.fd = self.fd, -1
        close(fd)


class ScopeBusyError(OperationError):
    """A conflicting live kernel grant; the caller can retry after a fresh check."""

    def __init__(self) -> None:
        super().__init__(code="HFAPI023", status_code=409, message="An archive scope is held")
