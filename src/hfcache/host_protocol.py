"""Decision150 host-helper frames and live peer proof (host-administration.md).

This module is also loaded by trusted host Python3.12. Keep it standard-library
only; application DTOs, policy inspection and service selection belong outside
this transport. No received descriptor ever confers authority.
"""

from __future__ import annotations

import array
import fcntl
import json
import math
import os
import re
import select
import socket
import stat
import struct
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from types import TracebackType

MAX_FRAME_BYTES = 2 * 1024 * 1024
MAX_JSON_DEPTH = 32
MAX_JSON_NODES = 100000
MAX_NUMERIC_CHARS = 128
SERVER_SECONDS = 20.0
READ_SECONDS = 3.0
INSPECTION_SECONDS = 15.0
WRITE_SECONDS = 2.0
CLIENT_SECONDS = 22.0
MAX_EXCHANGES = 8
MAX_MANAGED_EDITS = 256
MAX_SELECTOR_CHARS = 256
MAX_ARCHIVE_ROOT_CHARS = 4096
SO_PEERPIDFD = 77
SCM_PIDFD = 4
_HEADER = struct.Struct("!I")
_CREDENTIALS = struct.Struct("=iII")
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_PROC_BYTES = 4096
_SURROGATE_MIN = 0xD800
_SURROGATE_MAX = 0xDFFF
_INVALID = "invalid-request"
_PEER_REFUSED = "peer-refused"
_TIMEOUT = "timeout"
_UNAVAILABLE = "facts-unavailable"
_INT_MIN = -(2**63)
_INT_MAX = 2**63 - 1
_MIN_PROCESS_ID = 2
_MAX_PROCESS_ID = 2**31 - 1
_MAX_START_TICKS = 2**53 - 1
_MAX_CALENDAR_CHARS = 4096
_MAX_DELAY_CHARS = 256
_MAX_JOURNAL_CURSOR_CHARS = 2048
_MAX_JOURNAL_LINES = 80
_REASONS = frozenset(
    {
        "peer-refused",
        "invalid-request",
        "busy",
        "timeout",
        "policy-missing",
        "policy-invalid",
        "deployment-unverified",
        "facts-unavailable",
        "operation-denied",
        "config-unavailable",
        "config-conflict",
        "host-conflict",
        "internal-unavailable",
    }
)
_OPERATIONS = frozenset(
    {
        "status",
        "intent-review",
        "config-read",
        "config-prepare",
        "config-apply",
        "config-outcome",
        "schedule-validate",
        "schedule-change",
        "schedule-outcome",
        "observer-status",
        "observer-stop",
        "observer-outcome",
        "journal-read",
    }
)
# Linux limits one SCM_RIGHTS message to253 FDs. Leave room for credentials,
# all such FDs and an unexpected pidfd; MSG_CTRUNC still always refuses.
_ANCILLARY_BYTES = socket.CMSG_SPACE(_CREDENTIALS.size) + socket.CMSG_SPACE(254 * 4)


class HostProtocolError(Exception):
    """A fixed private reason, mapped to the application taxonomy by its caller."""

    def __init__(self, reason: str = "internal-unavailable") -> None:
        self.reason = reason if reason in _REASONS else "internal-unavailable"
        super().__init__(self.reason)


def _need(condition: object, reason: str = "invalid-request") -> None:
    if not condition:
        raise HostProtocolError(reason)


def _lexical_limits(text: str) -> None:  # noqa: PLR0912 - finite pre-decoder scanner
    """Bound containers/tokens before allocating the decoded object graph."""
    depth = nodes = index = 0
    while index < len(text):
        char = text[index]
        if char.isspace() or char in ",:":
            index += 1
            continue
        if char in "}]":
            depth -= 1
            _need(depth >= 0)
            index += 1
            continue
        nodes += 1
        _need(nodes <= MAX_JSON_NODES)
        if char in "{[":
            depth += 1
            _need(depth <= MAX_JSON_DEPTH)
            index += 1
            continue
        _need(depth + 1 <= MAX_JSON_DEPTH)
        start = index
        if char == '"':
            index += 1
            while index < len(text):
                if text[index] == "\\":
                    index += 2
                elif text[index] == '"':
                    index += 1
                    break
                else:
                    index += 1
            else:
                raise HostProtocolError(_INVALID)
        else:
            while index < len(text) and text[index] not in " \t\r\n,]}:":
                index += 1
            _need(index > start)
            if char in "-0123456789":
                _need(index - start <= MAX_NUMERIC_CHARS)
    _need(depth == 0)


def _integer(text: str) -> int:
    _need(len(text) <= MAX_NUMERIC_CHARS)
    result = int(text)
    _need(_INT_MIN <= result <= _INT_MAX)
    return result


def _float(text: str) -> float:
    _need(len(text) <= MAX_NUMERIC_CHARS)
    result = float(text)
    _need(math.isfinite(result))
    return result


def _constant(_text: str) -> object:
    raise HostProtocolError(_INVALID)


def _pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        _need(key not in result)
        result[key] = value
    return result


def _value_limits(value: object) -> None:
    nodes = 0
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        nodes += 1
        _need(nodes <= MAX_JSON_NODES and depth <= MAX_JSON_DEPTH)
        if type(item) is dict:
            _need(all(type(key) is str for key in item))
            stack.extend((key, depth + 1) for key in item)
            stack.extend((child, depth + 1) for child in item.values())
        elif type(item) is list:
            stack.extend((child, depth + 1) for child in item)
        elif type(item) is str:
            _need(not any(_SURROGATE_MIN <= ord(char) <= _SURROGATE_MAX for char in item))
        elif type(item) is int:
            _need(_INT_MIN <= item <= _INT_MAX)
        elif type(item) is float:
            _need(math.isfinite(item))
        else:
            _need(item is None or type(item) is bool)


