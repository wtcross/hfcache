"""Mandatory per-process provider restrictions (INV-026, decision178).

Python3.12 stdlib only. The captured launch stage supplies approved read trees
and the independently proved target. This module only reduces current rights;
it grants no mount, path approval, dispatch, Ready or stopped capability.
There is no unsupported-kernel, architecture or partial-enforcement fallback.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import os
import platform
import stat
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

_ABI_MINIMUM = 6
_CREATE_RULESET = 444
_ADD_RULE = 445
_RESTRICT_SELF = 446
_VERSION = 1
_PATH_BENEATH = 1
_READ_FILE = 1 << 2
_READ_DIR = 1 << 3
_READ = _READ_FILE | _READ_DIR
_EXECUTE = 1
_MAKE_DIR = 1 << 7
_WRITE = (1 << 1) | (1 << 4) | (1 << 5) | (1 << 7) | (1 << 8) | (1 << 13) | (1 << 14)
_HANDLED_FS = (1 << 16) - 1  # ABI6 includes REFER, TRUNCATE and IOCTL_DEV.
_HANDLED_NET = 3  # TCP bind/connect denied, with no grant rules.
_SCOPED = 3  # ABI6 abstract Unix sockets and signals outside the domain.
_PR_SET_NO_NEW_PRIVS = 38
_PR_SET_SECCOMP = 22
_SECCOMP_MODE_FILTER = 2
_MAX_RULES = 64
_MIN_INHERITED_FD = 3
_MAX_INHERITED_FD = 1048575
_AUDIT_ARCH_X86_64 = 0xC000003E
_X32_BIT = 0x40000000
_KILL_PROCESS = 0x80000000
_ERRNO = 0x00050000
_ALLOW = 0x7FFF0000
_CLONE = 56
_CLONE3 = 435
_NAMESPACE_FLAGS = 0x7E020000
_CHECKPOINT_FORBIDDEN = frozenset(
    {
        16,
        18,
        20,
        26,
        32,
        33,
        40,
        57,
        58,
        62,
        74,
        75,
        76,
        77,
        82,
        83,
        84,
        85,
        86,
        87,
        88,
        90,
        91,
        92,
        93,
        94,
        234,
        258,
        260,
        263,
        264,
        265,
        266,
        268,
        275,
        276,
        280,
        285,
        292,
        296,
        316,
        326,
        328,
        436,
        452,
    }
)
# x86_64 calls for mutable ioctl, descriptor aliases, process/exec, signaling,
# FD-to-FD transfers, path attribute changes, allocation and bulk close.
_FIXTURE_FORBIDDEN = frozenset(
    {
        16,
        32,
        33,
        40,
        57,
        58,
        59,
        62,
        90,
        92,
        93,
        94,
        234,
        268,
        275,
        276,
        280,
        285,
        292,
        322,
        326,
        436,
        452,
    }
)
# FD argument zero. Preserve the exact inherited pin through process exit.
_FIXTURE_PIN_GUARDED = (0, 1, 3, 8, 19, 20, 18, 74, 75, 77, 91, 295, 296, 327, 328)
# Fixed x86_64 surface: ordinary file/memory/runtime operations only. Unknown
# syscalls default to EPERM, including future socket/async/namespace interfaces.
# clone has a separate namespace-flag check; clone3 returns ENOSYS for libc's
# ordinary-thread fallback. Paths remain independently restricted by Landlock.
# flock(73) stays denied: an inherited descriptor shares the supervisor's OFD,
# and LOCK_UN would otherwise release the original common mutation lock.
_PERMITTED_SYSCALLS = (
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
    16,
    17,
    18,
    19,
    20,
    21,
    22,
    23,
    24,
    25,
    26,
    27,
    28,
    32,
    33,
    35,
    39,
    40,
    57,
    58,
    59,
    60,
    61,
    63,
    72,
    74,
    75,
    76,
    77,
    78,
    79,
    80,
    81,
    82,
    83,
    84,
    85,
    86,
    87,
    89,
    91,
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
    112,
    115,
    118,
    120,
    131,
    137,
    138,
    157,
    158,
    186,
    201,
    202,
    204,
    205,
    213,
    217,
    218,
    228,
    230,
    231,
    232,
    233,
    234,
    257,
    258,
    262,
    263,
    264,
    265,
    267,
    269,
    270,
    271,
    273,
    274,
    281,
    290,
    291,
    292,
    293,
    302,
    309,
    318,
    322,
    324,
    326,
    332,
    334,
    436,
    439,
    441,
    444,
    445,
    446,
    449,
    454,
    455,
    456,
)


class ProviderSandboxError(ValueError):
    """Fixed refusal; enforcement failure never activates a weaker profile."""


@dataclass(frozen=True, slots=True)
class FixtureSandboxRules:
    pin_fd: int
    create_at: Path | None = None


def _need(value: object) -> None:
    if not value:
        raise ProviderSandboxError


class _Ruleset(ctypes.Structure):
    _fields_ = [
        ("handled_access_fs", ctypes.c_uint64),
        ("handled_access_net", ctypes.c_uint64),
        ("scoped", ctypes.c_uint64),
    ]


class _Filter(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_ushort),
        ("jt", ctypes.c_ubyte),
        ("jf", ctypes.c_ubyte),
        ("k", ctypes.c_uint32),
    ]


class _Program(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("filters", ctypes.POINTER(_Filter))]


def _library() -> ctypes.CDLL:
    _need(platform.machine() == "x86_64" and platform.system() == "Linux")
    library = ctypes.CDLL(None, use_errno=True)
    library.syscall.restype = ctypes.c_long
    return library


def supported_abi() -> int:
    """Read-only feature query; no ruleset or changed process state."""
    library = _library()
    value = library.syscall(ctypes.c_long(_CREATE_RULESET), None, 0, _VERSION)
    _need(value >= _ABI_MINIMUM)
    return value


def _checkpoint_write(ready_fd: int) -> list[tuple[int, int, int, int]]:
    # write(2) may reach only the two result pipes and the one readiness pipe.
    return [
        (0x15, 0, 8, 1),  # syscall == write
        (0x20, 0, 0, 20),  # high word of args[0] must be zero
        (0x15, 0, 5, 0),
        (0x20, 0, 0, 16),  # low word of args[0]
        (0x15, 2, 0, 1),
        (0x15, 1, 0, 2),
        (0x15, 0, 1, ready_fd),
        (0x06, 0, 0, _ALLOW),
        (0x06, 0, 0, _ERRNO | errno.EPERM),
    ]


def _checkpoint_fcntl() -> list[tuple[int, int, int, int]]:
    # The stage changes close-on-exec on its known inherited inputs. The
    # worker needs only FD flags, never POSIX or OFD lock modification.
    return [
        (0x15, 0, 6, 72),  # syscall == fcntl
        (0x20, 0, 0, 24),  # low word of args[1], the command
        (0x15, 3, 0, fcntl.F_GETFD),
        (0x15, 2, 0, fcntl.F_GETFL),
        (0x15, 1, 0, fcntl.F_SETFD),
        (0x06, 0, 0, _ERRNO | errno.EPERM),
        (0x06, 0, 0, _ALLOW),
    ]


def _checkpoint_mmap() -> list[tuple[int, int, int, int]]:
    # MAP_SHARED and MAP_SHARED_VALIDATE both carry the low flag bit.
    # A private map can never write back through the original lock OFD.
    return [
        (0x15, 0, 4, 9),
        (0x20, 0, 0, 40),  # low word of args[3], mmap flags
        (0x45, 0, 1, 1),
        (0x06, 0, 0, _ERRNO | errno.EPERM),
        (0x06, 0, 0, _ALLOW),
    ]


def _fixture_pin_filter(descriptor: int) -> list[tuple[int, int, int, int]]:
    instructions = []
    for syscall in _FIXTURE_PIN_GUARDED:
        instructions.extend(
            [
                (0x15, 0, 4, syscall),
                (0x20, 0, 0, 16),  # low word of args[0], matching the kernel FD argument
                (0x15, 0, 1, descriptor),
                (0x06, 0, 0, _ERRNO | errno.EPERM),
                (0x06, 0, 0, _ALLOW),
            ]
        )
    return instructions


def _fixture_fcntl(pin_fd: int) -> list[tuple[int, int, int, int]]:
    # CPython listdir(fd) duplicates the directory for fdopendir, which also
    # sets close-on-exec. Neither operation may apply to the original pin.
    return [
        (0x15, 0, 9, 72),
        (0x20, 0, 0, 24),  # args[1], command
        (0x15, 6, 0, fcntl.F_GETFD),
        (0x15, 5, 0, fcntl.F_GETFL),
        (0x15, 1, 0, fcntl.F_DUPFD_CLOEXEC),
        (0x15, 0, 2, fcntl.F_SETFD),
        (0x20, 0, 0, 16),  # args[0], source FD
        (0x15, 0, 1, pin_fd),
        (0x06, 0, 0, _ERRNO | errno.EPERM),
        (0x06, 0, 0, _ALLOW),
    ]


def _filter_instructions(
    *, checkpoint_ready_fd: int | None = None, fixture_pin_fd: int | None = None
) -> tuple[tuple[int, int, int, int], ...]:
    instructions = [
        (0x20, 0, 0, 4),  # LD W ABS: seccomp_data.arch
        (0x15, 1, 0, _AUDIT_ARCH_X86_64),
        (0x06, 0, 0, _KILL_PROCESS),
        (0x20, 0, 0, 0),  # LD W ABS: syscall number
        (0x35, 0, 1, _X32_BIT),
        (0x06, 0, 0, _KILL_PROCESS),
    ]
    forbidden = frozenset()
    if checkpoint_ready_fd is not None:
        instructions.extend(_checkpoint_write(checkpoint_ready_fd))
        instructions.extend(_checkpoint_fcntl())
        instructions.extend(_checkpoint_mmap())
        forbidden = _CHECKPOINT_FORBIDDEN | {1, 9, 72}
    if fixture_pin_fd is not None:
        instructions.extend(_fixture_pin_filter(fixture_pin_fd))
        instructions.extend(_fixture_fcntl(fixture_pin_fd))
        instructions.extend(_checkpoint_mmap())
        forbidden = _FIXTURE_FORBIDDEN | {9, 72}
    for number in _PERMITTED_SYSCALLS:
        if number not in forbidden:
            instructions.extend([(0x15, 0, 1, number), (0x06, 0, 0, _ALLOW)])
    if checkpoint_ready_fd is not None or fixture_pin_fd is not None:
        instructions.append((0x06, 0, 0, _ERRNO | errno.EPERM))
        return tuple(instructions)
    instructions.extend(
        [
            (0x15, 0, 1, _CLONE3),
            (0x06, 0, 0, _ERRNO | errno.ENOSYS),
            (0x15, 0, 4, _CLONE),
            (0x20, 0, 0, 16),  # clone flags, args[0], low word on x86_64
            (0x45, 0, 1, _NAMESPACE_FLAGS),
            (0x06, 0, 0, _ERRNO | errno.EPERM),
            (0x06, 0, 0, _ALLOW),
            (0x06, 0, 0, _ERRNO | errno.EPERM),
        ]
    )
    return tuple(instructions)


def _syscall_filter(
    library: ctypes.CDLL,
    *,
    checkpoint_ready_fd: int | None = None,
    fixture_pin_fd: int | None = None,
) -> None:
    instructions = _filter_instructions(
        checkpoint_ready_fd=checkpoint_ready_fd, fixture_pin_fd=fixture_pin_fd
    )
    array = (_Filter * len(instructions))(*(_Filter(*entry) for entry in instructions))
    program = _Program(len(instructions), array)
    _need(library.prctl(_PR_SET_SECCOMP, _SECCOMP_MODE_FILTER, ctypes.byref(program), 0, 0) == 0)


def _rule(library: ctypes.CDLL, ruleset: int, path: Path, rights: int) -> None:
    _need(type(path) is Path or isinstance(path, Path))
    _need(path.is_absolute() and path != Path("/") and ".." not in path.parts)
    descriptor = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(descriptor)
        character = stat.S_ISCHR(info.st_mode)
        if character:
            _need(
                path == Path("/dev/urandom")
                and (os.major(info.st_rdev), os.minor(info.st_rdev)) == (1, 9)
            )
            _need(rights == _READ)
        _need(stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) or character)
        if not stat.S_ISDIR(info.st_mode):
            rights &= ~_READ_DIR
            _need(not rights & _WRITE)  # Only a qualified archive directory receives write rights.
        # Linux UAPI is packed u64/s32. Explicit bytes avoid ctypes' changing
        # implicit packed-layout defaults between host Python3.12 and3.14.
        rule = ctypes.create_string_buffer(struct.pack("=Qi", rights, descriptor))
        _need(
            library.syscall(ctypes.c_long(_ADD_RULE), ruleset, _PATH_BENEATH, ctypes.byref(rule), 0)
            == 0
        )
    finally:
        os.close(descriptor)


def restrict_current(
    *,
    read_execute: Sequence[Path],
    read_only: Sequence[Path],
    writable: Sequence[Path],
    checkpoint_ready_fd: int | None = None,
    fixture: FixtureSandboxRules | None = None,
) -> int:
    """Apply to one fresh, single-threaded stage and all descendants, permanently.

    The protected caller proves path approvals, target binding and descriptor
    inheritance before calling. These arguments are not public provider inputs.
    This low-level primitive cannot establish an installed security profile.
    """
    _need(fixture is None or (type(fixture) is FixtureSandboxRules and checkpoint_ready_fd is None))
    creator = () if fixture is None or fixture.create_at is None else (fixture.create_at,)
    _need(not creator or not writable)
    if checkpoint_ready_fd is not None:
        _need(
            type(checkpoint_ready_fd) is int
            and _MIN_INHERITED_FD <= checkpoint_ready_fd <= _MAX_INHERITED_FD
        )
        _need(not writable)
        readiness = os.fstat(checkpoint_ready_fd)
        _need(stat.S_ISFIFO(readiness.st_mode))
        _need(fcntl.fcntl(checkpoint_ready_fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_WRONLY)
    fixture_pin_fd: int | None = None
    if fixture is not None:
        fixture_pin_fd = fixture.pin_fd
        _need(
            type(fixture_pin_fd) is int and _MIN_INHERITED_FD <= fixture_pin_fd <= _MAX_INHERITED_FD
        )
        uid = os.getuid()
        _need(uid > 0 and os.getresuid() == (uid,) * 3)
        _need(stat.S_ISREG(os.fstat(fixture_pin_fd).st_mode))
        _need(fcntl.fcntl(fixture_pin_fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR)
    library = _library()
    abi = supported_abi()
    _need(len(tuple(Path("/proc/self/task").iterdir())) == 1)
    _need(0 < len(read_execute) + len(read_only) + len(writable) + len(creator) <= _MAX_RULES)
    attributes = _Ruleset(_HANDLED_FS, _HANDLED_NET, _SCOPED)
    descriptor = library.syscall(
        ctypes.c_long(_CREATE_RULESET),
        ctypes.byref(attributes),
        ctypes.c_size_t(ctypes.sizeof(attributes)),
        0,
    )
    _need(descriptor >= 0)
    try:
        for paths, rights in (
            (read_execute, _READ | _EXECUTE),
            (read_only, _READ),
            (writable, _READ | _WRITE),
            (creator, _READ | _MAKE_DIR),
        ):
            for path in paths:
                _rule(library, descriptor, path, rights)
        _need(library.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) == 0)
        _need(library.syscall(ctypes.c_long(_RESTRICT_SELF), descriptor, 0) == 0)
    finally:
        os.close(descriptor)
    # Any subsequent failure is fatal to the launch; never execute the app with
    # only the first layer installed. The fixed stage catches/refuses that path.
    _syscall_filter(library, checkpoint_ready_fd=checkpoint_ready_fd, fixture_pin_fd=fixture_pin_fd)
    return abi
