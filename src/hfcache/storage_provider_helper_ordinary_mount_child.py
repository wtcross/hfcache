"""Child-side preparation and return writer for an ordinary mount (ADR180).

The captured entry must prove source, registered context, target,
original donor and cohort before constructing this owner. It separately owns
the one-use grant and actual invocation. This module has no entry, gate read,
mount invocation, unmount role or stopped assertion.
"""

from __future__ import annotations

import fcntl
import os
import stat
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap
from hfcache.storage_provider_helper_effect_result import (
    OrdinaryMountReturnScope,
    encode_ordinary_mount_return,
)
from hfcache.storage_provider_helper_filter import restrict_helper
from hfcache.storage_provider_helper_stage import _drop, _fd_inventory, _no_shared_writes
from hfcache.storage_provider_nfs4_arguments import NFS4_PROFILE, build_nfs4_mount_arguments
from hfcache.storage_provider_nfs4_syscall import (
    Nfs4BackendBinding,
    PreparedNfs4Syscalls,
    RawNfs4Result,
    _mount_data,
)
from hfcache.storage_provider_protocol import ProviderMessage

_MAX_FD = 1048575
_MIN_FD = 3
_MAX_INHERITED = 48
_TARGET_OPEN = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW


class OrdinaryMountChildError(ValueError):
    """Fixed private refusal for preparation and result-channel ownership."""

    def __init__(self) -> None:
        super().__init__("provider-ordinary-mount-child-unverified")


def _need(value: object) -> None:
    if not value:
        raise OrdinaryMountChildError


def _require_isolated_root() -> None:
    _need(os.getresuid() == (0, 0, 0))
    _need(sys.flags.isolated == 1 and sys.flags.no_site == 1 and sys.dont_write_bytecode)


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid, info.st_nlink


def _pin_identity(fd: int) -> tuple[int, ...]:
    info = os.fstat(fd)
    _need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    _need(fcntl.fcntl(fd, fcntl.F_GETFD) == 0)
    _need(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDWR)
    return _identity(info)


def _writer_identity(fd: int) -> tuple[int, ...]:
    info = os.fstat(fd)
    _need(stat.S_ISFIFO(info.st_mode) and info.st_uid == os.getuid())
    _need(fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_WRONLY)
    return _identity(info)


@dataclass(frozen=True, slots=True)
class OrdinaryMountChildDescriptors:
    """Exact role numbers from the separate verified launch descriptor set."""

    target: int
    pin: int
    ready_writer: int
    result_writer: int
    inherited: frozenset[int]

    def __post_init__(self) -> None:
        slots = (self.target, self.pin, self.ready_writer, self.result_writer)
        _need(all(type(fd) is int and _MIN_FD <= fd <= _MAX_FD for fd in slots))
        _need(len(set(slots)) == len(slots))
        _need(type(self.inherited) is frozenset and len(self.inherited) <= _MAX_INHERITED)
        _need(all(type(fd) is int and 0 <= fd <= _MAX_FD for fd in self.inherited))
        _need({0, 1, 2, *slots} <= self.inherited)


class _PreparedOrdinaryMountChild:
    """Prepare the fixed ABI, install mount-only TSYNC and report a raw claim."""

    def __init__(  # noqa: PLR0913 - fixed values from distinct verified launch roles
        self,
        bootstrap: ProtectedProviderBootstrap,
        message: ProviderMessage,
        scope: OrdinaryMountReturnScope,
        descriptors: OrdinaryMountChildDescriptors,
        *,
        approved_ipv4: str,
        libc_sha256: str,
    ) -> None:
        _require_isolated_root()
        _need(type(bootstrap) is ProtectedProviderBootstrap and type(message) is ProviderMessage)
        _need(
            type(scope) is OrdinaryMountReturnScope
            and scope.request_digest == message.request_digest
        )
        _need(type(descriptors) is OrdinaryMountChildDescriptors)
        self._descriptors = descriptors
        self._scope = scope
        self._pid, self._tid = os.getpid(), threading.get_native_id()
        self._restrict_attempted = self._restricted = self._return_attempted = False
        self._result_fd = descriptors.result_writer
        self._pin = _pin_identity(descriptors.pin)
        self._writers = tuple(
            _writer_identity(fd) for fd in (descriptors.ready_writer, descriptors.result_writer)
        )
        _need(self._writers[0][:2] != self._writers[1][:2])
        os.set_blocking(descriptors.result_writer, False)
        operation = bootstrap.authorize(message)
        args = build_nfs4_mount_arguments(operation, approved_ipv4, profile=NFS4_PROFILE)
        _need(args.action == "realize" and args.purpose == "archive")
        _need(str(Path(f"/proc/self/fd/{descriptors.target}").readlink()).encode() == args.target)
        _need(fcntl.fcntl(descriptors.target, fcntl.F_GETFL) == _TARGET_OPEN)
        target_before = _identity(os.fstat(descriptors.target))
        request = message.request
        if request is None or operation.export is None:
            raise OrdinaryMountChildError
        binding = Nfs4BackendBinding(
            request.server, operation.export, args.prepared_ipv4, args.requested_options
        )
        _need(_mount_data(binding) == (args.source, args.data))
        self._backend = PreparedNfs4Syscalls(libc_sha256)
        try:
            self._backend.prepare_mount(binding, target_descriptor=descriptors.target)
            _need(_identity(os.fstat(descriptors.target)) == target_before)
        except BaseException:
            self._backend.close()  # Only its own pre-effect FDs. Preserve the inherited pin.
            raise

    def _require_process(self) -> None:
        _need((os.getpid(), threading.get_native_id()) == (self._pid, self._tid))

    def _require_pin(self) -> None:
        _need(_pin_identity(self._descriptors.pin) == self._pin)

    def _restrict(self) -> None:
        self._require_process()
        _need(not self._restrict_attempted)
        self._restrict_attempted = True
        descriptors = self._descriptors
        self._require_pin()
        writers = descriptors.ready_writer, descriptors.result_writer
        _need(tuple(_writer_identity(fd) for fd in writers) == self._writers)
        owned = self._backend.retained_descriptors
        _need(len(set(owned)) == len(owned) and not descriptors.inherited.intersection(owned))
        _fd_inventory(set(descriptors.inherited) | set(owned))
        _no_shared_writes()
        _drop()
        restrict_helper(pin_fd=descriptors.pin, output_fds=tuple(sorted(writers)), effect="mount")
        self._require_pin()
        self._restricted = True

    def _write_return(self, result: RawNfs4Result) -> None:
        """Write once; independent execution and mounted evidence stay with the caller."""
        self._require_process()
        _need(self._restricted and not self._return_attempted)
        self._require_pin()
        fd = self._result_fd
        _need(_writer_identity(fd) == self._writers[1])
        _need(not os.get_blocking(fd))
        body = encode_ordinary_mount_return(self._scope, result)
        self._return_attempted = True
        _need(os.write(fd, body) == len(body))
        self._result_fd = -1  # Never retry the numeric slot after an ambiguous close.
        os.close(fd)
        self._require_pin()
