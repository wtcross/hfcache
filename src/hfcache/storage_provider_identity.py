"""Read-only target identity in an owned provider child (INV-026, ADR172/175).

This module is imported only after the provider drops payload privilege. It
does not mount, initialize, probe-write or declare Ready. NFS reads can block:
the parent must retain the child, slot and global interlocks until actual stop.
Neither parsing a request nor returning these facts grants mutation authority.
"""

import hashlib
import ipaddress
import os
import stat
import threading
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from hfcache.errors import SafetyError
from hfcache.models import ArchiveSentinel, load, serialize
from hfcache.paths import SENTINEL_NAME
from hfcache.storage_mounts import (
    MAX_MOUNTINFO_BYTES,
    MAX_NFS_VOLUME_BYTES,
    MountProofError,
    NfsMountProof,
    nfs_volume_id,
    parse_mountinfo,
    verify_nfs_mount,
)
from hfcache.storage_provider_contract import (
    storage_provider_archive_binding,
    storage_provider_mountpoint,
)
from hfcache.storage_provider_protocol import valid_filesystem_id

if TYPE_CHECKING:
    from collections.abc import Generator, Sequence

    from hfcache.storage_models import BoundStorageSpec, StorageProviderPolicy
    from hfcache.storage_mounts import MountRecord

MAX_SENTINEL_BYTES = 65536
_NFS_PORT = 2049
_VOLUME_TABLE = Path("/proc/self/net/nfsfs/volumes")
_HOST_VOLUME_TABLE = Path("/proc/1/net/nfsfs/volumes")
_PROJECTED_HOST_VOLUMES = Path("/etc/hfcache/storage-provider/kernel/nfs-volumes")


def _refuse(code: str = "HFMNT016") -> SafetyError:
    return SafetyError.single("Target identity is missing, unsafe, changed or unproved", code=code)


def _bounded_read(descriptor: int, maximum: int) -> bytes:
    chunks = []
    size = 0
    while block := os.read(descriptor, min(65536, maximum + 1 - size)):
        chunks.append(block)
        size += len(block)
        if size > maximum:
            raise _refuse()
    return b"".join(chunks)


def _mountinfo(path: Path) -> bytes:
    # Both paths are fixed local proc files, never request inputs or NFS paths.
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        return _bounded_read(descriptor, MAX_MOUNTINFO_BYTES)
    finally:
        os.close(descriptor)


class StorageIdentityScope(Protocol):
    """Exact immutable facts required for read-only qualification of either owner."""

    @property
    def spec(self) -> BoundStorageSpec: ...

    @property
    def policy(self) -> StorageProviderPolicy: ...

    @property
    def target_id(self) -> str: ...

    @property
    def digest(self) -> str: ...


def _views(request: StorageIdentityScope) -> tuple[NfsMountProof, NfsMountProof]:
    # Precondition: protected provider bootstrap has qualified the host PID
    # namespace. Container PID1 is not an independently proven host view.
    binding = storage_provider_archive_binding(request.spec, request.policy)
    point = storage_provider_mountpoint(request.spec, request.policy)
    host = verify_nfs_mount(
        parse_mountinfo(_mountinfo(Path("/proc/1/mountinfo"))),
        binding,
        point,
        allow_autofs_stack=request.target_id == "default",
    )
    executor = verify_nfs_mount(
        parse_mountinfo(_mountinfo(Path("/proc/self/mountinfo"))),
        binding,
        point,
        allow_autofs_stack=request.target_id == "default",
    )
    if (
        host.mount.device != executor.mount.device
        or host.mount.root != executor.mount.root
        or host.mount.source != executor.mount.source
        or _endpoint(host) != _endpoint(executor)
    ):
        raise _refuse()
    try:
        literal = str(ipaddress.ip_address(binding.server))
    except ValueError:
        literal = None  # Protected broker also qualifies DNS before realization.
    if literal is not None and literal != _endpoint(host):
        raise _refuse()
    return host, executor


