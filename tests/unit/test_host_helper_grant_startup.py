"""Normal helper startup in a temporary indexed installation with modeled Root/MAC."""

import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from hfcache import host_peer
from hfcache import host_policy as policy
from hfcache import host_protocol as protocol
from tests.unit.test_container_release_installer import deployment as deployment  # noqa: PLC0414
from tests.unit.test_host_policy import ARCHIVE_ID, digest
from tests.unit.test_host_policy import enrolled_rootless as enrolled_rootless  # noqa: PLC0414
from tests.unit.test_host_provider_custody_listener import _CHILD, _peer, daemon
from tests.unit.test_host_provider_custody_listener import role as role  # noqa: PLC0414

if TYPE_CHECKING:
    from collections.abc import Callable

_ATTEMPT = "5c" * 16


def _encoded(record):
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def _replace(file, body):
    new = file.with_name("next-policy")
    with new.open("xb") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(body)
    new.replace(file)


@pytest.fixture
def pending(enrolled_rootless, monkeypatch):
    host = enrolled_rootless
    original = policy._Capture.label

    def labels(capture, path, expected, **kwargs):
        if path == host.policy:
            return host.capture_label(capture, path, expected, **kwargs)
        return original(capture, path, expected, **kwargs)

    getxattr = os.getxattr

    def xattr(path, attr, **kwargs):
        if path == host.policy and attr == "security.selinux":
            return b"system_u:object_r:hfcache_host_helper_conf_t:s0"
        return getxattr(path, attr, **kwargs)

    monkeypatch.setattr(os, "getxattr", xattr)
    monkeypatch.setattr(policy._Capture, "label", labels)
    body = json.loads(host.policy.read_bytes()) | {
        "schema_version": 2,
        "provider_custody": {"state": "pending", "archive_id": ARCHIVE_ID},
    }
    _replace(host.policy, _encoded(body))
    return host, body


def _grant(body, generation, peer):
    return body | {
        "provider_custody": {
            "state": "granted",
            "archive_id": ARCHIVE_ID,
            "pending_sha256": digest(_encoded(body)),
            "boot_id": daemon.current_boot(),
            "helper": {
                "pid": os.getpid(),
                "start_ticks": _peer(os.getpid()).start_ticks,
                "generation": generation,
            },
            "broker": {"pid": peer.pid, "start_ticks": peer.start_ticks, "cgroup": peer.cgroup},
            "attempt_id": _ATTEMPT,
            "expires_boottime_ns": time.clock_gettime_ns(time.CLOCK_BOOTTIME) + 30_000_000_000,
        }
    }


def _owned_role_facts(info, gid):
    # Only the daemon's public socket/file Root ownership is projected.
    return SimpleNamespace(
        **{
            field: getattr(info, field)
            for field in dir(info)
            if field.startswith("st_") and field not in {"st_uid", "st_gid"}
        },
        st_uid=0,
        st_gid=gid,
    )


