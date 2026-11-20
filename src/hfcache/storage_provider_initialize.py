"""Owned-new-child initialization under live provider custody (INV-026, ADR175).

The protected broker owns mount realization, creator drain, control release and
the constructor-only creation capability. These unprivileged phases neither
mount nor grant Ready, SQL completion or stopped-process authority. A creation
receipt is bounded evidence, never permission to initialize an existing root.
"""

# ruff: noqa: SLF001 - share the existing no-follow/proc/endpoint identity reader.

import hashlib
import ipaddress
import json
import os
import re
import secrets
import stat
from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Protocol, overload, runtime_checkable

from pydantic import ValidationError

from hfcache import archive
from hfcache import storage_provider_identity as identity_io
from hfcache.errors import SafetyError
from hfcache.library_models import ProductPolicyView
from hfcache.models import serialize
from hfcache.paths import ArchiveLayout
from hfcache.storage_mounts import MountProofError, NfsMountProof, parse_mountinfo, verify_nfs_mount
from hfcache.storage_provider_child_guard import InheritedProviderValidationGuard
from hfcache.storage_provider_contract import (
    StorageProviderRequest,
    storage_provider_archive_binding,
    storage_provider_mountpoint,
)
from hfcache.storage_provider_identity import (
    StoragePhysicalIdentity,
    inspect_storage_identity,
    legacy_identity_inventory,
    require_disjoint_target_identities,
)
from hfcache.storage_provider_initialization_refusal import (
    ExistingChildEvidenceError,
    ExistingChildFacts,
    bind_existing_child,
)
from hfcache.storage_provider_payload import (
    ProviderValidationGuard,
    storage_validation_inventory_digest,
    storage_validation_policy_digest,
)
from hfcache.storage_provider_protocol import MAX_EVIDENCE_BYTES, valid_filesystem_id

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from contextlib import AbstractContextManager

    from hfcache.storage_provider_intake import ProviderExecutionIntake

_CREATION_DOMAIN = b"hfcache-storage-created-child-v1\0"
_INITIALIZATION_DOMAIN = b"hfcache-storage-initialization-v1\0"
_ROOT_MODE = 0o750
_NUMBER_LIMIT = 2**64
_TEXT_LIMIT = 4096


def _refuse(code: str = "HFMNT016") -> SafetyError:
    return SafetyError.single(
        "New archive creation identity or live custody is unproved", code=code
    )


def _canonical(value: object) -> bytes:
    raw = serialize(value).encode()
    if len(raw) > MAX_EVIDENCE_BYTES:
        raise _refuse()
    return raw


@dataclass(frozen=True, slots=True)
class CreatedArchiveChild:
    """Closed creation facts for protected journal/phase binding, not a capability."""

    operation_id: str
    request_digest: str
    target_id: str
    archive_id: str
    parent_mountpoint: str
    parent_source: str
    archive_subdirectory: str
    creation_nonce: str
    endpoint: str
    filesystem_id: str
    parent_device: int
    parent_inode: int
    child_inode: int
    child_uid: int
    child_gid: int
    child_ctime_ns: int
    child_mtime_ns: int
    parent_host_mount_id: int
    parent_executor_mount_id: int
    schema_version: int = 1

    @property
    def evidence(self) -> bytes:
        return _canonical(asdict(self))

    @property
    def digest(self) -> str:
        return hashlib.sha256(_CREATION_DOMAIN + self.evidence).hexdigest()

    @classmethod
    def from_evidence(cls, raw: bytes) -> CreatedArchiveChild:
        """Parse only canonical bounded facts; successful parsing grants no custody."""
        try:
            if type(raw) is not bytes or not 0 < len(raw) <= MAX_EVIDENCE_BYTES:
                raise _refuse()
            value = json.loads(raw)
            if type(value) is not dict or set(value) != {f.name for f in fields(cls)}:
                raise _refuse()
            numbers = {
                "schema_version",
                "parent_device",
                "parent_inode",
                "child_inode",
                "child_uid",
                "child_gid",
                "child_ctime_ns",
                "child_mtime_ns",
                "parent_host_mount_id",
                "parent_executor_mount_id",
            }
            for key, item in value.items():
                if key in numbers:
                    if type(item) is not int or not 0 <= item < _NUMBER_LIMIT:
                        raise _refuse()
                elif type(item) is not str or not 0 < len(item.encode()) <= _TEXT_LIMIT:
                    raise _refuse()
            if (
                value["schema_version"] != 1
                or not all(value[k] for k in numbers - {"child_uid", "child_gid"})
                or any(
                    re.fullmatch(r"[0-9a-f]{64}", value[k]) is None
                    for k in ("request_digest", "creation_nonce")
                )
                or not valid_filesystem_id(value["filesystem_id"], canonical_legacy=False)
                or str(ipaddress.ip_address(value["endpoint"])) != value["endpoint"]
                or _canonical(value) != raw
            ):
                raise _refuse()
            return cls(**value)
        except ValueError, TypeError, UnicodeError, RecursionError:
            raise _refuse() from None


