"""Bounded queue and real thread lifecycle with explicit unit-only fake custody.

These tests never qualify Root bootstrap, a global flock, manager effects, NFS,
or SQL completion. Actual platform-Python import is independent of those fakes.
"""

import inspect
import json
import os
import subprocess
import threading
import time
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from hfcache import storage_provider_broker as module
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease
from hfcache.storage_provider_broker import (
    CoordinatorState,
    ProtectedProviderCoordinator,
    ProviderCoordinatorError,
    _WorkLedger,
    provider_workflow,
)
from hfcache.storage_provider_executor import (
    ProtectedProviderExecutor,
    ProviderExecutionObservation,
    ProviderPayloadExecution,
)
from hfcache.storage_provider_journal import JournalRecord, ProviderEffectJournal, _process_start
from hfcache.storage_provider_manager import SystemManagerMountAdapter
from hfcache.storage_provider_manifest import ProviderManifestError, ProviderPhysicalOwner
from hfcache.storage_provider_protocol import (
    decode_reply,
    decode_request,
    encode_reply,
    encode_request,
)
from tests.fixtures.examples import (
    storage_provider_initialization_request,
    storage_provider_request,
)
from tests.unit.test_storage_provider_protocol import _message, _original_body, _rehash

if TYPE_CHECKING:
    from hfcache.storage_provider_bootstrap import ProviderBootstrapSettings
    from hfcache.storage_provider_manager import ProtectedManagerScope
    from hfcache.storage_provider_manifest import ProtectedProviderManifestStore


def message(*, action="validate", original=False, index=1):
    if original:
        body = _original_body(action=action)
    else:
        request = (
            storage_provider_initialization_request()
            if action == "initialize"
            else storage_provider_request()
        )
        body = request.model_dump(mode="json")
        body["action"] = action
    body["operation_id"] = f"{index:032x}"
    return decode_request(encode_request(_message(_rehash(body))))


def owner(target="other"):
    return ProviderPhysicalOwner(
        target, "22222222-2222-4222-8222-222222222222", "192.0.2.1", "0x1234", 1
    )


def test_queue_freezes_context_replays_exactly_and_never_retargets():
    ledger = _WorkLedger()
    request = message()
    first = ledger.submit(request, (owner(),))
    assert ledger.submit(request, (owner(),)) is first
    assert len(ledger.pending) == 1
    before = ledger.bytes
    with pytest.raises(ProviderCoordinatorError):
        ledger.submit(request, (replace(owner(), root_inode=2),))
    body = json.loads(request.canonical_bytes)
    body["owner_id"] = "b" * 32
    with pytest.raises(ProviderCoordinatorError):
        ledger.submit(decode_request(encode_request(body)), (owner(),))
    assert ledger.bytes == before
    assert len(ledger.pending) == 1
    assert first.snapshot().request_digest == request.request_digest


def test_queue_requires_explicit_inventory_and_canonicalizes_equivalent_order():
    ledger = _WorkLedger()
    request = message()
    first = ledger.submit(request, (owner("second"), owner("first")))
    assert ledger.submit(request, (owner("first"), owner("second"))) is first
    with pytest.raises(ProviderManifestError):
        ledger.submit(message(index=2), cast("tuple[ProviderPhysicalOwner, ...]", None))
    assert (
        "inventory" in inspect.signature(ProtectedProviderCoordinator.submit_journaled).parameters
    )
    assert (
        inspect.signature(ProtectedProviderCoordinator.submit_journaled)
        .parameters["inventory"]
        .default
        is inspect.Parameter.empty
    )


@pytest.mark.parametrize("limit", ["pending", "retained", "bytes"])
def test_finite_ledger_refuses_before_memory_growth(monkeypatch, limit):
    ledger = _WorkLedger()
    if limit == "pending":
        for index in range(1, module.MAX_PENDING + 1):
            ledger.submit(message(index=index), ())
    elif limit == "retained":
        monkeypatch.setattr(module, "MAX_RETAINED", 1)
        ledger.submit(message(), ())
        ledger.pending.clear()  # Model queue consumption only, no effects/custody.
    else:
        monkeypatch.setattr(module, "MAX_CONTEXT_BYTES", 1)
    before = ledger.bytes, len(ledger.work), len(ledger.pending)
    with pytest.raises(ProviderCoordinatorError):
        ledger.submit(message(index=100), ())
    assert (ledger.bytes, len(ledger.work), len(ledger.pending)) == before


