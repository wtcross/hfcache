"""Fresh original pidfs, peer, execution and hidden-kernel witness boundaries."""

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from hfcache import job_effect_witness as witness
from hfcache import job_target_recovery as recovery
from hfcache.job_effect_activation import ActivationCertificate
from hfcache.job_effect_enrollment import EffectActor, EffectEnrollment, EffectRoleOwner
from hfcache.job_effect_protocol import WorkerEffectLeaf
from hfcache.job_effect_witness import _ask, _enrolled_socket, _require_reply
from hfcache.job_effect_witness_identity import (
    WitnessProcess,
    WitnessReply,
    WitnessRequest,
    observe_pidfs,
    original_pidfs,
    pidfs_identity,
)
from hfcache.job_ipc import receive_message, send_message
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import JobProtocolError
from hfcache.job_target_recovery_runner import _stopped_children
from hfcache.storage_provider_bootstrap import ProviderBootstrapSettings
from tests.unit.test_archive_scope import _scope
from tests.unit.test_job_controller import _worker


def test_confined_witness_reads_live_original_table_and_refuses_changed_namespace(tmp_path):
    """ADR184 checks the original and current tables after Landlock denies proc namespace links."""
    unshare = shutil.which("unshare")
    if unshare is None:
        pytest.skip("private PID and mount namespace fixture requires util-linux unshare")
    namespace = [
        unshare,
        "--user",
        "--map-root-user",
        "--mount",
        "--pid",
        "--fork",
        "--mount-proc",
        "--propagation",
        "private",
    ]
    if subprocess.run(
        [*namespace, "true"], capture_output=True, timeout=10, check=False
    ).returncode:
        pytest.skip("private PID and mount namespaces unavailable")
    fixture = Path(__file__).resolve().parents[1] / "fixtures/effect_witness_mount_table.py"
    result = subprocess.run(
        [*namespace, sys.executable, "-B", str(fixture), str(tmp_path / "mount")],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_original_kernel_peer_and_pid_survive_socket_alias_but_not_process_death(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    address = tmp_path / "witness.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(address.name)
        listener.listen(1)
        listener.settimeout(5)
        child = os.fork()
        if child == 0:
            try:
                listener.close()
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.connect(address.name)
                    client.recv(1)
                os._exit(0)
            except OSError:
                os._exit(20)
        try:
            peer, _ = listener.accept()
            with peer:
                who = observed_process_identity("1" * 32, child)
                stamp = observe_pidfs(child)
                assert observe_pidfs(child) == stamp
                with original_pidfs(who, stamp, peer) as current:
                    current()
                with (
                    pytest.raises(JobProtocolError),
                    original_pidfs(who, observe_pidfs(os.getpid()), peer),
                ):
                    pytest.fail("accepted a different kernel process object")
                with (
                    pytest.raises(JobProtocolError),
                    original_pidfs(who.model_copy(update={"pid": os.getpid()}), stamp, peer),
                ):
                    pytest.fail("accepted an unrelated socket birth")

                def stop_original():
                    nonlocal child
                    with original_pidfs(who, stamp, peer):
                        os.kill(child, signal.SIGKILL)
                        assert os.waitpid(child, 0) == (child, signal.SIGKILL)
                        child = 0

                with pytest.raises(JobProtocolError):
                    stop_original()
        finally:
            if child:
                os.kill(child, signal.SIGKILL)
                os.waitpid(child, 0)


def test_kernel_object_and_enrolled_endpoint_refuse_ordinary_files_and_symlink(tmp_path):
    source = tmp_path / "untrusted"
    source.write_bytes(b"")
    with source.open("rb") as fd, pytest.raises(JobProtocolError):
        pidfs_identity(fd.fileno())
    alias = tmp_path / "alias"
    alias.symlink_to(source)
    with pytest.raises(JobProtocolError):
        _enrolled_socket(alias, os.getegid())


@pytest.mark.parametrize(
    "change",
    [
        "challenge",
        "execution_id",
        "selection_digest",
        "inhibitor_digest",
        "activation_digest",
        "inventory_digest",
        "target",
        "issuer",
        "observer",
        "holder",
    ],
)
def test_replayed_or_substituted_witness_receipt_cannot_confirm_original(change):
    scope = _scope()
    issuer = observed_process_identity(scope.execution_id)
    observer = issuer.model_copy(update={"uid": 0, "pid": issuer.pid + 1})
    holder = issuer.model_copy(update={"uid": 0, "pid": issuer.pid + 2})
    request = WitnessRequest(
        schema_version=1,
        action="observe_activation",
        boot_id=issuer.boot_id,
        execution_id=scope.execution_id,
        selection_digest="1" * 64,
        activation_digest="2" * 64,
        inhibitor_digest="3" * 64,
        inventory_digest="4" * 64,
        target=scope.target,
        challenge="5" * 32,
        issuer=issuer,
    )
    old = WitnessReply(
        schema_version=1,
        request=request,
        observer=observer,
        holder=holder,
        host_mount_digest="a" * 64,
    )
    _require_reply(old, request, observer, holder)
    if change in {"observer", "holder"}:
        prev = getattr(old, change)
        bad = old.model_copy(
            update={change: prev.model_copy(update={"start_ticks": prev.start_ticks + 1})}
        )
    elif change in {"issuer", "target"}:
        value = (
            issuer.model_copy(update={"start_ticks": issuer.start_ticks + 1})
            if change == "issuer"
            else None
        )
        bad = old.model_copy(update={"request": request.model_copy(update={change: value})})
    else:
        bad = old.model_copy(
            update={
                "request": request.model_copy(update={change: "b" * len(getattr(request, change))})
            }
        )
    with pytest.raises(JobProtocolError):
        _require_reply(bad, request, observer, holder)


def test_each_real_connected_witness_must_answer_its_own_challenge(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    address = tmp_path / "observer.sock"
    left, right = socket.socketpair()
    with left, right:
        child = os.fork()
        if child == 0:
            try:
                left.close()
                process = observed_process_identity("2" * 32)
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                    listener.bind(address.name)
                    address.chmod(0o600)
                    listener.listen(2)
                    right.sendall(b"r")
                    original = None
                    for _ in range(2):
                        connection, _ = listener.accept()
                        with connection:
                            request = WitnessRequest.model_validate(
                                receive_message(connection, deadline=time.monotonic() + 5)
                            )
                            if original is None:
                                original = WitnessReply(
                                    schema_version=1,
                                    request=request,
                                    observer=process,
                                    holder=request.issuer,
                                    host_mount_digest="a" * 64,
                                )
                            send_message(connection, original)
                    right.recv(1)
                os._exit(0)
            except BaseException:  # noqa: BLE001 - never return into the parent test
                os._exit(20)
        try:
            right.close()
            left.settimeout(10)
            assert left.recv(1) == b"r"
            issuer = observed_process_identity("1" * 32)
            witness = WitnessProcess(
                process=observed_process_identity("2" * 32, child),
                pidfs=observe_pidfs(child),
                cgroup="/qualified",
                cgroup_device=1,
                cgroup_inode=1,
            )
            request = WitnessRequest(
                schema_version=1,
                action="observe_activation",
                boot_id=issuer.boot_id,
                execution_id=issuer.instance_id,
                selection_digest="1" * 64,
                activation_digest="2" * 64,
                inhibitor_digest="3" * 64,
                inventory_digest="4" * 64,
                target=None,
                challenge="5" * 32,
                issuer=issuer,
            )
            _ask(address, request, witness, issuer)
            with pytest.raises(JobProtocolError):
                _ask(address, request.model_copy(update={"challenge": "6" * 32}), witness, issuer)
            left.sendall(b"x")
            assert os.waitpid(child, 0) == (child, 0)
            child = 0
        finally:
            if child:
                os.kill(child, signal.SIGKILL)
                os.waitpid(child, 0)


def test_witness_requires_stopped_session_bound_to_enrolled_attempt(tmp_path, monkeypatch):
    companion = tmp_path / "companion"
    companion.touch(mode=0o600)
    with _worker(companion) as (_, slot), _worker(companion) as (process, child):
        scope = _scope().model_copy(update={"worker_incarnation_id": slot.identity.instance_id})
        leaf = WorkerEffectLeaf(
            schema_version=4,
            action="effect_leaf",
            role="writer",
            phase="transfer",
            parent=slot.identity,
            child=child.identity,
            scope=scope,
            intent_digest="1" * 64,
            plan_digest="2" * 64,
            challenge="3" * 32,
        )
        request = WitnessRequest(
            schema_version=1,
            action="observe_activation",
            issuer=observed_process_identity(scope.execution_id),
            boot_id=slot.identity.boot_id,
            execution_id=scope.execution_id,
            selection_digest="4" * 64,
            activation_digest="5" * 64,
            inhibitor_digest="6" * 64,
            inventory_digest="7" * 64,
            target=scope.target,
            challenge="8" * 32,
            stopped_leaf=leaf,
        )
        actor = EffectActor(
            process=slot.identity,
            pidfs=observe_pidfs(slot.identity.pid),
            mount_namespace=1,
            cgroup_device=2,
            cgroup_inode=3,
            invocation_id="a" * 32,
            command_digest="b" * 64,
            executable_device=4,
            executable_inode=5,
        )
        owner = EffectRoleOwner(**actor.model_dump(), lock_device=1, lock_inode=6)
        enrollment = EffectEnrollment(
            schema_version=1,
            profile="native-scoped-effect-slot-v1",
            role=leaf.role,
            selection_digest=request.selection_digest,
            activation_digest=request.activation_digest,
            qualification_digest="c" * 64,
            execution_id=scope.execution_id,
            slot_number=0,
            slot=actor,
            issuer=request.issuer,
            issuer_pidfs=observe_pidfs(request.issuer.pid),
            supervisor=owner,
            executor=owner,
        )
        settings = Mock(
            spec=ProviderBootstrapSettings,
            state_directory=tmp_path,
            service_uid=os.geteuid(),
            boot_id=request.boot_id,
        )
        fence = Mock(
            spec=ActivationCertificate,
            inhibitor=SimpleNamespace(qualification_digest=enrollment.qualification_digest),
            witness=SimpleNamespace(issuer=SimpleNamespace(pidfs=enrollment.issuer_pidfs)),
        )
        captured = Mock(body=enrollment.model_dump_json().encode())
        monkeypatch.setattr(witness, "_capture", lambda _: captured)
        membership = Mock()
        monkeypatch.setattr(witness, "_membership", membership)
        with pytest.raises(JobProtocolError):
            witness._stopped_leaf(settings, request, fence)
        process.terminate()
        process.wait(timeout=5)
        assert child.original_group_exited()
        witness._stopped_leaf(settings, request, fence)
        captured.validate.assert_called_once_with()
        assert membership.call_args.args[0] == slot.identity
        for change in (
            {"role": "verifier"},
            {"execution_id": "f" * 32},
            {"activation_digest": "d" * 64},
        ):
            captured.body = enrollment.model_copy(update=change).model_dump_json().encode()
            with pytest.raises(JobProtocolError):
                witness._stopped_leaf(settings, request, fence)
        reply = WitnessReply(
            schema_version=1,
            request=request,
            observer=request.issuer,
            holder=request.issuer,
            host_mount_digest="f" * 64,
        )
        with pytest.raises(JobProtocolError):
            _require_reply(
                reply,
                request.model_copy(update={"stopped_leaf": None}),
                reply.observer,
                reply.holder,
            )


def test_recovery_observer_binds_each_stopped_session_to_original_request(tmp_path):
    companion = tmp_path / "companion"
    companion.touch(mode=0o600)
    with _worker(companion) as (parent, slot), _worker(companion) as (process, child):
        request = Mock(spec=recovery.Inspection, worker=slot.identity, scope=_scope())
        request.checkpoints = ()
        request.effect = SimpleNamespace(children=(child.identity,))
        with pytest.raises(JobProtocolError):
            _stopped_children(request)
        process.terminate()
        process.wait(timeout=5)
        (leaf_stop,) = _stopped_children(request)
        assert leaf_stop.worker == child.identity
        request.effect.children = (child.identity, child.identity)
        with pytest.raises(JobProtocolError):
            _stopped_children(request)
        request.effect.children = (child.identity,)
        parent.terminate()
        parent.wait(timeout=5)
        stop = slot.stop_proof()
        assert stop is not None
        request.challenge = "1" * 32
        reply = recovery.Inspected(
            challenge=request.challenge,
            stopped=stop,
            disposition="hold",
            evidence={},
            publications=(),
            report=None,
            report_path=None,
        )
        with pytest.raises(JobProtocolError):
            reply.require_original(request)
        completed = reply.model_copy(update={"stopped_children": (leaf_stop,)})
        completed.require_original(request)
        request.challenge = "9" * 32
        with pytest.raises(JobProtocolError):
            completed.require_original(request)
