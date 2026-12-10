"""Owned first-realization actor drill with an actual wrong-sentinel worker and journal."""

import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from hfcache import storage_provider_failed_realization_actor as actor
from hfcache import storage_provider_failed_realization_stage as cleanup_stage
from hfcache import storage_provider_helper_effect_stage as verifier
from hfcache import storage_provider_manager_ordinary as manager_ordinary
from hfcache import storage_provider_manager_ordinary_drain as mounted
from hfcache import storage_provider_protocol as protocol
from hfcache.storage_provider_broker import (
    CoordinatorState,
    ProtectedProviderCoordinator,
    ProviderCoordinatorError,
    QualifiedProviderExecutionContext,
)
from hfcache.storage_provider_cgroup import PayloadCohortFence, ProviderPayloadCgroup, _start
from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_executor import ProviderPayloadExecution
from hfcache.storage_provider_failed_realization_actor import FailedRealizationCleanup
from hfcache.storage_provider_failed_realization_drain import FailedRealizationDrain
from hfcache.storage_provider_failed_realization_result import (
    FailedRealizationCleanupScope,
    encode_cleanup_return,
)
from hfcache.storage_provider_failed_realization_stopped import (
    FAILED_REALIZATION_DISPATCH,
    FAILED_REALIZATION_RETAINED,
    decode_failed_realization_stopped_outcome,
    require_failed_realization_events,
)
from hfcache.storage_provider_helper_cgroup import (
    HelperCohortFence,
    HelperPhase,
    ProviderHelperCgroup,
)
from hfcache.storage_provider_helper_executor import HelperExecutorError
from hfcache.storage_provider_helper_manifest import FrozenHelperLaunch, _ordinary_unmount_document
from hfcache.storage_provider_helper_ordinary_unmount_executor import (
    _OrdinaryUnmountExecution,
)
from hfcache.storage_provider_helper_program import HelperProgramSources
from hfcache.storage_provider_helper_target import HelperTargetDirectoryFacts, _record_value
from hfcache.storage_provider_manager_mounted import _KernelReader, _MountedView
from hfcache.storage_provider_manager_ordinary import _MountedRootCustody
from hfcache.storage_provider_nfs4_syscall import RawNfs4Result
from hfcache.storage_provider_program import ProviderProgramSource
from hfcache.storage_provider_protocol import decode_reply, encode_reply
from hfcache.storage_provider_stopped_outcome import encode_stopped_outcome
from tests.unit import test_storage_provider_failed_realization_stopped as history
from tests.unit.test_storage_provider_archive_lease_custody import contender
from tests.unit.test_storage_provider_failed_realization_stopped import (
    _local_provider_policy,  # noqa: F401 - keep the managed mount policy local to this module
    selected,  # noqa: F401 - requested after the worker observation is installed
)
from tests.unit.test_storage_provider_manager_ordinary_drain import _mounted_geometry

pytest_plugins = [
    "tests.unit.test_storage_provider_inventory",
    "tests.unit.test_storage_provider_archive_lease_custody",
]

# Exercise the separate worker process and original framed stdout. Only the local
# mount table is substituted by the worker fixture; the sentinel and flock are real.
_WORKER = """
import json, sys
from pathlib import Path
import pytest
from hfcache.storage_provider_contract import StorageProviderRequest
from hfcache.storage_provider_intake import decode_execution_intake
from hfcache.storage_provider_protocol import encode_reply
from tests.unit.test_storage_provider_failed_realization_stopped import _worker_observation
root, intake, request = json.loads(sys.stdin.buffer.read())
body = intake.encode()
with pytest.MonkeyPatch.context() as patch:
    parsed = decode_execution_intake(len(body).to_bytes(4, "big") + body)
    receipt = _worker_observation(parsed, StorageProviderRequest.model_validate_json(request),
                                  Path(root), patch)
sys.stdout.buffer.write(encode_reply(receipt))
"""


