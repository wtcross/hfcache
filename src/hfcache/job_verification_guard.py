"""Original-issuer target range held across a bounded Verify report/catalog write."""

# ruff: noqa: TC001 - the Pydantic handshake models resolve these types at runtime

from __future__ import annotations

import hashlib
import time
from contextlib import ExitStack, contextmanager
from typing import TYPE_CHECKING, Literal, Self

from pydantic import Field, model_validator

from hfcache.archive_scope_locks import ScopeBusyError
from hfcache.identity import new_run_id
from hfcache.job_contract import JobModel
from hfcache.job_effect_protocol import EffectPreparationReceipt, WorkerEffectPins
from hfcache.job_process import PeerProcess
from hfcache.job_protocol import JobProtocolError, canonical_bytes, decode_message
from hfcache.models import RunIdField, Sha256

if TYPE_CHECKING:
    import socket
    from collections.abc import Iterator

    from hfcache.job_effect_admission import JobEffectDispatcher
    from hfcache.job_ipc import JobServer
    from hfcache.job_scoped_peer import ScopedCustodianPeer


class VerificationGuardRequest(JobModel):
    schema_version: Literal[1] = 1
    action: Literal["verification_guard"] = "verification_guard"
    stage: Literal["sample", "commit"]
    slot: WorkerEffectPins
    receipt: EffectPreparationReceipt
    catalog_version: int | None = Field(default=None, strict=True, ge=0)
    catalog_sample: Sha256 | None = None

    @model_validator(mode="after")
    def original(self) -> Self:
        if (
            self.slot.role != "verifier"
            or self.slot.phase != "verify"
            or self.receipt.phase != "verify"
            or self.receipt.scope != self.slot.scope
            or self.receipt.intent_digest != self.slot.intent_digest
            or self.receipt.plan_digest != self.slot.plan_digest
            or self.receipt.publication is not None
            or self.receipt.publication_id is None
            or self.receipt.transaction_id is not None
            or self.receipt.verify_plan is None
            or (self.catalog_version is not None) != (self.stage == "commit")
            or (self.catalog_sample is not None) != (self.stage == "commit")
        ):
            message = "verification guard differs from the original joined verifier"
            raise ValueError(message)
        return self

    @property
    def digest(self) -> str:
        return hashlib.sha256(canonical_bytes(self)).hexdigest()


class VerificationGuardReply(JobModel):
    schema_version: Literal[1] = 1
    state: Literal["busy", "resample", "ready", "applied", "released"]
    request_digest: Sha256
    challenge: RunIdField
    target_version: int = Field(strict=True, ge=0)


class VerificationCatalogSample(JobModel):
    schema_version: Literal[1] = 1
    request_digest: Sha256
    catalog_version: int = Field(strict=True, ge=0)

    @property
    def digest(self) -> str:
        return hashlib.sha256(canonical_bytes(self)).hexdigest()


def sample_verification_catalog(
    peer: ScopedCustodianPeer, reference: VerificationGuardRequest
) -> VerificationCatalogSample:
    request = reference.model_copy(update={"stage": "sample"})
    sample = peer.client.exchange_with_peer(
        request,
        VerificationCatalogSample,
        before_send=peer.authenticate_owner,
        after_reply=lambda channel, _answer: peer.authenticate_owner(channel),
    )
    if not isinstance(sample, VerificationCatalogSample) or sample.request_digest != request.digest:
        raise JobProtocolError
    return sample


def serve_verification_guard(server: JobServer, connection: socket.socket, value: dict) -> None:
    from hfcache.job_ipc import receive_message, send_message  # noqa: PLC0415

    request = decode_message(VerificationGuardRequest, value)
    dispatcher: JobEffectDispatcher | None = getattr(server.handler, "effect_dispatch", None)
    scope = request.slot.scope
    if server.role != "verifier" or dispatcher is None or scope.binding() != server.binding:
        raise JobProtocolError
    with PeerProcess.from_socket(
        connection, instance_id=scope.worker_incarnation_id, expected_uid=server.expected_uid
    ) as peer:
        if request.stage == "sample":
            sample = dispatcher.sample_verification_catalog(request, peer)
            peer.check()
            send_message(connection, sample, maximum=server.max_frame_bytes)
            return
        grant = dispatcher.verification_range(request, peer)
        version = dispatcher.verification_version(scope)
        reply = VerificationGuardReply(
            state="busy",
            request_digest=request.digest,
            challenge=new_run_id(),
            target_version=version,
        )
        with ExitStack() as held:
            try:
                held.enter_context(grant.target_commit())
            except ScopeBusyError:
                send_message(connection, reply)
                return
            # Repeat under the actual kernel range. All SQL reads have ended by reply.
            dispatcher.verification_range(request, peer)
            version = dispatcher.verification_version(scope)
            if version != request.catalog_version:
                send_message(
                    connection,
                    reply.model_copy(update={"state": "resample", "target_version": version}),
                )
                return
            ready = reply.model_copy(update={"state": "ready", "target_version": version})
            peer.check()
            send_message(connection, ready)
            returned = decode_message(
                VerificationGuardReply,
                receive_message(
                    connection,
                    maximum=server.max_frame_bytes,
                    deadline=time.monotonic() + server.timeout_seconds,
                ),
            )
            if returned != ready.model_copy(update={"state": "applied"}):
                raise JobProtocolError
            grant.require_producer(peer)
            dispatcher.finish_verification_range(request)
        peer.check()
        send_message(connection, ready.model_copy(update={"state": "released"}))


@contextmanager
def hold_verification_commit(
    peer: ScopedCustodianPeer, request: VerificationGuardRequest
) -> Iterator[VerificationGuardReply]:
    from hfcache.job_ipc import receive_message, send_message  # noqa: PLC0415
    from hfcache.verification_protocol import connect_private  # noqa: PLC0415

    client = peer.client
    deadline = time.monotonic() + client.timeout_seconds
    while time.monotonic() < deadline:
        with connect_private(
            client.path,
            expected_uid=client.expected_uid,
            expected_socket_owner_uid=client.expected_socket_owner_uid,
            timeout_seconds=client.timeout_seconds,
        ) as channel:
            peer.authenticate_owner(channel)
            send_message(channel, request)
            ready = decode_message(
                VerificationGuardReply, receive_message(channel, deadline=deadline)
            )
            peer.authenticate_owner(channel)
            if ready.request_digest != request.digest:
                raise JobProtocolError
            if ready.state == "resample":
                yield ready
                return
            if ready.state == "ready":
                if ready.target_version != request.catalog_version:
                    raise JobProtocolError
                yield ready
                peer.authenticate_owner(channel)
                send_message(channel, ready.model_copy(update={"state": "applied"}))
                released = decode_message(
                    VerificationGuardReply,
                    receive_message(channel, deadline=time.monotonic() + client.timeout_seconds),
                )
                peer.authenticate_owner(channel)
                if released != ready.model_copy(update={"state": "released"}):
                    raise JobProtocolError
                return
            if ready.state != "busy":
                raise JobProtocolError
        time.sleep(0.025)
    raise JobProtocolError
