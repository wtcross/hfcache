"""Bounded pull-worker IPC with original-peer proof and exact report retries.

No process is spawned and no database is opened here. The controller handler owns
short transactions and exact duplicate/sequence decisions. Listener drain retains
report delivery until that handler has joined or reconciled its active owners.
"""

import array
import json
import math
import os
import socket
import stat
import struct
import threading
import time
from contextlib import AbstractContextManager, contextmanager, nullcontext
from typing import TYPE_CHECKING, Protocol, Self, runtime_checkable

from hfcache.api.lifecycle import open_directory
from hfcache.archive_scope_identity import ArchiveCustodyIdentity
from hfcache.job_effect_protocol import (
    EffectClaimed,
    EffectClaimReply,
    EffectOwnerAck,
    EffectPinReceipt,
    EffectPlanningTicket,
    EffectPlanReply,
    EffectPreparationReceipt,
    EffectPreparedAck,
    EffectResizeReply,
    EffectSampleReply,
    EffectWait,
    PublicationPermit,
    WorkerAdoptPrepared,
    WorkerEffectCapacity,
    WorkerEffectClaim,
    WorkerEffectDecline,
    WorkerEffectOwner,
    WorkerEffectPins,
    WorkerEffectPlan,
    WorkerEffectPrepared,
    WorkerEffectSample,
    require_resize_reply,
)
from hfcache.job_process import PeerProcess, observed_process_identity
from hfcache.job_protocol import (
    MAX_FRAME_BYTES,
    Claimed,
    ClaimIdle,
    ClaimReply,
    ControllerBinding,
    HelloReply,
    JobLease,
    JobProtocolError,
    JobTransportInterruptedError,
    ReportAck,
    ReportPayload,
    WorkerClaim,
    WorkerControlReply,
    WorkerControlRequest,
    WorkerHello,
    WorkerIdentity,
    WorkerReport,
    WorkerRequest,
    WorkerRole,
    canonical_bytes,
    capability_digest,
    decode_message,
    payload_digest,
)
from hfcache.job_scoped_protocol import (
    ScopedClaimed,
    ScopedClaimReply,
    WorkerScopedClaim,
    WorkerScopedHello,
)
from hfcache.job_target import TARGET_JOB_VERSION, NativeTargetRegistration
from hfcache.verification_protocol import PrivateSocketUnavailableError, check_peer, connect_private

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path
    from types import TracebackType

    from hfcache.archive_scope import ArchiveScopeReservation
    from hfcache.job_scoped_peer import ScopedCustodianPeer
    from hfcache.job_target_recovery import RecoveryHello

_HEADER = struct.Struct("!I")
_MAX_TIMEOUT = 60
_MAX_CONNECTIONS = 16
_MIN_FRAME_BYTES = 2
_MIN_FRAME_LIMIT = 1024


class JobHandler(Protocol):
    def claim(self, request: WorkerClaim, peer: PeerProcess) -> ClaimReply: ...
    def report(self, report: WorkerReport, peer: PeerProcess, *, role: WorkerRole) -> ReportAck: ...
    def control(
        self, request: WorkerControlRequest, peer: PeerProcess, *, role: WorkerRole
    ) -> WorkerControlReply: ...
    def drain(self) -> None: ...


@runtime_checkable
class ScopedJobHandler(Protocol):
    def scoped_owner(
        self, request: WorkerScopedHello, peer: PeerProcess
    ) -> ArchiveCustodyIdentity: ...
    def claim_scoped(self, request: WorkerScopedClaim, peer: PeerProcess) -> ScopedClaimReply: ...


@runtime_checkable
class PublicationJobHandler(Protocol):
    def adopt_prepared(
        self, request: WorkerAdoptPrepared, peer: PeerProcess
    ) -> PublicationPermit: ...


@runtime_checkable
class EffectJobHandler(Protocol):
    def plan_effect(self, request: WorkerEffectPlan, peer: PeerProcess) -> EffectPlanReply: ...
    def decline_effect(self, request: WorkerEffectDecline, peer: PeerProcess) -> EffectWait: ...
    def claim_effect(self, request: WorkerEffectClaim, peer: PeerProcess) -> EffectClaimReply: ...
    def finish_effect_preparation(
        self, request: WorkerEffectPrepared, peer: PeerProcess
    ) -> EffectPreparedAck: ...
    def authorize_effect_slot(
        self, request: WorkerEffectOwner, peer: PeerProcess
    ) -> EffectOwnerAck: ...
    def effect_pins(
        self, request: WorkerEffectPins, peer: PeerProcess
    ) -> ArchiveScopeReservation: ...
    def confirm_effect_pins(self, request: WorkerEffectPins, peer: PeerProcess) -> None: ...
    def effect_sample(
        self, request: WorkerEffectSample, peer: PeerProcess
    ) -> EffectSampleReply: ...
    def effect_capacity(
        self, request: WorkerEffectCapacity, peer: PeerProcess
    ) -> EffectResizeReply: ...


