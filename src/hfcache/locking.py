"""The local exclusive lock that serializes every mutating command.

`AD-17`: exactly one host has read/write access to the archive, enforced by the
export's exact-host restriction, so mutual exclusion between `sync`, `verify`,
`prune`, `repair`, and `recover` is a *local* lock under `/run/hfcache`. There
are deliberately no lock files on NFS: distributed locking over NFS is a
well-known source of subtle failure and buys nothing when there is one writer.

`flock(2)` is what makes this correct rather than advisory-in-name-only. The
lock lives on the open file description, so the kernel releases it when the
process dies — including on `SIGKILL`, an OOM kill, or a panic — and a crashed
sync therefore cannot leave a lock that an operator has to clear by hand. That is
the property a pid file would not have.

The holder record written into the file is diagnostic only. Nothing depends on
it: it exists so that a command which gives up waiting can say *who* it was
waiting for instead of just that it waited.
"""

import fcntl
import json
import os
import re
import stat
import time
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock, get_ident, local
from typing import TYPE_CHECKING, Any, Final

from hfcache.errors import OperationError, Problem, SafetyError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from contextlib import AbstractContextManager

__all__ = [
    "LOCK_DIRECTORY",
    "LOCK_DIRECTORY_MODE",
    "LOCK_MODE",
    "LOCK_NAME",
    "BorrowedExclusiveLock",
    "CommandLockControl",
    "borrow_exclusive_lock",
    "exclusive_lock",
    "lock_path",
    "read_holder",
    "remaining_wait_seconds",
    "require_archive_lock",
    "scoped_command_lock",
]

LOCK_DIRECTORY = Path("/run/hfcache")
"""Transient run state, created by `RuntimeDirectory=hfcache` (docs/security.md hardening posture).

`/run` is a tmpfs, so the lock file cannot survive a reboot — which is the
correct lifetime for something whose whole meaning is "a process is running".
"""

LOCK_NAME: Final = "hfcache.lock"
"""One lock for every mutating command, not one per command (`AD-17`)."""

LOCK_DIRECTORY_MODE: Final = 0o700
LOCK_MODE: Final = 0o600

_POLL_SECONDS: Final = 1.0
"""How often a waiting command retries.

`flock` has no timed variant, so waiting is a poll. One second is short against
the hour a scheduled sync waits and the day a verification waits
(`docs/configuration.md` §5), and long enough that an hour of waiting is 3600
cheap syscalls rather than a spin.
"""


def _noop() -> None:
    pass


@dataclass(frozen=True, slots=True)
class CommandLockControl:
    """Trusted operation budget/hooks; the command itself still owns its flock."""

    deadline: float | None
    revalidate: Callable[[], None]
    waiting: Callable[[], None] = _noop
    acquired: Callable[[], None] = _noop
    nonblocking: bool = False
    allow_lock: bool = True
    clock: Callable[[], float] = time.monotonic


@dataclass(slots=True)
class _LockOwnership:
    descriptor: int
    active: bool = True
    observed: Callable[[], None] | None = None
    borrowed: BorrowedExclusiveLock | None = None


_lock_ownership: ContextVar[_LockOwnership | None] = ContextVar("archive_lock_owner", default=None)
_effect_thread = local()
_preparation_mutex = Lock()
_preparation_owner: int | None = None


@contextmanager
def own_preparation() -> Iterator[None]:
    """Keep effects on the owner thread while joined preparation can be live."""
    global _preparation_owner  # noqa: PLW0603 - process-wide exclusion includes fresh contexts
    with _preparation_mutex:
        if _preparation_owner is not None or getattr(_effect_thread, "preparing", False):
            raise _borrow_refusal()
        _preparation_owner = get_ident()
    try:
        yield
    finally:
        with _preparation_mutex:
            _preparation_owner = None


@contextmanager
def download_preparation() -> Iterator[None]:
    """A joined producer can prepare its staging without acquiring effect ownership."""
    if _lock_ownership.get() is not None or getattr(_effect_thread, "preparing", False):
        raise _borrow_refusal()
    with _preparing():
        yield


