#!/usr/bin/env python3
"""Verify the NAS-local portable fixture installation using Linux and stock Python."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import stat
import sys
import tarfile
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

EXPORT_DIR = Path("/mnt/tank/huggingface-archive-test-1/read-only-test")
SERVER = "nas.lab.cross.solutions"
PACKAGE_NAME = re.compile(r"hfcache-stage3-portable-[a-f0-9]{12}-[a-f0-9]{32}\.tar")
PACKAGE_LIMIT = 65536
RECEIPT_LIMIT = 4096
SENTINEL_LIMIT = 4096
MOUNTINFO_LIMIT = 1048576
MOUNTINFO_REQUIRED_FIELDS = 6
MOUNTINFO_SUFFIX_FIELDS = 3
RANDOM_UUID_VERSION = 4
MAX_USTAR_OWNER = 0o7777777
SENTINEL = ".hfcache-root"
ROOT_MODE = 0o750
SENTINEL_MODE = 0o640
# Mirrors ArchiveLayout.required_directories() for the NAS-local stdlib-only check.
DIRECTORIES = {
    ".store": 0o700,
    ".store/hub": 0o700,
    ".store/health": 0o700,
    ".store/quarantine": 0o700,
    ".store/repair": 0o700,
    ".store/staging": 0o700,
    ".store/transactions": 0o700,
    ".store/trash": 0o700,
    "published": 0o2750,
    "published/repos": 0o2750,
    "published/manifests": 0o2750,
    "published/catalog": 0o2750,
    "audit": 0o700,
    "audit/pruned": 0o700,
    "audit/repairs": 0o700,
    "runs": 0o700,
}
LOCAL_FILESYSTEMS = frozenset({"btrfs", "ext2", "ext3", "ext4", "tmpfs", "xfs", "zfs"})
O_PIN = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
O_READ = os.O_RDONLY | os.O_CLOEXEC


class VerificationError(ValueError):
    """The supplied package, local mount or installed fixture could not be proved."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def path_argument(raw: str) -> Path:
    path = Path(raw)
    require(
        path.is_absolute() and path.anchor == "/" and str(path) == raw and ".." not in path.parts,
        "Paths must be absolute and normalized",
    )
    return path


def sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    require(len(result) == len(pairs), "Duplicate JSON key")
    return result


