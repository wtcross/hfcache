"""INV-026 stock peer observation lends only original, live, read-only proc leaves."""

import array
import errno
import fcntl
import json
import os
import socket
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

import pytest

from hfcache import host_peer as peer
from hfcache.host_protocol import require_procfs_descriptor


def _request():
    return {
        "schema_version": 1,
        "remaining_seconds": 5,
        "maximum_files": 64,
        "maximum_bytes": 65536,
    }


def _proc_result():
    pid = os.getpid()
    birth = peer._stat_identity(Path("/proc/self/stat").read_bytes(), pid)
    return {"process": {"pid": pid, "start_ticks": birth}}


def _socketpair(owned):
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    owned.enter_context(parent)
    owned.enter_context(child)
    parent.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    return parent, child


def test_authentic_proc_handoff_checks_birth_and_closes_all_eight_originals():
    result = _proc_result()
    with ExitStack() as channels:
        parent, child = _socketpair(channels)
        with ExitStack() as pins:
            peer._stock_proc_reply(
                child,
                require_procfs_descriptor,
                result,
                peer._observer_budget(_request(), None, None),
            )
            body, fds = peer._receive_stock_proc(
                parent, (os.getpid(), os.getuid(), os.getgid()), pins
            )
            process = json.loads(body)["process"]
            identities = process.pop("proc_identities")
            assert process == result["process"]
            assert len(fds) == 8
            for fd, leaf, identity in zip(fds, peer.STOCK_API_PROC_LEAVES, identities, strict=True):
                require_procfs_descriptor(fd)
                assert os.path.samestat(os.fstat(fd), Path("/proc/self", leaf).stat())
                assert identity == [os.fstat(fd).st_dev, os.fstat(fd).st_ino]
                assert fcntl.fcntl(fd, fcntl.F_GETFL) & (os.O_ACCMODE | os.O_PATH) == os.O_RDONLY
                assert not os.get_inheritable(fd)
        for fd in fds:
            with pytest.raises(OSError, match="Bad file descriptor") as err:
                os.fstat(fd)
            assert err.value.errno == errno.EBADF


def test_stale_birth_never_sends_a_packet():
    result = _proc_result()
    result["process"]["start_ticks"] += 1
    with ExitStack() as channels:
        parent, child = _socketpair(channels)
        with pytest.raises(peer.PeerError):
            peer._stock_proc_reply(
                child,
                require_procfs_descriptor,
                result,
                peer._observer_budget(_request(), None, None),
            )
        with pytest.raises(BlockingIOError):
            parent.recv(1, socket.MSG_DONTWAIT)


def test_stock_observer_rejects_socket_created_by_another_principal(monkeypatch):
    with ExitStack() as owned:
        _, child = _socketpair(owned)
        duplicate = os.dup
        monkeypatch.setattr(peer.os, "dup", lambda _fd: duplicate(child.fileno()))
        with pytest.raises(peer.PeerError):
            peer.observe_stock_peer(require_procfs_descriptor, bootstrap_work={}, started_at=0.0)


@pytest.mark.parametrize("extra", [{"pid": 1}, {"leaves": ["environ"]}, {"intent_review": True}])
def test_stock_observer_accepts_only_the_original_budgets(extra, monkeypatch):
    def unexpected_launch(*args, **kwargs):
        pytest.fail("invalid request launched the protected observer")

    monkeypatch.setattr(peer.subprocess, "Popen", unexpected_launch)
    with ExitStack() as owned, pytest.raises(peer.PeerError):
        peer._observe_stock_as_account(
            _request() | extra, 1234, 1234, peer._DEFAULT_ACCOUNT_HOME, owned
        )


