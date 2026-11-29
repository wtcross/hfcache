"""INV-025 live transition fencing; stored assertions never authorize a writer.

The constructor provider must independently qualify the complete protected
deployment cohort. Local kernel observations and continuously held original
interlocks supplement that qualification; neither replaces it.
"""

import fcntl
import hashlib
import json
import os
import re
import stat
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol
from uuid import UUID, uuid4

from hfcache.api.lifecycle import open_directory
from hfcache.errors import HfcacheError, OperationError
from hfcache.job_boot import current_boot_id
from hfcache.job_process import observed_process_identity
from hfcache.job_protocol import JobProtocolError, ProcessIdentity, WorkerIdentity
from hfcache.job_recovery import DescendantFence

if TYPE_CHECKING:
    from hfcache.locking import BorrowedExclusiveLock

type InterlockRole = Literal["legacy", "worker", "startup", "archive", "configuration", "scheduler"]
_ROLES = {"legacy", "worker", "startup", "archive", "configuration", "scheduler"}
_REQUIRED = {"legacy", "worker", "startup", "archive"}
_MAX_MEMBERS = 256
_MAX_PROOFS = 1024
_MAX_INTERLOCKS = 16
_MAX_WORKER_UIDS = 4
_MAX_UID = 4294967294
_PRIVATE_MODE = 0o600
_HEX = re.compile(r"[a-f0-9]{64}")
_RUN = re.compile(r"[a-f0-9]{32}")
_MAX_DESCRIPTOR_BYTES = 65536
_MAX_CGROUPS = 256
_MAX_CGROUP_BYTES = 1024 * 1024
_MAX_CGROUP_ENTRIES = 4096
_ISSUER = object()


class StartupInterlock(Protocol):
    @property
    def path(self) -> Path: ...

    @property
    def descriptor(self) -> int: ...

    @property
    def device(self) -> int: ...

    @property
    def inode(self) -> int: ...

    def validate(self) -> None: ...


def unavailable() -> OperationError:
    return OperationError(
        code="HFAPI023", status_code=503, message="Database authority transition is held"
    )


def canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class TransitionInterlock:
    role: InterlockRole
    path: Path
    uid: int | None = None


@dataclass(frozen=True, slots=True)
class InterlockIdentity:
    role: InterlockRole
    path: str
    device: int
    inode: int
    uid: int

    def document(self) -> dict[str, object]:
        return {
            "role": self.role,
            "path": self.path,
            "device": self.device,
            "inode": self.inode,
            "uid": self.uid,
        }


@dataclass(frozen=True, slots=True)
class FenceRequest:
    operation: str
    identity_digest: str
    interlocks: tuple[InterlockIdentity, ...]
    members: tuple[ProcessIdentity, ...]

    @property
    def digest(self) -> str:
        return canonical_digest(
            {
                "operation": self.operation,
                "identity_digest": self.identity_digest,
                "interlocks": [lock.document() for lock in self.interlocks],
                "members": [member.model_dump(mode="json") for member in self.members],
            }
        )


@dataclass(frozen=True, slots=True)
class ExternalFence:
    """Constructor-only current qualification, never deserialized permission.

    An installed provider owns proof that this is the complete prior cohort,
    including escaped descendants and all protected launch/write paths. An owned
    fixture must actually own every child it claims. The source cannot mint a
    deployment qualification by observing an empty process group.
    """

    request_digest: str
    profile_digest: str
    cohort_id: str
    qualification: Literal["deployment", "owned-process-fixture"]
    evidence_digest: str

    def __post_init__(self) -> None:
        if (
            any(
                _HEX.fullmatch(value) is None
                for value in (self.request_digest, self.profile_digest, self.evidence_digest)
            )
            or _RUN.fullmatch(self.cohort_id) is None
            or self.qualification not in {"deployment", "owned-process-fixture"}
        ):
            raise unavailable()


type FenceProvider = Callable[[FenceRequest], ExternalFence | None]


