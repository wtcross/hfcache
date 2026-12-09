"""Selected writer planning and admission can refuse a physical effect before creating a lease."""

import logging
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID

import pytest

from hfcache import job_effect_admission as admission
from hfcache import job_effect_enroll as enroll
from hfcache import job_effect_enrollment as enrolled
from hfcache.authority_fencing import AuthorityMaintenanceGuard, TransitionInterlock
from hfcache.identity import CommitSha
from hfcache.job_action_models import JobCancellationSubmission
from hfcache.job_capacity import ResourceBudget, allocation_reason, confirm_pin_units
from hfcache.job_controller import JobController
from hfcache.job_effect_enrollment import CheckedEffectSlot
from hfcache.job_effect_protocol import (
    EffectPlanningTicket,
    EffectProposal,
    EffectWait,
    WorkerEffectClaim,
    WorkerEffectDecline,
    WorkerEffectPlan,
)
from hfcache.job_effect_recovery import (
    PhysicalInspection,
    WorkspaceObservation,
    reconcile_scoped_preparation,
)
from hfcache.job_execution import ExecutionCheckpoint
from hfcache.job_ipc import JobClient, JobServer
from hfcache.job_models import TargetVerificationIntent
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import JobProtocolError, canonical_bytes
from hfcache.job_recovery import ArtifactDecision, RecoveryCheckpoint
from hfcache.job_scoped_peer import ScopedCustodianPeer
from hfcache.job_target import NativeTargetRegistration, PhysicalOwner, TargetExecutionFacts
from hfcache.job_target_state import frozen_job_policy
from hfcache.job_worker import JobWorker
from hfcache.server_config import JobConcurrencyConfig
from hfcache.storage import effective_reserve
from hfcache.storage_job_scope import admitted_job_storage_spec
from hfcache.storage_models import BoundStorageSpec, RegisterStorageTarget
from hfcache.storage_state import TargetState
from tests.fixtures.authority_import_process import ADMIN, bootstrap
from tests.fixtures.storage_examples import SQLiteIndex
from tests.unit.test_database_authority_fencing import IDENTITY, interlocks, qualification
from tests.unit.test_hub import MODEL, SHA, Entry, FakeApi
from tests.unit.test_hub import client as hub_client
from tests.unit.test_job_capacity import _allocate, _request, _scope, _verify
from tests.unit.test_job_controller import _worker
from tests.unit.test_job_state import WRITER
from tests.unit.test_scoped_controller import _selected_controller
from tests.unit.test_scoped_job_schema import _admitted, _handover, _started
from tests.unit.test_storage_database_restore import policy


def test_idle_slot_exits_on_dispatch_drain_without_polling_again(tmp_path, monkeypatch):
    client = JobClient(tmp_path / "controller.sock", role="writer", expected_uid=1)
    companion = tmp_path / "companion"
    companion.touch(mode=0o600)
    worker = JobWorker(bootstrap(tmp_path), client, Mock(), companion_path=companion)
    stop = threading.Event()
    polls = []

    def drained(bootstrap_path, target_socket):
        polls.append((bootstrap_path, target_socket))
        worker.drain()
        return False

    monkeypatch.setattr(worker, "run_effect_once", drained)
    monkeypatch.setattr(stop, "wait", lambda _: pytest.fail("polled after dispatch drain"))
    paths = tmp_path / "bootstrap", tmp_path / "target.sock"
    worker.run_effect_slot(stop, *paths, once=False)
    assert polls == [paths]
    assert client.lease is None


def test_ordinary_drain_finishes_only_confirmed_phase_of_original_attempt(tmp_path):
    _, jobs = _admitted(tmp_path)
    adapter = SQLiteIndex(tmp_path / "database/read-index.sqlite")
    db = adapter.connection
    try:
        _handover(db)
        request = _request()
        run = _allocate(db, jobs[0], 2, request)
        scope = _scope(db, run)
        controller = Mock(spec=JobController, index=adapter.index)
        controller._query.side_effect = adapter.query
        controller.controller_incarnation_id = adapter.query(
            "SELECT current_incarnation_id FROM execution_control"
        )[0][0]
        effects = admission.JobEffectDispatcher(controller, JobConcurrencyConfig())
        original = Mock(spec=admission.AdmittedEffect)
        original.request.proposal.phase = "transfer"
        original.capacity = request
        effects.active[scope.attempt_id] = original
        with db:
            _started(db, run)
            db.execute("UPDATE execution_control SET mode='draining'")
        assert not effects.may_finish_during_drain(scope.attempt_id)
        # The real dispatcher only grants a first pin while running.
        with db:
            db.execute("UPDATE execution_control SET mode='running'")
        adapter.index.submit(
            confirm_pin_units(scope, request.plan_digest, "transfer", "1" * 32)
        ).result()
        with db:
            db.execute("UPDATE execution_control SET mode='draining'")
        assert effects.may_finish_during_drain(scope.attempt_id)
        assert not effects.may_finish_during_drain("f" * 32)
        with db:
            db.execute("UPDATE archive_handover_hold SET held=1")
        assert not effects.may_finish_during_drain(scope.attempt_id)
    finally:
        db.close()


