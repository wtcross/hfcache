#!/usr/bin/env python3
"""Build or verify a portable, empty archive fixture in the local working directory."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import secrets
import socket
import stat
import sys
import tarfile
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from hfcache import __version__
from hfcache.models import ArchiveSentinel, Provenance, dump
from hfcache.paths import SENTINEL_NAME, ArchiveLayout
from hfcache.storage import SENTINEL_MODE
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, parse_mountinfo

_PLAN = re.compile(r"[0-9a-f]{12}")
_PACKAGE = re.compile(r"hfcache-stage3-portable-[0-9a-f]{12}-[0-9a-f]{32}\.tar")
_MAX_PACKAGE = 64 * 1024
_MAX_SENTINEL = 4096
_UUID4 = 4
_MAX_USTAR_ID = 0o7777777
_LOCAL_FILESYSTEMS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs", "zfs", "overlay"}


class FixturePackageError(ValueError):
    """The supplied bytes or local destination do not meet the fixture contract."""


@dataclass(frozen=True)
class Receipt:
    package_name: str
    package_sha256: str
    child_name: str
    archive_id: str
    sentinel_sha256: str
    owner_uid: int
    owner_gid: int


def _owner(uid: int, gid: int) -> None:
    if not all(type(value) is int and 0 < value <= _MAX_USTAR_ID for value in (uid, gid)):
        message = "supply nonroot numeric owner IDs representable in a USTAR header"
        raise FixturePackageError(message)


def _directories(child: str) -> list[tuple[str, int]]:
    layout = ArchiveLayout(Path("/") / child)
    return [(child, 0o750)] + [
        (str(spec.path.relative_to("/")), spec.mode) for spec in layout.required_directories()
    ]


def _encode(child: str, sentinel: bytes, uid: int, gid: int) -> bytes:
    """No source tree or host data is copied. The only file is the FS-23 sentinel."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:", format=tarfile.USTAR_FORMAT) as archive:
        for path, mode in _directories(child):
            entry = tarfile.TarInfo(path)
            entry.type, entry.mode, entry.uid, entry.gid = tarfile.DIRTYPE, mode, uid, gid
            archive.addfile(entry)
        entry = tarfile.TarInfo(f"{child}/{SENTINEL_NAME}")
        entry.mode, entry.uid, entry.gid, entry.size = SENTINEL_MODE, uid, gid, len(sentinel)
        archive.addfile(entry, io.BytesIO(sentinel))
    return stream.getvalue()


def inspect_package(name: str, body: bytes) -> Receipt:
    """Compare every header, file byte and padding byte without extracting untrusted paths."""
    if not _PACKAGE.fullmatch(name) or not 0 < len(body) <= _MAX_PACKAGE:
        message = "expected a bounded generated fixture package and its original filename"
        raise FixturePackageError(message)
    child = "." + name.removesuffix(".tar")
    block = tarfile.BLOCKSIZE
    # All expected directories have a single USTAR header and no body. Parse
    # only these fixed-size header positions, never extended header/link data.
    first = tarfile.TarInfo.frombuf(body[:block], "ascii", "strict")
    _owner(first.uid, first.gid)
    offset = block * len(_directories(child))
    last = tarfile.TarInfo.frombuf(body[offset : offset + block], "ascii", "strict")
    start = offset + block
    if not last.isreg() or not 0 < last.size <= _MAX_SENTINEL or start + last.size > len(body):
        message = "fixture requires one bounded regular sentinel"
        raise FixturePackageError(message)
    raw = body[start : start + last.size]
    sentinel = ArchiveSentinel.model_validate_json(raw)
    identity = uuid.UUID(sentinel.archive_id)
    if (
        identity.version != _UUID4
        or str(identity) != sentinel.archive_id
        or dump(sentinel) != raw
        or _encode(child, raw, first.uid, first.gid) != body
    ):
        message = "package differs from the complete canonical empty fixture"
        raise FixturePackageError(message)
    return Receipt(
        name,
        hashlib.sha256(body).hexdigest(),
        child,
        sentinel.archive_id,
        hashlib.sha256(raw).hexdigest(),
        first.uid,
        first.gid,
    )


