"""One prepared NFSv4.2 syscall, never an effect grant (INV-026, decisions180/181).

Python3.12 stdlib TCB. All library, descriptor and buffer preparation precedes
the mandatory caller-installed filter. The fixed captured stage must separately
prove its actual role grant, original OFD pin, cohort, host namespaces, approved
address and target (or unmount drain). These objects cannot prove those facts.
No exec, DNS, retry, fallback, archive initialization or stopped custody exists.
"""

from __future__ import annotations

import ctypes
import fcntl
import hashlib
import os
import platform
import re
import stat
import threading
from dataclasses import dataclass
from ipaddress import AddressValueError, IPv4Address
from pathlib import Path
from typing import Literal

from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, parse_mountinfo

_LIBC = Path("/usr/lib64/libc.so.6")
_MAX_LIBRARY_BYTES = 32 * 1024 * 1024
_MAX_STATUS_BYTES = 65536
_MAX_FD = 1048575
_PAGE_BYTES = 4096
_TEXT_BYTES = _PAGE_BYTES - 1
_MOUNT_FLAGS = 14  # MS_NOSUID | MS_NODEV | MS_NOEXEC; read/write.
_UNMOUNT_FLAGS = 8  # UMOUNT_NOFOLLOW; never force/lazy/expire.
_SYS_ADMIN = 1 << 21
_LOCAL = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_REQUIRED = frozenset({"rw", "hard", "nosuid", "nodev", "noexec", "vers=4.2"})
_ALLOWED = _REQUIRED | {"nconnect=4"}
_READONLY = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK


class Nfs4SyscallError(ValueError):
    """Fixed private refusal; uncertain cleanup retains its actual owner."""

    def __init__(self, retained: PreparedNfs4Syscalls | None = None) -> None:
        super().__init__("provider-nfs4-syscall-refused")
        self.retained = retained


def _need(value: object) -> None:
    if not value:
        raise Nfs4SyscallError


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_uid,
        info.st_gid,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _root() -> None:
    # These four queries are in the fixed worker filter. Saved/fs identities are
    # checked from the fresh preopened status below, without getres* syscalls.
    _need((os.getuid(), os.geteuid(), os.getgid(), os.getegid()) == (0, 0, 0, 0))


def _root_owner(info: os.stat_result) -> None:
    _need(info.st_uid == 0)


def _read(path: Path, maximum: int) -> bytes:
    with path.open("rb") as stream:
        body = stream.read(maximum + 1)
    _need(0 < len(body) <= maximum)
    return body


def _local(path: Path) -> None:
    # Check lexical mount ancestry before any library traversal. Full installed
    # host/namespace/profile qualification remains the protected stage's duty.
    for table in (Path("/proc/1/mountinfo"), Path("/proc/self/mountinfo")):
        rows = parse_mountinfo(_read(table, MAX_MOUNTINFO_BYTES))
        ancestors = [row for row in rows if path.is_relative_to(str(row.mount_point))]
        _need(ancestors and len({row.mount_point for row in ancestors}) == len(ancestors))
        _need(all(row.filesystem_type in _LOCAL for row in ancestors))
        by_id = {row.mount_id: row for row in rows}
        current = max(ancestors, key=lambda row: len(row.mount_point.parts))
        seen: set[int] = set()
        while True:
            _need(current.mount_id not in seen and current in ancestors)
            seen.add(current.mount_id)
            if current.parent_id not in by_id:
                break
            current = by_id[current.parent_id]
        _need(str(current.mount_point) == "/" and seen == {r.mount_id for r in ancestors})


def _ancestry() -> tuple[tuple[str, tuple[int, ...]], ...]:
    result = []
    for path in reversed((_LIBC.parent, *_LIBC.parent.parents)):
        info = path.lstat()
        _need(stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o022)
        _root_owner(info)
        result.append((str(path), _stamp(info)))
    return tuple(result)


def _library_path() -> tuple[Path, tuple[int, ...]]:
    info = _LIBC.lstat()
    if stat.S_ISLNK(info.st_mode):
        _root_owner(info)
        _need(info.st_nlink == 1)
        name = str(_LIBC.readlink())
        _need(re.fullmatch(r"libc(?:-[0-9]+(?:\.[0-9]+)*)?\.so(?:\.[0-9]+)*", name))
        final = _LIBC.parent / name
        _need(final != _LIBC)
    else:
        final = _LIBC
    return final, _stamp(info)


