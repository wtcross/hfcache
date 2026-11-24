"""Explicit schema-2 negotiation and bounded reader aggregation (decision 167)."""

import json
import re
from typing import TYPE_CHECKING, Any

from hfcache.client_errors import ClientProtocolError
from hfcache.client_models import ClientIndexedRead
from hfcache.client_qualified_models import ClientQualifiedRead, MetadataRead
from hfcache.models import parse_timestamp
from hfcache.read_models import ReadProfile
from hfcache.redaction import sanitize

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from hfcache.reporting import Envelope

type ObservedRead = ClientIndexedRead | ClientQualifiedRead
type ReaderResult = Envelope | ObservedRead

_PROFILE_FIELDS = frozenset(
    {
        "schema_version",
        "profile",
        "read_schema_version",
        "controller_id",
        "archive_id",
        "target_id",
        "capabilities",
    }
)
_ROOT_READS = frozenset(
    {
        "/status",
        "/repositories",
        "/repositories/revisions",
        "/health",
        "/verification/estimate",
        "/runs",
        "/library",
        "/catalog/search",
        "/catalog/facets",
    }
)
_EXACT_READS = re.compile(
    r"/(?:runs/[a-f0-9]{32}|catalog/repositories/(?:model|dataset)/[^/]+/[^/]+(?:/variants)?|"
    r"repositories/(?:model|dataset)/[^/]+/[^/]+/(?:references/(?:current|[a-f0-9]{40})|"
    r"manifests/[a-f0-9]{40}/[a-f0-9]{32}|publications/[a-f0-9]{40}/[a-f0-9]{32}/"
    r"(?:files|dependencies|card)))\Z"
)
_REPORT_ROUTE = re.compile(r"/api/v[12]/runs/[a-f0-9]{32}\Z")
_COLLECTION_ROUTE = re.compile(
    r"/api/v[12]/repositories/(?:model|dataset)/[^/]+/[^/]+/publications/"
    r"[a-f0-9]{40}/[a-f0-9]{32}/(?:files|dependencies)\Z"
)
_STATES = {
    "current_as_observed": 0,
    "refresh_pending": 1,
    "stale": 2,
    "unavailable": 3,
    "initializing": 4,
}
_COLLECTIONS = {"run": "repositories", "recovery": "remediations", "verification": "findings"}
_REPORT_FIELDS = frozenset(
    {
        "projection",
        "report_type",
        "report",
        "collection",
        "entries",
        "total_entries",
        "source_name",
        "source_digest",
    }
)
_MAX_NOTICE_BYTES = 4096


def indexed_route(path: str) -> str | None:
    if not path.startswith(("/api/v1/", "/api/v2/")):
        return None
    suffix = path[7:]
    if suffix in _ROOT_READS or _EXACT_READS.fullmatch(suffix):
        return "/api/v2" + suffix
    return None


def paged_evidence(path: str) -> bool:
    return bool(_REPORT_ROUTE.fullmatch(path) or _COLLECTION_ROUTE.fullmatch(path))


def parse_read_profile(payload: Mapping[str, Any]) -> ReadProfile:
    if set(payload) != _PROFILE_FIELDS or sanitize(payload) != payload:
        raise ClientProtocolError
    try:
        return ReadProfile.model_validate(payload)
    except ValueError:
        raise ClientProtocolError from None


def read_binding(response: MetadataRead) -> tuple[object, ...]:
    if isinstance(response, ClientQualifiedRead):
        observation3 = response.observation
        return (
            3,
            observation3.controller_id,
            observation3.original_archive_id,
            observation3.catalog_identity,
            tuple(
                (
                    t.target_id,
                    t.archive_id,
                    t.catalog_generation,
                    t.policy_fingerprint,
                    t.curation_fingerprint,
                    t.last_complete_reconciliation,
                    t.storage_observation,
                )
                for t in observation3.targets
            ),
            response.publication,
            response.envelope.command,
        )
    if isinstance(response, ClientIndexedRead):
        observation = response.observation
        return (
            2,
            observation.controller_id,
            observation.archive_id,
            observation.target_id,
            observation.catalog_generation,
            observation.policy_fingerprint,
            observation.curation_fingerprint,
            response.envelope.command,
        )
    return 1, response.archive_id, response.config_fingerprint, response.envelope.command


def merge_read(first: MetadataRead, later: MetadataRead) -> MetadataRead:
    """Keep one generation and the least-current qualification encountered while paging."""
    if read_binding(first) != read_binding(later):
        raise ClientProtocolError
    if isinstance(first, ClientQualifiedRead) and isinstance(later, ClientQualifiedRead):
        merged = []
        for left, right in zip(first.observation.targets, later.observation.targets, strict=True):
            state = max((left.state, right.state), key=_STATES.__getitem__)
            coverage = (
                "incomplete" if "incomplete" in (left.coverage, right.coverage) else "complete"
            )
            merged.append(
                left.model_copy(
                    update={
                        "state": state,
                        "coverage": coverage,
                    }
                )
            )
        return first.model_copy(
            update={"observation": first.observation.model_copy(update={"targets": tuple(merged)})}
        )
    if isinstance(first, ClientIndexedRead) and isinstance(later, ClientIndexedRead):
        state = max((first.observation.state, later.observation.state), key=_STATES.__getitem__)
        coverage = (
            "incomplete"
            if "incomplete" in (first.observation.coverage, later.observation.coverage)
            else "complete"
        )
        return first.model_copy(
            update={
                "observation": first.observation.model_copy(
                    update={
                        "state": state,
                        "coverage": coverage,
                    }
                )
            }
        )
    return first


