"""Bounded synchronous REST client with non-replaying submissions (decision 118)."""

import hashlib
import json
import math
import re
import time
from dataclasses import asdict
from http import HTTPStatus
from itertools import pairwise
from typing import TYPE_CHECKING, Any, Literal, Self
from uuid import uuid4

import httpx
from pydantic import ValidationError

from hfcache.catalog_query_models import (
    CatalogDetailPayload,
    CatalogFacetPayload,
    CatalogQuery,
    CatalogSearchPayload,
    CatalogVariantsPayload,
    Facet,
)
from hfcache.client_catalog import (
    CatalogRead,
    RefreshRead,
    validate_catalog,
    validate_refresh,
    walk_catalog,
)
from hfcache.client_config import resolve_api_token
from hfcache.client_errors import (
    ClientConnectionError,
    ClientProtocolError,
    RemoteApiError,
    UncertainSubmission,
    retain_operation,
)
from hfcache.client_indexed import (
    indexed_payload,
    indexed_route,
    paged_evidence,
    parse_read_profile,
    read_binding,
)
from hfcache.client_models import (
    JOB_ROUTES,
    Acceptance,
    Capabilities,
    ClientEvents,
    ClientIndexedRead,
    ClientOperation,
    ClientProblem,
    ClientRead,
    Submission,
)
from hfcache.client_qualified import MAX_QUALIFIED_BYTES, check_decode_budget, validate_frame
from hfcache.client_qualified import select as select_qualified
from hfcache.client_qualified_models import ClientQualifiedRead, MetadataRead
from hfcache.errors import ConfigurationError, HfcacheError
from hfcache.http_transport import create_http_client
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity, parse_run_id
from hfcache.qualified_read_models import (
    PublicationLocator,
    QualifiedCatalogDetailPayload,
    QualifiedCatalogSearchPayload,
    QualifiedReadProfile,
)
from hfcache.redaction import redact_text, sanitize
from hfcache.target_identity import MAX_STORAGE_TARGETS
from hfcache.taxonomy import classify
from hfcache.url_paths import uri_path

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from hfcache.client_config import ClientConfig
    from hfcache.read_models import ReadProfile
    from hfcache.services.requests import CatalogRefreshRequest

_KEY = re.compile(r"[A-Za-z0-9._~+-]{1,128}")
_PATH = re.compile(r"/api/v[123](?:/[A-Za-z0-9_-][A-Za-z0-9._-]*)+")
_MAX_DEPTH = 32
_MAX_HEADER_BYTES = 32768
_MAX_LENGTH_DIGITS = 20
_MAX_EVENT_PAGE = 10000
_DEFAULT_EVENT_PAGE_BOUND = 100
_MAX_CACHED_OPERATIONS = 128
_MAX_CANDIDATE_BYTES = 1048576
_PAGE_ROUTES = frozenset(
    {
        "/api/v1/status",
        "/api/v1/repositories",
        "/api/v1/repositories/revisions",
        "/api/v1/runs",
        "/api/v1/operations",
    }
)
_CATALOG_PAGE_ROUTES = frozenset({"/api/v1/catalog/search", "/api/v1/catalog/facets"})
_CATALOG_FILTERS = frozenset(
    {
        "type",
        "q",
        "tag_all",
        "tag_any",
        "tag_source",
        "scope",
        "revision_scope",
        "format",
        "quantization",
        "quantization_method",
        "bits",
        "max_variant_bytes",
        "limit",
        "cursor",
        "facet",
        "commit_sha",
        "publication_id",
    }
)
_CATALOG_VARIANTS = re.compile(r"/api/v1/catalog/repositories/model/[^/]+/[^/]+/variants")
_DEFAULT_CATALOG_QUERY = CatalogQuery()


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in items:
        if key in result:
            raise ClientProtocolError
        result[key] = value
    return result


def _constant(_: str) -> None:
    raise ClientProtocolError


def _json_values(value: object, depth: int = 0) -> None:
    if depth > _MAX_DEPTH:
        raise ClientProtocolError
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ClientProtocolError
            _json_values(key, depth + 1)
            _json_values(item, depth + 1)
    elif isinstance(value, list | tuple):
        for item in value:
            _json_values(item, depth + 1)
    elif (isinstance(value, float) and not math.isfinite(value)) or (
        value is not None and not isinstance(value, bool | int | float)
    ):
        raise ClientProtocolError


def _key(value: str) -> str:
    if not isinstance(value, str) or not _KEY.fullmatch(value) or redact_text(value) != value:
        raise ClientProtocolError
    return value


def _row_digest(row: object, *, qualified: bool = False) -> bytes:
    projection = row
    if isinstance(row, dict):
        if "operation_id" in row or "run_id" in row:
            projection = {
                key: row[key] for key in ("target_id", "operation_id", "run_id") if key in row
            }
        elif qualified and isinstance(row.get("locator"), dict):
            locator = row["locator"]
            projection = {
                key: locator[key]
                for key in (
                    "target_id",
                    "repository_type",
                    "repository_id",
                    "commit_sha",
                    "publication_id",
                )
            }
        elif "repository_id" in row:
            projection = {
                key: row[key]
                for key in ("repository_type", "repository_id", "commit_sha", "publication_id")
                if key in row
            }
    return hashlib.sha256(json.dumps(projection, sort_keys=True).encode()).digest()


