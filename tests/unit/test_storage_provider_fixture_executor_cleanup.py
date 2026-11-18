"""Real local process/FD checks with explicit non-Root authority substitutes.

These unit fixtures do not qualify a host cgroup, privileged helper or NFS.
"""

import os
import stat
import subprocess
import sys
import threading
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hfcache.storage_provider_fixture_cgroup import (
    FixtureCohortFence,
    FixtureHelperPhase,
    OperatorFixtureHelperCgroup,
)
from hfcache.storage_provider_fixture_executor import (
    FixtureEffectDispatch,
    FixtureExecutorError,
    FixtureResourceReconciliationContext,
    OperatorFixtureExecution,
    ProtectedOperatorFixtureExecutor,
)
from hfcache.storage_provider_fixture_journal import FixturePhase
from hfcache.storage_provider_fixture_outcome import (
    FixtureHelperOutcome,
    encode_fixture_helper_outcome,
)
from hfcache.storage_provider_fixture_plan import OperatorFixtureBinding
from hfcache.storage_provider_fixture_resource import (
    FixtureResourceDrained,
    OperatorFixtureMountResource,
)

pytest_plugins = ["tests.unit.test_storage_provider_fixture_executor"]


def _write_known_return_then_bad_protocol(h, process, result_writer, ready_writer, mode):
    execution = h.execution
    returned = FixtureHelperOutcome(
        **asdict(execution.scope), status="returned-ok", errno=None, mounted_root_fd=None
    )
    writer = os.open(f"/proc/{process.pid}/fd/{result_writer}", os.O_WRONLY)
    try:
        os.write(writer, encode_fixture_helper_outcome(returned))
        h.poll_until(lambda observation: observation.outcome is not None)
        if mode == "returned_then_bad_result":
            os.write(writer, b"\0\0\0\0")
        else:
            ready = os.open(f"/proc/{process.pid}/fd/{ready_writer}", os.O_WRONLY)
            try:
                os.write(ready, b"X")
            finally:
                os.close(ready)
        execution.observe()
    finally:
        os.close(writer)


@pytest.fixture
def stopped_effect(owned_execution, monkeypatch, request):
    """Real joined child/EOF/fds; fake selected roles and fake kernel fence."""
    h = owned_execution
    execution, executor = h.execution, h.executor
    monkeypatch.setattr(os, "getresuid", lambda: (0, 0, 0))
    result_writer, ready_writer = execution._result_w, execution._ready_w
    process = h.start()
    h.poll_until(lambda observation: observation.prepared)
    resource = cast("Any", object.__new__(OperatorFixtureMountResource))
    resource._execution = execution
    resource._sdk_known = lambda **_kwargs: None
    execution._resource = resource
    execution._dispatch_recorded = execution._attached_recorded = True
    dispatch = FixtureEffectDispatch(execution, _key=execution._dispatch_key)
    execution._dispatch, execution._effect_attempted = dispatch, True
    fake_kernel = object.__new__(OperatorFixtureHelperCgroup)
    fake_kernel._fenced, fake_kernel._token = True, object()
    fake_kernel.scope = cast(
        "Any",
        SimpleNamespace(
            cgroup="/system.slice/hfcache-storage-provider-test-012345abcdef.service/fixture-"
            + "b" * 32
            + "-mount-export"
        ),
    )
    fake_kernel._cohort_identity = (1, 2, stat.S_IFDIR | 0o700, 0, 0)
    fake_kernel._parent_identity = (1, 3, stat.S_IFDIR | 0o700, 0, 0)
    fence = FixtureCohortFence(fake_kernel, fake_kernel._token)
    execution._group.scope = fake_kernel.scope
    execution._group.fence_after_join = lambda: fence
    executor.producer.close_execution_records = lambda *_args, **_kwargs: None
    executor.producer.publish_retained = lambda _admission, _name, raw, **_kwargs: SimpleNamespace(
        raw=raw
    )
    executor.program._pid = os.getpid()
    executor.program._failed = executor.program._closed = executor.program._borrowed = False
    executor.program._uncertain_descriptors = ()
    executor.program._owned = {}
    executor.program.plan = executor.plan
    executor.producer._pid = os.getpid()
    executor.producer._failed = executor.producer._closed = False
    executor.producer._opaque_uncertainty = False
    executor.producer._uncertain = ()
    executor.producer._owned = {}
    executor.producer.plan, executor.producer.lease = executor.plan, executor.lease
    executor.producer._active_admission = execution.admission
    execution.target.close = lambda: None
    if getattr(request, "param", None) in {"returned_then_bad_result", "returned_then_bad_ready"}:
        _write_known_return_then_bad_protocol(
            h, process, result_writer, ready_writer, request.param
        )
    execution.request_stop()
    process.wait(timeout=3)
    assert execution.finish_held() is fence
    assert not execution._owned
    binding = OperatorFixtureBinding("nas.example", "/test", ("vers=4.2",), "shared", 1)
    executor.plan.approval = SimpleNamespace(
        bindings=(binding,), limits=SimpleNamespace(max_attempts=3)
    )
    executor.plan.mountpoint = lambda _index: Path("/run/owned-unit/binding-0")
    execution.admission.record.binding_index = 0
    return SimpleNamespace(
        execution=execution,
        executor=executor,
        resource=resource,
        dispatch=dispatch,
        fence=fence,
        process=process,
        events=h.events,
    )


