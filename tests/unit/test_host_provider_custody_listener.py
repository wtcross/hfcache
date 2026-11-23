"""Owned real Linux sockets and proc identities with explicit Root and MAC substitutes."""

import fcntl
import importlib.util
import os
import socket
import stat
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import host_peer, host_policy
from hfcache import host_protocol as protocol

_SCRIPT = Path(__file__).parents[2] / "scripts/host-helper.py"
_SPEC = importlib.util.spec_from_file_location("owned_custody_listener", _SCRIPT)
assert _SPEC is not None
assert _SPEC.loader is not None
daemon = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(daemon)
_ATTEMPT_ID = bytes.fromhex("d" * 32)

_CHILD = r"""import array, os, socket, sys, time
from hfcache import host_protocol as protocol
address, descriptor, pid, birth, group, label, mode = sys.argv[1:]
protocol._CUSTODY_ADDRESS = address
helper = protocol.RootlessCustodyPeer(int(pid), int(birth), group, bytes.fromhex(label))

def owned_root(peer):
    assert peer == protocol.PeerCredentials(int(pid), os.getuid(), os.getgid())

protocol._require_custody_root = owned_root
with (socket.socket(fileno=int(descriptor)) as actual,
      socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as bridge):
    bridge.settimeout(4)
    bridge.connect(address)
    print('connected', flush=True)
    target = protocol.LivePeer(actual)
    try:
        deadline = time.monotonic() + 4
        held = protocol.request_rootless_custody(bridge, helper, target, deadline=deadline)
        try:
            with held.borrow() as loan:
                assert os.fstat(loan).st_ino == os.fstat(target.pidfd).st_ino
            print('loaned', flush=True)
            assert sys.stdin.readline() == 'close\n'
            if mode == 'extra':
                rights = array.array('i', [actual.fileno()])
                bridge.sendmsg([b'x'], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, rights)])
        finally:
            held.close()
    finally:
        target.close()
"""


def _peer(pid: int) -> protocol.RootlessCustodyPeer:
    proc = Path(f"/proc/{pid}")
    birth = int((proc / "stat").read_bytes().rpartition(b") ")[2].split()[19])
    cgroup = (proc / "cgroup").read_text().removeprefix("0::").rstrip("\n")
    label = (proc / "attr/current").read_bytes().strip().rstrip(b"\0")
    return protocol.RootlessCustodyPeer(pid, birth, cgroup, label)


def _launch(peer: protocol.RootlessCustodyPeer) -> protocol.RootlessCustodyLaunch:
    return protocol.RootlessCustodyLaunch(peer, _ATTEMPT_ID)


@pytest.fixture
def role(tmp_path, monkeypatch):
    address = tmp_path / "provider-custody.sock"
    monkeypatch.setattr(protocol, "_CUSTODY_ADDRESS", str(address))
    monkeypatch.setattr(daemon, "custody_label", lambda _address: daemon._CUSTODY_SOCKET_CONTEXT)
    actual_directory = daemon.custody_directory

    def owned_directory(fd):
        # The real walk still uses no-follow kernel opens and inode/mount IDs.
        facts = os.fstat(fd)
        if facts.st_uid == 0 and not facts.st_mode & 0o022:
            return actual_directory(fd)
        return facts.st_dev, facts.st_ino, facts.st_mode, facts.st_uid, facts.st_gid

    monkeypatch.setattr(daemon, "custody_directory", owned_directory)
    monkeypatch.setattr(daemon, "custody_root", lambda facts: facts.st_uid in {0, os.getuid()})
    monkeypatch.setattr(daemon, "_PROVIDER_BROKER_CONTEXT", _peer(os.getpid()).security_label)
    return address