def decode_object(data: bytes, *, maximum: int = MAX_FRAME_BYTES) -> dict[str, object]:
    """Strict bounded JSON for frames and independently protected small records."""
    _need(1 <= len(data) <= maximum <= MAX_FRAME_BYTES)
    try:
        text = data.decode("utf-8", errors="strict")
        _lexical_limits(text)
        value = json.loads(
            text,
            object_pairs_hook=_pairs,
            parse_int=_integer,
            parse_float=_float,
            parse_constant=_constant,
        )
        _need(type(value) is dict)
        _value_limits(value)
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise HostProtocolError(_INVALID) from None
    return value


def encode_object(value: dict[str, object]) -> bytes:
    _need(type(value) is dict)
    _value_limits(value)
    try:
        result = json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8", errors="strict")
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise HostProtocolError(_INVALID) from None
    _need(1 <= len(result) <= MAX_FRAME_BYTES)
    return result


def _hex_field(value: object, width: int) -> None:
    _need(type(value) is str and re.fullmatch(r"[0-9a-f]{" + str(width) + "}", value))


def _managed_request(value: object) -> None:
    _need(type(value) is dict and set(value) == {"base_revision", "edits"})
    body = cast("dict[str, object]", value)
    _hex_field(body["base_revision"], 64)
    _need(type(body["edits"]) is list and len(body["edits"]) <= MAX_MANAGED_EDITS)


def _config_read_request(body: dict[str, object]) -> None:
    if not body:
        return
    _need(set(body) == {"expected_archive_id", "expected_archive_root"})
    identifier, root = body["expected_archive_id"], body["expected_archive_root"]
    _need(
        type(identifier) is str
        and re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", identifier) is not None
    )
    _need(
        type(root) is str
        and 0 < len(root) <= MAX_ARCHIVE_ROOT_CHARS
        and root.startswith("/")
        and root.isprintable()
    )


def _calendar_value(value: object, maximum: int) -> None:
    _need(
        type(value) is str
        and 1 <= len(value) <= maximum
        and bool(value.strip())
        and "\\" not in value
        and all(" " <= char <= "~" for char in value)
    )


def _schedule_values(body: dict[str, object]) -> None:
    _calendar_value(body["on_calendar"], _MAX_CALENDAR_CHARS)
    if body["randomized_delay_sec"] is not None:
        _calendar_value(body["randomized_delay_sec"], _MAX_DELAY_CHARS)


