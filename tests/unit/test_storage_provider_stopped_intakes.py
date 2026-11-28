"""Real local transport and journal custody for retirement of a stopped operation."""

import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import storage_provider_broker as broker
from hfcache import storage_provider_owner_registration as registration
from hfcache import storage_provider_transport as ipc
from hfcache.storage_provider_broker import CoordinatorState
from hfcache.storage_provider_intake import encode_checkpoint_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import ProviderInventoryScope, canonical
from hfcache.storage_provider_journal import ProviderEffectJournal, _JournalStore
from hfcache.storage_provider_native_receiver import ProtectedNativeProviderReceiver
from hfcache.storage_provider_original_checkpoint import (
    OriginalCheckpointReply,
    decode_original_checkpoint,
    encode_original_checkpoint,
    encode_original_checkpoint_reply,
    original_checkpoint_observation,
)
from hfcache.storage_provider_owner_registration import (
    _NATIVE_READY_EVIDENCE,
    _NATIVE_UNMOUNT_READY_EVIDENCE,
    _native_readiness_message,
)
from hfcache.storage_provider_protocol import _canonical as native_canonical
from hfcache.storage_provider_protocol import encode_request
from hfcache.storage_provider_received_intake import ReceivedProviderIntakeError
from hfcache.storage_provider_stopped_ack import (
    decode_stopped_ack,
    encode_stopped_ack,
    encode_stopped_completion_query,
    stopped_completion_evidence,
    stopped_result_columns,
)
from hfcache.storage_provider_stopped_outcome import decode_stopped_outcome, encode_stopped_outcome
from tests.unit.test_storage_provider_inventory import (  # noqa: F401 - pytest fixture
    known_original,
    publication,
)
from tests.unit.test_storage_provider_journal import epoch
from tests.unit.test_storage_provider_original_checkpoint_sql import (
    checkpoint_facts,
    claim_original,
    insert_checkpoint,
)
from tests.unit.test_storage_provider_owner_registration import (
    _ensure_locks_released,
    _ensure_locks_still_held,
    _peer,
)
from tests.unit.test_storage_provider_received_broker import SENDER, exchange, read_line
from tests.unit.test_storage_provider_state import admitted
from tests.unit.test_storage_provider_transport import reply

if TYPE_CHECKING:
    from hfcache.storage_provider_bootstrap import ProviderBootstrapSettings

pytest_plugins = [
    "tests.unit.test_storage_provider_broker",
    "tests.unit.test_storage_provider_state",
    "tests.unit.test_storage_provider_transport",
]

SHARE_LOCKS = """
import array, ctypes, fcntl, os, socket, sys
if ctypes.CDLL(None, use_errno=True).prctl(38, 1, 0, 0, 0):
    raise SystemExit(70)
registration_endpoint, startup, sql, packet = sys.argv[2:]
originals = [os.open(path, os.O_RDWR | os.O_CLOEXEC) for path in (startup, sql)]
for fd in originals:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as connection:
    connection.connect(registration_endpoint)
    rights = array.array("i", originals)
    connection.sendmsg([bytes.fromhex(packet)], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, rights)])
"""


def _defer_execution_reply(loop, process, frame, monkeypatch):
    """Delay selector consumption of a real result after the dispatch has finished."""
    results, ready = [], threading.Event()
    put = loop._done.put

    def capture(result):
        work, _ = result
        if work.intake is None:
            put(result)
            return
        results.append(result)
        ready.set()

    with monkeypatch.context() as hold:
        hold.setattr(loop._done, "put", capture)
        assert process.stdin is not None
        process.stdin.write(base64.b64encode(frame) + b"\n")
        process.stdin.flush()
        assert ready.wait(3)
    return results


