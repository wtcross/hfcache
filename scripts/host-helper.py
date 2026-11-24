#!/usr/bin/python3 -I
"""Decision150/154 fixed protected host operations; --help has no host effects.

This foreground service loads only root-protected standard-library bootstrap
copies. It never accepts a path, unit, manager, UID or executable from a request.
Only exact managed configuration application can write. Host Python3.12 is supported.
"""

from __future__ import annotations

import argparse
import builtins
import contextlib
import ctypes
import grp
import hashlib
import json
import os
import signal
import socket
import stat
import sys
import threading
import time
import types
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

LIBRARY = Path("/usr/local/lib/hfcache-host-helper")
PARENT = Path("/run/hfcache-host-helper/api")
SOCKET_NAME = "helper.sock"
BINDING_NAME = "binding.json"
MAX_MODULE_BYTES = 2 * 1024 * 1024
MAX_EXCHANGES = 8
PARENT_MODE = 0o750
BINDING_MODE = 0o440
MAX_BINDING_BYTES = 4096
MAX_NOTIFY_BYTES = 256
MAX_OBSERVER_BYTES = 1048576
MAX_STARTUP_STATUS_BYTES = 65536
MAX_FAILURE_BYTES = 8192
MAX_FAILURE_ERRORS = 4
MAX_FAILURE_FRAMES = 8
MAX_FAILURE_TRACEBACK = 64
MAX_FAILURE_FUNCTION = 64
MAX_FAILURE_LINE = 1000000
MAX_FAILURE_ERRNO = 4095
_ACCOUNT_CAPABILITIES = 0xC0
_CAPABILITY_HEX_WIDTH = 16
_STARTUP_INTEGER_WIDTH = 10
_SECCOMP_FILTER_MODE = 2
_OPERATION_DENIED = "operation-denied"


def refuse(condition, message="protected host helper refused"):
    if not condition:
        raise ValueError(message)


_STARTUP_SELINUX_CONTEXT = b"system_u:system_r:hfcache_host_helper_t:s0"
_STARTUP_SECURITY_MAX = 4096


