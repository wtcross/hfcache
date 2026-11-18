"""Actual three-process Unix custody with local Root, Podman and MAC substitutions."""

import fcntl
import hashlib
import os
import socket
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from hfcache import host_protocol as protocol
from hfcache import storage_provider_owner_registration as registration
from hfcache import storage_provider_rootless_donor as donor
from hfcache import storage_provider_rootless_issuer as issuer
from hfcache import storage_provider_transport as transport
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from hfcache.storage_provider_rootless_rendezvous import (
    RegistrationPhase,
    check_registration_frame,
    registration_frame,
)

_CONTROLLER = "ca5dc475-049e-4afc-84b6-3f2b4344aef8"
_BOOT = "6cb78471-7b4c-49b3-a594-879920fd785d"
_SELECTION = "a" * 64
_F_DUPFD_QUERY = 1027
_HELPER = r"""import os, socket, sys, time
from hfcache import host_protocol as protocol
area, parent, boundary, cgroup, label = sys.argv[1:]
provider = protocol.RootlessCustodyPeer(int(parent), int(boundary), cgroup, bytes.fromhex(label))
protocol._CUSTODY_ADDRESS = area + '/custody.sock'

def owned_role(credentials):
    assert credentials.pid == int(parent)
    assert (credentials.uid, credentials.gid) == (os.getuid(), os.getgid())

protocol._require_custody_root = owned_role
with (socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener,
      socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as helper):
    protocol.configure_rootless_custody_listener(listener)
    protocol.configure_listener(helper)
    for endpoint, leaf in ((listener, 'custody.sock'), (helper, 'witness.sock')):
        endpoint.bind(area + '/' + leaf)
        endpoint.listen(1)
        endpoint.settimeout(5)
    print('ready', flush=True)
    with helper.accept()[0] as original:
        with protocol.receive_exchange(original, lambda _peer, _seconds: None) as exchange:
            offer = exchange.retain_rootless_custody(
                None, observation_deadline_ns=time.monotonic_ns() + 4_000_000_000)
            with listener.accept()[0] as bridge:
                offer.export(bridge, provider, deadline=time.monotonic() + 3)
            assert sys.stdin.readline() == 'stop\n'
"""
_API = r"""import ctypes, fcntl, os, socket, sys, time
from hfcache import host_protocol as protocol
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from hfcache.storage_provider_owner_registration import (
    ProviderOwnerRegistration, _send_registration,
)
from hfcache.storage_provider_rootless_rendezvous import (
    REGISTRATION_FRAME_BYTES, RegistrationPhase, check_registration_frame,
)
area, epoch, controller, selection, boot, mode = sys.argv[1:]
assert ctypes.CDLL(None, use_errno=True).prctl(38, 1, 0, 0, 0) == 0
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as helper:
    print('ready', flush=True)
    assert sys.stdin.readline() == 'offer\n'
    fds = [os.open(f'{area}/{name}', os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
           for name in ('api.lock', '.owner.lock')]
    for fd in fds:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as connected:
        connected.settimeout(3)
        connected.connect(area + '/registration-api/owner-registration.sock')
        scope = ProviderInventoryScope(controller, selection, epoch)
        registration = ProviderOwnerRegistration(scope, boot)
        attempt = check_registration_frame(connected.recv(REGISTRATION_FRAME_BYTES), registration,
                                           RegistrationPhase.QUEUED)
        if mode == 'different-api':
            assert connected.recv(REGISTRATION_FRAME_BYTES) == b''
        else:
            helper.connect(area + '/witness.sock')
            protocol.send_frame(helper, protocol.HostRequest(attempt.hex(), 'status').wire(),
                                deadline=time.monotonic() + 2)
            helper.shutdown(socket.SHUT_WR)
            check_registration_frame(connected.recv(REGISTRATION_FRAME_BYTES), registration,
                                     RegistrationPhase.QUALIFIED, expected_attempt=attempt)
            _send_registration(connected, registration, *fds)
    assert sys.stdin.readline() == 'stop\n'
"""