def _helper_platform(host, parent, monkeypatch, scenario):
    real_os = dict(vars(os))
    gid = host.index["api_principal"]["host_gid"]
    real_os.update(
        getuid=lambda: 0,
        geteuid=lambda: 0,
        getgid=lambda: 0,
        getegid=lambda: 0,
        setegid=lambda _gid: None,
        stat=lambda *a, **kw: _owned_role_facts(os.stat(*a, **kw), gid),  # noqa: PTH116 - dir_fd relative
        fstat=lambda fd: _owned_role_facts(os.fstat(fd), gid),
    )
    monkeypatch.setattr(daemon, "os", SimpleNamespace(**real_os))
    monkeypatch.setattr(daemon, "parent_descriptor", lambda _gid: os.open(parent, os.O_DIRECTORY))
    monkeypatch.setattr(daemon, "require_startup_domain", lambda: {"files": 2, "bytes": 43})
    monkeypatch.setattr(daemon, "clear_startup_capabilities", lambda: {"files": 1, "bytes": 48})
    bindings = policy.binding_paths("rootless")
    library = bindings["helper_policy_module"][0].parent
    monkeypatch.setattr(daemon, "LIBRARY", library)
    original = daemon.load_modules

    assert daemon.__file__ is not None
    script = Path(daemon.__file__)

    def trusted_read(path):
        # Real indexed installed bytes, substituting the fixed Root-owned prefix.
        if path == script:
            path = bindings["helper_daemon"][0]
        return path.read_bytes()

    def selected_api(snapshot, peer, *, remaining_seconds):
        assert remaining_seconds > 0
        assert peer.credentials.pid == os.getpid()
        assert (peer.credentials.uid, peer.credentials.gid) == snapshot.api_principal
        peer.check()
        return host_peer.PeerProof(
            snapshot.deployment_sha256,
            snapshot.profile,
            os.getpid(),
            daemon.own_start_ticks(),
            b"owned",
        )

    def revalidate_api(proof, snapshot, peer, *, remaining_seconds):
        assert proof == selected_api(snapshot, peer, remaining_seconds=remaining_seconds)

    monkeypatch.setattr(host_peer, "authenticate", selected_api)
    monkeypatch.setattr(host_peer, "revalidate", revalidate_api)

    def load():
        modules, hashes, work = original()
        # Same executable bytes, with temporary fixed paths and role facts.
        assert hashes["host_policy"] == digest(Path(policy.__file__).read_bytes())
        assert hashes["host_protocol"] == digest(Path(protocol.__file__).read_bytes())
        assert hashes["helper_daemon"] == digest(script.read_bytes())
        modules.update(host_policy=policy, host_protocol=protocol, host_peer=host_peer)
        return modules, hashes, work

    monkeypatch.setattr(daemon, "trusted_read", trusted_read)
    monkeypatch.setattr(daemon, "load_modules", load)

    def proc(path, *, owner):
        assert owner == {0}
        assert path.parts[1] == "proc"
        assert path.parts[2].isdecimal()
        if path.name == "current":
            if scenario == "wrong-domain":
                return b"system_u:system_r:unconfined_t:s0"
            return path.read_bytes().removesuffix(b"\n").removesuffix(b"\0")
        assert path.name == "status"
        if scenario == "changed-during-arm":
            replaced = json.loads(host.policy.read_bytes())
            replaced["permissions"]["configuration"] = False
            _replace(host.policy, _encoded(replaced))
        actual = path.read_text().splitlines()
        for field, number in (("Uid:", os.getuid()), ("Gid:", os.getgid())):
            assert [line.split()[1:] for line in actual if line.startswith(field)] == [
                [str(number)] * 4
            ]
        if scenario == "wrong-root":
            return b"Uid:\t0 0 0 0\nGid:\t0 0 1 0\n"
        return b"Uid:\t0 0 0 0\nGid:\t0 0 0 0\n"

    monkeypatch.setattr(daemon, "startup_security_read", proc)


def _publish_grant(host, body, generation, peer, scenario):
    grant = _grant(body, generation, peer)
    match scenario:
        case "stale-helper":
            grant["provider_custody"]["helper"]["generation"] = "1" * 32
        case "wrong-boot":
            grant["provider_custody"]["boot_id"] = "00000000-0000-0000-0000-000000000001"
        case "stale-broker":
            grant["provider_custody"]["broker"]["start_ticks"] += 1
        case "expired":
            grant["provider_custody"]["expires_boottime_ns"] = 1
    _replace(host.policy, _encoded(grant))


@contextlib.contextmanager
def _broker(role):
    helper = _peer(os.getpid())
    child = (
        "import sys\nfrom hfcache import host_protocol as protocol\n"
        "if sys.stdin.readline() != 'start\\n': sys.exit(0)\n"
        f"try: exec({_CHILD!r})\n"
        "except protocol.HostProtocolError: print('refused', flush=True)\n"
    )
    with contextlib.ExitStack() as stack:
        api, target = socket.socketpair()
        stack.enter_context(api)
        stack.enter_context(target)
        broker = stack.enter_context(
            subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    child,
                    str(role),
                    str(target.fileno()),
                    str(helper.pid),
                    str(helper.start_ticks),
                    helper.cgroup,
                    helper.security_label.hex(),
                    "close",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                pass_fds=(target.fileno(),),
            )
        )
        try:
            yield broker
        finally:
            if broker.poll() is None:
                broker.terminate()


def _status(role, request_id):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as ordinary:
        protocol.configure_listener(ordinary)
        ordinary.connect(str(role.parent / daemon.SOCKET_NAME))
        return protocol.client_exchange(
            ordinary,
            protocol.HostRequest(request_id, "status"),
            deadline=time.monotonic() + 6,
            expected=protocol.PeerCredentials.from_socket(ordinary),
        )


