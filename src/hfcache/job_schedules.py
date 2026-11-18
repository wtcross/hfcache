"""Versioned desired schedules; finite qualified firing without host effects.

INV-025/decision168: calendar intent never opens the protected transition gate.
Only the controller-owned JobState admission transaction can consume a firing.
"""

# Fixed trusted SQL only; caller values remain parameters.
# ruff: noqa: S608

import json
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from hfcache.api.auth import (
    AdminCapability,
    AuthenticationMethod,
    CredentialClass,
    Principal,
    require_admin_capability,
)
from hfcache.errors import HfcacheError, OperationError, RequestError
from hfcache.job_identity import JobCommand, principal_values
from hfcache.job_models import JobPrincipal
from hfcache.job_schedule_models import (
    MAX_SCHEDULE_VERSIONS,
    MAX_SCHEDULES,
    ImportedSchedule,
    JobSchedule,
    JobSchedulePage,
    SaveSchedule,
    ScheduleCalendar,
    ScheduledAdmission,
    ScheduleDecision,
    ScheduleDecisionPage,
    ScheduleDefinition,
)
from hfcache.job_state import _capacity, _identifier, _unsafe, job_usage_sql
from hfcache.library_state import nonsecret_guard
from hfcache.models import format_timestamp
from hfcache.read_database import Statement
from hfcache.storage_sql import has_job_storage, has_storage_provider

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.job_state import JobState
    from hfcache.read_database import SQLRow

_ROW = """v.schedule_id,v.version,v.principal_method,v.principal_class,v.principal_subject,
    (SELECT occurred_at FROM job_schedule_versions first WHERE first.schedule_id=v.schedule_id
        AND first.version=1),v.occurred_at,v.definition_json,v.import_json,v.deleted,
    p.consumed_through"""
_DECISION = """schedule_id,version,due_at,covered_from,covered_through,kind,job_id,
    intent_digest,qualification_generation"""
_ROW_CHARGE = 1024
_SAFE_INTEGER = 9007199254740991
_NOT_FOUND = 404
_PAGE_LIMIT = 100
_TURN_ADMISSIONS = 8
_LATENESS_SECONDS = 60
_TURN_RESOURCES = 16
_TURN_SECONDS = 2.0
_TICK_SECONDS = 1.0


def _json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise RequestError(code="HFAPI006", status_code=422, message="schedule clock must be aware")
    return value.astimezone(UTC)


def _conflict() -> RequestError:
    return RequestError(code="HFAPI007", status_code=409, message="Schedule revision changed")


def _unavailable() -> OperationError:
    return OperationError(
        code="HFAPI009", status_code=503, message="Schedule qualification unavailable"
    )


def _zone(calendar: ScheduleCalendar) -> ZoneInfo:
    try:
        return ZoneInfo(calendar.timezone)
    except ZoneInfoNotFoundError, ValueError:
        raise _unavailable() from None


def latest_due(
    calendar: ScheduleCalendar, consumed_through: datetime, now: datetime
) -> datetime | None:
    """Inspect at most32 local dates; gap-skip and earliest UTC fold are explicit."""
    consumed, current = _utc(consumed_through), _utc(now)
    if current <= consumed:
        return None
    zone = _zone(calendar)
    hour, minute = (int(value) for value in calendar.local_time.split(":"))
    local_day = current.astimezone(zone).date()
    candidates = []
    for offset in range(32):
        try:
            day = local_day - timedelta(days=offset)
        except OverflowError:
            break
        if calendar.cadence == "weekly" and day.isoweekday() not in calendar.weekdays:
            continue
        local = datetime(day.year, day.month, day.day, hour, minute)  # noqa: DTZ001 - deliberate wall time
        valid = set()
        for fold in (0, 1):
            try:
                utc = local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
                if utc.astimezone(zone).replace(tzinfo=None) == local:
                    valid.add(utc)
            except OverflowError:
                continue
        if valid:
            candidates.append(min(valid))
    eligible = [value for value in candidates if value <= current]
    if not eligible:
        raise _unavailable()
    latest = max(eligible)
    return latest if latest > consumed else None


@dataclass(frozen=True, slots=True)
class SchedulerQualification:
    """Trusted bootstrap proof, never accepted from a public schedule body."""

    generation: str
    execution_id: str
    bootstrap_digest: str
    transition_digest: str

    def __post_init__(self) -> None:
        for value, length in (
            (self.generation, 32),
            (self.execution_id, 32),
            (self.bootstrap_digest, 64),
            (self.transition_digest, 64),
        ):
            if len(value) != length or any(
                character not in "0123456789abcdef" for character in value
            ):
                message = "scheduler qualification requires exact protected identities"
                raise ValueError(message)