@runtime_checkable
class ArchiveCreationCustody(Protocol):
    """Live protected creator-drain/control-release proof for one exact receipt.

    The broker supplies this capability only after the original creator cohort
    stopped and parent control released. validate checks those facts and the
    protected final-phase binding; commit_guard retains that actual custody.
    Neither receipt bytes nor a JSON boolean can construct this authority.
    """

    @property
    def operation_id(self) -> str: ...

    @property
    def request_digest(self) -> str: ...

    @property
    def creation_evidence(self) -> bytes: ...

    @property
    def creation_digest(self) -> str: ...

    def validate(self) -> None: ...

    def commit_guard(self) -> AbstractContextManager[None]: ...


@dataclass(frozen=True, slots=True)
class ProviderInitializationResult:
    """A completed sentinel transaction; semantic Ready validation is separate."""

    initialization: archive.InitializationResult
    candidate_identity: StoragePhysicalIdentity
    evidence: bytes

    @property
    def evidence_digest(self) -> str:
        return hashlib.sha256(_INITIALIZATION_DOMAIN + self.evidence).hexdigest()


def _request(request: StorageProviderRequest) -> StorageProviderRequest:
    try:
        request = StorageProviderRequest.model_validate_json(request.model_dump_json())
        binding = request.policy.binding(request.spec.binding_id)
        if (
            request.action != "initialize"
            or request.target_id == "default"
            or request.spec.original_root is not None
            or not binding.allow_initialization
            or binding.archive_subdirectory is None
        ):
            raise _refuse(code="HFMNT010")
    except AttributeError, ValueError, TypeError, ValidationError:
        raise _refuse(code="HFMNT010") from None
    return request


def storage_initialization_control_mountpoint(request: StorageProviderRequest) -> Path:
    """Pure derivation agreeing with protected authorize_provider_control (ADR175)."""
    request = _request(request)
    return Path(request.policy.managed_mount_base) / (".provider-control-" + request.target_id)


def _guard(
    request: StorageProviderRequest,
    guard: ProviderValidationGuard,
    others: tuple[StoragePhysicalIdentity, ...],
) -> None:
    policy = ProductPolicyView(
        version=request.product_policy_version, policy=request.product_policy
    )
    if (
        not isinstance(guard, ProviderValidationGuard)
        or guard.operation_id != request.operation_id
        or guard.request_digest != request.digest
        or guard.validation_policy_digest != storage_validation_policy_digest(policy)
        or guard.inventory_digest != storage_validation_inventory_digest(others)
    ):
        raise _refuse(code="HFMNT010")
    guard.validate()


def _views(
    request: StorageProviderRequest, *, control: bool
) -> tuple[NfsMountProof, NfsMountProof]:
    binding = (
        request.policy.binding(request.spec.binding_id).nfs
        if control
        else storage_provider_archive_binding(request.spec, request.policy)
    )
    point = (
        storage_initialization_control_mountpoint(request)
        if control
        else Path(storage_provider_mountpoint(request.spec, request.policy))
    )
    try:
        host, executor = (
            verify_nfs_mount(
                parse_mountinfo(identity_io._mountinfo(Path(path))), binding, str(point)
            )
            for path in ("/proc/1/mountinfo", "/proc/self/mountinfo")
        )
        if (
            host.mount.device != executor.mount.device
            or host.mount.source != executor.mount.source
            or host.mount.root != executor.mount.root
            or identity_io._endpoint(host) != identity_io._endpoint(executor)
        ):
            raise _refuse()
        try:
            literal = str(ipaddress.ip_address(binding.server))
        except ValueError:
            literal = None
        if literal is not None and literal != identity_io._endpoint(host):
            raise _refuse()
    except MountProofError, OSError:
        raise _refuse() from None
    else:
        return host, executor


@contextmanager
def _root(path: Path, proof: NfsMountProof) -> Generator[int]:
    # Reuse the identity reader's symlink-free ancestry implementation. Opening
    # occurs only after both kernel views proved the exact binding (INV-026).
    descriptor = identity_io._open_root(path)
    try:
        identity_io._require_descriptor_mount(descriptor, proof.mount.mount_id)
        observed = os.fstat(descriptor)
        if (os.major(observed.st_dev), os.minor(observed.st_dev)) != proof.mount.device:
            raise _refuse()
        yield descriptor
    finally:
        os.close(descriptor)


