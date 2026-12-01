"""Protected pre-Library fixture plan and distinct local lease (INV026, ADR181).

Python3.12/stdlib Root component. Parsed approval and captured source facts grant
no execution, mount, initialization, inventory, adoption or process-stop power.
The constructor reads preexisting local inputs only; it creates no path or lock.
"""

# The two concrete owners in this module share retained private custody only.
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
from ipaddress import IPv4Address
from pathlib import Path
from typing import TYPE_CHECKING, cast

from hfcache.storage_provider_bootstrap import (
    MAX_FDINFO_BYTES,
    _absolute,
    _bounded,
    _host_namespace,
    _local,
    _stamp,
)
from hfcache.storage_provider_protocol import PORTABLE_EXPORT, PORTABLE_SERVER

if TYPE_CHECKING:
    from collections.abc import Generator

BACKEND_PROFILE = "linux-nfs4.2-tcp-sys-v1"
MAX_FIXTURE_PLAN_BYTES = 16 * 1024
MAX_FIXTURE_BYTES = 64 * 1024 * 1024
MAX_FIXTURE_FILES = 1024
MAX_FIXTURE_ATTEMPTS = 32
MAX_FIXTURE_CUSTODY_BYTES = 16 * 1024 * 1024
FIXTURE_PAYLOAD_SENTINEL_BYTES = 65536
FIXTURE_PAYLOAD_PROBE_BYTES = 114
# One owned root, the sixteen layout directories and the final sentinel.
FIXTURE_PAYLOAD_ARCHIVE_NAMES = 18
# Seven probe directories and six names for five file inodes and one hardlink.
FIXTURE_PAYLOAD_PROBE_NAMES = 13
FIXTURE_EXPORT_PROBE_VERSION = 4
FIXTURE_EXPORT_PROBE_CAPACITY = ("nas-lab-tank-test-shared", 1)
_MAX_INODE = 2**64 - 1
_SAFE_VERSION = 9_007_199_254_740_991
_MAX_UID = 2**32 - 2
_LOCK_MODE = 0o600
_CUSTODY_PARENT = Path("/var/tmp")  # noqa: S108 - fixed ADR181 protected/sticky ancestry
_REQUIRED_OPTIONS = frozenset({"rw", "hard", "nosuid", "nodev", "noexec", "vers=4.2"})
_OPTIONS = _REQUIRED_OPTIONS | {"nconnect=4"}
_FIELDS = frozenset(
    {
        "schema_version",
        "plan_id",
        "boot_id",
        "backend_profile",
        "program_profile_sha256",
        "service_uid",
        "service_gid",
        "bindings",
        "limits",
    }
)
_PAYLOAD_FIELD = "payload_artifact_sha256"
_SELECTED_FIELD = "selected_original_sha256"
_SELECTED_VERSION = 3
_EXPORT_PROBE_FIELD = "export_probe"


class OperatorFixturePlanError(ValueError):
    """Fixed private refusal, without input, host paths or native diagnostics."""

    def __init__(self) -> None:
        super().__init__("operator-fixture-plan-unverified")


def _need(value: object) -> None:
    if not value:
        raise OperatorFixturePlanError


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _object(value: object, fields: frozenset[str]) -> dict[str, object]:
    _need(type(value) is dict and set(value) == fields)
    return cast("dict[str, object]", value)


def _text(value: object, pattern: str, maximum: int) -> str:
    _need(type(value) is str and len(value) <= maximum and re.fullmatch(pattern, value))
    return cast("str", value)


def _integer(value: object, maximum: int) -> int:
    _need(type(value) is int and 1 <= value <= maximum)
    return cast("int", value)


@dataclass(frozen=True, slots=True)
class OperatorFixtureBinding:
    server: str
    export: str
    mount_options: tuple[str, ...]
    capacity_domain: str
    capacity_policy_version: int


@dataclass(frozen=True, slots=True)
class OperatorFixtureLimits:
    max_bytes: int
    max_files: int
    max_attempts: int
    max_custody_bytes: int