def startup_security_read(path, *, owner):
    """Read only a fixed kernel SELinux attribute; no ordinary-file size assumption."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        before = os.fstat(descriptor)
        refuse(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and before.st_uid in owner)
        body = os.read(descriptor, _STARTUP_SECURITY_MAX + 1)
        refuse(0 < len(body) <= _STARTUP_SECURITY_MAX)
        fields = ("st_dev", "st_ino", "st_mode", "st_uid", "st_gid", "st_nlink")
        expected = tuple(getattr(before, field) for field in fields)
        refuse(tuple(getattr(os.fstat(descriptor), field) for field in fields) == expected)
        refuse(tuple(getattr(path.lstat(), field) for field in fields) == expected)
        return body
    finally:
        os.close(descriptor)


def require_startup_domain():
    """Decision150 requires the confined domain from first fixed entry exec."""
    enforcing = startup_security_read(Path("/sys/fs/selinux/enforce"), owner={0})
    refuse(enforcing in {b"1", b"1\n"})
    context = startup_security_read(
        Path(f"/proc/{os.getpid()}/attr/current"), owner={0, os.getuid()}
    )
    # SELinux's procattr ABI may include one terminal NUL. Accept only the exact
    # canonical context and these single, explicit kernel/text terminators.
    refuse(context in {_STARTUP_SELINUX_CONTEXT + tail for tail in (b"", b"\x00", b"\n")})
    return {"files": 2, "bytes": len(enforcing) + len(context)}


def startup_status():
    """Bounded self-proc facts only; never open protected authority yet."""
    descriptor = os.open(
        "/proc/self/status", os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    )
    body = bytearray()
    try:
        while len(body) <= MAX_STARTUP_STATUS_BYTES:
            part = os.read(descriptor, min(65536, MAX_STARTUP_STATUS_BYTES + 1 - len(body)))
            if not part:
                break
            body.extend(part)
        refuse(len(body) <= MAX_STARTUP_STATUS_BYTES)
    finally:
        os.close(descriptor)
    capabilities = {"CapEff", "CapPrm", "CapBnd", "CapInh", "CapAmb"}
    required = capabilities | {"NoNewPrivs", "Seccomp", "Seccomp_filters"}
    values = {}
    for line in body.decode("ascii").splitlines():
        key, separator, raw = line.partition(":")
        if key not in required:
            continue
        refuse(separator and key not in values)
        raw = raw.strip()
        if key in capabilities:
            refuse(
                len(raw) == _CAPABILITY_HEX_WIDTH
                and all(char in "0123456789abcdef" for char in raw)
            )
            values[key] = int(raw, 16)
        else:
            refuse(1 <= len(raw) <= _STARTUP_INTEGER_WIDTH and raw.isascii() and raw.isdecimal())
            values[key] = int(raw)
    refuse(set(values) == required)
    return values, len(body)


def startup_task():
    """Read at most two self-task entries; more than one refuses startup."""
    descriptor = os.open(
        "/proc/self/task", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    )
    try:
        with os.scandir(descriptor) as entries:
            first = next(entries, None)
            own_name = str(os.getpid())
            refuse(first is not None and first.name == own_name)
            refuse(next(entries, None) is None)
            return len(own_name.encode("ascii"))
    finally:
        os.close(descriptor)


def startup_principal():
    uid, gid = os.getresuid(), os.getresgid()
    if uid == (0, 0, 0):
        allowed = {0, grp.getgrnam("hfcache").gr_gid}
        refuse(gid == (0, 0, 0) and set(os.getgroups()) <= allowed)
        return True
    refuse(
        uid[0] > 0
        and uid == (uid[0],) * 3
        and gid[0] > 0
        and gid == (gid[0],) * 3
        and not os.getgroups()
    )
    return False


def clear_startup_capabilities():
    """Erase temporary I/A before loading modules, threads or delegated code.

    Only the managed root branch may retain SETUID/SETGID in P/E. Delegated
    non-root observation retains neither; its indexed principal is checked by
    the existing observer after this common bootstrap. Initial I/A need not be
    the service's ambient SETUID request: legitimate children already have zero.
    """
    root = startup_principal()
    task_bytes = startup_task()
    before, before_bytes = startup_status()
    expected = _ACCOUNT_CAPABILITIES if root else 0
    refuse(
        before["CapEff"] == before["CapPrm"] == expected
        and before["CapBnd"] == _ACCOUNT_CAPABILITIES
        and before["NoNewPrivs"] == 1
        and before["Seccomp"] == _SECCOMP_FILTER_MODE
        and before["Seccomp_filters"] > 0
    )

    class Header(ctypes.Structure):
        _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]

    class Data(ctypes.Structure):
        _fields_ = [
            ("effective", ctypes.c_uint32),
            ("permitted", ctypes.c_uint32),
            ("inheritable", ctypes.c_uint32),
        ]

    libc = ctypes.CDLL(None, use_errno=True)
    header = Header(0x20080522, 0)
    data = (Data * 2)()
    refuse(libc.capget(ctypes.byref(header), ctypes.byref(data)) == 0)
    for field, key in (
        ("effective", "CapEff"),
        ("permitted", "CapPrm"),
        ("inheritable", "CapInh"),
    ):
        refuse(getattr(data[0], field) | (getattr(data[1], field) << 32) == before[key])
    refuse(libc.prctl(47, 4, 0, 0, 0) == 0)  # PR_CAP_AMBIENT_CLEAR_ALL
    data[0].inheritable = data[1].inheritable = 0
    refuse(libc.capset(ctypes.byref(header), ctypes.byref(data)) == 0)
    after, after_bytes = startup_status()
    refuse(startup_principal() == root)
    task_bytes += startup_task()
    refuse(after["CapInh"] == after["CapAmb"] == 0)
    refuse(
        all(after[key] == value for key, value in before.items() if key not in {"CapInh", "CapAmb"})
    )
    return {"files": 4, "bytes": before_bytes + after_bytes + task_bytes}


def trusted_read(path, maximum=MAX_MODULE_BYTES):
    """Capture one fixed ordinary root-owned leaf through protected parents."""
    refuse(path.is_absolute() and ".." not in path.parts)
    parent = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    descriptor = -1
    try:
        for part in path.parent.parts[1:]:
            facts = os.fstat(parent)
            refuse(facts.st_uid == 0 and not facts.st_mode & 0o022)
            child = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent
            )
            os.close(parent)
            parent = child
        facts = os.fstat(parent)
        refuse(facts.st_uid == 0 and not facts.st_mode & 0o022)
        descriptor = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent
        )
        before = os.fstat(descriptor)
        refuse(
            stat.S_ISREG(before.st_mode)
            and before.st_uid == 0
            and not before.st_mode & 0o022
            and before.st_nlink == 1
            and 0 < before.st_size <= maximum
        )
        body = bytearray()
        while len(body) <= maximum:
            part = os.read(descriptor, min(65536, maximum + 1 - len(body)))
            if not part:
                break
            body.extend(part)
        after = os.fstat(descriptor)
        fields = (
            "st_dev",
            "st_ino",
            "st_mode",
            "st_uid",
            "st_gid",
            "st_nlink",
            "st_size",
            "st_mtime_ns",
            "st_ctime_ns",
        )
        refuse(
            len(body) == before.st_size
            and all(getattr(before, key) == getattr(after, key) for key in fields)
        )
        leaf = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        refuse((leaf.st_dev, leaf.st_ino) == (before.st_dev, before.st_ino))
        return bytes(body)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        os.close(parent)


def load_modules():
    """Root protection precedes import; selected-index hashes precede admission."""
    modules, hashes = {}, {}
    work = {"files": 0, "bytes": 0}
    for name in (
        "host_protocol",
        "host_selinux",
        "host_policy",
        "host_peer",
        "host_configuration",
        "host_actions",
        "authority_guard",
    ):
        path = LIBRARY / (name + ".py")
        body = trusted_read(path)
        work["files"] += 1
        work["bytes"] += len(body)
        module = types.ModuleType("hfcache_protected_" + name)
        module.__file__ = str(path)
        sys.modules[module.__name__] = module
        exec(compile(body, str(path), "exec"), module.__dict__)  # noqa: S102 - captured protected fixed code
        modules[name] = module
        hashes[name] = hashlib.sha256(body).hexdigest()
    modules["host_policy"].__dict__["_authority_guard"] = modules["authority_guard"]
    body = trusted_read(Path(__file__))
    work["files"] += 1
    work["bytes"] += len(body)
    hashes["helper_daemon"] = hashlib.sha256(body).hexdigest()
    return modules, hashes, work


def verify_bootstrap(snapshot, hashes):
    bindings = snapshot.deployment["bindings"]
    expected = {
        "helper_daemon": "helper_daemon",
        "host_policy": "helper_policy_module",
        "host_protocol": "helper_protocol_module",
        "host_peer": "helper_peer_module",
        "host_configuration": "helper_configuration_module",
        "host_actions": "helper_actions_module",
        "host_selinux": "helper_selinux_module",
        "authority_guard": "helper_authority_module",
    }
    refuse(all(hashes[name] == bindings[role] for name, role in expected.items()))


def own_start_ticks():
    body = Path("/proc/self/stat").read_text()
    return int(body.rpartition(") ")[2].split()[19])


def current_boot():
    body = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    refuse(str(uuid.UUID(body)) == body)
    return body


def parent_descriptor(gid):
    """Create only our fixed empty parent; never replace an unexplained entry."""
    path = PARENT.parent
    outer = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in path.parts[1:]:
            facts = os.fstat(outer)
            refuse(facts.st_uid == 0 and not facts.st_mode & 0o022)
            child = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=outer
            )
            os.close(outer)
            outer = child
        facts = os.fstat(outer)
        refuse(facts.st_uid == 0 and not facts.st_mode & 0o022)
        try:
            facts = os.stat(PARENT.name, dir_fd=outer, follow_symlinks=False)
        except FileNotFoundError:
            original_gid = os.getegid()
            try:
                os.setegid(gid)
                os.mkdir(PARENT.name, PARENT_MODE, dir_fd=outer)
            finally:
                os.setegid(original_gid)
            os.chmod(PARENT.name, PARENT_MODE, dir_fd=outer, follow_symlinks=False)
            facts = os.stat(PARENT.name, dir_fd=outer, follow_symlinks=False)
        refuse(
            stat.S_ISDIR(facts.st_mode)
            and facts.st_uid == 0
            and facts.st_gid == gid
            and stat.S_IMODE(facts.st_mode) == PARENT_MODE
        )
        parent = os.open(
            PARENT.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=outer
        )
        try:
            opened = os.fstat(parent)
            refuse((opened.st_dev, opened.st_ino) == (facts.st_dev, facts.st_ino))
            with os.scandir(parent) as entries:
                refuse(next(entries, None) is None)
        except BaseException:
            os.close(parent)
            raise
        return parent
    finally:
        os.close(outer)


def write_binding(parent, binding, gid):
    raw = json.dumps(binding, sort_keys=True, separators=(",", ":")).encode("ascii")
    refuse(len(raw) <= MAX_BINDING_BYTES)
    descriptor = -1
    original_gid = os.getegid()
    try:
        os.setegid(gid)
        descriptor = os.open(
            BINDING_NAME,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            BINDING_MODE,
            dir_fd=parent,
        )
    finally:
        os.setegid(original_gid)
    try:
        os.fchmod(descriptor, BINDING_MODE)
        offset = 0
        while offset < len(raw):
            wrote = os.write(descriptor, raw[offset:])
            refuse(wrote > 0)
            offset += wrote
        os.fsync(descriptor)
        facts = os.fstat(descriptor)
        refuse(
            facts.st_uid == 0
            and facts.st_gid == gid
            and stat.S_IMODE(facts.st_mode) == BINDING_MODE
        )
        os.fsync(parent)
        return (facts.st_dev, facts.st_ino)
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def remove_owned(parent, name, identity):
    """A substituted or missing inode is preserved; absence is not ownership."""
    if identity is None:
        return
    try:
        facts = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    if (facts.st_dev, facts.st_ino) == identity:
        os.unlink(name, dir_fd=parent)
        os.fsync(parent)


def notify_manager(message, *, timeout):
    address = os.environ.get("NOTIFY_SOCKET")
    if address is None:
        return False
    refuse(
        0 < len(address) <= MAX_NOTIFY_BYTES and "\0" not in address and address[0] in ("/", "@")
    )
    target = "\0" + address[1:] if address.startswith("@") else address
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notification:
        notification.settimeout(timeout)
        refuse(notification.sendto(message, target) == len(message))
    return True


def notify_ready(*, timeout=2):
    notify_manager(b"READY=1", timeout=timeout)


class RootlessCustodyListener:
    """Private helper-owned bridge. Unknown ownership preserves the exact name."""

    def __init__(self, protocol, launch):
        refuse(type(launch) is protocol.RootlessCustodyLaunch)
        launch.__post_init__()
        expected = launch.broker
        refuse(expected.pid != os.getpid() and expected.security_label == _PROVIDER_BROKER_CONTEXT)
        expected.__post_init__()
        self.protocol, self.expected = protocol, expected
        self.pid = os.getpid()
        self.disposable = launch.disposable
        self.path = Path(launch.custody_address)
        self.parent, self.ancestry = custody_parent(self.path.parent, path_only=self.disposable)
        self.listener = None
        self.identity = None
        self.mutex = threading.Lock()
        self.held = False
        self.spent = False
        self.enrolled = None
        self.policy_fd = -1
        self.status_request = protocol.HostRequest(launch.attempt_id.hex(), "status")
        try:
            self._open()
        except BaseException:
            self.held = True
            self.close()
            raise

    def _open(self):
        """Bind only during protected startup, before any accepted worker exists."""
        self.validate_parent()
        with contextlib.suppress(FileNotFoundError):
            os.stat(self.path.name, dir_fd=self.parent, follow_symlinks=False)
            refuse(False)  # noqa: FBT003 - every unexplained existing entry is retained
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.protocol.configure_rootless_custody_listener(self.listener)
        previous = os.umask(0o177)
        try:
            self.listener.bind(f"/proc/self/fd/{self.parent}/{self.path.name}")
        finally:
            os.umask(previous)
        self.identity = self._identity()
        self.validate()
        self.listener.listen(1)
        self.listener.setblocking(False)  # noqa: FBT003 - socket C API

    def validate_parent(self):
        refuse(os.getpid() == self.pid)
        current, ancestry = custody_parent(self.path.parent, path_only=self.disposable)
        try:
            if self.disposable:
                refuse(stat.S_IMODE(os.fstat(current).st_mode) == PARENT_MODE)
                refuse(
                    os.getxattr(f"/proc/self/fd/{current}/.", "security.selinux").removesuffix(
                        b"\0"
                    )
                    == self.protocol.FIXTURE_CUSTODY_PARENT_LABEL
                )
            refuse(
                ancestry == self.ancestry
                and (*custody_directory(self.parent), custody_mount(self.parent)) == ancestry[-1]
            )
        finally:
            os.close(current)

    def _identity(self):
        facts = os.stat(self.path.name, dir_fd=self.parent, follow_symlinks=False)
        refuse(
            stat.S_ISSOCK(facts.st_mode)
            and custody_root(facts)
            and facts.st_nlink == 1
            and stat.S_IMODE(facts.st_mode) == _CUSTODY_SOCKET_MODE
        )
        address = f"/proc/self/fd/{self.parent}/{self.path.name}"
        refuse(custody_label(address) == _CUSTODY_SOCKET_CONTEXT)
        return (facts.st_dev, facts.st_ino, facts.st_ctime_ns)

    def validate(self):
        self.validate_parent()
        refuse(self.identity is not None and self._identity() == self.identity)

    def transfer(self, daemon, exchange, snapshot, first_peer):
        """Consume at most one ready connection in the existing authenticated worker."""
        refuse(os.getpid() == self.pid)
        if exchange.request != self.status_request:
            return
        if not self.mutex.acquire(blocking=False):
            return
        try:
            if self.held or self.spent or daemon.stop.is_set():
                return
            self.spent = True
            try:
                connection, _ = self.listener.accept()
            except BlockingIOError:
                return
            except BaseException:
                self.held = True
                raise
            try:
                with connection:
                    deadline = min(
                        exchange.budget.deadline,
                        snapshot.budget.deadline_ns / 10**9,
                    )
                    self.validate()
                    require_current = None
                    if self.enrolled is not None:
                        digest, identity, expires = self.enrolled
                        snapshot.require_custody_policy(digest, identity)
                        now = time.monotonic()
                        available = (expires - time.clock_gettime_ns(time.CLOCK_BOOTTIME)) / 1e9
                        refuse(available > 0)
                        deadline = min(deadline, now + available)

                        def require_current():
                            snapshot.require_custody_policy(digest, identity)
                            refuse(
                                not daemon.stop.is_set()
                                and time.clock_gettime_ns(time.CLOCK_BOOTTIME) < expires
                            )

                    offer = daemon.retain_rootless_provider_peer(
                        exchange, snapshot, first_peer, deadline=deadline
                    )
                    refuse(not daemon.stop.is_set())
                    transfer_deadline = offer.export(
                        connection,
                        self.expected,
                        deadline=deadline,
                        require_current=require_current,
                    )
                    self.protocol.wait_rootless_custody_disconnect(
                        connection, deadline=transfer_deadline
                    )
                    exchange.peer.check()
                    self.validate()
            except BaseException:
                self.held = True
                raise
        finally:
            self.mutex.release()

    def close(self):
        """Run only after owned workers drain. Never retry uncertain close or unlink."""
        refuse(os.getpid() == self.pid)
        listener, self.listener = self.listener, None
        try:
            if listener is not None:
                listener.close()
            if self.identity is not None and not self.held:
                self.validate()
                os.unlink(self.path.name, dir_fd=self.parent)
        finally:
            self.identity = None
            parent, self.parent = self.parent, -1
            policy_fd, self.policy_fd = self.policy_fd, -1
            try:
                if parent >= 0:
                    os.close(parent)
            finally:
                if policy_fd >= 0:
                    os.close(policy_fd)


_CUSTODY_SOCKET_MODE = 0o600
_CUSTODY_SOCKET_CONTEXT = b"system_u:object_r:hfcache_host_helper_provider_custody_t:s0"
_PROVIDER_BROKER_CONTEXT = b"system_u:system_r:hfcache_storage_provider_broker_t:s0"
_CUSTODY_LOCAL_FILESYSTEMS = frozenset(
    {b"btrfs", b"ext2", b"ext3", b"ext4", b"overlay", b"tmpfs", b"xfs"}
)


def custody_root(facts):
    return facts.st_uid == facts.st_gid == 0


def custody_label(address):
    return os.getxattr(address, "security.selinux", follow_symlinks=False).removesuffix(b"\0")


def custody_directory(descriptor):
    facts = os.fstat(descriptor)
    refuse(stat.S_ISDIR(facts.st_mode) and custody_root(facts) and not facts.st_mode & 0o022)
    return (facts.st_dev, facts.st_ino, facts.st_mode, facts.st_uid, facts.st_gid)


def custody_mount(descriptor):
    # Verify the mount actually reached through this FD, including overmounts.
    path = Path(f"/proc/thread-self/fdinfo/{descriptor}")
    with path.open("rb") as handle:
        info = handle.read(MAX_BINDING_BYTES + 1)
    refuse(0 < len(info) <= MAX_BINDING_BYTES)
    ids = [line.split()[1:] for line in info.splitlines() if line.startswith(b"mnt_id:")]
    refuse(len(ids) == 1 and len(ids[0]) == 1 and ids[0][0].isdigit())
    with Path("/proc/thread-self/mountinfo").open("rb") as handle:
        raw = handle.read(MAX_MODULE_BYTES + 1)
    refuse(0 < len(raw) <= MAX_MODULE_BYTES)
    rows = [
        line.partition(b" - ")[2].split()
        for line in raw.splitlines()
        if line.split(maxsplit=1)[0] == ids[0][0]
    ]
    refuse(len(rows) == 1 and rows[0] and rows[0][0] in _CUSTODY_LOCAL_FILESYSTEMS)
    return ids[0][0]


def custody_parent(path, *, path_only=False):
    refuse(path.is_absolute())
    flags = (
        (os.O_PATH if path_only else os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    )
    descriptor = os.open("/", flags)
    try:
        ancestry = [custody_directory(descriptor)]
        for part in path.parts[1:]:
            child = os.open(part, flags, dir_fd=descriptor)
            parent, descriptor = descriptor, child
            os.close(parent)
            ancestry.append(custody_directory(descriptor))
        ancestry[-1] += (custody_mount(descriptor),)
        result, descriptor = descriptor, -1
        return result, tuple(ancestry)
    finally:
        if descriptor >= 0:
            os.close(descriptor)


class HostDaemon:
    """Eight reserved exchanges, no queued inspection jobs or arbitrary effects."""

    def __init__(self, modules, hashes):
        self.protocol = modules["host_protocol"]
        self.policy = modules["host_policy"]
        self.peers = modules["host_peer"]
        self.configuration = modules["host_configuration"]
        self.actions = modules["host_actions"]
        self.labels = modules["host_selinux"]
        self.authority_guard = modules.get("authority_guard")
        self.hashes = hashes
        self.stop = threading.Event()
        self.capacity = threading.BoundedSemaphore(MAX_EXCHANGES)
        self.journal_capacity = threading.BoundedSemaphore(2)
        self.executor = ThreadPoolExecutor(
            max_workers=MAX_EXCHANGES, thread_name_prefix="hfcache-host-read"
        )
        self.effect_mutex = threading.Lock()
        self.effects = 0
        self.reviewing = False
        self.parent = -1
        self.deployment_sha256: str | None = None
        self.socket_identity: tuple[int, int] | None = None
        self.binding_identity: tuple[int, int] | None = None
        self.provider_custody: RootlessCustodyListener | None = None

    def dispatch_operation(self, request, authority):
        effect = request.operation in {"config-apply", "schedule-change", "observer-stop"}
        if effect:
            with self.effect_mutex:
                refuse(not self.reviewing)
                self.effects += 1
        try:
            return self._dispatch_operation(request, authority)
        finally:
            if effect:
                with self.effect_mutex:
                    self.effects -= 1

    def _dispatch_operation(self, request, authority):
        plain = {
            "status": authority.status,
            "config-read": lambda: self.policy.read_config_base(authority, request.body),
            "config-prepare": lambda: self.policy.prepare_configuration(authority, request.body),
            "observer-status": lambda: self.actions.read_sync_observer(
                self.policy, authority, request.body
            ),
        }
        methods = {
            "config-apply": self.configuration.apply_configuration,
            "config-outcome": self.configuration.read_configuration_outcome,
            "schedule-validate": self.actions.validate_schedule,
            "schedule-change": self.actions.change_schedule,
            "schedule-outcome": self.actions.read_schedule_outcome,
            "observer-stop": self.actions.stop_sync_observer,
            "observer-outcome": self.actions.read_observer_outcome,
        }
        if request.operation in plain:
            return plain[request.operation]()
        if request.operation in methods:
            return methods[request.operation](self.policy, authority, request.body)
        if request.operation == "journal-read":
            return self.read_journal(authority, request.body)
        raise self.protocol.HostProtocolError(_OPERATION_DENIED)

    def read_journal(self, authority, body):
        if not self.journal_capacity.acquire(blocking=False):
            reason = "busy"
            raise self.policy.InspectionError(reason)
        try:
            return self.actions.read_journal(self.policy, authority, body)
        finally:
            self.journal_capacity.release()

    def exchange(self, connection):  # noqa: PLR0915 - authenticated bounded exchange/review ownership
        snapshot: Any = None
        first_peer: Any = None
        try:

            def authenticate(peer, seconds):
                nonlocal snapshot, first_peer
                if snapshot is None:
                    budget = self.policy.InspectionBudget(
                        deadline_ns=time.monotonic_ns() + int(seconds * 1_000_000_000)
                    )
                    snapshot = self.policy.inspect_authority(budget=budget, host_labels=self.labels)
                    refuse(snapshot.deployment_sha256 == self.deployment_sha256)
                    verify_bootstrap(snapshot, self.hashes)
                    first_peer = self.peers.authenticate(
                        snapshot,
                        peer,
                        remaining_seconds=min(seconds, snapshot.budget.remaining(15.0)),
                    )
                else:
                    snapshot.budget.deadline_ns = min(
                        snapshot.budget.deadline_ns,
                        time.monotonic_ns() + int(seconds * 1_000_000_000),
                    )
                    self.policy.revalidate(snapshot)
                    verify_bootstrap(snapshot, self.hashes)
                    self.peers.revalidate(
                        first_peer,
                        snapshot,
                        peer,
                        remaining_seconds=min(seconds, snapshot.budget.remaining(15.0)),
                    )
                return snapshot

            def dispatch(request, authority, seconds):
                authority.budget.deadline_ns = min(
                    authority.budget.deadline_ns, time.monotonic_ns() + int(seconds * 1_000_000_000)
                )
                self.policy.revalidate(authority)
                if request.operation == "intent-review":
                    with self.effect_mutex:
                        refuse(not self.reviewing and self.effects == 0)
                        self.reviewing = True
                    try:
                        locks = self.policy.review_intent_locks(authority, first_peer.pid)
                        status = authority.status()
                        refuse(status["state"] in {"supported", "guarded"})
                        for name, unit in status["facts"]["units"].items():
                            refuse(unit["active"] in {"inactive", "failed"})
                            refuse(
                                unit["unit_file"] in {"masked", "masked-runtime"}
                                or name.endswith(".timer")
                            )
                        workers = self.peers.intent_review(authority, remaining_seconds=seconds)
                        configuration = self.configuration.review_intent_history(
                            self.policy, authority
                        )
                        actions = self.actions.review_intent_history(self.policy, authority)
                        self.policy.revalidate(authority)
                        refuse(self.policy.review_intent_locks(authority, first_peer.pid) == locks)
                        return {
                            "schema_version": 1,
                            "archive_id": authority.archive_id,
                            "deployment_sha256": authority.deployment_sha256,
                            "policy_sha256": authority.policy_sha256,
                            "effects_sha256": hashlib.sha256(
                                json.dumps(
                                    {
                                        "configuration": configuration,
                                        "actions": actions,
                                        "executors": workers,
                                    },
                                    sort_keys=True,
                                ).encode()
                            ).hexdigest(),
                            "helper_instance": {
                                "pid": os.getpid(),
                                "start_ticks": own_start_ticks(),
                            },
                            **locks,
                        }
                    finally:
                        with self.effect_mutex:
                            self.reviewing = False
                return self.dispatch_operation(request, authority)

            with connection:
                with self.protocol.receive_exchange(connection, authenticate) as exchange:
                    self._transfer_provider_custody(exchange, snapshot, first_peer)
                    try:
                        body = exchange.dispatch(dispatch)
                    except self.policy.InspectionError as error:
                        if error.reason not in {
                            _OPERATION_DENIED,
                            "config-conflict",
                            "invalid-request",
                            "host-conflict",
                            "busy",
                        }:
                            raise
                        exchange.respond(
                            outcome="unavailable" if error.reason == "busy" else "denied",
                            body={},
                            reason=error.reason,
                        )
                    else:
                        exchange.respond(outcome="ok", body=body)
        except Exception as error:  # noqa: BLE001 - unknown failures close; safe operator metadata only
            expected = isinstance(error, self.protocol.HostProtocolError) and error.reason in {
                "invalid-request",
                "peer-refused",
            }
            if not expected:
                log_failure(error, "serve")
            return
        finally:
            connection.close()
            self.capacity.release()

    def _transfer_provider_custody(self, exchange, snapshot, first_peer):
        if self.provider_custody is None:
            return
        try:
            self.provider_custody.transfer(self, exchange, snapshot, first_peer)
        except Exception as error:  # noqa: BLE001 - hold private endpoint; ordinary API is independent
            log_failure(error, "serve")

    def retain_rootless_provider_peer(self, exchange, snapshot, first_peer, *, deadline=None):
        """Private hook for a separately approved custody endpoint, never a host request."""
        refuse(type(exchange) is self.protocol.Exchange and exchange.context is snapshot)
        refuse(type(snapshot) is self.policy.AuthoritySnapshot)
        refuse(type(first_peer) is self.peers.PeerProof)
        refuse(snapshot.profile == first_peer.profile == "rootless")
        refuse(snapshot.deployment["profile_evidence"]["archive_mode"] == "manual-writer")
        refuse(self.deployment_sha256 == snapshot.deployment_sha256 == first_peer.deployment_sha256)
        refuse(
            snapshot.api_principal == (exchange.peer.credentials.uid, exchange.peer.credentials.gid)
        )
        refuse(first_peer.pid == exchange.peer.credentials.pid)
        verify_bootstrap(snapshot, self.hashes)
        self.policy.revalidate(snapshot)
        exchange.budget.inspect(
            lambda seconds: self.peers.revalidate(
                first_peer,
                snapshot,
                exchange.peer,
                remaining_seconds=min(
                    seconds,
                    snapshot.budget.remaining(15.0),
                    self.protocol.remaining(deadline) if deadline is not None else seconds,
                ),
            )
        )
        exchange.peer.check()
        return exchange.retain_rootless_custody(
            snapshot, observation_deadline_ns=snapshot.budget.deadline_ns
        )

    def _start_provider_custody(self, startup, launch):
        if launch is None:
            return
        refuse(
            startup.profile == "rootless"
            and startup.deployment["profile_evidence"]["archive_mode"] == "manual-writer"
        )
        self.provider_custody = RootlessCustodyListener(self.protocol, launch)

    def _close_provider_custody(self):
        if self.provider_custody is not None:
            self.provider_custody.close()

    def _enrolled_provider_startup(self, pending, generation):
        """Observe one authorized publication before accepting any worker."""
        if not pending.pending_provider_custody():
            return pending
        deadline = min(time.monotonic() + 2, pending.budget.deadline_ns / 1e9)
        with contextlib.closing(self.policy.PendingProviderPolicy(pending)) as publication:
            if not notify_manager(
                b"STATUS=Provider enrollment " + generation.encode("ascii"),
                timeout=pending.budget.remaining(2),
            ):
                self.policy.revalidate(pending)
                return pending
            while not self.stop.is_set() and time.monotonic() < deadline:
                startup = publication.replacement()
                if startup is not None:
                    verify_bootstrap(startup, self.hashes)
                    if not self.stop.is_set():
                        self._arm_enrolled_broker(startup, generation)
                        # An optional broker refusal must never downgrade a
                        # concurrent policy replacement into a usable binding.
                        startup.require_custody_policy(
                            startup.policy_sha256, startup.custody_policy_identity()
                        )
                    return startup
                self.stop.wait(min(0.05, max(0, deadline - time.monotonic())))
            if not self.stop.is_set():
                # A fully verified replacement that missed the private window can
                # still supply its ordinary, unchanged administrative permissions.
                fresh = publication.replacement()
                if fresh is not None:
                    return fresh
                self.policy.revalidate(pending)
        return pending

    def _arm_enrolled_broker(self, startup, generation):
        grant = startup.provider_custody_grant()
        refuse(grant is not None and self.provider_custody is None)
        measured = {"pid": os.getpid(), "start_ticks": own_start_ticks(), "generation": generation}
        now = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
        if not (
            grant["boot_id"] == current_boot()
            and grant["helper"] == measured
            and now < grant["expires_boottime_ns"] <= now + 60_000_000_000
        ):
            return
        broker = grant["broker"]
        try:
            refuse(broker["pid"] != measured["pid"])
            peer = self.protocol.RootlessCustodyPeer(
                broker["pid"], broker["start_ticks"], broker["cgroup"], _PROVIDER_BROKER_CONTEXT
            )

            def account(body):
                startup.budget.consume(files=1, size=len(body))

            peer.require_generation(account=account)
            status = startup_security_read(Path(f"/proc/{peer.pid}/status"), owner={0})
            account(status)
            for role in (b"Uid:", b"Gid:"):
                values = [line.split()[1:] for line in status.splitlines() if line.startswith(role)]
                refuse(values == [[b"0", b"0", b"0", b"0"]])
            label = startup_security_read(Path(f"/proc/{peer.pid}/attr/current"), owner={0})
            account(label)
            refuse(label in {peer.security_label + tail for tail in (b"", b"\0", b"\n")})
            peer.require_generation(account=account)
            startup.require_custody_policy(startup.policy_sha256, startup.custody_policy_identity())
            launch = self.protocol.RootlessCustodyLaunch(
                peer,
                bytes.fromhex(grant["attempt_id"]),
                disposable=startup.disposable_provider_custody(),
            )
            if (
                self.stop.is_set()
                or time.clock_gettime_ns(time.CLOCK_BOOTTIME) >= grant["expires_boottime_ns"]
            ):
                return
            startup.budget.remaining()
            private_policy = startup.pin_custody_policy()
            try:
                self._start_provider_custody(startup, launch)
            except BaseException:
                os.close(private_policy)
                raise
            self.provider_custody.policy_fd = private_policy
            self.provider_custody.enrolled = (
                startup.policy_sha256,
                startup.custody_policy_identity(),
                grant["expires_boottime_ns"],
            )
        except (OSError, ValueError, self.protocol.HostProtocolError) as error:
            # Only private registration is unavailable. Ownership uncertainty in
            # listener startup preserves its exact private socket for inspection.
            log_failure(error, "serve")

    def serve(self, *, provider_launch=None, started_at=None, bootstrap_work=None):  # noqa: PLR0912, PLR0915 - ordered startup and owned drain
        refuse(os.getuid() == os.geteuid() == 0 and os.getgid() == os.getegid() == 0)
        started = time.monotonic() if started_at is None else started_at
        budget = self.policy.InspectionBudget(
            deadline_ns=int(started * 1e9) + self.policy.MAX_INSPECTION_NS
        )
        if bootstrap_work is not None:
            budget.consume(files=bootstrap_work["files"], size=bootstrap_work["bytes"])
        startup = self.policy.inspect_authority(budget=budget, host_labels=self.labels)
        verify_bootstrap(startup, self.hashes)
        generation = uuid.uuid4().hex
        self.deployment_sha256 = startup.deployment_sha256
        gid = startup.api_principal[1]
        self.parent = parent_descriptor(gid)
        parent = os.fstat(self.parent)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        guarded_directory = -1
        try:
            if provider_launch is None:
                startup = self._enrolled_provider_startup(startup, generation)
            else:
                refuse(not provider_launch.disposable)
                self._start_provider_custody(startup, provider_launch)
            if self.stop.is_set():
                return
            self.protocol.configure_listener(listener)
            original_gid = os.getegid()
            try:
                os.setegid(gid)
                listener.bind(f"/proc/self/fd/{self.parent}/{SOCKET_NAME}")
            finally:
                os.setegid(original_gid)
            facts = os.stat(SOCKET_NAME, dir_fd=self.parent, follow_symlinks=False)
            self.socket_identity = (facts.st_dev, facts.st_ino)
            refuse(stat.S_ISSOCK(facts.st_mode) and facts.st_uid == 0 and facts.st_gid == gid)
            os.chmod(SOCKET_NAME, 0o660, dir_fd=self.parent, follow_symlinks=False)
            binding = {
                "schema_version": 1,
                "boot_id": current_boot(),
                "helper_generation": generation,
                "deployment_sha256": startup.deployment_sha256,
                "policy_sha256": startup.policy_sha256,
                "parent": {
                    "device": parent.st_dev,
                    "inode": parent.st_ino,
                    "uid": 0,
                    "gid": gid,
                    "mode": 0o750,
                },
                "helper": {
                    "pid": os.getpid(),
                    "start_ticks": own_start_ticks(),
                    "uid": 0,
                    "gid": 0,
                },
            }
            if startup.profile == "rootless" and (
                enrollment := startup.owner_registration_binding()
            ):
                binding.update(schema_version=2, provider_owner_registration=enrollment)
                if startup.stock_provider_custody() and self.provider_custody is not None:
                    refuse(self.provider_custody.enrolled is not None)
                    marker = self.authority_guard.attest_stock_marker(gid)
                    binding.update(schema_version=3, stock_marker_sha256=marker)
            elif startup.profile == "rootless" and startup.guarded_legacy_runtime(parent.st_dev):
                guarded_directory = self.authority_guard.guarded_legacy_directory(projected=False)
                proof = self.authority_guard.guarded_legacy_parent(
                    guarded_directory, gid, projected=False
                )
                if proof is not None:
                    binding.update(schema_version=4, guarded_legacy_parent_sha256=proof)
            self.binding_identity = write_binding(self.parent, binding, gid)
            listener.listen(MAX_EXCHANGES)
            listener.settimeout(0.2)
            notify_ready(timeout=budget.remaining(2))
            while not self.stop.is_set():
                try:
                    connection, _ = listener.accept()
                except TimeoutError:
                    continue
                if not self.capacity.acquire(blocking=False):
                    connection.close()
                    continue
                try:
                    self.executor.submit(self.exchange, connection)
                except BaseException:
                    self.capacity.release()
                    connection.close()
                    raise
        finally:
            try:
                self._close_listeners(listener)
            finally:
                if guarded_directory >= 0:
                    os.close(guarded_directory)

    def _close_listeners(self, listener):
        try:
            listener.close()
        finally:
            # Timeout is not drainage. Leave the process/slot owned until every
            # read inspector actually exits; the unit has no forced stop limit.
            self.executor.shutdown(wait=True, cancel_futures=False)
            try:
                self._close_provider_custody()
            finally:
                remove_owned(self.parent, SOCKET_NAME, self.socket_identity)
                remove_owned(self.parent, BINDING_NAME, self.binding_identity)
                os.close(self.parent)
                self.parent = -1


def failure_metadata(error, operation):
    """Decision150: bounded code locations only, including suppressed contexts."""
    if operation not in {
        "serve",
        "observe-peer",
        "observe-stock-peer",
        "observe-guard",
        "observe-intent-locks",
        "observe-engine",
        "observer-stop-child",
    }:
        operation = "unknown"
    protected = {str(Path(__file__)): "host-helper"}
    protected.update(
        {
            str(LIBRARY / (name + ".py")): name
            for name in (
                "host_peer",
                "host_policy",
                "host_protocol",
                "host_configuration",
                "host_actions",
                "host_selinux",
                "authority_guard",
            )
        }
    )
    classes = {
        kind: kind.__name__
        for kind in vars(builtins).values()
        if isinstance(kind, type) and issubclass(kind, Exception)
    }
    pending = [error]
    seen = set()
    records = []
    while pending and len(records) < MAX_FAILURE_ERRORS:
        current = pending.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        error_class = next(
            (classes[kind] for kind in type(current).__mro__ if kind in classes), "Exception"
        )
        number = current.errno if isinstance(current, OSError) else None
        if type(number) is not int or not 0 <= number <= MAX_FAILURE_ERRNO:
            number = None
        frames = []
        trace = current.__traceback__
        for _ in range(MAX_FAILURE_TRACEBACK):
            if trace is None:
                break
            code = trace.tb_frame.f_code
            module = protected.get(code.co_filename)
            name = code.co_name
            if (
                module is not None
                and len(frames) < MAX_FAILURE_FRAMES
                and (
                    name == "<module>"
                    or (
                        name.isascii() and name.isidentifier() and len(name) <= MAX_FAILURE_FUNCTION
                    )
                )
                and 0 < trace.tb_lineno <= MAX_FAILURE_LINE
            ):
                frames.append({"module": module, "function": name, "line": trace.tb_lineno})
            trace = trace.tb_next
        records.append({"error_class": error_class, "errno": number, "frames": frames})
        pending.extend(
            linked
            for linked in (current.__cause__, current.__context__)
            if isinstance(linked, BaseException)
        )
    return {"operation": operation, "errors": records}


def log_failure(error, operation):
    """Operator stderr only; logging must never replace the original exit status."""
    try:
        sys.stderr.write(
            "protected host helper unavailable; preserve state and inspect fixed prerequisites\n"
        )
        body = json.dumps(
            failure_metadata(error, operation), separators=(",", ":"), ensure_ascii=True
        )
        if len(body) <= MAX_FAILURE_BYTES:
            sys.stderr.write("protected host helper failure " + body + "\n")
    except Exception:  # noqa: BLE001 - unavailable stderr must not replace the original refusal
        return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation",
        nargs="?",
        choices=(
            "serve",
            "observe-peer",
            "observe-stock-peer",
            "observe-guard",
            "observe-intent-locks",
            "observe-engine",
        ),
    )
    parser.add_argument("--observer-stop-child", action="store_true")
    args = parser.parse_args()
    if args.observer_stop_child == (args.operation is not None):
        parser.error("choose exactly one fixed helper operation")
    operation = "observer-stop-child" if args.observer_stop_child else args.operation
    try:
        started_at = time.monotonic()
        if operation in {"serve", "observe-guard", "observe-intent-locks", "observer-stop-child"}:
            refuse(os.getuid() == os.geteuid() == 0)
        security_work = require_startup_domain()
        startup_work = clear_startup_capabilities()
        for key in ("files", "bytes"):
            startup_work[key] += security_work[key]
        modules, hashes, bootstrap_work = load_modules()
        for key in ("files", "bytes"):
            bootstrap_work[key] += startup_work[key]
        if operation == "observer-stop-child":
            result = modules["host_actions"].observer_signal_child(
                modules["host_policy"],
                host_labels=modules["host_selinux"],
                bootstrap_hashes=hashes,
                bootstrap_work=bootstrap_work,
                started_at=started_at,
            )
            body = modules["host_protocol"].encode_object(result)
            refuse(len(body) <= MAX_OBSERVER_BYTES)
            sys.stdout.buffer.write(body + b"\n")
            return 0
        if operation == "observe-engine":
            modules["host_peer"].observe_engine(
                bootstrap_work=bootstrap_work, started_at=started_at
            )
            refuse(False)  # noqa: FBT003 - a fixed exec must replace this child
        if operation == "observe-stock-peer":
            modules["host_peer"].observe_stock_peer(
                modules["host_protocol"].require_procfs_descriptor,
                bootstrap_work=bootstrap_work,
                started_at=started_at,
            )
            return 0
        if operation in {"observe-peer", "observe-guard", "observe-intent-locks"}:
            if operation == "observe-peer":
                observer = modules["host_peer"].observe_peer
            elif operation == "observe-guard":
                observer = modules["host_policy"].observe_guard
            else:
                observer = modules["host_policy"].observe_intent_locks
            result = observer(bootstrap_work=bootstrap_work, started_at=started_at)
            body = modules["host_protocol"].encode_object(result)
            refuse(len(body) <= MAX_OBSERVER_BYTES)
            sys.stdout.buffer.write(body + b"\n")
            return 0
        daemon = HostDaemon(modules, hashes)
        signal.signal(signal.SIGTERM, lambda _signum, _frame: daemon.stop.set())
        signal.signal(signal.SIGINT, lambda _signum, _frame: daemon.stop.set())
        daemon.serve(started_at=started_at, bootstrap_work=bootstrap_work)
    except Exception as error:  # noqa: BLE001 - fixed redacted operator diagnostic only
        log_failure(error, operation)
        return 20
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
