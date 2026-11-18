"""Owned native processes/pipes; explicit role substitutes are NOT Root proof."""

import base64
import os
import signal
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache.storage_provider_fixture_cgroup import FixtureHelperPhase
from hfcache.storage_provider_fixture_executor import (
    FixtureEffectDispatch,
    FixtureExecutorError,
    OperatorFixtureExecution,
    ProtectedOperatorFixtureExecutor,
)
from hfcache.storage_provider_fixture_journal import FixtureProcessFacts
from hfcache.storage_provider_fixture_outcome import (
    FixtureHelperPreparedAddress,
    FixtureOutcomeScope,
    encode_fixture_helper_prepared_address,
)


@pytest.fixture
def owned_execution(monkeypatch):
    """Actual SDK types/process/pidfd/FDs, deliberate selected/Root substitutes."""
    executor = object.__new__(ProtectedOperatorFixtureExecutor)
    executor._pid, executor._mutex, executor._token = (
        os.getpid(),
        threading.RLock(),
        object(),
    )
    executor._closed, executor._current = False, None
    events, publications = [], []
    role = SimpleNamespace(validate=lambda: None, validate_retained=lambda: None)
    executor.plan = cast(
        "Any",
        SimpleNamespace(
            proof=SimpleNamespace(namespaces=()),
            approval=SimpleNamespace(selected_original_sha256=None),
        ),
    )
    executor.lease = cast("Any", role)
    executor.journal = cast(
        "Any",
        SimpleNamespace(
            inspect=lambda: SimpleNamespace(events=()),
            append=lambda *_args, **_kwargs: events.append((_args, _kwargs)),
        ),
    )
    executor.program = cast("Any", role)
    executor.producer = cast(
        "Any",
        SimpleNamespace(
            publish=lambda *args, **_kwargs: publications.append(args),
            publish_retained=lambda *args, **_kwargs: publications.append(args),
        ),
    )
    admission = cast(
        "Any",
        SimpleNamespace(
            validate=lambda: None,
            validate_retained=lambda: None,
            record=SimpleNamespace(attempt_id="b" * 32),
        ),
    )
    target = cast("Any", SimpleNamespace(validate_before_effect=lambda: None))
    execution = OperatorFixtureExecution(
        executor, admission, target, FixtureHelperPhase.MOUNT_EXPORT, 30, _key=executor._token
    )
    executor._current = execution
    execution._scope = FixtureOutcomeScope(
        "012345abcdef", "a" * 64, "b" * 32, "c" * 64, "d" * 64, 0, "mount-export"
    )
    execution._group = cast(
        "Any",
        SimpleNamespace(
            attest_privileged=lambda: None, abort_effect=lambda: None, request_kill=lambda: None
        ),
    )
    execution._pipe("_ready_r", "_ready_w", parent_reads=True)
    execution._pipe("_result_r", "_result_w", parent_reads=True)
    execution._pipe("_attachment_r", "_attachment_w", parent_reads=False)
    execution._pipe("_ack_r", "_ack_w", parent_reads=False)
    children = []

    def start(*, ready=b"R", exit_after=False, delayed=b""):
        frame = encode_fixture_helper_prepared_address(
            FixtureHelperPreparedAddress(execution.scope, "192.0.2.4")
        )
        script = """import base64,os,sys,time
ready,result,gate=map(int,sys.argv[1:4]);frame=base64.b64decode(sys.argv[4]);first=base64.b64decode(sys.argv[5]);later=base64.b64decode(sys.argv[6]);exits=sys.argv[7]=='1'
os.write(result,frame);os.write(ready,first)
if later:
 time.sleep(.05);os.write(ready,later)
if not exits:os.read(gate,1)
"""
        process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                script,
                str(execution._ready_w),
                str(execution._result_w),
                str(execution._attachment_r),
                base64.b64encode(frame).decode(),
                base64.b64encode(ready).decode(),
                base64.b64encode(delayed).decode(),
                "1" if exit_after else "0",
            ],
            pass_fds=(execution._ready_w, execution._result_w, execution._attachment_r),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        children.append(process)
        execution._process = process
        execution._pidfd = execution._own(os.pidfd_open(process.pid))
        execution._birth = execution._process_birth(process.pid)
        execution._facts = FixtureProcessFacts(
            process.pid,
            execution._birth,
            "/system.slice/fixture/unit",
            "1" * 64,
            "2" * 64,
            "3" * 64,
        )
        for attribute in ("_ready_w", "_result_w", "_attachment_r"):
            execution._close(attribute)
        return process

    def poll_until(predicate, seconds=3):
        deadline = time.monotonic() + seconds
        observation = execution.observe()
        while not predicate(observation) and time.monotonic() < deadline:
            time.sleep(0.005)
            observation = execution.observe()
        assert predicate(observation), observation
        return observation

    try:
        yield SimpleNamespace(
            execution=execution,
            executor=executor,
            events=events,
            publications=publications,
            start=start,
            poll_until=poll_until,
        )
    finally:
        for process in children:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=3)
        for attribute in (
            "_pin",
            "_pidfd",
            "_ready_r",
            "_ready_w",
            "_result_r",
            "_result_w",
            "_attachment_r",
            "_attachment_w",
            "_ack_r",
            "_ack_w",
        ):
            if getattr(execution, attribute) >= 0:
                execution._close(attribute)