class TransitionGuard:
    """Live private capability; validate externally, then guard a native COMMIT."""

    def __init__(
        self,
        request: FenceRequest,
        descriptors: tuple[int, ...],
        qualify: FenceProvider,
        *,
        borrowed_startup: StartupInterlock | None = None,
        borrowed_archive: StartupInterlock | None = None,
        _issuer: object,
    ) -> None:
        if _issuer is not _ISSUER:
            raise unavailable()
        self.request = request
        self._descriptors = descriptors
        self._qualify = qualify
        self._borrowed_startup = borrowed_startup
        self._borrowed_archive = borrowed_archive
        self._mutex = threading.RLock()
        self._live = True
        self._incarnation = uuid4().hex
        self._binding: tuple[str, str, Literal["deployment", "owned-process-fixture"]] | None = None
        self._digest: str | None = None
        self._proofs: set[str] = set()

    @property
    def digest(self) -> str:
        with self._mutex:
            if not self._live or self._digest is None:
                raise unavailable()
            return self._digest

    @property
    def qualification(self) -> Literal["deployment", "owned-process-fixture"]:
        """The accepted live provider kind, never a deserialized permission flag."""
        with self._mutex:
            if not self._live or self._binding is None:
                raise unavailable()
            return self._binding[2]

    @property
    def profile_digest(self) -> str:
        """Identity of the actual accepted live profile, without granting permission."""
        with self._mutex:
            if not self._live or self._binding is None:
                raise unavailable()
            return self._binding[0]

    def _observe(self) -> ExternalFence:  # noqa: PLR0912 - all original enrolled boundaries
        for borrowed in (self._borrowed_startup, self._borrowed_archive):
            if borrowed is not None:
                borrowed.validate()
        for identity, descriptor in zip(self.request.interlocks, self._descriptors, strict=True):
            held = os.fstat(descriptor)
            current = Path(identity.path).stat(follow_symlinks=False)
            expected = (identity.device, identity.inode, identity.uid)
            if (
                (held.st_dev, held.st_ino, held.st_uid) != expected
                or (current.st_dev, current.st_ino, current.st_uid) != expected
                or not stat.S_ISREG(current.st_mode)
                or current.st_nlink != 1
                or stat.S_IMODE(current.st_mode) != _PRIVATE_MODE
            ):
                raise unavailable()
            if (identity.role == "startup" and self._borrowed_startup is not None) or (
                identity.role == "archive" and self._borrowed_archive is not None
            ):
                _verify_startup_flock(Path(identity.path), descriptor)
        boot = current_boot_id()
        for member in self.request.members:
            if member.boot_id != boot:
                raise unavailable()
            if Path(f"/proc/{member.pid}").exists():
                current = observed_process_identity(member.instance_id, member.pid)
                if current.start_ticks == member.start_ticks:
                    raise unavailable()
            else:
                try:
                    os.kill(member.pid, 0)
                except ProcessLookupError:
                    pass
                else:
                    raise unavailable()
        fence = self._qualify(self.request)
        if not isinstance(fence, ExternalFence) or fence.request_digest != self.request.digest:
            raise unavailable()
        return fence

    def _accept(self, fence: ExternalFence) -> str:
        binding = (fence.profile_digest, fence.cohort_id, fence.qualification)
        if self._binding is not None and binding != self._binding:
            raise unavailable()
        self._binding = binding
        self._digest = canonical_digest([self.request.digest, self._incarnation, *binding])
        proof = canonical_digest([self._digest, fence.evidence_digest])
        if proof not in self._proofs and len(self._proofs) >= _MAX_PROOFS:
            raise unavailable()
        self._proofs.add(proof)
        return proof

    def validate(self) -> str:
        """Fresh bounded OS/provider work; callers invoke this outside SQL."""
        with self._mutex:
            if not self._live:
                raise unavailable()
            try:
                proof = self._accept(self._observe())
            except OSError, ValueError, JobProtocolError:
                self.revoke()
                raise unavailable() from None
            except BaseException:
                self.revoke()
                raise
            else:
                return proof

    require_stopped = validate

    def borrow_archive_lock(self) -> BorrowedExclusiveLock:
        """Borrow this exact kernel-held original inode without closing/unlocking it."""
        from hfcache.locking import borrow_exclusive_lock  # noqa: PLC0415 - capability boundary

        proof = self.validate()
        held = [
            (identity, descriptor)
            for identity, descriptor in zip(self.request.interlocks, self._descriptors, strict=True)
            if identity.role == "archive"
        ]
        if len(held) != 1:
            raise unavailable()
        identity, descriptor = held[0]
        return borrow_exclusive_lock(
            Path(identity.path), descriptor, validity=lambda: self.commit_guard(proof)
        )

    def worker_fence(self, worker: WorkerIdentity) -> DescendantFence | None:
        """Produce evidence only while the caller retains this LIVE context."""
        try:
            self.validate()
            if (
                ProcessIdentity.model_validate(worker.model_dump()) not in self.request.members
                or self._binding is None
            ):
                return None
            return DescendantFence(
                schema_version=1,
                worker=worker,
                coverage="protected-descendant-cohort",
                profile_digest=self._binding[0],
                cohort_id=self._binding[1],
                qualification=self._binding[2],
                descendants_stopped=True,
                observed_at=datetime.now(UTC),
            )
        except OperationError, ValueError:
            return None

    @contextmanager
    def commit_guard(self, proof_digest: str) -> Generator[None]:
        """Pure local guard held through COMMIT; never performs external I/O."""
        with self._mutex:
            if not self._live or proof_digest not in self._proofs:
                raise unavailable()
            yield

    def revoke(self) -> None:
        with self._mutex:
            self._live = False
            self._proofs.clear()