def _observer_request(value: object) -> None:
    _need(type(value) is dict and set(value) == {"expected"})
    value = cast("dict[str, object]", value)
    expected = value["expected"]
    _need(type(expected) is dict)
    expected = cast("dict[str, object]", expected)
    _need(set(expected) == {"boot_id", "invocation_id", "main_pid", "start_ticks"})
    boot = expected["boot_id"]
    _need(type(boot) is str and re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", boot))
    _hex_field(expected["invocation_id"], 32)
    _need(
        type(expected["main_pid"]) is int
        and _MIN_PROCESS_ID <= expected["main_pid"] <= _MAX_PROCESS_ID
    )
    _need(type(expected["start_ticks"]) is int and 1 <= expected["start_ticks"] <= _MAX_START_TICKS)


def _host_action_request(operation: str, body: dict[str, object]) -> None:
    if operation == "schedule-validate":
        _need(set(body) == {"on_calendar", "randomized_delay_sec"})
        _schedule_values(body)
    elif operation == "journal-read":
        _need(set(body) == {"source", "cursor", "limit"})
        _need(
            type(body["source"]) is str and body["source"] in {"sync-observer", "verify-observer"}
        )
        _need(type(body["limit"]) is int and 1 <= body["limit"] <= _MAX_JOURNAL_LINES)
        cursor = body["cursor"]
        _need(
            cursor is None
            or (
                type(cursor) is str
                and 1 <= len(cursor) <= _MAX_JOURNAL_CURSOR_CHARS
                and all(" " <= char <= "~" for char in cursor)
            )
        )
    elif operation == "observer-status":
        _need(not body)
    else:
        effect = operation in {"schedule-change", "observer-stop"}
        _need(
            set(body)
            == (
                {"operation_id", "request_digest", "request"}
                if effect
                else {"operation_id", "request_digest"}
            )
        )
        _hex_field(body["operation_id"], 32)
        _hex_field(body["request_digest"], 64)
        if not effect:
            return
        request = body["request"]
        if operation == "observer-stop":
            _observer_request(request)
            return
        _need(type(request) is dict)
        request = cast("dict[str, object]", request)
        _need(
            type(request.get("action")) is str
            and request["action"] in {"pause", "resume", "replace", "reset"}
        )
        fields = {"action", "expected_revision"}
        if request["action"] == "replace":
            fields |= {"on_calendar", "randomized_delay_sec"}
        _need(set(request) == fields)
        _hex_field(request["expected_revision"], 64)
        if request["action"] == "replace":
            _schedule_values(request)


@dataclass(frozen=True)
class HostRequest:
    request_id: str
    operation: str
    body: dict[str, object] = field(default_factory=dict)

    @classmethod
    def parse(cls, value: dict[str, object]) -> HostRequest:
        _need(set(value) == {"schema_version", "request_id", "operation", "body"})
        _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
        request_id, operation = value["request_id"], value["operation"]
        _need(type(request_id) is str and _HEX32.fullmatch(request_id) is not None)
        _need(type(operation) is str and operation in _OPERATIONS)
        body = value["body"]
        _need(type(body) is dict)
        body = cast("dict[str, object]", body)
        if operation in {
            "schedule-validate",
            "schedule-change",
            "schedule-outcome",
            "observer-status",
            "observer-stop",
            "observer-outcome",
            "journal-read",
        }:
            _host_action_request(operation, body)
        elif operation == "config-read":
            _config_read_request(body)
        elif operation == "config-prepare":
            _managed_request(body)
        elif operation in {"config-apply", "config-outcome"}:
            expected = {"operation_id", "request_digest"}
            if operation == "config-apply":
                expected |= {
                    "managed",
                    "candidate_revision",
                    "config_fingerprint",
                    "preview_operation_id",
                    "required_selectors",
                }
            _need(set(body) == expected)
            _hex_field(body["operation_id"], 32)
            _hex_field(body["request_digest"], 64)
            if operation == "config-apply":
                _managed_request(body["managed"])
                _hex_field(body["candidate_revision"], 64)
                _hex_field(body["config_fingerprint"], 64)
                _hex_field(body["preview_operation_id"], 32)
                selectors = body["required_selectors"]
                _need(type(selectors) is list and len(selectors) <= MAX_MANAGED_EDITS)
                selectors = cast("list[str]", selectors)
                _need(
                    all(
                        type(value) is str and 1 <= len(value) <= MAX_SELECTOR_CHARS
                        for value in selectors
                    )
                )
                _need(len(selectors) == len(set(selectors)))
        else:
            _need(not body)
        return cls(cast("str", request_id), cast("str", operation), cast("dict[str, object]", body))

    def wire(self) -> dict[str, object]:
        result: dict[str, object] = {
            "schema_version": 1,
            "request_id": self.request_id,
            "operation": self.operation,
            "body": self.body,
        }
        self.parse(result)
        return result


def reply_body(value: dict[str, object], request: HostRequest) -> dict[str, object]:
    _need(set(value) == {"schema_version", "request_id", "operation", "outcome", "body", "reason"})
    _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
    _need(value["request_id"] == request.request_id and value["operation"] == request.operation)
    _need(type(value["body"]) is dict)
    if value["outcome"] == "ok":
        _need(value["reason"] is None)
        return cast("dict[str, object]", value["body"])
    _need(value["outcome"] in ("denied", "unavailable") and not value["body"])
    _need(type(value["reason"]) is str and value["reason"] in _REASONS)
    raise HostProtocolError(cast("str", value["reason"]))


@dataclass(frozen=True)
class PeerCredentials:
    pid: int
    uid: int
    gid: int

    @classmethod
    def from_socket(cls, connection: socket.socket) -> PeerCredentials:
        try:
            values = _CREDENTIALS.unpack(
                connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _CREDENTIALS.size)
            )
        except (OSError, struct.error):
            raise HostProtocolError(_PEER_REFUSED) from None
        return cls(*values)


class LivePeer:
    """Own only the socket's original peer pidfd, never a numeric-PID replacement."""

    def __init__(self, connection: socket.socket, *, allow_projected_root: bool = False) -> None:
        self._lock = threading.RLock()
        self._borrowed = False
        self.credentials = PeerCredentials.from_socket(connection)
        self.pidfd = -1
        try:
            if allow_projected_root:
                _need(self.credentials == PeerCredentials(0, 65534, 65534), "peer-refused")
            else:
                _need(self.credentials.pid > 0, "peer-refused")
            descriptor = connection.getsockopt(socket.SOL_SOCKET, SO_PEERPIDFD)
            _need(type(descriptor) is int and descriptor >= 0, "peer-refused")
            self.pidfd = descriptor
            os.set_inheritable(descriptor, False)  # noqa: FBT003 - positional-only OS primitive
            self.check()
        except (OSError, ValueError, HostProtocolError):
            self.close()
            raise HostProtocolError(_PEER_REFUSED) from None

    def check(self) -> None:
        with self._lock:
            self._check_original()

    def _check_original(self) -> None:
        _need(self.pidfd >= 0, "peer-refused")
        try:
            poller = select.poll()
            poller.register(self.pidfd, select.POLLIN)
            _need(not poller.poll(0), "peer-refused")
            with Path(f"/proc/self/fdinfo/{self.pidfd}").open("rb") as stream:
                data = stream.read(_PROC_BYTES + 1)
            _need(len(data) <= _PROC_BYTES, "peer-refused")
            pids = [line.split()[1:] for line in data.splitlines() if line.startswith(b"Pid:")]
            _need(len(pids) == 1 and len(pids[0]) == 1, "peer-refused")
            _need(int(pids[0][0]) == self.credentials.pid, "peer-refused")
        except (OSError, ValueError, IndexError):
            raise HostProtocolError(_PEER_REFUSED) from None

    def close(self) -> None:
        with self._lock:
            _need(not self._borrowed, _PEER_REFUSED)
            if self.pidfd >= 0:
                descriptor, self.pidfd = self.pidfd, -1
                os.close(descriptor)

    @contextmanager
    def borrow_original_pidfd(self) -> Iterator[int]:
        """Pin the exact socket-derived descriptor while one native send uses it."""
        with self._lock:
            _need(not self._borrowed, _PEER_REFUSED)
            self._check_original()
            self._borrowed = True
            try:
                yield self.pidfd
                self._check_original()
            finally:
                self._borrowed = False