def _library_file(info: os.stat_result) -> None:
    _need(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and not info.st_mode & 0o022
        and 0 < info.st_size <= _MAX_LIBRARY_BYTES
    )
    _root_owner(info)


def _hash(descriptor: int, size: int) -> str:
    digest = hashlib.sha256()
    offset = 0
    while offset < size:
        body = os.pread(descriptor, min(65536, size - offset), offset)
        _need(body)
        digest.update(body)
        offset += len(body)
    _need(not os.pread(descriptor, 1, offset))
    return digest.hexdigest()


def _load(descriptor: int) -> ctypes.CDLL:
    return ctypes.CDLL(
        f"/proc/self/fd/{descriptor}", use_errno=True, mode=os.RTLD_NOW | os.RTLD_LOCAL
    )


def _bind(library: ctypes.CDLL) -> None:
    library.mount.argtypes = [
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    library.mount.restype = ctypes.c_int
    library.umount2.argtypes = [ctypes.c_char_p, ctypes.c_int]
    library.umount2.restype = ctypes.c_int


def _status(descriptor: int, process: int, thread: int) -> None:
    _root()
    _need(os.getgroups() == [])
    body = os.pread(descriptor, _MAX_STATUS_BYTES + 1, 0)
    _need(0 < len(body) <= _MAX_STATUS_BYTES)
    fields: dict[bytes, bytes] = {}
    for line in body.splitlines():
        key, separator, value = line.partition(b":")
        _need(separator and key not in fields)
        fields[key] = value.strip()
    for key, expected in ((b"Tgid", process), (b"Pid", thread), (b"Threads", 1)):
        _need(fields.get(key) == str(expected).encode("ascii"))
    _need(process == thread)
    for key in (b"Uid", b"Gid"):
        _need(fields.get(key, b"").split() == [b"0"] * 4)
    _need(fields.get(b"Groups") == b"")
    for key in (b"CapEff", b"CapPrm", b"CapBnd", b"CapInh", b"CapAmb"):
        value = fields.get(key, b"")
        _need(re.fullmatch(rb"[0-9a-f]{16}", value))
        _need(int(value, 16) == (0 if key in {b"CapInh", b"CapAmb"} else _SYS_ADMIN))
    _need(fields.get(b"NoNewPrivs") == b"1" and fields.get(b"Seccomp") == b"2")


def _text(value: str, maximum: int) -> bytes:
    _need(type(value) is str and 0 < len(value) <= maximum)
    try:
        result = value.encode("ascii")
    except UnicodeEncodeError:
        raise Nfs4SyscallError from None
    _need(all(32 < char < 127 for char in result))  # noqa: PLR2004 - closed ASCII grammar
    return result


def _path(value: str, maximum: int) -> bytes:
    result = _text(value, maximum)
    _need(re.fullmatch(rb"/[A-Za-z0-9_./-]+", result))
    _need(all(part and part not in {".", ".."} for part in value.split("/")[1:]))
    return result


@dataclass(frozen=True, slots=True)
class Nfs4BackendBinding:
    """Inert approved-request data, independent of Library or fixture authority."""

    server: str
    export: str
    prepared_ipv4: str
    mount_options: tuple[str, ...]


def _mount_data(binding: Nfs4BackendBinding) -> tuple[bytes, bytes]:
    _need(type(binding) is Nfs4BackendBinding)
    server = _text(binding.server, 253)
    _need(
        all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
            for part in binding.server.split(".")
        )
    )
    export = _path(binding.export, 1024)
    address = _text(binding.prepared_ipv4, 15)
    try:
        parsed = IPv4Address(binding.prepared_ipv4)
    except AddressValueError:
        raise Nfs4SyscallError from None
    _need(str(parsed) == binding.prepared_ipv4 and int(parsed) != 0)
    if re.fullmatch(rb"[0-9.]+", server):
        _need(binding.server == binding.prepared_ipv4)
    options = binding.mount_options
    _need(type(options) is tuple and all(type(item) is str for item in options))
    _need(options == tuple(sorted(set(options))) and _REQUIRED <= set(options) <= _ALLOWED)
    data = b"vers=4.2,addr=" + address + b",proto=tcp,port=2049,sec=sys,hard"
    if "nconnect=4" in options:
        data += b",nconnect=4"
    return server + b":" + export, data


