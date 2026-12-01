"""Scoped workers' public enrollment projection and protected writer trust input (INV-025)."""

import fcntl
import hashlib
import os
import ssl
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import Field

from hfcache.authority_fencing import _protected_bytes
from hfcache.job_contract import JobModel
from hfcache.job_protocol import JobProtocolError
from hfcache.models import Sha256  # noqa: TC001 - runtime schema
from hfcache.storage_provider_bootstrap import _local

if TYPE_CHECKING:
    from collections.abc import Iterator

PUBLIC_ENROLLMENTS = Path("/etc/hfcache/storage-provider/effect-role-enrollments")
PUBLIC_DIRECTORY_NAME = "effect-role-enrollments"
OWNER_DIRECTORY_NAME = "effect-owner"
SYSTEM_CA = Path("/etc/pki/tls/certs/ca-bundle.crt")
_SYSTEM_PEM = Path("/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem")
_MAX_CA = 4 * 1024 * 1024


class WriterCA(JobModel):
    path: str = Field(min_length=2, max_length=4096)
    pem_path: str = Field(min_length=2, max_length=4096)
    device: int = Field(strict=True, gt=0)
    inode: int = Field(strict=True, gt=0)
    sha256: Sha256


def _capture_ca(path: Path) -> tuple[WriterCA, bytes]:
    if not path.is_absolute() or ".." in path.parts:
        raise JobProtocolError
    pem = path
    if path == SYSTEM_CA:
        for parent in path.parents:
            info = parent.stat(follow_symlinks=False)
            if info.st_uid != 0 or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o022:
                raise JobProtocolError
        linked = path.stat(follow_symlinks=False)
        if linked.st_uid != 0 or not stat.S_ISLNK(linked.st_mode) or path.readlink() != _SYSTEM_PEM:
            raise JobProtocolError
        pem = _SYSTEM_PEM
    _local(pem)
    before = pem.stat(follow_symlinks=False)
    body = _protected_bytes(pem, _MAX_CA)
    after = pem.stat(follow_symlinks=False)
    if (
        not body
        or not os.path.samestat(before, after)
        or not os.path.samestat(after, path.stat())
        or before.st_size != after.st_size
        or before.st_ctime_ns != after.st_ctime_ns
    ):
        raise JobProtocolError
    return WriterCA(
        path=str(path),
        pem_path=str(pem),
        device=after.st_dev,
        inode=after.st_ino,
        sha256=hashlib.sha256(body).hexdigest(),
    ), body


def writer_ca(path: Path) -> WriterCA:
    return _capture_ca(path)[0]


class HeldWriterCA:
    def __init__(self, selected: WriterCA, fd: int) -> None:
        self.selected, self.fd = selected, fd
        self.inode = os.fstat(fd)
        self.path = f"/proc/self/fd/{fd}"
        self.pid = os.getpid()

    def check(self, expected: WriterCA | None) -> None:
        if (
            expected != self.selected
            or self.pid != os.getpid()
            or os.environ.get("SSL_CERT_FILE") != self.path
            or not os.path.samestat(os.fstat(self.fd), self.inode)
            or fcntl.fcntl(self.fd, _GET_SEALS) != _SEALS
            or writer_ca(Path(self.selected.path)) != expected
        ):
            raise JobProtocolError


# Linux UAPI. The selected Python build need not export the optional seal names.
_ADD_SEALS = 1033
_GET_SEALS = 1034
_SEALS = 0x000F  # F_SEAL_SEAL, SHRINK, GROW and WRITE


@contextmanager
def hold_writer_ca(selected: WriterCA | None) -> Iterator[HeldWriterCA]:
    if selected is None or os.environ.get("SSL_CERT_FILE") != selected.path:
        raise JobProtocolError
    observed, body = _capture_ca(Path(selected.path))
    if observed != selected:
        raise JobProtocolError
    fd = os.memfd_create("hfcache-scoped-writer-ca", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        with os.fdopen(fd, "wb", closefd=False) as out:
            out.write(body)
        fcntl.fcntl(fd, _ADD_SEALS, _SEALS)
        trust = HeldWriterCA(selected, fd)
        # Prove the original slot's Landlock/SSL ABI can reopen these immutable bytes.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cafile=trust.path)
        os.environ["SSL_CERT_FILE"] = trust.path
        try:
            trust.check(selected)
            yield trust
        finally:
            os.environ["SSL_CERT_FILE"] = selected.path
    finally:
        os.close(fd)
