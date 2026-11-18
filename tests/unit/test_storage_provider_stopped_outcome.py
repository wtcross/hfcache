"""Private stopped report uses the exact frozen SQL context and receipt."""

# ruff: noqa: F811 - import shared pytest fixture by its registered name

import hashlib
import json
import os
import threading
from contextlib import contextmanager

import pytest

from hfcache.errors import RequestError
from hfcache.storage_provider_context_sidecar import ProviderJournalReceiver
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import (
    canonical,
    decode_execution_context,
    encode_execution_context,
)
from hfcache.storage_provider_journal import ProviderJournalError, _JournalStore, _process_start
from hfcache.storage_provider_protocol import _canonical, decode_reply, encode_reply
from hfcache.storage_provider_stopped_ack import (
    ProviderStoppedAcknowledgementError,
    decode_stopped_ack,
    encode_stopped_ack,
    require_stopped_ack,
    stopped_result_columns,
)
from hfcache.storage_provider_stopped_outcome import (
    ProviderStoppedOutcomeError,
    decode_stopped_outcome,
    encode_stopped_outcome,
)
from hfcache.storage_provider_transport import (
    ProviderBrokerSession,
    ProviderTransportError,
    _ClientPin,
)
from tests.unit.test_storage_provider_context_sidecar import fixture_inputs
from tests.unit.test_storage_provider_inventory import SCOPE, commit_identity, publication
from tests.unit.test_storage_provider_journal import epoch, snapshot
from tests.unit.test_storage_provider_original_checkpoint_sql import (
    checkpoint_facts,
    claim_original,
    insert_checkpoint,
)
from tests.unit.test_storage_provider_state import (
    ADMIN,
    provider,  # noqa: F401 - shared real SQLite fixture
    submission,
)


@pytest.fixture
def stopped_report(provider, request):
    _, state, operation = claim_original(provider)
    anchor = checkpoint_facts(state, operation)
    insert_checkpoint(state, anchor)
    frozen_request = state.request(operation.operation_id)
    context = state.claim_with_context(
        operation.operation_id, "1" * 32, frozen_request.digest, scope=SCOPE
    )
    assert context is not None
    proof, custody = publication(
        state, operation, "1" * 32, physical=("0x11", "9"), context=context
    )
    ordinary = {}
    role = getattr(request, "param", "adopted")
    target = provider[3]
    if role in {"ordinary", "revalidation"}:
        commit_identity(state, operation, proof, custody)
        operation = state.admit(
            target.target_id,
            submission(target).model_copy(update={"action": "realize"}),
            ADMIN,
            "ordinary-realization-stop",
        )
        request_digest = state.request(operation.operation_id).digest
        context = state.claim_with_context(
            operation.operation_id, "2" * 32, request_digest, scope=SCOPE
        )
        assert context is not None
        proof, custody = publication(state, operation, "2" * 32, context=context)
        ordinary["ordinary"] = {
            "dispatch_digest": "c" * 64,
            "mount_id": 42,
            "helper": {
                "pid": 2049,
                "start_ticks": 40010,
                "cgroup": "/system.slice/hfcache-storage-provider.service/helper-"
                + operation.operation_id
                + "-mount-archive",
            },
        }
    if role == "revalidation":
        realization_id = operation.operation_id
        commit_identity(state, operation, proof, custody)
        operation = state.admit(
            target.target_id, submission(target), ADMIN, "managed-validation-stop"
        )
        request_digest = state.request(operation.operation_id).digest
        context = state.claim_with_context(
            operation.operation_id, "3" * 32, request_digest, scope=SCOPE
        )
        assert context is not None
        proof, _custody = publication(state, operation, "3" * 32, context=context)
        ordinary = {
            "revalidation": {
                "mount_id": 42,
                "realization_operation_id": realization_id,
                "realization_ack_digest": "d" * 64,
            },
        }
    return (
        {
            "schema_version": 1,
            "kind": "storage-provider-stopped-outcome",
            "boot_id": anchor.boot_id,
            "context_digest": context.digest,
            "journal_sequence": 2,
            "journal_event_digest": "b" * 64,
            "payload": {
                "pid": 2048,
                "start_ticks": 40020,
                "cgroup": "/system.slice/hfcache-storage-provider.service/payload-"
                + operation.operation_id
                + "-validate",
            },
            "receipt_json": proof.facts.receipt.canonical_bytes.decode(),
            **ordinary,
        },
        context,
        proof.facts.message,
        proof.facts.receipt,
    )


