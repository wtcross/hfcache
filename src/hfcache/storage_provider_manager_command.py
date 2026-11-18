"""INV026 actual fixed manager CLI lifetime; no manager-job cancellation/stop grant.

Python3.12/stdlib parent code. Every native allocation and actual child is retained
before fallible metadata. An opaque Popen constructor or descriptor uncertainty
holds the real owner. A deadline cannot join a blocked child or imply NFS stopped.
"""

# The fixed adapter and command share one private ownership implementation.
# ruff: noqa: SLF001

from __future__ import annotations

import os
import select
import signal
import subprocess
import time
from contextlib import suppress
from typing import TYPE_CHECKING

from hfcache.storage_provider_descriptors import DescriptorCustody, descriptors_known
from hfcache.storage_provider_manager import (
    _ENVIRONMENT,
    MAX_MANAGER_OUTPUT,
    MAX_RETAINED_JOBS,
    ManagerAdapterError,
    SystemManagerMountAdapter,
    _need,
)
from hfcache.storage_provider_program import _capture_known

if TYPE_CHECKING:
    from collections.abc import Iterable

_POPEN = subprocess.Popen
_GRACE_SECONDS = 0.2
_MAX_PROC_BYTES = 16384
_START_FIELD = 19


class ManagerCommandCustodyError(ManagerAdapterError):
    """Fixed error with the actual retained command, never a replay/stop token."""

    def __init__(self, owner: _ManagerCommand, reason: str) -> None:
        self.owner = owner
        super().__init__(reason)


def _commands_known(adapter: SystemManagerMountAdapter) -> None:
    _need(type(adapter) is SystemManagerMountAdapter, "unapproved-scope")
    _need(os.getpid() == adapter._pid, "drain-expired")
    descriptors_known()
    _capture_known()
    for key, command in tuple(adapter._commands.items()):
        _need(type(command) is _ManagerCommand, "cli-custody-unknown")
        _need(
            command.adapter is adapter and command.key is adapter._command_key,
            "cli-custody-unknown",
        )
        _need(command.sequence == key, "cli-custody-unknown")
        command.custody.require_known()


def _exited(pidfd: int) -> bool:
    poller = select.poll()
    poller.register(pidfd, select.POLLIN | select.POLLERR | select.POLLHUP)
    return bool(poller.poll(0))


