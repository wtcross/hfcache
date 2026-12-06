"""Private, Root-enrolled stopped-target observation under the original API (INV-025/026)."""

# ruff: noqa: TC001 - closed Pydantic fields require runtime types.

import errno
import hashlib
import os
import select
import socket
import stat
import struct
import time
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BeforeValidator, Field, JsonValue

from hfcache.authority_fencing import CgroupFenceProvider
from hfcache.job_contract import JobModel
from hfcache.job_effect_recovery import PhysicalInspection, PhysicalRecovery
from hfcache.job_execution import ExecutionCheckpoint
from hfcache.job_ipc import receive_message, send_message
from hfcache.job_process import PeerProcess, StoppedOwnerProof, observed_process_identity
from hfcache.job_protocol import (
    JobProtocolError,
    TargetAttemptScope,
    WorkerIdentity,
    decode_message,
)
from hfcache.job_recovery import ArtifactDecision, DescendantFence, RecoveryCheckpoint
from hfcache.job_target import TargetExecutionFacts
from hfcache.job_target_recovery_cgroup import nondelegated_group
from hfcache.models import ArchiveIdField, RunIdField, Sha256, TransactionIdField
from hfcache.reporting import RunReport, VerificationReport
from hfcache.storage_provider_bootstrap import _capture

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from hfcache.authority_fencing import TransitionGuard
    from hfcache.job_slot_recovery import StoppedSlotGuard
    from hfcache.job_target_execution import NativeJobTargets

TIMEOUT = 300
MAXIMUM = 8 * 1024 * 1024
Positive = Annotated[int, Field(strict=True, ge=1)]
Group = Annotated[str, Field(max_length=4096)]


def _recovery_report(value: object) -> RunReport | VerificationReport:
    """Select the durable report branch from its own discriminator fields.

    The two report models share the run envelope. A smart union would otherwise
    be free to try the smaller ``RunReport`` branch first when a Verification
    report crosses the private socket, losing its verification-only evidence.
    """
    if isinstance(value, RunReport | VerificationReport):
        return value
    if not isinstance(value, dict):
        message = "recovery report must be a JSON object"
        raise TypeError(message)
    if "verification_outcome" in value or "mode" in value or "findings" in value:
        return VerificationReport.model_validate(value)
    return RunReport.model_validate(value)


RecoveryReport = Annotated[RunReport | VerificationReport, BeforeValidator(_recovery_report)]


def require(value: object) -> None:
    if not value:
        raise JobProtocolError


class RecoveryOrigin(JobModel):
    """Root observed these actual births, selected issuer, and nondelegated unit inodes."""

    schema_version: Literal[1]
    selection_digest: Sha256
    execution_id: RunIdField
    attempt_id: RunIdField
    boot_id: ArchiveIdField
    controller_pid: Positive
    controller_start_ticks: Positive
    worker_pid: Positive
    worker_start_ticks: Positive
    worker_cgroup: Group
    worker_cgroup_device: Positive
    worker_cgroup_inode: Positive


class RecoveryGrant(RecoveryOrigin):
    observer_pid: Positive
    observer_start_ticks: Positive
    observer_cgroup: Group
    observer_cgroup_device: Positive
    observer_cgroup_inode: Positive


class ObservedRecoveryOrigin(RecoveryOrigin):
    worker: WorkerIdentity
    qualification_digest: Sha256


class RecoveryGrantReference(JobModel):
    sha256: Sha256
    qualification_digest: Sha256
    observer_pid: Positive
    observer_start_ticks: Positive


class OriginLookup(JobModel):
    action: Literal["observe_recovery_origin"]
    attempt_id: RunIdField


