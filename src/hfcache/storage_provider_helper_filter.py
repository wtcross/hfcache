"""Fixed syscall-worker restrictions and original-OFD pin protection (INV-026/180).

Python3.12 stdlib TCB. This primitive only restricts the current process. A
separately approved captured program must supply the exact effect, descriptors,
privileges and paths. No program, mount, credential or stopped authority follows.
No exec, fork, thread, new socket or namespace fallback is permitted.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import os
import platform
import stat
from typing import Literal

_MAX_FD = 1048575
_MIN_CONTROL_FD = 3
_MAX_WRITERS = 4
_MAX_JUMP = 256
_MAX_INSTRUCTIONS = 4096
_ARCH = 0xC000003E
_X32 = 0x40000000
_KILL = 0x80000000
_ALLOW = 0x7FFF0000
_DENY = 0x00050000 | errno.EPERM
_LOAD, _EQUAL, _BITS, _RETURN = 0x20, 0x15, 0x45, 0x06
_MOUNT_FLAGS = 2 | 4 | 8  # MS_NOSUID | MS_NODEV | MS_NOEXEC; no bind/remount/propagation.
_UNMOUNT_FLAGS = 8  # UMOUNT_NOFOLLOW; no force/lazy/expire mode.
_WRITE_OPEN = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC | 0x400000
# x86_64 ordinary readonly/memory/runtime surface. Effect calls, descriptor
# mutation, writes and readonly opens have separate checked cases below.
# Unknown syscalls, including all process creation, exec, networking, io_uring,
# namespace/identity/capability changes and flock, stay denied.
_READ_RUNTIME = (
    0,
    4,
    5,
    6,
    7,
    8,
    10,
    11,
    12,
    13,
    14,
    15,
    17,
    19,
    21,
    23,
    24,
    25,
    35,
    39,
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
    111,
    115,
    125,
    131,
    137,
    138,
    158,
    186,
    201,
    202,
    204,
    213,
    217,
    218,
    228,
    230,
    231,
    232,
    233,
    262,
    267,
    269,
    270,
    271,
    273,
    281,
    290,
    291,
    293,
    318,
    324,
    332,
    334,
)
type _Instruction = tuple[int, int, int, int]


class ProviderHelperFilterError(ValueError):
    """Fixed private refusal; partial restriction never enables an effect."""


def _need(value: object) -> None:
    if not value:
        raise ProviderHelperFilterError


class _Filter(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_ushort),
        ("jt", ctypes.c_ubyte),
        ("jf", ctypes.c_ubyte),
        ("k", ctypes.c_uint32),
    ]


class _Program(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("filters", ctypes.POINTER(_Filter))]


def _fd(value: object) -> None:
    _need(type(value) is int and 0 <= value <= _MAX_FD)


def _only(offset: int, values: tuple[int, ...]) -> list[_Instruction]:
    result = [(_LOAD, 0, 0, offset)]
    for value in values:
        result.extend([(_EQUAL, 0, 1, value), (_RETURN, 0, 0, _ALLOW)])
    result.append((_RETURN, 0, 0, _DENY))
    return result


def _except_pin(offset: int, pin: int, selected: int | None = None) -> list[_Instruction]:
    pins = (pin,) if selected is None else (pin, selected)
    result = [(_LOAD, 0, 0, offset)]
    for descriptor in pins:
        result.extend([(_EQUAL, 0, 1, descriptor), (_RETURN, 0, 0, _DENY)])
    result.append((_RETURN, 0, 0, _ALLOW))
    return result


def _readonly_open(offset: int) -> list[_Instruction]:
    return [
        (_LOAD, 0, 0, offset),
        (_BITS, 0, 1, _WRITE_OPEN),
        (_RETURN, 0, 0, _DENY),
        (_RETURN, 0, 0, _ALLOW),
    ]


def _instructions(
    pin: int, writers: tuple[int, ...], effect: str, selected_pin: int | None = None
) -> tuple[_Instruction, ...]:
    _fd(pin)
    _need(pin >= _MIN_CONTROL_FD and type(writers) is tuple and 0 < len(writers) <= _MAX_WRITERS)
    pins = (pin,)
    if selected_pin is not None:
        _fd(selected_pin)
        _need(selected_pin >= _MIN_CONTROL_FD and selected_pin != pin and effect != "prepare")
        pins += (selected_pin,)
    for descriptor in writers:
        _fd(descriptor)
        _need(descriptor > 0 and descriptor not in pins)
    _need(
        writers == tuple(sorted(set(writers)))
        and type(effect) is str
        and effect in {"mount", "unmount", "prepare"}
    )
    result: list[_Instruction] = [
        (_LOAD, 0, 0, 4),
        (_EQUAL, 1, 0, _ARCH),
        (_RETURN, 0, 0, _KILL),
        (_LOAD, 0, 0, 0),
        (0x35, 0, 1, _X32),
        (_RETURN, 0, 0, _KILL),
    ]

    def case(number: int, body: list[_Instruction]) -> None:
        _need(0 < len(body) < _MAX_JUMP)
        result.append((_EQUAL, 0, len(body), number))
        result.extend(body)

    for number in _READ_RUNTIME:
        case(number, [(_RETURN, 0, 0, _ALLOW)])
    for number in (1, 20):  # write/writev only to explicitly sealed output pipes.
        case(number, _only(16, writers))
    case(2, _readonly_open(24))  # open flags, args[1].
    case(257, _readonly_open(32))  # openat flags, args[2]; openat2 remains denied.
    case(3, _except_pin(16, pin, selected_pin))
    # No post-filter descriptor duplication: a writable pin alias must never
    # replace an approved output pipe. Readonly fcntl queries remain sufficient.
    case(72, _only(24, (fcntl.F_GETFD, fcntl.F_GETFL)))
    case(
        9,
        [  # Deny shared mappings, including writable inherited-file aliases.
            (_LOAD, 0, 0, 40),
            (_BITS, 0, 1, 1),
            (_RETURN, 0, 0, _DENY),
            (_RETURN, 0, 0, _ALLOW),
        ],
    )
    case(157, _only(16, (3, 21, 39)))  # Only GET_DUMPABLE/GET_SECCOMP/GET_NO_NEW_PRIVS.
    # Only benign per-process runtime advice. In particular CAP_SYS_ADMIN must
    # never make HWPOISON/SOFT_OFFLINE or backing-file REMOVE available.
    case(28, _only(32, (0, 1, 2, 3, 4, 8, 14, 15, 16, 17)))
    if effect == "mount":
        case(
            165,
            [
                (_LOAD, 0, 0, 44),
                (_EQUAL, 1, 0, 0),
                (_RETURN, 0, 0, _DENY),
                *_only(40, (_MOUNT_FLAGS,)),
            ],
        )
    elif effect == "unmount":
        case(166, _only(24, (_UNMOUNT_FLAGS,)))
    result.append((_RETURN, 0, 0, _DENY))
    _need(len(result) < _MAX_INSTRUCTIONS)
    return tuple(result)


def restrict_helper(
    *,
    pin_fd: int,
    output_fds: tuple[int, ...],
    effect: Literal["mount", "unmount", "prepare"],
    selected_pin_fd: int | None = None,
) -> None:
    """Install mandatory restrictions after all captured code/setup is ready.

    The prepare role permits neither mount nor unmount. The pin stays open
    until actual process exit in every role. This function
    does not validate original-lock ownership, captured code or effect authority;
    the protected launcher and cohort must establish those separate requirements.
    """
    _need(platform.system() == "Linux" and platform.machine() == "x86_64")
    instructions = _instructions(pin_fd, output_fds, effect, selected_pin_fd)
    for descriptor in (pin_fd,) if selected_pin_fd is None else (pin_fd, selected_pin_fd):
        info = os.fstat(descriptor)
        _need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        _need(fcntl.fcntl(descriptor, fcntl.F_GETFD) & fcntl.FD_CLOEXEC == 0)
        _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR)
    for descriptor in output_fds:
        _need(stat.S_ISFIFO(os.fstat(descriptor).st_mode))
        _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_WRONLY)
    library = ctypes.CDLL(None, use_errno=True)
    library.prctl.argtypes = [
        ctypes.c_int,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
    ]
    library.prctl.restype = ctypes.c_int
    array = (_Filter * len(instructions))(*(_Filter(*entry) for entry in instructions))
    program = _Program(len(instructions), array)
    _need(library.prctl(38, 1, None, 0, 0) == 0)  # PR_SET_NO_NEW_PRIVS.
    library.syscall.restype = ctypes.c_long
    # SECCOMP_SET_MODE_FILTER + TSYNC covers every existing thread atomically.
    # Positive offending-TID returns and unsupported flags both refuse; no
    # calling-thread-only fallback may leave an unfiltered pin owner behind.
    _need(
        library.syscall(
            ctypes.c_long(317), ctypes.c_uint(1), ctypes.c_uint(1), ctypes.byref(program)
        )
        == 0
    )
