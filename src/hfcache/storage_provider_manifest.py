"""Root-sealed validation inputs for the actual provider payload (INV-026).

Python3.12/stdlib TCB. The owning broker supplies its explicit complete physical
inventory; there is no default empty inventory or current-policy lookup. This
writer grants no dispatch, Ready, manager, SQL-completion or stopped capability.
Initialize phases require their separate creation-custody producer.
"""

# The store and its returned input object share one private ownership boundary.
# ruff: noqa: SLF001, TRY300

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import stat
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from hfcache.storage_provider_bootstrap import ProtectedProviderBootstrap, ProviderArchiveLease
from hfcache.storage_provider_cgroup import PayloadCohortFence, PayloadCohortScope, _pidfd_identity
from hfcache.storage_provider_descriptors import DescriptorCustody, descriptors_known
from hfcache.storage_provider_journal import ProviderEffectJournal, _open_directory, _process_start
from hfcache.storage_provider_program import ORIGINAL_PROBE_PROGRAM_VERSION, _capture_known
from hfcache.storage_provider_protocol import (
    ProviderMessage,
    decode_request,
    encode_request,
    portable_request,
    valid_filesystem_id,
)
from hfcache.storage_provider_stage import decode_launch

if TYPE_CHECKING:
    from collections.abc import Generator

    from hfcache.storage_provider_broker import QualifiedProviderExecutionContext
    from hfcache.storage_provider_checkpoint_executor import FrozenOriginalCheckpointInput
    from hfcache.storage_provider_creation_custody import ProtectedArchiveCreationGrant
    from hfcache.storage_provider_executor import ProviderPayloadPhaseFence
    from hfcache.storage_provider_helper_manifest import FrozenHelperLaunch
    from hfcache.storage_provider_program import ProviderProgramSources
    from hfcache.storage_provider_selected_original import ProtectedSelectedOriginalAcquisition

_CONTEXT_PROGRAM_VERSION = 2
_CONTEXT_MANIFEST_VERSION = 3
_MAX_MANIFEST_BYTES = 4 * 1024 * 1024
_MAX_LAUNCH_BYTES = 16384
_MAX_FILES = 128
_MAX_TOTAL_BYTES = 64 * 1024 * 1024
_MAX_FACT_BYTES = 32 * 1024
_MAX_OWNERS = 256
_MAX_NAMES = 4096
_FILE_MODE = 0o400
_UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"


class ProviderManifestError(ValueError):
    """Fixed local refusal; never disclose protected values in public errors."""


class PortableReleaseRefusedError(ProviderManifestError):
    """A withheld validation gate could not requalify its original portable approval."""


def _need(value: object) -> None:
    if not value:
        raise ProviderManifestError


def _launch_schema_version(
    sources: ProviderProgramSources, raw: bytes, *, message: ProviderMessage, phase: str
) -> int:
    """Profile/scope comparison data only; never an issuer or launch permission."""
    document = json.loads(raw)
    manifest_version = document["schema_version"]
    _need(type(manifest_version) is int)
    _need(
        type(sources.program_version) is int
        and sources.program_version in {1, _CONTEXT_PROGRAM_VERSION, ORIGINAL_PROBE_PROGRAM_VERSION}
    )
    if phase == "original-checkpoint":
        from hfcache.storage_provider_context_manifest import (  # noqa: PLC0415 - dedicated readonly profile
            decode_original_checkpoint_input,
        )

        _need(sources.program_version in {_CONTEXT_PROGRAM_VERSION, ORIGINAL_PROBE_PROGRAM_VERSION})
        checkpoint = decode_original_checkpoint_input(raw)
        _need(checkpoint.message == message)
        return 4
    _need(
        (sources.program_version == 1 and manifest_version in {1, 2} and "kind" not in document)
        or (
            sources.program_version in {_CONTEXT_PROGRAM_VERSION, ORIGINAL_PROBE_PROGRAM_VERSION}
            and manifest_version == _CONTEXT_MANIFEST_VERSION
        )
    )
    if manifest_version == _CONTEXT_MANIFEST_VERSION:
        from hfcache.storage_provider_context_manifest import (  # noqa: PLC0415 - normal-context profile only
            decode_context_manifest,
        )

        context = decode_context_manifest(raw)
        _need(context.intake.message == message and context.phase == phase)
        request = message.request
        if (
            sources.program_version == ORIGINAL_PROBE_PROGRAM_VERSION
            and request is not None
            and request.target_id == "default"
        ):
            _need(
                sources.original_probe is not None
                and sources.original_probe == context.original_probe
            )
        else:
            _need(context.original_probe is None)

    return 2 if sources.program_version == 1 else 3