def _owner(monkeypatch, *, slow=False):
    snapshot = host_policy.AuthoritySnapshot(
        "rootless",
        Path("/owned-fixture"),
        "e" * 64,
        "f" * 64,
        (os.getuid(), os.getgid()),
        "owned",
        "owned",
        b'{"profile_evidence":{"archive_mode":"manual-writer"}}',
        b"{}",
        SimpleNamespace(capture=SimpleNamespace(budget=host_policy.InspectionBudget())),
    )
    observed: list[protocol.LivePeer] = []
    original = host_peer.PeerProof("e" * 64, "rootless", os.getpid(), 1, b"owned")

    def revalidate(proof, authority, peer, *, remaining_seconds):
        assert proof is original
        assert authority is snapshot
        assert remaining_seconds > 0
        if slow and not observed:
            assert remaining_seconds > 2.1
            time.sleep(2.1)  # Two-second loan starts after the expensive second proof.
        observed.append(peer)

    def busy(_request, _authority):
        reason = "busy"
        raise host_policy.InspectionError(reason)

    modules = {
        "host_protocol": protocol,
        "host_policy": host_policy,
        "host_peer": host_peer,
        "host_configuration": None,
        "host_actions": None,
        "host_selinux": None,
    }
    owner = daemon.HostDaemon(modules, {})
    owner.deployment_sha256 = snapshot.deployment_sha256
    monkeypatch.setattr(daemon, "verify_bootstrap", lambda *_args: None)
    monkeypatch.setattr(daemon, "log_failure", lambda *_args: None)
    monkeypatch.setattr(host_policy, "inspect_authority", lambda **_kwargs: snapshot)
    monkeypatch.setattr(host_policy, "revalidate", lambda *_args: None)
    monkeypatch.setattr(host_peer, "authenticate", lambda *_args, **_kwargs: original)
    monkeypatch.setattr(host_peer, "revalidate", revalidate)
    monkeypatch.setattr(owner, "dispatch_operation", busy)
    return owner, snapshot, observed


@pytest.mark.parametrize("mode", ["close", "slow-auth", "timeout", "extra"])
def test_private_listener_joins_actual_auth_exchange_and_preserves_uncertain_slot(
    role, monkeypatch, mode
):
    owner, snapshot, observed = _owner(monkeypatch, slow=mode == "slow-auth")
    if mode == "timeout":
        monkeypatch.setattr(protocol, "WRITE_SECONDS", 0.75)
    helper = _peer(os.getpid())
    app, check = socket.socketpair()
    with (
        app,
        check,
        subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                _CHILD,
                str(role),
                str(check.fileno()),
                str(helper.pid),
                str(helper.start_ticks),
                helper.cgroup,
                helper.security_label.hex(),
                mode,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            pass_fds=(check.fileno(),),
        ) as provider,
    ):
        try:
            _offer(owner, snapshot, observed, provider, role, mode, monkeypatch)
        finally:
            if provider.poll() is None:
                provider.terminate()
            owner.executor.shutdown(wait=True)


def _offer(owner, snapshot, observed, provider, path, mode, monkeypatch):  # noqa: PLR0913, PLR0917
    def owned_root(credentials):
        assert credentials == protocol.PeerCredentials(provider.pid, os.getuid(), os.getgid())

    monkeypatch.setattr(protocol, "_require_custody_root", owned_root)
    owner._start_provider_custody(snapshot, _launch(_peer(provider.pid)))
    endpoint = owner.provider_custody
    assert endpoint is not None
    assert endpoint.listener.getsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED) == 1
    assert stat.S_IMODE(path.lstat().st_mode) == 0o600
    assert provider.stdout is not None
    assert provider.stdin is not None
    assert provider.stdout.readline() == b"connected\n"
    helper, api = socket.socketpair()
    try:
        with helper, api, ThreadPoolExecutor(1) as workers:
            protocol.configure_listener(helper)
            protocol.configure_listener(api)
            request = protocol.HostRequest("d" * 32, "status")
            protocol.send_frame(api, request.wire(), deadline=time.monotonic() + 3)
            api.shutdown(socket.SHUT_WR)
            assert owner.capacity.acquire(blocking=False)
            done = workers.submit(owner.exchange, helper)
            assert provider.stdout.readline() == b"loaned\n"
            assert not done.done()
            observed[0].check()  # The actual original API socket pidfd is still owned.
            if mode == "timeout":
                done.result(timeout=3)
            provider.stdin.write(b"close\n")
            provider.stdin.flush()
            done.result(timeout=3)
            assert endpoint.held == (mode in {"timeout", "extra"})
            raw = protocol.receive_frame(
                api,
                deadline=time.monotonic() + 2,
                expected=protocol.PeerCredentials.from_socket(api),
            )
            assert raw["outcome"] == "unavailable"
            assert raw["reason"] == "busy"
            assert len(observed) == 2
            assert observed[0] is observed[1]
            assert provider.wait(timeout=3) == 0
    finally:
        endpoint.close()
    assert path.exists() == (mode in {"timeout", "extra"})


