"""Actual passive archive/OFD lifetimes in a separate, descriptor-free producer (decision 184)."""

import fcntl
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import threading
from unittest.mock import Mock

import pytest

from hfcache import archive_scope_locks as locks
from hfcache.archive_scope_identity import ArchiveCustodyIdentity
from hfcache.archive_scope_pins import ScopedProducerPins, receive_passive_pins
from hfcache.identity import RepositoryIdentity, new_transaction_id
from hfcache.job_effect_activation import (
    DeniedProjection,
    LegacyQualification,
    projection_digest,
    require_projection,
)
from hfcache.job_effect_enroll import _launch_condition
from hfcache.job_effect_protocol import (
    EffectCapacityAck,
    EffectClaimed,
    EffectPreparationReceipt,
    EffectPreparedAck,
    EffectResampleReply,
    EffectSampleReply,
    WorkerEffectCapacity,
    WorkerEffectPins,
    WorkerEffectPrepared,
    WorkerEffectSample,
)
from hfcache.job_effect_target import NativeTargetExecutor, ScopedTargetAttempt
from hfcache.job_ipc import JobClientAttempt
from hfcache.job_process import observed_identity, observed_process_identity
from hfcache.job_protocol import JobProtocolError, JobTransportInterruptedError, TargetAttemptScope
from hfcache.job_scoped_peer import ScopedCustodianPeer
from hfcache.job_scoped_protocol import ScopedPreparationGrant
from hfcache.job_target import NativeTargetRegistration
from hfcache.job_worker import _WorkerAttempt
from hfcache.storage_mounts import parse_mountinfo
from tests.unit.test_archive_scope import _REPO, _contender, _scope
from tests.unit.test_job_protocol import _lease

_CHILD = """
import os, socket, sys
from hfcache.archive_scope_pins import receive_passive_pins
from hfcache.job_scoped_protocol import ScopedPreparationGrant
with socket.socket(fileno=int(sys.argv[1])) as channel:
    grant = ScopedPreparationGrant.model_validate_json(sys.stdin.buffer.readline())
    receive_passive_pins(channel, grant)
    channel.sendall(b's')
    if channel.recv(1) != b'x':
        sys.exit(4)
"""


def _donor():
    path, sock, worker = sys.argv[1:]
    scope = TargetAttemptScope.model_validate_json(sys.stdin.buffer.readline())
    with (
        socket.socket(fileno=int(sock)) as channel,
        open(path, "x+b", opener=lambda path, flags: os.open(path, flags, 0o600)) as archive,
    ):
        fcntl.flock(archive, fcntl.LOCK_EX | fcntl.LOCK_NB)
        owner = locks.KernelRanges(archive.fileno())
        attempt = locks.KernelRanges(archive.fileno())
        try:
            owner.acquire(locks.OWNER, exclusive=True)
            attempt.acquire(locks.GLOBAL, exclusive=False)
            attempt.acquire(locks.target_range(scope.target), exclusive=False)
            attempt.acquire(locks.repository_range(scope.target, _REPO), exclusive=True)
            identity = os.fstat(archive.fileno())
            grant = ScopedPreparationGrant(
                scope=scope,
                owner=ArchiveCustodyIdentity(
                    process=observed_process_identity(scope.execution_id),
                    selection_digest="a" * 64,
                    transition_digest="b" * 64,
                    archive_device=identity.st_dev,
                    archive_inode=identity.st_ino,
                ),
                target_profile=NativeTargetRegistration(
                    policy_digest="c" * 64, selection_digest="a" * 64, mount_namespace=1
                ),
                worker=observed_identity(scope.worker_incarnation_id, int(worker)),
                role="writer",
                repository_type=_REPO.type,
                repository_id=_REPO.id,
                item_ordinal=0,
                commit_sha=None,
                publication_id=None,
            )
            assert socket.send_fds(channel, [b"P"], [archive.fileno(), owner.fd, attempt.fd]) == 1
            sys.stdout.write(grant.model_dump_json() + "\n")
            sys.stdout.flush()
            sys.stdin.buffer.read(1)
        finally:
            attempt.close()
            owner.close()


