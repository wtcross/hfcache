"""Protected recovery source custody only (INV026, ADR180/181).

Python3.12 stdlib. This owner captures approved source bytes; it never compiles,
imports or launches them. A profile hash, source loan and fixed interpreter/libc
data confer no installed-artifact, program, filter, process, target or effect grant.
"""

# The error retains its exact concrete local owner, never an authority protocol.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from hfcache.storage_provider_bootstrap import _bounded, _local, _stamp
from hfcache.storage_provider_fixture_plan import (
    MAX_FIXTURE_PLAN_BYTES,
    decode_operator_fixture_plan,
)
from hfcache.storage_provider_fixture_recovery import (
    MAX_RECOVERY_APPROVAL_BYTES,
    ProtectedFixtureRecoveryApproval,
)
from hfcache.storage_provider_program import ProviderProgramSource, _ProgramFile

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

MAX_RECOVERY_PROGRAM_BYTES = 16 * 1024
MAX_RECOVERY_SOURCE_BYTES = 2 * 1024 * 1024
MAX_RECOVERY_TOTAL_BYTES = 8 * 1024 * 1024
FIXED_RECOVERY_INTERPRETER = "/usr/bin/python3.12"
FIXED_RECOVERY_LIBC = "/usr/lib64/libc.so.6"
RECOVERY_BACKEND_PROFILE = "linux-nfs4.2-tcp-sys-v1"
# This order satisfies the fixed helpers' Python3.12 import dependencies.
RECOVERY_HELPERS = (
    "authority_guard",
    "storage_mounts",
    "storage_provider_protocol",
    "storage_provider_bootstrap",
    "storage_provider_cgroup",
    "storage_provider_helper_cgroup",
    "storage_provider_helper_filter",
    "storage_provider_nfs4_arguments",
    "storage_provider_nfs4_syscall",
    "storage_provider_fixture_plan",
    "storage_provider_journal",
    "storage_provider_fixture_journal",
    "storage_provider_fixture_outcome",
    "storage_provider_helper_stage",
    "storage_provider_fixture_recovery_filter",
)
_FIELDS = frozenset(
    {"schema_version", "kind", "backend_profile", "libc_sha256", "stage_sha256", "helpers"}
)
_READONLY_MODES = frozenset({0o400, 0o440})
_CUSTODY_PARENT = Path("/var/tmp")  # noqa: S108 - fixed ADR181 protected/sticky ancestry


class FixtureRecoveryProgramError(ValueError):
    """Fixed nonsecret refusal, without protected paths, bodies or native errors."""

    def __init__(self) -> None:
        super().__init__("operator-fixture-recovery-program-unverified")


def _need(value: object) -> None:
    if not value:
        raise FixtureRecoveryProgramError


def _digest(value: object) -> str:
    _need(type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None)
    return cast("str", value)


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for name, value in pairs:
        _need(name not in result)
        result[name] = value
    return result


@dataclass(frozen=True, slots=True)
class RecoveryProgramDigest:
    """Inert fixed helper name and approved digest; no selectable path."""

    name: str
    sha256: str


@dataclass(frozen=True, slots=True)
class RecoveryProgramApproval:
    backend_profile: str
    libc_sha256: str
    stage_sha256: str
    helpers: tuple[RecoveryProgramDigest, ...]


