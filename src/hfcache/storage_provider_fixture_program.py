"""Protected operator-fixture source custody only (INV026, ADR180/181).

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
    ProtectedOperatorFixturePlan,
)
from hfcache.storage_provider_program import ProviderProgramSource, _ProgramFile

if TYPE_CHECKING:
    from collections.abc import Generator

MAX_FIXTURE_PROGRAM_BYTES = 16 * 1024
MAX_FIXTURE_SOURCE_BYTES = 2 * 1024 * 1024
MAX_FIXTURE_TOTAL_BYTES = 8 * 1024 * 1024
FIXED_FIXTURE_INTERPRETER = "/usr/bin/python3.12"
FIXED_FIXTURE_LIBC = "/usr/lib64/libc.so.6"
FIXTURE_BACKEND_PROFILE = "linux-nfs4.2-tcp-sys-v1"
# This order satisfies the fixed helpers' Python3.12 import dependencies.
FIXTURE_HELPERS = (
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
)
_FIELDS = frozenset({"schema_version", "backend_profile", "libc_sha256", "stage_sha256", "helpers"})
_READONLY_MODES = frozenset({0o400, 0o440})
_CUSTODY_PARENT = Path("/var/tmp")  # noqa: S108 - fixed ADR181 protected/sticky ancestry


class FixtureProgramError(ValueError):
    """Fixed nonsecret refusal, without protected paths, bodies or native errors."""

    def __init__(self) -> None:
        super().__init__("operator-fixture-program-unverified")


def _need(value: object) -> None:
    if not value:
        raise FixtureProgramError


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
class FixtureProgramDigest:
    """Inert fixed helper name and approved digest; no selectable path."""

    name: str
    sha256: str


@dataclass(frozen=True, slots=True)
class FixtureProgramApproval:
    backend_profile: str
    libc_sha256: str
    stage_sha256: str
    helpers: tuple[FixtureProgramDigest, ...]


def decode_fixture_program(raw: bytes) -> FixtureProgramApproval:
    """Closed configuration1 data only; no path, interpreter or identity input."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_FIXTURE_PROGRAM_BYTES)
        row = json.loads(raw, object_pairs_hook=_unique)
        _need(type(row) is dict and set(row) == _FIELDS)
        _need(type(row["schema_version"]) is int and row["schema_version"] == 1)
        _need(row["backend_profile"] == FIXTURE_BACKEND_PROFILE)
        helpers = row["helpers"]
        _need(type(helpers) is dict and set(helpers) == set(FIXTURE_HELPERS))
        return FixtureProgramApproval(
            FIXTURE_BACKEND_PROFILE,
            _digest(row["libc_sha256"]),
            _digest(row["stage_sha256"]),
            tuple(FixtureProgramDigest(name, _digest(helpers[name])) for name in FIXTURE_HELPERS),
        )
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise FixtureProgramError from None


@dataclass(frozen=True, slots=True)
class FixtureProgramSources:
    """Actual readonly source FDs valid only inside the owner's loan context.

    Libc path/hash and interpreter are inert fixed approval data; they do not
    claim the OS dependency closure is qualified. Finish this loan before effects.
    """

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


@dataclass(frozen=True, slots=True)
class _FixtureProgramFile:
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


class FixtureProgramCustodyError(FixtureProgramError):
    """The actual failed local owner is retained; this exception grants nothing."""

    def __init__(self, owner: ProtectedOperatorFixtureProgram, *, _key: object) -> None:
        _need(type(owner) is ProtectedOperatorFixtureProgram and _key is owner._token)
        self._owner = owner
        super().__init__()

    @property
    def owner(self) -> ProtectedOperatorFixtureProgram:
        return self._owner


