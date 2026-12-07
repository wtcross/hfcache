"""Real selected SQLite ownership with protected transport boundary substitutes."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import timedelta
from pathlib import Path
from threading import Event, Lock, RLock
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest

from hfcache import authority_runtime, read_database
from hfcache import storage_provider_api_lane as lane_module
from hfcache import storage_provider_serial_driver as driver_module
from hfcache.authority_runtime import AuthorityRuntime
from hfcache.authority_selection import decode_marker
from hfcache.errors import RequestError, SafetyError
from hfcache.job_controller import JobController
from hfcache.job_protocol import Claimed, ClaimIdle
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.read_database import Statement
from hfcache.storage_models import RegisterStorageTarget
from hfcache.storage_provider_absence_history import validate_absence_history
from hfcache.storage_provider_broker import _control_reply
from hfcache.storage_provider_contract import StorageProviderSubmission
from hfcache.storage_provider_failed_realization_stopped import PRELAUNCH_ABORT_OFFER
from hfcache.storage_provider_intake import (
    decode_checkpoint_intake,
    decode_execution_intake,
    encode_execution_intake,
)
from hfcache.storage_provider_original_checkpoint import (
    OriginalCheckpointReply,
    decode_original_checkpoint,
    encode_original_checkpoint,
)
from hfcache.storage_provider_owner_registration import (
    _INITIALIZATION_POLICIES_OPERATION,
    _NATIVE_INITIALIZE_READY_EVIDENCE,
    _NATIVE_READY_EVIDENCE,
    _NATIVE_UNMOUNT_READY_EVIDENCE,
    _UNMOUNT_READINESS_OPERATION,
    ProviderOwnerRegistration,
    ProviderOwnerRegistrationSession,
    _initialization_policy_evidence,
    _native_readiness_message,
)
from hfcache.storage_provider_protocol import decode_reply, encode_reply
from hfcache.storage_provider_serial_driver import SelectedStorageProviderPhase as Phase
from hfcache.storage_provider_state import StorageProviderState, validate_storage_provider_state
from hfcache.storage_provider_stopped_outcome import (
    UNMOUNT_GATE_CLOSED,
    decode_stopped_outcome,
    encode_stopped_outcome,
    managed_unmount_gate_closed_evidence,
)
from hfcache.storage_provider_transport import (
    OriginalCheckpointPublication,
    ProviderBrokerClient,
    ProviderBrokerSession,
    StoppedOutcomePublication,
    _failure,
)
from hfcache.storage_state import TargetState
from tests.fixtures.storage_examples import SQLiteIndex, bootstrap, policy
from tests.unit import test_authority_owner_loans
from tests.unit.test_authority_owner_loans import owners
from tests.unit.test_job_controller import KEY, _claim, _worker
from tests.unit.test_job_state import _admit
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_provider_existing_child_stopped import refusal_report
from tests.unit.test_storage_provider_inventory_codec import AT
from tests.unit.test_storage_provider_original_checkpoint_sql import checkpoint_facts
from tests.unit.test_storage_provider_original_claim import admitted_original
from tests.unit.test_storage_provider_state import OTHER_ARCHIVE, edit, submission
from tests.unit.test_storage_provider_stopped_outcome import initialization_report

if TYPE_CHECKING:
    from hfcache.storage_provider_transport import _ClientPin

_BOOT = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
_PEER = (1970, 0, 1970)


@contextmanager
def _borrow(_owner):
    yield _PEER, 1971


def _known():
    return None


def _live(pidfd):
    assert pidfd == 1971


def _session(_client, *, timeout, _native_registration):
    assert timeout == 2
    assert type(_native_registration) is ProviderOwnerRegistrationSession
    session = object.__new__(ProviderBrokerSession)
    session._mutex, session._active = RLock(), True
    session._pid = os.getpid()
    session._custody = cast("_ClientPin", SimpleNamespace(require_known=_known))
    session._checkpoint_key, session._outcome_key = object(), object()
    session._outcome_publication = None
    session._bare_uncertain_outcome = False
    session._prelaunch_abort = None
    session._native_registration = _native_registration
    return session


def _close(session):
    session._active = False


@pytest.fixture
def selected(tmp_path, monkeypatch, request):
    monkeypatch.setattr(ProviderBrokerClient, "session", _session)
    monkeypatch.setattr(ProviderBrokerSession, "borrow_server", _borrow)
    monkeypatch.setattr(ProviderBrokerSession, "close", _close)
    monkeypatch.setattr(ProviderOwnerRegistrationSession, "borrow_server", _borrow)
    profile = getattr(request, "param", None)
    if profile == "schema17":
        prefix = read_database.MIGRATIONS[:17]
        for module in (read_database, authority_runtime, test_authority_owner_loans):
            monkeypatch.setattr(module, "MIGRATIONS", prefix)
    with owners(tmp_path / "selected") as (index, startup, barrier):
        config = bootstrap(tmp_path / "selected" / "archive")
        LibraryState(index, config).initialize(ADMIN)
        protected_policy = policy()
        if profile == "initialize":
            document = protected_policy.model_dump(mode="json")
            document["bindings"][2].update(
                allow_initialization=True, archive_subdirectory="approved-new"
            )
            protected_policy = type(protected_policy).model_validate(document)
        targets = TargetState(index, config, protected_policy)
        state = StorageProviderState(targets)
        original = admitted_original((None, config, targets, None, state))
        earlier_unmount = None
        if type(profile) is bool:
            third = targets.create(
                RegisterStorageTarget(
                    name="Third",
                    binding_id="third",
                    expected_archive_id="907cdaef-94ff-41b3-92b6-b4dcabfb060c",
                ),
                ADMIN,
            )
            third = edit(targets, edit(targets, third, "draining"), "disabled")
            clock = state._clock
            state._clock = lambda: clock() - timedelta(microseconds=1)
            earlier_unmount = state.admit(
                third.target_id, submission(third, "unmount"), ADMIN, "earlier-unmount"
            )
            state._clock = clock
        target = targets.create(
            RegisterStorageTarget(
                name="Second", binding_id="second", expected_archive_id=OTHER_ARCHIVE
            ),
            ADMIN,
        )
        second = state.admit(target.target_id, submission(target), ADMIN, "second-queued")
        runtime = object.__new__(AuthorityRuntime)
        runtime.index, runtime.startup_lock = index, startup
        runtime.barrier, runtime.marker = barrier, decode_marker(barrier)
        runtime._opened, runtime._closed = True, False
        runtime._handover_ledger = None
        runtime._handover_server = None
        runtime._storage_provider_mutex, runtime._storage_provider_key = Lock(), object()
        runtime._storage_provider_driver = None
        runtime._rootless_registration = runtime._operator_registration = None
        runtime.server = cast(
            "Any", SimpleNamespace(storage_targets=SimpleNamespace(provider="disabled"))
        )
        registration = object.__new__(ProviderOwnerRegistrationSession)
        monkeypatch.setattr(
            registration,
            "_endpoint",
            SimpleNamespace(path=tmp_path / "owner-registration.sock"),
            raising=False,
        )
        monkeypatch.setattr(registration, "_custody", SimpleNamespace(live=_live), raising=False)
        runtime._storage_provider_registration = registration
        runtime._storage_provider_registration_delivered = True
        driver = runtime._bind_storage_provider_driver(state, ordinary_unmount=profile is True)
        yield SimpleNamespace(
            driver=driver,
            runtime=runtime,
            state=state,
            original=original,
            second=second,
            earlier_unmount=earlier_unmount,
        )


def _original_proof(h, session, frame):
    message = decode_checkpoint_intake(frame).message
    facts = checkpoint_facts(
        h.state,
        h.original,
        message.owner_id,
        scope=h.driver._scope,
        controller_id=message.controller_id,
    )
    raw = encode_original_checkpoint(
        json.loads(facts.canonical_bytes) | {"boot_id": _BOOT}, message=message
    )
    proof = OriginalCheckpointReply(decode_original_checkpoint(raw, message=message), "d" * 64)
    result = OriginalCheckpointPublication(session, proof, _key=session._checkpoint_key)
    session._checkpoint_publication = result
    return result


def _stopped_report(intake):
    message = intake.message
    cgroup = (
        f"/system.slice/hfcache-storage-provider.service/payload-{message.operation_id}-validate"
    )
    header = json.loads(message.canonical_bytes)
    del header["request"]
    native = decode_reply(
        encode_reply(
            header
            | {
                "phase": "refused",
                "observed_at": AT,
                "error_code": "HFMNT010",
            }
        )
    )
    return encode_stopped_outcome(
        {
            "schema_version": 1,
            "kind": "storage-provider-stopped-outcome",
            "boot_id": _BOOT,
            "context_digest": intake.context.digest,
            "journal_sequence": 1,
            "journal_event_digest": "a" * 64,
            "payload": {
                "pid": 1024,
                "start_ticks": 2048,
                "cgroup": cgroup,
            },
            "receipt_json": native.canonical_bytes.decode(),
        },
        context=intake.context,
        message=message,
    )


def _stopped_proof(session, frame):
    intake = decode_execution_intake(frame)
    outcome = decode_stopped_outcome(
        _stopped_report(intake), context=intake.context, message=intake.message
    )
    publication = StoppedOutcomePublication(session, intake, outcome, _key=session._outcome_key)
    session._outcome_publication = publication
    return publication


def _operator_without_proc_boot(h, monkeypatch):
    # Independent bootstrap and Root peer qualification are fixtures; actual
    # selected locks, both SQLite publications and the durable ACK are real.
    h.runtime.server.storage_targets.provider = "native"
    registration = h.runtime._operator_registration = h.driver._registration
    registration._offered_packet = ProviderOwnerRegistration(h.driver._scope, _BOOT)
    validations = []
    h.runtime._operator_bootstrap = (
        SimpleNamespace(validate=lambda: validations.append(True)),
        SimpleNamespace(boot_id=_BOOT),
    )
    open_path = Path.open

    def hide_boot_id(path, *args, **kwargs):
        if path == Path("/proc/sys/kernel/random/boot_id"):
            raise PermissionError
        return open_path(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", hide_boot_id)
    return validations


@pytest.mark.parametrize("operator", [False, True])
def test_selected_owner_holds_across_lost_egress_until_read_only_completion(
    selected, monkeypatch, operator
):
    h = selected
    validations = _operator_without_proc_boot(h, monkeypatch) if operator else []
    calls, execute_frames, acks = [], [], []

    def checkpoint(session, frame, *, read_only):
        calls.append("checkpoint-observe" if read_only else "checkpoint-offer")
        if not read_only:
            raise TimeoutError
        return _original_proof(h, session, frame)

    def execute(_session, frame):
        calls.append("execute-offer")
        execute_frames.append(frame)
        raise TimeoutError

    def stopped(session, frame):
        calls.append("execute-observe")
        assert execute_frames == [frame]
        return _stopped_proof(session, frame)

    def ack(_session, publication):
        calls.append("ack-offer")
        acks.append(publication.committed_acknowledgement())
        raise TimeoutError

    def completion(_session, ack_frame):
        calls.append("ack-observe")
        assert acks == [ack_frame]
        return calls.count("ack-observe") == 2

    monkeypatch.setattr(ProviderBrokerSession, "observe_original_checkpoint", checkpoint)
    monkeypatch.setattr(ProviderBrokerSession, "exchange_committed_execution", execute)
    monkeypatch.setattr(ProviderBrokerSession, "observe_stopped_outcome", stopped)
    monkeypatch.setattr(ProviderBrokerSession, "offer_stopped_ack", ack)
    monkeypatch.setattr(ProviderBrokerSession, "observe_stopped_completion", completion)
    assert h.driver.step() == Phase.OFFER_CHECKPOINT
    with pytest.raises(TimeoutError):
        h.driver.step()
    assert h.driver.phase == Phase.OBSERVE_CHECKPOINT
    assert h.driver.step() == Phase.OFFER_EXECUTION
    with pytest.raises(TimeoutError):
        h.driver.step()
    assert h.driver.phase == Phase.OBSERVE_EXECUTION
    assert h.driver.step() == Phase.OFFER_ACK
    assert h.state.get(h.original.operation_id).state == "failed"
    assert h.state.next_queued_request().operation_id == h.second.operation_id
    with pytest.raises(TimeoutError):
        h.driver.step()
    assert h.driver.step() == Phase.VERIFY_COMPLETION
    assert h.state.get(h.second.operation_id).state == "queued"
    assert h.driver.step() == Phase.IDLE
    assert h.driver.step() == Phase.OFFER_EXECUTION
    assert calls == [
        "checkpoint-offer",
        "checkpoint-observe",
        "execute-offer",
        "execute-observe",
        "ack-offer",
        "ack-observe",
        "ack-observe",
    ]

    if operator:
        assert validations == [True, True]


def test_operator_publication_refuses_other_session_and_changed_boot(selected, monkeypatch):
    h = selected
    validations = _operator_without_proc_boot(h, monkeypatch)
    assert h.driver.step() == Phase.OFFER_CHECKPOINT
    with h.driver._exchange() as session:
        publication = _original_proof(h, session, h.driver._checkpoint)
        session._native_registration = None
        with pytest.raises(SafetyError, match="HFAPI023"):
            h.runtime.publish_original_storage_checkpoint(h.state, publication)
        assert not validations
        session._native_registration = h.runtime._operator_registration
        h.runtime._operator_bootstrap[1].boot_id = "33333333-3333-4333-8333-333333333333"
        with pytest.raises(SafetyError, match="HFAPI023"):
            h.runtime.publish_original_storage_checkpoint(h.state, publication)
        assert validations == [True]
    with h.state.index.snapshot() as snapshot:
        assert snapshot.query("SELECT COUNT(*) FROM storage_provider_original_checkpoints") == (
            (0,),
        )
    assert h.state.get(h.original.operation_id).state == "running"


def test_selected_driver_binding_and_steps_are_exclusive(selected):
    with pytest.raises(SafetyError, match="HFAPI023"):
        selected.runtime._bind_storage_provider_driver(selected.state)
    with selected.driver._mutex, pytest.raises(SafetyError, match="HFAPI023"):
        selected.driver.step()
    assert selected.driver.phase == Phase.IDLE


def test_selected_driver_answers_prelaunch_offer_with_only_the_original_drain(
    selected, monkeypatch
):
    from tests.fixtures.examples import storage_provider_failed_realization_stopped  # noqa: PLC0415

    _, context, message = storage_provider_failed_realization_stopped(prelaunch=True)
    frame = encode_execution_intake(message, context)
    driver = selected.driver
    driver._claim = (message.operation_id, message.owner_id, message.request_digest)
    driver._phase = Phase.OBSERVE_EXECUTION
    delivered = []

    def committed(operation, owner, digest, *, scope):
        assert (operation, owner, digest) == driver._claim
        assert scope == driver._scope
        return frame

    def exchange(_session, control, _frame):
        assert (control.operation_id, control.owner_id, control.request_digest) == driver._claim
        assert control.controller_id == message.controller_id
        delivered.append(control.command)
        if control.command == "observe":
            return _control_reply(
                control, phase="running", observed_at=AT, evidence=PRELAUNCH_ABORT_OFFER
            )
        assert control.command == "drain"
        if delivered.count("drain") == 1:
            raise TimeoutError
        return _control_reply(
            control, phase="accepted", observed_at=AT, evidence=PRELAUNCH_ABORT_OFFER
        )

    monkeypatch.setattr(selected.state, "committed_execution_intake", committed)
    monkeypatch.setattr(ProviderBrokerSession, "_exchange_frame", exchange)
    with pytest.raises(TimeoutError):
        driver.step()
    assert driver.step() == Phase.OBSERVE_EXECUTION
    assert delivered == ["observe", "drain", "observe", "drain"]


def test_lane_limits_repeated_uncertain_observations_and_keeps_ready_and_ack_cadence(
    selected, monkeypatch
):
    h = selected
    tick = 0
    probes, observations, offers, acknowledgements, sql_reads = [], [], [], [], []
    phases = iter(
        (
            "uncertain",
            "uncertain",
            "uncertain",
            "running",
            "uncertain",
            "accepted",
            "uncertain",
            "diagnostic",
            "uncertain",
            "observed",
        )
    )

    def poll(seconds):
        nonlocal tick
        assert seconds == 0.05
        tick += 1
        assert tick < 75

    clock = SimpleNamespace(monotonic=lambda: tick / 20, sleep=poll)
    monkeypatch.setattr(driver_module, "time", clock)
    monkeypatch.setattr(lane_module, "time", clock)
    packet = ProviderOwnerRegistration(h.driver._scope, _BOOT)
    h.driver._registration._offered_packet = packet
    policy = (h.state.targets.policy.version, h.state.targets.policy.digest)
    lane = lane_module.SelectedNativeProviderLane(h.driver, policy)
    read_intake = h.state.committed_execution_intake

    def measured_read(*args, **kwargs):
        sql_reads.append(tick)
        return read_intake(*args, **kwargs)

    def checkpoint(session, frame, *, read_only):
        assert not read_only
        return _original_proof(h, session, frame)

    def exchange(_session, message, frame):
        if message.operation_id == _UNMOUNT_READINESS_OPERATION:
            probes.append(tick)
            return _control_reply(
                message, phase="observed", observed_at=AT, evidence=_NATIVE_UNMOUNT_READY_EVIDENCE
            )
        if message.command == "execute":
            offers.append(decode_execution_intake(frame))
            return _control_reply(message, phase="accepted", observed_at=AT)
        assert message.command == "observe"
        observations.append(tick)
        phase = next(phases)
        if phase == "diagnostic":
            return decode_reply(_failure(message, "uncertain", "HFMNT010"))
        evidence = _stopped_report(offers[0]) if phase == "observed" else None
        return _control_reply(message, phase=phase, observed_at=AT, evidence=evidence)

    def ack(_session, publication):
        acknowledgements.append((tick, publication.committed_acknowledgement()))

    def complete(_session, frame):
        assert acknowledgements == [(tick - 1, frame)]
        lane.stop_admission()
        return True

    monkeypatch.setattr(ProviderBrokerSession, "_exchange_frame", exchange)
    monkeypatch.setattr(h.state, "committed_execution_intake", measured_read)
    monkeypatch.setattr(ProviderBrokerSession, "observe_original_checkpoint", checkpoint)
    monkeypatch.setattr(ProviderBrokerSession, "offer_stopped_ack", ack)
    monkeypatch.setattr(ProviderBrokerSession, "observe_stopped_completion", complete)
    lane._run()
    assert probes == [0, 20, 40]
    assert observations == [4, 5, 25, 45, 46, 47, 48, 49, 50, 51]
    assert sql_reads == observations
    assert len(offers) == 1
    assert acknowledgements[0][0] == observations[-1] + 1
    assert h.state.get(h.original.operation_id).state == "failed"
    assert h.state.get(h.second.operation_id).state == "queued"
    assert lane._drained


def test_native_lane_qualifies_before_claim_and_retains_sql_on_busy_drain(selected, monkeypatch):
    h = selected
    allow_ready, probed, claimed = Event(), Event(), Event()
    policy = (h.state.targets.policy.version, h.state.targets.policy.digest)
    packet = ProviderOwnerRegistration(h.driver._scope, _BOOT)
    monkeypatch.setattr(h.driver._registration, "_offered_packet", packet, raising=False)
    monkeypatch.setattr(lane_module, "_PROBE_SECONDS", 0.15)
    monkeypatch.setattr(lane_module, "_DRAIN_SECONDS", 0.02)

    def readiness(_session, message):
        if message.operation_id == _UNMOUNT_READINESS_OPERATION:
            assert message == _native_readiness_message(
                packet, policy, message.owner_id, unmount_readiness=True
            )
            return decode_reply(_failure(message, "refused", "HFMNT010"))
        assert message == _native_readiness_message(packet, policy, message.owner_id)
        probed.set()
        return _control_reply(
            message,
            phase="observed" if allow_ready.is_set() else "running",
            observed_at=AT,
            evidence=_NATIVE_READY_EVIDENCE if allow_ready.is_set() else None,
        )

    def checkpoint(_session, _frame, *, read_only):
        assert type(read_only) is bool
        claimed.set()

    monkeypatch.setattr(ProviderBrokerSession, "exchange", readiness)
    monkeypatch.setattr(ProviderBrokerSession, "observe_original_checkpoint", checkpoint)
    h.runtime._roles = []
    h.runtime.controller = None
    h.runtime._provider_stopping = Event()
    h.runtime._provider_bootstrap = None
    h.runtime._provider_bootstrap_error = None
    h.runtime._storage_provider_lane = lane = lane_module.SelectedNativeProviderLane(
        h.driver, policy
    )
    lane.start()
    try:
        assert probed.wait(2)
        assert not lane.can_admit(h.state)
        assert not lane.can_observe(h.state)
        assert h.state.get(h.original.operation_id).state == "queued"
        allow_ready.set()
        assert claimed.wait(2)
        assert lane.can_admit(h.state)
        assert lane.can_observe(h.state)
        assert h.state.get(h.original.operation_id).state == "running"
        for target_id in ("default", h.second.target_id):
            target = h.state.targets.get(target_id)
            with pytest.raises(SafetyError, match="HFAPI023"):
                lane.submit(h.state, target_id, submission(target, "unmount"), ADMIN, "new-unmount")
        with pytest.raises(SafetyError, match="HFAPI023"):
            h.runtime.close()
        assert not lane.can_admit(h.state)
        assert lane.can_observe(h.state)
        assert not h.runtime._closed
        h.runtime.startup_lock.validate()
        assert h.state.get(h.original.operation_id).state == "running"
    finally:
        lane.stop_admission()
        # Supply an idle driver boundary for cleanup of the owned local test.
        h.driver._phase = Phase.IDLE
        lane._thread.join(timeout=2)
        lane.drain()


@pytest.mark.parametrize("selected", [False], indirect=True)
def test_negotiated_unmount_expires_and_downgrades_without_changing_claim_ownership(  # noqa: PLR0915 - exact queue, claim and acknowledgement timeline
    selected, monkeypatch
):
    h = selected
    _complete_original(h, monkeypatch)
    state, driver, pending = h.state, h.driver, h.earlier_unmount
    frozen = state.request(pending.operation_id)
    policy = state.targets.policy.version, state.targets.policy.digest
    packet = ProviderOwnerRegistration(driver._scope, _BOOT)
    monkeypatch.setattr(driver._registration, "_offered_packet", packet, raising=False)
    advertised = _NATIVE_UNMOUNT_READY_EVIDENCE

    def readiness(_session, message):
        assert message == _native_readiness_message(
            packet, policy, message.owner_id, unmount_readiness=True
        )
        return _control_reply(message, phase="observed", observed_at=AT, evidence=advertised)

    monkeypatch.setattr(ProviderBrokerSession, "exchange", readiness)
    lane = lane_module.SelectedNativeProviderLane(driver, policy)
    # Exercise the same HTTP admission guard after a live actor's normal
    # readiness boundary. Drive the single actor manually to constrain timing.
    lane._qualified, lane._ready_until = True, float("inf")
    monkeypatch.setattr(lane._thread, "is_alive", lambda: True)

    assert driver.observe_readiness(policy)
    target = state.targets.get(pending.target_id)
    body = submission(target, "unmount")
    assert lane.submit(state, target.target_id, body, ADMIN, "earlier-unmount") == pending
    with pytest.raises(SafetyError, match="HFAPI023"):
        lane.submit(state, "default", body, ADMIN, "new-unmount")
    assert driver.step() is Phase.OFFER_EXECUTION
    advertised = _NATIVE_READY_EVIDENCE
    assert driver.observe_readiness(policy)
    assert not driver.has_current_ordinary_unmount()
    with pytest.raises(SafetyError, match="HFAPI023"):
        lane.submit(state, pending.target_id, body, ADMIN, "new-unmount")
    assert driver.step() is Phase.IDLE
    assert state.get(pending.operation_id) == pending
    assert state._unclaimed_request(pending.operation_id, frozen.digest)

    advertised = _NATIVE_UNMOUNT_READY_EVIDENCE
    assert driver.observe_readiness(policy)
    assert driver.step() is Phase.OFFER_EXECUTION
    driver._unmount_ready_until = 0.0
    assert driver.step() is Phase.IDLE
    assert state._unclaimed_request(pending.operation_id, frozen.digest)

    assert driver.observe_readiness(policy)
    assert driver.step() is Phase.OFFER_EXECUTION
    assert driver.step() is Phase.OBSERVE_EXECUTION
    claimed = driver._claim
    context = state.execution_context(pending.operation_id)
    assert claimed is not None
    assert context is not None
    assert state.get(pending.operation_id).state == "running"
    advertised = _NATIVE_READY_EVIDENCE
    assert driver.observe_readiness(policy)
    assert not driver.has_current_ordinary_unmount()
    monkeypatch.setattr(ProviderBrokerSession, "observe_stopped_outcome", _unmount_stopped_proof)
    assert driver.step() is Phase.OFFER_ACK
    assert driver._claim == claimed
    assert state.execution_context(pending.operation_id) == context
    assert state.get(pending.operation_id).state == "failed"
    assert driver.step() is Phase.VERIFY_COMPLETION
    assert driver.step() is Phase.IDLE
    assert driver._claim is None
    assert state.request(pending.operation_id) == frozen


@pytest.mark.parametrize("selected", ["initialize"], indirect=True)
@pytest.mark.parametrize("completion", ["ready", "existing"])
def test_confirmed_initialize_retains_exact_unsent_claim_through_capability_expiry(  # noqa: PLR0915 - committed owner and exact network boundary
    selected, monkeypatch, completion, tmp_path
):
    h = selected
    _complete_original(h, monkeypatch)
    state, driver = h.state, h.driver
    _operator_without_proc_boot(h, monkeypatch)
    scope = state.targets.policy.version, state.targets.policy.digest
    packet = ProviderOwnerRegistration(driver._scope, _BOOT)
    monkeypatch.setattr(driver._registration, "_offered_packet", packet, raising=False)
    evidence = _NATIVE_READY_EVIDENCE

    def readiness(_session, message):
        if message.operation_id == _INITIALIZATION_POLICIES_OPERATION:
            assert message == _native_readiness_message(
                packet, scope, message.owner_id, initialization_policies=True
            )
            return decode_reply(_failure(message, "refused", "HFMNT010"))
        assert message == _native_readiness_message(
            packet, scope, message.owner_id, initialize_readiness=True
        )
        return _control_reply(message, phase="observed", observed_at=AT, evidence=evidence)

    monkeypatch.setattr(ProviderBrokerSession, "exchange", readiness)
    target = state.targets.create(
        RegisterStorageTarget(
            name="New owned child",
            binding_id="third",
            expected_archive_id="907cdaef-94ff-41b3-92b6-b4dcabfb060c",
        ),
        ADMIN,
    )
    spec = state.targets.spec_identity(target.target_id)
    intent = StorageProviderSubmission.model_validate(
        {
            "action": "initialize",
            "expected_version": spec.version,
            "expected_spec_version": spec.spec_version,
            "initialize_confirmation": spec.model_dump(exclude={"version"})
            | {"confirm_empty_owned_root": True},
        }
    )
    lane = lane_module.SelectedNativeProviderLane(driver, scope)
    lane._qualified, lane._ready_until = True, float("inf")
    monkeypatch.setattr(lane._thread, "is_alive", lambda: True)
    assert driver.observe_readiness(scope)
    with pytest.raises(SafetyError, match="HFAPI023"):
        lane.submit(state, target.target_id, intent, ADMIN, "explicit-new-root")

    evidence = _NATIVE_INITIALIZE_READY_EVIDENCE
    assert driver.observe_readiness(scope)
    wrong_digest = intent.model_dump(mode="json")
    wrong_digest["initialize_confirmation"]["spec_digest"] = "b" * 64
    with pytest.raises(RequestError) as mismatched:
        lane.submit(
            state,
            target.target_id,
            StorageProviderSubmission.model_validate(wrong_digest),
            ADMIN,
            "different-spec",
        )
    assert mismatched.value.status_code == 422
    # A broker capability cannot authorize a protected binding which did not opt in.
    blocked = state.targets.spec_identity(h.second.target_id)
    unapproved = StorageProviderSubmission.model_validate(
        {
            "action": "initialize",
            "expected_version": blocked.version,
            "expected_spec_version": blocked.spec_version,
            "initialize_confirmation": blocked.model_dump(exclude={"version"})
            | {"confirm_empty_owned_root": True},
        }
    )
    with pytest.raises(RequestError) as denied:
        lane.submit(state, blocked.target_id, unapproved, ADMIN, "no-policy-init")
    assert denied.value.status_code == 422
    clock = state._clock
    state._clock = lambda: clock() - timedelta(days=1)
    pending = lane.submit(state, target.target_id, intent, ADMIN, "explicit-new-root")
    state._clock = clock
    frozen = state.request(pending.operation_id)
    assert frozen.initialize_confirmation == intent.initialize_confirmation
    assert state.next_queued_request() != frozen
    assert state.next_queued_request(initialization_policies=(scope,)) == frozen
    assert driver.step() is Phase.OFFER_EXECUTION
    evidence = _NATIVE_READY_EVIDENCE
    assert driver.observe_readiness(scope)
    assert lane.submit(state, target.target_id, intent, ADMIN, "explicit-new-root") == pending
    with pytest.raises(SafetyError, match="HFAPI023"):
        lane.submit(state, target.target_id, intent, ADMIN, "different-new-root")
    assert driver.step() is Phase.IDLE
    assert state._unclaimed_request(pending.operation_id, frozen.digest)

    evidence = _NATIVE_INITIALIZE_READY_EVIDENCE
    assert driver.observe_readiness(scope)
    assert driver.step() is Phase.OFFER_EXECUTION
    claim = driver._claim
    actual_prepare = h.runtime.prepare_storage_provider_execution
    sent = []

    def expired_after_commit(*args):
        frame = actual_prepare(*args)
        assert frame is not None
        # Another policy is still usable, but the sealed frame's pair has expired.
        driver._initialization_readiness = (float("inf"), ((2, "f" * 64),))
        return frame

    def capture(_session, frame):
        sent.append(decode_execution_intake(frame))
        return object()

    monkeypatch.setattr(h.runtime, "prepare_storage_provider_execution", expired_after_commit)
    monkeypatch.setattr(ProviderBrokerSession, "exchange_committed_execution", capture)
    assert driver.step() is Phase.OFFER_EXECUTION
    assert state.get(pending.operation_id).state == "running"
    context = state.execution_context(pending.operation_id)
    assert context is not None
    assert driver.step() is Phase.OFFER_EXECUTION
    assert claim is not None
    assert driver._claim == claim
    assert not sent
    monkeypatch.setattr(h.runtime, "prepare_storage_provider_execution", actual_prepare)
    assert driver.observe_readiness(scope)
    assert driver.step() is Phase.OBSERVE_EXECUTION
    (delivered,) = sent
    assert delivered.context == context
    assert (
        delivered.message.operation_id,
        delivered.message.owner_id,
        delivered.message.request_digest,
    ) == claim
    evidence = _NATIVE_READY_EVIDENCE
    assert driver.observe_readiness(scope)
    monkeypatch.setattr(ProviderBrokerSession, "observe_stopped_outcome", lambda *_: None)
    assert driver.step() is Phase.OBSERVE_EXECUTION
    assert driver._claim == claim
    assert len(sent) == 1

    def stopped(session, frame):
        intake = decode_execution_intake(frame)
        if completion == "ready":
            report, _ = initialization_report(frozen, intake.context, boot_id=_BOOT)
        else:
            event_ids = tuple(char * 64 for char in "12345")
            report, _ = refusal_report(intake.message, intake.context, _BOOT, event_ids)
        raw = encode_stopped_outcome(report, context=intake.context, message=intake.message)
        outcome = decode_stopped_outcome(raw, context=intake.context, message=intake.message)
        publication = StoppedOutcomePublication(session, intake, outcome, _key=session._outcome_key)
        session._outcome_publication = publication
        return publication

    monkeypatch.setattr(ProviderBrokerSession, "observe_stopped_outcome", stopped)
    assert driver.step() is Phase.OFFER_ACK
    expected = "succeeded" if completion == "ready" else "failed"
    assert state.get(pending.operation_id).state == expected
    assert state.targets.get(target.target_id).health.status == (
        "ready" if completion == "ready" else "unavailable"
    )
    assert driver.step() is Phase.VERIFY_COMPLETION
    assert driver.step() is Phase.IDLE
    assert driver._claim is None
    assert len(sent) == 1
    assert state.next_queued_request() == state.request(h.second.operation_id)
    assert driver.step() is Phase.OFFER_EXECUTION
    assert driver.step() is Phase.OBSERVE_EXECUTION
    next_context = state.execution_context(h.second.operation_id)
    assert next_context is not None
    retained = next(owner for owner in next_context.owners if owner.target_id == pending.target_id)
    assert retained.possibly_realized is (completion == "ready")
    assert state.admit(target.target_id, intent, ADMIN, "explicit-new-root").operation_id == (
        pending.operation_id
    )
    if completion == "ready":
        with pytest.raises(RequestError) as known:
            state.admit(target.target_id, intent, ADMIN, "new-after-stopped")
        assert known.value.status_code == 409
    else:
        # Authenticated control-release absence still permits a future fresh check.
        again = state.admit(target.target_id, intent, ADMIN, "new-after-stopped")
        assert again.state == "queued"
        assert again.operation_id != pending.operation_id
    with state.index.snapshot() as saved:
        rows = saved.query(
            "SELECT report_json FROM storage_provider_realization_absences WHERE operation_id=?",
            (pending.operation_id,),
        )
    validate_storage_provider_state(state.index)
    if completion == "existing":
        assert len(rows) == 1
        assert "initialization_refusal" in json.loads(rows[0][0])
        _verify_copied_initialization_history(state, tmp_path)
    else:
        assert not rows


def _verify_copied_initialization_history(state, tmp_path):
    from hfcache.storage_provider_inventory_codec import ProviderInventoryError  # noqa: PLC0415

    copy = SQLiteIndex(tmp_path / "copied-initialization.sqlite")
    source = (state.index.root / read_database.DATABASE_NAME).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(source, uri=True)) as reader, closing(copy.connection):
        reader.backup(copy.connection)
        with copy.index.snapshot() as snapshot:
            validate_absence_history(snapshot)
        assert not copy.query("PRAGMA foreign_key_check")
        copy.connection.execute("DROP TRIGGER storage_provider_realization_absences_retain_UPDATE")
        copy.connection.execute("PRAGMA ignore_check_constraints=ON")
        copy.connection.execute(
            "UPDATE storage_provider_realization_absences SET validation_event_digest=?",
            ("f" * 64,),
        )
        with copy.index.snapshot() as snapshot, pytest.raises(ProviderInventoryError):
            validate_absence_history(snapshot)


def test_initialization_readiness_expires_as_one_policy_set(selected, monkeypatch):
    h = selected
    driver = h.driver
    _operator_without_proc_boot(h, monkeypatch)
    current = h.state.targets.policy.version, h.state.targets.policy.digest
    previous = (current[0] + 1, "f" * 64)
    packet = driver._registration._offered_packet
    clock = [100.0]
    monkeypatch.setattr(driver_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    evidence = _initialization_policy_evidence((current, previous), unmount=False)

    def exchange(_session, message):
        assert message == _native_readiness_message(
            packet, current, message.owner_id, initialization_policies=True
        )
        return _control_reply(message, phase="observed", observed_at=AT, evidence=evidence)

    monkeypatch.setattr(ProviderBrokerSession, "exchange", exchange)
    assert driver.observe_readiness(current)
    assert driver.current_initialization_policies() == (current, previous)
    assert not driver.has_current_ordinary_unmount()
    with monkeypatch.context() as lost:
        lost.setattr(h.runtime, "_storage_provider_registration", None)
        assert driver.current_initialization_policies() == ()
    clock[0] += driver_module._READINESS_FRESH_SECONDS
    assert driver.current_initialization_policies() == ()
    for invalid in [
        _initialization_policy_evidence((previous,), unmount=True),
        _initialization_policy_evidence((current, current), unmount=True),
        _NATIVE_INITIALIZE_READY_EVIDENCE,
    ]:
        evidence = invalid
        assert not driver.observe_readiness(current)
        assert driver.current_initialization_policies() == ()
        assert not driver.has_current_ordinary_unmount()


@pytest.mark.parametrize("selected", ["schema17"], indirect=True)
def test_schema17_provider_has_no_initialize_even_if_peer_advertises_new_capability(
    selected, monkeypatch
):
    driver = selected.driver
    _operator_without_proc_boot(selected, monkeypatch)
    scope = selected.state.targets.policy.version, selected.state.targets.policy.digest
    packet = driver._registration._offered_packet

    def advertised(_session, message):
        assert message == _native_readiness_message(
            packet, scope, message.owner_id, initialization_policies=True
        )
        return _control_reply(
            message,
            phase="observed",
            observed_at=AT,
            evidence=_initialization_policy_evidence((scope,), unmount=False),
        )

    monkeypatch.setattr(ProviderBrokerSession, "exchange", advertised)
    assert driver.observe_readiness(scope)
    assert not selected.state.has_initialization_absence_schema
    assert not driver.has_current_ordinary_initialize()


@pytest.mark.parametrize("old_unmount", [False, True])
def test_operator_registered_to_older_receiver_cannot_admit_initialize(
    selected, monkeypatch, old_unmount
):
    driver = selected.driver
    _operator_without_proc_boot(selected, monkeypatch)
    scope = selected.state.targets.policy.version, selected.state.targets.policy.digest
    packet = driver._registration._offered_packet
    probes = []

    def oldest_supported(_session, message):
        probes.append(message.operation_id)
        if message == _native_readiness_message(
            packet, scope, message.owner_id, initialization_policies=True
        ):
            return decode_reply(_failure(message, "refused", "HFMNT010"))
        if message == _native_readiness_message(
            packet, scope, message.owner_id, initialize_readiness=True
        ):
            return decode_reply(_failure(message, "refused", "HFMNT010"))
        if message == _native_readiness_message(
            packet, scope, message.owner_id, unmount_readiness=True
        ):
            if old_unmount:
                return _control_reply(
                    message,
                    phase="observed",
                    observed_at=AT,
                    evidence=_NATIVE_UNMOUNT_READY_EVIDENCE,
                )
            return decode_reply(_failure(message, "refused", "HFMNT010"))
        assert message == _native_readiness_message(packet, scope, message.owner_id)
        return _control_reply(
            message, phase="observed", observed_at=AT, evidence=_NATIVE_READY_EVIDENCE
        )

    monkeypatch.setattr(ProviderBrokerSession, "exchange", oldest_supported)
    assert driver.observe_readiness(scope)
    assert len(set(probes)) == (3 if old_unmount else 4)
    assert driver.has_current_ordinary_unmount() is old_unmount
    assert not driver.has_current_ordinary_initialize()


def _unmount_stopped_proof(session, frame):
    intake = decode_execution_intake(frame)
    message = intake.message
    header = json.loads(message.canonical_bytes)
    del header["request"]
    drain, launch = "b" * 64, "c" * 64
    evidence = managed_unmount_gate_closed_evidence(5, drain, launch)
    native = decode_reply(
        encode_reply(
            header
            | {
                "phase": "refused",
                "observed_at": AT,
                "error_code": "HFAPI023",
                "message": UNMOUNT_GATE_CLOSED,
                "evidence_json": evidence.decode(),
                "evidence_digest": hashlib.sha256(evidence).hexdigest(),
            }
        )
    )
    raw = encode_stopped_outcome(
        {
            "schema_version": 1,
            "kind": "storage-provider-stopped-outcome",
            "boot_id": _BOOT,
            "context_digest": intake.context.digest,
            "journal_sequence": 2,
            "journal_event_digest": "a" * 64,
            "receipt_json": native.canonical_bytes.decode(),
            "unmount": {
                "mount_id": 5,
                "realization_operation_id": "d" * 32,
                "realization_ack_digest": "e" * 64,
                "drain_digest": drain,
                "dispatch_digest": None,
                "launch_digest": launch,
                "helper": {
                    "pid": 1024,
                    "start_ticks": 2048,
                    "cgroup": (
                        f"/system.slice/hfcache-storage-provider.service/helper-{message.operation_id}"
                        "-unmount-archive"
                    ),
                },
            },
        },
        context=intake.context,
        message=message,
    )
    outcome = decode_stopped_outcome(raw, context=intake.context, message=message)
    publication = StoppedOutcomePublication(session, intake, outcome, _key=session._outcome_key)
    session._outcome_publication = publication
    return publication


@pytest.mark.parametrize(
    "selected", [False, True], indirect=True, ids=["narrowed-mode", "unmount-mode"]
)
def test_ordinary_unmount_egress_requires_explicit_selected_composition(selected, monkeypatch):
    _complete_original(selected, monkeypatch)
    state, driver, head = selected.state, selected.driver, selected.earlier_unmount
    later = selected.second
    frozen = state.request(head.operation_id)
    assert state.next_queued_request(ordinary_unmount=True) == frozen
    assert driver.step() is Phase.OFFER_EXECUTION
    expected = head if driver._ordinary_unmount else later
    assert driver._claim is not None
    assert driver._claim[0::2] == (
        expected.operation_id,
        state.request(expected.operation_id).digest,
    )
    assert state.get(head.operation_id) == head
    assert state.get(later.operation_id) == later
    assert state.request(head.operation_id) == frozen
    assert state._unclaimed_request(head.operation_id, frozen.digest)
    if not driver._ordinary_unmount:
        assert driver.step() is Phase.OBSERVE_EXECUTION
        assert state.get(later.operation_id).state == "running"
        assert state.get(head.operation_id) == head
        assert state.next_queued_request(ordinary_unmount=True) is None


def _complete_original(selected, monkeypatch, *, until=Phase.IDLE):
    def checkpoint(session, frame, *, read_only):
        assert not read_only
        return _original_proof(selected, session, frame)

    monkeypatch.setattr(ProviderBrokerSession, "observe_original_checkpoint", checkpoint)
    monkeypatch.setattr(
        ProviderBrokerSession, "exchange_committed_execution", lambda *_args: object()
    )
    monkeypatch.setattr(ProviderBrokerSession, "observe_stopped_outcome", _stopped_proof)
    monkeypatch.setattr(ProviderBrokerSession, "offer_stopped_ack", lambda *_args: None)
    monkeypatch.setattr(ProviderBrokerSession, "observe_stopped_completion", lambda *_args: True)
    for expected in (
        Phase.OFFER_CHECKPOINT,
        Phase.OFFER_EXECUTION,
        Phase.OBSERVE_EXECUTION,
        Phase.OFFER_ACK,
        Phase.VERIFY_COMPLETION,
        Phase.IDLE,
    ):
        assert selected.driver.step() is expected
        if expected is until:
            return


@pytest.mark.parametrize("selected", ["initialize"], indirect=True)
@pytest.mark.parametrize("change", ["before-context", "before-write", "before-commit"])
def test_unclaimed_initialize_reselects_after_inventory_or_policy_changes(
    selected, monkeypatch, change
):
    _complete_original(selected, monkeypatch)
    _operator_without_proc_boot(selected, monkeypatch)
    state, driver = selected.state, selected.driver
    approved = ((state.targets.policy.version, state.targets.policy.digest),)
    monkeypatch.setattr(driver, "current_initialization_policies", lambda: approved)
    target = state.targets.create(
        RegisterStorageTarget(
            name="Fresh child",
            binding_id="third",
            expected_archive_id="907cdaef-94ff-41b3-92b6-b4dcabfb060c",
        ),
        ADMIN,
    )
    spec = state.targets.spec_identity(target.target_id)
    intent = StorageProviderSubmission.model_validate(
        {
            "action": "initialize",
            "expected_version": spec.version,
            "expected_spec_version": spec.spec_version,
            "initialize_confirmation": spec.model_dump(exclude={"version"})
            | {"confirm_empty_owned_root": True},
        }
    )
    with monkeypatch.context() as patch:
        clock = state._clock
        patch.setattr(state, "_clock", lambda: clock() - timedelta(days=1))
        pending = state.admit(target.target_id, intent, ADMIN, "first-queued")
    frozen = state.request(pending.operation_id)
    assert driver.step() is Phase.OFFER_EXECUTION
    assert driver._claim is not None
    assert driver._claim[0] == pending.operation_id

    def record_catalog():
        state.index.submit(
            (
                Statement(
                    "INSERT INTO catalog_generations(target_id,state,policy_fingerprint,"
                    "curation_fingerprint,coverage,created_at,policy_at) "
                    "VALUES (?,'staging',?,?,'incomplete',?,?)",
                    (target.target_id, "a" * 64, "b" * 64, AT, AT),
                ),
            )
        ).result()

    write = state._write

    def change_before_write(units, **options):
        record_catalog()
        return write(units, **options)

    def expire_before_commit(units, *, before_commit, **options):
        def expire():
            nonlocal approved
            approved = ()
            return before_commit()

        return write(units, before_commit=expire, **options)

    sent = []
    monkeypatch.setattr(
        ProviderBrokerSession, "exchange_committed_execution", lambda *_args: sent.append(True)
    )
    if change == "before-context":
        record_catalog()
    else:
        monkeypatch.setattr(
            state,
            "_write",
            change_before_write if change == "before-write" else expire_before_commit,
        )
    assert driver.step() is Phase.IDLE
    assert not sent
    assert state.get(pending.operation_id) == pending
    assert state.request(pending.operation_id) == frozen
    assert state.execution_context(pending.operation_id) is None
    assert state._unclaimed_request(pending.operation_id, frozen.digest)
    assert driver.step() is Phase.OFFER_EXECUTION
    assert driver._claim is not None
    assert driver._claim[0] == selected.second.operation_id


@pytest.mark.parametrize("existing_owner", [False, True])
def test_execute_claim_refusal_reselects_only_after_exact_known_unclaimed_sql(
    selected, monkeypatch, existing_owner
):
    _complete_original(selected, monkeypatch)
    driver, state, operation = selected.driver, selected.state, selected.second.operation_id
    assert driver.step() is Phase.OFFER_EXECUTION
    request = state.request(operation)
    assert driver._claim is not None
    proposed = driver._claim
    sent = []

    def offered(_session, frame):
        sent.append(decode_execution_intake(frame).message)
        return object()

    monkeypatch.setattr(ProviderBrokerSession, "exchange_committed_execution", offered)
    actual = state._write
    old = "1" * 32 if proposed[1] != "1" * 32 else "2" * 32
    if existing_owner:
        assert state.claim(operation, old, request.digest) == request
    else:

        def reject_exact_sql(statements, **kwargs):
            # The real selected writer must roll back its entire claim,
            # including the checking health row and frozen context.
            duplicate = Statement(
                "INSERT INTO storage_provider_claims "
                "SELECT * FROM storage_provider_claims WHERE operation_id=?",
                (operation,),
            )
            return actual((*statements, duplicate), **kwargs)

        monkeypatch.setattr(state, "_write", reject_exact_sql)
    assert driver.step() is (Phase.HELD if existing_owner else Phase.IDLE)
    assert not sent
    if existing_owner:
        assert state.get(operation).state == "running"
        assert driver._claim == proposed
        assert state._query(
            "SELECT owner_id FROM storage_provider_claims WHERE operation_id=?", (operation,)
        ) == ((old,),)
        return

    assert state.get(operation).state == "queued"
    assert state.execution_context(operation) is None
    assert state._unclaimed_request(operation, request.digest)
    assert driver._claim is None
    monkeypatch.setattr(state, "_write", actual)
    assert driver.step() is Phase.OFFER_EXECUTION
    assert driver.step() is Phase.OBSERVE_EXECUTION
    (message,) = sent
    assert message.operation_id == operation
    assert message.request_digest == request.digest
    assert state.get(operation).state == "running"


@pytest.mark.parametrize("provider_when_claim_seals", [Phase.OBSERVE_EXECUTION, Phase.OFFER_ACK])
def test_new_job_claim_waits_for_authenticated_provider_lock_release(
    selected, tmp_path, monkeypatch, provider_when_claim_seals
):
    h = selected
    state = h.state
    companion = tmp_path / "retiring-provider.lock"
    companion.touch(mode=0o600)
    jobs = JobState(LibraryState(state.index, state.targets.bootstrap))
    controller = JobController(
        jobs,
        worker_secret=KEY,
        intent_lock_path=companion,
        authorize=lambda *_: True,
        native_targets=cast("Any", SimpleNamespace(policy=state.targets.policy)),
    )
    h.runtime.controller = controller
    policy = state.targets.policy.version, state.targets.policy.digest
    controller.bind_target_provider(lane_module.SelectedNativeProviderLane(h.driver, policy))
    try:
        with _worker(companion) as (_child, peer):
            admitted = _admit(jobs)
            controller.resume()
            original_write = controller._write

            def concurrent_provider(units, **kwargs):
                if units[0].sql.startswith("INSERT INTO job_attempts("):
                    # The worker already saw an idle provider and selected its job.
                    _complete_original(h, monkeypatch, until=provider_when_claim_seals)
                return original_write(units, **kwargs)

            with monkeypatch.context() as scoped:
                scoped.setattr(controller, "_write", concurrent_provider)
                response = _claim(controller, peer)
            assert isinstance(response, ClaimIdle)
            assert response.reason == "busy"
            assert state._query("SELECT attempt_id FROM job_attempts") == ()
            assert jobs.get(admitted.job.job_id).job.state == "queued"
            assert [event.kind for event in jobs.history(admitted.job.job_id).events] == [
                "admitted"
            ]
            if h.driver.phase is Phase.OBSERVE_EXECUTION:
                assert h.driver.step() is Phase.OFFER_ACK
            assert state.get(h.original.operation_id).state == "failed"
            assert h.driver.step() is Phase.VERIFY_COMPLETION
            with monkeypatch.context() as scoped:
                scoped.setattr(
                    ProviderBrokerSession, "observe_stopped_completion", lambda *_: False
                )
                assert h.driver.step() is Phase.VERIFY_COMPLETION
                response = _claim(controller, peer)
                assert isinstance(response, ClaimIdle)
                assert response.reason == "busy"
                assert state._query("SELECT attempt_id FROM job_attempts") == ()
            assert h.driver.step() is Phase.IDLE
            assert isinstance(_claim(controller, peer), Claimed)
            assert jobs.get(admitted.job.job_id).job.state == "running"
            assert state.next_queued_request() is None
    finally:
        controller.close()


def test_active_archive_job_defers_provider_and_closes_the_clean_race(
    selected, tmp_path, monkeypatch
):
    _complete_original(selected, monkeypatch)
    driver, state = selected.driver, selected.state
    assert driver.step() is Phase.OFFER_EXECUTION
    companion = tmp_path / "busy-job.lock"
    companion.touch(mode=0o600)
    jobs = JobState(LibraryState(state.index, state.targets.bootstrap))
    controller = JobController(
        jobs,
        worker_secret=KEY,
        intent_lock_path=companion,
        authorize=lambda *_args: True,
    )
    monkeypatch.setattr(
        ProviderBrokerSession,
        "exchange_committed_execution",
        lambda *_args: pytest.fail("busy archive work permitted provider execution egress"),
    )
    try:
        with _worker(companion) as (_child, peer):
            admitted = _admit(jobs)
            controller.resume()
            reply = _claim(controller, peer)
            assert isinstance(reply, Claimed)
            assert reply.lease.scope.job_id == admitted.job.job_id
            assert state.next_queued_request() is None
            assert driver.step() is Phase.IDLE
            assert driver._claim is None
            assert state.get(selected.second.operation_id).state == "queued"
            assert driver.step() is Phase.IDLE
    finally:
        controller.close()
