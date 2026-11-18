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
from hfcache.job_contract import AttemptState, ItemState
from hfcache.job_event_parser import parse_retained_event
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
from hfcache.job_recovery_models import (
    FrozenAttemptWork,
    JobAggregateAttempt,
    JobAggregateItem,
    JobAggregateOutcome,
)
from hfcache.job_result import validate_result
from hfcache.job_state import _TERMINAL, _header, _identifier, _unsafe
from hfcache.library_state import nonsecret_guard
from hfcache.models import format_timestamp, parse_timestamp
from hfcache.read_database import Statement
from hfcache.reporting import Envelope

if TYPE_CHECKING:
    from hfcache.job_state import JobState
    from hfcache.read_database import ReadSnapshot, SQLRow

_INTENT = TypeAdapter(FrozenJobIntent)
_SAFE_INTEGER = 9007199254740991
_MAX_RETAINED_EVENTS = 256
_MAX_RETAINED_BYTES = 1048576
_EVIDENCE_WIDTH = 8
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
            "SELECT CASE WHEN current_incarnation_id IS NULL THEN NULL "
            "ELSE execution_id END FROM execution_control WHERE "
            "singleton=1"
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
                    (
                        "SELECT event FROM job_events WHERE job_id=? AND sequence>? "
                        "AND sequence<=? ORDER BY sequence LIMIT ?"
                    ),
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
                ("SELECT event FROM job_events WHERE job_id=? ORDER BY sequence DESC LIMIT ?"),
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
                    event_job_id, event_sequence = parse_retained_event(body)
                    if (
                        event_job_id != job_id
                        or event_sequence != after + 1
                        or sequence != event_sequence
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
                (
                    "DELETE FROM job_events WHERE job_id=? AND sequence<=? AND "
                    "EXISTS(SELECT 1 FROM job_event_retention WHERE job_id=? AND "
                    "pruned_through=?) AND "
                )
                + proof,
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
        unproduced = header.terminal.reconciliation_digest is not None
        if (
            header.terminal.state == "cancelled"
            and header.terminal.result_digest is None
            and not attempts
            and not results
        ):
            with self.index.snapshot() as view:
                proof = view.query(
                    "SELECT 1 FROM jobs j JOIN job_action_bindings action USING(job_id) "
                    "JOIN job_events event ON event.job_id=j.job_id "
                    "AND event.sequence=j.event_sequence "
                    "WHERE j.job_id=? AND j.state='cancelled' AND j.cancellation_requested=1 "
                    "AND action.action='cancel' AND action.created_at=j.terminal_at "
                    "AND event.kind='cancellation' AND event.occurred_at=j.terminal_at "
                    "AND json_extract(event.event,'$.data.action_id')=action.action_id "
                    "AND json_extract(event.event,'$.data.state')='cancelled' "
                    "AND NOT EXISTS(SELECT 1 FROM job_attempts WHERE job_id=j.job_id) LIMIT 1",
                    (job_id,),
                )
            unproduced = bool(proof)
        if unproduced:
            if results:
                raise _unsafe()
            raise RequestError(
                code="HFAPI015",
                status_code=409,
                message=(
                    "Whole-job original result was not produced; inspect the aggregate outcome"
                ),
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

    def attempt_result(self, job_id: str, attempt_id: str) -> StoredJobResult:
        """Return one original invocation, with its frozen subset and own identity."""
        return self._attempt_result(job_id, attempt_id, allow_expired=False)

    def _attempt_result(  # noqa: PLR0912, PLR0915 - complete original proof
        # Full closed invocation proof is intentionally kept together.
        self,
        job_id: str,
        attempt_id: str,
        *,
        allow_expired: bool,
    ) -> StoredJobResult:
        from hfcache.job_outcome import _bound_report  # noqa: PLC0415 - pure original proof
        from hfcache.reporting import RunReport, VerificationReport  # noqa: PLC0415

        job_id, attempt_id = _identifier(job_id), _identifier(attempt_id)
        detail = self.jobs.get(job_id)
        if detail.job.history_expired and not allow_expired:
            raise RequestError(
                code="HFAPI025", status_code=410, message="Job result history has expired"
            )
        with self.index.snapshot() as view:
            attempts = view.query(
                (
                    "SELECT domain_run_id,config_fingerprint,attempt_number FROM job_attempts "
                    "WHERE job_id=? AND attempt_id=?"
                ),
                (job_id, attempt_id),
            )
            originals = view.query(
                ("SELECT result,digest,byte_count FROM job_attempt_results WHERE attempt_id=?"),
                (attempt_id,),
            )
            works = view.query(
                "SELECT work_json,work_digest FROM job_attempt_work WHERE attempt_id=?",
                (attempt_id,),
            )
            checkpoints = view.query(
                (
                    "SELECT "
                    "ordinal,phase,commit_sha,publication_id,manifest_digest,tran"
                    "saction_id,retained,evidence_json FROM job_attempt_checkpoin"
                    "ts WHERE attempt_id=? ORDER BY sequence,checkpoint_id"
                ),
                (attempt_id,),
            )
            messages = view.query(
                (
                    "SELECT payload_json FROM job_worker_messages WHERE "
                    "attempt_id=? AND kind='outcome'"
                ),
                (attempt_id,),
            )
        if not attempts:
            raise RequestError(
                code="HFAPI013", status_code=404, message="Job attempt was not found"
            )
        if not originals:
            raise RequestError(
                code="HFAPI015", status_code=409, message="This attempt produced no original result"
            )
        try:
            if len(attempts) != 1 or len(originals) != 1 or len(works) != 1 or len(messages) != 1:
                raise _unsafe()
            work = FrozenAttemptWork.model_validate_json(works[0][0])
            if (
                works[0][1] is not None
                and hashlib.sha256(works[0][0].encode()).hexdigest() != works[0][1]
            ):
                raise _unsafe()
            if works[0][1] is None and (
                attempts[0][2] != 1
                or work.selected_ordinals
                != (tuple(range(len(detail.items))) if detail.intent.command == "sync" else None)
            ):
                raise _unsafe()
            original = Envelope.model_validate_json(originals[0][0])
            body, digest, size = originals[0]
            if len(body.encode()) != size or hashlib.sha256(body.encode()).hexdigest() != digest:
                raise _unsafe()
            if json.loads(messages[0][0])["envelope"] != original.model_dump(mode="json"):
                raise _unsafe()
            if work.command != detail.intent.command or original.run_id != attempts[0][0]:
                raise _unsafe()
            fingerprint = materialize(detail.intent, self.jobs.library.bootstrap).fingerprint()
            if attempts[0][1] != fingerprint:
                raise _unsafe()
            states = {
                row[0]: ItemState(row[1])
                for row in checkpoints
                if row[1] in ("succeeded", "failed", "cancelled")
            }
            selected = work.selected_ordinals
            if selected is not None and (
                any(i >= len(detail.items) for i in selected)
                or any(row[0] is not None and row[0] not in selected for row in checkpoints)
            ):
                raise _unsafe()
            data = {key: value for key, value in original.data.items() if key != "report"}
            expected = (
                "verify --revision" if detail.intent.command == "verify" else detail.intent.command
            )
            if original.command != expected or parse_timestamp(
                original.started_at
            ) > parse_timestamp(original.completed_at):
                raise _unsafe()
            if data and work.command in ("sync", "verify"):
                domain = (
                    RunReport if work.command == "sync" else VerificationReport
                ).model_validate_json(json.dumps(data))
                if not _bound_report(domain, detail, original, fingerprint):
                    raise _unsafe()
                if isinstance(domain, RunReport):
                    expected_items = {
                        detail.items[i].configuration.repository.key: detail.items[i]
                        for i in selected or ()
                    }
                    if any(
                        (r.repository_type, r.repository_id) not in expected_items
                        or r.requested_revision
                        != expected_items[
                            (r.repository_type, r.repository_id)
                        ].configuration.repository.revision
                        or r.resolved_commit_sha
                        not in (
                            None,
                            expected_items[(r.repository_type, r.repository_id)].commit_sha,
                        )
                        for r in domain.repositories
                    ):
                        raise _unsafe()
            if selected is not None and any(i not in states for i in selected):
                # The authenticated original exists even when publication
                # classification stayed ambiguous. Return only that invocation;
                # its compact aggregate still exposes the unresolved items.
                return StoredJobResult(original, detail.intent.archive_id, fingerprint)
            summary = JobTerminalSummary(
                state="succeeded" if original.exit_code == 0 else "failed",
                completed_at=parse_timestamp(original.completed_at),
                domain_run_id=original.run_id,
                exit_code=original.exit_code,
                result_digest=originals[0][1],
                report=original.data.get("report"),
                transaction_ids=(),
            )
            scoped = detail.model_copy(
                update={
                    "job": detail.job.model_copy(
                        update={"state": summary.state, "terminal": summary}
                    ),
                    "items": tuple(
                        item.model_copy(update={"state": states.get(item.ordinal, item.state)})
                        for item in detail.items
                    ),
                }
            )
            envelope = validate_result(
                scoped, originals[0], fingerprint, checkpoints, selected_ordinals=selected
            )
            return StoredJobResult(envelope, detail.intent.archive_id, fingerprint)
        except ValidationError, ValueError, TypeError, IndexError, KeyError, AttributeError:
            raise _unsafe() from None

    def outcome(self, job_id: str) -> JobAggregateOutcome:  # noqa: PLR0912 - detached exact provenance union
        """Detach compact provenance; absence of original bytes never invents one."""
        job_id = _identifier(job_id)
        with self.index.snapshot() as view:
            detail_rows = self.jobs._read_detail(view, job_id)  # noqa: SLF001 - same trusted DAO owner
            sources = view.query("SELECT retry_source_job_id FROM jobs WHERE job_id=?", (job_id,))
            rows = view.query(
                (
                    "SELECT "
                    "a.attempt_id,a.attempt_number,a.execution_id,a.epoch,a.domai"
                    "n_run_id,a.config_fingerprint,a.state,w.work_json,w.work_dig"
                    "est,r.digest,r.result FROM job_attempts a JOIN job_attempt_w"
                    "ork w USING(attempt_id) LEFT JOIN job_attempt_results r USIN"
                    "G(attempt_id) WHERE a.job_id=? ORDER BY a.attempt_number"
                ),
                (job_id,),
            )
            evidence = view.query(
                (
                    "SELECT "
                    "ordinal,attempt_id,state,source,commit_sha,publication_id,ev"
                    "idence_digest,evidence_json FROM job_item_evidence WHERE job_id=? ORDER BY"
                    " ordinal"
                ),
                (job_id,),
            )
            checkpoints = view.query(
                (
                    "SELECT "
                    "p.ordinal,p.attempt_id,p.phase,p.publication_id,p.evidence_j"
                    "son FROM job_attempt_checkpoints p JOIN job_attempts a USING"
                    "(attempt_id) WHERE a.job_id=? AND p.phase IN ('succeeded','f"
                    "ailed','cancelled') ORDER BY a.attempt_number,p.sequence"
                ),
                (job_id,),
            )
            aggregate = view.query(
                ("SELECT outcome_json,digest,byte_count FROM job_aggregate_results WHERE job_id=?"),
                (job_id,),
            )
        detail = self.jobs._decode_detail(*detail_rows)  # noqa: SLF001 - decode after SQL lease release
        try:
            attempts = []
            for row in rows:
                if row[8] is not None and hashlib.sha256(row[7].encode()).hexdigest() != row[8]:
                    raise _unsafe()
                original = None if row[10] is None else Envelope.model_validate_json(row[10])
                if original is not None:
                    proved = self._attempt_result(job_id, row[0], allow_expired=True)
                    if proved.envelope != original or proved.config_fingerprint != row[5]:
                        raise _unsafe()
                if (
                    original is not None
                    and isinstance(row[10], str)
                    and (
                        hashlib.sha256(row[10].encode()).hexdigest() != row[9]
                        or original.run_id != row[4]
                    )
                ):
                    raise _unsafe()
                attempts.append(
                    JobAggregateAttempt(
                        attempt_id=row[0],
                        attempt_number=row[1],
                        execution_id=row[2],
                        epoch=row[3],
                        domain_run_id=row[4],
                        config_fingerprint=row[5],
                        state=AttemptState(row[6]),
                        work=FrozenAttemptWork.model_validate_json(row[7]),
                        original_result_digest=row[9],
                        report=None if original is None else original.data.get("report"),
                    )
                )
            for row in evidence:
                if (
                    len(row) != _EVIDENCE_WIDTH
                    or hashlib.sha256(row[7].encode()).hexdigest() != row[6]
                ):
                    raise _unsafe()
                if (
                    row[0] >= len(detail.items)
                    or row[2] != detail.items[row[0]].state.value
                    or row[4] != detail.items[row[0]].commit_sha
                ):
                    raise _unsafe()
            by_item = {
                row[0]: {
                    "attempt_id": row[1],
                    "source": row[3],
                    "publication_id": row[5],
                    "evidence_digest": row[6],
                }
                for row in evidence
            }
            for row in checkpoints:
                if row[0] not in by_item and row[2] == detail.items[row[0]].state.value:
                    by_item[row[0]] = {
                        "attempt_id": row[1],
                        "source": "original_attempt",
                        "publication_id": row[3],
                        "evidence_digest": hashlib.sha256(row[4].encode()).hexdigest(),
                    }
            items = tuple(
                JobAggregateItem(
                    ordinal=item.ordinal,
                    state=item.state,
                    commit_sha=item.commit_sha,
                    **by_item.get(
                        item.ordinal,
                        {
                            "attempt_id": None,
                            "source": "unresolved",
                            "publication_id": None,
                            "evidence_digest": None,
                        },
                    ),
                )
                for item in detail.items
            )
            produced = any(a.original_result_digest is not None for a in attempts)
            availability = "expired" if detail.job.history_expired and produced else "not_produced"
            if produced and not detail.job.history_expired:
                availability = "partial_only"
                if (
                    detail.job.terminal is not None
                    and detail.job.terminal.result_digest is not None
                ):
                    self.result(job_id)
                    availability = "whole_job"
            terminal = detail.job.terminal
            digest = None if terminal is None else terminal.reconciliation_digest
            if digest is not None:
                if terminal is None:
                    raise _unsafe()
                if (
                    len(aggregate) != 1
                    or aggregate[0][1] != digest
                    or len(aggregate[0][0].encode()) != aggregate[0][2]
                    or hashlib.sha256(aggregate[0][0].encode()).hexdigest() != digest
                ):
                    raise _unsafe()
                saved = JobAggregateOutcome.model_validate_json(aggregate[0][0])
                if (
                    saved.job_id != job_id
                    or saved.retry_of != sources[0][0]
                    or saved.command != detail.job.command
                    or saved.state != detail.job.state
                    or saved.completed_at != terminal.completed_at
                    or saved.items != items
                    or saved.attempts != tuple(attempts)
                    or saved.reconciliation_digest is not None
                    or saved.original_availability
                    != ("partial_only" if produced else "not_produced")
                ):
                    raise _unsafe()
            return JobAggregateOutcome(
                schema_version=1,
                job_id=job_id,
                retry_of=sources[0][0],
                command=detail.job.command,
                state=detail.job.state,
                completed_at=None if terminal is None else terminal.completed_at,
                original_availability=availability,
                items=items,
                attempts=tuple(attempts),
                reconciliation_digest=digest,
            )
        except ValidationError, ValueError, TypeError, IndexError, KeyError, AttributeError:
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
                if terminal.reconciliation_digest is not None:
                    self.outcome(job_id)
                else:
                    self.result(job_id)  # Preserve the whole-job original proof.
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
                    (
                        "DELETE FROM job_events WHERE job_id IN (SELECT j.job_id "
                        "FROM jobs j JOIN json_each(?) a ON "
                        "a.value->>'job_id'=j.job_id WHERE j.history_expired=1 AND "
                        "j.event_sequence IS a.value->>'sequence' AND "
                        "j.terminal_summary IS a.value->>'summary')"
                    ),
                    (captured,),
                ),
                Statement(
                    (
                        "DELETE FROM job_results WHERE job_id IN (SELECT j.job_id "
                        "FROM jobs j JOIN json_each(?) a ON "
                        "a.value->>'job_id'=j.job_id WHERE j.history_expired=1 AND "
                        "j.event_sequence IS a.value->>'sequence' AND "
                        "j.terminal_summary IS a.value->>'summary')"
                    ),
                    (captured,),
                ),
            )
        )
        return len(rows)
