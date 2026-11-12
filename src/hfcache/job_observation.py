"""Coherent detached job snapshots and bounded retained replay (INV-025).

Read leases contain scalar queries only. Typed decoding, privacy checks and
response encoding happen after release; no stream can retain a SQL transaction.
"""

# Fixed controller SQL; all external values remain parameters.
# ruff: noqa: S608

import hashlib
import json
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from pydantic import TypeAdapter, ValidationError

from hfcache.errors import OperationError, RequestError
from hfcache.job_contract import ItemState
from hfcache.job_execution import materialize
from hfcache.job_identity import specification_digest
from hfcache.job_measurements import JobMeasurement
from hfcache.job_models import (
    MAX_JOB_EVENTS_PAGE,
    FrozenJobIntent,
    JobDetail,
    JobEvent,
    JobHistory,
    JobItem,
    JobTerminalSummary,
)
from hfcache.job_observation_models import (
    JobAttemptObservation,
    JobEventPage,
    JobObservedItem,
    JobProgressSnapshot,
)
from hfcache.job_result import validate_result
from hfcache.job_state import _TERMINAL, _header, _identifier, _unsafe
from hfcache.library_state import nonsecret_guard
from hfcache.models import format_timestamp
from hfcache.read_database import Statement
from hfcache.reporting import Envelope

if TYPE_CHECKING:
    from hfcache.job_state import JobState
    from hfcache.read_database import ReadSnapshot, SQLRow

_INTENT = TypeAdapter(FrozenJobIntent)
_SAFE_INTEGER = 9007199254740991
_MAX_RETAINED_EVENTS = 256
_MAX_RETAINED_BYTES = 1048576
_ATTEMPT = """attempt_id,execution_id,epoch,command,domain_run_id,config_fingerprint,
    state,last_sequence,heartbeat_at,lease_deadline"""
_ITEMS = """SELECT i.ordinal,r.repository_type,r.repository_id,i.configuration_version,
    i.state,i.commit_sha,i.desired_revision FROM job_items i
    JOIN repositories r USING(repository_key)
    WHERE i.job_id=? ORDER BY i.ordinal"""


@dataclass(frozen=True, slots=True)
class StoredJobResult:
    envelope: Envelope
    archive_id: str
    config_fingerprint: str


