"""Readonly live native service witness for the selected provider issuer."""

# Provider transport and authenticated system-manager bus own the actual handles.
# ruff: noqa: SLF001

from __future__ import annotations

import ctypes
import hashlib
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_bus import _INTERFACE, _MANAGER_PATH, ProtectedSystemManagerBus
from hfcache.storage_provider_issuer_artifact import (
    INSTALLED_ENTRY,
    ProtectedProviderIssuerArtifact,
)
from hfcache.storage_provider_issuer_maps import MAX_ISSUER_MAP_BYTES, require_issuer_mappings
from hfcache.storage_provider_transport import ProtectedProviderPeer, _PeerPin

if TYPE_CHECKING:
    from collections.abc import Iterator

_NATIVE_UNIT = re.compile(r"hfcache-api(?:-test-[a-f0-9]{12})?\.service")
_UNIT = "org.freedesktop.systemd1.Unit"
_SERVICE = "org.freedesktop.systemd1.Service"
_PROPERTIES = b"org.freedesktop.DBus.Properties"
_INVOCATION_BYTES = 16
_EXEC_START_RECORD = "sasasttttuii"
_MAX_ARGV = 12
_MAX_ARGV_BYTES = 16384


class ProviderIssuerServiceError(ValueError):
    def __init__(self) -> None:
        super().__init__("provider-issuer-service-unverified")


def _need(condition: object) -> None:
    if not condition:
        raise ProviderIssuerServiceError


@dataclass(frozen=True, slots=True)
class _NativeServiceFacts:
    unit: str
    invocation_id: bytes
    control_group: str
    main_pid: int
    argv: tuple[str, ...]


def _service_name(cgroup: str) -> str:
    parent, separator, name = cgroup.rpartition("/")
    _need(parent == "/system.slice" and separator == "/" and _NATIVE_UNIT.fullmatch(name))
    return name


def _require_principal(
    bootstrap: ProtectedProviderBootstrap,
    peer: ProtectedProviderPeer,
    artifact: ProtectedProviderIssuerArtifact | None,
) -> None:
    _need(peer.profile == "native")
    if artifact is None:
        _need(peer.groups == ())
        return
    _need(type(artifact) is ProtectedProviderIssuerArtifact and artifact.bootstrap is bootstrap)
    approval = artifact.approval
    if (installed := approval.installed_service) is not None:
        _need(
            (approval.controller_id, approval.selection_digest)
            == (peer.controller_id, peer.selection_digest)
        )
        _need(_service_name(peer.cgroup) == "hfcache-api.service")
        _need(peer.gid == installed.gid == bootstrap.settings.service_gid)
        _need(peer.groups == installed.groups and peer.security_label == installed.label)
        return
    if (principal := approval.systemd_principal) is None:
        _need(peer.groups == ())
        return
    _need(
        (approval.controller_id, approval.selection_digest)
        == (peer.controller_id, peer.selection_digest)
    )
    _need(principal.epoch_sha256 == hashlib.sha256(bootstrap.admission_epoch()).hexdigest())
    _need(principal.unit == _service_name(peer.cgroup))
    _need(principal.gid == bootstrap.settings.service_gid == peer.gid)
    _need(peer.groups == (principal.gid,))


def _unit_path(bus: ProtectedSystemManagerBus, unit: str) -> bytes:
    library = bus._library
    reply = bus._call(
        _MANAGER_PATH, _INTERFACE, b"GetUnit", lambda message: library.append(message, "s", unit)
    )
    try:
        value = library.read(reply, "o")
        expected = "/org/freedesktop/systemd1/unit/" + unit.replace("-", "_2d").replace(".", "_2e")
        _need(value == expected and library.at_end(reply))
        return expected.encode()
    finally:
        library.api.sd_bus_message_unref(reply)


def _invocation(bus: ProtectedSystemManagerBus, reply: ctypes.c_void_p) -> bytes:
    library = bus._library
    _need(library.enter(reply, "a", "y"))
    result = bytearray()
    for _ in range(_INVOCATION_BYTES):
        value = ctypes.c_uint8()
        _need(library.api.sd_bus_message_read_basic(reply, b"y", ctypes.byref(value)) == 1)
        result.append(value.value)
    _need(library.api.sd_bus_message_at_end(reply, 0) == 1 and any(result))
    library.exit(reply)
    return bytes(result)


@contextmanager
def _property_value(
    bus: ProtectedSystemManagerBus, path: bytes, interface: str, name: str, signature: str
) -> Iterator[ctypes.c_void_p]:
    library = bus._library

    def append(message: ctypes.c_void_p) -> None:
        library.append(message, "s", interface)
        library.append(message, "s", name)

    reply = bus._call(path, _PROPERTIES, b"Get", append)
    try:
        _need(library.enter(reply, "v", signature))
        yield reply
        _need(library.api.sd_bus_message_at_end(reply, 0) == 1)
        library.exit(reply)
        _need(library.at_end(reply))
    finally:
        library.api.sd_bus_message_unref(reply)