class _ManagerCommand:
    """One original process/pidfd and finite raw controls; no PID fallback."""

    def __init__(
        self,
        adapter: SystemManagerMountAdapter,
        argv: tuple[str, ...],
        sequence: int,
        *,
        key: object,
    ) -> None:
        _need(key is adapter._command_key, "unapproved-scope")
        self.adapter, self.argv, self.key, self.sequence = adapter, argv, key, sequence
        self.pid, self.birth = os.getpid(), 0
        self.process: subprocess.Popen[bytes] | None = None
        self.custody = DescriptorCustody(self)
        self.pidfd = self.stdout_fd = self.stderr_fd = -1
        self.child_ends: list[int] = []
        self.stdout, self.stderr = bytearray(), bytearray()
        self.stdout_eof = self.stderr_eof = self.joined = self.closed = False
        self.failure: str | None = None

    def known(self) -> None:
        _need(os.getpid() == self.pid == self.adapter._pid, "drain-expired")
        _need(self.adapter._commands.get(self.sequence) is self, "cli-custody-unknown")
        self.custody.require_known()
        _capture_known()

    def _proc(self, path: str) -> bytes:
        self.known()
        process = self.process
        _need(process is not None, "cli-custody-unknown")
        if process is None:
            raise ManagerCommandCustodyError(self, "cli-custody-unknown")
        _need(
            path in {f"/proc/{process.pid}/stat", f"/proc/self/fdinfo/{self.pidfd}"},
            "unapproved-scope",
        )
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except BaseException:
            self.custody.opaque()
            raise
        self.custody.adopt(descriptor)
        try:
            self.custody._role(descriptor, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            return self.custody.read(descriptor, _MAX_PROC_BYTES)
        finally:
            self.custody.close(descriptor)

    def start(self) -> None:
        self.known()
        self.stdout_fd, output = self.custody.pipe()
        self.child_ends.append(output)
        self.stderr_fd, errors = self.custody.pipe()
        self.child_ends.append(errors)
        for descriptor in self.child_ends:
            self.custody.blocking(descriptor, value=True)
        try:
            self.process = subprocess.Popen(  # noqa: S603 - unchanged fixed adapter argv only
                self.argv,
                shell=False,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=errors,
                env=dict(_ENVIRONMENT),
                cwd="/",
                close_fds=True,
            )
        except BaseException:
            self.custody.opaque()  # Constructor may have forked without returning a process.
            raise
        process = self.process
        if type(process) is not _POPEN:
            self.custody.opaque()
            raise ManagerCommandCustodyError(self, "cli-custody-unknown")
        self.adapter._retained_cli[process.pid] = process
        self.pidfd = self.custody.pidfd_open(process.pid)
        self.custody.prove(self.pidfd)
        try:
            rows = self._proc(f"/proc/self/fdinfo/{self.pidfd}").splitlines()
            _need(
                [line for line in rows if line.startswith(b"Pid:\t")]
                == [f"Pid:\t{process.pid}".encode()],
                "cli-custody-unknown",
            )
            raw = self._proc(f"/proc/{process.pid}/stat")
            _need(raw.startswith(f"{process.pid} (".encode()), "cli-custody-unknown")
            fields = raw.rpartition(b") ")[2].split()
            _need(
                len(fields) > _START_FIELD and fields[_START_FIELD].isdigit(), "cli-custody-unknown"
            )
            self.birth = int(fields[_START_FIELD])
            _need(self.birth > 0, "cli-custody-unknown")
        except BaseException:
            self.custody.opaque()
            raise
        self.custody.prove(self.pidfd)
        self.custody.close_many(tuple(self.child_ends))
        self.child_ends.clear()

    def request_stop(self) -> None:
        """Known native pidfd only, even under a different held slot; no stop proof."""
        _need(os.getpid() == self.pid == self.adapter._pid, "drain-expired")
        _need(not self.closed, "cli-custody-unknown")
        if self.joined:
            return  # Leader already joined; missing descendant EOF remains held.
        if self.pidfd >= 0:
            self.custody.prove(self.pidfd)
            try:
                signal.pidfd_send_signal(self.pidfd, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except BaseException:
                self.custody.quarantine(self.pidfd)
                raise
            self.custody.prove(self.pidfd)

    def close_child_ends(self) -> None:
        self.custody.close_many(tuple(self.child_ends))
        self.child_ends.clear()

    def observe(self) -> bool:
        self.known()
        process = self.process
        if process is None or self.pidfd < 0 or self.birth <= 0:
            return False
        self.custody.prove(self.pidfd)
        for descriptor, body, other, field in (
            (self.stdout_fd, self.stdout, self.stderr, "stdout_eof"),
            (self.stderr_fd, self.stderr, self.stdout, "stderr_eof"),
        ):
            ended, overflow = self.custody.drain(descriptor, body, MAX_MANAGER_OUTPUT - len(other))
            setattr(self, field, ended)
            if overflow:
                self.failure = "manager-output"
        try:
            if process.poll() is None:
                return False
            _need(process.wait(timeout=0) == process.returncode, "cli-custody-unknown")
            self.custody.prove(self.pidfd)
            _need(_exited(self.pidfd), "cli-custody-unknown")
            self.custody.prove(self.pidfd)
        except BaseException:
            self.custody.opaque()  # Unknown wait/status is not a healthy metadata hold.
            raise
        self.joined = True
        if not (self.stdout_eof and self.stderr_eof):
            return False
        try:
            self.close_child_ends()
            self.custody.close_many((self.stdout_fd, self.stderr_fd, self.pidfd))
            self.custody.require_known()
            self.stdout_fd = self.stderr_fd = self.pidfd = -1
            self.closed = True
            if self.adapter._retained_cli.get(process.pid) is process:
                del self.adapter._retained_cli[process.pid]
            del self.adapter._commands[self.sequence]
        except BaseException:
            self.custody.opaque()  # Partial retirement is retained, never retried as healthy.
            raise
        return True

    def wait_tick(self, maximum: float) -> None:
        self.known()
        poller = select.poll()
        descriptors: Iterable[int] = (
            self.stdout_fd if not self.stdout_eof else -1,
            self.stderr_fd if not self.stderr_eof else -1,
            self.pidfd if not self.joined else -1,
        )
        pending = tuple(descriptor for descriptor in descriptors if descriptor >= 0)
        for descriptor in pending:
            self.custody.prove(descriptor)
            poller.register(descriptor, select.POLLIN | select.POLLERR | select.POLLHUP)
        try:
            poller.poll(max(0, min(20, int(maximum * 1000))))
        except BaseException:
            for descriptor in pending:
                self.custody.quarantine(descriptor)
            raise


def _reap_commands(adapter: SystemManagerMountAdapter) -> None:
    _commands_known(adapter)
    for command in tuple(adapter._commands.values()):
        command.observe()


def _run_command(
    adapter: SystemManagerMountAdapter, argv: tuple[str, ...], timeout: float
) -> subprocess.CompletedProcess[bytes]:
    _commands_known(adapter)
    _need(len(adapter._retained_cli) < MAX_RETAINED_JOBS, "unresolved-scope")
    _reap_commands(adapter)
    _need(not adapter._commands, "cli-unjoined")
    timeout = adapter._deadline(timeout)
    _need(
        type(adapter._command_next) is int and 0 <= adapter._command_next < 2**63 - 1,
        "unresolved-scope",
    )
    adapter._command_next += 1
    command = _ManagerCommand(adapter, argv, adapter._command_next, key=adapter._command_key)
    adapter._commands[command.sequence] = command  # Before pipes, opens or Popen.
    deadline = time.monotonic() + timeout
    try:
        command.start()
        while True:
            completed = command.observe()
            if command.failure is not None:
                raise ManagerCommandCustodyError(command, command.failure)  # noqa: TRY301 - retained failure boundary
            if completed:
                process = command.process
                _need(
                    process is not None and type(process.returncode) is int, "cli-custody-unknown"
                )
                if process is None:
                    raise ManagerCommandCustodyError(command, "cli-custody-unknown")  # noqa: TRY301 - no fake process
                return subprocess.CompletedProcess(
                    argv, process.returncode, bytes(command.stdout), bytes(command.stderr)
                )
            remaining = deadline - time.monotonic()
            _need(remaining > 0, "cli-timeout")
            command.wait_tick(remaining)
    except BaseException as exc:  # noqa: BLE001 - retain actual partial process/allocation owner
        reason = exc.reason if isinstance(exc, ManagerAdapterError) else "manager-unavailable"
        command.failure = command.failure or reason
        # Requests/observations are bounded, not evidence that a deadline killed
        # an uninterruptible CLI or cancelled its submitted manager job.
        with suppress(OSError, ValueError):
            command.request_stop()
        with suppress(OSError, ValueError):
            command.close_child_ends()
        if not command.closed:
            until = time.monotonic() + _GRACE_SECONDS
            try:
                while time.monotonic() < until and not command.observe():
                    command.wait_tick(until - time.monotonic())
            except (OSError, ValueError):
                pass  # Actual unknown owner stays registered, never reopened or retried.
        raise ManagerCommandCustodyError(command, reason) from None