@pytest.mark.parametrize("action", ["validate", "realize", "initialize", "unmount"])
def test_all_workflows_name_required_authority_and_keep_initialization_order(action):
    workflow = provider_workflow(message(action=action))
    assert workflow.action == action
    assert workflow.steps[-1] == "compound-sql-custody"
    assert workflow.missing_seam is not None
    if action == "initialize":
        positions = {step: workflow.steps.index(step) for step in workflow.steps}
        assert positions["creator-fenced"] < positions["control-release"]
        assert positions["control-manager-drained"] < positions["initialize-archive"]
        assert positions["initializer-fenced"] < positions["initialize-validate"]


@pytest.mark.parametrize("action", ["validate", "realize"])
def test_original_adopted_workflow_never_mounts_or_unmounts(action):
    workflow = provider_workflow(message(action=action, original=True))
    assert workflow.steps == ("adopted-validation", "compound-sql-custody")
    assert workflow.missing_seam is None


def test_original_unmount_is_refused_before_queueing():
    ledger = _WorkLedger()
    with pytest.raises(ProviderCoordinatorError):
        ledger.submit(message(action="unmount", original=True), ())
    assert not ledger.work


def native_receipt(request):
    return decode_reply(
        encode_reply(
            {
                "schema_version": 1,
                "controller_id": request.controller_id,
                "operation_id": request.operation_id,
                "owner_id": request.owner_id,
                "request_digest": request.request_digest,
                "command": "execute",
                "phase": "observed",
                "observed_at": "2026-11-16T00:00:02.000000Z",
                "observation": {
                    "observed_at": "2026-11-16T00:00:02.000000Z",
                    "status": "unavailable",
                },
            }
        )
    )


