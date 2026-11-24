"""Validate the guarded API's existing kernel projections while its lifetime FLOCK is held."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

from hfcache.api.lifecycle import HeldInstanceLock
from hfcache.authority_guard import PRODUCTION_SELECTION_FILE, AuthorityGuardError
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, MountRecord
from hfcache.storage_provider_rootless_projection import _visible

_HELPER = Path("/run/hfcache-host-helper/api")
_STARTUP = Path("/run/hfcache/api.lock")
_RUNTIME_CONTEXT = b"system_u:object_r:hfcache_host_helper_runtime_t:s0"


def _require(condition: object) -> None:
    if not condition:
        raise AuthorityGuardError


def _mount_id(descriptor: int) -> int:
    with Path(f"/proc/self/fdinfo/{descriptor}").open("rb") as stream:
        raw = stream.read(4097)
    _require(len(raw) <= 4096)  # noqa: PLR2004 - bounded one kernel FD record
    values = [line.split()[1:] for line in raw.splitlines() if line.startswith(b"mnt_id:")]
    _require(len(values) == 1 and len(values[0]) == 1 and values[0][0].isdigit())
    return int(values[0][0])


def guarded_mounts(
    directory: int, helper: int, startup: HeldInstanceLock
) -> tuple[MountRecord, ...]:
    """Join the fixed lock and helper sibling roots on the authenticated original /run tmpfs."""
    _require(type(startup) is HeldInstanceLock)
    with Path("/proc/self/mountinfo").open("rb") as stream:
        raw = stream.read(MAX_MOUNTINFO_BYTES + 1)
    _require(len(raw) <= MAX_MOUNTINFO_BYTES and startup.path == _STARTUP)
    startup.validate()
    bindings = (
        (PRODUCTION_SELECTION_FILE, PRODUCTION_SELECTION_FILE.parent, directory, "ro"),
        (_HELPER, _HELPER, helper, "ro"),
        (_STARTUP, _STARTUP, startup.descriptor, "rw"),
    )
    records = []
    for name, target, descriptor, access in bindings:
        row = _visible(PurePosixPath(name), raw, require_local_ancestry=False)
        info = os.fstat(descriptor)
        _require(
            row.mount_point == target
            and row.mount_id == _mount_id(descriptor)
            and row.device == (os.major(info.st_dev), os.minor(info.st_dev))
            and set(row.options).intersection({"rw", "ro"}) == {access}
            and os.path.samestat(info, target.lstat())
        )
        records.append(row)
    configuration, endpoint, lock = records
    _require(configuration.root == PRODUCTION_SELECTION_FILE.parent)
    _require(
        endpoint.filesystem_type == lock.filesystem_type == "tmpfs"
        and endpoint.device == lock.device
    )
    for row, path in ((endpoint, _HELPER), (lock, _STARTUP)):
        _require(row.root == Path("/") / path.relative_to("/run"))
    for name in (".", "binding.json", "helper.sock"):
        label = os.getxattr(
            f"/proc/self/fd/{helper}/{name}", "security.selinux", follow_symlinks=False
        )
        _require(label.removesuffix(b"\0") == _RUNTIME_CONTEXT)
    return tuple(records)
