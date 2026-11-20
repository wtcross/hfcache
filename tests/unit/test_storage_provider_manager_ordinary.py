"""Ordinary prospective reservation with actual owned process and pipe facts."""

import os
import subprocess
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

from hfcache import storage_provider_manager_command as commands
from hfcache import storage_provider_manager_ordinary as ordinary
from hfcache.storage_provider_broker import CoordinatorState
from hfcache.storage_provider_helper_effect_launch import (
    OrdinaryMountPreparationError,
    ProtectedOrdinaryMountPreparation,
)
from hfcache.storage_provider_manager import ManagerAdapterError, SystemManagerMountAdapter
from tests.unit.test_storage_provider_archive_lease_custody import contender
from tests.unit.test_storage_provider_manager import _properties

pytest_plugins = ["tests.unit.test_storage_provider_helper_effect_launch"]


@pytest.fixture
def local_commands(ordinary_preparation, monkeypatch):
    wire, _program, target, _group, manager, _lock = ordinary_preparation
    receiver, operation = wire.harness.coordinator, target.operation
    _, handle = manager._operation(operation)
    launched, held_writers, scopes = [], [], []
    monkeypatch.setattr(manager, "_run", SystemManagerMountAdapter._run.__get__(manager))

    def configure(boundary):
        def absence(point):
            # The dedicated local underlay and original OFD are real.
            # Protected host mount-table/namespace facts are explicit fixtures.
            retained = manager._retained[handle.unit]
            assert retained.ordinary_reservation is not None
            assert point == operation.mountpoint == handle.mountpoint
            scopes.append(point)
            if boundary == "kernel-conflict":
                reason = "kernel-mounted"
                raise ManagerAdapterError(reason)

        def popen(argv, **kwargs):
            assert argv[:3] == ("/usr/bin/systemctl", "--system", "--no-ask-password")
            assert argv[-3:] == ("show", "--", handle.unit)
            assert kwargs["close_fds"] is True
            assert kwargs["shell"] is False
            assert len(manager._commands) == 1
            index = len(launched)
            collision = {"manager-collision": 1, "recheck-collision": 3}
            changes = (
                {"ControlGroup": "/system.slice/foreign.mount"}
                if index == collision.get(boundary)
                else {}
            )
            native_observed = boundary == "native-observed" and index >= 4
            if native_observed:
                changes = {
                    "ActiveState": "active",
                    "SubState": "mounted",
                    "Job": "",
                    "InvocationID": "",
                    "ControlGroup": "",
                    "ControlPID": "0",
                    "Transient": "no",
                    "What": handle.source,
                    "Where": handle.mountpoint,
                    "Type": "nfs4",
                    "Options": ",".join(handle.requested_options),
                }
            if not native_observed and boundary != "empty-description":
                changes["Description"] = handle.unit
            if boundary == "foreign-description" and index == 1:
                changes["Description"] = handle.unit + ".foreign"
            body = _properties(absent=not native_observed, Id=handle.unit, **changes)
            if boundary == "writer-held":
                held_writers.append(os.dup(kwargs["stdout"]))
            actor = subprocess.Popen(
                [
                    "/usr/bin/python3.12",
                    "-I",
                    "-S",
                    "-B",
                    "-c",
                    "import os,sys\nos.write(1, bytes.fromhex(sys.argv[1]))\n",
                    body.hex(),
                ],
                **kwargs,
            )
            launched.append(actor)
            stop = {"stop-on-recheck": 1, "recheck-stop": 3}
            if index == stop.get(boundary):
                receiver.request_stop(operation.message.operation_id)
            return actor

        monkeypatch.setattr(ordinary, "_mount_scope_absent", absence)
        monkeypatch.setattr(
            commands,
            "subprocess",
            SimpleNamespace(
                Popen=popen,
                DEVNULL=subprocess.DEVNULL,
                CompletedProcess=subprocess.CompletedProcess,
            ),
        )

    try:
        yield configure, launched, held_writers, scopes
    finally:
        for descriptor in held_writers:
            os.close(descriptor)
        for child in launched:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
        manager._reap_cli()


