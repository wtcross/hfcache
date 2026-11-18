"""Retained authenticated system/API-bus custody (INV-026, decision179).

Python3.12/stdlib Root TCB. Only closed approved mount operations are public.
Timeouts retain their original connection/reference; no reconnect or replay.
Neither a reference nor JobRemoved is manager/cgroup/mount/SQL stopped proof.
"""

# The connection and its returned reference share a private ownership boundary.
# ruff: noqa: SLF001

from __future__ import annotations

import ctypes
import os
import re
import select
import socket
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, _directory, _local
from hfcache.storage_provider_bus_abi import _Basic, _cstring, _Library, _MessageHandler
from hfcache.storage_provider_protocol import AuthorizedProviderOperation

if TYPE_CHECKING:
    from collections.abc import Callable

_ADDRESS = b"unix:path=/run/dbus/system_bus_socket"
_SOCKET = Path("/run/dbus/system_bus_socket")
_MANAGER = b"org.freedesktop.systemd1"
_INTERFACE = b"org.freedesktop.systemd1.Manager"
_MANAGER_PATH = b"/org/freedesktop/systemd1"
# D-Bus UnixUserID authenticates the connected effective UID. Do not request
# race-prone /proc augmentation to obtain the process's distinct real UID.
_PID_UID_NAME = (1 << 0) | (1 << 4) | (1 << 31)
_CALL_US = 5_000_000
_MAX_REFS = 64
_MAX_JOBS = 256
_MAX_MESSAGES = 64
_KEY = object()


class ProviderBusError(ValueError):
    """Fixed private refusal; never disclose bus error strings or protected data."""


def _need(value: object) -> None:
    if not value:
        raise ProviderBusError


def _ok(result: int) -> None:
    _need(result >= 0)


def _qualify_library(path: Path) -> None:
    _local(path)
    parent = _directory(path.parent, owner_uid=0)
    try:
        info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        _need(info.st_uid == 0)
        name = path.name
        if stat.S_ISLNK(info.st_mode):
            name = os.readlink(name, dir_fd=parent)
            _need(re.fullmatch(r"lib(?:systemd|c)[A-Za-z0-9_.-]+", name) is not None)
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022)
    finally:
        os.close(parent)


@dataclass(frozen=True, slots=True)
class ManagerBusJob:
    job_id: int
    path: str
    unit: str
    result: str


class ManagerBusReference:
    """Original connection-scoped AddRef and job provenance, not stop authority."""

    def __init__(
        self,
        bus: ProtectedSystemManagerBus,
        operation: AuthorizedProviderOperation,
        unit: str,
        purpose: str,
        *,
        _key: object,
    ) -> None:
        _need(_key is _KEY)
        self._bus, self.operation = bus, operation
        self.unit, self.purpose = unit, purpose
        self._job_path: str | None = None
        self.uncertain = True
        self._released = False

    @property
    def bootstrap(self) -> ProtectedProviderBootstrap:
        return self._bus.bootstrap

    @property
    def job_path(self) -> str | None:
        return self._job_path

    def validate(self) -> None:
        self._bus.validate()
        _need(not self._released and self._bus._references.get(self.unit) is self)

    def job(self) -> ManagerBusJob | None:
        self.validate()
        if self.job_path is None:
            return None
        event = self._bus._jobs.get(self.job_path)
        _need(event is None or event.unit == self.unit)
        return event


