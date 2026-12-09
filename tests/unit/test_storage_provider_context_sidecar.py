"""Owned local data/journal tests; no Root, sole-SQL issuer or effects."""

import base64
import hashlib
import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from hfcache import storage_provider_context_sidecar as codec
from hfcache import storage_provider_journal as journal
from hfcache.storage_provider_context_sidecar import (
    ProviderContextSidecarError,
    ProviderJournalReceiver,
    decode_context_sidecar,
    encode_context_sidecar,
    require_context_admission,
)
from hfcache.storage_provider_intake import decode_execution_intake, encode_execution_intake
from hfcache.storage_provider_inventory_codec import (
    canonical,
    decode_execution_context,
    encode_execution_context,
)
from tests.fixtures.examples import (
    storage_provider_context_document,
    storage_provider_context_sidecar,
)
from tests.unit.test_storage_provider_journal import BOOT, epoch, snapshot


def fixture_inputs(*, schema=16):
    document, message = storage_provider_context_document()
    selected, selection = epoch(message, schema=schema)
    document.update(selection_digest=selection, epoch_digest=hashlib.sha256(selected).hexdigest())
    context = decode_execution_context(encode_execution_context(document))
    intake = decode_execution_intake(encode_execution_intake(message, context))
    pid, birth = journal._process_start()
    receiver = ProviderJournalReceiver(pid, birth, BOOT, selection, context.scope.epoch_digest)
    names = ("cgroup", "ipc", "mnt", "net", "pid", "user", "uts")
    peer = {
        "profile": "native",
        "qualification_digest": "a" * 64,
        "controller_id": message.controller_id,
        "selection_digest": selection,
        "epoch_digest": context.scope.epoch_digest,
        "boot_id": BOOT,
        "pid": 111,
        "start_ticks": 1,
        "uid": 1000,
        "gid": 1000,
        "groups": [1000],
        "cgroup": "/example.service",
        "namespaces": [[name, 1, index + 1] for index, name in enumerate(names)],
        "security_label_base64": base64.b64encode(b"test_u:test_r:test_t:s0").decode(),
        "endpoint_identity": [1, 2, 0o140660, 0, 1000, 1],
        "receiver_process": [pid, birth],
        "receiver_namespaces": [[name, 2, index + 1] for index, name in enumerate(names)],
    }
    return intake, canonical(peer), receiver, selected


def raw_sidecar():
    intake, peer, receiver, _ = fixture_inputs()
    return encode_context_sidecar(
        admission_digest="a" * 64, intake=intake, peer_binding=peer, receiver=receiver
    )


def rehash(value):
    value["sha256"] = hashlib.sha256(codec._canonical(value["body"])).hexdigest()
    return codec._canonical(value)


def test_closed_sidecar_exact_linkage_and_inert_data():
    intake, peer, receiver, selected = fixture_inputs()
    raw = encode_context_sidecar(
        admission_digest="a" * 64, intake=intake, peer_binding=peer, receiver=receiver
    )
    value = decode_context_sidecar(raw)
    assert value.context == intake.context
    assert value.peer_binding == peer
    assert not raw.endswith(b"\n")
    assert len(json.loads(raw)["body"]) == 9
    require_context_admission(
        value,
        intake.message,
        admission_digest="a" * 64,
        selected_epoch=selected,
        selection_digest=receiver.selection_digest,
        boot_id=BOOT,
        process_id=receiver.process_id,
        process_start=receiver.process_start,
    )
    assert not any(
        hasattr(value, name)
        for name in ("release_effect", "commit_guard", "validate_retained", "finish_sql")
    )


