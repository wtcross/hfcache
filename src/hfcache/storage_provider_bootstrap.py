"""Protected provider inputs and original local lock custody (INV-026).

Python3.12 / standard-library bootstrap dependencies only. A protected launcher
must capture these modules before loading them; importing this source from a
service-owned checkout as root is never a supported launch profile. These
checks grant neither process-stop proof nor permission to initialize an archive.
"""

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

from hfcache.authority_guard import PRODUCTION_SELECTION_FILE, read_barrier
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, parse_mountinfo
from hfcache.storage_provider_protocol import (
    ProviderMessage,
    TrustedProviderScope,
    authorize_provider_control,
    authorize_provider_message,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_archive_lease_custody import _OriginalArchiveLeaseCustody
    from hfcache.storage_provider_protocol import AuthorizedProviderOperation

MAX_BOOTSTRAP_BYTES = 1048576
MAX_APPROVED_POLICIES = 256
MAX_PATH_BYTES = 4096
PROVIDER_SCHEMA_VERSION = 22
_INITIALIZATION_SCHEMAS = frozenset({18, 19, 20, 21, PROVIDER_SCHEMA_VERSION})
_SUPPORTED_PROVIDER_SCHEMAS = _INITIALIZATION_SCHEMAS | {17}
ARCHIVE_LOCK_MODE = 0o600
MAX_FDINFO_BYTES = 16384
_LOCAL_FILESYSTEMS = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_STAMP = (
    "st_dev",
    "st_ino",
    "st_mode",
    "st_uid",
    "st_gid",
    "st_nlink",
    "st_size",
    "st_mtime_ns",
    "st_ctime_ns",
)


class ProviderBootstrapError(ValueError):
    """Fixed, nonsecret reason; never report protected contents or host paths."""

    def __init__(self, reason: str = "provider-bootstrap-unverified") -> None:
        super().__init__(reason)


def _need(condition: object, reason: str = "provider-bootstrap-unverified") -> None:
    if not condition:
        raise ProviderBootstrapError(reason)


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return tuple(getattr(info, name) for name in _STAMP)


def _bounded(descriptor: int, maximum: int) -> bytes:
    data = bytearray()
    while len(data) <= maximum:
        part = os.read(descriptor, min(65536, maximum + 1 - len(data)))
        if not part:
            break
        data.extend(part)
    _need(0 < len(data) <= maximum)
    return bytes(data)


def _absolute(value: object) -> Path:
    _need(type(value) is str and 1 < len(value) <= MAX_PATH_BYTES)
    value = cast("str", value)
    _need(re.fullmatch(r"/[A-Za-z0-9_./-]+", value) is not None)
    path = Path(value)
    _need(str(path) == value and not {".", ".."}.intersection(path.parts))
    return path


def _directory(path: Path, *, owner_uid: int, search_only: bool = False) -> int:
    """No-follow ancestry; a sticky root-owned ancestor may contain a pinned leaf."""
    access = os.O_PATH if search_only else os.O_RDONLY
    flags = access | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open("/", flags)
    try:
        for component in path.parts[1:]:
            child = os.open(component, flags, dir_fd=descriptor)
            try:
                info = os.fstat(child)
                _need(info.st_uid in {0, owner_uid})
                _need(
                    not info.st_mode & 0o022
                    or (info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX))
                )
            except BaseException:
                os.close(child)
                raise
            os.close(descriptor)
            descriptor = child
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


@dataclass(frozen=True, slots=True)
class _CapturedFile:
    path: Path
    owner_uid: int
    body: bytes
    identity: tuple[int, ...]

    def validate(self) -> None:
        _need(_capture(self.path, owner_uid=self.owner_uid) == self)