@pytest.mark.parametrize("kill_donor", [False, True])
def test_original_flock_and_ranges_outlive_donor(tmp_path, kill_donor):
    path = tmp_path / "original"
    scope = _scope()
    occupied = locks.repository_range(scope.target, _REPO)
    first, second = socket.socketpair()
    with (
        first,
        second,
        subprocess.Popen(
            [sys.executable, "-Bc", _CHILD, str(second.fileno())],
            pass_fds=(second.fileno(),),
            start_new_session=True,
            stdin=subprocess.PIPE,
        ) as child,
        subprocess.Popen(
            [
                sys.executable,
                "-Bc",
                "from tests.unit.test_scoped_effect_pins import _donor; _donor()",
                str(path),
                str(first.fileno()),
                str(child.pid),
            ],
            pass_fds=(first.fileno(),),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as donor,
    ):
        try:
            second.close()
            first.settimeout(15)
            assert donor.stdin is not None
            donor.stdin.write(scope.model_dump_json().encode() + b"\n")
            donor.stdin.flush()
            assert donor.stdout is not None
            grant = donor.stdout.readline()
            assert grant
            assert child.stdin is not None
            child.stdin.write(grant)
            child.stdin.flush()
            assert first.recv(1) == b"s"
            if kill_donor:
                donor.kill()
                assert donor.wait(timeout=10) == -signal.SIGKILL
            else:
                donor.stdin.close()
                assert donor.wait(timeout=10) == 0
            for offset in (-1, locks.OWNER, occupied):
                assert _contender(path, offset) == 73
            disjoint = locks.repository_range(
                scope.target, RepositoryIdentity.of("dataset", "other/repository")
            )
            assert _contender(path, disjoint) == 0
            first.sendall(b"x")
            assert child.wait(timeout=10) == 0
        finally:
            if child.poll() is None:
                child.kill()
            if donor.poll() is None:
                donor.kill()
    for offset in (-1, locks.OWNER, occupied):
        assert _contender(path, offset) == 0


def test_unexpected_rights_are_closed_without_mutating_lock(tmp_path):
    path = tmp_path / "side"
    path.touch(mode=0o600)
    first, second = socket.socketpair()
    with first, second, path.open("rb") as extra:
        assert socket.send_fds(first, [b"P"], [extra.fileno()]) == 1
        with pytest.raises(JobProtocolError):
            receive_passive_pins(second, Mock(spec=ScopedPreparationGrant))
        assert extra.read() == b""


@pytest.mark.parametrize("tamper", [False, True])
def test_prepared_delivery_replays_only_original_until_exact_ack(tamper):
    scope = _scope()
    lease = _lease().model_copy(update={"scope": scope})
    retired = []
    transport = JobClientAttempt(
        lease, lambda *_: pytest.fail("unexpected report"), lambda *v: retired.append(v)
    )
    worker = _WorkerAttempt(
        transport, None, threading.Event(), heartbeat_seconds=1, report_attempts=2, retry_seconds=0
    )
    worker.close_callbacks()
    receipt = EffectPreparationReceipt(
        scope=scope,
        intent_digest="a" * 64,
        plan_digest="b" * 64,
        phase="transfer",
        transaction_id=new_transaction_id(),
        publication_id=None,
        joins=("1" * 64, "2" * 64),
        transferred_bytes=13,
        hashed_bytes=13,
        hashed_objects=1,
        findings_count=0,
        findings_digest="c" * 64,
        allocator_identity="d" * 64,
        domain_result_digest="e" * 64,
        verify_plan=None,
    )
    prepared = WorkerEffectPrepared(
        schema_version=4,
        action="effect_prepared",
        role="writer",
        capability=lease.capability,
        receipt=receipt,
    )
    ack = EffectPreparedAck(
        schema_version=4,
        scope=scope,
        plan_digest=receipt.plan_digest,
        receipt_digest=("f" * 64 if tamper else receipt.digest),
    )
    messages = []

    def exchange(message, _kind, *, before_send, after_reply):
        messages.append(message)
        if len(messages) == 1:
            raise JobTransportInterruptedError
        return ack

    peer = Mock(spec=ScopedCustodianPeer)
    peer.client = Mock()
    peer.client.exchange_with_peer.side_effect = exchange
    if tamper:
        with pytest.raises(JobProtocolError):
            worker.deliver_prepared(peer, prepared)
        assert not worker.uncertain()
        assert not retired
    else:
        worker.deliver_prepared(peer, prepared)
        assert retired == [(transport, True)]
    assert len(messages) == 2
    assert all(message is prepared for message in messages)
    with pytest.raises(JobProtocolError):
        worker.deliver_prepared(peer, prepared)


def test_each_owner_check_keeps_the_confirmed_parent_challenge():
    original = WorkerEffectPins(
        schema_version=4,
        action="effect_pins",
        role="writer",
        scope=_scope(),
        capability="1" * 64,
        phase="transfer",
        intent_digest="2" * 64,
        plan_digest="3" * 64,
        challenge="4" * 32,
    )
    calls = []
    checked = []
    claim = Mock(spec=EffectClaimed)

    def current(observed, phase, intent, plan):
        assert (observed, phase, intent, plan) == (
            claim,
            original.phase,
            original.intent_digest,
            original.plan_digest,
        )
        calls.append(observed)
        return original

    attempt = object.__new__(ScopedTargetAttempt)
    attempt._pins = Mock(spec=ScopedProducerPins)
    attempt._pins.current_request.side_effect = current
    attempt.claim = claim
    attempt._mutex = threading.RLock()
    attempt._closed = False
    attempt.executor = Mock(spec=NativeTargetExecutor)
    attempt.executor.approve.side_effect = checked.append
    for _ in range(2):
        attempt.require_phase(
            "transfer", intent_digest=original.intent_digest, plan_digest=original.plan_digest
        )
    attempt.close()
    with pytest.raises(JobProtocolError):
        attempt.require_phase(
            "transfer", intent_digest=original.intent_digest, plan_digest=original.plan_digest
        )
    assert len(calls) == len(checked) == 2
    assert all(message is original for message in checked)


@pytest.mark.parametrize("tamper", [None, "revision", "capacity_revision", "scope"])
def test_capacity_retry_samples_the_original_directory_once_per_generation(tmp_path, tamper):
    scope = _scope()
    attempt = object.__new__(ScopedTargetAttempt)
    attempt._mutex = threading.RLock()
    attempt.policy = Mock(minimum_free_space_gib=0, minimum_free_space_percent=0)
    attempt.claim = Mock(
        grant=Mock(scope=scope, role="writer"),
        lease=Mock(capability="1" * 64),
        proposal=Mock(phase="transfer", plan_digest="2" * 64, intent_digest="3" * 64),
    )
    attempt.require_phase = Mock()
    peer = Mock(spec=ScopedCustodianPeer)
    attempt.executor = Mock(peer=peer)
    requests = []

    def exchange(request, _authority):
        if isinstance(request, WorkerEffectSample):
            return EffectSampleReply(
                schema_version=4, scope=scope, plan_digest="2" * 64, revision=0, capacity_revision=1
            )
        assert isinstance(request, WorkerEffectCapacity)
        requests.append(request)
        if len(requests) == 1:
            changes = {"revision": 1, "capacity_revision": 1, "scope": _scope()}
            result = EffectResampleReply(
                schema_version=4,
                outcome="resample",
                scope=scope,
                plan_digest="2" * 64,
                revision=0,
                capacity_revision=2,
            )
            return result if tamper is None else result.model_copy(update={tamper: changes[tamper]})
        return EffectCapacityAck(
            schema_version=4,
            scope=scope,
            plan_digest="2" * 64,
            prior_revision=0,
            revision=1,
            remaining_bytes=32,
        )

    peer.exchange_effect.side_effect = exchange
    directory = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        root = Mock(path=tmp_path, descriptor=directory)
        if tamper is None:
            attempt.check_capacity(root, remaining_bytes=32)
            assert [r.capacity_revision for r in requests] == [1, 2]
        else:
            with pytest.raises(JobProtocolError):
                attempt.check_capacity(root, remaining_bytes=32)
            assert len(requests) == 1
        assert all(r.root_inode == os.fstat(directory).st_ino for r in requests)
        assert root.revalidate.call_count == 2 * len(requests)
    finally:
        os.close(directory)


@pytest.mark.parametrize(
    "case",
    [
        (False, False, False, True),
        (True, True, False, True),
        (False, True, False, False),
        (True, True, True, False),
        (False, False, True, False),
    ],
)
def test_original_unit_must_consume_the_loaded_negative_condition(tmp_path, monkeypatch, case):
    allocator, glob, ignored, allowed = case
    inhibitor = tmp_path / "effect-inhibit-original.json"
    parameter = str(tmp_path / "effect-inhibit-*.json") if glob else str(inhibitor)
    key = "ConditionPathExistsGlob" if glob else "ConditionPathExists"
    fragment = tmp_path / "fixed.service"
    content = f"[Unit]\n{key}=!{parameter}\n".encode()
    monkeypatch.setattr(
        "hfcache.authority_fencing._protected_bytes",
        lambda path: content if path == fragment else b"",
    )

    def manager(command, _budget, *, uid):
        assert uid == 0
        if command[0] == "/usr/bin/systemctl":
            return (
                f"LoadState=loaded\nFragmentPath={fragment}\nNeedDaemonReload=no\nDropInPaths=\n"
            ).encode()
        if "call" in command:
            return b'{"type":"o","data":["/org/freedesktop/systemd1/unit/checked"]}'
        assert command[-1] == "Conditions"
        return json.dumps(
            {"type": "a(sbbsi)", "data": [] if ignored else [[key, False, True, parameter, 0]]}
        ).encode()

    monkeypatch.setattr("hfcache.host_peer._command", manager)
    enrollment = Mock(fragments={str(fragment): hashlib.sha256(content).hexdigest()})
    if allowed:
        _launch_condition(enrollment, "fixed.service", inhibitor, allocator=allocator)
    else:
        with pytest.raises(JobProtocolError):
            _launch_condition(enrollment, "fixed.service", inhibitor, allocator=allocator)


def test_supervisor_kernel_sandbox_preserves_control_reads_and_excludes_data(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    sockets = tmp_path / "roles"
    sockets.mkdir()
    policy = state / "policy.toml"
    policy.write_text("protected")
    (state / "archive.lock").touch()
    (state / "public").mkdir()
    (state / "public" / "original").write_text("receipt")
    (state / "volume").write_text("kernel projection")
    (state / "unrelated").write_text("private state")
    data = tmp_path / "target"
    data.write_text("pristine")
    program = """
import os, sys
from pathlib import Path
from types import SimpleNamespace
import hfcache.job_effect_supervisor as supervisor
state, sockets, data = map(Path, sys.argv[1:])
policy = state / 'policy.toml'
native = SimpleNamespace(policy_file=policy, enrollment=SimpleNamespace(path=policy),
    settings=SimpleNamespace(state_directory=state, archive_lock=state/'archive.lock'))
supervisor.PUBLIC_ENROLLMENTS = state/'public'
supervisor._PROJECTED_HOST_VOLUMES = state/'volume'
supervisor._restrict(native,sockets)
assert policy.read_text() == 'protected'
assert (state/'public'/'original').read_text() == 'receipt'
assert (state/'volume').read_text() == 'kernel projection'
try:
    (state/'unrelated').read_bytes()
except PermissionError:
    pass
else:
    raise AssertionError('supervisor acquired unrelated control state')
for mode in ('rb','wb'):
    try:
        data.open(mode).close()
    except PermissionError:
        continue
    raise AssertionError('supervisor acquired a data descriptor')
"""
    completed = subprocess.run(
        [sys.executable, "-Bc", program, str(state), str(sockets), str(data)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
        timeout=15,
    )
    assert completed.returncode == 0, completed.stderr
    assert data.read_text() == "pristine"


def test_qualified_host_denials_round_trip_and_reject_changed_projection():
    target = _scope().target
    row = "101 3 0:72 / /private/job rw - nfs4 server:/case rw,vers=4.2"
    alias = "102 3 0:72 / /other/job rw - nfs4 server:/case rw,vers=4.2"
    mounts = parse_mountinfo((row + "\n").encode())
    observed = DeniedProjection(
        uid=2000,
        target=target,
        target_root="/private/job",
        mount_digest=projection_digest(mounts[0]),
        original_mount_id=101,
        result="EACCES",
    )
    original = LegacyQualification(
        schema_version=1, execution_id="1" * 32, observations=(observed,)
    )
    checked = LegacyQualification.model_validate_json(original.model_dump_json())
    require_projection(mounts, checked.observations[0])
    with pytest.raises(JobProtocolError):
        require_projection(
            parse_mountinfo((row + "\n" + alias + "\n").encode()), checked.observations[0]
        )
