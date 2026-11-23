"""Actual three-process Unix custody with local Root, Podman and MAC substitutions."""

import fcntl
import hashlib
import os
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, closing, contextmanager, nullcontext
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from hfcache import host_policy
from hfcache import host_protocol as protocol
from hfcache import storage_provider_owner_registration as registration
from hfcache import storage_provider_rootless_donor as donor
from hfcache import storage_provider_rootless_enrollment as enrollment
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
area, parent, boundary, cgroup, label, mode = sys.argv[1:]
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
            if mode == "slow-auth":
                time.sleep(2.1)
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
        connected.settimeout(6)
        connected.connect(area + '/registration-api/owner-registration.sock')
        scope = ProviderInventoryScope(controller, selection, epoch)
        registration = ProviderOwnerRegistration(scope, boot)
        attempt = check_registration_frame(connected.recv(REGISTRATION_FRAME_BYTES), registration,
                                           RegistrationPhase.QUEUED).attempt
        if mode == 'different-api':
            assert connected.recv(REGISTRATION_FRAME_BYTES) == b''
        else:
            helper.connect(area + '/witness.sock')
            protocol.send_frame(helper, protocol.HostRequest(attempt.hex(), 'status').wire(),
                                deadline=time.monotonic() + 2)
            helper.shutdown(socket.SHUT_WR)
            check_registration_frame(connected.recv(REGISTRATION_FRAME_BYTES), registration,
                                     RegistrationPhase.QUALIFIED, expected_attempt=attempt)
            if mode == 'manager-wrong-packet':
                wrong = ProviderInventoryScope(controller, selection, 'f'*64)
                registration = ProviderOwnerRegistration(wrong,boot)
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
    expires = time.monotonic_ns() + 2_000_000_000
    final = registration_frame(packet, RegistrationPhase.QUALIFIED, attempt, expires_ns=expires)
    assert check_registration_frame(first, packet, RegistrationPhase.QUEUED).attempt == attempt
    assert (
        check_registration_frame(
            final, packet, RegistrationPhase.QUALIFIED, expected_attempt=attempt
        ).expires_ns
        == expires
    )
    changes = (
        (final[:-8], RegistrationPhase.QUALIFIED, attempt),
        (b"HPA2" + final[4:-8], RegistrationPhase.QUALIFIED, attempt),
        (final[:-8] + bytes(8), RegistrationPhase.QUALIFIED, attempt),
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
                controller_id=_CONTROLLER,
                original_root=str(directory / "archive"),
                original_archive_id=_CONTROLLER,
            ),
            selection_digest=_SELECTION,
            boot_id=_BOOT,
            host_pid_namespace=Path("/proc/self/ns/pid").stat().st_ino,
            host_mount_namespace=Path("/proc/self/ns/mnt").stat().st_ino,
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


@contextmanager
def _manager_helper_files(pid, monkeypatch):
    proc = Path("/proc", str(pid))
    with (
        (proc / "stat").open("rb") as stat_file,
        (proc / "cgroup").open("rb") as cgroup_file,
        os.fdopen(fcntl.fcntl(stat_file, fcntl.F_DUPFD_CLOEXEC, 128), "rb") as first,
        os.fdopen(
            fcntl.fcntl(cgroup_file, fcntl.F_DUPFD_CLOEXEC, first.fileno() + 1), "rb"
        ) as second,
    ):
        assert second.fileno() == first.fileno() + 1
        monkeypatch.setattr(protocol, "_SYSTEMD_FD_FIRST", first.fileno())
        monkeypatch.setenv("LISTEN_PID", str(os.getpid()))
        monkeypatch.setenv("LISTEN_FDS", "2")
        monkeypatch.setenv("LISTEN_FDNAMES", "custody-helper-stat:custody-helper-cgroup")
        monkeypatch.setattr(os, "getppid", lambda: 1)
        monkeypatch.setattr(protocol, "_FIXED_BROKER_LABEL", _label(os.getpid()))
        monkeypatch.setattr(protocol, "_FIXED_HELPER_LABEL", _label(pid))
        direct = protocol._custody_proc

        def only_own_proc(selected, leaf):
            assert selected != pid, "the protected exchange reopened a helper proc file"
            return direct(selected, leaf)

        monkeypatch.setattr(protocol, "_custody_proc", only_own_proc)
        yield


