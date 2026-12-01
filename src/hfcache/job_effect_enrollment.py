"""Authenticate the Root-enrolled original native role supervisor and bounded slot (INV-025/026)."""

from __future__ import annotations

import hashlib
import os
import select
from contextlib import ExitStack
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import Field

from hfcache.authority_fencing import CgroupFenceProvider
from hfcache.job_contract import JobModel
from hfcache.job_effect_role_inputs import PUBLIC_DIRECTORY_NAME, PUBLIC_ENROLLMENTS, WriterCA
from hfcache.job_effect_witness_identity import PidfsObject, observe_pidfs
from hfcache.job_process import PeerProcess, observed_process_identity
from hfcache.job_protocol import JobProtocolError, ProcessIdentity, WorkerIdentity, WorkerRole
from hfcache.job_target_recovery import cgroup_path
from hfcache.job_target_recovery_cgroup import nondelegated_group
from hfcache.locking import observe_recovery_flock
from hfcache.models import RunIdField, Sha256  # noqa: TC001
from hfcache.storage_provider_bootstrap import _capture, _json

if TYPE_CHECKING:
    from hfcache.job_effect_protocol import (
        WorkerEffectCapacity,
        WorkerEffectClaim,
        WorkerEffectDecline,
        WorkerEffectLeaf,
        WorkerEffectOwner,
        WorkerEffectPins,
        WorkerEffectPlan,
        WorkerEffectSample,
    )
    from hfcache.job_target_execution import NativeJobTargets
    from hfcache.storage_provider_bootstrap import _CapturedFile


_MAX_PROC_BYTES = 65536
_MAX_ROLE_SLOTS = 16
_LEAF_ARGUMENTS_WITH_TERMINATOR = 7
_LEAF_DESCRIPTOR_COUNT = 1
_FIRST_NONSTANDARD_FD = 3


class EffectActor(JobModel):
    process: WorkerIdentity
    pidfs: PidfsObject
    mount_namespace: int = Field(strict=True, gt=0)
    cgroup_device: int = Field(strict=True, gt=0)
    cgroup_inode: int = Field(strict=True, gt=0)
    invocation_id: RunIdField
    command_digest: Sha256
    executable_device: int = Field(strict=True, gt=0)
    executable_inode: int = Field(strict=True, gt=0)


class EffectRoleOwner(EffectActor):
    lock_device: int = Field(strict=True, gt=0)
    lock_inode: int = Field(strict=True, gt=0)


class EffectEnrollment(JobModel):
    schema_version: Literal[1]
    profile: Literal["native-scoped-effect-slot-v1"]
    selection_digest: Sha256
    qualification_digest: Sha256
    execution_id: RunIdField
    role: WorkerRole
    activation_digest: Sha256
    issuer: ProcessIdentity
    issuer_pidfs: PidfsObject
    writer_ca: WriterCA | None = None
    slot_number: int = Field(strict=True, ge=0, lt=256)
    slot: EffectActor
    supervisor: EffectRoleOwner
    executor: EffectRoleOwner


def _bounded(path: Path) -> bytes:
    with path.open("rb") as stream:
        body = stream.read(_MAX_PROC_BYTES + 1)
    if len(body) > _MAX_PROC_BYTES:
        raise JobProtocolError
    return body


def _check_actor(
    native: NativeJobTargets, provider: CgroupFenceProvider, actor: EffectActor
) -> None:
    who = actor.process
    proc = Path("/proc") / str(who.pid)
    unit = cgroup_path(who.pid)
    group = nondelegated_group(unit)
    executable = (proc / "exe").stat()
    # The original nondelegated cgroup and process birth delimit a single invocation.
    if (
        observe_pidfs(who.pid) != actor.pidfs
        or unit.parent != provider.cohort_path
        or (group.st_dev, group.st_ino) != (actor.cgroup_device, actor.cgroup_inode)
        or str(who.pid).encode() not in _bounded(unit / "cgroup.procs").split()
        or native.private_view(who.pid) != actor.mount_namespace
        or (executable.st_dev, executable.st_ino)
        != (actor.executable_device, actor.executable_inode)
        or hashlib.sha256(_bounded(proc / "cmdline")).hexdigest() != actor.command_digest
        or _bounded(proc / "environ")
        .split(b"\0")
        .count(b"INVOCATION_ID=" + actor.invocation_id.encode("ascii"))
        != 1
        or observed_process_identity(who.instance_id, who.pid).model_dump() != who.model_dump()
    ):
        raise JobProtocolError


