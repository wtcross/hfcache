"""One daemon inode lock and a bounded, context-propagating metadata pool."""

import asyncio
import fcntl
import os
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from hfcache.authority_owner_loans import OwnerLoanError, _OriginalOFDCustody
from hfcache.errors import SafetyError
from hfcache.logging import submit_with_context

_LOCK_MODE = 0o600
_INSTANCE_KEY = object()

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from hfcache.authority_guard import AuthorityBarrier


def unavailable() -> SafetyError:
    return SafetyError.single("metadata service is full or draining", code="HFAPI009")


@contextmanager
def instance_lock(path: Path) -> Iterator[HeldInstanceLock]:
    """Retain one existing/created inode; never unlink a potentially held lock."""
    descriptor = -1
    parent = -1
    held = None
    try:
        parent = open_directory(path.parent)
        held = HeldInstanceLock(path, -1, _key=_INSTANCE_KEY)
        held._custody.adopt_metadata(parent)  # noqa: SLF001 - retain before first metadata
        descriptor = os.open(
            path.name,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            0o600,
            dir_fd=parent,
        )
        held._descriptor = descriptor  # noqa: SLF001 - actual newly allocated original
        held._custody.adopt_original(descriptor)  # noqa: SLF001 - context owns the original slot
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != _LOCK_MODE
            or info.st_nlink != 1
        ):
            raise OSError  # noqa: TRY301 - classify invalid inode and flock failures together
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held._custody.acquired()  # noqa: SLF001 - prove original acquired OFD
    except OSError, ValueError:
        message = "daemon instance lock is unsafe, unavailable or already held"
        raise SafetyError.single(message, code="HFAPI011") from None
    else:
        yield held
    finally:
        if held is not None:
            try:
                held._revoke()  # noqa: SLF001 - revoke refuses active loans/unknown custody
            finally:
                held._custody.retire_metadata(parent)  # noqa: SLF001 - drain known siblings
            held._custody.close_original()  # noqa: SLF001 - never close an uncertain number
        else:
            if descriptor >= 0:
                os.close(descriptor)
            if parent >= 0:
                os.close(parent)


class HeldInstanceLock:
    """Borrow the daemon's original flock; closing the lifetime revokes every token."""

    def __init__(self, path: Path, descriptor: int, *, _key: object) -> None:
        if _key is not _INSTANCE_KEY:
            raise unavailable()
        self._path, self._descriptor = path, descriptor
        self._pid, self._active = os.getpid(), True
        self._mutex = threading.RLock()
        self._custody = _OriginalOFDCustody(self, path)
        self._loan: StartupOFDLoan | None = None

    @property
    def path(self) -> Path:
        return self._path

    @property
    def descriptor(self) -> int:
        return self._descriptor

    @property
    def device(self) -> int:
        identity = self._custody.identity
        if identity is None:
            raise OwnerLoanError(self)
        return identity[0]

    @property
    def inode(self) -> int:
        identity = self._custody.identity
        if identity is None:
            raise OwnerLoanError(self)
        return identity[1]

    @contextmanager
    def _validity(self) -> Iterator[None]:
        self._require_known()
        with self._mutex:
            if not self._active:
                raise unavailable()
            yield

    def validate(self) -> None:
        with self._validity():
            self._custody.prove_original()

    def _require_known(self) -> None:
        self._custody.require_known()  # PID proof precedes the inherited owner mutex.

    @contextmanager
    def borrow_original(self, selection: AuthorityBarrier) -> Iterator[StartupOFDLoan]:
        """Loan the original startup OFD; selection data grants no issuer authority."""
        self._require_known()
        with self._mutex:
            if not self._active or self._loan is not None:
                raise OwnerLoanError(self)
            loan = StartupOFDLoan(self, selection, _key=_INSTANCE_KEY)
            self._loan = loan
        try:
            loan.validate()
            yield loan
            loan.validate()
        finally:
            self._custody.require_process()
            with self._mutex:
                if self._loan is loan:
                    self._loan = None

    def _require_loan(self, loan: StartupOFDLoan) -> None:
        self._require_known()
        if self._loan is not loan or not self._active:
            raise OwnerLoanError(self)

    def _validate_loan(self, loan: StartupOFDLoan) -> None:
        self._require_loan(loan)
        with self._mutex:
            self._require_loan(loan)
            self._custody.prove_original()
            self._custody.selected(loan.selection)

    def _revoke(self) -> None:
        self._custody.require_process()
        with self._mutex:
            if self._loan is not None:
                self._custody.retain()
                raise OwnerLoanError(self)
            self._active = False
        self._require_known()


class StartupOFDLoan:
    """Exact active native loan, never a serializable or closing lock owner."""

    def __init__(
        self, owner: HeldInstanceLock, selection: AuthorityBarrier, *, _key: object
    ) -> None:
        if _key is not _INSTANCE_KEY or type(owner) is not HeldInstanceLock:
            raise OwnerLoanError(owner)
        self._owner, self._selection = owner, selection

    @property
    def owner(self) -> HeldInstanceLock:
        return self._owner

    @property
    def selection(self) -> AuthorityBarrier:
        return self._selection

    @property
    def descriptor(self) -> int:
        self.require_known()
        return self._owner.descriptor

    def require_known(self) -> None:
        self._owner._require_loan(self)  # noqa: SLF001 - exact native owner registry join

    def validate(self) -> None:
        self._owner._validate_loan(self)  # noqa: SLF001 - original owner validates its loan


def open_directory(path: Path, *, search_only: bool = False) -> int:
    """Open every directory component without following symlinks."""
    if not path.is_absolute() or ".." in path.parts:
        raise OSError
    access = os.O_PATH if search_only else os.O_RDONLY
    descriptor = os.open("/", access | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in path.parts[1:]:
            following = os.open(
                part,
                access | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=descriptor,
            )
            os.close(descriptor)
            descriptor = following
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


class MetadataLease:
    def __init__(self, pool: MetadataPool, function: Callable[[], Any]) -> None:
        self.pool = pool
        self.worker_done = False
        self.request_done = False
        self.released = False
        loop = asyncio.get_running_loop()
        future = submit_with_context(pool.executor, function)
        self.worker = future
        future.add_done_callback(lambda _: loop.call_soon_threadsafe(self.finished))
        self.future = asyncio.wrap_future(future)

    def finished(self) -> None:
        self.worker_done = True
        self.release()

    def finish_request(self) -> None:
        self.request_done = True
        # A finished worker's queued event-loop callback may still be pending.
        # Inspect the real future; an asyncio cancellation alone cannot prove a
        # running thread has stopped and must never free its admission slot.
        self.worker_done = self.worker.done()
        self.release()

    def release(self) -> None:
        if self.worker_done and self.request_done and not self.released:
            self.pool.inflight -= 1
            self.released = True


class MetadataPool:
    """Capacity covers running, queued and slow streaming observers until finished."""

    def __init__(self, *, workers: int, pending: int) -> None:
        self.executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="hfcache-read")
        self.capacity = workers + pending
        self.inflight = 0
        self.closed = False

    def submit(self, function: Callable[[], Any]) -> MetadataLease:
        if self.closed or self.inflight >= self.capacity:
            raise unavailable()
        self.inflight += 1
        try:
            return MetadataLease(self, function)
        except BaseException:
            self.inflight -= 1
            raise

    async def close(self) -> None:
        self.closed = True
        await asyncio.to_thread(self.executor.shutdown, wait=True, cancel_futures=False)
