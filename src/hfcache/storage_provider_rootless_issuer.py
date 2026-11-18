"""Join a rootless registration to a live protected helper observation."""

from __future__ import annotations

import os
import re
import socket
from contextlib import ExitStack, contextmanager
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from hfcache import host_peer
from hfcache.host_protocol import (
    _CUSTODY_ADDRESS,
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
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from hfcache.storage_provider_owner_registration import ProviderOwnerRegistration

_KEY = object()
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

    @classmethod
    def capture(
        cls,
        bootstrap: ProtectedProviderBootstrap,
        expected: ProtectedProviderPeer,
        helper: RootlessCustodyPeer,
        *,
        launch: RootlessCustodyLaunch,
    ) -> ProtectedRootlessIssuerService:
        """Use the approved launch identities, never facts supplied by a connected peer."""
        _need(os.getresuid() == (0, 0, 0) and type(bootstrap) is ProtectedProviderBootstrap)
        _need(type(expected) is ProtectedProviderPeer and type(helper) is RootlessCustodyPeer)
        _need(helper.pid != os.getpid() and helper.security_label == _OBSERVER_CONTEXT)
        _need(type(launch) is RootlessCustodyLaunch)
        result = cls(bootstrap, expected, helper, launch=launch, _key=_KEY)
        result.require_registration_peer(bootstrap, expected)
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
    def registration_pin(
        self,
        endpoint: _Endpoint,
        connection: socket.socket,
        registration: ProviderOwnerRegistration,
        *,
        deadline: float,
    ) -> Iterator[_PeerPin]:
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
            with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as bridge:
                bridge.settimeout(remaining(deadline))
                bridge.connect(_CUSTODY_ADDRESS)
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
                            original, endpoint, connection, registration, deadline=deadline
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
        deadline: float,
    ) -> Iterator[_PeerPin]:
        pin = _PeerPin._allocate(self._expected, os.dup, original)  # noqa: SLF001
        try:
            pin.validate()
            maps = _require_init(pin)
            projection = self._capture_projection(pin, endpoint)
            self.require_registration_peer(self._bootstrap, self._expected)
            qualified = registration_frame(
                registration, RegistrationPhase.QUALIFIED, self._launch.attempt_id
            )
            connection.settimeout(remaining(deadline))
            _need(connection.send(qualified) == len(qualified))
            connection.settimeout(remaining(deadline))
            yield pin
        except ProviderPeerCustodyError:
            raise
        except BaseException:
            pin.close()
            raise

        # The listener now owns the two actual lock slots. A later failure
        # denies registration success without disposing of the retained locks.
        _need(self._capture_projection(pin, endpoint) == projection)
        _need(_require_init(pin) == maps)
        self.require_registration_peer(self._bootstrap, self._expected)