def _open_root(path: Path) -> int:
    """Pin actual directory ancestry without realpath or symlink following."""
    # Traverse protected ancestors without asking to list them. The payload may
    # read the proved mount root while Landlock denies reads of its parents.
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open("/", os.O_PATH | flags)
    try:
        for part in path.parts[1:]:
            child = os.open(part, os.O_PATH | flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return os.open(".", os.O_RDONLY | flags, dir_fd=descriptor)
    finally:
        os.close(descriptor)


def _file_identity(observed: os.stat_result) -> tuple[int, ...]:
    return (
        observed.st_dev,
        observed.st_ino,
        observed.st_mode,
        observed.st_nlink,
        observed.st_size,
        observed.st_mtime_ns,
        observed.st_ctime_ns,
    )


def _sentinel(root: int, archive_id: str) -> tuple[str, str]:
    try:
        descriptor = os.open(
            SENTINEL_NAME,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=root,
        )
    except FileNotFoundError:
        raise _refuse(code="HFMNT005") from None
    except OSError:
        raise _refuse(code="HFMNT015") from None
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise _refuse(code="HFMNT015")
        if not 0 < before.st_size <= MAX_SENTINEL_BYTES:
            raise _refuse(code="HFMNT006")
        raw = _bounded_read(descriptor, MAX_SENTINEL_BYTES)
        named = os.stat(SENTINEL_NAME, dir_fd=root, follow_symlinks=False)
        if (
            len(raw) != before.st_size
            or _file_identity(before) != _file_identity(os.fstat(descriptor))
            or _file_identity(before) != _file_identity(named)
        ):
            raise _refuse(code="HFMNT006")
        sentinel = load(ArchiveSentinel, raw, error=SafetyError, code="HFMNT006")
        if sentinel.archive_id != archive_id:
            raise _refuse(code="HFMNT007")
        return sentinel.archive_id, hashlib.sha256(raw).hexdigest()
    finally:
        os.close(descriptor)


def _endpoint(proof: NfsMountProof) -> str:
    values = [
        option.removeprefix("addr=")
        for option in proof.mount.super_options
        if option.startswith("addr=")
    ]
    if len(values) != 1:
        raise _refuse()
    try:
        return str(ipaddress.ip_address(values[0]))
    except ValueError:
        raise _refuse() from None


@dataclass(frozen=True, slots=True)
class StoragePhysicalIdentity:
    """Observed physical seam; neither FSID nor export implies free capacity."""

    target_id: str
    archive_id: str
    endpoint: str
    filesystem_id: str
    root_inode: int


def legacy_identity_inventory(owners: Sequence[StoragePhysicalIdentity]) -> bool:
    """Choose the recorded comparison scheme, refusing incomparable inventories."""
    if any(not valid_filesystem_id(row.filesystem_id, canonical_legacy=False) for row in owners):
        raise _refuse(code="HFMNT017")
    schemes = {owner.filesystem_id.startswith("0x") for owner in owners}
    if len(schemes) > 1:
        raise _refuse(code="HFMNT017")
    return True in schemes


def _volume_source(proof: NfsMountProof) -> tuple[bytes, bytes]:
    mount = proof.mount
    address = ipaddress.ip_address(_endpoint(proof))
    device = f"{mount.device[0]}:{mount.device[1]}".encode("ascii")
    protocols = {opt for opt in mount.super_options if opt.startswith("proto=")}
    ports = {opt for opt in mount.super_options if opt.startswith("port=")}
    permitted = (
        {"proto=tcp", "proto=tcp6"} if isinstance(address, ipaddress.IPv6Address) else {"proto=tcp"}
    )
    if (
        mount.filesystem_type != "nfs4"
        or len(protocols) != 1
        or not protocols <= permitted
        or ports - {f"port={_NFS_PORT}"}
    ):
        raise _refuse()
    return address.packed.hex().encode("ascii"), device


def _volume_id(table: bytes, source: tuple[bytes, bytes]) -> str:
    try:
        return nfs_volume_id(table, source)
    except MountProofError:
        raise _refuse() from None


def _read_volume_table() -> bytes:
    return _read_proc_volumes(_VOLUME_TABLE)


def _read_host_volume_table() -> bytes:
    # Native job enrollment separately proves the initial PID namespace. The
    # offline verifier may have its own network namespace and no NFS client there.
    try:
        return _read_proc_volumes(_HOST_VOLUME_TABLE)
    except FileNotFoundError, PermissionError:
        return _read_projected_host_volumes()


def _host_volume_projection() -> tuple[MountRecord, MountRecord]:
    rows = parse_mountinfo(_mountinfo(Path("/proc/self/mountinfo")))
    matches = [row for row in rows if row.mount_point == _PROJECTED_HOST_VOLUMES]
    if len(matches) != 1:
        raise _refuse()
    row = matches[0]
    host_rows = parse_mountinfo(_mountinfo(Path("/proc/1/mountinfo")))
    host_proc = [item for item in host_rows if item.mount_point == Path("/proc")]
    if (
        len(host_proc) != 1
        or host_proc[0].filesystem_type != "proc"
        or host_proc[0].source != "proc"
        or str(host_proc[0].root) != "/"
        or any(
            item.mount_point.is_relative_to("/proc")
            and item.mount_point != Path("/proc")
            and _HOST_VOLUME_TABLE.is_relative_to(item.mount_point)
            for item in host_rows
        )
    ):
        raise _refuse()
    if (
        row.filesystem_type != "proc"
        or row.source != "proc"
        or str(row.root) != "/1/net/nfsfs/volumes"
        or row.device != host_proc[0].device
        or not {"ro", "nosuid", "nodev", "noexec"}.issubset(row.options)
        or "rw" in row.options
        or row.optional_fields
    ):
        raise _refuse()
    return row, host_proc[0]


def _read_projected_host_volumes() -> bytes:
    # The manager supplies the original kernel file as a read-only private mount.
    # A same-named regular file or a bind of another task's network table refuses.
    mount, host = _host_volume_projection()
    descriptor = os.open(
        _PROJECTED_HOST_VOLUMES, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    )
    try:
        _require_descriptor_mount(descriptor, mount.mount_id)
        held = os.fstat(descriptor)
        try:
            original = _HOST_VOLUME_TABLE.stat(follow_symlinks=False)
        except FileNotFoundError, PermissionError:
            original = None
        host_device = os.makedev(*host.device)
        # A private procfs superblock in the same PID namespace has its own
        # device. Its corresponding kernel entry still has the same inode number.
        if original is not None and (
            original.st_dev not in {host_device, Path("/proc/self/mountinfo").stat().st_dev}
            or original.st_ino != held.st_ino
            or original.st_mode != held.st_mode
            or original.st_uid != held.st_uid
        ):
            raise _refuse()
        table = _read_volume_descriptor(descriptor, device=host_device)
        _require_descriptor_mount(descriptor, mount.mount_id)
        if (
            _host_volume_projection() != (mount, host)
            or not os.path.samestat(held, _PROJECTED_HOST_VOLUMES.stat(follow_symlinks=False))
            or (original is not None and not os.path.samestat(original, _HOST_VOLUME_TABLE.stat()))
        ):
            raise _refuse()
        return table
    finally:
        os.close(descriptor)


def _read_volume_descriptor(descriptor: int, *, device: int) -> bytes:
    info = os.fstat(descriptor)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != 0
        or info.st_mode & 0o222
        or info.st_dev != device
    ):
        raise _refuse()
    return _bounded_read(descriptor, MAX_NFS_VOLUME_BYTES)


