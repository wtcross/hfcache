"""Offline phase transitions and refusal boundaries; no native mount authority."""

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from hfcache.storage_provider_bootstrap import ProviderArchiveLease
from hfcache.storage_provider_broker import (
    CoordinatorState,
    ProtectedProviderCoordinator,
    ProviderCoordinatorError,
    QualifiedProviderExecutionContext,
    _Work,
    provider_workflow,
)
from hfcache.storage_provider_journal import JournalEvent, JournalRecord
from hfcache.storage_provider_registered_initialization import (
    RegisteredInitialization,
    _require_event_capacity,
    _Step,
)
from tests.fixtures import examples
from tests.unit.test_storage_provider_journal import receipt as native_receipt


def _work():
    _, message = examples.storage_provider_identity_document(
        examples.storage_provider_initialization_request()
    )
    return _Work(message, (), None, 0, provider_workflow(message))


@pytest.mark.parametrize("used", [0, 22, 23, 32])
def test_event_budget_includes_all_three_children_and_final_sql_ack(used):
    item = _work()
    native = native_receipt(item.message)
    events = tuple(JournalEvent(i + 1, "1" * 64, native) for i in range(used))
    record = JournalRecord(item.message, "2" * 64, b"", "3" * 64, "", 1, 1, 32, events, ())
    if used <= 22:
        _require_event_capacity(record)
    else:
        with pytest.raises(ProviderCoordinatorError):
            _require_event_capacity(record)


@pytest.mark.parametrize("step", [_Step.CREATE, _Step.INITIALIZE])
def test_intermediate_phase_retains_new_owner_after_checked_mount_guard(step, monkeypatch):
    # Model scheduling only. Actual input authorization, child and mount
    # custody are separately required by RegisteredInitialization.phase_inputs.
    actor = object.__new__(RegisteredInitialization)
    actor._step = step
    actor._coordinator = Mock()
    actor._creator = None if step is _Step.CREATE else Mock()
    actor._initializer = None
    item = _work()
    receipt = native_receipt(item.message)
    execution = Mock(_receipt=receipt)
    item.qualification = object.__new__(QualifiedProviderExecutionContext)
    item.execution = execution
    actor._item = item
    phase = execution.finish_phase.return_value

    @contextmanager
    def checked(context):
        assert context is item.qualification
        assert actor._initializer is None
        previous = actor._creator
        yield
        assert actor._creator is previous
        assert actor._initializer is None

    monkeypatch.setattr(actor, "_require_current", lambda: None)
    monkeypatch.setattr(actor, "_phase_evidence", Mock())
    monkeypatch.setattr(actor, "phase_inputs", checked)
    start = Mock()
    monkeypatch.setattr(actor, "_start_payload", start)
    actor.finish_intermediate(receipt)
    assert item.execution is None
    assert item.qualification is None
    if step is _Step.CREATE:
        assert actor._creator is phase
        assert actor._step is _Step.RELEASE_CONTROL
        start.assert_not_called()
        actor._coordinator._state.assert_called_once_with(
            item, CoordinatorState.INITIALIZING, _Step.RELEASE_CONTROL.value
        )
    else:
        assert actor._initializer is phase
        start.assert_called_once_with(_Step.VALIDATE)


@pytest.mark.parametrize("phase", [_Step.CREATE, _Step.INITIALIZE, _Step.VALIDATE])
def test_fenced_refusal_retains_originals_and_records_exact_result_only(phase, monkeypatch):
    actor = object.__new__(RegisteredInitialization)
    actor._step = phase
    actor._coordinator = Mock()
    item = _work()
    receipt = native_receipt(item.message, phase="refused", error_code="HFMNT010")
    execution = Mock(
        _phase=phase.value,
        _receipt=receipt,
        _process=SimpleNamespace(returncode=1),
        _ready_eof=True,
        _output_eof=True,
        _errors_eof=True,
    )
    lease = item.lease = object.__new__(ProviderArchiveLease)
    item.execution = execution
    item.qualification = object.__new__(QualifiedProviderExecutionContext)
    actor._item = item
    monkeypatch.setattr(actor, "_require_current", lambda: None)
    journal = actor._coordinator.journal
    journal.lookup.return_value = SimpleNamespace(
        message=item.message,
        events=(),
        stopped_ack=None,
        incomplete=False,
    )
    assert actor.observe_payload(execution, receipt)
    assert item.lease is lease
    assert item.execution is execution
    assert item.stopped_ack is None
    execution._fence.validate.assert_called_once_with()
    journal.append_native.assert_called_once_with(receipt, expected_sequence=0)
    actor._coordinator._state.assert_called_once_with(
        item, CoordinatorState.REQUIRES_RECONCILIATION, "initialization-phase-held"
    )
    execution.retire_completed.assert_not_called()
    execution.finish_phase.assert_not_called()


def test_partial_refusal_without_all_eof_cannot_be_recorded(monkeypatch):
    actor = object.__new__(RegisteredInitialization)
    actor._coordinator = Mock()
    item = _work()
    receipt = native_receipt(item.message, phase="refused", error_code="HFMNT010")
    execution = Mock(
        _receipt=receipt,
        _process=SimpleNamespace(returncode=0),
        _ready_eof=True,
        _output_eof=False,
        _errors_eof=True,
    )
    item.execution = execution
    actor._item = item
    monkeypatch.setattr(actor, "_require_current", lambda: None)
    with pytest.raises(ProviderCoordinatorError):
        actor.hold_fenced_result(receipt)
    actor._coordinator.journal.append_native.assert_not_called()
    assert actor._item.execution is execution


def test_five_program_deployment_cannot_advertise_registered_initialization():
    coordinator = object.__new__(ProtectedProviderCoordinator)
    coordinator._initialization_programs = None
    assert coordinator.ordinary_initialization_ready() is False


def test_interrupted_original_stop_is_not_issued_again():
    actor = object.__new__(RegisteredInitialization)
    actor._item = replace(_work(), stop_requested=True)
    actor._step = _Step.MOUNT_CONTROL
    actor._mounts = Mock()
    actor._mounts.stop_before_effect.side_effect = OSError("original stop uncertain")
    with pytest.raises(OSError, match="original stop uncertain"):
        actor.stop_before_effect()
    actor.stop_before_effect()
    actor._mounts.stop_before_effect.assert_called_once_with()


def test_pending_original_stop_can_observe_join_before_reporting_held():
    actor = object.__new__(RegisteredInitialization)
    actor._item = replace(_work(), stop_requested=True)
    actor._step = _Step.MOUNT_CONTROL
    actor._coordinator = Mock()
    actor._mounts = Mock()
    actor._mounts.stop_before_effect.side_effect = [False, True]
    actor.stop_before_effect()
    assert not actor._item.stop_dispatched
    actor._coordinator._state.assert_not_called()
    actor.stop_before_effect()
    assert actor._item.stop_dispatched
    actor._coordinator._state.assert_called_once_with(
        actor._item, CoordinatorState.REQUIRES_RECONCILIATION, "initialization-stop-held"
    )
