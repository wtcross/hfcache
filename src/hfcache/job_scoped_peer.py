"""Read-only worker authentication of the original scoped custodian (INV-025/026)."""

import hmac
import os
import select
import socket
import struct
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.archive_scope_identity import ArchiveCustodyIdentity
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
    from hfcache.job_ipc import JobClient
    from hfcache.job_protocol import ControllerBinding, JobLease, WorkerIdentity
    from hfcache.job_target_execution import NativeJobTargets

_PEER = struct.Struct("3i")
_PEERPIDFD = getattr(socket, "SO_PEERPIDFD", 77)


class ScopedCustodianPeer:
    """Every frame reauthenticates its socket issuer before disclosing a lease capability."""

    def __init__(
        self,
        client: JobClient,
        native: NativeJobTargets,
        worker: WorkerIdentity,
        binding: ControllerBinding,
    ) -> None:
        self.client, self.native = client, native
        self._lease: JobLease | None = None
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

    def _discover(self, connection: socket.socket, reply: object) -> None:
        if not isinstance(reply, ArchiveCustodyIdentity):
            raise JobProtocolError
        self._authenticate(connection, reply)

    def _authenticate(self, connection: socket.socket, owner: ArchiveCustodyIdentity) -> None:
        binding = self.hello.binding
        if (
            binding.controller_id != self.native.settings.scope.controller_id
            or binding.archive_id != self.native.settings.scope.original_archive_id
            or owner.selection_digest != self.profile.selection_digest
            or owner.process.instance_id != binding.execution_id
            or (owner.archive_device, owner.archive_inode) != self.native.lock_inode
        ):
            raise JobProtocolError
        pid, uid, _gid = _PEER.unpack(
            connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _PEER.size)
        )
        if (pid, uid) != (owner.process.pid, self.client.expected_uid) or pid == os.getpid():
            raise JobProtocolError
        descriptor = connection.getsockopt(socket.SOL_SOCKET, _PEERPIDFD)
        try:
            poll = select.poll()
            poll.register(descriptor, select.POLLIN)

            def recheck() -> None:
                if (
                    poll.poll(0)
                    or observed_process_identity(binding.execution_id, pid) != owner.process
                    or Path("/proc/thread-self/ns/mnt").stat().st_ino
                    != self.profile.mount_namespace
                    or self.native.private_view(os.getpid()) != self.profile.mount_namespace
                ):
                    raise JobProtocolError

            # This observer never yields an archive-lock context to command code.
            with observe_recovery_flock(self.native.settings.archive_lock, pid, recheck):
                pass
        finally:
            os.close(descriptor)

    def _check_peer(self, connection: socket.socket) -> None:
        self._authenticate(connection, self.owner)

    def _check_reply(self, connection: socket.socket, _reply: object) -> None:
        self._check_peer(connection)

    def claim(self) -> ScopedClaimReply:
        if self._lease is not None:
            raise JobProtocolError
        request = WorkerScopedClaim(
            **self.hello.model_dump(exclude={"action"}), action="claim_scoped", owner=self.owner
        )
        result = self.client.exchange_with_peer(
            request, ScopedClaimReply, before_send=self._check_peer, after_reply=self._check_reply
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
            message, authority, before_send=self._check_peer, after_reply=self._check_reply
        )