def configure_listener(listener: socket.socket) -> None:
    """Call before accept; accepted sockets must inherit this kernel setting."""
    _need(listener.family == socket.AF_UNIX and listener.type == socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    _need(listener.getsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED) == 1, "peer-refused")


def _ancillary(controls: list[tuple[int, int, bytes]], flags: int) -> list[PeerCredentials]:
    credentials = []
    descriptors: set[int] = set()
    refused = bool(flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC))
    for level, kind, data in controls:
        if level == socket.SOL_SOCKET and kind in (socket.SCM_RIGHTS, SCM_PIDFD):
            refused = True
            # Only known descriptor controls carry owned FD integers. Dispose
            # complete entries even when the enclosing control is malformed.
            values = array.array("i")
            values.frombytes(data[: len(data) - len(data) % values.itemsize])
            descriptors.update(value for value in values if value >= 0)
        elif level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS:
            if len(data) != _CREDENTIALS.size:
                refused = True
            else:
                credentials.append(PeerCredentials(*_CREDENTIALS.unpack(data)))
        else:
            refused = True
    for descriptor in descriptors:
        try:
            os.close(descriptor)
        except OSError:
            refused = True
    _need(not refused and len(credentials) <= 1, "peer-refused")
    return credentials


def remaining(deadline: float) -> float:
    result = deadline - time.monotonic()
    _need(result > 0, "timeout")
    return result


def _receive(
    connection: socket.socket, count: int, deadline: float, expected: PeerCredentials
) -> bytes:
    connection.settimeout(remaining(deadline))
    try:
        data, controls, flags, _ = connection.recvmsg(
            count, _ANCILLARY_BYTES, socket.MSG_CMSG_CLOEXEC
        )
    except TimeoutError:
        raise HostProtocolError(_TIMEOUT) from None
    except OSError:
        raise HostProtocolError(_PEER_REFUSED) from None
    credentials = _ancillary(controls, flags)
    if data:
        _need(credentials == [expected], "peer-refused")
    remaining(deadline)
    return data


def receive_frame(
    connection: socket.socket, *, deadline: float, expected: PeerCredentials
) -> dict[str, object]:
    """Read one frame and exact EOF, with credentials on every data fragment."""
    _need(connection.getsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED) == 1, "peer-refused")

    def exact(count: int) -> bytes:
        buffer = bytearray()
        while len(buffer) < count:
            data = _receive(connection, min(65536, count - len(buffer)), deadline, expected)
            _need(bool(data))
            buffer.extend(data)
        return bytes(buffer)

    length = _HEADER.unpack(exact(_HEADER.size))[0]
    _need(1 <= length <= MAX_FRAME_BYTES)
    body = exact(length)
    _need(not _receive(connection, 1, deadline, expected))
    result = decode_object(body)
    remaining(deadline)
    return result


def send_frame(connection: socket.socket, value: dict[str, object], *, deadline: float) -> None:
    body = encode_object(value)
    connection.settimeout(remaining(deadline))
    try:
        connection.sendall(_HEADER.pack(len(body)) + body)
    except TimeoutError:
        raise HostProtocolError(_TIMEOUT) from None
    except OSError:
        raise HostProtocolError(_UNAVAILABLE) from None
    remaining(deadline)


class ExchangeBudget:
    def __init__(self) -> None:
        self.deadline = time.monotonic() + SERVER_SECONDS
        self.inspection_used = 0.0

    def inspection_remaining(self) -> float:
        available = INSPECTION_SECONDS - self.inspection_used
        _need(available > 0, "timeout")
        return min(remaining(self.deadline), available)

    def inspect(self, callback: Callable[[float], object]) -> object:
        available = self.inspection_remaining()
        started = time.monotonic()
        try:
            result = callback(available)
        finally:
            self.inspection_used += time.monotonic() - started
        self.inspection_remaining()
        return result


