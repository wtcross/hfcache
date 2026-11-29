"""Selected single-host custody and nonblocking archive conflict guards (decision 184).

These guards coordinate authenticated intent. They grant neither a filesystem
view nor permission to dispatch archive effects to an external worker.
"""

# The reservation and owner share one private native custody ledger.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Self

from hfcache import archive_scope_locks as locks
from hfcache.archive_scope_identity import ArchiveCustodyIdentity
from hfcache.authority_fencing import TransitionGuard, unavailable
from hfcache.identity import RepositoryIdentity
from hfcache.job_process import PeerProcess, observed_process_identity
from hfcache.job_protocol import TargetAttemptScope
from hfcache.job_target_recovery import WorkerUnitPin
from hfcache.locking import BorrowedExclusiveLock
from hfcache.storage_provider_bootstrap import _local

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from hfcache.authority_fencing import StartupInterlock

_ISSUER = object()
_DUPFD_QUERY = 1027  # Linux F_DUPFD_QUERY compares struct file, including across dup.
_MAX_GRANTS = 256


class _Original:
    """Private loan to the same protected transition factory, never a worker descriptor."""

    def __init__(self, owner: ArchiveScopeOwner, path: Path, descriptor: int) -> None:
        self._owner = owner
        self.path, self.descriptor = path, descriptor
        info = os.fstat(descriptor)
        self.device, self.inode = info.st_dev, info.st_ino

    def validate(self) -> None:
        self._owner.revalidate()