def test_actual_r_and_prepared_frame_require_live_source_and_are_not_dispatch(owned_execution):
    h = owned_execution
    h.start()
    observation = h.poll_until(lambda value: value.prepared)
    assert observation.process_id == h.execution._process.pid
    assert observation.returncode is None
    assert len(h.publications) == 1
    assert len(h.events) == 1
    h.execution._deadline = time.monotonic() - 1
    observation = h.execution.observe()
    assert observation.prepared
    assert observation.overdue
    with pytest.raises(FixtureExecutorError):
        h.execution.dispatch()
    with pytest.raises(FixtureExecutorError):
        FixtureEffectDispatch(h.execution, _key=object())


def test_actual_clean_exit_after_r_clears_current_prepared_keeps_history(owned_execution):
    h = owned_execution
    process = h.start()
    h.poll_until(lambda value: value.prepared)
    os.write(h.execution._attachment_w, b"x")
    h.execution._close("_attachment_w")
    process.wait(timeout=3)
    observation = h.poll_until(lambda value: value.returncode is not None)
    assert not observation.prepared
    assert h.execution._prepared_recorded
    assert len(h.events) == 1
    assert h.execution._fence is None
    assert not h.execution._component_finished


def test_actual_pre_effect_eof_abort_does_not_invent_stopped_proof(owned_execution):
    h = owned_execution
    process = h.start()
    h.poll_until(lambda value: value.prepared)
    h.execution.abort()
    assert not h.execution._native_prepared
    assert process.wait(timeout=3) == 0
    observation = h.poll_until(lambda value: value.returncode == 0)
    assert not observation.prepared
    assert observation.held
    assert h.execution._fence is None


@pytest.mark.parametrize("ready", [b"RR", b"RX", b"F", b"RFQ", b"R\x00"])
def test_actual_ready_trailing_or_failure_is_sticky_refusal(owned_execution, ready):
    h = owned_execution
    h.start(ready=ready)
    observation = h.poll_until(lambda value: value.failure is not None)
    assert not observation.prepared
    assert observation.held
    assert not h.execution._prepared_recorded


def test_actual_late_trailing_after_r_revokes_current_not_history(owned_execution):
    h = owned_execution
    h.start(delayed=b"X")
    h.poll_until(lambda value: value.prepared)
    observation = h.poll_until(lambda value: value.failure is not None)
    assert not observation.prepared
    assert h.execution._prepared_recorded
    assert len(h.events) == 1


def test_actual_authority_hold_revokes_current_but_retained_stop_uses_pidfd(owned_execution):
    h = owned_execution
    process = h.start()
    h.poll_until(lambda value: value.prepared)

    def held():
        raise ValueError

    h.execution.admission.validate = held
    observation = h.execution.observe()
    assert not observation.prepared
    assert observation.held
    assert h.execution._prepared_recorded
    h.execution.request_stop()
    assert process.wait(timeout=3) == -signal.SIGKILL
    assert h.execution._fence is None