def _physical(
    request: StorageProviderRequest,
    descriptor: int,
    proofs: tuple[NfsMountProof, NfsMountProof],
    *,
    legacy: bool,
) -> StoragePhysicalIdentity:
    return StoragePhysicalIdentity(
        request.target_id,
        request.spec.archive_id,
        identity_io._endpoint(proofs[0]),
        identity_io._filesystem_id(descriptor, proofs, legacy=legacy),
        os.fstat(descriptor).st_ino,
    )


def _same_root(  # noqa: PLR0913 - exact frozen scope, retained inode and both mount views
    request: StorageProviderRequest,
    descriptor: int,
    path: Path,
    proofs: tuple[NfsMountProof, NfsMountProof],
    physical: StoragePhysicalIdentity,
    *,
    control: bool,
) -> None:
    if (
        _views(request, control=control) != proofs
        or _physical(request, descriptor, proofs, legacy=physical.filesystem_id.startswith("0x"))
        != physical
    ):
        raise _refuse()
    with _root(path, proofs[1]) as named:
        retained, fresh = os.fstat(descriptor), os.fstat(named)
        if (retained.st_dev, retained.st_ino) != (fresh.st_dev, fresh.st_ino):
            raise _refuse()


@contextmanager
def _directory_beneath(descriptor: int, relative: PurePosixPath, mount_id: int) -> Generator[int]:
    if relative.is_absolute() or ".." in relative.parts:
        raise _refuse()
    opened = []
    original = os.fstat(descriptor)
    try:
        for component in relative.parts:
            descriptor = os.open(
                component,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=descriptor,
            )
            opened.append(descriptor)
            identity_io._require_descriptor_mount(descriptor, mount_id)
            if os.fstat(descriptor).st_dev != original.st_dev:
                raise _refuse()
        yield descriptor
    finally:
        for child in reversed(opened):
            os.close(child)


@contextmanager
def _parent(descriptor: int, relative: str, executor: NfsMountProof) -> Generator[tuple[int, str]]:
    child = PurePosixPath(relative)
    with _directory_beneath(descriptor, child.parent, executor.mount.mount_id) as parent:
        yield parent, child.name


def _directory_mode_setter(
    layout: ArchiveLayout, root: int, mount_id: int, revalidate: Callable[[], None]
) -> Callable[[Path, int], None]:
    """Apply layout modes on the held archive mount under ADR178's syscall filter."""

    def set_mode(path: Path, mode: int) -> None:
        revalidate()
        relative = layout.archive_relative(path)
        if not relative.parts:
            raise _refuse()
        with _directory_beneath(root, relative, mount_id) as directory:
            os.fchmod(directory, mode)

    return set_mode


def _empty(descriptor: int) -> None:
    with os.scandir(descriptor) as entries:
        if next(entries, None) is not None:
            raise _refuse(code="HFMNT014")


def _same_parent(root: int, relative: str, retained: int, executor: NfsMountProof) -> None:
    with _parent(root, relative, executor) as (fresh, _):
        before, current = os.fstat(retained), os.fstat(fresh)
        if (before.st_dev, before.st_ino) != (current.st_dev, current.st_ino):
            raise _refuse()


@contextmanager
def _create_empty_child(
    root: int, parent: int, name: str, revalidate: Callable[[], None], mount_id: int
) -> Generator[os.stat_result]:
    """Create exactly one empty directory in an already qualified control mount."""
    if not name or name in {".", ".."} or PurePosixPath(name).name != name:
        raise _refuse()
    revalidate()
    try:
        # EEXIST always refuses, including an unknown empty directory or symlink.
        os.mkdir(name, mode=_ROOT_MODE, dir_fd=parent)
        child = os.open(
            name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent
        )
        try:
            revalidate()
            identity_io._require_descriptor_mount(child, mount_id)
            observed = os.fstat(child)
            if observed.st_dev != os.fstat(root).st_dev:
                raise _refuse()
            _empty(child)
            os.fchmod(child, _ROOT_MODE)
            os.fsync(child)
            os.fsync(parent)
            named = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if (named.st_dev, named.st_ino) != (observed.st_dev, observed.st_ino):
                raise _refuse()
            _empty(child)
            yield os.fstat(child)
        finally:
            os.close(child)
    finally:
        revalidate()