@pytest.mark.parametrize("kind", ["symlink", "regular", "socket"])
def test_unexplained_bridge_entry_never_replaced(tmp_path, role, kind):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as stale:
        if kind == "symlink":
            role.symlink_to(tmp_path / "absent")
        elif kind == "regular":
            role.write_bytes(b"unrelated")
        else:
            stale.bind(str(role))
        identity = role.lstat().st_ino
        foreign = protocol.RootlessCustodyPeer(
            os.getpid() + 1, 1, "/other", daemon._PROVIDER_BROKER_CONTEXT
        )
        with pytest.raises(ValueError, match="refused"):
            daemon.RootlessCustodyListener(protocol, _launch(foreign))
        assert role.lstat().st_ino == identity


def test_cleanup_does_not_unlink_substituted_entry(tmp_path, role):
    foreign = protocol.RootlessCustodyPeer(
        os.getpid() + 1, 1, "/other", daemon._PROVIDER_BROKER_CONTEXT
    )
    original = daemon.RootlessCustodyListener(protocol, _launch(foreign))
    moved = tmp_path / "moved.sock"
    role.rename(moved)
    role.write_bytes(b"unrelated")
    with pytest.raises(ValueError, match="refused"):
        original.close()
    assert role.read_bytes() == b"unrelated"
    assert stat.S_ISSOCK(moved.lstat().st_mode)


def test_only_the_selected_status_attempt_can_consume_the_private_queue(role, monkeypatch):
    owner, snapshot, _ = _owner(monkeypatch)
    peer = protocol.RootlessCustodyPeer(
        os.getpid() + 1, 1, "/other", daemon._PROVIDER_BROKER_CONTEXT
    )
    listener = daemon.RootlessCustodyListener(protocol, _launch(peer))
    try:
        for request in (
            protocol.HostRequest("a" * 32, "status"),
            protocol.HostRequest(_ATTEMPT_ID.hex(), "intent-review"),
        ):
            listener.transfer(owner, SimpleNamespace(request=request), snapshot, None)
            assert not listener.spent
        exact = SimpleNamespace(request=protocol.HostRequest(_ATTEMPT_ID.hex(), "status"))
        listener.transfer(owner, exact, snapshot, None)
        assert listener.spent
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as later:
            later.connect(str(role))
            listener.transfer(owner, exact, snapshot, None)
            still_queued, _ = listener.listener.accept()
            still_queued.close()
    finally:
        listener.close()
        owner.executor.shutdown(wait=True)


def test_ambiguous_native_close_leaves_exact_socket_without_retry(role):
    foreign = protocol.RootlessCustodyPeer(
        os.getpid() + 1, 1, "/other", daemon._PROVIDER_BROKER_CONTEXT
    )
    original = daemon.RootlessCustodyListener(protocol, _launch(foreign))
    identity = role.lstat().st_ino
    native = original.listener
    assert native is not None
    closed: list[int] = []

    def unknown_close() -> None:
        closed.append(native.fileno())
        native.close()
        message = "uncertain listener close"
        raise OSError(message)

    original.listener = SimpleNamespace(close=unknown_close)
    with pytest.raises(OSError, match="uncertain listener close"):
        original.close()
    original.close()
    assert len(closed) == 1
    assert role.lstat().st_ino == identity


def test_private_path_refuses_symlink_ancestor(tmp_path, role, monkeypatch):
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setattr(protocol, "_CUSTODY_ADDRESS", str(alias / role.name))
    foreign = protocol.RootlessCustodyPeer(
        os.getpid() + 1, 1, "/other", daemon._PROVIDER_BROKER_CONTEXT
    )
    with pytest.raises(OSError, match="Not a directory"):
        daemon.RootlessCustodyListener(protocol, _launch(foreign))
    assert not role.exists()