def _pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise JobProtocolError
        result[key] = value
    return result


def _read(connection: socket.socket, count: int, deadline: float, *, header: bool = False) -> bytes:
    result = bytearray()
    while len(result) < count:
        remaining = deadline - time.monotonic()
        # A missing reply allows a bounded re-read. Truncated frames fail the protocol.
        disconnect_error = (
            JobTransportInterruptedError if header and not result else JobProtocolError
        )
        if remaining <= 0:
            raise disconnect_error
        try:
            connection.settimeout(remaining)
            data, ancillary, flags, _ = connection.recvmsg(
                min(65536, count - len(result)),
                socket.CMSG_SPACE(32 * array.array("i").itemsize),
                socket.MSG_CMSG_CLOEXEC,
            )
        except ConnectionResetError, TimeoutError:
            raise disconnect_error from None
        for level, kind, body in ancillary:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                descriptors = array.array("i")
                descriptors.frombytes(body[: len(body) - (len(body) % descriptors.itemsize)])
                for descriptor in descriptors:
                    os.close(descriptor)
        if ancillary or flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC):
            raise JobProtocolError
        if not data:
            raise disconnect_error
        result.extend(data)
    return bytes(result)


def receive_message(
    connection: socket.socket, *, maximum: int = MAX_FRAME_BYTES, deadline: float
) -> object:
    try:
        size = _HEADER.unpack(_read(connection, _HEADER.size, deadline, header=True))[0]
        if not _MIN_FRAME_BYTES <= size <= maximum:
            raise JobProtocolError
        value = json.loads(_read(connection, size, deadline), object_pairs_hook=_pairs)
        canonical_bytes(value)  # Reject nonfinite/open values and bounded depth before dispatch.
    except OSError, ValueError, UnicodeError, RecursionError, struct.error:
        raise JobProtocolError from None
    else:
        return value


def send_message(
    connection: socket.socket, value: object, *, maximum: int = MAX_FRAME_BYTES
) -> None:
    body = canonical_bytes(value)
    if len(body) > maximum:
        raise JobProtocolError
    try:
        connection.sendall(_HEADER.pack(len(body)) + body)
    except BrokenPipeError, ConnectionResetError, TimeoutError:
        raise JobTransportInterruptedError from None
    except OSError:
        raise JobProtocolError from None


def _budgets(timeout: float, maximum: int) -> None:
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, int | float)
        or not math.isfinite(timeout)
        or not 0 < timeout <= _MAX_TIMEOUT
        or type(maximum) is not int
        or not _MIN_FRAME_LIMIT <= maximum <= MAX_FRAME_BYTES
    ):
        raise JobProtocolError


def _listener(listener: socket.socket, path: Path) -> None:
    parent = -1
    try:
        parent = open_directory(path.parent)
        directory = os.fstat(parent)
        info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if (
            listener.family != socket.AF_UNIX
            or listener.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_STREAM
            or not listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)
            or listener.getsockname() != str(path)
            or not stat.S_ISSOCK(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) not in {0o600, 0o660}
            or directory.st_uid not in {0, os.geteuid()}
            or stat.S_IMODE(directory.st_mode) & 0o022
        ):
            raise JobProtocolError
    except OSError, ValueError:
        raise JobProtocolError from None
    finally:
        if parent >= 0:
            os.close(parent)


@contextmanager
def _observe_fixture_reply(
    observer: Callable[[str, int, TracebackType | None], None], action: str, pid: int
) -> Iterator[None]:
    try:
        yield
    except Exception as error:
        observer(action, pid, error.__traceback__)
        raise