@contextmanager
def hash_evidence() -> Iterator[None]:
    """Let synchronous hash work report bytes while the caller retains all effects."""
    require_effect_owner()
    with _preparation_mutex:
        owned = _preparation_owner == get_ident()
    with nullcontext() if owned else own_preparation(), _preparing():
        yield


@contextmanager
def _preparing() -> Iterator[None]:
    # Changing ContextVars cannot turn the same thread back into the command owner.
    _effect_thread.preparing = True
    try:
        yield
    finally:
        _effect_thread.preparing = False


def require_effect_owner() -> None:
    """Keep publication and maintenance effects out of the preparation lane (decision 184)."""
    with _preparation_mutex:
        foreign_owner = _preparation_owner not in {None, get_ident()}
    if foreign_owner or getattr(_effect_thread, "preparing", False):
        message = "Archive effects require the owning command outside preparation"
        raise SafetyError.single(message, code="HFMNT010")


def require_archive_lock(*, expected: object | None = None) -> object:
    """Require the caller's still-active common lock without acquiring it again (AD-17)."""
    require_effect_owner()
    owner = _lock_ownership.get()
    if (
        owner is None
        or not owner.active
        or owner.observed is not None
        or (expected is not None and owner is not expected)
    ):
        message = "supplemental writes require the original caller's archive lock"
        raise SafetyError.single(message, code="HFMNT010")
    return owner


def require_readonly_archive_lock() -> None:
    """Require the original common lock or a fresh kernel observation for read-only inspection."""
    owner = _lock_ownership.get()
    if owner is None or not owner.active:
        raise _borrow_refusal()
    if owner.observed is not None:
        owner.observed()


_command_control: ContextVar[CommandLockControl | None] = ContextVar("command_lock", default=None)
_controlled_owner: ContextVar[bool] = ContextVar("command_lock_owned", default=False)

_BORROW_KEY = object()
_KERNEL_FLOCK = re.compile(
    r"lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+WRITE\s+([1-9][0-9]*)\s+"
    r"([0-9a-fA-F]+):([0-9a-fA-F]+):([1-9][0-9]*)\s+0\s+EOF"
)
_FDINFO_BYTES = 16384
_PROC_LOCKS_BYTES = 4 * 1024 * 1024
_PROC_LOCKS_READS = 4
_FLOCK_FIELDS = 8


def original_flock_visible(pid: int, info: os.stat_result) -> bool:
    """Observe one granted exclusive flock on the original local inode (AD-17)."""
    expected = (os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)
    for _ in range(_PROC_LOCKS_READS):
        with Path("/proc/locks").open("rb") as stream:
            body = stream.read(_PROC_LOCKS_BYTES + 1)
        if len(body) > _PROC_LOCKS_BYTES:
            return False
        matches = 0
        for line in body.splitlines():
            fields = line.split()
            if fields[1:2] != [b"FLOCK"]:  # A blocked request has "->" here.
                continue
            if len(fields) != _FLOCK_FIELDS:
                return False
            major, minor, inode = fields[5].split(b":")
            if (int(major, 16), int(minor, 16), int(inode)) != expected:
                continue
            if (
                fields[2:4] != [b"ADVISORY", b"WRITE"]
                or int(fields[4]) != pid
                or fields[6:] != [b"0", b"EOF"]
            ):
                return False
            matches += 1
        if matches == 1:
            return True
        # Unrelated churn can move seq_file's cursor. Start a whole fresh listing.
    return False


def _borrow_refusal() -> SafetyError:
    return SafetyError.single("The original held archive lock is unavailable", code="HFMNT010")