@dataclass(frozen=True, slots=True)
class OperatorFixtureExportProbe:
    server_ipv4: str
    client_ipv4: str
    server_fsid: str
    root_inode: int


@dataclass(frozen=True, slots=True)
class OperatorFixtureApproval:
    """Inert closed data, never a qualified plan, original or effect grant."""

    plan_id: str
    boot_id: str
    backend_profile: str
    program_profile_sha256: str
    service_uid: int
    service_gid: int
    bindings: tuple[OperatorFixtureBinding, ...]
    limits: OperatorFixtureLimits
    payload_artifact_sha256: str | None = None
    selected_original_sha256: str | None = None
    export_probe: OperatorFixtureExportProbe | None = None


def site_archive_payload(approval: OperatorFixtureApproval) -> bool:
    """Only a captured payload plan for one complete, ordered site pair can run."""
    exports = tuple(item.export for item in approval.bindings)
    pairs = (
        ("/mnt/tank/huggingface-archive-test-1", "/mnt/tank/huggingface-archive-test-2"),
        ("/mnt/tank/huggingface-archive-test-3", "/mnt/tank/huggingface-archive-test-4"),
    )
    return (
        approval.payload_artifact_sha256 is not None
        and approval.export_probe is None
        and approval.selected_original_sha256 is None
        and exports in pairs
        and all(
            (item.server, item.capacity_domain, item.capacity_policy_version)
            == ("nas.lab.cross.solutions", "nas-lab-tank-test-shared", 1)
            for item in approval.bindings
        )
    )


