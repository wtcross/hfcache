"""Real owned creator control pipes. Root/cohort/journal policy sits outside this test."""

import errno
import os
import signal
import stat
import subprocess
import sys
from contextlib import contextmanager
from hashlib import sha256
from threading import RLock
from types import SimpleNamespace

import pytest

from hfcache.storage_provider_descriptors import DescriptorCustody
from hfcache.storage_provider_fixture_creator import _decode_creator_input, _export_probe_body
from hfcache.storage_provider_fixture_creator_executor import (
    FixtureCreatorExecutionError,
    FixturePayloadAbortFence,
    FixturePayloadDispatchedFailureError,
    FixturePayloadDispatchedFailureFence,
    ProtectedFixtureArchiveWorker,
    ProtectedFixtureCreator,
)
from hfcache.storage_provider_fixture_journal import (
    MAX_JOURNAL_BYTES,
    FixtureAction,
    FixturePhase,
    FixtureProcessFacts,
    FixtureRetentionReason,
    _FixtureJournalStore,
)
from tests.unit.test_storage_provider_fixture_export_probe import input_frame, sources
from tests.unit.test_storage_provider_fixture_journal import owned_admission


@pytest.fixture
def creator(monkeypatch, request):
    owner = object.__new__(getattr(request, "param", ProtectedFixtureCreator))
    monkeypatch.setattr(owner, "_executor", SimpleNamespace(_mutex=RLock()), raising=False)
    monkeypatch.setattr(owner, "_parent", SimpleNamespace(_mutex=RLock()), raising=False)
    owner._custody = DescriptorCustody(owner)
    attach_read, owner._attach = owner._custody.pipe()
    release_read, owner._release = owner._custody.pipe()
    owner._ready, ready_write = owner._custody.pipe()
    owner._result, result_write = owner._custody.pipe()
    owner._errors, error_write = owner._custody.pipe()
    owner._ready_bytes, owner._result_bytes, owner._error_bytes = (
        bytearray(),
        bytearray(),
        bytearray(),
    )
    owner._ready_eof = owner._result_eof = owner._error_eof = False
    owner._ready_event = None
    owner._dispatch_event = None
    owner._dispatching = owner._dispatch_attempted = owner._dispatch_released = False
    owner._abort_requested = owner._abort_withheld = owner._stop_settling = False
    owner._stopped_fence = None
    monkeypatch.setattr(owner, "_process", object(), raising=False)
    events = []
    monkeypatch.setattr(owner, "_current", lambda: None)
    monkeypatch.setattr(owner, "_registered", lambda: None)
    monkeypatch.setattr(owner, "_attest", lambda: None)

    def effect_event(phase):
        with pytest.raises(BlockingIOError):
            os.read(release_read, 1)
        events.append(phase)
        return phase

    monkeypatch.setattr(owner, "_effect_event", effect_event)
    try:
        yield SimpleNamespace(
            owner=owner,
            events=events,
            attach=attach_read,
            release=release_read,
            ready=ready_write,
            result=result_write,
            errors=error_write,
        )
    finally:
        owner._custody.close_many(tuple(owner._custody._slots))


def test_creator_waits_for_readiness_eof_and_writes_release_once(creator):
    owner = creator.owner
    assert owner.observe_prepared() is False
    owner._custody.write(creator.ready, b"R")
    assert owner.observe_prepared() is False
    owner._custody.close(creator.ready)

    assert owner.observe_prepared() is True
    assert owner.observe_prepared() is True
    assert creator.events == [FixturePhase.PREPARED]
    owner.dispatch()
    assert creator.events == [FixturePhase.PREPARED, FixturePhase.DISPATCHING]
    assert owner._dispatching is True
    assert owner._dispatch_released is True
    assert os.read(creator.release, 2) == b"2"
    assert os.read(creator.release, 1) == b""
    with pytest.raises(FixtureCreatorExecutionError):
        owner.dispatch()
    with pytest.raises(FixtureCreatorExecutionError):
        owner.abort_before_dispatch()