def _existing_leaf(
    parent: int, name: str, revalidate: Callable[[], None]
) -> tuple[os.stat_result, str] | None:
    """Only absence at the first fstatat can proceed to the original exclusive mkdir."""
    revalidate()
    try:
        first = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None
    revalidate()
    second = os.stat(name, dir_fd=parent, follow_symlinks=False)
    types = {stat.S_IFDIR: "directory", stat.S_IFREG: "regular", stat.S_IFLNK: "symlink"}
    leaf_type = types.get(stat.S_IFMT(first.st_mode))
    if (
        leaf_type is None
        or not os.path.samestat(first, second)
        or first.st_mode != second.st_mode
        or first.st_ctime_ns != second.st_ctime_ns
        or second.st_dev != os.fstat(parent).st_dev
    ):
        raise _refuse(code="HFMNT014")
    revalidate()
    return second, leaf_type


@overload
def create_storage_archive_child(
    request: StorageProviderRequest,
    *,
    guard: ProviderValidationGuard,
    other_identities: tuple[StoragePhysicalIdentity, ...],
    registered_intake: None = None,
) -> CreatedArchiveChild: ...


@overload
def create_storage_archive_child(
    request: StorageProviderRequest,
    *,
    guard: ProviderValidationGuard,
    other_identities: tuple[StoragePhysicalIdentity, ...],
    registered_intake: ProviderExecutionIntake,
) -> CreatedArchiveChild | ExistingChildFacts: ...


def create_storage_archive_child(
    request: StorageProviderRequest,
    *,
    guard: ProviderValidationGuard,
    other_identities: tuple[StoragePhysicalIdentity, ...],
    registered_intake: ProviderExecutionIntake | None = None,
) -> CreatedArchiveChild | ExistingChildFacts:
    """initialize-parent: exclusive creation only; preserve every failed artifact."""
    request = _request(request)
    _guard(request, guard, other_identities)
    if registered_intake is not None and (
        type(guard) is not InheritedProviderValidationGuard
        or guard.phase != "initialize-parent"
        or guard._manifest.intake != registered_intake
        or registered_intake.message.request_digest != request.digest
    ):
        raise _refuse(code="HFMNT010")
    path = storage_initialization_control_mountpoint(request)
    relative = request.policy.binding(request.spec.binding_id).archive_subdirectory
    if relative is None:
        raise _refuse()
    try:
        with guard.commit_guard():
            _guard(request, guard, other_identities)
            proofs = _views(request, control=True)
            with (
                _root(path, proofs[1]) as root,
                _parent(root, relative, proofs[1]) as (parent, name),
            ):
                physical = _physical(
                    request, root, proofs, legacy=legacy_identity_inventory(other_identities)
                )
                require_disjoint_target_identities(physical, other_identities)

                def revalidate() -> None:
                    _same_root(request, root, path, proofs, physical, control=True)
                    _same_parent(root, relative, parent, proofs[1])
                    _guard(request, guard, other_identities)

                if registered_intake is not None:
                    existing = _existing_leaf(parent, name, revalidate)
                    if existing is not None:
                        leaf, leaf_type = existing
                        parent_stat = os.fstat(parent)
                        facts = ExistingChildFacts(
                            operation_id=request.operation_id,
                            request_digest=request.digest,
                            target_id=request.target_id,
                            archive_id=request.spec.archive_id,
                            archive_subdirectory=relative,
                            parent_source=proofs[0].mount.source,
                            parent_mountpoint=str(path),
                            endpoint=physical.endpoint,
                            filesystem_id=physical.filesystem_id,
                            host_mount_id=proofs[0].mount.mount_id,
                            executor_mount_id=proofs[1].mount.mount_id,
                            control_root_inode=physical.root_inode,
                            parent_device=parent_stat.st_dev,
                            parent_inode=parent_stat.st_ino,
                            leaf_device=leaf.st_dev,
                            leaf_inode=leaf.st_ino,
                            leaf_type=leaf_type,
                        )
                        return bind_existing_child(registered_intake.message, facts.evidence)

                with _create_empty_child(
                    root, parent, name, revalidate, proofs[1].mount.mount_id
                ) as observed:
                    result = CreatedArchiveChild(
                        request.operation_id,
                        request.digest,
                        request.target_id,
                        request.spec.archive_id,
                        str(path),
                        proofs[0].mount.source,
                        relative,
                        secrets.token_hex(32),
                        physical.endpoint,
                        physical.filesystem_id,
                        observed.st_dev,
                        os.fstat(root).st_ino,
                        observed.st_ino,
                        observed.st_uid,
                        observed.st_gid,
                        observed.st_ctime_ns,
                        observed.st_mtime_ns,
                        proofs[0].mount.mount_id,
                        proofs[1].mount.mount_id,
                    )
                    CreatedArchiveChild.from_evidence(result.evidence)
            _guard(request, guard, other_identities)
    except ExistingChildEvidenceError:
        raise _refuse() from None
    except FileExistsError:
        raise _refuse(code="HFMNT014") from None
    except OSError:
        raise _refuse(code="HFMNT008") from None
    else:
        return result