@pytest.fixture
def captured(request, monkeypatch, tmp_path, local_bootstrap):  # noqa: PLR0915 - captured owners and original worker
    process = None
    ticks = None

    def worker(intake, frozen, root, _patch):
        nonlocal process, ticks
        if getattr(request, "param", None) == "prelaunch":
            return None
        with subprocess.Popen(
            [sys.executable, "-c", _WORKER],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as process:
            ticks = _start(process.pid)
            raw, errors = process.communicate(
                json.dumps(
                    (str(root), intake.canonical_bytes.decode(), frozen.model_dump_json())
                ).encode(),
                timeout=20,
            )
            assert process.returncode == 0, errors
            return decode_reply(raw)

    monkeypatch.setattr(history, "_worker_observation", worker)
    journal, intake, _, receipt = request.getfixturevalue("selected")
    record = journal.lookup(intake.message.operation_id)
    launch_raw = b"owned immutable mount launch"
    mount_launch = hashlib.sha256(launch_raw).hexdigest()
    mount_event = history._running(
        journal,
        intake,
        history._MOUNT_DISPATCH,
        {
            "admission_digest": record.digest,
            "launch_digest": mount_launch,
            "cleanup_program_digest": history._PROGRAM,
        },
    )
    # The fixture manager and cgroup observations describe local owned inputs.
    # They are not evidence of a live NFS mount or systemd service.
    message = intake.message
    mounted_helper = history._helper(message, "helper-{}-mount-archive", 2048, 40010)
    report = None
    payload_helper = None
    if process is not None:
        worker_event = journal.append_native(receipt, expected_sequence=mount_event.sequence)
        payload_helper = history._helper(message, "payload-{}-validate", process.pid, ticks)
        report = encode_stopped_outcome(
            {
                "schema_version": 1,
                "kind": "storage-provider-stopped-outcome",
                "boot_id": record.boot_id,
                "context_digest": intake.context.digest,
                "journal_sequence": worker_event.sequence,
                "journal_event_digest": worker_event.digest,
                "receipt_json": receipt.canonical_bytes.decode(),
                "payload": payload_helper,
                "ordinary": {
                    "mount_id": 42,
                    "dispatch_digest": mount_event.digest,
                    "helper": mounted_helper,
                },
            },
            context=intake.context,
            message=message,
        )
    lease_context = local_bootstrap[0].mutation_lock()
    lease = lease_context.__enter__()
    source = SimpleNamespace(configuration_sha256=history._PROGRAM)
    program = SimpleNamespace(
        validate=lambda: None,
        allows_prelaunch_abort=True,
        borrow_sources=lambda: nullcontext(source),
        _require_current_source_loan=lambda loan: loan is source,
    )
    received = (
        intake
        if process is not None
        else SimpleNamespace(
            message=message, context=intake.context, peer=record.context.peer_binding
        )
    )
    item = SimpleNamespace(
        message=message,
        received=received,
        lease=lease,
        lease_context=lease_context,
        stop_requested=False,
        ordinary_resource_close_attempted=False,
        managed_mount=None,
        original=None,
        prelaunch_event=None,
        stopped_ack_proof=None,
        stopped_outcome=None,
        native_receipt=None,
        intakes_retired=False,
        failed_realization=None,
        initialization=None,
    )
    receiver = SimpleNamespace(
        _condition=threading.Condition(),
        _thread=threading.current_thread(),
        _actor_identity=threading.get_ident(),
        _active=item,
        _ledger=SimpleNamespace(work={message.operation_id: item}),
        _failed_realization_program=program,
        _current_journal=lambda _item, **_kw: journal.lookup(message.operation_id),
        journal=journal,
    )
    receiver._state = lambda work, state, *_reason: setattr(work, "state", state)
    target = SimpleNamespace(
        _closed=False, _owned={}, _uncertain=(), _base_fd=-1, _target_fd=-1, _loan_active=False
    )
    target.close = lambda: setattr(target, "_closed", True)
    item.ordinary_target = target
    root = _MountedRootCustody(item)
    root._root = root.adopt(os.open(tmp_path, os.O_PATH | os.O_DIRECTORY))
    group = object.__new__(ProviderHelperCgroup)
    group._fenced = group._removed = True
    group._token, group._start_ticks = object(), mounted_helper["start_ticks"]
    monkeypatch.setattr(
        group, "scope", SimpleNamespace(cgroup=mounted_helper["cgroup"]), raising=False
    )
    mount_fence = item.ordinary_helper_fence = HelperCohortFence(group, group._token)
    helper = SimpleNamespace(
        _detached=True,
        _lease=lease,
        _result_eof=True,
        _group=group,
        _fence=mount_fence,
        _process=SimpleNamespace(pid=mounted_helper["pid"], returncode=0),
        _owner=SimpleNamespace(_current=None),
        _dispatch_event=mount_event,
        _launch=SimpleNamespace(_raw=launch_raw),
    )
    helper._custody, helper._pin, helper._uncertain = DescriptorCustody(helper), -1, ()
    monkeypatch.setattr(group, "_ordinary_release", helper, raising=False)
    operation = SimpleNamespace(
        mountpoint=str(tmp_path / message.request.target_id),
        server=message.request.server,
        export=message.request.parent_export,
    )
    geometry = _mounted_geometry(operation)
    geometry = replace(geometry, mounted=replace(geometry.mounted, mount_id=42))
    target_facts = SimpleNamespace(
        host_mount=geometry.underlay[-1],
        executor_mount=geometry.underlay[-1],
        geometry_digest=hashlib.sha256(
            b"hfcache-helper-target-geometry-v1\0"
            + json.dumps(
                [[_record_value(row) for row in geometry.underlay]] * 2, separators=(",", ":")
            ).encode()
        ).hexdigest(),
        mountpoint=geometry.mountpoint,
    )
    native = helper._mounted_retirement = SimpleNamespace(
        root=root,
        execution=helper,
        view=_MountedView(geometry.mounted, (geometry.mounted, *reversed(geometry.underlay))),
    )
    prep = SimpleNamespace(
        _receiver=receiver,
        _item=item,
        _inputs=(record, None, target_facts),
        _approved_ipv4=geometry.ipv4,
        _execution=helper,
        _group=group,
        _lease=lease,
        _lease_context=item.lease_context,
        _received=received,
        _target=target,
        _owner=lambda: None,
        _checked_record=lambda **_kwargs: journal.lookup(message.operation_id),
        _cleanup_program=program,
        _cleanup_program_digest=history._PROGRAM,
    )
    prep._manager_reservation = SimpleNamespace(
        _preparation=prep,
        _native=native,
        resident_origin=lambda: manager_ordinary.ManagerOrdinaryMountReservation.resident_origin(
            prep._manager_reservation
        ),
    )
    context = item.qualification = object.__new__(QualifiedProviderExecutionContext)
    for key, value in (
        ("_ordinary", prep),
        ("_item", item),
        ("_receiver", receiver),
        ("_received", received),
    ):
        monkeypatch.setattr(context, key, value, raising=False)
    monkeypatch.setattr(context, "_validate_binding", lambda **_kw: None)
    monkeypatch.setattr(context, "_ordinary_guard", lambda: nullcontext(native))
    if process is None:
        Path(operation.mountpoint).mkdir()
        context._prelaunch_failed = True
        context._helper_fence = mount_fence
        validator = item.execution = fence = item.cohort = None
        receiver.executor = SimpleNamespace(
            _current=None,
            parent=SimpleNamespace(_active=None),
            store=SimpleNamespace(validate=lambda: None),
        )
        item.state = CoordinatorState.ABORTING_VALIDATION
        report, receipt = actor.record_prelaunch_disposition(context)
    else:
        assert ticks is not None
        assert payload_helper is not None
        validator = item.execution = object.__new__(ProviderPayloadExecution)
        validator._phase, validator._released, validator._detached = "validate", True, True
        monkeypatch.setattr(validator, "_lease", lease, raising=False)
        validator._failure, validator._receipt = None, receipt
        validator._output, validator._errors = bytearray(encode_reply(receipt)), bytearray()
        validator._ready_eof = validator._output_eof = validator._errors_eof = True
        monkeypatch.setattr(validator, "_owner", SimpleNamespace(_current=None), raising=False)
        validator._process = process
        worker_group = validator._group = object.__new__(ProviderPayloadCgroup)
        worker_group._token, worker_group._fenced, worker_group._leader = object(), True, process
        worker_group._descriptor = worker_group._pidfd = -1
        worker_group._start_ticks = ticks
        monkeypatch.setattr(
            worker_group, "scope", SimpleNamespace(cgroup=payload_helper["cgroup"]), raising=False
        )
        validator._custody = DescriptorCustody(validator)
        fence = item.cohort = validator._fence = PayloadCohortFence(
            worker_group, worker_group._token
        )
    try:
        yield context, validator, fence, report, receipt, journal
    finally:
        root.close_many(tuple(root._slots))
        if lease._active:
            lease_context.__exit__(None, None, None)
        lease._require_known_close()
        assert contender(local_bootstrap[1])


@pytest.mark.parametrize(
    "fault", ["receipt", "late-stderr", "unjoined-root", "wrong-lease", "wrong-worker"]
)
def test_inexact_join_cannot_close_roots_or_publish_retention(captured, fault):
    context, payload, fence, report, receipt, journal = captured
    if fault == "receipt":
        payload._output[:] = b""
    elif fault == "late-stderr":
        payload._errors[:] = b"unexpected"
    elif fault == "unjoined-root":
        context._ordinary._execution._detached = False
    elif fault == "wrong-lease":
        payload._lease = object()
    else:
        payload._group._start_ticks += 1
    with pytest.raises(ProviderCoordinatorError):
        FailedRealizationDrain(context, payload, fence, report, receipt)
    assert context._ordinary._manager_reservation._native.root._root >= 0
    assert not context._item.ordinary_resource_close_attempted
    assert len(journal.lookup(context._item.message.operation_id).events) == 2


def test_scoped_worker_retains_actual_lease_and_closes_only_owned_root(captured, monkeypatch):
    context, payload, fence, report, receipt, journal = captured
    drain = FailedRealizationDrain(context, payload, fence, report, receipt)
    item = context._item
    item.failed_realization = FailedRealizationCleanup(drain)
    checked = []
    monkeypatch.setattr(drain, "_check_tables", checked.append)
    before = item.lease
    drain._retain()
    record = journal.lookup(item.message.operation_id)
    assert drain._event is not None
    assert drain._event == record.events[-1]
    assert drain._event.receipt.message == FAILED_REALIZATION_RETAINED
    assert drain._geometry is not None
    assert checked == [drain._geometry, drain._geometry]
    assert not context._ordinary._manager_reservation._native.root._slots
    assert item.lease is before
    assert item.stopped_outcome is None
    with pytest.raises(ProviderCoordinatorError):
        drain._retain()


@pytest.mark.parametrize(
    ("fault", "captured"),
    [
        (None, "validator"),
        ("source", "validator"),
        ("launch", "validator"),
        ("residual-descriptor", "validator"),
        (None, "prelaunch"),
        ("still-mounted", "prelaunch"),
    ],
    indirect=["captured"],
)
def test_cleanup_gate_then_stable_absence_publishes_original_worker_observation(  # noqa: PLR0915 - one retained operation through dispatch, absence and publication
    captured, monkeypatch, fault
):
    context, payload, validator_fence, report, receipt, journal = captured
    item, receiver = context._item, context._receiver
    drain = FailedRealizationDrain(context, payload, validator_fence, report, receipt)
    cleanup = item.failed_realization = FailedRealizationCleanup(drain)
    monkeypatch.setattr(drain, "_check_tables", lambda _geometry: None)
    drain._retain()
    retained = drain._event
    assert retained is not None
    assert drain._geometry is not None
    execution = object.__new__(_OrdinaryUnmountExecution)
    group = object.__new__(ProviderHelperCgroup)
    launch = object.__new__(FrozenHelperLaunch)
    owner = SimpleNamespace(_pid=os.getpid(), _mutex=threading.RLock(), _current=execution)
    receiver._ordinary_runtime = owner, context._ordinary._cleanup_program
    receiver.executor = SimpleNamespace(_current=None, _active=group, _mutex=threading.RLock())
    monkeypatch.setattr(group, "_parent", receiver.executor, raising=False)
    receiver.executor.parent = group._parent
    execution._lease, execution._drain = item.lease, drain
    monkeypatch.setattr(execution, "_owner", owner, raising=False)
    execution._group, execution._launch, execution.message = group, launch, item.message
    monkeypatch.setattr(
        execution, "_unmount_program", context._ordinary._cleanup_program, raising=False
    )
    execution._dispatch_event = None
    execution._prepared, execution._effect_possible, execution._deadline = True, False, float("inf")
    execution._detached, execution._failure, execution._uncertain = False, None, ()
    execution._custody = DescriptorCustody(execution)
    execution._target = context._ordinary._target
    drain._unmount_execution = execution
    group._gate_launch = launch
    group._failed_realization, group._lease = drain, item.lease
    group._uncertain_descriptors = ()
    group._gate_released, group._gate_aborted = False, False
    group._gate_custody = DescriptorCustody(group)
    group._gate_read, group._gate_write = group._gate_custody.pipe()
    monkeypatch.setattr(
        group,
        "scope",
        SimpleNamespace(
            cgroup=history._helper(item.message, "helper-{}-unmount-failed-realization", 0, 0)[
                "cgroup"
            ]
        ),
        raising=False,
    )
    launch._raw = b"owned cleanup launch"
    monkeypatch.setattr(
        launch, "_sources", SimpleNamespace(configuration_sha256=history._PROGRAM), raising=False
    )
    launch._failed_realization = drain
    monkeypatch.setattr(launch, "_program", context._ordinary._cleanup_program, raising=False)
    scope = execution._scope(launch)
    assert isinstance(scope, FailedRealizationCleanupScope)
    # Only this child receives the read endpoint and produces the scoped
    # raw return after receiving H. No FFI or mount operation is invoked.
    child = """
import os,select,sys
from hfcache.storage_provider_failed_realization_result import (
    FailedRealizationCleanupScope, encode_cleanup_return,
)
from hfcache.storage_provider_nfs4_syscall import RawNfs4Result
fd = int(sys.argv[1])
assert select.select([fd], [], [], 10)[0] and os.read(fd, 2) == b'H'
assert select.select([fd], [], [], 10)[0] and os.read(fd, 2) == b''
scope = FailedRealizationCleanupScope(*sys.argv[2:6], int(sys.argv[6]))
sys.stdout.buffer.write(encode_cleanup_return(scope, RawNfs4Result("returned-ok", None)))
"""
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            child,
            str(group._gate_read),
            scope.request_digest,
            scope.admission_digest,
            scope.launch_digest,
            scope.retained_digest,
            str(scope.mount_id),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        pass_fds=(group._gate_read,),
    )
    group._start_ticks, group._leader, execution._process = _start(process.pid), process, process
    group._token = object()
    # The child reads the actual gate; privileged attestations and kernel
    # mount facts are fixture witnesses, with no host or mount operation.
    monkeypatch.setattr(execution, "_validate_retained", lambda: None)
    monkeypatch.setattr(execution, "observe", lambda: SimpleNamespace(prepared=True))
    monkeypatch.setattr(launch, "validate_metadata", lambda: None)
    monkeypatch.setattr(group, "attest_privileged", lambda: None)
    monkeypatch.setattr(group, "effect_gate_descriptor", lambda: group._gate_read)
    adapter = SimpleNamespace(_lock=threading.RLock())
    monkeypatch.setattr(drain._mounted._reservation, "_adapter", adapter, raising=False)
    release_guard = group._gate_custody.write

    def check_release(descriptor, body):
        assert journal.lookup(item.message.operation_id).events[-1] == execution._dispatch_event
        assert execution._dispatch_event is not None
        assert execution._dispatch_event.receipt.message == FAILED_REALIZATION_DISPATCH
        release_guard(descriptor, body)

    monkeypatch.setattr(group._gate_custody, "write", check_release)
    original_append = journal.append_native

    def append(receipt, *, expected_sequence):
        event = original_append(receipt, expected_sequence=expected_sequence)
        if fault == "source":
            program = context._ordinary._cleanup_program
            program.borrow_sources = lambda: nullcontext(
                SimpleNamespace(configuration_sha256="f" * 64)
            )
        elif fault == "launch":

            def replaced():
                raise HelperExecutorError

            monkeypatch.setattr(launch, "validate_metadata", replaced)
        return event

    monkeypatch.setattr(journal, "append_native", append)
    try:
        if fault in {"source", "launch"}:
            with pytest.raises(HelperExecutorError):
                execution._release_effect()
            assert journal.lookup(item.message.operation_id).events[-1] == execution._dispatch_event
            assert not execution._effect_possible
            assert not group._gate_released
            assert group._gate_write >= 0
            assert item.stopped_outcome is None
            return
        execution._release_effect()
        body, errors = process.communicate(timeout=5)
        assert process.returncode == 0, errors
        assert not errors
        assert body == encode_cleanup_return(scope, RawNfs4Result("returned-ok", None))
        with pytest.raises(HelperExecutorError):
            execution._release_effect()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        group._gate_custody.close_many(tuple(group._gate_custody._slots))
    dispatch = execution._dispatch_event
    assert dispatch is not None
    group._fenced = group._removed = True
    execution._fence = HelperCohortFence(group, group._token)
    execution._ready_eof = execution._output_eof = execution._errors_eof = execution._result_eof = (
        True
    )
    execution._result_data = bytearray(body)
    execution._raw_result = execution._decode_return(launch)
    execution._retirement_attempted = True
    execution._absent = None
    execution._ready = execution._output_fd = execution._errors_fd = execution._result_fd = -1
    target = context._ordinary._inputs[2]
    leaf_path = Path(target.mountpoint)
    base_path = leaf_path.parent

    def directory_facts(path):
        descriptor = os.open(path, mounted._OPEN_FLAGS)
        try:
            flags, mount_id, _inode = mounted._fdinfo(descriptor)
            return HelperTargetDirectoryFacts(
                path.name or "/", mounted._identity(os.fstat(descriptor)), mount_id, flags
            )
        finally:
            os.close(descriptor)

    target.managed_base = str(base_path)
    target.ancestry = tuple(
        directory_facts(parent) for parent in (*reversed(base_path.parents), base_path)
    )
    target.target = directory_facts(leaf_path)
    monkeypatch.setattr(mounted, "_protected_directory", lambda _info: None)
    reservation = drain._mounted._reservation
    handle = SimpleNamespace(unit="owned.mount")
    monkeypatch.setattr(reservation, "_handle", handle, raising=False)
    receipt_facts = SimpleNamespace(
        unit=handle.unit,
        load_state="not-found",
        active_state="inactive",
        sub_state="dead",
        transient=False,
        description="",
        job_id=None,
        job_path=None,
        invocation_id=None,
        control_pid=0,
        control_group="",
        source="",
        mountpoint="",
        options=(),
        filesystem_type="",
        properties=(("ActiveState", "inactive"),),
    )
    adapter._operation = lambda _operation: (item.message, handle)
    adapter._reap_cli = lambda: True
    adapter._show = lambda _handle, _timeout: receipt_facts
    monkeypatch.setattr(
        reservation, "_require_verified", lambda expected: expected is handle, raising=False
    )
    receiver.bootstrap = SimpleNamespace(authorize=lambda message: message)
    tables = dict.fromkeys(mounted._PROC_PATHS, drain._geometry.underlay)
    monkeypatch.setattr(_KernelReader, "_table", lambda _reader, path: tables[path])
    monkeypatch.setattr(launch, "_finish_joined", lambda current: current.validate())
    tables[mounted._PROC_PATHS[1]] += (drain._geometry.mounted,)
    with pytest.raises(ValueError, match="kernel-mounted"):
        execution._finish_absent()
    assert not execution._detached
    assert owner._current is execution
    assert item.stopped_outcome is None
    assert journal.lookup(item.message.operation_id).events[-1] == dispatch
    tables[mounted._PROC_PATHS[1]] = drain._geometry.underlay
    if fault == "residual-descriptor":
        extra = execution._custody.adopt(os.open(leaf_path, os.O_PATH | os.O_DIRECTORY))
        try:
            with pytest.raises(HelperExecutorError):
                execution._finish_absent()
            assert not execution._detached
            assert execution._owner._current is execution
            assert item.stopped_outcome is None
        finally:
            execution._custody.close(extra)
        return
    if fault == "still-mounted":
        tables["/proc/1/mountinfo"] = (*drain._geometry.underlay, drain._geometry.mounted)
        with pytest.raises(mounted.ManagerAdapterError):
            execution._finish_absent()
        assert item.stopped_outcome is None
        assert not contender(item.lease._bootstrap.settings.archive_lock)
        return
    cleanup._absence = execution._finish_absent()
    cleanup._publish(execution)
    cleanup.require_stopped()
    assert (item.state, item.stopped_ack_proof) == (CoordinatorState.AWAITING_SQL, None)
    assert isinstance(item.stopped_outcome, bytes)
    outcome = decode_failed_realization_stopped_outcome(
        item.stopped_outcome, context=item.received.context, message=item.message
    )
    require_failed_realization_events(journal.lookup(item.message.operation_id), outcome)
    assert outcome.validation.receipt == receipt
    assert outcome.receipt.observation_bytes == receipt.observation_bytes
    assert outcome.cleanup.return_digest == hashlib.sha256(execution._result_data).hexdigest()
    assert (
        ProtectedProviderCoordinator._decode_active_stopped(
            item, item.received, item.stopped_outcome
        )
        == outcome
    )
    assert item.lease is context._ordinary._lease
    assert not contender(item.lease._bootstrap.settings.archive_lock)
    item.stopped_ack = history._ack(outcome)
    ProtectedProviderCoordinator._persist_stopped_ack(receiver, item)
    proof = item.stopped_ack_proof
    assert proof is not None
    assert item.state is CoordinatorState.FINALIZING
    cleanup.require_stopped()
    with pytest.raises(ProviderCoordinatorError):
        cleanup.retire_manager()
    assert not cleanup._manager_retired
    assert not contender(item.lease._bootstrap.settings.archive_lock)
    confirmed = journal.lookup(item.message.operation_id)
    assert confirmed.stopped_ack == proof
    with monkeypatch.context() as patch:
        patch.setattr(
            context._ordinary,
            "_checked_record",
            lambda **_kwargs: replace(confirmed, stopped_ack=None),
        )
        with pytest.raises(ProviderCoordinatorError):
            cleanup.require_stopped()
    assert item.lease is context._ordinary._lease
    assert not contender(item.lease._bootstrap.settings.archive_lock)
    if payload is None:
        _finish_prelaunch_after_intake_retirement(receiver, item, adapter, confirmed, cleanup)


