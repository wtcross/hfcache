"""Observe the independently held native activation barrier for a scoped effect epoch (INV-025)."""

from __future__ import annotations

import hashlib
import os
import re
import select
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BeforeValidator, Field

from hfcache.job_contract import JobModel
from hfcache.job_effect_witness_identity import (
    ActivationWitness,  # noqa: TC001 - Pydantic enrollment field
)
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import JobProtocolError, ProcessIdentity, canonical_bytes
from hfcache.job_target import AttemptTarget  # noqa: TC001 - Pydantic enrollment field
from hfcache.job_target_recovery import cgroup_path
from hfcache.job_target_recovery_cgroup import nondelegated_group
from hfcache.models import RunIdField, Sha256, as_tuple
from hfcache.storage_provider_bootstrap import _capture, _json, _local

if TYPE_CHECKING:
    from collections.abc import Iterator

    from hfcache.authority_fencing import CgroupFenceProvider
    from hfcache.job_target_execution import NativeJobTargets
    from hfcache.storage_mounts import MountRecord

_FLOCK = re.compile(
    rb"[0-9]+:\s+FLOCK\s+ADVISORY\s+WRITE\s+([0-9]+)\s+([a-fA-F0-9]+):"
    rb"([a-fA-F0-9]+):([0-9]+)\s+0\s+EOF"
)
_MAX_LOCKS = 4 * 1024 * 1024


class ActivationInhibitor(JobModel):
    """Published by the independent Root launcher before any scoped writer can open a target."""

    schema_version: Literal[1]
    profile: Literal["native-dedicated-uid-private-projection-v1"]
    execution_id: RunIdField
    selection_digest: Sha256
    qualification_digest: Sha256
    dedicated_uid: int = Field(strict=True, gt=0)
    # The independently qualified activation/UID allocator consumes this inhibitor
    # through retirement, including on reboot; the archive process cannot clear it.
    activation_artifacts_digest: Sha256
    legacy_denial_digest: Sha256
    target_inventory_digest: Sha256


class DedicatedUidOwner(JobModel):
    process: ProcessIdentity
    group_id: int = Field(strict=True, gt=0)
    unit: str = Field(min_length=1, max_length=256)
    group_device: int = Field(strict=True, gt=0)
    group_inode: int = Field(strict=True, gt=0)
    reservation_digest: Sha256


class ActivationCertificate(JobModel):
    schema_version: Literal[1]
    holder: ProcessIdentity
    uid_owner: DedicatedUidOwner
    witness: ActivationWitness | None = None
    cgroup_device: int = Field(strict=True, gt=0)
    cgroup_inode: int = Field(strict=True, gt=0)
    guard_lock: str = Field(min_length=1, max_length=4096)
    guard_device: int = Field(strict=True, gt=0)
    guard_inode: int = Field(strict=True, gt=0)
    inhibitor_device: int = Field(strict=True, gt=0)
    inhibitor_inode: int = Field(strict=True, gt=0)
    inhibitor_sha256: Sha256
    inhibitor: ActivationInhibitor


class DeniedProjection(JobModel):
    uid: int = Field(strict=True, gt=0)
    target: AttemptTarget
    target_root: str = Field(min_length=2, max_length=4096)
    mount_digest: Sha256
    original_mount_id: int = Field(strict=True, gt=0)
    result: Literal["EACCES", "EROFS"]


class LegacyQualification(JobModel):
    schema_version: Literal[1]
    execution_id: RunIdField
    observations: Annotated[
        tuple[DeniedProjection, ...], BeforeValidator(as_tuple), Field(min_length=1, max_length=256)
    ]