class ArchiveScopeOwner:
    """One controller owns the original FLOCK and all target conflict queues."""

    def __init__(
        self,
        path: Path,
        original: int,
        identity: ArchiveCustodyIdentity,
        profile_digest: str,
        *,
        _issuer: object,
    ) -> None:
        if _issuer is not _ISSUER:
            raise unavailable()
        self.identity = identity
        self._profile_digest = profile_digest
        self._pid = os.getpid()
        self._mutex = threading.RLock()
        self._transition = threading.Lock()
        self._original = _Original(self, path, original)
        self._anchor = locks.retain(lambda: os.dup(original))
        try:
            self._ranges = locks.KernelRanges(original)
        except BaseException:
            locks.close(self._anchor)
            raise
        self._global: locks.KernelRanges | None = None
        self._live: dict[str, ArchiveScopeReservation] = {}
        self._mode = "scoped"
        try:
            self._ranges.acquire(locks.OWNER, exclusive=True)
            self.revalidate()
        except BaseException:
            self._ranges.close()
            locks.close(self._anchor)
            raise

    @classmethod
    def acquire(
        cls, guard: TransitionGuard, *, execution_id: str, check_drained: Callable[[], None]
    ) -> Self:
        """Under held admission, qualify every prior worker, provider and unresolved attempt."""
        if type(guard) is not TransitionGuard or guard.request.operation != "scope_enter":
            raise unavailable()
        enrolled = [lock for lock in guard.request.interlocks if lock.role == "archive"]
        if len(enrolled) != 1:
            raise unavailable()
        entry = enrolled[0]
        path = Path(entry.path)
        _local(path)
        check_drained()
        loan = guard.borrow_archive_lock()
        identity = ArchiveCustodyIdentity(
            process=observed_process_identity(execution_id),
            selection_digest=guard.request.identity_digest,
            transition_digest=guard.digest,
            archive_device=entry.device,
            archive_inode=entry.inode,
        )
        descriptor = locks.retain(lambda: loan.duplicate_for_custody(path))
        try:
            return cls(path, descriptor, identity, guard.profile_digest, _issuer=_ISSUER)
        except BaseException:
            locks.close(descriptor)
            raise

    def _process(self) -> None:
        # A forked child may inherit a mutex held by a thread which no longer exists.
        if self._pid != os.getpid():
            raise unavailable()

    def _current(self) -> None:
        if self._mode == "closed" or (
            fcntl.fcntl(self._original.descriptor, _DUPFD_QUERY, self._anchor) != 1
        ):
            raise unavailable()
        BorrowedExclusiveLock.validate_descriptor(self._original.path, self._original.descriptor)
        self._ranges.require()
        if self._global is not None:
            self._global.require()

    def revalidate(self) -> None:
        self._process()
        with self._mutex:
            self._current()

    def transition_interlock(self) -> StartupInterlock:
        self.revalidate()
        return self._original

    def reserve(
        self,
        scope: TargetAttemptScope,
        repository: RepositoryIdentity | None,
        *,
        check_target: Callable[[], None],
        check_claim: Callable[[], None],
    ) -> ArchiveScopeReservation:
        """One frozen item; None takes whole-target maintenance from the outset."""
        self.revalidate()
        if not isinstance(scope, TargetAttemptScope) or (
            scope.execution_id != self.identity.process.instance_id
            or (repository is not None and type(repository) is not RepositoryIdentity)
        ):
            raise unavailable()
        check_claim()
        check_target()
        with self._mutex:
            self._current()
            if (
                self._mode != "scoped"
                or scope.attempt_id in self._live
                or len(self._live) >= _MAX_GRANTS
            ):
                raise unavailable()
            ranges = locks.KernelRanges(self._original.descriptor)
            try:
                ranges.acquire(locks.GLOBAL, exclusive=False)
                ranges.acquire(locks.target_range(scope.target), exclusive=repository is None)
                if repository is not None:
                    ranges.acquire(locks.repository_range(scope.target, repository), exclusive=True)
                grant = ArchiveScopeReservation(
                    self, scope, repository, ranges, check_target, check_claim, _issuer=_ISSUER
                )
                ranges.require()
                self._live[scope.attempt_id] = grant
            except BaseException:
                ranges.close()
                raise
            return grant

    def _drain(self, guard: TransitionGuard, check_drained: Callable[[], None]) -> None:
        self.revalidate()
        if type(guard) is not TransitionGuard or (
            guard.request.identity_digest != self.identity.selection_digest
            or guard.profile_digest != self._profile_digest
            or (
                guard.request.operation != "scope_leave"
                and not (
                    guard.request.operation == "scope_enter"
                    and guard.digest == self.identity.transition_digest
                )
            )
        ):
            raise unavailable()
        loan = guard.borrow_archive_lock()
        alias = locks.retain(lambda: loan.duplicate_for_custody(self._original.path))
        try:
            if fcntl.fcntl(alias, _DUPFD_QUERY, self._original.descriptor) != 1:
                raise unavailable()
            # Close admission while established owners can still finish. A failed
            # drain keeps the original lock and blocks fresh reservations.
            with self._mutex:
                self._mode = "draining"
                if self._live:
                    raise unavailable()
                if self._global is None:
                    barrier = locks.KernelRanges(self._original.descriptor)
                    try:
                        barrier.acquire(locks.GLOBAL, exclusive=True)
                    except BaseException:
                        barrier.close()
                        raise
                    self._global = barrier
            check_drained()
            guard.validate()
            self.revalidate()
        finally:
            locks.close(alias)

    def fallback(self, guard: TransitionGuard, *, check_drained: Callable[[], None]) -> None:
        self._process()
        with self._transition:
            self._drain(guard, check_drained)
            with self._mutex:
                self._current()
                self._mode = "serial"

    def close(self, guard: TransitionGuard, *, check_drained: Callable[[], None]) -> None:
        self._process()
        with self._transition:
            with self._mutex:
                if self._mode != "serial":
                    raise unavailable()
            self._drain(guard, check_drained)
            with self._mutex:
                self._current()
                if self._global is None:
                    raise unavailable()
                self._mode = "closed"
                self._global.close()
                self._ranges.close()
                locks.close(self._original.descriptor)
                locks.close(self._anchor)