def _canonical(value: object) -> bytes:
    return (
        json.dumps(
            value,
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ": "),
            allow_nan=False,
        )
        + "\n"
    ).encode()


def _validation_policy(message: ProviderMessage) -> dict[str, object]:
    request = message.request
    if request is None:
        raise ProviderManifestError
    policy = {
        "version": request.product_policy_version,
        "policy": json.loads(request.product_policy_bytes),
    }
    raw = _canonical(policy)
    _need(len(raw) <= _MAX_FACT_BYTES)
    return {
        "validation_policy": policy,
        "validation_policy_digest": hashlib.sha256(
            b"hfcache-storage-validation-policy-v1\0" + raw
        ).hexdigest(),
    }


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return (*_identity(info), info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@dataclass(frozen=True, slots=True)
class ProviderPhysicalOwner:
    """Canonical facts, not a complete-inventory, write or stopped capability."""

    target_id: str
    archive_id: str
    endpoint: str
    filesystem_id: str
    root_inode: int


def physical_inventory(owners: tuple[ProviderPhysicalOwner, ...]) -> list[dict[str, str]]:
    """Match the unprivileged validator's bounded inventory representation."""
    _need(type(owners) is tuple and len(owners) <= _MAX_OWNERS)
    facts = []
    seen = set()
    for owner in owners:
        _need(type(owner) is ProviderPhysicalOwner)
        _need(
            type(owner.target_id) is str
            and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", owner.target_id)
        )
        _need(owner.target_id not in seen)
        _need(type(owner.archive_id) is str and re.fullmatch(_UUID, owner.archive_id))
        _need(type(owner.endpoint) is str)
        try:
            _need(str(ipaddress.ip_address(owner.endpoint)) == owner.endpoint)
        except ValueError:
            raise ProviderManifestError from None
        _need(valid_filesystem_id(owner.filesystem_id, canonical_legacy=False))
        _need(type(owner.root_inode) is int and 0 < owner.root_inode < 2**64)
        seen.add(owner.target_id)
        facts.append(
            {
                "target_id": owner.target_id,
                "archive_id": owner.archive_id,
                "endpoint": owner.endpoint,
                "filesystem_id": owner.filesystem_id,
                "root_inode": str(owner.root_inode),
            }
        )
    facts.sort(key=lambda item: item["target_id"])
    _need(len(_canonical(facts)) <= _MAX_FACT_BYTES)
    return facts


class ProtectedProviderManifestStore:
    """Existing protected local payload directory, separate from the effect journal."""

    def __init__(
        self, bootstrap: ProtectedProviderBootstrap, journal: ProviderEffectJournal
    ) -> None:
        _need(
            type(bootstrap) is ProtectedProviderBootstrap and type(journal) is ProviderEffectJournal
        )
        _need(os.getresuid() == (0, 0, 0))
        _need(journal.binds_bootstrap(bootstrap))
        descriptors_known()
        _capture_known()
        journal.require_known()
        bootstrap.validate_protected_inputs()
        self.bootstrap, self.journal = bootstrap, journal
        self.path = bootstrap.settings.runtime_directory / "payloads"
        self._pid, self._mutex = os.getpid(), threading.RLock()
        self._active, self._tainted = True, False
        self._used: set[str] = set()
        self._reserved: dict[str, int] = {}
        self._checkpoint_inputs: dict[str, FrozenOriginalCheckpointInput] = {}
        self._custody = DescriptorCustody(self)
        self._manifests: list[FrozenProviderManifest | FrozenHelperLaunch] = []
        try:
            self._descriptor, self._ancestry = _open_directory(self.path, 0)
        except BaseException:
            self._custody.opaque()
            raise
        self._custody.adopt(self._descriptor)

    def _checkpoint_known(self) -> None:
        """Pure retained-input gate before fresh metadata on any store route."""
        _need(os.getpid() == self._pid)
        for inputs in tuple(self._checkpoint_inputs.values()):
            inputs.require_known()

    def require_known(self) -> None:
        _need(os.getpid() == self._pid)
        _capture_known()
        self._custody.require_known()
        self._checkpoint_known()
        self.journal.require_known()

    def validate(self) -> None:
        self.require_known()
        _need(self._active and not self._tainted)
        self._custody.prove(self._descriptor)
        self.bootstrap.validate_protected_inputs()
        try:
            descriptor, ancestry = _open_directory(self.path, 0)
        except BaseException:
            self._custody.opaque()
            raise
        self._custody.adopt(descriptor)
        try:
            _need(ancestry == self._ancestry)
            _need(
                _identity(self._custody.stat(descriptor))
                == _identity(self._custody.stat(self._descriptor))
            )
        finally:
            self._custody.close(descriptor)

    def _capacity(self, additional: int, *, files: int = 1, consume: str | None = None) -> None:
        self.require_known()
        self._custody.prove(self._descriptor)
        total = count = 0
        reservations = {name: size for name, size in self._reserved.items() if name != consume}
        with os.scandir(self._descriptor) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                _need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1)
                _need(
                    stat.S_IMODE(info.st_mode) == _FILE_MODE and info.st_size <= _MAX_MANIFEST_BYTES
                )
                count += 1
                total += info.st_size
                _need(count <= _MAX_FILES and total <= _MAX_TOTAL_BYTES)
        _need(count + len(reservations) + files <= _MAX_FILES)
        _need(total + sum(reservations.values()) + additional <= _MAX_TOTAL_BYTES)

    def create_validation(
        self,
        message: ProviderMessage,
        *,
        lease: ProviderArchiveLease,
        inventory: tuple[ProviderPhysicalOwner, ...],
    ) -> FrozenProviderManifest:
        _need(message.request is not None and message.request.action in {"validate", "realize"})
        return self._create(message, lease=lease, inventory=inventory, phase="validate")

    def create_received_validation(self, received: object) -> FrozenProviderManifest:
        """No normal writable input exists before the concrete native issuer.

        QualifiedProviderExecutionContext is a separately designed actual owner,
        not implemented here. Received data/journal history cannot substitute it.
        This refusal borrows no original lease and publishes no files.
        """
        _need(os.getpid() == self._pid)
        self.require_known()
        from hfcache.storage_provider_received_intake import (  # noqa: PLC0415 - normal route only
            ReceivedProviderIntake,
        )

        _need(type(received) is ReceivedProviderIntake and received.bootstrap is self.bootstrap)
        cast("ReceivedProviderIntake", received).require_known()
        raise ProviderManifestError

    def _seal_qualified_validation(
        self, context: QualifiedProviderExecutionContext
    ) -> FrozenProviderManifest:
        from hfcache.storage_provider_broker import (  # noqa: PLC0415 - exact live coordinator type
            QualifiedProviderExecutionContext,
        )
        from hfcache.storage_provider_context_manifest import (  # noqa: PLC0415 - profile 3
            encode_context_manifest,
        )

        self.require_known()
        _need(type(context) is QualifiedProviderExecutionContext)
        _need(context._receiver.executor.store is self)
        context.validate()
        received = context.intake
        message, lease = received.message, context._lease
        request = message.request
        if lease is None or request is None:
            raise ProviderManifestError
        portable = None
        if portable_request(request):
            from hfcache.storage_provider_selected_original import (  # noqa: PLC0415 - portable diagnostic
                ProtectedSelectedOriginalAcquisition,
            )

            _need(context._ordinary is None and context._managed is None)
            program = context._receiver.executor.program
            if context._execution is None:
                portable = ProtectedSelectedOriginalAcquisition.portable_validation(
                    self.bootstrap, request, program
                )
            else:
                portable = context._execution._portable
                if portable is None:
                    raise ProviderManifestError
                portable.require_portable_program(request, program)
            portable.require_portable_inventory(received.context)
        mounted: dict[str, object] = {}
        if context._ordinary is not None:
            with context._ordinary_guard() as native:
                mounted["mounted_id"] = native.view.mount.mount_id
        elif context._managed is not None:
            with context._managed_guard() as (native, _ack):
                mounted["mounted_id"] = native.view.mount.mount_id
        else:
            _need(request.target_id == "default" and request.action == "validate")
            program = context._receiver.executor.program
            if program.approval.schema_version == ORIGINAL_PROBE_PROGRAM_VERSION:
                program.validate()
                probe = program.approval.original_probe
                _need(probe is not None and probe[0] == request.archive_id)
                if probe is None:
                    raise ProviderManifestError
                mounted["original_first_mkdir"] = {
                    "archive_id": probe[0],
                    "sentinel_sha256": probe[1],
                    "approval_sha256": probe[2],
                }
        with self._mutex, lease.borrow_descriptor(bootstrap=self.bootstrap) as lock_fd:
            self.validate()
            policy = _validation_policy(message)
            raw = encode_context_manifest(
                {
                    "schema_version": _CONTEXT_MANIFEST_VERSION,
                    "intake_json": received.intake.canonical_bytes.decode(),
                    **policy,
                    **self._launch_metadata(lock_fd, lease),
                    "phase": "validate",
                    "creation": None,
                    **mounted,
                }
            )
            context.validate()
            manifest = self._seal_prepared(message, lease=lease, raw=raw, phase="validate")
            if portable is not None:
                manifest._portable = portable
            return manifest

    def _seal_registered_initialization(
        self, context: QualifiedProviderExecutionContext
    ) -> FrozenProviderManifest:
        from hfcache.storage_provider_broker import (  # noqa: PLC0415 - optional registered phase
            QualifiedProviderExecutionContext,
        )
        from hfcache.storage_provider_context_manifest import (  # noqa: PLC0415 - optional registered phase
            encode_context_manifest,
        )
        from hfcache.storage_provider_registered_initialization import (  # noqa: PLC0415 - optional registered phase
            RegisteredInitialization,
        )

        self.require_known()
        _need(
            type(context) is QualifiedProviderExecutionContext
            and context._receiver.executor.store is self
        )
        owner, lease = context._item.initialization, context._lease
        if type(owner) is not RegisteredInitialization or lease is None:
            raise ProviderManifestError
        context.validate()
        received = context.intake
        with (
            owner.phase_inputs(context) as (phase, mount_id, creation),
            self._mutex,
            lease.borrow_descriptor(bootstrap=self.bootstrap) as lock_fd,
        ):
            self.validate()
            raw = encode_context_manifest(
                {
                    "schema_version": _CONTEXT_MANIFEST_VERSION,
                    "intake_json": received.intake.canonical_bytes.decode(),
                    **_validation_policy(received.message),
                    **self._launch_metadata(lock_fd, lease),
                    "phase": phase,
                    "creation": creation,
                    "mounted_id": mount_id,
                }
            )
            return self._seal_prepared(received.message, lease=lease, raw=raw, phase=phase)

    def create_initialization_parent(
        self,
        message: ProviderMessage,
        *,
        lease: ProviderArchiveLease,
        inventory: tuple[ProviderPhysicalOwner, ...],
    ) -> FrozenProviderManifest:
        """Only a separately confirmed initialize request derives parent creation."""
        self.require_known()
        self.bootstrap.authorize_control(message)
        return self._create(message, lease=lease, inventory=inventory, phase="initialize-parent")

    def create_initialization_archive(
        self,
        message: ProviderMessage,
        *,
        lease: ProviderArchiveLease,
        inventory: tuple[ProviderPhysicalOwner, ...],
        creation: ProtectedArchiveCreationGrant,
    ) -> FrozenProviderManifest:
        self.require_known()
        from hfcache.storage_provider_creation_custody import (  # noqa: PLC0415 - break custody cycle
            ProtectedArchiveCreationGrant,
        )

        _need(type(creation) is ProtectedArchiveCreationGrant)
        creation.authorize(message, bootstrap=self.bootstrap, lease=lease)
        result = self._create(
            message,
            lease=lease,
            inventory=inventory,
            phase="initialize-archive",
            creation=creation.creation_evidence,
        )
        creation.authorize(message, bootstrap=self.bootstrap, lease=lease)
        return result

    def create_initialized_validation(
        self,
        message: ProviderMessage,
        *,
        lease: ProviderArchiveLease,
        inventory: tuple[ProviderPhysicalOwner, ...],
        creation: ProtectedArchiveCreationGrant,
        initialized: ProviderPayloadPhaseFence,
    ) -> FrozenProviderManifest:
        self.require_known()
        from hfcache.storage_provider_creation import bind_initialized_archive  # noqa: PLC0415
        from hfcache.storage_provider_creation_custody import (  # noqa: PLC0415 - break custody cycle
            ProtectedArchiveCreationGrant,
        )
        from hfcache.storage_provider_executor import ProviderPayloadPhaseFence  # noqa: PLC0415

        _need(
            type(creation) is ProtectedArchiveCreationGrant
            and type(initialized) is ProviderPayloadPhaseFence
        )
        creation.authorize(message, bootstrap=self.bootstrap, lease=lease)
        _need(initialized.bootstrap is self.bootstrap and initialized.lease is lease)
        _need(
            initialized.message == message
            and initialized.cohort.scope.phase == "initialize-archive"
        )
        _need(
            initialized.receipt.phase == "running"
            and initialized.receipt.evidence_bytes is not None
        )
        initialized.validate()
        evidence = initialized.receipt.evidence_bytes
        if evidence is None:
            raise ProviderManifestError
        bind_initialized_archive(message, creation.creation_evidence, evidence)
        result = self._create(
            message,
            lease=lease,
            inventory=inventory,
            phase="initialize-validate",
            creation=creation.creation_evidence,
        )
        creation.authorize(message, bootstrap=self.bootstrap, lease=lease)
        initialized.validate()
        return result

    def _create(
        self,
        message: ProviderMessage,
        *,
        lease: ProviderArchiveLease,
        inventory: tuple[ProviderPhysicalOwner, ...],
        phase: str,
        creation: bytes | None = None,
    ) -> FrozenProviderManifest:
        """Seal one admitted validation/realization request; never reissue from JSON."""
        _need(os.getpid() == self._pid)
        self.require_known()
        with self._mutex, lease.borrow_descriptor(bootstrap=self.bootstrap) as lock_fd:
            self.validate()
            _need(len(self._used) + len(self._reserved) + 2 <= _MAX_NAMES)
            message = decode_request(encode_request(message))
            self.bootstrap.authorize(message)
            request = message.request
            if request is None or portable_request(request):
                raise ProviderManifestError
            _need(
                (phase == "validate" and request.action in {"validate", "realize"})
                or (
                    phase in {"initialize-parent", "initialize-archive", "initialize-validate"}
                    and request.action == "initialize"
                )
            )
            record = self.journal.lookup(message.operation_id)
            _need(record.message == message and not record.incomplete)
            _need(
                record.context is None
            )  # Normal context requires3 and actual issuer, never tuple1/2.
            _need(record.selected_epoch == self.bootstrap.admission_epoch())
            _need((record.process_id, record.process_start) == _process_start())
            _need(not record.events or record.events[-1].receipt.phase in {"accepted", "running"})
            facts = physical_inventory(inventory)
            body: dict[str, object] = {
                "schema_version": 1,
                "message_json": message.canonical_bytes.decode(),
                **_validation_policy(message),
                "inventory": facts,
                "inventory_digest": hashlib.sha256(
                    b"hfcache-storage-validation-inventory-v1\0" + _canonical(facts)
                ).hexdigest(),
                **self._launch_metadata(lock_fd, lease),
            }
            if phase != "validate":
                context = None
                if phase != "initialize-parent":
                    from hfcache.storage_provider_creation import (  # noqa: PLC0415 - phase-only codec
                        bind_created_child,
                    )

                    _need(creation is not None)
                    if creation is None:
                        raise ProviderManifestError
                    facts = bind_created_child(message, creation)
                    context = {"evidence_json": facts.evidence.decode(), "digest": facts.digest}
                body.update(schema_version=2, phase=phase, creation=context)
            return self._seal_prepared(message, lease=lease, raw=_canonical(body), phase=phase)

    def _launch_metadata(self, lock_fd: int, lease: ProviderArchiveLease) -> dict[str, object]:
        held = os.fstat(lock_fd)
        directory = lease.lock_parent_identity
        namespace = Path("/proc/self/ns/pid").stat()
        pid, start = _process_start()
        settings = self.bootstrap.settings
        return {
            "parent": {
                "pid": pid,
                "start_ticks": start,
                "boot_id": settings.boot_id,
                "pid_namespace_device": namespace.st_dev,
                "pid_namespace_inode": namespace.st_ino,
            },
            "child": {"uid": settings.service_uid, "gid": settings.service_gid},
            "lock": {
                "path": str(settings.archive_lock),
                "device": held.st_dev,
                "inode": held.st_ino,
                "uid": held.st_uid,
                "gid": held.st_gid,
                "parent_device": directory[0],
                "parent_inode": directory[1],
                "parent_mode": stat.S_IMODE(directory[2]),
                "parent_uid": directory[3],
                "parent_gid": directory[4],
            },
        }

    def _publish(self, name: str, raw: bytes) -> tuple[tuple[int, ...], int]:
        """Private metadata publication only; caller retains the actual authority guard."""
        self.require_known()
        _need(name not in self._used)
        self._used.add(name)  # The attempted name cannot be replayed after an unknown open.
        writable = readonly = -1
        try:
            writable = self._custody.open(
                name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                directory=self._descriptor,
                mode=_FILE_MODE,
            )
            self._custody.write(writable, raw)
            self._custody.chmod(writable, _FILE_MODE)
            self._custody.sync(writable)
            self._custody.prove(writable)
            expected = _stamp(self._custody.stat(writable))
            self._custody.close(writable)
            writable = -1
            self._custody.sync(self._descriptor)
            readonly = self._custody.open(
                name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                directory=self._descriptor,
            )
            self._custody.prove(readonly)
            _need(_stamp(self._custody.stat(readonly)) == expected)
            result, readonly = readonly, -1
            return expected, result
        except BaseException:
            self._tainted = True
            raise
        finally:
            self._custody.close_many((writable, readonly))

    def _seal_prepared(
        self, message: ProviderMessage, *, lease: ProviderArchiveLease, raw: bytes, phase: str
    ) -> FrozenProviderManifest:
        """PRIVATE seal primitive, never a normal-context authorization entry.

        The exact future qualified coordinator must enclose this call and the
        second application gate. Bytes/phase/lease alone supply no such grant.
        """
        self.require_known()
        with self._mutex:
            _need(
                phase
                in {"validate", "initialize-parent", "initialize-archive", "initialize-validate"}
            )
            message = decode_request(encode_request(message))
            _need(0 < len(raw) <= _MAX_MANIFEST_BYTES)
            _need(len(self._used) + len(self._reserved) + 2 <= _MAX_NAMES)
            self._capacity(len(raw) + _MAX_LAUNCH_BYTES, files=2)
            suffix = "validation" if phase == "validate" else phase
            name = message.operation_id + "-" + message.owner_id + "." + suffix + ".json"
            expected, readonly = self._publish(name, raw)
            pidfd = -1
            try:
                pidfd = self._custody.pidfd_open(os.getpid())
                result = FrozenProviderManifest(
                    self, message, lease, name, raw, expected, readonly, pidfd, phase=phase
                )
                self._manifests.append(result)  # Strong actual owner before validation/export.
                readonly = pidfd = -1
                result.validate()
                self._reserved[name] = _MAX_LAUNCH_BYTES
                return result
            except BaseException:
                self._tainted = True
                raise
            finally:
                self._custody.close_many((readonly, pidfd))

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        with self._mutex:
            self.require_known()
            _need(not any(manifest._active for manifest in self._manifests))
            if self._active:
                _need(not self._checkpoint_inputs)
                self._custody.close(self._descriptor)
                self._descriptor, self._active = -1, False