def _assert_legacy_refused(manager, operation, preparation):
    reservation = preparation._manager_reservation
    assert reservation is not None
    handle = reservation._handle
    assert manager._retained[handle.unit] is reservation._retained
    assert handle.unit not in manager._creation_results
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        manager.create(operation)
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        manager.poll(operation)
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        manager.prove_mounted(operation, handle, lease=preparation._lease)
    with pytest.raises(ManagerAdapterError, match="unresolved-scope"):
        preparation._reserve_manager()


@pytest.mark.parametrize("registered_wire", ["ordinary-mount"], indirect=True)
@pytest.mark.parametrize(
    "boundary",
    [
        "clean",
        "empty-description",
        "foreign-description",
        "manager-collision",
        "kernel-conflict",
        "writer-held",
        "stop-on-recheck",
    ],
)
def test_exact_manager_owner_stays_reserved(
    ordinary_preparation, local_commands, monkeypatch, boundary
):
    wire, program, target, group, manager, lock = ordinary_preparation
    configure, launched, held_writers, scopes = local_commands
    receiver, operation = wire.harness.coordinator, target.operation
    done: Future[None] = Future()
    configure(boundary)

    def run(item):
        receiver._state(item, CoordinatorState.CHECKING)
        prep = ProtectedOrdinaryMountPreparation(
            receiver,
            item,
            program=program,
            target=target,
            group=group,
            _key=receiver._context_key,
        )
        if boundary in {"clean", "empty-description"}:
            reservation = prep._reserve_manager(timeout=3)
            assert reservation is prep._manager_reservation
            assert reservation._facts is not None
            assert reservation._facts.load_state == "not-found"
            assert len(scopes) == 3
            assert all(child.returncode == 0 for child in launched)
            assert len(launched) == 2
            assert not manager._commands
            with prep.borrow() as loan:
                assert loan.target.facts.mountpoint == operation.mountpoint
                assert os.fstat(loan.pin).st_ino == lock.stat().st_ino
        else:
            _observe_refusal(boundary, manager, prep, launched, held_writers)
        _assert_legacy_refused(manager, operation, prep)
        assert not contender(lock)
        assert group._leader is None
        assert not group._gate_released

    def actor(item):
        try:
            run(item)
        except BaseException as exc:  # noqa: BLE001 - propagate actual actor error to test owner
            done.set_exception(exc)
        else:
            receiver._state(item, CoordinatorState.REQUIRES_MANAGER)
            done.set_result(None)

    monkeypatch.setattr(receiver, "_begin", actor)
    receiver.start()
    done.result(timeout=10)


def _observe_refusal(boundary, manager, prep, launched, held_writers):
    if boundary == "stop-on-recheck":
        with pytest.raises(OrdinaryMountPreparationError):
            prep._reserve_manager(timeout=3)
        assert len(launched) == 2
    elif boundary == "writer-held":
        with pytest.raises(commands.ManagerCommandCustodyError, match="cli-timeout") as failure:
            prep._reserve_manager(timeout=0.3)
        command = failure.value.owner
        assert command.process is launched[0]
        assert command.joined
        assert not command.stdout_eof
        assert command.pidfd >= 0
        command.custody.prove(command.pidfd)
        assert manager._commands.get(command.sequence) is command
        os.close(held_writers.pop())
        assert manager._reap_cli()
        assert command.stdout_eof
        assert command.closed
    else:
        with pytest.raises(
            ManagerAdapterError,
            match="kernel-mounted" if boundary == "kernel-conflict" else "unit-collision",
        ):
            prep._reserve_manager(timeout=3)
        assert len(launched) == (0 if boundary == "kernel-conflict" else 2)
    assert prep._manager_reservation._facts is None
    error = OrdinaryMountPreparationError if boundary == "stop-on-recheck" else ManagerAdapterError
    with pytest.raises(error), prep.borrow():
        pytest.fail("unverified manager attempt unexpectedly lent child inputs")
