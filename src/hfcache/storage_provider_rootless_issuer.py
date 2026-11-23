"""Join a rootless registration to a live protected helper observation."""

from __future__ import annotations

import os
import re
import socket
import stat
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from hfcache import host_peer
from hfcache.host_protocol import (
    _CUSTODY_ADDRESS,
    FIXTURE_CUSTODY_PARENT_LABEL,
    LivePeer,
    RootlessCustodyLaunch,
    RootlessCustodyPeer,
    connected_rootless_custody_peer,
    remaining,
    request_rootless_custody,
)
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_rootless_projection import (
    ROOTLESS_PROVIDER_PARENT,
    ROOTLESS_PROVIDER_SOCKET,
    ROOTLESS_SERVICE_ID,
    RootlessProviderDirectoryView,
    RootlessProviderProjection,
    preflight_rootless_provider_mounts,
    prove_rootless_provider_host_projection,
)
from hfcache.storage_provider_rootless_rendezvous import RegistrationPhase, registration_frame
from hfcache.storage_provider_transport import (
    ProtectedProviderPeer,
    ProviderPeerCustodyError,
    _credentials,
    _Endpoint,
    _PeerPin,
    _read_proc,
    _security,
    _stamp,
)
from hfcache.storage_provider_transport import (
    _directory as protected_directory,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from hfcache.storage_provider_owner_registration import ProviderOwnerRegistration
    from hfcache.storage_provider_rootless_enrollment import _ManagerPins
    from hfcache.storage_provider_rootless_phase import ManagerPhaseChannel
    from hfcache.storage_provider_stock_phase import StockPhaseChannel

_KEY = object()
_FIXTURE_PARENT_MODE = 0o750
_FIXTURE_SOCKET_MODE = 0o600
_CUSTODY_SOCKET_LABEL = b"system_u:object_r:hfcache_host_helper_provider_custody_t:s0"
_BROKER_CONTEXT = b"system_u:system_r:hfcache_storage_provider_broker_t:s0"
_OBSERVER_CONTEXT = b"system_u:system_r:hfcache_host_helper_t:s0"
_MOUNT_ID = re.compile(rb"^mnt_id:\s*([1-9][0-9]*)$", re.MULTILINE)
_DIR_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
_INIT = ROOTLESS_SERVICE_ID
_NSPID = re.compile(rb"^NSpid:[ \t]+([0-9 \t]+)$", re.MULTILINE)
_ROOTLESS_GROUP = re.compile(r"/libpod-[a-f0-9]{64}\.scope(?:/container)?$")
_WRITER_CONTEXT = re.compile(rb"[^:]+:[^:]+:hfcache_archive_writer_t:s0:c[0-9]+(?:,c[0-9]+)*")


class RootlessProviderIssuerError(ValueError):
    def __init__(self) -> None:
        super().__init__("storage-provider-rootless-issuer-unverified")


def _need(value: object) -> None:
    if not value:
        raise RootlessProviderIssuerError


def _require_init(pin: _PeerPin) -> tuple[tuple[tuple[int, ...], ...], ...]:
    """Inspect only the already independently qualified, pinned container init."""
    expected = pin.expected
    proc = Path(f"/proc/{expected.pid}")
    pids = _NSPID.findall(pin._read_proc(proc / "status"))  # noqa: SLF001
    _need(len(pids) == 1)
    chain = pids[0].split()
    _need(len(chain) > 1 and chain[0] == str(expected.pid).encode() and chain[-1] == b"1")
    result = []
    for name, account in (("uid_map", expected.uid), ("gid_map", expected.gid)):
        rows = host_peer._maps(pin._read_proc(proc / name, 4096))  # noqa: SLF001
        _need(host_peer._mapped(rows, _INIT) == account)  # noqa: SLF001
        _need(host_peer._mapped(rows, 0) != account)  # noqa: SLF001
        result.append(tuple(map(tuple, rows)))
    return tuple(result)


@contextmanager
def _directory(
    pin: _PeerPin, path: Path, *, flags: int, parent: int | None = None
) -> Iterator[int]:
    pin.require_known()
    try:
        descriptor = os.open(path, flags, dir_fd=parent)
    except (FileNotFoundError, PermissionError, NotADirectoryError):
        raise
    except BaseException:  # noqa: BLE001 - possible native allocation remains in exact pin custody
        pin._opaque = True  # noqa: SLF001
        raise ProviderPeerCustodyError(pin) from None
    pin._owned[descriptor] = None  # noqa: SLF001 - retain before the first descriptor read
    pin._qualify(descriptor)  # noqa: SLF001
    try:
        yield descriptor
    finally:
        pin._retire(descriptor)  # noqa: SLF001 - same known slot only


@contextmanager
def _parent(pin: _PeerPin, root: Path, name: PurePosixPath, *, proc_root: bool) -> Iterator[int]:
    flags = _DIR_FLAGS & ~os.O_NOFOLLOW if proc_root else _DIR_FLAGS
    with ExitStack() as owned:
        current = owned.enter_context(_directory(pin, root, flags=flags))
        for part in name.parts[1:]:
            current = owned.enter_context(
                _directory(pin, Path(part), flags=_DIR_FLAGS, parent=current)
            )
        yield current


def _view(pin: _PeerPin, proc: Path, directory: int, raw: bytes) -> RootlessProviderDirectoryView:
    ns = (proc / "ns/mnt").stat()
    info = os.fstat(directory)
    data = pin._read_proc(Path(f"/proc/self/fdinfo/{directory}"), 4096)  # noqa: SLF001
    ids = _MOUNT_ID.findall(data)
    _need(len(ids) == 1)
    return RootlessProviderDirectoryView(
        raw,
        (ns.st_dev, ns.st_ino),
        info,
        int(ids[0]),
    )


class _RootlessRegistrationPin(_PeerPin):
    """Retain the original helper loan and obtain fresh manager observations on each use."""

    registered = False
    phases: ManagerPhaseChannel | StockPhaseChannel | None = None
    endpoint: _Endpoint
    deadline: float

    def observe_phase(self, phase: str) -> dict:
        channel = self.phases
        if channel is None:
            raise RootlessProviderIssuerError
        self.require_known()
        with self._mutex:
            _need(self._active)
            self._live_peer()
            endpoint = self.endpoint
            endpoint.validate()
            current = os.stat(endpoint.path.name, dir_fd=endpoint.parent, follow_symlinks=False)
            identity = (*_stamp(current), current.st_ctime_ns)
            _need(identity[:6] == endpoint.identity)
            result = channel.observe(
                phase=phase, api_pidfd=self.descriptor, endpoint=identity, deadline=self.deadline
            )
            endpoint.validate()
            self._live_peer()
            return result

    def validate(self) -> None:
        if self.phases is None:
            super().validate()
        else:
            self.observe_phase("recheck-peer")

    def registered_lock_name(self, path: Path) -> tuple[int, ...]:
        if self.phases is None:
            return super().registered_lock_name(path)
        result = self.observe_phase("recheck-lock-names")
        matches = [entry for entry in result["locks"] if entry["name"] == str(path)]
        _need(len(matches) == 1 and matches[0]["host"] == matches[0]["container"])
        return tuple(matches[0]["host"])


class ProtectedRootlessIssuerService:
    """One selected profile, independently qualified API init, and helper generation."""

    def __init__(
        self,
        bootstrap: ProtectedProviderBootstrap,
        expected: ProtectedProviderPeer,
        helper: RootlessCustodyPeer,
        *,
        launch: RootlessCustodyLaunch,
        _key: object,
    ) -> None:
        _need(_key is _KEY)
        self._pid = os.getpid()
        self._bootstrap, self._expected, self._helper = bootstrap, expected, helper
        self._epoch = bootstrap.admission_epoch()
        self._launch = launch
        self._started = False
        self._qualified_attempted = False
        self._manager_pins: _ManagerPins | None = None

    @classmethod
    def capture(
        cls,
        bootstrap: ProtectedProviderBootstrap,
        expected: ProtectedProviderPeer,
        helper: RootlessCustodyPeer,
        *,
        launch: RootlessCustodyLaunch,
        manager_helper_files: bool = False,
        _manager_pins: _ManagerPins | None = None,
    ) -> ProtectedRootlessIssuerService:
        """Use the approved launch identities, never facts supplied by a connected peer."""
        _need(os.getresuid() == (0, 0, 0) and type(bootstrap) is ProtectedProviderBootstrap)
        _need(type(expected) is ProtectedProviderPeer and type(helper) is RootlessCustodyPeer)
        _need(helper.pid != os.getpid() and helper.security_label == _OBSERVER_CONTEXT)
        _need(type(launch) is RootlessCustodyLaunch and type(manager_helper_files) is bool)
        if launch.disposable:
            from hfcache.storage_provider_rootless_enrollment import (  # noqa: PLC0415 - protected enrollment
                _ManagerPins,
            )

            _need(type(_manager_pins) is _ManagerPins and manager_helper_files)
            if _manager_pins is None:
                raise RootlessProviderIssuerError
            _need(_manager_pins.inputs.disposable_release is not None)
            _need(_manager_pins.api_pid == expected.pid and _manager_pins.helper_pid == helper.pid)
        result = cls(bootstrap, expected, helper, launch=launch, _key=_KEY)
        result._manager_pins = _manager_pins
        result.require_registration_peer(bootstrap, expected)
        if manager_helper_files:
            result._helper = helper.with_manager_helper_files()
        return result

    def _capture_projection(self, pin: _PeerPin, endpoint: _Endpoint) -> RootlessProviderProjection:
        pin.validate()
        expected = pin.expected
        host = PurePosixPath(ROOTLESS_PROVIDER_PARENT)
        proc = Path(f"/proc/{expected.pid}")
        self_proc = Path("/proc/self")
        host_mountinfo = pin._read_proc(self_proc / "mountinfo", MAX_MOUNTINFO_BYTES)  # noqa: SLF001
        container_mountinfo = pin._read_proc(proc / "mountinfo", MAX_MOUNTINFO_BYTES)  # noqa: SLF001
        preflight_rootless_provider_mounts(host, host_mountinfo, container_mountinfo)
        with (
            _parent(pin, Path("/"), host, proc_root=False) as hostfd,
            _parent(pin, proc / "root", ROOTLESS_PROVIDER_PARENT, proc_root=True) as projected,
        ):
            host_view = _view(pin, self_proc, hostfd, host_mountinfo)
            container_view = _view(pin, proc, projected, container_mountinfo)
            namespaces = {name: (device, inode) for name, device, inode in expected.namespaces}
            _need(host_view.mount_namespace[1] == self._bootstrap.settings.host_mount_namespace)
            _need(container_view.mount_namespace == namespaces["mnt"])
            proof = prove_rootless_provider_host_projection(
                host, service_gid=expected.gid, host=host_view, container=container_view
            )
            endpoint.validate()
            _need(endpoint.path == host / ROOTLESS_PROVIDER_SOCKET)
            with _directory(
                pin, Path(), flags=os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, parent=hostfd
            ) as listing:
                _need(os.listdir(listing) == [ROOTLESS_PROVIDER_SOCKET])  # noqa: PTH208 - exact held directory
            actual = os.stat(ROOTLESS_PROVIDER_SOCKET, dir_fd=hostfd, follow_symlinks=False)
            visible = os.stat(ROOTLESS_PROVIDER_SOCKET, dir_fd=projected, follow_symlinks=False)
            _need(
                (actual.st_dev, actual.st_ino, actual.st_ctime_ns)
                == (visible.st_dev, visible.st_ino, visible.st_ctime_ns)
            )
            endpoint.validate()
            _need(pin._read_proc(self_proc / "mountinfo", MAX_MOUNTINFO_BYTES) == host_mountinfo)  # noqa: SLF001
            _need(pin._read_proc(proc / "mountinfo", MAX_MOUNTINFO_BYTES) == container_mountinfo)  # noqa: SLF001
            pin.validate()
        return proof

    def require_registration_peer(
        self, bootstrap: ProtectedProviderBootstrap, expected: ProtectedProviderPeer
    ) -> None:
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))
        broker = self._launch.broker
        _need(broker.pid == self._pid and os.getresgid() == (0, 0, 0))
        _need(broker.security_label == _BROKER_CONTEXT)
        _need(_read_proc(Path("/proc/self/attr/current")).rstrip(b"\n\0") == _BROKER_CONTEXT)
        broker.require_generation()
        _need(bootstrap is self._bootstrap and expected is self._expected)
        settings = bootstrap.settings
        _need(settings.profile == expected.profile == "rootless")
        _need(settings.archive_mode == "manual-writer")
        _need(
            (expected.controller_id, expected.selection_digest, expected.uid, expected.gid)
            == (
                settings.scope.controller_id,
                settings.selection_digest,
                settings.service_uid,
                settings.service_gid,
            )
        )
        _need(_ROOTLESS_GROUP.search(expected.cgroup))
        _need(_WRITER_CONTEXT.fullmatch(expected.security_label))
        _need(bootstrap.admission_epoch() == self._epoch)
        if self._manager_pins is not None:
            self._manager_pins.validate()

    def registration_parent(
        self, bootstrap: ProtectedProviderBootstrap, expected: ProtectedProviderPeer
    ) -> Path:
        """Expose only the fixed registration directory to the authorized rootless API."""
        self.require_registration_peer(bootstrap, expected)
        parent = Path(ROOTLESS_PROVIDER_PARENT)
        settings = bootstrap.settings
        # Keep the fixed projection within the original bootstrap's protected
        # runtime boundary, separate from general provider endpoints and payloads.
        _need(settings.runtime_directory == parent.parent)
        _need(
            all(
                not path.is_relative_to(parent)
                for path in (
                    settings.state_directory,
                    settings.archive_lock,
                    settings.authority_marker,
                    Path(settings.scope.original_root),
                )
            )
        )
        return parent

    @contextmanager
    def _helper_address(self) -> Iterator[str]:
        if not self._launch.disposable:
            yield _CUSTODY_ADDRESS
            return
        path = Path(self._launch.custody_address)
        directory, ancestry = protected_directory(path.parent, 0)
        address = Path(f"/proc/self/fd/{directory}") / path.name

        def original() -> tuple[int, ...]:
            current, names = protected_directory(path.parent, 0)
            try:
                parent = os.fstat(current)
                _need(names == ancestry and _stamp(parent) == _stamp(os.fstat(directory)))
                _need(
                    parent.st_uid == parent.st_gid == 0
                    and stat.S_IMODE(parent.st_mode) == _FIXTURE_PARENT_MODE
                )
                _need(
                    os.getxattr(f"/proc/self/fd/{current}/.", "security.selinux").removesuffix(
                        b"\0"
                    )
                    == FIXTURE_CUSTODY_PARENT_LABEL
                )
                sock = os.stat(path.name, dir_fd=current, follow_symlinks=False)
                _need(
                    stat.S_ISSOCK(sock.st_mode)
                    and stat.S_IMODE(sock.st_mode) == _FIXTURE_SOCKET_MODE
                )
                _need(sock.st_uid == sock.st_gid == 0 and sock.st_nlink == 1)
                _need(
                    os.getxattr(address, "security.selinux", follow_symlinks=False).removesuffix(
                        b"\0"
                    )
                    == _CUSTODY_SOCKET_LABEL
                )
                return (*_stamp(sock), sock.st_ctime_ns)
            finally:
                os.close(current)

        try:
            identity = original()
            yield str(address)
            _need(original() == identity)
        finally:
            os.close(directory)

    @contextmanager
    def registration_pin(
        self,
        endpoint: _Endpoint,
        connection: socket.socket,
        registration: ProviderOwnerRegistration,
        *,
        deadline: float,
    ) -> Iterator[_RootlessRegistrationPin]:
        """Keep the original helper loan through this actual API owner registration."""
        expected = self._expected
        self.require_registration_peer(self._bootstrap, expected)
        _need(type(endpoint) is _Endpoint)
        endpoint.validate()
        listener = endpoint.listener
        if listener is None:
            raise RootlessProviderIssuerError
        _need(connection.getsockname() == listener.getsockname())
        _need(_security(connection) == expected.security_label)
        _need(_credentials(connection) == (expected.pid, expected.uid, expected.gid))
        _need(not self._started)
        self._started = True
        api = LivePeer(connection)
        try:
            if self._manager_pins is not None:
                pins = self._manager_pins
                now = time.monotonic()
                left = (pins.expires - time.clock_gettime_ns(time.CLOCK_BOOTTIME)) / 10**9
                deadline = min(deadline, now + left)
                pins.require_api(api.pidfd)
            with (
                self._helper_address() as address,
                socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as bridge,
            ):
                bridge.settimeout(remaining(deadline))
                bridge.connect(address)
                with connected_rootless_custody_peer(bridge, self._helper):
                    queued = registration_frame(
                        registration, RegistrationPhase.QUEUED, self._launch.attempt_id
                    )
                    endpoint.validate()
                    api.check()
                    connection.settimeout(remaining(deadline))
                    _need(connection.send(queued) == len(queued))
                loan = request_rootless_custody(bridge, self._helper, api, deadline=deadline)
                try:
                    with loan.borrow() as original:
                        yield from self._join_registration(
                            original, endpoint, connection, registration, expires_ns=loan.expires_ns
                        )
                finally:
                    loan.close()
        finally:
            api.close()

    def _join_registration(
        self,
        original: int,
        endpoint: _Endpoint,
        connection: socket.socket,
        registration: ProviderOwnerRegistration,
        *,
        expires_ns: int,
    ) -> Iterator[_RootlessRegistrationPin]:
        deadline = expires_ns / 10**9
        if self._manager_pins is not None:
            self._manager_pins.require_api(original)
        pin = _RootlessRegistrationPin._allocate(self._expected, os.dup, original)  # noqa: SLF001
        if type(pin) is not _RootlessRegistrationPin:
            raise RootlessProviderIssuerError
        pin.endpoint, pin.deadline = endpoint, deadline
        if self._manager_pins is not None:
            inputs = self._manager_pins.inputs
            pin.phases = inputs.stock_phase or inputs.phase_channel
        try:
            before = self._phase_state(pin, endpoint, "before-intake")
            self.require_registration_peer(self._bootstrap, self._expected)
            qualified = registration_frame(
                registration,
                RegistrationPhase.QUALIFIED,
                self._launch.attempt_id,
                expires_ns=expires_ns,
            )
            connection.settimeout(remaining(deadline))
            self._qualified_attempted = True  # A native send can have an ambiguous result.
            _need(connection.send(qualified) == len(qualified))
            connection.settimeout(remaining(deadline))
            yield pin
        except ProviderPeerCustodyError:
            raise
        except BaseException:
            if not pin.registered:
                pin.close()
            raise

        # The listener now owns the two actual lock slots. A later failure
        # denies registration success without disposing of the retained locks.
        _need(self._phase_state(pin, endpoint, "after-intake") == before)
        self.require_registration_peer(self._bootstrap, self._expected)

    def _phase_state(
        self, pin: _RootlessRegistrationPin, endpoint: _Endpoint, phase: str
    ) -> tuple[object, ...]:
        if pin.phases is not None:
            response = pin.observe_phase(phase)
            return tuple(
                response[k] for k in ("maps", "namespaces", "projection", "socket", "locks")
            )
        pin.validate()
        maps = _require_init(pin)
        return (maps, self._capture_projection(pin, endpoint))
