"""Private stopped report uses the exact frozen SQL context and receipt."""

# ruff: noqa: F811 - import shared pytest fixture by its registered name

import hashlib
import json
import os
import threading
from contextlib import contextmanager
from dataclasses import replace

import pytest

from hfcache.errors import RequestError
from hfcache.storage_provider_context_sidecar import ProviderJournalReceiver
from hfcache.storage_provider_creation import _FRESH_DIRECTORIES
from hfcache.storage_provider_initialize import storage_initialization_control_mountpoint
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
from tests.fixtures import examples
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


def phase_receipt(message, phase, text, evidence, *, error=None):
    return decode_reply(
        encode_reply(
            {
                "schema_version": 1,
                "controller_id": message.controller_id,
                "operation_id": message.operation_id,
                "owner_id": message.owner_id,
                "request_digest": message.request_digest,
                "command": "execute",
                "phase": phase,
                "observed_at": examples.PROVIDER_INVENTORY_AT,
                "message": text,
                "error_code": error,
                "evidence_json": evidence.decode(),
                "evidence_digest": hashlib.sha256(evidence).hexdigest(),
            }
        )
    )


def helper_receipt(message, role, admission, claim, original, *, returned=None):  # noqa: PLR0913 - typed synthetic helper role
    stage = "dispatch" if returned is None else "returned"
    kind = f"initialization-{role}-{stage}"
    codes = {
        "mount-control": ("1", "2"),
        "unmount-control": ("3", "4"),
        "mount-created-archive": ("5", "6"),
    }
    launch, program = codes[role]
    fields = {
        "schema_version": 1,
        "kind": kind,
        "role": role,
        "admission_digest": admission,
        "claim_digest": hashlib.sha256(canonical(claim)).hexdigest(),
        "launch_digest": launch * 64,
        "program_digest": program * 64,
        "original_mount_id": original,
        "underlay_geometry_digest": "7" * 64,
    }
    if returned is not None:
        dispatch, (mount_id, inode, fsid) = returned
        fields |= {
            "mount_id": mount_id,
            "root_inode": inode,
            "filesystem_id": fsid
            if fsid.startswith("nfs4:")
            else "nfs4:0000000000000001:0000000000000002",
            "legacy_filesystem_id": fsid if fsid.startswith("0x") else None,
            "dispatch_digest": dispatch,
        }
    return phase_receipt(message, "running", kind, _canonical(fields))


def _append_initialization_events(journal, record, message, details):
    from hfcache.storage_provider_creation import bind_created_child  # noqa: PLC0415

    prior = []

    def append(receipt):
        event = journal.append_native(receipt, expected_sequence=len(prior))
        prior.append(event)
        return event

    def physical(role, claim, original, mounted):
        dispatch = append(helper_receipt(message, role, record.digest, claim, original))
        return append(
            helper_receipt(
                message, role, record.digest, claim, original, returned=(dispatch.digest, mounted)
            )
        )

    created = bind_created_child(message, details["created_json"].encode())
    initialized = json.loads(details["initialized_json"])
    control = (created.parent_host_mount_id, created.parent_inode, created.filesystem_id)
    mounted = physical("mount-control", {"admission_digest": record.digest}, 8, control)
    creator = append(phase_receipt(message, "running", None, created.evidence))
    released = physical(
        "unmount-control",
        {"mounted_event_digest": mounted.digest, "creator_event_digest": creator.digest},
        created.parent_host_mount_id,
        control,
    )
    child = (initialized["identity"]["host_mount_id"], created.child_inode, created.filesystem_id)
    physical(
        "mount-created-archive",
        {"creation_digest": created.digest, "control_release_event_digest": released.digest},
        9,
        child,
    )
    append(phase_receipt(message, "running", None, details["initialized_json"].encode()))
    return tuple(prior)