def test_separate_unit_must_belong_to_the_original_stable_supervisor(tmp_path, monkeypatch):
    owner = SimpleNamespace(
        process=SimpleNamespace(pid=11),
        invocation_id="a" * 32,
        cgroup_device=2,
        cgroup_inode=3,
        mount_namespace=4,
    )
    slot = SimpleNamespace(
        process=SimpleNamespace(pid=12),
        invocation_id="b" * 32,
        cgroup_device=2,
        cgroup_inode=7,
        mount_namespace=8,
    )
    receipt = SimpleNamespace(
        slot=slot, supervisor=owner, executor=owner, slot_number=1, separate_unit=True
    )
    paths = {11: tmp_path / "writer.service", 12: tmp_path / "writer-slot-1.service"}
    monkeypatch.setattr(enrolled, "cgroup_path", paths.__getitem__)
    opts = [b"--effect-slots", b"2", b"--effect-unit", b"supervisor"]
    command = [b"--effect-unit", b"writer-slot-1.service"]
    enrollment = cast("Any", receipt)
    enrolled._require_lineage(enrollment, 1, opts, command)
    for parent, supervisor, worker in [
        (11, opts, command),
        (1, opts[:2], command),
        (1, opts, []),
        (1, opts, [b"--effect-unit", b"writer-slot-0.service"]),
        (1, [b"--effect-slots", b"1", *opts[2:]], command),
    ]:
        with pytest.raises(JobProtocolError):
            enrolled._require_lineage(enrollment, parent, supervisor, worker)
    paths[12] = tmp_path / "another" / paths[12].name
    with pytest.raises(JobProtocolError):
        enrolled._require_lineage(enrollment, 1, opts, command)
    paths[12] = tmp_path / "writer-slot-1.service"
    for field in ("invocation_id", "mount_namespace", "cgroup_inode"):
        with monkeypatch.context() as changes:
            changes.setattr(slot, field, getattr(owner, field))
            with pytest.raises(JobProtocolError):
                enrolled._require_lineage(enrollment, 1, opts, command)
    receipt.separate_unit = False
    with pytest.raises(JobProtocolError):
        enrolled._require_lineage(enrollment, 1, opts, command)


def test_source_holder_binds_exact_system_unit_and_stock_broker_child(tmp_path, monkeypatch):
    holder = observed_process_identity("a" * 32).model_copy(update={"uid": 0})
    path = Path("/sys/fs/cgroup/system.slice/hfcache-storage-provider-test-ab1234567890.service")
    manager = {
        "MainPID": str(holder.pid),
        "InvocationID": holder.instance_id,
        "Id": path.name,
        "ControlGroup": "/system.slice/" + path.name,
        "Delegate": "no",
        "KillMode": "control-group",
    }
    cohort = path.parents[1] / "jobs.slice"
    actual = path
    checks = []
    members = str(holder.pid).encode()
    monkeypatch.setattr(enroll, "cgroup_path", lambda _pid: actual)
    monkeypatch.setattr(enroll, "_read_proc", lambda _: members)
    monkeypatch.setattr(enroll, "observed_process_identity", lambda *_: holder)

    def checked(group):
        checks.append(group)
        return tmp_path.stat()

    monkeypatch.setattr(enroll, "nondelegated_group", checked)
    identity = (tmp_path.stat().st_dev, tmp_path.stat().st_ino)
    assert enroll._source_cgroup(manager, holder, cohort) == identity
    actual = path / "broker"
    assert enroll._source_cgroup(manager, holder, cohort) == identity
    assert checks[-2:] == [path, actual]
    for wrong in (path / "worker", path / "broker" / "broker", cohort / path.name):
        actual = wrong
        with pytest.raises(JobProtocolError):
            enroll._source_cgroup(manager, holder, cohort)
    actual = path / "broker"
    with pytest.raises(JobProtocolError):
        enroll._source_cgroup(manager, holder, actual)
    with pytest.raises(JobProtocolError):
        enroll._source_cgroup(manager | {"Delegate": "yes"}, holder, cohort)
    members += b" 1"
    with pytest.raises(JobProtocolError):
        enroll._source_cgroup(manager, holder, cohort)