@pytest.mark.parametrize(
    "change",
    [
        "extra",
        "missing",
        "version",
        "kind",
        "admission",
        "intake",
        "context",
        "peer",
        "receiver",
        "epoch",
        "bool",
        "newline",
        "duplicate",
        "oversize",
    ],
)
def test_sidecar_refuses_malformed_or_mislinked_data(change):  # noqa: PLR0912 - closed hostile-field matrix
    raw = raw_sidecar()
    value = json.loads(raw)
    body = value["body"]
    if change == "extra":
        body["extra"] = None
    elif change == "missing":
        del body["peer_json"]
    elif change == "version":
        body["schema_version"] = True
    elif change == "kind":
        body["kind"] = "storage-provider-execution-context"
    elif change == "admission":
        body["admission_digest"] = "bad"
    elif change == "intake":
        body["intake_digest"] = "bad"
    elif change == "context":
        body["context_digest"] = "b" * 64
    elif change == "peer":
        body["peer_digest"] = "b" * 64
    elif change == "receiver":
        body["receiver"]["process_id"] += 1
    elif change == "epoch":
        body["receiver"]["epoch_digest"] = "b" * 64
    elif change == "bool":
        body["receiver"]["process_start"] = True
    if change == "newline":
        changed = raw + b"\n"
    elif change == "duplicate":
        changed = raw.replace(b'"sha256":', b'"sha256":"x","sha256":', 1)
    elif change == "oversize":
        changed = b" " * (codec.MAX_CONTEXT_SIDECAR_BYTES + 1)
    else:
        changed = rehash(value)
    with pytest.raises(ProviderContextSidecarError):
        decode_context_sidecar(changed)


@pytest.mark.parametrize(
    "field",
    [
        "admission_digest",
        "selected_epoch",
        "selection_digest",
        "boot_id",
        "process_id",
        "process_start",
    ],
)
def test_paired_admission_scope_must_be_exact(field):
    intake, peer, receiver, selected = fixture_inputs()
    value = decode_context_sidecar(
        encode_context_sidecar(
            admission_digest="a" * 64, intake=intake, peer_binding=peer, receiver=receiver
        )
    )
    arguments = {
        "admission_digest": "a" * 64,
        "selected_epoch": selected,
        "selection_digest": receiver.selection_digest,
        "boot_id": BOOT,
        "process_id": receiver.process_id,
        "process_start": receiver.process_start,
    }
    original = arguments[field]
    arguments[field] = (
        original + 1
        if type(original) is int
        else b"changed"
        if type(original) is bytes
        else "changed"
    )
    with pytest.raises(ValueError, match=r"provider-|invalid-|journal-"):
        require_context_admission(value, intake.message, **arguments)


@pytest.fixture(autouse=True)
def isolated_fault_ledger(monkeypatch):
    monkeypatch.setattr(journal, "_FD_UNCERTAIN", {})
    monkeypatch.setattr(journal, "_FD_OPAQUE", [])


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "journal"
    path.mkdir(mode=0o700)
    owner = journal._JournalStore(path, owner_uid=os.getuid())
    try:
        yield owner
    finally:
        if owner._directory_slot.uncertain:
            with pytest.raises(journal.ProviderJournalCustodyError):
                owner.close()
        else:
            owner.close()


def admit_context(store, *, schema=16):
    intake, peer, receiver, selected = fixture_inputs(schema=schema)
    return store._admit_context(
        intake,
        peer_binding=peer,
        receiver=receiver,
        epoch=selected,
        selection_digest=receiver.selection_digest,
        boot_id=BOOT,
    )


@pytest.mark.parametrize("schema", [16, 19, 20, 21, 22])
def test_pair_publishes_context_first_and_same_precomputed_admission(store, monkeypatch, schema):
    calls = []
    native = store._publish

    def publish(name, raw):
        calls.append((name, raw))
        if name.endswith(".context.json"):
            assert snapshot(store.path) == {}
        else:
            assert set(snapshot(store.path)) == {calls[0][0]}
            assert decode_context_sidecar(calls[0][1]).admission_digest == journal._unpack(raw)[1]
        native(name, raw)

    monkeypatch.setattr(store, "_publish", publish)
    record = admit_context(store, schema=schema)
    assert record.context is not None
    assert len(calls) == 2
    assert calls[1][1] == (store.path / calls[1][0]).read_bytes()
    assert store.lookup(record.message.operation_id) == record
    assert admit_context(store, schema=schema) == record
    assert len(calls) == 2
    assert not store.inspect().unresolved_names


