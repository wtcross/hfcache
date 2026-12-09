"""Schema21 physical admission races, stale samples and fairness on real SQLite owners."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from shutil import copyfile
from threading import Barrier
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID

import pytest

from hfcache import authority_import, database_backup, read_database
from hfcache.job_capacity import (
    CapacityRequest,
    CapacitySample,
    ResourceBudget,
    allocation_reason,
    allocation_units,
    arm_leaf_units,
    confirm_leaf_units,
    confirm_pin_units,
    fair_candidates_sql,
    fair_visit,
    fair_visit_units,
    join_leaf_units,
    prepared_units,
    read_allocation,
    read_leaves,
    read_pins,
    read_plan,
    read_prepared,
    release_units,
    resize_units,
    retirement_units,
)
from hfcache.job_capacity_schema import capacity_schema_current
from hfcache.job_controller import JobController
from hfcache.job_effect_protocol import EffectPreparationReceipt
from hfcache.job_effect_recovery import physical_inspection
from hfcache.job_identity import JobCommand
from hfcache.job_models import TargetVerificationSubmission
from hfcache.job_protocol import JobProtocolError, TargetAttemptScope, canonical_bytes
from hfcache.job_slot_status import SlotLookup, _allocation_status
from hfcache.job_state import JobLimits, JobState
from hfcache.job_target import AttemptTarget
from hfcache.library_state import LibraryState
from hfcache.read_database import ReadIndex, ReadIndexConstraintError
from hfcache.storage_models import RegisterStorageTarget
from hfcache.storage_state import TargetState
from tests.fixtures import examples
from tests.fixtures.authority_import_process import ADMIN, bootstrap, settings
from tests.fixtures.storage_examples import SQLiteIndex
from tests.unit.test_job_attempt_schema import (
    LATER,
    _digest,
    _id,
    _incarnation,
    _insert,
    _stop_proof,
)
from tests.unit.test_job_schema import _json
from tests.unit.test_job_state import WRITER
from tests.unit.test_scoped_job_schema import _admitted, _begin, _handover, _started
from tests.unit.test_storage_database_restore import _hold_restore, policy, selection, snapshot

_BUDGET = ResourceBudget(2, 2, 2)
_DIGEST = "d" * 64


def _request(revision=0, needed=70, free=110, *, transfers=1, hashes=1):
    return CapacityRequest(
        CapacitySample(revision, free, 10), needed, transfers, hashes, _BUDGET, _DIGEST
    )


def _verify(jobs, target_id, number):
    return jobs.admit(
        JobCommand.VERIFY,
        TargetVerificationSubmission(
            schema_version=2,
            namespace="jobs-v2",
            mode="revision",
            target_id=target_id,
            revision=f"model:capacity/repo@{examples.SHA}",
            publication_id=f"{number:032x}",
        ),
        WRITER,
        f"quota-{number}",
        target_execution_available=lambda _: True,
    ).job.job_id


@pytest.fixture(scope="module")
def native(tmp_path_factory):
    root = tmp_path_factory.mktemp("native")
    config = bootstrap(root)
    original = policy(root)
    bindings = list(original.bindings)
    for name, domain in (("uncertain", "unknown"), ("separate", "other-quota")):
        bindings.append(
            bindings[1].model_copy(
                update={
                    "binding_id": name,
                    "name": name,
                    "nfs": bindings[1].nfs.model_copy(update={"export": "/" + name}),
                    "capacity_domain": domain,
                }
            )
        )
    approved = original.model_copy(update={"bindings": tuple(bindings)})
    _, initial = _admitted(root, provider_policy=approved)
    added = []
    with ReadIndex(
        settings(root),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        jobs = JobState(LibraryState(index, config))
        targets = TargetState(index, config, approved)
        for number, name in enumerate(("second", "uncertain", "separate"), 1):
            other = targets.create(
                RegisterStorageTarget(
                    name=name, binding_id=name, expected_archive_id=str(UUID(int=number))
                ),
                ADMIN,
            )
            added.append(_verify(jobs, other.target_id, number))
    return root, initial, added


@pytest.fixture
def owner(native, tmp_path):
    root, initial, added = native
    database = tmp_path / "native.sqlite"
    copyfile(root / "database/read-index.sqlite", database)
    result = SQLiteIndex(database)
    try:
        _handover(result.connection)
        yield result, database, initial, added
    finally:
        result.connection.close()


def _scope(db, row):
    grant = db.execute(
        "SELECT spec_version,snapshot_digest FROM job_scoped_grants WHERE attempt_id=?",
        (row["attempt_id"],),
    ).fetchone()
    anchor = db.execute("SELECT archive_id FROM controller").fetchone()[0]
    return TargetAttemptScope(
        controller_id=row["controller_id"],
        execution_id=row["execution_id"],
        target_id="default",
        archive_id=anchor,
        job_id=row["job_id"],
        attempt_id=row["attempt_id"],
        worker_incarnation_id=row["worker_incarnation_id"],
        epoch=row["epoch"],
        target=AttemptTarget(
            target_id=row["target_id"],
            archive_id=row["archive_id"],
            spec_version=grant[0],
            snapshot_digest=grant[1],
        ),
    )


def _allocation(index, attempt_id):
    result = read_allocation(index, attempt_id)
    assert result is not None
    return result


def _allocation_statements(db, job, row, request, enrollment=None):
    command, digest, epoch = row["command"], row["specification_digest"], row["epoch"]
    proposal = _json(
        {
            **({"publication_enrollment": enrollment} if enrollment is not None else {}),
            "phase": "transfer" if command == "sync" else "verify",
            "intent_digest": digest,
            "plan_digest": request.plan_digest,
            "commit_sha": examples.SHA,
            "transaction_id": _id(1000 + epoch) if command == "sync" else None,
            "publication_id": None
            if command == "sync"
            else db.execute(
                "SELECT specification->>'$.request.publication_id' FROM job_specifications "
                "WHERE job_id=?",
                (job,),
            ).fetchone()[0],
            "manifest_sha256": "e" * 64 if command == "verify" else None,
            "workspace_bytes": 0,
            "download_bytes": 0,
            "staging_bytes": 0,
            "margin_bytes": request.remaining_bytes,
            "reserve_bytes": request.sample.reserve_bytes,
            "total_bytes": 10000,
            "allocation_unit": 1,
            "root_device": 123,
            "root_inode": 567,
            "free_bytes": request.sample.free_bytes,
            "file_slots": request.transfers,
            "hash_slots": request.hashes,
            "capacity_revision": request.sample.revision,
        }
    )
    return allocation_units(row["attempt_id"], request, proposal_json=proposal)


def _allocate(db, job, worker, request, *, enrollment=None):
    def proposed(row):
        return _allocation_statements(db, job, row, request, enrollment)

    with db:
        db.execute("BEGIN IMMEDIATE")
        return _begin(db, job, worker, allocation=proposed if request else None)


@pytest.mark.parametrize("enrollment", [None, "a" * 64])
def test_reopen_preserves_original_transfer_enrollment(owner, enrollment):
    adapter, path, jobs, _ = owner
    row = _allocate(adapter.connection, jobs[0], 2, _request(), enrollment=enrollment)
    attempt = row["attempt_id"]
    reopened = SQLiteIndex(path)
    with closing(reopened.connection) as db:
        raw = read_plan(reopened.index, attempt)
        assert raw is not None
        assert ("publication_enrollment" in json.loads(raw)) == (enrollment is not None)
        assert db.execute(
            "SELECT proposal_sha256 FROM job_capacity_allocations WHERE attempt_id=?", (attempt,)
        ).fetchone() == (_digest(raw),)
        inspection = physical_inspection(reopened.index, attempt)
        assert inspection is not None
        assert inspection.proposal.publication_enrollment == enrollment
        assert canonical_bytes(inspection.proposal) == raw.encode()
        assert not inspection.authorized
        assert capacity_schema_current(db, len(read_database.MIGRATIONS))


@pytest.mark.parametrize(
    "defect", ["verify", "null", "uppercase", "short", "unknown", "missing", "duplicate"]
)
def test_invalid_publication_proposal_rolls_back_the_unsealed_claim(owner, defect):
    adapter, _, jobs, _ = owner
    db = adapter.connection
    job = jobs[1 if defect == "verify" else 0]
    worker = 4 if defect == "verify" else 2
    request = _request(transfers=0 if defect == "verify" else 1)

    def changed(row):
        (statement,) = _allocation_statements(db, job, row, request)
        attempt, original, _, *resources = statement.parameters
        assert isinstance(attempt, str)
        assert isinstance(original, str)
        value = json.loads(original)
        value["publication_enrollment"] = {"null": None, "uppercase": "A" * 64, "short": "d"}.get(
            defect, "d" * 64
        )
        if defect == "missing":
            del value["root_device"]
        elif defect == "unknown":
            value["unknown"] = 1
        raw = _json(value)
        if defect == "duplicate":
            raw = raw[:-1] + ',"publication_enrollment":"' + "d" * 64 + '"}'
        with pytest.raises(ValueError, match="exact canonical closed document"):
            allocation_units(attempt, request, proposal_json=raw)
        return (replace(statement, parameters=(attempt, raw, _digest(raw), *resources)),)

    def claim():
        with db:
            db.execute("BEGIN IMMEDIATE")
            _begin(db, job, worker, allocation=changed)

    with pytest.raises(sqlite3.IntegrityError, match="effect proposal differs from frozen intent"):
        claim()
    assert db.execute("SELECT count(*) FROM job_attempts WHERE job_id=?", (job,)).fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM job_capacity_allocations").fetchone() == (0,)
    assert db.execute("SELECT revision FROM capacity_clock").fetchone() == (0,)


def test_real_concurrent_alias_admissions_charge_one_pool(owner):
    adapter, path, old, other = owner
    barrier = Barrier(2)
    for job in (old[0], other[0]):
        assert allocation_reason(adapter.index, job, _request()) is None

    def contend(pair):
        job, worker = pair
        with closing(sqlite3.connect(path, timeout=5)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA recursive_triggers=ON")
            barrier.wait(timeout=5)
            try:
                return _allocate(db, job, worker, _request(transfers=int(worker == 2)))
            except sqlite3.IntegrityError as error:
                if "capacity admission refused" not in str(error):
                    raise
                return None

    with ThreadPoolExecutor(max_workers=2) as callers:
        verdicts = list(callers.map(contend, ((old[0], 2), (other[0], 4))))
    winners = [result for result in verdicts if result]
    assert len(winners) == 1
    winner = winners[0]
    loser = old[0] if winner["job_id"] == other[0] else other[0]
    # A higher available-space measurement on an alias cannot enlarge a tighter quota.
    assert allocation_reason(adapter.index, loser, _request(1, 31, 5000)) == "capacity_wait"
    assert allocation_reason(adapter.index, loser, _request(1, 30, 5000)) is None
    assert allocation_reason(adapter.index, other[1], _request(1, 0)) == "capacity_unknown"
    assert allocation_reason(adapter.index, other[2], _request(1, 100)) is None
    assert (
        allocation_reason(adapter.index, other[2], replace(_request(1), budget=ResourceBudget()))
        == "resource_wait"
    )
    assert allocation_reason(adapter.index, other[2], _request(1, 0, hashes=2)) == "resource_wait"
    assert (
        allocation_reason(adapter.index, other[2], _request(1, 0, transfers=3)) == "resource_wait"
    )
    assert capacity_schema_current(adapter.connection, len(read_database.MIGRATIONS))


def _slot_lookup(db, row):
    identifier = row["attempt_id"]
    controller = Mock(spec=JobController)
    controller.controller_incarnation_id = row["controller_incarnation_id"]
    controller._query.side_effect = lambda sql, parameters=(): tuple(db.execute(sql, parameters))
    controller._attempt.side_effect = lambda attempt: row if attempt == identifier else None
    controller._worker_identity.side_effect = lambda attempt: JobController._worker_identity(
        controller, attempt
    )
    worker = controller._worker_identity(row)
    request = SlotLookup(
        action="observe_slot_retirement",
        execution_id=row["execution_id"],
        worker=worker,
        enrollment_sha256="c" * 64,
        challenge="b" * 32,
    )
    held = {identifier: SimpleNamespace(unit="original.service")}
    controller._reservations = held.copy()
    controller._origin_pins = held.copy()
    controller._peers = held.copy()
    dispatcher = cast("Any", SimpleNamespace(active=held.copy()))
    controller.recovery_origin.return_value = SimpleNamespace(
        worker=worker, worker_cgroup="original.service"
    )
    controller._control.side_effect = lambda: JobController._control(controller)
    controller._handover_held.side_effect = lambda: db.execute(
        "SELECT held FROM archive_handover_hold"
    ).fetchone()[0]

    def lookup(query=request):
        reply, target = _allocation_status(controller, dispatcher, query)
        assert target.target_id == row["target_id"]
        assert reply.request_digest == query.digest
        return reply

    for other in (
        {"worker": worker.model_copy(update={"instance_id": _id(2)})},
        {"execution_id": _id(333)},
    ):
        with pytest.raises(JobProtocolError):
            lookup(request.model_copy(update=other))
    return lookup, [
        controller._reservations,
        controller._origin_pins,
        dispatcher.active,
        controller._peers,
    ]


def test_resize_pin_restart_and_uncertain_owner(owner):  # noqa: PLR0915 - original lifetime through recovery
    adapter, path, old, other = owner
    db = adapter.connection
    _incarnation(db, 8, "writer", session_id=1008, process_group=1008)
    db.commit()
    winner = _allocate(db, old[0], 8, _request())
    lookup, owners = _slot_lookup(db, winner)
    assert lookup().state == "observe"
    assert not lookup().dispatch
    scope = _scope(db, winner)
    assert _allocation(adapter.index, scope.attempt_id).plan_digest == _DIGEST
    confirm = confirm_pin_units(scope, _DIGEST, "transfer", "1" * 32)
    assert adapter.index.submit(confirm).result() == (("1" * 32,),)
    assert adapter.index.submit(confirm).result() == (("1" * 32,),)
    for phase, challenge, capability, digest in (
        ("transfer", "2" * 32, scope, _DIGEST),
        ("verify", "3" * 32, scope, _DIGEST),
        ("hash", "4" * 32, scope.model_copy(update={"epoch": scope.epoch + 1}), _DIGEST),
        ("hash", "5" * 32, scope, "a" * 64),
    ):
        with pytest.raises(ReadIndexConstraintError):
            adapter.index.submit(confirm_pin_units(capability, digest, phase, challenge)).result()
    # Shrink after 40 verified bytes were written; the pre-write sample never admits another claim.
    resize = resize_units(
        scope, expected_revision=1, sample=CapacitySample(1, 70, 10), remaining_bytes=30
    )
    assert adapter.index.submit(resize).result() == ((2,),)
    assert adapter.index.submit(resize).result() == ((2,),)
    assert allocation_reason(adapter.index, other[0], _request(1, 60)) == "capacity_changed"
    assert allocation_reason(adapter.index, other[0], _request(2, 31, 70)) == "capacity_wait"
    assert allocation_reason(adapter.index, other[0], _request(2, 30, 70)) is None
    with pytest.raises(ReadIndexConstraintError):
        adapter.index.submit(
            resize_units(
                scope, expected_revision=2, sample=CapacitySample(2, 55, 10), remaining_bytes=46
            )
        ).result()
    assert _allocation(adapter.index, scope.attempt_id).remaining_bytes == 30
    with pytest.raises(ReadIndexConstraintError):
        adapter.index.submit(release_units(scope, expected_revision=2)).result()
    with db:
        _started(db, winner)
        db.execute("UPDATE job_attempts SET state='uncertain',state_version=state_version+1")
    for units in (confirm, resize):
        with pytest.raises(ReadIndexConstraintError):
            adapter.index.submit(units).result()
    reopened = SQLiteIndex(path)
    try:
        assert _allocation(reopened.index, scope.attempt_id).remaining_bytes == 30
        assert (
            allocation_reason(reopened.index, other[0], _request(2, 31, 70)) == "capacity_unknown"
        )
        stop = _stop_proof(reopened.connection, winner)
        pins = read_pins(reopened.index, scope.attempt_id)
        assert pins == {"transfer": "1" * 32}
        proof = _json(
            {
                "plan_digest": _DIGEST,
                "effect_stop_digest": "6" * 64,
                "capacity_pins": pins,
                "capacity_leaves": {},
                "stopped_target_grant": {"sha256": "7" * 64},
            }
        )
        fence = _json(
            {
                "worker": {"instance_id": winner["worker_incarnation_id"]},
                "qualification": "deployment",
                "descendants_stopped": True,
            }
        )
        controller = winner["controller_incarnation_id"]
        _insert(
            reopened.connection,
            "job_recovery_records",
            {
                "recovery_id": _id(999),
                "job_id": scope.job_id,
                "attempt_id": scope.attempt_id,
                "controller_incarnation_id": controller,
                "disposition": "retry_ready",
                "stop_proof_digest": stop["proof_digest"],
                "fencing_digest": _digest(fence),
                "fencing_json": fence,
                "proof_digest": _digest(proof),
                "proof_json": proof,
                "created_at": LATER,
            },
        )
        reopened.connection.execute(
            "UPDATE job_attempts SET state='stopped',state_version=state_version+1"
        )
        assert _allocation(reopened.index, scope.attempt_id).released is False
        assert lookup().state == "settling"
        assert lookup().retirement is None
        with pytest.raises(sqlite3.IntegrityError, match="drained selected owner"):
            reopened.connection.execute(
                "UPDATE archive_execution_mode SET mode='global',execution_id=NULL,"
                "controller_incarnation_id=NULL"
            )

        def retire(plan=_DIGEST, stop_digest="6" * 64, incarnation=controller, revision=2):
            return retirement_units(
                scope,
                expected_revision=revision,
                plan_digest=plan,
                effect_stop_digest=stop_digest,
                recovery_id=_id(999),
                controller_incarnation_id=incarnation,
            )

        for stale in (
            retire(plan="1" * 64),
            retire(stop_digest="2" * 64),
            retire(incarnation=_id(500)),
            retire(revision=1),
        ):
            with pytest.raises(ReadIndexConstraintError):
                reopened.index.submit(stale).result()
        receipt = retire()
        assert reopened.index.submit(receipt).result() == ((3,),)
        assert reopened.index.submit(receipt).result() == ((3,),)
        assert reopened.index.submit(release_units(scope, expected_revision=2)).result() == ((3,),)
        assert _allocation(reopened.index, scope.attempt_id).released
        assert lookup().state == "settling"
        assert not lookup().dispatch
        owners[0].clear()
        with pytest.raises(JobProtocolError):
            lookup()
        for retained in owners[1:]:
            retained.clear()
        ack = lookup()
        assert (ack.state, ack.retirement, ack.dispatch) == ("released", "6" * 64, True)
        with db:
            db.execute("UPDATE execution_control SET mode='paused'")
        assert not lookup().dispatch
        assert capacity_schema_current(reopened.connection, len(read_database.MIGRATIONS))
    finally:
        reopened.connection.close()


def test_unknown_control_only_and_unmeasured_predecessor_exclusion(owner):
    adapter, _, old, other = owner
    db = adapter.connection
    claimed = _allocate(db, other[1], 4, _request(0, 10, transfers=0))
    assert allocation_reason(adapter.index, other[2], _request(1, 10)) == "capacity_unknown"
    with pytest.raises(sqlite3.IntegrityError, match="control-only preparation conflicts"):
        _allocate(db, old[0], 2, None)
    assert _allocation(adapter.index, claimed["attempt_id"]).remaining_bytes == 10


def test_queue_rotation_beyond_original_page_and_stable_reasons(native, tmp_path):
    root, _, _ = native
    database = tmp_path / "queue.sqlite"
    copyfile(root / "database/read-index.sqlite", database)
    adapter = SQLiteIndex(database)
    with closing(adapter.connection) as db:
        jobs = JobState(
            LibraryState(adapter.index, bootstrap(root)),
            limits=JobLimits(max_pending=160, max_result_bytes=8192, max_event_bytes=4096),
        )
        expected = {_verify(jobs, "default", n) for n in range(10, 111)}
        sql = fair_candidates_sql(
            "SELECT job_id FROM jobs WHERE command='verify' AND job_id IN "
            "(SELECT job_id FROM job_specifications WHERE specification->>'$.request.revision'=?)"
        )
        params = (f"model:capacity/repo@{examples.SHA}", 100)
        first = db.execute(sql, params).fetchall()
        assert len(first) == 100
        for (job,) in first:
            fair_visit(adapter.index, job, "capacity_wait", request=_request(0, 30))
        second = db.execute(sql, params).fetchall()
        assert expected <= {x[0] for x in first + second}
        first_job = first[0][0]
        assert db.execute(
            "SELECT reason,needed,bypasses FROM job_capacity_waits WHERE job_id=?", (first_job,)
        ).fetchone() == ("capacity_wait", 30, 0)
        with db:
            db.execute("UPDATE job_capacity_waits SET bypasses=3 WHERE job_id=?", (first_job,))
        adapter.index.submit(fair_visit_units(first_job, None, keep_wait=True)).result()
        fair_visit(adapter.index, first_job, "capacity_wait", request=_request(0, 30))
        assert db.execute(
            "SELECT bypasses FROM job_capacity_waits WHERE job_id=?", (first_job,)
        ).fetchone() == (3,)


def test_preparation_requires_both_original_joined_leaves(owner):
    adapter, _, old, _ = owner
    db = adapter.connection
    parent = _incarnation(db, 8, "writer", session_id=1008, process_group=1008)
    parent = {
        key: parent[key]
        for key in ("uid", "pid", "boot_id", "start_ticks", "session_id", "process_group")
    } | {"instance_id": _id(8)}
    run = _allocate(db, old[0], 8, _request())
    scope = _scope(db, run)
    raw_plan = read_plan(adapter.index, scope.attempt_id)
    assert raw_plan is not None
    proposal = json.loads(raw_plan)
    parent_json = canonical_bytes(parent).decode()
    result = adapter.index.submit(confirm_pin_units(scope, _DIGEST, "transfer", "a" * 32)).result()
    assert result == (("a" * 32,),)
    joins = []
    for phase, i in (("hash", 2), ("transfer", 1), ("hash", 2)):
        child_pid = 2000 + i
        child_json = canonical_bytes(
            parent
            | {
                "pid": child_pid,
                "process_group": child_pid,
                "session_id": child_pid,
                "instance_id": _id(200 + i),
            }
        ).decode()
        challenge = _id(300 + i)
        arm = arm_leaf_units(scope, _DIGEST, phase, challenge, parent_json, child_json)
        if phase == "hash" and not joins:
            with pytest.raises(ReadIndexConstraintError):
                adapter.index.submit(arm).result()
            continue
        assert adapter.index.submit(arm).result() == ((challenge,),)
        confirm = confirm_leaf_units(scope, _DIGEST, phase, challenge)
        assert adapter.index.submit(confirm).result() == ((challenge,),)
        receipt_digest = f"{i:064x}"
        join = join_leaf_units(scope, _DIGEST, phase, challenge, receipt_digest)
        assert adapter.index.submit(join).result() == ((receipt_digest,),)
        assert adapter.index.submit(join).result() == ((receipt_digest,),)
        joins.append(receipt_digest)
    assert [leaf.state for leaf in read_leaves(adapter.index, scope.attempt_id)] == [
        "joined",
        "joined",
    ]
    receipt = EffectPreparationReceipt(
        scope=scope,
        intent_digest=run["specification_digest"],
        plan_digest=_DIGEST,
        phase="transfer",
        transaction_id=proposal["transaction_id"],
        publication_id=None,
        joins=tuple(joins),
        transferred_bytes=10,
        hashed_bytes=10,
        hashed_objects=1,
        findings_count=0,
        findings_digest="0" * 64,
        allocator_identity="1" * 64,
        domain_result_digest="2" * 64,
        verify_plan=None,
    )
    for bad in (
        receipt.model_copy(update={"joins": tuple(reversed(joins))}),
        receipt.model_copy(update={"transaction_id": _id(123456)}),
    ):
        with pytest.raises(ReadIndexConstraintError):
            adapter.index.submit(
                prepared_units(scope, _DIGEST, bad.digest, canonical_bytes(bad).decode())
            ).result()
    raw = canonical_bytes(receipt).decode()
    units = prepared_units(scope, _DIGEST, receipt.digest, raw)
    assert adapter.index.submit(units).result() == ((receipt.digest,),)
    assert adapter.index.submit(units).result() == ((receipt.digest,),)
    assert read_prepared(adapter.index, scope.attempt_id) == (receipt.digest, raw)
    assert _allocation(adapter.index, scope.attempt_id).released is False


def test_whole_image_restore_retains_ambiguous_original_allocation(tmp_path):
    data, old = _admitted(tmp_path)
    path = tmp_path / "database/read-index.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        _handover(db)
        run = _allocate(db, old[1], 4, _request(0, 33, transfers=0))
        with db:
            db.execute("UPDATE job_attempts SET state='uncertain',state_version=state_version+1")
        before = db.execute("SELECT * FROM job_capacity_allocations").fetchall()
    config = bootstrap(tmp_path)
    archive = tmp_path / "original-with-debt"
    with ReadIndex(
        settings(tmp_path),
        archive_root=config.storage.archive_root,
        archive_id=config.storage.archive_id,
        require_existing=True,
    ) as index:
        assert _allocation(index, run["attempt_id"]).remaining_bytes == 33
        snapshot(index, config, selection(data), archive)
    _hold_restore(data, archive)
    adapter = SQLiteIndex(path)
    with closing(adapter.connection) as db:
        assert db.execute("SELECT * FROM job_capacity_allocations").fetchall() == before
        assert db.execute("SELECT mode FROM execution_control").fetchone() == ("paused",)
        assert db.execute("SELECT count(*) FROM active_scoped_job_grants").fetchone() == (0,)
        assert allocation_reason(adapter.index, old[0], _request(1, 1)) == "capacity_unknown"
        assert capacity_schema_current(db, len(read_database.MIGRATIONS))


def test_feasible_older_demand_drains_its_pool_after_four_actual_bypasses(owner, native):
    adapter, _, old, other = owner
    root, _, _ = native
    db = adapter.connection
    jobs = JobState(LibraryState(adapter.index, bootstrap(root)))
    fifth = _verify(jobs, "default", 5000)
    budget = ResourceBudget(6, 6, 6)
    older = replace(_request(0, 90), budget=budget)
    fair_visit(adapter.index, old[0], "capacity_wait", request=older)
    for offset, job in enumerate((old[1], old[2], old[3], other[0])):
        worker = 10 + offset
        _incarnation(db, worker, "verifier")
        proposal = replace(_request(offset, 10, transfers=0), budget=budget)
        _allocate(db, job, worker, proposal)
    assert db.execute(
        "SELECT bypasses FROM job_capacity_waits WHERE job_id=?", (old[0],)
    ).fetchone() == (4,)
    current = replace(_request(4, 1, transfers=0), budget=budget)
    assert allocation_reason(adapter.index, fifth, current) == "capacity_wait"
    assert allocation_reason(adapter.index, other[2], current) is None
    for reason, sample in (
        ("resource_wait", None),
        ("capacity_changed", replace(older, remaining_bytes=7)),
        ("resource_wait", replace(older, sample=replace(older.sample, revision=4))),
    ):
        before = db.execute("SELECT turn FROM capacity_clock").fetchone()[0]
        fair_visit(adapter.index, old[0], reason, request=sample)
        assert db.execute("SELECT turn FROM capacity_clock").fetchone()[0] == before + 1
        assert db.execute(
            "SELECT reason,needed,bypasses FROM job_capacity_waits WHERE job_id=?", (old[0],)
        ).fetchone() == ("capacity_wait", 90, 4)
        assert allocation_reason(adapter.index, fifth, current) == "capacity_wait"
        assert allocation_reason(adapter.index, other[2], current) is None
    for new_estimate, expected in ((60, 60), (101, None)):
        fresh = replace(
            older, remaining_bytes=new_estimate, sample=replace(older.sample, revision=4)
        )
        fair_visit(adapter.index, old[0], "capacity_wait", request=fresh)
        assert db.execute(
            "SELECT reason,needed,bypasses FROM job_capacity_waits WHERE job_id=?", (old[0],)
        ).fetchone() == ("capacity_wait", expected, 0)
        assert allocation_reason(adapter.index, fifth, current) is None
    fair_visit(adapter.index, old[0], "target_unavailable")
    assert allocation_reason(adapter.index, fifth, current) is None


def test_schema20_live_grant_with_no_cost_fences_successor(tmp_path, monkeypatch):
    suffix = read_database.MIGRATIONS[20]
    prefix = read_database.MIGRATIONS[:20]
    with monkeypatch.context() as predecessor:
        for module in (read_database, authority_import, database_backup):
            predecessor.setattr(module, "MIGRATIONS", prefix)
        _, jobs = _admitted(tmp_path)
    adapter = SQLiteIndex(tmp_path / "database/read-index.sqlite")
    with closing(adapter.connection) as db:
        _handover(db)
        old = _allocate(db, jobs[0], 2, None)
        with db:
            db.execute("BEGIN IMMEDIATE")
            for sql in suffix.statements:
                db.execute(sql)
            db.execute("INSERT INTO read_index_schema VALUES(21,?)", (suffix.checksum,))
            db.execute("PRAGMA user_version=21")
        assert db.execute("SELECT count(*) FROM job_scoped_grants").fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM job_capacity_controls").fetchone() == (0,)
        assert read_allocation(adapter.index, old["attempt_id"]) is None
        assert allocation_reason(adapter.index, jobs[1], _request()) == "capacity_unknown"
        with pytest.raises(sqlite3.IntegrityError, match="capacity admission refused"):
            _allocate(db, jobs[1], 4, _request(transfers=0))
        assert capacity_schema_current(db, 21)


def test_schema21_allocation_survives_publication_proposal_upgrade(tmp_path, monkeypatch):
    prefix = read_database.MIGRATIONS[:21]
    with monkeypatch.context() as predecessor:
        for module in (read_database, authority_import, database_backup):
            predecessor.setattr(module, "MIGRATIONS", prefix)
        _, jobs = _admitted(tmp_path)
    adapter = SQLiteIndex(tmp_path / "database/read-index.sqlite")
    with closing(adapter.connection) as db:
        _handover(db)
        with pytest.raises(sqlite3.IntegrityError, match="effect proposal differs"):
            _allocate(db, jobs[0], 2, _request(needed=1), enrollment="a" * 64)
        assert db.execute("SELECT count(*) FROM job_attempts").fetchone() == (0,)
        verified = _allocate(db, jobs[1], 4, _request(needed=1, transfers=0))
        retained = db.execute("SELECT * FROM job_capacity_allocations").fetchone()
        assert retained is not None
        assert capacity_schema_current(db, 21)
        migration = read_database.MIGRATIONS[21]
        with db:
            db.execute("BEGIN IMMEDIATE")
            for sql in migration.statements:
                db.execute(sql)
            db.execute("INSERT INTO read_index_schema VALUES(22,?)", (migration.checksum,))
            db.execute("PRAGMA user_version=22")
        assert db.execute("SELECT * FROM job_capacity_allocations").fetchone() == retained
        assert _allocation(adapter.index, verified["attempt_id"]).remaining_bytes == 1
        enrolled = _allocate(db, jobs[0], 2, _request(1, needed=1), enrollment="b" * 64)
        inspection = physical_inspection(adapter.index, enrolled["attempt_id"])
        assert inspection is not None
        assert inspection.proposal.publication_enrollment == "b" * 64
        assert capacity_schema_current(db, 22)
        assert not capacity_schema_current(db, 21)
