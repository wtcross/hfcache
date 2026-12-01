"""Restrict one commissioned read/stream helper before its first byte (decision 184).

The launcher supplies the original passive pins, empty stdio and an exact
descriptor inventory. The helper receives no pathname write rights, new
connections, further children or unlockable archive descriptions.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import os
import socket
import stat
import struct
from pathlib import Path
from typing import TYPE_CHECKING

# ruff: noqa: SLF001 -- shared Linux ABI structures are intentionally internal.
from hfcache import storage_provider_sandbox as linux
from hfcache.job_protocol import JobProtocolError

if TYPE_CHECKING:
    from collections.abc import Collection

# Linux x86-64 ABI. Single-threaded Python, regular-file reads, directory
# enumeration, memory management, clocks, and already-connected socket IO.
# In particular do not allow open-file-description locks, fcntl mutation,
# exec, clone, io_uring, ancillary messages, ptrace, namespaces or chmod.
_READ_SYSCALLS = (
    0,
    1,
    2,
    3,
    4,
    5,
    6,
    7,
    8,
    9,
    10,
    11,
    12,
    13,
    14,
    15,
    17,
    19,
    20,
    21,
    23,
    24,
    25,
    28,
    35,
    39,
    44,
    45,
    60,
    63,
    78,
    79,
    89,
    96,
    97,
    98,
    99,
    102,
    104,
    107,
    108,
    110,
    118,
    120,
    121,
    131,
    137,
    138,
    186,
    201,
    202,
    204,
    217,
    218,
    228,
    229,
    230,
    231,
    257,
    262,
    267,
    269,
    270,
    271,
    273,
    281,
    309,
    318,
    332,
    334,
    439,
    441,
    449,
)


def _enforced(result: int) -> None:
    if result < 0:
        raise OSError(ctypes.get_errno(), "scoped helper confinement unavailable")


def _inventory(allowed: Collection[int]) -> None:
    if len(tuple(Path("/proc/self/task").iterdir())) != 1 or any(fd in {0, 1, 2} for fd in allowed):
        raise JobProtocolError
    executable = Path("/proc/self/exe").stat()
    expected = set(allowed)
    for entry in Path("/proc/self/fd").iterdir():
        fd = int(entry.name)
        try:
            st = os.fstat(fd)
        except OSError as err:
            if err.errno == errno.EBADF:  # /proc iteration's own directory descriptor
                continue
            raise
        if fd in expected:
            expected.remove(fd)
            continue
        if fd in {0, 1, 2} and stat.S_ISCHR(st.st_mode) and st.st_rdev == os.makedev(1, 3):
            continue
        mode = fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE
        if mode == os.O_RDONLY and (
            (st.st_dev, st.st_ino) == (executable.st_dev, executable.st_ino)
            or (stat.S_ISCHR(st.st_mode) and st.st_rdev == os.makedev(1, 9))
        ):
            continue
        raise JobProtocolError
    if expected:
        raise JobProtocolError


def require_socket(channel: socket.socket) -> None:
    if (
        channel.family != socket.AF_UNIX
        or channel.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_SEQPACKET
    ):
        raise JobProtocolError
    channel.getpeername()


def confine_helper(
    channels: tuple[socket.socket, ...],
    *,
    tree_fd: int | None = None,
    payload_fd: int | None = None,
) -> None:
    """Apply fail-closed Landlock and seccomp to a dedicated original process."""
    for channel in channels:
        require_socket(channel)
    fds = [s.fileno() for s in channels]
    for fd, directory in ((tree_fd, True), (payload_fd, False)):
        if fd is not None:
            st = os.fstat(fd)
            if fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY or not (
                stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)
            ):
                raise JobProtocolError
            fds.append(fd)
    if len(fds) != len(set(fds)):
        raise JobProtocolError
    _inventory(fds)
    linux.supported_abi()
    lib = linux._library()
    rules = linux._Ruleset(linux._HANDLED_FS, linux._HANDLED_NET, linux._SCOPED)
    rs = lib.syscall(
        ctypes.c_long(linux._CREATE_RULESET), ctypes.byref(rules), ctypes.sizeof(rules), 0
    )
    _enforced(rs)
    try:
        if tree_fd is not None:
            rule = ctypes.create_string_buffer(struct.pack("=Qi", linux._READ, tree_fd))
            _enforced(
                lib.syscall(
                    ctypes.c_long(linux._ADD_RULE), rs, linux._PATH_BENEATH, ctypes.byref(rule), 0
                )
            )
        _enforced(lib.prctl(38, 1, 0, 0, 0))
        _enforced(lib.syscall(ctypes.c_long(linux._RESTRICT_SELF), rs, 0))
    finally:
        os.close(rs)

    allow, deny = 0x7FFF0000, 0x00050000 | errno.EPERM
    ins = [
        (0x20, 0, 0, 4),
        (0x15, 1, 0, 0xC000003E),
        (0x06, 0, 0, 0x80000000),
        (0x20, 0, 0, 0),
        (0x35, 0, 1, 0x40000000),
        (0x06, 0, 0, 0x80000000),
    ]
    for nr in _READ_SYSCALLS:
        ins.extend(((0x15, 0, 1, nr), (0x06, 0, 0, allow)))
    ins.append((0x06, 0, 0, deny))
    filters = (linux._Filter * len(ins))(*(linux._Filter(*row) for row in ins))
    program = linux._Program(len(ins), filters)
    _enforced(lib.syscall(ctypes.c_long(317), 1, 1, ctypes.byref(program)))
