"""Original socket-peer ownership and bounded process-group stop observations.

Group/session absence does not prove that escaped descendants were fenced. The
protected worker bootstrap must forbid that escape; installed cgroup, path,
mount and descriptor isolation remain separate deployment prerequisites.
"""

import os
import select
import socket
import struct
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self

from hfcache.job_boot import current_boot_id
from hfcache.job_contract import JobModel
from hfcache.job_inheritance import require_clean_inheritance
from hfcache.job_protocol import JobProtocolError, ProcessIdentity, WorkerIdentity
from hfcache.models import Timestamp  # noqa: TC001 - Pydantic runtime field

__all__ = [
    "PeerProcess",
    "StoppedOwnerProof",
    "observed_identity",
    "observed_process_identity",
    "require_clean_inheritance",
]

_PEER = struct.Struct("3i")
_SO_PEERPIDFD = getattr(socket, "SO_PEERPIDFD", 77)
_PROC_BYTES = 65536
_SCAN_BYTES = 8 * 1024 * 1024
_SCAN_PROCESSES = 65536
_UID_FIELDS = 4
_MIN_MOUNT_FIELDS = 10
_MAX_PEER_DESCRIPTORS = 4096
_LOCK_FIELDS = 9


def _read(path: Path, maximum: int = _PROC_BYTES) -> bytes:
    with path.open("rb") as stream:
        value = stream.read(maximum + 1)
    if len(value) > maximum:
        raise JobProtocolError
    return value


def _stat(pid: int) -> tuple[int, int, int]:
    raw = _read(Path(f"/proc/{pid}/stat"))
    closing = raw.rfind(b")")
    if closing < 0 or raw[: raw.find(b" ")] != str(pid).encode():
        raise JobProtocolError
    values = raw[closing + 1 :].split()
    try:
        return int(values[2]), int(values[3]), int(values[19])
    except ValueError, IndexError:
        raise JobProtocolError from None


def _uids(pid: int) -> tuple[int, ...]:
    rows = [
        line.split()[1:]
        for line in _read(Path(f"/proc/{pid}/status")).splitlines()
        if line.startswith(b"Uid:")
    ]
    if len(rows) != 1 or len(rows[0]) != _UID_FIELDS:
        raise JobProtocolError
    try:
        return tuple(int(value) for value in rows[0])
    except ValueError:
        raise JobProtocolError from None


def observed_process_identity(instance_id: str, pid: int | None = None) -> ProcessIdentity:
    """Observe physical process identity without requiring a new controller session."""
    number = os.getpid() if pid is None else pid
    try:
        before = _stat(number)
        uids = _uids(number)
        after = _stat(number)
        if before != after or len(set(uids)) != 1:
            raise JobProtocolError
        group, session, started = before
        return ProcessIdentity(
            instance_id=instance_id,
            boot_id=current_boot_id(),
            pid=number,
            start_ticks=started,
            session_id=session,
            process_group=group,
            uid=uids[0],
        )
    except OSError, ValueError, UnicodeError, IndexError:
        raise JobProtocolError from None


def observed_identity(instance_id: str, pid: int | None = None) -> WorkerIdentity:
    """A fixed worker additionally must own its original session and process group."""
    try:
        return WorkerIdentity.model_validate(
            observed_process_identity(instance_id, pid).model_dump()
        )
    except ValueError, TypeError:
        raise JobProtocolError from None


def _exited(descriptor: int) -> bool:
    poller = select.poll()
    poller.register(descriptor, select.POLLIN)
    return bool(poller.poll(0))


def _complete_proc_view() -> bool:
    # hidepid can conceal a living same-session member from directory scans.
    # Refuse that view even when a deployment-specific gid might grant access.
    rows = _read(Path("/proc/self/mountinfo"), 256 * 1024).splitlines()
    for row in reversed(rows):
        fields = row.split()
        if len(fields) < _MIN_MOUNT_FIELDS or fields[4] != b"/proc":
            continue
        try:
            separator = fields.index(b"-")
            options = fields[5].split(b",") + fields[separator + 3].split(b",")
            return fields[separator + 1] == b"proc" and all(
                not option.startswith(b"hidepid=") or option == b"hidepid=0" for option in options
            )
        except ValueError, IndexError:
            raise JobProtocolError from None
    return False