def _capture(path: Path, *, owner_uid: int = 0) -> _CapturedFile:
    """The production caller always uses root; owner override is private test scope."""
    _local(path)
    parent = _directory(path.parent, owner_uid=owner_uid, search_only=True)
    descriptor = -1
    try:
        descriptor = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent
        )
        before = os.fstat(descriptor)
        _need(stat.S_ISREG(before.st_mode) and before.st_uid == owner_uid)
        _need(before.st_nlink == 1 and stat.S_IMODE(before.st_mode) in {0o400, 0o440, 0o600, 0o640})
        _need(0 < before.st_size <= MAX_BOOTSTRAP_BYTES)
        body = _bounded(descriptor, MAX_BOOTSTRAP_BYTES)
        _need(len(body) == before.st_size and _stamp(os.fstat(descriptor)) == _stamp(before))
        _need(_stamp(os.stat(path.name, dir_fd=parent, follow_symlinks=False)) == _stamp(before))
        return _CapturedFile(path, owner_uid, body, _stamp(before))
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        os.close(parent)


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _json(raw: bytes) -> dict[str, object]:
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_BOOTSTRAP_BYTES)
    try:
        value = json.loads(raw, object_pairs_hook=_unique)
        _need(type(value) is dict)
    except (UnicodeError, ValueError, RecursionError):
        raise ProviderBootstrapError from None
    else:
        return cast("dict[str, object]", value)


def _integer(value: object, *, minimum: int = 1) -> int:
    _need(type(value) is int and minimum <= value <= 2**63 - 1)
    return cast("int", value)


def _digest(value: object) -> str:
    _need(type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None)
    return cast("str", value)


def _text(value: object) -> str:
    _need(type(value) is str)
    return cast("str", value)


@dataclass(frozen=True, slots=True)
class ProviderBootstrapSettings:
    scope: TrustedProviderScope
    profile: str
    archive_mode: str
    service_uid: int
    service_gid: int
    runtime_directory: Path
    state_directory: Path
    archive_lock: Path
    archive_lock_device: int
    archive_lock_inode: int
    authority_marker: Path
    selection_digest: str
    boot_id: str
    host_pid_namespace: int
    host_mount_namespace: int


def decode_bootstrap(raw: bytes) -> ProviderBootstrapSettings:
    """Pure settings grammar; a parsed document alone has no privileged authority."""
    value = _json(raw)
    _need(
        set(value)
        == {
            "schema_version",
            "controller_id",
            "original_root",
            "original_archive_id",
            "approved_policies",
            "profile",
            "archive_mode",
            "service_uid",
            "service_gid",
            "runtime_directory",
            "state_directory",
            "archive_lock",
            "archive_lock_device",
            "archive_lock_inode",
            "authority_marker",
            "selection_digest",
            "boot_id",
            "host_pid_namespace",
            "host_mount_namespace",
        }
    )
    _need(type(value["schema_version"]) is int and value["schema_version"] == 1)
    profile, mode = _text(value["profile"]), _text(value["archive_mode"])
    _need(profile in {"native", "rootless"})
    _need(mode in {"guarded-readonly", "manual-writer"})
    policies = value["approved_policies"]
    _need(type(policies) is list and 1 <= len(policies) <= MAX_APPROVED_POLICIES)
    policies = cast("list[object]", policies)
    pairs = []
    for item in policies:
        _need(type(item) is dict and set(item) == {"version", "digest"})
        item = cast("dict[str, object]", item)
        pairs.append((_integer(item["version"]), _digest(item["digest"])))
    scope = TrustedProviderScope(
        _text(value["controller_id"]),
        _text(value["original_root"]),
        _text(value["original_archive_id"]),
        tuple(pairs),
    )
    # Reuse canonical UUID grammar for the boot identity without another parser.
    TrustedProviderScope(
        _text(value["boot_id"]), scope.original_root, scope.original_archive_id, ()
    )
    runtime, state = _absolute(value["runtime_directory"]), _absolute(value["state_directory"])
    archive_lock, marker = _absolute(value["archive_lock"]), _absolute(value["authority_marker"])
    paths = (runtime, state, archive_lock, marker, Path(scope.original_root))
    _need(
        all(
            not a.is_relative_to(b) and not b.is_relative_to(a)
            for index, a in enumerate(paths)
            for b in paths[index + 1 :]
        )
    )
    return ProviderBootstrapSettings(
        scope,
        profile,
        mode,
        _integer(value["service_uid"]),
        _integer(value["service_gid"]),
        runtime,
        state,
        archive_lock,
        _integer(value["archive_lock_device"]),
        _integer(value["archive_lock_inode"]),
        marker,
        _digest(value["selection_digest"]),
        _text(value["boot_id"]),
        _integer(value["host_pid_namespace"]),
        _integer(value["host_mount_namespace"]),
    )