@dataclass(frozen=True, slots=True)
class Nfs4LibraryFacts:
    """Captured OS dependency facts, never qualification of a whole OS closure."""

    path: str
    resolved_path: str
    sha256: str
    metadata: tuple[int, ...]
    ancestry: tuple[tuple[str, tuple[int, ...]], ...]


@dataclass(frozen=True, slots=True)
class RawNfs4Result:
    """Only a raw return; even success proves no mount identity or stopped work."""

    status: Literal["returned-ok", "returned-error", "unknown"]
    errno: int | None

    def __post_init__(self) -> None:
        _need(
            type(self.status) is str and self.status in {"returned-ok", "returned-error", "unknown"}
        )
        if self.status == "returned-error":
            _need(type(self.errno) is int and 0 < self.errno <= 4095)  # noqa: PLR2004
        else:
            _need(self.errno is None)


class PreparedNfs4Syscalls:
    """One same-thread attempt with retained prefilter resources and no authority.

    Construct and prepare before restricting the worker, then invoke only after
    the concrete stage's actual grant. A failed attempt is never retried. Close
    never unmounts, deletes a target, releases an original pin or proves drain.
    The caller must include every retained descriptor in its actual FD census.
    """

    def __init__(self, expected_libc_sha256: str) -> None:
        self._pid = os.getpid()
        self._tid = threading.get_native_id()
        self._mutex = threading.RLock()
        self._fds: list[int] = []
        self._unknown: list[int] = []
        self._closed = False
        self._inflight = False
        self._attempted = False
        self._prepared = False
        self._effect: Literal["mount", "unmount"] | None = None
        self._library: ctypes.CDLL | None = None
        self._source = ctypes.create_string_buffer(b"")
        self._target = ctypes.create_string_buffer(b"")
        self._filesystem = ctypes.create_string_buffer(b"nfs4")
        self._data = ctypes.create_string_buffer(_PAGE_BYTES)
        try:
            _root()
            _need(platform.system() == "Linux" and platform.machine() == "x86_64")
            _need(os.sysconf("SC_PAGESIZE") == _PAGE_BYTES)
            _need(type(expected_libc_sha256) is str)
            _need(re.fullmatch(r"[0-9a-f]{64}", expected_libc_sha256))
            _local(_LIBC)
            ancestry = _ancestry()
            path, link_stamp = _library_path()
            _local(path)
            descriptor = os.open(path, _READONLY)
            self._fds.append(descriptor)
            info = os.fstat(descriptor)
            _library_file(info)
            metadata = _stamp(info)
            _need(metadata == _stamp(path.lstat()))
            _need(_hash(descriptor, info.st_size) == expected_libc_sha256)
            self._library = _load(descriptor)
            _bind(self._library)
            _need(_hash(descriptor, info.st_size) == expected_libc_sha256)
            _need(metadata == _stamp(os.fstat(descriptor)) == _stamp(path.lstat()))
            _need((path, link_stamp) == _library_path() and ancestry == _ancestry())
            _local(_LIBC)
            _local(path)
            self._facts = Nfs4LibraryFacts(
                str(_LIBC), str(path), expected_libc_sha256, metadata, ancestry
            )
            # Open once before filtering. The first status pread is at invoke;
            # no stale prefilter procfs snapshot is used as a postfilter proof.
            self._status_fd = os.open("/proc/thread-self/status", _READONLY)
            self._fds.append(self._status_fd)
        except BaseException:  # noqa: BLE001 - partial construction retains uncertain closes
            self._retire()
            raise Nfs4SyscallError from None

    def _scope(self) -> None:
        _need(os.getpid() == self._pid and threading.get_native_id() == self._tid)

    def _usable(self) -> None:
        _need(not self._closed and not self._unknown)

    @property
    def library_facts(self) -> Nfs4LibraryFacts:
        self._scope()
        with self._mutex:
            self._usable()
            return self._facts

    @property
    def retained_descriptors(self) -> tuple[int, ...]:
        self._scope()
        with self._mutex:
            self._usable()
            return tuple(self._fds)

    def prepare_mount(self, binding: Nfs4BackendBinding, *, target_descriptor: int) -> None:
        """Duplicate a caller-qualified local O_PATH directory before filtering."""
        self._scope()
        with self._mutex:
            self._usable()
            _need(not self._prepared and not self._attempted)
            self._prepared = True
            source, data = _mount_data(binding)
            _need(type(target_descriptor) is int and 0 <= target_descriptor <= _MAX_FD)
            before = os.fstat(target_descriptor)
            flags = fcntl.fcntl(target_descriptor, fcntl.F_GETFL)
            _need(
                stat.S_ISDIR(before.st_mode)
                and not before.st_mode & 0o022
                and flags & (os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
                == os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
            )
            _root_owner(before)
            descriptor = os.dup(target_descriptor)
            self._fds.append(descriptor)
            _need(_stamp(os.fstat(descriptor)) == _stamp(before))
            target = f"/proc/self/fd/{descriptor}".encode("ascii")
            self._buffers(source, target, data)
            self._effect = "mount"

    def prepare_unmount(self, *, protected_real_path: str) -> None:
        """Lexical data only; caller proves actual protected path and NFS drain."""
        self._scope()
        with self._mutex:
            self._usable()
            _need(not self._prepared and not self._attempted)
            self._prepared = True
            target = _path(protected_real_path, _TEXT_BYTES)
            _need(protected_real_path.split("/")[1] not in {"proc", "sys", "dev"})
            self._buffers(b"", target, b"")
            self._effect = "unmount"

    def _buffers(self, source: bytes, target: bytes, data: bytes) -> None:
        _need(
            all(
                len(value) <= _TEXT_BYTES and b"\0" not in value for value in (source, target, data)
            )
        )
        self._source = ctypes.create_string_buffer(source)
        self._target = ctypes.create_string_buffer(target)
        # Legacy mount copies a qualified page, including the terminating NUL.
        self._data = ctypes.create_string_buffer(_PAGE_BYTES)
        self._data.value = data

    def invoke(self) -> RawNfs4Result:
        """Dispatch once after caller's grant; consistency checks grant nothing."""
        self._scope()  # Refuse fork/thread reuse before acquiring an inherited mutex.
        with self._mutex:
            self._usable()
            _need(self._effect is not None and not self._attempted and not self._inflight)
            self._attempted = True
            try:
                _status(self._status_fd, self._pid, self._tid)
            except (OSError, ValueError):
                raise Nfs4SyscallError from None
            library = self._library
            _need(library is not None)
            if library is None:
                raise Nfs4SyscallError
            self._inflight = True
            try:
                ctypes.set_errno(0)
                if self._effect == "mount":
                    result = library.mount(
                        self._source,
                        self._target,
                        self._filesystem,
                        _MOUNT_FLAGS,
                        ctypes.cast(self._data, ctypes.c_void_p),
                    )
                else:
                    result = library.umount2(self._target, _UNMOUNT_FLAGS)
                error = ctypes.get_errno()
                if result == 0:
                    return RawNfs4Result("returned-ok", None)
                if result == -1 and 0 < error <= 4095:  # noqa: PLR2004 - Linux errno bound
                    return RawNfs4Result("returned-error", error)
                return RawNfs4Result("unknown", None)
            except BaseException:  # noqa: BLE001 - after-dispatch effects are unknown
                # A signal/runtime exception after dispatch is not proof that
                # the syscall did not run. Preserve the consumed attempt.
                return RawNfs4Result("unknown", None)
            finally:
                self._inflight = False

    def _retire(self) -> None:
        _need(not self._inflight)
        while self._fds:
            descriptor = self._fds.pop()
            try:
                os.close(descriptor)
            except BaseException:  # noqa: BLE001 - close may already have released the FD
                # close may already have released the number. Never retry it.
                self._unknown.append(descriptor)
        self._closed = True
        if self._unknown:
            raise Nfs4SyscallError(self)

    def close(self) -> None:
        """Close known owned FDs once, without path traversal or effect authority."""
        _need(os.getpid() == self._pid)
        _need(not self._inflight)
        with self._mutex:
            if self._unknown:
                raise Nfs4SyscallError(self)
            if not self._closed:
                self._retire()
