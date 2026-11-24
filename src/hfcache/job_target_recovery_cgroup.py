"""Kernel cgroup2 membership and migration controls for native recovery (INV-025)."""

import os
import stat
from pathlib import Path

from hfcache.job_protocol import JobProtocolError
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, parse_mountinfo
from hfcache.storage_provider_transport import _read_proc

_ROOT = Path("/sys/fs/cgroup")


def require(value: object) -> None:
    if not value:
        raise JobProtocolError


def nondelegated_group(path: Path) -> os.stat_result:
    """Verify that a service cannot migrate itself or its threads out of this domain."""
    require(path != _ROOT and path.is_relative_to(_ROOT) and ".." not in path.parts)
    rows = parse_mountinfo(_read_proc(Path("/proc/self/mountinfo"), MAX_MOUNTINFO_BYTES))
    root = _ROOT.stat(follow_symlinks=False)
    covered = [
        row
        for row in rows
        if row.mount_point.is_relative_to(_ROOT) and path.is_relative_to(row.mount_point)
    ]
    require(
        covered
        and all(
            row.mount_point == _ROOT
            and row.filesystem_type == "cgroup2"
            and row.device == (os.major(root.st_dev), os.minor(root.st_dev))
            and row.root == Path("/")
            for row in covered
        )
    )
    for current in (path, *path.parents):
        if not current.is_relative_to(_ROOT):
            break
        info = current.stat(follow_symlinks=False)
        require(
            stat.S_ISDIR(info.st_mode)
            and info.st_dev == root.st_dev
            and info.st_uid == 0
            and not info.st_mode & 0o022
        )
        for name in ("cgroup.procs", "cgroup.threads"):
            control = (current / name).stat(follow_symlinks=False)
            require(
                stat.S_ISREG(control.st_mode)
                and control.st_dev == root.st_dev
                and control.st_uid == 0
                and not control.st_mode & 0o022
            )
    require(_read_proc(path / "cgroup.type").strip() == b"domain")
    return path.stat(follow_symlinks=False)