class ArchiveScopeReservation:
    """Kernel-held claim, retained on failed revalidation, uncertain SQL or producer loss."""

    def __init__(  # noqa: PLR0913, PLR0917 - immutable inputs from the single scope owner
        self,
        owner: ArchiveScopeOwner,
        scope: TargetAttemptScope,
        repository: RepositoryIdentity | None,
        ranges: locks.KernelRanges,
        check_target: Callable[[], None],
        check_claim: Callable[[], None],
        *,
        _issuer: object,
    ) -> None:
        if _issuer is not _ISSUER:
            raise unavailable()
        self._owner, self.scope, self.repository = owner, scope, repository
        self._ranges, self._target, self._claim = ranges, check_target, check_claim
        self._issued = self._retiring = False
        self._commit = "none"
        self._producer: tuple[PeerProcess, WorkerUnitPin] | None = None

    def _member(self) -> None:
        if self._owner._live.get(self.scope.attempt_id) is not self:
            raise unavailable()

    @contextmanager
    def commit_guard(self) -> Iterator[None]:
        """Pure memory-only guard through a short native SQL transaction."""
        self._owner._process()
        with self._owner._mutex:
            self._member()
            yield

    def current(self) -> bool:
        """Pure-memory original reservation check for an already-serialized SQL commit."""
        if os.getpid() != self._owner._pid:
            return False
        with self._owner._mutex:
            return (
                self._owner._live.get(self.scope.attempt_id) is self
                and not self._retiring
                and self._commit != "uncertain"
            )

    def _available(self) -> None:
        if self._retiring or self._commit == "uncertain":
            raise unavailable()

    def _check_locks(self) -> None:
        self._owner._current()
        self._ranges.require()

    def revalidate(self) -> None:
        with self.commit_guard():
            self._available()
            self._check_locks()
        self._claim()
        self._target()
        with self.commit_guard():
            self._check_locks()

    def issue(self) -> None:
        """Irreversible across a lost reply; an issued claim cannot be abandoned as rollback."""
        self.revalidate()
        with self.commit_guard():
            self._available()
            self._issued = True

    def attach_producer(self, peer: PeerProcess, unit: WorkerUnitPin) -> None:
        """Pin the original peer and unit before SQL can ambiguously commit its claim."""
        with self.commit_guard():
            self._available()
            self._check_locks()
        self._target()
        if type(peer) is not PeerProcess or type(unit) is not WorkerUnitPin:
            raise unavailable()
        origin = unit.origin
        if (
            origin.worker != peer.identity
            or origin.worker.instance_id != self.scope.worker_incarnation_id
            or origin.attempt_id != self.scope.attempt_id
            or origin.execution_id != self.scope.execution_id
            or origin.selection_digest != self._owner.identity.selection_digest
            or origin.controller_pid != os.getpid()
            or origin.controller_start_ticks != self._owner.identity.process.start_ticks
        ):
            raise unavailable()
        with self.commit_guard():
            self._available()
            self._check_locks()
            if self._producer is not None:
                raise unavailable()
            retained = peer.retain()
            try:
                self._producer = (retained, unit.retain(peer))
            except BaseException:
                retained.close()
                raise

    def require_producer(self, peer: PeerProcess) -> None:
        """Rejoin the authenticated request to the attached original peer AND live unit."""
        self._owner._process()
        if type(peer) is not PeerProcess:
            raise unavailable()
        for after in (False, True):
            with self.commit_guard():
                self._available()
                if not self._issued or self._producer is None:
                    raise unavailable()
                retained, unit = self._producer
                if retained.identity != peer.identity:
                    raise unavailable()
                retained.check()
                unit.require_live(peer)
            if not after:
                self.revalidate()

    @contextmanager
    def target_commit(self) -> Iterator[None]:
        """Record/pointer conflict grant only; the target executor separately owns effects."""
        self.revalidate()
        offset = locks.commit_range(self.scope.target)
        with self.commit_guard():
            self._available()
            if self.repository is None or self._commit != "none" or not self._issued:
                raise unavailable()
            self._ranges.acquire(offset, exclusive=True)
            self._commit = "active"
        try:
            self.revalidate()
            yield
            self.revalidate()
        except BaseException:
            # Retain the commit range until explicit stopped/effect reconciliation.
            with self.commit_guard():
                self._commit = "uncertain"
            raise
        else:
            with self.commit_guard():
                self._ranges.release_last(offset)
                self._commit = "none"

    def _release(self) -> None:
        self._check_locks()
        self._ranges.close()
        del self._owner._live[self.scope.attempt_id]
        if self._producer is not None:
            self._producer[0].close()
            self._producer[1].close()

    def abandon_unissued(self, check_rollback: Callable[[], None]) -> None:
        """Trusted selected-owner rollback check outside SQL; uncertain outcomes keep ownership."""
        self._owner.revalidate()
        with self.commit_guard():
            if self._issued:
                raise unavailable()
            self._retiring = True
        check_rollback()
        with self.commit_guard():
            if self._issued:
                raise unavailable()
            self._release()

    def retire(self, check_reconciled: Callable[[], None]) -> None:
        """Retire issued or ambiguously committed work after exact stopped reconciliation."""
        self._owner.revalidate()
        with self.commit_guard():
            if (not self._issued and self._producer is None) or self._commit == "active":
                raise unavailable()
            self._retiring = True
            original = self._producer
        if original is not None:
            peer, unit = original
            if peer.stop_proof() is None:
                raise unavailable()
            unit.require_retired()
        check_reconciled()
        with self.commit_guard():
            if self._producer is not original or self._commit == "active":
                raise unavailable()
            self._release()
