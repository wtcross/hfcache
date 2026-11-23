"""ADR-177 selected rootless enrollment through the ordinary ASGI startup."""

import array
import asyncio
import fcntl
import json
import multiprocessing
import os
import socket
import struct
import tempfile
import time
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from httpx import ASGITransport, AsyncClient

from hfcache import host_helper_client as helper
from hfcache import host_protocol
from hfcache import storage_provider_owner_registration as registration
from hfcache import storage_provider_rootless_donor as donor
from hfcache import storage_provider_transport as transport
from hfcache.api.app import PREFIX, create_app
from hfcache.api.host_status import open_host_helper
from hfcache.authority_models import SelectionIdentity, identity_digest
from hfcache.authority_owner_loans import OwnerLoanError
from hfcache.authority_selection import startup_selection
from hfcache.errors import SafetyError
from hfcache.server_config import InstalledPolicy, ServerConfig, StorageTargetsConfig
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope
from hfcache.storage_provider_rootless_rendezvous import RegistrationPhase, registration_frame
from hfcache.storage_provider_serial_driver import SelectedStorageProviderDriver
from hfcache.storage_provider_state import StorageProviderState
from tests.unit.test_host_helper_client import (
    BOOT,
    DEPLOYMENT,
    UnixTestBinding,
    runtime_binding,
    unix_service,
)
from tests.unit.test_native_issuer_fixture import (
    _local_registration_listener,
    _seed_local_selection,
)
from tests.unit.test_storage_provider_owner_registration import (
    _ensure_locks_released,
    _ensure_locks_still_held,
)

_ATTEMPT = bytes(range(16))


@pytest.fixture
def selected(tmp_path_factory, monkeypatch):
    # Spawn must import the donor under both pytest importlib and console entry points.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    # Private worker Unix roles require short pathnames. All state is test-owned.
    with tempfile.TemporaryDirectory(prefix="oe-", dir=tmp_path_factory.getbasetemp()) as name:
        root = Path(name)
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        selection = SelectionIdentity.model_validate(_seed_local_selection(root))
        marker = root / "authority.json"
        marker.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "phase": "selected",
                    "transition_id": "a" * 32,
                    "selection": selection.model_dump(mode="json"),
                    "restore_id": None,
                    "execution_id": None,
                }
            )
        )
        marker.chmod(0o400)
        server = ServerConfig.model_validate(
            {
                "schema_version": 1,
                "state_directory": str(root / "operations"),
                "credentials": {"writer": {"file": str(root / "credentials/writer.token")}},
                "read_index": {"profile": "indexed", "directory": str(root / "index")},
                "authority": {
                    "profile": "database",
                    "selection_file": str(marker),
                    "execution_mode": "paused",
                    "jobs": {
                        "worker_secret": {"file": str(root / "credentials/worker.token")},
                        "writer_socket": str(runtime / "writer.sock"),
                        "verifier_socket": str(runtime / "verifier.sock"),
                        "companion_lock": str(runtime / "companion.lock"),
                        "instance_lock_directory": str(runtime / "instances"),
                        "writer_uid": os.geteuid(),
                        "verifier_uid": os.geteuid(),
                    },
                },
                "storage_targets": {"profile": "database"},
                "host_helper": {
                    "enabled": True,
                    "profile": "rootless",
                    "api_host_gid": os.getegid(),
                },
            },
            context={"authority_selection_file": marker},
        )
        policy = InstalledPolicy(
            root / "archive.toml", root / "unavailable-archive", selection.archive_id
        )
        selected = startup_selection(server)
        assert selected is not None
        barrier, _ = selected
        scope = ProviderInventoryScope(
            selection.controller_id, identity_digest(selection), barrier.digest
        )
        yield root, server, policy, registration.ProviderOwnerRegistration(scope, BOOT)


def _binding(root, archive_id, monkeypatch, *, enrolled):
    parent = root / "host-helper"
    parent.mkdir(mode=0o750)
    info = parent.stat()
    record = runtime_binding()
    record["parent"].update(device=info.st_dev, inode=info.st_ino, gid=os.getegid())
    if enrolled:
        record.update(
            schema_version=2,
            provider_owner_registration={
                "archive_id": archive_id,
                "runtime_profile_sha256": "f" * 64,
            },
        )
    path = parent / "binding.json"
    path.write_text(json.dumps(record))
    path.chmod(0o440)
    # The owned directory stands in for the Root-published, read-only projection.
    monkeypatch.setattr(
        helper, "_open_parent", lambda *_: os.open(parent, os.O_PATH | os.O_DIRECTORY)
    )
    monkeypatch.setattr(helper, "_PROJECTED_UID", os.geteuid())
    monkeypatch.setattr(helper, "_PROJECTED_GID", os.getegid())
    monkeypatch.setenv(
        helper._ENVIRONMENT,
        json.dumps(
            {
                "schema_version": 1,
                "profile": "rootless",
                "deployment_sha256": DEPLOYMENT,
                "boot_id": BOOT,
                "parent": record["parent"] | {"uid": os.geteuid()},
                "peer": {"pid": 0, "uid": os.geteuid(), "gid": os.geteuid()},
            }
        ),
    )
    return path, record