class WorkerUnitPin:
    """The same controller pins its peer's original nondelegated unit at claim."""

    def __init__(  # noqa: PLR0913 - exact protected claim and issuer generation
        self,
        native: NativeJobTargets,
        qualification: Path,
        peer: PeerProcess,
        *,
        attempt: str,
        execution: str,
        controller_start: int,
    ) -> None:
        provider = CgroupFenceProvider(
            qualification, identity_digest=native.settings.selection_digest
        )
        provider.validate_profile()
        peer.check()
        path = cgroup_path(peer.identity.pid)
        require(path != provider.cohort_path and path.is_relative_to(provider.cohort_path))
        self.fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_PATH)
        try:
            info = nondelegated_group(path)
            require(
                os.path.samestat(info, os.fstat(self.fd))
                and str(peer.identity.pid) in (path / "cgroup.procs").read_text().split()
                and cgroup_path(peer.identity.pid) == path
            )
            peer.check()
            self.origin = ObservedRecoveryOrigin(
                worker=peer.identity,
                qualification_digest=provider.qualification_digest,
                schema_version=1,
                selection_digest=native.settings.selection_digest,
                execution_id=execution,
                attempt_id=attempt,
                boot_id=peer.identity.boot_id,
                controller_pid=os.getpid(),
                controller_start_ticks=controller_start,
                worker_pid=peer.identity.pid,
                worker_start_ticks=peer.identity.start_ticks,
                worker_cgroup=str(path),
                worker_cgroup_device=info.st_dev,
                worker_cgroup_inode=info.st_ino,
            )
        except BaseException:
            self.close()
            raise

    def require_live(self, peer: PeerProcess) -> None:
        """Prove the original peer still occupies this exact nondelegated unit."""
        peer.check()
        path = Path(self.origin.worker_cgroup)
        info = os.fstat(self.fd)
        require(
            self.origin.worker == peer.identity
            and (info.st_dev, info.st_ino)
            == (self.origin.worker_cgroup_device, self.origin.worker_cgroup_inode)
            and os.path.samestat(info, nondelegated_group(path))
            and cgroup_path(peer.identity.pid) == path
            and str(peer.identity.pid) in (path / "cgroup.procs").read_text().split()
        )
        peer.check()

    def retain(self, peer: PeerProcess) -> WorkerUnitPin:
        """An independent owner keeps its own descriptor for the same original kernel unit."""
        self.require_live(peer)
        other = object.__new__(WorkerUnitPin)
        other.origin = self.origin
        other.fd = os.dup(self.fd)
        try:
            other.require_live(peer)
        except BaseException:
            other.close()
            raise
        return other

    def close(self) -> None:
        if self.fd >= 0:
            descriptor, self.fd = self.fd, -1
            os.close(descriptor)

    def require_retired(self) -> None:
        """A rename alone leaves the original populated cgroup and its kernfs dentry live."""
        require_retired_group(
            self.fd,
            self.origin.worker_cgroup,
            self.origin.worker_cgroup_device,
            self.origin.worker_cgroup_inode,
        )


