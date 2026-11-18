"""Actual Unix peers+local journal with explicit Root/SQL qualification substitutes."""

import base64
import json
import os
import select
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import storage_provider_broker as broker
from hfcache import storage_provider_journal as journal
from hfcache import storage_provider_transport as ipc
from hfcache.storage_provider_intake import encode_execution_intake
from hfcache.storage_provider_inventory_codec import canonical
from hfcache.storage_provider_journal import ProviderEffectJournal
from hfcache.storage_provider_stopped_ack import decode_stopped_ack
from tests.unit.test_storage_provider_broker import wait_state
from tests.unit.test_storage_provider_context_sidecar import fixture_inputs
from tests.unit.test_storage_provider_transport import peer, reply

if TYPE_CHECKING:
    from hfcache.storage_provider_bootstrap import ProviderBootstrapSettings

pytest_plugins = [
    "tests.unit.test_storage_provider_broker",
    "tests.unit.test_storage_provider_transport",
]


@pytest.fixture(autouse=True)
def isolated_owned_journal_fault_ledger(monkeypatch):
    # Only independently owned local fault cases reset their simulated process.
    # The runtime has no reset/reopen bypass for unknown native ownership.
    monkeypatch.setattr(journal, "_FD_UNCERTAIN", {})
    monkeypatch.setattr(journal, "_FD_OPAQUE", [])


SENDER = r"""
import base64,ctypes,json,socket,struct,sys
libc=ctypes.CDLL(None,use_errno=True)
if libc.prctl(38,1,0,0,0):raise SystemExit(70)
print('READY',flush=True)
for line in sys.stdin:
 raw=base64.b64decode(line.strip())
 s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);s.settimeout(4);s.connect(sys.argv[1]);s.sendall(raw)
 header=b''
 while len(header)<4:
  part=s.recv(4-len(header))
  if not part:break
  header+=part
 if len(header)==4:
  n=struct.unpack('!I',header)[0];body=b''
  while len(body)<n:
   part=s.recv(n-len(body))
   if not part:raise EOFError()
   body+=part
  print(base64.b64encode(header+body).decode(),flush=True)
 else:print('CLOSED',flush=True)
 s.close()
"""


def read_line(process):
    assert select.select([process.stdout], [], [], 5)[0]
    return process.stdout.readline().decode().strip()


def exchange(process, frame):
    process.stdin.write(base64.b64encode(frame) + b"\n")
    process.stdin.flush()
    raw = read_line(process)
    assert raw != "CLOSED"
    return ipc.decode_reply(base64.b64decode(raw))


@pytest.fixture
def wire(tmp_path, local_endpoint, fake_coordinator, monkeypatch):
    h = fake_coordinator
    intake, _, receiver, selected = fixture_inputs()
    h.bootstrap.settings = cast(
        "ProviderBootstrapSettings",
        SimpleNamespace(
            selection_digest=receiver.selection_digest,
            boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        ),
    )
    monkeypatch.setattr(h.bootstrap, "admission_epoch", lambda: selected)
    monkeypatch.setattr(h.bootstrap, "validate_protected_inputs", lambda: None)
    path = tmp_path / "journal"
    path.mkdir(mode=0o700)
    store = journal._JournalStore(path, owner_uid=os.getuid())
    h.journal._store, h.journal._bootstrap = store, h.bootstrap
    monkeypatch.setattr(
        h.journal, "lookup", lambda operation: ProviderEffectJournal.lookup(h.journal, operation)
    )
    monkeypatch.setattr(h.journal, "require_known", store.require_known)
    process = subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", SENDER, str(local_endpoint)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert process.stdin is not None
    assert process.stdout is not None
    assert process.stderr is not None
    assert read_line(process) == "READY"
    owners = []

    def receive(actual):
        owners.append(actual)
        h.coordinator.submit_received(actual)
        return reply(actual.message)

    loop = ipc._BrokerLoop(
        ipc._Endpoint(local_endpoint, owner=os.getuid(), gid=os.getgid()),
        (
            replace(
                peer(process),
                controller_id=intake.message.controller_id,
                selection_digest=receiver.selection_digest,
            ),
        ),
        lambda _message: None,
        lambda *_args: pytest.fail("legacy execution"),
        bootstrap=h.bootstrap,
        receive_execution=receive,
        receiver=h.coordinator,
    )
    try:
        yield h, store, process, loop, intake, owners
    finally:
        for received in loop._received_intakes.values():
            received.close()
        loop.close(timeout=3)
        process.stdin.close()
        process.wait(timeout=5)
        assert process.returncode == 0, process.stderr.read().decode()
        process.stdout.close()
        process.stderr.close()
        store.close()