def test_no_process_observation_is_not_a_stopped_ticket(owned_execution):
    h = owned_execution
    observation = h.execution.observe()
    assert observation.process_id is None
    assert observation.returncode is None
    assert not observation.prepared
    assert h.execution._fence is None


@pytest.mark.parametrize("kind", ["opaque", "unqualified"])
def test_proc_refuses_opaque_or_none_slot_before_allocating(
    owned_execution, monkeypatch, tmp_path, kind
):
    execution = owned_execution.execution
    descriptor = -1
    if kind == "opaque":
        execution._opaque_ownership = True
    else:
        path = tmp_path / "unqualified"
        path.write_bytes(b"owned")
        descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
        execution._owned[descriptor] = None

    def forbidden(*_args, **_kwargs):
        pytest.fail("unqualified metadata opened before its fresh-I/O guard")

    monkeypatch.setattr(os, "open", forbidden)
    try:
        with pytest.raises(FixtureExecutorError):
            execution._proc(Path("/proc/self/stat"))
        observation = execution.observe()
        assert not observation.prepared
        assert observation.held
    finally:
        if descriptor >= 0:
            execution._owned.pop(descriptor)
            os.close(descriptor)  # Explicit test-owned slot, not SDK recovery.


@pytest.mark.parametrize("role", ["pin", "pidfd", "proc", "pipe"])
def test_initial_fstat_loss_is_sticky_before_any_later_open(  # noqa: PLR0915 - explicit FD fault phases
    owned_execution, monkeypatch, tmp_path, role
):
    h = owned_execution
    process = h.start()
    native_fstat, native_close, native_open, native_pipe = os.fstat, os.close, os.open, os.pipe2
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"owned replacement")
    target, reused, raw_candidates = [], [], []

    def first_fstat(descriptor):
        if target and descriptor == target[0] and not reused:
            native_close(descriptor)
            reused.append(native_open(replacement, os.O_RDONLY | os.O_CLOEXEC))
            assert reused[0] == descriptor
            message = "owned first identity failure"
            raise RuntimeError(message)
        return native_fstat(descriptor)

    def tracked_open(path, flags, *args, **kwargs):
        descriptor = native_open(path, flags, *args, **kwargs)
        if str(path) == "/proc/self/stat":
            target.append(descriptor)
            raw_candidates.append(descriptor)
        return descriptor

    def tracked_pipe(flags):
        pair = native_pipe(flags)
        target.append(pair[0])
        raw_candidates.extend(pair)
        return pair

    def fail_registration():
        if role == "pin":
            descriptor = native_open(replacement, os.O_RDONLY | os.O_CLOEXEC)
            target.append(descriptor)
            raw_candidates.append(descriptor)
            h.execution._own(descriptor)
        elif role == "pidfd":
            descriptor = os.pidfd_open(process.pid)
            target.append(descriptor)
            raw_candidates.append(descriptor)
            h.execution._own(descriptor)
        elif role == "proc":
            h.execution._proc(Path("/proc/self/stat"))
        else:
            h.execution._pipe("_extra_read", "_extra_write", parent_reads=True)

    monkeypatch.setattr(os, "fstat", first_fstat)
    monkeypatch.setattr(os, "open", tracked_open)
    monkeypatch.setattr(os, "pipe2", tracked_pipe)
    try:
        with pytest.raises(FixtureExecutorError) as error:
            fail_registration()
        assert error.value.retained is h.execution
        assert reused[0] in h.execution._uncertain
        assert native_fstat(reused[0]).st_ino == replacement.stat().st_ino

        def forbidden(*_args, **_kwargs):
            pytest.fail("unqualified execution opened a fresh descriptor")

        monkeypatch.setattr(os, "open", forbidden)
        monkeypatch.setattr(os, "pipe2", forbidden)
        with pytest.raises(FixtureExecutorError):
            h.execution._proc(Path("/proc/self/stat"))
        observation = h.execution.observe()
        assert not observation.prepared
        assert observation.held
        assert native_fstat(reused[0]).st_ino == replacement.stat().st_ino
    finally:
        # Explicit fault-fixture cleanup only; the SDK must never numeric-retry
        # these slots or claim they became qualified/closed after the failure.
        for descriptor in set(raw_candidates):
            with suppress(OSError):
                native_close(descriptor)