def _binding(value: object) -> OperatorFixtureBinding:
    row = _object(
        value,
        frozenset(
            {
                "server",
                "export",
                "mount_options",
                "capacity_domain",
                "capacity_policy_version",
            }
        ),
    )
    server = _text(row["server"], r"[a-z0-9.-]+", 253)
    labels = server.split(".")
    _need(all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", item) for item in labels))
    if re.fullmatch(r"[0-9.]+", server):
        _need(len(labels) == 4)  # noqa: PLR2004 - canonical IPv4 grammar
        _need(all(str(int(item)) == item and 0 <= int(item) <= 255 for item in labels))  # noqa: PLR2004
        _need(any(int(item) for item in labels))
    export = _text(row["export"], r"/[A-Za-z0-9_./-]+", 1024)
    _need(all(part and part not in {".", ".."} for part in export.split("/")[1:]))
    options = row["mount_options"]
    _need(type(options) is list and all(type(item) is str and item in _OPTIONS for item in options))
    options = cast("list[str]", options)
    _need(options == sorted(set(options)) and set(options) >= _REQUIRED_OPTIONS)
    return OperatorFixtureBinding(
        server,
        export,
        tuple(options),
        _text(row["capacity_domain"], r"[a-z0-9][a-z0-9-]{0,63}", 64),
        _integer(row["capacity_policy_version"], _SAFE_VERSION),
    )


def _probe_address(value: object) -> str:
    address = _text(value, r"[0-9.]+", 15)
    parsed = IPv4Address(address)
    _need(str(parsed) == address and int(parsed) != 0)
    return address


def _export_probe(value: object) -> OperatorFixtureExportProbe:
    row = _object(value, frozenset({"server_ipv4", "client_ipv4", "server_fsid", "root_inode"}))
    return OperatorFixtureExportProbe(
        _probe_address(row["server_ipv4"]),
        _probe_address(row["client_ipv4"]),
        _text(row["server_fsid"], r"nfs4:[0-9a-f]{16}:[0-9a-f]{16}", 38),
        _integer(row["root_inode"], _MAX_INODE),
    )


def decode_operator_fixture_plan(raw: bytes) -> OperatorFixtureApproval:
    """Decode control or payload approval data without creating authority."""
    try:
        _need(type(raw) is bytes and 0 < len(raw) <= MAX_FIXTURE_PLAN_BYTES)
        value = json.loads(raw, object_pairs_hook=_unique)
        _need(type(value) is dict)
        version = value.get("schema_version")
        extra = {
            1: frozenset(),
            2: {_PAYLOAD_FIELD},
            _SELECTED_VERSION: {_SELECTED_FIELD},
            FIXTURE_EXPORT_PROBE_VERSION: {_PAYLOAD_FIELD, _EXPORT_PROBE_FIELD},
        }
        _need(type(version) is int and version in extra)
        row = _object(value, _FIELDS | extra[version])
        artifact_sha256 = None
        if _PAYLOAD_FIELD in row:
            artifact_sha256 = _text(row[_PAYLOAD_FIELD], r"[0-9a-f]{64}", 64)
        _need(row["backend_profile"] == BACKEND_PROFILE)
        bindings = row["bindings"]
        _need(type(bindings) is list and 1 <= len(bindings) <= 2)  # noqa: PLR2004 - two exports
        parsed = tuple(_binding(item) for item in cast("list[object]", bindings))
        selected_digest = None
        if version == _SELECTED_VERSION:
            selected_digest = _text(row[_SELECTED_FIELD], r"[0-9a-f]{64}", 64)
            _need(len(parsed) == 1)
        keys = tuple((item.server, item.export) for item in parsed)
        _need(keys == tuple(sorted(set(keys))))
        _need(len({(item.capacity_domain, item.capacity_policy_version) for item in parsed}) == 1)
        for left in parsed:
            for right in parsed:
                if left is not right and left.server == right.server:
                    _need(not Path(left.export).is_relative_to(Path(right.export)))
        limits = _object(
            row["limits"],
            frozenset(
                {
                    "max_bytes",
                    "max_files",
                    "max_attempts",
                    "max_custody_bytes",
                }
            ),
        )
        parsed_limits = OperatorFixtureLimits(
            _integer(limits["max_bytes"], MAX_FIXTURE_BYTES),
            _integer(limits["max_files"], MAX_FIXTURE_FILES),
            _integer(limits["max_attempts"], MAX_FIXTURE_ATTEMPTS),
            _integer(limits["max_custody_bytes"], MAX_FIXTURE_CUSTODY_BYTES),
        )
        export_probe = None
        if version == FIXTURE_EXPORT_PROBE_VERSION:
            _need(len(parsed) == 1)
            binding = parsed[0]
            _need((binding.server, binding.export) == (PORTABLE_SERVER, PORTABLE_EXPORT))
            _need(
                (binding.capacity_domain, binding.capacity_policy_version)
                == FIXTURE_EXPORT_PROBE_CAPACITY
            )
            _need(parsed_limits.max_attempts == parsed_limits.max_bytes == 1)
            export_probe = _export_probe(row[_EXPORT_PROBE_FIELD])
        return OperatorFixtureApproval(
            _text(row["plan_id"], r"[0-9a-f]{12}", 12),
            _text(row["boot_id"], r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", 36),
            BACKEND_PROFILE,
            _text(row["program_profile_sha256"], r"[0-9a-f]{64}", 64),
            _integer(row["service_uid"], _MAX_UID),
            _integer(row["service_gid"], _MAX_UID),
            parsed,
            parsed_limits,
            artifact_sha256,
            selected_digest,
            export_probe,
        )
    except (UnicodeError, ValueError, TypeError, RecursionError):
        raise OperatorFixturePlanError from None


def _paths(approval: OperatorFixtureApproval) -> tuple[Path, Path, Path]:
    name = "hfcache-stage3-fixture-" + approval.plan_id
    custody, managed = _CUSTODY_PARENT / name, Path("/run") / name / "managed"
    return custody, managed, custody / "fixture.lock"


def _payload_artifact_root(approval: OperatorFixtureApproval) -> Path:
    digest = _text(approval.payload_artifact_sha256, r"[0-9a-f]{64}", 64)
    return _paths(approval)[0] / "artifacts" / digest


def _host_facts() -> tuple[str, tuple[int, ...]]:
    _host_namespace()
    namespaces = []
    for name in ("pid", "mnt", "cgroup"):
        values = tuple(
            Path(f"/proc/{who}/ns/{name}").stat().st_ino for who in ("self", "thread-self", "1")
        )
        _need(len(set(values)) == 1)
        namespaces.append(values[0])
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    return boot, tuple(namespaces)


def _root_directory(info: os.stat_result, path: Path) -> None:
    _need(stat.S_ISDIR(info.st_mode) and info.st_uid == 0)
    _need(not info.st_mode & 0o022 or (path == _CUSTODY_PARENT and info.st_mode & stat.S_ISVTX))


def _root_plan_file(info: os.stat_result) -> None:
    _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1)
    _need(stat.S_IMODE(info.st_mode) in {0o400, 0o440})
    _need(0 < info.st_size <= MAX_FIXTURE_PLAN_BYTES)


@dataclass(frozen=True, slots=True)
class OperatorFixturePlanProof:
    """Captured inert host/file observations, never reconstructible authority."""

    plan_identity: tuple[int, ...]
    plan_ancestry: tuple[tuple[int, ...], ...]
    custody_ancestry: tuple[tuple[int, ...], ...]
    managed_ancestry: tuple[tuple[int, ...], ...]
    lock_identity: tuple[int, ...]
    namespaces: tuple[int, ...]


class ProtectedOperatorFixturePlan:
    """One Root PID's exact captured plan/layout; effects remain unavailable."""

    def __init__(self, path: Path) -> None:
        _need(os.getresuid() == (0, 0, 0))
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._failed = False
        self._uncertain_descriptors: tuple[int, ...] = ()
        self._active: OperatorFixtureLease | None = None
        self._token = object()
        try:
            self._path = _absolute(str(path))
            boot, self._namespaces = _host_facts()
            body, identity, ancestry = self._capture_plan()
            self._approval = decode_operator_fixture_plan(body)
            _need(boot == self.approval.boot_id)
            self._body, self._digest = body, hashlib.sha256(body).hexdigest()
            self._custody, self._managed, self._lock_path = _paths(self.approval)
            _need(not self._path.is_relative_to(self._managed) and self._path != self._lock_path)
            custody, managed, lock = self._layout()
            self._proof = OperatorFixturePlanProof(
                identity, ancestry, custody, managed, lock, self._namespaces
            )
            self.validate()
        except (OSError, ValueError):
            raise OperatorFixturePlanError from None

    @property
    def approval(self) -> OperatorFixtureApproval:
        return self._approval

    @property
    def digest(self) -> str:
        return self._digest

    @property
    def proof(self) -> OperatorFixturePlanProof:
        return self._proof

    @property
    def custody_path(self) -> Path:
        return self._custody

    @property
    def journal_directory(self) -> Path:
        return self._custody / "journal"

    @property
    def managed_base(self) -> Path:
        return self._managed

    @property
    def lock_path(self) -> Path:
        return self._lock_path

    def mountpoint(self, index: int) -> Path:
        """Derived inert binding locator only; no current or mounted proof."""
        _need(type(index) is int and 0 <= index < len(self.approval.bindings))
        return self.managed_base / ("binding-" + str(index))

    def _owner(self) -> None:
        # ADR181: never enter an inherited mutex in a fork copy.
        _need(os.getpid() == self._pid and os.getresuid() == (0, 0, 0))
        _need(not self._failed)

    def _retire(self, descriptors: list[int]) -> None:
        _need(len(set(descriptors)) == len(descriptors))
        _need(all(item >= 0 and item not in self._uncertain_descriptors for item in descriptors))
        failed = []
        for descriptor in reversed(descriptors):
            try:
                os.close(descriptor)
            except BaseException:  # noqa: BLE001 - any post-close exception leaves unknown custody
                failed.append(descriptor)
        if failed:
            self._failed = True
            self._uncertain_descriptors += tuple(failed)
            raise OperatorFixturePlanError

    def _walk(self, path: Path) -> tuple[int, tuple[tuple[int, ...], ...]]:
        descriptor = -1
        identities = []
        current = Path("/")
        try:
            _local(path)
            descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            for component in (None, *path.parts[1:]):
                if component is not None:
                    current /= component
                    child = os.open(
                        component,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                        dir_fd=descriptor,
                    )
                    previous, descriptor = descriptor, child
                    self._retire([previous])
                info = os.fstat(descriptor)
                _root_directory(info, current)
                identities.append(_stamp(info)[:5])
            _need(len({item[:2] for item in identities}) == len(identities))
        except BaseException as exc:
            if descriptor >= 0:
                self._retire([descriptor])
            if isinstance(exc, OSError | ValueError):
                raise OperatorFixturePlanError from None
            raise
        return descriptor, tuple(identities)

    def _capture_plan(self) -> tuple[bytes, tuple[int, ...], tuple[tuple[int, ...], ...]]:
        parent, ancestry = self._walk(self._path.parent)
        descriptors = [parent]
        try:
            descriptor = os.open(
                self._path.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                dir_fd=parent,
            )
            descriptors.append(descriptor)
            before = os.fstat(descriptor)
            _root_plan_file(before)
            body = _bounded(descriptor, MAX_FIXTURE_PLAN_BYTES)
            _need(len(body) == before.st_size)
            _need(_stamp(before) == _stamp(os.fstat(descriptor)))
            _need(
                _stamp(before)
                == _stamp(os.stat(self._path.name, dir_fd=parent, follow_symlinks=False))
            )
            return body, _stamp(before), ancestry
        finally:
            self._retire(descriptors)

    def _lock_info(self, info: os.stat_result) -> tuple[int, ...]:
        _need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        _need(stat.S_IMODE(info.st_mode) == _LOCK_MODE)
        _need((info.st_uid, info.st_gid) == (self.approval.service_uid, self.approval.service_gid))
        return _stamp(info)[:6]

    def _layout(
        self,
    ) -> tuple[tuple[tuple[int, ...], ...], tuple[tuple[int, ...], ...], tuple[int, ...]]:
        custody_fd, custody = self._walk(self.custody_path)
        descriptors = [custody_fd]
        try:
            managed_fd, managed = self._walk(self.managed_base)
            descriptors.append(managed_fd)
            _need(custody[-1][:2] not in {item[:2] for item in managed})
            _need(managed[-1][:2] not in {item[:2] for item in custody})
            _need(managed[-1][:2] not in {item[:2] for item in self._walk_plan_ancestry()})
            _local(self.lock_path)
            lock = self._lock_info(
                os.stat(self.lock_path.name, dir_fd=custody_fd, follow_symlinks=False)
            )
            return custody, managed, lock
        finally:
            self._retire(descriptors)

    def _walk_plan_ancestry(self) -> tuple[tuple[int, ...], ...]:
        descriptor, ancestry = self._walk(self._path.parent)
        self._retire([descriptor])
        return ancestry

    def validate(self) -> None:
        self._owner()
        with self._mutex:
            try:
                self._owner()
                _need(_host_facts() == (self.approval.boot_id, self._namespaces))
                body, identity, ancestry = self._capture_plan()
                _need(
                    (body, identity, ancestry)
                    == (self._body, self.proof.plan_identity, self.proof.plan_ancestry)
                )
                _need(
                    self._layout()
                    == (
                        self.proof.custody_ancestry,
                        self.proof.managed_ancestry,
                        self.proof.lock_identity,
                    )
                )
            except (OSError, ValueError):
                raise OperatorFixturePlanError from None

    @contextmanager
    def fixture_lock(self) -> Generator[OperatorFixtureLease]:
        self._owner()
        with self._mutex:
            self.validate()
            _need(self._active is None)
            parent, ancestry = self._walk(self.custody_path)
            descriptor = -1
            try:
                _need(ancestry == self.proof.custody_ancestry)
                descriptor = os.open(
                    self.lock_path.name,
                    os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=parent,
                )
                _need(self._lock_info(os.fstat(descriptor)) == self.proof.lock_identity)
                _need(
                    self._lock_info(
                        os.stat(self.lock_path.name, dir_fd=parent, follow_symlinks=False)
                    )
                    == self.proof.lock_identity
                )
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                lease = OperatorFixtureLease(self, descriptor, self._token)
                self._active = lease
                descriptor = -1  # Ownership transferred before any guard may fail.
            except (OSError, ValueError):
                raise OperatorFixturePlanError from None
            finally:
                self._retire(([descriptor] if descriptor >= 0 else []) + [parent])
        try:
            lease.validate()
            yield lease
        finally:
            lease._release()


class OperatorFixtureLease:
    """Exact live fixture OFD only; no archive, effect or stopped capability."""

    def __init__(self, plan: ProtectedOperatorFixturePlan, descriptor: int, token: object) -> None:
        _need(type(plan) is ProtectedOperatorFixturePlan and token is plan._token)
        plan._owner()
        self._plan, self._descriptor, self._pid = plan, descriptor, os.getpid()
        self._flags = fcntl.fcntl(descriptor, fcntl.F_GETFL)
        self._descriptor_flags = fcntl.fcntl(descriptor, fcntl.F_GETFD)
        _need(self._flags & os.O_ACCMODE == os.O_RDWR and self._flags & os.O_NONBLOCK)
        _need(self._descriptor_flags == fcntl.FD_CLOEXEC)
        self._active = True

    @property
    def plan(self) -> ProtectedOperatorFixturePlan:
        return self._plan

    def _owner(self) -> None:
        _need(os.getpid() == self._pid)
        self.plan._owner()
        _need(self._active and self.plan._active is self)

    @contextmanager
    def _guard(self, *, current: bool) -> Generator[None]:
        self._owner()
        with self.plan._mutex:
            try:
                self._owner()
                if current:
                    self.plan.validate()
                else:
                    _need(_host_facts() == (self.plan.approval.boot_id, self.plan.proof.namespaces))
                parent, ancestry = self.plan._walk(self.plan.custody_path)
                try:
                    _need(ancestry == self.plan.proof.custody_ancestry)
                    named = os.stat(self.plan.lock_path.name, dir_fd=parent, follow_symlinks=False)
                finally:
                    self.plan._retire([parent])
                held = os.fstat(self._descriptor)
                _need(fcntl.fcntl(self._descriptor, fcntl.F_GETFL) == self._flags)
                _need(fcntl.fcntl(self._descriptor, fcntl.F_GETFD) == self._descriptor_flags)
                _need(
                    self.plan._lock_info(held)
                    == self.plan._lock_info(named)
                    == self.plan.proof.lock_identity
                )
                fdinfo = os.open(
                    f"/proc/self/fdinfo/{self._descriptor}", os.O_RDONLY | os.O_CLOEXEC
                )
                try:
                    raw = _bounded(fdinfo, MAX_FDINFO_BYTES)
                finally:
                    self.plan._retire([fdinfo])
                _need(len(raw) <= MAX_FDINFO_BYTES)
                rows = re.findall(
                    rb"lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+WRITE\s+([1-9][0-9]*)\s+([0-9a-fA-F]+):([0-9a-fA-F]+):([1-9][0-9]*)\s+0\s+EOF",
                    raw,
                )
                _need(len(rows) == 1)
                pid, major, minor, inode = rows[0]
                _need(
                    (int(pid), int(major, 16), int(minor, 16), int(inode))
                    == (self._pid, os.major(held.st_dev), os.minor(held.st_dev), held.st_ino)
                )
                yield
            except (OSError, ValueError):
                raise OperatorFixturePlanError from None

    def validate(self) -> None:
        with self.commit_guard():
            pass

    def validate_retained(self) -> None:
        with self.retained_metadata_guard():
            pass

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        with self._guard(current=True):
            yield

    @contextmanager
    def retained_metadata_guard(self) -> Generator[None]:
        """Original held lock for metadata/stop, including a changed plan hold."""
        with self._guard(current=False):
            yield

    @contextmanager
    def borrow_descriptor(self, *, plan: ProtectedOperatorFixturePlan) -> Generator[int]:
        _need(plan is self.plan)
        with self.commit_guard():
            yield self._descriptor
            self.validate()

    def _release(self) -> None:
        self._owner()
        with self.plan._mutex:
            self._owner()
            descriptor, self._descriptor = self._descriptor, -1
            # No explicit LOCK_UN: inherited OFD pins must survive donor close.
            self.plan._retire([descriptor])
            self._active = False
            self.plan._active = None