class ProtectedSystemManagerBus:
    """One PID-bound retained connection, owner and bounded job/reference ledger."""

    def __init__(self, bootstrap: ProtectedProviderBootstrap) -> None:
        _need(type(bootstrap) is ProtectedProviderBootstrap and os.getresuid() == (0, 0, 0))
        bootstrap.validate_protected_inputs()
        for path in (Path("/usr/lib64/libsystemd.so.0"), Path("/usr/lib64/libc.so.6")):
            _qualify_library(path)
        _local(_SOCKET)
        parent = _directory(_SOCKET.parent, owner_uid=0)
        try:
            info = os.stat(_SOCKET.name, dir_fd=parent, follow_symlinks=False)
            _need(stat.S_ISSOCK(info.st_mode) and info.st_uid == 0)
            self._endpoint = info.st_dev, info.st_ino
        finally:
            os.close(parent)
        self.bootstrap, self._library = bootstrap, _Library()
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._bus = ctypes.c_void_p()
        self._failed, self._closed = False, False
        self._references: dict[str, ManagerBusReference] = {}
        self._jobs: dict[str, ManagerBusJob] = {}
        self._slots: list[ctypes.c_void_p] = []
        self._callbacks: list[object] = []
        api = self._library.api
        try:
            _ok(api.sd_bus_new(ctypes.byref(self._bus)))
            _ok(api.sd_bus_set_address(self._bus, _ADDRESS))
            _ok(api.sd_bus_set_bus_client(self._bus, 1))
            _ok(api.sd_bus_set_method_call_timeout(self._bus, _CALL_US))
            _ok(api.sd_bus_start(self._bus))
            self._await_ready()
            self._owner = self._manager_owner()
            self._fd = api.sd_bus_get_fd(self._bus)
            _need(self._fd >= 0 and stat.S_ISSOCK(os.fstat(self._fd).st_mode))
            self._fd_identity = os.fstat(self._fd).st_dev, os.fstat(self._fd).st_ino
            # Keep and qualify the actual transport endpoint; no env discovery.
            with socket.socket(fileno=os.dup(self._fd)) as transport:
                _need(transport.getpeername() == str(_SOCKET))
            self._match(
                "type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',"
                "member='NameOwnerChanged',arg0='org.freedesktop.systemd1'",
                self._owner_changed,
            )
            self._match(
                "type='signal',sender='"
                + self._owner
                + "',interface='org.freedesktop.systemd1.Manager',"
                "member='JobRemoved',path='/org/freedesktop/systemd1'",
                self._job_removed,
            )
            reply = self._call(_MANAGER_PATH, _INTERFACE, b"Subscribe")
            try:
                _need(self._library.at_end(reply))
            finally:
                api.sd_bus_message_unref(reply)
            self.validate()
        except BaseException:
            self._failed = True
            self._close_unreferenced()
            raise

    def _await_ready(self) -> None:
        """Bound authentication itself before any synchronous credentials call.

        sd_bus_call's method timeout starts after its internal readiness wait.
        Keep this initial nonblocking handshake under an external deadline.
        """
        api = self._library.api
        deadline = time.monotonic() + _CALL_US / 1_000_000
        while True:
            _need(time.monotonic() < deadline)
            ready = api.sd_bus_is_ready(self._bus)
            _ok(ready)
            if ready:
                return
            _ok(api.sd_bus_process(self._bus, None))
            if api.sd_bus_is_ready(self._bus) > 0:
                return
            descriptor = api.sd_bus_get_fd(self._bus)
            events = api.sd_bus_get_events(self._bus)
            _need(descriptor >= 0 and events >= 0)
            native_deadline = ctypes.c_uint64()
            _ok(api.sd_bus_get_timeout(self._bus, ctypes.byref(native_deadline)))
            remaining = deadline - time.monotonic()
            if native_deadline.value != 2**64 - 1:
                remaining = min(remaining, native_deadline.value / 1_000_000 - time.monotonic())
            wait_ms = max(0, min(100, int(remaining * 1000)))
            poller = select.poll()
            poller.register(descriptor, events)
            poller.poll(wait_ms)

    def _manager_owner(self) -> str:
        api = self._library.api
        creds = ctypes.c_void_p()
        try:
            _ok(api.sd_bus_get_name_creds(self._bus, _MANAGER, _PID_UID_NAME, ctypes.byref(creds)))
            pid, uid, name = ctypes.c_int(), ctypes.c_uint(), ctypes.c_void_p()
            _ok(api.sd_bus_creds_get_pid(creds, ctypes.byref(pid)))
            _ok(api.sd_bus_creds_get_euid(creds, ctypes.byref(uid)))
            _ok(api.sd_bus_creds_get_unique_name(creds, ctypes.byref(name)))
            value = _cstring(name, 255)
            _need(pid.value == 1 and uid.value == 0 and re.fullmatch(r":[0-9]+\.[0-9]+", value))
            return value
        finally:
            if creds:
                api.sd_bus_creds_unref(creds)

    def _call(
        self,
        path: bytes,
        interface: bytes,
        member: bytes,
        builder: Callable[[ctypes.c_void_p], None] | None = None,
    ) -> ctypes.c_void_p:
        """Internal fixed call sites only; never an RPC or user-selected method."""
        api = self._library.api
        message, reply = ctypes.c_void_p(), ctypes.c_void_p()
        try:
            _need(api.sd_bus_is_ready(self._bus) > 0)
            _ok(
                api.sd_bus_message_new_method_call(
                    self._bus,
                    ctypes.byref(message),
                    self._owner.encode(),
                    path,
                    interface,
                    member,
                )
            )
            if builder is not None:
                builder(message)
            _ok(api.sd_bus_call(self._bus, message, _CALL_US, None, ctypes.byref(reply)))
            _need(_cstring(api.sd_bus_message_get_sender(reply), 255) == self._owner)
        except BaseException:
            if reply:
                api.sd_bus_message_unref(reply)
            raise
        else:
            return reply
        finally:
            if message:
                api.sd_bus_message_unref(message)

    def _match(self, rule: str, handler: Callable[[ctypes.c_void_p], None]) -> None:
        @_MessageHandler
        def callback(message: ctypes.c_void_p, _userdata: object, _error: object) -> int:
            try:
                handler(message)
            except BaseException:  # noqa: BLE001 - exceptions must never unwind through C callback
                self._failed = True
            return 0

        slot = ctypes.c_void_p()
        _ok(
            self._library.api.sd_bus_add_match(
                self._bus, ctypes.byref(slot), rule.encode(), callback, None
            )
        )
        self._callbacks.append(callback)
        self._slots.append(slot)

    def _owner_changed(self, message: ctypes.c_void_p) -> None:
        self._signal(message, "org.freedesktop.DBus", "sss")
        name, old, new = (self._library.read(message, "s") for _ in range(3))
        _need(
            name == _MANAGER.decode()
            and old == new == self._owner
            and self._library.at_end(message)
        )

    def _signal(self, message: ctypes.c_void_p, sender: str, signature: str) -> None:
        api = self._library.api
        _need(_cstring(api.sd_bus_message_get_sender(message), 255) == sender)
        _need(_cstring(api.sd_bus_message_get_signature(message, 1), 255) == signature)

    def _job_removed(self, message: ctypes.c_void_p) -> None:
        self._signal(message, self._owner, "uoss")
        library = self._library
        job, path, unit, result = (library.read(message, kind) for kind in ("u", "o", "s", "s"))
        if not (
            type(job) is int and type(path) is str and type(unit) is str and type(result) is str
        ):
            raise ProviderBusError
        if unit not in self._references:
            return
        _need(
            (path in self._jobs or len(self._jobs) < _MAX_JOBS)
            and re.fullmatch(r"/org/freedesktop/systemd1/job/[1-9][0-9]*", path)
        )
        _need(int(path.rsplit("/", 1)[1]) == job and library.at_end(message))
        event = ManagerBusJob(job, path, unit, result)
        _need(path not in self._jobs or self._jobs[path] == event)
        self._jobs[path] = event

    def _pump(self) -> None:
        api = self._library.api
        for _ in range(_MAX_MESSAGES):
            _need(self._queued() <= _MAX_MESSAGES)
            result = api.sd_bus_process(self._bus, None)
            _ok(result)
            _need(not self._failed)
            if result == 0:
                return
        _need(self._queued() == 0)

    def _queued(self) -> int:
        count = ctypes.c_uint64()
        _ok(self._library.api.sd_bus_get_n_queued_read(self._bus, ctypes.byref(count)))
        return count.value

    def validate(self) -> None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            _need(not self._closed and not self._failed)
            try:
                self.bootstrap.validate_protected_inputs()
                self._pump()
                api = self._library.api
                _need(api.sd_bus_is_open(self._bus) > 0 and api.sd_bus_is_ready(self._bus) > 0)
                _need(api.sd_bus_get_fd(self._bus) == self._fd)
                info = os.fstat(self._fd)
                _need((info.st_dev, info.st_ino) == self._fd_identity)
                named = _SOCKET.stat(follow_symlinks=False)
                _need((named.st_dev, named.st_ino) == self._endpoint)
                _need(self._manager_owner() == self._owner)
                # A synchronous credentials roundtrip can queue matching signals.
                # Observe them before admitting another effect on this epoch.
                self._pump()
                _need(
                    not self._failed
                    and api.sd_bus_is_open(self._bus) > 0
                    and api.sd_bus_is_ready(self._bus) > 0
                    and api.sd_bus_get_fd(self._bus) == self._fd
                )
            except BaseException:
                self._failed = True
                raise

    def _properties(
        self, message: ctypes.c_void_p, values: tuple[tuple[str, str, _Basic], ...]
    ) -> None:
        library = self._library
        library.open(message, "a", "(sv)")
        for name, kind, value in values:
            library.open(message, "r", "sv")
            library.append(message, "s", name)
            library.open(message, "v", kind)
            library.append(message, kind, value)
            library.close(message)
            library.close(message)
        library.close(message)

    def create_archive(self, operation: AuthorizedProviderOperation) -> ManagerBusReference:
        return self._create(operation, purpose="archive")

    def create_control(self, operation: AuthorizedProviderOperation) -> ManagerBusReference:
        return self._create(operation, purpose="initialize-control")

    def _create(
        self, operation: AuthorizedProviderOperation, *, purpose: str
    ) -> ManagerBusReference:
        _need(os.getpid() == self._pid)
        with self._mutex:
            self.validate()
            _need(type(operation) is AuthorizedProviderOperation)
            expected = (
                self.bootstrap.authorize(operation.message)
                if purpose == "archive"
                else self.bootstrap.authorize_control(operation.message)
            )
            _need(operation == expected and operation.message.request is not None)
            request = operation.message.request
            if request is None:
                raise ProviderBusError
            _need(request.target_id != "default" and request.action in {"realize", "initialize"})
            from hfcache.storage_provider_manager import mount_unit_name  # noqa: PLC0415

            if operation.mountpoint is None or operation.server is None or operation.export is None:
                raise ProviderBusError
            unit = mount_unit_name(operation.mountpoint)
            _need(unit not in self._references and len(self._references) < _MAX_REFS)
            reference = ManagerBusReference(self, operation, unit, purpose, _key=_KEY)
            self._references[unit] = reference  # Retain before dispatch or any uncertain reply.
            description = ":".join(
                (
                    "hfcache-provider-initialize-control-v1"
                    if purpose == "initialize-control"
                    else "hfcache-provider-v1",
                    operation.message.controller_id,
                    operation.message.operation_id,
                    operation.message.owner_id,
                    operation.message.request_digest,
                )
            )
            values: tuple[tuple[str, str, _Basic], ...] = (
                ("Description", "s", description),
                ("What", "s", operation.server + ":" + operation.export),
                ("Where", "s", operation.mountpoint),
                ("Type", "s", "nfs"),
                ("Options", "s", ",".join(operation.mount_options)),
                ("Slice", "s", "system.slice"),
                ("ReadWriteOnly", "b", True),
                ("LazyUnmount", "b", False),
                ("ForceUnmount", "b", False),
                ("SloppyOptions", "b", False),
                ("AddRef", "b", True),
            )
            try:
                reference._job_path = self._start_transient(unit, values)
                self.validate()
                reference.uncertain = False
            except Exception:  # noqa: BLE001 - retain submitted/uncertain reference, never retry
                reference.uncertain = True
            return reference

    def _start_transient(self, unit: str, values: tuple[tuple[str, str, _Basic], ...]) -> str:
        def build(message: ctypes.c_void_p) -> None:
            self._library.append(message, "s", unit)
            self._library.append(message, "s", "fail")
            self._properties(message, values)
            self._library.open(message, "a", "(sa(sv))")
            self._library.close(message)

        reply = self._call(_MANAGER_PATH, _INTERFACE, b"StartTransientUnit", build)
        try:
            value = self._library.read(reply, "o")
            if type(value) is not str:
                raise ProviderBusError
            _need(re.fullmatch(r"/org/freedesktop/systemd1/job/[1-9][0-9]*", value))
            _need(self._library.at_end(reply))
            return value
        finally:
            self._library.api.sd_bus_message_unref(reply)

    def _close_unreferenced(self) -> None:
        api = self._library.api
        for slot in self._slots:
            api.sd_bus_slot_unref(slot)
        self._slots.clear()
        if self._bus:
            api.sd_bus_close_unref(self._bus)
            self._bus = ctypes.c_void_p()
        self._callbacks.clear()
        self._closed = True

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            _need(not self._references)
            if not self._closed:
                self._close_unreferenced()