def _fixture_storage(index, job_id):
    spec = admitted_job_storage_spec(index, job_id)
    assert isinstance(spec, BoundStorageSpec)
    return TargetExecutionFacts(
        spec=spec,
        policy=frozen_job_policy(index, spec),
        owners=(
            PhysicalOwner(
                target_id=spec.target_id,
                archive_id=spec.archive_id,
                endpoint="fixture",
                filesystem_id="0x11",
                root_inode=9,
            ),
        ),
    )


def _no_free_space_claim(next_ticket: EffectPlanningTicket, request: WorkerEffectPlan):
    assert isinstance(next_ticket.intent, TargetVerificationIntent)
    source = next_ticket.intent.request
    policy_view = next_ticket.intent.policy
    total = 1024 * 1024
    floor = effective_reserve(
        total,
        minimum_gib=policy_view.minimum_free_space_gib,
        minimum_percent=policy_view.minimum_free_space_percent,
    )
    proposal = EffectProposal.model_validate(
        {
            "phase": "verify",
            "intent_digest": next_ticket.intent_digest,
            "plan_digest": "a" * 64,
            "commit_sha": source.revision[-40:],
            "publication_id": source.publication_id,
            "manifest_sha256": "c" * 64,
            "transaction_id": None,
            "workspace_bytes": 4096,
            "download_bytes": 0,
            "staging_bytes": 0,
            "margin_bytes": 0,
            "reserve_bytes": floor,
            "total_bytes": total,
            "allocation_unit": 4096,
            "root_device": 1,
            "root_inode": 9,
            "free_bytes": 0,
            "file_slots": 0,
            "hash_slots": 1,
            "capacity_revision": next_ticket.capacity_revision,
        }
    )
    return WorkerEffectClaim.model_validate(
        request.model_dump()
        | {
            "action": "claim_effect",
            "ticket_id": next_ticket.ticket_id,
            "proposal": proposal,
        }
    )


def _native_fixture(controller, tmp_path, approved, monkeypatch):
    # Unit and storage registration are separate installed-fixture checks. The
    # SQLite authority, ordering, claims, private peer pidfd and archive flock are real.
    native = controller.native_targets
    assert native is not None
    monkeypatch.setattr(native, "policy", approved, raising=False)
    monkeypatch.setattr(
        native,
        "private_view",
        lambda pid: Path(f"/proc/{pid}/ns/mnt").stat().st_ino,
        raising=False,
    )
    monkeypatch.setattr(controller, "_target_owner_current", lambda: True)
    monkeypatch.setattr(controller, "recovery_qualification", tmp_path / "unit")

    def checked_slot(_native, _qualification, _request, peer):
        peer.check()
        return CheckedEffectSlot(None, None)

    monkeypatch.setattr(admission, "check_effect_peer", checked_slot)
    return native


@pytest.fixture
def planning(tmp_path, monkeypatch):
    _admitted(tmp_path)
    folder = tmp_path / "native-interlocks"
    folder.mkdir()
    locks = interlocks(folder)
    archive = next(lock.path for lock in locks if lock.role == "archive")
    companion = next(lock.path for lock in locks if lock.role == "worker")
    approved = policy(tmp_path)
    with _selected_controller(tmp_path, archive, companion) as (_, controller):
        factory = AuthorityMaintenanceGuard(locks, (), qualify=qualification)
        controller.begin_scope_handover()
        with factory.hold("scope_enter", IDENTITY) as proof:
            controller.select_scope_mode("scoped", proof)
        try:
            controller.resume()
            native = _native_fixture(controller, tmp_path, approved, monkeypatch)
            planner = admission.JobEffectDispatcher(
                controller, JobConcurrencyConfig(max_workflows=1)
            )
            controller._effects = planner
            yield planner, controller, companion, native, approved
        finally:
            controller.begin_scope_handover()
            original = controller.scope_interlock()
            assert original is not None
            with factory.with_archive(original).hold("scope_leave", IDENTITY) as proof:
                controller.select_scope_mode("global", proof)


def _plan_request(controller, peer, native, approved):
    assert controller._scope_owner is not None
    return WorkerEffectPlan(
        schema_version=4,
        action="plan_effect",
        role="verifier",
        worker=peer.identity,
        binding=controller.binding,
        owner=controller._scope_owner.identity,
        target_profile=NativeTargetRegistration(
            policy_digest=approved.digest,
            selection_digest=IDENTITY,
            mount_namespace=native.private_view(peer.identity.pid),
        ),
    )


