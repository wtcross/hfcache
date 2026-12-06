"""Read-only worker authentication of the original scoped custodian (INV-025/026)."""

import hmac
import os
import select
import socket
import struct
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.archive_scope_identity import ArchiveCustodyIdentity
from hfcache.job_effect_protocol import (
    EffectClaimed,
    EffectClaimReply,
    EffectPlanningTicket,
    EffectPlanReply,
    EffectResizeReply,
    EffectSampleReply,
    EffectWait,
    PublicationPermit,
    WorkerAdoptPrepared,
    WorkerEffectCapacity,
    WorkerEffectClaim,
    WorkerEffectDecline,
    WorkerEffectPlan,
    WorkerEffectSample,
)
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import (
    ClaimIdle,
    DrainPayload,
    HeartbeatPayload,
    JobProtocolError,
    StartedPayload,
    WorkerControlRequest,
    WorkerReport,
)
from hfcache.job_scoped_protocol import (
    RepositoryWait,
    ScopedClaimed,
    ScopedClaimReply,
    WorkerScopedClaim,
    WorkerScopedHello,
)
from hfcache.job_target import NativeTargetRegistration
from hfcache.locking import observe_recovery_flock

if TYPE_CHECKING:
    from collections.abc import Iterator

    from hfcache.job_effect_enrollment import EffectEnrollment
    from hfcache.job_effect_role_inputs import HeldWriterCA
    from hfcache.job_ipc import JobClient
    from hfcache.job_protocol import ControllerBinding, JobLease, WorkerIdentity
    from hfcache.job_target_execution import NativeJobTargets

_PEER = struct.Struct("3i")
_PEERPIDFD = getattr(socket, "SO_PEERPIDFD", 77)


def authenticate_custodian(  # noqa: PLR0913, PLR0917 - original socket, native scope, issuer and UID
    connection: socket.socket,
    native: NativeJobTargets,
    profile: NativeTargetRegistration,
    binding: ControllerBinding,
    owner: ArchiveCustodyIdentity,
    expected_uid: int,
    enrollment: EffectEnrollment | None = None,
) -> None:
    if (
        binding.controller_id != native.settings.scope.controller_id
        or binding.archive_id != native.settings.scope.original_archive_id
        or owner.selection_digest != profile.selection_digest
        or owner.process.instance_id != binding.execution_id
        or (owner.archive_device, owner.archive_inode) != native.lock_inode
    ):
        raise JobProtocolError
    pid, uid, _gid = _PEER.unpack(
        connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _PEER.size)
    )
    if (pid, uid) != (owner.process.pid, expected_uid) or pid == os.getpid():
        raise JobProtocolError
    from hfcache.job_effect_witness_identity import original_pidfs  # noqa: PLC0415

    if enrollment is not None and (
        enrollment.issuer != owner.process
        or enrollment.execution_id != binding.execution_id
        or enrollment.selection_digest != profile.selection_digest
    ):
        raise JobProtocolError
    descriptor = connection.getsockopt(socket.SOL_SOCKET, _PEERPIDFD)
    try:
        poll = select.poll()
        poll.register(descriptor, select.POLLIN)

        def recheck() -> None:
            if (
                poll.poll(0)
                or (
                    enrollment is None
                    and observed_process_identity(binding.execution_id, pid) != owner.process
                )
                or Path("/proc/thread-self/ns/mnt").stat().st_ino != profile.mount_namespace
                or native.private_view(os.getpid()) != profile.mount_namespace
            ):
                raise JobProtocolError

        # This observer never yields an archive-lock context to command code.
        with (
            original_pidfs(owner.process, enrollment.issuer_pidfs, connection)
            if enrollment is not None
            else nullcontext(),
            observe_recovery_flock(native.settings.archive_lock, pid, recheck),
        ):
            pass
    finally:
        os.close(descriptor)