def decode_recovery_program(raw: bytes) -> RecoveryProgramApproval:
    """Closed configuration1 data only; no path, interpreter or identity input."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_RECOVERY_PROGRAM_BYTES)
        row = json.loads(raw, object_pairs_hook=_unique)
        _need(type(row) is dict and set(row) == _FIELDS)
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["kind"] == "operator-fixture-recovery-program")
        _need(row["backend_profile"] == RECOVERY_BACKEND_PROFILE)
        helpers = row["helpers"]
        _need(type(helpers) is dict and set(helpers) == set(RECOVERY_HELPERS))
        return RecoveryProgramApproval(
            RECOVERY_BACKEND_PROFILE,
            _digest(row["libc_sha256"]),
            _digest(row["stage_sha256"]),
            tuple(RecoveryProgramDigest(name, _digest(helpers[name])) for name in RECOVERY_HELPERS),
        )
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise FixtureRecoveryProgramError from None


@dataclass(frozen=True, slots=True)
class RecoveryProgramSources:
    """Actual readonly source FDs valid only inside the owner's loan context.

    Libc path/hash and interpreter are inert fixed approval data; they do not
    claim the OS dependency closure is qualified. Finish this loan before effects.
    """

    approval_fd: int
    approval_sha256: str
    approval_body: bytes
    approval_identity: tuple[int, ...]
    approval_ancestry: tuple[tuple[int, ...], ...]
    plan_fd: int
    plan_sha256: str
    configuration_fd: int
    configuration_sha256: str
    stage_fd: int
    stage_sha256: str
    helpers: tuple[ProviderProgramSource, ...]
    interpreter: str
    libc_path: str
    libc_sha256: str
    _owner: ProtectedFixtureRecoveryProgram
    _key: object

    def validate(self, owner: ProtectedFixtureRecoveryProgram) -> None:
        # The public data fields alone are never sufficient source custody.
        _need(type(owner) is ProtectedFixtureRecoveryProgram and owner is self._owner)
        owner._owner()  # PID before any inherited lock.
        with owner._mutex:
            _need(owner._active_loan is self and self._key is owner._loan_key)
            _need(owner._borrowed)
            owner._scope()
            descriptors = (
                self.approval_fd,
                self.plan_fd,
                self.configuration_fd,
                self.stage_fd,
                *(source.descriptor for source in self.helpers),
            )
            _need(len(descriptors) == len(owner._files()))
            for descriptor, expected in zip(descriptors, owner._files(), strict=True):
                _need(descriptor in owner._owned and descriptor not in owner._uncertain_descriptors)
                info = owner._inspect_owned(descriptor)
                owner._observe(descriptor, _need, _stamp(info) == expected.file.identity)
                flags = owner._observe(descriptor, fcntl.fcntl, descriptor, fcntl.F_GETFL)
                owner._observe(descriptor, _need, type(flags) is int)
                owner._observe(descriptor, _need, cast("int", flags) & os.O_ACCMODE == os.O_RDONLY)


@dataclass(frozen=True, slots=True)
class _RecoveryProgramFile:
    file: _ProgramFile
    ancestry: tuple[tuple[int, ...], ...]


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid


def _root_directory(info: os.stat_result, path: Path) -> None:
    _need(stat.S_ISDIR(info.st_mode) and info.st_uid == 0)
    _need(
        not info.st_mode & 0o022 or (path == _CUSTODY_PARENT and bool(info.st_mode & stat.S_ISVTX))
    )


def _root_readonly(info: os.stat_result, maximum: int) -> None:
    _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1)
    _need(stat.S_IMODE(info.st_mode) in _READONLY_MODES and 0 < info.st_size <= maximum)


class FixtureRecoveryProgramCustodyError(FixtureRecoveryProgramError):
    """The actual failed local owner is retained; this exception grants nothing."""

    def __init__(self, owner: ProtectedFixtureRecoveryProgram, *, _key: object) -> None:
        _need(type(owner) is ProtectedFixtureRecoveryProgram and _key is owner._token)
        self._owner = owner
        super().__init__()

    @property
    def owner(self) -> ProtectedFixtureRecoveryProgram:
        return self._owner


class ProtectedFixtureRecoveryProgram:
    """One original Root process's recovery-approval-bound source custody only."""

    def __init__(  # noqa: PLR0915 - one finite approval/source capture transaction
        self, approval: ProtectedFixtureRecoveryApproval
    ) -> None:
        _need(type(approval) is ProtectedFixtureRecoveryApproval and os.getresuid() == (0, 0, 0))
        approval.validate()
        self._recovery = approval
        self._binding = self._approval_binding()
        self._plan_path, self._plan_digest = approval.old_plan_path, approval.old_plan_digest
        self._pid, self._mutex, self._token = os.getpid(), threading.RLock(), object()
        self._failed = self._closed = self._borrowed = False
        self._owned: dict[int, tuple[int, ...] | None] = {}
        self._uncertain_descriptors: tuple[int, ...] = ()
        self._approval: RecoveryProgramApproval | None = None
        self._approval_file: _RecoveryProgramFile | None = None
        self._plan_file: _RecoveryProgramFile | None = None
        self._configuration: _RecoveryProgramFile | None = None
        self._sources: tuple[_RecoveryProgramFile, ...] = ()
        self._digest = ""
        self._active_loan: RecoveryProgramSources | None = None
        self._loan_key = object()
        try:
            self._scope()
            approval_file, descriptor = self._capture(approval.path, MAX_RECOVERY_APPROVAL_BYTES)
            self._retire([descriptor])
            _need(approval.path == approval.program_path.parent / "approval.json")
            _need(
                approval_file.file.body == approval.body
                and hashlib.sha256(approval_file.file.body).hexdigest() == approval.digest
                and approval_file.file.identity == approval.file_identity
                and (*approval_file.ancestry, approval_file.file.identity[:5]) == approval.ancestry
            )
            self._approval_file = approval_file
            plan_file, descriptor = self._capture(self._plan_path, MAX_FIXTURE_PLAN_BYTES)
            self._retire([descriptor])
            _need(hashlib.sha256(plan_file.file.body).hexdigest() == self._plan_digest)
            old = decode_operator_fixture_plan(plan_file.file.body)
            _need(
                old.plan_id == approval.data.plan_id
                and json.loads(plan_file.file.body)["schema_version"] == 1
            )
            self._limit = min(MAX_RECOVERY_TOTAL_BYTES, old.limits.max_custody_bytes)
            self._plan_file = plan_file
            total = len(approval_file.file.body) + len(plan_file.file.body)
            remaining = self._limit - total
            _need(remaining > 0)
            configuration, descriptor = self._capture(
                approval.program_path, min(MAX_RECOVERY_PROGRAM_BYTES, remaining)
            )
            self._retire([descriptor])
            self._configuration = configuration
            self._digest = hashlib.sha256(configuration.file.body).hexdigest()
            _need(self._digest == approval.program_digest == approval.data.program_sha256)
            self._approval = decode_recovery_program(configuration.file.body)
            _need(self.approval.libc_sha256 == approval.data.libc_sha256)
            recorded = []
            total += len(configuration.file.body)
            for name, expected in (
                ("recovery-stage", self.approval.stage_sha256),
                *((item.name, item.sha256) for item in self.approval.helpers),
            ):
                remaining = self._limit - total
                _need(remaining > 0)
                item, descriptor = self._capture(
                    approval.program_path.parent / "sources" / (name + ".py"),
                    min(MAX_RECOVERY_SOURCE_BYTES, remaining),
                )
                self._retire([descriptor])
                total += len(item.file.body)
                _need(total <= self._limit)
                _need(hashlib.sha256(item.file.body).hexdigest() == expected)
                recorded.append(item)
            self._sources = tuple(recorded)
            _need(
                len(
                    {
                        item.file.identity[:2]
                        for item in (approval_file, plan_file, configuration, *recorded)
                    }
                )
                == len(recorded) + 3
            )
            self.validate()
        except BaseException:  # noqa: BLE001 - retain exact partial native source owner
            self._poison()

    @property
    def recovery(self) -> ProtectedFixtureRecoveryApproval:
        return self._recovery

    def _approval_binding(self) -> tuple[object, ...]:
        current = self._recovery
        return (
            current.body,
            current.digest,
            current.directory,
            current.path,
            current.file_identity,
            current.ancestry,
            current.data,
            current.old_plan_path,
            current.old_plan_digest,
            current.program_path,
            current.program_digest,
        )

    @property
    def approval(self) -> RecoveryProgramApproval:
        _need(self._approval is not None)
        return cast("RecoveryProgramApproval", self._approval)

    @property
    def digest(self) -> str:
        return self._digest

    def _owner(self) -> None:
        # Refuse forks before any inherited mutex, plan check or fresh FD.
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))

    def _scope(self) -> None:
        self._owner()
        _need(not self._failed and not self._closed and not self._uncertain_descriptors)
        _need(all(identity is not None for identity in self._owned.values()))
        _need(self._approval_binding() == self._binding)
        self.recovery.validate()
        _need(self._approval_binding() == self._binding)

    def _register(self, descriptor: int) -> int:
        _need(descriptor >= 0 and descriptor not in self._owned)
        self._owned[descriptor] = None  # Actual open is owned before any metadata check can fail.
        try:
            self._owned[descriptor] = _identity(os.fstat(descriptor))
        except BaseException:  # noqa: BLE001 - preserve the unqualified actual allocation
            self._failed = True
            raise FixtureRecoveryProgramCustodyError(self, _key=self._token) from None
        return descriptor

    def _retire(self, descriptors: list[int]) -> None:
        """Remove before once-close, drain finite known FDs, never repair unknowns."""
        _need(os.getpid() == self._pid and len(descriptors) == len(set(descriptors)))
        failed = False
        while descriptors:
            descriptor = descriptors.pop()
            _need(descriptor in self._owned and descriptor not in self._uncertain_descriptors)
            expected = self._owned.pop(descriptor)
            if expected is None:
                self._failed = failed = True
                self._uncertain_descriptors += (descriptor,)
                continue  # Initial identity failed: even a numeric close is unqualified.
            try:
                _need(_identity(os.fstat(descriptor)) == expected)
                os.close(descriptor)
            except BaseException:  # noqa: BLE001 - drain remaining known candidates once
                self._failed = failed = True
                self._uncertain_descriptors += (descriptor,)
        if failed:
            raise FixtureRecoveryProgramCustodyError(self, _key=self._token)

    def _poison(self) -> None:
        self._failed = True
        try:
            self._retire(list(self._owned))
        finally:
            raise FixtureRecoveryProgramCustodyError(self, _key=self._token) from None

    def _observe[T](
        self, descriptor: int, operation: Callable[..., T], *args: object, **kwargs: object
    ) -> T:
        """Quarantine the operated slot before any error cleanup can retry it.

        A later same-inode OFD replacement cannot be distinguished by another
        fstat. Once an actual read/metadata/flag/seek operation is uncertain,
        never use that subsequent metadata as numeric close permission.
        """
        self._owner()  # PID before any inherited lock or descriptor operation.
        _need(not self._failed and not self._closed)
        _need(descriptor in self._owned and self._owned[descriptor] is not None)
        _need(descriptor not in self._uncertain_descriptors)
        try:
            return operation(*args, **kwargs)
        except BaseException:  # noqa: BLE001 - operated FD uncertainty precedes finite sibling drain
            self._owned.pop(descriptor)
            self._uncertain_descriptors += (descriptor,)
            self._failed = True
            raise FixtureRecoveryProgramCustodyError(self, _key=self._token) from None

    def _inspect_owned(self, descriptor: int) -> os.stat_result:
        info = self._observe(descriptor, os.fstat, descriptor)
        self._observe(descriptor, _need, _identity(info) == self._owned[descriptor])
        return info

    def _walk(self, path: Path) -> tuple[int, tuple[tuple[int, ...], ...]]:
        self._scope()
        _local(path)
        descriptor = self._register(os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC))
        ancestry = []
        current = Path("/")
        for component in (None, *path.parts[1:]):
            if component is not None:
                current /= component
                child = self._register(
                    self._observe(
                        descriptor,
                        os.open,
                        component,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                        dir_fd=descriptor,
                    )
                )
                previous, descriptor = descriptor, child
                self._retire([previous])
            info = self._inspect_owned(descriptor)
            self._observe(descriptor, _root_directory, info, current)
            ancestry.append(_identity(info))
        return descriptor, tuple(ancestry)

    def _capture(self, path: Path, maximum: int) -> tuple[_RecoveryProgramFile, int]:
        self._scope()
        _local(path)
        parent, ancestry = self._walk(path.parent)
        descriptor = self._register(
            self._observe(
                parent,
                os.open,
                path.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                dir_fd=parent,
            )
        )
        before = self._inspect_owned(descriptor)
        self._observe(descriptor, _root_readonly, before, maximum)
        body = self._observe(descriptor, _bounded, descriptor, maximum)
        self._observe(descriptor, _need, len(body) == before.st_size)
        after = self._inspect_owned(descriptor)
        named = self._observe(parent, os.stat, path.name, dir_fd=parent, follow_symlinks=False)
        self._observe(
            descriptor,
            _need,
            _stamp(before) == _stamp(after) == _stamp(named),
        )
        flags = self._observe(descriptor, fcntl.fcntl, descriptor, fcntl.F_GETFL)
        self._observe(descriptor, _need, type(flags) is int)
        self._observe(descriptor, _need, cast("int", flags) & os.O_ACCMODE == os.O_RDONLY)
        self._observe(descriptor, os.lseek, descriptor, 0, os.SEEK_SET)
        captured = _RecoveryProgramFile(_ProgramFile(path, _stamp(before), body), ancestry)
        self._retire([parent])
        return captured, descriptor

    def _maximum(self, expected: _RecoveryProgramFile) -> int:
        if expected is self._approval_file:
            return MAX_RECOVERY_APPROVAL_BYTES
        if expected is self._plan_file:
            return MAX_FIXTURE_PLAN_BYTES
        if expected is self._configuration:
            return MAX_RECOVERY_PROGRAM_BYTES
        return MAX_RECOVERY_SOURCE_BYTES

    def _files(self) -> tuple[_RecoveryProgramFile, ...]:
        _need(
            self._approval_file is not None
            and self._plan_file is not None
            and self._configuration is not None
        )
        return (
            cast("_RecoveryProgramFile", self._approval_file),
            cast("_RecoveryProgramFile", self._plan_file),
            cast("_RecoveryProgramFile", self._configuration),
            *self._sources,
        )

    def validate(self) -> None:
        self._owner()
        with self._mutex:
            try:
                self._scope()
                _need(self._configuration is not None)
                for expected in self._files():
                    current, descriptor = self._capture(expected.file.path, self._maximum(expected))
                    self._retire([descriptor])
                    _need(current == expected)
                self._scope()
            except BaseException:  # noqa: BLE001 - retain failed actual owner and known custody
                self._poison()

    @contextmanager
    def borrow_sources(self) -> Generator[RecoveryProgramSources]:
        self._owner()
        with self._mutex:
            _need(not self._borrowed)  # Refusal must not own or retire an outer loan.
            descriptors: list[int] = []
            try:
                self._scope()
                _need(self._configuration is not None)
                self._borrowed = True
                for expected in self._files():
                    current, descriptor = self._capture(expected.file.path, self._maximum(expected))
                    descriptors.append(descriptor)
                    _need(current == expected)
                self.validate()
                approval = self.approval
                self._loan_key = object()
                approval_file = cast("_RecoveryProgramFile", self._approval_file)
                loan = RecoveryProgramSources(
                    descriptors[0],
                    self.recovery.digest,
                    approval_file.file.body,
                    approval_file.file.identity,
                    self.recovery.ancestry,
                    descriptors[1],
                    self._plan_digest,
                    descriptors[2],
                    self.digest,
                    descriptors[3],
                    approval.stage_sha256,
                    tuple(
                        ProviderProgramSource(item.name, descriptor, item.sha256)
                        for item, descriptor in zip(approval.helpers, descriptors[4:], strict=True)
                    ),
                    FIXED_RECOVERY_INTERPRETER,
                    FIXED_RECOVERY_LIBC,
                    approval.libc_sha256,
                    self,
                    self._loan_key,
                )
                self._active_loan = loan
                loan.validate(self)
                yield loan
                loan.validate(self)
                self.validate()
            except BaseException:  # noqa: BLE001 - retain failed actual owner and known custody
                self._poison()
            finally:
                self._active_loan = None
                self._borrowed = False
                remaining = [descriptor for descriptor in descriptors if descriptor in self._owned]
                self._retire(remaining)

    def close(self) -> None:
        """Close known readonly source custody only, never a lease or effect."""
        self._owner()
        with self._mutex:
            _need(not self._borrowed)
            self._closed = True
            self._retire(list(self._owned))
            if self._uncertain_descriptors:
                raise FixtureRecoveryProgramCustodyError(self, _key=self._token)