def _managed_wire_claim(owned):
    sql = owned[-1]
    operation = admitted(owned, key="managed-retirement")
    owner = "2" * 32
    initial, _ = publication(sql, operation, owner)
    message = initial.facts.message
    selected, selection = epoch(message)
    scope = ProviderInventoryScope(
        message.controller_id, selection, hashlib.sha256(selected).hexdigest()
    )
    context = sql.claim_with_context(
        operation.operation_id, owner, message.request_digest, scope=scope
    )
    assert context is not None
    result, _ = publication(sql, operation, owner, context=context)
    original_receipt = json.loads(result.facts.receipt.canonical_bytes)
    evidence = native_canonical({"owned_fixture": "a" * 12000})
    receipt = ipc.decode_reply(
        ipc.encode_reply(
            original_receipt
            | {
                "evidence_json": evidence.decode(),
                "evidence_digest": hashlib.sha256(evidence).hexdigest(),
            }
        )
    )
    return message, selected, selection, context, receipt


def _original_wire_claim(provider, boot):
    _, sql, operation = claim_original(provider)
    facts = checkpoint_facts(sql, operation)
    message = facts.message
    selected, selection = epoch(message)
    scope = ProviderInventoryScope(
        message.controller_id, selection, hashlib.sha256(selected).hexdigest()
    )
    facts = decode_original_checkpoint(
        encode_original_checkpoint(
            json.loads(facts.canonical_bytes)
            | {"selection_digest": selection, "epoch_digest": scope.epoch_digest, "boot_id": boot},
            message=message,
        ),
        message=message,
    )
    insert_checkpoint(sql, facts)
    context = sql.claim_with_context(
        operation.operation_id, message.owner_id, message.request_digest, scope=scope
    )
    assert context is not None
    result, _ = publication(
        sql, operation, message.owner_id, physical=("0x11", "9"), context=context
    )
    return message, selected, selection, context, result.facts.receipt, facts