def test_creator_refuses_output_before_dispatch_and_keeps_gate_unreleased(creator):
    owner = creator.owner
    owner._custody.write(creator.ready, b"R")
    owner._custody.close(creator.ready)
    owner._custody.write(creator.result, b"unexpected")
    with pytest.raises(FixtureCreatorExecutionError):
        owner.observe_prepared()
    assert creator.events == []
    assert owner._dispatching is False
    with pytest.raises(BlockingIOError):
        os.read(creator.release, 1)
    owner.abort_before_dispatch()
    assert os.read(creator.release, 1) == b""
    assert os.read(creator.attach, 1) == b""


def test_creator_keeps_a_live_process_even_after_all_outputs_close(creator):
    owner = creator.owner
    owner._fence = None
    owner._custody.write(creator.ready, b"R")
    owner._custody.close_many((creator.ready, creator.result, creator.errors))
    with subprocess.Popen(
        [sys.executable, "-I", "-S", "-B", "-c", "import sys; sys.stdin.read()"],
        stdin=subprocess.PIPE,
    ) as child:
        owner._process = child
        owner._facts = FixtureProcessFacts(child.pid, 1, "/owned", "a" * 64, "b" * 64, "c" * 64)
        owner._pidfd = owner._custody.pidfd_open(child.pid)
        owner._dispatching = owner._dispatch_released = True
        assert owner.finish() is None
        assert owner._ready_eof
        assert owner._result_eof
        assert owner._error_eof
        assert child.poll() is None
        assert child.stdin is not None
        child.stdin.close()
        assert child.wait(timeout=3) == 0


def test_dispatch_append_uncertainty_permanently_prevents_abort_and_redispatch(
    creator, monkeypatch
):
    owner = creator.owner
    owner._custody.write(creator.ready, b"R")
    owner._custody.close(creator.ready)
    assert owner.observe_prepared() is True

    def uncertain_append(phase):
        creator.events.append(phase)
        message = "journal append outcome unavailable"
        raise OSError(message)

    monkeypatch.setattr(owner, "_effect_event", uncertain_append)
    with pytest.raises(OSError, match="journal append outcome unavailable"):
        owner.dispatch()
    assert not owner._dispatching
    assert creator.events == [FixturePhase.PREPARED, FixturePhase.DISPATCHING]
    with pytest.raises(BlockingIOError):
        os.read(creator.release, 1)
    denied_methods = (
        owner.dispatch,
        owner.abort_before_dispatch,
        owner.finish_aborted,
        owner.finish_dispatched_failure,
    )
    for denied in denied_methods:
        with pytest.raises(FixtureCreatorExecutionError):
            denied()
    assert creator.events == [FixturePhase.PREPARED, FixturePhase.DISPATCHING]


def test_ambiguous_gate_close_never_proves_withheld_dispatch(creator, monkeypatch):
    owner = creator.owner
    close_many = owner._custody.close_many

    def close_unsure(fds):
        close_many(fds)
        message = "gate close outcome unavailable"
        raise OSError(message)

    with monkeypatch.context() as scoped:
        scoped.setattr(owner._custody, "close_many", close_unsure)
        with pytest.raises(OSError, match="gate close outcome unavailable"):
            owner.abort_before_dispatch()
    assert os.read(creator.release, 1) == b""
    for denied in (owner.abort_before_dispatch, owner.finish_aborted):
        with pytest.raises(FixtureCreatorExecutionError):
            denied()


def test_ambiguous_released_gate_close_never_qualifies_failed_dispatch(creator, monkeypatch):
    owner = creator.owner
    owner._custody.write(creator.ready, b"R")
    owner._custody.close(creator.ready)
    assert owner.observe_prepared() is True
    close = owner._custody.close

    def close_unsure(fd):
        close(fd)
        message = "released gate close outcome unavailable"
        raise OSError(message)

    with monkeypatch.context() as scoped:
        scoped.setattr(owner._custody, "close", close_unsure)
        with pytest.raises(OSError, match="released gate close outcome unavailable"):
            owner.dispatch()
    assert creator.events == [FixturePhase.PREPARED, FixturePhase.DISPATCHING]
    assert os.read(creator.release, 2) == b"2"
    assert os.read(creator.release, 1) == b""
    assert not owner._dispatch_released
    for denied in (owner.abort_before_dispatch, owner.finish_dispatched_failure):
        with pytest.raises(FixtureCreatorExecutionError):
            denied()


