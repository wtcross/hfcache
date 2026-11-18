"""Shared fixture data and the builders that produce it."""

import stat
from pathlib import Path


def protected_test_directory(path, verify):
    """Substitute only the fixed public temporary ancestors of an owned test path."""
    temporary_parents = set()
    for parent in (Path("/tmp"), Path("/var/tmp")):
        if parent in path.parents:
            info = parent.stat()
            if info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o1777:
                temporary_parents.add((info.st_dev, info.st_ino))

    def check(info):
        identity = info.st_dev, info.st_ino
        if (
            identity in temporary_parents
            and info.st_uid == 0
            and stat.S_ISDIR(info.st_mode)
            and stat.S_IMODE(info.st_mode) == 0o1777
        ):
            return
        verify(info)

    return check