class ApiClient:
    """One explicit credential/endpoint; response loss never creates another key."""

    def __init__(
        self,
        config: ClientConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config, self.sleep, self.monotonic = config, sleep, monotonic
        self._secret = resolve_api_token(config)
        if redact_text(config.url) != config.url:
            message = "API endpoint contains credential material"
            raise ConfigurationError.single(message, code="HFAPI017")
        try:
            self._http = (
                create_http_client(unix_socket=config.socket, ca_file=config.ca_file)
                if transport is None
                else httpx.Client(transport=transport, trust_env=False, follow_redirects=False)
            )
        except OSError, ValueError:
            message = "API TLS/client transport configuration is invalid"
            raise ConfigurationError.single(message, code="HFAPI017") from None
        self._http.timeout = httpx.Timeout(
            connect=config.connect_timeout,
            read=config.read_timeout,
            write=config.read_timeout,
            pool=config.connect_timeout,
        )
        self._archive_id = config.expected_archive_id
        self._capabilities: Capabilities | None = None
        self._read_profile: ReadProfile | None = None
        self._qualified_profile: QualifiedReadProfile | None = None
        self._target_archives: dict[str, str] = {}
        self._operations: dict[str, ClientOperation] = {}
        self._operation_requests: dict[str, str] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def _url(self, path: str) -> str:
        if (
            not isinstance(path, str)
            or not _PATH.fullmatch(path)
            or redact_text(path) != path
            or any(part in {".", ".."} for part in path.split("/"))
        ):
            raise ClientProtocolError
        url = self.config.url.rstrip("/") + path
        if redact_text(url) != url:
            raise ClientProtocolError
        return url

    def _identity(self, archive_id: str | None) -> None:
        if self._archive_id is not None and archive_id != self._archive_id:
            raise ClientProtocolError
        if archive_id is not None:
            self._archive_id = archive_id

    def _payload(  # noqa: PLR0912 - one bounded frame validation boundary
        self, response: httpx.Response, deadline: float | None = None, *, qualified: bool = False
    ) -> dict[str, Any]:
        limit = (
            min(self.config.max_response_bytes, MAX_QUALIFIED_BYTES)
            if qualified
            else self.config.max_response_bytes
        )
        headers = response.headers
        if sum(len(key) + len(value) for key, value in headers.raw) > _MAX_HEADER_BYTES:
            raise ClientProtocolError
        types = headers.get_list("content-type")
        if len(types) != 1:
            raise ClientProtocolError
        media = [part.strip().lower() for part in types[0].split(";")]
        if media[0] != "application/json" or (
            len(media) > 1 and media[1:] not in (["charset=utf-8"], ['charset="utf-8"'])
        ):
            raise ClientProtocolError
        if headers.get_list("content-encoding") not in ([], ["identity"]):
            raise ClientProtocolError
        lengths = headers.get_list("content-length")
        length = None
        if lengths:
            if (
                len(lengths) != 1
                or not lengths[0].isascii()
                or not lengths[0].isdecimal()
                or len(lengths[0]) > _MAX_LENGTH_DIGITS
                or "transfer-encoding" in headers
            ):
                raise ClientProtocolError
            length = int(lengths[0])
            if length > limit:
                raise ClientProtocolError
        body = bytearray()
        for part in response.iter_bytes():
            if deadline is not None and self.monotonic() >= deadline:
                raise ClientConnectionError
            if len(body) + len(part) > limit:
                raise ClientProtocolError
            body.extend(part)
        if length is not None and len(body) != length:
            raise ClientProtocolError
        if deadline is not None and self.monotonic() >= deadline:
            raise ClientConnectionError
        try:
            if qualified:
                check_decode_budget(body)
            payload = json.loads(
                body.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant
            )
            _json_values(payload)
        except ValueError, UnicodeError, RecursionError:
            raise ClientProtocolError from None
        if not isinstance(payload, dict):
            raise ClientProtocolError
        return payload

    def _encode_body(self, body: Mapping[str, Any]) -> bytes:
        try:
            _json_values(dict(body))
            content = json.dumps(body, allow_nan=False, ensure_ascii=False).encode("utf-8")
        except ValueError, UnicodeError, TypeError, RecursionError:
            raise ClientProtocolError from None
        if len(content) > self.config.max_response_bytes:
            raise ClientProtocolError
        return content

    def _exchange(  # noqa: PLR0912, PLR0913, PLR0915 - one bounded request/response ownership boundary
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        body: Mapping[str, Any] | bytes | None = None,
        key: str | None = None,
        deadline: float | None = None,
        expected_status: Literal[200, 202] | None = None,
    ) -> tuple[dict[str, Any], httpx.Headers]:
        qualified = path.startswith("/api/v3/reads/")
        if (self.config.target_id is not None or self.config.desired_target_id is not None) and (
            method != "GET"
            or (not qualified and path not in {"/api/v1/capabilities", "/api/v1/version"})
        ):
            raise ClientProtocolError
        if self._http.is_closed:
            raise ClientConnectionError
        if expected_status is not None and (
            type(expected_status) is not int or expected_status not in {200, 202}
        ):
            raise ClientProtocolError
        required_status = (
            expected_status
            if expected_status is not None
            else (202 if method == "POST" and key else 200)
        )
        url = self._url(path)
        content = (
            body
            if isinstance(body, bytes)
            else (self._encode_body(body) if body is not None else None)
        )
        headers = {
            "Authorization": "Bearer " + self._secret,
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }
        if content is not None:
            headers["Content-Type"] = "application/json"
        if key is not None:
            headers["Idempotency-Key"] = _key(key)
        for attempt in range(self.config.read_retries + 1 if method == "GET" else 1):
            remaining = None if deadline is None else deadline - self.monotonic()
            if remaining is not None and remaining <= 0:
                raise ClientConnectionError
            timeout = (
                self._http.timeout
                if remaining is None
                else httpx.Timeout(
                    connect=min(self.config.connect_timeout, remaining),
                    read=min(self.config.read_timeout, remaining),
                    write=min(self.config.read_timeout, remaining),
                    pool=min(self.config.connect_timeout, remaining),
                )
            )
            try:
                self._http.cookies.clear()
                with self._http.stream(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    content=content,
                    timeout=timeout,
                    follow_redirects=False,
                ) as response:
                    if response.is_redirect:
                        raise ClientProtocolError  # noqa: TRY301 - classified after transmission
                    payload = self._payload(response, deadline, qualified=qualified)
                    if response.status_code >= HTTPStatus.BAD_REQUEST:
                        self._remote_error(response.status_code, payload)
                    if response.status_code != required_status:
                        raise ClientProtocolError  # noqa: TRY301 - classified after transmission
                    return payload, response.headers
            except ClientProtocolError, httpx.DecodingError:
                if method == "POST" and key is not None:
                    raise UncertainSubmission(key, path) from None
                raise ClientProtocolError from None
            except RemoteApiError as error:
                if method == "POST" and key is not None:
                    error.key, error.route = key, path
                raise
            except httpx.InvalidURL:
                raise ClientProtocolError from None
            except httpx.TransportError:
                if method == "POST" and key is not None:
                    raise UncertainSubmission(key, path) from None
                if attempt == self.config.read_retries or method != "GET":
                    raise ClientConnectionError from None
                pause = self.config.poll_interval
                if deadline is not None:
                    pause = min(pause, max(0.0, deadline - self.monotonic()))
                self.sleep(pause)
            finally:
                self._http.cookies.clear()
        raise ClientConnectionError

    @staticmethod
    def _remote_error(status: int, payload: dict[str, Any]) -> None:
        try:
            problem = ClientProblem.model_validate(payload)
            if int(classify(problem.code)) != problem.exit_code or problem.exit_code == 0:
                raise ClientProtocolError
        except ValueError, ValidationError:
            raise ClientProtocolError from None
        raise RemoteApiError(
            code=problem.code,
            exit_code=problem.exit_code,
            status_code=status,
            request_id=problem.request_id,
        )

    def read(  # noqa: PLR0912 - independent negotiated profiles and legacy compatibility
        self,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        _deadline: float | None = None,
        expected_publication: PublicationLocator | None = None,
    ) -> MetadataRead:
        if not isinstance(path, str):
            raise ClientProtocolError
        qualified = self.config.read_profile == "target-qualified"
        explicit = path.startswith("/api/v3/reads/")
        if path.startswith("/api/v3/") and (not explicit or not qualified):
            raise ClientProtocolError
        logical = (
            "/api/v1" + path.removeprefix("/api/v3/reads")
            if explicit
            else ("/api/v1" + path[7:] if path.startswith("/api/v2/") else path)
        )
        mapped = indexed_route(logical)
        indexed = self.config.read_profile == "indexed" and mapped is not None
        if path.startswith("/api/v2/") and not indexed:
            raise ClientProtocolError
        scoped = qualified and mapped is not None
        allowed = (
            _CATALOG_FILTERS
            if logical.startswith("/api/v1/catalog/") or logical == "/api/v1/library"
            else {"limit", "cursor", "selector", "type", "after"}
        )
        if scoped:
            allowed = allowed | {"target_id", "desired_target_id", "report_type"}
        if params is not None and any(
            key not in allowed or redact_text(str(value)) != str(value)
            for key, value in params.items()
        ):
            raise ClientProtocolError
        if scoped and mapped is not None:
            return self._qualified_read(mapped, params, _deadline, expected_publication)
        if (
            explicit
            or expected_publication is not None
            or (
                qualified
                and logical not in {"/api/v1/version", "/api/v1/capabilities"}
                and not re.fullmatch(
                    r"/api/v1/operations(?:/[a-f0-9]{32}(?:/(?:result|events))?)?", logical
                )
            )
        ):
            raise ClientProtocolError
        if indexed:
            profile = self.read_profile(_deadline=_deadline)
            actual = indexed_route(logical)
            if actual is None:
                raise ClientProtocolError
        else:
            actual = logical
        payload, _ = self._exchange("GET", actual, params=params, deadline=_deadline)
        try:
            result = (
                ClientIndexedRead.model_validate(payload)
                if indexed
                else ClientRead.model_validate(payload)
            )
        except ValueError, HfcacheError:
            raise ClientProtocolError from None
        if isinstance(result, ClientIndexedRead):
            indexed_payload(result)
            profile = self._read_profile
            if profile is None or (
                result.observation.controller_id != profile.controller_id
                or result.observation.archive_id != profile.archive_id
                or result.observation.target_id != profile.target_id
            ):
                raise ClientProtocolError
        self._identity(result.archive_id)
        if (
            logical not in _PAGE_ROUTES | _CATALOG_PAGE_ROUTES | {"/api/v1/library"}
            and not _CATALOG_VARIANTS.fullmatch(logical)
            and not (indexed and paged_evidence(actual))
            and result.next_cursor is not None
        ):
            raise ClientProtocolError
        if _deadline is not None and self.monotonic() >= _deadline:
            raise ClientConnectionError
        return result

    def _qualified_read(
        self,
        mapped: str,
        params: Mapping[str, Any] | None,
        deadline: float | None,
        expected: PublicationLocator | None,
    ) -> ClientQualifiedRead:
        actual = "/api/v3/reads" + mapped.removeprefix("/api/v2")
        selected = select_qualified(
            actual,
            params or {},
            target_id=self.config.target_id,
            desired_target_id=self.config.desired_target_id,
        )
        profile3 = self.qualified_read_profile(_deadline=deadline)
        payload, _ = self._exchange("GET", actual, params=selected.query, deadline=deadline)
        try:
            frame = validate_frame(selected, profile3, payload, expected)
        except KeyError, TypeError, ValueError, HfcacheError:
            raise ClientProtocolError from None
        identities = {item.target_id: item.archive_id for item in frame.observation.targets}
        if any(self._target_archives.get(key, value) != value for key, value in identities.items()):
            raise ClientProtocolError
        combined = self._target_archives | identities
        if len(combined) > MAX_STORAGE_TARGETS or len(set(combined.values())) != len(combined):
            raise ClientProtocolError
        self._target_archives = combined
        if deadline is not None and self.monotonic() >= deadline:
            raise ClientConnectionError
        return frame

    def qualified_read_profile(self, *, _deadline: float | None = None) -> QualifiedReadProfile:
        """Pin the selected controller and original archive without accepting an older profile."""
        if self.config.read_profile != "target-qualified":
            raise ClientProtocolError
        if self._qualified_profile is None:
            try:
                payload, _ = self._exchange("GET", "/api/v3/reads/profile", deadline=_deadline)
                if sanitize(payload) != payload:
                    raise ClientProtocolError
                profile = QualifiedReadProfile.model_validate(payload)
            except RemoteApiError as error:
                if error.status_code == HTTPStatus.NOT_FOUND:
                    raise ClientProtocolError from None
                raise
            except ValueError:
                raise ClientProtocolError from None
            self._identity(profile.original_archive_id)
            self._qualified_profile = profile
        return self._qualified_profile

    def read_profile(self, *, _deadline: float | None = None) -> ReadProfile | QualifiedReadProfile:
        """Negotiate the explicitly selected read contract and pin its controller."""
        if self.config.read_profile == "target-qualified":
            return self.qualified_read_profile(_deadline=_deadline)
        if self.config.read_profile != "indexed":
            raise ClientProtocolError
        if self._read_profile is None:
            try:
                payload, _ = self._exchange("GET", "/api/v2/read-profile", deadline=_deadline)
            except RemoteApiError as error:
                if error.status_code == HTTPStatus.NOT_FOUND:
                    raise ClientProtocolError from None
                raise
            profile = parse_read_profile(payload)
            self._identity(profile.archive_id)
            self._read_profile = profile
        return self._read_profile

    def _legacy_read(
        self, path: str, params: Mapping[str, Any] | None = None, *, _deadline: float | None = None
    ) -> ClientRead:
        response = self.read(path, params, _deadline=_deadline)
        if not isinstance(response, ClientRead):
            raise ClientProtocolError
        return response

    def capabilities(self) -> Capabilities:
        result = self._legacy_read("/api/v1/capabilities")
        if result.envelope.exit_code != 0:
            raise ClientProtocolError
        try:
            capabilities = Capabilities.model_validate(result.envelope.data)
        except ValueError:
            raise ClientProtocolError from None
        self._capabilities = capabilities
        return capabilities

    def require_capabilities(self, *names: str) -> Capabilities:
        capabilities = self._capabilities or self.capabilities()
        for name in names:
            if name in {"read", "write"}:
                allowed = name in capabilities.capabilities
            elif name in {"reads", "operations", "operation_history", "maintenance_enabled"}:
                allowed = getattr(capabilities, name)
            else:
                raise ClientProtocolError
            if not allowed:
                raise ClientProtocolError
        return capabilities

    def iter_pages(
        self, path: str, field: str, params: Mapping[str, Any] | None = None
    ) -> Iterator[MetadataRead]:
        if path not in _PAGE_ROUTES:
            raise ClientProtocolError
        query = dict(params or {})
        seen = {query["cursor"]} if "cursor" in query else set()
        rows_seen: set[bytes] = set()
        identity = None
        for _ in range(self.config.max_pages):
            page = self.read(path, query)
            current = read_binding(page)
            if identity is None:
                identity = current
            if page.envelope.exit_code != 0:
                if current != identity or page.next_cursor is not None:
                    raise ClientProtocolError
                yield page
                return
            if current != identity or not isinstance(page.envelope.data.get(field), list):
                raise ClientProtocolError
            for row in page.envelope.data[field]:
                digest = _row_digest(row, qualified=isinstance(page, ClientQualifiedRead))
                if (
                    digest in rows_seen
                    or len(rows_seen) * len(digest) >= self.config.max_response_bytes
                ):
                    raise ClientProtocolError
                rows_seen.add(digest)
            cursor = page.next_cursor
            if cursor is not None and (cursor in seen or redact_text(cursor) != cursor):
                raise ClientProtocolError
            if cursor is not None:
                seen.add(cursor)
            yield page
            if cursor is None:
                return
            query["cursor"] = cursor
        raise ClientProtocolError

    def submit(
        self,
        path: str,
        body: Mapping[str, Any],
        *,
        key: str | None = None,
        on_key: Callable[[str], None] | None = None,
    ) -> Submission:
        if (
            self.config.target_id is not None
            or self.config.desired_target_id is not None
            or path not in JOB_ROUTES
        ):
            raise ClientProtocolError
        retained = _key(uuid4().hex if key is None else key)
        content = self._encode_body(body)
        self._url(path)
        if on_key is not None:
            on_key(retained)
        payload, headers = self._exchange("POST", path, body=content, key=retained)
        try:
            accepted = Acceptance.model_validate(payload)
        except ValueError, HfcacheError:
            raise UncertainSubmission(retained, path) from None
        operation = accepted.operation
        expected = (
            httpx.URL(self.config.url).path.rstrip("/")
            + "/api/v1/operations/"
            + operation.operation_id
        )
        if (
            operation.route != path
            or accepted.links.status != expected
            or accepted.links.result != expected + "/result"
            or accepted.links.events != expected + "/events"
            or headers.get_list("location") != [uri_path(expected)]
        ):
            raise UncertainSubmission(retained, path)
        try:
            self._identity(accepted.archive_id)
            self._remember(operation)
        except ClientProtocolError:
            raise UncertainSubmission(retained, path) from None
        return Submission(retained, accepted)

    def _remember(self, operation: ClientOperation) -> ClientOperation:
        old = self._operations.get(operation.operation_id)
        if old is not None and (
            (old.archive_id, old.config_fingerprint, old.route, old.principal)
            != (
                operation.archive_id,
                operation.config_fingerprint,
                operation.route,
                operation.principal,
            )
            or (old.domain_run_id is not None and old.domain_run_id != operation.domain_run_id)
            or operation.transaction_ids[: len(old.transaction_ids)] != old.transaction_ids
            or (old.state in {"succeeded", "failed", "interrupted"} and operation != old)
        ):
            raise ClientProtocolError
        self._operations[operation.operation_id] = operation
        if len(self._operations) > _MAX_CACHED_OPERATIONS:
            oldest = next(iter(self._operations))
            self._operations.pop(oldest)
            self._operation_requests.pop(oldest, None)
        return operation

    def _operation(self, result: ClientRead, expected: str | None = None) -> ClientOperation:
        try:
            if result.envelope.exit_code != 0 or set(result.envelope.data) != {"operation"}:
                raise ClientProtocolError
            operation = ClientOperation.model_validate(result.envelope.data["operation"])
        except ValueError, HfcacheError:
            raise ClientProtocolError from None
        if (
            (expected is not None and operation.operation_id != expected)
            or result.archive_id != operation.archive_id
            or result.config_fingerprint != operation.config_fingerprint
        ):
            raise ClientProtocolError
        remembered = self._remember(operation)
        self._operation_requests[operation.operation_id] = result.request_id
        return remembered

    def lookup_response(self, key: str, *, _deadline: float | None = None) -> ClientRead:
        """Keep the exact server Envelope while proving its caller-bound receipt."""
        retained = _key(key)
        try:
            payload, _ = self._exchange(
                "GET", "/api/v1/operations/lookup", key=retained, deadline=_deadline
            )
            try:
                result = ClientRead.model_validate(payload)
            except ValueError, HfcacheError:
                raise ClientProtocolError from None
            self._identity(result.archive_id)
            if result.next_cursor is not None:
                raise ClientProtocolError
            self._operation(result)
        except KeyboardInterrupt:
            raise retain_operation(ClientConnectionError(), key=retained) from None
        except HfcacheError as error:
            raise retain_operation(error, key=retained) from None
        return result

    def lookup(self, key: str, *, _deadline: float | None = None) -> ClientOperation:
        return self._operation(self.lookup_response(key, _deadline=_deadline))

    def operation_response(
        self, operation_id: str, *, _deadline: float | None = None
    ) -> ClientRead:
        """Validate exact operation identity without rewrapping server metadata."""
        identifier = self._identifier(operation_id)
        try:
            result = self._legacy_read("/api/v1/operations/" + identifier, _deadline=_deadline)
            self._operation(result, identifier)
        except KeyboardInterrupt:
            raise retain_operation(ClientConnectionError(), operation_id=identifier) from None
        except HfcacheError as error:
            raise retain_operation(error, operation_id=identifier) from None
        return result

    def operation(self, operation_id: str, *, _deadline: float | None = None) -> ClientOperation:
        identifier = self._identifier(operation_id)
        return self._operation(self.operation_response(identifier, _deadline=_deadline), identifier)

    @staticmethod
    def _identifier(value: str) -> str:
        try:
            return parse_run_id(value)
        except ValueError:
            raise ClientProtocolError from None

    def result(self, operation_id: str, *, _deadline: float | None = None) -> ClientRead:
        identifier = self._identifier(operation_id)
        known = self._operations.get(identifier)
        if known is None or known.state in {"queued", "waiting_lock", "running"}:
            known = self.operation(identifier, _deadline=_deadline)
        result = self._legacy_read(
            "/api/v1/operations/" + identifier + "/result", _deadline=_deadline
        )
        if (
            known.state not in {"succeeded", "failed"}
            or (result.archive_id, result.config_fingerprint, result.envelope.run_id)
            != (known.archive_id, known.config_fingerprint, known.domain_run_id)
            or (known.state == "succeeded") != (result.envelope.exit_code == 0)
        ):
            raise ClientProtocolError
        if known.route == "/api/v1/catalog/refreshes":
            validate_refresh(result)
        return result

    def events(
        self,
        operation_id: str,
        after: int = 0,
        limit: int | None = None,
        *,
        _deadline: float | None = None,
    ) -> ClientEvents:
        identifier = self._identifier(operation_id)
        if (
            type(after) is not int
            or after < 0
            or (limit is not None and (type(limit) is not int or not 1 <= limit <= _MAX_EVENT_PAGE))
        ):
            raise ClientProtocolError
        known = self._operations.get(identifier)
        if known is None:
            known = self.operation(identifier, _deadline=_deadline)
        result = self._legacy_read(
            "/api/v1/operations/" + identifier + "/events",
            {"after": after} | ({"limit": limit} if limit is not None else {}),
            _deadline=_deadline,
        )
        try:
            page = ClientEvents.model_validate(result.envelope.data)
        except ValueError:
            raise ClientProtocolError from None
        sequences = [event.sequence for event in page.events]
        if (
            result.envelope.exit_code != 0
            or page.operation_id != identifier
            or len(sequences) > (limit if limit is not None else _DEFAULT_EVENT_PAGE_BOUND)
            or sequences != sorted(set(sequences))
            or any(number <= after for number in sequences)
            or page.next_cursor != (sequences[-1] if sequences else after)
            or (sequences and sequences[0] != max(after + 1, page.oldest_sequence))
            or any(right != left + 1 for left, right in pairwise(sequences))
            or page.truncated != (after < page.oldest_sequence - 1)
            or (
                (result.archive_id, result.config_fingerprint)
                != (known.archive_id, known.config_fingerprint)
            )
        ):
            raise ClientProtocolError
        if any(redact_text(event.kind) != event.kind for event in page.events):
            raise ClientProtocolError
        return page.model_copy(
            update={
                "events": tuple(
                    event.model_copy(update={"message": redact_text(event.message)})
                    for event in page.events
                )
            }
        )

    def observation_deadline(self, timeout: float | None = None) -> float:
        """Validate one finite total budget before any observation request."""
        duration = self.config.wait_timeout if timeout is None else timeout
        if (
            isinstance(duration, bool)
            or not isinstance(duration, int | float)
            or not math.isfinite(duration)
            or duration <= 0
        ):
            raise ClientProtocolError
        return self.monotonic() + duration

    def observe(
        self,
        operation_id: str,
        *,
        timeout: float | None = None,
        on_event: Callable[[ClientEvents], None] | None = None,
        after: int = 0,
    ) -> ClientRead:
        """Poll exact evidence and bounded events under one absolute deadline."""
        if type(after) is not int or after < 0:
            raise ClientProtocolError
        identifier = self._identifier(operation_id)
        deadline = self.observation_deadline(timeout)
        try:
            return self._observe(identifier, deadline=deadline, on_event=on_event, after=after)
        except KeyboardInterrupt:
            known = self._operations.get(identifier)
            raise retain_operation(
                ClientConnectionError(),
                operation_id=identifier,
                route=known.route if known else None,
            ) from None
        except HfcacheError as error:
            known = self._operations.get(identifier)
            raise retain_operation(
                error, operation_id=identifier, route=known.route if known else None
            ) from None

    def _observe(
        self,
        operation_id: str,
        *,
        deadline: float,
        on_event: Callable[[ClientEvents], None] | None,
        after: int,
    ) -> ClientRead:
        while True:
            operation = self.operation(operation_id, _deadline=deadline)
            if on_event is not None:
                for _ in range(self.config.max_pages):
                    page = self.events(
                        operation_id,
                        after=after,
                        limit=None,
                        _deadline=deadline,
                    )
                    if page.events or page.truncated:
                        on_event(page)
                    after = page.next_cursor
                    # The route defaults also account for unadvertised event
                    # retention limits. An empty page proves this drain ended;
                    # its request consumes the same finite page/deadline budget.
                    if not page.events:
                        break
                else:
                    raise ClientProtocolError
            if operation.state in {"succeeded", "failed"}:
                return self.result(operation_id, _deadline=deadline)
            if operation.state == "interrupted":
                raise RemoteApiError(
                    code="HFAPI015",
                    exit_code=20,
                    status_code=409,
                    request_id=self._operation_requests[operation.operation_id],
                )
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                raise ClientConnectionError
            self.sleep(min(self.config.poll_interval, remaining))

    def poll(self, operation_id: str, *, timeout: float | None = None) -> ClientRead:
        """Compatibility observation without event requests (decision 118)."""
        return self.observe(operation_id, timeout=timeout)

    def version(self) -> ClientRead:
        return self._legacy_read("/api/v1/version")

    def health(self) -> MetadataRead:
        return self.read("/api/v1/health")

    @staticmethod
    def _catalog_params(query: CatalogQuery) -> dict[str, Any]:
        aliases = {"repository_type": "type", "tags_all": "tag_all", "tags_any": "tag_any"}
        return {
            aliases.get(key, key): value
            for key, value in query.wire_filters().items()
            if value is not None and value != []
        }

    @staticmethod
    def _catalog_path(identity: RepositoryIdentity) -> str:
        return f"/api/v1/catalog/repositories/{identity.type}/{identity.namespace}/{identity.name}"

    @staticmethod
    def _catalog_exact(
        revision_scope: Literal["current", "retained"],
        commit_sha: str | None,
        publication_id: str | None,
    ) -> dict[str, Any]:
        CatalogQuery(revision_scope=revision_scope)
        if (commit_sha is None) != (publication_id is None):
            message = "Catalog detail requires both commit SHA and publication ID"
            raise ConfigurationError.single(message, code="HFARG002")
        if commit_sha is None or publication_id is None:
            return {"revision_scope": revision_scope}
        try:
            sha, publication = CommitSha(commit_sha), PublicationId(publication_id)
        except ValueError:
            message = "Invalid exact catalog publication identity"
            raise ConfigurationError.single(message, code="HFARG001") from None
        return {"revision_scope": revision_scope, "commit_sha": sha, "publication_id": publication}

    def catalog_search(
        self,
        query: CatalogQuery = _DEFAULT_CATALOG_QUERY,
    ) -> CatalogRead[CatalogSearchPayload]:
        return validate_catalog(
            self.read("/api/v1/catalog/search", self._catalog_params(query)),
            QualifiedCatalogSearchPayload
            if self.config.read_profile == "target-qualified"
            else CatalogSearchPayload,
            "catalog.search",
        )

    def catalog_facets(
        self,
        facet: Facet,
        query: CatalogQuery = _DEFAULT_CATALOG_QUERY,
    ) -> CatalogRead[CatalogFacetPayload]:
        if type(facet) is not str or facet not in {
            "tag",
            "format",
            "quantization_method",
            "quantization",
        }:
            message = "Invalid catalog facet"
            raise ConfigurationError.single(message, code="HFARG002")
        return validate_catalog(
            self.read("/api/v1/catalog/facets", self._catalog_params(query) | {"facet": facet}),
            CatalogFacetPayload,
            "catalog.facets",
        )

    def catalog_entry(
        self,
        identity: RepositoryIdentity,
        *,
        revision_scope: Literal["current", "retained"] = "current",
        commit_sha: str | None = None,
        publication_id: str | None = None,
    ) -> CatalogRead[CatalogDetailPayload] | CatalogRead[QualifiedCatalogDetailPayload]:
        params = self._catalog_exact(revision_scope, commit_sha, publication_id)
        response = self.read(self._catalog_path(identity), params)
        if isinstance(response, ClientQualifiedRead):
            qualified = validate_catalog(response, QualifiedCatalogDetailPayload, "catalog.detail")
            if qualified.payload is not None and (
                qualified.payload.entry.repository_type,
                qualified.payload.entry.repository_id,
            ) != (identity.type, identity.id):
                raise ClientProtocolError
            return qualified
        found = validate_catalog(
            response,
            CatalogDetailPayload,
            "catalog.detail",
        )
        if found.payload is not None and (
            (found.payload.entry.repository_type, found.payload.entry.repository_id)
            != (identity.type, identity.id)
            or (
                commit_sha is not None
                and any(
                    (item.commit_sha, item.publication_id) != (commit_sha, publication_id)
                    for item in found.payload.observations
                )
            )
        ):
            raise ClientProtocolError
        return found

    def catalog_variants(  # noqa: PLR0913 - paired exact publication and page fields
        self,
        identity: RepositoryIdentity,
        *,
        revision_scope: Literal["current", "retained"] = "current",
        commit_sha: str | None = None,
        publication_id: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> CatalogRead[CatalogVariantsPayload]:
        if identity.type != "model":
            message = "Catalog variants requires a model identity"
            raise ConfigurationError.single(message, code="HFARG002")
        params = self._catalog_exact(revision_scope, commit_sha, publication_id)
        page = CatalogQuery(limit=limit, cursor=cursor)
        params |= {
            key: value
            for key, value in {"limit": page.limit, "cursor": page.cursor}.items()
            if value is not None
        }
        found = validate_catalog(
            self.read(self._catalog_path(identity) + "/variants", params),
            CatalogVariantsPayload,
            "catalog.variants",
        )
        if (
            found.payload is not None
            and commit_sha is not None
            and any(
                (item.commit_sha, item.publication_id) != (commit_sha, publication_id)
                for item in found.payload.entries
            )
        ):
            raise ClientProtocolError
        return found

    def _catalog_page_size(self, limit: int | None) -> int:
        return (
            limit
            if limit is not None
            else min(100, self._capabilities.max_page_size if self._capabilities else 100)
        )

    def iter_catalog_search(
        self,
        query: CatalogQuery = _DEFAULT_CATALOG_QUERY,
    ) -> Iterator[CatalogRead[CatalogSearchPayload]]:
        return walk_catalog(
            lambda cursor: self.catalog_search(query.with_cursor(cursor)),
            maximum_pages=self.config.max_pages,
            maximum_bytes=self.config.max_response_bytes,
            page_size=self._catalog_page_size(query.limit),
            initial_cursor=query.cursor,
        )

    def iter_catalog_facets(
        self,
        facet: Facet,
        query: CatalogQuery = _DEFAULT_CATALOG_QUERY,
    ) -> Iterator[CatalogRead[CatalogFacetPayload]]:
        return walk_catalog(
            lambda cursor: self.catalog_facets(facet, query.with_cursor(cursor)),
            maximum_pages=self.config.max_pages,
            maximum_bytes=self.config.max_response_bytes,
            page_size=self._catalog_page_size(query.limit),
            initial_cursor=query.cursor,
        )

    def iter_catalog_variants(
        self,
        identity: RepositoryIdentity,
        *,
        revision_scope: Literal["current", "retained"] = "current",
        commit_sha: str | None = None,
        publication_id: str | None = None,
        limit: int | None = None,
    ) -> Iterator[CatalogRead[CatalogVariantsPayload]]:
        return walk_catalog(
            lambda cursor: self.catalog_variants(
                identity,
                revision_scope=revision_scope,
                commit_sha=commit_sha,
                publication_id=publication_id,
                limit=limit,
                cursor=cursor,
            ),
            maximum_pages=self.config.max_pages,
            maximum_bytes=self.config.max_response_bytes,
            page_size=self._catalog_page_size(limit),
        )

    def catalog_refresh(
        self,
        request: CatalogRefreshRequest,
        *,
        key: str | None = None,
        on_key: Callable[[str], None] | None = None,
    ) -> Submission:
        return self.submit("/api/v1/catalog/refreshes", asdict(request), key=key, on_key=on_key)

    def catalog_refresh_result(self, operation_id: str) -> RefreshRead:
        identifier = self._identifier(operation_id)
        result = self.result(identifier)
        if self._operations[identifier].route != "/api/v1/catalog/refreshes":
            raise ClientProtocolError
        return RefreshRead(result, validate_refresh(result))

    def validate_installed(self) -> ClientRead:
        return self._validation({})

    @staticmethod
    def _candidate_text(content: str) -> str:
        try:
            if (
                not isinstance(content, str)
                or not 0 < len(content.encode("utf-8")) <= _MAX_CANDIDATE_BYTES
            ):
                raise ClientProtocolError
        except UnicodeError:
            raise ClientProtocolError from None
        return content

    def validate_candidate(self, content: str) -> ClientRead:
        """Send bounded content only; the client never interprets a server pathname."""
        return self._validation({"candidate": self._candidate_text(content)})

    def plan_candidate(
        self,
        content: str,
        selectors: Sequence[str] = (),
        *,
        key: str | None = None,
        on_key: Callable[[str], None] | None = None,
    ) -> Submission:
        """Exact content and canonical server selectors bind one non-replaying job."""
        return self.submit(
            "/api/v1/plans",
            {"candidate": self._candidate_text(content), "selectors": list(selectors)},
            key=key,
            on_key=on_key,
        )

    def _validation(self, body: Mapping[str, Any]) -> ClientRead:
        payload, _ = self._exchange("POST", "/api/v1/config/validate", body=body)
        try:
            result = ClientRead.model_validate(payload)
        except ValueError, HfcacheError:
            raise ClientProtocolError from None
        self._identity(result.archive_id)
        if result.next_cursor is not None:
            raise ClientProtocolError
        return result