def require_retired_group(fd: int, path: str, device: int, inode: int) -> None:
    info = os.fstat(fd)
    require(
        (info.st_dev, info.st_ino) == (device, inode)
        and Path(f"/proc/self/fd/{fd}").readlink() == Path(path + " (deleted)")
    )
    try:
        events = os.open("cgroup.events", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
    except OSError as error:
        if error.errno not in {errno.ENOENT, errno.ENODEV}:
            raise
    else:
        os.close(events)
        raise JobProtocolError


class RecoveryHello(JobModel):
    action: Literal["recover_target"]
    attempt_id: RunIdField
    observer: WorkerIdentity


class EvidenceCheckpoint(JobModel):
    ordinal: Annotated[int, Field(ge=0, le=99)]
    checkpoint: ExecutionCheckpoint


class Inspection(JobModel):
    challenge: RunIdField
    grant_digest: Sha256
    worker: WorkerIdentity
    scope: TargetAttemptScope
    storage: TargetExecutionFacts
    domain_run_id: RunIdField
    config_fingerprint: Sha256
    transactions: Annotated[tuple[TransactionIdField, ...], Field(max_length=1024)]
    checkpoints: Annotated[tuple[EvidenceCheckpoint, ...], Field(max_length=10000)]
    cancellation_requested: bool
    effect: PhysicalInspection | None = Field(default=None, exclude_if=lambda value: value is None)


class Inspected(JobModel):
    challenge: RunIdField
    stopped: StoppedOwnerProof
    stopped_children: Annotated[tuple[StoppedOwnerProof, ...], Field(max_length=2)] = Field(
        default=(), exclude_if=lambda value: not value
    )
    disposition: Literal["retry_ready", "hold", "complete"]
    evidence: dict[str, JsonValue]
    publications: Annotated[tuple[EvidenceCheckpoint, ...], Field(max_length=10000)]
    report: RecoveryReport | None
    report_path: str | None

    def require_original(self, request: Inspection) -> None:
        require(
            self.challenge == request.challenge
            and self.stopped.worker == request.worker
            and tuple(p.worker for p in self.stopped_children)
            == (request.effect.children if request.effect is not None else ())
            and all(value in request.checkpoints for value in self.publications)
        )


class Recheck(JobModel):
    action: Literal["recheck", "checked", "drained"]
    challenge: RunIdField


class Receipt(JobModel):
    action: Literal["finished"]
    challenge: RunIdField
    disposition: Literal["hold", "retry_ready", "adopted", "cancelled"]


def grant_name(attempt_id: str, pid: int, start_ticks: int) -> str:
    # All callers validated the immutable run ID and process birth through closed models.
    return f"job-recovery-{attempt_id}-{pid}-{start_ticks}.json"


def grant_path(
    native: NativeJobTargets, attempt_id: str, observer_pid: int, start_ticks: int
) -> Path:
    return native.settings.authority_marker.with_name(
        grant_name(attempt_id, observer_pid, start_ticks)
    )


def cgroup_path(pid: int) -> Path:
    rows = (Path("/proc") / str(pid) / "cgroup").read_text().splitlines()
    require(len(rows) == 1 and rows[0].startswith("0::/"))
    value = rows[0][3:]
    require(".." not in Path(value).parts)
    return Path("/sys/fs/cgroup") / value.lstrip("/")


def _group(path: str) -> Path:
    result = Path(path)
    base = Path("/sys/fs/cgroup")
    require(result.is_relative_to(base) and result != base and str(result) == path)
    require(".." not in result.parts)
    return result


class GrantWitness:
    def __init__(  # noqa: PLR0913 - closed attempt and original observing process
        self,
        native: NativeJobTargets,
        attempt_id: str,
        qualification: Path,
        worker: WorkerIdentity,
        *,
        observer_pid: int,
        observer_start: int,
    ) -> None:
        self.native = native
        self.captured = _capture(grant_path(native, attempt_id, observer_pid, observer_start))
        self.grant = RecoveryGrant.model_validate_json(self.captured.body)
        self.digest = hashlib.sha256(self.captured.body).hexdigest()
        self.provider = CgroupFenceProvider(
            qualification, identity_digest=native.settings.selection_digest
        )
        grant = self.grant
        require(
            (grant.selection_digest, grant.attempt_id, grant.boot_id)
            == (native.settings.selection_digest, attempt_id, native.settings.boot_id)
            and (grant.worker_pid, grant.worker_start_ticks, grant.boot_id)
            == (worker.pid, worker.start_ticks, worker.boot_id)
            and (grant.observer_pid, grant.observer_start_ticks) == (observer_pid, observer_start)
        )
        self.worker = worker
        self.retired = _group(grant.worker_cgroup)
        self.observer_group = _group(grant.observer_cgroup)
        cohort = self.provider.cohort_path
        require(
            self.retired != cohort
            and self.retired.is_relative_to(cohort)
            and not self.observer_group.is_relative_to(cohort)
            and not cohort.is_relative_to(self.observer_group)
        )

    def validate_retirement(self) -> None:
        self.captured.validate()
        self.native.validate()
        self.provider.validate_profile()
        current = self.retired
        try:
            original = current.stat(follow_symlinks=False)
        except FileNotFoundError:
            # The enrolled parent still exists on this same boot and cgroup2 superblock.
            pass
        else:
            require(
                stat.S_ISDIR(original.st_mode)
                and original.st_uid == 0
                and original.st_dev == self.grant.worker_cgroup_device
                and original.st_ino != self.grant.worker_cgroup_inode
            )
        require(
            nondelegated_group(self.provider.cohort_path).st_dev == self.grant.worker_cgroup_device
        )
        try:
            os.killpg(self.worker.process_group, 0)
        except ProcessLookupError:
            pass
        else:
            raise JobProtocolError
        try:
            os.kill(self.worker.pid, 0)
        except ProcessLookupError:
            pass
        else:
            # A different occupant of the old PID may itself be live.
            observed = observed_process_identity(self.worker.instance_id, self.worker.pid)
            require(observed.start_ticks != self.worker.start_ticks)

    def replacement(self, peer: PeerProcess) -> bool:
        self.validate_retirement()
        peer.check()
        path = cgroup_path(peer.identity.pid)
        info = nondelegated_group(path)
        require(
            path != self.provider.cohort_path
            and path.is_relative_to(self.provider.cohort_path)
            and str(peer.identity.pid) in (path / "cgroup.procs").read_text().split()
            and (info.st_dev, info.st_ino)
            != (self.grant.worker_cgroup_device, self.grant.worker_cgroup_inode)
            and peer.identity.start_ticks > self.worker.start_ticks
        )
        peer.check()
        return True

    def observer(self, peer: WorkerIdentity) -> None:
        self.validate_retirement()
        grant = self.grant
        current = observed_process_identity(peer.instance_id, peer.pid)
        require(
            (current.pid, current.start_ticks, current.uid, current.boot_id)
            == (
                grant.observer_pid,
                grant.observer_start_ticks,
                self.native.settings.service_uid,
                grant.boot_id,
            )
            and cgroup_path(peer.pid) == self.observer_group
        )
        cg = nondelegated_group(self.observer_group)
        require(
            (cg.st_dev, cg.st_ino) == (grant.observer_cgroup_device, grant.observer_cgroup_inode)
            and (self.observer_group / "cgroup.procs").read_text().split() == [str(peer.pid)]
        )
        self.native.private_view(peer.pid)

    def fence(self) -> DescendantFence:
        self.validate_retirement()
        return DescendantFence(
            schema_version=1,
            worker=self.worker,
            coverage="protected-descendant-cohort",
            profile_digest=self.provider.profile_digest,
            cohort_id=self.provider.cohort_id,
            qualification="deployment",
            descendants_stopped=True,
            observed_at=datetime.now(UTC),
        )


class RemoteInspection:
    """Single live supervised observer; no serialized result alone can open a transition."""

    def __init__(
        self,
        connection: socket.socket,
        peer: PeerProcess,
        witness: GrantWitness,
        transition: TransitionGuard | StoppedSlotGuard,
        original_owner: Callable[[], None],
    ) -> None:
        self.connection, self.peer = connection, peer
        self.witness, self.transition = witness, transition
        self.original_owner = original_owner
        self.challenge: str | None = None
        self.drained = False
        self.effect_observer_joined = False
        self.recovery: PhysicalRecovery | None = None
        self._stopped_scope: TargetAttemptScope | None = None
        self._stopped_members: tuple[StoppedOwnerProof, ...] = ()

    def stopped_members(self, scope: TargetAttemptScope) -> tuple[StoppedOwnerProof, ...]:
        """Proofs from the authenticated observer for this exact original physical inspection."""
        if self._stopped_scope != scope:
            return ()
        return self._stopped_members

    @contextmanager
    def effect_observer(self, *, required: bool) -> Iterator[None]:
        """Retain the original observer cgroup even when its unit name is later reused."""
        if not required:
            yield
            return
        self.owner()
        grant = self.witness.grant
        group = os.open(
            self.witness.observer_group, os.O_DIRECTORY | os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
        )
        try:
            info = os.fstat(group)
            require(
                (info.st_dev, info.st_ino)
                == (
                    grant.observer_cgroup_device,
                    grant.observer_cgroup_inode,
                )
            )
            self.owner()
            try:
                yield
            finally:
                if self.challenge is not None:
                    with suppress(OSError):
                        self.connection.shutdown(socket.SHUT_RDWR)
                    self.peer.wait_exit()
                    while True:
                        try:
                            events = os.open(
                                "cgroup.events", os.O_RDONLY | os.O_CLOEXEC, dir_fd=group
                            )
                            with os.fdopen(events, "rb") as stream:
                                values = dict(
                                    line.split() for line in stream.read(4096).splitlines()
                                )
                            if values.get(b"populated") == b"0":
                                break
                        except OSError as error:
                            if error.errno not in {errno.ENOENT, errno.ENODEV} or (
                                Path(f"/proc/self/fd/{group}").readlink()
                                != Path(str(self.witness.observer_group) + " (deleted)")
                            ):
                                raise
                            break
                        time.sleep(0.2)
                    self.effect_observer_joined = True
                    if self.recovery is not None:
                        self.recovery.settle()
        finally:
            self.effect_observer_joined = False
            os.close(group)

    def join(self) -> None:
        if self.challenge is None or self.drained:
            return
        # The response may have been lost after COMMIT. Keep every original
        # interlock until this exact observer exits and its unit is empty.
        with suppress(OSError):
            self.connection.shutdown(socket.SHUT_RDWR)
        self.peer.wait_exit()
        grant = self.witness.grant
        while True:
            try:
                info = self.witness.observer_group.stat(follow_symlinks=False)
                if (info.st_dev, info.st_ino) != (
                    grant.observer_cgroup_device,
                    grant.observer_cgroup_inode,
                ):
                    return
                events = dict(
                    line.split()
                    for line in (self.witness.observer_group / "cgroup.events")
                    .read_bytes()
                    .splitlines()
                )
                if events.get(b"populated") == b"0":
                    return
            except FileNotFoundError:
                return
            time.sleep(0.2)

    def owner(self) -> None:
        self.original_owner()
        self.peer.check()
        self.witness.observer(self.peer.identity)
        self.transition.validate()
        self.peer.check()

    def inspect(self, request: Inspection) -> tuple[StoppedOwnerProof, ArtifactDecision]:
        require(self.challenge is None)
        self.owner()
        self.challenge = request.challenge
        send_message(self.connection, request, maximum=MAXIMUM)
        answer = decode_message(
            Inspected,
            receive_message(self.connection, maximum=MAXIMUM, deadline=time.monotonic() + TIMEOUT),
        )
        answer.require_original(request)
        self.recheck()
        if request.effect is not None:
            self._stopped_scope = request.scope
            self._stopped_members = (answer.stopped, *answer.stopped_children)
        decision = ArtifactDecision(
            answer.disposition,
            {
                **answer.evidence,
                "stopped_target_grant": RecoveryGrantReference(
                    sha256=self.witness.digest,
                    qualification_digest=self.witness.provider.qualification_digest,
                    observer_pid=self.peer.identity.pid,
                    observer_start_ticks=self.peer.identity.start_ticks,
                ).model_dump(mode="json"),
            },
            tuple(RecoveryCheckpoint(row.ordinal, row.checkpoint) for row in answer.publications),
            answer.report,
            answer.report_path,
        )
        return answer.stopped, decision

    def recheck(self) -> None:
        self.owner()
        if self.challenge is None:
            raise JobProtocolError
        send_message(self.connection, Recheck(action="recheck", challenge=self.challenge))
        response = decode_message(
            Recheck, receive_message(self.connection, maximum=4096, deadline=time.monotonic() + 15)
        )
        require(response.action == "checked" and response.challenge == self.challenge)
        self.owner()

    def finish(self, disposition: str) -> None:
        send_message(
            self.connection,
            Receipt.model_validate(
                {"action": "finished", "challenge": self.challenge, "disposition": disposition}
            ),
        )
        drained = decode_message(
            Recheck, receive_message(self.connection, maximum=4096, deadline=time.monotonic() + 15)
        )
        require(drained.action == "drained" and drained.challenge == self.challenge)
        self.drained = True


@contextmanager
def issuer_peer(connection: socket.socket, grant: RecoveryGrant) -> Iterator[Callable[[], None]]:
    pid, uid, _gid = struct.unpack(
        "3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    )
    require(pid == grant.controller_pid and uid == os.geteuid())
    descriptor = connection.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERPIDFD", 77))
    try:
        poll = select.poll()
        poll.register(descriptor, select.POLLIN)

        def current() -> None:
            require(not poll.poll(0))
            birth = observed_process_identity(grant.attempt_id, pid)
            require(
                (birth.start_ticks, birth.boot_id, birth.uid)
                == (grant.controller_start_ticks, grant.boot_id, uid)
                and not poll.poll(0)
            )

        current()
        yield current
    finally:
        os.close(descriptor)