@pytest.fixture
def fake_coordinator(monkeypatch):  # noqa: PLR0915 - one explicit unit-only authority substitution boundary
    # Explicit source-unit substitutions, not a Root/profile/lease qualification.
    monkeypatch.setattr(module.os, "getresuid", lambda: (0, 0, 0))
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    bootstrap.settings = cast(
        "ProviderBootstrapSettings",
        SimpleNamespace(selection_digest="a" * 64, boot_id="fixture-boot"),
    )
    monkeypatch.setattr(bootstrap, "validate", lambda: None)
    monkeypatch.setattr(bootstrap, "authorize", lambda _request: None)
    monkeypatch.setattr(bootstrap, "admission_epoch", lambda: b"unit-fixture-selected-epoch")
    journal = object.__new__(ProviderEffectJournal)
    monkeypatch.setattr(journal, "binds_bootstrap", lambda value: value is bootstrap)
    records: dict[str, JournalRecord] = {}
    lookup_entered, lookup_release = threading.Event(), threading.Event()
    lookup_release.set()

    def lookup(operation):
        lookup_entered.set()
        assert lookup_release.wait(timeout=3)
        return records[operation]

    monkeypatch.setattr(journal, "lookup", lookup)
    monkeypatch.setattr(journal, "require_known", lambda: None)
    lease = object.__new__(ProviderArchiveLease)
    contexts = []

    class FakeContext:
        def __init__(self):
            self.entered, self.exited = 0, 0

        def __enter__(self):
            self.entered += 1
            return lease

        def __exit__(self, *_args):
            self.exited += 1

    def mutation_lock():
        context = FakeContext()
        contexts.append(context)
        return context

    monkeypatch.setattr(bootstrap, "mutation_lock", mutation_lock)
    executor = object.__new__(ProtectedProviderExecutor)
    executor.bootstrap = bootstrap
    executor.store = cast("ProtectedProviderManifestStore", SimpleNamespace(journal=journal))
    executor._current = None
    allow_result = threading.Event()
    observations, retired, stops = [], [], []
    failures: dict[str, BaseException] = {}

    class FakeExecution:
        def __init__(self, request):
            self.request = request

        def observe(self):
            observations.append(self.request.operation_id)
            if "observe" in failures:
                raise failures["observe"]
            if allow_result.is_set():
                return ProviderExecutionObservation(
                    process_exited=True,
                    cohort_fenced=True,
                    observation_overdue=True,
                    failure=None,
                    receipt=native_receipt(self.request),
                )
            return ProviderExecutionObservation(
                process_exited=False,
                cohort_fenced=False,
                observation_overdue=True,
                failure=None,
                receipt=None,
            )

        def retire_completed(self):
            if "retire" in failures:
                raise failures["retire"]
            retired.append(self.request.operation_id)
            executor._current = None
            return object()  # Unit-only stand-in; source never issues this object.

        def request_stop(self):
            stops.append(self.request.operation_id)
            if "stop" in failures:
                raise failures["stop"]

    starts = []

    def start_validation(request, *, lease, inventory):
        starts.append((request, lease, inventory))
        executor._current = object.__new__(ProviderPayloadExecution)
        if "start" in failures:
            raise failures["start"]
        return FakeExecution(request)

    monkeypatch.setattr(executor, "start_validation", start_validation)
    adapters = []
    for purpose in ("archive", "initialize-control"):
        adapter = object.__new__(SystemManagerMountAdapter)
        adapter._bootstrap = bootstrap
        adapter._scope = cast("ProtectedManagerScope", SimpleNamespace(purpose=purpose))
        adapters.append(adapter)
    coordinator = ProtectedProviderCoordinator(
        bootstrap,
        journal=journal,
        executor=executor,
        archive_manager=adapters[0],
        control_manager=adapters[1],
    )

    def admit(request):
        pid, start = _process_start()
        records[request.operation_id] = JournalRecord(
            request,
            "d" * 64,
            b"unit-fixture-selected-epoch",
            "a" * 64,
            "fixture-boot",
            pid,
            start,
            32,
            (),
            (),
        )

    def retained_execution(request, *, interrupted_start=False):
        # Install only explicitly fake EXISTING custody for old observation/stop
        # invariants. No submission API in production can mint this custody.
        item = coordinator._ledger.work[request.operation_id]
        context = mutation_lock()
        item.lease_context, item.lease = context, context.__enter__()
        try:
            item.execution = cast(
                "ProviderPayloadExecution",
                start_validation(request, lease=lease, inventory=item.inventory),
            )
        except BaseException:  # noqa: BLE001 - deliberate fake existing SDK interruption
            assert interrupted_start
            item.state = CoordinatorState.UNCERTAIN
        else:
            item.state = CoordinatorState.EXECUTING

    harness = SimpleNamespace(
        coordinator=coordinator,
        bootstrap=bootstrap,
        journal=journal,
        executor=executor,
        contexts=contexts,
        records=records,
        admit=admit,
        starts=starts,
        allow_result=allow_result,
        observations=observations,
        retired=retired,
        stops=stops,
        failures=failures,
        lookup_entered=lookup_entered,
        lookup_release=lookup_release,
        adapters=adapters,
        retained_execution=retained_execution,
    )
    try:
        yield harness
    finally:
        # These are only fake contexts and a local Python thread: no Root FDs,
        # subprocesses, mounts or genuine stopped capabilities exist in fixture.
        lookup_release.set()
        with coordinator._condition:
            coordinator._active = None
            coordinator._ledger.pending.clear()
            coordinator._ledger.work.clear()
            coordinator._closing = True
            coordinator._condition.notify_all()
        if coordinator._thread is not None:
            coordinator._thread.join(timeout=4)
            assert not coordinator._thread.is_alive()


def wait_state(coordinator, operation, expected):
    deadline = time.monotonic() + 3
    while True:
        snapshot = coordinator.snapshot(operation)
        if snapshot.state == expected:
            return snapshot
        assert time.monotonic() < deadline, snapshot
        time.sleep(0.001)


def test_actual_actor_is_non_daemon_and_idle_close_joins_it(fake_coordinator):
    coordinator = fake_coordinator.coordinator
    coordinator.start()
    assert coordinator._thread.daemon is False
    assert coordinator.lifecycle().actor_alive
    coordinator.close()
    state = coordinator.lifecycle()
    assert state.closed
    assert not state.actor_alive