def _local(path: Path) -> None:
    """Prove a local mount from proc before traversing any protected ordinary path."""
    with Path("/proc/self/mountinfo").open("rb") as stream:
        raw = stream.read(MAX_MOUNTINFO_BYTES + 1)
    _require_local_mount(path, raw)


def _require_local_mount(path: Path, raw: bytes) -> None:
    records = parse_mountinfo(raw)
    ancestors = [row for row in records if path.is_relative_to(row.mount_point)]
    _need(bool(ancestors))
    depth = max(len(row.mount_point.parts) for row in ancestors)
    visible = [row for row in ancestors if len(row.mount_point.parts) == depth]
    _need(len(visible) == 1)
    _need(len({row.mount_point for row in ancestors}) == len(ancestors))
    _need(all(row.filesystem_type in _LOCAL_FILESYSTEMS for row in ancestors))
    by_id = {row.mount_id: row for row in records}
    lineage: set[int] = set()
    current = visible[0].mount_id
    while current in by_id:
        _need(current not in lineage)
        lineage.add(current)
        current = by_id[current].parent_id
    # A deeper lexical mount can be hidden by an unrelated ancestor overmount.
    # Its old mountinfo row is not proof of the path the kernel will traverse.
    _need(all(row.mount_id in lineage for row in ancestors))


def _host_namespace(settings: ProviderBootstrapSettings | None = None) -> None:
    """Qualify this foundation's host view before ordinary protected path I/O.

    Private mount namespaces, including service confinement views, require a
    separately qualified future launcher and are deliberately refused here.
    """
    _require_host_namespace_numbers(settings)
    uid_map = Path("/proc/self/uid_map").read_text()
    boot_id = Path("/proc/sys/kernel/random/boot_id").read_text() if settings is not None else None
    _require_host_proc_views(uid_map, boot_id, settings)


def _require_host_namespace_numbers(settings: ProviderBootstrapSettings | None) -> None:
    _need(os.getresuid() == (0, 0, 0), "provider-root-launch-required")
    # /proc/self names the thread-group leader. A broker thread must prove its
    # own view as well, even when its leader remains in the approved host view.
    own_pid = Path("/proc/self/ns/pid").stat().st_ino
    host_pid = Path("/proc/1/ns/pid").stat().st_ino
    thread_pid = Path("/proc/thread-self/ns/pid").stat().st_ino
    own_mount = Path("/proc/self/ns/mnt").stat().st_ino
    host_mount = Path("/proc/1/ns/mnt").stat().st_ino
    thread_mount = Path("/proc/thread-self/ns/mnt").stat().st_ino
    _need(thread_pid == own_pid == host_pid and thread_mount == own_mount == host_mount)
    if settings is not None:
        _need(own_pid == settings.host_pid_namespace)
        _need(own_mount == settings.host_mount_namespace)


def _require_host_proc_views(
    uid_map: str, boot_id: str | None, settings: ProviderBootstrapSettings | None
) -> None:
    _need(uid_map.split() == ["0", "0", "4294967295"])
    if settings is not None:
        _need(boot_id is not None and boot_id.strip() == settings.boot_id)