@pytest.mark.parametrize("kind", ["bytes", "files", "records"])
def test_full_pair_and_future_events_reserve_before_first_file(store, monkeypatch, kind):
    if kind == "bytes":
        store.max_bytes = 1
    elif kind == "files":
        monkeypatch.setattr(journal, "MAX_FILES", journal.MAX_EVENTS + 2)
    else:
        store.max_records = 0
    monkeypatch.setattr(
        store, "_publish", lambda *_: pytest.fail("published before full reservation")
    )
    with pytest.raises(journal.ProviderJournalError, match="capacity"):
        admit_context(store)
    assert snapshot(store.path) == {}


@pytest.mark.parametrize("kind", ["sidecar-only", "pending", "interrupted-pair"])
def test_partial_pair_is_preserved_and_never_repaired(store, monkeypatch, kind):
    native = store._publish
    if kind == "pending":
        (store.path / ("e" * 32 + ".context.json.pending")).write_bytes(b"owned interrupted bytes")
    else:

        def publish(name, raw):
            if name.endswith(".admit.json"):
                reason = "owned interrupted pair"
                raise OSError(reason)
            native(name, raw)

        monkeypatch.setattr(store, "_publish", publish)
        with pytest.raises(OSError, match="owned interrupted pair"):
            admit_context(store)
        if kind == "interrupted-pair":
            store._tainted = True
    before = snapshot(store.path)
    assert before
    assert store.inspect().unresolved_names
    with pytest.raises(journal.ProviderJournalError):
        admit_context(store)
    assert snapshot(store.path) == before


def test_contextless_legacy_admission_is_never_upgraded(store):
    intake, _, receiver, selected = fixture_inputs()
    record = store.admit(
        intake.message, epoch=selected, selection_digest=receiver.selection_digest, boot_id=BOOT
    )
    before = snapshot(store.path)
    assert record.context is None
    with pytest.raises(journal.ProviderJournalError, match="conflict"):
        admit_context(store)
    assert snapshot(store.path) == before


@pytest.mark.parametrize("kind", ["context", "peer", "receiver"])
def test_exact_replay_refuses_changed_context_peer_or_receiver(store, kind):
    record = admit_context(store)
    before = snapshot(store.path)
    intake, peer, receiver, selected = fixture_inputs()
    if kind == "peer":
        value = json.loads(peer)
        value["pid"] += 1
        peer = canonical(value)
    elif kind == "receiver":
        receiver = replace(receiver, process_start=receiver.process_start + 1)
    else:
        value = json.loads(intake.context.canonical_bytes)
        value["owners"][0]["spec_digest"] = "c" * 64
        context = decode_execution_context(encode_execution_context(value))
        intake = decode_execution_intake(encode_execution_intake(intake.message, context))
    with pytest.raises(ValueError, match=r"provider-|invalid-|journal-"):
        store._admit_context(
            intake,
            peer_binding=peer,
            receiver=receiver,
            epoch=selected,
            selection_digest=receiver.selection_digest,
            boot_id=BOOT,
        )
    assert store.lookup(record.message.operation_id) == record
    assert snapshot(store.path) == before


@pytest.mark.parametrize("failed_sync", [1, 2, 4, 5])
def test_actual_partial_pair_sync_failure_preserves_all_names_and_bytes(
    store, monkeypatch, failed_sync
):
    native = os.fsync
    count = 0
    failed_descriptor = -1

    def sync(descriptor):
        nonlocal count, failed_descriptor
        count += 1
        if count == failed_sync:
            failed_descriptor = descriptor
            reason = "owned pair fsync failure"
            raise OSError(reason)
        return native(descriptor)

    with monkeypatch.context() as patch:
        patch.setattr(journal.os, "fsync", sync)
        with pytest.raises(journal.ProviderJournalCustodyError):
            admit_context(store)
    # This injection did not close/reassign its actual FD. Only the test owns
    # cleanup; runtime continues retaining unknown custody and never retries.
    os.close(failed_descriptor)
    before = snapshot(store.path)
    assert before
    assert store._tainted
    with pytest.raises(journal.ProviderJournalError, match="descriptor-uncertain"):
        store.inspect()
    with pytest.raises(journal.ProviderJournalError, match="descriptor-uncertain"):
        admit_context(store)
    assert snapshot(store.path) == before


