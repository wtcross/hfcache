"""ADR-176: native SQLite transactions and canonical backup readback for first cleanup."""

# The imported pytest fixtures keep their registered names.
# ruff: noqa: F811
import hashlib
import json
import os
import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import datetime

import pytest

from hfcache.errors import RequestError
from hfcache.job_actions import JobActions
from hfcache.job_controller import JobController
from hfcache.job_schedules import JobSchedules
from hfcache.job_state import JobState, job_usage_sql
from hfcache.library_state import LibraryState
from hfcache.read_database import Migration, ReadIndexConstraintError, Statement
from hfcache.storage_models import RegisterStorageTarget
from hfcache.storage_provider_absence_history import (
    absence_columns,
    validate_absence_history,
)
from hfcache.storage_provider_absence_schema import REALIZATION_ABSENCE_SCHEMA
from hfcache.storage_provider_contract import StorageProviderObservation
from hfcache.storage_provider_failed_realization_stopped import (
    decode_failed_realization_stopped_outcome,
)
from hfcache.storage_provider_intake import encode_execution_intake
from hfcache.storage_provider_inventory_codec import ProviderInventoryError
from hfcache.storage_provider_protocol import _canonical, decode_reply, encode_reply
from hfcache.storage_provider_schema import (
    PROVIDER_EVIDENCE_RESERVATION,
    PROVIDER_PRIVATE_ROW_BYTES,
    provider_future_bytes_sql,
    provider_usage_sql,
)
from hfcache.storage_provider_state import StorageProviderState, validate_storage_provider_state
from hfcache.storage_provider_stopped_ack import decode_stopped_ack, stopped_result_columns
from hfcache.storage_provider_transport import (
    ProviderBrokerSession,
    ProviderTransportError,
    _ClientPin,
)
from tests.fixtures.storage_examples import SQLiteIndex
from tests.unit.test_library_state import ADMIN
from tests.unit.test_storage_provider_failed_realization_stopped import (
    _compound,
    _local_provider_policy,  # noqa: F401 - file-local autouse policy
    selected,  # noqa: F401 - genuine managed-report fixture
)
from tests.unit.test_storage_provider_state import OwnedStoppedCustody, submission

pytest_plugins = ["tests.unit.test_storage_provider_inventory"]
_INSERT = "INSERT INTO storage_provider_realization_absences VALUES(?,?,?,?,?,?,?,?)"


@pytest.fixture(autouse=True)
def _validation_clock(monkeypatch):
    # The shared SQL fixture admits work on 2027-01-01. Keep the genuine
    # validator completion after its claim independently of the machine clock.
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 2, tzinfo=tz)

    monkeypatch.setattr("hfcache.storage_provider_payload.datetime", Clock)


@pytest.fixture
def historical(selected, known_original):
    owner, *_ = known_original
    for statement in REALIZATION_ABSENCE_SCHEMA:
        owner.connection.execute(statement)
    owner.connection.execute(
        "INSERT INTO read_index_schema VALUES(16,?)",
        (Migration(REALIZATION_ABSENCE_SCHEMA).checksum,),
    )
    owner.connection.execute("PRAGMA user_version=16")
    _, intake, old_state, _ = selected
    state = StorageProviderState(old_state.targets, clock=old_state._clock)
    report = decode_failed_realization_stopped_outcome(
        _canonical(_compound(selected)), context=intake.context, message=intake.message
    )
    return owner, state, report


def _finish(state, report):
    columns = stopped_result_columns(report)
    return state.finish(
        *columns[:3],
        StorageProviderObservation.model_validate_json(columns[5]),
        custody=OwnedStoppedCustody(*columns[:3], evidence_digest=columns[6]),
        succeeded=False,
        error_code=columns[7],
        message=columns[8],
    )


def _write_together(monkeypatch, state, report, values):
    # This fixture owns only a local SQL transaction. No production constructor
    # from report bytes, effect permission or native acknowledgement is exercised.
    original = state._write

    def write(units, **guard):
        assert any("INSERT INTO storage_provider_results" in unit.sql for unit in units)
        original((Statement(_INSERT, values), *units), **guard)

    with monkeypatch.context() as injection:
        injection.setattr(state, "_write", write)
        return _finish(state, report)


def test_absence_and_result_cannot_be_committed_in_separate_transactions(historical):
    owner, state, report = historical
    values = absence_columns(report)
    with pytest.raises(ReadIndexConstraintError):
        owner.submit((Statement(_INSERT, values),)).result()
    assert not owner.query("SELECT * FROM storage_provider_realization_absences")
    assert _finish(state, report).state == "failed"
    # A structurally correct report attached after an ordinary failure is too late.
    with pytest.raises(sqlite3.IntegrityError, match="current first realization"):
        owner.connection.execute(_INSERT, values)
    assert not owner.query("SELECT * FROM storage_provider_realization_absences")


