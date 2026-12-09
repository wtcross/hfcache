"""Feed the public cache SDK from the original joined spool under repository custody."""

from __future__ import annotations

import os
import re
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx

from hfcache.hub import joined_snapshot, scoped_member_url
from hfcache.job_protocol import JobProtocolError
from hfcache.scoped_preparation import publication_etag
from hfcache.scoped_stream import CHUNK
from hfcache.sync import completeness_problems, hash_snapshot

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from hfcache.hub import TreeEntry
    from hfcache.scoped_preparation import ScopedSyncPlan
    from hfcache.scoped_workspace import PreparedPayload
    from hfcache.sync import HashedSnapshot


class _Extent(httpx.SyncByteStream):
    def __init__(self, fd: int, start: int, size: int, current: Callable[[], None]) -> None:
        self.fd, self.start, self.size, self.current = fd, start, size, current

    def __iter__(self) -> Iterator[bytes]:
        offset = 0
        while offset < self.size:
            self.current()
            block = os.pread(self.fd, min(CHUNK, self.size - offset), self.start + offset)
            if not block:
                raise JobProtocolError
            offset += len(block)
            yield block
        self.current()


class JoinedCacheTransport(httpx.BaseTransport):
    def __init__(self, plan: ScopedSyncPlan, fd: int, current: Callable[[], None]) -> None:
        if plan.publication_enrollment is None:
            raise JobProtocolError
        self.plan, self.fd, self.current = plan, fd, current
        self.refused = False
        self.requests = 0
        self.members: dict[httpx.URL, tuple[TreeEntry, int]] = {}
        start = 0
        for member in plan.members:
            self.members[httpx.URL(scoped_member_url(plan, member.path))] = member, start
            start += member.size
        base = f"{plan.endpoint}/api/{plan.scope.repository_type}s/{plan.scope.repository_id}"
        self.info = httpx.URL(f"{base}/revision/{plan.scope.commit_sha}")
        self.tree = httpx.URL(f"{base}/tree/{plan.scope.commit_sha}")

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            return self._response(request)
        except BaseException:
            self.refused = True
            raise

    def _response(self, request: httpx.Request) -> httpx.Response:
        self.current()
        self.requests += 1
        if (
            self.requests > 12 * len(self.members) + 16
            or request.method not in {"GET", "HEAD"}
            or "authorization" in request.headers
            or "cookie" in request.headers
        ):
            raise JobProtocolError
        url = request.url.copy_with(query=None)
        if request.method == "GET" and url == self.info:
            return httpx.Response(
                HTTPStatus.OK,
                json={
                    "id": self.plan.scope.repository_id,
                    "sha": self.plan.scope.commit_sha,
                    "siblings": [{"rfilename": m.path} for m in self.plan.members],
                },
            )
        if request.method == "GET" and url == self.tree:
            return httpx.Response(HTTPStatus.OK, json=[_tree_row(m) for m in self.plan.members])
        # The SDK may query its optional agent-harness registry while constructing
        # an API client. These registered model and dataset snapshots have no harness.
        if request.method == "GET" and url in (
            httpx.URL(self.plan.endpoint + "/api/agent-harnesses"),
            httpx.URL("https://huggingface.co/api/agent-harnesses"),
        ):
            return httpx.Response(HTTPStatus.NOT_FOUND)
        if request.url not in self.members:
            raise JobProtocolError
        member, start = self.members[request.url]
        headers = {
            "x-repo-commit": self.plan.scope.commit_sha,
            "etag": f'"{publication_etag(member)}"',
            "content-length": str(member.size),
        }
        if request.method == "HEAD":
            if "range" in request.headers:
                raise JobProtocolError
            return httpx.Response(HTTPStatus.OK, headers=headers)
        skip = 0
        status = HTTPStatus.OK
        if "range" in request.headers:
            match = re.fullmatch(r"bytes=(0|[1-9][0-9]{0,18})-", request.headers["range"])
            if match is None or (skip := int(match[1])) >= member.size:
                raise JobProtocolError
            headers["content-length"] = str(member.size - skip)
            headers["content-range"] = f"bytes {skip}-{member.size - 1}/{member.size}"
            status = HTTPStatus.PARTIAL_CONTENT
        stream = _Extent(self.fd, start + skip, member.size - skip, self.current)
        return httpx.Response(status, headers=headers, stream=stream)


def _tree_row(member: TreeEntry) -> dict[str, object]:
    row: dict[str, object] = {
        "type": "file",
        "path": member.path,
        "size": member.size,
        "oid": member.git_oid,
    }
    if member.lfs_sha256 is not None:
        row["lfs"] = {
            "oid": member.lfs_sha256,
            "size": member.size,
            "pointerSize": member.lfs_pointer_size,
        }
    if member.xet_hash is not None:
        row["xetHash"] = member.xet_hash
    return row


def materialize_joined(  # noqa: PLR0913 - original plan, descriptor, hashes and live authority
    plan: ScopedSyncPlan,
    cache: Path,
    fd: int,
    payload: PreparedPayload,
    hashes: tuple[str, ...],
    *,
    require_original: Callable[[], None],
    cache_ready: Callable[[], None] | None = None,
    joined_hash_bytes: int = 0,
) -> tuple[Path, HashedSnapshot]:
    if payload.size != plan.logical_bytes or len(hashes) != len(plan.members):
        raise JobProtocolError

    def current() -> None:
        require_original()
        payload.require_fd(fd)

    current()
    snapshot = joined_snapshot(plan, cache, JoinedCacheTransport(plan, fd, current))
    current()
    if completeness_problems(
        snapshot, plan.members, identity=plan.scope.identity, cache_root=cache
    ):
        raise JobProtocolError
    if cache_ready is not None:
        cache_ready()
    landed = hash_snapshot(
        snapshot,
        plan.members,
        identity=plan.scope.identity,
        prior_verification_read_bytes=joined_hash_bytes,
    )
    if tuple(f.sha256 for f in landed.files) != hashes:
        raise JobProtocolError
    current()
    return snapshot, landed