@pytest.fixture
def payload_owner(creator, case, tmp_path, monkeypatch):
    action, _, mode = case
    owner = creator.owner
    owner._fence = owner._completed = owner._event_fenced = None
    owner._key = object()
    owner._fenced = False
    owner._action = action
    owner._step, owner._sequence = 1, 0
    owner._name, owner._ancestry = "cohort", ()
    group = tmp_path / owner._name
    group.mkdir()
    owner._descriptor = owner._custody.adopt(os.open(group, os.O_RDONLY | os.O_DIRECTORY))
    owner._parent._descriptor = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    owner._reservation = SimpleNamespace(_payload_process=owner)
    owner._parent._active = owner._reservation
    owner._resource = SimpleNamespace(_mutex=RLock(), _payload_reservation=owner._reservation)
    owner._scope = SimpleNamespace(prepared_ipv4="192.0.2.4")
    monkeypatch.delattr(owner, "_registered")
    monkeypatch.delattr(owner, "_effect_event")
    monkeypatch.setattr(owner, "_principal", lambda: None)
    monkeypatch.setattr(owner, "_current_group", lambda: owner._custody.prove(owner._descriptor))
    monkeypatch.setattr(
        "hfcache.storage_provider_fixture_creator_executor._at",
        lambda _fd, name: b"populated 0\n" if name == "cgroup.events" else b"",
    )

    journal_path = tmp_path / "journal"
    journal_path.mkdir(mode=0o700)
    store = _FixtureJournalStore(
        journal_path, owner_uid=os.getuid(), max_attempts=1, max_bytes=MAX_JOURNAL_BYTES
    )
    if mode == "released-frame":
        plan, admission, capture = sources(owner=(store._pid, store._start))
        owner._scope = _decode_creator_input(input_frame(plan, admission, capture))
        record = store.admit(admission)
    else:
        record = store.admit(owned_admission())
    owner._admission = SimpleNamespace(record=record, validate_retained=lambda: None)
    owner._admission.validate = lambda: None
    owner._resource._execution = SimpleNamespace(admission=owner._admission)
    owner._executor.journal = SimpleNamespace(
        append=lambda admission, facts, expected_sequence: store.append(
            admission.record, facts, expected_sequence=expected_sequence
        ),
        inspect=store.inspect,
    )
    closed = []
    owner._executor.producer = SimpleNamespace(close_record=closed.append)
    owner._launch = SimpleNamespace(digest="d" * 64)

    def publish(role, raw):
        (tmp_path / role).write_bytes(raw)
        return SimpleNamespace(name=role, digest=sha256(raw).hexdigest())

    monkeypatch.setattr(owner, "_publish", publish)
    try:
        yield SimpleNamespace(owner=owner, group=group, store=store, closed=closed)
    finally:
        os.close(owner._parent._descriptor)
        store.close()


