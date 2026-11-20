"""Unprivileged one-shot ADR181 child creation under inherited control custody."""

from __future__ import annotations

import errno
import fcntl
import os
import re
import stat
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.storage_mounts import parse_mountinfo, verify_nfs_mount
from hfcache.storage_provider_child_guard import (
    _MIN_INHERITED_FD,
    _capture_manifest,
    _child,
    _DonorIdentity,
    _fdinfo,
    _local_fd,
    _namespace,
    _parent,
    _read,
    _status,
)
from hfcache.storage_provider_fixture_archive_phase import _need
from hfcache.storage_provider_fixture_creator import (
    _EXPORT_PROBE_MODE,
    _HEADER,
    MAX_CREATOR_INPUT_BYTES,
    _creator_frame,
    _decode_creator_input,
    _export_probe_body,
)
from hfcache.storage_provider_fixture_plan import _paths
from hfcache.storage_provider_identity import _filesystem_id, _mountinfo, _open_root
from hfcache.storage_provider_initialize import _create_empty_child

if TYPE_CHECKING:
    from collections.abc import Callable

    from hfcache.storage_mounts import NfsMountProof
    from hfcache.storage_provider_fixture_creator import _CreatorScope


_ATTEMPTED = False
_NS = ("pid", "mnt", "cgroup")
_FLOCK = re.compile(
    rb"^lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+WRITE\s+([1-9][0-9]*)\s+"
    rb"([0-9a-fA-F]+):([0-9a-fA-F]+):([1-9][0-9]*)\s+0\s+EOF$",
    re.MULTILINE,
)


def _process(scope: _CreatorScope, donor_pidfd: int) -> None:
    pid_namespace = _namespace("self")
    approval, record = scope.approval, scope.admission
    _need(approval.service_uid > 0 and approval.service_gid > 0)
    held = scope.lease_identity
    donor = _DonorIdentity(
        record.process_id,
        record.process_start,
        approval.boot_id,
        pid_namespace,
        (approval.service_uid, approval.service_gid),
        _paths(approval)[2],
        (held[0], held[1], held[3], held[4]),
        (0, 0, 0, 0, 0),
    )
    _parent(donor, donor_pidfd)
    _child(donor)
    status = _status("thread-self")
    _need(status["Seccomp"] == ["2"] and status["Threads"] == ["1"])
    _need(_read(Path("/proc/thread-self/cgroup")) == f"0::{scope.cgroup}\n".encode())
    for who in ("self", "thread-self"):
        _need(
            tuple(Path(f"/proc/{who}/ns/{name}").stat().st_ino for name in _NS)
            == scope.namespace_inodes
        )


def _directory_identity(info: os.stat_result, mount_id: int) -> tuple[int, ...]:
    _need(stat.S_ISDIR(info.st_mode))
    return (*_stat_identity(info), mount_id)


def _pin(scope: _CreatorScope, descriptor: int) -> None:
    _local_fd(descriptor)
    info = os.fstat(descriptor)
    _need((*_stat_identity(info), info.st_nlink) == scope.lease_identity)
    _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR)
    rows = _FLOCK.findall(_fdinfo(descriptor))
    _need(len(rows) == 1)
    pid, major, minor, inode = rows[0]
    _need(
        (int(pid), int(major, 16), int(minor, 16), int(inode))
        == (scope.admission.process_id, os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)
    )


def _stat_identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid


def _views(scope: _CreatorScope) -> tuple[NfsMountProof, NfsMountProof]:
    proofs = []
    for who in ("1", "self"):
        mounts = parse_mountinfo(_mountinfo(Path(f"/proc/{who}/mountinfo")))
        proof = verify_nfs_mount(mounts, scope.binding, str(scope.target))
        # The captured value was checked against the exact approved source,
        # root, options and prepared IPv4. Equality includes mount/parent IDs.
        _need(proof.mount == scope.mount)
        proofs.append(proof)
    return proofs[0], proofs[1]