def test_actual_received_context_is_paired_retained_and_never_effect_authority(wire):
    h, store, process, _loop, intake, owners = wire
    result = exchange(process, encode_execution_intake(intake.message, intake.context))
    assert result == reply(intake.message)
    actual = owners[0]
    assert actual.claimed
    assert h.coordinator._received_intakes[id(actual)] is actual
    item = h.coordinator._ledger.work[intake.message.operation_id]
    assert item.received is actual
    assert len(item.inventory) == 1
    assert item.inventory[0].root_inode == 9
    assert item.inventory_digest == intake.context.inventory_digest
    record = store.lookup(intake.message.operation_id)
    assert record.context is not None
    assert record.context.context == intake.context
    assert json.loads(record.context.peer_binding)["pid"] == process.pid
    h.coordinator.start()
    observation = wait_state(
        h.coordinator, intake.message.operation_id, broker.CoordinatorState.REQUIRES_CONTEXT
    )
    assert observation.context_digest == intake.context.digest
    assert observation.native_receipt is None
    assert not h.starts
    assert not h.contexts
    assert not any(hasattr(h.coordinator, name) for name in ("finish_sql", "release_effect", "ack"))
    with pytest.raises(broker.ProviderCoordinatorError):
        h.coordinator.close()


def test_exact_received_replay_keeps_primary_and_charges_new_actual_alias(wire):
    h, store, process, loop, intake, owners = wire
    frame = encode_execution_intake(intake.message, intake.context)
    exchange(process, frame)
    first = owners[0]
    charge = h.coordinator._ledger.bytes
    before = {p.name: p.read_bytes() for p in store.path.iterdir()}
    exchange(process, frame)
    second = owners[1]
    assert second is not first
    assert second.claimed
    item = h.coordinator._ledger.work[intake.message.operation_id]
    assert item.received is first
    assert item.aliases == [first, second]
    assert h.coordinator._ledger.bytes == 2 * charge
    assert len(h.coordinator._ledger.pending) == 1
    assert {p.name: p.read_bytes() for p in store.path.iterdir()} == before
    h.coordinator.submit_received(second)
    assert h.coordinator._ledger.bytes == 2 * charge
    assert loop._reserved > 0


def test_execution_replay_after_ack_retains_only_the_initial_native_owner(wire):
    h, store, process, loop, intake, owners = wire
    frame = encode_execution_intake(intake.message, intake.context)
    assert exchange(process, frame) == reply(intake.message)
    item = h.coordinator._ledger.work[intake.message.operation_id]
    # Substitute the preceding stopped-report qualification. A canonical ACK is
    # sufficient here only to exercise the transport actor's admission barrier.
    raw = canonical(
        {
            "schema_version": 1,
            "kind": "storage-provider-stopped-ack",
            "controller_id": item.message.controller_id,
            "operation_id": item.message.operation_id,
            "owner_id": item.message.owner_id,
            "request_digest": item.message.request_digest,
            "context_digest": intake.context.digest,
            "stopped_report_digest": "a" * 64,
            "committed_result_digest": "b" * 64,
        }
    )
    with h.coordinator._condition:
        item.stopped_ack = decode_stopped_ack(len(raw).to_bytes(4, "big") + raw)
    before = {path.name: path.read_bytes() for path in store.path.iterdir()}
    charge = loop._reserved
    for _ in range(ipc.MAX_QUEUE + 1):
        assert exchange(process, frame).phase == "uncertain"
    assert loop._reserved == charge
    (original,) = owners
    assert loop._received_intakes == {id(original): original}
    assert item.aliases == owners
    assert {path.name: path.read_bytes() for path in store.path.iterdir()} == before


