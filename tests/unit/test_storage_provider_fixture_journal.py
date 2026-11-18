"""ADR181: owned local filesystem/process frames, never Root or NFS qualification."""

import errno
import os
import stat
import subprocess
import threading
from contextlib import nullcontext
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_journal as module
from hfcache.storage_provider_fixture_journal import (
    ATTEMPT_RESERVATION,
    MAX_ADMISSION_BYTES,
    MAX_EVENT_BYTES,
    MAX_EVENTS,
    MAX_JOURNAL_BYTES,
    MAX_STEPS,
    CurrentFixtureAdmission,
    FixtureAction,
    FixtureJournalError,
    FixtureObservationFacts,
    FixturePhase,
    FixturePhaseFacts,
    FixtureProcessFacts,
    FixtureRetentionReason,
    ProtectedOperatorFixtureJournal,
    _FixtureJournalStore,
    decode_fixture_admission,
    decode_fixture_event,
    encode_fixture_admission,
    encode_fixture_event,
)
from tests.fixtures.examples import (
    storage_provider_fixture_admission as admission_example,
)
from tests.fixtures.examples import (
    storage_provider_fixture_event as event_example,
)


def owned_admission(number=1):
    value = admission_example()
    pid, start = module._process_start()
    value.update(attempt_id=f"{number:032x}")
    value["owner"] = {"pid": pid, "start_ticks": start}
    return encode_fixture_admission(value)


def process_facts():
    pid, start = module._process_start()
    return FixtureProcessFacts(
        pid,
        start,
        "/system.slice/hfcache-storage-provider-test.service/fixture",
        "1" * 64,
        "2" * 64,
        "3" * 64,
    )


def phase_facts(phase, *, action=FixtureAction.MOUNT, step=1):
    if phase is FixturePhase.TRANSFER:
        action = FixtureAction.TRANSFER
    process = (
        process_facts()
        if phase
        in {
            FixturePhase.ATTACHED,
            FixturePhase.PREPARED,
            FixturePhase.DISPATCHING,
            FixturePhase.RETURNED,
            FixturePhase.FENCED,
            FixturePhase.TRANSFER,
        }
        else None
    )
    return FixturePhaseFacts(
        phase,
        action,
        step,
        process,
        "192.0.2.4" if phase in {FixturePhase.PREPARED, FixturePhase.DISPATCHING} else None,
        0 if phase is FixturePhase.RETURNED else None,
        0 if phase is FixturePhase.RETURNED else None,
        FixtureObservationFacts("absent") if phase is FixturePhase.OBSERVED else None,
        "e" * 64
        if phase
        in {
            FixturePhase.PREPARED,
            FixturePhase.DISPATCHING,
            FixturePhase.FENCED,
            FixturePhase.TRANSFER,
            FixturePhase.RETAINED,
        }
        else None,
        FixtureRetentionReason.PLAN_CHANGED if phase is FixturePhase.RETAINED else None,
    )


@pytest.fixture
def store(tmp_path):
    directory = tmp_path / "journal"
    directory.mkdir(mode=0o700)
    value = _FixtureJournalStore(
        directory, owner_uid=os.getuid(), max_attempts=32, max_bytes=MAX_JOURNAL_BYTES
    )
    try:
        yield value
    finally:
        value.close()


def file_snapshot(path):
    return {
        item.name: (
            item.lstat().st_ino,
            item.lstat().st_mode,
            item.read_bytes() if item.is_file() and not item.is_symlink() else None,
        )
        for item in path.iterdir()
    }


def test_admission_allocations_are_durable_before_any_fixture_creation(store):
    record = store.admit(owned_admission())
    history = store.inspect()
    assert history.records == (record,)
    assert history.events == ()
    assert history.reserved_bytes == ATTEMPT_RESERVATION
    assert record.child_name.startswith(".hfcache-stage3-0123456789ab-")
    assert record.archive_id == admission_example()["archive_id"]
    assert set(file_snapshot(store.path)) == {record.attempt_id + ".admit.json"}
    assert not hasattr(record, "ready")
    assert not hasattr(record, "stopped")
    assert not hasattr(record, "release")


