"""Fixed SQL fragments for trusted, data-only admission captures (INV-025)."""

# Only module constants form SQL. All identity, time and intent values are bound.
# ruff: noqa: S608

from typing import TYPE_CHECKING

from hfcache.job_identity import principal_values
from hfcache.models import format_timestamp
from hfcache.read_database import Statement

if TYPE_CHECKING:
    from hfcache.api.auth import Principal
    from hfcache.job_admission import RetryAdmission
    from hfcache.job_schedule_models import ScheduledAdmission

_RETRY_CAPTURE = """EXISTS(SELECT 1 FROM configuration_owner WHERE singleton=1
        AND bootstrap_digest=?)
    AND EXISTS(SELECT 1 FROM targets WHERE target_id='default' AND archive_id=? AND enabled=1)
    AND EXISTS(SELECT 1 FROM jobs source JOIN job_specifications s USING(job_id)
        WHERE source.job_id=? AND source.state='failed' AND source.command='sync'
            AND source.admission_sealed=1 AND source.intent_digest=?
            AND s.intent_digest=source.intent_digest AND s.specification=?)
    AND NOT EXISTS(SELECT 1 FROM job_action_bindings WHERE principal_method=?
        AND principal_class=? AND principal_subject=? AND action='retry' AND key_digest=?)"""


def retry_capture(
    capture: RetryAdmission,
    principal: Principal,
    authority_digest: str,
    archive_id: str,
    *,
    negotiated: bool = False,
) -> tuple[str, tuple[str | int, ...]]:
    # The parent is already frozen. The compatibility projection enables only
    # the original, so schema19 checks a negotiated parent's authoritative head.
    sql = _RETRY_CAPTURE
    if negotiated:
        sql = sql.replace(
            "SELECT 1 FROM targets WHERE target_id='default' AND archive_id=? AND enabled=1",
            "SELECT 1 FROM storage_targets t JOIN storage_target_heads h USING(target_id) "
            "WHERE t.archive_id=? AND h.desired_state='enabled'",
        )
    return sql, (
        authority_digest,
        archive_id,
        capture.source_job_id,
        capture.source_intent_digest,
        capture.source_specification,
        *principal_values(principal),
        capture.action_key_digest,
    )


def retry_source_units(
    capture: RetryAdmission, job_id: str, timestamp: str
) -> tuple[Statement, ...]:
    """Create native source proofs before the corresponding seeded job items."""
    new_job = "EXISTS(SELECT 1 FROM jobs WHERE job_id=? AND admission_sealed=0)"
    return (
        Statement(
            "INSERT INTO job_retry_sources(job_id,source_job_id,source_intent_digest,created_at) "
            "SELECT ?,?,?,? WHERE " + new_job,
            (job_id, capture.source_job_id, capture.source_intent_digest, timestamp, job_id),
        ),
        *(
            Statement(
                "INSERT INTO job_retry_items(job_id,ordinal,source_job_id,source_ordinal,"
                "commit_sha,"
                "repository_key,configuration_version) SELECT ?,?,?,?,?,?,? WHERE " + new_job,
                (
                    job_id,
                    ordinal,
                    capture.source_job_id,
                    item.source_ordinal,
                    item.commit_sha,
                    item.repository_key,
                    item.configuration_version,
                    job_id,
                ),
            )
            for ordinal, item in enumerate(capture.items)
        ),
    )


