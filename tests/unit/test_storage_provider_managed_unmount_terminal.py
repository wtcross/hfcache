"""Owned worker, transport, immutable SQLite and durable unmount ACK."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import storage_provider_managed_unmount_actor as actor
from hfcache import storage_provider_transport as ipc
from hfcache.errors import RequestError
from hfcache.storage_provider_broker import CoordinatorState
from hfcache.storage_provider_cgroup import _start
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_helper_cgroup import HelperCohortFence, HelperCohortScope, HelperPhase
from hfcache.storage_provider_helper_ordinary_unmount_executor import OrdinaryUnmountAbsence
from hfcache.storage_provider_helper_ordinary_unmount_program import (
    ProtectedOrdinaryUnmountEffectProgram,
)
from hfcache.storage_provider_helper_ordinary_unmount_result import (
    encode_ordinary_unmount_prepared,
    encode_ordinary_unmount_return,
)
from hfcache.storage_provider_journal import ProviderJournalError
from hfcache.storage_provider_manager import ManagerMountHandle
from hfcache.storage_provider_manager_mounted import _KernelReader, _MountedView
from hfcache.storage_provider_nfs4_syscall import RawNfs4Result
from hfcache.storage_provider_owner_registration import ProtectedProviderOwnerListener
from hfcache.storage_provider_stopped_ack import (
    decode_stopped_ack,
    encode_stopped_ack,
    stopped_result_columns,
)
from hfcache.storage_provider_stopped_outcome import (
    UNMOUNT_GATE_CLOSED,
    ProviderStoppedOutcomeError,
    decode_stopped_outcome,
    encode_stopped_outcome,
)
from tests.fixtures import examples
from tests.unit.test_read_projection_schema import _generation, _manifest_statements, _member
from tests.unit.test_storage_provider_archive_lease_custody import contender
from tests.unit.test_storage_provider_inventory_codec import AT
from tests.unit.test_storage_provider_received_broker import exchange
from tests.unit.test_storage_provider_state import edit

pytest_plugins = [
    "tests.unit.test_storage_provider_helper_ordinary_unmount_executor",
    "tests.unit.test_storage_provider_archive_lease_custody",
]

WORKER = """
import os, sys, time
gate, ready, result = map(int, sys.argv[1:4])
os.write(ready, bytes.fromhex(sys.argv[4]))
os.close(ready)
if os.read(gate, 1) != b'H' or os.read(gate, 1):
    raise SystemExit(70)
os.write(result, bytes.fromhex(sys.argv[5]))
os.close(result)
while True:
    time.sleep(1)
"""


# Keep every pipe open and emit no readiness. An explicit stop closes the gate.
UNPREPARED_WORKER = """
import os
import sys

gate = int(sys.argv[1])
if os.read(gate, 1):
    raise SystemExit(1)
