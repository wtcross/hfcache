"""Owned real filesystem journal tests; no root, host effects or stop qualification."""

import ast
import hashlib
import json
import os
import stat
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from hfcache import storage_provider_journal as module
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_journal import (
    MAX_EVENT_BYTES,
    MAX_EVENTS,
    ProviderEffectJournal,
    ProviderJournalError,
    _JournalStore,
)
from hfcache.storage_provider_protocol import (
    ProviderProtocolError,
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
)
from tests.unit.test_storage_provider_protocol import _golden, _message, _receipt

BOOT = "33333333-3333-4333-8333-333333333333"


class InjectedIOError(OSError):
    """Owned test fault only, never an actual durability or stop attestation."""


class InputsChangedError(ValueError):
    """Private test TCB denies metadata after protected inputs change."""


class AuthorityHeldError(ValueError):
    """Private test TCB denies new admission during a hold."""


@pytest.fixture(autouse=True)
def isolated_owned_fd_fault_ledger(monkeypatch):
    # Local fault vectors must not leak simulated process-wide uncertainty into
    # unrelated tests. Production exposes no reset/reinitialization operation.
    monkeypatch.setattr(module, "_FD_UNCERTAIN", {})
    monkeypatch.setattr(module, "_FD_OPAQUE", [])


def test_native_fixture_journal_uses_its_own_leaf_and_preserves_prior_state(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir(mode=0o750)
    (state / "provider-effects").mkdir(mode=0o700)
    (state / "issuer-artifacts").mkdir()
    protected = state / "issuer-artifact.json"
    protected.write_bytes(b"approved artifact fixture")
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    settings = SimpleNamespace(
        profile="native",
        archive_mode="manual-writer",
        state_directory=state,
        runtime_directory=tmp_path / "state-issuer-provider-api",
        authority_marker=tmp_path / "state-issuer-control" / "authority.json",
    )
    monkeypatch.setattr(bootstrap, "settings", settings, raising=False)
    monkeypatch.setattr(bootstrap, "validate", lambda: None)
    monkeypatch.setattr(module.os, "getresuid", lambda: (0, 0, 0))
    native_capture = module._capture_directory
    native_store_init = module._JournalStore.__init__

    def owned_capture(path, owner_uid, **options):
        assert owner_uid in {0, os.getuid()}
        return native_capture(path, os.getuid(), **options)

    def owned_store(owner, path, *, owner_uid):
        assert owner_uid == 0
        native_store_init(owner, path, owner_uid=os.getuid())

    monkeypatch.setattr(module, "_capture_directory", owned_capture)
    monkeypatch.setattr(module._JournalStore, "__init__", owned_store)
    journal = ProviderEffectJournal.for_native_fixture(bootstrap)
    try:
        monkeypatch.setattr(bootstrap, "validate_protected_inputs", lambda: None)
        inventory = journal.inspect()
        assert not inventory.operation_ids
        assert not inventory.unresolved_names
        assert journal._store.path == state / "provider-effects"
    finally:
        journal.close()
    prior = state / ("1" * 32 + ".admit.json")
    prior.write_bytes(b"owned older journal evidence")
    with pytest.raises(ProviderJournalError, match="journal-incomplete"):
        ProviderEffectJournal.for_native_fixture(bootstrap)
    assert protected.read_bytes() == b"approved artifact fixture"
    assert prior.read_bytes() == b"owned older journal evidence"


def message(number=1, *, owner=None, action="validate"):
    body = _golden("storage-provider-request")
    body.update(operation_id=f"{number:032x}", action=action)
    value = _message(body)
    if owner is not None:
        value["owner_id"] = owner
    return decode_request(encode_request(value))


def epoch(value, generation="e" * 32, *, schema=16):
    selection = {
        "controller_id": value.controller_id,
        "archive_id": value.controller_id,
        "lock_inode": "100",
        "bootstrap_digest": "b" * 64,
        "verification_digest": "c" * 64,
        "generation": generation,
        "schema_version": schema,
    }
    raw = json.dumps(
        {
            "schema_version": 1,
            "phase": "selected",
            "selection": selection,
            "transition_id": "d" * 32,
            "restore_id": None,
            "execution_id": "f" * 32,
        }
    ).encode()
    return raw, hashlib.sha256(module._canonical(selection)).hexdigest()


@pytest.mark.parametrize("schema", [15, 16, 17, 18, 19, 20, 21, 22])
def test_journal_retains_exact_selected_epoch_across_reopen(store, schema):
    value = message()
    raw, digest = epoch(value, schema=schema)
    record = store.admit(value, epoch=raw, selection_digest=digest, boot_id=BOOT)
    assert record.selected_epoch == raw
    assert record.selection_digest == digest
    before = snapshot(store.path)
    store.close()
    reopened = _JournalStore(store.path, owner_uid=os.getuid())
    try:
        assert reopened.lookup(value.operation_id) == record
        assert snapshot(store.path) == before
    finally:
        reopened.close()


@pytest.mark.parametrize("schema", [14, 23, True, "19", 19.0, None])
def test_historical_epoch_rejects_unknown_or_malformed_schema(store, schema):
    value = message()
    raw, digest = epoch(value, schema=schema)
    with pytest.raises(ProviderJournalError, match=r"^journal-unsafe$"):
        store.admit(value, epoch=raw, selection_digest=digest, boot_id=BOOT)
    assert snapshot(store.path) == {}


def admit(store, value=None):
    value = message() if value is None else value
    raw, digest = epoch(value)
    return store.admit(value, epoch=raw, selection_digest=digest, boot_id=BOOT)


def receipt(value=None, *, phase="running", **changes):
    value = message() if value is None else value
    body = _receipt() | {
        key: getattr(value, key)
        for key in ("controller_id", "operation_id", "owner_id", "request_digest", "command")
    }
    body.update(phase=phase, observation=None)
    body.update(changes)
    return decode_reply(encode_reply(body))


def snapshot(directory):
    return {
        path.name: (
            path.lstat().st_ino,
            path.lstat().st_mode,
            path.read_bytes() if path.is_file() and not path.is_symlink() else None,
        )
        for path in directory.iterdir()
    }


@pytest.fixture
def store(tmp_path):
    directory = tmp_path / "journal"
    directory.mkdir(mode=0o700)
    value = _JournalStore(directory, owner_uid=os.getuid())
    try:
        yield value
    finally:
        value.close()


def test_admission_is_complete_immutable_and_exact_replay_preserves_original(store):
    value = message()
    record = admit(store, value)
    assert record.message == value
    assert record.boot_id == BOOT
    assert record.process_id == os.getpid()
    assert record.process_start > 0
    assert record.events == ()
    assert record.incomplete == ()
    assert not hasattr(record, "stopped")
    assert not hasattr(record, "ready")
    before = snapshot(store.path)
    different_epoch, digest = epoch(value, "a" * 32)
    assert (
        store.admit(value, epoch=different_epoch, selection_digest=digest, boot_id=BOOT) == record
    )
    assert snapshot(store.path) == before
    assert set(before) == {value.operation_id + ".admit.json"}
    info = next(store.path.iterdir()).stat()
    assert info.st_nlink == 1
    assert stat.S_IMODE(info.st_mode) == 0o600


@pytest.mark.parametrize("change", ["owner", "request", "forged", "effect-free"])
def test_conflicts_or_untyped_messages_never_change_existing_admission(store, change):
    original = message()
    admit(store, original)
    before = snapshot(store.path)
    if change == "owner":
        changed = message(owner="b" * 32)
    elif change == "request":
        changed = message(action="realize")
    elif change == "forged":
        changed = replace(original, owner_id="b" * 32)
    else:
        changed = decode_request(encode_request(_message(command="observe")))
    with pytest.raises((ProviderJournalError, ProviderProtocolError)):
        admit(store, changed)
    assert snapshot(store.path) == before
    assert store.lookup(original.operation_id).message == original


def test_sequential_events_exact_replay_chain_and_scope_are_native_facts_only(store):
    record = admit(store)
    fact = receipt()
    first = store.append_native(fact, expected_sequence=0)
    before = snapshot(store.path)
    assert first.sequence == 1
    assert first.receipt == fact
    assert store.append_native(fact, expected_sequence=0) == first
    assert snapshot(store.path) == before
    second = store.append_native(receipt(phase="uncertain"), expected_sequence=1)
    retained = store.lookup(record.message.operation_id)
    assert retained.events == (first, second)
    assert second.digest != first.digest
    assert not hasattr(second, "stopped")
    assert not hasattr(second, "sql_state")
    for wrong in (receipt(message(owner="b" * 32)), receipt(message(action="realize"))):
        with pytest.raises(ProviderProtocolError, match="scope-mismatch"):
            store.append_native(wrong, expected_sequence=2)
    with pytest.raises(ProviderJournalError, match="conflict"):
        store.append_native(receipt(phase="uncertain"), expected_sequence=0)
    with pytest.raises(ProviderJournalError, match="conflict"):
        store.append_native(fact, expected_sequence=4)
    assert store.lookup(record.message.operation_id) == retained


def test_future_evidence_reservation_survives_lower_limits_and_reopen(store):
    original = admit(store)
    store.close()
    lower = _JournalStore(store.path, owner_uid=os.getuid(), max_records=1, max_bytes=1)
    try:
        assert lower.lookup(original.message.operation_id) == original
        before = snapshot(store.path)
        with pytest.raises(ProviderJournalError, match="capacity"):
            admit(lower, message(2))
        assert snapshot(store.path) == before
        for sequence in range(MAX_EVENTS):
            lower.append_native(receipt(), expected_sequence=sequence)
        assert len(lower.lookup(original.message.operation_id).events) == MAX_EVENTS
        with pytest.raises(ProviderJournalError, match="capacity"):
            lower.append_native(receipt(), expected_sequence=MAX_EVENTS)
    finally:
        lower.close()


def test_global_reservation_refuses_before_creating_a_pending_file(tmp_path):
    directory = tmp_path / "small"
    directory.mkdir(mode=0o700)
    bounded = _JournalStore(
        directory, owner_uid=os.getuid(), max_bytes=MAX_EVENTS * MAX_EVENT_BYTES
    )
    try:
        before = snapshot(directory)
        with pytest.raises(ProviderJournalError, match="capacity"):
            admit(bounded)
        assert snapshot(directory) == before == {}
    finally:
        bounded.close()


def test_bounded_inventory_unknown_files_and_metadata_append_preserve_evidence(store):
    one, two = admit(store, message(1)), admit(store, message(2))
    unknown = store.path / "unknown-root-evidence"
    unknown.write_bytes(b"retain unexplained evidence")
    unknown.chmod(0o600)
    inventory = store.inspect(limit=1)
    assert inventory.operation_ids == (one.message.operation_id,)
    assert inventory.more
    assert inventory.unresolved_names == (unknown.name,)
    assert store.inspect(after=one.message.operation_id).operation_ids == (
        two.message.operation_id,
    )
    before = snapshot(store.path)
    with pytest.raises(ProviderJournalError, match="incomplete"):
        admit(store, message(3))
    assert snapshot(store.path) == before
    store.append_native(receipt(one.message), expected_sequence=0)
    assert unknown.read_bytes() == b"retain unexplained evidence"


@pytest.mark.parametrize(
    "attack", ["symlink", "hardlink", "mode", "truncated", "hash", "noncanonical"]
)
def test_unsafe_native_file_is_not_repaired_or_adopted(store, attack):
    value = admit(store)
    path = store.path / (value.message.operation_id + ".admit.json")
    if attack == "symlink":
        retained = path.with_name("retained-original")
        path.rename(retained)
        path.symlink_to(retained)
    elif attack == "hardlink":
        path.with_name("unexplained-link").hardlink_to(path)
    elif attack == "mode":
        path.chmod(0o640)
    elif attack == "truncated":
        path.write_bytes(b"{partial")
    elif attack == "hash":
        path.write_bytes(path.read_bytes().replace(b'"process_id":', b'"process_id":9', 1))
    else:
        path.write_bytes(path.read_bytes() + b"\n")
    before = snapshot(store.path)
    with pytest.raises((ValueError, OSError)):
        store.lookup(value.message.operation_id)
    assert snapshot(store.path) == before


def test_event_gap_and_digest_chain_changes_refuse_without_rewriting_history(store):
    record = admit(store)
    store.append_native(receipt(), expected_sequence=0)
    first = store.path / f"{record.message.operation_id}.00000001.native.json"
    first.rename(first.with_name(f"{record.message.operation_id}.00000002.native.json"))
    before = snapshot(store.path)
    with pytest.raises(ProviderJournalError, match="unsafe"):
        store.lookup(record.message.operation_id)
    with pytest.raises(ProviderJournalError, match="unsafe"):
        admit(store, message(2))
    assert snapshot(store.path) == before


@pytest.mark.parametrize("stage", ["create", "write", "link", "post-link-close"])
def test_faulted_publication_preserves_prior_files_and_incomplete_artifacts(  # noqa: PLR0915 - actual four-stage durability/custody fault matrix
    store, monkeypatch, stage
):
    prior = admit(store)
    before = snapshot(store.path)
    real_open, real_write, real_link, real_close = os.open, os.write, os.link, os.close
    linked = False
    failed_close = False
    failed_write_fd = -1

    def opening(name, flags, *args, **kwargs):
        if stage == "create" and isinstance(name, str) and name.endswith(".pending"):
            raise InjectedIOError
        return real_open(name, flags, *args, **kwargs)

    def writing(descriptor, data):
        nonlocal failed_write_fd
        if stage == "write":
            failed_write_fd = descriptor
            real_write(descriptor, data[:20])
            raise InjectedIOError
        return real_write(descriptor, data)

    def linking(*args, **kwargs):
        nonlocal linked
        if stage == "link":
            raise InjectedIOError
        result = real_link(*args, **kwargs)
        linked = True
        return result

    def closing(descriptor):
        nonlocal failed_close
        if stage == "post-link-close" and linked and not failed_close:
            failed_close = True
            real_close(descriptor)
            raise InjectedIOError
        return real_close(descriptor)

    with monkeypatch.context() as context:
        context.setattr(module.os, "open", opening)
        context.setattr(module.os, "write", writing)
        context.setattr(module.os, "link", linking)
        context.setattr(module.os, "close", closing)
        expected_error = (
            module.ProviderJournalCustodyError
            if stage in {"create", "write", "post-link-close"}
            else InjectedIOError
        )
        with pytest.raises(expected_error):
            admit(store, message(2))
    if failed_write_fd >= 0:
        # This injected writer never relinquished its owned FD. Test cleanup is
        # separate from production's retained unknown ownership (no retry there).
        real_close(failed_write_fd)
    after = snapshot(store.path)
    assert {name: after[name] for name in before} == before
    if stage in {"create", "write", "post-link-close"}:
        # Actual allocation/close can escape its Python boundary; no fresh opens.
        # Actual numeric close may have completed; no fresh journal opens or
        # same-process wrapper can turn that uncertainty into healthy history.
        with pytest.raises(ProviderJournalError, match="descriptor-uncertain"):
            store.lookup(prior.message.operation_id)
        with pytest.raises(ProviderJournalError, match="descriptor-uncertain"):
            admit(store, message(3))
    else:
        assert store.lookup(prior.message.operation_id) == prior
        with pytest.raises(ProviderJournalError, match="incomplete"):
            admit(store, message(3))
    if stage != "create":
        assert message(2).operation_id + ".admit.json.pending" in after
    if stage == "post-link-close":
        assert message(2).operation_id + ".admit.json" in after
        with pytest.raises(ProviderJournalError, match="descriptor-uncertain"):
            store.inspect()


def test_file_sync_link_and_parent_sync_run_before_success_receipt(store, monkeypatch):
    calls = []
    real_sync, real_link, real_unlink = os.fsync, os.link, os.unlink

    def syncing(descriptor):
        calls.append(
            "directory-sync" if stat.S_ISDIR(os.fstat(descriptor).st_mode) else "file-sync"
        )
        return real_sync(descriptor)

    def linking(*args, **kwargs):
        calls.append("link")
        return real_link(*args, **kwargs)

    def unlinking(*args, **kwargs):
        calls.append("unlink-own-temp")
        return real_unlink(*args, **kwargs)

    monkeypatch.setattr(module.os, "fsync", syncing)
    monkeypatch.setattr(module.os, "link", linking)
    monkeypatch.setattr(module.os, "unlink", unlinking)
    admit(store)
    assert calls == ["file-sync", "link", "directory-sync", "unlink-own-temp", "directory-sync"]
    # These are real filesystem operations with ordered fault seams, not a power-loss drill.


def test_original_directory_custody_refuses_second_owner_and_parent_retargeting(store):
    with pytest.raises(ProviderJournalError, match="busy"):
        _JournalStore(store.path, owner_uid=os.getuid())
    original = admit(store)
    retained = store.path.with_name("retained-directory")
    store.path.rename(retained)
    store.path.symlink_to(retained, target_is_directory=True)
    before = snapshot(retained)
    with pytest.raises((ValueError, OSError)):
        store.lookup(original.message.operation_id)
    assert snapshot(retained) == before


def test_directory_retargeted_during_publish_returns_no_admission_and_keeps_original(
    store, monkeypatch
):
    original = admit(store)
    before = snapshot(store.path)
    retained = store.path.with_name("retained-during-publish")
    real_link = os.link

    def linking(*args, **kwargs):
        result = real_link(*args, **kwargs)
        store.path.rename(retained)
        store.path.mkdir(mode=0o700)
        return result

    monkeypatch.setattr(module.os, "link", linking)
    with pytest.raises(ProviderJournalError, match="unsafe"):
        admit(store, message(2))
    after = snapshot(retained)
    assert {name: after[name] for name in before} == before
    assert original.message.operation_id + ".admit.json" in after
    assert message(2).operation_id + ".admit.json" in after
    assert snapshot(store.path) == {}


def test_missing_state_directory_is_never_created(tmp_path):
    path = tmp_path / "absent-state"
    with pytest.raises((ValueError, OSError)):
        _JournalStore(path, owner_uid=os.getuid())
    assert not path.exists()


def test_closed_or_fork_copied_store_refuses_before_descriptor_access(store, monkeypatch):
    original_pid = os.getpid()
    with monkeypatch.context() as context:
        context.setattr(module.os, "getpid", lambda: original_pid + 1)
        context.setattr(module.os, "fstat", lambda _fd: pytest.fail("Reached inherited FD"))
        with pytest.raises(ProviderJournalError, match="expired"):
            store.inspect()
    store.close()
    monkeypatch.setattr(module.os, "fstat", lambda _fd: pytest.fail("Reached expired FD"))
    with pytest.raises(ProviderJournalError, match="expired"):
        store.inspect()


def test_public_constructor_has_no_service_uid_or_directory_override(store):
    assert os.geteuid() != 0
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    before = snapshot(store.path)
    with pytest.raises(ProviderJournalError):
        ProviderEffectJournal(bootstrap)
    with pytest.raises(ProviderJournalError):
        ProviderEffectJournal(cast("ProtectedProviderBootstrap", SimpleNamespace()))
    assert snapshot(store.path) == before


def test_metadata_under_freeze_uses_protected_inputs_without_new_admission(store):
    # Private test TCB routing only; this fake qualifies no root deployment or stop.
    gate = {"selected": True, "protected": True}
    value = message()
    raw, digest = epoch(value)

    def protected():
        if not gate["protected"]:
            raise InputsChangedError

    def selected(*_args):
        protected()
        if not gate["selected"]:
            raise AuthorityHeldError

    def selected_epoch():
        selected()
        return raw

    journal = object.__new__(ProviderEffectJournal)
    journal._bootstrap = cast(
        "ProtectedProviderBootstrap",
        SimpleNamespace(
            settings=SimpleNamespace(selection_digest=digest, boot_id=BOOT),
            validate_protected_inputs=protected,
            authorize=selected,
            admission_epoch=selected_epoch,
        ),
    )
    journal._store = store
    original = journal.admit(value)
    gate["selected"] = False
    with pytest.raises(AuthorityHeldError):
        journal.admit(message(2))
    fact = journal.append_native(receipt(value, phase="uncertain"), expected_sequence=0)
    assert journal.lookup(value.operation_id).events == (fact,)
    gate["protected"] = False
    before = snapshot(store.path)
    with pytest.raises(InputsChangedError):
        journal.append_native(receipt(value), expected_sequence=1)
    assert snapshot(store.path) == before
    assert original.message == value


def test_journal_runtime_imports_are_only_stdlib_and_captured_bootstrap_codec():
    journal = Path(module.__file__)
    journal_imports = {
        "hfcache.storage_provider_bootstrap",
        "hfcache.storage_provider_protocol",
        "hfcache.storage_provider_context_sidecar",
        "hfcache.storage_provider_intake",
        "hfcache.storage_provider_received_intake",
        "hfcache.storage_provider_broker",
        "hfcache.storage_provider_stopped_ack",
        "hfcache.storage_provider_stopped_outcome",
        "hfcache.storage_provider_failed_realization_stopped",
        "hfcache.storage_provider_initialization_events",
        "hfcache.storage_provider_issuer_artifact",
    }
    compound_imports = {
        "hfcache.storage_provider_inventory_codec",
        "hfcache.storage_provider_journal",
        "hfcache.storage_provider_protocol",
        "hfcache.storage_provider_stopped_outcome",
    }
    initialization_event_imports = {
        "hfcache.storage_provider_creation",
        "hfcache.storage_provider_existing_child_stopped",
        "hfcache.storage_provider_failed_realization_stopped",
        "hfcache.storage_provider_inventory_codec",
        "hfcache.storage_provider_journal",
        "hfcache.storage_provider_protocol",
        "hfcache.storage_provider_received_intake",
        "hfcache.storage_provider_stopped_outcome",
    }
    stopped_outcome_imports = {
        "hfcache.storage_provider_creation",
        "hfcache.storage_provider_existing_child_stopped",
        "hfcache.storage_provider_inventory_codec",
        "hfcache.storage_provider_journal",
        "hfcache.storage_provider_protocol",
    }
    existing_child_imports = {
        "hfcache.storage_provider_initialization_refusal",
        "hfcache.storage_provider_inventory_codec",
        "hfcache.storage_provider_protocol",
        "hfcache.storage_provider_stopped_outcome",
    }
    stdlib = sys.stdlib_module_names - {"sqlite3", "_sqlite3"}
    for filename, local in (
        (journal.name, journal_imports),
        ("storage_provider_failed_realization_stopped.py", compound_imports),
        ("storage_provider_initialization_events.py", initialization_event_imports),
        ("storage_provider_stopped_outcome.py", stopped_outcome_imports),
        ("storage_provider_existing_child_stopped.py", existing_child_imports),
    ):
        path = journal.with_name(filename)
        tree = ast.parse(path.read_text(), feature_version=(3, 12))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(item.name.partition(".")[0] in stdlib for item in node.names), path
            elif isinstance(node, ast.ImportFrom):
                dependency = node.module
                assert node.level == 0
                assert dependency is not None
                assert dependency in local or dependency.partition(".")[0] in stdlib, (
                    path,
                    dependency,
                )
                if dependency == "hfcache.storage_provider_issuer_artifact":
                    assert [item.name for item in node.names] == ["INSTALLED_STATE"]