def _read_proc_volumes(path: Path) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        return _read_volume_descriptor(
            descriptor, device=Path("/proc/self/mountinfo").stat().st_dev
        )
    finally:
        os.close(descriptor)


def _require_descriptor_mount(descriptor: int, mount_id: int) -> None:
    path = f"/proc/self/fdinfo/{descriptor}"
    info = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        raw = _bounded_read(info, 16384)
    finally:
        os.close(info)
    fields = [line.split() for line in raw.splitlines() if line.startswith(b"mnt_id:")]
    if fields != [[b"mnt_id:", str(mount_id).encode("ascii")]]:
        raise _refuse()


def _filesystem_id(
    descriptor: int,
    proofs: tuple[NfsMountProof, NfsMountProof],
    *,
    legacy: bool,
    host_network: bool = False,
) -> str:
    held = os.fstat(descriptor)
    device = os.major(held.st_dev), os.minor(held.st_dev)
    if any(proof.mount.device != device for proof in proofs):
        raise _refuse()
    if legacy:
        value = os.fstatvfs(descriptor).f_fsid
        if not 0 < value < 2**64:
            raise _refuse()
        return hex(value)
    source = _volume_source(proofs[0])
    if _volume_source(proofs[1]) != source:
        raise _refuse()
    _require_descriptor_mount(descriptor, proofs[1].mount.mount_id)
    with ExitStack() as pins:
        namespaces = {}
        for path in (Path("/proc/self/ns/mnt"), Path("/proc/self/ns/net")):
            pin = os.open(path, os.O_PATH | os.O_CLOEXEC)
            pins.callback(os.close, pin)
            namespaces[path] = os.fstat(pin)
            if not os.path.samestat(namespaces[path], path.stat()):
                raise _refuse()
        read_volumes = _read_host_volume_table if host_network else _read_volume_table
        first = _volume_id(read_volumes(), source)
        if (
            first != _volume_id(read_volumes(), source)
            or not os.path.samestat(held, os.fstat(descriptor))
            or any(
                not os.path.samestat(original, path.stat()) for path, original in namespaces.items()
            )
        ):
            raise _refuse()
        _require_descriptor_mount(descriptor, proofs[1].mount.mount_id)
        return first


