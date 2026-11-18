"""Prepared orchestration with actual unprivileged synthetic children, no Root proof."""

import fcntl
import os
import subprocess
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache import storage_provider_helper_executor as module
from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_helper_cgroup import HelperPhase
from hfcache.storage_provider_helper_executor import (
    HelperExecutorError,
    HelperPreparedExecution,
    ProtectedHelperPreparedExecutor,
)
from tests.unit.test_storage_provider_helper_manifest import STAGE
from tests.unit.test_storage_provider_helper_manifest import prepared as _prepared_fixture
from tests.unit.test_storage_provider_helper_manifest import target_owned as _target_owned_fixture

prepared = _prepared_fixture
target_owned = _target_owned_fixture


@pytest.fixture
def executor(prepared):
    p = prepared
    owner = ProtectedHelperPreparedExecutor(
        p.bootstrap, program=p.program, producer=p.producer, parent=p.parent
    )
    try:
        yield owner
    finally:
        # Unit-only cleanup of our actual synthetic Popen/FDs. This does not
        # manufacture a production cohort fence for deliberately partial states.
        current = owner._current
        if current is not None:
            with suppress(OSError, ValueError):
                current.abort()
            process = current._process
            if process is not None:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                for stream in (process.stdout, process.stderr):
                    if stream is not None:
                        stream.close()
            for attribute in (
                "_pin",
                "_ready",
                "_attachment_read",
                "_attachment_write",
                "_ready_write",
            ):
                descriptor = getattr(current, attribute)
                if descriptor >= 0:
                    os.close(descriptor)
                    setattr(current, attribute, -1)


def _start(owner, p, *, seconds=30):
    return owner.start_prepared(
        p.message,
        phase=HelperPhase.MOUNT_ARCHIVE,
        lease=p.lease,
        target=p.target,
        observation_seconds=seconds,
    )