class BorrowedExclusiveLock:
    """Reuse a live maintenance owner's exact flock without releasing its fd."""

    def __init__(
        self,
        path: Path,
        descriptor: int,
        validity: Callable[[], AbstractContextManager[None]],
        *,
        _key: object,
    ) -> None:
        if _key is not _BORROW_KEY:
            raise _borrow_refusal()
        self._path, self._descriptor, self._validity = path, descriptor, validity
        with self._validity():
            self._validate(path)

    def _validate(self, expected: Path) -> None:
        if (
            type(self._descriptor) is not int
            or self._descriptor < 0
            or self._path != expected
            or not expected.is_absolute()
            or ".." in expected.parts
        ):
            raise _borrow_refusal()
        self.validate_descriptor(self._path, self._descriptor)

    def duplicate_for_custody(self, expected: Path) -> int:
        """Preserve the exact validated OFD across a protected handover (decision 184)."""
        with self._validity():
            self._validate(expected)
            descriptor = os.dup(self._descriptor)
            try:
                self.validate_descriptor(expected, descriptor)
            except BaseException:
                os.close(descriptor)
                raise
            return descriptor

    def revalidate(self) -> None:
        """Recheck the original local descriptor and kernel ownership inside its live guard."""
        with self._validity():
            self._validate(self._path)

    @staticmethod
    def validate_descriptor(path: Path, descriptor: int) -> None:
        try:
            held = os.fstat(descriptor)
            linked = path.stat(follow_symlinks=False)
            if (
                not stat.S_ISREG(held.st_mode)
                or held.st_uid != os.geteuid()
                or stat.S_IMODE(held.st_mode) != LOCK_MODE
                or held.st_nlink != 1
                or (held.st_dev, held.st_ino) != (linked.st_dev, linked.st_ino)
            ):
                raise _borrow_refusal()
            with (Path("/proc/self/fdinfo") / str(descriptor)).open("rb") as stream:
                raw = stream.read(_FDINFO_BYTES + 1)
            if len(raw) > _FDINFO_BYTES:
                raise _borrow_refusal()
            matches = [
                match.groups()
                for line in raw.decode("ascii").splitlines()
                if (match := _KERNEL_FLOCK.fullmatch(line))
            ]
            expected_lock = (os.getpid(), os.major(held.st_dev), os.minor(held.st_dev), held.st_ino)
            if not any(
                (int(pid), int(major, 16), int(minor, 16), int(inode)) == expected_lock
                for pid, major, minor, inode in matches
            ):
                raise _borrow_refusal()
        except OSError, UnicodeError, ValueError:
            raise _borrow_refusal() from None

    @contextmanager
    def hold(self, expected: Path) -> Iterator[Path]:
        # The validity context retains the transition token/mutex throughout
        # preflight, filesystem reconciliation and the final native SQL commit.
        require_effect_owner()
        with self._validity():
            self._validate(expected)
            if _lock_ownership.get() is not None:
                raise _borrow_refusal()
            control = _command_control.get()
            if control is not None and (not control.allow_lock or _controlled_owner.get()):
                raise _borrow_refusal()
            ownership = _LockOwnership(self._descriptor, borrowed=self)
            token = _lock_ownership.set(ownership)
            controlled = _controlled_owner.set(control is not None)
            try:
                if control is not None:
                    control.waiting()
                    control.revalidate()
                    control.acquired()
                yield expected
                self._validate(expected)
            finally:
                ownership.active = False
                _lock_ownership.reset(token)
                _controlled_owner.reset(controlled)


def require_archive_lock_inode(path: Path, expected: tuple[int, int]) -> None:
    """Join this command's current global flock to the originally enrolled inode."""
    _revalidate_inode(_lock_ownership.get(), path, expected)


def capture_archive_lock_check(
    path: Path, expected: tuple[int, int], *, restore_loan: BorrowedExclusiveLock | None = None
) -> Callable[[], None]:
    """Lend a read-only check for one live scope or the restore's exact original loan."""
    original = _lock_ownership.get()

    def fresh() -> None:
        owner = original
        if restore_loan is not None:
            # The protected restore owner retains the OFD between scopes. The
            # check still requires the same loan to be active in this context.
            owner = _lock_ownership.get()
            if owner is None or owner.borrowed is not restore_loan:
                raise _borrow_refusal()
        _revalidate_inode(owner, path, expected)

    fresh()
    return fresh