@pytest.mark.parametrize(
    ("authorized", "requested"), [("a" * 64, None), (None, "b" * 64), ("a" * 64, "b" * 64)]
)
def test_publication_request_must_match_the_original_enrollment(
    planning, monkeypatch, authorized, requested
):
    planner, controller, companion, native, approved = planning
    with _worker(companion) as (_, peer):
        original = _plan_request(controller, peer, native, approved)
        assert "publication_enrollment" not in original.model_dump(mode="json")
        # The peer check models the already-qualified Root record in this SQL fixture.
        request = WorkerEffectPlan.model_validate(
            {**original.model_dump(), "role": "writer", "publication_enrollment": requested}
        )
        monkeypatch.setattr(
            admission, "check_effect_peer", lambda *_args: CheckedEffectSlot(authorized, None)
        )
        with pytest.raises(JobProtocolError):
            planner.plan_effect(request, peer)
        assert not planner.tickets
        assert not controller._attempts()


def test_ticket_fairness_pressure_and_stale_delivery_do_not_create_an_attempt(
    planning, monkeypatch
):
    planner, controller, companion, native, approved = planning
    with _worker(companion) as (_, peer):
        request = _plan_request(controller, peer, native, approved)
        unavailable = planner.plan_effect(request, peer)
        assert isinstance(unavailable, EffectWait)
        assert unavailable.reason == "target_unavailable"
        monkeypatch.setattr(admission, "read_target_execution_facts", _fixture_storage)
        first = planner.plan_effect(request, peer)
        assert isinstance(first, EffectPlanningTicket)
        assert planner.plan_effect(request, peer) == first
        decline = WorkerEffectDecline.model_validate(
            request.model_dump()
            | {
                "action": "decline_effect",
                "ticket_id": first.ticket_id,
                "reason": "capacity_unknown",
            }
        )
        assert planner.decline_effect(decline, peer).reason == "capacity_unknown"
        next_ticket = planner.plan_effect(request, peer)
        assert isinstance(next_ticket, EffectPlanningTicket)
        assert next_ticket.job_id != first.job_id
        with pytest.raises(JobProtocolError):
            planner.decline_effect(decline, peer)
        claim = _no_free_space_claim(next_ticket, request)
        monkeypatch.setattr(planner, "_validation", lambda _ticket: "b" * 32)
        wait = planner.claim_effect(claim, peer)
        assert isinstance(wait, EffectWait)
        assert wait.reason == "capacity_wait"
        assert not controller._attempts()
        assert controller._query("SELECT count(*) FROM job_capacity_allocations") == ((0,),)
        with pytest.raises(JobProtocolError):
            planner.claim_effect(claim, peer)


def test_planner_refresh_crosses_the_original_worker_socket(planning, monkeypatch, caplog):
    from hfcache.native_issuer_fixture import effect_refusal_observer  # noqa: PLC0415

    logger = logging.getLogger("hfcache.native_issuer_fixture")
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "propagate", False)
    planner, controller, _, native, approved = planning
    monkeypatch.setattr(admission, "read_target_execution_facts", _fixture_storage)
    owner = controller._scope_owner
    assert owner is not None
    profile = NativeTargetRegistration(
        policy_digest=approved.digest,
        selection_digest=IDENTITY,
        mount_namespace=native.private_view(os.getpid()),
    )
    original_plan = planner.plan_effect

    def reply(request, peer):
        if request.expected_ticket_id == "f" * 32:
            # Even a faulty handler returning a well-formed, wrong ticket must be refused.
            return original_plan(request.model_copy(update={"expected_ticket_id": None}), peer)
        return original_plan(request, peer)

    monkeypatch.setattr(planner, "plan_effect", reply)
    with (
        tempfile.TemporaryDirectory(prefix="plan-wire-") as directory,
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener,
    ):
        path = Path(directory) / "job.sock"
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen(2)
        with JobServer(
            listener,
            path=path,
            role="verifier",
            expected_uid=os.geteuid(),
            binding=controller.binding,
            authority_digest=controller.authority_digest,
            handler=controller,
        ) as server:
            server.fixture_refusal_observer = effect_refusal_observer()
            result = subprocess.run(
                [sys.executable, "-m", "tests.fixtures.job_effect_planner", str(path)],
                input=canonical_bytes(
                    {
                        "owner": owner.identity.model_dump(mode="json"),
                        "target_profile": profile.model_dump(mode="json"),
                        "binding": controller.binding.model_dump(mode="json"),
                    }
                ),
                start_new_session=True,
                capture_output=True,
                timeout=60,
                check=False,
            )
            assert result.returncode == 0, result.stderr.decode()
            assert server.rejected_messages == 2
            (diagnostic,) = [
                r for r in caplog.records if r.getMessage() == "fixture.effect_refused"
            ]
            assert set(diagnostic.fields) == {"action", "peer_pid", "location", "thread"}
            assert diagnostic.fields["action"] == "plan_effect"
            assert diagnostic.fields["peer_pid"] > 0
            assert re.fullmatch(
                r"job_ipc\.py:[0-9]+/job_effect_protocol\.py:[0-9]+", diagnostic.fields["location"]
            )
            assert diagnostic.fields["thread"] > 0
            assert diagnostic.exc_info is None
        assert not planner.planning_jobs()
        assert not controller._attempts()