def _verify_startup_flock(path: Path, descriptor: int) -> None:
    from hfcache.locking import borrow_exclusive_lock  # noqa: PLC0415 - kernel proof boundary

    try:
        borrow_exclusive_lock(path, descriptor, validity=nullcontext)
    except HfcacheError:
        raise unavailable() from None


def _acquire_original(lock: TransitionInterlock, borrowed: StartupInterlock | None) -> int:
    if borrowed is not None:
        borrowed.validate()
        original = os.fstat(borrowed.descriptor)
        if (original.st_dev, original.st_ino) != (borrowed.device, borrowed.inode):
            raise unavailable()
        _verify_startup_flock(lock.path, borrowed.descriptor)
        return os.dup(borrowed.descriptor)
    parent = open_directory(lock.path.parent)
    try:
        return os.open(
            lock.path.name,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=parent,
        )
    finally:
        os.close(parent)


class AuthorityMaintenanceGuard:
    """Trusted constructor factory retaining noncreating transition interlocks."""

    def __init__(
        self,
        interlocks: tuple[TransitionInterlock, ...],
        members: tuple[ProcessIdentity, ...],
        *,
        qualify: FenceProvider | None = None,
        borrowed_startup: StartupInterlock | None = None,
        borrowed_archive: StartupInterlock | None = None,
    ) -> None:
        roles = tuple(lock.role for lock in interlocks)
        if (
            type(interlocks) is not tuple
            or type(members) is not tuple
            or not _REQUIRED.issubset(roles)
            or not set(roles).issubset(_ROLES)
            or len({(lock.role, lock.path) for lock in interlocks}) != len(interlocks)
            or len(interlocks) > _MAX_INTERLOCKS
            or len(members) > _MAX_MEMBERS
            or any(not isinstance(member, ProcessIdentity) for member in members)
            or any(not lock.path.is_absolute() or ".." in lock.path.parts for lock in interlocks)
            or (qualify is not None and not callable(qualify))
        ):
            raise unavailable()
        self._interlocks = tuple(sorted(interlocks, key=lambda lock: lock.role))
        self._members = members
        self._qualify = qualify
        self._borrowed_startup = borrowed_startup
        self._borrowed_archive = borrowed_archive
        if borrowed_startup is not None and (
            len([lock for lock in interlocks if lock.role == "startup"]) != 1
            or next(lock.path for lock in interlocks if lock.role == "startup")
            != borrowed_startup.path
        ):
            raise unavailable()

        if borrowed_archive is not None and [
            lock.path for lock in interlocks if lock.role == "archive"
        ] != [borrowed_archive.path]:
            raise unavailable()

    def with_archive(self, original: StartupInterlock) -> AuthorityMaintenanceGuard:
        """Reenter the same protected factory without dropping the original archive OFD."""
        if self._borrowed_archive is not None:
            raise unavailable()
        return AuthorityMaintenanceGuard(
            self._interlocks,
            self._members,
            qualify=self._qualify,
            borrowed_startup=self._borrowed_startup,
            borrowed_archive=original,
        )

    @contextmanager
    def hold(self, operation: str, identity_digest: str) -> Generator[TransitionGuard]:
        if (
            self._qualify is None
            or re.fullmatch(r"[a-z][a-z_]{0,63}", operation) is None
            or _HEX.fullmatch(identity_digest) is None
        ):
            raise unavailable()
        descriptors: list[int] = []
        identities: list[InterlockIdentity] = []
        live = None
        try:
            for lock in self._interlocks:
                borrowed = {
                    "startup": self._borrowed_startup,
                    "archive": self._borrowed_archive,
                }.get(lock.role)
                descriptor = _acquire_original(lock, borrowed)
                descriptors.append(descriptor)
                held = os.fstat(descriptor)
                expected_uid = os.geteuid() if lock.uid is None else lock.uid
                if expected_uid != os.geteuid() and os.geteuid() != 0:
                    raise unavailable()
                if (
                    not stat.S_ISREG(held.st_mode)
                    or held.st_nlink != 1
                    or held.st_uid != expected_uid
                    or stat.S_IMODE(held.st_mode) != _PRIVATE_MODE
                ):
                    raise unavailable()
                if borrowed is None:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                identities.append(
                    InterlockIdentity(
                        lock.role, str(lock.path), held.st_dev, held.st_ino, held.st_uid
                    )
                )
            if len({(item.device, item.inode) for item in identities}) != len(identities):
                raise unavailable()
            request = FenceRequest(operation, identity_digest, tuple(identities), self._members)
            live = TransitionGuard(
                request,
                tuple(descriptors),
                self._qualify,
                borrowed_startup=self._borrowed_startup,
                borrowed_archive=self._borrowed_archive,
                _issuer=_ISSUER,
            )
            live.validate()
            yield live
        except OSError:
            raise unavailable() from None
        finally:
            if live is not None:
                live.revoke()
            for descriptor in reversed(descriptors):
                os.close(descriptor)


