"""INV-026 finite native descriptor custody; no execution or privilege authority.

Python3.12/stdlib. A private original OFD anchor distinguishes a lent descriptor
from a same-inode reopen. Every allocation is retained before its first metadata
call. Unknown slots are never retried numerically, including during cleanup.
"""

from __future__ import annotations

# Metadata proof and syscall remain together so every exceptional path quarantines.
# ruff: noqa: TRY300, TRY301
import fcntl
import os
import stat
import threading
from dataclasses import dataclass

_PID = os.getpid()
_MUTEX = threading.RLock()
_HELD: dict[int, DescriptorCustody] = {}
_MAX_SLOTS = 512
_MAX_HELD = 128
_F_DUPFD_QUERY = 1027  # Linux6.12: actual struct-file equality, no kcmp/cap fallback.


class DescriptorCustodyError(ValueError):
    """Fixed error retaining the actual metadata owner, never a capability."""

    def __init__(self, owner: DescriptorCustody) -> None:
        self.owner = owner
        super().__init__("provider-descriptor-custody-unavailable")


def descriptors_known() -> None:
    """Pure process ledger check, before inherited locks or fresh metadata I/O."""
    if os.getpid() != _PID:
        message = "provider-descriptor-process-changed"
        raise ValueError(message)
    with _MUTEX:
        if _HELD:
            raise DescriptorCustodyError(next(iter(_HELD.values())))