class Exchange:
    """Retain the original peer through parsing, reauthentication and response."""

    def __init__(
        self,
        connection: socket.socket,
        authenticate: Callable[[LivePeer, float], object],
        budget: ExchangeBudget,
    ) -> None:
        self.connection, self.authenticate, self.budget = connection, authenticate, budget
        self.peer = LivePeer(connection)
        self._rootless_custody: RootlessCustodyOffer | None = None
        self.dispatched = self.responded = False
        self._dispatch_complete = False
        try:
            self.context = self._authenticate()
            deadline = min(self.budget.deadline, time.monotonic() + READ_SECONDS)
            self.request = HostRequest.parse(
                receive_frame(connection, deadline=deadline, expected=self.peer.credentials)
            )
        except BaseException:
            self.close()
            raise

    def _authenticate(self) -> object:
        self.peer.check()
        result = self.budget.inspect(lambda seconds: self.authenticate(self.peer, seconds))
        self.peer.check()
        return result

    def dispatch(self, callback: Callable[[HostRequest, object, float], object]) -> object:
        _need(not self.dispatched and not self.responded)
        self.dispatched = True
        self.context = self._authenticate()
        result = self.budget.inspect(lambda seconds: callback(self.request, self.context, seconds))
        self._dispatch_complete = True
        return result

    def respond(self, *, outcome: str, body: dict[str, object], reason: str | None = None) -> None:
        _need(not self.responded)
        _need(outcome != "ok" or self._dispatch_complete)
        value: dict[str, object] = {
            **self.request.wire(),
            "outcome": outcome,
            "body": body,
            "reason": reason,
        }
        try:
            reply_body(value, self.request)
        except HostProtocolError:
            _need(outcome in ("denied", "unavailable") and reason in _REASONS and not body)
        self.responded = True
        self.peer.check()
        send_frame(
            self.connection,
            value,
            deadline=min(self.budget.deadline, time.monotonic() + WRITE_SECONDS),
        )
        self.connection.shutdown(socket.SHUT_WR)

    def close(self) -> None:
        self.peer.close()

    def retain_rootless_custody(
        self, context: object, *, observation_deadline_ns: int
    ) -> RootlessCustodyOffer:
        """Available only to the protected daemon after its own exact role check."""
        _need(context is self.context and self._rootless_custody is None and not self.responded)
        _need(
            type(observation_deadline_ns) is int and observation_deadline_ns > time.monotonic_ns()
        )
        self.peer.check()
        offer = RootlessCustodyOffer(self, context, observation_deadline_ns, _key=_CUSTODY_KEY)
        self._rootless_custody = offer
        return offer

    def __enter__(self) -> Exchange:
        return self

    def __exit__(
        self,
        _kind: type[BaseException] | None,
        _error: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()


def receive_exchange(
    connection: socket.socket,
    authenticate: Callable[[LivePeer, float], object],
    *,
    budget: ExchangeBudget | None = None,
) -> Exchange:
    return Exchange(connection, authenticate, budget or ExchangeBudget())


def client_exchange(
    connection: socket.socket,
    request: HostRequest,
    *,
    deadline: float,
    expected: PeerCredentials,
) -> dict[str, object]:
    """The caller independently authenticates the pinned endpoint before this."""
    send_frame(connection, request.wire(), deadline=deadline)
    connection.shutdown(socket.SHUT_WR)
    return reply_body(receive_frame(connection, deadline=deadline, expected=expected), request)


# This is not a HostRequest operation. The only bridge name remains outside
# the rootless API's projected `api` subdirectory. Installation is separate.
_CUSTODY_ADDRESS = "/run/hfcache-host-helper/provider-custody.sock"
FIXTURE_CUSTODY_ADDRESS = (
    "/run/hfcache-stg003-rootless-fixture/helper-custody/provider-custody.sock"
)
FIXTURE_CUSTODY_PARENT_LABEL = b"system_u:object_r:hfcache_stg003_fixture_custody_dir_t:s0"
_CUSTODY_CHALLENGE_BYTES = 32
_CUSTODY_ATTEMPT_BYTES = 16
_CUSTODY_REQUEST = struct.Struct("!4s32s")
_CUSTODY_REPLY = struct.Struct("!4s32sQ")
_CUSTODY_REQUEST_TAG = b"HPC1"
_CUSTODY_REPLY_TAG = b"HPR1"
_CUSTODY_MAX_CONTROL = socket.CMSG_SPACE(_CREDENTIALS.size) + socket.CMSG_SPACE(4 * 4)
_CUSTODY_KEY = object()
_SO_PEERSEC = 31
_CUSTODY_LABEL_BYTES = 1024
_PROC_START_TICKS = 19


_FIXED_HELPER_LABEL = b"system_u:system_r:hfcache_host_helper_t:s0"
_FIXED_BROKER_LABEL = b"system_u:system_r:hfcache_storage_provider_broker_t:s0"
_SYSTEMD_FD_FIRST = 3
_PROC_SUPER_MAGIC = 0x9FA0
_STATFS_WORDS = 32
_X86_64_WORD_BYTES = 8
_REQUIRED_HELPER_FILES = 2
_MAX_MANAGER_FILES = 8


@dataclass(frozen=True, slots=True)
class _HelperProcFile:
    descriptor: int
    device: int
    inode: int
    owner_uid: int
    path: str

    def read(self) -> bytes:
        def prove() -> None:
            descriptor = self.descriptor
            info = os.fstat(descriptor)
            _need(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o222, _PEER_REFUSED)
            _need(
                info.st_uid == self.owner_uid
                and (info.st_dev, info.st_ino) == (self.device, self.inode)
            )
            _need(not os.get_inheritable(descriptor), _PEER_REFUSED)
            flags = fcntl.fcntl(descriptor, fcntl.F_GETFL)
            _need(not flags & os.O_PATH and flags & os.O_ACCMODE == os.O_RDONLY, _PEER_REFUSED)
            _need(str(Path(f"/proc/self/fd/{descriptor}").readlink()) == self.path, _PEER_REFUSED)

        prove()
        raw = os.pread(self.descriptor, _PROC_BYTES + 1, 0)
        _need(0 < len(raw) <= _PROC_BYTES, _PEER_REFUSED)
        prove()
        return raw


def require_procfs_descriptor(descriptor: int) -> None:
    """Check the native filesystem on the actual inherited description."""
    import ctypes  # noqa: PLC0415 - only the approved x86-64 broker needs the native ABI

    _need(os.uname().machine == "x86_64" and ctypes.sizeof(ctypes.c_long) == _X86_64_WORD_BYTES)
    fstatfs = ctypes.CDLL(None, use_errno=True).fstatfs
    fstatfs.argtypes = (ctypes.c_int, ctypes.c_void_p)
    fstatfs.restype = ctypes.c_int
    fs = (ctypes.c_long * _STATFS_WORDS)()
    _need(fstatfs(descriptor, ctypes.byref(fs)) == 0 and fs[0] == _PROC_SUPER_MAGIC)


def _require_manager_broker() -> None:
    _need(os.getresuid() == os.getresgid() == (0, 0, 0) and os.getppid() == 1)
    _need(_custody_proc(os.getpid(), "attr/current").rstrip(b"\n\0") == _FIXED_BROKER_LABEL)


@dataclass(frozen=True, slots=True)
class _HelperGenerationFiles:
    owner_pid: int
    stat: _HelperProcFile
    cgroup: _HelperProcFile


@dataclass(frozen=True, slots=True)
class RootlessCustodyPeer:
    """Expected fixed actor from protected startup, never from the wire."""

    pid: int
    start_ticks: int
    cgroup: str
    security_label: bytes
    _manager_files: _HelperGenerationFiles | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        _need(type(self.pid) is int and self.pid >= _MIN_PROCESS_ID, _PEER_REFUSED)
        _need(type(self.start_ticks) is int and self.start_ticks > 0, _PEER_REFUSED)
        _need(
            type(self.cgroup) is str
            and self.cgroup.startswith("/")
            and ".." not in self.cgroup.split("/")
            and "\n" not in self.cgroup
            and len(self.cgroup) < _PROC_BYTES,
            _PEER_REFUSED,
        )
        _need(
            type(self.security_label) is bytes
            and 0 < len(self.security_label) <= _CUSTODY_LABEL_BYTES
            and not any(char in self.security_label for char in (b"\0", b"\n")),
            _PEER_REFUSED,
        )

    def with_manager_helper_files(self) -> RootlessCustodyPeer:
        """Use the two read-only helper proc files inherited by this system manager broker."""
        _need(os.environ.get("LISTEN_PID") == str(os.getpid()), _PEER_REFUSED)
        names = os.environ.get("LISTEN_FDNAMES", "").split(":")
        _need(
            _REQUIRED_HELPER_FILES <= len(names) <= _MAX_MANAGER_FILES
            and len(names) == len(set(names))
        )
        _need(os.environ.get("LISTEN_FDS") == str(len(names)), _PEER_REFUSED)

        _need({"custody-helper-stat", "custody-helper-cgroup"} <= set(names), _PEER_REFUSED)
        return self._with_helper_files(
            _SYSTEMD_FD_FIRST + names.index("custody-helper-stat"),
            _SYSTEMD_FD_FIRST + names.index("custody-helper-cgroup"),
            inherited=True,
        )

    def _with_helper_files(
        self, stat_fd: int, cgroup_fd: int, *, inherited: bool = False
    ) -> RootlessCustodyPeer:
        """Bind original read-only proc descriptions to this broker and helper generation."""
        _need(self._manager_files is None and self.security_label == _FIXED_HELPER_LABEL)
        _require_manager_broker()

        def capture(leaf: str, descriptor: int) -> _HelperProcFile:
            info = os.fstat(descriptor)
            # ProtectProc may give this broker a different procfs superblock from PID 1.
            require_procfs_descriptor(descriptor)
            if inherited:
                os.set_inheritable(descriptor, False)  # noqa: FBT003 - PID 1 supplied this slot
            return _HelperProcFile(
                descriptor, info.st_dev, info.st_ino, os.geteuid(), f"/proc/{self.pid}/{leaf}"
            )

        files = _HelperGenerationFiles(
            os.getpid(), capture("stat", stat_fd), capture("cgroup", cgroup_fd)
        )
        _need(files.stat.device == files.cgroup.device and files.stat.inode != files.cgroup.inode)
        result = RootlessCustodyPeer(self.pid, self.start_ticks, self.cgroup, self.security_label)
        object.__setattr__(result, "_manager_files", files)
        result.require_generation()
        return result

    def require_generation(self, *, account: Callable[[bytes], None] | None = None) -> None:
        files = self._manager_files
        if files is not None:
            _need(os.getpid() == files.owner_pid, _PEER_REFUSED)
        raw = _custody_proc(self.pid, "stat") if files is None else files.stat.read()
        if account is not None:
            account(raw)
        fields = raw.rpartition(b") ")[2].split()
        _need(raw.startswith(f"{self.pid} (".encode()) and len(fields) > _PROC_START_TICKS)
        _need(fields[_PROC_START_TICKS] == str(self.start_ticks).encode(), _PEER_REFUSED)
        group = _custody_proc(self.pid, "cgroup") if files is None else files.cgroup.read()
        if account is not None:
            account(group)
        _need(group == ("0::" + self.cgroup + "\n").encode(), _PEER_REFUSED)


@dataclass(frozen=True, slots=True)
class RootlessCustodyLaunch:
    """Correlate one authenticated status request with a protected broker startup."""

    broker: RootlessCustodyPeer
    attempt_id: bytes
    disposable: bool = False

    @property
    def custody_address(self) -> str:
        return FIXTURE_CUSTODY_ADDRESS if self.disposable else _CUSTODY_ADDRESS

    def __post_init__(self) -> None:
        _need(type(self.disposable) is bool, _PEER_REFUSED)
        _need(type(self.broker) is RootlessCustodyPeer, _PEER_REFUSED)
        _need(
            type(self.attempt_id) is bytes
            and len(self.attempt_id) == _CUSTODY_ATTEMPT_BYTES
            and any(self.attempt_id)
        )


def _require_custody_root(peer: PeerCredentials) -> None:
    _need(os.getresuid() == (0, 0, 0) and (peer.uid, peer.gid) == (0, 0), _PEER_REFUSED)


def configure_rootless_custody_listener(listener: socket.socket) -> None:
    """Ensure accepted frames have native creds even before the receiver runs."""
    _need(listener.family == socket.AF_UNIX and listener.type == socket.SOCK_SEQPACKET)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    _need(listener.getsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED) == 1, _PEER_REFUSED)


