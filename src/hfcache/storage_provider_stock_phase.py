"""Fresh stock manager observations independently joined to kernel projection pins (ADR 177)."""

from __future__ import annotations

import errno
import fcntl
import hashlib
import os
import stat
import time
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_rootless_phase import PhaseBinding, live_pidfd, validate_kernel
from hfcache.storage_provider_stock_wire import (
    SQL,
    STARTUP,
    StockChannel,
    StockRegistrationError,
    encode,
    require,
)
from hfcache.storage_provider_transport import ProtectedProviderPeer, _read_proc, _stamp

if TYPE_CHECKING:
    from hfcache.host_protocol import RootlessCustodyLaunch
    from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
    from hfcache.storage_provider_rootless_enrollment import _ManagerPins

_PARENT = Path("/run/hfcache-storage-provider/api")
_LIMIT = 128
_MOUNT_ID_FIELDS = 2


class ProjectionFlagsDeniedError(StockRegistrationError):
    """Only the first authenticated observation's local mount-flag read was denied."""


def _mount_id(fd: int) -> int:
    raw = _read_proc(Path(f"/proc/self/fdinfo/{fd}"), 4096)
    rows = [line.split() for line in raw.splitlines() if line.startswith(b"mnt_id:")]
    require(len(rows) == 1 and len(rows[0]) == _MOUNT_ID_FIELDS and rows[0][1].isdigit())
    return int(rows[0][1])


class StockPhaseChannel:
    """The root broker compares live received O_PATH objects to its own listener each time."""

    def __init__(
        self,
        channel: StockChannel,
        binding: PhaseBinding,
        expected: ProtectedProviderPeer,
        witness: dict,
    ) -> None:
        require(type(channel) is StockChannel and channel.role == "manager")
        binding.scope(expected)
        self.channel, self.binding, self.expected, self.witness = (
            channel,
            binding,
            expected,
            witness,
        )
        self.owner = os.getpid()
        self.count = 0
        self.stage = "fresh"
        self.deadline: float | None = None

    def require_enrollment(
        self,
        bootstrap: ProtectedProviderBootstrap,
        expected: ProtectedProviderPeer,
        launch: RootlessCustodyLaunch,
        held: _ManagerPins,
        policy: bytes,
    ) -> None:
        b = self.binding
        view = bootstrap._registration_view  # noqa: SLF001 - stock-only closed bootstrap
        if view is None:
            raise StockRegistrationError
        require(not launch.disposable and self.expected is expected and self.stage == "fresh")
        require(bootstrap._file.path == Path("/etc/hfcache/storage-provider/bootstrap.json"))  # noqa: SLF001 - exact stock protected capture
        require(self.owner == b.broker_pid == launch.broker.pid == os.getpid())
        require(
            b.broker_start == launch.broker.start_ticks
            and b.broker_invocation == os.environ.get("INVOCATION_ID")
        )
        require(b.boot == bootstrap.settings.boot_id and b.attempt == launch.attempt_id.hex())
        require(b.epoch == hashlib.sha256(bootstrap.admission_epoch()).hexdigest())
        require(
            b.grant_sha256 == hashlib.sha256(policy).hexdigest()
            and b.expires_boottime_ns == held.expires
        )
        require(held.api_pid == expected.pid and b.host_mount_namespace == held.namespaces[1][:2])
        for supplied, original in (
            (held.inputs.host_pidns_fd, view.pid),
            (held.inputs.host_mountns_fd, view.mnt),
        ):
            require(os.path.samestat(os.fstat(supplied), os.fstat(original)))
        require(b.host_projection == str(_PARENT))
        require(b.original_locks == ((str(STARTUP), held.locks[0]), (str(SQL), held.locks[1])))
        self.channel.peer.check()

    def observe(
        self, *, phase: str, api_pidfd: int, endpoint: tuple[int, ...], deadline: float
    ) -> dict:
        require(self.owner == os.getpid() and time.monotonic() < deadline)
        require(time.clock_gettime_ns(time.CLOCK_BOOTTIME) < self.binding.expires_boottime_ns)
        allowed = {
            "fresh": {"before-intake"},
            "open": {"recheck-peer", "recheck-lock-names", "after-intake"},
            "closed": {"recheck-peer", "recheck-lock-names"},
        }
        require(phase in allowed.get(self.stage, set()) and self.count < _LIMIT)
        require(self.deadline is None or self.deadline == deadline)
        self.deadline = deadline
        self.count += 1
        previous, self.stage = self.stage, "failed"
        request = {
            "kind": "observe",
            "attempt": self.binding.attempt,
            "phase": phase,
            "nonce": os.urandom(16).hex(),
            "epoch": self.binding.epoch,
            "endpoint": list(endpoint),
            "peer_pidfd": live_pidfd(api_pidfd, self.expected.pid),
            "deadline_monotonic_ns": int(deadline * 1_000_000_000),
        }
        self.channel.send(request, deadline=deadline)
        response, originals = self.channel.receive(rights=2, deadline=deadline)
        with ExitStack() as custody:
            for fd in originals:
                custody.callback(os.close, fd)
            require(
                set(response) == {"kind", "request", "kernel"} and response["kind"] == "observed"
            )
            require(encode(response["request"]) == encode(request))
            require(encode(response["kernel"]["witness"]) == encode(self.witness))
            facts = response["kernel"]
            validate_kernel(facts, self.expected, self.binding, endpoint, stock=True)
            self._projection_names(originals, facts["projection"], endpoint)
            denied = None
            for fd in originals:
                try:
                    flags = os.fstatvfs(fd).f_flag
                except PermissionError as error:
                    if phase != "before-intake" or error.errno != errno.EACCES:
                        raise
                    denied = error
                else:
                    require(flags & os.ST_RDONLY)
            require(live_pidfd(api_pidfd, self.expected.pid) == request["peer_pidfd"])
            require(
                time.monotonic() < deadline
                and time.clock_gettime_ns(time.CLOCK_BOOTTIME) < self.binding.expires_boottime_ns
            )
        if denied is not None:
            # Both pins closed cleanly. Intake still fails; only a witnessed refusal can follow.
            raise ProjectionFlagsDeniedError from denied
        self.stage = {"before-intake": "open", "after-intake": "closed"}.get(phase, previous)
        return facts

    def _projection_names(
        self, originals: tuple[int, ...], projection: dict, endpoint: tuple[int, ...]
    ) -> None:
        directory_fd, socket_fd = originals
        for fd in originals:
            require(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_PATH)
            require(_mount_id(fd) == projection["container_id"])
        actual_dir, actual_socket = os.fstat(directory_fd), os.fstat(socket_fd)
        host = _PARENT.lstat()
        require(stat.S_ISDIR(actual_dir.st_mode) and os.path.samestat(actual_dir, host))
        require([host.st_dev, host.st_ino] == projection["directory"])
        require(stat.S_IMODE(host.st_mode) == projection["directory_mode"])
        require(
            stat.S_ISSOCK(actual_socket.st_mode)
            and (*_stamp(actual_socket), actual_socket.st_ctime_ns) == endpoint
        )
        named = os.stat("owner-registration.sock", dir_fd=directory_fd, follow_symlinks=False)
        require(
            os.path.samestat(named, actual_socket)
            and named.st_ctime_ns == actual_socket.st_ctime_ns
        )
        host_socket = (_PARENT / "owner-registration.sock").lstat()
        require(
            os.path.samestat(host_socket, named) and host_socket.st_ctime_ns == named.st_ctime_ns
        )