def test_constructor_refuses_other_journal_even_with_same_bootstrap(fake_coordinator):
    h = fake_coordinator
    other = object.__new__(ProviderEffectJournal)
    h.executor.store.journal = other
    with pytest.raises(ProviderCoordinatorError):
        ProtectedProviderCoordinator(
            h.bootstrap,
            journal=h.journal,
            executor=h.executor,
            archive_manager=h.adapters[0],
            control_manager=h.adapters[1],
        )


def test_actor_start_failure_retains_thread_handle_and_accepted_context(
    fake_coordinator, monkeypatch
):
    h = fake_coordinator
    request = message(original=True)
    h.coordinator.submit_journaled(request, inventory=())

    def fail_start(_thread):
        reason = "unit thread unavailable"
        raise RuntimeError(reason)

    monkeypatch.setattr(threading.Thread, "start", fail_start)
    with pytest.raises(RuntimeError, match="unit thread unavailable"):
        h.coordinator.start()
    state = h.coordinator.lifecycle()
    assert not state.actor_started
    assert not state.actor_alive
    assert state.retained == state.pending == 1
    assert h.coordinator._thread is not None
    with pytest.raises(ProviderCoordinatorError):
        h.coordinator.close()
    # This never-started fake Thread cannot be joined in fixture teardown.
    h.coordinator._thread = None


def test_idle_thread_start_refusal_can_close_without_claiming_actor_start(
    fake_coordinator, monkeypatch
):
    h = fake_coordinator

    def fail_start(_thread):
        reason = "unit thread unavailable"
        raise RuntimeError(reason)

    monkeypatch.setattr(threading.Thread, "start", fail_start)
    with pytest.raises(RuntimeError, match="unit thread unavailable"):
        h.coordinator.start()
    thread = h.coordinator._thread
    h.coordinator.close()
    state = h.coordinator.lifecycle()
    assert state.closed
    assert not state.accepting
    assert not state.actor_started
    assert not state.actor_alive
    assert h.coordinator._thread is thread
    h.coordinator._thread = None  # Fixture never joins a genuinely unstarted Thread.


def test_interrupted_thread_start_remains_unresolved_even_while_idle(fake_coordinator, monkeypatch):
    h = fake_coordinator

    class UnitStartupInterruption(BaseException):
        pass

    def interrupt_start(_thread):
        raise UnitStartupInterruption

    monkeypatch.setattr(threading.Thread, "start", interrupt_start)
    with pytest.raises(UnitStartupInterruption):
        h.coordinator.start()
    assert not h.coordinator.lifecycle().accepting
    with pytest.raises(ProviderCoordinatorError):
        h.coordinator.close()
    assert not h.coordinator.lifecycle().closed
    h.coordinator._thread = None  # Unit stub created no thread to join.


def test_unexpected_actor_exit_is_observable_and_cannot_orphan_accepted_context(
    fake_coordinator, monkeypatch
):
    h = fake_coordinator
    request = message(original=True)
    h.coordinator.submit_journaled(request, inventory=())
    monkeypatch.setattr(h.coordinator, "_run", lambda: None)
    h.coordinator.start()
    h.coordinator._thread.join(timeout=2)
    state = h.coordinator.lifecycle()
    assert state.actor_started
    assert not state.actor_alive
    assert state.retained == state.pending == 1
    assert not state.closed
    with pytest.raises(ProviderCoordinatorError):
        h.coordinator.close()


def test_short_observation_and_duplicate_submit_do_not_wait_for_actor_io(fake_coordinator):
    h = fake_coordinator
    request = message(original=True)
    h.admit(request)
    h.lookup_release.clear()
    h.coordinator.submit_journaled(request, inventory=(owner(),))
    h.coordinator.start()
    assert h.lookup_entered.wait(timeout=2)
    # Real actor is blocked at a deliberate fake journal wait; these calls must
    # complete before that wait is released, proving no shared state-lock hold.
    first = h.coordinator.snapshot(request.operation_id)
    assert first.state == CoordinatorState.CHECKING
    assert h.coordinator.submit_journaled(request, inventory=(owner(),)) == first
    with pytest.raises(ProviderCoordinatorError):
        h.coordinator.close()
    h.lookup_release.set()
    wait_state(h.coordinator, request.operation_id, CoordinatorState.REQUIRES_CONTEXT)
    assert not h.contexts
    assert not h.starts


