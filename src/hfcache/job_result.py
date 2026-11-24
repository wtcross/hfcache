"""Validate retained original results without rerunning execution (INV-025).

Terminal item states are observations, not input to preterminal classification.
No SQL, artifact, credential or Hub capability enters this validation boundary.
"""

import hashlib
import json
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from hfcache.job_outcome import OutcomeCheckpoint, _bound_report, _verify_scope
from hfcache.models import ArchivePath, parse_timestamp
from hfcache.reporting import Envelope, RunReport, VerificationReport
from hfcache.wire_models import PlannedRepositoryPayload, PlanPayload

if TYPE_CHECKING:
    from hfcache.job_models import StoredJobDetail
    from hfcache.read_database import SQLRow
    from hfcache.reporting import RepositoryRunResult

_SUCCESS = frozenset(
    {"published", "completed_with_warnings", "skipped", "ref_moved_to_retained_revision"}
)


def validate_result(  # noqa: PLR0912, PLR0915 - closed persisted command evidence
    detail: StoredJobDetail,
    stored: SQLRow,
    fingerprint: str,
    checkpoints: tuple[SQLRow, ...],
    *,
    selected_ordinals: tuple[int, ...] | None = None,
) -> Envelope:
    """Check bytes, invocation and exact closed scope against committed evidence."""
    message = "retained result differs from its immutable invocation"
    terminal = detail.job.terminal
    if terminal is None:
        raise ValueError(message)
    body, digest, size = stored
    if (
        len(body.encode()) != size
        or hashlib.sha256(body.encode()).hexdigest() != digest
        or digest != terminal.result_digest
    ):
        raise ValueError(message)
    envelope = Envelope.model_validate_json(body)
    expected_command = (
        "verify --revision" if detail.intent.command == "verify" else detail.intent.command
    )
    if (
        envelope.run_id != terminal.domain_run_id
        or envelope.command != expected_command
        or envelope.exit_code != terminal.exit_code
        or parse_timestamp(envelope.completed_at) != terminal.completed_at
        or parse_timestamp(envelope.started_at) > terminal.completed_at
        or (envelope.exit_code == 0 and envelope.errors)
    ):
        raise ValueError(message)
    report = envelope.data.get("report")
    if report is not None:
        report = TypeAdapter(ArchivePath).validate_json(json.dumps(report))
    if report != terminal.report:
        raise ValueError(message)
    data = {key: value for key, value in envelope.data.items() if key != "report"}
    proof = tuple(
        OutcomeCheckpoint(
            ordinal=row[0],
            phase=row[1],
            commit_sha=row[2],
            publication_id=row[3],
            manifest_digest=row[4],
            transaction_id=row[5],
            retained=bool(row[6]),
            evidence=json.loads(row[7]),
        )
        for row in checkpoints
    )
    items = (
        detail.items
        if selected_ordinals is None
        else tuple(detail.items[ordinal] for ordinal in selected_ordinals)
    )
    if selected_ordinals is not None and (
        not selected_ordinals
        or selected_ordinals != tuple(sorted(set(selected_ordinals)))
        or any(
            value.ordinal is not None and value.ordinal not in selected_ordinals for value in proof
        )
    ):
        raise ValueError(message)
    if not data and envelope.exit_code != 0:
        if any(item.state.value != "failed" for item in items) or any(
            item.phase not in {"failed"} for item in proof
        ):
            raise ValueError(message)
        return envelope
    if detail.intent.command == "verify":
        verification = VerificationReport.model_validate_json(json.dumps(data))
        if (
            report is None
            or not _bound_report(verification, detail, envelope, fingerprint)
            or not _verify_scope(detail, verification, proof)
        ):
            raise ValueError(message)
    elif detail.intent.command == "sync":
        run = RunReport.model_validate_json(json.dumps(data))
        if report is None or not _bound_report(run, detail, envelope, fingerprint):
            raise ValueError(message)
        actual: dict[tuple[str, str], RepositoryRunResult] = {
            (row.repository_type, row.repository_id): row for row in run.repositories
        }
        expected = {item.configuration.repository.key for item in items}
        if set(actual) - expected:
            raise ValueError(message)
        for item in items:
            row = actual.get(item.configuration.repository.key)
            if row is None:
                if envelope.exit_code == 0 or item.state.value != "failed":
                    raise ValueError(message)
                continue
            if row.requested_revision != item.configuration.repository.revision:
                raise ValueError(message)
            if item.state.value == "succeeded":
                if (
                    row.status not in _SUCCESS
                    or row.errors
                    or row.resolved_commit_sha != item.commit_sha
                    or row.publication_id is None
                    or not any(
                        value.ordinal == item.ordinal
                        and value.phase == "succeeded"
                        and value.commit_sha == item.commit_sha
                        and value.publication_id == row.publication_id
                        for value in proof
                    )
                ):
                    raise ValueError(message)
            elif (
                item.state.value != "failed"
                or row.status != "failed"
                or not row.errors
                or envelope.exit_code == 0
                or row.publication_id is not None
                or row.resolved_commit_sha not in {None, item.commit_sha}
            ):
                raise ValueError(message)
    else:
        plan = PlanPayload.model_validate_json(json.dumps(data))
        planned: dict[tuple[str, str], PlannedRepositoryPayload] = {
            (row.repository_type, row.repository_id): row for row in plan.repositories
        }
        expected = {entry.repository.key: entry.repository for entry in detail.intent.entries}
        if (
            set(planned) != set(expected)
            or len(planned) != len(plan.repositories)
            or any(
                not planned[key].enabled or planned[key].requested_revision != value.revision
                for key, value in expected.items()
            )
        ):
            raise ValueError(message)
    return envelope
