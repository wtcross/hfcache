"""Pure mounted-root metadata comparison, no live owner (INV026, ADR181).

Python3.12 stdlib only. The concrete fixture program/executor/grant bridge is
not implemented here: no constructor opens /proc/PID/fd, acknowledges a child,
borrows a descriptor, closes a resource or claims transfer/absence. These
bounded copied facts cannot substitute for that still-live exclusive owner.
Actual Root proc-fd handoff needs separate qualification without CAP_SYS_PTRACE.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.storage_mounts import (
    MAX_MOUNTINFO_BYTES,
    MountProofError,
    MountRecord,
    parse_mountinfo,
    verify_nfs_mount,
)
from hfcache.storage_provider_fixture_outcome import (
    FixtureHelperOutcome,
    FixtureOutcomeError,
    FixtureOutcomeScope,
    require_fixture_outcome_scope,
)

if TYPE_CHECKING:
    from hfcache.storage_mounts import NfsBindingLike

MAX_FIXTURE_FDINFO_BYTES = 16384
_MAX_KERNEL_NUMBER = 2**64 - 1
_CHILD_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_PARENT_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC


class FixtureMountedMetadataError(ValueError):
    """Fixed pure-fact refusal; no path, input or native diagnostics."""

    def __init__(self) -> None:
        super().__init__("operator-fixture-mounted-metadata-unverified")


def _need(value: object) -> None:
    if not value:
        raise FixtureMountedMetadataError


@dataclass(frozen=True, slots=True)
class FixtureMountedFdinfo:
    """Copied procfs descriptor facts, never an actual descriptor loan."""

    flags: int
    mount_id: int
    inode: int


def decode_fixture_mounted_fdinfo(raw: bytes) -> FixtureMountedFdinfo:
    """Only the qualified O_PATH proc-fdinfo shape; no filesystem access."""
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_FIXTURE_FDINFO_BYTES)
    values: dict[bytes, bytes] = {}
    for line in raw.splitlines():
        key, separator, value = line.partition(b":")
        _need(separator and key not in values)
        values[key] = value.strip()
    _need(set(values) == {b"pos", b"flags", b"mnt_id", b"ino"} and values[b"pos"] == b"0")
    _need(re.fullmatch(rb"[0-7]{1,24}", values[b"flags"]))
    for key in (b"mnt_id", b"ino"):
        _need(re.fullmatch(rb"[1-9][0-9]{0,19}", values[key]))
        _need(0 < int(values[key]) <= _MAX_KERNEL_NUMBER)
    flags = int(values[b"flags"], 8)
    _need(flags in {_CHILD_FLAGS, _PARENT_FLAGS})
    return FixtureMountedFdinfo(flags, int(values[b"mnt_id"]), int(values[b"ino"]))


@dataclass(frozen=True, slots=True)
class FixtureMountedProcSamples:
    """Local-proc/mount-table sample bytes only, never source authentication."""

    child_fdinfo: bytes
    parent_fdinfo: bytes
    child_link: str
    parent_link: str
    host_mountinfo: bytes
    parent_mountinfo: bytes


@dataclass(frozen=True, slots=True)
class FixtureMountedMetadata:
    """Matched copied observations, never mounted-resource or stopped custody."""

    scope: FixtureOutcomeScope
    outcome_sha256: str
    child: FixtureMountedFdinfo
    parent: FixtureMountedFdinfo
    host_mount: MountRecord
    parent_mount: MountRecord
    host_mountinfo_sha256: str
    parent_mountinfo_sha256: str


def compare_fixture_mounted_metadata(  # noqa: PLR0913, PLR0917 - independent exact-scope/proc/table inputs
    outcome: FixtureHelperOutcome,
    expected_scope: FixtureOutcomeScope,
    expected_binding: NfsBindingLike,
    expected_mountpoint: str,
    expected_root: str,
    samples: FixtureMountedProcSamples,
) -> FixtureMountedMetadata:
    """Compare one sample; callers separately prove every actual source owner.

    The future concrete bridge must take samples before and after its proc-fd
    open, retain the new actual FD before any failure, and match both outputs.
    It must also check actual F_GETFL, exact live Popen/pidfd/birth/source,
    program grant, admission, lease and namespaces. No serialized sample or
    matching inode establishes those properties, nor physical NFS identity.
    The underlay FD fails this comparison because its mount ID is local.
    """
    try:
        require_fixture_outcome_scope(outcome, expected_scope)
        _need(
            outcome.status == "returned-ok" and outcome.phase in {"mount-export", "mount-archive"}
        )
        _need(outcome.mounted_root_fd is not None and type(samples) is FixtureMountedProcSamples)
        _need(type(expected_mountpoint) is str and type(expected_root) is str)
        _need(type(samples.child_link) is str and type(samples.parent_link) is str)
        _need(samples.child_link == samples.parent_link == expected_mountpoint)
        child = decode_fixture_mounted_fdinfo(samples.child_fdinfo)
        parent = decode_fixture_mounted_fdinfo(samples.parent_fdinfo)
        _need(child.flags == _CHILD_FLAGS and parent.flags == _PARENT_FLAGS)
        _need((child.mount_id, child.inode) == (parent.mount_id, parent.inode))
        for body in (samples.host_mountinfo, samples.parent_mountinfo):
            _need(type(body) is bytes and 0 < len(body) <= MAX_MOUNTINFO_BYTES)
        host = verify_nfs_mount(
            parse_mountinfo(samples.host_mountinfo),
            expected_binding,
            expected_mountpoint,
            expected_root=expected_root,
        ).mount
        own = verify_nfs_mount(
            parse_mountinfo(samples.parent_mountinfo),
            expected_binding,
            expected_mountpoint,
            expected_root=expected_root,
        ).mount
        _need(host == own and host.mount_id == parent.mount_id)
        return FixtureMountedMetadata(
            expected_scope,
            outcome.digest,
            child,
            parent,
            host,
            own,
            hashlib.sha256(samples.host_mountinfo).hexdigest(),
            hashlib.sha256(samples.parent_mountinfo).hexdigest(),
        )
    except (FixtureOutcomeError, MountProofError, TypeError, ValueError):
        raise FixtureMountedMetadataError from None
