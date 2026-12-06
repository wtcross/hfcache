"""Private immutable-member transport for the read-only Hub helper (decision 184).

The original credentialed peer reconstructs each upstream operation from the
sealed plan. A helper can identify only a member ordinal and read operation.
The issuer, its SQL writer and the archive never receive a network credential.
"""

from __future__ import annotations

import hashlib
import json
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx

from hfcache.job_protocol import JobProtocolError
from hfcache.scoped_stream import CHUNK, receive_frame, send_frame

if TYPE_CHECKING:
    import socket
    from collections.abc import Callable, Iterator

    from hfcache.hub import HubClient, TreeEntry
    from hfcache.scoped_preparation import FrozenScope, ScopedSyncPlan


class _Body(httpx.SyncByteStream):
    def __init__(self, channel: socket.socket, ordinal: int, limit: int) -> None:
        self.channel = channel
        self.ordinal = ordinal
        self.limit = limit
        self.finished = False

    def __iter__(self) -> Iterator[bytes]:
        size = 0
        while True:
            kind, index, chunk = receive_frame(self.channel)
            if index != self.ordinal:
                raise JobProtocolError
            if kind == b"e" and not chunk:
                self.finished = True
                return
            size += len(chunk)
            if kind != b"b" or not chunk or size > self.limit:
                raise JobProtocolError
            yield chunk

    def close(self) -> None:
        if not self.finished:
            self.channel.close()


_META_LIMIT = 4 * 1024 * 1024


class RepositoryTransport(httpx.BaseTransport):
    """Map SDK metadata and content requests to enrolled ordinals without passing URLs."""

    def __init__(self, plan: ScopedSyncPlan, channel: socket.socket) -> None:
        from hfcache.hub import scoped_member_url  # noqa: PLC0415

        self.plan = plan
        self.channel = channel
        base = f"{plan.endpoint}/api/{plan.scope.repository_type}s/{plan.scope.repository_id}"
        self.info = f"{base}/revision/{plan.scope.commit_sha}"
        self.urls = {
            scoped_member_url(plan, member.path): i for i, member in enumerate(plan.members)
        }

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if (
            set(request.headers) & {"authorization", "cookie", "proxy-authorization", "range"}
            or request.url.query
        ):
            raise JobProtocolError
        if request.method == "GET" and url == self.info:
            kind, index, limit = b"i", 0, _META_LIMIT
        elif request.method == "GET" and url in self.urls:
            kind, index = b"r", self.urls[url]
            limit = self.plan.members[index].size
        else:
            raise JobProtocolError
        send_frame(self.channel, kind, index)
        head, ordinal, length = receive_frame(self.channel)
        if head != b"h" or ordinal != index:
            raise JobProtocolError
        n = json.loads(length)
        if n is not None and (type(n) is not int or not 0 <= n <= limit):
            raise JobProtocolError
        headers = {"content-length": str(n)} if n is not None else {}
        return httpx.Response(200, headers=headers, stream=_Body(self.channel, index, limit))


def _relay_response(
    channel: socket.socket,
    index: int,
    response: httpx.Response,
    limit: int,
    *,
    metadata_scope: FrozenScope | None,
) -> str | None:
    if (
        response.status_code != HTTPStatus.OK
        or response.headers.get("content-encoding", "identity") != "identity"
    ):
        raise JobProtocolError
    length = response.headers.get("content-length")
    n = int(length) if length is not None else None
    if n is not None and (not 0 <= n <= limit or (metadata_scope is None and n != limit)):
        raise JobProtocolError
    send_frame(channel, b"h", index, json.dumps(n).encode())
    total = 0
    ingress = hashlib.sha256()
    metadata = bytearray()
    for chunk in response.iter_raw(chunk_size=CHUNK):
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise JobProtocolError
        if metadata_scope is None:
            ingress.update(chunk)
        else:
            metadata.extend(chunk)
        send_frame(channel, b"b", index, chunk)
    if (n is not None and total != n) or (metadata_scope is None and total != limit):
        raise JobProtocolError
    if metadata_scope is None:
        digest: str | None = ingress.hexdigest()
    else:
        digest = None
        info = json.loads(metadata)
        if (
            info.get("sha") != metadata_scope.commit_sha
            or info.get("id") != metadata_scope.repository_id
        ):
            raise JobProtocolError
    send_frame(channel, b"e", index)
    return digest