def _protected_bytes(path: Path, maximum: int = _MAX_DESCRIPTOR_BYTES) -> bytes:
    """Read an explicit root-owned qualification artifact without following links."""
    if not path.is_absolute() or ".." in path.parts:
        raise unavailable()
    for ancestor in path.parents:
        metadata = ancestor.stat(follow_symlinks=False)
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or metadata.st_uid != 0
            or stat.S_IMODE(metadata.st_mode) & 0o022
        ):
            raise unavailable()
    descriptor = -1
    parent = open_directory(path.parent)
    try:
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
        before = os.fstat(descriptor)
        if (
            before.st_uid != 0
            or not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or stat.S_IMODE(before.st_mode) & 0o022
            or before.st_size > maximum
        ):
            raise unavailable()
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            raw = stream.read(maximum + 1)
        after = os.fstat(descriptor)
        current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        keys = ("st_dev", "st_ino", "st_uid", "st_mode", "st_nlink", "st_size", "st_mtime_ns")
        if len(raw) > maximum or any(
            getattr(before, key) != getattr(info, key) for info in (after, current) for key in keys
        ):
            raise unavailable()
        return raw
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        os.close(parent)


def _strict_json(raw: bytes) -> dict:
    def pairs(values: list[tuple[str, object]]) -> dict:
        result = {}
        for key, value in values:
            if key in result:
                raise unavailable()
            result[key] = value
        return result

    result = json.loads(raw, object_pairs_hook=pairs)
    if type(result) is not dict:
        raise unavailable()
    return result