def _until(execution, predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        observation = execution.observe()
        if predicate(observation):
            return observation
        time.sleep(0.001)
    pytest.fail("Owned synthetic child did not reach bounded condition")


def test_actual_child_prepared_abort_and_fence_keep_original_and_input_history(prepared, executor):
    p = prepared
    execution = _start(executor, p)
    observation = _until(execution, lambda row: row.prepared)
    assert not observation.process_exited
    assert not observation.cohort_fenced
    assert not hasattr(observation, "receipt")
    assert not hasattr(execution, "release_effect")
    group = execution._group
    assert group is not None
    custody = group._gate_custody
    assert custody is not None
    assert group._gate_launch is execution._launch
    assert execution._process is not None
    child = Path("/proc") / str(execution._process.pid)
    read_info = os.fstat(group._gate_read)
    inherited_gate = [
        entry.name
        for entry in (child / "fd").iterdir()
        if (info := entry.stat()).st_dev == read_info.st_dev and info.st_ino == read_info.st_ino
    ]
    assert inherited_gate == [str(group._gate_read)]
    flags = next(
        row.split()[1]
        for row in (child / "fdinfo" / inherited_gate[0]).read_text().splitlines()
        if row.startswith("flags:")
    )
    assert int(flags, 8) & os.O_ACCMODE == os.O_RDONLY
    with pytest.raises(HelperExecutorError):
        execution.finish_aborted()
    execution.abort()
    assert not custody._slots  # Closing both private aliases lets the reader reach EOF.
    assert not execution.observe().prepared
    observation = _until(
        execution,
        lambda row: (
            row.cohort_fenced
            and execution._ready_eof
            and execution._output_eof
            and execution._errors_eof
        ),
    )
    assert observation.process_exited
    assert not observation.prepared
    assert execution._process.returncode == 0
    path = p.store.path / execution._launch.name
    fence = execution.finish_aborted()
    assert fence.scope.phase is HelperPhase.MOUNT_ARCHIVE
    assert executor._current is None
    assert path.exists()
    assert p.store.journal.lookup(p.message.operation_id).events == ()
    contender = os.open(p.bootstrap.settings.archive_lock, os.O_RDWR)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(contender)
    p.target.validate_before_effect()


def test_actual_clean_exit_clears_current_prepared_without_executor_abort_request(
    prepared, executor
):
    execution = _start(executor, prepared)
    _until(execution, lambda row: row.prepared)
    execution._group.abort_effect()  # Retained cohort EOF, not an executor abort flag.
    assert not execution._aborted
    row = _until(execution, lambda result: result.process_exited)
    assert execution._process.returncode == 0
    assert not row.prepared
    assert row.cohort_fenced


def test_held_abort_finish_uses_no_selected_program_or_target_checks(
    prepared, executor, monkeypatch
):
    p = prepared
    execution = _start(executor, p)
    _until(execution, lambda row: row.prepared)
    p.h.selected[0] = False
    monkeypatch.setattr(
        p.program, "validate", lambda: pytest.fail("selected program validation under hold")
    )
    monkeypatch.setattr(
        p.target, "validate_before_effect", lambda: pytest.fail("target traversal under hold")
    )
    execution.abort()
    _until(
        execution,
        lambda row: (
            row.cohort_fenced
            and execution._ready_eof
            and execution._output_eof
            and execution._errors_eof
        ),
    )
    execution.finish_aborted()
    p.lease.validate_retained()
    assert p.store.journal.lookup(p.message.operation_id).events == ()


def test_deadline_retains_live_child_and_all_original_pins(prepared, executor):
    p = prepared
    execution = _start(executor, p, seconds=1e-9)
    observation = _until(execution, lambda row: row.prepared)
    assert observation.observation_overdue
    assert not observation.process_exited
    assert execution._pin >= 0
    with pytest.raises(HelperExecutorError):
        executor.close()
    with pytest.raises(HelperExecutorError):
        _start(executor, p)


def test_fixed_argv_and17_unique_descriptors_follow_all_loan_postchecks(
    prepared, executor, monkeypatch
):
    p = prepared
    real_borrow = p.program.borrow_sources
    events = p.events

    @contextmanager
    def borrowed():
        with real_borrow() as value:
            yield value
        events.append("source-loan-postchecked")

    monkeypatch.setattr(p.program, "borrow_sources", borrowed)
    popen = subprocess.Popen
    captured = []

    def launch(*args, **kwargs):
        captured.append((args, kwargs))
        return popen(*args, **kwargs)

    monkeypatch.setattr(module.subprocess, "Popen", launch)
    execution = _start(executor, p)
    _until(execution, lambda row: row.prepared)
    args, options = captured[0]
    argv = args[0]
    assert argv[:4] == ["/usr/bin/python3.12", "-I", "-S", "-B"]
    assert argv[4].startswith("/proc/self/fd/")
    assert set(argv[5::2]) == {
        "--launch-fd",
        "--stage-fd",
        "--attachment-fd",
        "--effect-fd",
        "--ready-fd",
    }
    assert len(options["pass_fds"]) == len(set(options["pass_fds"])) == 17
    assert options["close_fds"] is True
    assert options["env"] == {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C.UTF-8"}
    assert events.index("source-loan-postchecked") < events.index("attach")
    assert "unit-only-privileged-attestation" in events


def test_popen_unknown_keeps_owner_cohort_pin_and_protected_input(prepared, executor, monkeypatch):
    p = prepared

    def refused(*_args, **_kwargs):
        raise ChildProcessError

    monkeypatch.setattr(module.subprocess, "Popen", refused)
    execution = _start(executor, p)
    observation = execution.observe()
    assert observation.failure == "provider-helper-launch-unavailable"
    assert not observation.process_exited
    assert not observation.cohort_fenced
    assert executor._current is execution
    assert execution._pin >= 0
    assert p.parent._active is execution._group
    assert list(p.store.path.iterdir())
    with pytest.raises(HelperExecutorError):
        execution.finish_aborted()
    with pytest.raises(HelperExecutorError):
        executor.close()


def test_partial_attachment_closes_first_writer_and_never_invents_joined_fence(
    prepared, executor, monkeypatch
):
    p = prepared
    prepare = p.parent.prepare_helper

    def failed_attach(message, *, phase, lease):
        group = prepare(message, phase=phase, lease=lease)

        def reject(_process):
            raise ValueError

        monkeypatch.setattr(group, "attach_gated", reject)
        return group

    monkeypatch.setattr(p.parent, "prepare_helper", failed_attach)
    execution = _start(executor, p)
    observation = _until(execution, lambda row: row.process_exited)
    assert execution._attachment_write < 0
    assert not observation.cohort_fenced
    assert execution._process.wait(timeout=0) == 0
    assert executor._current is execution
    assert execution._pin >= 0
    with pytest.raises(HelperExecutorError):
        execution.finish_aborted()


def test_hold_during_postloan_keeps_original_popen_and_aborts_before_attachment(
    prepared, executor, monkeypatch
):
    p = prepared
    borrow = p.program.borrow_sources

    @contextmanager
    def hold_after_yield():
        with borrow() as value:
            yield value
            p.h.selected[0] = False

    monkeypatch.setattr(p.program, "borrow_sources", hold_after_yield)
    execution = _start(executor, p)
    observation = _until(execution, lambda row: row.process_exited)
    assert execution._process is not None
    assert execution._group._leader is None
    assert not observation.cohort_fenced
    assert "attach" not in p.events
    assert execution._attachment_write < 0


def test_gate_loan_refusal_keeps_original_launch_before_spawn(prepared, executor, monkeypatch):
    p = prepared
    prepare = p.parent.prepare_helper

    def reject_gate(message, *, phase, lease):
        group = prepare(message, phase=phase, lease=lease)

        def refuse(_launch):
            raise HelperExecutorError

        monkeypatch.setattr(group, "borrow_effect_gate", refuse)
        return group

    monkeypatch.setattr(p.parent, "prepare_helper", reject_gate)
    execution = _start(executor, p)
    assert execution._launch is not None
    assert p.producer._retained[execution._launch.name] is execution._launch
    assert (p.store.path / execution._launch.name).is_file()
    assert execution._process is None
    assert execution._aborted
    assert execution._pin >= 0
    assert executor._current is execution
    assert "attach" not in p.events


@pytest.mark.parametrize(
    "prepared",
    [STAGE.replace(b"b'R'", b"b'RR'"), STAGE.replace(b"b'R'", b"b'FQ'")],
    indirect=True,
)
def test_extra_or_fixed_failure_ready_bytes_abort_without_prepared_success(prepared, executor):
    execution = _start(executor, prepared)
    row = _until(execution, lambda result: result.process_exited)
    assert not row.prepared
    assert row.failure is not None
    assert execution._aborted
    assert len(execution._readiness) <= 3


@pytest.mark.parametrize("prepared", [STAGE.replace(b"b'R'", b"b'FR'")], indirect=True)
def test_failure_phase_r_is_not_a_success_byte(prepared, executor):
    execution = _start(executor, prepared)
    row = _until(execution, lambda result: result.process_exited)
    assert not row.prepared
    assert row.failure is not None
    assert row.failure_phase == "R"
    assert "unit-only-privileged-attestation" not in prepared.events


def test_split_failure_prefix_stays_failed_when_second_byte_is_r(prepared, executor):
    execution = _start(executor, prepared)
    # Actual readiness source is deliberately not consumed here. These parser
    # vectors cannot grant attestation; they test sticky refusal across reads.
    assert module._readiness_state(b"F")[0] is False
    assert module._readiness_state(b"FR") == (False, "provider-helper-stage-failed", "R")
    execution._readiness[:] = b"F"
    execution._failure = module._readiness_state(b"F")[1]
    execution._readiness[:] = b"FR"
    execution._observe_pipes()
    assert execution._failure is not None
    assert not execution._prepared


@pytest.mark.parametrize("raw", [b"RFX", b"RR", b"FX", b"FFR", b"RFZZ", b"FRR"])
def test_malformed_complete_ready_protocol_never_prepares(raw):
    ready, failure, _phase = module._readiness_state(raw)
    assert not ready
    assert failure is not None


def test_post_r_failure_is_distinct_from_success():
    assert module._readiness_state(b"R") == (True, None, None)
    assert module._readiness_state(b"RFZ") == (False, "provider-helper-stage-failed", "Z")


def test_close_then_raise_on_finish_retains_extra_pin_and_never_retries_slot(
    prepared, executor, monkeypatch
):
    p = prepared
    execution = _start(executor, p)
    _until(execution, lambda row: row.prepared)
    execution.abort()
    _until(
        execution,
        lambda row: (
            row.cohort_fenced
            and execution._ready_eof
            and execution._output_eof
            and execution._errors_eof
        ),
    )
    descriptor = execution._ready
    close = os.close

    def unknown(value):
        close(value)
        if value == descriptor:
            raise OSError

    monkeypatch.setattr(os, "close", unknown)
    with pytest.raises(OSError, match=r"^$"):
        execution.finish_aborted()
    monkeypatch.setattr(os, "close", close)
    assert executor._current is execution
    assert execution._pin >= 0
    other = os.open(p.h.base.parent / "replacement-for-closed-slot", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.dup2(other, descriptor)
        with pytest.raises(HelperExecutorError):
            execution.finish_aborted()
        assert os.fstat(descriptor).st_ino == os.fstat(other).st_ino
    finally:
        if other != descriptor:
            close(descriptor)
        close(other)


@pytest.mark.parametrize("method", ["observe", "abort", "request_stop", "finish_aborted"])
def test_fork_copy_refuses_before_missing_inherited_mutex(method):
    execution = object.__new__(HelperPreparedExecution)
    execution._owner = cast("Any", SimpleNamespace(_pid=os.getpid() + 1))
    with pytest.raises(HelperExecutorError):
        getattr(execution, method)()


def test_actual_login_cannot_construct_prepared_executor():
    if os.geteuid() == 0:
        pytest.skip("Actual login refusal requires non-Root")
    bootstrap = object.__new__(ProtectedProviderBootstrap)
    with pytest.raises(HelperExecutorError):
        ProtectedHelperPreparedExecutor(
            bootstrap, program=cast("Any", {}), producer=cast("Any", {}), parent=cast("Any", {})
        )


def test_actual_python312_stdlib_executor_import_compile(tmp_path):
    interpreter = Path("/usr/bin/python3.12")
    if not interpreter.exists():
        pytest.skip("Actual Python3.12 absent")
    source = Path(module.__file__).resolve()
    script = """
import sys,types,py_compile
package=types.ModuleType('hfcache')
package.__path__=[sys.argv[1]]
sys.modules['hfcache']=package
from hfcache.storage_provider_helper_executor import ProtectedHelperPreparedExecutor
assert not {'sqlite3','pydantic','hfcache.config'}.intersection(sys.modules)
py_compile.compile(sys.argv[2],cfile=sys.argv[3],doraise=True)
"""
    result = subprocess.run(
        [
            str(interpreter),
            "-I",
            "-S",
            "-B",
            "-c",
            script,
            str(source.parent),
            str(source),
            str(tmp_path / "executor.pyc"),
        ],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
