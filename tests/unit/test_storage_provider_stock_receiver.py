"""Actual stock transport descriptors and refusal tests, independent of installed qualification."""

import array
import contextlib
import errno
import fcntl
import hashlib
import json
import multiprocessing
import os
import select
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import PropertyMock, create_autospec

import pytest

from hfcache import host_peer, host_protocol
from hfcache import storage_provider_rootless_enrollment as enrollment
from hfcache import storage_provider_stock_broker as broker
from hfcache import storage_provider_stock_manager as manager
from hfcache import storage_provider_stock_observer as observer
from hfcache import storage_provider_stock_phase as phase
from hfcache import storage_provider_stock_selection as selection
from hfcache import storage_provider_stock_wire as wire
from hfcache.host_protocol import LivePeer
from hfcache.storage_provider_owner_registration import ProtectedProviderOwnerListener
from hfcache.storage_provider_rootless_phase import PhaseBinding, RootlessPhaseError
from hfcache.storage_provider_stock_broker import _wait_exit
from hfcache.storage_provider_stock_phase import StockPhaseChannel
from hfcache.storage_provider_stock_wire import StockRegistrationError
from hfcache.storage_provider_transport import ProtectedProviderPeer


@contextlib.contextmanager
def local_channels():
    # The deployment constructor separately requires an enrolled SELinux peer and unit.
    # Exercise real SO_PEERPIDFD/SCM_PIDFD in this unprivileged test process.
    with contextlib.ExitStack() as owners:
        result = []
        for endpoint in socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET):
            channel = object.__new__(wire.StockChannel)
            channel.connection = endpoint
            channel.peer = LivePeer(endpoint)
            wire.configure(endpoint)
            owners.enter_context(channel)
            result.append(channel)
        yield result


