"""Finite REST job streams; detached reads never retain SQL or metadata leases.

INV-025: connection keepalives and typed progress cannot establish an outcome.
"""

import asyncio
import json
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from starlette.responses import Response

from hfcache.errors import OperationError, RequestError, SafetyError
from hfcache.job_observation_models import (
    JobEventCursor,
    JobEventPage,
    JobProgressSnapshot,
    JobStreamEnd,
)
from hfcache.library_state import nonsecret_guard
from hfcache.redaction import RedactionSnapshot

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from starlette.types import Receive, Scope, Send


@dataclass(frozen=True, slots=True)
class JobStreamLimits:
    connections: int = 16
    duration_seconds: float = 30.0
    send_seconds: float = 5.0
    poll_seconds: float = 1.0
    comment_seconds: float = 10.0
    page_events: int = 100
    page_bytes: int = 256 * 1024
    max_events: int = 256
    max_bytes: int = 1024 * 1024

    def __post_init__(self) -> None:
        integer_bounds = (
            (self.connections, 16),
            (self.page_events, 100),
            (self.page_bytes, 256 * 1024),
            (self.max_events, 256),
            (self.max_bytes, 1024 * 1024),
        )
        durations = (
            (self.duration_seconds, 30.0),
            (self.send_seconds, 5.0),
            (self.poll_seconds, 1.0),
            (self.comment_seconds, 10.0),
        )
        if any(
            type(value) is not int or not 1 <= value <= ceiling for value, ceiling in integer_bounds
        ) or any(
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
            or not 0 < value <= ceiling
            for value, ceiling in durations
        ):
            message = "invalid trusted job stream limits"
            raise ValueError(message)


def unavailable() -> SafetyError:
    return SafetyError.single("job observation stream is full or draining", code="HFAPI009")


@dataclass(slots=True)
class _StreamLease:
    owner: JobStreams
    released: bool = False

    def release(self) -> None:
        if not self.released:
            self.released = True
            self.owner.active -= 1
            if not self.owner.active:
                self.owner.idle.set()


class JobStreams:
    """Event-loop-owned permits, with no queued connections or database queue."""

    def __init__(self, limits: JobStreamLimits | None = None) -> None:
        self.limits = limits or JobStreamLimits()
        self.active = 0
        self.accepting = True
        self.idle = asyncio.Event()
        self.idle.set()
        self.stopping = asyncio.Event()
        self.tasks: set[asyncio.Task[None]] = set()

    def acquire(self) -> _StreamLease:
        if not self.accepting or self.active >= self.limits.connections:
            raise unavailable()
        self.active += 1
        self.idle.clear()
        return _StreamLease(self)

    def stop_admission(self) -> None:
        self.accepting = False
        self.stopping.set()

    async def aclose(self) -> None:
        self.stop_admission()
        await self.idle.wait()


@dataclass(frozen=True, slots=True)
class _Frame:
    body: bytes
    privacy: RedactionSnapshot


def _frame(name: str, value: dict, *, identifier: JobEventCursor | None = None) -> _Frame:
    supplied = {"name": name, "identifier": str(identifier) if identifier else None, "data": value}
    with nonsecret_guard(supplied, reading=True):
        privacy = RedactionSnapshot.capture()
        data = json.dumps(
            value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
        )
        prefix = f"event: {name}\n"
        if identifier is not None:
            prefix += f"id: {identifier}\n"
        return _Frame((prefix + "data: " + data + "\n\n").encode("ascii"), privacy)


@dataclass(frozen=True, slots=True)
class PreparedJobRound:
    snapshot: JobProgressSnapshot
    page: JobEventPage
    snapshot_frame: _Frame
    event_frames: tuple[_Frame, ...]
    resync_frame: _Frame | None
    snapshot_key: str
    cursor: JobEventCursor