def wait_rootless_custody_disconnect(channel: socket.socket, *, deadline: float) -> None:
    """Keep the original observation until the one private connection closes."""
    poller = select.poll()
    poller.register(channel, select.POLLHUP | select.POLLERR | select.POLLNVAL)
    events = poller.poll(math.ceil(remaining(deadline) * 1000))
    _need(events == [(channel.fileno(), select.POLLHUP)], _PEER_REFUSED)
    body, controls, flags, _ = channel.recvmsg(
        1, _CUSTODY_MAX_CONTROL, socket.MSG_DONTWAIT | socket.MSG_CMSG_CLOEXEC
    )
    credentials = _ancillary(controls, flags)
    _need(not body and not credentials, _PEER_REFUSED)
    remaining(deadline)


def _custody_name(address: object) -> bool:
    if address == _CUSTODY_ADDRESS:
        return True
    # The protected listener binds relative to its own held directory via procfd.
    # Never use a peer's advertised descriptor number to open anything here.
    return isinstance(address, str) and bool(
        re.fullmatch(
            r"/proc/self/fd/[1-9][0-9]{0,9}/" + re.escape(Path(_CUSTODY_ADDRESS).name), address
        )
    )


def _custody_proc(pid: int, name: str) -> bytes:
    with Path(f"/proc/{pid}/{name}").open("rb") as handle:
        raw = handle.read(_PROC_BYTES + 1)
    _need(0 < len(raw) <= _PROC_BYTES, _PEER_REFUSED)
    return raw


