"""Independent native writer-supervisor approval of each bounded effect slot (decision 184)."""

from __future__ import annotations

import hashlib
import os
import threading
import time
from typing import TYPE_CHECKING

from hfcache.api.lifecycle import HeldInstanceLock
from hfcache.job_effect_enrollment import read_effect_enrollment
from hfcache.job_effect_protocol import (
    EffectCapacityAck,
    EffectOwnerAck,
    EffectResizeReply,
    EffectSampleReply,
    WorkerEffectCapacity,
    WorkerEffectOwner,
    WorkerEffectPins,
    WorkerEffectSample,
    require_resize_reply,
)
from hfcache.job_effect_witness_identity import original_pidfs
from hfcache.job_ipc import receive_message, send_message
from hfcache.job_process import observed_identity
from hfcache.job_protocol import JobProtocolError, canonical_bytes, decode_message
from hfcache.job_scoped_peer import ScopedCustodianPeer, authenticate_custodian
from hfcache.job_target import NativeTargetRegistration
from hfcache.verification_protocol import connect_private

if TYPE_CHECKING:
    import socket
    from pathlib import Path

    from hfcache.archive_scope_pins import ScopedProducerPins
    from hfcache.config import StorageConfig
    from hfcache.job_effect_protocol import EffectClaimed, EffectPhase
    from hfcache.job_ipc import JobClient
    from hfcache.job_target_execution import JobTargetGuard, NativeJobTargets, PinnedJobRoot


_MAX_CAPACITY_SAMPLES = 8


class EffectSupervisor:
    """The qualified original owns writer.lock and only handles bounded local IPC."""

    def __init__(self, native: NativeJobTargets, held: HeldInstanceLock, client: JobClient) -> None:
        if type(held) is not HeldInstanceLock or client.role != "writer":
            raise JobProtocolError
        held.validate()
        self.native, self.held, self.client = native, held, client
        self.profile = NativeTargetRegistration(
            policy_digest=native.policy.digest,
            selection_digest=native.settings.selection_digest,
            mount_namespace=native.private_view(os.getpid()),
        )

    def serve(self, connection: socket.socket) -> None:
        deadline = time.monotonic() + self.client.timeout_seconds
        request = decode_message(WorkerEffectOwner, receive_message(connection, deadline=deadline))
        enrollment = read_effect_enrollment(self.native, request.worker, role_view=True)
        with original_pidfs(enrollment.slot.process, enrollment.slot.pidfs, connection) as current:

            def fresh() -> None:
                self.held.validate()
                current()
                if (
                    enrollment
                    != read_effect_enrollment(self.native, request.worker, role_view=True)
                    or request.executor
                    != observed_identity(enrollment.executor.process.instance_id)
                    or request.executor != enrollment.executor.process
                    or (self.held.device, self.held.inode)
                    != (enrollment.executor.lock_device, enrollment.executor.lock_inode)
                ):
                    raise JobProtocolError

            def original(channel: socket.socket) -> None:
                fresh()
                authenticate_custodian(
                    channel,
                    self.native,
                    self.profile,
                    request.grant.scope.binding(),
                    request.owner,
                    self.client.expected_uid,
                    enrollment,
                )

            fresh()
            reply = self.client.exchange_with_peer(
                request,
                EffectOwnerAck,
                before_send=original,
                after_reply=lambda channel, _reply: original(channel),
            )
            if reply != EffectOwnerAck.for_request(request):
                raise JobProtocolError
            fresh()
            send_message(connection, reply)


class NativeTargetExecutor:
    """A slot addresses only the Root-enrolled writer supervisor on its private socket."""

    def __init__(self, peer: ScopedCustodianPeer, socket_path: Path) -> None:
        if type(peer) is not ScopedCustodianPeer:
            raise JobProtocolError
        self.peer, self.socket_path = peer, socket_path
        self.enrollment = read_effect_enrollment(peer.native, peer.hello.worker, role_view=True)
        if self.enrollment.execution_id != peer.hello.binding.execution_id:
            raise JobProtocolError

    def approve(self, request: WorkerEffectPins) -> None:
        owner = self.enrollment.executor.process
        message = WorkerEffectOwner(
            schema_version=4,
            action="authorize_effect_slot",
            owner=self.peer.owner,
            executor=owner,
            worker=self.enrollment.slot.process,
            grant=request,
        )
        if (
            read_effect_enrollment(self.peer.native, self.peer.hello.worker, role_view=True)
            != self.enrollment
        ):
            raise JobProtocolError
        with (
            connect_private(
                self.socket_path,
                expected_uid=owner.uid,
                expected_socket_owner_uid=owner.uid,
                timeout_seconds=self.peer.client.timeout_seconds,
            ) as connection,
            original_pidfs(owner, self.enrollment.executor.pidfs, connection) as original,
        ):
            original()
            send_message(connection, message)
            reply = decode_message(
                EffectOwnerAck,
                receive_message(
                    connection,
                    deadline=time.monotonic() + self.peer.client.timeout_seconds,
                ),
            )
            original()
            if reply != EffectOwnerAck.for_request(message):
                raise JobProtocolError

    def require_attempt(self, attempt: ScopedTargetAttempt, guard: JobTargetGuard) -> None:
        if (
            type(attempt) is not ScopedTargetAttempt
            or attempt.executor is not self
            or self.peer.native is not guard.native
            or attempt.claim.proposal.publication_enrollment != self.enrollment.publication_digest
            or attempt.claim.lease.storage != guard.facts
        ):
            raise JobProtocolError
        attempt.require_phase(
            attempt.claim.proposal.phase,
            intent_digest=attempt.claim.proposal.intent_digest,
            plan_digest=attempt.claim.proposal.plan_digest,
        )