def _selected_marker(raw: bytes, settings: ProviderBootstrapSettings) -> None:
    marker = _json(raw)
    _need(
        set(marker)
        == {"schema_version", "phase", "transition_id", "selection", "restore_id", "execution_id"}
    )
    _need(type(marker["schema_version"]) is int and marker["schema_version"] == 1)
    _need(marker["phase"] == "selected" and marker["restore_id"] is None)
    _need(re.fullmatch(r"[a-f0-9]{32}", _text(marker["transition_id"])) is not None)
    if marker["execution_id"] is not None:
        _need(re.fullmatch(r"[a-f0-9]{32}", _text(marker["execution_id"])) is not None)
    selection = marker["selection"]
    _need(type(selection) is dict)
    selection = cast("dict[str, object]", selection)
    _need(
        set(selection)
        == {
            "archive_id",
            "controller_id",
            "lock_inode",
            "bootstrap_digest",
            "generation",
            "schema_version",
            "verification_digest",
        }
    )
    _need(selection["controller_id"] == settings.scope.controller_id)
    _need(selection["archive_id"] == settings.scope.original_archive_id)
    _need(
        type(selection["schema_version"]) is int
        and selection["schema_version"] in _SUPPORTED_PROVIDER_SCHEMAS
    )
    _digest(selection["bootstrap_digest"])
    _digest(selection["verification_digest"])
    _need(re.fullmatch(r"[a-f0-9]{32}", _text(selection["generation"])) is not None)
    lock_inode = _text(selection["lock_inode"])
    _need(re.fullmatch(r"[1-9][0-9]{0,19}", lock_inode) is not None)
    _need(int(lock_inode) <= 2**64 - 1)
    canonical = json.dumps(selection, sort_keys=True, separators=(",", ":")).encode()
    _need(hashlib.sha256(canonical).hexdigest() == settings.selection_digest)


_DISPOSABLE_STATE = Path("/opt/hfcache-stg003-rootless-fixture/state")
_DISPOSABLE_BOOTSTRAP = _DISPOSABLE_STATE / "bootstrap.json"
_STOCK_BOOTSTRAP = Path("/etc/hfcache/storage-provider/bootstrap.json")


@dataclass(frozen=True, slots=True)
class _RegistrationHostNamespaces:
    """Original PID1 namespaces supplied to this particular protected registration process."""

    owner: int
    pid: int
    mnt: int

    @classmethod
    def capture(cls) -> _RegistrationHostNamespaces:
        from hfcache.host_protocol import _require_manager_broker  # noqa: PLC0415

        _require_manager_broker()
        names = os.environ.get("LISTEN_FDNAMES", "").split(":")
        _need(os.environ.get("LISTEN_PID") == str(os.getpid()))
        _need(os.environ.get("LISTEN_FDS") == str(len(names)) and len(names) == len(set(names)))
        _need({"custody-host-pidns", "custody-host-mountns"}.issubset(names))
        slots = [3 + names.index(role) for role in ("custody-host-pidns", "custody-host-mountns")]
        for descriptor in slots:
            os.set_inheritable(descriptor, False)  # noqa: FBT003 - systemd passes inheritable FDs
        return cls(os.getpid(), *slots)

    def validate(self, settings: ProviderBootstrapSettings | None) -> None:
        _need(os.getresuid() == os.getresgid() == (0, 0, 0) and self.owner == os.getpid())
        for name, fd in (("pid", self.pid), ("mnt", self.mnt)):
            flags = fcntl.fcntl(fd, fcntl.F_GETFL)
            _need(not flags & os.O_PATH and flags & os.O_ACCMODE == os.O_RDONLY)
            _need(not os.get_inheritable(fd))
            info = os.fstat(fd)
            _need(stat.S_ISREG(info.st_mode))
            _need(Path(f"/proc/self/fd/{fd}").readlink() == Path(f"{name}:[{info.st_ino}]"))
            for view in ("self", "thread-self"):
                _need(os.path.samestat(info, Path(f"/proc/{view}/ns/{name}").stat()))
            if settings is not None:
                expected = (
                    settings.host_pid_namespace if name == "pid" else settings.host_mount_namespace
                )
                _need(info.st_ino == expected)
        boot = Path("/proc/sys/kernel/random/boot_id").read_text() if settings is not None else None
        _require_host_proc_views(Path("/proc/self/uid_map").read_text(), boot, settings)