def test_exited_planner_frees_only_its_original_read_only_place(planning, monkeypatch):
    planner, controller, companion, native, approved = planning
    monkeypatch.setattr(admission, "read_target_execution_facts", _fixture_storage)
    with _worker(companion) as (original, peer):
        request = _plan_request(controller, peer, native, approved)
        pending = planner.plan_effect(request, peer)
        assert isinstance(pending, EffectPlanningTicket)
        with _worker(companion) as (_, replacement):
            retry = request.model_copy(update={"worker": replacement.identity})
            waiting = planner.plan_effect(retry, replacement)
            assert isinstance(waiting, EffectWait)
            assert waiting.reason == "resource_wait"
            assert not peer.original_exited()
            original.terminate()
            original.wait(timeout=10)
            assert peer.original_exited()
            offered = planner.plan_effect(retry, replacement)
            assert isinstance(offered, EffectPlanningTicket)
            assert offered.ticket_id != pending.ticket_id
            assert set(planner.tickets) == {replacement.identity.instance_id}
            assert not controller._attempts()


def test_original_slot_obligations_hold_a_replacement_seat(planning, monkeypatch):
    planner, controller, companion, native, approved = planning
    monkeypatch.setattr(admission, "read_target_execution_facts", _fixture_storage)
    unit = "/sys/fs/cgroup/fixture.slice/verifier-slot-0.service"
    monkeypatch.setattr(admission, "check_effect_peer", lambda *_: CheckedEffectSlot(None, unit))
    with _worker(companion) as (_, peer):
        request = _plan_request(controller, peer, native, approved)
        original = "1" * 32
        pin = SimpleNamespace(origin=SimpleNamespace(worker_cgroup=unit, worker=None))
        with monkeypatch.context() as unresolved:
            unresolved.setitem(controller._reservations, original, object())
            assert planner.plan_effect(request, peer).reason == "reconciliation"
            unresolved.setitem(controller._origin_pins, original, pin)
            assert planner.plan_effect(request, peer).reason == "reconciliation"
            pin.origin.worker_cgroup += ".different"
            ticket = planner.plan_effect(request, peer)
            assert isinstance(ticket, EffectPlanningTicket)
            pin.origin.worker_cgroup = unit
            assert (
                planner.claim_effect(_no_free_space_claim(ticket, request), peer).reason
                == "reconciliation"
            )
        assert planner.plan_effect(request, peer) == ticket


def test_retry_of_closed_private_transfer_requires_exact_original_evidence():
    proposal = EffectProposal(
        phase="transfer",
        intent_digest="a" * 64,
        plan_digest="b" * 64,
        commit_sha="c" * 40,
        publication_id=None,
        manifest_sha256=None,
        transaction_id="d" * 32,
        workspace_bytes=4096,
        download_bytes=4096,
        staging_bytes=4096,
        margin_bytes=4096,
        reserve_bytes=0,
        total_bytes=65536,
        free_bytes=65536,
        allocation_unit=4096,
        root_device=1,
        root_inode=2,
        file_slots=1,
        hash_slots=1,
        capacity_revision=1,
    )
    effect = PhysicalInspection(
        proposal=proposal,
        prepared_digest="e" * 64,
        prepared_json="{}",
        authorized=True,
    )
    workspace = WorkspaceObservation(
        state="closed",
        plan_digest=proposal.plan_digest,
        receipt_digest=effect.prepared_digest,
        evidence_digest="f" * 64,
    )
    checkpoint = RecoveryCheckpoint(
        0,
        ExecutionCheckpoint(
            phase="transferring",
            repository_type="model",
            repository_id="test/selected",
            commit_sha=proposal.commit_sha,
        ),
    )

    def recover(
        observed=workspace,
        reason="legacy_recovery_required",
        inspected=effect,
        *,
        transactions=("d" * 32,),
        checkpoints=(checkpoint,),
    ):
        return reconcile_scoped_preparation(
            inspected,
            observed,
            ArtifactDecision("hold", {"reason": reason}),
            transactions=transactions,
            checkpoints=checkpoints,
        )

    assert recover().disposition == "retry_ready"
    enrolled = proposal.model_copy(update={"publication_enrollment": "a" * 64})
    assert recover(inspected=effect.model_copy(update={"proposal": enrolled})).disposition == "hold"
    assert recover(reason="cancel_expected_refs_unknown").disposition == "retry_ready"
    assert recover(reason="journal_identity_or_evidence").disposition == "hold"
    assert recover(reason="publication_bookkeeping_unproven").disposition == "hold"
    assert recover(workspace.model_copy(update={"state": "partial"})).disposition == "hold"
    assert recover(workspace.model_copy(update={"receipt_digest": None})).disposition == "hold"
    assert recover(transactions=("d" * 32, "e" * 32)).disposition == "hold"
    assert recover(checkpoints=()).disposition == "hold"