def test_all_fixed_phase_facts_are_hashchained_and_not_reconciliation(store):
    record = store.admit(owned_admission())
    phases = (
        FixturePhase.PLANNED,
        FixturePhase.ATTACHED,
        FixturePhase.PREPARED,
        FixturePhase.DISPATCHING,
        FixturePhase.RETURNED,
        FixturePhase.OBSERVED,
        FixturePhase.FENCED,
    )
    previous = record.digest
    for sequence, phase in enumerate(phases):
        event = store.append(record, phase_facts(phase), expected_sequence=sequence)
        assert event.previous_sha256 == previous
        previous = event.digest
    event = store.append(
        record,
        phase_facts(FixturePhase.TRANSFER, action=FixtureAction.TRANSFER, step=2),
        expected_sequence=len(phases),
    )
    assert event.facts.phase is FixturePhase.TRANSFER
    before = file_snapshot(store.path)
    with pytest.raises(FixtureJournalError):
        store.admit(owned_admission(2))
    assert file_snapshot(store.path) == before
    assert not hasattr(store, "reconcile")
    assert not hasattr(store, "release")


def test_retained_phase_observes_existing_work_without_new_dispatch_permission(store):
    record = store.admit(owned_admission())
    for sequence, phase in enumerate(
        (
            FixturePhase.PLANNED,
            FixturePhase.ATTACHED,
            FixturePhase.PREPARED,
            FixturePhase.DISPATCHING,
        )
    ):
        store.append(record, phase_facts(phase), expected_sequence=sequence)
    store.append(record, phase_facts(FixturePhase.RETAINED), expected_sequence=4)
    event = store.append(record, phase_facts(FixturePhase.RETURNED), expected_sequence=5)
    assert event.sequence == 6
    assert store.inspect().records == (record,)


def test_reservation_refuses_before_even_admission_file(tmp_path):
    path = tmp_path / "small"
    path.mkdir(mode=0o700)
    value = _FixtureJournalStore(
        path, owner_uid=os.getuid(), max_attempts=32, max_bytes=ATTEMPT_RESERVATION - 1
    )
    try:
        with pytest.raises(FixtureJournalError):
            value.admit(owned_admission())
        assert list(path.iterdir()) == []
    finally:
        value.close()


def test_worst_legal_history_keeps_room_for_return_observation_and_fence(store):
    record = store.admit(owned_admission())
    sequence = 0
    for step in range(1, MAX_STEPS + 1):
        for phase in (
            FixturePhase.PLANNED,
            FixturePhase.ATTACHED,
            FixturePhase.PREPARED,
            FixturePhase.DISPATCHING,
            FixturePhase.RETAINED,
            FixturePhase.RETURNED,
            FixturePhase.OBSERVED,
            FixturePhase.FENCED,
        ):
            store.append(record, phase_facts(phase, step=step), expected_sequence=sequence)
            sequence += 1
    assert sequence == MAX_EVENTS
    history = store.inspect()
    assert len(history.events) == MAX_EVENTS
    assert history.events[-1].facts.phase is FixturePhase.FENCED
    with pytest.raises(FixtureJournalError):
        FixturePhaseFacts(FixturePhase.PLANNED, FixtureAction.MOUNT, MAX_STEPS + 1)


def test_repeated_poll_metadata_cannot_consume_future_return_budget(store):
    record = store.admit(owned_admission())
    store.append(record, phase_facts(FixturePhase.PLANNED), expected_sequence=0)
    store.append(record, phase_facts(FixturePhase.RETAINED), expected_sequence=1)
    before = file_snapshot(store.path)
    with pytest.raises(FixtureJournalError):
        store.append(record, phase_facts(FixturePhase.RETAINED), expected_sequence=2)
    assert file_snapshot(store.path) == before


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema_version", True),
        ("kind", "provider-admission"),
        ("plan_id", "other"),
        ("plan_sha256", "A" * 64),
        ("program_profile_sha256", None),
        ("boot_id", "wrong"),
        ("attempt_id", "wrong"),
        ("binding_index", True),
        ("binding_index", 2),
        ("target", "/srv/hfcache"),
        ("child_name", "existing"),
        ("archive_id", "wrong"),
        ("event_limit", MAX_EVENTS + 1),
        ("event_bytes", MAX_EVENT_BYTES + 1),
        ("reservation_bytes", 1),
        ("controller_id", "1" * 32),
    ],
)
def test_closed_fixture_admission_rejects_cross_role_or_unbounded_data(key, value):
    body = admission_example()
    body[key] = value
    with pytest.raises(FixtureJournalError):
        encode_fixture_admission(body)