def test_stopped_effect_context_keeps_unknown_outcome_and_historical_preparation(stopped_effect):
    h = stopped_effect
    h.executor.program.validate = lambda: pytest.fail("named current source refresh")
    h.execution.target.validate_before_effect = lambda: pytest.fail("covered target refresh")
    with h.execution._resource_reconciliation_guard(h.resource, h.dispatch, h.fence) as context:
        assert type(context) is FixtureResourceReconciliationContext
        assert context.outcome is context.outcome_frame is None
        assert context.prepared_ipv4 == "192.0.2.4"
        assert context.process is h.process
        assert context.process.poll() is not None
        assert context.scope == h.execution.scope
    assert h.executor._current is None


@pytest.mark.parametrize("kind", ["execution", "source", "input", "opaque", "unqualified"])
def test_ambiguity_refuses_before_retained_lease_or_proc_open(stopped_effect, monkeypatch, kind):
    h = stopped_effect
    if kind == "execution":
        h.execution._uncertain = (999,)
    elif kind == "source":
        h.executor.program._uncertain_descriptors = (999,)
    elif kind == "input":
        h.executor.producer._uncertain = (999,)
    elif kind == "opaque":
        h.executor.producer._opaque_uncertainty = True
    else:
        h.executor.producer._owned[999] = None
    h.execution.admission.validate_retained = lambda: pytest.fail("lease before uncertainty gate")
    monkeypatch.setattr(os, "open", lambda *_args, **_kwargs: pytest.fail("fresh open"))
    with (
        pytest.raises(FixtureExecutorError),
        h.execution._resource_reconciliation_guard(h.resource, h.dispatch, h.fence),
    ):
        pytest.fail("unhealthy guard entered")


@pytest.mark.parametrize("defect", ["eof", "finished", "effect", "owner", "fence"])
def test_data_and_partial_stop_never_authorize_reconciliation(stopped_effect, defect):
    h = stopped_effect
    fence = h.fence
    if defect == "eof":
        h.execution._result_eof = False
    elif defect == "finished":
        h.execution._component_finished = False
    elif defect == "effect":
        h.execution._effect_attempted = False
    elif defect == "owner":
        h.execution._resource = None
    else:
        fence = object.__new__(FixtureCohortFence)
    with (
        pytest.raises(FixtureExecutorError),
        h.execution._resource_reconciliation_guard(h.resource, h.dispatch, fence),
    ):
        pytest.fail("partial stop entered")


@pytest.fixture
def cleanup_ready(stopped_effect):
    """Actual stopped local process, deliberate private test ticket/kernel substitutes."""
    h = stopped_effect
    original, executor = h.execution, h.executor
    resource = object.__new__(OperatorFixtureMountResource)
    resource._execution = original
    resource._sdk_known = lambda **_kwargs: None
    # This claim-order fixture substitutes metadata qualification. Real active
    # loan/SDK health and Popen boundaries are exercised in the resource tests.
    resource._sdk_known_cleanup = lambda *_args, **_kwargs: None
    resource._cleanup_owned = lambda *_args, **_kwargs: None
    original._resource = resource
    executor._cleanup_key, executor._executions = object(), [original]
    executor.plan.validate = lambda: None
    executor.journal.inspect = lambda: SimpleNamespace(
        tainted=False,
        incomplete=(),
        records=(original.admission.record,),
        events=(
            SimpleNamespace(
                attempt_id="b" * 32, facts=SimpleNamespace(step=1, phase=FixturePhase.FENCED)
            ),
        ),
    )
    ticket = object.__new__(FixtureResourceDrained)
    ticket._resource = resource
    ticket.validate = lambda: None
    return SimpleNamespace(original=original, executor=executor, resource=resource, ticket=ticket)