def initialization_report(request, context, *, boot_id):
    """Synthetic phase evidence bound to a real portable request; no manager authority."""
    proof, message = examples.storage_provider_identity_document(
        request, owner_id=context.owner_id, inventory=json.loads(context.inventory_bytes)
    )
    raw_receipt = json.loads(proof["receipt_json"])
    raw_receipt["controller_id"] = context.scope.controller_id
    receipt = decode_reply(encode_reply(raw_receipt))
    binding = request.policy.binding(request.spec.binding_id)
    created = replace(
        examples.storage_created_child(),
        operation_id=request.operation_id,
        request_digest=request.digest,
        target_id=request.target_id,
        archive_id=request.spec.archive_id,
        parent_mountpoint=str(storage_initialization_control_mountpoint(request)),
        parent_source=binding.nfs.server + ":" + binding.nfs.export,
        archive_subdirectory=binding.archive_subdirectory,
        endpoint="192.0.2.4",
        filesystem_id="0x22",
        child_inode=10,
    )
    assert receipt.evidence_bytes is not None
    identity = json.loads(receipt.evidence_bytes)["identity"]
    initialized = _canonical(
        {
            "phase": "initialize-archive",
            "request_digest": request.digest,
            "creation_digest": created.digest,
            "creation": json.loads(created.evidence),
            "identity": identity,
            "created_directories": list(_FRESH_DIRECTORIES),
        }
    )
    prefix = (
        "/system.slice/hfcache-storage-provider.service/payload-"
        + message.operation_id
        + "-initialize-"
    )

    def process(pid, phase):
        return {"pid": pid, "start_ticks": 2048, "cgroup": prefix + phase}

    return {
        "schema_version": 2,
        "kind": "storage-provider-stopped-outcome",
        "boot_id": boot_id,
        "context_digest": context.digest,
        "journal_sequence": 3,
        "journal_event_digest": "a" * 64,
        "payload": process(103, "validate"),
        "initialization": {
            "created_json": created.evidence.decode(),
            "initialized_json": initialized.decode(),
            "creator": process(101, "parent"),
            "initializer": process(102, "archive"),
        },
        "receipt_json": receipt.canonical_bytes.decode(),
    }, receipt


def initialized_report():
    request = examples.storage_provider_initialization_request()
    raw, _ = examples.storage_provider_context_document()
    _, message = examples.storage_provider_identity_document(request)
    raw.update(operation_id=request.operation_id, request_digest=request.digest)
    raw["owners"][1].update(
        target_id=request.target_id,
        archive_id=request.spec.archive_id,
        spec_version=request.spec_version,
        spec_digest=request.spec_digest,
    )
    context = decode_execution_context(encode_execution_context(raw))
    body, receipt = initialization_report(
        request, context, boot_id=examples.PROVIDER_INVENTORY_BOOT
    )
    return body, context, message, receipt


def test_initialize_stopped_report_joins_exact_new_root_and_three_distinct_stages():
    body, context, message, receipt = initialized_report()
    encoded = encode_stopped_outcome(body, context=context, message=message)
    outcome = decode_stopped_outcome(encoded, context=context, message=message)
    assert outcome.receipt == receipt
    assert outcome.initialization is not None
    assert outcome.initialization.mount_id == 41
    require_stopped_ack(
        decode_stopped_ack(encode_stopped_ack(outcome, stopped_result_columns(outcome))), outcome
    )


