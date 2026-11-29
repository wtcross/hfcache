"""Authenticated bounded query and command adapters; importing creates no listener.

Decisions 113-117 and docs/api.md and docs/server.md keep archive authority behind typed services,
durable admission, and the shared guarded execution lane.
"""

import asyncio
import base64
import hashlib
import ipaddress
import json
import logging
import math
import re
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast, override
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBearer
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from hfcache.api.auth import (
    AdminCapability,
    AuthenticationMethod,
    Capability,
    CredentialRegistry,
    load_credentials,
    require_admin_capability,
    require_capability,
)
from hfcache.api.basic import load_basic_provider
from hfcache.api.catalog import install_catalog_routes
from hfcache.api.catalog_refresh import install_catalog_refresh_route
from hfcache.api.commands import install_command_routes
from hfcache.api.configuration import install_configuration_route
from hfcache.api.durable_jobs import TARGET_MUTATIONS as TARGET_JOB_MUTATIONS
from hfcache.api.durable_jobs import install_job_routes
from hfcache.api.host_actions import VALIDATIONS, install_host_action_routes
from hfcache.api.host_routes import OBSERVER_STOPS, SCHEDULE_CHANGES
from hfcache.api.host_status import HostHelper, install_host_status_route, open_host_helper
from hfcache.api.indexed_reads import install_indexed_routes
from hfcache.api.intent_routes import install_intent_routes
from hfcache.api.job_schedules import install_schedule_routes, is_schedule_mutation
from hfcache.api.job_streams import JobStreamLimits, JobStreams
from hfcache.api.library import MUTATIONS as LIBRARY_MUTATIONS
from hfcache.api.library import install_library_routes
from hfcache.api.lifecycle import MetadataPool, instance_lock
from hfcache.api.maintenance import install_maintenance_routes
from hfcache.api.models import ApiProblem, OperationView, PageQuery, ReadResponse
from hfcache.api.operations import OperationLimits, OperationReceipt, OperationStore
from hfcache.api.qualified_reads import install_qualified_routes
from hfcache.api.runner import OperationRunner
from hfcache.api.storage_targets import (
    install_storage_routes,
    is_storage_mutation,
    validate_storage_mutation_path,
)
from hfcache.api.ui_assets import capture_assets
from hfcache.api.ui_serving import (
    STREAM_DEADLINE_SECONDS,
    UI_CSP,
    UI_PERMISSIONS,
    UiResponse,
    UiStreams,
    bootstrap_bytes,
    is_repository_navigation,
)
from hfcache.authority_selection import startup_selection
from hfcache.card_models import RepositoryCardRead
from hfcache.catalog_models import MAXIMUM_CARD_RECORD_BYTES
from hfcache.errors import (
    AuthenticationError,
    AuthorizationError,
    CodedError,
    ConfigurationError,
    HfcacheError,
    HostAdministrationUnavailableError,
    IntegrityError,
    OperationError,
    RequestError,
    SafetyError,
)
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity, RunId
from hfcache.json_encoding import JsonLimitError, bounded_json_bytes, bounded_json_size
from hfcache.logging import configure_daemon
from hfcache.metadata import QueryBounds
from hfcache.qualified_read_models import QualifiedRead, QualifiedReadProfile
from hfcache.read_models import READ_CAPABILITIES, IndexedRead, ReadProfile
from hfcache.redaction import RedactionSnapshot, is_sanitized_json, sanitize
from hfcache.reporting import Envelope, RuntimeVersions
from hfcache.server_config import InstalledPolicy, PolicySnapshot, ServerConfig
from hfcache.services.catalog_queries import CatalogQueries
from hfcache.services.context import ExecutionContext, ServiceResult
from hfcache.services.queries import LocalQueries, PublicationQuery, RepositoryQuery, query_version
from hfcache.ui_models import UiAuthority
from hfcache.url_paths import uri_path
from hfcache.verification_protocol import VerificationClient

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Coroutine, Iterator

    from starlette.types import ASGIApp, Message, Receive, Scope, Send

    from hfcache.api.auth import Principal
    from hfcache.api.basic import BasicProvider
    from hfcache.api.lifecycle import HeldInstanceLock
    from hfcache.authority_fencing import AuthorityMaintenanceGuard
    from hfcache.config import ApplicationConfig
    from hfcache.job_state import JobState
    from hfcache.library_state import LibraryState
    from hfcache.native_issuer_fixture import HeldNativeIssuerFixtureStartup
    from hfcache.services.indexed_queries import IndexedQueries, IndexedResult
    from hfcache.services.mcp_queries import QueryPage
    from hfcache.services.qualified_queries import QualifiedQueries, QualifiedResult
    from hfcache.services.queries import MetadataQueries
    from hfcache.storage_models import StorageProviderPolicy
    from hfcache.verification_protocol import VerificationDelegate

PREFIX = "/api/v1"
_CHUNK = 8192
_MAX_QUERY_BYTES = 8192
_MAX_HEADER_BYTES = 32768
_MAX_AUTHORIZATION_BYTES = 8192
_MAX_LIMIT_DIGITS = 5
_MAX_SELECTORS = 100
_MAX_SELECTOR_BYTES = 256
_MAX_OFFSET_DIGITS = 10
_MAX_JSON_DEPTH = 32


@dataclass(frozen=True, slots=True)
class _PreparedRead[T]:
    payload: T
    body: bytes
    redaction: RedactionSnapshot