def retry_action_units(
    capture: RetryAdmission, principal: Principal, job_id: str, timestamp: str, digest: str
) -> tuple[Statement, ...]:
    owner = principal_values(principal)
    binding = (
        "b.namespace='jobs-v1' AND b.principal_method=? AND b.principal_class=? "
        "AND b.principal_subject=? AND b.key_digest=?"
    )
    return (
        Statement(
            "INSERT INTO job_action_bindings(action_id,principal_method,principal_class,"
            "principal_subject,action,key_digest,request_digest,job_id,result_job_id,created_at) "
            "SELECT ?,?,?,?,'retry',?,?,?,?,? WHERE EXISTS(SELECT 1 FROM jobs WHERE job_id=? "
            "AND admission_sealed=0)",
            (
                capture.action_id,
                *owner,
                capture.action_key_digest,
                capture.action_request_digest,
                capture.source_job_id,
                job_id,
                timestamp,
                job_id,
            ),
        ),
        Statement(
            "SELECT 'retried',a.result_job_id FROM job_action_bindings a WHERE "
            "a.principal_method=? AND a.principal_class=? AND a.principal_subject=? "
            "AND a.action='retry' AND a.key_digest=? AND a.request_digest=? AND a.job_id=? "
            "UNION ALL SELECT 'not_retried',NULL WHERE NOT EXISTS("
            "SELECT 1 FROM job_bindings b WHERE " + binding + ")",
            (
                *owner,
                capture.action_key_digest,
                capture.action_request_digest,
                capture.source_job_id,
                *owner,
                digest,
            ),
            require_rows=True,
        ),
    )


def schedule_capture(
    capture: ScheduledAdmission, principal: Principal
) -> tuple[str, tuple[str | int, ...]]:
    # The schema owner provides one exact native predicate; no request supplies SQL.
    from hfcache.job_schedule_schema import SCHEDULE_CAPTURE  # noqa: PLC0415

    due = format_timestamp(capture.due_at)
    return SCHEDULE_CAPTURE, (
        capture.schedule_id,
        capture.version,
        format_timestamp(capture.expected_consumed_through),
        capture.qualification_generation,
        capture.execution_id,
        due,
        format_timestamp(capture.consume_through),
        due,
        *principal_values(principal),
        due,
    )


def scheduled_decision_units(  # noqa: PLR0913 - exact frozen admission/decision bindings
    capture: ScheduledAdmission,
    principal: Principal,
    *,
    key_digest: str,
    request_digest: str,
    intent_digest: str,
    specification: str,
) -> tuple[Statement, ...]:
    """Bind the actual sealed/coalesced job and require its due link before COMMIT."""
    predicate, captured = schedule_capture(capture, principal)
    owner = principal_values(principal)
    due = format_timestamp(capture.due_at)
    covered_from = format_timestamp(capture.expected_consumed_through)
    through = format_timestamp(capture.consume_through)
    binding = (
        "b.namespace='jobs-v1' AND b.principal_method=? AND b.principal_class=? "
        "AND b.principal_subject=? AND b.key_digest=? AND b.request_digest=?"
    )
    return (
        Statement(
            "INSERT INTO job_schedule_decisions(schedule_id,version,due_at,covered_from,"
            "covered_through,kind,job_id,key_digest,intent_digest,qualification_generation) "
            "SELECT ?,?,?,?,?,'admitted',b.job_id,?,?,? FROM job_bindings b "
            "JOIN jobs j USING(job_id) JOIN job_specifications s USING(job_id) WHERE "
            + binding
            + " AND j.admission_sealed=1 AND j.state='queued' AND j.intent_digest=? "
            "AND s.intent_digest=? AND s.specification=? AND " + predicate,
            (
                capture.schedule_id,
                capture.version,
                due,
                covered_from,
                through,
                key_digest,
                intent_digest,
                capture.qualification_generation,
                *owner,
                key_digest,
                request_digest,
                intent_digest,
                intent_digest,
                specification,
                *captured,
            ),
        ),
        Statement(
            "SELECT 'scheduled',d.job_id FROM job_schedule_decisions d "
            "JOIN job_schedule_progress p USING(schedule_id) WHERE d.schedule_id=? "
            "AND d.version=? AND d.due_at=? AND d.covered_from=? AND d.covered_through=? "
            "AND d.kind='admitted' AND d.key_digest=? AND d.intent_digest=? "
            "AND d.qualification_generation=? AND p.consumed_through>=? "
            "UNION ALL SELECT 'not_scheduled',NULL WHERE NOT EXISTS("
            "SELECT 1 FROM job_bindings b WHERE " + binding + ")",
            (
                capture.schedule_id,
                capture.version,
                due,
                covered_from,
                through,
                key_digest,
                intent_digest,
                capture.qualification_generation,
                through,
                *owner,
                key_digest,
                request_digest,
            ),
            require_rows=True,
        ),
    )