def _slot_records(directory: Path, filename: str) -> tuple[_CapturedFile, _CapturedFile]:
    original = _capture(directory / filename)
    public = _capture(directory / PUBLIC_DIRECTORY_NAME / filename)
    if public.body != original.body:
        raise JobProtocolError
    return original, public


def check_effect_peer(
    native: NativeJobTargets,
    qualification: Path,
    request: WorkerEffectPlan
    | WorkerEffectClaim
    | WorkerEffectDecline
    | WorkerEffectPins
    | WorkerEffectSample
    | WorkerEffectCapacity,
    peer: PeerProcess,
) -> None:
    """Only independently commissioned births may even request a read-only effect ticket."""
    from hfcache.job_effect_protocol import (  # noqa: PLC0415
        WorkerEffectClaim,
        WorkerEffectDecline,
        WorkerEffectPlan,
    )

    peer.check()
    who = peer.identity
    captured, public = _slot_records(
        native.settings.state_directory, f"effect-slot-{who.pid}-{who.start_ticks}.json"
    )
    enrollment = EffectEnrollment.model_validate(_json(captured.body))
    provider = CgroupFenceProvider(qualification, identity_digest=native.settings.selection_digest)
    provider.validate_profile()
    from hfcache.job_effect_activation import require_activation  # noqa: PLC0415

    require_activation(
        native,
        provider,
        enrollment.execution_id,
        enrollment.activation_digest,
        None
        if isinstance(request, WorkerEffectPlan | WorkerEffectClaim | WorkerEffectDecline)
        else request.scope.target,
    )
    slot, supervisor, executor = enrollment.slot, enrollment.supervisor, enrollment.executor
    execution = (
        request.binding.execution_id
        if isinstance(request, WorkerEffectPlan | WorkerEffectDecline | WorkerEffectClaim)
        else request.scope.execution_id
    )
    if (
        (
            enrollment.role,
            enrollment.execution_id,
            enrollment.selection_digest,
            enrollment.qualification_digest,
            slot.process,
        )
        != (
            request.role,
            execution,
            native.settings.selection_digest,
            provider.qualification_digest,
            who,
        )
        or (enrollment.writer_ca is None) != (enrollment.role == "verifier")
        or supervisor.process.pid == who.pid
        or (supervisor == executor) != (request.role == "writer")
        or (slot.cgroup_device, slot.cgroup_inode, slot.invocation_id)
        != (supervisor.cgroup_device, supervisor.cgroup_inode, supervisor.invocation_id)
    ):
        raise JobProtocolError
    actors = (slot, supervisor) if supervisor == executor else (slot, supervisor, executor)
    with ExitStack() as stack:
        poll = select.poll()
        for actor in actors:
            descriptor = os.pidfd_open(actor.process.pid)
            stack.callback(os.close, descriptor)
            poll.register(descriptor, select.POLLIN)

        def current() -> None:
            if poll.poll(0):
                raise JobProtocolError
            peer.check()
            for actor in actors:
                _check_actor(native, provider, actor)
            procstat = _bounded(Path("/proc") / str(who.pid) / "stat").rpartition(b") ")[2].split()
            if int(procstat[1]) != supervisor.process.pid or poll.poll(0):
                raise JobProtocolError
            captured.validate()
            public.validate()

        args = _bounded(Path("/proc") / str(supervisor.process.pid) / "cmdline").split(b"\0")
        if args.count(b"--effect-slots") != 1 or not (
            enrollment.slot_number < int(args[args.index(b"--effect-slots") + 1]) <= _MAX_ROLE_SLOTS
        ):
            raise JobProtocolError

        current()
        owners = [(executor, "writer")]
        if enrollment.role == "verifier":
            owners.append((supervisor, "verifier"))
        for owner, role in owners:
            matches = [
                item.path
                for item in provider.interlocks
                if item.role == "worker" and item.path.name == f"{role}.lock"
            ]
            if len(matches) != 1:
                raise JobProtocolError
            path = matches[0]
            linked = path.stat(follow_symlinks=False)
            if (linked.st_dev, linked.st_ino) != (owner.lock_device, owner.lock_inode):
                raise JobProtocolError
            with observe_recovery_flock(path, owner.process.pid, current):
                pass
        current()