class FrozenProviderManifest:
    """Live readonly inputs and original donor pidfd; not process-stop custody."""

    def __init__(  # noqa: PLR0913, PLR0917 - store creates one immutable descriptor bundle
        self,
        store: ProtectedProviderManifestStore,
        message: ProviderMessage,
        lease: ProviderArchiveLease,
        name: str,
        raw: bytes,
        expected: tuple[int, ...],
        descriptor: int,
        pidfd: int,
        *,
        phase: str = "validate",
    ) -> None:
        self._store, self.message, self._lease = store, message, lease
        self.name, self._raw, self._expected = name, raw, expected
        self._descriptor, self._pidfd = descriptor, pidfd
        self._pid, self._active = os.getpid(), True
        self._launch: FrozenProviderLaunch | None = None
        self._phase = phase
        self._portable: ProtectedSelectedOriginalAcquisition | None = None

    @property
    def phase(self) -> str:
        return self._phase

    def validate(self) -> None:
        _need(os.getpid() == self._pid)
        with self._store._mutex:
            self.validate_metadata()
            self._lease.validate()

    def validate_metadata(self) -> None:
        """Retained input custody only; no admission/launch/archive I/O authority."""
        _need(os.getpid() == self._pid)
        with self._store._mutex:
            self._store.require_known()
            _need(self._active)
            self._store._custody.prove(self._descriptor)
            self._store._custody.prove(self._pidfd)
            self._store.validate()
            self._lease.validate_retained()
            _pidfd_identity(self._pidfd, self._pid)
            _need(_stamp(self._store._custody.stat(self._descriptor)) == self._expected)
            _need(
                _stamp(
                    self._store._custody.named_stat(self.name, directory=self._store._descriptor)
                )
                == self._expected
            )
            _need(self._store._custody.read(self._descriptor, _MAX_MANIFEST_BYTES) == self._raw)

    @contextmanager
    def borrow(self) -> Generator[tuple[int, int, int]]:
        _need(os.getpid() == self._pid)
        self._store.require_known()
        with (
            self._store._mutex,
            self._lease.borrow_descriptor(bootstrap=self._store.bootstrap) as lock_fd,
        ):
            self.validate()
            yield self._descriptor, lock_fd, self._pidfd
            self.validate()

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        with self._store._mutex:
            if self._active:
                self._store._custody.close_many((self._descriptor, self._pidfd))
                self._descriptor = self._pidfd = -1
                self._active = False
        # Retain the manifest for reconciliation. Closing these two input FDs
        # never unlocks the original lease or claims a payload was stopped.

    def create_launch(self, sources: ProviderProgramSources) -> FrozenProviderLaunch:
        """Seal actual borrowed descriptors, never client-supplied launch settings."""
        _need(os.getpid() == self._pid)
        with self._store._mutex, self.borrow() as (manifest_fd, lock_fd, parent_pidfd):
            _need(self._launch is None and self.name in self._store._reserved)
            launch_version = _launch_schema_version(
                sources, self._raw, message=self.message, phase=self.phase
            )
            body = {
                "schema_version": launch_version,
                "uid": self._store.bootstrap.settings.service_uid,
                "gid": self._store.bootstrap.settings.service_gid,
                "interpreter": sources.interpreter,
                "manifest_fd": manifest_fd,
                "lock_fd": lock_fd,
                "parent_pidfd": parent_pidfd,
                "read_paths": list(sources.read_paths),
                "helpers": {
                    helper.name: {"fd": helper.descriptor, "sha256": helper.sha256}
                    for helper in sources.helpers
                },
            }
            raw = (json.dumps(body, sort_keys=True, separators=(",", ":")) + "\n").encode()
            decode_launch(raw)
            self._store._capacity(len(raw), consume=self.name)
            suffix = "launch" if self.phase == "validate" else self.phase + ".launch"
            name = self.message.operation_id + "-" + self.message.owner_id + "." + suffix + ".json"
            readonly = -1
            try:
                expected, readonly = self._store._publish(name, raw)
                launch = FrozenProviderLaunch(self, name, raw, expected, readonly)
                self._launch = launch  # Retain before a fallible post-publication guard.
                readonly = -1
                launch.validate()
                del self._store._reserved[self.name]
                return launch
            except BaseException:
                self._store._tainted = True
                raise
            finally:
                self._store._custody.close_many((readonly,))

    @contextmanager
    def _retirement_guard(self, fence: PayloadCohortFence) -> Generator[None]:
        _need(os.getpid() == self._pid)
        with self._store._mutex:
            self.validate_metadata()
            _need(type(fence) is PayloadCohortFence)
            fence.validate()
            expected = PayloadCohortScope(
                self.message.controller_id,
                self.message.operation_id,
                self.message.owner_id,
                self.message.request_digest,
                self.phase,
                fence.scope.cgroup,
            )
            _need(fence.scope == expected)
            record = self._store.journal.lookup(self.message.operation_id)
            _need(record.message == self.message and not record.incomplete and bool(record.events))
            outcome = record.events[-1].receipt
            _need(outcome.phase in {"observed", "refused"} and outcome.command == "execute")
            _need(
                (
                    outcome.controller_id,
                    outcome.operation_id,
                    outcome.owner_id,
                    outcome.request_digest,
                )
                == (
                    self.message.controller_id,
                    self.message.operation_id,
                    self.message.owner_id,
                    self.message.request_digest,
                )
            )
            with fence.commit_guard():
                self.validate_metadata()
                yield

    def retire(self, fence: PayloadCohortFence) -> None:
        """Retire exact input(s) only after cohort fence and journaled outcome."""
        _need(os.getpid() == self._pid)
        with self._store._mutex:
            if self._launch is not None:
                self._launch.retire(fence)
                return
            with self._retirement_guard(fence):
                os.unlink(self.name, dir_fd=self._store._descriptor)
                os.fsync(self._store._descriptor)
                self._store._reserved.pop(self.name, None)
                self.close()