def _loan(role, broker, transition, scenario):
    assert broker.stdin is not None
    assert broker.stdout is not None
    broker.stdin.write(b"start\n")
    broker.stdin.flush()
    assert broker.stdout.readline() == b"connected\n"
    with ThreadPoolExecutor(1) as workers:
        in_flight = workers.submit(_status, role, _ATTEMPT)
        if scenario in {"revoked", "expired-during-transfer"}:
            assert transition.observed.wait(4)
            if scenario == "revoked":
                _replace(transition.host.policy, transition.host.policy.read_bytes())
            transition.completed.set()
            assert broker.stdout.readline() == b"refused\n"
            if scenario == "revoked":
                # The in-flight worker also observes the changed ordinary inode.
                with pytest.raises(protocol.HostProtocolError):
                    in_flight.result(timeout=5)
                return _status(role, "b" * 32)
            return in_flight.result(timeout=5)
        assert broker.stdout.readline() == b"loaned\n"
        assert not in_flight.done()
        broker.stdin.write(b"close\n")
        broker.stdin.flush()
        status = in_flight.result(timeout=5)
    assert broker.wait(timeout=3) == 0
    return status


def _manage(manager, inputs, broker, sig, scenario):
    host, body, role, transition = inputs
    message = manager.recv(128)
    if scenario != "restart":
        prefix = b"STATUS=Provider enrollment "
        assert message.startswith(prefix)
        generation = message.removeprefix(prefix).decode("ascii")
        assert len(bytes.fromhex(generation)) == 16
        assert generation != _ATTEMPT
        if scenario == "stop":
            sig[signal.SIGTERM](None, None)
            return None
        if scenario != "absent":
            _publish_grant(host, body, generation, _peer(broker.pid), scenario)
            transition.published.set()
        if scenario == "changed-during-arm":
            assert transition.exited.wait(4)
            assert not (role.parent / daemon.BINDING_NAME).exists()
            return None
        message = manager.recv(128)
    assert message == b"READY=1"
    binding = json.loads((role.parent / daemon.BINDING_NAME).read_bytes())
    assert binding["policy_sha256"] == digest(host.policy.read_bytes())
    activated = scenario in {"granted", "revoked", "expired-during-transfer"}
    assert transition.private.exists() == activated
    if transition.private != role:
        assert not role.exists()
    assert _ATTEMPT not in json.dumps(binding)
    ordinary = _status(role, "a" * 32)
    permissions = ordinary["permissions"]
    assert isinstance(permissions, dict)
    assert set(permissions) == set(policy.ACTIONS)
    assert permissions["configuration"] is True
    assert _ATTEMPT not in json.dumps(ordinary)
    if activated:
        assert _loan(role, broker, transition, scenario) == ordinary
        assert _status(role, _ATTEMPT) == ordinary
    sig[signal.SIGTERM](None, None)
    return binding


def _after_private_challenge(host, monkeypatch, scenario):
    transition = SimpleNamespace(
        host=host,
        observed=threading.Event(),
        completed=threading.Event(),
        published=threading.Event(),
        exited=threading.Event(),
    )
    if scenario == "late":
        notify = daemon.notify_manager

        def delayed_status(message, *, timeout):
            result = notify(message, timeout=timeout)
            if message.startswith(b"STATUS="):
                assert transition.published.wait(4)
            return result

        def monotonic():
            return time.monotonic() + (3 if transition.published.is_set() else 0)

        monkeypatch.setattr(daemon, "notify_manager", delayed_status)
        monkeypatch.setattr(
            daemon, "time", SimpleNamespace(**(vars(time) | {"monotonic": monotonic}))
        )

    if scenario in {"revoked", "expired-during-transfer"}:
        original = protocol._custody_packet

        @contextlib.contextmanager
        def challenge(*args, **kwargs):
            with original(*args, **kwargs) as packet:
                yield packet
            assert kwargs["rights"] == 0
            transition.observed.set()
            assert transition.completed.wait(4)

        monkeypatch.setattr(protocol, "_custody_packet", challenge)
        if scenario == "expired-during-transfer":

            def clock(clock_id):
                assert clock_id == time.CLOCK_BOOTTIME
                extra = 90_000_000_000 if transition.completed.is_set() else 0
                return time.clock_gettime_ns(clock_id) + extra

            monkeypatch.setattr(
                daemon, "time", SimpleNamespace(**(vars(time) | {"clock_gettime_ns": clock}))
            )
    return transition