def _completed_cleanup(h, claim):
    # No physical helper was executed: this is explicit unit kernel/protocol state
    # around a real joined local process, suitable only for ledger validation.
    execution = OperatorFixtureExecution(
        h.executor,
        h.original.admission,
        None,
        FixtureHelperPhase.UNMOUNT_EXPORT,
        30,
        _key=h.executor._token,
        _cleanup=claim,
    )
    process = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", "pass"])
    process.wait(timeout=3)
    execution._process = process
    execution._fence, execution._group = h.original._fence, h.original._group
    execution._aborted = execution._component_finished = True
    execution._fenced_recorded, execution._fence_publication = True, h.original._fence_publication
    execution._ready_eof = execution._result_eof = True
    claim._execution, claim._consumed = execution, True
    return execution


def test_cleanup_claim_is_one_use_and_three_total_on_original_resource(cleanup_ready):
    h = cleanup_ready
    ids = []
    for index in range(3):
        claim = h.executor.claim_cleanup(h.resource, h.ticket)
        ids.append(claim.execution_id)
        assert len(h.original._cleanup_claims) == index + 1
        assert claim._original is h.original
        assert len(claim.execution_id) == 32
        with pytest.raises(AttributeError):
            claim.execution_id = "a" * 32
        with pytest.raises(FixtureExecutorError):
            h.executor.claim_cleanup(h.resource, h.ticket)
        _completed_cleanup(h, claim)
        with pytest.raises(FixtureExecutorError):
            h.executor.prepare_unmount(claim)
    assert len(set(ids)) == 3
    with pytest.raises(FixtureExecutorError):
        h.executor.claim_cleanup(h.resource, h.ticket)
    assert len(h.original._cleanup_claims) == 3


def test_new_wrapper_cannot_reset_resource_ledger(cleanup_ready):
    h = cleanup_ready
    wrapper = object.__new__(ProtectedOperatorFixtureExecutor)
    wrapper._pid, wrapper._closed, wrapper._mutex = os.getpid(), False, threading.RLock()
    wrapper._current, wrapper._cleanup_key = None, object()
    with pytest.raises(FixtureExecutorError):
        wrapper.claim_cleanup(h.resource, h.ticket)
    assert not h.original._cleanup_claims


@pytest.mark.parametrize("defect", ["eof", "fence", "knownfd", "uncertain", "live"])
def test_next_cleanup_requires_actual_predecessor_stop_not_component_flag(cleanup_ready, defect):
    h = cleanup_ready
    claim = h.executor.claim_cleanup(h.resource, h.ticket)
    execution = _completed_cleanup(h, claim)
    if defect == "eof":
        execution._result_eof = False
    elif defect == "fence":
        execution._fence = None
    elif defect == "knownfd":
        execution._owned[999] = (1, 2)
    elif defect == "uncertain":
        execution._uncertain = (999,)
    else:
        execution._process = None
    with pytest.raises(FixtureExecutorError):
        h.executor.claim_cleanup(h.resource, h.ticket)
    assert len(h.original._cleanup_claims) == 1


def test_resource_poison_denies_before_any_current_source_or_lease_open(cleanup_ready):
    h = cleanup_ready
    h.resource._cleanup_owned = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        FixtureExecutorError()
    )
    h.executor.plan.validate = lambda: pytest.fail("current source before resource poison gate")
    h.original.admission.validate_retained = lambda: pytest.fail(
        "lease before resource poison gate"
    )
    with pytest.raises(FixtureExecutorError):
        h.executor.claim_cleanup(h.resource, h.ticket)
    assert not h.original._cleanup_claims


def test_one_logical_attempt_limit_preserves_three_helper_cleanup_cap(cleanup_ready):
    h = cleanup_ready
    h.executor.plan.approval.limits.max_attempts = 1
    for _ in range(3):
        claim = h.executor.claim_cleanup(h.resource, h.ticket)
        _completed_cleanup(h, claim)
    with pytest.raises(FixtureExecutorError):
        h.executor.claim_cleanup(h.resource, h.ticket)