def reader_result(
    response: MetadataRead, envelope: Envelope | None = None, *, complete: bool = False
) -> ReaderResult:
    selected = envelope or response.envelope
    if isinstance(response, (ClientIndexedRead, ClientQualifiedRead)):
        return response.model_copy(
            update={
                "envelope": selected,
                "next_cursor": None if complete else response.next_cursor,
            }
        )
    return selected


def result_envelope(result: ReaderResult) -> Envelope:
    return (
        result.envelope if isinstance(result, (ClientIndexedRead, ClientQualifiedRead)) else result
    )


def indexed_payload(response: ObservedRead) -> dict[str, Any]:
    """Refuse visibility changes that would alter observed identity or evidence."""
    payload = response.to_payload()
    if sanitize(payload) != payload:
        raise ClientProtocolError
    return payload


def observation_notice(response: ObservedRead) -> str:
    payload = indexed_payload(response)
    if isinstance(response, ClientQualifiedRead):
        metadata3 = {
            "controller_id": response.observation.controller_id,
            "catalog_identity": response.observation.catalog_identity,
            "targets": [
                {"target_id": t.target_id, "state": t.state, "coverage": t.coverage}
                for t in response.observation.targets
            ],
        }
        return "Qualified read observation " + json.dumps(metadata3, separators=(",", ":"))
    metadata = {"request_id": payload["request_id"], "observation": payload["observation"]}
    notice = "Indexed read observation " + json.dumps(metadata, separators=(",", ":"))
    if len(notice.encode("utf-8")) > _MAX_NOTICE_BYTES:
        raise ClientProtocolError
    return notice


def report_archive_id(response: MetadataRead) -> str | None:
    if isinstance(response, ClientQualifiedRead):
        if len(response.observation.targets) != 1:
            raise ClientProtocolError
        return response.observation.targets[0].archive_id
    return response.archive_id


def _report_page(response: ObservedRead, run_id: str) -> dict[str, Any]:
    data = response.envelope.data
    if set(data) != _REPORT_FIELDS:
        raise ClientProtocolError
    kind = data["report_type"]
    header = data["report"]
    if (
        data["projection"] is not True
        or not isinstance(kind, str)
        or kind not in _COLLECTIONS
        or data["collection"] != _COLLECTIONS[kind]
        or not isinstance(header, dict)
        or header.get("run_id") != run_id
        or header.get("archive_id") != report_archive_id(response)
        or response.envelope.run_id != run_id
        or response.envelope.command != "runs read"
        or type(data["total_entries"]) is not int
        or data["total_entries"] < 0
        or not isinstance(data["entries"], list)
        or not isinstance(data["source_digest"], str)
        or re.fullmatch(r"[a-f0-9]{64}", data["source_digest"]) is None
        or data["collection"] in header
    ):
        raise ClientProtocolError
    try:
        expected_name = parse_timestamp(header["started_at"]).strftime("%Y%m%dT%H%M%SZ")
    except KeyError, ValueError:
        raise ClientProtocolError from None
    if data["source_name"] != f"{expected_name}-{run_id}.json":
        raise ClientProtocolError
    return data


def collect_report(
    first: ObservedRead,
    run_id: str,
    fetch: Callable[[str], MetadataRead],
    *,
    maximum_pages: int,
    maximum_bytes: int,
) -> ObservedRead:
    """Reconstruct a bounded durable report while retaining its read observation wrapper."""
    first_data = _report_page(first, run_id)
    header = {key: value for key, value in first_data.items() if key != "entries"}
    current = original = first
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    budget = 0
    for _ in range(maximum_pages):
        data = _report_page(current, run_id)
        if {key: value for key, value in data.items() if key != "entries"} != header:
            raise ClientProtocolError
        original = merge_read(original, current)
        if not isinstance(original, (ClientIndexedRead, ClientQualifiedRead)):
            raise ClientProtocolError
        budget += len(json.dumps(data["entries"], ensure_ascii=True).encode())
        if budget > maximum_bytes or len(entries) + len(data["entries"]) > data["total_entries"]:
            raise ClientProtocolError
        entries.extend(data["entries"])
        cursor = current.next_cursor
        if cursor is None:
            if len(entries) != data["total_entries"]:
                raise ClientProtocolError
            envelope = original.envelope.model_copy(
                update={
                    "data": {
                        "report": data["report"] | {data["collection"]: entries},
                    }
                }
            )
            result = original.model_copy(update={"envelope": envelope, "next_cursor": None})
            if len(json.dumps(result.to_payload(), ensure_ascii=True).encode()) > maximum_bytes:
                raise ClientProtocolError
            return result
        if not data["entries"] or cursor in seen:
            raise ClientProtocolError
        seen.add(cursor)
        later = fetch(cursor)
        if (
            not isinstance(later, (ClientIndexedRead, ClientQualifiedRead))
            or later.envelope.exit_code
        ):
            raise ClientProtocolError
        current = later
    raise ClientProtocolError
