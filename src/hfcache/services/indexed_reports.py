"""Read bounded report evidence and status observations from one SQL snapshot."""

import json
import re
from typing import TYPE_CHECKING, Any

from hfcache.errors import CodedError, RequestError
from hfcache.identity import parse_run_id
from hfcache.models import format_timestamp
from hfcache.read_database import ReadIndexError
from hfcache.read_health import read_storage_observation
from hfcache.services.bootstrap import query_version
from hfcache.services.context import ServiceResult
from hfcache.services.indexed_support import IndexedSlice

if TYPE_CHECKING:
    from datetime import datetime

    from hfcache.read_database import SQLValue
    from hfcache.read_health import StorageView
    from hfcache.services.indexed_support import IndexedScope, PageWindow

_REPORT_NAME = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{32}[.]json")
_COLLECTIONS = {"run": "repositories", "recovery": "remediations", "verification": "findings"}
_DIAGNOSTICS = frozenset({"errors", "warnings"})
_RECOVERY_DIAGNOSTICS = frozenset({"reason", "remedy"})


def _inconsistent() -> ReadIndexError:
    message = "indexed report evidence is inconsistent"
    return ReadIndexError.single(message, code="HFAPI023")


def _unavailable(message: str) -> RequestError:
    return RequestError(code="HFAPI009", status_code=503, message=message)


def _absent(message: str) -> RequestError:
    return RequestError(code="HFARG004", status_code=404, message=message)


def _object(raw: SQLValue) -> dict[str, Any]:
    if not isinstance(raw, str):
        raise _inconsistent()
    try:
        value = json.loads(raw)
    except ValueError, RecursionError:
        raise _inconsistent() from None
    if not isinstance(value, dict):
        raise _inconsistent()
    return value


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _require_report_observation(scope: IndexedScope) -> None:
    if scope.health.observation.observed_at.reports is None:
        message = "Report evidence has not been observed"
        raise _unavailable(message)


def _reports_complete(scope: IndexedScope) -> bool:
    return scope.snapshot.query(
        "SELECT reports_complete FROM catalog_imports WHERE catalog_generation=?",
        (scope.generation,),
    ) == ((1,),)


def _report_absent(scope: IndexedScope) -> RequestError:
    if not scope.can_establish_absence or not _reports_complete(scope):
        return _unavailable("Report evidence is unavailable in the selected index")
    return _absent("Requested report is absent from the selected index")


def list_reports(scope: IndexedScope, window: PageWindow) -> IndexedSlice:
    """Page the observed reverse chronological report inventory by source filename."""
    _require_report_observation(scope)
    position = window.position
    if type(position) is int and position == 0:
        # Validated report filenames start with an ASCII date. A single upper
        # bound keeps the same index range seek for the first and later pages.
        boundary = "~"
    elif isinstance(position, str) and _REPORT_NAME.fullmatch(position):
        boundary = position
    else:
        raise RequestError
    rows = scope.snapshot.query(
        "SELECT run_id,source_name FROM catalog_reports "
        "WHERE catalog_generation=? AND source_name<? "
        "AND index_visible(run_id) AND index_visible(source_name) "
        "ORDER BY source_name DESC LIMIT ?",
        (scope.generation, boundary, window.limit + 1),
    )
    if not rows and not _reports_complete(scope):
        message = "Report inventory is incomplete in the selected index"
        raise _unavailable(message)
    page = rows[: window.limit]
    following = page[-1][1] if len(rows) > window.limit else None
    if following is not None and not isinstance(following, str):
        raise _inconsistent()
    return IndexedSlice(
        ServiceResult("runs", {"runs": [run_id for run_id, _ in page]}),
        following,
    )


def _visible_part(
    scope: IndexedScope, raw: SQLValue, diagnostics: frozenset[str]
) -> dict[str, Any]:
    payload = _object(raw)
    if isinstance(raw, str) and scope.visibility.json_visible(raw):
        return payload
    # Redaction may change diagnostics. An identity, locator, or value used as
    # exact evidence must survive unchanged or the artifact page is withheld.
    payload = {
        key: scope.visibility.project(value) if key in diagnostics else value
        for key, value in payload.items()
    }
    if not scope.visibility.json_visible(_json(payload)):
        message = "Exact report evidence is unavailable under current visibility rules"
        raise _unavailable(message)
    return payload