def test_native_result_never_releases_original_context_or_runs_next_job(fake_coordinator):
    h = fake_coordinator
    first, second = message(original=True), message(original=True, index=2)
    h.admit(first)
    h.admit(second)
    h.coordinator.submit_journaled(first, inventory=())
    h.coordinator.submit_journaled(second, inventory=())
    h.retained_execution(first)
    h.coordinator.start()
    wait_state(h.coordinator, first.operation_id, CoordinatorState.EXECUTING)
    assert h.contexts[0].entered == 1
    h.allow_result.set()
    snapshot = wait_state(h.coordinator, first.operation_id, CoordinatorState.AWAITING_SQL)
    assert snapshot.native_receipt == native_receipt(first)
    assert h.retired == [first.operation_id]
    assert h.contexts[0].exited == 0
    assert len(h.starts) == 1
    assert h.coordinator.snapshot(second.operation_id).state == CoordinatorState.QUEUED
    with pytest.raises(ProviderCoordinatorError):
        h.coordinator.close()
    assert h.coordinator.lifecycle().actor_alive


@pytest.mark.parametrize("where", ["start", "observe", "retire"])
def test_actor_failure_retains_original_context_and_actual_sdk_owner(fake_coordinator, where):
    h = fake_coordinator
    request = message(original=True)
    h.admit(request)
    h.failures[where] = BaseException("unit interruption")
    h.allow_result.set()
    h.coordinator.submit_journaled(request, inventory=())
    h.retained_execution(request, interrupted_start=where == "start")
    h.coordinator.start()
    wait_state(h.coordinator, request.operation_id, CoordinatorState.UNCERTAIN)
    assert h.contexts[0].entered == 1
    assert h.contexts[0].exited == 0
    assert h.executor._current is not None
    with pytest.raises(ProviderCoordinatorError):
        h.coordinator.close()


@pytest.mark.parametrize(
    "field",
    ["process_id", "process_start", "boot_id", "selected_epoch", "selection_digest", "incomplete"],
)
def test_journal_owner_or_epoch_drift_refuses_before_effects(fake_coordinator, field):
    h = fake_coordinator
    request = message(original=True)
    h.admit(request)
    value = getattr(h.records[request.operation_id], field)
    changed = (
        value + 1
        if type(value) is int
        else (
            ("partial",)
            if field == "incomplete"
            else b"changed"
            if type(value) is bytes
            else "changed"
        )
    )
    h.records[request.operation_id] = replace(h.records[request.operation_id], **{field: changed})
    h.coordinator.submit_journaled(request, inventory=())
    h.coordinator.start()
    wait_state(h.coordinator, request.operation_id, CoordinatorState.REQUIRES_RECONCILIATION)
    assert not h.contexts
    assert not h.starts


@pytest.mark.parametrize("action", ["validate", "realize", "initialize", "unmount"])
def test_missing_manager_or_target_custody_stays_explicit_without_effects(fake_coordinator, action):
    h = fake_coordinator
    request = message(action=action)
    h.admit(request)
    h.coordinator.submit_journaled(request, inventory=())
    h.coordinator.start()
    expected = CoordinatorState.REQUIRES_CONTEXT
    snapshot = wait_state(h.coordinator, request.operation_id, expected)
    assert snapshot.reason == "sole-sql-context-issuer-unavailable"
    assert not h.contexts
    assert not h.starts
    assert h.coordinator.archive_manager is h.adapters[0]
    with pytest.raises(ProviderCoordinatorError):
        h.coordinator.close()


def test_request_stop_is_not_a_stop_result_or_lease_release(fake_coordinator):
    h = fake_coordinator
    request = message(original=True)
    h.admit(request)
    h.coordinator.submit_journaled(request, inventory=())
    h.retained_execution(request)
    h.coordinator.start()
    wait_state(h.coordinator, request.operation_id, CoordinatorState.EXECUTING)
    snapshot = h.coordinator.request_stop(request.operation_id)
    assert snapshot.stop_requested
    assert snapshot.native_receipt is None
    deadline = time.monotonic() + 3
    while not h.stops:
        assert time.monotonic() < deadline
        time.sleep(0.001)
    assert h.contexts[0].exited == 0
    assert h.coordinator.snapshot(request.operation_id).state == CoordinatorState.EXECUTING