@pytest.mark.parametrize("field", ["owner", "lease", "binding"])
def test_nested_admission_data_cannot_smuggle_extra_scope(field):
    body = admission_example()
    body[field]["command"] = "mount"
    with pytest.raises(FixtureJournalError):
        encode_fixture_admission(body)


def test_phase_fields_and_all_enum_shapes_are_closed():
    for phase in FixturePhase:
        facts = phase_facts(phase)
        value = event_example()
        value["facts"] = asdict(facts)
        assert decode_fixture_event(encode_fixture_event(value)).facts == facts
    with pytest.raises(FixtureJournalError):
        FixturePhaseFacts(cast("Any", "prepared"), FixtureAction.MOUNT, 1)
    with pytest.raises(FixtureJournalError):
        FixturePhaseFacts(FixturePhase.DISPATCHING, FixtureAction.MOUNT, 1)
    with pytest.raises(FixtureJournalError):
        FixturePhaseFacts(FixturePhase.PLANNED, FixtureAction.MOUNT, 1, return_value=0)


def test_oversized_or_noncanonical_frames_never_mutate_store(store):
    for decoder, maximum in (
        (decode_fixture_admission, MAX_ADMISSION_BYTES),
        (decode_fixture_event, MAX_EVENT_BYTES),
    ):
        with pytest.raises(FixtureJournalError):
            decoder(b"x" * (maximum + 1))
    raw = encode_fixture_admission(admission_example())
    with pytest.raises(FixtureJournalError):
        decode_fixture_admission(raw + b"\n")
    assert file_snapshot(store.path) == {}


def test_maximum_bounded_outcome_fields_fit_pre_reserved_frame():
    body = admission_example()
    body["binding"]["server"] = ".".join(["a" * 63] * 3 + ["b" * 61])
    body["binding"]["export"] = "/" + "x" * 1023
    assert len(encode_fixture_admission(body)) < MAX_ADMISSION_BYTES
    process = replace(process_facts(), cgroup="/" + "x" * 511, pid=2**31 - 1, start_ticks=2**64 - 1)
    identity = (2**64 - 1, 2**64 - 1, stat.S_IFDIR | 0o700, 2**32 - 2, 2**32 - 2, 2**64 - 1)
    observed = FixtureObservationFacts(
        "semantics",
        mount_id=2**64 - 1,
        parent_id=2**64 - 1,
        source_sha256="f" * 64,
        root_sha256="f" * 64,
        options_sha256="f" * 64,
        endpoint="ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
        filesystem_id="0xffffffffffffffff",
        root_inode=str(2**64 - 1),
        archive_id=body["archive_id"],
        sentinel_sha256="f" * 64,
        identity_sha256="f" * 64,
        semantics_sha256="f" * 64,
        parent_identity=identity,
        child_identity=identity,
    )
    for facts in (
        FixturePhaseFacts(FixturePhase.ATTACHED, FixtureAction.MOUNT, MAX_STEPS, process),
        FixturePhaseFacts(
            FixturePhase.OBSERVED, FixtureAction.VALIDATE, MAX_STEPS, observation=observed
        ),
    ):
        event = event_example()
        event["facts"] = asdict(facts)
        assert len(encode_fixture_event(event)) < MAX_EVENT_BYTES


def test_hash_or_sequence_tampering_is_retained_and_blocks_new_work(store):
    record = store.admit(owned_admission())
    event = store.append(record, phase_facts(FixturePhase.PLANNED), expected_sequence=0)
    path = store.path / f"{record.attempt_id}.00000001.event.json"
    value, _ = module._unpack(path.read_bytes())
    value["previous_sha256"] = "e" * 64
    path.write_bytes(encode_fixture_event(value))
    assert event.digest != decode_fixture_event(path.read_bytes()).digest
    with pytest.raises(FixtureJournalError):
        store.inspect()
    before = file_snapshot(store.path)
    with pytest.raises(FixtureJournalError):
        store.admit(owned_admission(2))
    assert file_snapshot(store.path) == before


@pytest.mark.parametrize("artifact", ["unknown", "1" * 32 + ".admit.json.pending"])
def test_unknown_partial_files_are_never_erased_or_treated_as_empty(store, artifact):
    path = store.path / artifact
    path.write_bytes(b"partial")
    path.chmod(0o600)
    before = file_snapshot(store.path)
    history = store.inspect()
    assert artifact in history.incomplete
    assert history.tainted
    with pytest.raises(FixtureJournalError):
        store.admit(owned_admission())
    assert file_snapshot(store.path) == before