def _indexed_body_bytes(body: dict[str, Any], *, payload_bytes: int | None, limit: int) -> bytes:
    """Reuse the exact size of a faithfully copied immutable cached payload."""
    if payload_bytes is None:
        return bounded_json_bytes(body, limit=limit)
    if type(payload_bytes) is not int or payload_bytes < len("{}"):
        message = "Indexed payload size proof is invalid"
        raise ValueError(message)
    # ServiceResult.data and Pydantic JSON mode preserve the cache's closed,
    # finite JSON leaves. This worker owns the rendered body until it is sealed.
    metadata = {**body, "envelope": {**body["envelope"], "data": None}}
    metadata_bytes = bounded_json_size(metadata, limit=max(0, limit - payload_bytes + 4))
    encoded = json.dumps(body, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode(
        "ascii"
    )
    if len(encoded) != metadata_bytes + payload_bytes - 4:
        message = "Indexed payload changed while encoding"
        raise ValueError(message)
    return encoded


def _qualified_body_bytes(body: dict[str, Any], payload_json: bytes, *, limit: int) -> bytes:
    """Fill the envelope's data field structurally from an admitted immutable encoding."""
    metadata = bounded_json_size(body, limit=max(0, limit - len(payload_json) + 4))

    def object_parts(
        value: dict[str, Any], slot: str, replacement: Iterator[bytes]
    ) -> Iterator[bytes]:
        yield b"{"
        for position, (key, item) in enumerate(value.items()):
            if position:
                yield b","
            yield json.encoder.encode_basestring_ascii(key).encode("ascii")
            yield b":"
            if key == slot:
                yield from replacement
            else:
                yield json.dumps(
                    item, separators=(",", ":"), ensure_ascii=True, allow_nan=False
                ).encode("ascii")
        yield b"}"

    envelope = object_parts(body["envelope"], "data", iter((payload_json,)))
    encoded = b"".join(object_parts(body, "envelope", envelope))
    if len(encoded) != metadata + len(payload_json) - len("null"):
        message = "Qualified payload changed while encoding"
        raise ValueError(message)
    return encoded


def _unique_pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in items:
        if key in result:
            raise RequestError
        result[key] = value
    return result


def _invalid_constant(_: str) -> None:
    raise RequestError


def _check_json_strings(value: object, depth: int = 0) -> None:
    if depth > _MAX_JSON_DEPTH:
        raise RequestError
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, float) and not math.isfinite(value):
        raise RequestError
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_json_strings(key, depth + 1)
            _check_json_strings(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _check_json_strings(item, depth + 1)


async def _json_body(
    receive: Receive, maximum: int, headers: list[tuple[bytes, bytes]]
) -> bytes | None:
    types = [value for key, value in headers if key.lower() == b"content-type"]
    if len(types) != 1 or any(key.lower() == b"content-encoding" for key, _ in headers):
        raise RequestError
    parts = [part.strip().lower() for part in types[0].decode("latin1").split(";")]
    if parts[0] != "application/json" or (
        len(parts) > 1 and parts[1:] not in (["charset=utf-8"], ['charset="utf-8"'])
    ):
        raise RequestError
    body = bytearray()
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        part = message.get("body", b"")
        if len(body) + len(part) > maximum:
            raise RequestError(status_code=413)
        body.extend(part)
        if not message.get("more_body", False):
            return bytes(body)


def _parse_object(body: bytes) -> dict[str, Any]:
    try:
        value = json.loads(
            body.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant
        )
        _check_json_strings(value)
    except ValueError, UnicodeError, RecursionError:
        raise RequestError from None
    if not isinstance(value, dict):
        raise RequestError
    return value


async def _empty_body(receive: Receive, maximum: int) -> bool:
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return False
        size += len(message.get("body", b""))
        if size > maximum:
            raise RequestError(status_code=413)
        if not message.get("more_body", False):
            break
    if size:
        raise RequestError
    return True


async def _finish_owned(work: Coroutine[Any, Any, None]) -> None:
    """Delay lifespan cancellation until owned domain and metadata work has joined."""
    joining = asyncio.create_task(work)
    cancelled = False
    while not joining.done():
        try:
            await asyncio.shield(joining)
        except asyncio.CancelledError:
            cancelled = True
    joining.result()
    if cancelled:
        raise asyncio.CancelledError


def _problem(context: ExecutionContext, error: HfcacheError) -> JSONResponse:
    problem = error.problems[0]
    status = getattr(error, "status_code", None)
    if status is None:
        status = {
            "HFAPI005": 503,
            "HFAPI007": 404,
            "HFAPI008": 500,
            "HFAPI009": 503,
            "HFAPI024": 503,
            "HFAPI011": 503,
            "HFARG004": 404,
            "HFARG001": 422,
            "HFARG002": 422,
        }.get(problem.code)
    if status is None:
        status = 409 if problem.code.startswith("HFVER") else 503
    # An artifact's message/context may contain attacker-controlled strings;
    # transport errors expose stable shape only, not domain input or tracebacks.
    messages = {
        401: "Not authenticated",
        403: "Forbidden",
        404: "Not found",
        409: "Metadata is stale or inconsistent",
        413: "Request or response exceeds its limit",
        422: "Invalid request",
        429: "Authentication work is temporarily unavailable",
        500: "Internal server error",
        503: "Service unavailable",
    }
    payload = ApiProblem(
        request_id=context.request_id or "",
        code=problem.code,
        message={
            "HFAPI013": "Operation history is missing or expired; execution is unknown",
            "HFAPI014": "Operation history is unavailable or full",
            "HFAPI015": "Operation state is incomplete or uncertain",
            "HFAPI024": "Read index is initializing",
        }.get(problem.code, messages.get(status, "Invalid request")),
        exit_code=int(error.exit_code),
    )
    return JSONResponse(
        payload.model_dump(), status_code=status, headers=dict(getattr(error, "headers", {}))
    )


def _native_unix(scope: Scope) -> bool:
    """Corroborate the supported Uvicorn Unix scope without caller headers."""
    local = scope.get("server")
    if scope.get("client") is not None or not isinstance(local, tuple):
        return False
    match local:
        case (str() as pathname, None):
            return (
                pathname.startswith("/")
                and pathname != "/"
                and all(character.isprintable() for character in pathname)
            )
        case _:
            return False


class _BasicDescription(HTTPBasic):
    """Describe the outer provider without parsing or retaining its UTF-8 password."""

    @override
    async def __call__(self, request: Request) -> None:
        # HTTPBasic's framework decoder is ASCII-only. Authentication and all
        # unsafe-request checks already completed in Boundary before routing.
        del request


class Boundary:
    """Authenticate before routing/validation and contain every HTTP error surface."""

    def __init__(self, app: ASGIApp, *, owner: FastAPI, server: ServerConfig) -> None:
        self.app, self.owner, self.server = app, owner, server

    def project_path(self, scope: Scope) -> tuple[str, str]:
        """Resolve public/native spellings even when a prefix overlaps an interface."""
        path, public_root = scope["path"], self.server.listener.root_path

        def interface(value: str) -> bool:
            return (
                value in {PREFIX, "/api/v2", "/api/v3"}
                or value.startswith((PREFIX + "/", "/api/v2/", "/api/v3/"))
                or (value == "/mcp" or value.startswith("/mcp/"))
                or (value == "/ui" or value.startswith("/ui/"))
            )

        prefixed = bool(public_root and path.startswith(public_root + "/"))
        public_path = path[len(public_root) :] if prefixed else path
        if prefixed and interface(public_path):
            return public_path, public_root
        if _native_unix(scope) and interface(path):
            return path, ""
        return (public_path, public_root) if prefixed else (path, "")

    def is_mcp(self, scope: Scope) -> bool:
        path, _ = self.project_path(scope)
        return self.server.mcp_enabled and (path == "/mcp" or path.startswith("/mcp/"))

    def is_ui(self, scope: Scope) -> bool:
        path, _ = self.project_path(scope)
        return self.server.web.enabled and (path == "/ui" or path.startswith("/ui/"))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:  # noqa: PLR0912, PLR0915 - one authenticated request/lease lifetime
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return
        context = ExecutionContext.new_request()
        state = scope.setdefault("state", {})
        state["execution_context"], state["metadata_leases"] = context, []
        ui = self.is_ui(scope)
        if ui:
            state["ui_response_class"] = "ui_error"
        started = False
        mcp_lease = None
        ui_deadline = None

        async def safe_send(message: Message) -> None:
            nonlocal started, ui_deadline
            if message["type"] == "http.response.start":
                started = True
                protected = {
                    b"x-request-id",
                    b"cache-control",
                    b"x-content-type-options",
                    b"content-security-policy",
                }
                if ui:
                    protected.update((b"referrer-policy", b"permissions-policy"))
                headers = [
                    (name, value)
                    for name, value in message.get("headers", [])
                    if name.lower() not in protected
                ]
                headers.extend(
                    (
                        (b"x-request-id", (context.request_id or "").encode()),
                        (
                            b"cache-control",
                            b"private, max-age=3600, immutable"
                            if ui and state.get("ui_response_class") == "ui_asset_private"
                            else b"no-store",
                        ),
                        (b"x-content-type-options", b"nosniff"),
                        (
                            b"content-security-policy",
                            UI_CSP.encode() if ui else b"frame-ancestors 'none'",
                        ),
                    )
                )
                if ui:
                    headers.extend(
                        (
                            (b"referrer-policy", b"no-referrer"),
                            (b"permissions-policy", UI_PERMISSIONS.encode()),
                        )
                    )
                message = dict(message) | {"headers": headers}
            if ui and message["type"] == "http.response.body" and scope["method"] == "HEAD":
                message = dict(message) | {"body": b"", "more_body": False}
            if ui:
                if ui_deadline is None:
                    ui_deadline = asyncio.get_running_loop().time() + STREAM_DEADLINE_SECONDS
                async with asyncio.timeout_at(ui_deadline):
                    await send(message)
            else:
                await send(message)

        with context.activate():
            try:
                principal = await self.authenticate(scope)
                self.validate_work_bounds(scope)
                mcp = self.is_mcp(scope)
                require_capability(principal, Capability.MCP_READ if mcp else Capability.READ)
                state["principal"] = principal
                if principal.authentication_method is AuthenticationMethod.BASIC:
                    self.validate_basic_csrf(scope)
                if mcp:
                    transport = self.owner.state.mcp_transport
                    transport.acquire()
                    mcp_lease = state["mcp_transport_lease"] = transport
                body = await self.request_body(scope, receive, principal)
                if body is None:
                    return
                if mcp and self.project_path(scope)[0] == "/mcp":
                    # A relative, trusted location preserves TLS and never reflects
                    # a caller Host, query, forwarding header or bearer value.
                    response = RedirectResponse(
                        uri_path(scope["root_path"] + "/mcp/"), status_code=307
                    )
                    await response(scope, receive, safe_send)
                    return

                delivered = False

                async def replay() -> Message:
                    nonlocal delivered
                    if not delivered:
                        delivered = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    return await receive()

                await self.app(scope, replay, safe_send)
            except AuthenticationError:
                if not started:
                    if ui:
                        state["ui_response_class"] = "ui_error"
                    error = AuthenticationError(challenge=self.challenge(scope))
                    await _problem(context, error)(scope, receive, safe_send)
            except HfcacheError as exc:
                if not started:
                    if ui:
                        state["ui_response_class"] = "ui_error"
                    await _problem(context, exc)(scope, receive, safe_send)
            except CodedError as exc:
                if not started:
                    if ui:
                        state["ui_response_class"] = "ui_error"
                    await _problem(context, RequestError(code=exc.code))(scope, receive, safe_send)
            except Exception:  # noqa: BLE001 - outer transport boundary never returns raw tracebacks
                if not started:
                    if ui:
                        state["ui_response_class"] = "ui_error"
                    error = SafetyError.single("unexpected API failure", code="HFAPI008")
                    await _problem(context, error)(scope, receive, safe_send)
            finally:
                for lease in state.pop("metadata_leases", ()):
                    lease.finish_request()
                if mcp_lease is not None:
                    state.pop("mcp_transport_lease", None)
                    mcp_lease.release()

    async def request_body(  # noqa: PLR0912 - fixed command and schedule security ordering
        self, scope: Scope, receive: Receive, principal: Principal
    ) -> bytes | None:
        path, _ = self.project_path(scope)
        schedule_mutation = is_schedule_mutation(scope["method"], path)
        storage_mutation = is_storage_mutation(scope["method"], path)
        # Starlette's terminal $ can match before one final LF. Authorize its
        # matching target-job mutation, then reject the malformed alias.
        canonical = path.removesuffix("\n")
        target_job_mutation = scope["method"] == "POST" and canonical in TARGET_JOB_MUTATIONS
        command = (
            storage_mutation
            or schedule_mutation
            or target_job_mutation
            or (
                scope["method"] == "POST"
                and path in getattr(self.owner.state, "command_routes", ())
            )
        )
        if schedule_mutation or storage_mutation:
            require_admin_capability(principal, AdminCapability.CONFIG_WRITE)
        if storage_mutation:
            validate_storage_mutation_path(path)
        administration = {
            PREFIX + "/config/applications": AdminCapability.CONFIG_WRITE,
            **dict.fromkeys(LIBRARY_MUTATIONS, AdminCapability.CONFIG_WRITE),
            SCHEDULE_CHANGES: AdminCapability.SCHEDULE_WRITE,
            VALIDATIONS: AdminCapability.SCHEDULE_WRITE,
            OBSERVER_STOPS: AdminCapability.OBSERVER_STOP,
        }
        if (
            command
            and path == PREFIX + "/operations/intent/retire"
            and principal.authentication_method is not AuthenticationMethod.BASIC
        ):
            raise AuthorizationError
        if command and path in administration:
            require_admin_capability(principal, administration[path])
        if command and (canonical if target_job_mutation else path) in getattr(
            self.owner.state, "writer_routes", {PREFIX + "/syncs", PREFIX + "/verifications"}
        ):
            require_capability(principal, Capability.WRITE)
        if target_job_mutation and path != canonical:
            raise RequestError
        if (
            command
            and path == PREFIX + "/archive/initializations"
            and not self.server.maintenance_enabled
        ):
            raise AuthorizationError
        self.validate_transport(scope)
        if self.is_mcp(scope):
            if scope.get("query_string"):
                raise RequestError
            if scope["method"] == "POST":
                body = await _json_body(
                    receive, self.server.limits.max_request_bytes, scope["headers"]
                )
                if body is not None:
                    _parse_object(body)
                return body
            return b"" if await _empty_body(receive, self.server.limits.max_request_bytes) else None
        if not command:
            return b"" if await _empty_body(receive, self.server.limits.max_request_bytes) else None
        if schedule_mutation and scope["method"] == "DELETE":
            return b"" if await _empty_body(receive, self.server.limits.max_request_bytes) else None
        body = await _json_body(receive, self.server.limits.max_request_bytes, scope["headers"])
        if body is None:
            return None
        submitted = _parse_object(body)
        scope["state"]["json_body"] = submitted
        if "managed" in submitted and path in {PREFIX + "/plans", PREFIX + "/config/validate"}:
            # Classify the closed request form before expensive typed validation,
            # preserving old installed/literal authority and error ordering.
            require_admin_capability(principal, AdminCapability.CONFIG_WRITE)
        if "candidate" in submitted or (
            path == PREFIX + "/diagnostics" and submitted.get("read_only") is not True
        ):
            require_capability(principal, Capability.WRITE)
        return body

    def challenge(self, scope: Scope) -> Literal["bearer", "basic", "both"]:
        if self.is_ui(scope):
            return "basic"
        if self.is_mcp(scope) or self.server.basic is None:
            return "bearer"
        values = [value for name, value in scope["headers"] if name.lower() == b"authorization"]
        if any(value.partition(b" ")[0].lower() == b"basic" for value in values):
            return "basic"
        return "both" if not values and self.server.basic is not None else "bearer"

    async def authenticate(self, scope: Scope) -> Principal:
        registry = getattr(self.owner.state, "credentials", None)
        if registry is None:
            message = "service is not started"
            raise SafetyError.single(message, code="HFAPI009")
        values = [
            value.decode("latin1")
            for key, value in scope["headers"]
            if key.lower() == b"authorization"
        ]
        if len(values) > 1 or (values and len(values[0]) > _MAX_AUTHORIZATION_BYTES):
            raise AuthenticationError
        authorization = values[0] if values else None
        mcp = self.is_mcp(scope)
        if self.is_ui(scope) and (
            authorization is None or authorization.partition(" ")[0].lower() != "basic"
        ):
            raise AuthenticationError
        if authorization is not None and authorization.partition(" ")[0].lower() == "basic":
            provider: BasicProvider | None = getattr(self.owner.state, "basic_provider", None)
            if mcp or self.server.basic is None or provider is None:
                raise AuthenticationError
            self.validate_work_bounds(scope)
            self.validate_basic_channel(scope)
            return await provider.authenticate(authorization)
        return registry.authenticate(authorization, interface="mcp" if mcp else "rest")

    def validate_work_bounds(self, scope: Scope) -> None:
        """Bound request work; configured Basic checks before expensive verification."""
        headers = scope["headers"]
        if (
            sum(len(name) + len(value) for name, value in headers) > _MAX_HEADER_BYTES
            or len(scope.get("query_string", b"")) > _MAX_QUERY_BYTES
        ):
            raise RequestError(status_code=413)
        lengths = [value for name, value in headers if name.lower() == b"content-length"]
        if len(lengths) > 1:
            raise RequestError
        if lengths:
            length = lengths[0]
            if not length.isascii() or not length.isdigit():
                raise RequestError
            if (
                len(length) > _MAX_OFFSET_DIGITS
                or int(length) > self.server.limits.max_request_bytes
            ):
                raise RequestError(status_code=413)

    def validate_proxy_proof(self, scope: Scope) -> None:
        if not self.server.listener.proxy_tls or _native_unix(scope):
            return
        client = scope.get("client")
        try:
            peer = ipaddress.ip_address(client[0]) if client else None
        except ValueError:
            raise RequestError(code="HFAPI010", status_code=403) from None
        forwarded = [
            value for name, value in scope["headers"] if name.lower() == b"x-forwarded-proto"
        ]
        trusted = peer is not None and any(
            peer in ipaddress.ip_network(network)
            for network in self.server.listener.trusted_proxies
        )
        if not trusted or forwarded != [b"https"]:
            raise RequestError(code="HFAPI010", status_code=403)

    def validate_basic_channel(self, scope: Scope) -> None:
        if _native_unix(scope):
            return
        if self.server.listener.proxy_tls:
            self.validate_proxy_proof(scope)
            return
        if scope.get("scheme") == "https":
            return
        client = scope.get("client")
        try:
            peer = ipaddress.ip_address(client[0]) if client else None
        except ValueError:
            peer = None
        if peer is None or not peer.is_loopback:
            raise RequestError(code="HFAPI010", status_code=403)

    def validate_basic_csrf(self, scope: Scope) -> None:
        if scope["method"] in {"GET", "HEAD"}:
            return
        basic = self.server.basic
        headers = scope["headers"]
        origins = [value.decode("latin1") for name, value in headers if name.lower() == b"origin"]
        intent = [value for name, value in headers if name.lower() == b"x-hfcache-request"]
        types = [
            value.decode("latin1") for name, value in headers if name.lower() == b"content-type"
        ]
        parts = [part.strip().lower() for part in types[0].split(";")] if len(types) == 1 else []
        if (
            basic is None
            or origins != [basic.origin]
            or intent != [b"1"]
            or not parts
            or parts[0] != "application/json"
            or (len(parts) > 1 and parts[1:] not in (["charset=utf-8"], ['charset="utf-8"']))
            or any(name.lower() == b"content-encoding" for name, _ in headers)
        ):
            raise RequestError(code="HFAPI010", status_code=403)

    def validate_root_path(self, scope: Scope) -> None:
        public_root = self.server.listener.root_path
        _, effective_root = self.project_path(scope)
        if public_root and not effective_root and not _native_unix(scope):
            raise RequestError(code="HFAPI007", status_code=404)
        # Decision 123: corroborated native clients need no public proxy prefix.
        # Never derive this trust or emitted links from forwarding headers.
        scope["root_path"] = effective_root

    def validate_transport(self, scope: Scope) -> None:  # noqa: PLR0912 - coupled pre-routing security checks
        headers = scope["headers"]
        if sum(len(key) + len(value) for key, value in headers) > _MAX_HEADER_BYTES:
            raise RequestError(status_code=413)
        values = {key.lower(): value.decode("latin1") for key, value in headers}
        hosts = [value for key, value in headers if key.lower() == b"host"]
        if len(hosts) != 1:
            raise RequestError(code="HFAPI010", status_code=400)
        host = hosts[0].decode("latin1")
        if any(character in host for character in "/\\@?#") or any(
            not character.isprintable() or character.isspace() for character in host
        ):
            raise RequestError(code="HFAPI010", status_code=400)
        try:
            parsed = urlsplit("//" + host)
            port = parsed.port
        except ValueError:
            raise RequestError(code="HFAPI010", status_code=400) from None
        if (
            not parsed.hostname
            or host.endswith(":")
            or (host.count(":") > 1 and not host.startswith("["))
            or (port is not None and port < 1)
        ):
            raise RequestError(code="HFAPI010", status_code=400)
        name = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
        if name.lower() not in {item.lower() for item in self.server.listener.allowed_hosts}:
            raise RequestError(code="HFAPI010", status_code=400)
        origins = [value for key, value in headers if key.lower() == b"origin"]
        if len(origins) > 1:
            raise RequestError(code="HFAPI010", status_code=403)
        origin = values.get(b"origin")
        if origin is not None and origin not in self.server.listener.allowed_origins:
            raise RequestError(code="HFAPI010", status_code=403)
        query = scope.get("query_string", b"")
        if len(query) > _MAX_QUERY_BYTES:
            raise RequestError(status_code=413)
        self.validate_root_path(scope)
        self.validate_proxy_proof(scope)
        length = values.get(b"content-length")
        if sum(key.lower() == b"content-length" for key, _ in headers) > 1:
            raise RequestError
        if length is not None and (not length.isascii() or not length.isdigit()):
            raise RequestError
        if length is not None and len(length) > _MAX_OFFSET_DIGITS:
            raise RequestError(status_code=413)
        if length is not None and int(length) > self.server.limits.max_request_bytes:
            raise RequestError(status_code=413)


def _page_query(request: Request, server: ServerConfig, *, repositories: bool) -> PageQuery:
    allowed = {"limit", "cursor"} | ({"selector", "type"} if repositories else set())
    if set(request.query_params) - allowed:
        raise RequestError
    for key in allowed - {"selector"}:
        if len(request.query_params.getlist(key)) > 1:
            raise RequestError
    limit = request.query_params.get("limit", str(min(100, server.limits.max_page_size)))
    if not limit.isascii() or not limit.isdecimal() or len(limit) > _MAX_LIMIT_DIGITS:
        raise RequestError
    selectors = tuple(request.query_params.getlist("selector"))
    if len(selectors) > _MAX_SELECTORS or any(
        len(value) > _MAX_SELECTOR_BYTES for value in selectors
    ):
        raise RequestError
    try:
        page = PageQuery.model_validate(
            {
                "limit": int(limit),
                "cursor": request.query_params.get("cursor"),
                "selectors": selectors,
                "repository_type": request.query_params.get("type"),
            }
        )
    except ValidationError:
        raise RequestError from None
    if page.limit > server.limits.max_page_size:
        raise RequestError
    return page


def _no_query(request: Request) -> None:
    if request.query_params:
        raise RequestError


def _paginate(items: list[Any], page: PageQuery, *, key: str) -> tuple[list[Any], str | None]:
    digest = hashlib.sha256(key.encode())
    for chunk in _encoded(cast("dict[str, Any]", sanitize({"items": items}))):
        digest.update(chunk)
    scope = digest.hexdigest()[:24]
    offset = 0
    if page.cursor:
        try:
            decoded = base64.b64decode(page.cursor, altchars=b"-_", validate=True).decode("ascii")
            found, raw_offset = decoded.split(":")
            if not raw_offset.isdecimal() or len(raw_offset) > _MAX_OFFSET_DIGITS:
                raise RequestError
            offset = int(raw_offset)
        except ValueError, UnicodeError:
            raise RequestError from None
        if found != scope:
            raise RequestError(code="HFAPI007", status_code=409)
        if offset > len(items):
            raise RequestError(code="HFAPI007", status_code=409)
    end = offset + page.limit
    cursor = (
        base64.urlsafe_b64encode(f"{scope}:{end}".encode()).decode() if end < len(items) else None
    )
    return items[offset:end], cursor


def _encoded(payload: dict[str, Any]) -> Iterator[bytes]:
    buffer = bytearray()
    for piece in json.JSONEncoder(
        sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).iterencode(payload):
        for offset in range(0, len(piece), _CHUNK):
            raw = piece[offset : offset + _CHUNK].encode("ascii")
            capacity = _CHUNK - len(buffer)
            buffer.extend(raw[:capacity])
            if len(buffer) == _CHUNK:
                yield bytes(buffer)
                buffer.clear()
            buffer.extend(raw[capacity:])
    if buffer:
        yield bytes(buffer)


def create_app(  # noqa: PLR0913, PLR0915 - one injectable application factory
    server: ServerConfig,
    *,
    credentials: CredentialRegistry | None = None,
    policy: InstalledPolicy | None = None,
    query_factory: Callable[[ApplicationConfig], MetadataQueries] | None = None,
    instance_lock_path: Path | None = None,
    operation_store: OperationStore | None = None,
    verification_executor: VerificationDelegate | None = None,
    hub_token_file: Path | None = None,
    host_helper: HostHelper | None = None,
    library_state: LibraryState | None = None,
    job_state: JobState | None = None,
    job_stream_limits: JobStreamLimits | None = None,
    authority_maintenance: Callable[[HeldInstanceLock], AuthorityMaintenanceGuard] | None = None,
    _storage_provider_policy: StorageProviderPolicy | None = None,
    _native_issuer_fixture_startup: HeldNativeIssuerFixtureStartup | None = None,
) -> FastAPI:
    """Create routes only; lifespan owns all filesystem/startup effects."""

    if _native_issuer_fixture_startup is not None:
        from hfcache.native_issuer_fixture import (  # noqa: PLC0415
            HeldNativeIssuerFixtureStartup,
            NativeIssuerFixtureError,
        )

        if type(_native_issuer_fixture_startup) is not HeldNativeIssuerFixtureStartup:
            raise NativeIssuerFixtureError
        _native_issuer_fixture_startup.validate()
        if server is not _native_issuer_fixture_startup.policy or instance_lock_path is not None:
            raise NativeIssuerFixtureError(_native_issuer_fixture_startup)

    def factory(config: ApplicationConfig) -> MetadataQueries:
        if query_factory is not None:
            return query_factory(config)
        return LocalQueries(
            config,
            bounds=QueryBounds(
                maximum_entries=server.limits.max_scan_entries,
                maximum_artifact_bytes=server.limits.max_artifact_bytes,
                maximum_total_bytes=server.limits.max_artifact_bytes,
            ),
        )

    def notify_read_index(receipt: OperationReceipt, envelope: Envelope) -> None:
        reconciler = app.state.read_reconciler
        if reconciler is None:
            return
        from hfcache.read_hints import command_hint  # noqa: PLC0415 - indexed completion only

        if (hint := command_hint(receipt, envelope)) is not None:
            reconciler.hint(hint)

    @asynccontextmanager
    async def rest_lifespan(application: FastAPI) -> AsyncIterator[None]:  # noqa: PLR0912, PLR0915 - explicit partial-startup and owned-worker cleanup boundary
        startup_context = (
            instance_lock(instance_lock_path or Path("/run/hfcache/api.lock"))
            if _native_issuer_fixture_startup is None
            else _native_issuer_fixture_startup.borrow_original()
        )
        with startup_context as startup_lock:
            selection = (
                startup_selection(server, guarded_startup=startup_lock)
                if server.authority.profile == "legacy"
                and server.host_helper.enabled
                and server.host_helper.profile == "rootless"
                else startup_selection(server)
            )
            if _native_issuer_fixture_startup is not None and (
                selection is None or selection[0] != _native_issuer_fixture_startup.selection
            ):
                raise NativeIssuerFixtureError(_native_issuer_fixture_startup)
            configure_daemon(level=getattr(logging, server.log_level.upper()))
            basic = None
            capture = None
            ui_streams = None
            job_streams = None
            application.state.basic_provider = None
            application.state.ui_capture = None
            application.state.ui_streams = None
            application.state.job_streams = None
            owned_helper = None
            application.state.host_helper = None
            application.state.read_index = None
            application.state.indexed_queries = None
            application.state.read_profile = None
            application.state.qualified_queries = None
            application.state.qualified_profile = None
            application.state.storage_state = None
            application.state.storage_provider_policy = None
            storage_policy = None
            read_index = None
            owns_read_index = False
            selected_runtime = None
            effective_library, effective_jobs = library_state, job_state
            application.state.library_state = None
            application.state.job_state = None
            application.state.authority_runtime = None
            application.state.authority_profile = server.authority.profile
            application.state.ui_authority = UiAuthority(
                profile="legacy",
                archive_id=None,
                controller_id=None,
                generation=None,
                admission="unavailable",
            )
            try:
                application.state.credentials = credentials or load_credentials(server)
                basic = load_basic_provider(server.basic)
                application.state.basic_provider = basic
                application.state.protected_policy = policy or InstalledPolicy.open(server)
                application.state.policy = application.state.protected_policy
                if selection is not None:
                    from hfcache.authority_runtime import (  # noqa: PLC0415 - selected only
                        AuthorityRuntime,
                    )

                    if library_state is not None or job_state is not None:
                        message = (
                            "Selected authority owns its services; injected owners are forbidden"
                        )
                        raise ConfigurationError.single(message, code="HFCFG005")
                    selected_runtime = AuthorityRuntime(
                        server,
                        application.state.policy,
                        selection,
                        basic=basic,
                        credentials=application.state.credentials,
                        startup_lock=startup_lock,
                        hub_token_file=hub_token_file,
                        maintenance=authority_maintenance,
                    )
                    await _finish_owned(asyncio.to_thread(selected_runtime.open))
                    effective_library, effective_jobs = (
                        selected_runtime.library,
                        selected_runtime.jobs,
                    )
                    application.state.policy = selected_runtime.policy
                    application.state.authority_runtime = selected_runtime
                    identity = selected_runtime.marker.selection
                    if identity is None:
                        message = "Selected authority has no identity"
                        raise ConfigurationError.single(message, code="HFCFG005")
                    application.state.ui_authority = UiAuthority(
                        profile="database",
                        archive_id=identity.archive_id,
                        controller_id=identity.controller_id,
                        generation=identity.generation,
                        admission="open" if selected_runtime.marker.phase == "selected" else "held",
                    )
                if effective_library is not None:
                    bootstrap = effective_library.bootstrap
                    if (
                        bootstrap.storage.archive_root != application.state.policy.root
                        or bootstrap.storage.archive_id != application.state.policy.archive_id
                    ):
                        message = "Library bootstrap differs from the pinned archive"
                        raise ConfigurationError.single(message, code="HFCFG005")
                    application.state.library_state = effective_library
                if _storage_provider_policy is not None and library_state is None:
                    message = "Trusted storage fixture policy requires an injected Library owner"
                    raise ConfigurationError.single(message, code="HFCFG005")
                if server.storage_targets.profile == "database":
                    from hfcache.storage_policy import (  # noqa: PLC0415 - explicit startup opt-in
                        load_storage_provider_policy,
                    )
                    from hfcache.storage_state import (  # noqa: PLC0415 - selected SQL only
                        TargetState,
                    )

                    if effective_library is None:
                        message = "Storage resources require the selected Library controller"
                        raise ConfigurationError.single(message, code="HFCFG005")
                    policy_file = server.storage_targets.policy_file
                    storage_policy = (
                        _storage_provider_policy
                        if _storage_provider_policy is not None
                        else load_storage_provider_policy(policy_file)
                        if policy_file is not None
                        else None
                    )
                    application.state.storage_provider_policy = storage_policy
                    application.state.storage_state = TargetState(
                        effective_library.index, effective_library.bootstrap, storage_policy
                    )
                elif _storage_provider_policy is not None:
                    message = (
                        "Trusted storage fixture policy requires the explicit resource profile"
                    )
                    raise ConfigurationError.single(message, code="HFCFG005")
                if effective_jobs is not None:
                    if effective_library is None or effective_jobs.library is not effective_library:
                        message = "Jobs and Library must borrow the same controller authority"
                        raise ConfigurationError.single(message, code="HFCFG005")
                    application.state.job_state = effective_jobs
                application.state.hub_token_file = hub_token_file
                owned_helper = host_helper or open_host_helper(server)
                application.state.host_helper = owned_helper
                state_root = operation_store.root if operation_store else server.state_directory
                archive_root = application.state.policy.root
                if state_root.is_relative_to(archive_root) or archive_root.is_relative_to(
                    state_root
                ):
                    message = "operation state and archive storage must not overlap"
                    raise ConfigurationError.single(message, code="HFCFG005")
                if server.read_index.profile == "indexed":
                    from hfcache.read_database import ReadIndex  # noqa: PLC0415 - opt-in lifecycle

                    index_root = server.read_index.directory
                    if (
                        index_root is None
                        or index_root.is_relative_to(state_root)
                        or state_root.is_relative_to(index_root)
                    ):
                        message = "read index and operation state must not overlap"
                        raise ConfigurationError.single(message, code="HFCFG005")

                    async def start_read_index() -> None:
                        nonlocal read_index, owns_read_index
                        from hfcache.services.indexed_queries import (  # noqa: PLC0415 - opt-in reader
                            IndexedQueries,
                        )

                        if effective_library is not None:
                            if effective_library.index.config != server.read_index:
                                message = (
                                    "Library and read projection must share one controller profile"
                                )
                                raise ConfigurationError.single(message, code="HFCFG005")
                            read_index = effective_library.index
                        else:
                            read_index = await asyncio.to_thread(
                                ReadIndex,
                                server.read_index,
                                archive_root=archive_root,
                                archive_id=application.state.policy.archive_id,
                            )
                            owns_read_index = True
                        application.state.read_index = read_index
                        application.state.indexed_queries = await asyncio.to_thread(
                            IndexedQueries,
                            read_index,
                            archive_root,
                            server.limits.max_page_size,
                            server.limits.max_response_bytes,
                        )
                        if server.storage_targets.profile == "database":
                            from hfcache.services.qualified_queries import (  # noqa: PLC0415
                                QualifiedQueries,
                            )

                            qualified = QualifiedQueries(application.state.indexed_queries)
                            application.state.qualified_queries = qualified
                            application.state.qualified_profile = await asyncio.to_thread(
                                qualified.profile
                            )
                        application.state.read_profile = ReadProfile(
                            schema_version=2,
                            profile="indexed",
                            read_schema_version=2,
                            controller_id=cast("str", read_index.runtime["controller_id"]),
                            archive_id=application.state.policy.archive_id,
                            target_id="default",
                            capabilities=READ_CAPABILITIES,
                        )

                    await _finish_owned(start_read_index())
                if server.web.enabled:
                    from hfcache.wire_schema import (  # noqa: PLC0415 - enabled UI startup only
                        installed_source_digest,
                    )

                    private_roots = (
                        _native_issuer_fixture_startup.web_private_paths
                        if _native_issuer_fixture_startup is not None
                        else ()
                    )
                    if storage_policy is not None:
                        private_roots += (Path(storage_policy.managed_mount_base),)
                    capture = capture_assets(
                        server,
                        application.state.policy,
                        state_root=state_root,
                        instance_lock_path=startup_lock.path,
                        private_roots=private_roots,
                        named_issuer_release=_native_issuer_fixture_startup is not None,
                        hub_token_file=hub_token_file,
                        application_version=RuntimeVersions.measured().application,
                        wire_source_digest=installed_source_digest(),
                    )
                    ui_streams = UiStreams()
                    application.state.ui_capture = capture
                    application.state.ui_streams = ui_streams
                limits = server.limits
                with operation_store or OperationStore(
                    server.state_directory,
                    existing=selected_runtime is not None,
                    limits=OperationLimits(
                        max_records=limits.retained_terminal_operations,
                        max_receipt_bytes=limits.operation_max_receipt_bytes,
                        max_result_bytes=limits.operation_max_result_bytes,
                        max_events=limits.operation_max_events,
                        max_store_bytes=limits.operation_max_store_bytes,
                        retention_days=limits.operation_retention_days,
                    ),
                ) as store:
                    pool = None
                    runner = None
                    host_runner = None
                    try:
                        application.state.operations = store
                        pool = MetadataPool(
                            workers=limits.metadata_workers, pending=limits.metadata_queue
                        )
                        application.state.pool = pool
                        job_streams = JobStreams(job_stream_limits)
                        application.state.job_streams = job_streams
                        settings = server.verification

                        def worker_progress(receipt: OperationReceipt) -> None:
                            if receipt.state == "running":
                                application.state.runner.mark_running(
                                    receipt.operation_id, receipt.domain_run_id
                                )

                        application.state.verifier = None
                        if selected_runtime is None:
                            application.state.verifier = (
                                verification_executor
                                or VerificationClient(
                                    settings.unix_socket,
                                    expected_uid=settings.expected_peer_uid,
                                    expected_socket_owner_uid=settings.expected_socket_owner_uid,
                                    timeout_seconds=settings.timeout_seconds,
                                    poll_seconds=settings.poll_seconds,
                                    max_frame_bytes=settings.max_frame_bytes,
                                    progress=worker_progress,
                                    expected_archive_id=application.state.policy.archive_id,
                                )
                            )
                            runner = OperationRunner(
                                store,
                                application.state.policy,
                                max_pending=limits.max_queued_operations,
                                check_verification_available=application.state.verifier.check_available,
                                on_complete=(
                                    notify_read_index
                                    if server.read_index.profile == "indexed"
                                    else None
                                ),
                            )
                        application.state.runner = runner
                        if selected_runtime is None:
                            host_runner = OperationRunner(
                                store,
                                application.state.protected_policy,
                                max_pending=1,
                                host_actions=True,
                            )
                        application.state.host_runner = host_runner
                        application.state.instance_id = ExecutionContext.create().run_id
                        application.state.version = query_version()
                        if runner is not None:
                            try:
                                await asyncio.to_thread(
                                    runner.start, reconcile=application.state.verifier.reconcile
                                )
                            except OperationError:
                                # Unsafe history disables admission, while healthy exact
                                # observations and metadata remain available for diagnosis.
                                runner.stop_admission()
                        if host_runner is not None:
                            try:
                                await asyncio.to_thread(host_runner.start)
                            except OperationError:
                                host_runner.stop_admission()
                        if (
                            selected_runtime is not None
                            and _native_issuer_fixture_startup is not None
                        ):
                            selected_runtime._start_provider_bootstrap(  # noqa: SLF001 - exact fixture
                                _native_issuer_fixture_startup, application.state.storage_state
                            )
                        elif (
                            selected_runtime is not None
                            and selected_runtime.marker.phase == "selected"
                            and server.storage_targets.provider == "native"
                            and host_helper is None
                            and _storage_provider_policy is None
                        ):
                            selected_runtime._start_operator_storage_provider(  # noqa: SLF001 - selected native startup
                                application.state.storage_state
                            )
                        elif (
                            selected_runtime is not None
                            and selected_runtime.marker.phase == "selected"
                            and server.authority.execution_mode == "paused"
                            and server.storage_targets.profile == "database"
                            and server.host_helper.enabled
                            and server.host_helper.profile == "rootless"
                            and host_helper is None
                        ):
                            from hfcache.host_helper_client import (  # noqa: PLC0415 - installed manual writer only
                                EndpointBinding,
                                HostHelperClient,
                            )

                            if (
                                type(owned_helper) is HostHelperClient
                                and type(owned_helper.binding) is EndpointBinding
                            ):
                                enrollment = owned_helper.binding.owner_registration_enrollment
                                if enrollment is not None:
                                    selected_runtime._start_rootless_provider_registration(  # noqa: SLF001
                                        owned_helper, enrollment
                                    )
                        yield
                    finally:
                        if selected_runtime is not None:
                            await _finish_owned(
                                asyncio.to_thread(selected_runtime.await_global_handback)
                            )
                            selected_runtime.stop_admission()
                        if job_streams is not None:
                            job_streams.stop_admission()
                        if ui_streams is not None:
                            ui_streams.stop_admission()
                        if basic is not None:
                            basic.stop_admission()
                        if runner is not None:
                            runner.stop_admission()
                        if host_runner is not None:
                            host_runner.stop_admission()

                        async def drain() -> None:
                            try:
                                results = await asyncio.gather(
                                    *(
                                        asyncio.to_thread(lane.drain)
                                        for lane in (runner, host_runner)
                                        if lane is not None
                                    ),
                                    *(
                                        [asyncio.to_thread(selected_runtime.drain)]
                                        if selected_runtime is not None
                                        else []
                                    ),
                                    return_exceptions=True,
                                )
                                for outcome in results:
                                    if isinstance(outcome, BaseException):
                                        raise outcome
                            finally:
                                try:
                                    if job_streams is not None:
                                        await job_streams.aclose()
                                finally:
                                    if pool is not None:
                                        await pool.close()

                        await _finish_owned(drain())
            finally:
                try:
                    if selected_runtime is not None:
                        await _finish_owned(asyncio.to_thread(selected_runtime.close))
                        if _native_issuer_fixture_startup is not None:
                            await _finish_owned(
                                asyncio.to_thread(
                                    _native_issuer_fixture_startup._close_registration,  # noqa: SLF001
                                    selected_runtime,
                                )
                            )
                    if read_index is not None and owns_read_index:
                        await _finish_owned(asyncio.to_thread(read_index.close))
                    application.state.library_state = None
                    application.state.job_state = None
                    application.state.authority_runtime = None
                    application.state.job_streams = None
                    application.state.read_index = None
                    application.state.indexed_queries = None
                    application.state.read_profile = None
                    application.state.qualified_queries = None
                    application.state.qualified_profile = None
                    application.state.storage_state = None
                    application.state.storage_provider_policy = None
                finally:
                    try:
                        try:
                            if ui_streams is not None:
                                ui_streams.stop_admission()
                                await _finish_owned(ui_streams.aclose())
                        finally:
                            if capture is not None:
                                capture.close()
                            application.state.ui_capture = None
                            application.state.ui_streams = None
                    finally:
                        try:
                            if basic is not None:
                                basic.stop_admission()
                                await _finish_owned(basic.aclose())
                        finally:
                            application.state.basic_provider = None
                            application.state.credentials = None
                            if owned_helper is not None:

                                async def close_helper() -> None:
                                    if not await asyncio.to_thread(owned_helper.close):
                                        raise HostAdministrationUnavailableError

                                await _finish_owned(close_helper())
                                application.state.host_helper = None

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.read_reconciler = None
        try:
            async with AsyncExitStack() as startup:
                await startup.enter_async_context(rest_lifespan(application))
                if server.mcp_enabled:
                    from hfcache.mcp import mcp_diagnostics  # noqa: PLC0415 - optional startup only

                    startup.enter_context(mcp_diagnostics())
                    await startup.enter_async_context(
                        application.state.mcp_app.lifespan(application.state.mcp_app)
                    )
                    qualified_mcp = application.state.qualified_mcp_app
                    if qualified_mcp is not None:
                        await startup.enter_async_context(qualified_mcp.lifespan(qualified_mcp))
                if application.state.read_index is not None:
                    from hfcache.read_reconcile import ReadReconciler  # noqa: PLC0415

                    application.state.read_reconciler = ReadReconciler(
                        application.state.read_index,
                        application.state.policy,
                        storage_targets=application.state.storage_state is not None,
                        approved_policy=(
                            None
                            if server.authority.rootless_stock_marker
                            or server.host_helper.profile == "rootless"
                            else application.state.storage_provider_policy
                        ),
                    )
                try:
                    yield
                finally:
                    reconciler = application.state.read_reconciler
                    if reconciler is not None:
                        try:
                            await _finish_owned(asyncio.to_thread(reconciler.close))
                        finally:
                            application.state.read_reconciler = None
        finally:
            application.state.credentials = None

    authentication = [Depends(HTTPBearer(auto_error=False, scheme_name="hfcacheBearer"))]
    if server.basic is not None:
        authentication.append(
            Depends(_BasicDescription(auto_error=False, scheme_name="hfcacheBasic"))
        )
    app = FastAPI(
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        root_path=server.listener.root_path,
        redirect_slashes=False,
        servers=[{"url": server.listener.root_path or "/"}],
        dependencies=authentication,
        responses={
            status: {"model": ApiProblem}
            for status in (401, 403, 404, 409, 413, 422, 429, 500, 503)
        },
    )
    app.add_middleware(Boundary, owner=app, server=server)

    async def ui_resource(request: Request, member: str = "") -> Response:
        _no_query(request)
        capture = getattr(app.state, "ui_capture", None)
        streams = getattr(app.state, "ui_streams", None)
        if not server.web.enabled or capture is None or streams is None:
            raise RequestError(code="HFAPI007", status_code=404)
        if any(name.lower() == b"range" for name, _ in request.scope["headers"]):
            raise RequestError
        if request.url.path.endswith("/ui") and not member:
            request.state.ui_response_class = "ui_document"
            return RedirectResponse(uri_path(request.scope["root_path"] + "/ui/"), status_code=307)
        prefix = request.scope["root_path"]
        if member == "bootstrap.json":
            body = bootstrap_bytes(
                capture,
                server,
                app.state.policy,
                request.state.principal,
                instance_id=app.state.instance_id,
                effective_prefix=prefix,
                read_profile=app.state.read_profile,
                authority=app.state.ui_authority,
            )
            return UiResponse(body, mime="application/json", policy="ui_bootstrap", streams=streams)
        job_path = member.removeprefix("jobs/")
        job_navigation = (
            member.startswith("jobs/")
            and re.fullmatch(r"[0-9a-f]{32}", job_path) is not None
            and request.scope.get("raw_path") == uri_path(prefix + "/ui/" + member).encode("ascii")
        )
        fixed_navigation = member in {
            "",
            "library",
            "library/cached",
            "jobs",
            "settings",
            "operations",
            "maintenance",
            "administration",
        } and request.scope.get("raw_path") == uri_path(prefix + "/ui/" + member).encode("ascii")
        if (
            fixed_navigation
            or job_navigation
            or (
                is_repository_navigation(
                    member, raw_path=request.scope.get("raw_path"), effective_prefix=prefix
                )
            )
        ):
            return UiResponse(
                capture.shells[prefix], mime="text/html", policy="ui_document", streams=streams
            )
        selected = capture.members.get(member)
        if selected is None or member == "index.html":
            raise RequestError(code="HFAPI007", status_code=404)
        return UiResponse(
            selected.body,
            mime=selected.mime,
            policy="ui_asset_private" if selected.private_cache else "ui_document",
            streams=streams,
        )

    if server.web.enabled:
        app.add_api_route("/ui", ui_resource, methods=["GET", "HEAD"], include_in_schema=False)
        app.add_api_route(
            "/ui/{member:path}", ui_resource, methods=["GET", "HEAD"], include_in_schema=False
        )

    def catalog_queries(config: ApplicationConfig) -> CatalogQueries:
        limits = server.limits
        return CatalogQueries(
            config,
            bounds=QueryBounds(
                maximum_entries=limits.max_scan_entries,
                maximum_artifact_bytes=limits.max_artifact_bytes,
                maximum_total_bytes=limits.max_artifact_bytes,
            ),
            max_page_size=limits.max_page_size,
            max_response_bytes=limits.max_response_bytes,
        )

    def prepare_read[T: (IndexedRead, QualifiedRead)](
        payload: T,
        page: IndexedResult | QualifiedResult,
        redaction: RedactionSnapshot,
        message: str,
        *,
        payload_json: bytes | None = None,
    ) -> _PreparedRead[T]:
        if payload_json is not None:
            if page.payload_redaction is None or not page.payload_redaction.current():
                raise SafetyError.single(message, code="HFAPI009")
            body = payload.model_dump(mode="json")
            body["envelope"]["data"] = None
        elif page.payload_ascii_bytes is None:
            body = payload.model_dump(mode="json")
        else:
            # Reuse this worker's fresh admitted JSON tree while metadata
            # takes the normal typed serializer path.
            envelope = payload.envelope.model_copy(update={"data": {}})
            body = payload.model_copy(update={"envelope": envelope}).model_dump(mode="json")
            body["envelope"]["data"] = payload.envelope.data
        presentation = body
        if (
            payload_json is None
            and page.payload_redaction is not None
            and page.payload_redaction.current()
        ):
            presentation = {**body, "envelope": {**body["envelope"], "data": None}}
        if not is_sanitized_json(presentation):
            raise SafetyError.single(message, code="HFAPI009")
        try:
            if payload_json is None:
                encoded = _indexed_body_bytes(
                    body,
                    payload_bytes=page.payload_ascii_bytes,
                    limit=server.limits.max_response_bytes,
                )
            else:
                encoded = _qualified_body_bytes(
                    body, payload_json, limit=server.limits.max_response_bytes
                )
        except JsonLimitError:
            raise RequestError(status_code=413) from None
        if not redaction.current():
            raise SafetyError.single(message, code="HFAPI009")
        return _PreparedRead(payload, encoded, redaction)

    async def indexed_payload(
        request: Request, read: Callable[[IndexedQueries], IndexedResult]
    ) -> _PreparedRead[IndexedRead]:
        pool = getattr(app.state, "pool", None)
        queries = getattr(app.state, "indexed_queries", None)
        if pool is None or pool.closed or queries is None:
            message = "Indexed metadata service is unavailable"
            raise SafetyError.single(message, code="HFAPI009")
        principal = request.state.principal
        authority = (
            f"{principal.authentication_method.value}:{principal.credential_class.value}:"
            f"{principal.subject}"
        )
        context = request.state.execution_context
        presentation_error = "Indexed presentation became unavailable"

        def work() -> _PreparedRead[IndexedRead]:
            redaction = RedactionSnapshot.capture()
            page = read(queries.for_authority(authority))
            payload = IndexedRead(
                request_id=context.request_id or "",
                observation=page.observation,
                envelope=page.result.envelope(context),
                next_cursor=page.next_cursor,
            )
            return prepare_read(payload, page, redaction, presentation_error)

        lease = pool.submit(work)
        request.state.metadata_leases.append(lease)
        prepared = await lease.future
        if not prepared.redaction.current():
            raise SafetyError.single(presentation_error, code="HFAPI009")
        return prepared

    async def execute_indexed(
        request: Request, read: Callable[[IndexedQueries], IndexedResult]
    ) -> Response:
        prepared = await indexed_payload(request, read)
        return Response(prepared.body, media_type="application/json")

    async def qualified_payload(
        request: Request,
        read: Callable[[QualifiedQueries], QualifiedResult],
        *,
        wire_only: bool = False,
    ) -> _PreparedRead[QualifiedRead | None]:
        pool = getattr(app.state, "pool", None)
        queries = getattr(app.state, "qualified_queries", None)
        if pool is None or pool.closed or queries is None:
            message = "Qualified metadata service is unavailable"
            raise SafetyError.single(message, code="HFAPI009")
        principal = request.state.principal
        authority = (
            f"{principal.authentication_method.value}:{principal.credential_class.value}:"
            f"{principal.subject}"
        )
        context = request.state.execution_context
        presentation_error = "Qualified presentation became unavailable"

        def work() -> _PreparedRead[QualifiedRead | None]:
            redaction = RedactionSnapshot.capture()
            page = read(queries.for_authority(authority))
            payload_json = (
                page.payload_json
                if wire_only
                and page.payload_redaction is not None
                and page.payload_redaction.current()
                else None
            )
            result = page.result if payload_json is None else replace(page.result, payload={})
            payload = QualifiedRead(
                schema_version=3,
                request_id=context.request_id or "",
                observation=page.observation,
                publication=page.publication,
                envelope=result.envelope(context),
                next_cursor=page.next_cursor,
            )
            sealed = prepare_read(
                payload, page, redaction, presentation_error, payload_json=payload_json
            )
            # The metadata-only DTO never leaves its renderer.
            return _PreparedRead(None, sealed.body, redaction) if wire_only else sealed

        lease = pool.submit(work)
        request.state.metadata_leases.append(lease)
        prepared = await lease.future
        if not prepared.redaction.current():
            raise SafetyError.single(presentation_error, code="HFAPI009")
        return prepared

    async def execute_qualified(
        request: Request, read: Callable[[QualifiedQueries], QualifiedResult]
    ) -> Response:
        prepared = await qualified_payload(request, read, wire_only=True)
        return Response(prepared.body, media_type="application/json")

    def profile_response(profile: ReadProfile | QualifiedReadProfile | None) -> Response:
        if profile is None:
            message = "Indexed metadata service is unavailable"
            raise SafetyError.single(message, code="HFAPI009")
        body = profile.model_dump(mode="json")
        if sanitize(body) != body:
            message = "Indexed profile is unavailable"
            raise SafetyError.single(message, code="HFAPI009")
        if sum(len(chunk) for chunk in _encoded(body)) > server.limits.max_response_bytes:
            raise RequestError(status_code=413)
        return JSONResponse(body)

    if server.read_index.profile == "indexed":
        install_indexed_routes(
            app,
            execute_indexed,
            lambda request, *, repositories: _page_query(
                request, server, repositories=repositories
            ),
            lambda _: profile_response(app.state.read_profile),
        )
        if server.storage_targets.profile == "database":
            install_qualified_routes(
                app,
                execute_qualified,
                lambda request, *, repositories: _page_query(
                    request, server, repositories=repositories
                ),
                lambda _: profile_response(app.state.qualified_profile),
            )

    if server.mcp_enabled:
        # Optional import is deliberately below the enabled branch: base/server
        # installations and disabled credentials have no MCP dependency.
        try:
            from fastmcp.server.dependencies import (  # noqa: PLC0415 - optional extra
                get_http_request,
            )

            from hfcache.api.catalog_mcp_reads import (  # noqa: PLC0415 - optional facade
                CatalogReadAdapter,
            )
            from hfcache.api.indexed_mcp_reads import (  # noqa: PLC0415 - optional facade
                IndexedCatalogReadAdapter,
                IndexedMetadataReadAdapter,
            )
            from hfcache.api.mcp_reads import (  # noqa: PLC0415 - optional adapter
                MetadataReadAdapter,
            )
            from hfcache.mcp import (  # noqa: PLC0415 - optional extra
                BoundedMCPTransport,
                create_mcp_app,
            )
            from hfcache.services.mcp_queries import (  # noqa: PLC0415 - optional read projection
                MetadataRead,
                MetadataReadQueries,
            )
        except ImportError:
            message = "MCP is enabled but its optional runtime is unavailable"
            raise ConfigurationError.single(message, code="HFCFG005") from None

        async def execute_mcp(
            read: Callable[[MetadataReadQueries], QueryPage],
        ) -> MetadataRead:
            pool = getattr(app.state, "pool", None)
            if pool is None or pool.closed:
                message = "metadata service is not started or is draining"
                raise SafetyError.single(message, code="HFAPI009")
            request = get_http_request()
            context = request.state.execution_context

            def work() -> MetadataRead:
                snapshot = app.state.policy.snapshot()
                page = read(
                    MetadataReadQueries(
                        factory(snapshot.config),
                        fingerprint=snapshot.fingerprint,
                        max_page_size=server.limits.max_page_size,
                    )
                )
                return MetadataRead(
                    request_id=context.request_id,
                    archive_id=snapshot.config.storage.archive_id,
                    config_fingerprint=snapshot.fingerprint,
                    envelope=page.result.envelope(context),
                    next_cursor=page.next_cursor,
                )

            lease = pool.submit(work)
            request.state.metadata_leases.append(lease)
            return await lease.future

        async def execute_mcp_catalog(
            read: Callable[[CatalogQueries], QueryPage],
        ) -> MetadataRead:
            pool = getattr(app.state, "pool", None)
            if pool is None or pool.closed:
                message = "metadata service is not started or is draining"
                raise SafetyError.single(message, code="HFAPI009")
            request = get_http_request()
            context = request.state.execution_context

            def work() -> MetadataRead:
                snapshot = app.state.policy.snapshot()
                page = read(catalog_queries(snapshot.config))
                return MetadataRead(
                    request_id=context.request_id,
                    archive_id=snapshot.config.storage.archive_id,
                    config_fingerprint=snapshot.fingerprint,
                    envelope=page.result.envelope(context),
                    next_cursor=page.next_cursor,
                )

            lease = pool.submit(work)
            request.state.metadata_leases.append(lease)
            return await lease.future

        async def execute_mcp_indexed(
            read: Callable[[IndexedQueries], IndexedResult],
        ) -> IndexedRead:
            prepared = await indexed_payload(get_http_request(), read)
            return prepared.payload

        async def execute_mcp_qualified(
            read: Callable[[QualifiedQueries], QualifiedResult],
        ) -> QualifiedRead:
            frame = (await qualified_payload(get_http_request(), read)).payload
            if frame is None:
                message = "Qualified presentation became unavailable"
                raise SafetyError.single(message, code="HFAPI009")
            return frame

        indexed = server.read_index.profile == "indexed"
        app.state.mcp_app = create_mcp_app(
            lambda: getattr(app.state, "credentials", None),
            IndexedMetadataReadAdapter(execute_mcp_indexed)
            if indexed
            else MetadataReadAdapter(execute_mcp),
            catalog_reads=IndexedCatalogReadAdapter(execute_mcp_indexed)
            if indexed
            else CatalogReadAdapter(execute_mcp_catalog),
            max_page_size=server.limits.max_page_size,
            indexed=indexed,
        )
        app.state.qualified_mcp_app = (
            create_mcp_app(
                lambda: getattr(app.state, "credentials", None),
                qualified=execute_mcp_qualified,
                max_page_size=server.limits.max_page_size,
            )
            if indexed and server.storage_targets.profile == "database"
            else None
        )
        app.state.mcp_server = app.state.mcp_app.state.fastmcp_server
        app.state.mcp_transport = BoundedMCPTransport(
            app.state.mcp_app,
            qualified=app.state.qualified_mcp_app,
            capacity=server.limits.metadata_workers + server.limits.metadata_queue,
            maximum=server.limits.max_response_bytes,
            indexed=indexed,
        )
        app.mount("/mcp", app.state.mcp_transport, name="mcp")

    def bounded_static(response: Response) -> Response:
        if len(response.body) > server.limits.max_response_bytes:
            raise RequestError(status_code=413)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation(request: Request, _: RequestValidationError) -> Response:
        return _problem(request.state.execution_context, RequestError())

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> Response:
        code = "HFAPI007" if error.status_code in {404, 405} else "HFAPI006"
        return _problem(
            request.state.execution_context, RequestError(code=code, status_code=error.status_code)
        )

    def render(  # noqa: PLR0913 - wire identity for metadata or an exact stored result
        request: Request,
        result: ServiceResult | Envelope,
        *,
        snapshot: PolicySnapshot | None = None,
        cursor: str | None = None,
        large: bool = False,
        receipt: OperationReceipt | None = None,
    ) -> Response:
        context = request.state.execution_context
        payload = ReadResponse(
            request_id=context.request_id or "",
            archive_id=receipt.archive_id
            if receipt
            else (snapshot.config.storage.archive_id if snapshot else app.state.policy.archive_id),
            config_fingerprint=receipt.config_fingerprint
            if receipt
            else (snapshot.fingerprint if snapshot else None),
            envelope=result.to_payload()
            if isinstance(result, Envelope)
            else result.envelope(context).to_payload(),
            next_cursor=cursor,
        ).model_dump()
        sanitized = cast("dict[str, Any]", sanitize(payload))
        if result.command == "card read" and sanitized != payload:
            message = "Card presentation became unsafe while encoding its response"
            raise IntegrityError.single(message, code="HFVER007")
        payload = sanitized
        maximum = (
            server.limits.max_artifact_bytes * 8 if large else server.limits.max_response_bytes
        )
        if result.command == "card read":
            maximum = min(maximum, MAXIMUM_CARD_RECORD_BYTES)
        if sum(len(chunk) for chunk in _encoded(payload)) > maximum:
            raise RequestError(status_code=413)
        if large:
            return StreamingResponse(_encoded(payload), media_type="application/json")
        return JSONResponse(payload)

    async def execute(
        request: Request,
        operation: Callable[[MetadataQueries, PolicySnapshot], tuple[ServiceResult, str | None]],
        *,
        large: bool = False,
    ) -> Response:
        def work() -> Response:
            snapshot = app.state.policy.snapshot()
            result, cursor = operation(factory(snapshot.config), snapshot)
            return render(request, result, snapshot=snapshot, cursor=cursor, large=large)

        lease = app.state.pool.submit(work)
        request.state.metadata_leases.append(lease)
        return await lease.future

    async def execute_catalog(
        request: Request,
        read: Callable[[CatalogQueries], QueryPage],
    ) -> Response:
        def work() -> Response:
            snapshot = app.state.policy.snapshot()
            page = read(catalog_queries(snapshot.config))
            return render(request, page.result, snapshot=snapshot, cursor=page.next_cursor)

        lease = app.state.pool.submit(work)
        request.state.metadata_leases.append(lease)
        return await lease.future

    install_catalog_routes(app, execute_catalog)
    install_host_status_route(app, render)
    install_configuration_route(app, render, server)
    install_library_routes(app, render, server)
    install_storage_routes(app, render, server)
    install_job_routes(app, render, server)
    install_schedule_routes(app, render, server)
    install_host_action_routes(app, render, server)

    @app.get(PREFIX + "/version", response_model=ReadResponse)
    async def version(request: Request) -> Response:
        _no_query(request)
        return render(request, app.state.version)

    @app.get(PREFIX + "/capabilities", response_model=ReadResponse)
    async def capabilities(request: Request) -> Response:
        _no_query(request)
        return render(
            request,
            ServiceResult(
                "capabilities",
                {
                    "api_version": 1,
                    "credential_class": request.state.principal.credential_class.value,
                    "capabilities": sorted(
                        item.value for item in request.state.principal.capabilities
                    ),
                    "instance_id": app.state.instance_id,
                    "reads": True,
                    "operations": True,
                    "operation_history": True,
                    "mcp": server.mcp_enabled,
                    "maintenance_enabled": server.maintenance_enabled,
                    "max_page_size": server.limits.max_page_size,
                },
            ),
        )

    @app.get(PREFIX + "/health", response_model=ReadResponse)
    async def health(request: Request) -> Response:
        _no_query(request)
        try:
            return await execute(
                request,
                lambda queries, _: (
                    ServiceResult(
                        "health",
                        {
                            "ready": True,
                            "policy_valid": True,
                            "archive": queries.inspect_archive().as_payload(),
                        },
                    ),
                    None,
                ),
            )
        except HfcacheError as exc:
            if any(problem.code == "HFAPI005" for problem in exc.problems):
                raise
            return render(
                request,
                ServiceResult(
                    "health",
                    {
                        "ready": True,
                        "policy_valid": None
                        if app.state.pool.inflight >= app.state.pool.capacity
                        else False,
                        "archive": None,
                    },
                ),
            )

    @app.get(PREFIX + "/archive/inspection", response_model=ReadResponse)
    async def inspection(request: Request) -> Response:
        _no_query(request)

        def read(queries: MetadataQueries, _: PolicySnapshot) -> tuple[ServiceResult, None]:
            inspected = queries.inspect_archive()
            return ServiceResult(
                "archive init",
                inspected.as_payload(),
                errors=inspected.problems,
                exit_code=20 if inspected.problems else 0,
            ), None

        return await execute(request, read)

    async def inventory(request: Request, *, mode: str) -> Response:
        page = _page_query(request, server, repositories=True)

        def read(
            queries: MetadataQueries, snapshot: PolicySnapshot
        ) -> tuple[ServiceResult, str | None]:
            query = RepositoryQuery(
                page.selectors, page.repository_type, revisions=mode == "revisions"
            )
            result = (
                queries.archive_status(query)
                if mode == "status"
                else queries.list_repositories(query)
            )
            data = result.data
            field = "repositories"
            if mode == "revisions":
                data = {
                    "revisions": [
                        {
                            "repository_type": repository["repository_type"],
                            "repository_id": repository["repository_id"],
                            **revision,
                        }
                        for repository in data["repositories"]
                        for revision in repository["revisions"]
                    ]
                }
                field = "revisions"
            data[field], cursor = _paginate(
                data[field],
                page,
                key=f"{mode}:{snapshot.fingerprint}:{page.selectors}:{page.repository_type}",
            )
            return ServiceResult(
                result.command, data, result.warnings, result.errors, result.exit_code
            ), cursor

        return await execute(request, read)

    @app.get(PREFIX + "/status", response_model=ReadResponse)
    async def status(request: Request) -> Response:
        return await inventory(request, mode="status")

    @app.get(PREFIX + "/repositories", response_model=ReadResponse)
    async def repositories(request: Request) -> Response:
        return await inventory(request, mode="repositories")

    @app.get(PREFIX + "/repositories/revisions", response_model=ReadResponse)
    async def revisions(request: Request) -> Response:
        return await inventory(request, mode="revisions")

    @app.get(PREFIX + "/verification/estimate", response_model=ReadResponse)
    async def estimate(request: Request) -> Response:
        _no_query(request)
        return await execute(request, lambda queries, _: (queries.estimate_verification(), None))

    @app.get(PREFIX + "/runs", response_model=ReadResponse)
    async def runs(request: Request) -> Response:
        page = _page_query(request, server, repositories=False)

        def read(
            queries: MetadataQueries, snapshot: PolicySnapshot
        ) -> tuple[ServiceResult, str | None]:
            items, cursor = _paginate(
                list(queries.list_reports()), page, key=f"runs:{snapshot.fingerprint}"
            )
            return ServiceResult("runs", {"runs": items}), cursor

        return await execute(request, read)

    @app.get(PREFIX + "/runs/{run_id}", response_model=ReadResponse)
    async def report(request: Request, run_id: str) -> Response:
        _no_query(request)

        def read(queries: MetadataQueries, _: PolicySnapshot) -> tuple[ServiceResult, None]:
            found = queries.read_report(run_id)
            return ServiceResult(
                "runs read", {"report": found.model_dump(mode="json")}, run_id=RunId(found.run_id)
            ), None

        return await execute(request, read, large=True)

    @app.get(
        PREFIX + "/repositories/{repository_type}/{namespace}/{name}/references/{revision}",
        response_model=ReadResponse,
    )
    async def reference(
        request: Request, repository_type: str, namespace: str, name: str, revision: str
    ) -> Response:
        _no_query(request)

        def read(queries: MetadataQueries, _: PolicySnapshot) -> tuple[ServiceResult, None]:
            identity = RepositoryIdentity.of(repository_type, f"{namespace}/{name}")
            found = queries.read_reference(identity, None if revision == "current" else revision)
            return ServiceResult(
                "reference read",
                {"locator_base": "published/", "reference": found.model_dump(mode="json")},
            ), None

        return await execute(request, read)

    @app.get(
        PREFIX
        + "/repositories/{repository_type}/{namespace}/{name}"
        + "/manifests/{commit_sha}/{publication_id}",
        response_model=ReadResponse,
    )
    async def manifest(  # noqa: PLR0913 - explicit path components are FastAPI route parameters
        request: Request,
        *,
        repository_type: str,
        namespace: str,
        name: str,
        commit_sha: str,
        publication_id: str,
    ) -> Response:
        _no_query(request)

        def read(queries: MetadataQueries, _: PolicySnapshot) -> tuple[ServiceResult, None]:
            identity = RepositoryIdentity.of(repository_type, f"{namespace}/{name}")
            found = queries.read_manifest(
                PublicationQuery(identity, CommitSha(commit_sha), PublicationId(publication_id))
            )
            return ServiceResult(
                "manifest read",
                {"manifest": found.model_dump(mode="json"), "tree_base": "archive-root/"},
            ), None

        return await execute(request, read, large=True)

    @app.get(
        PREFIX
        + "/repositories/{repository_type}/{namespace}/{name}"
        + "/publications/{commit_sha}/{publication_id}/card",
        response_model=ReadResponse,
        openapi_extra={"x-card-payload": RepositoryCardRead.model_json_schema()},
    )
    async def repository_card(  # noqa: PLR0913 - closed exact-publication path grammar
        request: Request,
        *,
        repository_type: str,
        namespace: str,
        name: str,
        commit_sha: str,
        publication_id: str,
    ) -> Response:
        _no_query(request)
        selected = PublicationQuery(
            RepositoryIdentity.of(repository_type, f"{namespace}/{name}"),
            CommitSha(commit_sha),
            PublicationId(publication_id),
        )

        def read(queries: MetadataQueries, _: PolicySnapshot) -> tuple[ServiceResult, None]:
            return ServiceResult("card read", queries.read_card(selected).to_payload()), None

        return await execute(request, read)

    def public_operation(receipt: OperationReceipt) -> dict[str, Any]:
        payload = receipt.model_dump(mode="json")
        public = {key: value for key, value in payload.items() if key in OperationView.model_fields}
        return OperationView.model_validate(
            public | {"result_recorded": receipt.result is not None}
        ).model_dump()

    async def observe(request: Request, work: Callable[[], Response]) -> Response:
        # History remains observable without loading a changed/invalid archive
        # policy. This pool still bounds reads and slow result observers.
        lease = app.state.pool.submit(work)
        request.state.metadata_leases.append(lease)
        return await lease.future

    install_intent_routes(app)

    @app.get(PREFIX + "/operations", response_model=ReadResponse)
    async def operations(request: Request) -> Response:
        page = _page_query(request, server, repositories=False)

        def read() -> Response:
            held = app.state.operations.list()
            by_id = {item.operation_id: item for item in held}
            identifiers, cursor = _paginate(
                list(by_id), page, key=f"operations:{app.state.instance_id}"
            )
            return render(
                request,
                ServiceResult(
                    "operations list",
                    {
                        "operations": [
                            public_operation(by_id[identifier]) for identifier in identifiers
                        ]
                    },
                ),
                cursor=cursor,
            )

        return await observe(request, read)

    @app.get(PREFIX + "/operations/lookup", response_model=ReadResponse)
    async def lookup_operation(request: Request) -> Response:
        _no_query(request)
        keys = request.headers.getlist("idempotency-key")
        if len(keys) != 1:
            raise RequestError

        def read() -> Response:
            receipt = app.state.operations.lookup(request.state.principal, keys[0])
            return render(
                request,
                ServiceResult("operations lookup", {"operation": public_operation(receipt)}),
                receipt=receipt,
            )

        return await observe(request, read)

    @app.get(PREFIX + "/operations/{operation_id}", response_model=ReadResponse)
    async def show_operation(request: Request, operation_id: str) -> Response:
        _no_query(request)

        def read() -> Response:
            receipt = app.state.operations.get(operation_id)
            return render(
                request,
                ServiceResult("operations show", {"operation": public_operation(receipt)}),
                receipt=receipt,
            )

        return await observe(request, read)

    @app.get(PREFIX + "/operations/{operation_id}/result", response_model=ReadResponse)
    async def operation_result(request: Request, operation_id: str) -> Response:
        _no_query(request)

        def read() -> Response:
            receipt = app.state.operations.get(operation_id)
            result = app.state.operations.result(operation_id)
            return render(request, result, receipt=receipt, large=True)

        return await observe(request, read)

    @app.get(PREFIX + "/operations/{operation_id}/events", response_model=ReadResponse)
    async def operation_events(request: Request, operation_id: str) -> Response:
        if set(request.query_params) - {"after", "limit"}:
            raise RequestError
        converted = {}
        for field, default in (
            ("after", 0),
            ("limit", min(100, server.limits.max_page_size, server.limits.operation_max_events)),
        ):
            if len(request.query_params.getlist(field)) > 1:
                raise RequestError
            value = request.query_params.get(field, str(default))
            if not value.isascii() or not value.isdecimal() or len(value) > _MAX_OFFSET_DIGITS:
                raise RequestError
            converted[field] = int(value)
        if not 1 <= converted["limit"] <= server.limits.max_page_size:
            raise RequestError

        def read() -> Response:
            receipt = app.state.operations.get(operation_id)
            page = app.state.operations.events(operation_id, **converted)
            return render(
                request,
                ServiceResult(
                    "operations events",
                    {
                        "operation_id": operation_id,
                        "events": [event.model_dump(mode="json") for event in page.events],
                        "next_cursor": page.next_cursor,
                        "oldest_sequence": page.oldest_sequence,
                        "truncated": page.truncated,
                    },
                ),
                receipt=receipt,
            )

        return await observe(request, read)

    @app.get(PREFIX + "/openapi.json", include_in_schema=False)
    async def schema(request: Request) -> Response:
        _no_query(request)
        # The cached public schema is deterministic across requests/apps. A
        # native Unix response gets an independent local server-base view.
        view = app.openapi() | {"servers": [{"url": request.scope.get("root_path") or "/"}]}
        return bounded_static(JSONResponse(view))

    if server.interactive_docs:

        @app.get(PREFIX + "/docs", include_in_schema=False)
        async def docs(request: Request) -> Response:
            _no_query(request)
            return bounded_static(
                get_swagger_ui_html(
                    openapi_url=request.scope.get("root_path", "") + PREFIX + "/openapi.json",
                    title="hfcache API",
                    swagger_ui_parameters={"persistAuthorization": False},
                )
            )

    install_command_routes(app, server, render)
    install_maintenance_routes(app, server)
    install_catalog_refresh_route(app, server)
    return app