class _CustodyChannel:
    def __init__(
        self, channel: socket.socket, expected: RootlessCustodyPeer, *, server: bool
    ) -> None:
        _need(type(expected) is RootlessCustodyPeer, _PEER_REFUSED)
        expected.__post_init__()
        _need(channel.family == socket.AF_UNIX and channel.type == socket.SOCK_SEQPACKET)
        address = channel.getsockname() if server else channel.getpeername()
        _need(_custody_name(address))
        if not server:
            channel.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        _need(channel.getsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED) == 1, _PEER_REFUSED)
        self.channel, self.expected = channel, expected
        self.peer = LivePeer(channel)
        try:
            self.check()
        except BaseException:
            self.peer.close()
            raise

    def check(self) -> None:
        self.peer.check()
        credentials = PeerCredentials.from_socket(self.channel)
        _require_custody_root(credentials)
        _need(
            credentials == self.peer.credentials and credentials.pid == self.expected.pid,
            _PEER_REFUSED,
        )
        label = self.channel.getsockopt(socket.SOL_SOCKET, _SO_PEERSEC, _CUSTODY_LABEL_BYTES)
        _need(label.rstrip(b"\0") == self.expected.security_label, _PEER_REFUSED)
        self.expected.require_generation()
        self.peer.check()

    def close(self) -> None:
        self.peer.close()


@contextmanager
def connected_rootless_custody_peer(
    channel: socket.socket, expected: RootlessCustodyPeer
) -> Iterator[None]:
    """Pin the protected helper before announcing a queued private exchange."""
    link = _CustodyChannel(channel, expected, server=False)
    try:
        yield
        link.check()
    finally:
        link.close()


@contextmanager
def _custody_packet(
    link: _CustodyChannel, count: int, *, rights: int, deadline: float
) -> Iterator[tuple[bytes, list[int]]]:
    """Keep all actual received slots until the caller validates and adopts one."""
    link.check()
    link.channel.settimeout(remaining(deadline))
    data, controls, flags, _ = link.channel.recvmsg(
        count, _CUSTODY_MAX_CONTROL, socket.MSG_CMSG_CLOEXEC
    )
    credentials, descriptors = [], []
    unexpected = False
    try:
        for level, kind, value in controls:
            if level == socket.SOL_SOCKET and kind in {socket.SCM_RIGHTS, SCM_PIDFD}:
                body = array.array("i")
                body.frombytes(value[: len(value) - len(value) % body.itemsize])
                descriptors.extend(body)
                unexpected |= kind != socket.SCM_RIGHTS or len(value) != len(body) * body.itemsize
            elif level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS:
                if len(value) == _CREDENTIALS.size:
                    credentials.append(PeerCredentials(*_CREDENTIALS.unpack(value)))
                else:
                    unexpected = True
            else:
                unexpected = True
        _need(not unexpected and not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC))
        _need(len(data) == count and len(descriptors) == rights)
        _need(credentials == [link.peer.credentials], _PEER_REFUSED)
        link.check()
        remaining(deadline)
        yield data, descriptors
    finally:
        failure = None
        for descriptor in descriptors:
            try:
                os.close(descriptor)
            except OSError as error:
                failure = error
        if failure is not None:
            raise HostProtocolError(_PEER_REFUSED) from failure


