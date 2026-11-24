"""Bind negotiated route payloads to their controller, selected targets and immutable exports."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Any

from hfcache.client_errors import ClientProtocolError
from hfcache.client_qualified_models import ClientQualifiedRead
from hfcache.qualified_selection import target_argument
from hfcache.redaction import sanitize

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hfcache.qualified_read_models import PublicationLocator, QualifiedReadProfile
    from hfcache.wire_registry import Route

MAX_QUALIFIED_BYTES = 16 * 1024 * 1024
_MAX_TOKENS = 1_000_000
_MAX_KEYS = 100_000
_MAX_NUMBER = 128
_MAX_DEPTH = 32
_JSON_TOKEN = re.compile(rb'"(?:[^"\\]++|\\.)*+"|[{}\[\]:]|[^"{}\[\]:,\s]++')


def check_decode_budget(body: bytearray) -> None:
    """Count JSON containers, keys and scalar tokens before native object allocation."""
    depth = tokens = keys = 0
    for token in _JSON_TOKEN.finditer(body):
        first = body[token.start()]
        if first == ord(":"):
            keys += 1
            if keys > _MAX_KEYS:
                raise ClientProtocolError
        elif first in b"]}":
            depth -= 1
        else:
            tokens += 1
            if first in b"[{":
                depth += 1
            if (
                tokens > _MAX_TOKENS
                or depth > _MAX_DEPTH
                or (first in b"-0123456789" and token.end() - token.start() > _MAX_NUMBER)
            ):
                raise ClientProtocolError


_AGGREGATE = {
    "status",
    "repositories",
    "revisions",
    "library",
    "catalog_search",
    "catalog_facets",
    "catalog_detail",
}
_ARTIFACT = {"reference", "manifest", "files", "dependencies", "repository_card"}
_EXACT = _ARTIFACT | {"report", "health", "estimate", "catalog_variants"}


@cache
def _routes() -> tuple[tuple[re.Pattern[str], Route], ...]:
    from hfcache.wire_registry import ROUTES  # noqa: PLC0415 - qualified profile only

    result = []
    for route in ROUTES:
        if route.path.startswith("/api/v3/reads/") and route.path != "/api/v3/reads/profile":
            pattern = re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", route.path)
            result.append((re.compile(pattern), route))
    return tuple(result)


@dataclass(frozen=True, slots=True)
class QualifiedRequest:
    route: Route
    variables: dict[str, str]
    query: dict[str, Any]

    @property
    def operation(self) -> str:
        return self.route.id.removeprefix("qualified_")


def select(
    path: str, query: Mapping[str, Any], *, target_id: str | None, desired_target_id: str | None
) -> QualifiedRequest:
    for pattern, route in _routes():
        matched = pattern.fullmatch(path)
        if matched is None:
            continue
        params = dict(query)
        for key, configured in (("target_id", target_id), ("desired_target_id", desired_target_id)):
            if key in params:
                if not isinstance(params[key], str) or (
                    configured is not None and params[key] != configured
                ):
                    raise ClientProtocolError
                target_argument(params[key])
            elif configured is not None:
                params[key] = configured
        result = QualifiedRequest(route, matched.groupdict(), params)
        stem = result.operation
        if (
            ("desired_target_id" in params and stem not in _AGGREGATE)
            or (
                "report_type" in params
                and (stem != "report" or params["report_type"] != "verification")
            )
            or ("target_id" not in params and (stem in _EXACT or "commit_sha" in params))
        ):
            raise ClientProtocolError
        return result
    raise ClientProtocolError


def _artifact(selected: QualifiedRequest, frame: ClientQualifiedRead) -> None:
    stem, keys, query, item = (
        selected.operation,
        selected.variables,
        selected.query,
        frame.publication,
    )
    exact = stem in _ARTIFACT or (
        "commit_sha" in query and stem in {"catalog_detail", "catalog_variants"}
    )
    if not exact:
        if item is not None:
            raise ClientProtocolError
        return
    if item is None:
        raise ClientProtocolError
    if (
        item.target_id != query["target_id"]
        or item.repository_type != keys["repository_type"]
        or item.repository_id != keys["namespace"] + "/" + keys["name"]
        or item.commit_sha != keys.get("commit_sha", query.get("commit_sha", item.commit_sha))
        or item.publication_id
        != keys.get("publication_id", query.get("publication_id", item.publication_id))
        or keys.get("revision", "current") not in {"current", item.commit_sha}
    ):
        raise ClientProtocolError


def validate_frame(
    selected: QualifiedRequest,
    profile: QualifiedReadProfile,
    payload: Mapping[str, Any],
    expected: PublicationLocator | None = None,
) -> ClientQualifiedRead:
    from hfcache.wire_registry import validate_payload  # noqa: PLC0415 - qualified route authority

    frame = ClientQualifiedRead.model_validate(payload)
    observed = frame.observation
    targets = {item.target_id: item.archive_id for item in observed.targets}
    target = selected.query.get("target_id")
    if (
        sanitize(payload) != payload
        or observed.original_archive_id != profile.original_archive_id
        or observed.controller_id != profile.controller_id
        or (target is not None and list(targets) != [target])
        or frame.envelope.command not in selected.route.commands
        or (frame.next_cursor is not None and selected.route.cursor != "opaque")
        or (expected is not None and frame.publication != expected)
    ):
        raise ClientProtocolError
    if frame.envelope.exit_code:
        if frame.envelope.data or frame.next_cursor is not None or frame.publication is not None:
            raise ClientProtocolError
        return frame
    if selected.route.success is None:
        raise ClientProtocolError
    data = frame.envelope.data
    from hfcache.qualified_read_models import validate_qualified_binding  # noqa: PLC0415

    validate_qualified_binding(frame, validate_payload(selected.route.success, data))
    _requested_page(selected, data)
    _artifact(selected, frame)
    if selected.operation == "report" and (
        target is None
        or data["report"]["archive_id"] != targets[target]
        or frame.envelope.run_id != selected.variables["run_id"]
        or data["report"]["run_id"] != frame.envelope.run_id
        or (
            "report_type" in selected.query and data["report_type"] != selected.query["report_type"]
        )
    ):
        raise ClientProtocolError
    return frame


def _requested_page(selected: QualifiedRequest, data: dict[str, Any]) -> None:
    groups = data.get("repositories", [])
    if selected.operation == "catalog_detail":
        groups = [data["entry"]]
    elif selected.operation == "catalog_search":
        groups = data["entries"]
    elif selected.operation == "library":
        groups = data["rows"]
    desired = selected.query.get("desired_target_id")
    if (
        desired is not None
        and isinstance(groups, list)
        and any(row["desired_target_id"] != desired for row in groups)
    ):
        raise ClientProtocolError
    limit = selected.query.get("limit")
    if limit is not None and selected.route.cursor == "opaque":
        rows = next(
            (
                data[field]
                for field in ("entries", "rows", "runs", "repositories", "revisions")
                if field in data
            ),
            None,
        )
        if not isinstance(rows, list) or len(rows) > int(limit):
            raise ClientProtocolError