def prepare_job_round(
    snapshot: JobProgressSnapshot,
    page: JobEventPage,
    cursor: JobEventCursor,
    limits: JobStreamLimits,
) -> PreparedJobRound:
    """Encode a complete bounded round before its short metadata lease ends."""
    if snapshot.job.job_id != cursor.job_id or page.job_id != cursor.job_id:
        raise OperationError(code="HFAPI023", status_code=503, message="Unsafe job observation")
    if page.after != cursor.sequence:
        raise OperationError(code="HFAPI023", status_code=503, message="Unsafe job cursor")
    snapshot_value = snapshot.model_dump(mode="json")
    snapshot_frame = _frame("snapshot", snapshot_value)
    frames = tuple(
        _frame(
            "job",
            event.model_dump(mode="json"),
            identifier=JobEventCursor(page.job_id, page.execution_id, event.sequence),
        )
        for event in page.events
    )
    size, retained = 0, 0
    for frame in frames:
        if len(frame.body) > limits.page_bytes - size:
            break
        retained += 1
        size += len(frame.body)
    if retained < len(frames):
        if not retained:
            raise RequestError(status_code=413)
        kept = page.events[:retained]
        page = page.model_copy(update={"events": kept, "next_after": kept[-1].sequence})
        frames = frames[:retained]
    resync = _frame("resync", page.model_dump(mode="json")) if page.resync is not None else None
    if (
        len(frames) > limits.page_events
        or sum(len(frame.body) for frame in frames) > limits.page_bytes
        or len(snapshot_frame.body) > limits.page_bytes
        or (resync is not None and len(resync.body) > limits.page_bytes)
    ):
        raise RequestError(status_code=413)
    key = json.dumps(
        {name: value for name, value in snapshot_value.items() if name != "observed_at"},
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return PreparedJobRound(snapshot, page, snapshot_frame, frames, resync, key, cursor)


async def _join(tasks: tuple[asyncio.Task[None], ...]) -> None:
    for task in tasks:
        if not task.done():
            task.cancel()
    joined = asyncio.gather(*tasks, return_exceptions=True)
    cancelled = False
    while not joined.done():
        try:
            await asyncio.shield(joined)
        except asyncio.CancelledError:
            cancelled = True
    joined.result()
    if cancelled:
        raise asyncio.CancelledError


class JobStreamResponse(Response):
    """A finite owned SSE response even when a proxy hides client disconnect."""

    def __init__(
        self,
        owner: JobStreams,
        load: Callable[[JobEventCursor | None], Awaitable[PreparedJobRound]],
        cursor: JobEventCursor | None,
    ) -> None:
        super().__init__(media_type="text/event-stream", headers={"Cache-Control": "no-store"})
        self.raw_headers = [
            (name, value) for name, value in self.raw_headers if name != b"content-length"
        ]
        self.owner, self.load, self.cursor = owner, load, cursor

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:  # noqa: PLR0915 - one joined sender, observer and permit lifetime
        del scope
        lease = self.owner.acquire()
        limits = self.owner.limits
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limits.duration_seconds
        # Reserve a small final-frame window without extending the absolute lifetime.
        working_deadline = deadline - min(0.05, limits.duration_seconds / 10)
        written = 0
        count = 0
        cursor = self.cursor
        last_snapshot = None
        last_comment = loop.time()

        async def handoff(frame: _Frame) -> bool:
            nonlocal written
            if not frame.privacy.current():
                raise OperationError(
                    code="HFAPI009", status_code=503, message="Job privacy changed"
                )
            if len(frame.body) > limits.max_bytes - written:
                return False
            async with asyncio.timeout_at(min(deadline, loop.time() + limits.send_seconds)):
                await send({"type": "http.response.body", "body": frame.body, "more_body": True})
            written += len(frame.body)
            return True

        async def stream() -> None:  # noqa: PLR0912, PLR0915 - one finite framed response lifetime
            nonlocal cursor, count, written, last_snapshot, last_comment
            # Preflight precedes HTTP200, so malformed/ahead cursors remain normal API errors.
            async with asyncio.timeout_at(deadline):
                current = await self.load(cursor)
            if not current.snapshot_frame.privacy.current():
                raise OperationError(
                    code="HFAPI009", status_code=503, message="Job privacy changed"
                )
            if len(current.snapshot_frame.body) > limits.max_bytes:
                raise RequestError(status_code=413)
            async with asyncio.timeout_at(min(deadline, loop.time() + limits.send_seconds)):
                await send(
                    {"type": "http.response.start", "status": 200, "headers": self.raw_headers}
                )
            reason = "duration"
            while True:
                if current.snapshot_key != last_snapshot:
                    if not await handoff(current.snapshot_frame):
                        reason = "bytes"
                        break
                    last_snapshot = current.snapshot_key
                if current.resync_frame is not None:
                    await handoff(current.resync_frame)
                    break
                cursor = current.cursor
                for event, frame in zip(current.page.events, current.event_frames, strict=True):
                    if count >= limits.max_events:
                        reason = "events"
                        break
                    if not await handoff(frame):
                        reason = "bytes"
                        break
                    cursor = JobEventCursor(
                        current.page.job_id, current.page.execution_id, event.sequence
                    )
                    count += 1
                else:
                    if self.owner.stopping.is_set():
                        reason = "shutdown"
                        break
                    if current.page.next_after is None and current.snapshot.job.state in {
                        "succeeded",
                        "failed",
                        "cancelled",
                    }:
                        reason = "terminal"
                        break
                    if loop.time() >= working_deadline:
                        reason = "duration"
                        break
                    if count >= limits.max_events:
                        reason = "events"
                        break
                    if current.page.next_after is None:
                        if loop.time() - last_comment >= limits.comment_seconds:
                            comment = _Frame(b": keepalive\n\n", RedactionSnapshot.capture())
                            if not await handoff(comment):
                                reason = "bytes"
                                break
                            last_comment = loop.time()
                        try:
                            async with asyncio.timeout(
                                min(limits.poll_seconds, max(0, working_deadline - loop.time()))
                            ):
                                await self.owner.stopping.wait()
                        except TimeoutError:
                            pass
                    if loop.time() >= working_deadline:
                        reason = "duration"
                        break
                    async with asyncio.timeout_at(deadline):
                        current = await self.load(cursor)
                    continue
                break
            if current.resync_frame is None:
                end = JobStreamEnd(schema_version=1, job_id=current.page.job_id, reason=reason)
                await handoff(_frame("end", end.model_dump(mode="json")))
            async with asyncio.timeout_at(min(deadline, loop.time() + limits.send_seconds)):
                await send({"type": "http.response.body", "body": b"", "more_body": False})

        async def disconnected() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        sender = asyncio.create_task(stream(), name="hfcache-job-stream-send")
        observer = asyncio.create_task(disconnected(), name="hfcache-job-stream-disconnect")
        tasks = (sender, observer)
        self.owner.tasks.update(tasks)
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if sender in done:
                await sender
            else:
                await observer
        finally:
            try:
                await _join(tasks)
            finally:
                self.owner.tasks.difference_update(tasks)
                lease.release()