class ProtectedProviderBootstrap:
    """Root-protected approvals plus the exact selected host/controller epoch."""

    _registration_view: _RegistrationHostNamespaces | None = None

    @classmethod
    def for_disposable_rootless_registration(cls) -> ProtectedProviderBootstrap:
        """Open the fixed registration-only host view in the protected system-manager broker."""
        return cls(_DISPOSABLE_BOOTSTRAP, _registration=True)

    @classmethod
    def for_stock_rootless_registration(cls) -> ProtectedProviderBootstrap:
        """Bind the stock original and both manager namespaces without obtaining an effect lease."""
        from hfcache.authority_guard import attest_stock_marker  # noqa: PLC0415

        original = cls(_STOCK_BOOTSTRAP, _registration=True)
        attest_stock_marker(original.settings.service_gid)
        original.validate()
        return original

    def _namespace(self, settings: ProviderBootstrapSettings | None = None) -> None:
        if self._registration_view is None:
            _host_namespace(settings)
        else:
            self._registration_view.validate(settings)

    def __init__(self, path: Path, *, _registration: bool = False) -> None:
        if _registration:
            _need(path in {_DISPOSABLE_BOOTSTRAP, _STOCK_BOOTSTRAP})
            self._registration_view = _RegistrationHostNamespaces.capture()
        self._namespace()
        path = _absolute(str(path))
        _local(path)
        self._file = _capture(path)
        self.settings = decode_bootstrap(self._file.body)
        self._namespace(self.settings)
        if self._registration_view is not None:
            _need(
                self.settings.profile == "rootless"
                and self.settings.archive_mode == "manual-writer"
            )
            if path == _STOCK_BOOTSTRAP:
                _need(self.settings.authority_marker == PRODUCTION_SELECTION_FILE)
                _need(self.settings.scope.original_root == "/srv/hfcache")
                _need(self.settings.archive_lock == Path("/run/hfcache/hfcache.lock"))
                _need(self.settings.runtime_directory == Path("/run/hfcache-storage-provider"))
                _need(self.settings.state_directory == Path("/var/lib/hfcache-storage-provider"))
            else:
                _need(self.settings.authority_marker == _DISPOSABLE_STATE / "authority.json")
        _local(self.settings.authority_marker)
        self._barrier = read_barrier(self.settings.authority_marker)
        _need(self._barrier is not None)
        self.validate()

    def validate_protected_inputs(self) -> None:
        """Qualify metadata custody only; a holding marker grants no new effect."""
        settings = self.settings
        self._namespace(settings)
        self._file.validate()

    def validate(self) -> None:
        self.validate_protected_inputs()
        settings = self.settings
        barrier = self._barrier
        if barrier is None:
            raise ProviderBootstrapError
        _local(settings.authority_marker)
        barrier.validate()
        _selected_marker(barrier.body, settings)

    def supports_registered_initialization(self) -> bool:
        """Check the selected schema supports durable existing-child refusals."""
        marker = json.loads(self.admission_epoch())
        return marker["selection"]["schema_version"] in _INITIALIZATION_SCHEMAS

    def admission_epoch(self) -> bytes:
        """Retain exact selected provenance; bytes cannot reconstruct permission."""
        self.validate()
        barrier = self._barrier
        if barrier is None:
            raise ProviderBootstrapError
        return barrier.body

    def authorize(self, message: ProviderMessage) -> AuthorizedProviderOperation:
        _need(self._registration_view is None)
        self.validate()
        _need(self.settings.archive_mode == "manual-writer", "provider-write-profile-required")
        operation = authorize_provider_message(message, self.settings.scope)
        if message.request is not None:
            base = Path(message.request.managed_mount_base)
            protected = (
                self._file.path,
                self.settings.runtime_directory,
                self.settings.state_directory,
                self.settings.archive_lock,
                self.settings.authority_marker,
                Path(self.settings.scope.original_root),
            )
            _need(
                all(
                    not base.is_relative_to(path) and not path.is_relative_to(base)
                    for path in protected
                )
            )
        return operation

    def authorize_control(self, message: ProviderMessage) -> AuthorizedProviderOperation:
        """Internal init parent scope, retaining all ordinary bootstrap checks."""
        self.authorize(message)
        return authorize_provider_control(message, self.settings.scope)

    @contextmanager
    def mutation_lock(self) -> Generator[ProviderArchiveLease]:
        """Noncreating, nonblocking original flock; a guard owner always wins."""
        from hfcache.storage_provider_archive_lease_custody import (  # noqa: PLC0415
            _OriginalArchiveLeaseCustody,
        )

        _need(self._registration_view is None)
        owner = _OriginalArchiveLeaseCustody(self)
        try:
            yield owner.acquire()
        finally:
            owner.finish()