def test_failed_publication_retains_pending_and_poisoned_owner(store, monkeypatch):
    native = os.write
    injected = False

    def failing_write(descriptor, data):
        nonlocal injected
        if descriptor in store._owned and descriptor != store._directory and not injected:
            injected = True
            native(descriptor, bytes(data[:3]))
            raise OSError(errno.ENOSPC, "owned injected failure")
        return native(descriptor, data)

    monkeypatch.setattr(module.os, "write", failing_write)
    with pytest.raises(OSError, match="owned injected failure"):
        store.admit(owned_admission())
    history = store.inspect()
    assert history.records == ()
    assert history.incomplete == ("1".zfill(32) + ".admit.json.pending",)
    assert history.tainted


@pytest.mark.parametrize("error_type", [RuntimeError, KeyboardInterrupt])
def test_close_then_raise_never_retries_reused_numeric_descriptor(
    store, monkeypatch, tmp_path, error_type
):
    native = os.close
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"owned")
    reused = []

    def close_then_raise(descriptor):
        name = str(Path(f"/proc/self/fd/{descriptor}").readlink())
        if name.endswith(".pending") and not reused:
            native(descriptor)
            extra = os.open(replacement, os.O_RDONLY | os.O_CLOEXEC)
            reused.append(extra)
            assert extra == descriptor
            message = "owned close ambiguity"
            raise error_type(message)
        return native(descriptor)

    monkeypatch.setattr(module.os, "close", close_then_raise)
    try:
        with pytest.raises(error_type):
            store.admit(owned_admission())
        assert reused
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino
        assert store._uncertain == (reused[0],)
        assert store._tainted
        with pytest.raises(FixtureJournalError):
            store.inspect()
        with pytest.raises(FixtureJournalError):
            store.admit(owned_admission(2))
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        if reused:
            native(reused[0])


@pytest.mark.parametrize("operation", ["inspect", "append", "current"])
def test_ambiguous_read_close_refuses_all_later_history_guards_before_open(
    store, monkeypatch, tmp_path, operation
):
    record = store.admit(owned_admission())
    native_close, native_open = os.close, os.open
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"owned")
    reused = []

    def ambiguous_read_close(descriptor):
        name = str(Path(f"/proc/self/fd/{descriptor}").readlink())
        if name.endswith(".admit.json") and not reused:
            native_close(descriptor)
            reused.append(native_open(replacement, os.O_RDONLY | os.O_CLOEXEC))
            assert reused[0] == descriptor
            message = "owned read-close ambiguity"
            raise RuntimeError(message)
        return native_close(descriptor)

    monkeypatch.setattr(module.os, "close", ambiguous_read_close)
    try:
        with pytest.raises(RuntimeError, match="owned read-close ambiguity"):
            store.inspect()
        assert store._uncertain == (reused[0],)

        def forbidden_open(*_args, **_kwargs):
            pytest.fail("uncertain journal attempted a new open")

        monkeypatch.setattr(module.os, "open", forbidden_open)
        monkeypatch.setattr(module, "_process_start", forbidden_open)

        def invoke():
            if operation == "inspect":
                store.inspect()
            elif operation == "append":
                store.append(record, phase_facts(FixturePhase.PLANNED), expected_sequence=0)
            else:
                # Deliberate private unit routing fake; no protected constructor,
                # actual lease or CurrentFixtureAdmission capability is created.
                journal = object.__new__(ProtectedOperatorFixtureJournal)
                journal._mutex = threading.RLock()
                journal._store = store
                journal.lease = cast("Any", SimpleNamespace(commit_guard=nullcontext))
                monkeypatch.setattr(journal, "_owner", lambda: None)
                monkeypatch.setattr(journal, "_same", lambda _admission: record)
                journal.require_current(cast("Any", object()))

        with pytest.raises(FixtureJournalError):
            invoke()
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        if reused:
            native_close(reused[0])


@pytest.mark.parametrize("field", ["address", "evidence_sha256"])
@pytest.mark.parametrize("interlude", [False, True])
def test_prepared_scope_is_frozen_across_dispatch_and_retained_interlude(store, field, interlude):
    record = store.admit(owned_admission())
    phases = [FixturePhase.PLANNED, FixturePhase.ATTACHED, FixturePhase.PREPARED]
    if interlude:
        phases.append(FixturePhase.RETAINED)
    for sequence, phase in enumerate(phases):
        store.append(record, phase_facts(phase), expected_sequence=sequence)
    value = "192.0.2.5" if field == "address" else "f" * 64
    original = phase_facts(FixturePhase.DISPATCHING)
    changed = (
        replace(original, address=value)
        if field == "address"
        else replace(original, evidence_sha256=value)
    )
    before = file_snapshot(store.path)
    with pytest.raises(FixtureJournalError):
        store.append(record, changed, expected_sequence=len(phases))
    assert file_snapshot(store.path) == before


