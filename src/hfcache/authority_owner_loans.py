"""Nonclosing original SQL/startup OFD custody (INV-025, decision 177).

These native component loans do not qualify a SQL issuer, grant effects or stop
an owner. Every acquired metadata slot is registered before fallible metadata.
"""

from __future__ import annotations

import os
import re
import stat
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING

from hfcache.authority_guard import (
    MAXIMUM_SELECTION_BYTES,
    PRODUCTION_SELECTION_FILE,
    STOCK_CONTAINER_ID,
    STOCK_MARKER_CONTEXT,
    STOCK_UNMAPPED_UID,
    AuthorityBarrier,
    marker_projection_digest,
)
from hfcache.authority_selection import decode_marker
from hfcache.errors import Problem, SafetyError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from hfcache.authority_selection import AuthorityMarker

_FDINFO_BYTES = 16384
_LOCK_MODE = 0o600
_MAXIMUM_PATH_PARTS = 128
_FLOCK = re.compile(
    r"lock:\s+\d+: FLOCK  ADVISORY  WRITE (\d+) ([0-9a-f]+):([0-9a-f]+):(\d+) 0 EOF"
)
_REGISTRY_PID = os.getpid()
_HELD: dict[int, _OriginalOFDCustody] = {}
_HELD_MUTEX = threading.Lock()


class OwnerLoanError(SafetyError):
    """Retain the actual failed native owner, never a reconstructed capability."""

    def __init__(self, owner: object) -> None:
        self.owner = owner
        super().__init__(
            (Problem(code="HFAPI023", message="Original authority lock loan is unavailable"),)
        )


def _identity(info: os.stat_result) -> tuple[int, ...]:
    identity = info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid
    # Child directory creation and retirement can change the same held parent.
    return identity if stat.S_ISDIR(info.st_mode) else (*identity, info.st_nlink)