class ProtectedOperatorFixtureProgram:
    """One original Root process's plan-bound approved source custody only."""

    def __init__(self, plan: ProtectedOperatorFixturePlan) -> None:
        _need(type(plan) is ProtectedOperatorFixturePlan and os.getresuid() == (0, 0, 0))
        plan.validate()
        self._plan, self._plan_path = plan, plan._path
        self._plan_approval, self._plan_digest, self._plan_proof = (
            plan.approval,
            plan.digest,
            plan.proof,
        )
        self._pid, self._mutex, self._token = os.getpid(), threading.RLock(), object()
        self._failed = self._closed = self._borrowed = False
        self._owned: dict[int, tuple[int, ...] | None] = {}
        self._uncertain_descriptors: tuple[int, ...] = ()
        self._approval: FixtureProgramApproval | None = None
        self._plan_file: _FixtureProgramFile | None = None
        self._configuration: _FixtureProgramFile | None = None
        self._sources: tuple[_FixtureProgramFile, ...] = ()
        self._digest = ""
        try:
            self._scope()
            plan_file, descriptor = self._capture(
                self._plan_path,
                min(MAX_FIXTURE_PLAN_BYTES, self._plan_approval.limits.max_custody_bytes),
            )
            self._retire([descriptor])
            _need(
                hashlib.sha256(plan_file.file.body).hexdigest() == self._plan_digest
                and plan_file.file.identity == self._plan_proof.plan_identity
                and plan_file.ancestry == self._plan_proof.plan_ancestry
            )
            self._plan_file = plan_file
            total = len(plan_file.file.body)
            remaining = (
                min(MAX_FIXTURE_TOTAL_BYTES, self._plan_approval.limits.max_custody_bytes) - total
            )
            _need(remaining > 0)
            configuration, descriptor = self._capture(
                plan.custody_path / "program.json", min(MAX_FIXTURE_PROGRAM_BYTES, remaining)
            )
            self._retire([descriptor])
            self._configuration = configuration
            self._digest = hashlib.sha256(configuration.file.body).hexdigest()
            _need(self._digest == self._plan_approval.program_profile_sha256)
            self._approval = decode_fixture_program(configuration.file.body)
            approval = self.approval
            recorded = []
            total += len(configuration.file.body)
            for name, expected in (
                ("fixture-stage", approval.stage_sha256),
                *((item.name, item.sha256) for item in approval.helpers),
            ):
                remaining = (
                    min(MAX_FIXTURE_TOTAL_BYTES, self._plan_approval.limits.max_custody_bytes)
                    - total
                )
                _need(remaining > 0)
                item, descriptor = self._capture(
                    plan.custody_path / "sources" / (name + ".py"),
                    min(MAX_FIXTURE_SOURCE_BYTES, remaining),
                )
                self._retire([descriptor])
                total += len(item.file.body)
                _need(
                    total
                    <= min(MAX_FIXTURE_TOTAL_BYTES, self._plan_approval.limits.max_custody_bytes)
                )
                _need(hashlib.sha256(item.file.body).hexdigest() == expected)
                recorded.append(item)
            self._sources = tuple(recorded)
            _need(
                len({item.file.identity[:2] for item in (plan_file, configuration, *recorded)})
                == len(recorded) + 2
            )
            self.validate()
        except BaseException:  # noqa: BLE001 - retain failed actual owner, drain finite known FDs
            self._poison()

    @property
    def plan(self) -> ProtectedOperatorFixturePlan:
        return self._plan

    @property
    def approval(self) -> FixtureProgramApproval:
        _need(self._approval is not None)
        return cast("FixtureProgramApproval", self._approval)

    @property
    def digest(self) -> str:
        return self._digest

    def _owner(self) -> None:
        # Refuse forks before any inherited mutex, plan check or fresh FD.
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))

    def _scope(self) -> None:
        self._owner()
        _need(not self._failed and not self._closed and not self._uncertain_descriptors)
        _need(self.plan._path == self._plan_path)
        self.plan.validate()
        _need(
            (self.plan.approval, self.plan.digest, self.plan.proof)
            == (self._plan_approval, self._plan_digest, self._plan_proof)
        )
        _need(self._plan_approval.backend_profile == FIXTURE_BACKEND_PROFILE)

    def _register(self, descriptor: int) -> int:
        _need(descriptor >= 0 and descriptor not in self._owned)
        self._owned[descriptor] = None  # Actual open is owned before any metadata check can fail.
        self._owned[descriptor] = _identity(os.fstat(descriptor))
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
            raise FixtureProgramCustodyError(self, _key=self._token)

    def _poison(self) -> None:
        self._failed = True
        try:
            self._retire(list(self._owned))
        finally:
            raise FixtureProgramCustodyError(self, _key=self._token) from None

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
                    os.open(
                        component,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                        dir_fd=descriptor,
                    )
                )
                previous, descriptor = descriptor, child
                self._retire([previous])
            info = os.fstat(descriptor)
            _root_directory(info, current)
            ancestry.append(_identity(info))
        return descriptor, tuple(ancestry)

    def _capture(self, path: Path, maximum: int) -> tuple[_FixtureProgramFile, int]:
        self._scope()
        _local(path)
        parent, ancestry = self._walk(path.parent)
        descriptor = self._register(
            os.open(
                path.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                dir_fd=parent,
            )
        )
        before = os.fstat(descriptor)
        _root_readonly(before, maximum)
        body = _bounded(descriptor, maximum)
        _need(len(body) == before.st_size)
        _need(
            _stamp(before)
            == _stamp(os.fstat(descriptor))
            == _stamp(os.stat(path.name, dir_fd=parent, follow_symlinks=False))
        )
        _need(fcntl.fcntl(descriptor, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY)
        os.lseek(descriptor, 0, os.SEEK_SET)
        captured = _FixtureProgramFile(_ProgramFile(path, _stamp(before), body), ancestry)
        self._retire([parent])
        return captured, descriptor

    def _maximum(self, expected: _FixtureProgramFile) -> int:
        if expected is self._plan_file:
            return MAX_FIXTURE_PLAN_BYTES
        if expected is self._configuration:
            return MAX_FIXTURE_PROGRAM_BYTES
        return MAX_FIXTURE_SOURCE_BYTES

    def _files(self) -> tuple[_FixtureProgramFile, ...]:
        _need(self._plan_file is not None and self._configuration is not None)
        return (
            cast("_FixtureProgramFile", self._plan_file),
            cast("_FixtureProgramFile", self._configuration),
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
    def borrow_sources(self) -> Generator[FixtureProgramSources]:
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
                yield FixtureProgramSources(
                    descriptors[0],
                    self._plan_digest,
                    descriptors[1],
                    self.digest,
                    descriptors[2],
                    approval.stage_sha256,
                    tuple(
                        ProviderProgramSource(item.name, descriptor, item.sha256)
                        for item, descriptor in zip(approval.helpers, descriptors[3:], strict=True)
                    ),
                    FIXED_FIXTURE_INTERPRETER,
                    FIXED_FIXTURE_LIBC,
                    approval.libc_sha256,
                )
                self.validate()
            except BaseException:  # noqa: BLE001 - retain failed actual owner and known custody
                self._poison()
            finally:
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
                raise FixtureProgramCustodyError(self, _key=self._token)