def test_round_trip_stopped_report_keeps_original_evidence(stopped_report):
    body, context, message, receipt = stopped_report
    raw = encode_stopped_outcome(body, context=context, message=message)
    report = decode_stopped_outcome(raw, context=context, message=message)
    assert report.canonical_bytes == raw
    assert report.receipt == receipt
    assert report.context_digest == context.digest
    assert report.digest != receipt.evidence_digest
    assert not hasattr(report, "commit_guard")


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": True},
        {"context_digest": "f" * 64},
        {"journal_sequence": 0},
        {"journal_sequence": 33},
        {"journal_event_digest": "F" * 64},
        {"native_custody": True},
        {"payload": {"pid": 1, "start_ticks": 5, "cgroup": "/tmp/another-cohort"}},
    ],
)
def test_wrong_report_scope_or_shape_refuses(stopped_report, change):
    body, context, message, _receipt = stopped_report
    with pytest.raises(ProviderStoppedOutcomeError):
        encode_stopped_outcome(body | change, context=context, message=message)


def test_other_receipt_and_noncanonical_bytes_refuse(stopped_report):
    body, context, message, receipt = stopped_report
    other = json.loads(receipt.canonical_bytes) | {"owner_id": "2" * 32}
    wrong = decode_reply(encode_reply(other))
    with pytest.raises(ProviderStoppedOutcomeError):
        encode_stopped_outcome(
            body | {"receipt_json": wrong.canonical_bytes.decode()},
            context=context,
            message=message,
        )
    raw = encode_stopped_outcome(body, context=context, message=message)
    with pytest.raises(ProviderStoppedOutcomeError):
        decode_stopped_outcome(raw.rstrip(), context=context, message=message)
    with pytest.raises(ProviderStoppedOutcomeError):
        decode_stopped_outcome(
            _canonical(body | {"receipt_json": receipt.canonical_bytes.decode().rstrip()}),
            context=context,
            message=message,
        )


@pytest.mark.parametrize("stopped_report", ["adopted", "ordinary", "revalidation"], indirect=True)
def test_only_registered_current_outcome_publication_can_commit(  # noqa: PLR0915 - one SQL and reconnect lifecycle
    stopped_report, provider, monkeypatch
):
    body, context, message, receipt = stopped_report
    owner, _, _, _, state = provider
    raw = encode_stopped_outcome(body, context=context, message=message)
    sessions = []

    def new_session():
        session = object.__new__(ProviderBrokerSession)
        session._mutex = threading.RLock()
        session._pid, session._active = os.getpid(), True
        session._custody = _ClientPin(session)
        session._outcome_key, session._outcome_publication = object(), None
        sessions.append(session)
        return session

    @contextmanager
    def local_server(current):
        # The existing transport suite exercises actual Unix peers. This
        # owned SQL test substitutes the privileged peer observation only.
        assert current in sessions
        yield (os.getpid(), 0, os.getgid()), None

    def reply(current, observe, _frame):
        assert current in sessions
        assert observe.command == "observe"
        assert observe.request is None
        assert observe.operation_id == message.operation_id
        return decode_reply(
            encode_reply(
                json.loads(observe.canonical_bytes)
                | {
                    "phase": "observed",
                    "observed_at": receipt.observed_at,
                    "evidence_json": raw.decode(),
                    "evidence_digest": hashlib.sha256(raw).hexdigest(),
                }
            )
        )

    monkeypatch.setattr(ProviderBrokerSession, "borrow_server", local_server)
    monkeypatch.setattr(ProviderBrokerSession, "_exchange_frame", reply)
    session = new_session()
    frame = encode_execution_intake(message, context)
    published = session.observe_stopped_outcome(frame)
    assert published is not None
    with pytest.raises(ProviderTransportError):
        published.committed_acknowledgement()
    args = {"scope": context.scope, "boot_id": body["boot_id"]}
    with pytest.raises(RequestError):
        state.record_stopped_outcome(published.outcome, **args)
    with pytest.raises(RequestError):
        state.record_stopped_outcome(published, scope=context.scope, boot_id="other-boot")
    assert state.get(message.operation_id).state == "running"
    result = state.record_stopped_outcome(published, **args)
    assert result.state == "succeeded"
    (stored,) = owner.query(
        "SELECT operation_id,owner_id,request_digest,state,completed_at,observation_json,"
        "custody_digest,error_code,message FROM storage_provider_results WHERE operation_id=?",
        (message.operation_id,),
    )
    assert stored[6] == published.evidence_digest
    acknowledgement = decode_stopped_ack(encode_stopped_ack(published.outcome, stored))
    require_stopped_ack(acknowledgement, published.outcome)
    assert decode_stopped_ack(published.committed_acknowledgement()) == acknowledgement
    assert not hasattr(acknowledgement, "release")
    with pytest.raises(ProviderStoppedAcknowledgementError):
        encode_stopped_ack(published.outcome, (*stored[:-1], "different result"))
    assert owner.query("SELECT count(*) FROM storage_provider_original_checkpoints") == ((1,),)
    with pytest.raises(ProviderTransportError), published.commit_guard():
        pytest.fail("consumed stopped report still authorizes a write")
    # Delivery may fail after the SQL commit. A newly authenticated observation
    # recovers exactly the durable ACK through the original immutable rows.
    health_before = owner.query("SELECT * FROM storage_target_observations")
    identity_before = owner.query("SELECT * FROM storage_provider_identity_evidence")
    session._active = False
    session._custody.close()
    with pytest.raises(ProviderTransportError):
        published.committed_acknowledgement()
    replacement = new_session()
    try:
        replay = replacement.observe_stopped_outcome(frame)
        assert replay is not None
        assert replay is not published
        assert state.record_stopped_outcome(replay, **args) == result
        assert decode_stopped_ack(replay.committed_acknowledgement()) == acknowledgement
        assert owner.query("SELECT * FROM storage_target_observations") == health_before
        assert owner.query("SELECT * FROM storage_provider_identity_evidence") == identity_before
    finally:
        replacement._active = False
        replacement._custody.close()