class ScopedCustodianPeer:
    """Every frame reauthenticates its socket issuer before disclosing a lease capability."""

    def __init__(
        self,
        client: JobClient,
        native: NativeJobTargets,
        worker: WorkerIdentity,
        binding: ControllerBinding,
        *,
        effect: bool = False,
    ) -> None:
        from hfcache.job_effect_enrollment import read_effect_enrollment  # noqa: PLC0415

        self.enrollment = read_effect_enrollment(native, worker, role_view=True) if effect else None
        self.trust: HeldWriterCA | None = None
        self.client, self.native = client, native
        self._lease: JobLease | None = None
        self._effect: EffectClaimed | None = None
        self.profile = NativeTargetRegistration(
            policy_digest=native.policy.digest,
            selection_digest=native.settings.selection_digest,
            mount_namespace=native.private_view(os.getpid()),
        )
        self.hello = WorkerScopedHello(
            action="hello_scoped",
            schema_version=3,
            progress_version=1,
            recovery_version=1,
            role=client.role,
            worker=worker,
            binding=binding,
            target_profile=self.profile,
        )
        owner = client.exchange_with_peer(
            self.hello, ArchiveCustodyIdentity, after_reply=self._discover
        )
        if not isinstance(owner, ArchiveCustodyIdentity):
            raise JobProtocolError
        self.owner = owner

    @contextmanager
    def original_trust(self) -> Iterator[None]:
        if self.enrollment is None or self.enrollment.role != self.client.role:
            raise JobProtocolError
        if self.client.role == "verifier":
            if self.enrollment.writer_ca is not None:
                raise JobProtocolError
            yield
            return
        from hfcache.job_effect_role_inputs import hold_writer_ca  # noqa: PLC0415

        with hold_writer_ca(self.enrollment.writer_ca) as trust:
            self.trust = trust
            try:
                yield
            finally:
                self.trust = None

    def check_writer_trust(self) -> None:
        if self.client.role == "writer":
            if self.trust is None or self.enrollment is None:
                raise JobProtocolError
            self.trust.check(self.enrollment.writer_ca)

    def _discover(self, connection: socket.socket, reply: object) -> None:
        if not isinstance(reply, ArchiveCustodyIdentity):
            raise JobProtocolError
        self._authenticate(connection, reply)

    def _authenticate(self, connection: socket.socket, owner: ArchiveCustodyIdentity) -> None:
        authenticate_custodian(
            connection,
            self.native,
            self.profile,
            self.hello.binding,
            owner,
            self.client.expected_uid,
            self.enrollment,
        )

    def authenticate_owner(self, connection: socket.socket) -> None:
        self._authenticate(connection, self.owner)

    def _check_reply(self, connection: socket.socket, _reply: object) -> None:
        self.authenticate_owner(connection)

    def claim(self) -> ScopedClaimReply:
        if self._lease is not None:
            raise JobProtocolError
        request = WorkerScopedClaim(
            **self.hello.model_dump(exclude={"action"}), action="claim_scoped", owner=self.owner
        )
        result = self.client.exchange_with_peer(
            request,
            ScopedClaimReply,
            before_send=self.authenticate_owner,
            after_reply=self._check_reply,
        )
        if isinstance(result, ScopedClaimed):
            result.require_request(request)
            self._lease = result.lease
        elif not isinstance(result, ClaimIdle | RepositoryWait):
            raise JobProtocolError
        return result

    def exchange(self, message: object, authority: object) -> object:
        if not isinstance(message, WorkerControlRequest) and not (
            isinstance(message, WorkerReport)
            and isinstance(message.payload, StartedPayload | HeartbeatPayload | DrainPayload)
        ):
            raise JobProtocolError
        if (
            self._lease is None
            or message.scope != self._lease.scope
            or not hmac.compare_digest(message.capability, self._lease.capability)
        ):
            raise JobProtocolError
        return self.client.exchange_with_peer(
            message, authority, before_send=self.authenticate_owner, after_reply=self._check_reply
        )

    def plan_effect(self) -> EffectPlanReply:
        if self._lease is not None:
            raise JobProtocolError
        request = WorkerEffectPlan(
            schema_version=4,
            action="plan_effect",
            role=self.hello.role,
            worker=self.hello.worker,
            binding=self.hello.binding,
            target_profile=self.profile,
            owner=self.owner,
            publication_enrollment=(
                self.enrollment.publication_digest if self.enrollment is not None else None
            ),
        )
        reply = self.client.exchange_with_peer(
            request,
            EffectPlanReply,
            before_send=self.authenticate_owner,
            after_reply=self._check_reply,
        )
        if isinstance(reply, EffectPlanningTicket):
            reply.require_request(request)
            return reply
        if isinstance(reply, EffectWait):
            return reply
        raise JobProtocolError

    def check_planner(self, ticket: EffectPlanningTicket) -> None:
        if (
            self._lease is not None
            or ticket.request.worker != self.hello.worker
            or ticket.request.owner != self.owner
        ):
            raise JobProtocolError
        result = self.client.exchange_with_peer(
            ticket.request.model_copy(update={"expected_ticket_id": ticket.ticket_id}),
            EffectPlanReply,
            before_send=self.authenticate_owner,
            after_reply=self._check_reply,
        )
        if result != ticket:
            raise JobProtocolError

    def decline_effect(self, request: WorkerEffectDecline) -> EffectWait:
        if self._lease is not None:
            raise JobProtocolError
        reply = self.client.exchange_with_peer(
            request, EffectWait, before_send=self.authenticate_owner, after_reply=self._check_reply
        )
        if not isinstance(reply, EffectWait):
            raise JobProtocolError
        return reply

    def claim_effect(
        self, ticket: EffectPlanningTicket, request: WorkerEffectClaim
    ) -> EffectClaimReply:
        if (
            self._lease is not None
            or request.worker != self.hello.worker
            or request.owner != self.owner
        ):
            raise JobProtocolError
        request.require_ticket(ticket)
        result = self.client.exchange_with_peer(
            request,
            EffectClaimReply,
            before_send=self.authenticate_owner,
            after_reply=self._check_reply,
        )
        if isinstance(result, EffectWait):
            return result
        if not isinstance(result, EffectClaimed):
            raise JobProtocolError
        result.require_request(request)
        if (
            result.lease.scope.job_id != ticket.job_id
            or result.lease.intent != ticket.intent
            or result.lease.domain_run_id != ticket.domain_run_id
            or result.lease.storage != ticket.storage
        ):
            raise JobProtocolError
        self._effect, self._lease = result, result.lease
        return result

    def require_effect_claim(self, claim: EffectClaimed) -> None:
        if self._effect is not claim or self._lease is not claim.lease:
            raise JobProtocolError

    def adopt_prepared(
        self, claim: EffectClaimed, request: WorkerAdoptPrepared
    ) -> PublicationPermit:
        self.require_effect_claim(claim)
        receipt = request.receipt
        if (
            self.enrollment is None
            or receipt.publication is None
            or receipt.publication.enrollment != self.enrollment.publication_digest
            or receipt.publication.enrollment != claim.proposal.publication_enrollment
            or receipt.scope != claim.grant.scope
            or receipt.plan_digest != claim.proposal.plan_digest
            or not hmac.compare_digest(request.capability, claim.lease.capability)
        ):
            raise JobProtocolError
        reply = self.client.exchange_with_peer(
            request,
            PublicationPermit,
            before_send=self.authenticate_owner,
            after_reply=self._check_reply,
        )
        if not isinstance(reply, PublicationPermit) or reply != PublicationPermit.for_request(
            request
        ):
            raise JobProtocolError
        return reply

    def exchange_effect(self, message: object, authority: object) -> object:
        lease, claim = self._lease, self._effect
        if (
            lease is None
            or claim is None
            or not isinstance(
                message,
                WorkerReport | WorkerControlRequest | WorkerEffectCapacity | WorkerEffectSample,
            )
        ):
            raise JobProtocolError
        if message.scope.model_copy(
            update={"item_ordinal": None}
        ) != lease.scope or not hmac.compare_digest(message.capability, lease.capability):
            raise JobProtocolError
        if isinstance(message, WorkerEffectCapacity | WorkerEffectSample) and (
            message.role != self.hello.role
            or message.plan_digest != claim.proposal.plan_digest
            or authority
            != (
                EffectResizeReply
                if isinstance(message, WorkerEffectCapacity)
                else EffectSampleReply
            )
        ):
            raise JobProtocolError
        return self.client.exchange_with_peer(
            message, authority, before_send=self.authenticate_owner, after_reply=self._check_reply
        )