def test_exact_pair_and_future_event_byte_budget_has_one_byte_boundary(tmp_path):
    def opened(name, budget):
        path = tmp_path / name
        path.mkdir(mode=0o700)
        return journal._JournalStore(path, owner_uid=os.getuid(), max_bytes=budget)

    first = opened("measure", journal.MAX_BYTES)
    try:
        record = admit_context(first)
        needed = (
            sum(p.stat().st_size for p in first.path.iterdir())
            + record.event_limit * journal.MAX_EVENT_BYTES
        )
    finally:
        first.close()
    exact = opened("exact", needed)
    try:
        assert admit_context(exact).context is not None
    finally:
        exact.close()
    short = opened("short", needed - 1)
    try:
        with pytest.raises(journal.ProviderJournalError, match="capacity"):
            admit_context(short)
        assert snapshot(short.path) == {}
    finally:
        short.close()


def test_admission_body_process_facts_are_precomputed_once_before_sidecar_publish(
    store, monkeypatch
):
    original = journal._process_start
    calls = []

    def process():
        calls.append(True)
        assert len(calls) == 1, "admission facts regenerated after sidecar publication"
        return original()

    intake, peer, receiver, selected = fixture_inputs()
    monkeypatch.setattr(journal, "_process_start", process)
    record = store._admit_context(
        intake,
        peer_binding=peer,
        receiver=receiver,
        epoch=selected,
        selection_digest=receiver.selection_digest,
        boot_id=BOOT,
    )
    assert record.context is not None
    assert len(calls) == 1


def test_golden_and_factory_preserve_exact_private_bytes():
    raw = Path("tests/fixtures/schemas/private/storage-provider-context-sidecar.json").read_bytes()
    assert codec._canonical(storage_provider_context_sidecar()) == raw
    assert decode_context_sidecar(raw).canonical_bytes == raw


def test_actual_python312_import_and_decode_use_only_stdlib_captured_sources():
    script = r"""
import ast,sys,types
from pathlib import Path
pkg=types.ModuleType('hfcache');pkg.__path__=sys.argv[2:];sys.modules['hfcache']=pkg
from hfcache import storage_provider_context_sidecar as codec
from hfcache import storage_provider_broker as broker
from hfcache import storage_provider_journal as journal
value=codec.decode_context_sidecar(Path(sys.argv[1]).read_bytes())
assert value.context.owners and value.receiver.process_id==222
for module in (codec,broker,journal):
 ast.parse(Path(module.__file__).read_bytes(),feature_version=(3,12))
assert not any(name in sys.modules for name in ('pydantic','sqlite3','hfcache.api.app'))
"""
    result = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(
                Path(
                    "tests/fixtures/schemas/private/storage-provider-context-sidecar.json"
                ).resolve()
            ),
            str(Path(codec.__file__).parent),
            "/home/tyler/Projects/hfcache/src/hfcache",
        ],
        capture_output=True,
        timeout=8,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode()


def test_normal_context_replay_never_ignores_changed_selected_epoch(store):
    record = admit_context(store)
    intake, peer, receiver, selected = fixture_inputs()
    changed = json.loads(selected)
    changed["transition_id"] = "a" * 32
    with pytest.raises(journal.ProviderJournalError, match="conflict"):
        store._admit_context(
            intake,
            peer_binding=peer,
            receiver=receiver,
            epoch=json.dumps(changed).encode(),
            selection_digest=receiver.selection_digest,
            boot_id=BOOT,
        )
    assert store.lookup(record.message.operation_id) == record


def test_mispaired_context_file_never_becomes_accepted_history_or_repairs(store):
    record = admit_context(store)
    path = store.path / (record.message.operation_id + ".context.json")
    changed = json.loads(path.read_bytes())
    changed["body"]["admission_digest"] = "f" * 64
    path.write_bytes(rehash(changed))
    before = snapshot(store.path)
    with pytest.raises(ProviderContextSidecarError):
        store.lookup(record.message.operation_id)
    with pytest.raises(ProviderContextSidecarError):
        admit_context(store)
    assert snapshot(store.path) == before