@pytest.fixture
def stopped_wire(  # noqa: PLR0912,PLR0913,PLR0915 - join actual transport, SQLite and journal custody
    *, tmp_path, local_endpoint, fake_coordinator, provider, monkeypatch, request
):
    h = fake_coordinator
    mode = getattr(request, "param", None)
    managed = mode == "managed"
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if managed:
        message, selected, selection, context, receipt = _managed_wire_claim(
            request.getfixturevalue("known_original")
        )
        facts = None
    else:
        message, selected, selection, context, receipt, facts = _original_wire_claim(provider, boot)
    scope = context.scope
    h.bootstrap.settings = cast(
        "ProviderBootstrapSettings", SimpleNamespace(selection_digest=selection, boot_id=boot)
    )
    monkeypatch.setattr(h.bootstrap, "admission_epoch", lambda: selected)
    monkeypatch.setattr(h.bootstrap, "validate_protected_inputs", lambda: None)
    path = tmp_path / "journal"
    path.mkdir(mode=0o700)
    journal = _JournalStore(path, owner_uid=os.getuid())
    h.journal._store, h.journal._bootstrap = journal, h.bootstrap
    monkeypatch.setattr(
        h.journal, "lookup", lambda operation: ProviderEffectJournal.lookup(h.journal, operation)
    )
    monkeypatch.setattr(h.journal, "require_known", journal.require_known)
    packet = registration.ProviderOwnerRegistration(scope, boot)
    paths = tmp_path / "api.lock", tmp_path / ".owner.lock"
    for lock in paths:
        lock.touch(mode=0o600)
    registered_at = local_endpoint.with_name("owner.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as service_socket:
        service_socket.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        service_socket.bind(str(registered_at))
        service_socket.listen(1)
        service_socket.settimeout(5)
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                SHARE_LOCKS + SENDER,
                str(local_endpoint),
                str(registered_at),
                *map(str, paths),
                packet.encode().hex(),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        locks = None
        try:
            assert read_line(process) == "READY"
            peer = _peer(process.pid, packet)
            connection, _ = service_socket.accept()
            with connection:
                connection.settimeout(3)
                locks = registration._receive_owner_locks(
                    connection, peer, packet, paths=paths, sql_inode=paths[1].stat().st_ino
                )
            # Substitute the installed Root listener constructor. Registration,
            # operation pins, and native transport selectors remain genuine.
            listener = registration.ProtectedProviderOwnerListener.__new__(
                registration.ProtectedProviderOwnerListener
            )
            listener._bootstrap, listener._peer, listener._epoch = h.bootstrap, peer, selected
            listener._pid, listener._mutex, listener._packet = os.getpid(), threading.Lock(), packet
            listener._registration, listener._inspection = locks, None
            owner_type = registration.ProtectedNativeIssuerService
            listener._issuer = owner_type.__new__(owner_type)
            if managed:
                listener._paths, listener._sql_inode = paths, paths[1].stat().st_ino

                def require_registration_peer(_self, bootstrap, registered):
                    assert bootstrap is h.bootstrap
                    assert registered == peer

                monkeypatch.setattr(
                    owner_type, "require_registration_peer", require_registration_peer
                )

            def receive(actual):
                h.coordinator.submit_received(actual)
                return reply(actual.message)

            loop = ipc._BrokerLoop(
                ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
                (peer,),
                lambda _message: None,
                lambda *_args: pytest.fail("legacy execution"),
                bootstrap=h.bootstrap,
                receive_execution=receive,
                receiver=h.coordinator,
                original_listener=listener,
            )
            deferred = []
            try:
                checkpoint, original = None, None
                if not managed:
                    assert facts is not None
                    checkpoint = encode_checkpoint_intake(message)
                    assert exchange(process, checkpoint).phase == "accepted"
                    item = h.coordinator._ledger.work[message.operation_id]
                    original = item.original
                    assert original is listener._inspection is loop._registered_inspection
                    with h.coordinator._condition:
                        h.coordinator._active = h.coordinator._ledger.pending.popleft()
                        # Supply owned SQLite checkpoint facts in place of the
                        # unavailable native original-inspection process.
                        item.original_reply = OriginalCheckpointReply(facts, "d" * 64)
                        item.state = CoordinatorState.AWAITING_SQL
                    observation = encode_request(original_checkpoint_observation(message))
                    readback = exchange(process, observation)
                    assert readback.evidence_bytes == encode_original_checkpoint_reply(
                        item.original_reply
                    )
                    assert item.original is original
                execution = encode_execution_intake(message, context)
                assert exchange(process, execution).phase == "running"
                item = h.coordinator._ledger.work[message.operation_id]
                if managed:
                    with h.coordinator._condition:
                        h.coordinator._active = h.coordinator._ledger.pending.popleft()
                elif mode == "deferred":
                    deferred = _defer_execution_reply(loop, process, execution, monkeypatch)
                else:
                    assert exchange(process, execution).phase == "running"
                event = journal.append_native(receipt, expected_sequence=0)
                revalidation = (
                    {
                        "revalidation": {
                            "mount_id": 42,
                            "realization_operation_id": "e" * 32,
                            "realization_ack_digest": "f" * 64,
                        },
                    }
                    if managed
                    else {}
                )
                report = encode_stopped_outcome(
                    {
                        "schema_version": 1,
                        "kind": "storage-provider-stopped-outcome",
                        "boot_id": boot,
                        "context_digest": context.digest,
                        "journal_sequence": event.sequence,
                        "journal_event_digest": event.digest,
                        "payload": {
                            "pid": 2048,
                            "start_ticks": 40020,
                            "cgroup": "/system.slice/hfcache-storage-provider.service/payload-"
                            + message.operation_id
                            + "-validate",
                        },
                        "receipt_json": receipt.canonical_bytes.decode(),
                    }
                    | revalidation,
                    context=context,
                    message=message,
                )
                outcome = decode_stopped_outcome(report, context=context, message=message)
                with h.coordinator._condition:
                    item.native_receipt, item.stopped_outcome = receipt, report
                    item.state = CoordinatorState.AWAITING_SQL
                ack_frame = encode_stopped_ack(outcome, stopped_result_columns(outcome))
                if managed:
                    assert (
                        exchange(process, encode_stopped_completion_query(ack_frame)).phase
                        == "running"
                    )
                    assert item.stopped_ack is None
                if deferred:
                    # The child is blocked waiting for that execution reply.
                    # Model its exact ACK while keeping real dispatch pending.
                    item.stopped_ack = decode_stopped_ack(ack_frame)
                else:
                    assert exchange(process, ack_frame).phase == "accepted"
                # Test only the retirement after acknowledged durability. The
                # protected executor/cohort proof cannot be supplied locally.
                if mode != "awaiting-publication":
                    item.stopped_ack_proof = journal._append_stopped_ack(item.stopped_ack, report)
                    item.state, item.intakes_retiring = CoordinatorState.FINALIZING, True
                h.coordinator._actor_identity = threading.get_ident()
                with monkeypatch.context() as actor:
                    if managed:
                        actor.setattr(h.coordinator, "_thread", threading.current_thread())
                    yield SimpleNamespace(
                        coordinator=h.coordinator,
                        loop=loop,
                        listener=listener,
                        locks=locks,
                        item=item,
                        original=original,
                        paths=paths,
                        process=process,
                        ack_frame=ack_frame,
                        checkpoint=checkpoint,
                        execution=execution,
                        journal=journal,
                        deferred=deferred,
                        lease_context=h.bootstrap.mutation_lock,
                    )
            finally:
                if deferred:
                    loop._done.put(deferred.pop())
                    loop._wake()
                for actual in loop._received_intakes.values():
                    actual.close()
                if listener._inspection is not None:
                    listener._inspection._peer.close()
                loop.close(timeout=3)
        finally:
            if locks is not None:
                locks.close()
            assert process.stdin is not None
            process.stdin.close()
            process.wait(timeout=5)
            assert process.stderr is not None
            assert process.returncode == 0, process.stderr.read().decode()
            assert process.stdout is not None
            process.stdout.close()
            process.stderr.close()
            journal.close()
            _ensure_locks_released(paths)


def test_durable_ack_retires_one_operation_pins_and_charges_and_preserves_owner(stopped_wire):
    h = stopped_wire
    proof = h.item.stopped_ack_proof
    charge = sum(work.reserved for work in h.loop._retained_charges.values())
    assert charge == h.loop._reserved > 0
    assert len(h.loop._retained_charges) == 3
    assert exchange(h.process, h.ack_frame).phase == "accepted"
    wrong = canonical(json.loads(h.ack_frame[4:]) | {"committed_result_digest": "e" * 64})
    assert exchange(h.process, len(wrong).to_bytes(4, "big") + wrong).phase == "uncertain"
    assert exchange(h.process, h.checkpoint).phase == "uncertain"
    assert exchange(h.process, h.execution).phase == "uncertain"
    assert h.item.stopped_ack_proof is proof

    h.loop._retire_stopped_receipts(h.coordinator, h.item, _key=h.coordinator._received_key)
    assert h.item.intakes_retired
    assert h.item.original is h.listener._inspection is h.loop._registered_inspection is None
    assert h.listener._registration is h.locks
    assert not h.loop._received_intakes
    assert not h.coordinator._received_intakes
    assert not h.loop._retained_charges
    assert h.original._peer.descriptor == -1
    assert all(receipt._peer_pin.descriptor == -1 for receipt in h.item.aliases)
    h.locks.validate()
    _ensure_locks_still_held(h.paths)
    assert exchange(h.process, h.ack_frame).phase == "accepted"
    assert h.loop._reserved == 0
    with pytest.raises(ipc.ProviderTransportError):
        h.loop._retire_stopped_receipts(h.coordinator, h.item, _key=h.coordinator._received_key)
    assert h.loop._reserved == 0
    assert h.journal.lookup(h.item.message.operation_id).stopped_ack == proof


def test_transport_closes_new_intake_before_allocating_receipts_and_keeps_ack(stopped_wire):
    h = stopped_wire
    originals = tuple(h.loop._received_intakes.values())
    inspection = h.loop._registered_inspection
    with h.loop._admission_mutex, pytest.raises(ipc.ProviderTransportError, match="transport-busy"):
        h.loop.stop_admission(timeout=0.01)
    assert not h.loop._admitting
    h.loop.stop_admission(timeout=1)
    assert not h.loop._admitting
    assert exchange(h.process, h.checkpoint).phase == "uncertain"
    assert exchange(h.process, h.execution).phase == "uncertain"
    query = encode_stopped_completion_query(h.ack_frame)
    assert exchange(h.process, query).phase == "running"
    assert exchange(h.process, h.ack_frame).phase == "accepted"
    assert tuple(h.loop._received_intakes.values()) == originals
    assert h.loop._registered_inspection is inspection
    assert h.loop._registered_inspection is h.original


def test_live_unix_readiness_joins_registration_policy_and_admission(stopped_wire, monkeypatch):
    h = stopped_wire
    receiver = object.__new__(ProtectedNativeProviderReceiver)
    receiver._coordinator, receiver._listener = h.coordinator, h.listener
    issuer = h.listener._issuer
    manager_lock = threading.RLock()
    issuer._pid = os.getpid()
    issuer._bus = SimpleNamespace(_mutex=manager_lock, validate=lambda: None)
    receiver._issuer = issuer
    receiver._registration = h.locks
    receiver._started, receiver._draining, receiver._failed = True, False, False
    server = object.__new__(ipc.ProviderBrokerServer)
    server._loop = h.loop
    receiver._server = server
    monkeypatch.setattr(receiver, "_owner", lambda: None)
    monkeypatch.setattr(
        h.coordinator, "lifecycle", lambda: SimpleNamespace(actor_alive=True, accepting=True)
    )
    monkeypatch.setattr(h.loop, "dispatch", receiver._control)
    version, digest = 1, "c" * 64
    monkeypatch.setattr(
        h.coordinator.bootstrap.settings,
        "scope",
        SimpleNamespace(approved_policies=((version, digest),)),
        raising=False,
    )
    packet = h.locks.registration
    message = _native_readiness_message(packet, (version, digest), "4" * 32)
    with manager_lock:
        busy = exchange(h.process, encode_request(message))
    assert busy.phase == "refused"
    assert busy.error_code == "HFMNT010"
    assert busy.evidence_bytes is None
    response = exchange(h.process, encode_request(message))
    assert response.owner_id == message.owner_id
    assert response.phase == "observed"
    assert response.evidence_bytes == _NATIVE_READY_EVIDENCE
    selected = _native_readiness_message(
        packet, (version, digest), "6" * 32, unmount_readiness=True
    )
    monkeypatch.setattr(receiver, "_ordinary_unmount_ready", lambda: True)
    selected_response = exchange(h.process, encode_request(selected))
    assert selected_response.operation_id == selected.operation_id
    assert selected_response.owner_id == selected.owner_id
    assert selected_response.request_digest == selected.request_digest
    assert selected_response.evidence_bytes == _NATIVE_UNMOUNT_READY_EVIDENCE
    assert exchange(h.process, encode_request(message)).evidence_bytes == _NATIVE_READY_EVIDENCE
    monkeypatch.setattr(receiver, "_ordinary_unmount_ready", lambda: False)
    assert exchange(h.process, encode_request(selected)).evidence_bytes == _NATIVE_READY_EVIDENCE
    wrong = _native_readiness_message(packet, (version + 1, digest), "5" * 32)
    assert exchange(h.process, encode_request(wrong)).phase == "uncertain"
    h.loop.stop_admission(timeout=1)
    assert exchange(h.process, encode_request(message)).phase == "refused"
    assert exchange(h.process, encode_request(selected)).phase == "refused"


@pytest.mark.parametrize("stopped_wire", ["managed"], indirect=True)
def test_managed_single_wire_receipt_larger_than_intake_finalizes_and_preserves_registration(
    stopped_wire, monkeypatch
):
    h = stopped_wire
    item = h.item
    (primary,) = item.aliases
    assert item.original is h.listener._inspection is h.loop._registered_inspection is None
    assert len(h.loop._retained_charges) == 1
    assert h.loop._reserved == primary._work.reserved > 0
    charged = item.charge
    remaining = charged - broker._STOPPED_RECEIPT_BYTES
    proof = item.stopped_ack_proof
    assert proof is not None
    query = encode_stopped_completion_query(h.ack_frame)
    assert exchange(h.process, query).phase == "running"
    assert (
        len(item.stopped_outcome)
        + len(item.native_receipt.canonical_bytes)
        + len(item.message.canonical_bytes)
        + len(item.stopped_ack.canonical_bytes)
        + broker._RECEIVED_METADATA_BYTES
        > remaining
    )

    # The finite ledger must leave no partial work if only the incoming bytes
    # would fit. A known receipt can be sized without creating a new owner.
    with monkeypatch.context() as limited:
        limited.setattr(broker, "MAX_CONTEXT_BYTES", remaining)
        ledger = broker._WorkLedger()
        with pytest.raises(broker.ProviderCoordinatorError):
            ledger.retain_received(primary)
        assert not ledger.work
        assert not ledger.pending
        assert ledger.bytes == 0

    h.loop._retire_stopped_receipts(h.coordinator, item, _key=h.coordinator._received_key)
    assert primary._peer_pin.descriptor == -1
    assert h.listener._registration is h.locks
    assert not h.loop._received_intakes
    assert not h.coordinator._received_intakes
    assert not h.loop._retained_charges
    assert exchange(h.process, h.ack_frame).phase == "accepted"
    assert h.loop._reserved == 0

    # This fixture has no installed archive lease or payload; the live
    # receipt pins, issuer locks and durable journal above are real owners.
    context = item.lease_context = h.lease_context()
    lease = item.lease = context.__enter__()
    release_events = []
    monkeypatch.setattr(lease, "_require_owned_release", lambda: release_events.append("release"))
    monkeypatch.setattr(lease, "_require_known_close", lambda: release_events.append("closed"))
    item.managed_mount = SimpleNamespace(_received=primary)
    h.coordinator._finalize_stopped_work(item)
    assert item.state is CoordinatorState.COMPLETED
    assert item.managed_mount is item.received is item.lease is item.lease_context is None
    assert item.charge < charged
    assert h.coordinator._ledger.bytes == item.charge
    assert release_events == ["release", "closed"]
    assert context.exited == 1
    assert exchange(h.process, h.ack_frame).phase == "accepted"
    _assert_completed_on_wire(h, query, proof)
    h.locks.validate()
    _ensure_locks_still_held(h.paths)


def _assert_completed_on_wire(h, query, proof):
    receipt = exchange(h.process, query)
    assert receipt.phase == "observed"
    assert receipt.evidence_bytes == stopped_completion_evidence(proof.acknowledgement)
    wrong = canonical(json.loads(h.ack_frame[4:]) | {"committed_result_digest": "e" * 64})
    wrong_query = encode_stopped_completion_query(len(wrong).to_bytes(4, "big") + wrong)
    assert exchange(h.process, wrong_query).phase == "uncertain"


@pytest.mark.parametrize("stopped_wire", ["deferred"], indirect=True)
def test_receipt_retirement_precedes_real_selector_completion_without_double_refund(stopped_wire):
    h = stopped_wire
    (delayed,) = h.deferred
    work, _ = delayed
    assert work is h.item.aliases[-1]._work
    assert h.loop._inflight == 1
    assert id(work) not in h.loop._retained_charges
    assert h.loop._reserved == work.reserved + sum(
        pending.reserved for pending in h.loop._retained_charges.values()
    )
    h.loop._retire_stopped_receipts(h.coordinator, h.item, _key=h.coordinator._received_key)
    assert h.item.intakes_retired
    assert not h.loop._retained_charges
    h.loop._done.put(h.deferred.pop())
    h.loop._wake()
    assert ipc.decode_reply(base64.b64decode(read_line(h.process))).phase == "running"
    assert exchange(h.process, h.ack_frame).phase == "accepted"
    assert h.loop._inflight == 0
    assert h.loop._reserved == 0


@pytest.mark.parametrize("stopped_wire", ["awaiting-publication"], indirect=True)
def test_ack_replay_during_durable_publication_keeps_first_wire_owner(stopped_wire, monkeypatch):
    h = stopped_wire
    first_acknowledgement = h.item.stopped_ack
    entered, release = threading.Event(), threading.Event()
    # Substitute only native executor binding. The coordinator and its journal
    # append path still exercise the same ACK from the selected real wire peer.
    h.item.qualification = SimpleNamespace(_validate_binding=lambda **_kwargs: None)
    h.item.cohort = SimpleNamespace(validate=lambda: None)

    def append_ack(acknowledgement, report):
        assert acknowledgement is first_acknowledgement
        entered.set()
        assert release.wait(5)
        return h.journal._append_stopped_ack(acknowledgement, report)

    def persist():
        h.coordinator._actor_identity = threading.get_ident()
        h.coordinator._persist_stopped_ack(h.item)

    monkeypatch.setattr(h.coordinator.journal, "_append_stopped_ack", append_ack)
    with ThreadPoolExecutor(max_workers=1) as native_actor:
        pending = native_actor.submit(persist)
        try:
            assert entered.wait(3)
            assert exchange(h.process, h.ack_frame).phase == "accepted"
            assert h.item.stopped_ack is first_acknowledgement
            assert h.journal.lookup(h.item.message.operation_id).stopped_ack is None
        finally:
            release.set()
        pending.result(timeout=5)
    assert h.item.state is CoordinatorState.FINALIZING
    assert h.item.stopped_ack_proof == h.journal.lookup(h.item.message.operation_id).stopped_ack


def test_uncertain_alias_close_retains_original_registration_and_all_transport_charges(
    stopped_wire,
    monkeypatch,
):
    h = stopped_wire
    primary, alias = h.item.aliases
    faulty_pin = alias._peer_pin
    exceptional_fd = faulty_pin.descriptor
    initial = h.loop._received_intakes.copy()
    charge = h.loop._reserved
    expected_original = os.fstat(h.original._peer.descriptor)
    native_close = os.close
    retiring_thread = threading.get_ident()
    attempts = []

    def interrupted_close(descriptor):
        native_close(descriptor)
        if descriptor == exceptional_fd and threading.get_ident() == retiring_thread:
            attempts.append(descriptor)
            reason = "owned test close reports failure after releasing descriptor"
            raise OSError(reason)

    try:
        with monkeypatch.context() as fault:
            fault.setattr(ipc.os, "close", interrupted_close)
            with pytest.raises(ReceivedProviderIntakeError):
                h.loop._retire_stopped_receipts(
                    h.coordinator, h.item, _key=h.coordinator._received_key
                )
        assert attempts == [exceptional_fd]
        assert faulty_pin._uncertain == (exceptional_fd,)
        assert primary._peer_pin.descriptor == -1
        assert os.fstat(h.original._peer.descriptor) == expected_original
        assert h.loop._received_intakes == h.coordinator._received_intakes == initial
        assert h.listener._inspection is h.original is h.item.original
        assert h.listener._registration is h.locks
        assert not h.item.intakes_retired
        assert h.loop._reserved == charge
        assert not h.loop._released_charge
        _ensure_locks_still_held(h.paths)
    finally:
        # The injected close actually released this test-owned slot. Confine
        # the fault teardown to that one pin and leave all real close paths live.
        if attempts:
            assert faulty_pin._uncertain == (exceptional_fd,)
            faulty_pin._uncertain = ()
            ipc._PIN_OWNERS.discard(faulty_pin)


def test_stopped_receipts_refuse_other_operation_before_any_close(stopped_wire):
    h = stopped_wire
    primary, alias = h.item.aliases
    expected = tuple(
        os.fstat(pin.descriptor) for pin in (primary._peer_pin, alias._peer_pin, h.original._peer)
    )
    saved = h.item.message
    try:
        h.item.message = ipc.decode_request(
            ipc.encode_request(
                {
                    "schema_version": 1,
                    "controller_id": saved.controller_id,
                    "operation_id": "a" * 32,
                    "owner_id": saved.owner_id,
                    "request_digest": saved.request_digest,
                    "command": "observe",
                }
            )
        )
        with pytest.raises(ipc.ProviderTransportError):
            h.loop._retire_stopped_receipts(h.coordinator, h.item, _key=h.coordinator._received_key)
    finally:
        h.item.message = saved
    assert not h.item.intakes_retired
    assert expected == tuple(
        os.fstat(pin.descriptor) for pin in (primary._peer_pin, alias._peer_pin, h.original._peer)
    )