def _project_roles(path, pid, monkeypatch):
    # Only namespace PID/credentials, SELinux label and RO Podman mount geometry
    # are translated. Endpoint identity and all kernel socket/pidfd checks remain.
    monkeypatch.setattr(donor, "ROOTLESS_PROVIDER_PARENT", path.parent)
    monkeypatch.setattr(donor, "ROOTLESS_UNMAPPED_ID", os.geteuid())
    monkeypatch.setattr(donor, "ROOTLESS_SERVICE_ID", os.getegid())
    local_os = Mock(wraps=os)
    local_os.getpid.return_value = 1
    local_os.getresuid.return_value = local_os.getresgid.return_value = (os.getegid(),) * 3
    monkeypatch.setattr(donor, "os", local_os)
    monkeypatch.setattr(
        donor._ProjectedEndpoint, "_capture_parent", transport._Endpoint._capture_parent
    )
    monkeypatch.setattr(donor._ProjectedEndpoint, "_check_client_mount", lambda *_: None)
    label = Path(f"/proc/{pid}/attr/current").read_bytes().strip().rstrip(b"\0")
    monkeypatch.setattr(donor, "_local_projected_label", lambda _custody: label)
    monkeypatch.setattr(donor, "_PROJECTED_CREDENTIALS", (pid, os.getuid(), os.getgid()))
    require_peer = transport._ClientPin.require_socket_peer
    monkeypatch.setattr(
        transport._ClientPin,
        "require_socket_peer",
        lambda self, fd, expected: require_peer(self, fd, pid if expected == 0 else expected),
    )


def _observe_exchange(patch, socket_path, verified, mode):
    status = UnixTestBinding(socket_path)

    def connect(current, *, enrollment, deadline, own_socket):
        current.require_owner_registration(enrollment)
        return status.connect(deadline=deadline, own_socket=own_socket)

    patch.setattr(helper.EndpointBinding, "connect", connect)
    receive = host_protocol.receive_exchange

    @contextmanager
    def authenticated(*args, **kwargs):
        with receive(*args, **kwargs) as exchange:
            if mode == "slow-auth":
                time.sleep(2.1)
            assert exchange.request == host_protocol.HostRequest(_ATTEMPT.hex(), "status")
            verified.set()
            yield exchange

    patch.setattr(host_protocol, "receive_exchange", authenticated)
    send = registration._send_registration
    sends = []

    def observe_send(*args, **kwargs):
        sends.append(True)
        send(*args, **kwargs)
        if mode == "ambiguous-send":
            reason = "injected uncertainty after actual rights transfer"
            raise OSError(reason)

    patch.setattr(registration, "_send_registration", observe_send)
    return sends


def _deny_native_driver(runtime, targets, patch):
    # The registration-only role must refuse before constructing a native driver.
    patch.setattr(
        SelectedStorageProviderDriver,
        "__init__",
        lambda *_args, **_kwargs: pytest.fail("constructed native driver"),
    )
    storage = StorageProviderState(targets)
    with pytest.raises(SafetyError, match="HFAPI023"):
        runtime._bind_storage_provider_driver(storage)


def _check_ambiguous_drain(runtime, locks):
    with pytest.raises(OSError, match="injected uncertainty"):
        runtime.drain()
    assert runtime._rootless_owner_loans is not None
    _ensure_locks_still_held(locks)