def _original_headers(plan: ScopedSyncPlan, client: HubClient) -> dict[str, str]:
    if plan.endpoint != client.endpoint:
        raise JobProtocolError
    token = client.token.hub_argument
    headers = {"accept-encoding": "identity"}
    if isinstance(token, str):
        if httpx.URL(plan.endpoint).scheme != "https":
            raise JobProtocolError
        headers["authorization"] = f"Bearer {token}"
    return headers


def require_direct_members(plan: ScopedSyncPlan, client: HubClient) -> None:
    """Qualify immutable direct member transport without reading content or allocating storage."""
    from hfcache.hub import scoped_member_url  # noqa: PLC0415

    try:
        with httpx.Client(headers=_original_headers(plan, client), follow_redirects=False) as http:
            for member in plan.members:
                response = http.head(scoped_member_url(plan, member.path))
                if plan.publication_enrollment is not None:
                    _require_publication_headers(response, plan, member)
                if (
                    response.status_code != HTTPStatus.OK
                    or response.headers.get("content-encoding", "identity") != "identity"
                    or response.headers.get("x-repo-commit", plan.scope.commit_sha)
                    != plan.scope.commit_sha
                    or response.headers.get("content-length") != str(member.size)
                ):
                    raise JobProtocolError
    except httpx.HTTPError:
        raise JobProtocolError from None


def _require_publication_headers(
    response: httpx.Response, plan: ScopedSyncPlan, member: TreeEntry
) -> None:
    from hfcache.scoped_preparation import publication_etag  # noqa: PLC0415

    if (
        response.status_code != HTTPStatus.OK
        or response.headers.get("content-encoding", "identity") != "identity"
        or response.headers.get_list("x-repo-commit") != [plan.scope.commit_sha]
        or response.headers.get_list("content-length") != [str(member.size)]
        or response.headers.get_list("etag") != [f'"{publication_etag(member)}"']
    ):
        raise JobProtocolError


def serve_repository(
    plan: ScopedSyncPlan,
    channel: socket.socket,
    client: HubClient,
    *,
    require_original: Callable[[], None],
) -> tuple[str, ...]:
    """Serve exactly the original delegated repository over its dedicated channel."""
    from hfcache.hub import scoped_member_url  # noqa: PLC0415

    scope = plan.scope
    base = f"{plan.endpoint}/api/{scope.repository_type}s/{scope.repository_id}"
    digests: list[str] = []
    # Redirects require independently qualified destination handling; retain the
    # claim on unsupported transports. Never send its credential to a new origin.
    with httpx.Client(headers=_original_headers(plan, client), follow_redirects=False) as http:
        for _ in range(4 * len(plan.members) + 4):
            kind, index, body = receive_frame(channel)
            if kind == b"f" and len(digests) == len(plan.members) and index == 0 and not body:
                return tuple(digests)
            if body or index >= len(plan.members):
                raise JobProtocolError
            require_original()
            limit = _META_LIMIT
            if kind == b"i" and index == 0:
                method, url = "GET", f"{base}/revision/{scope.commit_sha}"
            elif kind == b"r" and len(digests) == index:
                method, url = "GET", scoped_member_url(plan, plan.members[index].path)
                limit = plan.members[index].size
            else:
                raise JobProtocolError
            with http.stream(method, url) as response:
                if kind == b"r" and plan.publication_enrollment is not None:
                    _require_publication_headers(response, plan, plan.members[index])
                received = _relay_response(
                    channel, index, response, limit, metadata_scope=scope if kind == b"i" else None
                )
                if received is not None:
                    digests.append(received)
    raise JobProtocolError