def _core(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid


@dataclass(frozen=True, slots=True)
class _Slot:
    identity: tuple[int, ...]
    flags: int
    descriptor_flags: int


class DescriptorCustody:
    """Actual finite slot ledger and private OFD anchors; no serialized factory."""

    def __init__(self, holder: object) -> None:
        descriptors_known()
        self.holder = holder  # Strong metadata association, never an authorizer.
        self._pid = os.getpid()
        self._slots: dict[int, _Slot | None] = {}
        self._anchors: dict[int, int] = {}
        self._uncertain: set[int] = set()
        self._opaque = False

    def _pid_check(self) -> None:
        if os.getpid() != self._pid or self._pid != _PID:
            raise DescriptorCustodyError(self)

    def require_known(self) -> None:
        self._pid_check()
        descriptors_known()
        if self._opaque or self._uncertain or any(row is None for row in self._slots.values()):
            raise DescriptorCustodyError(self)

    def _hold(self) -> None:
        self._pid_check()
        with _MUTEX:
            # The overflowing owner is retained too; the bound refuses allocation
            # before it can create another owner, rather than dropping custody.
            _HELD[id(self)] = self

    def opaque(self) -> None:
        self._opaque = True
        self._hold()

    def quarantine(self, descriptor: int) -> None:
        self._pid_check()
        self._slots.pop(descriptor, None)
        self._uncertain.add(descriptor)
        self._hold()

    def _register(self, descriptor: int) -> None:
        self._pid_check()
        if descriptor < 0 or descriptor in self._slots or descriptor in self._uncertain:
            self.opaque()
            raise DescriptorCustodyError(self)
        self._slots[descriptor] = None

    def _identity(self, descriptor: int) -> tuple[int, ...]:
        return _core(os.fstat(descriptor))

    def _qualify(self, descriptor: int) -> None:
        try:
            self._slots[descriptor] = _Slot(
                self._identity(descriptor),
                fcntl.fcntl(descriptor, fcntl.F_GETFL),
                fcntl.fcntl(descriptor, fcntl.F_GETFD),
            )
        except BaseException:
            self.quarantine(descriptor)
            raise

    def _role(self, descriptor: int, flags: int, *, fifo: bool = False) -> None:
        try:
            slot = self._slots[descriptor]
            mask = os.O_ACCMODE | os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK
            if (
                slot is None
                or slot.flags & mask != flags & mask
                or bool(slot.descriptor_flags & fcntl.FD_CLOEXEC) != bool(flags & os.O_CLOEXEC)
                or (fifo and not stat.S_ISFIFO(slot.identity[2]))
            ):
                raise DescriptorCustodyError(self)
        except BaseException:
            self.quarantine(descriptor)
            raise

    def _before_allocation(self, count: int = 2) -> None:
        self.require_known()
        if len(self._slots) + count > _MAX_SLOTS or len(_HELD) >= _MAX_HELD:
            raise DescriptorCustodyError(self)

    def _anchor(self, descriptor: int) -> None:
        try:
            anchor = fcntl.fcntl(descriptor, fcntl.F_DUPFD_CLOEXEC, 3)
            self._register(anchor)
            self._anchors[descriptor] = anchor
            self._qualify(anchor)
            self.prove(descriptor)

        except BaseException:
            self.opaque()
            raise

    def adopt(self, descriptor: int) -> int:
        """Take a concrete successful native handoff, before any further I/O."""
        try:
            self._register(descriptor)
            self._qualify(descriptor)
            self._anchor(descriptor)
        except BaseException:
            self.opaque()
            raise
        return descriptor

    def _query(self, descriptor: int, anchor: int) -> None:
        if fcntl.fcntl(descriptor, _F_DUPFD_QUERY, anchor) != 1:
            raise DescriptorCustodyError(self)

    def prove(self, descriptor: int) -> None:
        """No fresh opens; reject a recycled OFD before getattr on that slot."""
        self._pid_check()
        try:
            expected = self._slots[descriptor]
            if expected is None:
                raise DescriptorCustodyError(self)
            anchor = self._anchors.get(descriptor)
            if anchor is not None:
                anchor_expected = self._slots[anchor]
                if anchor_expected is None:
                    raise DescriptorCustodyError(self)
                self._query(descriptor, anchor)
            if (
                self._identity(descriptor) != expected.identity
                or fcntl.fcntl(descriptor, fcntl.F_GETFL) != expected.flags
                or fcntl.fcntl(descriptor, fcntl.F_GETFD) != expected.descriptor_flags
            ):
                raise DescriptorCustodyError(self)
            if anchor is not None:
                self._query(descriptor, anchor)
        except BaseException:
            self.quarantine(descriptor)
            if (anchor := self._anchors.get(descriptor)) is not None:
                self.quarantine(anchor)
            raise

    def open(self, name: str, flags: int, *, directory: int, mode: int = 0o777) -> int:
        self._before_allocation()
        self.prove(directory)
        try:
            descriptor = os.open(name, flags, mode, dir_fd=directory)
            self._register(descriptor)
            self._qualify(descriptor)
            self._role(descriptor, flags)
            self._anchor(descriptor)
            return descriptor

        except BaseException:
            self.opaque()
            raise

    def dup(self, descriptor: int) -> int:
        self._before_allocation()
        try:
            duplicate = os.dup(descriptor)
            self._register(duplicate)
            try:
                self._query(descriptor, duplicate)
            except BaseException:
                self.quarantine(duplicate)
                raise
            self._qualify(duplicate)
            self._anchor(duplicate)
            return duplicate

        except BaseException:
            self.opaque()
            raise

    def pidfd_open(self, pid: int) -> int:
        self._before_allocation()
        try:
            descriptor = os.pidfd_open(pid)
            self._register(descriptor)
            self._qualify(descriptor)
            self._anchor(descriptor)
            return descriptor

        except BaseException:
            self.opaque()
            raise

    def pipe(self) -> tuple[int, int]:
        self._before_allocation(4)
        try:
            reader, writer = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
            self._register(reader)
            self._register(writer)
            self._qualify(reader)
            self._qualify(writer)
            self._role(reader, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK, fifo=True)
            self._role(writer, os.O_WRONLY | os.O_CLOEXEC | os.O_NONBLOCK, fifo=True)
            self._anchor(reader)
            self._anchor(writer)
            return reader, writer

        except BaseException:
            self.opaque()
            raise

    def close(self, descriptor: int) -> None:
        """Known finite cleanup remains possible under an unrelated held slot."""
        self._pid_check()
        if descriptor in self._uncertain:
            raise DescriptorCustodyError(self)
        if descriptor not in self._slots:
            return
        self.prove(descriptor)
        anchor = self._anchors.get(descriptor)
        try:
            self._slots.pop(descriptor)
            self._anchors.pop(descriptor, None)
            os.close(descriptor)
        except BaseException:
            self.quarantine(descriptor)
            raise
        if anchor is not None:
            self.close(anchor)

    def close_many(self, descriptors: tuple[int, ...]) -> None:
        first: BaseException | None = None
        for descriptor in descriptors:
            if descriptor >= 0:
                try:
                    self.close(descriptor)
                except BaseException as exc:  # noqa: BLE001 - finite known cleanup drains siblings
                    if first is None:
                        first = exc
        if first is not None:
            raise first

    def blocking(self, descriptor: int, *, value: bool) -> None:
        self.prove(descriptor)
        try:
            os.set_blocking(descriptor, value)
            self._qualify(descriptor)
            anchor = self._anchors.get(descriptor)
            if anchor is not None:
                self._qualify(anchor)  # O_NONBLOCK belongs to their shared OFD.
        except BaseException:
            self.quarantine(descriptor)
            raise
        self.prove(descriptor)

    def chmod(self, descriptor: int, mode: int) -> None:
        self.prove(descriptor)
        try:
            os.fchmod(descriptor, mode)
            self._qualify(descriptor)
            anchor = self._anchors.get(descriptor)
            if anchor is not None:
                self._qualify(anchor)
        except BaseException:
            self.quarantine(descriptor)
            raise
        self.prove(descriptor)

    def write(self, descriptor: int, body: bytes) -> None:
        self.prove(descriptor)
        try:
            remaining = memoryview(body)
            while remaining:
                written = os.write(descriptor, remaining)
                if written <= 0:
                    raise DescriptorCustodyError(self)
                remaining = remaining[written:]
        except BaseException:
            self.quarantine(descriptor)
            raise
        self.prove(descriptor)

    def stat(self, descriptor: int) -> os.stat_result:
        self.prove(descriptor)
        try:
            info = os.fstat(descriptor)
        except BaseException:
            self.quarantine(descriptor)
            raise
        self.prove(descriptor)
        return info

    def named_stat(self, name: str, *, directory: int) -> os.stat_result:
        self.prove(directory)
        try:
            info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        except BaseException:
            self.quarantine(directory)
            raise
        self.prove(directory)
        return info

    def sync(self, descriptor: int) -> None:
        self.prove(descriptor)
        try:
            os.fsync(descriptor)
        except BaseException:
            self.quarantine(descriptor)
            raise
        self.prove(descriptor)

    def read(self, descriptor: int, maximum: int) -> bytes:
        self.prove(descriptor)
        body = bytearray()
        try:
            while len(body) <= maximum:
                part = os.pread(descriptor, min(65536, maximum + 1 - len(body)), len(body))
                if not part:
                    break
                body.extend(part)
        except BaseException:
            self.quarantine(descriptor)
            raise
        self.prove(descriptor)
        if len(body) > maximum:
            raise DescriptorCustodyError(self)
        return bytes(body)

    def drain(self, descriptor: int, body: bytearray, maximum: int) -> tuple[bool, bool]:
        self.prove(descriptor)
        slot = self._slots[descriptor]
        if slot is None or not slot.flags & os.O_NONBLOCK:
            raise DescriptorCustodyError(self)
        budget, overflow = 65536, False
        try:
            while budget:
                try:
                    part = os.read(descriptor, min(4096, budget))
                except BlockingIOError:
                    self.prove(descriptor)
                    return False, overflow
                if not part:
                    self.prove(descriptor)
                    return True, overflow
                budget -= len(part)
                available = max(0, maximum - len(body))
                body.extend(part[:available])
                overflow |= len(part) > available
        except BaseException:
            self.quarantine(descriptor)
            raise
        self.prove(descriptor)
        return False, overflow
