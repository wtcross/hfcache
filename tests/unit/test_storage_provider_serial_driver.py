"""Real selected SQLite ownership with protected transport boundary substitutes."""

import hashlib
import json
import os
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from threading import Event, Lock, RLock
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import storage_provider_api_lane as lane_module
from hfcache.authority_runtime import AuthorityRuntime
from hfcache.authority_selection import decode_marker
from hfcache.errors import SafetyError
from hfcache.job_controller import JobController
from hfcache.job_protocol import Claimed
from hfcache.job_state import JobState
from hfcache.library_state import LibraryState
from hfcache.read_database import Statement
from hfcache.storage_models import RegisterStorageTarget
from hfcache.storage_provider_broker import _control_reply
from hfcache.storage_provider_intake import decode_checkpoint_intake, decode_execution_intake
from hfcache.storage_provider_original_checkpoint import (
    OriginalCheckpointReply,
    decode_original_checkpoint,
    encode_original_checkpoint,
)
from hfcache.storage_provider_owner_registration import (
    _NATIVE_READY_EVIDENCE,
    _NATIVE_UNMOUNT_READY_EVIDENCE,
    _UNMOUNT_READINESS_OPERATION,
    ProviderOwnerRegistration,
    ProviderOwnerRegistrationSession,
    _native_readiness_message,
)
from hfcache.storage_provider_protocol import decode_reply, encode_reply
from hfcache.storage_provider_serial_driver import SelectedStorageProviderPhase as Phase
from hfcache.storage_provider_state import StorageProviderState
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
from tests.fixtures.storage_examples import bootstrap, policy
from tests.unit.test_authority_owner_loans import owners
from tests.unit.test_job_controller import KEY, _claim, _worker
from tests.unit.test_job_state import _admit
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_provider_inventory_codec import AT
from tests.unit.test_storage_provider_original_checkpoint_sql import checkpoint_facts
from tests.unit.test_storage_provider_original_claim import admitted_original
from tests.unit.test_storage_provider_state import OTHER_ARCHIVE, edit, submission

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
    return session


def _close(session):
    session._active = False


@pytest.fixture
def selected(tmp_path, monkeypatch, request):
    monkeypatch.setattr(ProviderBrokerClient, "session", _session)
    monkeypatch.setattr(ProviderBrokerSession, "borrow_server", _borrow)
    monkeypatch.setattr(ProviderBrokerSession, "close", _close)
    monkeypatch.setattr(ProviderOwnerRegistrationSession, "borrow_server", _borrow)
    with owners(tmp_path / "selected") as (index, startup, barrier):
        config = bootstrap(tmp_path / "selected" / "archive")
        LibraryState(index, config).initialize(ADMIN)
        targets = TargetState(index, config, policy())
        state = StorageProviderState(targets)
        original = admitted_original((None, config, targets, None, state))
        ordinary_unmount = getattr(request, "param", None)
        earlier_unmount = None
        if ordinary_unmount is not None:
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
        runtime._storage_provider_mutex, runtime._storage_provider_key = Lock(), object()
        runtime._storage_provider_driver = None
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
        driver = runtime._bind_storage_provider_driver(
            state, ordinary_unmount=ordinary_unmount is True
        )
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


def _stopped_proof(session, frame):
    intake = decode_execution_intake(frame)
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
    raw = encode_stopped_outcome(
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
    outcome = decode_stopped_outcome(raw, context=intake.context, message=message)
    publication = StoppedOutcomePublication(session, intake, outcome, _key=session._outcome_key)
    session._outcome_publication = publication
    return publication


def test_selected_owner_holds_across_lost_egress_until_read_only_completion(selected, monkeypatch):
    h = selected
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


def test_selected_driver_binding_and_steps_are_exclusive(selected):
    with pytest.raises(SafetyError, match="HFAPI023"):
        selected.runtime._bind_storage_provider_driver(selected.state)
    with selected.driver._mutex, pytest.raises(SafetyError, match="HFAPI023"):
        selected.driver.step()
    assert selected.driver.phase == Phase.IDLE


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
            with (
                pytest.raises(SafetyError, match="HFAPI023"),
                lane.admission(h.state, target_id, "unmount"),
            ):
                pytest.fail("the unqualified native API lane accepted unmount")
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
    with lane.admission(state, pending.target_id, "unmount"):
        target = state.targets.get(pending.target_id)
        assert (
            state.admit(target.target_id, submission(target, "unmount"), ADMIN, "earlier-unmount")
            == pending
        )
    with pytest.raises(SafetyError), lane.admission(state, "default", "unmount"):
        pytest.fail("unmount readiness widened the adopted target scope")
    assert driver.step() is Phase.OFFER_EXECUTION
    advertised = _NATIVE_READY_EVIDENCE
    assert driver.observe_readiness(policy)
    assert not driver.has_current_ordinary_unmount()
    with pytest.raises(SafetyError), lane.admission(state, pending.target_id, "unmount"):
        pytest.fail("baseline-only evidence retained unmount admission")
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


def _complete_original(selected, monkeypatch):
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