def _kernel_group_absent(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    else:
        return False


def _empty_group(identity: WorkerIdentity) -> bool:
    entries = list(Path("/proc").iterdir())
    charged = 0
    processes = 0
    for entry in entries:
        if not entry.name.isascii() or not entry.name.isdecimal():
            continue
        processes += 1
        if processes > _SCAN_PROCESSES:
            raise JobProtocolError
        try:
            raw = _read(entry / "stat")
        except FileNotFoundError, ProcessLookupError:
            continue
        charged += len(raw)
        if charged > _SCAN_BYTES:
            raise JobProtocolError
        closing = raw.rfind(b")")
        if closing < 0:
            raise JobProtocolError
        fields = raw[closing + 1 :].split()
        try:
            group, session = int(fields[2]), int(fields[3])
        except ValueError, IndexError:
            raise JobProtocolError from None
        if group == identity.process_group or session == identity.session_id:
            return False
    return True


class StoppedOwnerProof(JobModel):
    worker: WorkerIdentity
    original_process_exited: Literal[True]
    process_group_empty: Literal[True]
    session_empty: Literal[True]
    coverage: Literal["original-process-and-session-group"]
    observed_at: Timestamp


def stopped_identity(identity: WorkerIdentity) -> StoppedOwnerProof | None:  # noqa: PLR0911 - every unknown owner fact closes recovery
    """Reobserve an immutable historical owner after controller restart.

    A complete proc view, original boot/start identity and two empty session
    observations are required. This still grants no escaped-descendant coverage.
    """
    try:
        boot = current_boot_id()
        if boot != identity.boot_id:
            return None  # A changed host boot needs its separate protected fence.
        if not _complete_proc_view():
            return None
        try:
            current = observed_process_identity(identity.instance_id, identity.pid)
        except ProcessLookupError, FileNotFoundError:
            current = None
        except JobProtocolError:
            # observed_process_identity deliberately closes OS errors; absence
            # must be independently visible in the complete proc namespace.
            if Path(f"/proc/{identity.pid}").exists():
                return None
            current = None
        if current is not None and current.start_ticks == identity.start_ticks:
            return None
        if not (
            _kernel_group_absent(identity.process_group)
            and _empty_group(identity)
            and _empty_group(identity)
            and _kernel_group_absent(identity.process_group)
        ):
            return None
        return StoppedOwnerProof(
            worker=identity,
            original_process_exited=True,
            process_group_empty=True,
            session_empty=True,
            coverage="original-process-and-session-group",
            observed_at=datetime.now(UTC),
        )
    except OSError, ValueError, UnicodeError:
        return None


@dataclass(slots=True)
class PeerProcess:
    identity: WorkerIdentity
    _pidfd: int = field(repr=False)

    @classmethod
    def from_socket(
        cls,
        connection: socket.socket,
        *,
        instance_id: str,
        expected_uid: int,
        advertised: WorkerIdentity | None = None,
    ) -> Self:
        descriptor = -1
        if type(expected_uid) is not int or expected_uid < 0:
            raise JobProtocolError
        try:
            pid, uid, _gid = _PEER.unpack(
                connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _PEER.size)
            )
            if uid != expected_uid or pid <= 0:
                raise JobProtocolError
            descriptor = connection.getsockopt(socket.SOL_SOCKET, _SO_PEERPIDFD)
            if type(descriptor) is not int or descriptor < 0:
                raise JobProtocolError
            os.set_inheritable(descriptor, False)  # noqa: FBT003 - positional-only OS flag
            identity = observed_identity(instance_id, pid)
            if identity.uid != uid or (advertised is not None and advertised != identity):
                raise JobProtocolError
            result = cls(identity, descriptor)
            result.check()
        except OSError, ValueError, struct.error:
            raise JobProtocolError from None
        else:
            descriptor = -1
            return result
        finally:
            if descriptor >= 0:
                os.close(descriptor)

    def check(self) -> None:
        try:
            if self._pidfd < 0 or _exited(self._pidfd):
                raise JobProtocolError
            rows = [
                line.split()[1:]
                for line in _read(Path(f"/proc/self/fdinfo/{self._pidfd}")).splitlines()
                if line.startswith(b"Pid:")
            ]
            if len(rows) != 1 or rows[0] != [str(self.identity.pid).encode()]:
                raise JobProtocolError
            if observed_identity(self.identity.instance_id, self.identity.pid) != self.identity:
                raise JobProtocolError
        except OSError, ValueError:
            raise JobProtocolError from None

    def require_companion(self, device: int, inode: int) -> None:
        """Prove this original peer holds the exact whole-file shared FLOCK lease.

        The controller separately pins the protected expected file identity. This
        observation accepts neither an advertised inode nor a socket as a lease.
        """
        if type(device) is not int or device < 0 or type(inode) is not int or inode < 1:
            raise JobProtocolError
        self.check()
        try:
            entries = list(Path(f"/proc/{self.identity.pid}/fdinfo").iterdir())
            if len(entries) > _MAX_PEER_DESCRIPTORS:
                raise JobProtocolError
            charged = 0
            matched = False
            expected = (os.major(device), os.minor(device), inode)
            for entry in entries:
                if not entry.name.isascii() or not entry.name.isdecimal():
                    raise JobProtocolError
                try:
                    body = _read(entry)
                except FileNotFoundError:
                    continue  # A transient unrelated runtime FD may already be closed.
                charged += len(body)
                if charged > _SCAN_BYTES:
                    raise JobProtocolError
                for row in body.splitlines():
                    fields = row.split()
                    if (
                        len(fields) != _LOCK_FIELDS
                        or fields[0] != b"lock:"
                        or fields[2:5] != [b"FLOCK", b"ADVISORY", b"READ"]
                        or fields[5] != str(self.identity.pid).encode()
                        or fields[7:] != [b"0", b"EOF"]
                    ):
                        continue
                    major, minor, number = fields[6].split(b":")
                    if (int(major, 16), int(minor, 16), int(number)) == expected:
                        matched = True
            self.check()
            if not matched:
                raise JobProtocolError
        except OSError, ValueError, OverflowError:
            raise JobProtocolError from None

    def retain(self) -> Self:
        self.check()
        try:
            descriptor = os.dup(self._pidfd)
            return type(self)(self.identity, descriptor)
        except OSError:
            raise JobProtocolError from None

    def wait_exit(self) -> None:
        """An unresolved observer keeps the caller's guard until its original pidfd signals."""
        if self._pidfd < 0:
            raise JobProtocolError
        poller = select.poll()
        poller.register(self._pidfd, select.POLLIN)
        if not any(events & select.POLLIN for _, events in poller.poll()):
            raise JobProtocolError

    def original_exited(self) -> bool:
        """Check only the registered process, never its descendants or outstanding effects."""
        if self._pidfd < 0:
            raise JobProtocolError
        poller = select.poll()
        poller.register(self._pidfd, select.POLLIN)
        return any(events & select.POLLIN for _, events in poller.poll(0))

    def original_group_exited(self) -> bool:
        """The original pidfd signalled and its kernel process group is absent."""
        return self.original_exited() and _kernel_group_absent(self.identity.process_group)

    def stop_proof(self) -> StoppedOwnerProof | None:
        """Original death plus two empty observations; unknown facts never pass."""
        try:
            if self._pidfd < 0:
                raise JobProtocolError
            if not _exited(self._pidfd):
                return None
            if (
                not _complete_proc_view()
                or not _kernel_group_absent(self.identity.process_group)
                or not _empty_group(self.identity)
                or not _empty_group(self.identity)
                or not _kernel_group_absent(self.identity.process_group)
            ):
                return None
            return StoppedOwnerProof(
                worker=self.identity,
                original_process_exited=True,
                process_group_empty=True,
                session_empty=True,
                coverage="original-process-and-session-group",
                observed_at=datetime.now(UTC),
            )
        except OSError, ValueError:
            raise JobProtocolError from None

    def close(self) -> None:
        if self._pidfd >= 0:
            descriptor, self._pidfd = self._pidfd, -1
            os.close(descriptor)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