class FrozenProviderLaunch:
    """Root-owned launch input; closing it proves neither stop nor lease release."""

    def __init__(
        self,
        manifest: FrozenProviderManifest,
        name: str,
        raw: bytes,
        expected: tuple[int, ...],
        descriptor: int,
    ) -> None:
        self._manifest, self.name = manifest, name
        self._raw, self._expected, self._descriptor = raw, expected, descriptor
        self._pid, self._active = os.getpid(), True

    def validate(self) -> None:
        self.validate_metadata()
        self._manifest._lease.validate()

    def validate_metadata(self) -> None:
        _need(os.getpid() == self._pid)
        store = self._manifest._store
        with store._mutex:
            store.require_known()
            _need(self._active)
            store._custody.prove(self._descriptor)
            self._manifest.validate_metadata()
            _need(_stamp(store._custody.stat(self._descriptor)) == self._expected)
            _need(
                _stamp(store._custody.named_stat(self.name, directory=store._descriptor))
                == self._expected
            )
            _need(store._custody.read(self._descriptor, _MAX_LAUNCH_BYTES) == self._raw)

    @contextmanager
    def borrow_descriptor(self) -> Generator[int]:
        _need(os.getpid() == self._pid)
        self._manifest._store.require_known()
        with self._manifest._store._mutex:
            self.validate()
            yield self._descriptor
            self.validate()

    def close(self) -> None:
        _need(os.getpid() == self._pid)
        with self._manifest._store._mutex:
            if self._active:
                self._manifest._store._custody.close(self._descriptor)
                self._descriptor, self._active = -1, False

    def retire(self, fence: PayloadCohortFence) -> None:
        manifest = self._manifest
        with manifest._retirement_guard(fence):
            self.validate_metadata()
            try:
                os.unlink(self.name, dir_fd=manifest._store._descriptor)
                os.unlink(manifest.name, dir_fd=manifest._store._descriptor)
                os.fsync(manifest._store._descriptor)
            except BaseException:
                manifest._store._tainted = True
                raise
            self.close()
            manifest.close()