@pytest.mark.parametrize("defect", ["logical_attempts", "steps", "events", "unfenced_history"])
def test_cleanup_checks_logical_plan_and_journal_bounds_before_exposure(cleanup_ready, defect):
    h = cleanup_ready
    records = (h.original.admission.record,)
    events = (
        SimpleNamespace(
            attempt_id="b" * 32, facts=SimpleNamespace(step=1, phase=FixturePhase.FENCED)
        ),
    )
    if defect == "logical_attempts":
        h.executor.plan.approval.limits.max_attempts = 1
        records = (h.original.admission.record, object())
    elif defect == "steps":
        events = (
            SimpleNamespace(
                attempt_id="b" * 32, facts=SimpleNamespace(step=12, phase=FixturePhase.FENCED)
            ),
        )
    elif defect == "events":
        events = events * 89
    else:
        events = (
            SimpleNamespace(
                attempt_id="b" * 32, facts=SimpleNamespace(step=1, phase=FixturePhase.RETAINED)
            ),
        )
    h.executor.journal.inspect = lambda: SimpleNamespace(
        tainted=False, incomplete=(), records=records, events=events
    )
    with pytest.raises(FixtureExecutorError):
        h.executor.claim_cleanup(h.resource, h.ticket)
    assert not h.original._cleanup_claims


def test_native_unknown_frame_is_frozen_and_extra_frame_cannot_rewrite_it(owned_execution):
    h = owned_execution
    child_writer = h.execution._result_w
    process = h.start()
    h.poll_until(lambda observation: observation.prepared)
    h.execution._resource = cast("Any", object.__new__(OperatorFixtureMountResource))
    h.execution._resource._sdk_known = lambda **_kwargs: None
    h.execution._dispatch_recorded = True
    dispatch = FixtureEffectDispatch(h.execution, _key=h.execution._dispatch_key)
    h.execution._dispatch, h.execution._effect_attempted = dispatch, True
    # Deliberately simulated dispatch state; these are real local pipe bytes,
    # not an invocation of a Root helper or an effect grant.
    writer = os.open(f"/proc/{process.pid}/fd/{child_writer}", os.O_WRONLY)
    try:
        unknown = FixtureHelperOutcome(
            **asdict(h.execution.scope), status="unknown", errno=None, mounted_root_fd=None
        )
        os.write(writer, encode_fixture_helper_outcome(unknown))
        h.poll_until(lambda observation: observation.outcome is not None)
        frozen = h.execution._outcome
        later = FixtureHelperOutcome(
            **asdict(h.execution.scope), status="returned-ok", errno=None, mounted_root_fd=None
        )
        os.write(writer, encode_fixture_helper_outcome(later))
        assert h.execution.observe().held
        assert h.execution._outcome is frozen
        assert frozen.status == "unknown"
        assert not h.execution._returned_recorded
    finally:
        os.close(writer)


@pytest.mark.parametrize(
    "stopped_effect", ["returned_then_bad_result", "returned_then_bad_ready"], indirect=True
)
def test_valid_native_return_plus_bad_protocol_records_retained_before_fenced(stopped_effect):
    h = stopped_effect
    assert h.execution._outcome.status == "returned-ok"
    assert h.execution._returned_recorded
    assert h.execution._failure is not None
    facts = [call[0][1] for call in h.events]
    phases = [facts.phase for facts in facts]
    assert phases[-3:] == [FixturePhase.RETURNED, FixturePhase.RETAINED, FixturePhase.FENCED]
    assert facts[-3].return_value == 0
    assert facts[-3].errno == 0
    assert facts[-2].reason.value == "output-unknown"
    # Immutable native value remains present; independent protocol retention is
    # durably ordered by the journal append callback captured in the fixture.
    assert h.execution._fenced_recorded
    assert h.execution._fence_publication is not None


@pytest.mark.parametrize("kind", ["resource", "source", "input", "unqualified"])
def test_native_fence_receipt_cannot_allocate_over_any_retained_unknown_slot(
    stopped_effect, monkeypatch, kind
):
    h = stopped_effect
    execution = h.execution
    # Restore only the private unit checkpoint just before receipt publication;
    # actual local child/join/EOF remain, with a deliberately substituted kernel.
    execution._fence_publication, execution._fenced_recorded = None, False
    execution._component_finished = False
    if kind == "resource":
        execution._resource._sdk_known = lambda **_kwargs: (_ for _ in ()).throw(
            FixtureExecutorError()
        )
    elif kind == "source":
        h.executor.program._uncertain_descriptors = (999,)
    elif kind == "input":
        h.executor.producer._uncertain = (999,)
    else:
        h.executor.program._owned[999] = None
    execution.admission.validate_retained = lambda: pytest.fail(
        "lease open before retained unknown gate"
    )
    h.executor.producer.publish_retained = lambda *_args, **_kwargs: pytest.fail(
        "new receipt FD before retained unknown gate"
    )
    monkeypatch.setattr(os, "open", lambda *_args, **_kwargs: pytest.fail("fresh FD allocation"))
    with pytest.raises(FixtureExecutorError):
        execution._record_actual_fence(h.fence)
    assert execution._fence is h.fence
    assert execution._fence_publication is None
    assert not execution._component_finished