def test_original_planner_retains_its_seat_through_drain_and_handback(planning, monkeypatch):
    planner, controller, companion, native, approved = planning
    monkeypatch.setattr(admission, "read_target_execution_facts", _fixture_storage)
    controller.limits = replace(controller.limits, drain_seconds=0.1)
    # A ticket can already be delivered while the original is still waiting to enter
    # the companion. Keep this process live without occupying the actual interlock.
    before_companion = companion.with_name("before-companion")
    before_companion.touch()
    with _worker(before_companion) as (process, peer), _worker(before_companion) as (_, next_peer):
        request = _plan_request(controller, peer, native, approved)
        next_request = _plan_request(controller, next_peer, native, approved)
        ticket = planner.plan_effect(request, peer)
        assert isinstance(ticket, EffectPlanningTicket)
        controller.stop_accepting()
        controller.resume()
        wait = planner.plan_effect(next_request, next_peer)
        assert isinstance(wait, EffectWait)
        assert wait.reason == "resource_wait"
        assert not peer.original_exited()
        finished = _no_free_space_claim(ticket, request)
        with pytest.raises(JobProtocolError):
            planner.claim_effect(finished.model_copy(update={"ticket_id": "f" * 32}), peer)
        assert planner.planning_jobs() == (ticket.job_id,)
        declined = planner.claim_effect(finished, peer)
        assert isinstance(declined, EffectWait)
        assert declined.reason == "draining"
        assert not planner.planning_jobs()
        assert not controller._attempts()
        second = planner.plan_effect(next_request, next_peer)
        assert isinstance(second, EffectPlanningTicket)
        controller.stop_accepting()
        ack = planner.decline_effect(
            WorkerEffectDecline.model_validate(
                next_request.model_dump()
                | {
                    "action": "decline_effect",
                    "ticket_id": second.ticket_id,
                    "reason": "capacity_unknown",
                }
            ),
            next_peer,
        )
        assert ack.reason == "draining"
        assert not planner.planning_jobs()
        controller.resume()
        last = planner.plan_effect(request, peer)
        assert isinstance(last, EffectPlanningTicket)
        controller.begin_scope_handover()
        archive = controller.scope_interlock()
        assert archive is not None
        locks = tuple(
            TransitionInterlock(role, companion.with_name(role + ".lock"))
            for role in ("legacy", "worker", "startup", "archive")
        )
        guard = AuthorityMaintenanceGuard(locks, (), qualify=qualification).with_archive(archive)
        with guard.hold("scope_leave", IDENTITY) as live, pytest.raises(JobProtocolError):
            controller.select_scope_mode("global", live)
        with pytest.raises(JobProtocolError):
            controller.drain()
        assert planner.planning_jobs() == (last.job_id,)
        process.terminate()
        process.wait(timeout=10)
        assert peer.original_exited()
        controller.drain()
        assert not planner.planning_jobs()
        assert not controller._attempts()
        # The planning fixture now completes the real, protected handback.