def _require_flock(raw: bytes, info: os.stat_result, pid: int) -> None:
    _need(len(raw) <= MAX_FDINFO_BYTES)
    locks = re.findall(
        rb"lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+WRITE\s+([1-9][0-9]*)\s+"
        rb"([0-9a-fA-F]+):([0-9a-fA-F]+):([1-9][0-9]*)\s+0\s+EOF",
        raw,
    )
    _need(len(locks) == 1)
    donor, major, minor, inode = locks[0]
    _need(
        (int(donor), int(major, 16), int(minor, 16), int(inode))
        == (pid, os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)
    )


class ProviderArchiveLease:
    """Live process-local original flock. Never serialize or infer child stop."""

    def __init__(
        self,
        bootstrap: ProtectedProviderBootstrap,
        descriptor: int,
        identity: tuple[int, ...],
        parent_identity: tuple[int, ...],
    ) -> None:
        self._bootstrap, self._descriptor, self._identity = bootstrap, descriptor, identity
        self._parent_identity = parent_identity
        self._pid, self._active = os.getpid(), True
        self._lock = threading.RLock()
        self._custody: _OriginalArchiveLeaseCustody | None = None

    def _require_owned_release(self) -> None:
        """Pure metadata gate for the serial coordinator's one close attempt."""
        owner = self._custody
        if owner is None:
            reason = "provider-lock-owner-unverified"
            raise ProviderBootstrapError(reason)
        owner.require_release(self)

    def _require_known_close(self) -> None:
        """Confirm this exact managed owner closed, after its context exits."""
        owner = self._custody
        if owner is None:
            reason = "provider-lock-owner-unverified"
            raise ProviderBootstrapError(reason)
        owner.require_closed(self)

    def _expire(self) -> None:
        if os.getpid() != self._pid:
            self._active = False
            return
        with self._lock:
            self._active = False

    @contextmanager
    def _guard(self, *, selected: bool) -> Generator[None]:
        _need(os.getpid() == self._pid, "provider-lock-expired")
        if self._custody is not None:
            with self._custody.guard(self, selected=selected):
                yield
            return
        with self._lock:
            _need(self._active, "provider-lock-expired")
            if selected:
                self._bootstrap.validate()
            else:
                self._bootstrap.validate_protected_inputs()
            path = self._bootstrap.settings.archive_lock
            _local(path)
            parent = _directory(path.parent, owner_uid=self._bootstrap.settings.service_uid)
            try:
                _need(_stamp(os.fstat(parent))[:5] == self._parent_identity)
                named = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            finally:
                os.close(parent)
            held = os.fstat(self._descriptor)
            # Holder diagnostics may legitimately change length/times. Physical
            # original inode, ownership, mode and link count must remain exact.
            _need(_stamp(held)[:6] == self._identity[:6] == _stamp(named)[:6])
            with Path(f"/proc/self/fdinfo/{self._descriptor}").open("rb") as stream:
                raw = stream.read(MAX_FDINFO_BYTES + 1)
            _require_flock(raw, held, self._pid)
            yield

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        with self._guard(selected=True):
            yield

    @contextmanager
    def retained_metadata_guard(self) -> Generator[None]:
        """Original live flock for observation/stop only, including authority holds.

        This never authorizes admission, launch or archive I/O. A held selected
        barrier must not prevent draining the already owned kernel cohort.
        """
        with self._guard(selected=False):
            yield

    def validate_retained(self) -> None:
        with self.retained_metadata_guard():
            pass

    def validate(self) -> None:
        with self.commit_guard():
            pass

    @contextmanager
    def borrow_descriptor(self, *, bootstrap: ProtectedProviderBootstrap) -> Generator[int]:
        """Lend the original flock to a protected launcher without transferring ownership.

        A child inheriting this open description does not become the kernel lock
        donor. The launcher must retain this lease and join/fence its actual cohort
        before releasing it; returning from this context grants no stopped proof.
        """
        _need(bootstrap is self._bootstrap, "provider-lock-expired")
        with self.commit_guard():
            yield self._descriptor
            self.validate()

    @property
    def lock_parent_identity(self) -> tuple[int, ...]:
        """Pinned dev/inode/mode/uid/gid facts; never a reconstructed capability."""
        self.validate()
        return self._parent_identity