@pytest.mark.parametrize(
    "mismatch",
    [
        "old",
        "unknown",
        "same-process",
        "wrong-service",
        "wrong-phase",
        "missing-creator",
        "different-child",
        "different-sentinel",
        "too-early",
    ],
)
def test_incomplete_or_mismatched_initialization_never_acknowledges(mismatch):
    body, context, message, _ = initialized_report()
    phases = body["initialization"]
    if mismatch == "old":
        body["schema_version"] = 1
    elif mismatch == "unknown":
        phases["unexpected"] = "unexpected"
    elif mismatch == "same-process":
        phases["initializer"]["pid"] = body["payload"]["pid"]
    elif mismatch == "wrong-service":
        phases["creator"]["cgroup"] = phases["creator"]["cgroup"].replace(
            ".service/", "-test-abcdef012345.service/"
        )
    elif mismatch == "wrong-phase":
        phases["creator"], phases["initializer"] = phases["initializer"], phases["creator"]
    elif mismatch == "missing-creator":
        del phases["created_json"]
    elif mismatch == "different-child":
        creator = json.loads(phases["created_json"]) | {"child_inode": 32}
        phases["created_json"] = _canonical(creator).decode()
    elif mismatch == "different-sentinel":
        initialized = json.loads(phases["initialized_json"])
        initialized["identity"]["sentinel_sha256"] = "8" * 64
        phases["initialized_json"] = _canonical(initialized).decode()
    else:
        body["journal_sequence"] = 2
    with pytest.raises(ProviderStoppedOutcomeError):
        encode_stopped_outcome(body, context=context, message=message)


@pytest.fixture
def stopped_report(provider, request):
    if getattr(request, "param", None) in {"initialization", "named-initialization"}:
        body, context, message, receipt = initialized_report()
        if request.param == "named-initialization":
            for process in (
                body["payload"],
                body["initialization"]["creator"],
                body["initialization"]["initializer"],
            ):
                group = process["cgroup"]
                assert isinstance(group, str)
                process["cgroup"] = group.replace(".service/", "-test-abcdef012345.service/")
        return body, context, message, receipt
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


@pytest.mark.parametrize(
    "stopped_report",
    ["adopted", "ordinary", "revalidation", "initialization", "named-initialization"],
    indirect=True,
)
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
    original_peer = json.loads(peer)
    if "initialization" in body:
        original_peer["cgroup"] = (
            "/system.slice/hfcache-api-test-abcdef012345.service"
            if "-test-" in body["payload"]["cgroup"]
            else "/system.slice/hfcache-api.service"
        )
    binding = canonical(
        original_peer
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
        if "initialization" in body:
            prior = _append_initialization_events(
                journal, journal.lookup(message.operation_id), message, body["initialization"]
            )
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
        if "initialization" in body:
            # A consistent proof from a different unit cannot consume this admitted API peer.
            other_unit = json.loads(report)
            for process in (
                other_unit["payload"],
                other_unit["initialization"]["creator"],
                other_unit["initialization"]["initializer"],
            ):
                process["cgroup"] = (
                    "/system.slice/hfcache-storage-provider-test-fedcba012345.service/"
                    + process["cgroup"].rsplit("/", 1)[1]
                )
            variant = encode_stopped_outcome(other_unit, context=context, message=message)
            unexpected = decode_stopped_outcome(variant, context=context, message=message)
            wrong_ack = decode_stopped_ack(
                encode_stopped_ack(unexpected, stopped_result_columns(unexpected))
            )
            with pytest.raises(ProviderJournalError):
                journal._append_stopped_ack(wrong_ack, variant)
            assert snapshot(path) == before
            forged = json.loads(report)
            phases = forged["initialization"]
            creation = json.loads(phases["created_json"]) | {"creation_nonce": "f" * 64}
            phases["created_json"] = _canonical(creation).decode()
            from hfcache.storage_provider_creation import decode_created_child  # noqa: PLC0415

            changed = decode_created_child(phases["created_json"].encode())
            phases["initialized_json"] = _canonical(
                json.loads(phases["initialized_json"])
                | {"creation": creation, "creation_digest": changed.digest}
            ).decode()
            variant = encode_stopped_outcome(forged, context=context, message=message)
            variant_outcome = decode_stopped_outcome(variant, context=context, message=message)
            variant_ack = decode_stopped_ack(
                encode_stopped_ack(variant_outcome, stopped_result_columns(variant_outcome))
            )
            with pytest.raises(ProviderJournalError):
                journal._append_stopped_ack(variant_ack, variant)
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