@dataclass(slots=True)
class _IdentityLease:
    """Process-local context custody, never reconstructible from a wire value."""

    descriptor: int
    owner_pid: int = field(default_factory=os.getpid)
    active: bool = True
    lock: threading.RLock = field(default_factory=threading.RLock)

    @contextmanager
    def borrow(self) -> Generator[int]:
        # Refuse a fork copy before touching a lock whose owning thread may
        # not exist in that child. The capability belongs to one process.
        if self.owner_pid != os.getpid():
            raise _refuse()
        with self.lock:
            if not self.active or self.owner_pid != os.getpid():
                raise _refuse()
            yield self.descriptor

    def invalidate(self) -> None:
        if self.owner_pid != os.getpid():
            self.active = False
            return
        with self.lock:
            self.active = False


def require_disjoint_target_identities(
    candidate: StoragePhysicalIdentity, others: Sequence[StoragePhysicalIdentity]
) -> None:
    """Refuse shared physical filesystems when root disjointness is unproved."""
    legacy = legacy_identity_inventory((candidate, *others))
    if any(
        other.target_id != candidate.target_id
        and (
            other.archive_id == candidate.archive_id
            # Endpoint spellings/addresses do not establish different servers.
            # Equal FSIDs are ambiguous even across endpoints; refuse rather
            # than assume independent roots from a second address (INV-026).
            or other.filesystem_id == candidate.filesystem_id
            or (legacy and int(other.filesystem_id, 16) == int(candidate.filesystem_id, 16))
        )
        for other in others
    ):
        raise _refuse(code="HFMNT017")