def _revalidate_inode(owner: _LockOwnership | None, path: Path, expected: tuple[int, int]) -> None:
    if owner is None or not owner.active:
        raise _borrow_refusal()
    if owner.observed is not None:
        owner.observed()
        linked = path.stat(follow_symlinks=False)
        if (linked.st_dev, linked.st_ino) != expected:
            raise _borrow_refusal()
        return
    try:
        held = os.fstat(owner.descriptor)
        if (held.st_dev, held.st_ino) != expected:
            raise _borrow_refusal()
        BorrowedExclusiveLock.validate_descriptor(path, owner.descriptor)
    except OSError:
        raise _borrow_refusal() from None


def borrow_exclusive_lock(
    path: Path,
    descriptor: int,
    *,
    validity: Callable[[], AbstractContextManager[None]],
) -> BorrowedExclusiveLock:
    """Trusted transition adapter; a pathname or serialized proof cannot grant it."""
    return BorrowedExclusiveLock(path, descriptor, validity, _key=_BORROW_KEY)


@contextmanager
def observe_recovery_flock(
    path: Path, original_pid: int, recheck_peer: Callable[[], None]
) -> Iterator[None]:
    """Read-only recovery in a second process; the issuer retains its original OFD."""
    if _lock_ownership.get() is not None or original_pid <= 1 or original_pid == os.getpid():
        raise _borrow_refusal()

    original: os.stat_result | None = None

    def fresh() -> None:
        nonlocal original
        recheck_peer()
        try:
            linked = path.stat(follow_symlinks=False)
            if (
                not stat.S_ISREG(linked.st_mode)
                or linked.st_uid != os.geteuid()
                or stat.S_IMODE(linked.st_mode) != LOCK_MODE
                or linked.st_nlink != 1
                or (original is not None and not os.path.samestat(original, linked))
                or not original_flock_visible(original_pid, linked)
                or not os.path.samestat(linked, path.stat(follow_symlinks=False))
            ):
                raise _borrow_refusal()
            original = linked
        except OSError, ValueError:
            raise _borrow_refusal() from None
        recheck_peer()

    fresh()
    owner = _LockOwnership(-1, observed=fresh)
    token = _lock_ownership.set(owner)
    try:
        yield
        fresh()
    finally:
        owner.active = False
        _lock_ownership.reset(token)


@contextmanager
def scoped_command_lock(control: CommandLockControl) -> Iterator[None]:
    """Scope callbacks/deadline without acquiring, nesting or transferring a lock."""
    if _command_control.get() is not None:
        raise OperationError(
            code="HFAPI015", status_code=409, message="Nested command lock control is forbidden"
        )
    token = _command_control.set(control)
    try:
        yield
    finally:
        _command_control.reset(token)


def remaining_wait_seconds() -> float | None:
    """Remaining admitted queue/lock budget; delegation must not reset it."""
    control = _command_control.get()
    if control is None or control.deadline is None:
        return None
    return max(0.0, control.deadline - control.clock())


def lock_path(directory: Path | None = None) -> Path:
    """Where the lock lives. Overridable so tests never touch `/run`."""
    return (LOCK_DIRECTORY if directory is None else directory) / LOCK_NAME


