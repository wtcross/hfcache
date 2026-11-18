"""Same-plan native completion; local mechanics, never Root/NFS qualification."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import threading
from contextlib import nullcontext, suppress
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_fixture_journal as module
from hfcache import storage_provider_fixture_manifest as manifest_module
from hfcache.storage_provider_fixture_cgroup import (
    FixtureCohortFence,
    FixtureCohortScope,
    FixtureHelperPhase,
    OperatorFixtureHelperCgroup,
)
from hfcache.storage_provider_fixture_executor import (
    FixtureExecutorError,
    OperatorFixtureExecution,
    ProtectedOperatorFixtureExecutor,
)
from hfcache.storage_provider_fixture_journal import (
    ATTEMPT_RESERVATION,
    MAX_JOURNAL_BYTES,
    CompletedFixtureOwner,
    FixtureJournalError,
    FixturePhase,
    FixtureProcessFacts,
    ProtectedOperatorFixtureJournal,
    _FixtureJournalStore,
)
from hfcache.storage_provider_fixture_manifest import (
    FixtureManifestError,
    ProtectedOperatorFixtureLaunchProducer,
)
from hfcache.storage_provider_fixture_outcome import (
    FixtureHelperPreparedAddress,
    FixtureOutcomeScope,
    encode_fixture_helper_prepared_address,
)
from hfcache.storage_provider_fixture_plan import (
    OperatorFixtureApproval,
    OperatorFixtureBinding,
    OperatorFixtureLease,
    OperatorFixtureLimits,
    ProtectedOperatorFixturePlan,
)
from hfcache.storage_provider_fixture_program import ProtectedOperatorFixtureProgram
from hfcache.storage_provider_fixture_resource import (
    FixtureResourceError,
    OperatorFixtureMountResource,
)
from hfcache.storage_provider_fixture_target import ProtectedOperatorFixtureTarget
from tests.fixtures.examples import storage_provider_fixture_admission


@pytest.fixture
def logical(tmp_path, monkeypatch):  # noqa: PLR0915 - one scoped local native-owner fixture
    """Actual files/FLOCK/SDK guard; explicit Root/host/program/cgroup qualifiers.

    No privileged constructor, H byte, service, mount or NFS action executes.
    Native close/registration/final guards and immutable local publication run.
    """
    assert os.getuid() != 0
    monkeypatch.setattr(os, "getresuid", lambda: (0, 0, 0))
    plan = object.__new__(ProtectedOperatorFixturePlan)
    example = storage_provider_fixture_admission()
    value = example["binding"]
    binding = OperatorFixtureBinding(
        value["server"],
        value["export"],
        tuple(value["mount_options"]),
        value["capacity_domain"],
        value["capacity_policy_version"],
    )
    plan._approval = OperatorFixtureApproval(
        example["plan_id"],
        example["boot_id"],
        "linux-nfs4.2-tcp-sys-v1",
        example["program_profile_sha256"],
        os.getuid(),
        os.getgid(),
        (binding, replace(binding, export="/approved/second")),
        OperatorFixtureLimits(1024, 1024, 3, MAX_JOURNAL_BYTES),
    )
    plan._digest = example["plan_sha256"]
    plan._managed = Path(f"/run/hfcache-stage3-fixture-{example['plan_id']}/managed")
    plan._custody = tmp_path / "custody"
    plan._custody.mkdir(mode=0o700)
    (plan._custody / "inputs").mkdir(mode=0o700)
    directory = plan._custody / "journal"
    directory.mkdir(mode=0o700)
    monkeypatch.setattr(plan, "validate", lambda: None)
    lease = object.__new__(OperatorFixtureLease)
    lease._plan = plan
    monkeypatch.setattr(lease, "validate", lambda: None)
    monkeypatch.setattr(lease, "commit_guard", nullcontext)
    monkeypatch.setattr(lease, "retained_metadata_guard", nullcontext)
    journal = object.__new__(ProtectedOperatorFixtureJournal)
    journal.plan, journal.lease = plan, lease
    journal._pid, journal._start = module._process_start()
    journal._token, journal._mutex = object(), threading.RLock()
    journal._admission, journal._bound_owner, journal._completing = None, None, None
    journal._completed = {}
    journal._store = _FixtureJournalStore(
        directory, owner_uid=os.getuid(), max_attempts=3, max_bytes=MAX_JOURNAL_BYTES
    )
    counter = [0]

    def body(index):
        counter[0] += 1
        value = storage_provider_fixture_admission()
        value.update(
            attempt_id=f"{counter[0]:032x}",
            binding_index=index,
            binding=asdict(plan.approval.bindings[index]),
            target=str(plan.mountpoint(index)),
            child_name=f".hfcache-stage3-{plan.approval.plan_id}-{counter[0] + 100:032x}",
        )
        value["binding"]["mount_options"] = list(value["binding"]["mount_options"])
        value["owner"] = {"pid": journal._pid, "start_ticks": journal._start}
        return value

    monkeypatch.setattr(journal, "_body", body)

    def root_directory(info, _path):
        assert stat.S_ISDIR(info.st_mode)
        assert info.st_uid in {0, os.getuid()}
        assert not info.st_mode & 0o022 or info.st_mode & stat.S_ISVTX

    def root_record(info):
        manifest_module._need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid())
        manifest_module._need(info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o400)

    monkeypatch.setattr(manifest_module, "_root_directory", root_directory)
    monkeypatch.setattr(manifest_module, "_root_record", root_record)
    monkeypatch.setattr(OperatorFixtureExecution, "_start", lambda _self: None)
    owners = []

    def owner(admission, *, prepare=True):
        program = object.__new__(ProtectedOperatorFixtureProgram)
        program._plan, program._pid = plan, os.getpid()
        program._digest = "8" * 64
        program._failed = program._closed = program._borrowed = False
        program._uncertain_descriptors, program._owned = (), {}
        monkeypatch.setattr(program, "validate", lambda: None)
        sdk = object.__new__(ProtectedOperatorFixtureExecutor)
        sdk.plan, sdk.lease, sdk.journal, sdk.program = plan, lease, journal, program
        sdk._pid, sdk._mutex, sdk._token = os.getpid(), threading.RLock(), object()
        sdk._cleanup_key, sdk._completion_key = object(), object()
        sdk._completed_owner, sdk._current = None, None
        sdk._archive_grant = None
        sdk._executions = []
        sdk._closed = False
        sdk.producer = ProtectedOperatorFixtureLaunchProducer(plan, lease, journal, program)
        target = object.__new__(ProtectedOperatorFixtureTarget)
        target._admission = admission
        monkeypatch.setattr(target, "validate_before_effect", lambda: None)
        owners.append(sdk)
        if not prepare:
            return sdk, None
        execution = sdk.prepare(admission, target, FixtureHelperPhase.MOUNT_EXPORT)
        assert execution._failure is None
        return sdk, execution

    def finish(sdk, execution, before_close=None):  # noqa: PLR0915 - one actual process/EOF/fence sequence
        # Only kernel/source qualifications are vectors. Process/reap/EOF and
        # native fence publication/journal append/final SDK close are actual.
        process = subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", "-c", "pass"], stdout=subprocess.PIPE
        )
        try:
            execution._process = process
            execution._pidfd = execution._own(os.pidfd_open(process.pid, 0))
            execution._birth = int(
                Path(f"/proc/{process.pid}/stat").read_bytes().rpartition(b") ")[2].split()[19]
            )
            assert process.wait(timeout=5) == 0
            assert process.stdout is not None
            assert process.stdout.read() == b""
            execution._close("_pidfd")
            scope = FixtureOutcomeScope(
                plan.approval.plan_id,
                plan.digest,
                execution.admission.record.attempt_id,
                execution.admission.record.digest,
                "7" * 64,
                execution.admission.record.binding_index,
                "mount-export",
            )
            execution._scope = scope
            execution._prepared = FixtureHelperPreparedAddress(scope, "192.0.2.7")
            execution._prepared_frame = encode_fixture_helper_prepared_address(execution._prepared)
            group = object.__new__(OperatorFixtureHelperCgroup)
            group.scope = FixtureCohortScope(
                scope.plan_id,
                scope.plan_sha256,
                scope.attempt_id,
                scope.admission_sha256,
                scope.binding_index,
                FixtureHelperPhase.MOUNT_EXPORT,
                f"/system.slice/hfcache-storage-provider-test-{scope.plan_id}.service/fixture-{scope.attempt_id}-mount-export",
            )
            group._token, group._fenced = object(), True
            group._cohort_identity = (1, 2, stat.S_IFDIR | 0o700, 0, 0)
            group._parent_identity = (1, 1, stat.S_IFDIR | 0o700, 0, 0)
            execution._group = group
            execution._facts = FixtureProcessFacts(
                process.pid, execution._birth, group.scope.cgroup, "1" * 64, "2" * 64, "3" * 64
            )
            execution._event(FixturePhase.PLANNED)
            execution._event(FixturePhase.ATTACHED)
            for prefix in ("_ready", "_result"):
                r, w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
                setattr(execution, prefix + "_r", execution._own(r))
                setattr(execution, prefix + "_w", execution._own(w))
                execution._close(prefix + "_w")
                assert os.read(r, 1) == b""
                setattr(execution, prefix + "_eof", True)
                execution._close(prefix + "_r")
            execution._ready_buffer = b"R"
            execution._attached_recorded = True
            execution._aborted = True
            execution._fence = FixtureCohortFence(group, group._token)
            sdk.producer._active_admission = execution.admission
            source = tmp_path / "source"
            if not source.exists():
                source.write_bytes(b"owned-source")
                source.chmod(0o400)
            fd = os.open(source, os.O_RDONLY | os.O_CLOEXEC)
            try:
                sdk.producer._budget((fd,), execution.admission.record.attempt_id + ".mount-export")
            finally:
                os.close(fd)
            execution._record_actual_fence(execution._fence)
            execution._component_finished = True
            sdk._current = None
            if before_close is not None:
                before_close(sdk, execution)
            return sdk.close()
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            if process.stdout is not None:
                process.stdout.close()

    try:
        yield SimpleNamespace(
            journal=journal, plan=plan, lease=lease, owner=owner, finish=finish, owners=owners
        )
    finally:
        for sdk in owners:
            for record in sdk.producer._records.values():
                if record.descriptor >= 0:
                    sdk.producer.close_record(record)
            if not sdk.producer._closed:
                with suppress(FixtureManifestError):
                    sdk.producer.close()
        journal._store.close()


def snapshot(path):
    return {p.name: p.read_bytes() for p in path.iterdir()}


def test_actual_closed_owner_allows_two_then_three_same_plan_admissions(logical):
    j = logical.journal
    a = j.admit(0)
    sdk1, e1 = logical.owner(a)
    c1 = logical.finish(sdk1, e1)
    assert type(c1) is CompletedFixtureOwner
    before = snapshot(j._store.path)
    with pytest.raises(FixtureJournalError):
        a.validate()
    b = j.admit(1)
    assert b.record.attempt_id != c1.record.attempt_id
    assert all((j._store.path / name).read_bytes() == raw for name, raw in before.items())
    sdk2, e2 = logical.owner(b)
    assert e2._sequence == 0
    assert e2._step == 1
    c2 = logical.finish(sdk2, e2)
    c1.validate()
    c2.validate()
    c = j.admit(0)
    c1.validate()
    c2.validate()
    assert len(j.inspect().records) == 3
    with pytest.raises(FixtureJournalError):
        a.validate()
    with pytest.raises(FixtureJournalError):
        b.validate()
    assert c.record.binding_index == 0


def test_history_or_fake_completed_data_cannot_finish_owner(logical):
    j = logical.journal
    a = j.admit(0)
    before = snapshot(j._store.path)
    with pytest.raises(FixtureJournalError):
        CompletedFixtureOwner(j, cast("Any", object()), a, (), _key=True)
    with pytest.raises(FixtureJournalError):
        j.admit(1)
    assert snapshot(j._store.path) == before


def test_close_before_actual_fence_cannot_complete(logical):
    j = logical.journal
    a = j.admit(0)
    sdk, _ = logical.owner(a)
    with pytest.raises(ValueError, match="execution"):
        sdk.close()
    assert j._completed == {}
    with pytest.raises(FixtureJournalError):
        j.admit(1)


def test_historical_actual_bytes_and_native_file_count_stay_charged(logical):
    j = logical.journal
    a = j.admit(0)
    sdk, e = logical.owner(a)
    logical.finish(sdk, e)
    old = snapshot(j._store.path)
    actual = sum(len(raw) for raw in old.values())
    assert j.inspect().reserved_bytes == actual
    assert j._reserved_file_count(j.inspect()) == len(old)
    b = j.admit(1)
    history = j.inspect()
    assert history.reserved_bytes == actual + ATTEMPT_RESERVATION
    assert j._reserved_file_count(history) == len(old) + 97
    assert b.record.binding_index == 1


def test_lower_byte_limit_refuses_next_scope_without_deleting_history(logical):
    j = logical.journal
    a = j.admit(0)
    sdk, e = logical.owner(a)
    cap = logical.finish(sdk, e)
    before = snapshot(j._store.path)
    actual = sum(map(len, before.values()))
    j._store.max_bytes = actual + ATTEMPT_RESERVATION - 1
    with pytest.raises(FixtureJournalError):
        j.admit(1)
    assert snapshot(j._store.path) == before
    cap.validate()


def test_exact_old_event_bytes_cannot_be_rewritten_for_budget_credit(logical):
    j = logical.journal
    a = j.admit(0)
    sdk, e = logical.owner(a)
    logical.finish(sdk, e)
    event = next(j._store.path.glob("*.event.json"))
    event.write_bytes(event.read_bytes() + b" ")
    with pytest.raises(FixtureJournalError):
        j.admit(1)
    assert len(j._store._snapshot_files) >= 1


def test_fresh_wrapper_and_transplanted_native_token_cannot_complete_history(logical):
    j = logical.journal
    a = j.admit(0)
    sdk, e = logical.owner(a)
    cap = logical.finish(sdk, e)
    before = snapshot(j._store.path)
    j._store.close()
    fresh = object.__new__(ProtectedOperatorFixtureJournal)
    fresh.plan, fresh.lease = j.plan, j.lease
    fresh._pid, fresh._start = module._process_start()
    fresh._token, fresh._mutex = object(), threading.RLock()
    fresh._admission, fresh._bound_owner, fresh._completing = None, None, None
    fresh._completed = {}
    fresh._body = j._body
    fresh._store = _FixtureJournalStore(
        j._store.path, owner_uid=os.getuid(), max_attempts=3, max_bytes=MAX_JOURNAL_BYTES
    )
    try:
        with pytest.raises(FixtureJournalError):
            fresh.admit(1)
        assert snapshot(fresh._store.path) == before
        fresh._completed[cap._record.attempt_id] = (
            cap  # Even a real foreign token cannot transfer scope.
        )
        with pytest.raises(FixtureJournalError):
            fresh._completed_history(fresh._store.inspect(), require_all=True)
    finally:
        fresh._store.close()
    cap.validate()


@pytest.mark.parametrize("failure", ["program", "producer", "lease"])
def test_source_or_lease_uncertainty_prevents_native_completion(logical, monkeypatch, failure):
    j = logical.journal
    a = j.admit(0)
    sdk, e = logical.owner(a)

    def hold(owner, _execution):
        if failure == "program":
            owner.program._failed = True
        elif failure == "producer":
            owner.producer._uncertain = (-1,)
        else:

            def refuse():
                raise FixtureJournalError

            monkeypatch.setattr(logical.lease, "retained_metadata_guard", refuse)

    try:
        with pytest.raises((FixtureExecutorError, FixtureJournalError)):
            logical.finish(sdk, e, before_close=hold)
        assert j._completed == {}
        assert not sdk._closed
        with pytest.raises(FixtureJournalError):
            j.admit(1)
    finally:
        sdk.program._failed = False
        sdk.producer._uncertain = ()
        monkeypatch.setattr(logical.lease, "retained_metadata_guard", nullcontext)


def test_completed_history_event_deletion_never_releases_capacity(logical):
    j = logical.journal
    a = j.admit(0)
    sdk, e = logical.owner(a)
    cap = logical.finish(sdk, e)
    event = sorted(j._store.path.glob("*.event.json"))[-1]
    event.unlink()  # Deliberate owned local corruption vector, never production cleanup.
    with pytest.raises(FixtureJournalError):
        j.admit(1)
    cap.validate()


def test_direct_completion_entry_keeps_executor_before_journal_lock_order(logical):
    j = logical.journal
    a = j.admit(0)
    sdk, _ = logical.owner(a)
    actual = sdk._mutex
    waiting = threading.Event()
    errors = []

    class Tracked:
        def __enter__(self):
            waiting.set()
            return actual.__enter__()

        def __exit__(self, *args):
            return actual.__exit__(*args)

    sdk._mutex = cast("Any", Tracked())

    def invoke():
        try:
            j._complete_owner(sdk, _key=sdk._completion_key)
        except ValueError as error:
            errors.append(error)

    thread = threading.Thread(target=invoke)
    try:
        with actual:
            thread.start()
            assert waiting.wait(2)
            acquired = j._mutex.acquire(timeout=0.5)
            assert acquired
            if acquired:
                j._mutex.release()
        thread.join(timeout=2)
        assert not thread.is_alive()
        assert errors
        assert j._completed == {}
    finally:
        sdk._mutex = actual
        thread.join(timeout=2)


def test_renewed_producer_cannot_spend_historical_journal_file_slots(logical):
    j = logical.journal
    logical.plan._approval = replace(
        logical.plan.approval, limits=replace(logical.plan.approval.limits, max_files=132)
    )
    a = j.admit(0)
    sdk, e = logical.owner(a)
    logical.finish(sdk, e)
    old_inputs = snapshot(logical.plan.custody_path / "inputs")
    b = j.admit(1)
    sdk2, e2 = logical.owner(b)
    with pytest.raises(ValueError, match="input"):
        logical.finish(sdk2, e2)
    assert all(
        (logical.plan.custody_path / "inputs" / name).read_bytes() == raw
        for name, raw in old_inputs.items()
    )
    assert len(j._completed) == 1


def test_attempt_cap_preserves_all_completed_history(logical):
    j = logical.journal
    caps = []
    for index in (0, 1, 0):
        admission = j.admit(index)
        sdk, e = logical.owner(admission)
        caps.append(logical.finish(sdk, e))
    before = snapshot(j._store.path)
    with pytest.raises(FixtureJournalError):
        j.admit(1)
    assert snapshot(j._store.path) == before
    for owner in caps:
        owner.validate()


def test_uncancelled_actual_resource_blocks_completion_until_native_cancel(logical):
    j = logical.journal
    a = j.admit(0)
    sdk, e = logical.owner(a)
    e._native_prepared = True  # Explicit ready/kernel qualification only; no H effect.
    resource = OperatorFixtureMountResource(e, _key=e._resource_key)
    with pytest.raises(FixtureResourceError):
        logical.finish(sdk, e)
    assert j._completed == {}
    assert not sdk._closed
    resource.cancel_pre_effect(e._fence)
    cap = sdk.close()
    assert type(cap) is CompletedFixtureOwner
    cap.validate()
    assert j.admit(1).record.binding_index == 1


def test_forked_completed_token_refuses_before_inherited_journal_mutex(logical):
    j = logical.journal
    a = j.admit(0)
    sdk, e = logical.owner(a)
    cap = logical.finish(sdk, e)
    r, w = os.pipe()
    child = os.fork()
    if child == 0:
        os.close(r)
        try:

            class Forbidden:
                def __enter__(self):
                    os.write(w, b"M")
                    raise RuntimeError  # noqa: TRY301 - fork child trap must never run

                def __exit__(self, *_args):
                    return False

            j._mutex = cast("Any", Forbidden())
            try:
                cap.validate()
            except FixtureJournalError:
                os.write(w, b"P")
            os._exit(0)
        except BaseException:  # noqa: BLE001 - child reports every failure without parent cleanup
            os._exit(2)
    os.close(w)
    try:
        assert os.read(r, 8) == b"P"
        assert os.waitpid(child, 0)[1] == 0
    finally:
        os.close(r)
    cap.validate()


def test_empty_fresh_sdk_close_completes_no_admission(logical):
    j = logical.journal
    a = j.admit(0)
    sdk, _ = logical.owner(a, prepare=False)
    assert sdk.close() is None
    assert sdk.completed_owner is None
    assert j._completed == {}
    assert j._bound_owner is None
    with pytest.raises(FixtureJournalError):
        j.admit(1)
    assert j.require_current(a) is None


@pytest.mark.parametrize("error_type", [RuntimeError, KeyboardInterrupt])
def test_ambiguous_final_input_close_keeps_owner_and_never_retries_slot(
    logical, monkeypatch, error_type, tmp_path
):
    j = logical.journal
    a = j.admit(0)
    sdk, e = logical.owner(a)
    native_close, native_open = os.close, os.open
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"retained")
    directory = sdk.producer._directory
    replacements = []
    attempts = []

    def ambiguous(fd):
        if fd == directory:
            attempts.append(fd)
            native_close(fd)
            opened = native_open(replacement, os.O_RDONLY | os.O_CLOEXEC)
            if opened != fd:
                os.dup2(opened, fd, inheritable=False)
                native_close(opened)
            replacements.append(fd)
            raise error_type
        native_close(fd)

    monkeypatch.setattr(manifest_module.os, "close", ambiguous)
    try:
        with pytest.raises(FixtureManifestError):
            logical.finish(sdk, e)
        assert sdk.producer._uncertain == (directory,)
        assert sdk.producer._directory < 0
        assert j._completed == {}
        assert os.fstat(directory).st_ino == replacement.stat().st_ino
        with pytest.raises(FixtureExecutorError):
            sdk.close()
        assert attempts == [directory]
        with pytest.raises(FixtureJournalError):
            j.admit(1)
    finally:
        monkeypatch.setattr(manifest_module.os, "close", native_close)
        for fd in replacements:
            native_close(fd)


def test_dispatch_reservation_charges_completed_historical_journal_files(
    logical, monkeypatch, tmp_path
):
    j = logical.journal
    a = j.admit(0)
    sdk, e = logical.owner(a)
    logical.finish(sdk, e)
    b = j.admit(1)
    sdk2, e2 = logical.owner(b)
    owner = sdk2.producer
    owner._active_admission = b
    prefix = b.record.attempt_id + ".mount-export"
    source = tmp_path / "dispatch-source"
    body = b"owned-source"
    source.write_bytes(body)
    fd = os.open(source, os.O_RDONLY | os.O_CLOEXEC)
    try:
        owner._budget((fd,), prefix)
    finally:
        os.close(fd)
    e2._launch = owner.publish(
        prefix + ".launch", b"unit opaque launch", maximum=manifest_module.MAX_FIXTURE_LAUNCH_BYTES
    )
    monkeypatch.setattr(
        sdk2.program, "_files", lambda: (SimpleNamespace(file=SimpleNamespace(body=body)),)
    )
    owner._dispatch_reservation(e2)
    history = j.inspect()
    count, _ = owner._inventory()
    remaining = 32 - len(owner._records)
    required = 1 + j._reserved_file_count(history) + count + remaining
    legacy = 1 + 97 + count + remaining
    assert required > legacy
    logical.plan._approval = replace(
        logical.plan.approval, limits=replace(logical.plan.approval.limits, max_files=legacy)
    )
    before = snapshot(owner._path)
    with pytest.raises(FixtureManifestError):
        owner._dispatch_reservation(e2)
    assert snapshot(owner._path) == before
    assert not e2._effect_attempted