class JobObservations:
    """Borrow the single owner; observations never acquire execution authority."""

    def __init__(self, jobs: JobState) -> None:
        self.jobs, self.index = jobs, jobs.index

    def _position(self, view: ReadSnapshot, job_id: str) -> tuple[SQLRow, int, str | None]:
        header = self.jobs._job_row(view, job_id)  # noqa: SLF001 - same trusted DAO owner
        floor = view.query(
            "SELECT pruned_through FROM job_event_retention WHERE job_id=?", (job_id,)
        )
        epoch = view.query(
            "SELECT CASE WHEN current_incarnation_id IS NULL THEN NULL ELSE execution_id END "
            "FROM execution_control WHERE singleton=1"
        )
        if len(floor) != 1 or len(epoch) != 1:
            raise _unsafe()
        return header, floor[0][0], epoch[0][0]

    def _write(self, units: tuple[Statement, ...]) -> tuple[SQLRow, ...]:
        values = [unit.parameters for unit in units]
        return self.index.submit(units, guard=lambda: nonsecret_guard(values)).result()

    def snapshot(self, job_id: str) -> JobProgressSnapshot:
        job_id = _identifier(job_id)
        with self.index.snapshot() as view:
            header, floor, epoch = self._position(view, job_id)
            items = view.query(_ITEMS, (job_id,))
            attempts = view.query(
                "SELECT "
                + _ATTEMPT
                + " FROM job_attempts WHERE job_id=? ORDER BY epoch DESC LIMIT 1",
                (job_id,),
            )
            measurements = (
                view.query(
                    "SELECT item_ordinal,metric,value,total FROM job_progress_current "
                    "WHERE attempt_id=? ORDER BY scope_key,metric",
                    (attempts[0][0],),
                )
                if attempts
                else ()
            )
        try:
            attempt = None
            if attempts:
                row = attempts[0]
                attempt = JobAttemptObservation(
                    attempt_id=row[0],
                    execution_id=row[1],
                    epoch=row[2],
                    worker_role="verifier" if row[3] == "verify" else "writer",
                    domain_run_id=row[4],
                    config_fingerprint=row[5],
                    state=row[6],
                    last_sequence=row[7],
                    heartbeat_at=row[8],
                    lease_deadline=row[9],
                )
            return JobProgressSnapshot(
                schema_version=1,
                archive_id=self.jobs.library.bootstrap.storage.archive_id,
                execution_id=epoch,
                observed_at=datetime.now(UTC),
                job=_header(header),
                items=tuple(
                    JobObservedItem(
                        ordinal=row[0],
                        repository_type=row[1],
                        repository_id=row[2],
                        configuration_version=row[3],
                        state=ItemState(row[4]),
                        commit_sha=row[5],
                    )
                    for row in items
                ),
                attempt=attempt,
                measurements=tuple(
                    JobMeasurement(
                        item_ordinal=row[0],
                        metric=row[1],
                        value=row[2],
                        total=row[3],
                    )
                    for row in measurements
                ),
                pruned_through=floor,
            )
        except ValidationError, ValueError, TypeError, IndexError:
            raise _unsafe() from None

    def events(
        self, job_id: str, *, after: int = 0, limit: int = 100, epoch: str | None = None
    ) -> JobEventPage:
        job_id = _identifier(job_id)
        if (
            type(after) is not int
            or not 0 <= after <= _SAFE_INTEGER
            or type(limit) is not int
            or not 1 <= limit <= MAX_JOB_EVENTS_PAGE
        ):
            raise RequestError(code="HFAPI006", status_code=422)
        if epoch is not None and epoch != "unclaimed":
            _identifier(epoch)
        expected_epoch = None if epoch == "unclaimed" else epoch
        with self.index.snapshot() as view:
            raw, floor, current_epoch = self._position(view, job_id)
            latest, expired = raw[10], bool(raw[11])
            epoch_changed = epoch is not None and expected_epoch != current_epoch
            if not epoch_changed and after > latest:
                raise RequestError(code="HFAPI006", status_code=422)
            resync = (
                "epoch_changed"
                if epoch_changed
                else "history_expired"
                if expired
                else "retention_gap"
                if after < floor
                else None
            )
            rows = (
                ()
                if resync is not None
                else view.query(
                    "SELECT event FROM job_events WHERE job_id=? AND sequence>? AND sequence<=? "
                    "ORDER BY sequence LIMIT ?",
                    (job_id, after, latest, limit),
                )
            )
        try:
            _header(raw)
            values = tuple(JobEvent.model_validate_json(row[0]) for row in rows)

            def page(selected: tuple[JobEvent, ...]) -> JobEventPage:
                return JobEventPage(
                    schema_version=1,
                    job_id=job_id,
                    execution_id=current_epoch,
                    after=after,
                    pruned_through=floor,
                    latest_sequence=latest,
                    history_expired=expired,
                    events=selected,
                    next_after=selected[-1].sequence
                    if selected and selected[-1].sequence < latest
                    else None,
                    resync=resync,
                )

            if not values:
                return page(())
            selected: tuple[JobEvent, ...] = ()
            accepted = None
            for value in values:
                candidate = page((*selected, value))
                if len(candidate.model_dump_json().encode()) > 256 * 1024:
                    break
                selected, accepted = (*selected, value), candidate
            if accepted is None:
                raise OperationError(
                    code="HFAPI005",
                    status_code=503,
                    message="Job event exceeds the observation page budget",
                )
        except ValidationError, ValueError, TypeError, IndexError:
            raise _unsafe() from None
        return accepted

    def history(self, job_id: str) -> JobHistory:
        """Compatibility history remains bounded; replay uses explicit pages."""
        job_id = _identifier(job_id)
        with self.index.snapshot() as view:
            raw, _floor, _epoch = self._position(view, job_id)
            rows = view.query(
                "SELECT event FROM job_events WHERE job_id=? ORDER BY sequence DESC LIMIT ?",
                (job_id, MAX_JOB_EVENTS_PAGE),
            )
        try:
            header = _header(raw)
            return JobHistory(
                job_id=job_id,
                events=tuple(JobEvent.model_validate_json(row[0]) for row in reversed(rows)),
                expired=header.history_expired,
                summary=header.terminal,
            )
        except ValidationError, ValueError, TypeError:
            raise _unsafe() from None

    def _retained(self, job_id: str) -> tuple[SQLRow, int, list[tuple[int, str]], int]:
        with self.index.snapshot() as view:
            raw, floor, _epoch = self._position(view, job_id)
        header = _header(raw)
        if floor > header.event_sequence or (
            header.history_expired and floor != header.event_sequence
        ):
            raise _unsafe()
        high = raw[10]
        found: deque[tuple[int, str]] = deque()
        retained_bytes, validated_cutoff = 0, floor
        after = floor
        while after < high:
            with self.index.snapshot() as view:
                rows = view.query(
                    "SELECT sequence,event FROM job_events WHERE job_id=? AND sequence>? "
                    "AND sequence<=? ORDER BY sequence LIMIT ?",
                    (job_id, after, high, MAX_JOB_EVENTS_PAGE),
                )
            if not rows:
                raise _unsafe()
            for sequence, body in rows:
                try:
                    event = JobEvent.model_validate_json(body)
                    if (
                        event.job_id != job_id
                        or event.sequence != after + 1
                        or sequence != event.sequence
                    ):
                        raise _unsafe()
                except ValidationError, ValueError, TypeError:
                    raise _unsafe() from None
                found.append((sequence, body))
                retained_bytes += len(body.encode())
                while len(found) > _MAX_RETAINED_EVENTS or retained_bytes > _MAX_RETAINED_BYTES:
                    validated_cutoff, removed = found.popleft()
                    retained_bytes -= len(removed.encode())
                after = sequence
        return raw, floor, list(found), validated_cutoff

    @staticmethod
    def _cutoff(rows: list[tuple[int, str]], keep_count: int, keep_bytes: int) -> int:
        retained: deque[tuple[int, int]] = deque()
        size, cutoff = 0, 0
        for sequence, body in rows:
            charge = len(body.encode())
            retained.append((sequence, charge))
            size += charge
            while len(retained) > keep_count or size > keep_bytes:
                cutoff, charge = retained.popleft()
                size -= charge
        if rows and not retained:
            raise OperationError(
                code="HFAPI005",
                status_code=503,
                message="Latest event exceeds the retained observation budget",
            )
        return cutoff

    def retention_units(self, event: str) -> tuple[Statement, ...]:
        """Validate the prefix before a pending lifecycle/progress commit."""
        value = JobEvent.model_validate_json(event)
        raw, floor, rows, validated_cutoff = self._retained(value.job_id)
        if value.sequence <= raw[10]:
            return ()  # A racing guarded unit may already have lost its append.
        if value.sequence != raw[10] + 1:
            raise _unsafe()
        rows.append((value.sequence, event))
        cutoff = max(validated_cutoff, self._cutoff(rows, 256, 1048576))
        if cutoff <= floor:
            return ()
        proof = "EXISTS(SELECT 1 FROM job_events WHERE job_id=? AND sequence=? AND event=?)"
        parameters = (value.job_id, value.sequence, event)
        return (
            Statement(
                "UPDATE job_event_retention SET pruned_through=? WHERE job_id=? "
                "AND pruned_through=? AND " + proof,
                (cutoff, value.job_id, floor, *parameters),
            ),
            Statement(
                "DELETE FROM job_events WHERE job_id=? AND sequence<=? "
                "AND EXISTS(SELECT 1 FROM job_event_retention WHERE job_id=? AND pruned_through=?) "
                "AND " + proof,
                (value.job_id, cutoff, value.job_id, cutoff, *parameters),
            ),
        )

    def prune(self, job_id: str, keep_count: int = 256, keep_bytes: int = 1048576) -> int:
        job_id = _identifier(job_id)
        if (
            type(keep_count) is not int
            or not 1 <= keep_count <= _MAX_RETAINED_EVENTS
            or type(keep_bytes) is not int
            or not 1 <= keep_bytes <= _MAX_RETAINED_BYTES
        ):
            raise RequestError(code="HFAPI006", status_code=422)
        raw, floor, rows, validated_cutoff = self._retained(job_id)
        cutoff = max(validated_cutoff, self._cutoff(rows, keep_count, keep_bytes))
        if cutoff <= floor:
            return 0
        result = self._write(
            (
                Statement(
                    "UPDATE job_event_retention SET pruned_through=? WHERE job_id=? "
                    "AND pruned_through=? AND EXISTS(SELECT 1 FROM jobs WHERE "
                    "job_id=? AND event_sequence=?)",
                    (cutoff, job_id, floor, job_id, raw[10]),
                ),
                Statement(
                    "DELETE FROM job_events WHERE job_id=? AND sequence<=? "
                    "AND EXISTS(SELECT 1 FROM job_event_retention WHERE job_id=? AND "
                    "pruned_through=?)",
                    (job_id, cutoff, job_id, cutoff),
                ),
                Statement("SELECT changes()"),
            )
        )
        return result[-1][0]

    def result(self, job_id: str) -> StoredJobResult:
        job_id = _identifier(job_id)
        with self.index.snapshot() as view:
            raw, _floor, _epoch = self._position(view, job_id)
            specs = view.query(
                "SELECT schema_version,command,intent_digest,specification "
                "FROM job_specifications WHERE job_id=?",
                (job_id,),
            )
            items = view.query(_ITEMS, (job_id,))
            results = view.query(
                "SELECT result,digest,byte_count FROM job_results WHERE job_id=?", (job_id,)
            )
            attempts = view.query(
                "SELECT attempt_id,domain_run_id,config_fingerprint FROM job_attempts "
                "WHERE job_id=? ORDER BY epoch DESC LIMIT 1",
                (job_id,),
            )
            checkpoints = (
                ()
                if not attempts
                else view.query(
                    "SELECT ordinal,phase,commit_sha,publication_id,manifest_digest,"
                    "transaction_id,retained,evidence_json "
                    "FROM job_attempt_checkpoints WHERE attempt_id=? ORDER BY "
                    "sequence,checkpoint_id",
                    (attempts[0][0],),
                )
            )
            original = (
                ()
                if not attempts
                else view.query(
                    "SELECT result,digest,byte_count,domain_run_id,exit_code FROM "
                    "job_attempt_results "
                    "WHERE attempt_id=?",
                    (attempts[0][0],),
                )
            )
            transactions = (
                ()
                if not attempts
                else view.query(
                    "SELECT transaction_id FROM job_attempt_transactions WHERE "
                    "attempt_id=? ORDER BY transaction_id",
                    (attempts[0][0],),
                )
            )
        header = _header(raw)
        if header.history_expired:
            raise RequestError(
                code="HFAPI025", status_code=410, message="Job result history has expired"
            )
        if header.terminal is None:
            raise RequestError(
                code="HFAPI015", status_code=409, message="Job result is not terminal"
            )
        try:
            if len(specs) != 1 or len(results) != 1 or len(attempts) != 1 or len(original) != 1:
                raise _unsafe()
            if (
                original[0][:3] != results[0]
                or original[0][3:] != (header.terminal.domain_run_id, header.terminal.exit_code)
                or tuple(row[0] for row in transactions) != header.terminal.transaction_ids
            ):
                raise _unsafe()
            intent = _INTENT.validate_json(specs[0][3])
            if (
                specs[0][:3] != (1, header.command.value, header.intent_digest)
                or specification_digest(intent.model_dump(mode="json")) != header.intent_digest
                or intent.archive_id != self.jobs.library.bootstrap.storage.archive_id
                or intent.authority_digest != self.jobs.library.bootstrap_digest
            ):
                raise _unsafe()
            detail = JobDetail(
                job=header,
                intent=intent,
                items=tuple(
                    JobItem(
                        ordinal=row[0],
                        configuration=intent.entries[row[0]],
                        state=ItemState(row[4]),
                        commit_sha=row[5],
                    )
                    for row in items
                ),
            )
            if any(
                (
                    row[1:4]
                    != (*intent.entries[row[0]].repository.key, intent.entries[row[0]].version)
                    or row[6] != intent.entries[row[0]].repository.revision
                )
                for row in items
            ):
                raise _unsafe()
            fingerprint = materialize(intent, self.jobs.library.bootstrap).fingerprint()
            if attempts[0][1:] != (header.terminal.domain_run_id, fingerprint):
                raise _unsafe()
            envelope = validate_result(detail, results[0], fingerprint, checkpoints)
            return StoredJobResult(envelope, intent.archive_id, fingerprint)
        except ValidationError, ValueError, TypeError, IndexError, AttributeError:
            raise _unsafe() from None

    def _approve_expiration(self, job_id: str) -> dict[str, str | int] | None:
        raw, floor, _events, _cutoff = self._retained(job_id)
        header = _header(raw)
        if header.history_expired:
            return None
        # get validates the original immutable specification and its digest;
        # retention cannot infer intent from a legacy route or terminal label.
        detail = self.jobs.get(job_id)
        with self.index.snapshot() as view:
            summaries = view.query("SELECT terminal_summary FROM jobs WHERE job_id=?", (job_id,))
            results = view.query(
                "SELECT result,digest,byte_count FROM job_results WHERE job_id=?", (job_id,)
            )
            attempts = view.query("SELECT attempt_id FROM job_attempts WHERE job_id=?", (job_id,))
        terminal = header.terminal
        try:
            summary = summaries[0][0]
            if (
                terminal is None
                or detail.job.terminal != terminal
                or JobTerminalSummary.model_validate_json(summary) != terminal
            ):
                raise _unsafe()
            if attempts:
                self.result(job_id)  # Current attempts require the complete native original proof.
            elif terminal.result_digest is None:
                if terminal.state != "cancelled" or results:
                    raise _unsafe()
            else:
                # Schema6 could retain a known original Envelope before claimed
                # attempts existed. Preserve its original retention predicate;
                # it supplies no worker proof and public result() still refuses.
                if len(results) != 1:
                    raise _unsafe()
                body, digest, size = results[0]
                encoded = body.encode("utf-8")
                original = Envelope.model_validate_json(body)
                if (
                    size != len(encoded)
                    or hashlib.sha256(encoded).hexdigest() != digest
                    or digest != terminal.result_digest
                    or original.run_id != terminal.domain_run_id
                    or original.exit_code != terminal.exit_code
                ):
                    raise _unsafe()
        except ValidationError, ValueError, TypeError, AttributeError, IndexError:
            raise _unsafe() from None
        return {
            "job_id": job_id,
            "sequence": header.event_sequence,
            "floor": floor,
            "summary": summary,
        }

    def expire_history(self, now: datetime | None = None) -> int:
        cutoff = format_timestamp(
            (now or datetime.now(UTC)) - timedelta(days=self.jobs.limits.history_days)
        )
        with self.index.snapshot() as view:
            candidates = view.query(
                f"SELECT job_id FROM jobs WHERE state IN {_TERMINAL} "
                "AND terminal_at<? AND history_expired=0 ORDER BY job_number LIMIT 100",
                (cutoff,),
            )
        # Validate the complete eligible batch before the first mutation. One
        # unknown/corrupt member preserves every candidate's original evidence.
        approved = []
        for (job_id,) in candidates:
            if (value := self._approve_expiration(job_id)) is not None:
                approved.append(value)
        if not approved:
            return 0
        captured = json.dumps(approved, ensure_ascii=True, separators=(",", ":"))
        # A row changed by this same statement remains eligible through its
        # identical expired form, so the all-member guard cannot split a batch.
        unchanged = f"""NOT EXISTS(SELECT 1 FROM json_each(?) a
            LEFT JOIN jobs j ON j.job_id=a.value->>'job_id'
            LEFT JOIN job_event_retention r ON r.job_id=j.job_id
            WHERE j.job_id IS NULL OR j.state NOT IN {_TERMINAL}
                OR j.terminal_at>=? OR j.event_sequence IS NOT a.value->>'sequence'
                OR j.terminal_summary IS NOT a.value->>'summary'
                OR NOT ((j.history_expired=0 AND r.pruned_through IS a.value->>'floor')
                    OR (j.history_expired=1 AND r.pruned_through IS a.value->>'sequence')))"""
        rows = self._write(
            (
                Statement(
                    "UPDATE jobs SET history_expired=1 WHERE history_expired=0 "
                    "AND job_id IN (SELECT value->>'job_id' FROM json_each(?)) AND "
                    + unchanged
                    + " RETURNING job_id",
                    (captured, captured, cutoff),
                ),
                Statement(
                    "DELETE FROM job_events WHERE job_id IN (SELECT j.job_id FROM jobs j "
                    "JOIN json_each(?) a ON a.value->>'job_id'=j.job_id WHERE j.history_expired=1 "
                    "AND j.event_sequence IS a.value->>'sequence' "
                    "AND j.terminal_summary IS a.value->>'summary')",
                    (captured,),
                ),
                Statement(
                    "DELETE FROM job_results WHERE job_id IN (SELECT j.job_id FROM jobs j "
                    "JOIN json_each(?) a ON a.value->>'job_id'=j.job_id WHERE j.history_expired=1 "
                    "AND j.event_sequence IS a.value->>'sequence' "
                    "AND j.terminal_summary IS a.value->>'summary')",
                    (captured,),
                ),
            )
        )
        return len(rows)