def _root_flock(path: Path, holder: ProcessIdentity, device: int, inode: int) -> None:
    _local(path)
    info = path.stat(follow_symlinks=False)
    if (
        not path.is_absolute()
        or path.resolve(strict=True) != path
        or not stat.S_ISREG(info.st_mode)
        or info.st_uid != 0
        or info.st_nlink != 1
        or info.st_mode & 0o022
        or (info.st_dev, info.st_ino) != (device, inode)
    ):
        raise JobProtocolError
    with Path("/proc/locks").open("rb") as stream:
        body = stream.read(_MAX_LOCKS + 1)
    if len(body) > _MAX_LOCKS:
        raise JobProtocolError
    rows = []
    for line in body.splitlines():
        if (m := _FLOCK.fullmatch(line)) is not None:
            pid, major, minor, number = m.groups()
            if (int(major, 16), int(minor, 16), int(number)) == (
                os.major(device),
                os.minor(device),
                inode,
            ):
                rows.append(int(pid))
    if rows != [holder.pid]:
        raise JobProtocolError


def require_uid_owner(owner: DedicatedUidOwner, cohort: Path) -> None:
    from hfcache.storage_provider_transport import _read_proc  # noqa: PLC0415

    who = owner.process
    process = Path("/proc") / str(who.pid)
    group = cgroup_path(who.pid)
    inode = nondelegated_group(group)
    status = dict(
        row.split(b":", 1)
        for row in _read_proc(process / "status", 65536).splitlines()
        if b":" in row
    )
    if (
        group.name != owner.unit
        or group.is_relative_to(cohort)
        or cohort.is_relative_to(group)
        or (inode.st_dev, inode.st_ino) != (owner.group_device, owner.group_inode)
        or _read_proc(group / "cgroup.procs", 65536).split() != [str(who.pid).encode()]
        or [int(v) for v in status[b"Uid"].split()] != [who.uid] * 4
        or [int(v) for v in status[b"Gid"].split()] != [owner.group_id] * 4
        or any(int(status[k], 16) for k in (b"CapEff", b"CapPrm", b"CapAmb"))
        or _read_proc(process / "cmdline", 65536) != b"/usr/bin/sleep\0infinity\0"
        or not os.path.samestat((process / "exe").stat(), Path("/usr/bin/sleep").stat())
        or observed_process_identity(who.instance_id, who.pid) != who
    ):
        raise JobProtocolError


def require_activation(
    native: NativeJobTargets,
    provider: CgroupFenceProvider,
    execution: str,
    digest: str,
    target: AttemptTarget | None = None,
) -> None:
    """Recheck Root's independently enforced UID/launch barrier and its actual live FLOCK."""
    directory = native.settings.state_directory
    certificate = _capture(directory / f"effect-activation-{execution}.json")
    if hashlib.sha256(certificate.body).hexdigest() != digest:
        raise JobProtocolError
    fence = ActivationCertificate.model_validate(_json(certificate.body))
    inhibitor = _capture(directory / f"effect-inhibit-{execution}.json")
    denied = _capture(directory / f"effect-denials-{execution}.json")
    record = fence.inhibitor
    if (
        inhibitor.body != canonical_bytes(record)
        or hashlib.sha256(inhibitor.body).hexdigest() != fence.inhibitor_sha256
        or (inhibitor.identity[0], inhibitor.identity[1])
        != (fence.inhibitor_device, fence.inhibitor_inode)
        or hashlib.sha256(denied.body).hexdigest() != record.legacy_denial_digest
        or (
            record.execution_id,
            record.selection_digest,
            record.qualification_digest,
            record.dedicated_uid,
        )
        != (
            execution,
            native.settings.selection_digest,
            provider.qualification_digest,
            native.settings.service_uid,
        )
        or record.activation_artifacts_digest != provider.profile_digest
    ):
        raise JobProtocolError
    negative = LegacyQualification.model_validate(_json(denied.body))
    targets = {row.target for row in negative.observations}
    dedicated = {row.target for row in negative.observations if row.uid == record.dedicated_uid}
    legacy = {row.target for row in negative.observations if row.uid != record.dedicated_uid}
    if negative.execution_id != execution or (
        targets != dedicated
        or targets != legacy
        or fence.uid_owner.process.uid != record.dedicated_uid
        or fence.uid_owner.group_id != native.settings.service_gid
    ):
        raise JobProtocolError
    if target is not None and not any(row.target == target for row in negative.observations):
        raise JobProtocolError
    if (
        hashlib.sha256(
            canonical_bytes([row.target.model_dump(mode="json") for row in negative.observations])
        ).hexdigest()
        != record.target_inventory_digest
    ):
        raise JobProtocolError
    who = fence.holder
    if who.uid != 0 or who.boot_id != native.settings.boot_id:
        raise JobProtocolError
    require_uid_owner(fence.uid_owner, provider.cohort_path)

    def current_inputs() -> None:
        for item in (inhibitor, certificate, denied):
            item.validate()

    if fence.witness is not None:
        from hfcache.job_effect_witness import require_witness  # noqa: PLC0415
        from hfcache.job_effect_witness_identity import original_pidfs  # noqa: PLC0415

        with original_pidfs(who, fence.witness.holder_pidfs):
            _root_flock(Path(fence.guard_lock), who, fence.guard_device, fence.guard_inode)
            require_witness(native.settings, fence, digest, target)
            current_inputs()
            _root_flock(Path(fence.guard_lock), who, fence.guard_device, fence.guard_inode)
    else:
        with _visible_origin(fence, negative, provider.cohort_path):
            current_inputs()