class CgroupFenceProvider:
    """Current root-owned nondelegated cgroup2 qualification, default closed.

    The protected receipt must originate in separate installed confinement
    qualification and pin its actual profile artifacts. Reading a descriptor is
    not stop proof: every invocation verifies the kernel subtree under the live
    transition's startup barriers. Source fixtures cannot mint this receipt.
    """

    def __init__(self, path: Path, *, identity_digest: str) -> None:
        self.path, self.identity_digest = path, identity_digest
        if _HEX.fullmatch(identity_digest) is None:
            raise unavailable()
        try:
            self._raw = _protected_bytes(path)
            value = _strict_json(self._raw)
            if set(value) != {
                "schema_version",
                "identity_digest",
                "boot_id",
                "profile_digest",
                "cohort_id",
                "cgroup_path",
                "cgroup_device",
                "cgroup_inode",
                "worker_uids",
                "members",
                "interlocks",
                "receipt_file",
                "receipt_digest",
            }:
                raise unavailable()
            if (
                type(value["schema_version"]) is not int
                or value["schema_version"] != 1
                or value["identity_digest"] != identity_digest
                or str(UUID(value["boot_id"])) != value["boot_id"]
                or _HEX.fullmatch(value["profile_digest"]) is None
                or _HEX.fullmatch(value["receipt_digest"]) is None
                or _RUN.fullmatch(value["cohort_id"]) is None
                or type(value["members"]) is not list
                or len(value["members"]) > _MAX_MEMBERS
                or type(value["interlocks"]) is not list
                or len(value["interlocks"]) > _MAX_INTERLOCKS
                or type(value["worker_uids"]) is not list
                or not 1 <= len(value["worker_uids"]) <= _MAX_WORKER_UIDS
                or any(
                    type(uid) is not int or not 1 <= uid <= _MAX_UID for uid in value["worker_uids"]
                )
                or any(
                    type(value[name]) is not int or value[name] <= 0
                    for name in ("cgroup_device", "cgroup_inode")
                )
            ):
                raise unavailable()
            self.members = tuple(ProcessIdentity.model_validate(item) for item in value["members"])
            if any(member.uid not in value["worker_uids"] for member in self.members):
                raise unavailable()
            interlocks = []
            for item in value["interlocks"]:
                if (
                    type(item) is not dict
                    or set(item) != {"role", "path", "uid"}
                    or item["role"] not in _ROLES
                ):
                    raise unavailable()
                if type(item["uid"]) is not int or not 0 <= item["uid"] <= _MAX_UID:
                    raise unavailable()
                interlocks.append(
                    TransitionInterlock(item["role"], Path(item["path"]), item["uid"])
                )
            self.interlocks = tuple(interlocks)
            cgroup = Path(value["cgroup_path"])
            if (
                not cgroup.is_relative_to("/sys/fs/cgroup")
                or cgroup == Path("/sys/fs/cgroup")
                or ".." in cgroup.parts
            ):
                raise unavailable()
            self._value = value
        except OSError, ValueError, TypeError, KeyError:
            raise unavailable() from None

    def _receipt(self) -> str:
        value = self._value
        raw = _protected_bytes(Path(value["receipt_file"]))
        if hashlib.sha256(raw).hexdigest() != value["receipt_digest"]:
            raise unavailable()
        receipt = _strict_json(raw)
        if (
            set(receipt)
            != {"schema_version", "profile", "boot_id", "worker_uids", "cgroup_path", "artifacts"}
            or receipt["schema_version"] != 1
            or type(receipt["schema_version"]) is not int
            or receipt["profile"] != "root-owned-nondelegated-cgroup2-v1"
            or any(receipt[key] != value[key] for key in ("boot_id", "worker_uids", "cgroup_path"))
            or canonical_digest(receipt) != value["profile_digest"]
            or type(receipt["artifacts"]) is not list
            or not 1 <= len(receipt["artifacts"]) <= _MAX_INTERLOCKS
        ):
            raise unavailable()
        for artifact in receipt["artifacts"]:
            if type(artifact) is not dict or set(artifact) != {"path", "sha256"}:
                raise unavailable()
            actual = hashlib.sha256(_protected_bytes(Path(artifact["path"]))).hexdigest()
            if actual != artifact["sha256"]:
                raise unavailable()
        return value["receipt_digest"]

    @property
    def cohort_path(self) -> Path:
        return Path(self._value["cgroup_path"])

    @property
    def cohort_id(self) -> str:
        return self._value["cohort_id"]

    @property
    def profile_digest(self) -> str:
        return self._value["profile_digest"]

    @property
    def qualification_digest(self) -> str:
        return hashlib.sha256(self._raw).hexdigest()

    def guard(
        self,
        *,
        expected_interlocks: tuple[TransitionInterlock, ...] | None,
        borrowed_startup: StartupInterlock | None,
    ) -> AuthorityMaintenanceGuard:
        """Bind the very same qualified receipt to the original runtime guard."""
        if expected_interlocks is not None and {
            (item.role, item.path, item.uid) for item in self.interlocks
        } != {
            (item.role, item.path, os.geteuid() if item.uid is None else item.uid)
            for item in expected_interlocks
        }:
            raise unavailable()
        return AuthorityMaintenanceGuard(
            self.interlocks, self.members, qualify=self, borrowed_startup=borrowed_startup
        )

    def validate_profile(self) -> None:
        """Recheck the enrolled parent even after its retired member unit is gone."""
        value = self._value
        info = self.cohort_path.stat(follow_symlinks=False)
        if (
            _protected_bytes(self.path) != self._raw
            or (info.st_dev, info.st_ino) != (value["cgroup_device"], value["cgroup_inode"])
            or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != 0
            or info.st_mode & 0o022
            or current_boot_id() != value["boot_id"]
        ):
            raise unavailable()
        self._receipt()

    def _empty_cgroup(self) -> str:
        from hfcache.storage import read_mount_table  # noqa: PLC0415 - bounded kernel view

        value = self._value
        path = Path(value["cgroup_path"])
        mounts = [mount for mount in read_mount_table() if path.is_relative_to(mount.mount_point)]
        if (
            not mounts
            or max(mounts, key=lambda mount: len(mount.mount_point.parts)).filesystem_type
            != "cgroup2"
        ):
            raise unavailable()
        root_info = path.stat(follow_symlinks=False)
        if (root_info.st_dev, root_info.st_ino) != (value["cgroup_device"], value["cgroup_inode"]):
            raise unavailable()
        pending, evidence, charged, inspected = [path], [], 0, 0
        while pending:
            current = pending.pop()
            info = current.stat(follow_symlinks=False)
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != 0
                or info.st_mode & 0o022
                or info.st_dev != root_info.st_dev
                or len(evidence) >= _MAX_CGROUPS
            ):
                raise unavailable()
            fields = {}
            for name in ("cgroup.events", "cgroup.procs", "cgroup.type"):
                child = current / name
                metadata = child.stat(follow_symlinks=False)
                if (
                    metadata.st_uid != 0
                    or not stat.S_ISREG(metadata.st_mode)
                    or metadata.st_mode & 0o022
                ):
                    raise unavailable()
                with child.open("rb") as stream:
                    fields[name] = stream.read(_MAX_DESCRIPTOR_BYTES + 1)
                charged += len(fields[name])
                if len(fields[name]) > _MAX_DESCRIPTOR_BYTES or charged > _MAX_CGROUP_BYTES:
                    raise unavailable()
            events = dict(line.split() for line in fields["cgroup.events"].splitlines())
            if (
                events.get(b"populated") != b"0"
                or fields["cgroup.procs"].strip()
                or fields["cgroup.type"].strip() != b"domain"
            ):
                raise unavailable()
            evidence.append([str(current), info.st_dev, info.st_ino])
            with os.scandir(current) as children:
                for child in children:
                    inspected += 1
                    child_info = child.stat(follow_symlinks=False)
                    if (
                        inspected > _MAX_CGROUP_ENTRIES
                        or child_info.st_uid != 0
                        or child_info.st_mode & 0o022
                        or child_info.st_dev != root_info.st_dev
                        or not (
                            stat.S_ISDIR(child_info.st_mode) or stat.S_ISREG(child_info.st_mode)
                        )
                    ):
                        raise unavailable()
                    if stat.S_ISDIR(child_info.st_mode):
                        pending.append(Path(child.path))
                        if len(pending) + len(evidence) > _MAX_CGROUPS:
                            raise unavailable()
        return canonical_digest(evidence)

    def __call__(self, request: FenceRequest) -> ExternalFence | None:
        try:
            if (
                _protected_bytes(self.path) != self._raw
                or request.identity_digest != self.identity_digest
                or request.members != self.members
                or {(lock.role, lock.path) for lock in request.interlocks}
                != {(lock.role, str(lock.path)) for lock in self.interlocks}
                or current_boot_id() != self._value["boot_id"]
            ):
                return None
            receipt, cohort = self._receipt(), self._empty_cgroup()
            return ExternalFence(
                request.digest,
                self._value["profile_digest"],
                self._value["cohort_id"],
                "deployment",
                canonical_digest([receipt, cohort]),
            )
        except OSError, ValueError, TypeError, KeyError:
            return None


def load_cgroup_guard(
    qualification_file: Path,
    *,
    identity_digest: str,
    expected_interlocks: tuple[TransitionInterlock, ...] | None = None,
    borrowed_startup: StartupInterlock | None = None,
) -> AuthorityMaintenanceGuard:
    provider = CgroupFenceProvider(qualification_file, identity_digest=identity_digest)
    return provider.guard(
        expected_interlocks=expected_interlocks, borrowed_startup=borrowed_startup
    )