@pytest.mark.parametrize("stopped_report", ["adopted", "ordinary", "revalidation"], indirect=True)
def test_durable_ack_keeps_exact_native_event_and_is_inert_after_reopen(  # noqa: PLR0915 - exact historical replay
    stopped_report, tmp_path
):
    body, context, message, receipt = stopped_report
    _, peer, _, _ = fixture_inputs()
    selected, selection = epoch(message)
    epoch_digest = hashlib.sha256(selected).hexdigest()
    boot = body["boot_id"]
    context = decode_execution_context(
        encode_execution_context(
            json.loads(context.canonical_bytes)
            | {"selection_digest": selection, "epoch_digest": epoch_digest}
        )
    )
    binding = canonical(
        json.loads(peer)
        | {
            "controller_id": message.controller_id,
            "selection_digest": selection,
            "epoch_digest": epoch_digest,
            "boot_id": boot,
        }
    )
    receiver = ProviderJournalReceiver(*_process_start(), boot, selection, epoch_digest)
    intake = decode_execution_intake(encode_execution_intake(message, context))
    path = tmp_path / "owned-journal"
    path.mkdir(mode=0o700)
    journal = _JournalStore(path, owner_uid=os.getuid())
    try:
        journal._admit_context(
            intake,
            peer_binding=binding,
            receiver=receiver,
            epoch=selected,
            selection_digest=selection,
            boot_id=boot,
        )
        prior = ()
        if "ordinary" in body:
            dispatch = decode_reply(
                encode_reply(
                    {
                        "schema_version": 1,
                        "controller_id": message.controller_id,
                        "operation_id": message.operation_id,
                        "owner_id": message.owner_id,
                        "request_digest": message.request_digest,
                        "command": "execute",
                        "phase": "running",
                        "observed_at": receipt.observed_at,
                        "message": "ordinary-mount-effect-possible",
                    }
                )
            )
            event = journal.append_native(dispatch, expected_sequence=0)
            body["ordinary"]["dispatch_digest"] = event.digest
            prior = (event,)
        event = journal.append_native(receipt, expected_sequence=len(prior))
        report = encode_stopped_outcome(
            body
            | {
                "context_digest": context.digest,
                "journal_sequence": event.sequence,
                "journal_event_digest": event.digest,
            },
            context=context,
            message=message,
        )
        outcome = decode_stopped_outcome(report, context=context, message=message)
        acknowledgement = decode_stopped_ack(
            encode_stopped_ack(outcome, stopped_result_columns(outcome))
        )
        before = snapshot(path)
        if "ordinary" in body:
            forged = json.loads(report)
            forged["ordinary"]["dispatch_digest"] = "e" * 64
            different = encode_stopped_outcome(forged, context=context, message=message)
            facts = decode_stopped_outcome(different, context=context, message=message)
            wrong_ack = decode_stopped_ack(encode_stopped_ack(facts, stopped_result_columns(facts)))
            with pytest.raises(ProviderJournalError):
                journal._append_stopped_ack(wrong_ack, different)
            assert snapshot(path) == before
        proved = journal._append_stopped_ack(acknowledgement, report)
        durable = snapshot(path)
        assert {name: durable[name] for name in before} == before
        assert durable.keys() - before.keys() == {message.operation_id + ".stopped-ack.json"}
        assert journal._append_stopped_ack(acknowledgement, report) == proved
        with pytest.raises(ProviderJournalError, match="journal-conflict"):
            journal.append_native(receipt, expected_sequence=len(prior) + 1)
        assert snapshot(path) == durable
    finally:
        journal.close()

    reopened = _JournalStore(path, owner_uid=os.getuid())
    try:
        latest = reopened.lookup(message.operation_id)
        assert latest.events == (*prior, event)
        assert latest.stopped_ack == proved
        assert latest.incomplete == ()
        assert not hasattr(latest.stopped_ack, "release")
    finally:
        reopened.close()
