"""Kernel-authenticated original endpoints for the restricted native issuer (INV-025/026)."""

from __future__ import annotations

import ctypes
import os
import select
import socket
import struct
from contextlib import contextmanager
from typing import TYPE_CHECKING, Literal

from pydantic import Field

from hfcache.job_contract import JobModel
from hfcache.job_effect_protocol import WorkerEffectLeaf  # noqa: TC001 - Pydantic frame
from hfcache.job_protocol import JobProtocolError, ProcessIdentity
from hfcache.job_target import AttemptTarget  # noqa: TC001 - Pydantic frame
from hfcache.models import ArchiveIdField, RunIdField, Sha256  # noqa: TC001

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_PIDFS_MAGIC = 0x50494446
_CREDENTIALS = struct.Struct("3i")


class PidfsObject(JobModel):
    device: int = Field(strict=True, gt=0)
    inode: int = Field(strict=True, gt=0, lt=2**64)


class WitnessProcess(JobModel):
    process: ProcessIdentity
    pidfs: PidfsObject
    cgroup: str = Field(min_length=2, max_length=4096)
    cgroup_device: int = Field(strict=True, gt=0)
    cgroup_inode: int = Field(strict=True, gt=0)


class ActivationWitness(JobModel):
    observer: WitnessProcess
    issuer: WitnessProcess
    holder_pidfs: PidfsObject
    holder_cgroup: str = Field(min_length=2, max_length=4096)
    socket_name: str = Field(min_length=2, max_length=4096)
    socket_device: int = Field(strict=True, gt=0)
    socket_inode: int = Field(strict=True, gt=0)


class WitnessRequest(JobModel):
    schema_version: Literal[1]
    action: Literal["observe_activation"]
    boot_id: ArchiveIdField
    execution_id: RunIdField
    selection_digest: Sha256
    activation_digest: Sha256
    inhibitor_digest: Sha256
    inventory_digest: Sha256
    target: AttemptTarget | None
    challenge: RunIdField
    issuer: ProcessIdentity
    stopped_leaf: WorkerEffectLeaf | None = None


class WitnessReply(JobModel):
    schema_version: Literal[1]
    request: WitnessRequest
    observer: ProcessIdentity
    holder: ProcessIdentity
    host_mount_digest: Sha256


def pidfs_identity(fd: int) -> PidfsObject:
    # Linux struct statfs starts with f_type. Reserve room for the full native structure.
    storage = (ctypes.c_long * 64)()
    library = ctypes.CDLL(None, use_errno=True)
    if library.fstatfs(fd, ctypes.byref(storage)) != 0 or storage[0] != _PIDFS_MAGIC:
        raise JobProtocolError
    info = os.fstat(fd)
    return PidfsObject(device=info.st_dev, inode=info.st_ino)


def observe_pidfs(pid: int) -> PidfsObject:
    descriptor = os.pidfd_open(pid)
    try:
        result = pidfs_identity(descriptor)
        poll = select.poll()
        poll.register(descriptor, select.POLLIN)
        if poll.poll(0):
            raise JobProtocolError
        return result
    finally:
        os.close(descriptor)


@contextmanager
def original_pidfs(
    who: ProcessIdentity, expected: PidfsObject, channel: socket.socket | None = None
) -> Iterator[Callable[[], None]]:
    if channel is None:
        descriptor = os.pidfd_open(who.pid)
    else:
        pid, uid, _gid = _CREDENTIALS.unpack(
            channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _CREDENTIALS.size)
        )
        if (pid, uid) != (who.pid, who.uid):
            raise JobProtocolError
        descriptor = channel.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERPIDFD", 77))
    try:
        poll = select.poll()
        poll.register(descriptor, select.POLLIN)

        def current() -> None:
            if poll.poll(0) or pidfs_identity(descriptor) != expected:
                raise JobProtocolError

        current()
        yield current
        current()
    finally:
        os.close(descriptor)