class ScopedTargetAttempt:
    """The original slot retains the original descriptions and delegates only its frozen phase."""

    def __init__(
        self,
        executor: NativeTargetExecutor,
        pins: ScopedProducerPins,
        claim: EffectClaimed,
        policy: StorageConfig,
    ) -> None:
        from hfcache.archive_scope_pins import ScopedProducerPins  # noqa: PLC0415

        if type(executor) is not NativeTargetExecutor or type(pins) is not ScopedProducerPins:
            raise JobProtocolError
        executor.peer.require_effect_claim(claim)
        self.executor, self.claim, self.policy = executor, claim, policy
        self._pins = pins
        self._mutex = threading.RLock()
        self._closed = False

    @property
    def allocator_identity(self) -> str:
        return hashlib.sha256(
            canonical_bytes(
                {
                    "enrollment": self.executor.enrollment.model_dump(mode="json"),
                    "scope": self.claim.grant.scope.model_dump(mode="json"),
                    "plan": self.claim.proposal.plan_digest,
                }
            )
        ).hexdigest()

    def slot_request(self) -> WorkerEffectPins:
        proposal = self.claim.proposal
        return self._pins.current_request(
            self.claim, proposal.phase, proposal.intent_digest, proposal.plan_digest
        )

    def close(self) -> None:
        with self._mutex:
            self._closed = True

    def require_phase(self, phase: EffectPhase, *, intent_digest: str, plan_digest: str) -> None:
        with self._mutex:
            if self._closed:
                raise JobProtocolError
            request = self._pins.current_request(self.claim, phase, intent_digest, plan_digest)
            self.executor.approve(request)

    def check_capacity(self, root: PinnedJobRoot, *, remaining_bytes: int) -> None:
        from hfcache.scoped_preparation import sample_capacity  # noqa: PLC0415

        with self._mutex:
            claim = self.claim
            self.require_phase(
                claim.proposal.phase,
                intent_digest=claim.proposal.intent_digest,
                plan_digest=claim.proposal.plan_digest,
            )
            sample = WorkerEffectSample(
                schema_version=4,
                action="effect_sample",
                role=claim.grant.role,
                scope=claim.grant.scope,
                capability=claim.lease.capability,
                plan_digest=claim.proposal.plan_digest,
            )
            peer = self.executor.peer
            revision = peer.exchange_effect(sample, EffectSampleReply)
            if not isinstance(revision, EffectSampleReply) or (
                revision.scope != sample.scope or revision.plan_digest != sample.plan_digest
            ):
                raise JobProtocolError
            generation = revision.capacity_revision
            for _ in range(_MAX_CAPACITY_SAMPLES):
                # The authenticated response invalidated only the shared generation.
                # Revalidate authority and physically sample the original root anew.
                geometry = sample_capacity(root, self.policy)
                update = WorkerEffectCapacity(
                    **sample.model_dump(exclude={"action"}),
                    action="effect_capacity",
                    revision=revision.revision,
                    capacity_revision=generation,
                    phase=claim.proposal.phase,
                    remaining_bytes=remaining_bytes,
                    free_bytes=geometry.free_bytes,
                    total_bytes=geometry.total_bytes,
                    reserve_bytes=geometry.reserve_bytes,
                    root_device=geometry.root_device,
                    root_inode=geometry.root_inode,
                    allocation_unit=geometry.allocation_unit,
                )
                reply = peer.exchange_effect(update, EffectResizeReply)
                if not isinstance(reply, EffectResizeReply):
                    raise JobProtocolError
                require_resize_reply(reply, update)
                if isinstance(reply, EffectCapacityAck):
                    return
                generation = reply.capacity_revision
                self.require_phase(
                    claim.proposal.phase,
                    intent_digest=claim.proposal.intent_digest,
                    plan_digest=claim.proposal.plan_digest,
                )
            raise JobProtocolError