def _local(descriptor: int) -> None:
    with Path(f"/proc/self/fdinfo/{descriptor}").open("rb") as source:
        ids = re.findall(rb"^mnt_id:\s*([0-9]+)$", source.read(8192), re.MULTILINE)
    with Path("/proc/self/mountinfo").open("rb") as source:
        mounts = parse_mountinfo(source.read(MAX_MOUNTINFO_BYTES + 1))
    if len(ids) != 1 or not any(
        row.mount_id == int(ids[0]) and row.filesystem_type in _LOCAL_FILESYSTEMS for row in mounts
    ):
        message = "fixture packages require a local filesystem"
        raise FixturePackageError(message)


@contextmanager
def _working_directory():
    directory = os.open(".", os.O_DIRECTORY | os.O_CLOEXEC | os.O_PATH)
    try:
        _local(directory)
        if Path(f"/proc/self/fd/{directory}").readlink().is_relative_to("/srv/hfcache"):
            message = "use a local build directory outside the live archive"
            raise FixturePackageError(message)
        readable = os.open(".", os.O_DIRECTORY | os.O_CLOEXEC | os.O_RDONLY, dir_fd=directory)
        try:
            yield readable
        finally:
            os.close(readable)
    finally:
        os.close(directory)


def create_package(plan_id: str, uid: int, gid: int) -> Receipt:
    """Exclusively create an FS-23 fixture package in the pinned local working directory."""
    if not _PLAN.fullmatch(plan_id):
        message = "plan ID must be twelve lowercase hexadecimal digits"
        raise FixturePackageError(message)
    _owner(uid, gid)
    child = f".hfcache-stage3-portable-{plan_id}-{secrets.token_hex(16)}"
    name = child[1:] + ".tar"
    sentinel = ArchiveSentinel(
        archive_id=str(uuid.uuid4()),
        created_at=datetime.now(UTC),
        created_by=Provenance(application_version=__version__, hostname=socket.gethostname()),
    )
    body = _encode(child, dump(sentinel), uid, gid)
    receipt = inspect_package(name, body)
    with _working_directory() as directory:
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC
        with os.fdopen(os.open(name, flags, 0o600, dir_fd=directory), "wb") as target:
            target.write(body)
            target.flush()
            os.fsync(target.fileno())
        os.fsync(directory)
    return receipt


def verify_package(name: str) -> Receipt:
    """Bound the read and refuse symlinks, devices, mounted network files and path selection."""
    if not _PACKAGE.fullmatch(name):
        message = "supply the original package basename in its local working directory"
        raise FixturePackageError(message)
    with _working_directory() as directory:
        held = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
        try:
            _local(held)
            info = os.fstat(held)
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_PACKAGE:
                message = "package must be a bounded local ordinary file"
                raise FixturePackageError(message)
            with Path(f"/proc/self/fd/{held}").open("rb") as source:
                body = source.read(_MAX_PACKAGE + 1)
            return inspect_package(name, body)
        finally:
            os.close(held)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(required=True, dest="action")
    create = actions.add_parser("create", help="write a fresh local USTAR package")
    create.add_argument("--plan-id", help="12 lowercase hexadecimal digits (default: fresh)")
    create.add_argument("--owner-uid", required=True, type=int, help="mapped archive writer UID")
    create.add_argument("--owner-gid", required=True, type=int, help="mapped archive writer GID")
    verify = actions.add_parser("verify", help="read and check an existing local package")
    verify.add_argument("package", metavar="BASENAME.tar")
    args = parser.parse_args()
    try:
        if args.action == "create":
            receipt = create_package(
                secrets.token_hex(6) if args.plan_id is None else args.plan_id,
                args.owner_uid,
                args.owner_gid,
            )
        else:
            receipt = verify_package(args.package)
    except (OSError, ValueError, tarfile.TarError) as error:
        print(f"Fixture package refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(asdict(receipt), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