def _full(info: os.stat_result) -> tuple[int, ...]:
    return (*_identity(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class _OriginalOFDCustody:
    """Internal owned-slot ledger; original FD ownership stays with its native owner."""

    def __init__(self, owner: object, path: Path) -> None:
        self.owner, self.path, self.pid = owner, path, os.getpid()
        self.require_process()
        self.original = -1
        self._flocked = False
        self._mutex = threading.RLock()
        self.identity: tuple[int, ...] | None = None
        self._slots: dict[int, tuple[int, ...] | None] = {}
        self._uncertain: set[int] = set()
        self._opaque = False
        self._failed = False

    def require_process(self) -> None:
        if self.pid != os.getpid() or os.getpid() != _REGISTRY_PID:
            raise OwnerLoanError(self.owner)

    def require_known(self) -> None:
        self.require_process()
        with self._mutex:
            if (
                self._failed
                or self._opaque
                or self._uncertain
                or any(v is None for v in self._slots.values())
            ):
                raise OwnerLoanError(self.owner)

    def retain(self) -> None:
        self.require_process()
        with _HELD_MUTEX:
            _HELD[id(self)] = self

    def adopt_metadata(self, descriptor: int) -> None:
        self.require_process()
        with self._mutex:
            self.require_known()
            self._adopt(descriptor)

    def prove_metadata(self, descriptor: int) -> os.stat_result:
        self.require_process()
        with self._mutex:
            self.require_known()
            return self._prove(descriptor)

    def retire_metadata(self, descriptor: int) -> None:
        self.require_process()
        with self._mutex:
            self._retire(descriptor)

    def _hold(self, descriptor: int | None = None) -> None:
        self.require_process()
        self._failed = True
        if descriptor is None:
            self._opaque = True
        else:
            self._uncertain.add(descriptor)
        # PID precedes this process-global mutex; forked children never reinitialize it.
        self.retain()

    def _adopt(self, descriptor: int) -> int:
        self.require_process()
        if descriptor in self._slots or descriptor in self._uncertain:
            self._hold(descriptor)
            raise OwnerLoanError(self.owner)
        self._slots[descriptor] = None
        self._prove(descriptor)
        return descriptor

    def adopt_original(self, descriptor: int) -> None:
        self.require_process()
        with self._mutex:
            return self._adopt_original(descriptor)

    def _adopt_original(self, descriptor: int) -> None:
        self.require_known()
        if self.original >= 0:
            raise OwnerLoanError(self.owner)
        self.original = descriptor
        self._adopt(descriptor)
        self.identity = self._slots[descriptor]

    def _prove(self, descriptor: int) -> os.stat_result:
        self.require_process()
        if descriptor not in self._slots or descriptor in self._uncertain:
            raise OwnerLoanError(self.owner)
        try:
            info = os.fstat(descriptor)
        except BaseException:  # noqa: BLE001 - unknown native ownership must remain retained
            self._hold(descriptor)
            raise OwnerLoanError(self.owner) from None
        expected = self._slots[descriptor]
        if expected is not None and _identity(info) != expected:
            self._hold(descriptor)
            raise OwnerLoanError(self.owner)
        self._slots[descriptor] = _identity(info)
        return info

    def _open(self, path: str | Path, flags: int, *, parent: int | None = None) -> int:
        self.require_known()
        try:
            descriptor = os.open(path, flags, dir_fd=parent)
        except OSError:
            raise OwnerLoanError(self.owner) from None
        except BaseException:  # noqa: BLE001 - unknown native ownership must remain retained
            self._hold()
            raise OwnerLoanError(self.owner) from None
        return self._adopt(descriptor)

    def _retire(self, descriptor: int) -> None:
        self.require_process()
        if descriptor not in self._slots or descriptor in self._uncertain:
            return
        self._prove(descriptor)
        self._slots.pop(descriptor)
        try:
            os.close(descriptor)
        except BaseException:  # noqa: BLE001 - unknown native ownership must remain retained
            self._hold(descriptor)
            raise OwnerLoanError(self.owner) from None

    @contextmanager
    def _temporary(self) -> Iterator[None]:
        self.require_known()
        previous = set(self._slots)
        try:
            yield
        finally:
            failed = False
            for descriptor in tuple(self._slots):
                if descriptor not in previous and descriptor not in self._uncertain:
                    try:
                        self._retire(descriptor)
                    except OwnerLoanError:
                        failed = True
            if failed:
                raise OwnerLoanError(self.owner)

    def _read(self, descriptor: int, maximum: int) -> bytes:
        self._prove(descriptor)
        raw = bytearray()
        try:
            while len(raw) <= maximum:
                part = os.read(descriptor, maximum + 1 - len(raw))
                if not part:
                    break
                raw.extend(part)
        except BaseException:  # noqa: BLE001 - unknown native ownership must remain retained
            self._hold(descriptor)
            raise OwnerLoanError(self.owner) from None
        self._prove(descriptor)
        if len(raw) > maximum:
            raise OwnerLoanError(self.owner)
        return bytes(raw)

    def _fdinfo(self) -> bytes:
        with self._temporary():
            descriptor = self._open(
                f"/proc/self/fdinfo/{self.original}",
                os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
            )
            return self._read(descriptor, _FDINFO_BYTES)

    def acquired(self) -> None:
        self.require_process()
        with self._mutex:
            self._flocked = True
            self.prove_original()

    def prove_original(self, *, named: bool = True) -> None:
        self.require_process()
        with self._mutex:
            return self._prove_original(named=named)

    def _prove_original(self, *, named: bool = True) -> None:
        self.require_known()
        if self.original < 0 or self.identity is None or not self._flocked:
            raise OwnerLoanError(self.owner)
        info = self._prove(self.original)
        if not (
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == _LOCK_MODE
            and info.st_nlink == 1
        ):
            raise OwnerLoanError(self.owner)
        raw = self._fdinfo()
        try:
            lines = raw.decode("ascii").splitlines()
            flags = [
                int(line.removeprefix("flags:").strip(), 8)
                for line in lines
                if line.startswith("flags:")
            ]
            locks = [match.groups() for line in lines if (match := _FLOCK.fullmatch(line))]
            expected = (self.pid, os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)
            owned = any(
                (int(pid), int(major, 16), int(minor, 16), int(inode)) == expected
                for pid, major, minor, inode in locks
            )
            intact = (
                len(flags) == 1
                and flags[0] & os.O_ACCMODE == os.O_RDWR
                and not flags[0] & os.O_PATH
                and owned
            )
        except ValueError, UnicodeError:
            intact = False
        if not intact:
            self._hold(self.original)
            raise OwnerLoanError(self.owner)
        self._prove(self.original)
        if named:
            with self._temporary():
                parent = self._parent(self.path)
                try:
                    current = os.stat(self.path.name, dir_fd=parent, follow_symlinks=False)
                except OSError:
                    raise OwnerLoanError(self.owner) from None
                if _identity(current) != self.identity:
                    raise OwnerLoanError(self.owner)

    def _parent(self, path: Path, *, stock: bool = False) -> int:
        if not path.is_absolute() or ".." in path.parts or len(path.parts) > _MAXIMUM_PATH_PARTS:
            raise OwnerLoanError(self.owner)
        current = self._open("/", os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        for name in (*path.parts[1:-1], None):
            info = self._prove(current)
            if stock:
                if (
                    path != PRODUCTION_SELECTION_FILE
                    or info.st_uid != (STOCK_UNMAPPED_UID if name is None else 0)
                    or info.st_mode & 0o022
                ):
                    raise OwnerLoanError(self.owner)
            elif info.st_uid not in {0, os.geteuid()} or (
                info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX)
            ):
                raise OwnerLoanError(self.owner)
            if name is None:
                break
            child = self._open(
                name, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, parent=current
            )
            self._retire(current)
            current = child
        return current

    def selected(self, selection: AuthorityBarrier) -> AuthorityMarker:
        self.require_process()
        with self._mutex:
            return self._selected(selection)

    def _selected(self, selection: AuthorityBarrier) -> AuthorityMarker:
        self.require_known()
        if type(selection) is not AuthorityBarrier:
            raise OwnerLoanError(self.owner)
        with self._temporary():
            stock = selection.stock_marker_sha256 is not None
            parent = self._parent(selection.path, stock=stock)
            descriptor = self._open(
                selection.path.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                parent=parent,
            )
            before = self._prove(descriptor)
            if stock:
                try:
                    label = os.getxattr(descriptor, "security.selinux").removesuffix(b"\0")
                except OSError:
                    raise OwnerLoanError(self.owner) from None
                if (
                    label != STOCK_MARKER_CONTEXT
                    or os.geteuid() != STOCK_CONTAINER_ID
                    or os.getegid() != STOCK_CONTAINER_ID
                    or stat.S_IMODE(before.st_mode) not in {0o440, 0o640}
                ):
                    raise OwnerLoanError(self.owner)
            if (
                not stat.S_ISREG(before.st_mode)
                or (
                    (before.st_uid, before.st_gid) != (STOCK_UNMAPPED_UID, STOCK_CONTAINER_ID)
                    if stock
                    else before.st_uid not in {0, os.geteuid()}
                )
                or stat.S_IMODE(before.st_mode) not in {0o400, 0o440, 0o600, 0o640}
                or before.st_nlink != 1
                or not 1 <= before.st_size <= MAXIMUM_SELECTION_BYTES
                or _full(before) != selection.metadata
            ):
                raise OwnerLoanError(self.owner)
            raw = self._read(descriptor, MAXIMUM_SELECTION_BYTES)
            after = self._prove(descriptor)
            try:
                named = os.stat(selection.path.name, dir_fd=parent, follow_symlinks=False)
            except OSError:
                raise OwnerLoanError(self.owner) from None
            if (
                raw != selection.body
                or _full(after) != selection.metadata
                or _full(named) != selection.metadata
            ):
                raise OwnerLoanError(self.owner)
            if (
                stock
                and marker_projection_digest(self._prove(parent), _full(before), raw)
                != selection.stock_marker_sha256
            ):
                raise OwnerLoanError(self.owner)
            marker = decode_marker(selection)
            if marker.phase != "selected" or marker.selection is None:
                raise OwnerLoanError(self.owner)
            return marker

    def close_original(self) -> None:
        self.require_process()
        with self._mutex:
            return self._close_original()

    def _close_original(self) -> None:
        self.require_known()
        if self.original < 0:
            return
        # Named selection/path drift is not lost FD custody; a known owner may close.
        if self._flocked:
            self.prove_original(named=False)
        else:
            self._prove(self.original)
        descriptor, self.original = self.original, -1
        self._retire(descriptor)
        if not self._slots:
            with _HELD_MUTEX:
                _HELD.pop(id(self), None)