def read_holder(path: Path) -> dict[str, Any]:
    """Best-effort: what the holding process recorded about itself.

    Deliberately forgiving. This runs only when a command has already failed to
    acquire the lock, so an unreadable or half-written record must not replace
    "someone else holds the lock" with a parse error — the answer to report is
    the one already known.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        holder = json.loads(raw)
    except ValueError:
        return {}
    return holder if isinstance(holder, dict) else {}


@contextmanager
def exclusive_lock(
    path: Path,
    *,
    command: str,
    wait_seconds: float,
    poll_seconds: float = _POLL_SECONDS,
    expected_inode: tuple[int, int] | None = None,
) -> Iterator[Path]:
    """Hold the exclusive lock for the body, or raise `HFMNT010` (docs/cli.md doctor contract).

    Acquired *before* the storage preflight, per docs/cli.md sync contract: two
    commands running concurrently is the condition this exists to prevent, and
    finding out early costs one syscall.

    `wait_seconds` comes from configuration and is asymmetric by design — a
    scheduled sync waits an hour because the next timer firing is cheap, while a
    quarterly verification waits a day because a legitimately long sync should
    delay it rather than race it (`docs/configuration.md` §5). Zero means try
    once and give up.
    """
    if getattr(_effect_thread, "preparing", False):
        require_effect_owner()
    control = _command_control.get()
    if control is not None:
        if not control.allow_lock or _controlled_owner.get():
            raise OperationError(
                code="HFAPI015",
                status_code=409,
                message="Parent or nested command lock acquisition is forbidden",
            )
        control.waiting()
    if expected_inode is None:
        path.parent.mkdir(mode=LOCK_DIRECTORY_MODE, parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, LOCK_MODE)
    else:
        descriptor = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        if expected_inode is not None:
            held = os.fstat(descriptor)
            if (held.st_dev, held.st_ino) != expected_inode or not stat.S_ISREG(held.st_mode):
                raise _borrow_refusal()
        _acquire(descriptor, path, command=command, wait_seconds=wait_seconds, poll=poll_seconds)
        token = _controlled_owner.set(control is not None)
        ownership = _LockOwnership(descriptor)
        owner_token = _lock_ownership.set(ownership)
        try:
            # Independent callers of the common lock can still wait for the
            # owner. A different lock cannot confer custody during preparation.
            require_effect_owner()
            if control is not None:
                control.revalidate()
                control.acquired()
            yield path
        finally:
            ownership.active = False
            _lock_ownership.reset(owner_token)
            _controlled_owner.reset(token)
            # Clear the record before releasing, so the next command to fail an
            # acquisition never reports a process that has already finished.
            _write_holder(descriptor, {})
    finally:
        # Closing releases the lock. It is also what releases it when this
        # process is killed, which is the reason the lock is an `flock` and not
        # a file whose existence means something.
        os.close(descriptor)


def _acquire(
    descriptor: int, path: Path, *, command: str, wait_seconds: float, poll: float
) -> None:
    """Poll for the lock until the configured wait is spent."""
    control = _command_control.get()
    clock = control.clock if control is not None else time.monotonic
    deadline = clock() + wait_seconds
    if control is not None and control.deadline is not None:
        if not control.nonblocking and clock() >= control.deadline:
            raise _refusal(path, command=command, wait_seconds=wait_seconds)
        deadline = min(deadline, control.deadline)
    first_attempt = True
    while True:
        if not first_attempt and clock() >= deadline:
            raise _refusal(path, command=command, wait_seconds=wait_seconds)
        first_attempt = False
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            if control is not None and control.nonblocking:
                raise _refusal(path, command=command, wait_seconds=wait_seconds) from None
            remaining = deadline - clock()
            if remaining <= 0:
                raise _refusal(path, command=command, wait_seconds=wait_seconds) from None
            time.sleep(min(poll, remaining))
        else:
            _write_holder(
                descriptor,
                {
                    "command": command,
                    "pid": os.getpid(),
                    "started_at": datetime.now(UTC)
                    .isoformat(timespec="seconds")
                    .replace("+00:00", "Z"),
                },
            )
            return


def _refusal(path: Path, *, command: str, wait_seconds: float) -> SafetyError:
    """Report `HFMNT010`, naming the holder when it left a record."""
    holder = read_holder(path)
    who = (
        f"held by {holder.get('command')} (pid {holder.get('pid')}) "
        f"since {holder.get('started_at')}"
        if holder
        else "the holder left no record"
    )
    message = (
        f"{command} could not acquire the exclusive lock {path} within {wait_seconds}s; {who}. "
        f"Exactly one mutating command runs at a time (`AD-17`)"
    )
    return SafetyError([Problem(code="HFMNT010", message=message, location=str(path))])


def _write_holder(descriptor: int, holder: dict[str, Any]) -> None:
    """Replace the diagnostic record, tolerating a read-only or full `/run`.

    Failing to write it is not a reason to refuse: the lock is held either way,
    and the record only ever improves a message.
    """
    try:
        os.lseek(descriptor, 0, os.SEEK_SET)
        os.ftruncate(descriptor, 0)
        if holder:
            os.write(descriptor, json.dumps(holder, sort_keys=True).encode("utf-8"))
    except OSError:  # pragma: no cover - /run is a tmpfs the service owns
        return