def read_report(
    scope: IndexedScope,
    run_id: str,
    window: PageWindow,
    *,
    verification_only: bool = False,
) -> IndexedSlice:
    """Project one immutable report header and one ordinal-bounded collection page."""
    try:
        checked = parse_run_id(run_id, code="HFARG001")
    except CodedError as error:
        raise RequestError(code=error.code) from None
    _require_report_observation(scope)
    rows = scope.snapshot.query(
        """SELECT e.target_id,e.report_type,e.source_name,e.source_digest,e.started_at,
                  e.header_json,e.entry_count
           FROM catalog_reports c JOIN report_evidence e USING(target_id,run_id,source_name)
           WHERE c.catalog_generation=? AND c.run_id=?
             AND index_visible(c.run_id) AND index_visible(c.source_name)""",
        (scope.generation, checked),
    )
    if not rows:
        raise _report_absent(scope)
    ((target, kind, source_name, source_digest, started_at, raw_header, total),) = rows
    if not isinstance(kind, str) or kind not in _COLLECTIONS:
        raise _inconsistent()
    if verification_only and kind != "verification":
        message = "Requested report is not verification evidence"
        raise _absent(message)
    if not scope.visibility.visible(source_digest):
        message = "Exact report evidence is unavailable under current visibility rules"
        raise _unavailable(message)
    header = _visible_part(scope, raw_header, _DIAGNOSTICS)
    collection = _COLLECTIONS[kind]
    if (
        header.get("run_id") != checked
        or header.get("archive_id") != scope.health.observation.archive_id
        or header.get("started_at") != started_at
        or collection in header
        or type(total) is not int
        or total < 0
    ):
        raise _inconsistent()
    offset = window.offset
    if offset and offset >= total:
        raise RequestError(code="HFAPI007", status_code=409)
    entries = scope.snapshot.query(
        "SELECT ordinal,entry_json FROM report_entries "
        "WHERE target_id=? AND run_id=? AND ordinal>=? ORDER BY ordinal LIMIT ?",
        (target, checked, offset, window.limit + 1),
    )
    if tuple(ordinal for ordinal, _ in entries) != tuple(
        range(offset, min(total, offset + window.limit + 1))
    ):
        raise _inconsistent()
    diagnostics = _RECOVERY_DIAGNOSTICS if kind == "recovery" else _DIAGNOSTICS
    return IndexedSlice(
        ServiceResult(
            "runs read",
            {
                "projection": True,
                "report_type": kind,
                "report": header,
                "collection": collection,
                "entries": [
                    _visible_part(scope, raw, diagnostics) for _, raw in entries[: window.limit]
                ],
                "total_entries": total,
                "source_name": source_name,
                "source_digest": source_digest,
            },
            run_id=checked,
        ),
        window.following(len(entries)),
    )


def _time(value: datetime | None) -> str | None:
    return format_timestamp(value) if value is not None else None


def _storage_provenance(view: StorageView | None) -> dict[str, Any]:
    return {
        "state": view.state if view else "unavailable",
        "reason": view.reason if view else "not_observed",
        "observed_at": _time(view.observed_at) if view else None,
        "attempt_at": _time(view.attempt_at) if view else None,
        "catalog_generation": view.catalog_generation if view else None,
    }


def _verification_summary(scope: IndexedScope) -> dict[str, Any]:
    rows = scope.snapshot.query(
        "SELECT verification_complete,verification_summary_json FROM catalog_imports "
        "WHERE catalog_generation=?",
        (scope.generation,),
    )
    if not rows or rows[0][1] is None:
        return {"state": "unavailable", "degraded": None, "last_full_verification": None}
    complete, summary = rows[0]
    if not isinstance(summary, str):
        raise _inconsistent()
    if not scope.visibility.json_visible(summary):
        return {"state": "unavailable", "degraded": None, "last_full_verification": None}
    observed = scope.health.observation.state in {"current_as_observed", "refresh_pending"}
    return _object(summary) | {"state": "available" if complete and observed else "stale"}


def archive_health(scope: IndexedScope) -> dict[str, Any]:
    """Provide the archive block for status using cached and qualified observations."""
    storage = read_storage_observation(
        scope.snapshot, "health", scope.health, scope.config, now=scope.observation_time
    )
    payload = storage.payload if storage is not None else None
    provenance = _storage_provenance(storage)
    if payload is not None and not scope.visibility.json_visible(_json(payload)):
        payload = None
        provenance |= {"state": "unavailable", "reason": "withheld"}
    return (payload or {}) | {
        "archive_id": scope.health.observation.archive_id,
        "root": scope.archive_root if scope.visibility.visible(scope.archive_root) else None,
        "reachable": True if provenance["state"] == "available" and payload is not None else None,
        "storage_observation": provenance,
        "verification": _verification_summary(scope),
    }


def health(scope: IndexedScope) -> IndexedSlice:
    view = scope.health
    return IndexedSlice(
        ServiceResult(
            "health",
            {
                "archive": archive_health(scope),
                "collector": {
                    "state": view.source_state,
                    "reason": view.source_reason,
                    "phase": view.collector_phase,
                    "health_generation": view.health_generation,
                    "heartbeat_generation": view.heartbeat_generation,
                    "heartbeat_at": _time(view.heartbeat_at),
                    "pending_domains": view.pending_domains,
                    "pending_repository_count": view.pending_repository_count,
                    "failed_attempts": view.failed_attempts,
                    "writer_queue_depth": view.writer_queue_depth,
                    "last_attempt_at": _time(view.last_attempt_at),
                    "last_complete_scan": _time(view.last_complete_scan),
                },
            },
        )
    )


def estimate(scope: IndexedScope) -> IndexedSlice:
    view = read_storage_observation(
        scope.snapshot, "estimate", scope.health, scope.config, now=scope.observation_time
    )
    if view is None or view.payload is None:
        message = "Verification estimate has not been observed"
        raise _unavailable(message)
    if not scope.visibility.json_visible(_json(view.payload)):
        message = "Verification estimate is unavailable under current visibility rules"
        raise _unavailable(message)
    return IndexedSlice(
        ServiceResult(
            "verify --estimate", view.payload | {"storage_observation": _storage_provenance(view)}
        )
    )


def version() -> IndexedSlice:
    """Report installed runtime versions independently of physical archive state."""
    return IndexedSlice(query_version())