@pytest.mark.parametrize(
    "mode",
    [
        "same-api",
        "slow-auth",
        "different-api",
        "projection-drift",
        "manager-openfile",
        "late-finish",
        "manager-enrollment",
        "manager-grant-retired",
        "manager-reused-grant-fd",
        "manager-final-stamp-refusal",
        "manager-wrong-packet",
        "manager-empty-body",
        "manager-oversize-body",
        "manager-truncated-body",
    ],
)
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
        _HELPER,
        tmp_path,
        parent,
        transport._start(parent),
        _group(parent),
        _label(parent).hex(),
        mode,
    ) as helper:
        _substitute_role(monkeypatch, tmp_path, helper.pid)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as different:
            if mode == "different-api":
                different.connect(str(tmp_path / "witness.sock"))
                request = protocol.HostRequest("a" * 32, "status")
                protocol.send_frame(different, request.wire(), deadline=time.monotonic() + 1)
                different.shutdown(socket.SHUT_WR)
            manager_files = (
                _manager_helper_files(helper.pid, monkeypatch)
                if mode.startswith("manager-")
                else nullcontext()
            )
            with manager_files:
                _register_owned_api(boot, helper.pid, mode, monkeypatch)
        _signal(helper, b"stop\n")
        assert helper.wait(timeout=3) == 0