# Let the coordinator observe the stopped gate while its original child is alive.
sys.stdin.buffer.read()
raise SystemExit(70)
"""


def _attach_owned_worker(native, child_reader, lease, monkeypatch, *, source):
    """Real local gated process and FIFO custody. Substitute the actual NFS call."""
    group = native._group
    receipt_scope = native._scope(native._launch)
    group.scope = HelperCohortScope(
        native.message.controller_id,
        native.message.operation_id,
        native.message.owner_id,
        native.message.request_digest,
        HelperPhase.UNMOUNT_ARCHIVE,
        f"/system.slice/hfcache-storage-provider.service/helper-{native.message.operation_id}"
        "-unmount-archive",
    )
    group._token = object()
    group._pid = group._parent._pid = os.getpid()
    group._gate_aborted = False
    group._uncertain_descriptors = ()
    group._fenced = group._removed = False
    native._launch._group = group
    native._retirement_attempted = native._detached = False
    native._raw_result = native._fence = native._absent = native._gate_closed = None
    native._pin = -1
    native._owner.producer = SimpleNamespace(store=SimpleNamespace(_mutex=threading.RLock()))
    native._attachment_read = native._attachment_write = native._ready_write = -1
    native._output_write = native._errors_write = native._result_write = -1
    native._failure = native._failure_phase = None
    native._uncertain = ()
    native._aborted = native._ready_eof = native._output_eof = native._errors_eof = False
    native._result_eof = False
    native._readiness, native._output, native._errors, native._result_data = (
        bytearray() for _ in range(4)
    )
    custody = native._custody = DescriptorCustody(native)
    native._ready, ready = custody.pipe()
    native._result_fd, result = custody.pipe()
    native._output_fd, output = custody.pipe()
    native._errors_fd, errors = custody.pipe()
    group._gate_custody.blocking(group._gate_read, value=True)
    with lease.borrow_descriptor(bootstrap=lease._bootstrap) as original:
        worker = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                source,
                str(child_reader),
                str(ready),
                str(result),
                encode_ordinary_unmount_prepared(receipt_scope).hex(),
                encode_ordinary_unmount_return(
                    receipt_scope, RawNfs4Result("returned-ok", None)
                ).hex(),
            ],
            pass_fds=(child_reader, ready, result, original),
            stdin=subprocess.PIPE,
            stdout=output,
            stderr=errors,
        )
    for fd in (ready, result, output, errors):
        custody.close(fd)
    group._leader = native._process = worker
    group._start_ticks = _start(worker.pid)
    monkeypatch.setattr(native, "observe", type(native).observe.__get__(native))
    monkeypatch.setattr(group, "validate", lambda: None)
    monkeypatch.setattr(group, "request_kill", worker.kill)

    def fence_after_join():
        assert worker.poll() is not None
        assert worker.wait(timeout=0) in {-9, 70}
        group._fenced = group._removed = True
        group._parent._active = None
        return HelperCohortFence(group, group._token)

    monkeypatch.setattr(group, "fence_after_join", fence_after_join)
    return worker, custody


def _local_session(process, monkeypatch):
    """Real broker wire with the installed privileged server credential seam."""
    session = object.__new__(ipc.ProviderBrokerSession)
    session._mutex = threading.RLock()
    session._pid, session._active = os.getpid(), True
    session._custody = ipc._ClientPin(session)
    session._outcome_key, session._outcome_publication = object(), None
    monkeypatch.setattr(
        session, "_exchange_frame", lambda _message, frame: exchange(process, frame)
    )

    @contextmanager
    def registered_broker():
        yield (process.pid, 0, os.getgid()), None

    monkeypatch.setattr(session, "borrow_server", registered_broker)
    return session


def _fixture_registration(loop, received, monkeypatch):
    owner = object.__new__(ProtectedProviderOwnerListener)
    owner._mutex = threading.Lock()
    monkeypatch.setattr(owner, "_registration", object(), raising=False)
    owner._inspection = None
    loop._original_listener = owner

    def require_current(current):
        assert current is received
        current.require_known()
        current.validate()

    monkeypatch.setattr(owner, "require_registered_execution", require_current)
    return owner


def _retain_owned_placement(sql, targets, target_id):
    owner = sql.index
    ((repository,),) = owner.query("SELECT repository_key FROM repositories")
    owner.connection.execute(
        "INSERT INTO upstream_repositories VALUES(1,?,'https://huggingface.co')", (repository,)
    )
    owner.connection.execute("INSERT INTO revisions VALUES(1,?,1,?)", (repository, examples.SHA))
    generation = _generation(1, target_id, "ready")
    owner.connection.execute(generation.sql, generation.parameters)
    owner.connection.execute(
        "INSERT INTO placements VALUES(1,?,?,'archived','{}')", (target_id, repository)
    )
    manifest = examples.manifest()
    for part in _manifest_statements(1, target_id, repository, 1, manifest):
        owner.connection.execute(part.sql, part.parameters)
    member = _member(1, 1, manifest, current=True)
    owner.connection.execute(member.sql, member.parameters)
    owner.connection.execute("INSERT INTO storage_selected_catalogs VALUES(?,1)", (target_id,))
    copies = targets.actual_placements_by_key(repository)
    assert len(copies) == 1
    assert copies[0].target_id == target_id
    return repository, copies


def _progress(coordinator, item, state):
    deadline = time.monotonic() + 8
    while item.state is not state and time.monotonic() < deadline:
        coordinator._tick(item)
        if item.state is CoordinatorState.UNCERTAIN:
            break
        time.sleep(0.02)
    assert item.state is state, (item.state, item.reason)


def _stop_overdue_unmount(native, sql, monkeypatch, *, stop_unknown):
    held = native._drain._mounted
    coordinator, item = held._receiver, held._item
    message, group, worker = item.message, native._group, native._process
    lock = item.lease._bootstrap.settings.archive_lock
    before = coordinator.journal.lookup(message.operation_id).events
    revision = item.revision
    coordinator._tick(item)
    assert item.revision == revision
    native._deadline = time.monotonic()
    for _ in range(2):
        coordinator._tick(item)
    assert item.state is CoordinatorState.ORDINARY_UNMOUNT
    assert item.reason == "unmount-helper-preparation-overdue"
    assert item.revision == revision + 1
    assert native._process is worker
    assert worker.poll() is None
    assert not native._readiness
    assert not group._gate_released
    assert native._dispatch_event is None
    assert coordinator.journal.lookup(message.operation_id).events == before
    assert item.stopped_outcome is None
    assert sql.get(message.operation_id).state == "running"
    assert not contender(lock)
    if stop_unknown:

        def refuse_stop():
            raise OSError

        monkeypatch.setattr(group, "request_kill", refuse_stop)
    coordinator.request_stop(message.operation_id)
    coordinator._tick(item)
    assert item.state is (
        CoordinatorState.UNCERTAIN if stop_unknown else CoordinatorState.ORDINARY_UNMOUNT
    )
    assert item.stop_dispatched
    assert group._gate_aborted
    assert not group._gate_released
    assert worker.poll() is None
    assert not group._fenced
    assert item.stopped_outcome is None
    assert coordinator.journal.lookup(message.operation_id).events == before
    assert sql.get(message.operation_id).state == "running"
    assert not contender(lock)
    assert worker.stdin is not None
    worker.stdin.close()
    if stop_unknown:
        assert worker.wait(timeout=5) == 70
        coordinator._tick(item)
        assert item.state is CoordinatorState.UNCERTAIN
        assert item.stopped_outcome is None
        assert coordinator.journal.lookup(message.operation_id).events == before
        assert sql.get(message.operation_id).state == "running"
        assert not contender(lock)


@pytest.mark.parametrize(
    "disposition",
    ["unmounted", "gate-closed", "changed-mount", "overdue-before-ready", "unknown-stop"],
)
def test_selected_unmount_crosses_real_worker_wire_sql_ack_and_exact_final_lease(  # noqa: PLR0913, PLR0915, PLR0917 - exact owner timeline and fixture dependencies
    owned_native, accepted_unmount, local_bootstrap, request, monkeypatch, disposition
):
    native, child, group, store, _checks = owned_native
    targets, disabled, sql, previous, unmount, message, context, _selected = accepted_unmount
    h, _store, process, loop, _default, _owners = request.getfixturevalue("wire")
    # The selected SQLite fixture deliberately uses a frozen future clock.
    monkeypatch.setattr(
        actor, "datetime", SimpleNamespace(now=lambda _tz: datetime.fromisoformat(AT))
    )
    operation = actor.ManagedUnmountOperation(native._drain)
    held = native._drain._mounted
    coordinator, item = held._receiver, held._item
    assert coordinator is h.coordinator
    assert store is _store
    assert item.message == message
    assert item.received is not None
    listener = _fixture_registration(loop, item.received, monkeypatch)
    registration = listener._registration
    frame = item.received.intake
    local, lock = local_bootstrap
    lease_context = local.mutation_lock()
    lease = item.lease = held._lease = native._lease = lease_context.__enter__()
    item.lease_context = lease_context
    item.managed_unmount = operation
    item.state = CoordinatorState.ORDINARY_UNMOUNT

    # The fake local profile supplied the selected wire context above. Keep
    # the actual original local OFD and verify its close through the real path.
    assert not contender(lock)
    late_stop = disposition in {"overdue-before-ready", "unknown-stop"}
    source = UNPREPARED_WORKER if late_stop else WORKER
    worker, descriptors = _attach_owned_worker(native, child, lease, monkeypatch, source=source)
    reserved = SimpleNamespace(stop_requested=False, frozen=False)
    adapter = held._reservation._adapter
    frozen = message.request
    geometry = native._drain._geometry
    assert geometry is not None
    assert frozen is not None
    handle = ManagerMountHandle(
        message.controller_id,
        message.operation_id,
        message.owner_id,
        message.request_digest,
        frozen.target_id,
        frozen.archive_id,
        frozen.spec_version,
        frozen.spec_digest,
        frozen.provider_policy_version,
        frozen.provider_policy_digest,
        frozen.product_policy_version,
        frozen.publication_mode,
        "owned-unmount.mount",
        geometry.mountpoint,
        geometry.mounted.source,
        frozen.mount_options,
        "owned test manager",
    )
    held._reservation._handle = handle
    monkeypatch.setattr(
        held._reservation,
        "_require_verified",
        lambda current: current is handle,
        raising=False,
    )
    monkeypatch.setattr(adapter, "_lock", threading.RLock(), raising=False)
    monkeypatch.setattr(adapter, "_retained", {handle.unit: reserved}, raising=False)
    monkeypatch.setattr(native._launch, "_finish_joined", lambda _fence: None)

    def validate_scope(terminal):
        assert coordinator._current_journal(item, terminal_receipt=terminal) is not None
        listener.require_registered_execution(item.received)

    monkeypatch.setattr(held, "_scope", validate_scope)

    def observed_absent(fence, dispatch, drain, *, terminal=None):
        record = native._absence_record(terminal)
        events = record.events[-2:] if terminal is None else record.events[-3:-1]
        assert events == (drain, dispatch)
        assert worker.poll() == -9
        assert not contender(lock)
        geometry = native._drain._geometry
        assert geometry is not None
        geometry.require_absent(geometry.underlay)
        return OrdinaryUnmountAbsence(
            geometry.mounted.mount_id, drain.digest, dispatch.digest, fence
        )

    monkeypatch.setattr(native, "_observe_absence", observed_absent)
    gate_closed = disposition != "unmounted"
    if gate_closed:
        # Exercise the actual abort and both mounted geometry checks. Only
        # the installed supervisor, predecessor and mount tables are fixtures.
        item.stop_requested = not late_stop
        monkeypatch.setattr(group, "request_kill", lambda: None)
        facts = SimpleNamespace(properties=(("ActiveState", "active"),))
        mounted = _MountedView(geometry.mounted, (geometry.mounted, *reversed(geometry.underlay)))
        held._reservation._retained = reserved
        held._reservation._native = SimpleNamespace(view=mounted, facts=facts)
        monkeypatch.setattr(held, "_predecessor", lambda _native: None)
        monkeypatch.setattr(adapter, "_operation", lambda _op: (frozen, handle), raising=False)
        monkeypatch.setattr(adapter, "_reap_cli", lambda: True, raising=False)
        monkeypatch.setattr(adapter, "_show", lambda _handle, _timeout: facts, raising=False)
        monkeypatch.setattr(_KernelReader, "views", lambda _reader, _handle: mounted)
        if disposition == "changed-mount":
            monkeypatch.setattr(_KernelReader, "_table", lambda _reader, _path: geometry.underlay)
    repository, copies = _retain_owned_placement(sql, targets, disabled.target_id)
    identity_before = sql._query("SELECT * FROM storage_provider_identity_evidence")
    placements_before = sql._query("SELECT * FROM placements")
    session = _local_session(process, monkeypatch)
    try:
        if late_stop:
            _stop_overdue_unmount(
                native, sql, monkeypatch, stop_unknown=disposition == "unknown-stop"
            )
        if disposition == "unknown-stop":
            assert adapter._retained[handle.unit] is reserved
            return
        if disposition == "changed-mount":
            _progress(coordinator, item, CoordinatorState.UNCERTAIN)
            assert worker.poll() == 70
            assert group._gate_aborted
            assert not group._gate_released
            assert group._fenced
            assert group._removed
            assert item.stopped_outcome is None
            assert len(store.lookup(message.operation_id).events) == 1
            assert sql.get(unmount.operation_id).state == "running"
            assert adapter._retained[handle.unit] is reserved
            assert not contender(lock)
            return
        _progress(coordinator, item, CoordinatorState.AWAITING_SQL)
        assert item.stopped_outcome is not None
        assert sql.get(unmount.operation_id).state == "running"
        with pytest.raises(RequestError):
            edit(targets, targets.get(disabled.target_id), "enabled")
        assert item.native_receipt is not None
        assert not contender(lock)
        publication = session.observe_stopped_outcome(
            ipc.encode_execution_intake(frame.message, frame.context)
        )
        assert publication is not None
        report = publication.outcome
        assert report.unmount is not None
        assert report.unmount.helper_pid == worker.pid
        assert report.unmount.helper_start == group._start_ticks
        assert report.payload_pid is None
        assert (report.unmount.dispatch_digest is None) == gate_closed
        result = sql.record_stopped_outcome(
            publication, scope=context.scope, boot_id=report.boot_id
        )
        assert result.state == ("failed" if gate_closed else "succeeded")
        assert result.observation is not None
        assert result.observation.status == ("unavailable" if gate_closed else "unmounted")
        assert (result.observation.evidence_digest is None) == gate_closed
        if gate_closed:
            assert result.message == UNMOUNT_GATE_CLOSED
            assert worker.poll() == 70
            assert not group._gate_released
        else:
            assert worker.poll() == -9
            assert group._gate_released
        assert sql.get(previous.operation_id).state == "succeeded"
        assert sql._query("SELECT * FROM storage_provider_identity_evidence") == identity_before
        assert sql._query("SELECT * FROM placements") == placements_before
        assert targets.actual_placements_by_key(repository) == (
            copies[0].model_copy(update={"availability": "unavailable"}),
        )
        assert handle.unit in adapter._retained
        acknowledgement = publication.committed_acknowledgement()
        assert not session.observe_stopped_completion(acknowledgement)
        assert session.offer_stopped_ack(publication).phase == "accepted"
        coordinator._tick(item)
        assert item.state is CoordinatorState.FINALIZING
        assert item.stopped_ack_proof == store.lookup(message.operation_id).stopped_ack
        assert item.stopped_ack_proof is not None
        assert handle.unit in adapter._retained
        assert not contender(lock)
        assert not session.observe_stopped_completion(acknowledgement)

        forged = json.loads(item.stopped_outcome)
        forged["unmount"]["realization_ack_digest"] = "e" * 64
        other = encode_stopped_outcome(forged, context=context, message=message)
        different = decode_stopped_outcome(other, context=context, message=message)
        wrong_ack = decode_stopped_ack(
            encode_stopped_ack(different, stopped_result_columns(different))
        )
        with pytest.raises(ProviderJournalError):
            store._append_stopped_ack(wrong_ack, other)
        forged["payload"] = {"pid": worker.pid}
        with pytest.raises(ProviderStoppedOutcomeError):
            encode_stopped_outcome(forged, context=context, message=message)
        forged = json.loads(item.stopped_outcome)
        forged["unmount"]["dispatch_digest"] = "e" * 64 if gate_closed else None
        with pytest.raises(ProviderStoppedOutcomeError):
            encode_stopped_outcome(forged, context=context, message=message)

        coordinator._tick(item)
        assert item.intakes_retired
        assert not loop._received_intakes
        assert item.state is CoordinatorState.FINALIZING
        assert handle.unit in adapter._retained
        assert not contender(lock)
        coordinator._tick(item)
        assert item.state is CoordinatorState.COMPLETED
        assert item.managed_unmount is None
        if gate_closed:
            assert adapter._retained[handle.unit] is reserved
        else:
            assert handle.unit not in adapter._retained
        assert listener._registration is registration
        assert contender(lock)
        assert session.observe_stopped_completion(acknowledgement)
    finally:
        assert worker.stdin is not None
        worker.stdin.close()
        if worker.poll() is None:
            worker.kill()
        worker.wait(timeout=5)
        descriptors.close_many(tuple(descriptors._slots))
        session._custody.close()
        if not item.lease_close_attempted:
            lease_context.__exit__(None, None, None)


@pytest.mark.parametrize("reason", ["missing-profile", "external-mount"])
def test_claim_cannot_reserve_native_unmount_without_live_managed_mount(
    selected_drain, request, monkeypatch, reason
):
    held, store, _context, _target, _tables = selected_drain
    _h, _store, _process, loop, _default, _owners = request.getfixturevalue("wire")
    receiver, item = held._receiver, held._item
    assert item.received is not None
    _fixture_registration(loop, item.received, monkeypatch)
    item.managed_mount = None
    calls = []

    def mounted(*_args):
        calls.append("retained-owner")

    monkeypatch.setattr(actor, "_managed_mount", mounted)
    if reason == "external-mount":
        monkeypatch.setattr(receiver, "_ordinary_unmount_program", object())
    receiver._begin(item)
    assert item.state is CoordinatorState.REQUIRES_TARGET_DRAIN
    assert item.lease is None
    assert item.managed_unmount is None
    assert not store.lookup(item.message.operation_id).events
    assert calls == (["retained-owner"] if reason == "external-mount" else [])


def test_registered_actor_drains_exact_current_claim_before_reserving_worker(
    selected_drain, local_bootstrap, request, monkeypatch
):
    held, store, context, _target, _tables = selected_drain
    _h, _store, _process, loop, _default, _owners = request.getfixturevalue("wire")
    receiver, item = held._receiver, held._item
    assert item.received is not None
    _fixture_registration(loop, item.received, monkeypatch)
    item.managed_mount = None
    original, lock = local_bootstrap
    monkeypatch.setattr(receiver.bootstrap, "mutation_lock", original.mutation_lock)
    program = object.__new__(ProtectedOrdinaryUnmountEffectProgram)
    monkeypatch.setattr(receiver, "_ordinary_unmount_program", program)
    monkeypatch.setattr(actor, "_managed_mount", lambda *_args: held._reservation)
    calls = []

    def bind(reservation, current, work):
        assert reservation is held._reservation
        assert current is receiver
        assert work is item
        assert item.lease is not None
        held._lease = item.lease
        item.managed_mount = held
        return held

    monkeypatch.setattr(actor, "_bind_managed_mount", bind)

    helper, _ = receiver._ordinary_runtime
    monkeypatch.setattr(helper, "registered_helper_observation_seconds", 180, raising=False)

    def reserve(executor, drain, configured, *, observation_seconds):
        assert executor is helper
        assert observation_seconds == 180
        assert configured is program
        assert item.managed_unmount is not None
        assert drain is item.managed_unmount._drain
        assert not contender(lock)
        (known,) = store.lookup(item.message.operation_id).events
        assert known.receipt.evidence_bytes is not None
        assert json.loads(known.receipt.evidence_bytes)["context_digest"] == context.digest
        calls.append(known)

    monkeypatch.setattr(actor, "_start_managed_unmount", reserve)
    try:
        receiver._begin(item)
        assert item.state is CoordinatorState.ORDINARY_UNMOUNT
        assert len(calls) == 1
        assert item.lease is held._lease
        assert not contender(lock)
    finally:
        if item.lease_context is not None:
            item.lease_context.__exit__(None, None, None)
    assert contender(lock)


def test_restarted_unmount_with_durable_drain_preserves_history_before_new_owner(
    selected_drain, request, monkeypatch
):
    held, store, _context, _target, _tables = selected_drain
    _h, _store, _process, loop, _default, _owners = request.getfixturevalue("wire")
    receiver, item = held._receiver, held._item
    assert item.received is not None
    _fixture_registration(loop, item.received, monkeypatch)
    original = actor._accept_managed_drain(held)._event
    item.managed_mount = None

    def another_dispatch(*_args):
        pytest.fail("A new owner cannot reissue the retained ordinary drain")

    monkeypatch.setattr(actor, "_managed_mount", another_dispatch)
    monkeypatch.setattr(actor, "_start_managed_unmount", another_dispatch)
    receiver._begin(item)
    assert item.state is CoordinatorState.REQUIRES_RECONCILIATION
    assert item.managed_unmount is None
    assert item.lease is None
    assert store.lookup(item.message.operation_id).events == (original,)


def test_managed_unmount_actor_loads_with_platform_python_and_closed_dependencies():
    code = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import hfcache.storage_provider_managed_unmount_actor\n"
        "assert all(name not in sys.modules for name in ("
        "'sqlite3', 'pydantic', 'hfcache.config', 'hfcache.storage_provider_state'))\n"
    )
    finished = subprocess.run(
        [
            "/usr/bin/python3.12",
            "-I",
            "-S",
            "-B",
            "-c",
            code,
            str(Path(__file__).parents[2] / "src"),
        ],
        check=False,
        capture_output=True,
        timeout=10,
    )
    assert finished.returncode == 0, finished.stderr.decode()
    assert finished.stdout == finished.stderr == b""