def test_exact_prepared_scope_survives_retained_interlude_without_grant(store):
    record = store.admit(owned_admission())
    for sequence, phase in enumerate(
        (FixturePhase.PLANNED, FixturePhase.ATTACHED, FixturePhase.PREPARED, FixturePhase.RETAINED)
    ):
        store.append(record, phase_facts(phase), expected_sequence=sequence)
    event = store.append(record, phase_facts(FixturePhase.DISPATCHING), expected_sequence=4)
    assert event.facts.address == "192.0.2.4"
    assert event.facts.evidence_sha256 == "e" * 64
    assert not hasattr(event, "release")


@pytest.mark.parametrize("phase", [FixturePhase.PREPARED, FixturePhase.DISPATCHING])
def test_prepare_dispatch_require_nonzero_address_and_evidence(phase):
    with pytest.raises(FixtureJournalError):
        replace(phase_facts(phase), address="0.0.0.0")
    with pytest.raises(FixtureJournalError):
        replace(phase_facts(phase), evidence_sha256=None)


@pytest.mark.parametrize("server", ["a..b", "999.999.999.999", "0.0.0.0"])
def test_admission_binding_uses_exact_protected_plan_grammar(server):
    value = admission_example()
    value["binding"]["server"] = server
    with pytest.raises(FixtureJournalError):
        encode_fixture_admission(value)


def test_retained_unknown_requires_actual_evidence_and_never_invents_a_return():
    facts = replace(
        phase_facts(FixturePhase.RETAINED), reason=FixtureRetentionReason.OUTPUT_UNKNOWN
    )
    assert facts.return_value is None
    assert facts.errno is None
    with pytest.raises(FixtureJournalError):
        replace(facts, evidence_sha256=None)


def test_rehashed_history_cannot_change_prepared_address_after_admission(store):
    record = store.admit(owned_admission())
    for sequence, phase in enumerate(
        (
            FixturePhase.PLANNED,
            FixturePhase.ATTACHED,
            FixturePhase.PREPARED,
            FixturePhase.DISPATCHING,
        )
    ):
        store.append(record, phase_facts(phase), expected_sequence=sequence)
    name = store.path / f"{record.attempt_id}.00000004.event.json"
    body, _digest = module._unpack(name.read_bytes())
    cast("dict[str, object]", body["facts"])["address"] = "192.0.2.5"
    name.write_bytes(encode_fixture_event(body))
    with pytest.raises(FixtureJournalError):
        store.inspect()


def test_ancestor_close_ambiguity_is_tracked_and_drains_known_child_once(
    store, monkeypatch, tmp_path
):
    native_close, native_open = os.close, os.open
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"owned")
    reused, attempts, fault_indices = [], [], []

    def close_ancestor(descriptor):
        attempts.append(descriptor)
        if str(Path(f"/proc/self/fd/{descriptor}").readlink()) == "/" and not reused:
            fault_indices.append(len(attempts) - 1)
            native_close(descriptor)
            reused.append(native_open(replacement, os.O_RDONLY | os.O_CLOEXEC))
            assert reused[0] == descriptor
            message = "owned ancestor-close ambiguity"
            raise KeyboardInterrupt(message)
        return native_close(descriptor)

    monkeypatch.setattr(module.os, "close", close_ancestor)
    try:
        with pytest.raises(KeyboardInterrupt, match="owned ancestor-close ambiguity"):
            store.inspect()
        assert store._uncertain == (reused[0],)
        # A prior healthy proc-stat FD may have the same numeric value. Only
        # attempts on the incarnation whose ownership was lost are retries.
        assert attempts[fault_indices[0] :].count(reused[0]) == 1
        assert store._owned == {store._directory}

        def forbidden(*_args, **_kwargs):
            pytest.fail("uncertain ancestor custody attempted a new open")

        monkeypatch.setattr(module.os, "open", forbidden)
        monkeypatch.setattr(module, "_process_start", forbidden)
        with pytest.raises(FixtureJournalError):
            store.inspect()
        assert os.fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        if reused:
            native_close(reused[0])