def bounded_file(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(0 < len(data) <= limit, "Kernel metadata or input exceeded its size bound")
    return data


@dataclass(frozen=True)
class Mount:
    id: int
    parent: int
    device: bytes
    root: bytes
    path: Path
    filesystem: bytes


def mount_path(raw: bytes) -> Path:
    decoded = re.sub(rb"\\([0-7]{3})", lambda part: bytes([int(part[1], 8)]), raw)
    return path_argument(os.fsdecode(decoded))


class Mounts:
    def __init__(self) -> None:
        self.rows: dict[int, Mount] = {}
        raw = bounded_file(Path("/proc/self/mountinfo"), MOUNTINFO_LIMIT)
        require(raw.endswith(b"\n"), "Incomplete kernel mount table")
        for line in raw.splitlines():
            before, separator, after = line.partition(b" - ")
            fields = before.split()
            suffix = after.split()
            require(
                separator
                and len(fields) >= MOUNTINFO_REQUIRED_FIELDS
                and len(suffix) == MOUNTINFO_SUFFIX_FIELDS,
                "Invalid mount table",
            )
            row = Mount(
                int(fields[0]),
                int(fields[1]),
                fields[2],
                fields[3],
                mount_path(fields[4]),
                suffix[0],
            )
            require(row.id not in self.rows, "Duplicate kernel mount identity")
            self.rows[row.id] = row

    def local(self, path: Path) -> Mount:
        candidates = [row for row in self.rows.values() if path.is_relative_to(row.path)]
        require(candidates, "Path lacks a kernel mount")
        ancestors = sorted(candidates, key=lambda row: len(row.path.parts))
        require(
            len({row.path for row in ancestors}) == len(ancestors),
            "Stacked mount aliases on the input path",
        )
        require(
            all(child.parent == parent.id for parent, child in pairwise(ancestors)),
            "Unstable mount ancestry on the input path",
        )
        require(
            all(os.fsdecode(row.filesystem) in LOCAL_FILESYSTEMS for row in ancestors),
            "Input path crosses a remote, automount, or unqualified local filesystem",
        )
        require(
            len({row.device for row in ancestors}) == len(ancestors),
            "Aliased filesystem on the input path",
        )
        return ancestors[-1]

    def require_no_submounts(self, directory: Path) -> None:
        require(
            not any(row.path.is_relative_to(directory) for row in self.rows.values()),
            "A separate mount overlays the fixture tree",
        )


def mount_id(fd: int) -> int:
    raw = bounded_file(Path(f"/proc/self/fdinfo/{fd}"), RECEIPT_LIMIT)
    fields = re.findall(rb"^mnt_id:\s+([1-9][0-9]*)$", raw, flags=re.MULTILINE)
    require(len(fields) == 1, "Missing descriptor mount identity")
    return int(fields[0])


def stamp(info: os.stat_result) -> tuple[int, ...]:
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


def pinned(
    stack: ExitStack, path: str, mount: Mount, parent: int | None, *, directory: bool
) -> int:
    # Linux O_PATH does not trigger an unmounted automount. Check mount ID
    # before looking at metadata or opening a usable descriptor.
    flags = O_PIN | (os.O_DIRECTORY if directory else 0)
    fd = os.open(path, flags, dir_fd=parent)
    stack.callback(os.close, fd)
    require(mount_id(fd) == mount.id, "Path crossed a mount boundary")
    return fd


def open_directory(stack: ExitStack, mounts: Mounts, path: Path) -> int:
    mounts.local(path)  # Before traversing any components, including intermediate mounts.
    current = Path("/")
    fd = pinned(stack, "/", mounts.local(current), None, directory=True)
    for part in path.parts[1:]:
        current /= part
        fd = pinned(stack, part, mounts.local(current), fd, directory=True)
    return fd


@contextmanager
def readable(fd: int, mount: Mount, *, directory: bool = False) -> Iterator[int]:
    # Follow only the kernel's link to the already pinned, qualified object.
    flags = O_READ | (os.O_DIRECTORY if directory else os.O_NONBLOCK)
    actual = os.open(f"/proc/self/fd/{fd}", flags)
    try:
        require(mount_id(actual) == mount.id, "Readable descriptor left the qualified mount")
        require(
            stamp(os.fstat(actual)) == stamp(os.fstat(fd)), "Pinned and readable objects differ"
        )
        yield actual
    finally:
        os.close(actual)


def read_regular(fd: int, mount: Mount, limit: int) -> bytes:
    before = os.fstat(fd)
    require(
        stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and 0 < before.st_size <= limit,
        "Expected a bounded single-link regular file",
    )
    with readable(fd, mount) as actual, open(actual, "rb", closefd=False) as stream:
        data = stream.read(limit + 1)
    require(
        len(data) == before.st_size and stamp(os.fstat(fd)) == stamp(before),
        "Input file changed during verification",
    )
    return data


def read_local_input(path: Path, limit: int) -> bytes:
    with ExitStack() as stack:
        mounts = Mounts()
        mount = mounts.local(path.parent)
        require(mounts.local(path) == mount, "Input file must not be a mountpoint")
        parent = open_directory(stack, mounts, path.parent)
        fd = pinned(stack, path.name, mount, parent, directory=False)
        data = read_regular(fd, mount, limit)
        current = Mounts()
        require(current.local(path) == mount, "Input mount changed during verification")
        same_parent = open_directory(stack, current, path.parent)
        same_file = pinned(stack, path.name, mount, same_parent, directory=False)
        require(stamp(os.fstat(fd)) == stamp(os.fstat(same_file)), "Input name changed")
        return data


@dataclass(frozen=True)
class Package:
    receipt: dict[str, object]
    child: str
    uid: int
    gid: int
    sentinel: bytes


def verify_package(name: str, body: bytes, receipt_raw: bytes) -> Package:
    require(PACKAGE_NAME.fullmatch(name), "Unrecognized fixture package name")
    receipt = json.loads(receipt_raw, object_pairs_hook=unique_object)
    keys = {
        "package_name",
        "package_sha256",
        "child_name",
        "archive_id",
        "sentinel_sha256",
        "owner_uid",
        "owner_gid",
    }
    require(isinstance(receipt, dict) and receipt.keys() == keys, "Unrecognized package receipt")
    child = "." + name.removesuffix(".tar")
    require(
        receipt["package_name"] == name
        and receipt["child_name"] == child
        and receipt["package_sha256"] == sha(body),
        "Package and independently supplied receipt differ",
    )
    owner = receipt["owner_uid"], receipt["owner_gid"]
    require(
        all(type(value) is int and 0 < value <= MAX_USTAR_OWNER for value in owner),
        "Expected a non-root numeric package owner",
    )
    archive_id = receipt["archive_id"]
    require(isinstance(archive_id, str), "Invalid archive UUID")
    identifier = uuid.UUID(archive_id)
    require(
        identifier.version == RANDOM_UUID_VERSION and str(identifier) == archive_id,
        "Invalid archive UUID",
    )
    sentinel = inspect_members(body, child, owner)
    require(receipt["sentinel_sha256"] == sha(sentinel), "Package sentinel digest differs")
    verify_sentinel(sentinel, archive_id)
    return Package(receipt, child, owner[0], owner[1], sentinel)


def verify_sentinel(sentinel: bytes, archive_id: str) -> None:
    document = json.loads(sentinel, object_pairs_hook=unique_object)
    fields = {"archive_id", "created_at", "created_by", "layout_version", "schema_version"}
    require(
        isinstance(document, dict)
        and document.keys() == fields
        and document["archive_id"] == archive_id,
        "Package sentinel does not match the independent receipt",
    )
    require(
        all(
            type(document[key]) is int and document[key] == 1
            for key in ("layout_version", "schema_version")
        ),
        "Unexpected sentinel layout or schema version",
    )
    provenance = document["created_by"]
    require(
        isinstance(provenance, dict)
        and provenance.keys() == {"application_version", "hostname"}
        and all(isinstance(value, str) and value for value in provenance.values()),
        "Invalid sentinel provenance",
    )
    timestamp = document["created_at"]
    require(isinstance(timestamp, str) and timestamp.endswith("Z"), "Expected a UTC sentinel date")
    require(datetime.fromisoformat(timestamp).utcoffset() == timedelta(), "Invalid sentinel date")
    canonical = json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    require(canonical.encode() == sentinel, "Package sentinel is not canonical JSON")


def inspect_members(body: bytes, child: str, owner: tuple[int, int]) -> bytes:
    expected = {child: ROOT_MODE}
    expected.update({f"{child}/{path}": mode for path, mode in DIRECTORIES.items()})
    # Canonical directories have one 512-byte header each and no body.
    offset = len(expected) * tarfile.BLOCKSIZE
    start = offset + tarfile.BLOCKSIZE
    sentinel = tarfile.TarInfo.frombuf(body[offset:start], "ascii", "strict")
    name = f"{child}/{SENTINEL}"
    require(
        sentinel.name == name
        and sentinel.type == tarfile.REGTYPE
        and 0 < sentinel.size <= SENTINEL_LIMIT
        and start + sentinel.size <= len(body),
        "Invalid package sentinel entry",
    )
    raw = body[start : start + sentinel.size]
    canonical = io.BytesIO()
    with tarfile.open(fileobj=canonical, mode="w:", format=tarfile.USTAR_FORMAT) as archive:
        for directory, mode in expected.items():
            member = tarfile.TarInfo(directory)
            member.uid, member.gid = owner
            member.mode = mode
            member.type = tarfile.DIRTYPE
            archive.addfile(member)
        member = tarfile.TarInfo(name)
        member.uid, member.gid = owner
        member.mode = SENTINEL_MODE
        member.size = len(raw)
        archive.addfile(member, io.BytesIO(raw))
    require(canonical.getvalue() == body, "Package is not in canonical USTAR form")
    return raw


def observed_names(fd: int, mount: Mount, expected: set[str]) -> None:
    remaining = expected.copy()
    with readable(fd, mount, directory=True) as actual, os.scandir(actual) as entries:
        for entry in entries:
            require(entry.name in remaining, "Unexpected installed fixture entry")
            remaining.remove(entry.name)
    require(not remaining, "Missing installed fixture entry")


def installed_inode(export_dir: Path, package: Package) -> int:
    """Return a NAS-local inode after matching the whole closed installation."""
    with ExitStack() as stack:
        mounts = Mounts()
        mount = mounts.local(export_dir)
        root = export_dir / package.child
        mounts.require_no_submounts(root)
        export = open_directory(stack, mounts, export_dir)
        return InstalledTree(stack, mount, package).verify(export, export_dir)


class InstalledTree:
    def __init__(self, stack: ExitStack, mount: Mount, package: Package) -> None:
        self.stack = stack
        self.mount = mount
        self.package = package
        self.captured: list[tuple[int, str, int, tuple[int, ...], bool]] = []
        self.inodes: set[int] = set()

    def entry(self, parent: int, name: str, mode: int, *, directory: bool) -> int:
        fd = pinned(self.stack, name, self.mount, parent, directory=directory)
        info = os.fstat(fd)
        expected_type = stat.S_IFDIR if directory else stat.S_IFREG
        require(
            info.st_mode == expected_type | mode
            and (info.st_uid, info.st_gid) == (self.package.uid, self.package.gid)
            and info.st_ino > 0
            and info.st_ino not in self.inodes,
            "Unexpected installed fixture type, mode, owner or inode alias",
        )
        self.inodes.add(info.st_ino)
        self.captured.append((parent, name, fd, stamp(info), directory))
        return fd

    def verify(self, export: int, export_dir: Path) -> int:
        root = self.entry(export, self.package.child, ROOT_MODE, directory=True)
        directories = {Path(): root}
        children: dict[Path, set[str]] = {Path(): {SENTINEL}}
        for name, mode in DIRECTORIES.items():
            path = Path(name)
            children[path.parent].add(path.name)
            directories[path] = self.entry(
                directories[path.parent], path.name, mode, directory=True
            )
            children[path] = set()
        for path, fd in directories.items():
            observed_names(fd, self.mount, children[path])
        sentinel = self.entry(root, SENTINEL, SENTINEL_MODE, directory=False)
        require(
            read_regular(sentinel, self.mount, SENTINEL_LIMIT) == self.package.sentinel,
            "Installed sentinel differs from the package",
        )
        self.recheck(export, export_dir)
        return os.fstat(root).st_ino

    def recheck(self, export: int, export_dir: Path) -> None:
        current = Mounts()
        current.require_no_submounts(export_dir / self.package.child)
        require(current.local(export_dir) == self.mount, "Export mount changed during verification")
        with ExitStack() as stack:
            same_export = open_directory(stack, current, export_dir)
            require(stamp(os.fstat(same_export)) == stamp(os.fstat(export)), "Export name changed")
        for parent, name, fd, original, directory in self.captured:
            with ExitStack() as stack:
                named = pinned(stack, name, self.mount, parent, directory=directory)
                require(
                    stamp(os.fstat(named)) == stamp(os.fstat(fd)) == original,
                    "Installed fixture changed during verification",
                )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-dir", required=True, help=f"NAS-local path {EXPORT_DIR}")
    parser.add_argument("--package", required=True, help="absolute path to the original local tar")
    parser.add_argument(
        "--package-receipt", required=True, help="local receipt from the trusted issuer"
    )
    arguments = parser.parse_args()
    try:
        export_dir = path_argument(arguments.export_dir)
        require(export_dir == EXPORT_DIR, "Only the approved NAS export directory is permitted")
        path = path_argument(arguments.package)
        raw_receipt = read_local_input(path_argument(arguments.package_receipt), RECEIPT_LIMIT)
        package = verify_package(path.name, read_local_input(path, PACKAGE_LIMIT), raw_receipt)
        inode = installed_inode(export_dir, package)
    except (OSError, ValueError, tarfile.TarError) as exc:
        print(f"Fixture verification refused: {exc}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "schema_version": 1,
                "kind": "operator-portable-fixture-installation",
                "package": package.receipt,
                "root_inode": str(inode),
                "source": f"{SERVER}:{export_dir}/{package.child}",
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