def read_effect_enrollment(
    native: NativeJobTargets, who: WorkerIdentity, *, role_view: bool = False
) -> EffectEnrollment:
    directory = PUBLIC_ENROLLMENTS if role_view else native.settings.state_directory
    try:
        captured = _capture(directory / f"effect-slot-{who.pid}-{who.start_ticks}.json")
    except FileNotFoundError:
        raise JobProtocolError from None
    result = EffectEnrollment.model_validate(_json(captured.body))
    if result.slot.process != who or result.selection_digest != native.settings.selection_digest:
        raise JobProtocolError
    return result


def check_effect_owner(
    native: NativeJobTargets,
    qualification: Path,
    request: WorkerEffectOwner,
    peer: PeerProcess,
    slot: PeerProcess,
) -> None:
    """Authenticate the actual target-owner connection independently of the slot connection."""
    peer.check()
    slot.check()
    enrolled = read_effect_enrollment(native, slot.identity)
    if (enrolled.executor.process, enrolled.slot.process) != (peer.identity, slot.identity) or (
        request.executor != peer.identity or request.worker != slot.identity
    ):
        raise JobProtocolError
    check_effect_peer(native, qualification, request.grant, slot)
    slot.check()
    peer.check()


def require_leaf_bootstrap(leaf: WorkerEffectLeaf) -> None:
    """Prove the direct child is still the one fixed executable and phase before donating FDs."""
    child = Path("/proc") / str(leaf.child.pid)
    parent = Path("/proc") / str(leaf.parent.pid)
    args = _bounded(child / "cmdline").split(b"\0")
    parent_args = _bounded(parent / "cmdline").split(b"\0")
    original = observe_pidfs(leaf.child.pid)
    prefix = f"{leaf.phase}:{leaf.child.pid}:{original.device}:{original.inode}:".encode("ascii")
    if (
        sum(
            value.startswith(prefix) and value[len(prefix) :].isdigit()
            for key, value in pairwise(parent_args)
            if key == b"--effect-channel"
        )
        != 1
    ):
        raise JobProtocolError
    if (
        len(args) != _LEAF_ARGUMENTS_WITH_TERMINATOR
        or args[-1] != b""
        or args[1:5]
        != [b"-IB", b"-m", b"hfcache.job_effect_leaf_bootstrap", leaf.phase.encode("ascii")]
        or args[0] != parent_args[0]
        or not os.path.samestat((parent / "exe").stat(), (child / "exe").stat())
        or any(not item.isdigit() or int(item) < _FIRST_NONSTANDARD_FD for item in args[5:-1])
        or len(set(args[5:-1])) != _LEAF_DESCRIPTOR_COUNT
    ):
        raise JobProtocolError
    environment = _bounded(child / "environ").split(b"\0")
    if environment[-1] != b"" or any(
        item.partition(b"=")[0] not in {b"LANG", b"LC_CTYPE", b"INVOCATION_ID"}
        for item in environment[:-1]
    ):
        raise JobProtocolError
