"""Protected authority barrier shared with trusted installers and helper copies.

This module is standalone standard-library code. It imports no application,
candidate release, configuration, credential, network or manager implementation.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path

PRODUCTION_SELECTION_FILE = Path("/etc/hfcache/authority.json")
DEFAULT_SELECTION_FILE = PRODUCTION_SELECTION_FILE
MAXIMUM_SELECTION_BYTES = 16384


class AuthorityGuardError(ValueError):
    """Authority is absent, unsafe, changed or incompatible; no values are echoed."""


def _require(condition: object) -> None:
    if not condition:
        raise AuthorityGuardError


def _metadata(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_uid,
        info.st_gid,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _parent(path: Path) -> int:
    descriptor = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for name in (*path.parts[1:-1], None):
            info = os.fstat(descriptor)
            _require(
                info.st_uid in {0, os.geteuid()}
                and (not info.st_mode & 0o022 or (info.st_uid == 0 and info.st_mode & stat.S_ISVTX))
            )
            if name is None:
                break
            child = os.open(
                name, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=descriptor
            )
            os.close(descriptor)
            descriptor = child
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


@dataclass(frozen=True, slots=True)
class AuthorityBarrier:
    path: Path
    body: bytes
    metadata: tuple[int, ...]

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.body).hexdigest()

    def validate(self) -> None:
        current = read_barrier(self.path)
        if current is None or current != self:
            raise AuthorityGuardError


def _read_barrier(  # noqa: PLR0912 - absent/opened/raced inode paths must remain explicit
    path: Path | None = None,
    *,
    allow_empty: bool = False,
    maximum_links: int = 1,
) -> AuthorityBarrier | None:
    """Pin and recheck a bounded ordinary inode; an absent legacy barrier is legal."""
    if path is None:
        path = DEFAULT_SELECTION_FILE
    if (
        not path.is_absolute()
        or str(path) != str(Path(os.path.normpath(path)))
        or path == Path("/")
        or "\\" in str(path)
        or any(not char.isprintable() for char in str(path))
    ):
        raise AuthorityGuardError
    parent = descriptor = current_parent = -1
    opened = False
    try:
        parent = _parent(path)
        try:
            descriptor = os.open(
                path.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                dir_fd=parent,
            )
        except FileNotFoundError:
            return None
        opened = True
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid not in {0, os.geteuid()}
            or stat.S_IMODE(info.st_mode) not in {0o400, 0o440, 0o600, 0o640}
            or (
                info.st_mode & stat.S_IRGRP
                and os.geteuid() != 0
                and info.st_gid not in {os.getegid(), *os.getgroups()}
            )
            or not 1 <= info.st_nlink <= maximum_links
            or not (0 if allow_empty else 1) <= info.st_size <= MAXIMUM_SELECTION_BYTES
        ):
            raise AuthorityGuardError
        raw = bytearray()
        while len(raw) <= MAXIMUM_SELECTION_BYTES:
            part = os.read(descriptor, MAXIMUM_SELECTION_BYTES + 1 - len(raw))
            if not part:
                break
            raw.extend(part)
        after = os.fstat(descriptor)
        linked = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        current_parent = _parent(path)
        if (
            _metadata(info) != _metadata(after)
            or _metadata(info) != _metadata(linked)
            or len(raw) != info.st_size
            or _metadata(os.fstat(parent)) != _metadata(os.fstat(current_parent))
        ):
            raise AuthorityGuardError
        return AuthorityBarrier(path, bytes(raw), _metadata(info))
    except FileNotFoundError:
        # A missing protected parent is an absent legacy selection, not creation.
        if opened:
            raise AuthorityGuardError from None
        return None
    except OSError:
        raise AuthorityGuardError from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if parent >= 0:
            os.close(parent)
        if current_parent >= 0:
            os.close(current_parent)


def read_barrier(path: Path | None = None) -> AuthorityBarrier | None:
    return _read_barrier(path)


def refuse_legacy(path: Path | None = None) -> None:
    """Any barrier, including an interrupted transition, closes old write paths."""
    if read_barrier(path) is not None:
        raise AuthorityGuardError


def main() -> int:
    parser = argparse.ArgumentParser(description="Refuse legacy writes after authority transition")
    parser.add_argument("--selection-file", type=Path, default=DEFAULT_SELECTION_FILE)
    args = parser.parse_args()
    try:
        refuse_legacy(args.selection_file)
    except AuthorityGuardError:
        parser.exit(1, "database authority barrier prevents legacy installation or admission\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