def _directory(scope: _CreatorScope, descriptor: int) -> tuple[int, ...]:
    raw = _fdinfo(descriptor)
    ids = tuple(re.findall(rb"^mnt_id:\s*([1-9][0-9]{0,19})$", raw, re.MULTILINE))
    inodes = tuple(re.findall(rb"^ino:\s*([1-9][0-9]{0,19})$", raw, re.MULTILINE))
    _need(len(ids) == len(inodes) == 1)
    mount_id = int(ids[0])
    _need(mount_id == scope.capture.mount_id)
    info = os.fstat(descriptor)
    _need(info.st_ino == int(inodes[0]))
    _need((os.major(info.st_dev), os.minor(info.st_dev)) == scope.mount.device)
    return _directory_identity(info, mount_id)


def _held_root(scope: _CreatorScope, descriptor: int) -> None:
    _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) == os.O_PATH | os.O_DIRECTORY)
    _need(_directory(scope, descriptor)[1] == scope.capture.inode)


def _named_child(scope: _CreatorScope, root: int, observed: os.stat_result) -> tuple[int, ...]:
    descriptor = os.open(
        scope.admission.child_name,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
        dir_fd=root,
    )
    try:
        actual = _directory(scope, descriptor)
        _need(actual == _directory_identity(observed, scope.capture.mount_id))
        return actual
    finally:
        os.close(descriptor)


def _absent(root: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=root, follow_symlinks=False)
    except FileNotFoundError as exc:
        _need(exc.errno == errno.ENOENT)
        return True
    return False


def _probe_export(
    scope: _CreatorScope, root: int, parent: tuple[int, ...], revalidate: Callable[[], None]
) -> bytes:
    name = scope.admission.child_name
    revalidate()
    _need(_absent(root, name))
    # Only errno from this call describes mkdirat. A failed postcheck leaves an unknown effect.
    try:
        os.mkdir(name, mode=_EXPORT_PROBE_MODE, dir_fd=root)
    except OSError as exc:
        if exc.errno is None or exc.errno <= 0:
            raise
        number = exc.errno
        revalidate()
        child = None
        absent = _absent(root, name)
    else:
        number = 0
        revalidate()
        observed = os.stat(name, dir_fd=root, follow_symlinks=False)
        child = _named_child(scope, root, observed)
        absent = False
    revalidate()
    body = _export_probe_body(scope, parent, child, number, absent_after=absent)
    return _HEADER.pack(len(body)) + body


def _sealed_input(descriptor: int) -> tuple[tuple[int, ...], bytes]:
    # Prove this role is local before even a metadata read on a supplied FD.
    _local_fd(descriptor)
    _need(0 < os.fstat(descriptor).st_size <= MAX_CREATOR_INPUT_BYTES)
    return _capture_manifest(descriptor)


def _run_fixture_creator(
    input_fd: int, donor_pidfd: int, lease_pin: int, mounted_root: int
) -> bytes:
    """Called by a protected one-shot launcher carrying the original live roles."""
    global _ATTEMPTED  # noqa: PLW0603 - one operation in the fixed single-thread profile
    fds = (input_fd, donor_pidfd, lease_pin, mounted_root)
    _need(
        all(type(fd) is int and fd >= _MIN_INHERITED_FD for fd in fds) and len(set(fds)) == len(fds)
    )
    _need(not _ATTEMPTED and os.getuid() != 0)
    manifest = _sealed_input(input_fd)
    scope = _decode_creator_input(manifest[1])

    def custody() -> None:
        _need(_sealed_input(input_fd) == manifest)
        _process(scope, donor_pidfd)
        _pin(scope, lease_pin)
        proofs = _views(scope)
        _held_root(scope, mounted_root)
        if (probe := scope.approval.export_probe) is not None:
            _need(_filesystem_id(mounted_root, proofs, legacy=False) == probe.server_fsid)

    custody()
    root = _open_root(scope.target)
    try:
        expected = _directory(scope, root)
        _need(expected[1] == scope.capture.inode)

        def revalidate() -> None:
            custody()
            _need(_directory(scope, root) == expected)
            fresh = _open_root(scope.target)
            try:
                _need(_directory(scope, fresh) == expected)
            finally:
                os.close(fresh)

        _ATTEMPTED = True
        if scope.approval.export_probe is not None:
            return _probe_export(scope, root, expected, revalidate)
        with _create_empty_child(
            root, root, scope.admission.child_name, revalidate, scope.capture.mount_id
        ) as observed:
            child = _named_child(scope, root, observed)
        return _creator_frame(scope, expected, child)
    finally:
        os.close(root)