def _run_donor(selected, mode, broker_pid, channel):
    root, server, policy, _packet = selected
    name = root / "registration" / "owner-registration.sock"
    locks = root / "runtime/api.lock", root / "index/.owner.lock"
    release, verified = Event(), Event()
    with (
        pytest.MonkeyPatch.context() as patch,
        unix_service(root, release=release) as (socket_path, _, _),
    ):
        binding, record = _binding(root, policy.archive_id, patch, enrolled=True)
        _project_roles(name, broker_pid, patch)
        sends = _observe_exchange(patch, socket_path, verified, mode)
        checked = Event()
        app = create_app(server, policy=policy, instance_lock_path=locks[0])

        async def exercise():
            async with app.router.lifespan_context(app):
                runtime = app.state.authority_runtime
                client = app.state.host_helper
                assert type(client) is helper.HostHelperClient
                worker = runtime._provider_bootstrap
                assert worker is not None
                assert await asyncio.to_thread(verified.wait, 4)
                if mode == "stopping":
                    runtime.stop_admission()
                if mode == "helper-restarted":
                    binding.chmod(0o640)
                    binding.write_text(json.dumps(record | {"helper_generation": "c" * 32}))
                    binding.chmod(0o440)
                channel.send("qualify")
                await asyncio.to_thread(worker.join, 4)
                release.set()
                assert not worker.is_alive()
                assert runtime._storage_provider_registration_delivered is (
                    mode in {"delivered", "slow-auth"}
                )
                assert runtime.storage_provider_lane is None
                if mode in {"delivered", "slow-auth"}:
                    _deny_native_driver(runtime, app.state.storage_state, patch)
                with runtime.index.snapshot() as snapshot:
                    assert snapshot.query("SELECT count(*) FROM storage_provider_operations") == (
                        (0,),
                    )
                runtime.require_writable()
                with pytest.raises(SafetyError, match="HFAPI023"):
                    runtime._start_rootless_provider_registration(
                        client, client.binding.owner_registration_enrollment
                    )
                if mode == "ambiguous-send":
                    _check_ambiguous_drain(runtime, locks)
                checked.set()

        with pytest.raises(OwnerLoanError) if mode == "ambiguous-send" else nullcontext():
            asyncio.run(exercise())
        assert checked.is_set()
        assert sends == ([True] if mode in {"delivered", "slow-auth", "ambiguous-send"} else [])
        channel.send("retired" if mode != "ambiguous-send" else "held")
        assert channel.poll(10)
        assert channel.recv() == "exit"
    if mode == "ambiguous-send":
        # An ambiguous donor's SQL worker and original locks deliberately survive drain.
        # Only this isolated process exits; the parent independently owns any received OFDs.
        os._exit(0)


def _check_offer(connection, pid, expected, locks, cleanup):
    raw, controls, flags, _ = connection.recvmsg(4096, 4096, socket.MSG_CMSG_CLOEXEC)
    assert not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
    rights, creds = [], []
    for level, role, data in controls:
        assert level == socket.SOL_SOCKET
        if role == socket.SCM_RIGHTS:
            slots = array.array("i")
            slots.frombytes(data)
            for fd in slots:
                cleanup.callback(os.close, fd)
                rights.append(fd)
        else:
            assert role == socket.SCM_CREDENTIALS
            creds.append(struct.unpack("3i", data))
    if expected is None:
        assert not raw
        assert not rights
        return
    assert registration.ProviderOwnerRegistration.decode(raw) == expected
    assert creds == [(pid, os.getuid(), os.getgid())]
    for fd, name in zip(rights, locks, strict=True):
        stat = name.stat()
        assert (os.fstat(fd).st_dev, os.fstat(fd).st_ino) == (stat.st_dev, stat.st_ino)
        assert fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR
        assert fcntl.fcntl(fd, fcntl.F_GETFD) == fcntl.FD_CLOEXEC
        lock = [
            line.split()
            for line in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines()
            if line.startswith("lock:")
        ]
        assert len(lock) == 1
        assert lock[0][2:6] == ["FLOCK", "ADVISORY", "WRITE", str(pid)]
        assert int(lock[0][6].split(":")[-1]) == stat.st_ino