class SchedulerGate(Protocol):
    def snapshot(self) -> SchedulerQualification | None: ...


class ClosedSchedulerGate:
    def snapshot(self) -> None:
        return None


@dataclass(frozen=True, slots=True)
class ScheduleHold:
    schedule_id: str | None
    reason: str


@dataclass(frozen=True, slots=True)
class ScheduleTurn:
    examined: int = 0
    admitted: tuple[ScheduleDecision, ...] = ()
    skipped: tuple[ScheduleDecision, ...] = ()
    held: tuple[ScheduleHold, ...] = ()


def _principal(value: JobPrincipal) -> Principal:
    return Principal(
        CredentialClass(value.credential_class),
        authentication_method=AuthenticationMethod(value.authentication_method),
        subject=value.subject,
    )


class JobSchedules:
    """Borrow one SQL owner; no systemd, Hub, archive or worker process access."""

    def __init__(
        self,
        jobs: JobState,
        *,
        gate: SchedulerGate | None = None,
        authorize: Callable[[Principal, JobCommand], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.jobs, self.index = jobs, jobs.index
        # Schema is immutable while this controller owner is open. The selected
        # expression still measures current rows in every write (INV-025/026).
        with self.index.snapshot() as view:
            self._usage_sql = job_usage_sql(
                storage_owned=has_job_storage(view), provider_owned=has_storage_provider(view)
            )
        self.gate = gate or ClosedSchedulerGate()
        self.authorize = authorize or (lambda _principal, _command: False)
        self.clock = clock
        self._turn = threading.Lock()
        self._offset = 0

    def _write(self, units: tuple[Statement, ...]) -> tuple[SQLRow, ...]:
        values = [unit.parameters for unit in units]
        return self.index.submit(units, guard=lambda: nonsecret_guard(values)).result()

    @staticmethod
    def _decode(row: SQLRow) -> JobSchedule:
        try:
            return JobSchedule(
                schema_version=1,
                schedule_id=row[0],
                version=row[1],
                principal=JobPrincipal(
                    authentication_method=row[2], credential_class=row[3], subject=row[4]
                ),
                created_at=row[5],
                updated_at=row[6],
                definition=None
                if row[7] is None
                else ScheduleDefinition.model_validate_json(row[7]),
                imported=None if row[8] is None else ImportedSchedule.model_validate_json(row[8]),
                deleted=bool(row[9]),
                consumed_through=row[10],
            )
        except ValidationError, ValueError, TypeError, IndexError:
            raise _unsafe() from None

    def _get(self, schedule_id: str, version: int | None = None) -> JobSchedule:
        from hfcache.database_restore import (  # noqa: PLC0415 - existing snapshot, no nested lease
            assert_complete_restored_authority_view,
            assert_no_restore_holds_view,
        )

        schedule_id = _identifier(schedule_id)
        with self.index.snapshot() as view:
            if version is None:
                assert_complete_restored_authority_view(view)
            rows = view.query(
                "SELECT " + _ROW + " FROM job_schedule_heads h JOIN job_schedule_versions v "
                "ON v.schedule_id=h.schedule_id AND v.version="
                + ("h.current_version" if version is None else "?")
                + " JOIN job_schedule_progress p ON p.schedule_id=h.schedule_id "
                "WHERE h.schedule_id=?",
                (schedule_id,) if version is None else (version, schedule_id),
            )
            if not rows:
                assert_no_restore_holds_view(view)
        if not rows:
            raise RequestError(code="HFAPI013", status_code=404, message="Schedule not found")
        if len(rows) != 1:
            raise _unsafe()
        return self._decode(rows[0])

    def get(self, schedule_id: str) -> JobSchedule:
        return self._get(schedule_id)

    def list(self, *, include_deleted: bool = False) -> JobSchedulePage:
        from hfcache.database_restore import (  # noqa: PLC0415 - existing snapshot, no nested lease
            assert_complete_restored_authority_view,
        )

        if type(include_deleted) is not bool:
            raise RequestError(code="HFAPI006", status_code=422)
        with self.index.snapshot() as view:
            assert_complete_restored_authority_view(view)
            rows = view.query(
                "SELECT " + _ROW + " FROM job_schedule_heads h JOIN job_schedule_versions v "
                "ON v.schedule_id=h.schedule_id AND v.version=h.current_version "
                "JOIN job_schedule_progress p ON p.schedule_id=h.schedule_id "
                "WHERE (?=1 OR v.deleted=0) ORDER BY h.schedule_number LIMIT 65",
                (int(include_deleted),),
            )
        if len(rows) > MAX_SCHEDULES:
            raise _unsafe()
        return JobSchedulePage(schema_version=1, schedules=tuple(self._decode(row) for row in rows))

    def save(
        self,
        schedule_id: str,
        request: SaveSchedule,
        principal: Principal,
        *,
        now: datetime | None = None,
    ) -> JobSchedule:
        require_admin_capability(principal, AdminCapability.CONFIG_WRITE)
        try:
            request = SaveSchedule.model_validate_json(request.model_dump_json())
        except ValidationError, ValueError, TypeError, AttributeError:
            raise RequestError(code="HFAPI006", status_code=422) from None
        _zone(request.definition.calendar)
        return self._save(
            schedule_id,
            request.expected_version,
            request.definition,
            imported=None,
            deleted=False,
            principal=principal,
            now=_utc(now or datetime.now(UTC)),
        )

    def _save(  # noqa: PLR0913 - complete immutable version and CAS inputs
        self,
        schedule_id: str,
        expected: int,
        definition: ScheduleDefinition | None,
        *,
        imported: ImportedSchedule | None,
        deleted: bool,
        principal: Principal,
        now: datetime,
    ) -> JobSchedule:
        schedule_id = _identifier(schedule_id)
        if type(expected) is not int or not 0 <= expected < _SAFE_INTEGER:
            raise RequestError(code="HFAPI006", status_code=422)
        old = None
        if expected:
            old = self.get(schedule_id)
            if old.version != expected or now < old.updated_at:
                raise _conflict()
            imported = old.imported
        if imported is not None and definition is not None and definition.enabled:
            proof = self.gate.snapshot()
            if proof is None:
                raise _unavailable()
            self._qualify(proof)
        body = None if definition is None else _json(definition.model_dump(mode="json"))
        provenance = None if imported is None else _json(imported.model_dump(mode="json"))
        charge = (len(body.encode()) if body else 0) + (
            len(provenance.encode()) if provenance else 0
        )
        created = self._write(
            (
                Statement(
                    "INSERT INTO job_schedule_versions(schedule_id,version,authority_digest,"
                    "principal_method,principal_class,principal_subject,occurred_at,definition_json,"
                    "import_json,deleted) SELECT ?,?,?,?,?,?,?,?,?,? WHERE "
                    "((?=0 AND NOT EXISTS(SELECT 1 FROM job_schedule_heads WHERE schedule_id=?) "
                    "AND (SELECT count(*) FROM job_schedule_heads)<?) OR EXISTS(SELECT 1 FROM "
                    "job_schedule_heads WHERE schedule_id=? AND current_version=?)) "
                    "AND (SELECT count(*) FROM job_schedule_versions)<? AND "
                    + self._usage_sql
                    + "+?<=? RETURNING version",
                    (
                        schedule_id,
                        expected + 1,
                        self.jobs.library.bootstrap_digest,
                        *principal_values(principal),
                        format_timestamp(now),
                        body,
                        provenance,
                        int(deleted),
                        expected,
                        schedule_id,
                        MAX_SCHEDULES,
                        schedule_id,
                        expected,
                        MAX_SCHEDULE_VERSIONS,
                        charge + (3 if expected == 0 else 1) * _ROW_CHARGE,
                        self.jobs.limits.max_bytes,
                    ),
                ),
                Statement(
                    "INSERT INTO job_schedule_heads(schedule_id,current_version) "
                    "SELECT ?,1 WHERE ?=0 AND EXISTS(SELECT 1 FROM job_schedule_versions "
                    "WHERE schedule_id=? AND version=1) AND NOT EXISTS(SELECT 1 FROM "
                    "job_schedule_heads WHERE schedule_id=?)",
                    (schedule_id, expected, schedule_id, schedule_id),
                ),
                Statement(
                    "UPDATE job_schedule_heads SET current_version=? WHERE schedule_id=? "
                    "AND current_version=? AND EXISTS(SELECT 1 FROM job_schedule_versions "
                    "WHERE schedule_id=? AND version=?)",
                    (expected + 1, schedule_id, expected, schedule_id, expected + 1),
                ),
            )
        )
        if not created:
            try:
                current = self.get(schedule_id)
            except RequestError as error:
                if error.status_code != _NOT_FOUND:
                    raise
            else:
                if current.version != expected:
                    raise _conflict()
            raise _capacity()
        return self._get(schedule_id, expected + 1)

    def delete(
        self,
        schedule_id: str,
        *,
        expected_version: int,
        principal: Principal,
        now: datetime | None = None,
    ) -> JobSchedule:
        require_admin_capability(principal, AdminCapability.CONFIG_WRITE)
        old = self.get(schedule_id)
        definition = (
            None
            if old.definition is None
            else old.definition.model_copy(update={"enabled": False, "paused": True})
        )
        return self._save(
            schedule_id,
            expected_version,
            definition,
            imported=old.imported,
            deleted=True,
            principal=principal,
            now=_utc(now or datetime.now(UTC)),
        )

    def import_disabled(
        self,
        schedule_id: str,
        source: ImportedSchedule,
        principal: Principal,
        *,
        now: datetime | None = None,
    ) -> JobSchedule:
        require_admin_capability(principal, AdminCapability.CONFIG_WRITE)
        try:
            source = ImportedSchedule.model_validate_json(source.model_dump_json())
        except ValidationError, ValueError, TypeError, AttributeError:
            raise RequestError(code="HFAPI006", status_code=422) from None
        return self._save(
            schedule_id,
            0,
            None,
            imported=source,
            deleted=False,
            principal=principal,
            now=_utc(now or datetime.now(UTC)),
        )

    @staticmethod
    def _decision(row: SQLRow) -> ScheduleDecision:
        try:
            return ScheduleDecision(
                schema_version=1,
                schedule_id=row[0],
                version=row[1],
                due_at=row[2],
                covered_from=row[3],
                covered_through=row[4],
                kind=row[5],
                job_id=row[6],
                intent_digest=row[7],
                qualification_generation=row[8],
            )
        except ValidationError, ValueError, TypeError, IndexError:
            raise _unsafe() from None

    def decisions(self, schedule_id: str, *, limit: int = 100) -> ScheduleDecisionPage:
        schedule_id = _identifier(schedule_id)
        if type(limit) is not int or not 1 <= limit <= _PAGE_LIMIT:
            raise RequestError(code="HFAPI006", status_code=422)
        self.get(schedule_id)
        with self.index.snapshot() as view:
            rows = view.query(
                "SELECT " + _DECISION + " FROM job_schedule_decisions "
                "WHERE schedule_id=? ORDER BY due_at DESC LIMIT ?",
                (schedule_id, limit),
            )
        return ScheduleDecisionPage(
            schema_version=1, decisions=tuple(self._decision(row) for row in rows)
        )

    def _at(self, schedule_id: str, due: datetime) -> ScheduleDecision:
        with self.index.snapshot() as view:
            rows = view.query(
                "SELECT "
                + _DECISION
                + " FROM job_schedule_decisions WHERE schedule_id=? AND due_at=?",
                (schedule_id, format_timestamp(due)),
            )
        if len(rows) != 1:
            raise _unsafe()
        return self._decision(rows[0])

    def authorize_execution(self, job_id: str) -> bool:
        """Logical stored identity is not a current role or a protected qualification."""
        job_id = _identifier(job_id)
        try:
            with self.index.snapshot() as view:
                owners = view.query(
                    "SELECT DISTINCT v.principal_method,v.principal_class,v.principal_subject "
                    "FROM job_schedule_decisions d JOIN job_schedule_versions v "
                    "ON v.schedule_id=d.schedule_id AND v.version=d.version WHERE d.job_id=?",
                    (job_id,),
                )
                control = view.query(
                    "SELECT execution_id,current_incarnation_id,mode FROM execution_control "
                    "WHERE singleton=1"
                )
                manual = view.query(
                    "SELECT EXISTS(SELECT 1 FROM job_bindings b WHERE b.job_id=? "
                    "AND NOT EXISTS(SELECT 1 FROM job_schedule_decisions d "
                    "WHERE d.job_id=b.job_id AND d.kind='admitted' AND d.key_digest=b.key_digest))",
                    (job_id,),
                )
            if not owners or manual == ((1,),):
                return True
            proof = self.gate.snapshot()
            if (
                proof is None
                or proof.bootstrap_digest != self.jobs.library.bootstrap_digest
                or len(control) != 1
                or control[0][0] != proof.execution_id
                or control[0][1] is None
                or control[0][2] != "running"
            ):
                return False
            for owner in owners:
                identity = JobPrincipal(
                    authentication_method=owner[0], credential_class=owner[1], subject=owner[2]
                )
                if self.authorize(_principal(identity), JobCommand.SYNC) is not True:
                    return False
            return self.gate.snapshot() == proof
        except HfcacheError, OSError, ValueError, TypeError:
            return False

    def _qualify(self, proof: SchedulerQualification) -> None:
        if proof.bootstrap_digest != self.jobs.library.bootstrap_digest:
            raise _unavailable()
        rows = self._write(
            (
                Statement(
                    "UPDATE job_scheduler_qualification SET ready=1,generation=?,execution_id=?,"
                    "bootstrap_digest=?,transition_digest=? WHERE singleton=1 AND EXISTS(SELECT 1 "
                    "FROM execution_control WHERE singleton=1 AND execution_id=? AND "
                    "current_incarnation_id IS NOT NULL AND mode='running') RETURNING ready",
                    (
                        proof.generation,
                        proof.execution_id,
                        proof.bootstrap_digest,
                        proof.transition_digest,
                        proof.execution_id,
                    ),
                ),
            )
        )
        if rows != ((1,),):
            raise _unavailable()

    def _skip(
        self, schedule: JobSchedule, due: datetime, now: datetime, proof: SchedulerQualification
    ) -> None:
        self._write(
            (
                Statement(
                    "INSERT INTO job_schedule_decisions(schedule_id,version,due_at,covered_from,"
                    "covered_through,kind,qualification_generation) VALUES(?,?,?,?,?,'skipped',?)",
                    (
                        schedule.schedule_id,
                        schedule.version,
                        format_timestamp(due),
                        format_timestamp(schedule.consumed_through),
                        format_timestamp(now),
                        proof.generation,
                    ),
                ),
            )
        )

    def run(self, stop: threading.Event) -> None:
        """An explicit owned loop; no constructor or resource read starts it."""
        try:
            while not stop.is_set():
                self.run_due()
                stop.wait(_TICK_SECONDS)
        finally:
            self._write(
                (Statement("UPDATE job_scheduler_qualification SET ready=0 WHERE ready<>0"),)
            )

    def run_due(self, *, now: datetime | None = None) -> ScheduleTurn:
        current = _utc(now or datetime.now(UTC))
        if not self._turn.acquire(blocking=False):
            return ScheduleTurn(held=(ScheduleHold(None, "busy"),))
        try:
            proof = self.gate.snapshot()
            if proof is None:
                self._write(
                    (Statement("UPDATE job_scheduler_qualification SET ready=0 WHERE ready<>0"),)
                )
                return ScheduleTurn(held=(ScheduleHold(None, "transition_required"),))
            try:
                self._qualify(proof)
            except HfcacheError as error:
                return ScheduleTurn(held=(ScheduleHold(None, error.problems[0].code),))
            schedules = self.list(include_deleted=True).schedules
            admitted, skipped, held = [], [], []
            examined = 0
            deadline = self.clock() + _TURN_SECONDS
            for offset in range(min(_TURN_RESOURCES, len(schedules))):
                if self.clock() >= deadline or len(admitted) >= _TURN_ADMISSIONS:
                    break
                schedule = schedules[(self._offset + offset) % len(schedules)]
                examined += 1
                definition = schedule.definition
                if (
                    schedule.deleted
                    or definition is None
                    or not definition.enabled
                    or definition.paused
                ):
                    continue
                if current < schedule.consumed_through:
                    held.append(ScheduleHold(schedule.schedule_id, "clock_regressed"))
                    continue
                try:
                    due = latest_due(definition.calendar, schedule.consumed_through, current)
                    if due is None:
                        continue
                    principal = _principal(schedule.principal)
                    if (
                        self.gate.snapshot() != proof
                        or self.authorize(principal, JobCommand.SYNC) is not True
                    ):
                        held.append(ScheduleHold(schedule.schedule_id, "authorization"))
                        continue
                    if (
                        definition.calendar.misfire_policy == "skip"
                        and (current - due).total_seconds() > _LATENESS_SECONDS
                    ):
                        self._skip(schedule, due, current, proof)
                        skipped.append(self._at(schedule.schedule_id, due))
                        continue
                    capture = ScheduledAdmission(
                        schedule.schedule_id,
                        schedule.version,
                        due,
                        schedule.consumed_through,
                        current,
                        proof.generation,
                        proof.execution_id,
                    )
                    self.jobs.admit_scheduled(definition.request, principal, capture)
                    admitted.append(self._at(schedule.schedule_id, due))
                except HfcacheError as error:
                    held.append(ScheduleHold(schedule.schedule_id, error.problems[0].code))
            self._offset = (self._offset + examined) % max(1, len(schedules))
            return ScheduleTurn(examined, tuple(admitted), tuple(skipped), tuple(held))
        finally:
            self._turn.release()
