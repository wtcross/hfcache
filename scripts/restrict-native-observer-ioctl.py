"""Restrict native observer ioctls to nonblocking and close-on-exec descriptor flags."""

import ctypes
import errno
import os
import sys
import termios
from pathlib import Path

_SETPRIV = "/usr/bin/setpriv"
_LIBSECCOMP = "/usr/lib64/libseccomp.so.2"
_AUDIT_ARCH_X86_64 = 0xC000003E
_NATIVE_POINTER_BYTES = 8
_MINIMUM_EXEC_ARGS = 3
_SCMP_ACT_ALLOW = 0x7FFF0000
_SCMP_ACT_ERRNO = 0x00050000
_SCMP_CMP_LT = 2
_SCMP_CMP_EQ = 4
_SCMP_CMP_GT = 6
_CAPS = ("CapEff", "CapPrm", "CapInh", "CapAmb")


class _Argument(ctypes.Structure):
    # libseccomp's stable scmp_arg_cmp ABI uses native 64-bit syscall arguments.
    _fields_ = (
        ("index", ctypes.c_uint),
        ("comparison", ctypes.c_int),
        ("first", ctypes.c_uint64),
        ("second", ctypes.c_uint64),
    )


def _restrict():
    library = ctypes.CDLL(_LIBSECCOMP)
    library.seccomp_arch_native.argtypes = []
    library.seccomp_arch_native.restype = ctypes.c_uint32
    library.seccomp_init.argtypes = [ctypes.c_uint32]
    library.seccomp_init.restype = ctypes.c_void_p
    library.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    library.seccomp_syscall_resolve_name.restype = ctypes.c_int
    library.seccomp_rule_add_exact_array.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint,
        ctypes.POINTER(_Argument),
    ]
    library.seccomp_rule_add_exact_array.restype = ctypes.c_int
    library.seccomp_load.argtypes = [ctypes.c_void_p]
    library.seccomp_load.restype = ctypes.c_int
    library.seccomp_release.argtypes = [ctypes.c_void_p]
    library.seccomp_release.restype = None
    # The canonical CentOS service also selects SystemCallArchitectures=native.
    if (
        library.seccomp_arch_native() != _AUDIT_ARCH_X86_64
        or ctypes.sizeof(ctypes.c_void_p) != _NATIVE_POINTER_BYTES
    ):
        return False
    number = library.seccomp_syscall_resolve_name(b"ioctl")
    if number < 0:
        return False
    context = library.seccomp_init(_SCMP_ACT_ALLOW)
    if not context:
        return False
    try:
        # libseccomp accepts one comparison per argument in each rule.
        # On x86-64 the two permitted generic descriptor flags are 48 numbers
        # apart. Deny the two outer ranges and each request strictly between.
        low, high = termios.FIONBIO, termios.FIOCLEX
        if (low, high) != (0x5421, 0x5451):
            return False
        denied = [(_SCMP_CMP_LT, low), (_SCMP_CMP_GT, high)]
        denied.extend((_SCMP_CMP_EQ, item) for item in range(low + 1, high))
        for comparison, value in denied:
            request = _Argument(1, comparison, value, 0)
            if (
                library.seccomp_rule_add_exact_array(
                    context, _SCMP_ACT_ERRNO | errno.EPERM, number, 1, ctypes.byref(request)
                )
                != 0
            ):
                return False
        return library.seccomp_load(context) == 0
    finally:
        library.seccomp_release(context)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--help"]:
        print("usage: restrict-native-observer-ioctl.py /usr/bin/setpriv --no-new-privs ARGS...")
        print(__doc__)
        return 0
    if (
        argv[:2] != [_SETPRIV, "--no-new-privs"]
        or len(argv) < _MINIMUM_EXEC_ARGS
        or os.geteuid() == 0
        or os.getresuid() != (os.geteuid(),) * 3
        or os.getresgid() != (os.getegid(),) * 3
        or not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode)
    ):
        return 20
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    if status["NoNewPrivs"].strip() != "1" or any(int(status[key], 16) for key in _CAPS):
        return 20
    if not _restrict():
        return 20
    os.execv(_SETPRIV, argv)  # noqa: S606 - fixed installed next sandbox, no shell
    return 20


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as _unavailable:
        sys.exit(20)
