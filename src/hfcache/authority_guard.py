"""Protected authority barrier shared with trusted installers and helper copies.

This module is standalone standard-library code. It imports no application,
candidate release, configuration, credential, network or manager implementation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

PRODUCTION_SELECTION_FILE = Path("/etc/hfcache/authority.json")
DEFAULT_SELECTION_FILE = PRODUCTION_SELECTION_FILE
MAXIMUM_SELECTION_BYTES = 16384
STOCK_UNMAPPED_UID = 65534
STOCK_CONTAINER_ID = 981
STOCK_MARKER_CONTEXT = b"system_u:object_r:hfcache_stock_rootless_marker_t:s0"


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


def _parent(path: Path, *, stock: bool = False, host_stock: bool = False) -> int:
    _require(not (stock or host_stock) or path == PRODUCTION_SELECTION_FILE)
    descriptor = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        for name in (*path.parts[1:-1], None):
            info = os.fstat(descriptor)
            if stock or host_stock:
                _require(info.st_uid == (STOCK_UNMAPPED_UID if stock and name is None else 0))
                _require(not info.st_mode & 0o022)
            else:
                _require(
                    info.st_uid in {0, os.geteuid()}
                    and (
                        not info.st_mode & 0o022
                        or (info.st_uid == 0 and info.st_mode & stat.S_ISVTX)
                    )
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


def marker_projection_digest(parent: os.stat_result, metadata: tuple[int, ...], body: bytes) -> str:
    """Join the original publication across keep-id after each side proves its own UID/GID view."""
    # A sibling write can change directory times. The fixed parent must retain its
    # original device, inode and permissions. The marker includes both timestamps.
    record = [
        parent.st_dev,
        parent.st_ino,
        parent.st_mode,
        *metadata[:3],
        *metadata[5:],
        hashlib.sha256(body).hexdigest(),
    ]
    return hashlib.sha256(json.dumps(record, separators=(",", ":")).encode("ascii")).hexdigest()


@dataclass(frozen=True, slots=True)
class AuthorityBarrier:
    path: Path
    body: bytes
    metadata: tuple[int, ...]
    stock_marker_sha256: str | None = None

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.body).hexdigest()

    def validate(self) -> None:
        current = (
            read_barrier(self.path)
            if self.stock_marker_sha256 is None
            else read_projected_stock_marker(self.stock_marker_sha256)
        )
        if current is None or current != self:
            raise AuthorityGuardError


def _read_barrier(  # noqa: PLR0912 - absent/opened/raced inode paths must remain explicit
    path: Path | None = None,
    *,
    allow_empty: bool = False,
    maximum_links: int = 1,
    stock_marker_sha256: str | None = None,
    attest_stock: bool = False,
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
    stock = stock_marker_sha256 is not None
    if stock:
        _require(
            path == PRODUCTION_SELECTION_FILE and os.geteuid() == os.getegid() == STOCK_CONTAINER_ID
        )
    parent = descriptor = current_parent = -1
    opened = False
    try:
        parent = _parent(path, stock=stock, host_stock=attest_stock)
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
        if stock or attest_stock:
            _require(
                os.getxattr(descriptor, "security.selinux").removesuffix(b"\0")
                == STOCK_MARKER_CONTEXT
            )
        if (
            not stat.S_ISREG(info.st_mode)
            or (
                info.st_uid != STOCK_UNMAPPED_UID or info.st_gid != STOCK_CONTAINER_ID
                if stock
                else info.st_uid not in {0, os.geteuid()}
            )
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
        current_parent = _parent(path, stock=stock, host_stock=attest_stock)
        if (
            _metadata(info) != _metadata(after)
            or _metadata(info) != _metadata(linked)
            or len(raw) != info.st_size
            or _metadata(os.fstat(parent)) != _metadata(os.fstat(current_parent))
        ):
            raise AuthorityGuardError
        if stock:
            _require(stat.S_IMODE(info.st_mode) in {0o440, 0o640})
            _require(
                marker_projection_digest(os.fstat(parent), _metadata(info), bytes(raw))
                == stock_marker_sha256
            )
        return AuthorityBarrier(path, bytes(raw), _metadata(info), stock_marker_sha256)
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


_GUARDED_DIRECTORY_CONTEXT = b"system_u:object_r:hfcache_host_helper_configuration_dir_t:s0"


def guarded_legacy_directory(*, projected: bool) -> int:
    """Pin the original fixed directory until this helper binding or startup check retires."""
    return _parent(PRODUCTION_SELECTION_FILE, stock=projected, host_stock=not projected)


def guarded_legacy_parent(parent: int, service_gid: int, *, projected: bool) -> str | None:
    """Measure the same protected directory and require actual fixed-leaf ENOENT (INV-025)."""
    path = PRODUCTION_SELECTION_FILE
    _require(service_gid > 0)
    if projected:
        _require(os.geteuid() == os.getegid() == STOCK_CONTAINER_ID)
    else:
        _require(os.geteuid() == 0)
    before = os.fstat(parent)
    group = before.st_gid
    if not projected:
        _require(group in {0, service_gid})
        group = STOCK_CONTAINER_ID if group == service_gid else STOCK_UNMAPPED_UID
    _require(group in {STOCK_CONTAINER_ID, STOCK_UNMAPPED_UID})
    label = os.getxattr(f"/proc/self/fd/{parent}/.", "security.selinux").removesuffix(b"\0")
    _require(label == _GUARDED_DIRECTORY_CONTEXT)
    try:
        os.stat(path.name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        return None
    current = _parent(path, stock=projected, host_stock=not projected)
    try:
        _require(_metadata(before) == _metadata(os.fstat(parent)) == _metadata(os.fstat(current)))
    finally:
        os.close(current)
    # The live helper retains its directory FD, preventing inode reuse.
    fields = [before.st_dev, before.st_ino, before.st_mode, group]
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode("ascii")).hexdigest()


def attest_stock_marker(service_gid: int) -> str:
    """The armed stock helper attests the fixed Root publication in its host user namespace."""
    _require(os.geteuid() == 0 and service_gid > 0)
    path = PRODUCTION_SELECTION_FILE
    parent = _parent(path, host_stock=True)
    try:
        directory = os.fstat(parent)
        _require(directory.st_uid == 0 and not directory.st_mode & 0o022)
        barrier = _read_barrier(path, attest_stock=True)
        if barrier is None:
            raise AuthorityGuardError
        metadata = barrier.metadata
        _require(metadata[3:5] == (0, service_gid) and stat.S_IMODE(metadata[2]) in {0o440, 0o640})
        _require(_metadata(os.stat(path.name, dir_fd=parent, follow_symlinks=False)) == metadata)
        _require(os.path.samestat(directory, path.parent.stat(follow_symlinks=False)))
        return marker_projection_digest(directory, metadata, barrier.body)
    finally:
        os.close(parent)


def read_projected_stock_marker(approval: str) -> AuthorityBarrier:
    """Use the original protected helper's attestation on the fixed marker only."""
    current = _read_barrier(PRODUCTION_SELECTION_FILE, stock_marker_sha256=approval)
    if current is None:
        raise AuthorityGuardError
    return current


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