@contextmanager
def _launch(script, *args):
    with subprocess.Popen(
        [sys.executable, "-B", "-c", script, *map(str, args)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as child:
        try:
            assert child.stdout is not None
            assert child.stdout.readline() == b"ready\n"
            yield child
        finally:
            if child.poll() is None:
                child.terminate()


def _signal(child, command):
    child.stdin.write(command)
    child.stdin.flush()


def _label(pid):
    return Path(f"/proc/{pid}/attr/current").read_bytes().strip().rstrip(b"\0")


def test_projected_name_retains_original_socket_when_named_inode_changes(tmp_path, monkeypatch):
    # Substitute only the installed Podman mount/ownership. Both sockets,
    # no-follow directory/name pins and replacement checks use real inodes.
    monkeypatch.setattr(
        donor._ProjectedEndpoint, "_capture_parent", transport._Endpoint._capture_parent
    )
    monkeypatch.setattr(donor._ProjectedEndpoint, "_check_client_mount", lambda _self, _path: None)
    directory = tmp_path / "api"
    directory.mkdir(mode=0o750)
    path = directory / "owner-registration.sock"
    session = object.__new__(registration.ProviderOwnerRegistrationSession)
    with (
        closing(transport._ClientPin(session)) as custody,
        socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as first,
        socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as second,
    ):
        endpoint = object.__new__(donor._ProjectedEndpoint)
        endpoint._socket_ctime = None
        transport._Endpoint.__init__(
            endpoint, path, owner=os.getuid(), gid=os.getgid(), _client=custody
        )
        address = f"/proc/self/fd/{endpoint.parent}/{path.name}"
        first.bind(address)
        path.chmod(0o660)
        original = endpoint.pin_name()
        original_stat = os.fstat(original)
        assert original_stat.st_ino == path.stat().st_ino
        path.unlink()
        second.bind(address)
        path.chmod(0o660)
        assert path.stat().st_ino != original_stat.st_ino
        with pytest.raises(transport.ProviderTransportError, match="endpoint-replaced"):
            endpoint.validate()
        assert os.fstat(original).st_ino == original_stat.st_ino


def test_ordered_private_records_bind_the_same_attempt_and_selected_registration():
    packet = registration.ProviderOwnerRegistration(
        ProviderInventoryScope(_CONTROLLER, _SELECTION, "b" * 64), _BOOT
    )
    attempt = bytes(range(16))
    first = registration_frame(packet, RegistrationPhase.QUEUED, attempt)
    final = registration_frame(packet, RegistrationPhase.QUALIFIED, attempt)
    assert check_registration_frame(first, packet, RegistrationPhase.QUEUED) == attempt
    assert (
        check_registration_frame(
            final, packet, RegistrationPhase.QUALIFIED, expected_attempt=attempt
        )
        == attempt
    )
    changes = (
        (first, RegistrationPhase.QUALIFIED, attempt),
        (final, RegistrationPhase.QUALIFIED, attempt[::-1]),
        (first[:-1], RegistrationPhase.QUEUED, attempt),
        (first[:4] + bytes(16) + first[20:], RegistrationPhase.QUEUED, None),
        (first[:-1] + bytes([first[-1] ^ 1]), RegistrationPhase.QUEUED, attempt),
    )
    for data, phase, selected in changes:
        with pytest.raises(ValueError, match="rendezvous-unverified"):
            check_registration_frame(data, packet, phase, expected_attempt=selected)


def _group(pid):
    return Path(f"/proc/{pid}/cgroup").read_text().removeprefix("0::").strip()


def _bootstrap(monkeypatch, directory, epoch):
    monkeypatch.setattr(os, "getresuid", lambda: (0, 0, 0))
    monkeypatch.setattr(os, "getresgid", lambda: (0, 0, 0))
    monkeypatch.setattr(issuer, "_BROKER_CONTEXT", _label(os.getpid()))
    monkeypatch.setattr(ProtectedProviderBootstrap, "admission_epoch", lambda _self: epoch)
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    monkeypatch.setattr(
        bootstrap,
        "settings",
        SimpleNamespace(
            profile="rootless",
            archive_mode="manual-writer",
            service_uid=os.getuid(),
            service_gid=os.getgid(),
            scope=SimpleNamespace(
                controller_id=_CONTROLLER, original_root=str(directory / "archive")
            ),
            selection_digest=_SELECTION,
            boot_id=_BOOT,
            runtime_directory=directory,
            state_directory=directory / "state",
            archive_lock=directory / "api.lock",
            authority_marker=directory / "selection.json",
        ),
        raising=False,
    )
    return bootstrap


def _expected_api(pid):
    uid, gid, groups, cgroup, namespaces = transport._process(pid)
    return transport.ProtectedProviderPeer(
        "rootless",
        "b" * 64,
        _CONTROLLER,
        _SELECTION,
        uid,
        gid,
        pid,
        transport._start(pid),
        cgroup,
        namespaces,
        groups,
        _label(pid),
    )


def _substitute_role(monkeypatch, directory, helper):
    endpoint = transport._Endpoint

    def owned_endpoint(path, *, owner, gid):
        assert owner == 0
        return endpoint(path, owner=os.getuid(), gid=gid)

    def owned_root(credentials):
        assert credentials == protocol.PeerCredentials(helper, os.getuid(), os.getgid())

    projected = directory / "registration-api"
    projected.mkdir(mode=0o750)
    monkeypatch.setattr(issuer, "ROOTLESS_PROVIDER_PARENT", PurePosixPath(projected))
    monkeypatch.setattr(registration, "_Endpoint", owned_endpoint)
    monkeypatch.setattr(protocol, "_CUSTODY_ADDRESS", str(directory / "custody.sock"))
    monkeypatch.setattr(issuer, "_CUSTODY_ADDRESS", str(directory / "custody.sock"))
    monkeypatch.setattr(protocol, "_require_custody_root", owned_root)
    monkeypatch.setattr(issuer, "_OBSERVER_CONTEXT", _label(helper))
    monkeypatch.setattr(issuer, "_ROOTLESS_GROUP", SimpleNamespace(search=lambda _value: True))
    monkeypatch.setattr(issuer, "_WRITER_CONTEXT", SimpleNamespace(fullmatch=lambda _value: True))
    monkeypatch.setattr(issuer, "_require_init", lambda _pin: ((), ()))


@pytest.mark.parametrize("mode", ["same-api", "different-api", "projection-drift"])
def test_rootless_registration_retains_actual_helper_ofd_and_original_locks(
    tmp_path, monkeypatch, mode
):
    tmp_path.chmod(0o750)
    paths = tmp_path / "api.lock", tmp_path / ".owner.lock"
    for path in paths:
        path.touch(mode=0o600)
    epoch = f'{{"selection":{{"lock_inode":"{paths[1].stat().st_ino}"}}}}'.encode()
    boot = _bootstrap(monkeypatch, tmp_path, epoch)
    parent = os.getpid()
    with _launch(
        _HELPER, tmp_path, parent, transport._start(parent), _group(parent), _label(parent).hex()
    ) as helper:
        _substitute_role(monkeypatch, tmp_path, helper.pid)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as different:
            if mode == "different-api":
                different.connect(str(tmp_path / "witness.sock"))
                request = protocol.HostRequest("a" * 32, "status")
                protocol.send_frame(different, request.wire(), deadline=time.monotonic() + 1)
                different.shutdown(socket.SHUT_WR)
            _register_owned_api(boot, helper.pid, mode, monkeypatch)
        _signal(helper, b"stop\n")
        assert helper.wait(timeout=3) == 0


def _register_owned_api(boot, helper, mode, monkeypatch):
    directory = boot.settings.runtime_directory
    epoch = boot.admission_epoch()
    paths = directory / "api.lock", directory / ".owner.lock"
    projections = []
    view = object()
    loans = []
    borrow = protocol.HeldRootlessCustody.borrow

    @contextmanager
    def inspect(loan):
        with borrow(loan) as descriptor:
            loans.append(descriptor)
            try:
                yield descriptor
            finally:
                loans.clear()

    def local_projection(_self, pin, endpoint):
        assert endpoint.path == directory / "registration-api/owner-registration.sock"
        assert len(loans) == 1
        assert fcntl.fcntl(pin.descriptor, _F_DUPFD_QUERY, loans[0]) == 1
        projections.append(pin)
        return object() if len(projections) == 2 and mode == "projection-drift" else view

    monkeypatch.setattr(protocol.HeldRootlessCustody, "borrow", inspect)
    monkeypatch.setattr(
        issuer.ProtectedRootlessIssuerService, "_capture_projection", local_projection
    )
    with _launch(
        _API, directory, hashlib.sha256(epoch).hexdigest(), _CONTROLLER, _SELECTION, _BOOT, mode
    ) as child:
        expected = _expected_api(child.pid)
        peer = protocol.RootlessCustodyPeer(
            helper, transport._start(helper), _group(helper), _label(helper)
        )
        pid = os.getpid()
        broker = protocol.RootlessCustodyPeer(pid, transport._start(pid), _group(pid), _label(pid))
        launch = protocol.RootlessCustodyLaunch(broker, bytes.fromhex("a" * 32))
        owner = issuer.ProtectedRootlessIssuerService.capture(boot, expected, peer, launch=launch)
        listener = registration.ProtectedProviderOwnerListener(
            boot, expected, startup_lock=paths[0], sql_lock=paths[1], issuer=owner
        )
        try:
            _signal(child, b"offer\n")
            _observe(listener, expected, projections, mode)
            _signal(child, b"stop\n")
            assert child.wait(timeout=3) == 0
        finally:
            listener.close()
            if listener._registration is not None:
                listener._registration.close()


def _observe(listener, expected, projections, mode):
    def wait_for_registration():
        end = time.monotonic() + 3
        while time.monotonic() < end:
            item = listener.observe()
            if item is not None:
                return item
            time.sleep(0.01)
        pytest.fail("registration connection did not arrive")

    if mode == "different-api":
        with pytest.raises(protocol.HostProtocolError):
            wait_for_registration()
        assert not projections
        assert listener._registration is None
        return
    if mode == "projection-drift":
        with pytest.raises(issuer.RootlessProviderIssuerError):
            wait_for_registration()
    else:
        assert wait_for_registration() is listener._registration
    retained = listener._registration
    assert retained is not None
    assert projections == [retained._peer, retained._peer]
    assert retained._peer.expected is expected
    retained.validate()


@pytest.mark.parametrize(
    ("status", "uid_map", "accept"),
    [
        (b"NSpid:\t913\t1\n", b"0 200000 981\n981 1000 1\n", True),
        (b"NSpid:\t914\t1\n", b"0 200000 981\n981 1000 1\n", False),
        (b"NSpid:\t913\t2\n", b"0 200000 981\n981 1000 1\n", False),
        (b"NSpid:\t913\t1\n", b"0 200000 981\n981 1001 1\n", False),
        (b"NSpid:\t913\t1\n", b"0 1000 1\n981 1000 1\n", False),
    ],
)
def test_container_init_and_keep_id_are_read_from_the_bound_peer(
    status, uid_map, accept, monkeypatch
):
    payload = {"status": status, "uid_map": uid_map, "gid_map": b"0 300000 981\n981 1000 1\n"}
    synthetic_pin = object.__new__(transport._PeerPin)
    monkeypatch.setattr(
        synthetic_pin, "expected", SimpleNamespace(pid=913, uid=1000, gid=1000), raising=False
    )
    monkeypatch.setattr(synthetic_pin, "_read_proc", lambda path, *_limit: payload[path.name])
    if accept:
        assert issuer._require_init(synthetic_pin) == (
            ((0, 200000, 981), (981, 1000, 1)),
            ((0, 300000, 981), (981, 1000, 1)),
        )
    else:
        with pytest.raises(ValueError, match=r"refused|unverified"):
            issuer._require_init(synthetic_pin)
