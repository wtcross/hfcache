"""Stock publisher one-shot authority and retained response pins (ADR177)."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

import pytest

from hfcache import host_policy
from hfcache import storage_provider_stock_manager as manager
from hfcache import storage_provider_stock_wire as wire

_ARCHIVE = "0e60e1e2-7ccc-45fc-9086-2f12f95bc612"
_DIGEST = "1" * 64


def _pending(tmp_path, monkeypatch):
    policy = tmp_path / "host-helper-policy.json"
    doc = {
        "schema_version": 2,
        "provider_custody": {"state": "pending", "archive_id": _ARCHIVE},
        "deployment_sha256": _DIGEST,
        "permissions": dict.fromkeys(host_policy.ACTIONS, False),
    }
    policy.write_bytes(host_policy._policy_bytes(doc))
    policy.chmod(0o600)
    monkeypatch.setattr(host_policy, "POLICY", policy)
    monkeypatch.setattr(host_policy, "OWNER", os.getuid())
    monkeypatch.setattr(host_policy, "OWNER_GID", os.getgid())
    monkeypatch.setattr(manager, "_directory", lambda path, **_: os.open(path, os.O_DIRECTORY))
    monkeypatch.setattr(manager, "_local", lambda _path: None)
    monkeypatch.setattr(manager, "_label", lambda _fd, label: label.encode())
    return policy


def _grant(raw):
    return {
        "state": "granted",
        "archive_id": _ARCHIVE,
        "pending_sha256": manager._sha(raw),
        "boot_id": _ARCHIVE,
        "attempt_id": "b" * 32,
        "expires_boottime_ns": 123,
        "helper": {"pid": 44, "start_ticks": 22, "generation": "b" * 32},
        "broker": {
            "pid": 77,
            "start_ticks": 33,
            "cgroup": "/system.slice/hfcache-stock-rootless-broker@44.service",
        },
    }


def test_atomic_grant_preserves_original_and_prevents_replay(tmp_path, monkeypatch):
    policy = _pending(tmp_path, monkeypatch)
    original = policy.read_bytes()
    with ExitStack() as held:
        pending = manager._Policy(held, _ARCHIVE, _DIGEST)
        with pytest.raises(BlockingIOError):
            manager._Policy(held, _ARCHIVE, _DIGEST)
        fd = pending.publish(held, _grant(original))
        assert os.fstat(pending.original).st_nlink == 0
        assert os.pread(pending.original, len(original) + 1, 0) == original
        assert os.path.samestat(os.fstat(fd), policy.lstat())
        new = json.loads(policy.read_bytes())
        assert new == json.loads(original) | {"provider_custody": _grant(original)}
        with pytest.raises(manager.StockRegistrationError):
            pending.publish(held, _grant(original))
        with pytest.raises(manager.StockRegistrationError):
            manager._Policy(held, _ARCHIVE, _DIGEST)


@pytest.mark.parametrize("cause", ["staged", "different-pending", "shared-label"])
def test_incomplete_or_foreign_leaf_is_preserved(tmp_path, monkeypatch, cause):
    policy = _pending(tmp_path, monkeypatch)
    staged = tmp_path / manager._STAGE
    with ExitStack() as held:
        pending = manager._Policy(held, _ARCHIVE, _DIGEST)
        if cause == "staged":
            staged.write_bytes(b"prior staged contents")
        elif cause == "different-pending":
            replacement = tmp_path / "separate"
            replacement.write_bytes(pending.raw)
            replacement.replace(policy)
        else:
            monkeypatch.setattr(manager, "_label", lambda _fd, _label: b"shared")
        before = policy.stat()
        with pytest.raises((FileExistsError, manager.StockRegistrationError)):
            pending.publish(held, _grant(pending.raw))
        assert os.path.samestat(policy.stat(), before)
        assert policy.read_bytes() == pending.raw
        if cause == "staged":
            assert staged.read_bytes() == b"prior staged contents"


@pytest.mark.parametrize(
    "unit",
    [
        manager._HELPER,
        manager._OBSERVER_TEMPLATE,
        "hfcache-stock-rootless-observer.service",
        "hfcache-stock-rootless-observer@1.service",
        manager._MANAGER,
        "sshd.service",
        "hfcache-stock-rootless-broker@../123.service",
    ],
)
def test_only_concrete_stock_instances_can_be_started(monkeypatch, unit):
    monkeypatch.setattr(
        subprocess, "run", lambda *_args, **_kwargs: pytest.fail("unexpected systemctl")
    )
    with pytest.raises(manager.StockRegistrationError):
        manager._control(unit, start=True)


@pytest.mark.parametrize("role", ["broker", "observer"])
def test_fixed_instance_command_and_active_refusal(monkeypatch, role):
    seen = []

    def emulate(command, **options):
        seen.append(command)
        assert options["stdin"] == subprocess.DEVNULL
        assert options["timeout"] == 4
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", emulate)
    unit = f"hfcache-stock-rootless-{role}@44.service"
    manager._control(unit, start=True)
    assert seen == [
        [
            "/usr/bin/systemctl",
            "--system",
            "--no-ask-password",
            "--no-pager",
            "--no-block",
            "start",
            "--",
            unit,
        ]
    ]
    monkeypatch.setattr(
        manager, "_control", lambda _unit: {"ActiveState": "active", "MainPID": "44"}
    )
    with pytest.raises(manager.StockRegistrationError):
        manager._require_cold(manager._HELPER)


@pytest.mark.parametrize("role", ["broker", "observer"])
def test_exec_instance_is_not_inspected_before_systemd_confirms_exec(monkeypatch, role):
    states = iter(
        [{"ActiveState": "activating", "MainPID": "222"}, {"ActiveState": "failed", "MainPID": "0"}]
    )
    monkeypatch.setattr(manager, "_control", lambda _unit: next(states))
    monkeypatch.setattr(manager.time, "sleep", lambda _duration: None)
    monkeypatch.setattr(manager, "_read_proc", lambda *_args: pytest.fail("inspected pre-exec PID"))
    with ExitStack() as held, pytest.raises(manager.StockRegistrationError):
        manager._select(f"hfcache-stock-rootless-{role}@42.service", time.monotonic() + 1, held)


class _Channel(manager.StockChannel):
    def __init__(self, response: dict | None = None, fds: tuple[int, ...] = ()):
        self.response = {} if response is None else response
        self.fds = fds
        self.received = []

    def send(self, body, fds=(), **_kwargs):
        self.received.append((body, tuple(os.fstat(fd).st_ino for fd in fds)))

    def receive(
        self, rights: int = 0, *, deadline: float | None = None
    ) -> tuple[dict, tuple[int, ...]]:
        assert rights == len(self.fds)
        return self.response, self.fds


def test_relay_projected_opath_dir_and_socket_and_close_loans(tmp_path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        path = tmp_path / "registration.sock"
        sock.bind(str(path))
        fds = (os.open(tmp_path, os.O_PATH), os.open(path, os.O_PATH))
        request = {"phase": "before-intake"}
        reply = {"kind": "observed", "request": request, "kernel": {"witness": {"pid": 123}}}
        sender, receiver = _Channel(reply, fds), _Channel()
        manager._reply_fds(
            sender,
            receiver,
            request,
            terminal_names=(),
            witness_id={"pid": 123},
            deadline=time.monotonic() + 1,
        )
        assert sender.received == [(request, ())]
        assert receiver.received == [(reply, (tmp_path.stat().st_ino, path.stat().st_ino))]
        for fd in fds:
            with pytest.raises(OSError, match="Bad file descriptor"):
                os.fstat(fd)


def test_terminal_requires_matching_original_names_and_retains_originals(tmp_path, monkeypatch):
    monkeypatch.setattr(manager, "_lock_label", lambda _fd: None)
    paths = [tmp_path / str(n) for n in range(3)]
    for path in paths:
        path.touch(mode=0o600)
    with ExitStack() as held:
        originals = tuple(os.open(p, os.O_PATH) for p in paths[:2])
        for fd in originals:
            held.callback(os.close, fd)
        request = {"phase": "retire"}
        reply = {"kind": "retiring", "request": request}
        for chosen in (paths[:2], paths[1:]):
            fds = tuple(os.open(p, os.O_PATH) for p in chosen)
            sender, receiver = _Channel(reply, fds), _Channel()
            if chosen == paths[:2]:
                manager._reply_fds(
                    sender,
                    receiver,
                    request,
                    terminal_names=originals,
                    witness_id={},
                    deadline=time.monotonic() + 1,
                )
                assert receiver.received == [(reply, tuple(p.stat().st_ino for p in chosen))]
            else:
                with pytest.raises(manager.StockRegistrationError):
                    manager._reply_fds(
                        sender,
                        receiver,
                        request,
                        terminal_names=originals,
                        witness_id={},
                        deadline=time.monotonic() + 1,
                    )
                assert not receiver.received
            for fd in fds:
                with pytest.raises(OSError, match="Bad file descriptor"):
                    os.fstat(fd)
        assert all(
            os.path.samestat(os.fstat(fd), path.stat())
            for fd, path in zip(originals, paths[:2], strict=True)
        )


def test_live_peer_rejects_premature_retirement(monkeypatch):
    broker, witness = (
        _Channel({"kind": "retire", "attempt": "a", "epoch": "e", "nonce": "b" * 32}),
        _Channel(),
    )
    with socket.socket() as original:
        broker.connection = original
        monkeypatch.setattr(manager.select, "select", lambda readers, *_args: (readers, [], []))
        with pytest.raises(manager.StockRegistrationError):
            manager._relay(broker, witness, "a", "e", 4, 123, {"expires_boottime_ns": 100}, {}, ())
    assert not witness.received


def test_lock_label_uses_pinned_file_and_rejects_generic_container_type(tmp_path, monkeypatch):
    path = tmp_path / "sql"
    path.touch()
    fd = os.open(path, os.O_PATH)
    try:
        observed = []

        def getxattr(name, attr):
            observed.append((name, attr))
            return b"system_u:object_r:container_file_t:s0"

        monkeypatch.setattr(os, "getxattr", getxattr)
        with pytest.raises(manager.StockRegistrationError):
            manager._lock_label(fd)
        assert observed == [(f"/proc/self/fd/{fd}", "security.selinux")]
    finally:
        os.close(fd)


@pytest.mark.parametrize("repeat", [True, False])
def test_phase_sequence_captures_one_deadline_and_fences_replay(monkeypatch, repeat):
    attempt, epoch, pid = "a" * 32, "b" * 64, 99
    original = {
        "kind": "observe",
        "attempt": attempt,
        "epoch": epoch,
        "phase": "before-intake",
        "nonce": "1" * 32,
        "peer_pidfd": [2, 3],
        "endpoint": [1, 2],
        "deadline_monotonic_ns": time.monotonic_ns() + 1_500_000_000,
    }
    second = original | {"phase": "after-intake", "nonce": "1" * 32 if repeat else "2" * 32}
    quit_request = {"kind": "retire", "attempt": attempt, "epoch": epoch, "nonce": "3" * 32}
    terminal = {"kind": "retired", "attempt": attempt}
    sequence = iter([original, second, quit_request, terminal])
    broker, witness = _Channel(), _Channel()
    witness.response = {"kind": "retirement-observed", "attempt": attempt}
    monkeypatch.setattr(witness, "finish_writing", lambda: None)
    monkeypatch.setattr(broker, "wait_for_write_shutdown", lambda: None)
    phases = []
    monkeypatch.setattr(broker, "receive", lambda: (next(sequence), ()))
    monkeypatch.setattr(manager, "live_pidfd", lambda _fd, _pid: [2, 3])
    monkeypatch.setattr(manager.select, "select", lambda readers, *_args: (readers, [], []))
    monkeypatch.setattr(
        manager,
        "_reply_fds",
        lambda _witness, _broker, req, **kwargs: phases.append((req, kwargs["terminal_names"])),
    )
    with socket.socket() as con:
        broker.connection = con
        expires = time.clock_gettime_ns(time.CLOCK_BOOTTIME) + 10**9
        if repeat:
            with pytest.raises(manager.StockRegistrationError):
                manager._relay(
                    broker,
                    witness,
                    attempt,
                    epoch,
                    8,
                    pid,
                    {"expires_boottime_ns": expires},
                    {},
                    (10, 11),
                )
            assert phases == [(original, ())]
            assert not witness.received
        else:
            manager._relay(
                broker,
                witness,
                attempt,
                epoch,
                8,
                pid,
                {"expires_boottime_ns": expires},
                {},
                (10, 11),
            )
            assert phases == [(original, ()), (second, ()), (quit_request, (10, 11))]
            assert witness.received == [(terminal, ())]
            assert broker.received == [(witness.response, ())]


@pytest.mark.parametrize(
    ("cgroup", "accepted"),
    [
        ("0::/system.slice/hfcache-stock-rootless-observer@77.service\n", True),
        ("0::/system.slice/hfcache-stock-rootless-observer.service\n", False),
        ("0::/system.slice/hfcache-stock-rootless-broker@77.service\n", False),
        ("0::/user.slice/hfcache-stock-rootless-observer@77.service\n", False),
    ],
)
def test_wire_requires_observer_in_concrete_system_instance(monkeypatch, cgroup, accepted):
    monkeypatch.setattr(wire, "_read_proc", lambda *_args: cgroup.encode())
    assert wire._in_unit(78, "observer") == accepted


@pytest.mark.parametrize("different", ["unchanged", "birth", "mcs", "groups", "witness"])
def test_selected_witness_and_masked_observer_must_agree(different):
    ns = {name: (Path("/proc/self/ns") / name).stat() for name in manager._NS}
    source = manager._Sources(
        {
            "src/hfcache/storage_provider_stock_observer.py": _DIGEST,
            "packaging/systemd/hfcache-stock-rootless-observer@.service": _DIGEST,
        },
        _DIGEST,
        Path("/release"),
        {"api_principal": {"host_uid": 981, "host_gid": 981}},
        _DIGEST,
        _DIGEST,
    )
    observer = manager._Actor("hfcache-stock-rootless-observer@9.service", 11, 77, "a" * 32, 42)
    selection = {
        "controller": _ARCHIVE,
        "selection": _DIGEST,
        "qualification": _DIGEST,
        "attempt": "b" * 32,
    }
    context = "system_u:system_r:hfcache_archive_writer_t:s0:c333"
    process = {
        "pid": 9,
        "start_ticks": 13,
        "cgroup": "/unit",
        "namespaces": {k: v.st_ino for k, v in ns.items()},
        "credentials": {"Uid": [981] * 4, "Gid": [981] * 4},
        "stock_peer": {"groups": [981], "label": context},
    }
    peer = {
        "profile": "rootless",
        "qualification": _DIGEST,
        "controller": _ARCHIVE,
        "selection": _DIGEST,
        "uid": 981,
        "gid": 981,
        "pid": 9,
        "start_ticks": 13,
        "cgroup": "/unit",
        "namespaces": [[k, v.st_dev, v.st_ino] for k, v in ns.items()],
        "groups": [981],
        "label": context,
    }
    witness = source.witness(observer)
    if different == "birth":
        peer["start_ticks"] = 14
    elif different == "mcs":
        peer["label"] = context + ",c444"
    elif different == "groups":
        peer["groups"] = []
    elif different == "witness":
        witness["invocation"] = "c" * 32
    reply = {"kind": "selected", "attempt": selection["attempt"], "peer": peer, "witness": witness}
    if different == "unchanged":
        manager._selected_reply(reply, process, selection, source, observer)
    else:
        with pytest.raises(manager.StockRegistrationError):
            manager._selected_reply(reply, process, selection, source, observer)
