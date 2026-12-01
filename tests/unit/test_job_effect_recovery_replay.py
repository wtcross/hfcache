"""Lost SQL results with a real selected writer, original pidfds and retained OFD ranges."""

import os
import socket
import subprocess
import sys
import threading
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache.archive_scope import ArchiveScopeOwner
from hfcache.archive_scope_locks import repository_range
from hfcache.authority_fencing import AuthorityMaintenanceGuard
from hfcache.job_capacity import read_allocation
from hfcache.job_controller import JobController
from hfcache.job_effect_recovery import PhysicalRecovery, RecoveryRecord
from hfcache.job_process import PeerProcess
from hfcache.job_protocol import JobProtocolError
from hfcache.job_target_recovery import RemoteInspection, WorkerUnitPin
from hfcache.read_database import ReadIndex, ReadIndexError, Statement
from tests.fixtures.authority_import_process import bootstrap, settings
from tests.fixtures.storage_examples import SQLiteIndex
from tests.unit.test_archive_scope import _REPO, _checked, _contender, _reserve
from tests.unit.test_database_authority_fencing import IDENTITY, interlocks, qualification
from tests.unit.test_job_attempt_schema import LATER, _digest, _id, _stop_proof
from tests.unit.test_job_capacity import _DIGEST, _allocate, _request, _scope
from tests.unit.test_job_schema import _json
from tests.unit.test_scoped_job_schema import _admitted, _handover, _started

if TYPE_CHECKING:
    from hfcache.job_process import StoppedOwnerProof
    from hfcache.job_target_recovery import GrantWitness, ObservedRecoveryOrigin


@contextmanager
def _peer(path, instance_id):
    code = "import socket,sys; s=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1]); s.recv(1)"
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(path))
        listener.listen(1)
        listener.settimeout(5)
        with subprocess.Popen(
            [sys.executable, "-ISBc", code, str(path)], start_new_session=True
        ) as child:
            try:
                with (
                    listener.accept()[0] as connection,
                    PeerProcess.from_socket(
                        connection, instance_id=instance_id, expected_uid=os.getuid()
                    ) as peer,
                ):
                    yield connection, peer, child
            finally:
                if child.poll() is None:
                    child.kill()


def _setup(root):
    _, jobs = _admitted(root)
    db = SQLiteIndex(root / "database/read-index.sqlite").connection
    try:
        _handover(db)
        row = _allocate(db, jobs[0], 2, _request())
        scope = _scope(db, row)
        _started(db, row)
        db.execute("UPDATE job_attempts SET state='uncertain',state_version=state_version+1")
        stop = _stop_proof(db, row)
    finally:
        db.close()
    evidence = _json(
        {
            "effect_stop_digest": "6" * 64,
            "plan_digest": _DIGEST,
            "capacity_pins": {},
            "capacity_leaves": {},
            "stopped_target_grant": {"sha256": "7" * 64},
        }
    )
    fence = _json(
        {
            "worker": {"instance_id": scope.worker_incarnation_id},
            "qualification": "deployment",
            "descendants_stopped": True,
        }
    )
    record = RecoveryRecord(
        _id(999),
        scope.job_id,
        scope.attempt_id,
        row["controller_incarnation_id"],
        "retry_ready",
        stop["proof_digest"],
        _digest(fence),
        fence,
        _digest(evidence),
        evidence,
        LATER,
    )
    return scope, record


def _pin(folder, worker):
    folder.mkdir()
    pin = object.__new__(WorkerUnitPin)
    pin.fd = os.open(folder, os.O_PATH | os.O_DIRECTORY)
    info = os.fstat(pin.fd)
    pin.origin = cast(
        "ObservedRecoveryOrigin",
        SimpleNamespace(
            worker=worker.identity,
            worker_cgroup=str(folder),
            worker_cgroup_device=info.st_dev,
            worker_cgroup_inode=info.st_ino,
        ),
    )
    folder.rmdir()
    return pin


