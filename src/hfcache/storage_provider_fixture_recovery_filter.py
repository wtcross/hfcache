"""Unmount-only two-pin syscall restrictions (INV026, ADR181).

Python3.12 stdlib. Restricts the current process; supplies no mount, recovery,
lock ownership, source, capability or stopped authority. The separate captured
stage proves original/recovery OFD aliases and their distinct actual creators.
"""

# Closed BPF mechanics are shared without changing ordinary helper-filter bytes.
# ruff: noqa: SLF001
from __future__ import annotations

import ctypes
import fcntl
import os
import platform
import stat

from hfcache import storage_provider_helper_filter as base


class FixtureRecoveryFilterError(ValueError):
    """Fixed refusal; partial restriction never permits a recovery effect."""


def _need(value: object) -> None:
    if not value:
        raise FixtureRecoveryFilterError


def _instructions(
    original_pin: int, recovery_pin: int, writers: tuple[int, ...]
) -> tuple[base._Instruction, ...]:
    """Ordinary unmount policy with precisely one close-deny set extension."""
    _need(type(original_pin) is int and type(recovery_pin) is int)
    _need(original_pin != recovery_pin and recovery_pin >= base._MIN_CONTROL_FD)
    _need(recovery_pin <= base._MAX_FD)
    _need(type(writers) is tuple and recovery_pin not in writers)
    try:
        program = base._instructions(original_pin, writers, "unmount")
    except base.ProviderHelperFilterError:
        raise FixtureRecoveryFilterError from None
    old = ((base._EQUAL, 0, 4, 3), *base._except_pin(16, original_pin))
    offsets = tuple(
        index for index in range(len(program)) if program[index : index + len(old)] == old
    )
    _need(len(offsets) == 1)  # Refuse drift in shared grammar rather than guessing jump offsets.
    new = (
        (base._EQUAL, 0, 6, 3),
        (base._LOAD, 0, 0, 16),
        (base._EQUAL, 0, 1, original_pin),
        (base._RETURN, 0, 0, base._DENY),
        (base._EQUAL, 0, 1, recovery_pin),
        (base._RETURN, 0, 0, base._DENY),
        (base._RETURN, 0, 0, base._ALLOW),
    )
    offset = offsets[0]
    result = (*program[:offset], *new, *program[offset + len(old) :])
    _need(len(result) < base._MAX_INSTRUCTIONS)
    return result


def restrict_recovery_helper(
    *, original_pin_fd: int, recovery_pin_fd: int, output_fds: tuple[int, ...]
) -> None:
    """Synchronously protect both inherited locks through actual process exit.

    Both pins stay open. Descriptor identity and mode are necessary observations;
    neither proves their flock/OFD aliases, source custody or effect permission.
    """
    _need(platform.system() == "Linux" and platform.machine() == "x86_64")
    instructions = _instructions(original_pin_fd, recovery_pin_fd, output_fds)
    identities = []
    for descriptor in (original_pin_fd, recovery_pin_fd):
        info = os.fstat(descriptor)
        _need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        _need(fcntl.fcntl(descriptor, fcntl.F_GETFD) & fcntl.FD_CLOEXEC == 0)
        _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR)
        identities.append((info.st_dev, info.st_ino))
    _need(identities[0] != identities[1])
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
    array = (base._Filter * len(instructions))(*(base._Filter(*entry) for entry in instructions))
    program = base._Program(len(instructions), array)
    _need(library.prctl(38, 1, None, 0, 0) == 0)  # PR_SET_NO_NEW_PRIVS.
    library.syscall.restype = ctypes.c_long
    _need(
        library.syscall(
            ctypes.c_long(317), ctypes.c_uint(1), ctypes.c_uint(1), ctypes.byref(program)
        )
        == 0
    )  # Mandatory TSYNC; no calling-thread-only or unsupported-flag fallback.
