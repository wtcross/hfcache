"""Inherited unprivileged provider phase custody (INV-026, decisions175/176).

Only the owned payload imports this application module. A protected parent must
produce the manifest and retain its original flock and child custody. The common
guard grants no mount, SQL completion or stopped-owner authority.
Initialization additionally needs the live Root-sealed creation delegation.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import select
import stat
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from hfcache.errors import SafetyError
from hfcache.library_models import ProductPolicyView
from hfcache.storage_mounts import (
    MAX_MOUNTINFO_BYTES,
    MountRecord,
    parse_mountinfo,
    verify_nfs_mount,
)
from hfcache.storage_provider_context_manifest import (
    OriginalCheckpointInput,
    ProviderContextManifest,
    decode_context_manifest,
    decode_original_checkpoint_input,
)
from hfcache.storage_provider_identity import StoragePhysicalIdentity
from hfcache.storage_provider_intake import ProviderExecutionIntake, decode_execution_intake
from hfcache.storage_provider_inventory_codec import _native
from hfcache.storage_provider_payload import (
    storage_validation_inventory_digest,
    storage_validation_policy_digest,
)
from hfcache.storage_provider_protocol import ProviderMessage, decode_request, encode_request

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_mounts import NfsBindingLike


MAX_MANIFEST_BYTES = 4 * 1024 * 1024
_PROC_BYTES = 65536
_MIN_INHERITED_FD = 3
_LOCAL = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "ramfs"})
_KEY = object()
_PHASE_VERSION = 2
_CONTEXT_VERSION = 3


def _refuse() -> SafetyError:
    return SafetyError.single(
        "Inherited provider validation custody is unavailable", code="HFMNT010"
    )


def _need(condition: object) -> None:
    if not condition:
        raise _refuse()


def _object(value: object, fields: str) -> dict[str, Any]:
    _need(type(value) is dict and set(cast("dict", value)) == set(fields.split()))
    return cast("dict[str, Any]", value)


def _integer(value: object, minimum: int = 0) -> int:
    _need(type(value) is int and minimum <= cast("int", value) < 2**63)
    return cast("int", value)


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        _need(key not in result)
        result[key] = value
    return result


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_uid,
        info.st_gid,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _read(path: Path, maximum: int = _PROC_BYTES) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        data = bytearray()
        while part := os.read(descriptor, min(65536, maximum + 1 - len(data))):
            data.extend(part)
            _need(len(data) <= maximum)
        return bytes(data)
    finally:
        os.close(descriptor)


def _mounts() -> tuple[MountRecord, ...]:
    return parse_mountinfo(_read(Path("/proc/self/mountinfo"), MAX_MOUNTINFO_BYTES))


def _fdinfo(descriptor: int) -> bytes:
    _need(type(descriptor) is int and descriptor >= 0)
    return _read(Path(f"/proc/self/fdinfo/{descriptor}"))


def _local_fd(descriptor: int) -> None:
    matches = re.findall(rb"^mnt_id:\s+([0-9]+)$", _fdinfo(descriptor), re.MULTILINE)
    _need(len(matches) == 1)
    records = [row for row in _mounts() if row.mount_id == int(matches[0])]
    _need(len(records) == 1 and records[0].filesystem_type in _LOCAL)


def _directory(path: Path) -> int:
    # Prove local lookup before ordinary path I/O; never follow an autofs/NFS
    # ancestor, symlink, ambiguous stack or hidden mountinfo row.
    records = _mounts()
    ancestors = [row for row in records if path.is_relative_to(row.mount_point)]
    _need(ancestors and all(row.filesystem_type in _LOCAL for row in ancestors))
    _need(len({row.mount_point for row in ancestors}) == len(ancestors))
    by_id = {row.mount_id: row for row in records}
    current = max(ancestors, key=lambda row: len(row.mount_point.parts)).mount_id
    lineage = set()
    while current in by_id:
        _need(current not in lineage)
        lineage.add(current)
        current = by_id[current].parent_id
    _need(all(row.mount_id in lineage for row in ancestors))
    descriptor = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for component in path.parts[1:]:
            child = os.open(
                component,
                os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                dir_fd=descriptor,
            )
            os.close(descriptor)
            descriptor = child
    except BaseException:
        os.close(descriptor)
        raise
    else:
        return descriptor


def _capture_manifest(descriptor: int, *, owner_uid: int = 0) -> tuple[tuple[int, ...], bytes]:
    """Private owner parameter permits login fixtures; public factory always uses0."""
    _local_fd(descriptor)
    flags = fcntl.fcntl(descriptor, fcntl.F_GETFL)
    _need(flags & os.O_ACCMODE == os.O_RDONLY and not flags & os.O_PATH)
    before = os.fstat(descriptor)
    _need(stat.S_ISREG(before.st_mode) and before.st_uid == owner_uid and before.st_nlink == 1)
    _need(
        stat.S_IMODE(before.st_mode) in {0o400, 0o440} and 0 < before.st_size <= MAX_MANIFEST_BYTES
    )
    body = os.pread(descriptor, MAX_MANIFEST_BYTES + 1, 0)
    _need(len(body) == before.st_size and _stamp(os.fstat(descriptor)) == _stamp(before))
    return _stamp(before), body


@dataclass(frozen=True, slots=True)
class _DonorIdentity:
    parent_pid: int
    parent_start: int
    boot_id: str
    pid_namespace: tuple[int, int]
    child_ids: tuple[int, int]
    lock_path: Path
    lock_identity: tuple[int, int, int, int]
    directory_identity: tuple[int, int, int, int, int]


@dataclass(frozen=True, slots=True)
class _Manifest(_DonorIdentity):
    message: ProviderMessage
    validation_policy_digest: str
    inventory_digest: str
    phase: str = "validate"
    creation_evidence: bytes | None = None
    intake: ProviderExecutionIntake | None = None
    mounted_id: int | None = None
    original_probe: tuple[str, str, str] | None = None


@dataclass(frozen=True, slots=True)
class InheritedProviderInputs:
    """Root-manifest facts only, never a live guard or permission capability."""

    message: ProviderMessage
    validation_policy: ProductPolicyView
    inventory: tuple[StoragePhysicalIdentity, ...]
    phase: str = "validate"
    creation_evidence: bytes | None = None
    intake: ProviderExecutionIntake | None = None
    mounted_id: int | None = None


def _body(raw: bytes) -> tuple[dict[str, Any], ProviderContextManifest | None]:
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_MANIFEST_BYTES)
    value = json.loads(raw, object_pairs_hook=_unique)
    _need(type(value) is dict and type(value.get("schema_version")) is int)
    _need(value["schema_version"] in {1, 2, 3})
    if value["schema_version"] == _CONTEXT_VERSION:
        return value, decode_context_manifest(raw)
    keys = (
        "schema_version message_json validation_policy validation_policy_digest "
        "inventory_digest inventory parent child lock"
    )
    return (
        _object(
            value, keys + (" phase creation" if value["schema_version"] == _PHASE_VERSION else "")
        ),
        None,
    )


def _phase(body: dict[str, Any], message: ProviderMessage) -> tuple[str, bytes | None]:
    request = message.request
    _need(message.command == "execute" and request is not None)
    if request is None:
        raise _refuse()
    if body["schema_version"] == 1:
        _need(request.action in {"validate", "realize"})
        return "validate", None
    phase = body["phase"]
    if body["schema_version"] == _CONTEXT_VERSION and phase == "validate":
        _need(request.action in {"validate", "realize"} and body["creation"] is None)
        return phase, None
    _need(
        type(phase) is str
        and phase in {"initialize-parent", "initialize-archive", "initialize-validate"}
    )
    _need(request.action == "initialize" and request.target_id != "default")
    _need(request.original_root is None and request.archive_subdirectory is not None)
    creation = body["creation"]
    if phase == "initialize-parent":
        _need(creation is None)
        return phase, None
    creation = _object(creation, "evidence_json digest")
    _need(type(creation["evidence_json"]) is str)
    raw = creation["evidence_json"].encode()
    from hfcache.storage_provider_creation import bind_created_child  # noqa: PLC0415

    facts = bind_created_child(message, raw)
    _need(creation["digest"] == facts.digest)
    return phase, raw


def _inputs(raw: bytes) -> InheritedProviderInputs:
    body, context = _body(raw)
    intake = None
    if context is not None:
        intake = context.intake
        message = intake.message
        facts = json.loads(intake.context.inventory_bytes)
    else:
        _need(type(body["message_json"]) is str)
        wire = body["message_json"].encode()
        message = decode_request(len(wire).to_bytes(4, "big") + wire)
        _need(message.canonical_bytes == wire)
        facts = body["inventory"]
    phase, creation = _phase(body, message)
    policy = ProductPolicyView.model_validate(body["validation_policy"])
    _need(type(facts) is list and len(facts) <= 256)  # noqa: PLR2004 - storage target limit
    inventory = []
    for item in facts:
        fact = _object(item, "target_id archive_id endpoint filesystem_id root_inode")
        _need(
            type(fact["root_inode"]) is str
            and re.fullmatch(r"[1-9][0-9]{0,19}", fact["root_inode"])
        )
        inventory.append(
            StoragePhysicalIdentity(
                fact["target_id"],
                fact["archive_id"],
                fact["endpoint"],
                fact["filesystem_id"],
                int(fact["root_inode"]),
            )
        )
    return InheritedProviderInputs(
        message,
        policy,
        tuple(inventory),
        phase,
        creation,
        intake,
        body.get("mounted_id"),
    )


def _decode_manifest(
    raw: bytes,
    expected_request: ProviderMessage,
    validation_policy: ProductPolicyView,
    inventory: tuple[StoragePhysicalIdentity, ...],
    *,
    expected_intake: ProviderExecutionIntake | None = None,
) -> _Manifest:
    body, context = _body(raw)
    message = decode_request(encode_request(expected_request))
    _need(message.command == "execute" and message.request is not None)
    request = message.request
    if request is None:
        raise _refuse()
    phase, creation = _phase(body, message)
    intake = None
    if context is not None:
        intake = context.intake
        _need(type(expected_intake) is ProviderExecutionIntake)
        if expected_intake is None:
            raise _refuse()
        expected_raw = expected_intake.canonical_bytes
        _need(
            decode_execution_intake(len(expected_raw).to_bytes(4, "big") + expected_raw)
            == expected_intake
            == intake
        )
        _need(intake.message == message)
    else:
        _need(expected_intake is None)  # Normal context never downgrades to legacy1/2.
        _need(
            type(body["message_json"]) is str
            and body["message_json"].encode() == message.canonical_bytes
        )
    policy = ProductPolicyView.model_validate_json(validation_policy.model_dump_json())
    _need(ProductPolicyView.model_validate(body["validation_policy"]) == policy)
    _need(body["validation_policy"] == policy.model_dump(mode="json"))
    _need(policy.version == request.product_policy_version)
    _need(policy.policy.publication_mode == request.publication_mode)
    embedded = json.loads(request.canonical_bytes)["product_policy"]
    _need(embedded == policy.policy.model_dump(mode="json"))
    policy_digest = storage_validation_policy_digest(policy)
    inventory_digest = storage_validation_inventory_digest(inventory)
    facts = sorted(
        (
            {
                "target_id": item.target_id,
                "archive_id": item.archive_id,
                "endpoint": item.endpoint,
                "filesystem_id": item.filesystem_id,
                "root_inode": str(item.root_inode),
            }
            for item in inventory
        ),
        key=lambda item: item["target_id"],
    )
    _need(body["validation_policy_digest"] == policy_digest)
    if intake is None:
        _need(body["inventory_digest"] == inventory_digest and body["inventory"] == facts)
    else:
        _need(
            intake.context.inventory_digest == inventory_digest
            and intake.context.inventory_bytes == _native(facts)
        )
    return _Manifest(
        *_donor_fields(body),
        message,
        policy_digest,
        inventory_digest,
        phase,
        creation,
        intake,
        body.get("mounted_id"),
        context.original_probe if context is not None else None,
    )


def _donor_fields(
    body: dict[str, Any],
) -> tuple[
    int,
    int,
    str,
    tuple[int, int],
    tuple[int, int],
    Path,
    tuple[int, int, int, int],
    tuple[int, int, int, int, int],
]:
    parent = _object(
        body["parent"], "pid start_ticks boot_id pid_namespace_device pid_namespace_inode"
    )
    _need(
        type(parent["boot_id"]) is str
        and re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", parent["boot_id"])
    )
    child = _object(body["child"], "uid gid")
    lock = _object(
        body["lock"],
        "path device inode uid gid parent_device parent_inode parent_uid parent_gid parent_mode",
    )
    _need(type(lock["path"]) is str and re.fullmatch(r"/[A-Za-z0-9_./-]{1,4095}", lock["path"]))
    path = Path(lock["path"])
    _need(str(path) == lock["path"] and not {".", ".."}.intersection(path.parts))
    _need(_integer(lock["parent_mode"]) <= 0o7777)  # noqa: PLR2004 - POSIX permission bits
    return (
        _integer(parent["pid"], 1),
        _integer(parent["start_ticks"], 1),
        parent["boot_id"],
        (_integer(parent["pid_namespace_device"]), _integer(parent["pid_namespace_inode"], 1)),
        (_integer(child["uid"], 1), _integer(child["gid"], 1)),
        path,
        cast(
            "tuple[int, int, int, int]",
            tuple(_integer(lock[key]) for key in ("device", "inode", "uid", "gid")),
        ),
        cast(
            "tuple[int, int, int, int, int]",
            tuple(
                _integer(lock[key])
                for key in (
                    "parent_device",
                    "parent_inode",
                    "parent_uid",
                    "parent_gid",
                    "parent_mode",
                )
            ),
        ),
    )


def _status(pid: int | str) -> dict[str, list[str]]:
    values = {}
    for line in _read(Path(f"/proc/{pid}/status")).decode("ascii").splitlines():
        key, _, value = line.partition(":")
        _need(key not in values)
        values[key] = value.split()
    return values


def _start(pid: int) -> int:
    raw = _read(Path(f"/proc/{pid}/stat"))
    _need(raw.startswith(f"{pid} (".encode()))
    fields = raw.rpartition(b") ")[2].split()
    _need(
        len(fields) >= 20  # noqa: PLR2004 - proc stat field22 is index19 after comm
        and fields[19].isdigit()
    )
    return int(fields[19])


def _namespace(pid: int | str) -> tuple[int, int]:
    info = Path(f"/proc/{pid}/ns/pid").stat()
    return info.st_dev, info.st_ino


def _parent(manifest: _DonorIdentity, pidfd: int, *, owner_uid: int = 0) -> None:
    """Private login vectors are not public root/host qualification."""
    matches = re.findall(rb"^Pid:\s+([1-9][0-9]*)$", _fdinfo(pidfd), re.MULTILINE)
    _need(len(matches) == 1 and int(matches[0]) == manifest.parent_pid)
    poller = select.poll()
    poller.register(pidfd, select.POLLIN | select.POLLHUP | select.POLLERR)
    _need(not poller.poll(0))
    _need(_start(manifest.parent_pid) == manifest.parent_start)
    status = _status(manifest.parent_pid)
    _need(status["Uid"] == [str(owner_uid)] * 4)
    _need(status["NSpid"] == [str(manifest.parent_pid)])
    # PID-namespace membership is immutable for a live process. Its namespace
    # was qualified by Root bootstrap before sealing this manifest; retain the
    # actual pidfd/birth, then compare the child's accessible namespace below.
    # Unprivileged children cannot dereference Root /proc/PID/ns symlinks.


def _child(manifest: _DonorIdentity) -> None:
    uid, gid = manifest.child_ids
    _need(os.getresuid() == (uid, uid, uid) and os.getresgid() == (gid, gid, gid))
    status = _status("thread-self")
    _need(status["Uid"] == [str(uid)] * 4 and status["Gid"] == [str(gid)] * 4)
    _need(set(status["Groups"]) <= {str(gid)} and status["NoNewPrivs"] == ["1"])
    for key in ("CapEff", "CapPrm", "CapInh", "CapAmb"):
        _need(len(status[key]) == 1 and re.fullmatch(r"[0-9a-fA-F]{1,16}", status[key][0]))
        _need(int(status[key][0], 16) == 0)
    _need(_namespace("self") == _namespace("thread-self") == manifest.pid_namespace)
    _need(_read(Path("/proc/self/uid_map")).split() == [b"0", b"0", b"4294967295"])
    _need(_read(Path("/proc/sys/kernel/random/boot_id")).decode().strip() == manifest.boot_id)


def _lock(manifest: _DonorIdentity, descriptor: int) -> None:
    _local_fd(descriptor)
    held = os.fstat(descriptor)
    _need(
        stat.S_ISREG(held.st_mode) and held.st_nlink == 1 and stat.S_IMODE(held.st_mode) == 0o600  # noqa: PLR2004 - original lock mode
    )
    _need((held.st_dev, held.st_ino, held.st_uid, held.st_gid) == manifest.lock_identity)
    directory = _directory(manifest.lock_path.parent)
    try:
        info = os.fstat(directory)
        _need(
            (info.st_dev, info.st_ino, info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode))
            == manifest.directory_identity
        )
        named = os.stat(manifest.lock_path.name, dir_fd=directory, follow_symlinks=False)
        _need(_stamp(named)[:6] == _stamp(held)[:6])
    finally:
        os.close(directory)
    matches = re.findall(
        rb"^lock:\s+\d+:\s+FLOCK\s+ADVISORY\s+WRITE\s+([1-9][0-9]*)\s+"
        rb"([0-9a-fA-F]+):([0-9a-fA-F]+):([1-9][0-9]*)\s+0\s+EOF$",
        _fdinfo(descriptor),
        re.MULTILINE,
    )
    _need(len(matches) == 1)
    pid, major, minor, inode = matches[0]
    _need(
        (int(pid), int(major, 16), int(minor, 16), int(inode))
        == (manifest.parent_pid, os.major(held.st_dev), os.minor(held.st_dev), held.st_ino)
    )


@contextmanager
def inherited_original_checkpoint(
    manifest_fd: int, lock_fd: int, parent_pidfd: int
) -> Generator[OriginalCheckpointInput]:
    """Check actual protected donor and original lock around one read-only inspection."""
    try:
        descriptors = (manifest_fd, lock_fd, parent_pidfd)
        _need(
            all(type(fd) is int and fd >= _MIN_INHERITED_FD for fd in descriptors)
            and len(set(descriptors)) == len(descriptors)
        )
        capture = _capture_manifest(manifest_fd)
        inputs = decode_original_checkpoint_input(capture[1])
        metadata = _DonorIdentity(*_donor_fields(json.loads(capture[1])))
        _parent(metadata, parent_pidfd)
        _child(metadata)
        _lock(metadata, lock_fd)
        yield inputs
        _need(_capture_manifest(manifest_fd) == capture)
        _parent(metadata, parent_pidfd)
        _child(metadata)
        _lock(metadata, lock_fd)
    except OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError:
        raise _refuse() from None


def _control_scope_absent(point: Path) -> None:
    for path in (Path("/proc/1/mountinfo"), Path("/proc/self/mountinfo")):
        rows = parse_mountinfo(_read(path, MAX_MOUNTINFO_BYTES))
        _need(not any(row.mount_point.is_relative_to(point) for row in rows))


def _require_managed_mount(manifest: _Manifest, mount_id: int) -> None:
    request = manifest.message.request
    if request is None:
        raise _refuse()
    point = request.managed_mount_base + "/" + request.target_id
    export = request.parent_export
    if manifest.phase == "initialize-parent":
        point = request.managed_mount_base + "/.provider-control-" + request.target_id
    elif request.archive_subdirectory:
        export += "/" + request.archive_subdirectory
    expected = SimpleNamespace(
        server=request.server, export=export, mount_options=request.mount_options
    )
    host, worker = (
        verify_nfs_mount(
            parse_mountinfo(_read(Path(path), MAX_MOUNTINFO_BYTES)),
            cast("NfsBindingLike", expected),
            point,
        ).mount
        for path in ("/proc/1/mountinfo", "/proc/self/mountinfo")
    )
    _need(host == worker and worker.mount_id == mount_id and worker.filesystem_type == "nfs4")


class InheritedProviderValidationGuard:
    """Live child-local FD custody; close invalidates before descriptor reuse."""

    def __init__(
        self,
        manifest: _Manifest,
        descriptors: tuple[int, int, int],
        capture: tuple[tuple[int, ...], bytes],
        *,
        _key: object,
    ) -> None:
        _need(_key is _KEY)
        self._manifest, self._descriptors, self._capture = manifest, descriptors, capture
        self._pid, self._active, self._mutex = os.getpid(), True, threading.RLock()

    @property
    def operation_id(self) -> str:
        return self._manifest.message.operation_id

    @property
    def request_digest(self) -> str:
        return self._manifest.message.request_digest

    @property
    def validation_policy_digest(self) -> str:
        return self._manifest.validation_policy_digest

    @property
    def inventory_digest(self) -> str:
        return self._manifest.inventory_digest

    @property
    def phase(self) -> str:
        return self._manifest.phase

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        _need(os.getpid() == self._pid)  # Refuse fork copies before an inherited mutex.
        with self._mutex:
            _need(self._active)
            self._validate()
            yield
            _need(self._active)
            self._validate()

    def _validate(self) -> None:
        try:
            manifest_fd, lock_fd, pidfd = self._descriptors
            _need(_capture_manifest(manifest_fd) == self._capture)
            inputs = _inputs(self._capture[1])
            _need(
                _decode_manifest(
                    self._capture[1],
                    inputs.message,
                    inputs.validation_policy,
                    inputs.inventory,
                    expected_intake=inputs.intake,
                )
                == self._manifest
            )
            _parent(self._manifest, pidfd)
            _child(self._manifest)
            _lock(self._manifest, lock_fd)
            if self._manifest.mounted_id is not None:
                _require_managed_mount(self._manifest, self._manifest.mounted_id)
            if self._manifest.creation_evidence is not None:
                from hfcache.storage_provider_creation import bind_created_child  # noqa: PLC0415

                created = bind_created_child(
                    self._manifest.message, self._manifest.creation_evidence
                )
                _control_scope_absent(Path(created.parent_mountpoint))
        except OSError, ValueError, KeyError, UnicodeError:
            raise _refuse() from None

    def validate(self) -> None:
        with self.commit_guard():
            pass

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            if self._active:
                self._active = False
                for descriptor in self._descriptors:
                    os.close(descriptor)


class InheritedArchiveCreationCustody:
    """Live delegation from a Root-sealed phase input, never receipt-only authority.

    The Root producer must hold the actual creator fence and control-release
    capability before sealing these inputs. The child retains their exact source,
    donor pidfd and original flock, and independently refuses a control remount.
    """

    def __init__(self, guard: InheritedProviderValidationGuard, *, _key: object) -> None:
        _need(_key is _KEY and type(guard) is InheritedProviderValidationGuard)
        _need(guard.phase in {"initialize-archive", "initialize-validate"})
        raw = guard._manifest.creation_evidence  # noqa: SLF001 - same inherited custody boundary
        _need(raw is not None)
        if raw is None:
            raise _refuse()
        from hfcache.storage_provider_creation import bind_created_child  # noqa: PLC0415

        facts = bind_created_child(guard._manifest.message, raw)  # noqa: SLF001
        self._guard, self._facts, self._pid = guard, facts, os.getpid()
        self.validate()

    @property
    def operation_id(self) -> str:
        return self._guard.operation_id

    @property
    def request_digest(self) -> str:
        return self._guard.request_digest

    @property
    def creation_evidence(self) -> bytes:
        return self._facts.evidence

    @property
    def creation_digest(self) -> str:
        return self._facts.digest

    def _control_absent(self) -> None:
        _control_scope_absent(Path(self._facts.parent_mountpoint))

    @contextmanager
    def commit_guard(self) -> Generator[None]:
        _need(os.getpid() == self._pid)
        with self._guard.commit_guard():
            self._control_absent()
            yield
            self._control_absent()

    def validate(self) -> None:
        with self.commit_guard():
            pass


def load_inherited_creation_custody(
    guard: InheritedProviderValidationGuard,
) -> InheritedArchiveCreationCustody:
    """Require an actual live inherited Root phase guard, not decoded facts."""
    return InheritedArchiveCreationCustody(guard, _key=_KEY)


def load_inherited_provider_guard(  # noqa: PLR0913 - three inherited FDs plus exact frozen inputs
    manifest_fd: int,
    lock_fd: int,
    parent_pidfd: int,
    *,
    expected_request: ProviderMessage,
    validation_policy: ProductPolicyView,
    inventory: tuple[StoragePhysicalIdentity, ...],
    expected_intake: ProviderExecutionIntake | None = None,
) -> InheritedProviderValidationGuard:
    """Load only actual inherited root-manifest/parent-pidfd/original-flock proof."""
    descriptors = []
    guard = None
    complete = False
    try:
        for descriptor in (manifest_fd, lock_fd, parent_pidfd):
            _need(type(descriptor) is int and descriptor >= 0)
            descriptors.append(os.dup(descriptor))
        capture = _capture_manifest(descriptors[0])  # Always root, never a caller-selected UID.
        manifest = _decode_manifest(
            capture[1],
            expected_request,
            validation_policy,
            inventory,
            expected_intake=expected_intake,
        )
        guard = InheritedProviderValidationGuard(
            manifest, cast("tuple[int, int, int]", tuple(descriptors)), capture, _key=_KEY
        )
        guard.validate()
        complete = True
    except OSError, ValueError, TypeError, AttributeError, KeyError, UnicodeError, RecursionError:
        raise _refuse() from None
    finally:
        if not complete:
            if guard is not None:
                guard.close()
            else:
                for descriptor in descriptors:
                    os.close(descriptor)
    return cast("InheritedProviderValidationGuard", guard)


def read_inherited_provider_inputs(manifest_fd: int) -> InheritedProviderInputs:
    """Read strictly bound root-manifest facts; this grants no live custody."""
    try:
        _, raw = _capture_manifest(manifest_fd)
        inputs = _inputs(raw)
        _decode_manifest(
            raw,
            inputs.message,
            inputs.validation_policy,
            inputs.inventory,
            expected_intake=inputs.intake,
        )
    except OSError, ValueError, TypeError, AttributeError, KeyError, UnicodeError, RecursionError:
        raise _refuse() from None
    else:
        return inputs