def test_directory_close_is_attempted_once_under_ambiguity(store, monkeypatch, tmp_path):
    native = os.close
    target = store._directory
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"owned")
    extra = []

    def ambiguous_close(descriptor):
        if descriptor == target and not extra:
            native(descriptor)
            opened = os.open(replacement, os.O_RDONLY | os.O_CLOEXEC)
            if opened != descriptor:
                os.dup2(opened, descriptor, inheritable=False)
                native(opened)
            extra.append(descriptor)
            raise OSError(errno.EINTR, "owned close ambiguity")
        return native(descriptor)

    monkeypatch.setattr(module.os, "close", ambiguous_close)
    try:
        with pytest.raises(OSError, match="owned close ambiguity"):
            store.close()
        store.close()
        assert os.fstat(extra[0]).st_ino == replacement.stat().st_ino
    finally:
        if extra:
            native(extra[0])


def test_actual_fork_cannot_reuse_journal_owner(store):
    child = os.fork()
    if child == 0:
        try:
            store.inspect()
        except FixtureJournalError:
            os._exit(0)
        os._exit(1)
    waited, status = os.waitpid(child, 0)
    assert waited == child
    assert os.waitstatus_to_exitcode(status) == 0
    assert store.inspect().records == ()


def test_truthful_preparation_failure_return_and_post_fence_observation_fit(store):
    record = store.admit(owned_admission())
    phases = (
        FixturePhase.PLANNED,
        FixturePhase.ATTACHED,
        FixturePhase.RETURNED,
        FixturePhase.FENCED,
        FixturePhase.OBSERVED,
    )
    for sequence, phase in enumerate(phases):
        store.append(record, phase_facts(phase), expected_sequence=sequence)
    event = store.append(
        record, phase_facts(FixturePhase.PLANNED, step=2), expected_sequence=len(phases)
    )
    assert event.facts.step == 2


def test_process_replacement_after_retention_cannot_change_step_provenance(store):
    record = store.admit(owned_admission())
    for sequence, phase in enumerate(
        (FixturePhase.PLANNED, FixturePhase.ATTACHED, FixturePhase.RETAINED)
    ):
        store.append(record, phase_facts(phase), expected_sequence=sequence)
    facts = phase_facts(FixturePhase.RETURNED)
    assert facts.process is not None
    changed = replace(
        facts, process=replace(facts.process, start_ticks=facts.process.start_ticks + 1)
    )
    with pytest.raises(FixtureJournalError):
        store.append(record, changed, expected_sequence=3)


def test_wrong_process_header_refuses_before_publication(store):
    with pytest.raises(FixtureJournalError):
        store.admit(encode_fixture_admission(admission_example()))
    assert file_snapshot(store.path) == {}


def test_no_data_factory_constructs_protected_plan_or_current_admission():
    record = decode_fixture_admission(encode_fixture_admission(admission_example()))
    wrong_lease: Any = True
    with pytest.raises(FixtureJournalError):
        ProtectedOperatorFixtureJournal(cast("Any", {}), wrong_lease)
    with pytest.raises(FixtureJournalError):
        CurrentFixtureAdmission(cast("Any", {}), record, _key=object())


def test_private_golden_bytes_are_exact():
    base = Path("tests/fixtures/schemas/private")
    assert (base / "operator-fixture-admission.json").read_bytes() == encode_fixture_admission(
        admission_example()
    )
    assert (base / "operator-fixture-event.json").read_bytes() == encode_fixture_event(
        event_example()
    )


def test_actual_host312_import_and_frame_decode_are_stdlib_only():
    script = """import pathlib,sys,types
root=pathlib.Path.cwd();p=types.ModuleType('hfcache');p.__path__=[str(root/'src/hfcache')];sys.modules['hfcache']=p
from hfcache.storage_provider_fixture_journal import decode_fixture_admission,decode_fixture_event
base=root/'tests/fixtures/schemas/private'
admission=decode_fixture_admission((base/'operator-fixture-admission.json').read_bytes())
event=decode_fixture_event((base/'operator-fixture-event.json').read_bytes())
assert event.previous_sha256==admission.digest
assert not {'pydantic','sqlite3','hfcache.config'}.intersection(sys.modules)
"""
    result = subprocess.run(
        ["/usr/bin/python3.12", "-I", "-S", "-B", "-c", script], check=False, capture_output=True
    )
    assert result.returncode == 0, result.stderr