def _finish_prelaunch_after_intake_retirement(receiver, item, adapter, record, cleanup):
    # The wire fixture separately exercises authenticated operation-specific
    # intake ownership. Start here at its retirement boundary, with the real
    # journal, original flock and fenced cleanup result from the actor drill.
    original_lock = item.lease._bootstrap.settings.archive_lock
    receiver._owner = item.lease.validate_retained
    receiver._known_metadata = receiver.journal.require_known
    receiver.bootstrap.validate_protected_inputs = lambda: None
    receiver.bootstrap.settings = SimpleNamespace(
        selection_digest=record.selection_digest, boot_id=record.boot_id
    )
    receiver.bootstrap.admission_epoch = lambda: record.selected_epoch
    receiver.archive_manager = adapter
    handle = cleanup._drain._mounted._reservation._handle
    adapter._retained = {handle.unit: handle}
    receiver._ledger.bytes = item.charge = 1024 * 1024
    item.context_digest = record.context.context.digest
    item.intake_digest = record.context.intake_digest
    item.peer_binding = record.context.peer_binding
    item.selected_epoch = record.selected_epoch
    item.intakes_retired = item.intakes_retiring = True
    item.lease_close_attempted = False
    item.aliases = [item.received]
    ProtectedProviderCoordinator._finalize_stopped_work(receiver, item)
    assert item.state is CoordinatorState.COMPLETED
    assert cleanup._manager_retired
    assert not adapter._retained
    assert receiver._active is None
    assert contender(original_lock)


