"""Direct one-use children of the fixed native role tree. No ambient process launcher."""

from __future__ import annotations

import os
import signal
import socket
import struct
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

from hfcache.job_protocol import JobProtocolError, WorkerIdentity

_FIRST_CHANNEL = 3
_MAX_SLOTS = 16
_PEERCRED = struct.Struct("3i")


def require_phase_channel(channel: socket.socket, creator: int) -> None:
    if (
        channel.family != socket.AF_UNIX
        or channel.type != socket.SOCK_STREAM
        or _PEERCRED.unpack(
            channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _PEERCRED.size)
        )
        != (creator, os.geteuid(), os.getegid())
    ):
        raise JobProtocolError


def inherited_channels(args: Sequence[str]) -> dict[str, tuple[int, int, int, int]]:
    channels: dict[str, tuple[int, int, int, int]] = {}
    for value in args:
        phase, pid, device, inode, descriptor = value.split(":")
        if phase in channels or phase not in {"transfer", "hash", "verify"}:
            raise JobProtocolError
        channels[phase] = int(pid), int(device), int(inode), int(descriptor)
    if any(
        pid <= 1 or min(device, inode) <= 0 or fd < _FIRST_CHANNEL
        for pid, device, inode, fd in channels.values()
    ) or len({fd for _, _, _, fd in channels.values()}) != len(channels):
        raise JobProtocolError
    return channels


class DirectChild:
    """Retain the actual original pidfd and reap only this process's own direct child."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self._pidfd = os.pidfd_open(pid)
        try:
            stamp = os.fstat(self._pidfd)
            self.pidfs = stamp.st_dev, stamp.st_ino
            # waitid also requires that this PID is the caller's own child.
            os.waitid(os.P_PIDFD, self._pidfd, os.WNOWAIT | os.WNOHANG | os.WEXITED)
        except BaseException:
            os.close(self._pidfd)
            raise

    def poll(self) -> int | None:
        if self.returncode is None:
            waited, status = os.waitpid(self.pid, os.WNOHANG)
            if waited:
                self.returncode = os.waitstatus_to_exitcode(status)
        return self.returncode

    def terminate(self) -> None:
        if self.poll() is None:
            signal.pidfd_send_signal(self._pidfd, signal.SIGTERM)

    def wait(self) -> int:
        if self.returncode is None:
            _, status = os.waitpid(self.pid, 0)
            self.returncode = os.waitstatus_to_exitcode(status)
        return self.returncode

    def close(self) -> None:
        try:
            self.terminate()
            self.wait()
        finally:
            os.close(self._pidfd)


def supervisor_children(count: int) -> list[DirectChild]:
    pid = os.getpid()
    numbers = (Path("/proc/self/task") / str(pid) / "children").read_text().split()
    if not 1 <= count <= _MAX_SLOTS or len(numbers) != count:
        raise JobProtocolError
    return [DirectChild(int(number)) for number in numbers]


class PhaseChildren:
    def __init__(self, role: str, channels: dict[str, tuple[int, int, int, int]]) -> None:
        expected = {"transfer", "hash"} if role == "writer" else {"verify"}
        if set(channels) != expected or len({pid for pid, _, _, _ in channels.values()}) != len(
            expected
        ):
            raise JobProtocolError
        self._available: dict[str, tuple[DirectChild, socket.socket]] = {}
        self._children: list[DirectChild] = []
        try:
            for phase, (pid, device, inode, fd) in channels.items():
                channel = socket.socket(fileno=fd)
                try:
                    require_phase_channel(channel, os.getpid())
                except BaseException:
                    channel.close()
                    raise
                child = DirectChild(pid)
                self._children.append(child)
                if child.pidfs != (device, inode):
                    channel.close()
                    raise JobProtocolError  # noqa: TRY301 - partial cohort closes
                channel.set_inheritable(False)
                self._available[phase] = child, channel
        except BaseException:
            self.close()
            raise

    def take(self, phase: str) -> tuple[DirectChild, socket.socket, WorkerIdentity]:
        from hfcache.job_ipc import receive_message  # noqa: PLC0415
        from hfcache.job_protocol import decode_message  # noqa: PLC0415

        try:
            child, channel = self._available.pop(phase)
        except KeyError:
            raise JobProtocolError from None
        try:
            who = decode_message(
                WorkerIdentity, receive_message(channel, deadline=time.monotonic() + 5)
            )
            if who.pid != child.pid or who.uid != os.geteuid() or child.poll() is not None:
                raise JobProtocolError  # noqa: TRY301 - close the consumed channel on failure
        except BaseException:
            channel.close()
            raise
        else:
            return child, channel, who

    def close(self) -> None:
        for _, channel in self._available.values():
            channel.close()
        self._available.clear()
        for child in self._children:
            child.close()
        self._children.clear()