@pytest.mark.parametrize("cut", ["decision", "retirement"])
def test_original_join_settles_only_exact_commits(tmp_path, monkeypatch, cut):  # noqa: PLR0915
    scope, record = _setup(tmp_path)
    factory = AuthorityMaintenanceGuard(interlocks(tmp_path), (), qualify=qualification)
    with factory.hold("scope_enter", IDENTITY) as guard:
        owner = ArchiveScopeOwner.acquire(
            guard, execution_id=scope.execution_id, check_drained=_checked
        )
    grant = _reserve(owner, scope=scope)
    grant.issue()
    config = bootstrap(tmp_path)
    with (
        ReadIndex(
            settings(tmp_path),
            archive_root=config.storage.archive_root,
            archive_id=config.storage.archive_id,
            require_existing=True,
        ) as index,
        factory.with_archive(owner.transition_interlock()).hold(
            "target_recovery", IDENTITY
        ) as live,
        _peer(tmp_path / "w", scope.worker_incarnation_id) as (worker_channel, worker, child),
        _peer(tmp_path / "o", _id(7)) as (channel, observer, process),
    ):
        worker_channel.shutdown(socket.SHUT_RDWR)
        assert child.wait(5) == 0
        assert worker.original_group_exited()
        unit = _pin(tmp_path / "retired", worker)
        # Model only the external systemd/Root registration; both local process births,
        # original exit and local range/SQL custody are exercised by the product.
        group = tmp_path / "observer"
        group.mkdir()
        (group / "cgroup.events").write_text("populated 0\n")
        stat = group.stat()
        witness = cast(
            "GrantWitness",
            SimpleNamespace(
                observer=lambda _: None,
                observer_group=group,
                worker=worker.identity,
                grant=SimpleNamespace(
                    attempt_id=scope.attempt_id,
                    observer_cgroup_device=stat.st_dev,
                    observer_cgroup_inode=stat.st_ino,
                ),
            ),
        )
        remote = RemoteInspection(channel, observer, witness, live, owner.revalidate)
        db = object.__new__(JobController)
        db.index = index
        db.controller_incarnation_id = record.controller_incarnation_id
        db._mutex = threading.RLock()
        db._has_capacity_schema = True
        db._effects = None
        db._reservations = {scope.attempt_id: grant}
        db._peers = {scope.attempt_id: worker}
        db._origin_pins = {scope.attempt_id: unit}
        monkeypatch.setattr(db, "target_registration_current", lambda: True)
        allocation = read_allocation(index, scope.attempt_id)
        assert allocation is not None
        recovery = PhysicalRecovery(db, grant, remote, worker, unit, allocation, record, "6" * 64)
        submit = db._write
        query = db._query
        failures = []
        writes = []

        def lost(stage):
            failures.append(stage)
            message = "owned delivery cut"
            raise ReadIndexError.single(message, code="HFAPI023")

        def write(units):
            stage = "retirement" if "job_capacity_retirements" in units[0].sql else "decision"
            writes.append(stage)
            if not failures and stage == cut == "retirement":
                lost("retirement_before")
            rows = submit(units)
            if stage == cut and stage not in failures:
                lost(stage)
            return rows

        def read(sql, args=()):
            if (
                cut == "decision"
                and "reader" not in failures
                and "r.*" in sql
                and remote.effect_observer_joined
            ):
                lost("reader")
            return query(sql, args)

        monkeypatch.setattr(db, "_write", write)
        monkeypatch.setattr(db, "_query", read)
        units = (
            Statement(
                "INSERT INTO job_recovery_records VALUES(?,?,?,?,?,?,?,?,?,?,?)", tuple(record)
            ),
            Statement(
                "UPDATE job_attempts SET state='stopped',state_version=state_version+1 "
                "WHERE attempt_id=?",
                (scope.attempt_id,),
            ),
            Statement(
                "SELECT disposition FROM job_recovery_records WHERE recovery_id=?",
                (record.recovery_id,),
            ),
        )
        lock = owner.transition_interlock().path
        offset = repository_range(scope.target, _REPO)
        try:
            with remote.effect_observer(required=True):
                remote.challenge = _id(700)
                remote._stopped_scope = scope
                remote._stopped_members = (
                    cast("StoppedOwnerProof", SimpleNamespace(worker=worker.identity)),
                )
                remote.recovery = recovery
                assert recovery.commit(units)
                assert _contender(lock, offset) == 73
                assert not allocation.released
                with pytest.raises(JobProtocolError):
                    recovery.retire()
                # A different candidate, scope grant, or missing original peer cannot settle it.
                for different in (
                    replace(recovery, record=record._replace(recovery_id=_id(800))),
                    replace(recovery, record=record._replace(proof_json="{}")),
                ):
                    remote.recovery = different
                    with pytest.raises(JobProtocolError):
                        different.committed()
                remote.recovery = recovery
                substitute = RemoteInspection(channel, observer, witness, live, owner.revalidate)
                with pytest.raises(JobProtocolError):
                    replace(recovery, observer=substitute).committed()
                db._peers.pop(scope.attempt_id)
                with pytest.raises(JobProtocolError):
                    recovery.committed()
                db._peers[scope.attempt_id] = worker
                assert _contender(lock, offset) == 73
                if cut == "decision":
                    raise EOFError  # noqa: TRY301 - drop only the original wire reply
        except EOFError:
            assert cut == "decision"
        assert process.wait(5) == 0
        assert not remote.effect_observer_joined
        assert not db._reservations
        assert _contender(lock, offset) == 0
        assert query("SELECT * FROM job_recovery_records") == (record,)
        assert query("SELECT count(*) FROM job_capacity_retirements") == ((1,),)
        assert writes == ["decision", "retirement"] + (
            ["retirement"] if cut == "retirement" else []
        )
        assert failures == (
            ["decision", "reader"] if cut == "decision" else ["retirement_before", "retirement"]
        )
        final = read_allocation(index, scope.attempt_id)
        assert final is not None
        assert final.released
        assert final.revision == allocation.revision + 1
    with factory.with_archive(owner.transition_interlock()).hold("scope_leave", IDENTITY) as guard:
        owner.fallback(guard, check_drained=_checked)
        owner.close(guard, check_drained=_checked)