@pytest.mark.parametrize("profile", ["native", "guarded-readonly"])
def test_current_launch_and_wrong_profiles_do_not_activate_private_socket(
    role, monkeypatch, profile
):
    owner, _snapshot, _observed = _owner(monkeypatch)
    startup = SimpleNamespace(
        profile="native" if profile == "native" else "rootless",
        deployment={"profile_evidence": {"archive_mode": profile}},
    )
    foreign = protocol.RootlessCustodyPeer(
        os.getpid() + 1, 1, "/other", daemon._PROVIDER_BROKER_CONTEXT
    )
    try:
        owner._start_provider_custody(startup, None)
        with pytest.raises(ValueError, match="refused"):
            owner._start_provider_custody(startup, _launch(foreign))
        assert owner.provider_custody is None
        assert not role.exists()
    finally:
        owner.executor.shutdown(wait=True)


def test_inherited_helper_generation_uses_only_the_two_original_readonly_proc_leaves(
    monkeypatch, tmp_path
):
    pid = os.getpid()
    actual = _peer(pid)
    helper = protocol.RootlessCustodyPeer(
        pid, actual.start_ticks, actual.cgroup, protocol._FIXED_HELPER_LABEL
    )
    # The installed witness independently checks manager parent, Root and broker domain.
    monkeypatch.setattr(protocol, "_require_manager_broker", lambda: None)
    monkeypatch.setenv("LISTEN_PID", str(pid))
    monkeypatch.setenv("LISTEN_FDS", "2")
    monkeypatch.setenv("LISTEN_FDNAMES", "custody-helper-stat:custody-helper-cgroup")
    with (
        Path(f"/proc/{pid}/stat").open("rb") as source,
        Path(f"/proc/{pid}/cgroup").open("rb") as cg,
    ):
        first = fcntl.fcntl(source, fcntl.F_DUPFD_CLOEXEC, 128)
        try:
            second = fcntl.fcntl(cg, fcntl.F_DUPFD_CLOEXEC, first + 1)
            try:
                assert second == first + 1
                monkeypatch.setattr(protocol, "_SYSTEMD_FD_FIRST", first)
                os.set_inheritable(first, True)  # noqa: FBT003 - systemd supplies this state
                bound = helper.with_manager_helper_files()
                accounted = []
                bound.require_generation(account=accounted.append)
                assert len(accounted) == 2
                assert accounted[0].startswith(f"{pid} (".encode())
                assert accounted[1] == cg.read()
                assert not os.get_inheritable(first)
                assert not os.get_inheritable(second)
                # The two kernel-verified proc files must come from the same manager procfs.
                native = os.fstat

                def other_device(fd):
                    info = native(fd)
                    if fd == second:
                        return SimpleNamespace(st_dev=info.st_dev + 1, st_ino=info.st_ino)
                    return info

                with monkeypatch.context() as mixed:
                    mixed.setattr(os, "fstat", other_device)
                    with pytest.raises(protocol.HostProtocolError):
                        helper.with_manager_helper_files()
                # A duplicated or replaced slot must not turn the previous proof into a live one.
                os.dup2(source.fileno(), second, inheritable=False)
                with pytest.raises(protocol.HostProtocolError):
                    bound.require_generation()
                with pytest.raises(protocol.HostProtocolError):
                    helper.with_manager_helper_files()
                assert os.fstat(source.fileno()).st_ino == os.fstat(first).st_ino
                with (tmp_path / "regular").open("x+b") as regular:
                    os.dup2(regular.fileno(), second, inheritable=False)
                    with pytest.raises(protocol.HostProtocolError):
                        helper.with_manager_helper_files()
                monkeypatch.setenv("LISTEN_PID", str(pid + 1))
                with pytest.raises(protocol.HostProtocolError):
                    helper.with_manager_helper_files()
            finally:
                os.close(second)
        finally:
            os.close(first)