@pytest.mark.parametrize(
    "scenario",
    [
        "granted",
        "revoked",
        "expired-during-transfer",
        "stale-helper",
        "wrong-boot",
        "wrong-domain",
        "wrong-root",
        "changed-during-arm",
        "stale-broker",
        "late",
        "expired",
        "absent",
        "stop",
    ],
)
def test_normal_helper_entry_accepts_only_one_current_publication(
    pending, role, monkeypatch, scenario
):
    _normal_helper_entry(pending, role, monkeypatch, scenario)


@pytest.mark.parametrize("enrolled_rootless", ["isolated-registration-v1"], indirect=True)
def test_normal_helper_entry_uses_only_separately_indexed_private_directory(
    pending, role, monkeypatch
):
    _normal_helper_entry(pending, role, monkeypatch, "granted", disposable=True)


def _normal_helper_entry(pending, role, monkeypatch, scenario, *, disposable=False):
    host, body = pending
    _helper_platform(host, role.parent, monkeypatch, scenario)
    transition = _after_private_challenge(host, monkeypatch, scenario)
    transition.private = role
    if disposable:
        projected = role.parent / "isolated"
        projected.mkdir(mode=0o750)
        transition.private = projected / "provider-custody.sock"
        monkeypatch.setattr(protocol, "FIXTURE_CUSTODY_ADDRESS", str(transition.private))
        real = daemon.os.getxattr

        def fixture_label(fd, name, **kwargs):
            if (
                isinstance(fd, str)
                and fd.endswith("/.")
                and Path(fd).stat().st_ino == projected.stat().st_ino
            ):
                return protocol.FIXTURE_CUSTODY_PARENT_LABEL
            return real(fd, name, **kwargs)

        monkeypatch.setattr(daemon.os, "getxattr", fixture_label)
    sig: dict[signal.Signals, Callable] = {}
    monkeypatch.setattr(
        daemon,
        "signal",
        SimpleNamespace(
            SIGTERM=signal.SIGTERM,
            SIGINT=signal.SIGINT,
            signal=lambda name, callback: sig.update({name: callback}),
        ),
    )
    monkeypatch.setattr(sys, "argv", ["host-helper", "serve"])
    address = "\0" + os.urandom(16).hex()
    monkeypatch.setenv("NOTIFY_SOCKET", "@" + address[1:])
    with (
        socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as manager,
        _broker(transition.private) as broker,
        ThreadPoolExecutor(1) as workers,
    ):
        try:
            manager.bind(address)
            manager.settimeout(5)

            def owned_root(credentials):
                assert credentials == protocol.PeerCredentials(broker.pid, os.getuid(), os.getgid())

            monkeypatch.setattr(protocol, "_require_custody_root", owned_root)
            for phase in [scenario, "restart"] if scenario == "granted" else [scenario]:
                run = workers.submit(
                    _manage, manager, (host, body, role, transition), broker, sig, phase
                )
                run.add_done_callback(lambda _done: sig[signal.SIGTERM](None, None))
                code = daemon.main()
                transition.exited.set()
                assert code == (20 if phase == "changed-during-arm" else 0)
                binding = run.result(timeout=6)
                if binding is not None:
                    assert binding["provider_owner_registration"]["archive_id"] == ARCHIVE_ID
                assert transition.private.exists() == (
                    phase in {"revoked", "expired-during-transfer"}
                )
                assert not (role.parent / daemon.SOCKET_NAME).exists()
        finally:
            assert broker.stdin is not None
            broker.stdin.close()


@pytest.mark.parametrize("change", ["in-place", "permissions", "deployment", "format", "digest"])
def test_pending_transition_verifies_original_content_inode_and_release(pending, change):
    host, body = pending
    snapshot = policy.inspect_authority()
    with contextlib.closing(policy.PendingProviderPolicy(snapshot)) as publication:
        assert publication.replacement() is None
        grant = _grant(body, "1" * 32, _peer(os.getpid()))
        match change:
            case "permissions":
                grant["permissions"] = grant["permissions"] | {"configuration": False}
            case "deployment":
                os.utime(host.deployment, ns=(1, 1))
            case "digest":
                grant["provider_custody"]["pending_sha256"] = "3" * 64
        raw = _encoded(grant)
        if change == "in-place":
            host.policy.write_bytes(raw)
        else:
            _replace(host.policy, raw if change != "format" else raw.rstrip())
        with pytest.raises(policy.InspectionError):
            publication.replacement()