@pytest.mark.parametrize(
    "mode",
    [
        "delivered",
        "slow-auth",
        "expired-transfer",
        "overlong-transfer",
        "helper-restarted",
        "stopping",
        "wrong-epoch",
        "ambiguous-send",
    ],
)
def test_enrolled_startup_offers_exact_sql_and_startup_locks_once(selected, mode):
    root, _server, _policy, packet = selected
    locks = root / "runtime/api.lock", root / "index/.owner.lock"
    name = root / "registration" / "owner-registration.sock"
    context = multiprocessing.get_context("spawn")
    offered = mode in {"delivered", "slow-auth", "ambiguous-send"}
    with ExitStack() as cleanup:
        parent, child = context.Pipe()
        cleanup.callback(parent.close)
        cleanup.callback(child.close)
        with _local_registration_listener(name) as listener:
            process = context.Process(target=_run_donor, args=(selected, mode, os.getpid(), child))
            process.start()
            child.close()
            try:
                listener.settimeout(10)
                with listener.accept()[0] as connection:
                    connection.settimeout(7)
                    connection.sendall(
                        registration_frame(packet, RegistrationPhase.QUEUED, _ATTEMPT)
                    )
                    assert parent.poll(5)
                    assert parent.recv() == "qualify"
                    final = (
                        replace(packet, scope=replace(packet.scope, epoch_digest="e" * 64))
                        if mode == "wrong-epoch"
                        else packet
                    )
                    # A cancelled donor exits even if the broker never replies.
                    if mode != "stopping":
                        lifetime_ns = {
                            "expired-transfer": -1,
                            "overlong-transfer": 5_000_000_000,
                        }.get(mode, 2_000_000_000)
                        connection.sendall(
                            registration_frame(
                                final,
                                RegistrationPhase.QUALIFIED,
                                _ATTEMPT,
                                expires_ns=time.monotonic_ns() + lifetime_ns,
                            )
                        )
                    _check_offer(
                        connection, process.pid, packet if offered else None, locks, cleanup
                    )
                assert parent.poll(7)
                assert parent.recv() == ("held" if mode == "ambiguous-send" else "retired")
                parent.send("exit")
                process.join(8)
                assert process.exitcode == 0
                if offered:
                    _ensure_locks_still_held(locks)
            finally:
                if process.is_alive():
                    process.terminate()
                process.join(5)
                process.close()
    _ensure_locks_released(locks)


@pytest.mark.parametrize(
    "case", ["prior-binding", "wrong-archive", "injected-helper", "storage-disabled"]
)
def test_selected_sql_remains_available_without_applicable_enrollment(selected, monkeypatch, case):
    root, server, policy, _packet = selected
    archive = BOOT if case == "wrong-archive" else policy.archive_id
    _binding(root, archive, monkeypatch, enrolled=case != "prior-binding")
    lock = root / "runtime/api.lock"
    if case == "storage-disabled":
        server = server.model_copy(update={"storage_targets": StorageTargetsConfig()})
    injected = open_host_helper(server) if case == "injected-helper" else None
    app = create_app(server, policy=policy, instance_lock_path=lock, host_helper=injected)

    async def exercise():
        async with app.router.lifespan_context(app):
            assert type(app.state.host_helper) is helper.HostHelperClient
            runtime = app.state.authority_runtime
            assert runtime._provider_bootstrap is None
            assert runtime.storage_provider_lane is None
            runtime.require_writable()

    try:
        asyncio.run(exercise())
    finally:
        if injected is not None:
            assert injected.close()
    _ensure_locks_released((lock, root / "index/.owner.lock"))


def test_enrolled_api_serves_reads_and_drains_while_broker_socket_is_absent(selected, monkeypatch):
    root, server, policy, _packet = selected
    locks = root / "runtime/api.lock", root / "index/.owner.lock"
    socket_path = root / "registration/owner-registration.sock"
    socket_path.parent.mkdir(mode=0o750)
    _binding(root, policy.archive_id, monkeypatch, enrolled=True)
    _project_roles(socket_path, os.getpid(), monkeypatch)
    paused = Event()
    pause = transport._RegistrationWait.pause

    def waiting(wait):
        paused.set()
        return pause(wait)

    monkeypatch.setattr(transport._RegistrationWait, "pause", waiting)
    monkeypatch.setattr(
        registration,
        "_send_registration",
        lambda *_args, **_kwargs: pytest.fail("offered without a broker"),
    )
    pins = set(transport._CLIENT_PINS)
    application = create_app(server, policy=policy, instance_lock_path=locks[0])

    async def exercise():
        async with application.router.lifespan_context(application):
            assert await asyncio.to_thread(paused.wait, 3)
            runtime = application.state.authority_runtime
            worker = runtime._provider_bootstrap
            assert worker.is_alive()
            assert runtime.storage_provider_lane is None
            _ensure_locks_still_held(locks)
            token = (root / "credentials/writer.token").read_text()
            async with AsyncClient(
                transport=ASGITransport(app=application),
                base_url="http://localhost",
                headers={"Authorization": "Bearer " + token},
            ) as client:
                assert (await client.get(PREFIX + "/version")).status_code == 200
            with runtime.index.snapshot() as snapshot:
                assert snapshot.query("SELECT count(*) FROM authority_runs") == ((1,),)
            assert not socket_path.exists()
        assert not worker.is_alive()
        assert runtime._provider_bootstrap_error is None
        assert runtime._storage_provider_registration is None

    asyncio.run(exercise())
    assert set(transport._CLIENT_PINS) == pins
    _ensure_locks_released(locks)