def test_private_protocol_keeps_only_the_authenticated_path_descriptor(tmp_path):
    original = tmp_path / "named"
    original.touch()
    descriptor = os.open(original, os.O_PATH | os.O_CLOEXEC)
    try:
        with local_channels() as (sender, receiver):
            sent = {"kind": "selected", "attempt": "a" * 32}
            sender.send(sent, (descriptor,))
            received, (duplicate,) = receiver.receive(rights=1)
            try:
                assert received == sent
                assert duplicate != descriptor
                assert os.path.samestat(os.fstat(descriptor), os.fstat(duplicate))
                assert fcntl.fcntl(duplicate, fcntl.F_GETFL) & os.O_PATH
                assert not os.get_inheritable(duplicate)
            finally:
                os.close(duplicate)
    finally:
        os.close(descriptor)


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "short",
        "extra",
        "wrong-leaf",
        "stale-selection",
        "wrong-batch",
        "wrong-host-lock",
        "missing-identities",
        "wrong-identity",
    ],
)
def test_selected_observer_receives_exact_proc_files_and_closes_every_offer(monkeypatch, fault):
    pid = os.getpid()
    leaves = (
        "stat",
        "status",
        "cgroup",
        "cmdline",
        "uid_map",
        "gid_map",
        "mountinfo",
        "attr/current",
    )
    selection = {"kind": "select", "api_pid": pid, "attempt": "1" * 32}
    monkeypatch.setenv("LISTEN_PID", str(pid))
    monkeypatch.setenv("LISTEN_FDNAMES", "host-locks")
    monkeypatch.setenv("LISTEN_FDS", "1")
    with contextlib.ExitStack() as originals, local_channels() as (sender, receiver):
        sources = []
        for leaf in leaves:
            fd = os.open(Path("/proc", str(pid), leaf), os.O_RDONLY | os.O_CLOEXEC)
            originals.callback(os.close, fd)
            sources.append(fd)
        for batch, originals_in_batch in enumerate((sources[:4], sources[4:])):
            fds = originals_in_batch
            stamps = [[os.fstat(fd).st_dev, os.fstat(fd).st_ino] for fd in fds]
            body = selection | {"kind": "api-proc-files", "batch": batch, "identities": stamps}
            if batch == 1:
                if fault == "short":
                    fds = fds[:-1]
                elif fault == "extra":
                    # Bypass the sender-side maximum to exercise receiver truncation/refusal.
                    receiver_fds = [*fds, fds[0]]
                    sender.connection.sendmsg(
                        [wire.encode({"version": 1, "body": body})],
                        [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", receiver_fds))],
                    )
                    continue
                elif fault == "wrong-leaf":
                    fds = list(reversed(fds))
                elif fault == "stale-selection":
                    body["attempt"] = "2" * 32
                elif fault == "wrong-batch":
                    body["batch"] = True  # JSON true compares equal to integer batch 1
                elif fault == "wrong-identity":
                    stamps[0][1] += 1
                elif fault == "missing-identities":
                    del body["identities"]
            sender.send(body, tuple(fds))
        fd_directory = Path("/proc/self/fd")
        before = set(fd_directory.iterdir())
        locks = os.open("/proc/stat" if fault == "wrong-host-lock" else "/proc/locks", os.O_RDONLY)
        monkeypatch.setattr(observer, "_SYSTEMD_FD_FIRST", locks)
        with contextlib.ExitStack() as received:
            if fault is None:
                stages = []
                inputs = observer._Inputs(pid, received, receiver, selection, stages.append)
                assert stages == ["API proc descriptors"]
                assert tuple(inputs.leaves) == ("/proc/locks", *leaves)
                assert [os.fstat(inputs.leaves[leaf]).st_ino for leaf in leaves] == [
                    os.fstat(fd).st_ino for fd in sources
                ]
            else:
                with pytest.raises((RootlessPhaseError, StockRegistrationError)):
                    observer._Inputs(pid, received, receiver, selection, lambda _stage: None)
        assert set(fd_directory.iterdir()) == before


def test_private_protocol_refuses_inherited_socket_sender():
    with local_channels() as (sender, receiver):
        fd = sender.connection.fileno()
        code = (
            "import socket,sys; s=socket.socket(fileno=int(sys.argv[1]));"
            's.send(b\'{"body":{},"version":1}\')'
        )
        subprocess.run([sys.executable, "-c", code, str(fd)], pass_fds=(fd,), check=True)
        with pytest.raises(StockRegistrationError):
            receiver.receive()


def _retiring_sender(path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as connection:
        wire.configure(connection)
        connection.connect(str(path))
        channel = object.__new__(wire.StockChannel)
        channel.connection = connection
        with contextlib.closing(LivePeer(connection)) as channel.peer:
            channel.send({"kind": "retired", "attempt": "a" * 32})
            reply, fds = channel.receive()
            assert (reply, fds) == ({"kind": "retirement-observed", "attempt": "a" * 32}, ())
            channel.finish_writing()


def test_original_terminal_sender_lives_through_authentication_and_acknowledgement(
    tmp_path, monkeypatch
):
    # The spawned sender imports this test module by name under pytest's importlib mode.
    monkeypatch.syspath_prepend(str(Path(__file__).parents[2]))
    # The original peer pidfd must still be live after receiving its final packet.
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
        wire.configure(listener)
        path = tmp_path / "stock-retire.sock"
        listener.bind(str(path))
        listener.listen(1)
        listener.settimeout(5)
        sender = multiprocessing.get_context("spawn").Process(target=_retiring_sender, args=(path,))
        sender.start()
        try:
            conn, _ = listener.accept()
            with conn, contextlib.closing(LivePeer(conn)) as peer:
                channel = object.__new__(wire.StockChannel)
                channel.connection, channel.peer = conn, peer
                assert channel.receive() == ({"kind": "retired", "attempt": "a" * 32}, ())
                assert sender.is_alive()
                channel.send({"kind": "retirement-observed", "attempt": "a" * 32})
                channel.wait_for_write_shutdown()
            sender.join(5)
            assert sender.exitcode == 0
        finally:
            if sender.is_alive():
                sender.kill()
            sender.join()
            sender.close()


@pytest.mark.parametrize("fault", [None, "wrong-birth", "wrong-instance", "swapped", "extra"])
def test_broker_acknowledges_only_the_matched_original_helper_files(monkeypatch, fault):
    pid = os.getpid()
    proc = Path("/proc", str(pid))
    birth = host_peer._stat_identity((proc / "stat").read_bytes(), pid)
    cgroup = (proc / "cgroup").read_text().strip().removeprefix("0::")
    monkeypatch.setattr(broker, "_HELPER_GROUP", cgroup)
    monkeypatch.setattr(host_protocol, "_require_manager_broker", lambda: None)
    instance = pid + 1 if fault == "wrong-instance" else pid
    monkeypatch.setattr(
        broker,
        "_read_proc",
        lambda *_args: (
            f"0::/system.slice/hfcache-stock-rootless-broker@{instance}.service\n".encode()
        ),
    )
    packet = {
        "kind": "helper-files",
        "challenge": "a" * 32,
        "pid": pid,
        "birth": birth + (fault == "wrong-birth"),
    }
    with (
        (proc / "stat").open("rb") as stat_file,
        (proc / "cgroup").open("rb") as cg_file,
        local_channels() as (sender, receiver),
    ):
        fds = (stat_file.fileno(), cg_file.fileno())
        if fault == "swapped":
            fds = tuple(reversed(fds))
        elif fault == "extra":
            fds = (*fds, stat_file.fileno())
        before = set(Path("/proc/self/fd").iterdir())
        sender.send(packet, fds)
        with contextlib.ExitStack() as received:
            if fault is None:
                peer = broker._receive_helper(receiver, received)
                reply, extra = sender.receive()
                assert reply == packet | {"kind": "helper-files-bound"}
                assert extra == ()
                peer.require_generation()
            else:
                with pytest.raises((host_protocol.HostProtocolError, StockRegistrationError)):
                    broker._receive_helper(receiver, received)
        assert set(Path("/proc/self/fd").iterdir()) == before


@pytest.mark.parametrize("raw", [b'{"version":2,"body":{}}', b'{"body":{},"version":true}', b"{}"])
def test_private_protocol_refuses_wrong_frame_without_retaining_rights(tmp_path, raw):
    with local_channels() as (sender, receiver), (tmp_path / "owned").open("w") as owned:
        before = set(Path("/proc/self/fd").iterdir())
        socket.send_fds(sender.connection, [raw], [owned.fileno()])
        with pytest.raises(StockRegistrationError):
            receiver.receive(rights=1)
        assert set(Path("/proc/self/fd").iterdir()) == before


@pytest.fixture
def projection_pins(tmp_path, monkeypatch):
    parent = tmp_path / "api"
    parent.mkdir()
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as endpoint:
        endpoint.bind(str(parent / "owner-registration.sock"))
        parent_fd = os.open(parent, os.O_DIRECTORY | os.O_PATH)
        child = os.open(parent / "owner-registration.sock", os.O_PATH)
        try:
            monkeypatch.setattr(phase, "_PARENT", parent)
            mount = {
                "container_id": phase._mount_id(parent_fd),
                "directory": [parent.stat().st_dev, parent.stat().st_ino],
                "directory_mode": parent.stat().st_mode & 0o7777,
            }
            # Installed host qualification has separate coverage. Exercise the actual
            # socket, pidfd, O_PATH roles, mount identities, names and descriptor cleanup.
            monkeypatch.setattr(phase, "validate_kernel", lambda *_args, **_kwargs: None)
            info = os.fstat(child)
            yield (parent_fd, child), mount, (*phase._stamp(info), info.st_ctime_ns)
        finally:
            os.close(child)
            os.close(parent_fd)


def _answer_projection(channel, fds, mount, *, fault=None):
    request, _ = channel.receive()
    assert request["phase"] == "before-intake"
    if fault == "bad-echo":
        request["nonce"] = "wrong"
    channel.send(
        {"kind": "observed", "request": request, "kernel": {"witness": {}, "projection": mount}},
        fds[::-1] if fault == "reversed" else fds,
    )


def _deny_mount_flags(_fd):
    raise PermissionError(errno.EACCES, "mount flags unavailable")


@pytest.mark.parametrize(
    "fault", [None, "writable", "reversed", "other-errno", "bad-echo", "close"]
)
def test_first_projection_requires_verified_mount_flags_and_clean_descriptor_retirement(
    projection_pins, monkeypatch, fault
):
    fds, mount, endpoint = projection_pins
    grant = create_autospec(PhaseBinding, instance=True)
    grant.attempt = "a" * 32
    grant.epoch = "e" * 64
    grant.expires_boottime_ns = time.clock_gettime_ns(time.CLOCK_BOOTTIME) + 10**10
    grant.scope.return_value = {}
    with local_channels() as (channel, manager_end), contextlib.ExitStack() as held:
        channel.role = "manager"
        peer = create_autospec(ProtectedProviderPeer, instance=True)
        peer.pid = os.getpid()
        pin = StockPhaseChannel(channel, grant, peer, {})
        pidfd = os.pidfd_open(peer.pid)
        held.callback(os.close, pidfd)
        if fault is None:
            monkeypatch.setattr(os, "fstatvfs", lambda _fd: SimpleNamespace(f_flag=os.ST_RDONLY))
        if fault == "other-errno":

            def refuse(_fd):
                raise PermissionError(errno.EPERM, "unavailable")

            monkeypatch.setattr(os, "fstatvfs", refuse)

        if fault == "close":
            received = set()
            original_close = os.close

            def denied(fd):
                received.add(fd)
                _deny_mount_flags(fd)

            def failed_close(fd):
                original_close(fd)
                if fd in received:
                    received.remove(fd)
                    raise OSError(errno.EIO, "close outcome uncertain")

            monkeypatch.setattr(os, "fstatvfs", denied)
            monkeypatch.setattr(os, "close", failed_close)

        before = set(Path("/proc/self/fd").iterdir())
        with ThreadPoolExecutor(max_workers=1) as worker:
            sent = worker.submit(_answer_projection, manager_end, fds, mount, fault=fault)
            expected = (
                pytest.raises((StockRegistrationError, OSError))
                if fault
                else contextlib.nullcontext()
            )
            with expected as failure:
                pin.observe(
                    phase="before-intake",
                    api_pidfd=pidfd,
                    endpoint=endpoint,
                    deadline=time.monotonic() + 2,
                )
            sent.result(timeout=5)
        if failure is not None:
            assert type(failure.value) is not phase.ProjectionFlagsDeniedError
        assert (pin.stage, pin.count) == ("failed" if fault else "open", 1)
        assert set(Path("/proc/self/fd").iterdir()) == before


def test_exit_check_requires_original_pidfd():
    with subprocess.Popen([sys.executable, "-c", "pass"]) as child:
        fd = os.pidfd_open(child.pid)
        try:
            _wait_exit(fd)
            assert child.wait(timeout=2) == 0
        finally:
            os.close(fd)


@pytest.mark.parametrize("broker", [True, False])
def test_role_accepts_only_its_own_pid1_deployment_slot(monkeypatch, broker):
    names = ["stock-deployment"]
    if broker:
        names = sorted(selection._BROKER_FILES) + names
    marked = []
    monkeypatch.setattr(os, "set_inheritable", lambda fd, value: marked.append((fd, value)))
    monkeypatch.setenv("LISTEN_PID", str(os.getpid()))
    monkeypatch.setenv("LISTEN_FDNAMES", ":".join(names))
    monkeypatch.setenv("LISTEN_FDS", str(len(names)))
    fd = selection._deployment_slot(broker=broker)
    assert marked == [(fd, False)]
    assert fd == 3 + names.index("stock-deployment")
    for extra in ("extra", "stock-deployment"):
        monkeypatch.setenv("LISTEN_FDNAMES", ":".join([*names, extra]))
        monkeypatch.setenv("LISTEN_FDS", str(len(names) + 1))
        with pytest.raises(StockRegistrationError):
            selection._deployment_slot(broker=broker)
    monkeypatch.setenv("LISTEN_PID", str(os.getpid() + 1))
    monkeypatch.setenv("LISTEN_FDNAMES", ":".join(names))
    monkeypatch.setenv("LISTEN_FDS", str(len(names)))
    with pytest.raises(StockRegistrationError):
        selection._deployment_slot(broker=broker)


@pytest.mark.parametrize("custody", [None, "isolated-registration-v1", "stock-registration-v1"])
def test_stock_receiver_requires_the_explicit_indexed_custody_profile(
    tmp_path, monkeypatch, custody
):
    app, caddy = "a" * 64, "c" * 64
    runtime = {
        "schema_version": 2,
        "service_uid": 981,
        "service_gid": 981,
        "app_image": "sha256:" + app,
        "caddy_image": "sha256:" + caddy,
        "archive_mode": "manual-writer",
        "provider_api_projection": True,
        "provider_owner_registration": True,
    }
    if custody is not None:
        runtime["provider_custody_profile"] = custody
    body = json.dumps(runtime).encode()
    evidence = {
        "runtime_profile_sha256": hashlib.sha256(body).hexdigest(),
        "app_image_sha256": app,
        "caddy_image_sha256": caddy,
    }
    deployment = {"profile_evidence": evidence, "api_principal": {"host_uid": 981, "host_gid": 981}}
    monkeypatch.setattr(selection, "_local", lambda _path: None)
    monkeypatch.setattr(selection.host_peer, "_indexed", lambda *_args: body)
    if custody == "stock-registration-v1":
        selection._stock_runtime(tmp_path, deployment)
        evidence["runtime_profile_sha256"] = "1" * 64
    with pytest.raises(StockRegistrationError):
        selection._stock_runtime(tmp_path, deployment)


@contextlib.contextmanager
def _refusal_originals(paths, names, selected, stage, *, shared):
    grant = selected["enrollment"]
    with contextlib.ExitStack() as held:
        # This separate live process is the sole owner of the two read/write OFDs.
        second = "LOCK_SH" if shared else "LOCK_EX"
        child = held.enter_context(
            subprocess.Popen(
                [
                    sys.executable,
                    "-IS",
                    "-c",
                    (
                        "import fcntl,sys; a,b=[open(p,'r+b') for p in sys.argv[1:]]; "
                        f"fcntl.flock(a,fcntl.LOCK_EX); fcntl.flock(b,fcntl.{second}); "
                        "print('ready',flush=True); sys.stdin.buffer.read(1)"
                    ),
                    *map(str, paths),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            )
        )
        held.callback(child.communicate, b"x")
        assert child.stdout is not None
        assert child.stdout.readline() == b"ready\n"
        peer = SimpleNamespace(pid=child.pid, uid=os.getuid(), gid=os.getgid())
        pidfd = os.pidfd_open(child.pid)
        held.callback(os.close, pidfd)
        identity = observer.live_pidfd(pidfd, child.pid)
        proc = object.__new__(observer._Inputs)
        proc.pid = child.pid
        locks_fd = os.open("/proc/locks", os.O_RDONLY | os.O_CLOEXEC)
        held.callback(os.close, locks_fd)
        proc.leaves = {"/proc/locks": locks_fd}
        proc.identities = {}
        opener = create_autospec(ProtectedProviderOwnerListener, instance=True)
        opener.rootless_offer_possible = False
        opener._unverified_pin = opener._registration = None
        inputs = create_autospec(enrollment.RootlessEnrollmentInputs, instance=True)
        inputs.stock_phase = SimpleNamespace(expected=peer, stage=stage, count=int(stage == "open"))
        inputs.api_pidfd = pidfd
        inputs.startup_path_fd, inputs.sql_path_fd = names
        binding = create_autospec(PhaseBinding, instance=True)
        binding.attempt, binding.epoch = selected["attempt"], selected["epoch"]
        binding.broker_invocation = grant["broker_invocation"]
        binding.grant_sha256 = grant["grant_sha256"]
        binding.expires_boottime_ns = grant["expires_boottime_ns"]
        binding.original_locks = [
            (str(path), observer._stamp(os.fstat(fd)))
            for path, fd in zip(paths, names, strict=True)
        ]

        yield child, pidfd, identity, proc, opener, inputs, binding


@pytest.fixture
def refusal_lock_names(tmp_path, monkeypatch):
    paths = (tmp_path / "api.lock", tmp_path / ".owner.lock")
    for path in paths:
        path.touch(mode=0o600)
    # Substitute only the deployment-specific names, mount policy and SELinux labels.
    monkeypatch.setattr(enrollment, "_stock_lock_label", lambda _address: None)
    monkeypatch.setattr(manager, "_lock_label", lambda _fd: None)

    @contextlib.contextmanager
    def lock_names(_budget):
        with contextlib.ExitStack() as names:
            fds = tuple(os.open(path, os.O_PATH | os.O_CLOEXEC) for path in paths)
            for fd in fds:
                names.callback(os.close, fd)
            yield fds[0], fds[1]

    monkeypatch.setattr(observer, "_host_locks", lock_names)
    return paths, lock_names


def _faulty_witness(monkeypatch, witness, names, fault):
    send = witness.send
    if fault in {"extra-right", "wrong-nonce", "early-shutdown"}:

        def faulty_receipt(body, fds=(), **kwargs):
            if fault == "early-shutdown" and body["kind"] == "refusal-completion-observed":
                witness.finish_writing()
                return
            if fault != "early-shutdown" and body["kind"] == "refusal-acknowledged":
                if fault == "extra-right":
                    fds = (names[0],)
                else:
                    body = body | {"request": body["request"] | {"nonce": "bad"}}
            send(body, fds, **kwargs)

        monkeypatch.setattr(witness, "send", faulty_receipt)


@pytest.mark.parametrize(
    ("stage", "fault"),
    [
        ("fresh", None),
        ("open-after-expiry", None),
        ("projection-denied", None),
        ("projection-denied", "missing-flock"),
        ("fresh", "missing-flock"),
        ("fresh", "wrong-grant"),
        ("fresh", "extra-right"),
        ("fresh", "wrong-nonce"),
        ("fresh", "early-shutdown"),
    ],
)
def test_original_live_api_and_three_party_refusal(  # noqa: PLR0915 - retain the original participants through the final acknowledgement
    refusal_lock_names, projection_pins, monkeypatch, stage, fault
):
    paths, lock_names = refusal_lock_names
    attempt, epoch = "a" * 32, "e" * 64
    expires = time.clock_gettime_ns(time.CLOCK_BOOTTIME) + 10 * 10**9
    if stage == "open-after-expiry":
        stage = "open"
        expires = time.clock_gettime_ns(time.CLOCK_BOOTTIME) - 10**9
    grant = {
        "broker_invocation": "b" * 32,
        "grant_sha256": "f" * 64,
        "expires_boottime_ns": expires,
    }
    selected = {"attempt": attempt, "epoch": epoch, "enrollment": grant}
    with (
        lock_names(None) as names,
        _refusal_originals(
            paths, names, selected, stage, shared=fault == "missing-flock"
        ) as originals,
        local_channels() as (receiver, manager_broker),
        local_channels() as (manager_witness, witness),
    ):
        child, pidfd, identity, proc, opener, inputs, binding = originals
        pins, mount, endpoint = projection_pins
        if stage == "projection-denied":
            receiver.role = "manager"
            inputs.stock_phase = StockPhaseChannel(
                receiver, binding, inputs.stock_phase.expected, {}
            )
            monkeypatch.setattr(os, "fstatvfs", _deny_mount_flags)
        _faulty_witness(monkeypatch, witness, names, fault)
        if fault == "wrong-grant":
            selected["enrollment"] = grant | {"grant_sha256": "1" * 64}

        def observe():
            try:
                if stage == "projection-denied":
                    _answer_projection(witness, pins, mount)
                request, fds = witness.receive(rights=0)
                assert not fds
                observer._observe_refusal(
                    witness,
                    request,
                    selection=selected,
                    original_locks=names,
                    inputs=proc,
                    pidfd=pidfd,
                    identity=identity,
                )
            finally:
                witness.connection.shutdown(socket.SHUT_RDWR)

        def relay():
            try:
                return manager._relay(
                    manager_broker,
                    manager_witness,
                    attempt,
                    epoch,
                    pidfd,
                    child.pid,
                    grant,
                    {},
                    names,
                )
            finally:
                manager_witness.connection.shutdown(socket.SHUT_RDWR)
                manager_broker.connection.shutdown(socket.SHUT_RDWR)

        with ThreadPoolExecutor(max_workers=2) as others:
            observed, relayed = others.submit(observe), others.submit(relay)
            failure = None
            if stage == "projection-denied":
                with pytest.raises(phase.ProjectionFlagsDeniedError) as denied:
                    inputs.stock_phase.observe(
                        phase="before-intake",
                        api_pidfd=pidfd,
                        endpoint=endpoint,
                        deadline=time.monotonic() + 2,
                    )
                failure = denied.value
                assert (inputs.stock_phase.stage, inputs.stock_phase.count) == ("failed", 1)
            if fault is None:
                broker._finish_refused_intake(opener, receiver, inputs, binding, failure=failure)
                assert relayed.result(timeout=5) is False
                observed.result(timeout=5)
            else:
                with pytest.raises((OSError, StockRegistrationError)):
                    broker._finish_refused_intake(
                        opener, receiver, inputs, binding, failure=failure
                    )
                with pytest.raises(StockRegistrationError):
                    relayed.result(timeout=5)
                if fault in {"wrong-grant", "missing-flock"}:
                    with pytest.raises(RootlessPhaseError):
                        observed.result(timeout=5)
        assert child.poll() is None
        for path in paths:
            with path.open("r+b") as competitor, pytest.raises(BlockingIOError):
                fcntl.flock(competitor, fcntl.LOCK_EX | fcntl.LOCK_NB)


@pytest.mark.parametrize(
    "fault",
    [
        "close",
        "opaque",
        "qualified",
        "unverified",
        "owner",
        "started-phase",
        "rechecked",
        "after-intake",
    ],
)
def test_broker_cannot_send_no_offer_if_custody_or_phase_is_uncertain(monkeypatch, fault):
    calls = []

    def closed():
        calls.append("close")
        if fault == "close":
            raise OSError

    def known():
        calls.append("known")
        if fault == "opaque":
            raise StockRegistrationError

    def qualified():
        assert calls == ["close", "known"]
        return fault == "qualified"

    intake = create_autospec(ProtectedProviderOwnerListener, instance=True)
    intake.close.side_effect = closed
    type(intake).rootless_offer_possible = PropertyMock(side_effect=qualified)
    intake._registration = object() if fault == "owner" else None
    intake._unverified_pin = object() if fault == "unverified" else None
    monkeypatch.setattr(broker, "_pins_known", known)
    inputs = create_autospec(enrollment.RootlessEnrollmentInputs, instance=True)
    stage = {"rechecked": "open", "after-intake": "closed"}.get(fault, "failed")
    inputs.stock_phase = SimpleNamespace(stage=stage, count=2 if stage != "failed" else 1)
    channel = create_autospec(wire.StockChannel, instance=True)
    failure = phase.ProjectionFlagsDeniedError() if fault == "qualified" else None
    with pytest.raises((OSError, StockRegistrationError)):
        broker._finish_refused_intake(
            intake, channel, inputs, create_autospec(PhaseBinding, instance=True), failure=failure
        )
    channel.send.assert_not_called()
    assert calls == (["close"] if fault == "close" else ["close", "known"])


def test_authenticated_refused_pair_waits_for_exact_api_exit_without_negative_ack(monkeypatch):
    checked = []
    monkeypatch.setattr(broker, "_pins_known", lambda: checked.append("known"))
    intake = create_autospec(ProtectedProviderOwnerListener, instance=True)
    intake.close.side_effect = lambda: checked.append("closed")
    intake._registration = None
    intake._unverified_pin = object()
    intake.rootless_offer_possible = True
    inputs = create_autospec(enrollment.RootlessEnrollmentInputs, instance=True)
    channel = create_autospec(wire.StockChannel, instance=True)
    with subprocess.Popen(
        [sys.executable, "-IS", "-c", "import sys; sys.stdin.buffer.read(1)"], stdin=subprocess.PIPE
    ) as child:
        api = os.pidfd_open(child.pid)
        inputs.api_pidfd = api

        waiting = Event()

        def wait_exit(fd):
            assert fd == api
            waiting.set()
            _wait_exit(fd)

        monkeypatch.setattr(broker, "_wait_exit", wait_exit)

        def retire():
            assert checked == ["closed", "known"]
            assert select.select([api], [], [], 0)[0] == [api]
            checked.append("retired")

        intake.retire_refused_rootless_offer.side_effect = retire
        try:
            with ThreadPoolExecutor(max_workers=1) as worker:
                result = worker.submit(
                    broker._finish_refused_intake,
                    intake,
                    channel,
                    inputs,
                    create_autospec(PhaseBinding, instance=True),
                )
                try:
                    assert waiting.wait(5)
                    assert not result.done()
                finally:
                    child.communicate(b"x", timeout=5)
                result.result(timeout=5)
            assert checked == ["closed", "known", "retired"]
            channel.send.assert_not_called()
        finally:
            os.close(api)


def test_final_refusal_checks_grant_boottime_after_suspend(monkeypatch):
    expires = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
    deadline = wire.refusal_deadline(expires)
    monkeypatch.setattr(time, "clock_gettime_ns", lambda _clock: expires + 6 * 10**9)
    assert time.monotonic() < deadline
    with pytest.raises(StockRegistrationError):
        wire.require_refusal_window(expires)