def _property(
    bus: ProtectedSystemManagerBus, path: bytes, interface: str, name: str, signature: str
) -> str | int | bool | bytes:
    with _property_value(bus, path, interface, name, signature) as reply:
        return _invocation(bus, reply) if signature == "ay" else bus._library.read(reply, signature)


def _exec_start(bus: ProtectedSystemManagerBus, path: bytes, pid: int) -> tuple[str, ...]:
    """One actual manager ExecStartEx record and a bounded unmodified argument vector."""
    library = bus._library
    with _property_value(bus, path, _SERVICE, "ExecStartEx", f"a({_EXEC_START_RECORD})") as reply:
        _need(library.enter(reply, "a", f"({_EXEC_START_RECORD})"))
        _need(library.enter(reply, "r", _EXEC_START_RECORD))
        executable = library.read(reply, "s")
        _need(type(executable) is str and executable.startswith("/"))
        _need(library.enter(reply, "a", "s"))
        argv: list[str] = []
        total = 0
        while library.api.sd_bus_message_at_end(reply, 0) == 0:
            _need(len(argv) < _MAX_ARGV)
            item = library.read(reply, "s")
            if type(item) is not str:
                raise ProviderIssuerServiceError
            total += len(item.encode("utf-8")) + 1
            _need(0 < total <= _MAX_ARGV_BYTES and bool(item))
            argv.append(item)
        _need(library.api.sd_bus_message_at_end(reply, 0) == 1)
        library.exit(reply)
        _need(bool(argv) and argv[0] == executable)
        _need(library.enter(reply, "a", "s"))
        _need(library.api.sd_bus_message_at_end(reply, 0) == 1)  # No manager exec modifier flags.
        library.exit(reply)
        times = [ctypes.c_uint64() for _ in range(4)]
        for timestamp in times:
            _need(library.api.sd_bus_message_read_basic(reply, b"t", ctypes.byref(timestamp)) == 1)
        _need(all(t.value > 0 for t in times[:2]) and all(t.value == 0 for t in times[2:]))
        _need(library.read(reply, "u") == pid)
        for _ in range(2):
            status = ctypes.c_int32()
            _need(library.api.sd_bus_message_read_basic(reply, b"i", ctypes.byref(status)) == 1)
            _need(status.value == 0)
        _need(library.api.sd_bus_message_at_end(reply, 0) == 1)
        library.exit(reply)
        _need(library.api.sd_bus_message_at_end(reply, 0) == 1)  # One ExecStartEx record.
        library.exit(reply)
        return tuple(argv)