def _custody(
    request: StorageProviderRequest, custody: ArchiveCreationCustody
) -> CreatedArchiveChild:
    if (
        not isinstance(custody, ArchiveCreationCustody)
        or custody.operation_id != request.operation_id
        or custody.request_digest != request.digest
    ):
        raise _refuse(code="HFMNT010")
    created = CreatedArchiveChild.from_evidence(custody.creation_evidence)
    binding = request.policy.binding(request.spec.binding_id)
    if (
        custody.creation_digest != created.digest
        or created.request_digest != request.digest
        or created.operation_id != request.operation_id
        or created.target_id != request.target_id
        or created.archive_id != request.spec.archive_id
        or created.parent_mountpoint != str(storage_initialization_control_mountpoint(request))
        or created.parent_source != binding.nfs.server + ":" + binding.nfs.export
        or created.archive_subdirectory != binding.archive_subdirectory
    ):
        raise _refuse(code="HFMNT010")
    custody.validate()
    return created


def _same_custody(
    request: StorageProviderRequest, custody: ArchiveCreationCustody, created: CreatedArchiveChild
) -> None:
    if _custody(request, custody) != created:
        raise _refuse(code="HFMNT010")


def initialize_storage_provider(
    request: StorageProviderRequest,
    *,
    guard: ProviderValidationGuard,
    creation_custody: ArchiveCreationCustody,
    other_identities: tuple[StoragePhysicalIdentity, ...],
) -> ProviderInitializationResult:
    """initialize-archive: exact created final mount, empty inspection, sentinel last.

    Partial initialization is preserved and refuses automatic retry here. The
    existing archive engine's recovery inspection remains available for separate
    protected review; this provider never adopts an unexplained existing child.
    """
    request = _request(request)
    _guard(request, guard, other_identities)
    created = _custody(request, creation_custody)
    path = Path(storage_provider_mountpoint(request.spec, request.policy))
    try:
        with guard.commit_guard(), creation_custody.commit_guard():
            _guard(request, guard, other_identities)
            _same_custody(request, creation_custody, created)
            proofs = _views(request, control=False)
            with _root(path, proofs[1]) as root:
                legacy = created.filesystem_id.startswith("0x")
                physical = _physical(request, root, proofs, legacy=legacy)
                observed = os.fstat(root)
                if (
                    physical.endpoint != created.endpoint
                    or physical.filesystem_id != created.filesystem_id
                    or physical.root_inode != created.child_inode
                    or (observed.st_uid, observed.st_gid) != (created.child_uid, created.child_gid)
                    or stat.S_IMODE(observed.st_mode) != _ROOT_MODE
                    or observed.st_ctime_ns != created.child_ctime_ns
                    or observed.st_mtime_ns != created.child_mtime_ns
                ):
                    raise _refuse()
                require_disjoint_target_identities(physical, other_identities)

                def current() -> None:
                    _same_root(request, root, path, proofs, physical, control=False)
                    _guard(request, guard, other_identities)
                    _same_custody(request, creation_custody, created)

                _same_root(request, root, path, proofs, physical, control=False)
                _empty(root)
                current()
                layout = ArchiveLayout(path)
                try:
                    # Use the existing FS-21/22/23 transaction. It independently
                    # re-inspects the actual final NFS mount and writes sentinel last.
                    result = archive.initialize_archive(
                        layout,
                        archive_id=request.spec.archive_id,
                        set_directory_mode=_directory_mode_setter(
                            layout, root, proofs[1].mount.mount_id, current
                        ),
                    )
                finally:
                    current()
                with inspect_storage_identity(request, legacy=legacy) as identity:
                    if identity.physical != physical:
                        raise _refuse()
                    evidence = _canonical(
                        {
                            "phase": "initialize-archive",
                            "request_digest": request.digest,
                            "creation_digest": created.digest,
                            "creation": asdict(created),
                            "identity": identity.evidence(),
                            "created_directories": result.created_directories,
                        }
                    )
                    identity.revalidate(request)
                _guard(request, guard, other_identities)
                _same_custody(request, creation_custody, created)
        return ProviderInitializationResult(result, physical, evidence)
    except OSError:
        raise _refuse(code="HFMNT008") from None