@pytest.mark.parametrize("column", [1, 2, 3, 4, 5, 6])
def test_wrong_absence_rolls_back_original_result_and_health(historical, monkeypatch, column):
    owner, state, report = historical
    values = list(absence_columns(report))
    values[column] = "0" * len(values[column])
    with pytest.raises(RequestError):
        _write_together(monkeypatch, state, report, tuple(values))
    operation = report.receipt.operation_id
    assert state.get(operation).state == "running"
    assert not owner.query("SELECT * FROM storage_provider_realization_absences")
    assert owner.query(
        "SELECT status FROM storage_target_observations WHERE provider_operation_id=?", (operation,)
    ) == (("checking",),)


@pytest.mark.parametrize("selected", ["validator", "prelaunch"], indirect=True)
def test_exact_absence_survives_backup_and_preserves_every_failed_field(
    historical, monkeypatch, tmp_path
):
    owner, state, report = historical
    values = absence_columns(report)
    assert _write_together(monkeypatch, state, report, values).state == "failed"
    assert owner.query(
        "SELECT * FROM storage_provider_results WHERE operation_id=?", (values[0],)
    ) == (stopped_result_columns(report),)
    validate_absence_history(owner)
    for statement in (
        "DELETE FROM storage_provider_realization_absences",
        "UPDATE storage_provider_realization_absences SET report_digest=report_digest",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="permanent provider evidence"):
            owner.connection.execute(statement)
    with pytest.raises(sqlite3.IntegrityError):
        owner.connection.execute(_INSERT.replace("INSERT", "INSERT OR REPLACE"), values)

    copy = SQLiteIndex(tmp_path / "copied.sqlite")
    with closing(copy.connection):
        owner.connection.backup(copy.connection)
        assert not copy.query("PRAGMA foreign_key_check")
        with copy.index.snapshot() as view:
            validate_absence_history(view)
        copy.connection.execute("DROP TRIGGER storage_provider_realization_absences_retain_UPDATE")
        copy.connection.execute("PRAGMA ignore_check_constraints=ON")
        copy.connection.execute(
            "UPDATE storage_provider_realization_absences SET validation_event_digest=?",
            ("f" * 64,),
        )
        with copy.index.snapshot() as view, pytest.raises(ProviderInventoryError):
            validate_absence_history(view)
    validate_absence_history(owner)


@pytest.fixture
def observed(monkeypatch):
    """Exercise the selected session decoder with the privileged peer as a fixture."""
    sessions = []

    @contextmanager
    def local_server(current):
        assert current in sessions
        yield (os.getpid(), 0, os.getgid()), None

    monkeypatch.setattr(ProviderBrokerSession, "borrow_server", local_server)

    def publication(report, intake, **outer):
        session = object.__new__(ProviderBrokerSession)
        session._pid, session._active = os.getpid(), True
        session._mutex = threading.RLock()
        session._custody = _ClientPin(session)
        session._outcome_key, session._outcome_publication = object(), None
        sessions.append(session)

        def reply(observe, _frame):
            return decode_reply(
                encode_reply(
                    json.loads(observe.canonical_bytes)
                    | {
                        "phase": "observed",
                        "observed_at": report.receipt.observed_at,
                        "evidence_json": report.canonical_bytes.decode(),
                        "evidence_digest": hashlib.sha256(report.canonical_bytes).hexdigest(),
                        **outer,
                    }
                )
            )

        monkeypatch.setattr(session, "_exchange_frame", reply)
        item = session.observe_stopped_outcome(
            encode_execution_intake(intake.message, intake.context)
        )
        assert item is not None
        return item

    try:
        yield publication
    finally:
        for session in sessions:
            session._active = False
            session._custody.close()