@pytest.mark.parametrize("boundary", ["queue", "journal", "partial"])
def test_refused_received_admission_retains_actual_owner_and_never_executes(
    wire, monkeypatch, boundary
):
    h, store, process, loop, intake, owners = wire
    if boundary == "queue":
        monkeypatch.setattr(broker, "MAX_CONTEXT_BYTES", 1)
    elif boundary == "journal":
        store.max_bytes = 1
    else:
        native = store._publish

        def publish(name, raw):
            if name.endswith(".admit.json"):
                reason = "owned pair interrupted"
                raise OSError(reason)
            native(name, raw)

        monkeypatch.setattr(store, "_publish", publish)
    result = exchange(process, encode_execution_intake(intake.message, intake.context))
    assert result.phase == "uncertain"
    assert len(owners) == 1
    actual = owners[0]
    assert loop._received_intakes[id(actual)] is actual
    assert actual._peer_pin.descriptor >= 0
    assert loop._reserved > 0
    assert not h.contexts
    assert not h.starts
    if boundary == "queue":
        assert not actual.claimed
        assert h.coordinator._ledger.bytes == 0
        assert not h.coordinator._received_intakes
    else:
        assert actual.claimed
        assert h.coordinator._received_intakes[id(actual)] is actual
        assert h.coordinator._ledger.bytes > 0
        assert (
            h.coordinator.snapshot(intake.message.operation_id).state
            == broker.CoordinatorState.REQUIRES_RECONCILIATION
        )
    if boundary == "partial":
        assert len(tuple(store.path.iterdir())) == 1
        assert store.inspect().unresolved_names
    else:
        assert not tuple(store.path.iterdir())


def test_received_unknown_custody_refuses_coordinator_metadata_before_bootstrap(wire, monkeypatch):
    h, _store, process, _loop, intake, owners = wire
    exchange(process, encode_execution_intake(intake.message, intake.context))
    actual = owners[0]
    monkeypatch.setattr(
        h.bootstrap,
        "validate",
        lambda: pytest.fail("bootstrap reopened before receipt custody gate"),
    )

    def refused():
        reason = "owned receipt is uncertain"
        raise ipc.ProviderTransportError(reason)

    monkeypatch.setattr(actual, "require_known", refused)
    with pytest.raises(ipc.ProviderTransportError, match="owned receipt is uncertain"):
        h.coordinator.start()
    assert h.coordinator.lifecycle().actor_started is False
    assert h.coordinator.snapshot(intake.message.operation_id).native_receipt is None


def test_actual_claimed_receipt_checks_detected_journal_close_loss_before_peer_io(
    wire, tmp_path, monkeypatch
):
    h, store, process, _loop, intake, owners = wire
    exchange(process, encode_execution_intake(intake.message, intake.context))
    actual = owners[0]
    native_close, native_open, native_stat = os.close, os.open, os.fstat
    target = store.path / (intake.message.operation_id + ".admit.json")
    replacement = -1

    def closing(number):
        nonlocal replacement
        if replacement < 0 and Path(f"/proc/self/fd/{number}").readlink() == target:
            native_close(number)
            replacement = native_open(
                tmp_path / "owned-replacement", os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600
            )
            if replacement != number:
                os.dup2(replacement, number, inheritable=False)
                native_close(replacement)
                replacement = number
            reason = "owned journal close escaped after slot reuse"
            raise RuntimeError(reason)
        return native_close(number)

    with monkeypatch.context() as patch:
        patch.setattr(journal.os, "close", closing)
        with pytest.raises(journal.ProviderJournalCustodyError):
            store._read(target.name, journal.MAX_ADMISSION_BYTES)
    try:
        assert replacement in journal._FD_UNCERTAIN
        assert native_stat(replacement)
        with monkeypatch.context() as patch:
            opened = []

            def opening(*args, **kwargs):
                opened.append(args[0])
                return native_open(*args, **kwargs)

            patch.setattr(ipc.os, "open", opening)
            with pytest.raises(journal.ProviderJournalError, match="descriptor-uncertain"):
                actual.validate_retained()
            assert not opened
        assert native_stat(replacement)
        assert h.coordinator._received_intakes[id(actual)] is actual
        assert h.coordinator.snapshot(intake.message.operation_id).native_receipt is None
    finally:
        native_close(replacement)
        # Test alone owns explicit replacement cleanup. Runtime exposes no reset.
        monkeypatch.setattr(journal, "_FD_UNCERTAIN", {})