@contextmanager
def _local_payload_child(creator, *, prepared, mode, frame=b""):
    owner = creator.owner
    owner._custody.blocking(creator.release, value=True)
    source = r"""
import os, signal, sys
gate, ready = map(int, sys.argv[1:3])
mode = sys.argv[4]
if sys.argv[3] == 'True':
    os.write(ready, b'R')
os.close(ready)
expected = b'2' if mode.startswith('released') else b''
if os.read(gate, 2) != expected or os.read(gate, 1):
    raise SystemExit(99)
if mode == 'released-frame':
    os.write(1, bytes.fromhex(sys.argv[5]))
    os.close(1)
    os.close(2)
    sys.stdin.read()
    raise SystemExit(0)
if mode.endswith('partial'):
    os.write(1, b'\x00\x00')
diagnostic = b'fixture-creator-stage-unavailable\n'
if mode.endswith('foreign'):
    diagnostic += b'extra\n'
os.write(2, diagnostic)
os.close(1)
os.close(2)
sys.stdin.read()
if mode.endswith('signal'):
    os.kill(os.getpid(), signal.SIGTERM)
raise SystemExit(70)
"""
    with subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            source,
            str(creator.release),
            str(creator.ready),
            str(prepared),
            mode,
            frame.hex(),
        ],
        pass_fds=(creator.release, creator.ready),
        stdin=subprocess.PIPE,
        stdout=creator.result,
        stderr=creator.errors,
    ) as child:
        owner._process = child
        owner._pidfd = owner._custody.pidfd_open(child.pid)
        owner._custody.close_many(
            (creator.attach, creator.release, creator.ready, creator.result, creator.errors)
        )
        owner._custody.close(owner._attach)
        owner._attach = -1
        group = owner._scope.cgroup if frame else "/owned"
        owner._facts = FixtureProcessFacts(child.pid, 1, group, "a" * 64, "b" * 64, "c" * 64)
        owner._event(FixturePhase.PLANNED)
        owner._attached_event = owner._event(FixturePhase.ATTACHED, process=owner._facts)
        if prepared:
            owner._ready_event = owner._event(
                FixturePhase.PREPARED,
                process=owner._facts,
                address=owner._scope.prepared_ipv4,
                evidence=owner._launch.digest,
            )
        try:
            yield child
        finally:
            assert child.stdin is not None
            if owner._release >= 0 and owner._release in owner._custody._slots:
                owner._custody.close(owner._release)
            child.stdin.close()
            expected = -signal.SIGTERM if mode.endswith("signal") else 70
            if frame:
                expected = 0
            assert child.wait(timeout=3) == expected


@pytest.mark.parametrize(
    ("creator", "case"),
    [
        (ProtectedFixtureCreator, (FixtureAction.CREATE_CHILD, False, "abort")),
        (ProtectedFixtureArchiveWorker, (FixtureAction.INITIALIZE, True, "abort")),
        (ProtectedFixtureArchiveWorker, (FixtureAction.VALIDATE, True, "abort")),
        (ProtectedFixtureCreator, (FixtureAction.CREATE_CHILD, False, "abort-partial")),
    ],
    indirect=("creator",),
)
def test_abort_joins_exact_child_and_durably_retires_original_borrower(
    creator, case, payload_owner, tmp_path
):
    _, prepared, mode = case
    owner = payload_owner.owner
    with _local_payload_child(creator, prepared=prepared, mode=mode):
        owner.abort_before_dispatch()
        if mode == "abort":
            assert owner.finish_aborted() is None
        assert owner._resource._payload_reservation is owner._reservation
        assert owner._parent._active is owner._reservation
    if mode == "abort-partial":
        with pytest.raises(FixtureCreatorExecutionError):
            owner.finish_aborted()
        assert owner._resource._payload_reservation is owner._reservation
        assert owner._parent._active is owner._reservation
        assert payload_owner.group.is_dir()
        assert not payload_owner.closed
        assert payload_owner.store.inspect().events[-1] == owner._attached_event
    else:
        _check_stopped_fence(
            payload_owner,
            tmp_path,
            owner.finish_aborted,
            FixturePayloadAbortFence,
            FixtureRetentionReason.PRE_EFFECT_REFUSED,
        )