@pytest.mark.parametrize("approved", [True, False])
def test_normal_broker_routes_exact_worker_to_captured_cleanup_before_sql(
    captured, monkeypatch, approved
):

    context, payload, fence, report, receipt, journal = captured
    receiver, item = context._receiver, context._item
    prep = context._ordinary
    helper = SimpleNamespace(registered_helper_observation_seconds=180)
    receiver._ordinary_runtime = helper, prep._cleanup_program
    receiver._dispatch_stop = lambda _item: None
    # The disposable host's cgroup and mounted namespace are fixture witnesses.
    # Native journal, worker stdout/exit and the protected broker route are real.
    monkeypatch.setattr(
        payload,
        "observe",
        lambda: SimpleNamespace(receipt=receipt, cohort_fenced=True, process_exited=True),
    )
    monkeypatch.setattr(payload, "retire_completed", lambda: fence)
    receiver._prepare_stopped_outcome = lambda *_inputs: report
    monkeypatch.setattr(FailedRealizationDrain, "_check_tables", lambda _drain, _geometry: None)
    launches = []
    monkeypatch.setattr(
        actor,
        "_start_failed_realization_cleanup",
        lambda owner, drain, program, *, observation_seconds: launches.append(
            (owner, drain, program, observation_seconds)
        ),
    )
    if not approved:
        prep._cleanup_program = None
    ProtectedProviderCoordinator._observe(receiver, item)
    if not approved:
        assert item.state is CoordinatorState.REQUIRES_RECONCILIATION
        assert not launches
        assert not item.ordinary_resource_close_attempted
        assert item.stopped_outcome is None
        assert item.lease is context._ordinary._lease
        return
    assert item.state is CoordinatorState.FAILED_REALIZATION_CLEANUP
    assert launches == [(helper, item.failed_realization._drain, prep._cleanup_program, 180)]
    assert (
        journal.lookup(item.message.operation_id).events[-1].receipt.message
        == FAILED_REALIZATION_RETAINED
    )
    assert item.native_receipt is None
    assert item.stopped_outcome is None
    assert item.cohort is fence
    assert item.execution is payload