@contextmanager
def _visible_origin(
    fence: ActivationCertificate, negative: LegacyQualification, cohort: Path
) -> Iterator[None]:
    from hfcache.storage_mounts import parse_mountinfo  # noqa: PLC0415
    from hfcache.storage_provider_identity import _mountinfo  # noqa: PLC0415

    who = fence.holder
    host = parse_mountinfo(_mountinfo(Path("/proc/1/mountinfo")))
    for row in negative.observations:
        require_projection(host, row)
    descriptor = os.pidfd_open(who.pid)
    try:
        poll = select.poll()
        poll.register(descriptor, select.POLLIN)
        unit = cgroup_path(who.pid)
        # The holder may not be killed with the selected role supervisor/slot cohort.
        if unit.is_relative_to(cohort) or cohort.is_relative_to(unit):
            raise JobProtocolError
        original = nondelegated_group(unit)
        if (original.st_dev, original.st_ino) != (fence.cgroup_device, fence.cgroup_inode):
            raise JobProtocolError
        if poll.poll(0) or observed_process_identity(who.instance_id, who.pid) != who:
            raise JobProtocolError
        _root_flock(Path(fence.guard_lock), who, fence.guard_device, fence.guard_inode)
        yield
        if poll.poll(0) or cgroup_path(who.pid) != unit:
            raise JobProtocolError
    finally:
        os.close(descriptor)


def projection_digest(mount: MountRecord) -> str:
    return hashlib.sha256(
        canonical_bytes(
            {
                "id": mount.mount_id,
                "parent": mount.parent_id,
                "device": list(mount.device),
                "point": str(mount.mount_point),
                "source": mount.source,
                "root": str(mount.root),
                "options": list(mount.options),
                "super": list(mount.super_options),
            }
        )
    ).hexdigest()


def require_projection(mounts: tuple[MountRecord, ...], row: DeniedProjection) -> None:
    matches = [
        m
        for m in mounts
        if m.mount_id == row.original_mount_id and str(m.mount_point) == row.target_root
    ]
    if len(matches) != 1 or projection_digest(matches[0]) != row.mount_digest:
        raise JobProtocolError
    chosen = matches[0]
    if chosen.filesystem_type not in {"nfs", "nfs4"}:
        raise JobProtocolError
    for other in mounts:
        if (
            other.mount_id != chosen.mount_id
            and other.filesystem_type in {"nfs", "nfs4"}
            and (other.device == chosen.device or other.source == chosen.source)
            and "ro" not in other.options
        ):
            raise JobProtocolError