@pytest.mark.parametrize(
    ("creator", "case"),
    [
        (ProtectedFixtureCreator, (FixtureAction.CREATE_CHILD, True, "released")),
        (ProtectedFixtureArchiveWorker, (FixtureAction.INITIALIZE, True, "released")),
        (ProtectedFixtureArchiveWorker, (FixtureAction.VALIDATE, True, "released")),
        (ProtectedFixtureCreator, (FixtureAction.CREATE_CHILD, True, "released-partial")),
        (ProtectedFixtureCreator, (FixtureAction.CREATE_CHILD, True, "released-foreign")),
        (ProtectedFixtureCreator, (FixtureAction.CREATE_CHILD, True, "released-signal")),
    ],
    indirect=("creator",),
)
def test_dispatched_failure_retires_only_the_fixed_joined_failure(
    creator, case, payload_owner, tmp_path
):
    _, prepared, mode = case
    owner = payload_owner.owner
    with _local_payload_child(creator, prepared=prepared, mode=mode):
        owner.dispatch()
        assert owner.finish_dispatched_failure() is None
        assert owner._resource._payload_reservation is owner._reservation
        assert owner._parent._active is owner._reservation
    with pytest.raises(FixtureCreatorExecutionError):
        owner.abort_before_dispatch()
    if mode == "released":
        with pytest.raises(FixturePayloadDispatchedFailureError):
            owner.finish()
        _check_stopped_fence(
            payload_owner,
            tmp_path,
            owner.finish_dispatched_failure,
            FixturePayloadDispatchedFailureFence,
            FixtureRetentionReason.EFFECT_UNKNOWN,
        )
    else:
        with pytest.raises(FixtureCreatorExecutionError) as failure:
            owner.finish()
        assert type(failure.value) is FixtureCreatorExecutionError
        with pytest.raises(FixtureCreatorExecutionError):
            owner.finish_dispatched_failure()
        assert owner._resource._payload_reservation is owner._reservation
        assert owner._parent._active is owner._reservation
        assert payload_owner.group.is_dir()
        assert not payload_owner.closed
        assert payload_owner.store.inspect().events[-1] == owner._dispatch_event


def _check_stopped_fence(payload_owner, tmp_path, finish, fence_type, reason):
    owner = payload_owner.owner
    fence = finish()
    assert type(fence) is fence_type
    assert finish() is fence
    assert not payload_owner.group.exists()
    assert not owner._custody._slots
    assert owner._resource._payload_reservation is None
    assert owner._parent._active is None
    assert owner._reservation._payload_process is owner
    assert owner._completed is None
    assert owner._fence is None
    with pytest.raises(FixtureCreatorExecutionError):
        owner.finish()
    retained, fenced = (event.facts for event in payload_owner.store.inspect().events[-2:])
    assert retained.phase is FixturePhase.RETAINED
    assert retained.reason is reason
    assert retained.evidence_sha256 == sha256((tmp_path / "capture").read_bytes()).hexdigest()
    assert fenced.phase is FixturePhase.FENCED
    assert fenced.process == owner._facts
    assert fenced.evidence_sha256 == sha256((tmp_path / "fence").read_bytes()).hexdigest()
    assert payload_owner.closed[0] is owner._launch
    assert [row.name for row in payload_owner.closed[1:]] == ["capture", "fence"]


@pytest.mark.parametrize("case", [(FixtureAction.CREATE_CHILD, True, "released-frame")])
def test_export_observation_waits_for_actual_creator_exit_and_retains_its_journal_result(
    creator, case, payload_owner, tmp_path
):
    owner = payload_owner.owner
    parent = (os.makedev(0, 42), 9876, stat.S_IFDIR | 0o755, 1000, 1000, 42)
    body = _export_probe_body(owner._scope, parent, None, errno.EROFS, absent_after=True)
    frame = len(body).to_bytes(4, "big") + body
    with _local_payload_child(creator, prepared=True, mode=case[2], frame=frame):
        owner.dispatch()
        assert owner.finish() is None
        assert owner._resource._payload_reservation is owner._reservation
    fence = owner.finish()
    observed = fence.observation()
    assert observed.body == body == (tmp_path / "capture").read_bytes()
    assert not payload_owner.group.exists()
    assert not owner._custody._slots
    assert owner._resource._payload_reservation is None
    assert owner._parent._active is None
    returned, observation, stopped = (
        event.facts for event in payload_owner.store.inspect().events[-3:]
    )
    assert returned == observed.returned
    assert observation == observed.observed
    assert (returned.return_value, returned.errno) == (-1, errno.EROFS)
    assert stopped.phase is FixturePhase.FENCED
    assert stopped.evidence_sha256 == sha256((tmp_path / "fence").read_bytes()).hexdigest()