def test_live_planner_excluded_before_fair_candidate_page(planning, monkeypatch):
    planner, controller, companion, native, approved = planning
    controller.limits = replace(controller.limits, claim_candidates=1)
    planner.budget = ResourceBudget(2, 2, 2)
    monkeypatch.setattr(admission, "read_target_execution_facts", _fixture_storage)
    monkeypatch.setattr(planner, "_validation", lambda _: "b" * 32)
    with _worker(companion) as (_, first), _worker(companion) as (_, second):
        first_request = _plan_request(controller, first, native, approved)
        second_request = _plan_request(controller, second, native, approved)
        initial = planner.plan_effect(first_request, first)
        assert isinstance(initial, EffectPlanningTicket)
        planner.decline_effect(
            WorkerEffectDecline.model_validate(
                first_request.model_dump()
                | {
                    "action": "decline_effect",
                    "ticket_id": initial.ticket_id,
                    "reason": "capacity_unknown",
                }
            ),
            first,
        )
        other = TargetState(controller.index, controller.jobs.library.bootstrap, approved).create(
            RegisterStorageTarget(
                name="second", binding_id="second", expected_archive_id=str(UUID(int=1))
            ),
            ADMIN,
        )
        only_on_other = _verify(controller.jobs, other.target_id, 1)
        original = initial.storage.owners[0]

        def two_targets(index, job_id):
            if job_id != only_on_other:
                return _fixture_storage(index, job_id)
            spec = admitted_job_storage_spec(index, job_id)
            assert isinstance(spec, BoundStorageSpec)
            separate = PhysicalOwner(
                target_id=spec.target_id,
                archive_id=spec.archive_id,
                endpoint="second",
                filesystem_id="0x22",
                root_inode=10,
            )
            return TargetExecutionFacts(
                spec=spec,
                policy=frozen_job_policy(index, spec),
                owners=tuple(sorted((original, separate), key=lambda owner: owner.target_id)),
            )

        monkeypatch.setattr(admission, "read_target_execution_facts", two_targets)
        pending = planner.plan_effect(first_request, first)
        assert isinstance(pending, EffectPlanningTicket)
        assert pending.job_id == only_on_other
        heavy = planner.plan_effect(second_request, second)
        assert isinstance(heavy, EffectPlanningTicket)
        assert heavy.job_id != only_on_other
        exhausted = _no_free_space_claim(heavy, second_request)
        result = planner.claim_effect(exhausted, second)
        assert isinstance(result, EffectWait)
        assert result.reason == "capacity_wait"
        small = planner.plan_effect(second_request, second)
        assert isinstance(small, EffectPlanningTicket)
        assert small.job_id not in (
            pending.job_id,
            heavy.job_id,
        )
        assert not first.original_exited()
        assert allocation_reason(controller.index, small.job_id, _request(needed=1)) is None
        assert not controller._attempts()


def test_exact_recheck_closes_listing_and_retires_revoked_slot(planning, monkeypatch, tmp_path):
    planner, controller, companion, native, approved = planning
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(admission, "read_target_execution_facts", _fixture_storage)
    with _worker(companion) as (_, original):
        request = _plan_request(controller, original, native, approved)
        _check_cancelled_ticket(planner, controller, request, original)

        transport = JobClient(tmp_path / "controller.sock", role="verifier", expected_uid=1)
        worker = JobWorker(
            bootstrap(tmp_path),
            transport,
            original.identity,
            companion_path=companion,
            native_targets=native,
        )
        monkeypatch.setattr(transport, "hello", lambda *_a, **_kw: controller.binding)
        enrolled = Mock()
        enrolled.client = transport
        enrolled._lease = None
        enrolled.hello.worker = original.identity
        enrolled.owner = request.owner
        enrolled.original_trust.side_effect = nullcontext
        enrolled.plan_effect.side_effect = lambda: planner.plan_effect(request, original)
        enrolled.check_planner.side_effect = lambda offered: ScopedCustodianPeer.check_planner(
            enrolled, offered
        )
        monkeypatch.setattr(
            transport,
            "exchange_with_peer",
            lambda frame, *_a, **_kw: planner.plan_effect(frame, original),
        )
        monkeypatch.setattr("hfcache.job_worker.ScopedCustodianPeer", lambda *_a, **_kw: enrolled)
        monkeypatch.setattr("hfcache.job_worker.materialize", lambda *_a, **_kw: worker.bootstrap)
        monkeypatch.setattr(
            "hfcache.job_worker.JobTargetGuard",
            lambda *_a: Mock(planning_root=nullcontext),
        )
        events: list[int | str] = []

        def listing():
            try:
                for n in range(100):
                    if n == 63:
                        controller.stop_accepting()
                        controller.resume()
                    events.append(n)
                    yield Entry(str(n), None)
            finally:
                events.append("closed")

        def prepare(_ticket, _config, *, root, client):
            assert client is None
            with hub_client(FakeApi(tree=listing())).scoped_tree(
                MODEL, CommitSha(SHA), maximum_rows=100, check_current=root
            ) as entries:
                list(entries)
            pytest.fail("revoked planner finished its listing")

        monkeypatch.setattr("hfcache.scoped_preparation.plan_scoped_work", prepare)

        def done(frame):
            assert events[-1] == "closed"
            result = planner.decline_effect(frame, original)
            events.append(result.reason)
            return result

        enrolled.decline_effect.side_effect = done
        stop = threading.Event()
        monkeypatch.setattr(stop, "wait", lambda _: pytest.fail("a retired slot polled again"))
        worker.run_effect_slot(stop, tmp_path / "bootstrap", tmp_path / "target", once=False)
        assert events == [*range(64), "closed", "draining"]
        enrolled.decline_effect.assert_called_once()
        assert not planner.planning_jobs()
        assert not controller._attempts()