def _delay_final_epoch(boot, projections, loans, monkeypatch):
    original_epoch = boot.admission_epoch
    delayed = False

    def delayed_final_epoch():
        nonlocal delayed
        if len(projections) == 2 and not loans and not delayed:
            # Both OFDs belong to the listener and the genuine helper loan has closed.
            delayed = True
            time.sleep(2.01)
        return original_epoch()

    monkeypatch.setattr(boot, "admission_epoch", delayed_final_epoch)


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
        if len(projections) == 2:
            _retire_manager_grant(_self, directory, mode)
        return object() if len(projections) == 2 and mode == "projection-drift" else view

    if mode == "manager-final-stamp-refusal":
        _refuse_final_stamp(projections, loans, paths[0], monkeypatch)
    if mode == "late-finish":
        _delay_final_epoch(boot, projections, loans, monkeypatch)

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
        scope = ExitStack()
        listener = _open_owned_listener(
            scope, boot, expected, peer, paths, mode=mode, monkeypatch=monkeypatch
        )
        returned = None
        try:
            _signal(child, b"offer\n")
            returned = _observe(listener, expected, projections, mode)
            _signal(child, b"stop\n")
            assert child.wait(timeout=3) == 0
            if mode != "different-api":
                for path in paths:
                    with path.open("rb") as independent, pytest.raises(BlockingIOError):
                        fcntl.flock(independent, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            _retire_listener(listener, returned, mode)
            scope.close()
        with ExitStack() as original_locks:
            for path in paths:
                independent = original_locks.enter_context(path.open("rb"))
                fcntl.flock(independent, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _reject_received_body(monkeypatch, offered, mode):
    # Change only the body observation after the kernel delivers the original pair.
    recvmsg = socket.socket.recvmsg

    def receive(connection, *args):
        raw, ancillary, flags, address = recvmsg(connection, *args)
        if raw == offered:
            if mode == "manager-truncated-body":
                flags |= socket.MSG_TRUNC
            elif mode == "manager-oversize-body":
                raw = bytes(registration._MAX_PACKET_BYTES + 1)
            else:
                raw = b""
        return raw, ancillary, flags, address

    monkeypatch.setattr(socket.socket, "recvmsg", receive)


def _retire_listener(listener, returned, mode):
    listener.close()
    assert listener.rootless_offer_possible == (mode != "different-api")
    if returned is not None:
        with pytest.raises(registration.ProviderOwnerRegistrationError):
            listener.retire_refused_rootless_offer()
        returned.close()
    elif mode != "different-api":
        listener.retire_refused_rootless_offer()
        with pytest.raises(registration.ProviderOwnerRegistrationError):
            listener.retire_refused_rootless_offer()


def _refuse_final_stamp(projections, loans, path, monkeypatch):
    stamp = registration._stamp

    refused = False

    def fail_only_after_loan(info):
        nonlocal refused
        if (
            not refused
            and len(projections) == 2
            and not loans
            and info.st_ino == path.stat().st_ino
        ):
            refused = True
            msg = "final manager lock stamp refused"
            raise PermissionError(msg)
        return stamp(info)

    monkeypatch.setattr(registration, "_stamp", fail_only_after_loan)


def _retire_manager_grant(owner, directory, mode):
    if mode == "manager-grant-retired":
        # Both original lock descriptions have already been received.
        host_policy.POLICY.rename(directory / "retired.json")
    if mode == "manager-reused-grant-fd":
        path = host_policy.POLICY
        replacement = path.with_suffix(".next")
        replacement.touch(mode=0o600)
        replacement.write_bytes(path.read_bytes())
        replacement.replace(path)
        with path.open("rb") as copied:
            original = owner._manager_pins.inputs.grant_fd
            os.dup2(copied.fileno(), original, inheritable=False)


def _open_owned_listener(scope, boot, expected, peer, paths, *, mode, monkeypatch):  # noqa: PLR0913 - two independent process roles and manager pins
    if mode.startswith("manager-") and mode != "manager-openfile":
        inputs = scope.enter_context(_manager_inputs(boot, expected, peer, paths, monkeypatch))
        listener = enrollment.open_manager_rootless_registration(
            boot, expected, peer, enrollment.RootlessEnrollmentInputs(**inputs)
        )
        if mode.endswith("-body"):
            _reject_received_body(monkeypatch, listener._packet.encode(), mode)
        return listener
    pid = os.getpid()
    broker = protocol.RootlessCustodyPeer(pid, transport._start(pid), _group(pid), _label(pid))
    launch = protocol.RootlessCustodyLaunch(broker, bytes.fromhex("a" * 32))
    owner = issuer.ProtectedRootlessIssuerService.capture(
        boot, expected, peer, launch=launch, manager_helper_files=mode == "manager-openfile"
    )
    return registration.ProtectedProviderOwnerListener(
        boot, expected, startup_lock=paths[0], sql_lock=paths[1], issuer=owner
    )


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
        return None
    refusals = {
        "manager-wrong-packet": registration.ProviderOwnerRegistrationError,
        "manager-empty-body": registration.ProviderOwnerRegistrationError,
        "manager-oversize-body": registration.ProviderOwnerRegistrationError,
        "manager-truncated-body": registration.ProviderOwnerRegistrationError,
        "late-finish": registration.ProviderOwnerRegistrationError,
        "manager-final-stamp-refusal": PermissionError,
        "manager-grant-retired": enrollment.RootlessEnrollmentError,
        "manager-reused-grant-fd": enrollment.RootlessEnrollmentError,
        "projection-drift": issuer.RootlessProviderIssuerError,
    }
    error = refusals.get(mode)
    if error is not None:
        match = (
            "final manager lock stamp refused" if mode == "manager-final-stamp-refusal" else None
        )
        with pytest.raises(error, match=match):
            wait_for_registration()
        assert len(projections) == (
            1 if mode == "manager-wrong-packet" or mode.endswith("-body") else 2
        )
        with pytest.raises(registration.ProviderOwnerRegistrationError):
            listener.observe()
        with pytest.raises(registration.ProviderOwnerRegistrationError):
            listener.retire_refused_rootless_offer()
        return None
    returned = wait_for_registration()
    assert projections == [returned._peer, returned._peer]
    assert returned._peer.expected is expected
    returned.validate()
    return returned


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


@contextmanager
def _manager_inputs(boot, expected, peer, paths, monkeypatch):
    directory = boot.settings.runtime_directory
    policy = directory / "host-helper-policy.json"
    monkeypatch.setattr(host_policy, "POLICY", policy)
    monkeypatch.setattr(host_policy, "OWNER", os.getuid())
    monkeypatch.setattr(host_policy, "OWNER_GID", os.getgid())
    monkeypatch.setattr(enrollment, "_BROKER", _label(os.getpid()))
    # Use the actual label and owner of this disposable unprivileged inode.
    policy.touch(mode=0o600)
    monkeypatch.setattr(
        enrollment, "_POLICY_TYPE", os.getxattr(policy, "security.selinux").split(b":", 3)[2]
    )
    pending = {
        "schema_version": 2,
        "permissions": dict.fromkeys(host_policy.ACTIONS, False),
        "deployment_sha256": "b" * 64,
        "provider_custody": {
            "state": "pending",
            "archive_id": boot.settings.scope.original_archive_id,
        },
    }
    pending_hash = hashlib.sha256(host_policy._policy_bytes(pending)).hexdigest()
    grant = {
        **pending["provider_custody"],
        "state": "granted",
        "pending_sha256": pending_hash,
        "boot_id": boot.settings.boot_id,
        "helper": {"pid": peer.pid, "start_ticks": peer.start_ticks, "generation": "c" * 32},
        "broker": {
            "pid": os.getpid(),
            "start_ticks": transport._start(os.getpid()),
            "cgroup": _group(os.getpid()),
        },
        "attempt_id": "a" * 32,
        "expires_boottime_ns": time.clock_gettime_ns(time.CLOCK_BOOTTIME) + 45_000_000_000,
    }
    policy.write_bytes(host_policy._policy_bytes(pending | {"provider_custody": grant}))
    with ExitStack() as stack:
        grant_fd = stack.enter_context(policy.open("rb")).fileno()
        pidfd = os.pidfd_open(expected.pid)
        stack.callback(os.close, pidfd)
        namespaces = [
            os.open("/proc/self/ns/" + name, os.O_RDONLY | os.O_CLOEXEC) for name in ("pid", "mnt")
        ]
        for fd in namespaces:
            stack.callback(os.close, fd)
        lock_fds = []
        for path in paths:
            fd = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
            stack.callback(os.close, fd)
            lock_fds.append(fd)
        yield {
            "grant_fd": grant_fd,
            "pending_sha256": pending_hash,
            "helper_generation": "c" * 32,
            "api_pidfd": pidfd,
            "host_pidns_fd": namespaces[0],
            "host_mountns_fd": namespaces[1],
            "startup_lock": paths[0],
            "startup_path_fd": lock_fds[0],
            "sql_lock": paths[1],
            "sql_path_fd": lock_fds[1],
        }


@pytest.mark.parametrize(
    "substitution",
    [
        "foreign-pidfd",
        "stale-sql-epoch",
        "exchanged-host-view",
        "exchanged-locks",
        "grant-pending",
        "grant-permissions",
        "grant-expired",
        "grant-long",
        "helper-generation",
        "broker-birth",
        "wrong-boot",
        "archive",
        "copied-grant",
        "helper-manager-role",
        "writable-grant",
        "readable-lock",
        "pending-digest",
    ],
)
def test_manager_rootless_owner_refuses_before_publication(tmp_path, monkeypatch, substitution):
    tmp_path.chmod(0o750)
    paths = tmp_path / "api.lock", tmp_path / ".owner.lock"
    for path in paths:
        path.touch(mode=0o600)
    inode = 1 if substitution == "stale-sql-epoch" else paths[1].stat().st_ino
    boot = _bootstrap(monkeypatch, tmp_path, f'{{"selection":{{"lock_inode":"{inode}"}}}}'.encode())
    with (
        _launch(_API, tmp_path, "a" * 64, _CONTROLLER, _SELECTION, _BOOT, substitution) as selected,
        ExitStack() as stack,
    ):
        expected = _expected_api(selected.pid)
        # The receiver rejects each input before binding its private registration socket.
        with _launch(_API, tmp_path, "a" * 64, _CONTROLLER, _SELECTION, _BOOT, substitution) as aux:
            peer = protocol.RootlessCustodyPeer(
                aux.pid, transport._start(aux.pid), _group(aux.pid), _label(aux.pid)
            )
            _substitute_role(monkeypatch, tmp_path, aux.pid)
            stack.enter_context(_manager_helper_files(aux.pid, monkeypatch))
            inputs = stack.enter_context(_manager_inputs(boot, expected, peer, paths, monkeypatch))
            if substitution == "exchanged-host-view":
                inputs["host_mountns_fd"] = inputs["host_pidns_fd"]
            elif substitution == "foreign-pidfd":
                inputs["api_pidfd"] = os.pidfd_open(aux.pid)
                stack.callback(os.close, inputs["api_pidfd"])
            elif substitution == "exchanged-locks":
                inputs["startup_path_fd"] = inputs["sql_path_fd"]
            elif substitution == "readable-lock":
                inputs["startup_path_fd"] = stack.enter_context(paths[0].open("rb")).fileno()
            elif substitution == "helper-generation":
                inputs["helper_generation"] = "d" * 32
            elif substitution == "pending-digest":
                inputs["pending_sha256"] = "d" * 64
            elif substitution == "copied-grant":
                copied = tmp_path / "copy"
                copied.touch(mode=0o600)
                copied.write_bytes(host_policy.POLICY.read_bytes())
                inputs["grant_fd"] = stack.enter_context(copied.open("rb")).fileno()
            elif substitution == "writable-grant":
                inputs["grant_fd"] = stack.enter_context(host_policy.POLICY.open("r+b")).fileno()
            elif substitution == "helper-manager-role":
                monkeypatch.setenv("LISTEN_FDNAMES", "custody-helper-stat:unrelated")
            elif substitution != "stale-sql-epoch":
                _substitute_grant(substitution)
            with pytest.raises((ValueError, protocol.HostProtocolError)):
                enrollment.open_manager_rootless_registration(
                    boot, expected, peer, enrollment.RootlessEnrollmentInputs(**inputs)
                )
            assert not (tmp_path / "registration-api/owner-registration.sock").exists()


def _substitute_grant(substitution):
    document = host_policy._policy(host_policy.POLICY.read_bytes())
    grant = document["provider_custody"]
    if substitution == "grant-pending":
        document["provider_custody"] = {"state": "pending", "archive_id": _CONTROLLER}
    elif substitution == "grant-permissions":
        document["permissions"]["archive"] = True
    elif substitution == "broker-birth":
        grant["broker"]["start_ticks"] += 1
    elif substitution == "wrong-boot":
        grant["boot_id"] = _CONTROLLER
    elif substitution == "archive":
        grant["archive_id"] = _BOOT
    else:
        grant["expires_boottime_ns"] = time.clock_gettime_ns(time.CLOCK_BOOTTIME) + (
            -1 if substitution == "grant-expired" else 70_000_000_000
        )
    host_policy.POLICY.write_bytes(host_policy._policy_bytes(document))


@pytest.mark.parametrize(
    "change", ["original", "foreign-helper", "renamed", "other-parent", "other-proc"]
)
def test_disposable_grant_uses_held_helper_mount_and_original_directory_lookup(
    tmp_path, monkeypatch, change
):
    path = tmp_path / "policy.json"
    path.touch(mode=0o600)
    path.write_bytes(b"bounded")
    monkeypatch.setattr(host_policy, "POLICY", path)
    monkeypatch.setattr(host_policy, "OWNER", os.getuid())
    monkeypatch.setattr(host_policy, "OWNER_GID", os.getgid())
    monkeypatch.setattr(
        enrollment, "_POLICY_TYPE", os.getxattr(path, "security.selinux").split(b":", 3)[2]
    )
    monkeypatch.setattr(
        enrollment,
        "_POLICY_DIRECTORY_TYPE",
        os.getxattr(tmp_path, "security.selinux").split(b":", 3)[2],
    )
    with ExitStack() as stack:
        grant = stack.enter_context(path.open("rb"))
        parent = tmp_path
        if change == "other-parent":
            parent = tmp_path / "other"
            parent.mkdir(mode=0o700)
        directory = os.open(parent, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        stack.callback(os.close, directory)
        source = "stat" if change == "other-proc" else "mountinfo"
        proc = stack.enter_context((Path("/proc/self") / source).open("rb"))
        view = enrollment.RootlessFixtureGrant(directory, proc.fileno())
        expected = os.getpid() + (1 if change == "foreign-helper" else 0)
        if change == "renamed":
            path.rename(path.with_suffix(".old"))
            path.touch(mode=0o600)
            path.write_bytes(b"bounded")
        if change == "original":
            raw, stamp = enrollment._original_grant(grant.fileno(), view, expected)
            assert raw == b"bounded"
            assert stamp[:2] == (path.stat().st_dev, path.stat().st_ino)
        else:
            with pytest.raises((ValueError, protocol.HostProtocolError)):
                enrollment._original_grant(grant.fileno(), view, expected)


@pytest.mark.parametrize(
    "change", ["original", "socket-replacement", "parent-mode", "parent-label", "socket-label"]
)
def test_broker_fixture_address_pins_actual_socket_and_selected_directory(
    tmp_path, monkeypatch, change
):
    folder = tmp_path / "isolated"
    folder.mkdir(mode=0o700 if change == "parent-mode" else 0o750)
    name = folder / "provider-custody.sock"
    monkeypatch.setattr(protocol, "FIXTURE_CUSTODY_ADDRESS", str(name))
    pid = os.getpid()
    broker = protocol.RootlessCustodyPeer(pid, transport._start(pid), _group(pid), _label(pid))
    owner = object.__new__(issuer.ProtectedRootlessIssuerService)
    owner._launch = protocol.RootlessCustodyLaunch(
        broker, bytes.fromhex("ab" * 16), disposable=True
    )
    system = dict(vars(os))

    def root_fields(info):
        fields = {k: getattr(info, k) for k in dir(info) if k.startswith("st_")}
        return SimpleNamespace(**(fields | {"st_uid": 0, "st_gid": 0}))

    def label(path, _name, **_kwargs):
        if str(path).endswith("/."):
            return b"wrong" if change == "parent-label" else protocol.FIXTURE_CUSTODY_PARENT_LABEL
        return b"wrong" if change == "socket-label" else issuer._CUSTODY_SOCKET_LABEL

    system.update(
        fstat=lambda fd: root_fields(os.fstat(fd)),
        stat=lambda *a, **kw: root_fields(os.stat(*a, **kw)),  # noqa: PTH116 - real descriptor-relative lookup
        getxattr=label,
    )
    monkeypatch.setattr(issuer, "os", SimpleNamespace(**system))
    monkeypatch.setattr(
        issuer, "protected_directory", lambda path, _owner: transport._directory(path, os.getuid())
    )
    with (
        socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as actual,
        socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as other,
    ):
        actual.bind(str(name))
        name.chmod(0o600)
        actual.listen(1)
        if change == "original":
            with (
                owner._helper_address() as address,
                socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client,
            ):
                client.connect(address)
                with actual.accept()[0] as server:
                    assert client.send(b"fixed") == 5
                    assert server.recv(8) == b"fixed"
        else:
            with pytest.raises(issuer.RootlessProviderIssuerError), owner._helper_address():  # noqa: PT012 - actual replacement during the held scope
                assert change == "socket-replacement"
                name.unlink()
                other.bind(str(name))
                name.chmod(0o600)