@pytest.mark.parametrize("stop_failure", [False, True])
def test_uncertain_owned_execution_accepts_only_one_stop_attempt(fake_coordinator, stop_failure):
    h = fake_coordinator
    request = message(original=True)
    h.admit(request)
    h.failures["observe"] = BaseException("unit observer interruption")
    if stop_failure:
        h.failures["stop"] = BaseException("unit stop interruption")
    h.coordinator.submit_journaled(request, inventory=())
    h.retained_execution(request)
    h.coordinator.start()
    wait_state(h.coordinator, request.operation_id, CoordinatorState.UNCERTAIN)
    before = len(h.observations)
    h.coordinator.request_stop(request.operation_id)
    deadline = time.monotonic() + 3
    while not h.stops:
        assert time.monotonic() < deadline
        time.sleep(0.001)
    h.coordinator.request_stop(request.operation_id)
    time.sleep(module._POLL_SECONDS * 2)
    snapshot = h.coordinator.snapshot(request.operation_id)
    assert snapshot.state == CoordinatorState.UNCERTAIN
    assert snapshot.native_receipt is None
    assert h.stops == [request.operation_id]
    assert len(h.observations) == before
    assert h.contexts[0].exited == 0
    assert h.executor._current is not None


@pytest.mark.parametrize("closed_reason", [True, False])
def test_first_unmount_actor_hold_logs_only_closed_local_facts(
    fake_coordinator, monkeypatch, capsys, closed_reason
):
    receiver = fake_coordinator.coordinator
    operation = message(action="unmount")
    work = receiver._ledger.submit(operation, ())
    receiver._actor_identity = threading.get_ident()
    work.state = CoordinatorState.QUEUED

    def refuse(_item):
        if closed_reason:
            reason = "creation-unproved"
            raise module.ManagerAdapterError(reason)
        message = "sensitive arbitrary exception, private source=/secrets"
        raise ValueError(message)

    monkeypatch.setattr(receiver, "_begin", refuse)
    receiver._tick(work)
    assert work.state is CoordinatorState.UNCERTAIN
    assert work.native_receipt is None
    reason = "creation-unproved" if closed_reason else "unverified"
    chunks = capsys.readouterr().err.split()
    assert chunks[:-1] == [
        "Native",
        "managed",
        "unmount",
        "held",
        f"operation={operation.operation_id}",
        f"reason={reason}",
        "source=broker",
    ]
    assert chunks[-1].startswith("line=")
    assert int(chunks[-1].removeprefix("line=")) > 0
    receiver._tick(work)
    assert work.state is CoordinatorState.UNCERTAIN
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("method", ["start", "stop_accepting", "close", "lifecycle"])
def test_fork_copy_refuses_before_inherited_mutex_access(method):
    coordinator = object.__new__(ProtectedProviderCoordinator)
    coordinator._pid = os.getpid() + 1
    with pytest.raises(ProviderCoordinatorError):
        getattr(coordinator, method)()


def test_snapshot_is_data_not_a_mutable_or_stopped_capability():
    snapshot = _WorkLedger().submit(message(), ()).snapshot()
    with pytest.raises(FrozenInstanceError):
        setattr(snapshot, "state", CoordinatorState.AWAITING_SQL)  # noqa: B010 - hostile data mutation
    assert not hasattr(snapshot, "commit_guard")
    assert not hasattr(snapshot, "validate")


def test_actual_platform_python_import_uses_only_captured_stdlib_tcb():
    interpreter = Path("/usr/bin/python3.12")
    if not interpreter.is_file():
        pytest.skip("Actual release interpreter absent; compatibility remains unproved")
    root = Path(module.__file__).parents[1]
    program = r"""
import json,sys,types
package=types.ModuleType('hfcache');package.__path__=[sys.argv[1]];sys.modules['hfcache']=package
from hfcache.storage_provider_broker import CoordinatorState, _WorkLedger
assert not {'sqlite3','pydantic','hfcache.config'}.intersection(sys.modules)
assert not _WorkLedger().work
print(CoordinatorState.QUEUED)
"""
    result = subprocess.run(
        [str(interpreter), "-I", "-S", "-B", "-c", program, str(root / "hfcache")],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "queued\n"