class JobServer:
    """One protected role endpoint; caller owns its inode and outer instance lock."""

    def __init__(  # noqa: PLR0913 - fixed protected endpoint and finite transport budgets
        self,
        listener: socket.socket,
        *,
        path: Path,
        role: WorkerRole,
        expected_uid: int,
        binding: ControllerBinding,
        authority_digest: str,
        handler: JobHandler,
        timeout_seconds: float = 5.0,
        max_frame_bytes: int = MAX_FRAME_BYTES,
        max_connections: int = 4,
        recovery: Callable[[socket.socket, PeerProcess, RecoveryHello], None] | None = None,
    ) -> None:
        _budgets(timeout_seconds, max_frame_bytes)
        if (
            role not in {"writer", "verifier"}
            or type(expected_uid) is not int
            or expected_uid < 0
            or type(max_connections) is not int
            or not 1 <= max_connections <= _MAX_CONNECTIONS
        ):
            raise JobProtocolError
        _listener(listener, path)
        self.binding = decode_message(ControllerBinding, binding)
        capability_digest(authority_digest)  # Canonical SHA-256 validation, without I/O.
        self.authority_digest = authority_digest
        self.role: WorkerRole = role
        self._recovery = recovery
        self.expected_uid, self.handler = expected_uid, handler
        self.timeout_seconds, self.max_frame_bytes = timeout_seconds, max_frame_bytes
        self._listener = listener
        self._capacity = threading.BoundedSemaphore(max_connections)
        self._mutex = threading.RLock()
        self._clients: set[threading.Thread] = set()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._draining = False
        self._closed = False
        self.rejected_messages = 0
        self.fixture_refusal_observer: Callable[[str, int, TracebackType | None], None] | None = (
            None
        )

    def start(self) -> None:
        with self._mutex:
            if self._thread is not None or self._closed:
                raise JobProtocolError
            self._listener.settimeout(0.1)
            self._thread = threading.Thread(
                target=self._serve, name="hfcache-job-ipc", daemon=False
            )
            self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                if not self._stop.is_set():
                    self._draining = True
                return
            if not self._capacity.acquire(blocking=False):
                connection.close()
                continue
            thread = threading.Thread(
                target=self._connection,
                args=(connection,),
                name="hfcache-job-message",
                daemon=False,
            )
            with self._mutex:
                self._clients.add(thread)
            try:
                thread.start()
            except RuntimeError:
                with self._mutex:
                    self._clients.remove(thread)
                self._capacity.release()
                connection.close()
                self._draining = True

    def _root_observation(self, value: object) -> object:
        from hfcache.job_controller import JobController  # noqa: PLC0415
        from hfcache.job_slot_status import SlotLookup, slot_status  # noqa: PLC0415
        from hfcache.job_target_recovery import OriginLookup  # noqa: PLC0415

        if not isinstance(self.handler, JobController):
            raise JobProtocolError
        if isinstance(value, dict) and value.get("action") == "observe_slot_retirement":
            return slot_status(self.handler, decode_message(SlotLookup, value))
        lookup = decode_message(OriginLookup, value)
        return self.handler.recovery_origin(lookup.attempt_id)

    def _fixture_reply(self, action: str, peer: PeerProcess) -> AbstractContextManager[None]:
        observe = self.fixture_refusal_observer
        if observe is None:
            return nullcontext()
        return _observe_fixture_reply(observe, action, peer.identity.pid)

    def _connection(self, connection: socket.socket) -> None:  # noqa: PLR0911 - disjoint wire versions
        try:
            with connection:
                connection.settimeout(self.timeout_seconds)
                root_lookup = (
                    self._recovery is not None
                    and struct.unpack(
                        "3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                    )[1]
                    == 0
                )
                if not root_lookup:
                    check_peer(connection, self.expected_uid)
                value = receive_message(
                    connection,
                    maximum=4096 if root_lookup else self.max_frame_bytes,
                    deadline=time.monotonic() + self.timeout_seconds,
                )
                if root_lookup:
                    send_message(connection, self._root_observation(value))
                    return
                if (
                    self._recovery is not None
                    and isinstance(value, dict)
                    and value.get("action") == "recover_target"
                ):
                    from hfcache.job_target_recovery import RecoveryHello  # noqa: PLC0415

                    hello = decode_message(RecoveryHello, value)
                    with (
                        PeerProcess.from_socket(
                            connection,
                            instance_id=hello.observer.instance_id,
                            expected_uid=self.expected_uid,
                            advertised=hello.observer,
                        ) as peer,
                        self._fixture_reply("recover_target", peer),
                    ):
                        self._recovery(connection, peer, hello)
                    return
                if isinstance(value, dict) and value.get("action") in {
                    "arm_effect_leaf",
                    "effect_leaf",
                    "join_effect_leaf",
                }:
                    from hfcache.job_effect_leaves import leaf_connection  # noqa: PLC0415

                    dispatcher = getattr(self.handler, "effect_dispatch", None)
                    if dispatcher is None:
                        raise JobProtocolError  # noqa: TRY301 - no effect protocol under a legacy handler
                    leaf_connection(
                        dispatcher,
                        connection,
                        value,
                        self.role,
                        self.expected_uid,
                        self.binding,
                        self.timeout_seconds,
                    )
                    return
                if isinstance(value, dict) and value.get("action") in {
                    "effect_prepared",
                    "adopt_prepared",
                    "publication_guard",
                    "publication_inventory",
                    "verification_guard",
                }:
                    self._prepared_connection(connection, value)
                    return
                if isinstance(value, dict) and value.get("action") == "authorize_effect_slot":
                    self._effect_owner_connection(connection, value)
                    return
                if isinstance(value, dict) and value.get("action") in {
                    "plan_effect",
                    "decline_effect",
                    "claim_effect",
                    "effect_pins",
                    "effect_capacity",
                    "effect_sample",
                }:
                    self._effect_connection(connection, value)
                    return
                if isinstance(value, dict) and value.get("action") in {
                    "hello_scoped",
                    "claim_scoped",
                }:
                    self._scoped_connection(connection, value)
                    return
                request = decode_message(WorkerRequest, value)
                advertised = (
                    request.worker if isinstance(request, WorkerHello | WorkerClaim) else None
                )
                instance = (
                    advertised.instance_id
                    if advertised is not None
                    else request.scope.worker_incarnation_id
                )
                with (
                    PeerProcess.from_socket(
                        connection,
                        instance_id=instance,
                        expected_uid=self.expected_uid,
                        advertised=advertised,
                    ) as peer,
                    self._fixture_reply(request.action, peer),
                ):
                    reply = self._dispatch(request, peer)
                    peer.check()
                    send_message(connection, reply, maximum=self.max_frame_bytes)
        except Exception:  # noqa: BLE001 - no private frame, capability or raw exception is echoed
            with self._mutex:
                self.rejected_messages += 1
        finally:
            with self._mutex:
                self._clients.discard(threading.current_thread())
            self._capacity.release()

    def _prepared_connection(self, connection: socket.socket, value: dict) -> None:
        if value.get("action") == "publication_inventory":
            from hfcache.scoped_publication_inventory import serve_inventory  # noqa: PLC0415

            serve_inventory(self, connection, value)
            return
        if value.get("action") == "publication_guard":
            from hfcache.job_publication_guard import serve_guard  # noqa: PLC0415

            serve_guard(self, connection, value)
            return
        if value.get("action") == "verification_guard":
            from hfcache.job_verification_guard import serve_verification_guard  # noqa: PLC0415

            serve_verification_guard(self, connection, value)
            return
        handler = getattr(self.handler, "effect_dispatch", None)
        request = (
            decode_message(WorkerAdoptPrepared, value)
            if value["action"] == "adopt_prepared"
            else decode_message(WorkerEffectPrepared, value)
        )
        receipt = request.receipt
        if (
            request.role != self.role
            or receipt.scope.binding() != self.binding
            or not isinstance(handler, EffectJobHandler)
        ):
            raise JobProtocolError
        with (
            PeerProcess.from_socket(
                connection,
                instance_id=receipt.scope.worker_incarnation_id,
                expected_uid=self.expected_uid,
            ) as peer,
            self._fixture_reply(request.action, peer),
        ):
            if isinstance(request, WorkerAdoptPrepared):
                if not isinstance(handler, PublicationJobHandler):
                    raise JobProtocolError
                ack = handler.adopt_prepared(request, peer)
                expected = PublicationPermit.for_request(request)
            else:
                ack = handler.finish_effect_preparation(request, peer)
                expected = EffectPreparedAck(
                    schema_version=4,
                    scope=receipt.scope,
                    plan_digest=receipt.plan_digest,
                    receipt_digest=receipt.digest,
                )
            if ack != expected:
                raise JobProtocolError
            peer.check()
            send_message(connection, ack, maximum=self.max_frame_bytes)

    def _effect_owner_connection(self, connection: socket.socket, value: dict) -> None:
        handler = getattr(self.handler, "effect_dispatch", None)
        request = decode_message(WorkerEffectOwner, value)
        if (
            self.role != "writer"
            or not isinstance(handler, EffectJobHandler)
            or request.grant.scope.binding() != self.binding
        ):
            raise JobProtocolError
        with (
            PeerProcess.from_socket(
                connection,
                instance_id=request.executor.instance_id,
                expected_uid=self.expected_uid,
                advertised=request.executor,
            ) as peer,
            self._fixture_reply(request.action, peer),
        ):
            result = handler.authorize_effect_slot(request, peer)
            if result != EffectOwnerAck.for_request(request):
                raise JobProtocolError
            peer.check()
            send_message(connection, result, maximum=self.max_frame_bytes)

    def _effect_connection(self, connection: socket.socket, value: dict) -> None:  # noqa: PLR0912
        handler = getattr(self.handler, "effect_dispatch", None)
        if not isinstance(handler, EffectJobHandler):
            raise JobProtocolError
        request = decode_message(
            WorkerEffectPlan
            | WorkerEffectDecline
            | WorkerEffectClaim
            | WorkerEffectPins
            | WorkerEffectCapacity
            | WorkerEffectSample,
            value,
        )
        discovery = isinstance(request, WorkerEffectPlan | WorkerEffectDecline | WorkerEffectClaim)
        worker = request.worker if discovery else None
        binding = request.binding if discovery else request.scope.binding()
        if request.role != self.role or binding != self.binding:
            raise JobProtocolError
        if discovery and request.owner.process != observed_process_identity(binding.execution_id):
            raise JobProtocolError
        instance = request.worker.instance_id if discovery else request.scope.worker_incarnation_id
        with (
            PeerProcess.from_socket(
                connection, instance_id=instance, expected_uid=self.expected_uid, advertised=worker
            ) as peer,
            self._fixture_reply(request.action, peer),
        ):
            with self._mutex:
                draining = self._draining
            if isinstance(request, WorkerEffectPlan | WorkerEffectClaim) and draining:
                reply = EffectWait(schema_version=4, outcome="idle", reason="draining")
            elif isinstance(request, WorkerEffectPlan):
                reply = decode_message(EffectPlanReply, handler.plan_effect(request, peer))
                if isinstance(reply, EffectPlanningTicket):
                    reply.require_request(request)
            elif isinstance(request, WorkerEffectDecline):
                reply = decode_message(EffectWait, handler.decline_effect(request, peer))
            elif isinstance(request, WorkerEffectClaim):
                reply = decode_message(EffectClaimReply, handler.claim_effect(request, peer))
                if isinstance(reply, EffectClaimed):
                    reply.require_request(request)
            elif isinstance(request, WorkerEffectSample):
                reply = decode_message(EffectSampleReply, handler.effect_sample(request, peer))
                if reply.scope != request.scope or reply.plan_digest != request.plan_digest:
                    raise JobProtocolError
            elif isinstance(request, WorkerEffectCapacity):
                reply = decode_message(EffectResizeReply, handler.effect_capacity(request, peer))
                require_resize_reply(reply, request)
            else:
                grant = handler.effect_pins(request, peer)
                if grant.scope != request.scope:
                    raise JobProtocolError
                grant.donate_producer_pins(connection, peer, request)
                expected = EffectPinReceipt(
                    **request.model_dump(exclude={"action", "role", "capability"}), state="sealed"
                )
                received = decode_message(
                    EffectPinReceipt,
                    receive_message(
                        connection,
                        maximum=self.max_frame_bytes,
                        deadline=time.monotonic() + self.timeout_seconds,
                    ),
                )
                if received != expected:
                    raise JobProtocolError
                grant.require_producer(peer)
                handler.confirm_effect_pins(request, peer)
                reply = expected.model_copy(update={"state": "confirmed"})
            peer.check()
            send_message(connection, reply, maximum=self.max_frame_bytes)

    def _scoped_connection(self, connection: socket.socket, value: dict) -> None:
        handler = self.handler
        if not isinstance(handler, ScopedJobHandler):
            raise JobProtocolError
        request = (
            decode_message(WorkerScopedHello, value)
            if value["action"] == "hello_scoped"
            else decode_message(WorkerScopedClaim, value)
        )
        if (
            request.role != self.role
            or request.binding != self.binding
            or (
                isinstance(request, WorkerScopedClaim)
                and request.owner.process != observed_process_identity(self.binding.execution_id)
            )
        ):
            raise JobProtocolError
        with PeerProcess.from_socket(
            connection,
            instance_id=request.worker.instance_id,
            expected_uid=self.expected_uid,
            advertised=request.worker,
        ) as peer:
            with self._mutex:
                draining = self._draining
            if draining and isinstance(request, WorkerScopedClaim):
                reply = ClaimIdle(schema_version=1, outcome="idle", reason="draining")
            elif isinstance(request, WorkerScopedHello):
                if draining:
                    raise JobProtocolError
                reply = decode_message(ArchiveCustodyIdentity, handler.scoped_owner(request, peer))
                if (
                    reply.process != observed_process_identity(self.binding.execution_id)
                    or reply.selection_digest != request.target_profile.selection_digest
                ):
                    raise JobProtocolError
            else:
                reply = decode_message(ScopedClaimReply, handler.claim_scoped(request, peer))
                if isinstance(reply, ScopedClaimed):
                    reply.require_request(request)
            peer.check()
            send_message(connection, reply, maximum=self.max_frame_bytes)

    def _dispatch(self, request: WorkerRequest, peer: PeerProcess) -> object:
        if isinstance(request, WorkerHello):
            if (
                request.role != self.role
                or request.archive_id != self.binding.archive_id
                or request.authority_digest != self.authority_digest
            ):
                raise JobProtocolError
            return HelloReply(schema_version=1, binding=self.binding)
        if isinstance(request, WorkerClaim):
            if request.role != self.role or request.binding != self.binding:
                raise JobProtocolError
            with self._mutex:
                draining = self._draining
            if draining:
                return ClaimIdle(schema_version=1, outcome="idle", reason="draining")
            reply = decode_message(ClaimReply, self.handler.claim(request, peer))
            if isinstance(reply, Claimed) and (
                reply.lease.scope.binding() != self.binding
                or reply.lease.scope.worker_incarnation_id != peer.identity.instance_id
                or (reply.lease.intent.command == "verify") != (self.role == "verifier")
            ):
                raise JobProtocolError
            return reply
        if request.scope.binding() != self.binding:
            raise JobProtocolError
        if isinstance(request, WorkerControlRequest):
            reply = decode_message(
                WorkerControlReply, self.handler.control(request, peer, role=self.role)
            )
            if reply.scope != request.scope:
                raise JobProtocolError
            return reply
        reply = decode_message(ReportAck, self.handler.report(request, peer, role=self.role))
        if (
            reply.scope != request.scope
            or reply.sequence != request.sequence
            or reply.payload_digest != payload_digest(request.payload)
        ):
            raise JobProtocolError
        return reply

    def stop_admission(self) -> None:
        with self._mutex:
            self._draining = True

    def drain(self) -> None:
        self.stop_admission()
        # This call must join/reconcile actual owners outside every SQL lease.
        # On failure the listener, active handoff and outer owner remain available.
        self.handler.drain()
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join()
        while True:
            with self._mutex:
                clients = tuple(self._clients)
            if not clients:
                break
            for client in clients:
                client.join()
        self._closed = True

    def close(self) -> None:
        if not self._closed:
            self.drain()

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class JobClient:
    """Fixed peer transport with one admitted attempt at a time."""

    def __init__(  # noqa: PLR0913 - fixed peer identity and finite transport budgets
        self,
        path: Path,
        *,
        role: WorkerRole,
        expected_uid: int,
        expected_socket_owner_uid: int | None = None,
        timeout_seconds: float = 5.0,
        max_frame_bytes: int = MAX_FRAME_BYTES,
    ) -> None:
        _budgets(timeout_seconds, max_frame_bytes)
        if (
            not path.is_absolute()
            or role not in {"writer", "verifier"}
            or type(expected_uid) is not int
            or expected_uid < 0
        ):
            raise JobProtocolError
        self.path, self.expected_uid = path, expected_uid
        self.role: WorkerRole = role
        self.expected_socket_owner_uid = expected_socket_owner_uid
        self.timeout_seconds, self.max_frame_bytes = timeout_seconds, max_frame_bytes
        self._attempt: JobClientAttempt | None = None
        self._scoped: bool | None = None
        self._effects = False
        self._draining = False
        self._mutex = threading.RLock()

    @property
    def lease(self) -> JobLease | None:
        attempt = self._attempt
        return None if attempt is None else attempt.lease

    @property
    def pending(self) -> WorkerReport | None:
        attempt = self._attempt
        return None if attempt is None else attempt.pending

    @property
    def draining(self) -> bool:
        attempt = self._attempt
        return self._draining or (attempt is not None and attempt.draining)

    def attempt(self, lease: JobLease) -> JobClientAttempt:
        """Return the original transport state for this accepted lease object."""
        with self._mutex:
            current = self._attempt
            if current is None or current.lease is not lease:
                raise JobProtocolError
            return current

    def _active_attempt(self) -> JobClientAttempt:
        current = self._attempt
        if current is None:
            raise JobProtocolError
        return current

    def _exchange(self, message: object, authority: object) -> object:
        return self.exchange_with_peer(message, authority)

    def exchange_with_peer(
        self,
        message: object,
        authority: object,
        *,
        before_send: Callable[[socket.socket], None] | None = None,
        after_reply: Callable[[socket.socket, object], None] | None = None,
    ) -> object:
        """Check the connected issuer before sending a capability and after its reply."""
        try:
            with connect_private(
                self.path,
                expected_uid=self.expected_uid,
                expected_socket_owner_uid=self.expected_socket_owner_uid,
                timeout_seconds=self.timeout_seconds,
            ) as connection:
                deadline = time.monotonic() + self.timeout_seconds
                if before_send is not None:
                    before_send(connection)
                send_message(connection, message, maximum=self.max_frame_bytes)
                result = decode_message(
                    authority,
                    receive_message(connection, maximum=self.max_frame_bytes, deadline=deadline),
                )
                if after_reply is not None:
                    after_reply(connection, result)
                return result
        except PrivateSocketUnavailableError, JobTransportInterruptedError:
            raise JobTransportInterruptedError from None
        except Exception:  # noqa: BLE001 - fixed private refusal never echoes token/frame diagnostics
            raise JobProtocolError from None

    def hello(
        self, worker: WorkerIdentity, *, archive_id: str, authority_digest: str
    ) -> ControllerBinding:
        request = WorkerHello(
            schema_version=1,
            progress_version=1,
            recovery_version=1,
            action="hello",
            role=self.role,
            worker=worker,
            archive_id=archive_id,
            authority_digest=authority_digest,
        )
        reply = self._exchange(request, HelloReply)
        if not isinstance(reply, HelloReply) or reply.binding.archive_id != archive_id:
            raise JobProtocolError
        lease = self.lease
        if lease is not None and reply.binding != lease.scope.binding():
            raise JobProtocolError
        return reply.binding

    def claim(
        self,
        worker: WorkerIdentity,
        binding: ControllerBinding,
        *,
        target_profile: NativeTargetRegistration | None = None,
    ) -> ClaimReply:
        with self._mutex:
            if self._scoped or self._attempt is not None:
                raise JobProtocolError
            self._scoped = False
            if self.draining:
                return ClaimIdle(schema_version=1, outcome="idle", reason="draining")
            request = WorkerClaim(
                schema_version=2 if target_profile is not None else 1,
                target_profile=target_profile,
                progress_version=1,
                recovery_version=1,
                action="claim",
                role=self.role,
                worker=worker,
                binding=binding,
            )
            reply = self._exchange(request, ClaimReply)
            if not isinstance(reply, Claimed | ClaimIdle):
                raise JobProtocolError
            if isinstance(reply, ClaimIdle) and reply.schema_version > request.schema_version:
                raise JobProtocolError
            if isinstance(reply, Claimed):
                lease = reply.lease
                if (
                    (lease.schema_version == TARGET_JOB_VERSION and target_profile is None)
                    or lease.scope.binding() != binding
                    or lease.scope.worker_incarnation_id != worker.instance_id
                    or (lease.intent.command == "verify") != (self.role == "verifier")
                ):
                    raise JobProtocolError
                self._attempt = JobClientAttempt(lease, self._exchange, self._retire_attempt)
            return reply

    def select_preparation(self) -> None:
        """Pin this process transport to scoped negotiation before the first discovery frame."""
        with self._mutex:
            if self._effects or self._scoped is False or self._attempt is not None:
                raise JobProtocolError
            self._scoped = True

    def claim_preparation(self, peer: ScopedCustodianPeer) -> ScopedClaimReply:
        """Only this original authenticated role and transport may carry its new lease."""
        with self._mutex:
            if (
                self._effects
                or self._scoped is not True
                or self._attempt is not None
                or peer.client is not self
            ):
                raise JobProtocolError
            if self.draining:
                return ClaimIdle(schema_version=1, outcome="idle", reason="draining")
            try:
                reply = peer.claim()
                if isinstance(reply, ScopedClaimed):
                    self._attempt = JobClientAttempt(
                        reply.lease, peer.exchange, self._retire_attempt
                    )
            except Exception:
                # A grant may already be durable. This process cannot acquire a replacement.
                self._draining = True
                raise
            return reply

    def select_effects(self) -> None:
        """Choose the explicit single-use effect protocol before any claim."""
        with self._mutex:
            if (self._scoped is not None and not self._effects) or self._attempt is not None:
                raise JobProtocolError
            self._scoped = self._effects = True

    def claim_effect(
        self, peer: ScopedCustodianPeer, ticket: EffectPlanningTicket, request: WorkerEffectClaim
    ) -> EffectClaimReply:
        with self._mutex:
            if not self._effects or self._attempt is not None or peer.client is not self:
                raise JobProtocolError
            request.require_ticket(ticket)
            if self.draining:
                return EffectWait(schema_version=4, outcome="idle", reason="draining")
            try:
                reply = peer.claim_effect(ticket, request)
                if isinstance(reply, EffectClaimed):
                    self._attempt = JobClientAttempt(
                        reply.lease, peer.exchange_effect, self._retire_attempt
                    )
            except Exception:
                self._draining = True
                raise
            return reply

    def _retire_attempt(self, attempt: JobClientAttempt, draining: bool) -> None:  # noqa: FBT001
        with self._mutex:
            if self._attempt is not attempt:
                raise JobProtocolError
            self._draining |= draining or self._scoped is True
            self._attempt = None

    def control(self) -> WorkerControlReply:
        return self._active_attempt().control()

    def report(self, payload: ReportPayload, *, item_ordinal: int | None = None) -> ReportAck:
        return self._active_attempt().report(payload, item_ordinal=item_ordinal)

    def retry_pending(self) -> ReportAck:
        return self._active_attempt().retry_pending()

    def finish(self) -> None:
        self._active_attempt().finish()


class JobClientAttempt:
    """Report order and exact replay stay with the lease that admitted them."""

    def __init__(
        self,
        lease: JobLease,
        exchange: Callable[[object, object], object],
        retire: Callable[[JobClientAttempt, bool], None],
    ) -> None:
        self._lease, self._exchange, self._retire = lease, exchange, retire
        self._pending_bytes: bytes | None = None
        self._sequence = lease.last_sequence
        self._last_kind: str | None = None
        self._mutex = threading.RLock()
        self._finished = False
        self._draining = False

    @property
    def lease(self) -> JobLease:
        return self._lease

    @property
    def draining(self) -> bool:
        return self._draining

    @property
    def pending(self) -> WorkerReport | None:
        """A detached view keeps mutable legacy Envelope.data out of retries."""
        body = self._pending_bytes
        return None if body is None else decode_message(WorkerReport, json.loads(body))

    def _require_current(self) -> None:
        if self._finished:
            raise JobProtocolError

    def control(self) -> WorkerControlReply:
        with self._mutex:
            self._require_current()
            if self._pending_bytes is not None or self._last_kind in {"outcome", "drain"}:
                raise JobProtocolError
            reply = self._exchange(
                WorkerControlRequest(
                    schema_version=self.lease.schema_version,
                    action="control",
                    scope=self.lease.scope,
                    capability=self.lease.capability,
                ),
                WorkerControlReply,
            )
            if (
                not isinstance(reply, WorkerControlReply)
                or reply.schema_version != self.lease.schema_version
                or reply.scope != self.lease.scope
            ):
                raise JobProtocolError
            self._draining |= reply.control == "drain"
            return reply

    def report(self, payload: ReportPayload, *, item_ordinal: int | None = None) -> ReportAck:
        with self._mutex:
            self._require_current()
            if self._pending_bytes is not None or self._last_kind in {"outcome", "drain"}:
                raise JobProtocolError
            scope = decode_message(
                type(self.lease.scope),
                self.lease.scope.model_dump(mode="json") | {"item_ordinal": item_ordinal},
            )
            pending = WorkerReport(
                schema_version=self.lease.schema_version,
                action="report",
                scope=scope,
                capability=self.lease.capability,
                sequence=self._sequence + 1,
                payload=payload,
            )
            self._pending_bytes = canonical_bytes(pending)
            return self.retry_pending()

    def retry_pending(self) -> ReportAck:
        with self._mutex:
            self._require_current()
            pending = self.pending
            if pending is None:
                raise JobProtocolError
            reply = self._exchange(pending, ReportAck)
            if (
                not isinstance(reply, ReportAck)
                or reply.scope != pending.scope
                or reply.sequence != pending.sequence
                or reply.payload_digest != payload_digest(pending.payload)
            ):
                raise JobProtocolError
            self._sequence = pending.sequence
            self._last_kind = pending.payload.kind
            self._draining |= reply.control == "drain"
            self._pending_bytes = None
            return reply

    def finish_prepared(self, receipt: EffectPreparationReceipt, ack: EffectPreparedAck) -> None:
        with self._mutex:
            self._require_current()
            if (
                self.pending is not None
                or receipt.scope != self.lease.scope
                or ack.scope != receipt.scope
                or ack.plan_digest != receipt.plan_digest
                or ack.receipt_digest != receipt.digest
            ):
                raise JobProtocolError
            self._finished = True
        self._retire(self, True)  # noqa: FBT003 - positive prepared delivery retires this one-use slot

    def finish(self) -> None:
        with self._mutex:
            self._require_current()
            if self.pending is not None or self._last_kind not in {"outcome", "drain"}:
                raise JobProtocolError
            self._finished = True
        self._retire(self, self._draining)