@pytest.mark.parametrize("selected", ["validator", "prelaunch"], indirect=True)
def test_selected_writer_retains_proof_on_reconnect_and_unblocks_only_known_absence(
    historical, selected, observed
):
    owner, state, report = historical
    _, intake, _, _ = selected
    first = observed(report, intake)
    args = {"scope": intake.context.scope, "boot_id": report.boot_id}
    columns = stopped_result_columns(report)
    spent = owner.query(
        "SELECT "
        + provider_future_bytes_sql("o.operation_id", absences=True)
        + " FROM storage_provider_operations o WHERE operation_id=?",
        (first.operation_id,),
    )[0][0]
    available = PROVIDER_EVIDENCE_RESERVATION - spent
    assert available > PROVIDER_PRIVATE_ROW_BYTES + len(report.canonical_bytes)
    owner.submit((state._evidence_budget(first.operation_id, available),)).result()
    with pytest.raises(ReadIndexConstraintError):
        owner.submit((state._evidence_budget(first.operation_id, available + 1),)).result()
    with pytest.raises(RequestError):
        state.finish(
            *columns[:3],
            StorageProviderObservation.model_validate_json(columns[5]),
            custody=first,
            succeeded=False,
        )
    assert state.get(columns[0]).state == "running"
    result = state.record_stopped_outcome(first, **args)
    assert result.state == "failed"
    assert result.observation is not None
    assert result.observation.status == "unavailable"
    assert (
        result.observation.evidence_digest
        == json.loads(stopped_result_columns(report)[5])["evidence_digest"]
    )
    assert (
        decode_stopped_ack(first.committed_acknowledgement()).stopped_report_digest == report.digest
    )
    validate_storage_provider_state(owner.index)
    second = observed(report, intake)
    assert state.record_stopped_outcome(second, **args) == result
    assert second.committed_acknowledgement() == first.committed_acknowledgement()
    new_usage = provider_usage_sql(qualified=False, absences=True)
    old_usage = provider_usage_sql(qualified=False, absences=False)
    assert owner.query("SELECT " + new_usage + "-" + old_usage) == (
        (PROVIDER_PRIVATE_ROW_BYTES + len(report.canonical_bytes),),
    )
    target = state.targets.create(
        RegisterStorageTarget(
            name="Third",
            binding_id="third",
            expected_archive_id="907cdaef-94ff-41b3-92b6-b4dcabfb060c",
        ),
        ADMIN,
    )
    follow = state.admit(target.target_id, submission(target, "realize"), ADMIN, "later")
    context = state.claim_with_context(
        follow.operation_id,
        "3" * 32,
        state.request(follow.operation_id).digest,
        scope=intake.context.scope,
    )
    assert context is not None
    rows = {row.target_id: row for row in context.owners}
    assert len(rows) == 3
    assert rows["default"].identity is not None
    assert rows[result.target_id].identity is None
    assert not rows[result.target_id].possibly_realized


def test_actions_controller_and_schedules_charge_retained_absence(
    historical, selected, observed, tmp_path
):
    owner, state, report = historical
    _, intake, _, _ = selected
    state.record_stopped_outcome(
        observed(report, intake), scope=intake.context.scope, boot_id=report.boot_id
    )
    jobs = JobState(LibraryState(owner.index, state.targets.bootstrap))
    owner.runtime = {"controller_id": owner.query("SELECT controller_id FROM controller")[0][0]}
    companion = tmp_path / "job-intent.lock"
    companion.touch(mode=0o600)
    controller = JobController(
        jobs,
        worker_secret=b"local-budget-fixture-" * 3,
        intent_lock_path=companion,
        authorize=lambda _principal, _command: False,
    )
    with closing(controller):
        previous = job_usage_sql(storage_owned=True, provider_owned=True)
        expected = owner.query("SELECT " + previous)[0][0]
        expected += PROVIDER_PRIVATE_ROW_BYTES + len(report.canonical_bytes)
        for service in (JobActions(jobs), controller, JobSchedules(jobs)):
            assert owner.query("SELECT 1 WHERE " + service._usage_sql + "<=?", (expected,)) == (
                (1,),
            )
            assert not owner.query("SELECT 1 WHERE " + service._usage_sql + "<=?", (expected - 1,))


def test_schema15_holds_authentic_compound_without_result_or_ack(selected, observed):
    _, intake, state, _ = selected
    report = decode_failed_realization_stopped_outcome(
        _canonical(_compound(selected)), context=intake.context, message=intake.message
    )
    item = observed(report, intake)
    with pytest.raises(RequestError):
        state.record_stopped_outcome(item, scope=intake.context.scope, boot_id=report.boot_id)
    assert state.get(item.operation_id).state == "running"
    with pytest.raises(ProviderTransportError, match="uncommitted"):
        item.committed_acknowledgement()


@pytest.mark.parametrize("outer", [{"error_code": "HFMNT007"}, {"message": "extra"}])
def test_compound_requires_unambiguous_observed_reply(historical, selected, observed, outer):
    _, state, report = historical
    _, intake, _, _ = selected
    with pytest.raises(ProviderTransportError):
        observed(report, intake, **outer)
    assert state.get(intake.message.operation_id).state == "running"


def test_replacing_a_registered_outcome_cannot_mint_absence(historical, selected, observed):
    owner, state, compound = historical
    _, intake, _, _ = selected
    ordinary = observed(compound.validation, intake)
    ordinary._outcome = compound
    with pytest.raises(ProviderTransportError):
        state.record_stopped_outcome(ordinary, scope=intake.context.scope, boot_id=compound.boot_id)
    assert not owner.query("SELECT * FROM storage_provider_realization_absences")
    assert state.get(ordinary.operation_id).state == "running"

    authenticated = observed(compound, intake)
    authenticated._outcome = compound.validation
    with pytest.raises(ProviderTransportError):
        state.record_stopped_outcome(
            authenticated, scope=intake.context.scope, boot_id=compound.boot_id
        )
    assert state.get(authenticated.operation_id).state == "running"