def test_identical_replacement_invalidates_private_grant_and_old_capture(pending):
    host, body = pending
    original = policy.inspect_authority()
    with contextlib.closing(policy.PendingProviderPolicy(original)) as publication:
        _replace(host.policy, _encoded(_grant(body, "f" * 32, _peer(os.getpid()))))
        snapshot = publication.replacement()
    assert snapshot is not None
    pinned = (snapshot.policy_sha256, snapshot.custody_policy_identity())
    snapshot.require_custody_policy(*pinned)
    assert _ATTEMPT not in json.dumps(snapshot.status())
    private = snapshot.provider_custody_grant()
    assert private is not None
    private["helper"].clear()
    current = snapshot.provider_custody_grant()
    assert current is not None
    assert current["helper"]["generation"] == "f" * 32
    _replace(host.policy, host.policy.read_bytes())
    fresh = policy.inspect_authority()
    assert fresh.policy_sha256 == pinned[0]
    for candidate in (snapshot, fresh):
        with pytest.raises(policy.InspectionError):
            candidate.require_custody_policy(*pinned)


@pytest.mark.parametrize("enrolled_rootless", [policy.STOCK_CUSTODY_PROFILE], indirect=True)
@pytest.mark.parametrize("label_after", [policy.STOCK_CUSTODY_TYPE, "hfcache_host_helper_conf_t"])
def test_stock_grant_keeps_original_dedicated_type_through_replacement(
    pending, monkeypatch, label_after
):
    host, body = pending
    actual = os.getxattr
    label = [policy.STOCK_CUSTODY_TYPE]

    def xattr(path, attr, **kwargs):
        if path == host.policy and attr == "security.selinux":
            return f"system_u:object_r:{label[0]}:s0".encode()
        return actual(path, attr, **kwargs)

    monkeypatch.setattr(os, "getxattr", xattr)
    snapshot = policy.inspect_authority()
    assert snapshot.pending_provider_custody()
    with contextlib.closing(policy.PendingProviderPolicy(snapshot)) as publication:
        label[0] = label_after
        _replace(host.policy, _encoded(_grant(body, "f" * 32, _peer(os.getpid()))))
        if label_after != policy.STOCK_CUSTODY_TYPE:
            with pytest.raises(policy.InspectionError):
                publication.replacement()
            return
        granted = publication.replacement()
        assert granted is not None
        granted.require_custody_policy(granted.policy_sha256, granted.custody_policy_identity())


@pytest.mark.parametrize(
    "enrolled_rootless", [None, policy.DISPOSABLE_CUSTODY_PROFILE], indirect=True
)
def test_stock_grant_type_requires_explicit_stock_custody(pending, monkeypatch):
    host, _body = pending
    actual = os.getxattr
    monkeypatch.setattr(
        os,
        "getxattr",
        lambda p, a, **kw: (
            f"system_u:object_r:{policy.STOCK_CUSTODY_TYPE}:s0".encode()
            if p == host.policy and a == "security.selinux"
            else actual(p, a, **kw)
        ),
    )
    with pytest.raises(policy.InspectionError):
        policy.inspect_authority()


@pytest.mark.parametrize("enrolled_rootless", [policy.STOCK_CUSTODY_PROFILE], indirect=True)
def test_stock_release_requires_dedicated_pending_type(pending):
    with pytest.raises(policy.InspectionError):
        policy.inspect_authority()


@pytest.mark.parametrize("enrolled_rootless", ["isolated-registration-v1"], indirect=True)
def test_broker_fixture_selection_requires_original_v2_grant_and_both_indexed_documents(pending):
    from hfcache import storage_provider_rootless_enrollment as enrollment  # noqa: PLC0415

    host, original = pending
    deployment = host.deployment.read_bytes()
    runtime = (host.selected / "rendered/runtime.json").read_bytes()
    digest_value = original["deployment_sha256"]
    assert enrollment._disposable_release((deployment, runtime), digest_value)
    assert not enrollment._disposable_release(None, digest_value)
    for pair, sha in (
        ((deployment + b" ", runtime), digest_value),
        ((deployment, runtime + b" "), digest_value),
        ((deployment, runtime), "a" * 64),
    ):
        with pytest.raises(enrollment.RootlessEnrollmentError):
            enrollment._disposable_release(pair, sha)