@dataclass(frozen=True, slots=True)
class InspectedStorageIdentity:
    """Identity only; the descriptor is valid solely inside its owning context."""

    request_digest: str
    root: Path
    _lease: _IdentityLease
    device: int
    physical: StoragePhysicalIdentity
    sentinel_sha256: str
    host_mount: NfsMountProof
    executor_mount: NfsMountProof
    host_network: bool = False

    @property
    def descriptor(self) -> int:
        with self._lease.borrow() as descriptor:
            return descriptor

    def evidence(self) -> dict[str, object]:
        """Private exact facts; public observation carries their digest only."""
        return {
            "request_digest": self.request_digest,
            "target_id": self.physical.target_id,
            "archive_id": self.physical.archive_id,
            "endpoint": self.physical.endpoint,
            "filesystem_id": self.physical.filesystem_id,
            "root_inode": str(self.physical.root_inode),
            "device": str(self.device),
            "sentinel_sha256": self.sentinel_sha256,
            "host_mount_id": self.host_mount.mount.mount_id,
            "executor_mount_id": self.executor_mount.mount.mount_id,
            "source": self.host_mount.mount.source,
            "mount_root": str(self.host_mount.mount.root),
            "host_options": self.host_mount.mount.options,
            "host_super_options": self.host_mount.mount.super_options,
            "executor_options": self.executor_mount.mount.options,
            "executor_super_options": self.executor_mount.mount.super_options,
        }

    @property
    def evidence_digest(self) -> str:
        return hashlib.sha256(
            b"hfcache-storage-identity-v1\0" + serialize(self.evidence()).encode()
        ).hexdigest()

    def revalidate(self, request: StorageIdentityScope) -> None:
        """Fresh mount and retained descriptor/sentinel checks before effects."""
        with self._lease.borrow() as descriptor:
            self._revalidate(request, descriptor)

    def _revalidate(self, request: StorageIdentityScope, descriptor: int) -> None:
        try:
            if self.request_digest != request.digest or _views(request) != (
                self.host_mount,
                self.executor_mount,
            ):
                raise _refuse()
            original = os.fstat(descriptor)
            current = _open_root(self.root)
            try:
                _require_descriptor_mount(current, self.executor_mount.mount.mount_id)
                named = os.fstat(current)
                if (original.st_dev, original.st_ino) != (
                    self.device,
                    self.physical.root_inode,
                ) or (named.st_dev, named.st_ino) != (self.device, self.physical.root_inode):
                    raise _refuse()
            finally:
                os.close(current)
            archive_id, digest = _sentinel(descriptor, request.spec.archive_id)
            if (
                archive_id != self.physical.archive_id
                or digest != self.sentinel_sha256
                or _filesystem_id(
                    descriptor,
                    (self.host_mount, self.executor_mount),
                    legacy=self.physical.filesystem_id.startswith("0x"),
                    host_network=self.host_network,
                )
                != self.physical.filesystem_id
                or _views(request) != (self.host_mount, self.executor_mount)
            ):
                raise _refuse()
        except MountProofError, OSError:
            raise _refuse() from None


@contextmanager
def inspect_storage_identity(
    request: StorageIdentityScope,
    *,
    legacy: bool = False,
    host_network: bool = False,
) -> Generator[InspectedStorageIdentity]:
    """Prove mounts before any target I/O, then pin and read exact identity.

    This synchronous function belongs to an owned child outside HTTP capacity.
    It never initializes a missing sentinel or performs writable semantic probes.
    """
    descriptor = -1
    lease = None
    try:
        try:
            host, executor = _views(request)
            endpoint = _endpoint(host)
            root = Path(storage_provider_mountpoint(request.spec, request.policy))
            descriptor = _open_root(root)
            observed = os.fstat(descriptor)
            if (os.major(observed.st_dev), os.minor(observed.st_dev)) != host.mount.device:
                raise _refuse()
            _require_descriptor_mount(descriptor, executor.mount.mount_id)
            archive_id, digest = _sentinel(descriptor, request.spec.archive_id)
            physical = StoragePhysicalIdentity(
                request.target_id,
                archive_id,
                endpoint,
                _filesystem_id(
                    descriptor, (host, executor), legacy=legacy, host_network=host_network
                ),
                observed.st_ino,
            )
            lease = _IdentityLease(descriptor)
            identity = InspectedStorageIdentity(
                request.digest,
                root,
                lease,
                observed.st_dev,
                physical,
                digest,
                host,
                executor,
                host_network,
            )
            identity.revalidate(request)
        except MountProofError, OSError:
            raise _refuse() from None
        yield identity
    finally:
        if lease is not None:
            lease.invalidate()
        if descriptor >= 0:
            os.close(descriptor)