@pytest.mark.parametrize("prepared", [False, True])
def test_overdue_cleanup_preserves_retention_without_dispatch(captured, monkeypatch, prepared):
    context, payload, fence, report, receipt, journal = captured
    item, receiver = context._item, context._receiver
    drain = FailedRealizationDrain(context, payload, fence, report, receipt)
    cleanup = item.failed_realization = FailedRealizationCleanup(drain)
    item.state = CoordinatorState.FAILED_REALIZATION_CLEANUP
    item.reason, item.revision = None, 0
    monkeypatch.setattr(drain, "_check_tables", lambda _geometry: None)
    drain._retain()
    original_events = journal.lookup(item.message.operation_id).events
    observed = SimpleNamespace(
        prepared=prepared,
        observation_overdue=True,
        failure=None,
        process_exited=False,
        cohort_fenced=False,
    )
    execution = object.__new__(_OrdinaryUnmountExecution)
    execution._aborted, execution._effect_possible = False, False
    execution._dispatch_event = execution._raw_result = None
    monkeypatch.setattr(execution, "observe", lambda: observed)
    drain._unmount_execution = execution
    receiver._state = ProtectedProviderCoordinator._state.__get__(receiver)
    receiver._observe_prepared_unmount = (
        ProtectedProviderCoordinator._observe_prepared_unmount.__get__(receiver)
    )
    for _ in range(2):
        cleanup.observe()
    assert item.state is CoordinatorState.FAILED_REALIZATION_CLEANUP
    assert item.reason == "unmount-helper-preparation-overdue"
    assert item.revision == 1
    assert journal.lookup(item.message.operation_id).events == original_events
    assert original_events[-1].receipt.message == FAILED_REALIZATION_RETAINED
    assert item.lease is context._ordinary._lease
    assert drain._unmount_execution is execution
    assert not contender(item.lease._bootstrap.settings.archive_lock)
    assert item.stopped_outcome is None

    # Even a fenced, undispatched cleanup worker leaves the failed mount resident.
    item.stop_requested = item.stop_dispatched = execution._aborted = True
    observed.prepared = False
    observed.cohort_fenced = True
    cleanup.observe()
    assert item.state is CoordinatorState.UNCERTAIN
    assert item.reason == "failed-realization-cleanup-held"
    assert journal.lookup(item.message.operation_id).events == original_events
    assert item.stopped_outcome is None
    assert not contender(item.lease._bootstrap.settings.archive_lock)