class ProtectedNativeIssuerService:
    """Retain the actual service peer and manager generation, before artifact qualification."""

    def __init__(
        self,
        bootstrap: ProtectedProviderBootstrap,
        bus: ProtectedSystemManagerBus,
        peer: _PeerPin,
        *,
        artifact: ProtectedProviderIssuerArtifact | None = None,
    ) -> None:
        _need(os.getresuid() == (0, 0, 0) and type(bootstrap) is ProtectedProviderBootstrap)
        _need(type(bus) is ProtectedSystemManagerBus and bus.bootstrap is bootstrap)
        _need(type(peer) is _PeerPin)
        peer.require_known()
        settings, expected = bootstrap.settings, peer.expected
        _need(settings.profile == "native")
        _require_principal(bootstrap, expected, artifact)
        _need(
            (expected.controller_id, expected.selection_digest, expected.uid, expected.gid)
            == (
                settings.scope.controller_id,
                settings.selection_digest,
                settings.service_uid,
                settings.service_gid,
            )
        )
        self._pid = os.getpid()
        self.bootstrap, self._bus, self._peer = bootstrap, bus, peer
        self._unit = _service_name(expected.cgroup)
        self._epoch = bootstrap.admission_epoch()
        self._installed = artifact.approval.installed_service if artifact is not None else None
        self._installed_root = (
            artifact.root if self._installed is not None and artifact is not None else None
        )
        self._facts = self._observe()
        self._artifact: ProtectedProviderIssuerArtifact | None = None

    @classmethod
    def capture(
        cls,
        bootstrap: ProtectedProviderBootstrap,
        bus: ProtectedSystemManagerBus,
        expected: ProtectedProviderPeer,
        artifact: ProtectedProviderIssuerArtifact,
    ) -> ProtectedNativeIssuerService:
        """Pin the independently selected service before opening registration."""
        _need(os.getresuid() == (0, 0, 0) and type(expected) is ProtectedProviderPeer)
        _need(type(artifact) is ProtectedProviderIssuerArtifact)
        _require_principal(bootstrap, expected, artifact)
        _service_name(expected.cgroup)
        pin = _PeerPin._allocate(expected, os.pidfd_open, expected.pid, 0)
        try:
            result = cls(bootstrap, bus, pin, artifact=artifact)
            result.require_artifact_execution(artifact)
        except (OSError, ValueError):
            pin.require_known()
            pin.close()
            raise
        result._artifact = artifact
        return result

    def require_registration_peer(
        self, bootstrap: ProtectedProviderBootstrap, expected: ProtectedProviderPeer
    ) -> None:
        """Require the complete live artifact witness for this registration scope."""
        _need(os.getpid() == self._pid and bootstrap is self.bootstrap)
        artifact = self._artifact
        _need(self._peer.expected == expected and artifact is not None)
        if artifact is None:
            raise ProviderIssuerServiceError
        self.require_artifact_execution(artifact)

    def manager_epoch_current(self) -> bool:
        """Check the originally enrolled manager without waiting on another actor's bus loan."""
        bus = self._bus
        if os.getpid() != self._pid or not bus._mutex.acquire(blocking=False):
            return False
        try:
            bus.validate()
        except (OSError, ValueError):
            return False
        finally:
            bus._mutex.release()
        return True

    def _observe(self) -> _NativeServiceFacts:
        _need(os.getpid() == self._pid)
        expected = self._peer.expected
        self._peer.validate()
        _need(self.bootstrap.admission_epoch() == self._epoch)
        bus = self._bus
        with bus._mutex:
            bus.validate()
            path = _unit_path(bus, self._unit)
            invocation = _property(bus, path, _UNIT, "InvocationID", "ay")
            if type(invocation) is not bytes:
                raise ProviderIssuerServiceError
            _need(_property(bus, path, _UNIT, "ActiveState", "s") == "active")
            _need(_property(bus, path, _UNIT, "SubState", "s") == "running")
            _need(_property(bus, path, _SERVICE, "NoNewPrivileges", "b") is True)
            _need(_property(bus, path, _SERVICE, "ProtectProc", "s") == "invisible")
            _need(
                _property(bus, path, _SERVICE, "ProcSubset", "s")
                == ("pid" if self._installed else "all")
            )
            if self._installed is not None:
                from hfcache.storage_provider_installed_profile import (  # noqa: PLC0415 - installed opt-in only
                    require_api_unit,
                )

                require_api_unit(bus, path, self._installed, self._installed_root)
            _need(_property(bus, path, _SERVICE, "ControlGroup", "s") == expected.cgroup)
            _need(_property(bus, path, _SERVICE, "MainPID", "u") == expected.pid)
            argv = _exec_start(bus, path, expected.pid)
            _need(_property(bus, path, _UNIT, "InvocationID", "ay") == invocation)
            bus.validate()
        self._peer.validate()
        _need(self.bootstrap.admission_epoch() == self._epoch)
        return _NativeServiceFacts(self._unit, invocation, expected.cgroup, expected.pid, argv)

    def validate(self) -> None:
        _need(self._observe() == self._facts)

    def require_artifact_execution(self, artifact: ProtectedProviderIssuerArtifact) -> None:
        """Join current native executable evidence to the actual protected file owner."""
        _need(os.getpid() == self._pid and type(artifact) is ProtectedProviderIssuerArtifact)
        self._peer.require_known()
        artifact.require_known()
        _need(artifact.bootstrap is self.bootstrap)
        executable = artifact.root / "bin/python3.14"
        enrolled = artifact.approval.installed_service is not None
        launcher = artifact.root / (INSTALLED_ENTRY if enrolled else "libexec/hfcache-issuer.py")
        argv = (str(executable), "-I", "-S", "-B", str(launcher))
        if enrolled:
            argv += ("serve", "--server-config", "/etc/hfcache/server.toml")
        _need(self._facts.argv == argv)
        self.validate()
        proc = Path("/proc") / str(self._peer.expected.pid)
        with artifact.borrow_inputs() as loan, self._peer._mutex:
            self._peer.validate()
            approved = {row.name: row.identity for row in loan.facts if row.sha256 is not None}
            _need(str(launcher) in approved)
            _need(
                self._peer._read_proc(proc / "cmdline", _MAX_ARGV_BYTES)
                == (b"\0".join(os.fsencode(arg) for arg in argv) + b"\0")
            )
            _need((proc / "exe").readlink() == executable)
            require_issuer_mappings(
                self._peer._read_proc(proc / "maps", MAX_ISSUER_MAP_BYTES),
                approved=approved,
                required=(
                    str(executable),
                    "/usr/lib64/ld-linux-x86-64.so.2",
                    "/usr/lib64/libc.so.6",
                ),
            )
            self._peer.validate()
            _need((proc / "exe").readlink() == executable)
        self.validate()