def _check_cancelled_ticket(planner, controller, request, original):
    assert "expected_ticket_id" not in request.model_dump()
    cancelled = planner.plan_effect(request, original)
    assert isinstance(cancelled, EffectPlanningTicket)
    check = request.model_copy(update={"expected_ticket_id": cancelled.ticket_id})
    assert planner.plan_effect(check, original) == cancelled
    controller.jobs.cancel(
        JobCancellationSubmission(schema_version=1, namespace="jobs-v1", job_id=cancelled.job_id),
        WRITER,
        "cancel-original-planner",
    )
    reply = planner.plan_effect(check, original)
    assert isinstance(reply, EffectWait)
    assert reply.reason == "empty"
    decline = WorkerEffectDecline.model_validate(
        request.model_dump()
        | {
            "action": "decline_effect",
            "ticket_id": cancelled.ticket_id,
            "reason": "requires_exclusive",
        }
    )
    assert planner.decline_effect(decline, original).reason == "draining"
    with pytest.raises(JobProtocolError):
        planner.plan_effect(check, original)
    assert not planner.planning_jobs()


def test_preclaim_guard_refusals_return_the_original_ticket_or_retire_the_slot(
    planning, monkeypatch, tmp_path
):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(admission, "read_target_execution_facts", _fixture_storage)
    planner, controller, companion, _, _ = planning
    for refusal, delivery in (
        ("companion", "acknowledged"),
        ("trust", "acknowledged"),
        ("trust", "before_send"),
        ("trust", "after_accept"),
    ):
        with _worker(companion) as (child, original):
            worker, peer = _refused_planner(planning, original, refusal, delivery, monkeypatch)
            paths = tmp_path / "bootstrap", tmp_path / "target"
            if delivery == "acknowledged":
                assert not worker.run_effect_once(*paths)
                assert not planner.planning_jobs()
            else:
                stop = threading.Event()
                monkeypatch.setattr(stop, "wait", lambda _: pytest.fail("uncertain slot polled"))
                worker.run_effect_slot(stop, *paths, once=False)
                assert not worker.run_effect_once(*paths)
                assert bool(planner.planning_jobs()) == (delivery == "before_send")
                assert not original.original_exited()
                child.terminate()
                child.wait(timeout=10)
                assert original.original_exited()
                assert not planner.planning_jobs()
            peer.plan_effect.assert_called_once()
            peer.decline_effect.assert_called_once()
            assert worker.client.lease is None

    assert not controller._attempts()
    assert controller._query("SELECT count(*) FROM job_capacity_allocations") == ((0,),)


def _refused_planner(planning, original, refusal, delivery, monkeypatch):
    planner, controller, companion, native, approved = planning
    client = JobClient(companion.parent / "controller.sock", role="verifier", expected_uid=1)
    worker = JobWorker(
        bootstrap(companion.parent),
        client,
        original.identity,
        companion_path=companion,
        native_targets=native,
    )
    request = _plan_request(controller, original, native, approved)
    enrolled = Mock()
    enrolled.client = client
    enrolled.enrollment = None
    enrolled.plan_effect.side_effect = lambda: planner.plan_effect(request, original)
    enrolled.original_trust.side_effect = lambda: ScopedCustodianPeer.original_trust(enrolled)
    monkeypatch.setattr(client, "hello", lambda *_a, **_kw: controller.binding)
    monkeypatch.setattr(client, "claim_effect", lambda *_a: pytest.fail("claimed after refusal"))
    monkeypatch.setattr("hfcache.job_worker.ScopedCustodianPeer", lambda *_a, **_kw: enrolled)
    lease = None
    acquire = worker.interlock.acquire

    @contextmanager
    def guard():
        nonlocal lease
        if refusal == "companion":
            raise OSError
        with acquire() as lease:
            yield lease

    monkeypatch.setattr(worker.interlock, "acquire", guard)

    def decline(frame):
        assert (lease is None) == (refusal == "companion")
        if lease is not None:
            assert lease.fd == -1
        assert frame.ticket_id == planner.tickets[original.identity.instance_id].ticket_id
        assert frame.worker == original.identity
        assert frame.reason == "requires_exclusive"
        if delivery == "before_send":
            raise JobProtocolError
        result = planner.decline_effect(frame, original)
        if delivery == "after_accept":
            raise JobProtocolError
        return result

    enrolled.decline_effect.side_effect = decline
    return worker, enrolled