def test_product_cleanup_manifest_joins_child_decoder_to_actual_retention_event(
    captured, monkeypatch
):
    context, payload, fence, report, receipt, journal = captured
    drain = FailedRealizationDrain(context, payload, fence, report, receipt)
    item = context._item
    item.failed_realization = FailedRealizationCleanup(drain)
    monkeypatch.setattr(drain, "_check_tables", lambda _geometry: None)
    drain._retain()
    event, geometry = drain._event, drain._geometry
    assert event is not None
    assert geometry is not None
    raw_target = context._ordinary._inputs[2]
    mode = stat.S_IFDIR | 0o700
    parent = HelperTargetDirectoryFacts(
        "owned", (10, 11, mode, 0, 0), geometry.underlay[-1].mount_id, mounted._OPEN_FLAGS
    )
    raw_target.ancestry = (parent,)
    raw_target.target = HelperTargetDirectoryFacts(
        "owned-leaf", (10, 12, mode, 0, 0), parent.mount_id, mounted._OPEN_FLAGS
    )
    destination = mounted.ManagedUnmountTargetLoan(33, geometry, raw_target, event)
    launch = object.__new__(FrozenHelperLaunch)
    monkeypatch.setattr(
        launch,
        "_producer",
        SimpleNamespace(
            bootstrap=SimpleNamespace(
                _file=SimpleNamespace(path=Path("/owned/bootstrap"), body=b"owned-bootstrap")
            )
        ),
        raising=False,
    )
    group = object.__new__(ProviderHelperCgroup)
    monkeypatch.setattr(
        group,
        "scope",
        SimpleNamespace(
            cgroup=history._helper(item.message, "helper-{}-unmount-failed-realization", 0, 0)[
                "cgroup"
            ]
        ),
        raising=False,
    )
    launch.message, launch.phase, launch._group = (
        item.message,
        HelperPhase.UNMOUNT_FAILED_REALIZATION,
        group,
    )
    launch._managed_unmount, launch._failed_realization, launch._pidfd = None, drain, 32
    names = (
        *verifier.ORDINARY_EFFECT_HELPERS,
        *cleanup_stage._EFFECT_ONLY_ROLES,
        cleanup_stage._VERIFIER_ROLE,
    )
    launch._sources = HelperProgramSources(
        30,
        history._PROGRAM,
        31,
        "2" * 64,
        tuple(ProviderProgramSource(name, fd, "3" * 64) for fd, name in enumerate(names, 40)),
        "/usr/bin/python3.12",
    )
    document = cleanup_stage.decode_cleanup_effect_launch(
        _ordinary_unmount_document(launch, destination, 34, 35), verifier
    )
    cleanup_stage._verify_retention(document, item.message, protocol)
    assert document["retained_sequence"] == event.sequence
    assert document["retained_json"].encode() == event.receipt.canonical_bytes
    assert document["launch"]["message_json"].encode() == item.message.canonical_bytes
    assert (
        document["mount_dispatch_digest"]
        == journal.lookup(item.message.operation_id).events[0].digest
    )