@pytest.mark.parametrize(
    "case", ["wrong-count", "truncated", "sender", "wrong-leaf", "write-mode", "wrong-identity"]
)
def test_malformed_or_wrong_sender_closes_delivered_descriptors(case, tmp_path):
    result = _proc_result()
    with ExitStack() as owned:
        parent, child = _socketpair(owned)
        originals = []
        for leaf in peer.STOCK_API_PROC_LEAVES:
            fd = os.open(Path("/proc/self", leaf), os.O_RDONLY)
            owned.callback(os.close, fd)
            originals.append(fd)
        identities = [[os.fstat(fd).st_dev, os.fstat(fd).st_ino] for fd in originals]
        if case == "wrong-identity":
            identities[-1][1] += 1
        body = {"process": {**result["process"], "proc_identities": identities}}
        sender = (os.getpid() + (case == "sender"), os.getuid(), os.getgid())
        if case == "wrong-count":
            originals.pop()
        elif case == "truncated":
            originals *= 4
        elif case == "wrong-leaf":
            originals.reverse()
        elif case == "write-mode":
            originals[-1] = owned.enter_context((tmp_path / "wrong").open("w+b")).fileno()
        before = sorted(Path("/proc/self/fd").iterdir())
        child.sendmsg(
            [json.dumps(body).encode()],
            [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", originals))],
        )
        with pytest.raises(peer.PeerError), ExitStack() as pins:
            peer._receive_stock_proc(parent, sender, pins)
        assert sorted(Path("/proc/self/fd").iterdir()) == before


@pytest.mark.skipif(os.getuid() == 0, reason="stock observer is a non-root service account")
@pytest.mark.parametrize("mode", ["return", "refuse-after-send", "extra-packet"])
def test_owned_child_exit_required_before_descriptor_transfer(tmp_path, monkeypatch, mode):
    path = tmp_path / "observer"
    path.write_text(
        f"#!{sys.executable}\n"
        "import json, os, socket, sys, time\n"
        "from pathlib import Path\n"
        f"sys.path.insert(0, {str(Path(peer.__file__).parents[1])!r})\n"
        "from hfcache import host_peer as peer\n"
        "from hfcache.host_protocol import require_procfs_descriptor\n"
        "assert sys.argv[1:] == ['observe-stock-peer']\n"
        "request = json.load(sys.stdin)\n"
        "pid = os.getppid()\n"
        "birth = peer._stat_identity(Path(f'/proc/{pid}/stat').read_bytes(), pid)\n"
        "link = socket.socket(fileno=os.dup(1))\n"
        "info = {'process': {'pid':pid, 'start_ticks':birth}}\n"
        "budget = peer._observer_budget(request, None, None)\n"
        "peer._stock_proc_reply(link, require_procfs_descriptor, info, budget)\n"
        + ("link.send(b'extra')\n" if mode == "extra-packet" else "")
        + ("raise SystemExit(20)\n" if mode == "refuse-after-send" else "")
    )
    path.chmod(0o700)
    monkeypatch.setattr(peer, "OBSERVER", str(path))
    popen = subprocess.Popen
    children = []

    def launch(*args, **kwargs):
        assert kwargs.pop("user") == os.getuid()
        assert kwargs.pop("group") == os.getgid()
        assert kwargs.pop("extra_groups") == ()
        process = popen(*args, **kwargs)
        children.append(process)
        return process

    monkeypatch.setattr(peer.subprocess, "Popen", launch)
    before = sorted(Path("/proc/self/fd").iterdir())
    with ExitStack() as pins:
        if mode == "return":
            raw, fds = peer._observe_stock_as_account(
                _request(), os.getuid(), os.getgid(), peer._DEFAULT_ACCOUNT_HOME, pins
            )
            process = json.loads(raw)["process"]
            assert process.pop("proc_identities") == [
                [os.fstat(fd).st_dev, os.fstat(fd).st_ino] for fd in fds
            ]
            assert process == _proc_result()["process"]
            assert len(fds) == 8
        else:
            with pytest.raises(peer.PeerError):
                peer._observe_stock_as_account(
                    _request(), os.getuid(), os.getgid(), peer._DEFAULT_ACCOUNT_HOME, pins
                )
    assert len(children) == 1
    assert children[0].returncode is not None
    assert sorted(Path("/proc/self/fd").iterdir()) == before
