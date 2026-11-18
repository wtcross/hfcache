"""Protected program descriptor custody for the provider (INV-026, ADR177).

Python3.12/stdlib TCB. Root must independently install/capture this module before
using it. It reads approved local configuration and source bytes, never imports,
compiles or executes them. Read-tree/interpreter approval is not immutable
artifact, installed-profile, process-stop or archive mutation qualification.
"""

# Capture, source loans and Program are one concrete custody implementation.
# ruff: noqa: SLF001

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import sys
import threading
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from hfcache.storage_provider_bootstrap import (
    ProtectedProviderBootstrap,
    ProviderBootstrapError,
    _absolute,
    _local,
    _stamp,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

MAX_PROGRAM_BYTES = 262144
MAX_PROGRAM_SOURCE_BYTES = 2 * 1024 * 1024
MAX_PROGRAM_SOURCE_TOTAL_BYTES = 8 * 1024 * 1024
MAX_PROGRAM_READ_PATHS = 32
_CAPTURE_PID = os.getpid()
_CAPTURE_MUTEX = threading.RLock()
_CAPTURE_HELD: dict[int, _ProgramCapture] = {}
_CAPTURE_ACTIVE: _ProgramCapture | None = None
_CAPTURE_LENT: dict[int, _ProgramSourceLoan] = {}
_MAX_SOURCE_LOANS = 32
_F_DUPFD_QUERY = 1027  # Linux UAPI F_LINUX_SPECIFIC_BASE + 3; no weaker fallback.
_READ_CHUNK = 65536
_HELPERS = ("storage_provider_protocol", "storage_mounts", "storage_provider_sandbox")
_CONTEXT_HELPERS = (
    *_HELPERS,
    "storage_provider_inventory_codec",
    "storage_provider_intake",
    "storage_provider_creation",
    "storage_provider_context_manifest",
)
_CONTEXT_VERSION = 2
ORIGINAL_PROBE_PROGRAM_VERSION = 3
_FIELDS = frozenset(
    {
        "schema_version",
        "controller_id",
        "selection_digest",
        "profile",
        "stage",
        "interpreter",
        "read_paths",
        "helpers",
    }
)


class ProviderProgramError(ValueError):
    """Fixed nonsecret refusal, without source bodies or protected paths."""

    def __init__(self) -> None:
        super().__init__("provider-program-unverified")


def _need(value: object) -> None:
    if not value:
        raise ProviderProgramError


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for name, value in pairs:
        _need(name not in result)
        result[name] = value
    return result


def _path(value: object) -> Path:
    try:
        return _absolute(value)
    except ProviderBootstrapError:
        raise ProviderProgramError from None


def _digest(value: object) -> str:
    _need(type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None)
    return cast("str", value)


@dataclass(frozen=True, slots=True)
class ProviderProgramInput:
    """One exact approved source locator/hash; decoded data alone has no custody."""

    name: str
    path: Path
    sha256: str


@dataclass(frozen=True, slots=True)
class ProviderProgramApproval:
    controller_id: str
    selection_digest: str
    profile: str
    stage: ProviderProgramInput
    interpreter: str
    read_paths: tuple[str, ...]
    helpers: tuple[ProviderProgramInput, ...]
    schema_version: int = 1
    original_probe: tuple[str, str, str] | None = None


def _input(name: str, value: object) -> ProviderProgramInput:
    _need(type(value) is dict and set(value) == {"path", "sha256"})
    item = cast("dict[str, object]", value)
    return ProviderProgramInput(name, _path(item["path"]), _digest(item["sha256"]))


def decode_program(raw: bytes) -> ProviderProgramApproval:
    """Closed inert Root configuration grammar; no defaults, coercion or I/O."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_PROGRAM_BYTES)
        value = json.loads(raw, object_pairs_hook=_unique)
        _need(type(value) is dict)
        version = value.get("schema_version")
        _need(
            type(version) is int
            and version in {1, _CONTEXT_VERSION, ORIGINAL_PROBE_PROGRAM_VERSION}
        )
        original_probe = None
        if version == ORIGINAL_PROBE_PROGRAM_VERSION:
            _need(set(value) == _FIELDS | {"original_first_mkdir"})
            selected = value["original_first_mkdir"]
            _need(type(selected) is dict and set(selected) == {"archive_id", "sentinel_sha256"})
            _need(value["profile"] == "native")
            archive_id = selected["archive_id"]
            _need(
                type(archive_id) is str
                and re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", archive_id)
            )
            original_probe = (
                archive_id,
                _digest(selected["sentinel_sha256"]),
                hashlib.sha256(raw).hexdigest(),
            )
        else:
            _need(set(value) == _FIELDS)
        controller = value["controller_id"]
        _need(
            type(controller) is str
            and re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", controller) is not None
        )
        _need(type(value["profile"]) is str and value["profile"] in {"native", "rootless"})
        paths = value["read_paths"]
        _need(type(paths) is list and 0 < len(paths) <= MAX_PROGRAM_READ_PATHS)
        read_paths = tuple(str(_path(path)) for path in paths)
        _need(tuple(sorted(set(read_paths))) == read_paths)
        helpers = value["helpers"]
        names = _HELPERS if version == 1 else _CONTEXT_HELPERS
        _need(type(helpers) is dict and set(helpers) == set(names))
        sources = tuple(_input(name, helpers[name]) for name in names)
        stage = _input("stage", value["stage"])
        _need(len({stage.path, *(source.path for source in sources)}) == len(sources) + 1)
        return ProviderProgramApproval(
            controller,
            _digest(value["selection_digest"]),
            value["profile"],
            stage,
            str(_path(value["interpreter"])),
            read_paths,
            sources,
            version,
            original_probe,
        )
    except (UnicodeError, ValueError, TypeError, RecursionError):
        raise ProviderProgramError from None


@dataclass(frozen=True, slots=True)
class ProviderProgramSource:
    """A borrowed actual readonly descriptor; caller must not close or reuse it."""

    name: str
    descriptor: int
    sha256: str


@dataclass(frozen=True, slots=True)
class ProviderProgramSources:
    """Immutable bundle valid only inside its owning borrow_sources context.

    Execute the fixed Root interpreter elsewhere with /proc/self/fd/<stage_fd>,
    include the stage descriptor in inherited FDs and keep this context through
    child startup. The fixed stage closes it before unprivileged application exec.
    """

    stage_fd: int
    stage_sha256: str
    helpers: tuple[ProviderProgramSource, ...]
    interpreter: str
    read_paths: tuple[str, ...]
    program_version: int = 1
    original_probe: tuple[str, str, str] | None = None


@dataclass(frozen=True, slots=True)
class _ProgramFile:
    path: Path
    identity: tuple[int, ...]
    body: bytes


def _root_readonly(info: os.stat_result, maximum: int) -> None:
    _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1)
    _need(stat.S_IMODE(info.st_mode) in {0o400, 0o440})
    _need(0 < info.st_size <= maximum)


def _root_directory(info: os.stat_result) -> None:
    """Same protected ancestry policy; production has no owner override."""
    _need(stat.S_ISDIR(info.st_mode) and info.st_uid == 0)
    _need(not info.st_mode & 0o022 or bool(info.st_mode & stat.S_ISVTX))


class ProviderProgramCaptureError(ProviderProgramError):
    """Actual partial source-capture custody, never a reconstructed capability."""

    def __init__(self, owner: _ProgramCapture) -> None:
        self.owner = owner
        super().__init__()


def _capture_known(owner: _ProgramCapture | None = None) -> None:
    # Refuse a fork before the inherited process-global capture mutex.
    _need(os.getpid() == _CAPTURE_PID)
    with _CAPTURE_MUTEX:
        if _CAPTURE_HELD:
            raise ProviderProgramCaptureError(next(iter(_CAPTURE_HELD.values())))
        _need(_CAPTURE_ACTIVE is None or _CAPTURE_ACTIVE is owner)
        for loan in tuple(_CAPTURE_LENT.values()):
            loan.require_known()


def _capture_identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid, info.st_nlink


class _ProgramCapture:
    """One actual finite capture; wrappers transfer or retain its readonly FD."""

    def __init__(self) -> None:
        self.pid = os.getpid()
        self.owned: dict[int, tuple[int, ...] | None] = {}
        self.uncertain: set[int] = set()
        self.opaque = False

    def _process(self) -> None:
        _need(os.getpid() == self.pid == _CAPTURE_PID)

    def _hold(self, descriptor: int | None = None) -> None:
        self._process()
        if descriptor is None:
            self.opaque = True
        else:
            self.owned.pop(descriptor, None)
            self.uncertain.add(descriptor)
        _CAPTURE_HELD[id(self)] = self

    def _adopt(self, descriptor: int) -> int:
        self._process()
        if type(descriptor) is not int or descriptor < 0 or descriptor in self.owned:
            self._hold()
            raise ProviderProgramCaptureError(self)
        self.owned[descriptor] = None  # BEFORE the first fallible metadata call.
        return descriptor

    def _allocate(self, function: Callable[..., int], *args: object, **kwargs: object) -> int:
        self._process()
        _capture_known(self)  # BEFORE the operation that can allocate a new slot.
        try:
            descriptor = function(*args, **kwargs)
        except BaseException:  # noqa: BLE001 - retain actual uncertain descriptor custody
            self._hold()
            raise ProviderProgramCaptureError(self) from None
        return self._adopt(descriptor)

    def _directory(self, path: Path) -> int:
        _need(path.is_absolute() and ".." not in path.parts)
        descriptor = self._allocate(os.open, "/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        _root_directory(self._inspect(descriptor))
        for component in path.parts[1:]:
            _root_directory(self._named(descriptor, component))
            child = self._allocate(
                os.open,
                component,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=descriptor,
            )
            _root_directory(self._inspect(child))
            self._retire(descriptor)
            descriptor = child
        return descriptor

    def _named(self, parent: int, name: str) -> os.stat_result:
        self._inspect(parent)
        try:
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            # No allocating operation was attempted; a still-known parent and
            # absent input are a source/configuration hold, not lost custody.
            self._inspect(parent)
            raise ProviderProgramError from None
        except BaseException:  # noqa: BLE001 - retain actual uncertain descriptor custody
            self._hold(parent)
            raise ProviderProgramCaptureError(self) from None
        self._inspect(parent)
        return info

    def _inspect(self, descriptor: int) -> os.stat_result:
        self._process()
        _need(descriptor in self.owned)
        try:
            info = os.fstat(descriptor)
            expected = self.owned[descriptor]
            _need(expected is None or _capture_identity(info) == expected)
        except BaseException:  # noqa: BLE001 - retain actual uncertain descriptor custody
            self._hold(descriptor)
            raise ProviderProgramCaptureError(self) from None
        self.owned[descriptor] = _capture_identity(info)
        return info

    def _read(self, descriptor: int, maximum: int) -> bytes:
        self._process()
        raw = bytearray()
        while len(raw) <= maximum:
            self._inspect(descriptor)
            try:
                part = os.read(descriptor, min(_READ_CHUNK, maximum + 1 - len(raw)))
            except BaseException:  # noqa: BLE001 - retain actual uncertain descriptor custody
                self._hold(descriptor)
                raise ProviderProgramCaptureError(self) from None
            self._inspect(descriptor)
            if not part:
                break
            raw.extend(part)
        _need(len(raw) <= maximum)
        return bytes(raw)

    def _retire(self, descriptor: int) -> None:
        self._process()
        if descriptor in self.uncertain:
            raise ProviderProgramCaptureError(self)  # Never numeric-close/retry uncertainty.
        if descriptor not in self.owned or self.owned[descriptor] is None:
            self._hold(descriptor)
            raise ProviderProgramCaptureError(self)
        self._inspect(descriptor)
        try:
            self.owned.pop(descriptor)
            os.close(descriptor)
        except BaseException:  # noqa: BLE001 - retain actual uncertain descriptor custody
            self._hold(descriptor)
            raise ProviderProgramCaptureError(self) from None

    def _drain_known(self) -> None:
        self._process()
        for descriptor in tuple(self.owned):
            # Each known sibling is tried once; uncertain slots stay owned.
            with suppress(ProviderProgramCaptureError):
                self._retire(descriptor)

    def capture(self, path: Path, maximum: int) -> tuple[_ProgramFile, int]:
        self._process()
        _capture_known(self)
        _need(not self.owned)  # A retained capture cannot be reused as a new owner.
        descriptor = parent = -1
        try:
            _local(path)
            parent = self._directory(path.parent)
            self._inspect(parent)
            _root_readonly(self._named(parent, path.name), maximum)
            descriptor = self._allocate(
                os.open,
                path.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                dir_fd=parent,
            )
            before = self._inspect(descriptor)
            _root_readonly(before, maximum)
            body = self._read(descriptor, maximum)
            _need(len(body) == before.st_size)
            _need(_stamp(self._inspect(descriptor)) == _stamp(before))
            named = self._named(parent, path.name)
            _need(_stamp(named) == _stamp(before))
            try:
                os.lseek(descriptor, 0, os.SEEK_SET)
            except BaseException:  # noqa: BLE001 - retain actual uncertain descriptor custody
                self._hold(descriptor)
                raise ProviderProgramCaptureError(self) from None
            self._inspect(descriptor)
            self._retire(parent)
            parent = -1
            _need(not self.uncertain and not self.opaque and set(self.owned) == {descriptor})
            captured = _ProgramFile(path, _stamp(before), body)
            # The original tracked owner retains this descriptor until the
            # caller explicitly transfers it or creates a protected source loan.
        except BaseException as error:
            self._drain_known()
            if self.uncertain or self.opaque:
                raise ProviderProgramCaptureError(self) from None
            if isinstance(error, (OSError, ValueError)):
                raise ProviderProgramError from None
            raise
        else:
            return captured, descriptor


def _capture(path: Path, maximum: int) -> tuple[_ProgramFile, int]:
    """Pin a Root-only local input; uncertainty retains its actual capture owner."""
    _capture_known()
    with _CAPTURE_MUTEX:
        _capture_known()
        global _CAPTURE_ACTIVE  # noqa: PLW0603 - one actual process-local capture owner
        owner = _ProgramCapture()
        _CAPTURE_ACTIVE = owner
        try:
            captured, descriptor = owner.capture(path, maximum)
            try:
                owner.owned.pop(descriptor)  # Legacy explicit raw handoff, not a source loan.
            except BaseException:  # noqa: BLE001 - retain an interrupted actual handoff
                owner._hold(descriptor)
                raise ProviderProgramCaptureError(owner) from None
            return captured, descriptor
        finally:
            _CAPTURE_ACTIVE = None


class _ProgramSourceLoan:
    """Original capture owner plus private anchor and one actual readonly loan."""

    def __init__(self, owner: _ProgramCapture, record: _ProgramFile, anchor: int) -> None:
        self.owner, self.record, self.anchor = owner, record, anchor
        self.descriptor = -1
        self._closed = False
        self._closing = False
        self._flags: dict[int, tuple[int, int]] = {}
        _need(sys.platform == "linux" and len(_CAPTURE_LENT) < _MAX_SOURCE_LOANS)
        _CAPTURE_LENT[id(owner)] = self  # Retain before duplicate allocation/metadata.
        self.descriptor = owner._allocate(os.dup, anchor)
        owner._inspect(self.descriptor)
        self.prove()

    def require_known(self) -> None:
        self.owner._process()  # BEFORE process-global or inherited instance locks.
        if (
            self._closing
            or self.owner.opaque
            or self.owner.uncertain
            or self.anchor not in self.owner.owned
            or (
                self.descriptor not in self.owner.owned
                and not (self.descriptor == -1 and _CAPTURE_ACTIVE is self.owner)
            )
            or any(identity is None for identity in self.owner.owned.values())
        ):
            self.owner._hold()
            raise ProviderProgramCaptureError(self.owner)
        _need(not self._closed and _CAPTURE_LENT.get(id(self.owner)) is self)

    def _same_description(self) -> None:
        try:
            _need(fcntl.fcntl(self.descriptor, _F_DUPFD_QUERY, self.anchor) == 1)
        except BaseException:  # noqa: BLE001 - no OFD proof, no numeric close or fallback
            self.owner._hold(self.descriptor)
            self.owner._hold(self.anchor)
            raise ProviderProgramCaptureError(self.owner) from None

    def prove(self) -> None:
        """Nonallocating actual OFD/role proof before any fresh path lookup."""
        self.require_known()
        with _CAPTURE_MUTEX:
            _capture_known(self.owner)
            self._prove_locked()

    def _prove_locked(self) -> None:
        self._same_description()
        for descriptor in (self.anchor, self.descriptor):
            try:
                info = os.fstat(descriptor)
                flags = (
                    fcntl.fcntl(descriptor, fcntl.F_GETFL),
                    fcntl.fcntl(descriptor, fcntl.F_GETFD),
                )
                _need(flags[0] & os.O_ACCMODE == os.O_RDONLY)
                _need(flags[1] == fcntl.FD_CLOEXEC)
                _need(descriptor not in self._flags or flags == self._flags[descriptor])
            except BaseException:  # noqa: BLE001 - the operated slot remains quarantined
                self.owner._hold(descriptor)
                raise ProviderProgramCaptureError(self.owner) from None
            self._flags[descriptor] = flags
            # Same original OFD permits safe retirement after a genuine source
            # metadata/policy change. Strict current body validation still fails.
            self.owner.owned[descriptor] = _capture_identity(info)
        self._same_description()  # Metadata calls cannot hide a same-inode reopen.

    def close(self) -> None:
        self.owner._process()
        if self._closed:
            return  # Already released slots are never inspected or closed again.
        _capture_known()
        with _CAPTURE_MUTEX:
            self.prove()
            # Retire the lent descriptor while the original private anchor is
            # still retained. Nothing allocating occurs between query and close.
            self._same_description()
            self._closing = True
            try:
                self.owner.owned.pop(self.descriptor)
                os.close(self.descriptor)
            except BaseException:  # noqa: BLE001 - no retry after ambiguous native close
                self.owner._hold(self.descriptor)
                raise ProviderProgramCaptureError(self.owner) from None
            # The final descriptor was never lent. Its original tracked capture
            # owner performs the existing once-close, including metadata faults.
            try:
                self.owner._retire(self.anchor)
            except BaseException:  # noqa: BLE001 - includes an interrupted ownership removal
                self.owner._hold(self.anchor)
                raise ProviderProgramCaptureError(self.owner) from None
            _need(not self.owner.owned and not self.owner.uncertain and not self.owner.opaque)
            self._closed = True
            self._closing = False
            _CAPTURE_LENT.pop(id(self.owner))


@contextmanager
def _capture_loan(path: Path, maximum: int) -> Generator[_ProgramSourceLoan]:
    """Keep the first capture's native owner throughout any protected lending."""
    _capture_known()
    with _CAPTURE_MUTEX:
        _capture_known()
        _need(len(_CAPTURE_LENT) < _MAX_SOURCE_LOANS)
        global _CAPTURE_ACTIVE  # noqa: PLW0603 - one actual capture, with retained loans
        owner = _ProgramCapture()
        _CAPTURE_ACTIVE = owner
        try:
            record, anchor = owner.capture(path, maximum)
            loan = _ProgramSourceLoan(owner, record, anchor)
        except BaseException:
            if id(owner) in _CAPTURE_LENT:
                owner._hold()
                raise ProviderProgramCaptureError(owner) from None
            owner._drain_known()
            raise
        finally:
            _CAPTURE_ACTIVE = None
    try:
        yield loan
    finally:
        loan.close()


class ProtectedProviderProgram:
    """One PID's exact selected-bootstrap program custody, never wire authority."""

    def __init__(self, bootstrap: ProtectedProviderBootstrap, path: Path) -> None:
        _capture_known()
        _need(type(bootstrap) is ProtectedProviderBootstrap and os.getresuid() == (0, 0, 0))
        bootstrap.validate()
        self._bootstrap = bootstrap
        self._settings = bootstrap.settings
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._borrowing = False
        self._loans: list[_ProgramSourceLoan] = []
        with _capture_loan(_path(str(path)), MAX_PROGRAM_BYTES) as loan:
            captured = loan.record
            approval = decode_program(captured.body)
        self._configuration, self._approval = captured, approval
        self._scope()
        sources = (approval.stage, *approval.helpers)
        _need(captured.path not in {source.path for source in sources})
        recorded = []
        total = 0
        try:
            for source in sources:
                _need(total < MAX_PROGRAM_SOURCE_TOTAL_BYTES)
                with _capture_loan(
                    source.path,
                    min(MAX_PROGRAM_SOURCE_BYTES, MAX_PROGRAM_SOURCE_TOTAL_BYTES - total),
                ) as loan:
                    item = loan.record
                    _need(hashlib.sha256(item.body).hexdigest() == source.sha256)
                    recorded.append(item)
                    total += len(item.body)
        finally:
            self._sources = tuple(recorded)
        _need(len({source.identity[:2] for source in recorded}) == len(recorded))
        self.validate()

    @property
    def approval(self) -> ProviderProgramApproval:
        """Frozen approval data; these values do not reconstruct live custody."""
        return self._approval

    @property
    def bootstrap(self) -> ProtectedProviderBootstrap:
        """Original exact bootstrap object for protected executor composition."""
        return self._bootstrap

    def _scope(self) -> None:
        # Refuse a fork before touching a mutex inherited from another thread.
        _capture_known()
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))
        with self._mutex:
            self._prove_loans()
        _need(self._bootstrap.settings == self._settings)
        self._bootstrap.validate()
        settings, approval = self._settings, self.approval
        _need(
            approval.controller_id == settings.scope.controller_id
            and approval.selection_digest == settings.selection_digest
            and approval.profile == settings.profile
        )

    def validate(self) -> None:
        """Strict selected validation, including every exact source body/metadata."""
        self._scope()
        with self._mutex:
            for expected in (self._configuration, *self._sources):
                maximum = (
                    MAX_PROGRAM_BYTES
                    if expected is self._configuration
                    else MAX_PROGRAM_SOURCE_BYTES
                )
                with _capture_loan(expected.path, maximum) as loan:
                    _need(loan.record == expected)
            self._scope()

    def _prove_loans(self) -> None:
        _need(os.getpid() == self._pid)
        for loan in self._loans:
            loan.prove()

    @contextmanager
    def borrow_sources(self) -> Generator[ProviderProgramSources]:
        """Retain original capture owners and private OFD anchors across lending."""
        _capture_known()
        _need(os.getpid() == self._pid)
        with self._mutex:
            _need(not self._borrowing)
            self._scope()
            self._borrowing = True
            contexts = []
            try:
                for expected in (self._configuration, *self._sources):
                    maximum = (
                        MAX_PROGRAM_BYTES
                        if expected is self._configuration
                        else MAX_PROGRAM_SOURCE_BYTES
                    )
                    context = _capture_loan(expected.path, maximum)
                    loan = context.__enter__()
                    contexts.append(context)
                    self._loans.append(loan)
                    _need(loan.record == expected)
                self.validate()
                approval = self.approval
                bundle = ProviderProgramSources(
                    self._loans[1].descriptor,
                    approval.stage.sha256,
                    tuple(
                        ProviderProgramSource(source.name, loan.descriptor, source.sha256)
                        for source, loan in zip(approval.helpers, self._loans[2:], strict=True)
                    ),
                    approval.interpreter,
                    approval.read_paths,
                    approval.schema_version,
                    approval.original_probe,
                )
                yield bundle
                self._prove_loans()  # BEFORE validate opens/bootstrap/path metadata.
                self.validate()
            finally:
                # Check every original loan before closing any of this grant.
                # Unknown ownership leaves actual anchors and the grant retained.
                self._prove_loans()
                for context in reversed(contexts):
                    context.__exit__(None, None, None)
                self._loans.clear()
                self._borrowing = False