class RootlessCustodyOffer:
    """One export attempt from a still-authenticated original helper exchange."""

    def __init__(
        self, exchange: Exchange, context: object, observation_deadline_ns: int, *, _key: object
    ) -> None:
        _need(_key is _CUSTODY_KEY and type(exchange) is Exchange)
        self._exchange, self._context, self._original = exchange, context, exchange.peer
        self._pid = os.getpid()
        self._inspection_deadline = observation_deadline_ns / 10**9
        self._lock = threading.Lock()
        self._spent = False

    def export(
        self,
        channel: socket.socket,
        expected: RootlessCustodyPeer,
        *,
        deadline: float,
        require_current: Callable[[], None] | None = None,
    ) -> float:
        """Transfer the original live API peer fd and return its absolute expiry."""
        _need(os.getpid() == self._pid, _PEER_REFUSED)
        link = _CustodyChannel(channel, expected, server=True)
        try:
            with self._lock:
                exchange = self._exchange
                _need(exchange.context is self._context and exchange.peer is self._original)
                _need(
                    exchange._rootless_custody is self  # noqa: SLF001 - exact owner and lifetime
                    and not exchange.responded
                    and not self._spent
                )
                expires = min(
                    deadline,
                    self._inspection_deadline,
                    exchange.budget.deadline,
                    time.monotonic() + WRITE_SECONDS,
                )
                with _custody_packet(link, _CUSTODY_REQUEST.size, rights=0, deadline=expires) as (
                    request,
                    _,
                ):
                    tag, challenge = _CUSTODY_REQUEST.unpack(request)
                    _need(tag == _CUSTODY_REQUEST_TAG)
                with self._original.borrow_original_pidfd() as descriptor:
                    _need(not exchange.responded)
                    link.check()
                    if require_current is not None:
                        require_current()
                    channel.settimeout(remaining(expires))
                    payload = _CUSTODY_REPLY.pack(
                        _CUSTODY_REPLY_TAG, challenge, int(expires * 10**9)
                    )
                    self._spent = True  # Even an ambiguous native send is never attempted again.
                    sent = channel.sendmsg(
                        [payload],
                        [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [descriptor]))],
                    )
                    _need(sent == len(payload))
                    link.check()
                    remaining(expires)
                    return expires
        finally:
            link.close()


class HeldRootlessCustody:
    """Task-local received owner, valid only alongside its actual API socket pin."""

    def __init__(
        self, descriptor: int, api_peer: LivePeer, expires_ns: int, *, _key: object
    ) -> None:
        _need(_key is _CUSTODY_KEY and type(api_peer) is LivePeer)
        self._pid, self._descriptor, self._api_peer = os.getpid(), descriptor, api_peer
        self._expires_ns = expires_ns
        self._lock = threading.RLock()
        self._borrowed = False

    @property
    def expires_ns(self) -> int:
        return self._expires_ns

    def _validate(self) -> None:
        _need(os.getpid() == self._pid and time.monotonic_ns() < self._expires_ns, _PEER_REFUSED)
        _need(self._descriptor >= 0, _PEER_REFUSED)
        self._api_peer.check()
        _need(fcntl.fcntl(self._descriptor, fcntl.F_GETFD) == fcntl.FD_CLOEXEC, _PEER_REFUSED)
        with Path(f"/proc/self/fdinfo/{self._descriptor}").open("rb") as handle:
            raw = handle.read(_PROC_BYTES + 1)
        _need(0 < len(raw) <= _PROC_BYTES, _PEER_REFUSED)
        pid = self._api_peer.credentials.pid
        _need(
            [line for line in raw.splitlines() if line.startswith(b"Pid:")]
            == [f"Pid:\t{pid}".encode()],
            _PEER_REFUSED,
        )
        first, second = os.fstat(self._descriptor), os.fstat(self._api_peer.pidfd)
        _need((first.st_dev, first.st_ino) == (second.st_dev, second.st_ino), _PEER_REFUSED)
        poll = select.poll()
        poll.register(self._descriptor, select.POLLIN | select.POLLHUP | select.POLLERR)
        _need(not poll.poll(0), _PEER_REFUSED)
        self._api_peer.check()

    @contextmanager
    def borrow(self) -> Iterator[int]:
        with self._lock:
            _need(not self._borrowed, _PEER_REFUSED)
            self._validate()
            self._borrowed = True
            try:
                yield self._descriptor
                self._validate()
            finally:
                self._borrowed = False

    def close(self) -> None:
        _need(os.getpid() == self._pid, _PEER_REFUSED)
        with self._lock:
            _need(not self._borrowed, _PEER_REFUSED)
            if self._descriptor >= 0:
                descriptor, self._descriptor = self._descriptor, -1
                os.close(descriptor)


def request_rootless_custody(
    channel: socket.socket, expected: RootlessCustodyPeer, api_peer: LivePeer, *, deadline: float
) -> HeldRootlessCustody:
    """Offer no inputs beyond one fresh challenge; require the genuine pidfd loan."""
    _need(type(api_peer) is LivePeer)
    api_peer.check()
    deadline = min(deadline, time.monotonic() + SERVER_SECONDS)
    link = _CustodyChannel(channel, expected, server=False)
    retiring_link = False
    try:
        challenge = os.urandom(_CUSTODY_CHALLENGE_BYTES)
        request = _CUSTODY_REQUEST.pack(_CUSTODY_REQUEST_TAG, challenge)
        link.check()
        channel.settimeout(min(remaining(deadline), WRITE_SECONDS))
        _need(channel.send(request) == len(request))
        with _custody_packet(link, _CUSTODY_REPLY.size, rights=1, deadline=deadline) as (
            reply,
            fds,
        ):
            tag, response, expires_ns = _CUSTODY_REPLY.unpack(reply)
            _need(tag == _CUSTODY_REPLY_TAG and response == challenge)
            # The reply wait includes ordinary helper authentication. Only an
            # authenticated reply can start the receiver's bounded loan (ADR 182).
            expires = min(expires_ns, int(min(deadline, time.monotonic() + WRITE_SECONDS) * 10**9))
            result = HeldRootlessCustody(fds[0], api_peer, expires, _key=_CUSTODY_KEY)
            result._validate()  # noqa: SLF001 - validate before removing actual received slot
            retiring_link = True  # Any link close error keeps the right in packet cleanup.
            link.close()
            fds.clear()
        return result
    finally:
        if not retiring_link:
            link.close()
