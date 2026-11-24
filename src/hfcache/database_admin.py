"""Private database transition commands; root publication and service SQL stay separate.

No command manufactures a deployment qualification. Production consumes a
protected current cgroup/interlock qualification; owned fixtures inject that
constructor capability and an explicit source-only publication context.
"""

import argparse
import hashlib
import os
import stat
import time
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Self, cast

from pydantic import Field, model_validator

from hfcache import read_database
from hfcache.api.auth import AdminCapability, AuthenticationMethod, CredentialClass, Principal
from hfcache.api.basic import ProtectedAdministratorRecord
from hfcache.api.credential_sources import source_path
from hfcache.api.lifecycle import open_directory
from hfcache.authority_fencing import (
    AuthorityMaintenanceGuard,
    TransitionGuard,
    TransitionInterlock,
    load_cgroup_guard,
)
from hfcache.authority_guard import read_barrier
from hfcache.authority_import import AuthorityImport
from hfcache.authority_models import (
    AuthorityModel,
    ImportDelegation,
    ImportInventory,
    LegacyRecord,
    SelectionIdentity,
    canonical,
    decode_json,
    identity_digest,
    value_digest,
)
from hfcache.authority_selection import (
    AuthorityContext,
    AuthorityMarker,
    ClosedAuthorityBarrier,
    decode_marker,
    intended_marker,
    interrupted_marker,
    publish_marker,
    repair_marker,
)
from hfcache.authority_sources import (
    AuthoritySources,
    HostAttestation,
    ProtectedHostAttestations,
    SourcePlan,
    inventory,
)
from hfcache.config import validate_config_mapping
from hfcache.database_backup import (
    DatabaseBackups,
    _ImageIndex,
    inspect_native_replica,
    verify_backup,
    verify_live_replica,
    verify_unselected_replica,
)
from hfcache.database_backup_models import DatabaseIdentity  # noqa: TC001 - runtime Pydantic field
from hfcache.database_restore import DatabaseRestore
from hfcache.errors import HfcacheError, OperationError
from hfcache.job_bootstrap import bootstrap_digest
from hfcache.job_models import SchemaOne  # noqa: TC001 - runtime Pydantic field
from hfcache.models import RunIdField, Sha256  # noqa: TC001 - runtime Pydantic fields
from hfcache.read_database import ReadIndex, Statement
from hfcache.server_config import validate_server_config_mapping
from hfcache.storage_sql import STORAGE_PROVIDER_VERSION

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Sequence

    from hfcache.config import ApplicationConfig
    from hfcache.server_config import ServerConfig

_MAX_PROPOSAL = 8 * 1024 * 1024
_MAX_RAW_BACKUP = 4 * 1024 * 1024 * 1024
_MAX_RAW_FILE = 8 * 1024 * 1024
_MAX_RAW_MEMBERS = 32768
_ROOT_MODE = 0o640
_PRIVATE_MODE = 0o600
_ROW_LIMIT = 100
_DIRECTORY_MODE = 0o700
_ROOT_PHASES = frozenset(
    {"freeze_bootstrap", "freeze", "publish", "repair_bootstrap", "selected_release"}
)
_ROOT_QUALIFICATION = Path("/etc/hfcache/authority-maintenance-qualification.json")

type GuardFactory = Callable[[str, str], AuthorityMaintenanceGuard]


class MaintenancePrerequisiteError(OperationError):
    """Only fixed source-defined safe operator text is exposed by the CLI."""


def _held(
    message: str = "Database transition is held; preserve all original and partial evidence",
) -> MaintenancePrerequisiteError:
    return MaintenancePrerequisiteError(code="HFAPI023", status_code=503, message=message)


class ImportIdentityProjection(AuthorityModel):
    authentication_method: Literal["basic"]
    credential_class: Literal["rest-writer"]
    subject: str = Field(min_length=1, max_length=128, pattern=r"\A[A-Za-z0-9][A-Za-z0-9._:-]*\z")
    source_reference: str = Field(min_length=1, max_length=4096)
    grant: Literal["config-write/import"]


class SourceBackupMember(AuthorityModel):
    original_path: str = Field(min_length=1, max_length=4096)
    member: str = Field(pattern=r"\Asource-[0-9]{5}\z")
    bytes: int = Field(strict=True, ge=0, le=_MAX_RAW_FILE)
    sha256: Sha256


class SourceBackupManifest(AuthorityModel):
    schema_version: SchemaOne
    sources_digest: Sha256
    members: tuple[SourceBackupMember, ...] = Field(max_length=_MAX_RAW_MEMBERS)
    total_bytes: int = Field(strict=True, ge=0, le=_MAX_RAW_BACKUP)
    original_file_manifest_json: str = Field(min_length=2, max_length=4 * 1024 * 1024)

    @model_validator(mode="after")
    def complete(self) -> Self:
        if (
            sum(member.bytes for member in self.members) != self.total_bytes
            or [member.member for member in self.members]
            != [f"source-{n:05d}" for n in range(len(self.members))]
            or [member.original_path for member in self.members]
            != sorted({member.original_path for member in self.members})
            or not isinstance(decode_json(self.original_file_manifest_json), dict)
        ):
            message = "source backup manifest count, ordering or bytes differ"
            raise ValueError(message)
        return self


class RootProposal(AuthorityModel):
    schema_version: SchemaOne
    kind: Literal["cutover", "restore", "downgrade", "backup"]
    transition_id: RunIdField
    intent_digest: Sha256
    server_config_digest: Sha256
    bootstrap_digest: Sha256
    database_directory: str = Field(min_length=1, max_length=4096)
    database_owner_uid: int = Field(strict=True, ge=0, le=4294967294)
    database_owner_gid: int = Field(strict=True, ge=0, le=4294967294)
    cutover_proposal: str | None = Field(max_length=4096)
    cutover_proposal_digest: Sha256 | None
    restore_bundle: str | None = Field(max_length=4096)
    restore_manifest_digest: Sha256 | None
    history_export: str | None = Field(max_length=4096)
    release_backup: str | None = Field(max_length=4096)
    release_proposal: str | None = Field(max_length=4096)
    initial_selection: SelectionIdentity | None
    initial_native_identity: DatabaseIdentity | None
    initial_logical_digest: Sha256
    initial_source_files_digest: Sha256
    root_guard_digest: Sha256
    root_proof_digest: Sha256
    qualification_profile_digest: Sha256
    host_attestations: dict[Sha256, Sha256] = Field(max_length=256)
    source_plan: SourcePlan | None
    sources_digest: Sha256 | None
    source_files_json: str | None = Field(max_length=4 * 1024 * 1024)
    record_digests: tuple[Sha256, ...] = Field(max_length=8192)
    configuration_digest: Sha256 | None
    original_bytes: int = Field(strict=True, ge=0, le=536870912)
    raw_sources_bundle: str | None = Field(max_length=4096)
    raw_sources_manifest_digest: Sha256 | None
    import_identity: ImportIdentityProjection | None
    pre_backup: str | None = Field(max_length=4096)
    final_backup: str | None = Field(max_length=4096)
    service_proposal: str | None = Field(max_length=4096)

    @model_validator(mode="after")
    def coherent(self) -> Self:
        cutover = self.kind == "cutover"
        if (
            (
                cutover
                and (
                    self.initial_selection is not None
                    or self.cutover_proposal is not None
                    or self.cutover_proposal_digest is not None
                    or self.import_identity is None
                )
            )
            or (
                not cutover
                and (
                    self.initial_selection is None
                    or self.cutover_proposal is None
                    or self.cutover_proposal_digest is None
                    or self.import_identity is not None
                )
            )
            or ((self.kind == "restore") != (self.restore_bundle is not None))
            or ((self.kind == "restore") != (self.restore_manifest_digest is not None))
            or ((self.kind == "restore") != (self.release_backup is not None))
            or ((self.kind == "restore") != (self.release_proposal is not None))
            or ((self.kind == "downgrade") != (self.history_export is not None))
            or self.final_backup is None
            or self.service_proposal is None
            or (
                cutover
                and (
                    self.source_plan is None
                    or self.sources_digest is None
                    or self.source_files_json is None
                    or self.configuration_digest is None
                    or self.pre_backup is None
                    or self.raw_sources_bundle is None
                    or self.raw_sources_manifest_digest is None
                )
            )
        ):
            message = "root transition proposal variant is incomplete"
            raise ValueError(message)
        if self.source_files_json is not None and not isinstance(
            decode_json(self.source_files_json), dict
        ):
            message = "root source manifest must be a bounded object"
            raise ValueError(message)
        return self


class ServiceProposal(AuthorityModel):
    schema_version: SchemaOne
    kind: Literal["cutover", "backup", "restore_hold", "restore_release", "downgrade"]
    root_proposal: str = Field(min_length=1, max_length=4096)
    root_proposal_digest: Sha256
    root_transition_id: RunIdField
    native_transition_id: RunIdField
    selection: SelectionIdentity
    database_directory: str = Field(min_length=1, max_length=4096)
    database_owner_uid: int = Field(strict=True, ge=0, le=4294967294)
    backup_bundle: str = Field(min_length=1, max_length=4096)
    backup_manifest_digest: Sha256
    native_logical_digest: Sha256
    execution_id: RunIdField | None
    restore_id: RunIdField | None
    service_guard_digest: Sha256

    @model_validator(mode="after")
    def coherent(self) -> Self:
        if (self.kind in {"restore_hold", "restore_release"}) != (self.restore_id is not None) or (
            self.restore_id is not None and self.execution_id is None
        ):
            message = "restore handoff requires its exact logical execution and restore identity"
            raise ValueError(message)
        return self


def _path(value: str | Path) -> Path:
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or str(path) != str(value):
        raise _held()
    return path


def _facts(value: os.stat_result) -> tuple[int, ...]:
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_uid,
        value.st_gid,
        value.st_nlink,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def _protected_parent(path: Path, owner: int) -> int:
    descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in (*path.parent.parts[1:], None):
            facts = os.fstat(descriptor)
            if facts.st_uid not in {0, owner} or (
                stat.S_IMODE(facts.st_mode) & 0o022
                and not (facts.st_uid == 0 and facts.st_mode & stat.S_ISVTX)
            ):
                message = (
                    "Protected input and output parents must have approved ownership "
                    "and no writable ancestor"
                )
                raise _held(message)  # noqa: TRY301 - close exact held parent descriptor on failure
            if part is None:
                break
            following = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=descriptor
            )
            os.close(descriptor)
            descriptor = following
    except BaseException:
        os.close(descriptor)
        raise
    else:
        return descriptor


def _read(
    path: Path, maximum: int = _MAX_PROPOSAL, *, owner: int | None = None, allow_empty: bool = False
) -> bytes:
    """Pinned read, including an approved cross-owner proposal when invoked by root."""
    parent = descriptor = -1
    try:
        expected = os.geteuid() if owner is None else owner
        parent = _protected_parent(_path(path), expected)
        descriptor = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent
        )
        before = os.fstat(descriptor)
        if expected != os.geteuid() and os.geteuid() != 0 and expected != 0:
            raise _held()
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != expected
            or before.st_nlink != 1
            or stat.S_IMODE(before.st_mode) not in {0o400, 0o440, 0o600, 0o640}
            or not (0 if allow_empty else 1) <= before.st_size <= maximum
        ):
            raise _held()
        raw = bytearray()
        while len(raw) <= maximum:
            chunk = os.read(descriptor, min(65536, maximum + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
        linked = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if (
            len(raw) != before.st_size
            or _facts(before) != _facts(os.fstat(descriptor))
            or _facts(before) != _facts(linked)
        ):
            raise _held()
        return bytes(raw)
    except OSError:
        raise _held() from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if parent >= 0:
            os.close(parent)


def _new_file(path: Path, raw: bytes, *, mode: int = _PRIVATE_MODE, gid: int | None = None) -> None:
    if len(raw) > _MAX_PROPOSAL:
        message = (
            "Private proposal exceeds its bounded capacity; preserve sources without truncation"
        )
        raise _held(message)
    parent = descriptor = -1
    try:
        parent = _protected_parent(_path(path), os.geteuid())
        descriptor = os.open(
            path.name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            mode,
            dir_fd=parent,
        )
        if gid is not None:
            os.fchown(descriptor, -1, gid)
        os.fchmod(descriptor, mode)
        remaining = memoryview(raw)
        while remaining:
            written = os.write(descriptor, remaining)
            if written <= 0:
                raise _held()
            remaining = remaining[written:]
        os.fsync(descriptor)
        os.fsync(parent)
    except OSError:
        message = "New private output already exists or is unavailable; preserve partial evidence"
        raise _held(message) from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if parent >= 0:
            os.close(parent)


def _new_or_exact(path: Path, raw: bytes) -> None:
    if path.exists():
        if _read(path) != raw:
            raise _held()
    else:
        _new_file(path, raw)


def _encoded(value: AuthorityModel | dict) -> bytes:
    data = value.model_dump(mode="json") if isinstance(value, AuthorityModel) else value
    return (canonical(data) + "\n").encode()


def _projection(settings: _Settings) -> ImportIdentityProjection:
    server = settings.server
    if server.basic is None:
        message = "A current protected configured administrator is required for import delegation"
        raise _held(message)
    reference = server.basic.administrator
    actual = source_path(reference, os.environ)
    service_uid, _gid = settings.service_owner()
    owner = actual.stat(follow_symlinks=False).st_uid
    if owner not in {settings.root_uid, service_uid}:
        message = "Configured administrator record has no approved protected owner"
        raise _held(message)
    raw = _read(actual, 8192, owner=owner)
    record = ProtectedAdministratorRecord.model_validate_json(canonical(decode_json(raw)))
    source = (
        "file:" + str(reference.file)
        if reference.file is not None
        else "systemd:" + str(reference.systemd_name)
    )
    return ImportIdentityProjection(
        authentication_method="basic",
        credential_class="rest-writer",
        subject=record.subject,
        source_reference=source,
        grant="config-write/import",
    )


def _principal(projection: ImportIdentityProjection) -> Principal:
    return Principal(
        CredentialClass.REST_WRITER,
        authentication_method=AuthenticationMethod.BASIC,
        subject=projection.subject,
        admin_capabilities=frozenset({AdminCapability.CONFIG_WRITE}),
    )


@dataclass(frozen=True)
class _Settings:
    server: ServerConfig
    bootstrap: ApplicationConfig
    server_digest: str
    context: AuthorityContext
    factory: Callable[[str, str], AuthorityMaintenanceGuard] | None
    checkpoint: Callable[[str], None] | None = None

    @property
    def fixture(self) -> bool:
        return self.context.qualification == "owned-process-fixture"

    @property
    def root_uid(self) -> int:
        return self.context.publisher_uid

    def role(self, *, root: bool) -> None:
        if not self.fixture and ((root and os.geteuid() != 0) or (not root and os.geteuid() == 0)):
            message = (
                "Root publication and service-owned SQLite require their separate "
                "approved identities"
            )
            raise _held(message)

    def root_interlocks(self, sources: SourcePlan | None) -> tuple[TransitionInterlock, ...]:
        """Current presence decides required locks; only a live complete fence proves stop."""
        directory = (
            self.context.selection_file.parent / "root-helper"
            if self.fixture
            else Path("/etc/hfcache")
        )
        locks = (
            ("configuration", directory / ".configuration.lock"),
            ("scheduler", directory / ".host-actions.lock"),
        )
        artifacts = [
            directory / "host-helper-policy.json",
            directory / "host-helper-deployment.json",
            directory / "host-helper.key",
            directory / "host-helper-selinux.json",
        ]
        artifacts += (
            [directory / "hfcache-host-helper", directory / "hfcache-host-helper.service"]
            if self.fixture
            else [
                Path("/usr/local/libexec/hfcache-host-helper"),
                Path("/etc/systemd/system/hfcache-host-helper.service"),
            ]
        )
        bindings = frozenset(artifacts[-2:])
        needed = self.server.host_helper.enabled or bool(
            sources is not None
            and (
                sources.host_exports or sources.imported_schedules or sources.scheduled_observations
            )
        )
        for path in [*(path for _role, path in locks), *artifacts]:
            try:
                facts = path.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                message = (
                    "Host lane presence is uncertain; preserve evidence and provide "
                    "the qualified original root interlocks"
                )
                raise _held(message) from None
            needed = True
            parent = _protected_parent(path, self.root_uid)
            os.close(parent)
            # The rootless installer uses these two root-owned links. Presence
            # requires both original locks; their targets confer no authority.
            binding = path in bindings and stat.S_ISLNK(facts.st_mode)
            if (
                (not stat.S_ISREG(facts.st_mode) and not binding)
                or facts.st_uid != self.root_uid
                or facts.st_nlink != 1
                or (not binding and stat.S_IMODE(facts.st_mode) & 0o022)
            ):
                raise _held()
        if not needed:
            return ()
        gid = os.getegid() if self.fixture else 0
        for _role, path in locks:
            try:
                parent = _protected_parent(path, self.root_uid)
                os.close(parent)
                facts = path.stat(follow_symlinks=False)
                if (
                    not stat.S_ISREG(facts.st_mode)
                    or facts.st_uid != self.root_uid
                    or facts.st_gid != gid
                    or facts.st_nlink != 1
                    or stat.S_IMODE(facts.st_mode) != _PRIVATE_MODE
                ):
                    raise _held()
            except OSError, HfcacheError:
                message = (
                    "Provision and drain the original root configuration and host-action "
                    "locks before root maintenance; no replacement lock may be synthesized"
                )
                raise _held(message) from None
        return tuple(TransitionInterlock(role, path, uid=self.root_uid) for role, path in locks)

    @contextmanager
    def hold(
        self, operation: str, digest: str, *, sources: SourcePlan | None = None
    ) -> Generator[TransitionGuard]:
        owner, _gid = self.service_owner()
        api = (
            self.context.selection_file.parent / "api.lock"
            if self.fixture
            else Path("/run/hfcache/api.lock")
        )
        root_locks = self.root_interlocks(sources) if operation in _ROOT_PHASES else ()
        if self.factory is not None:
            factory = self.factory(operation, digest)
        else:
            from hfcache.authority_runtime import (  # noqa: PLC0415 - qualified production only
                runtime_interlocks,
            )

            jobs = self.server.authority.jobs
            if jobs is None or jobs.qualification_file is None:
                message = "A protected current deployment qualification file is required"
                raise _held(message)
            expected = (
                *runtime_interlocks(self.server, api_instance_lock_path=api, service_uid=owner),
                *root_locks,
            )
            qualification = _ROOT_QUALIFICATION if root_locks else jobs.qualification_file
            factory = load_cgroup_guard(
                qualification, identity_digest=digest, expected_interlocks=expected
            )
        if not isinstance(factory, AuthorityMaintenanceGuard):
            raise _held()
        with factory.hold(operation, digest) as live:
            if live.qualification != self.context.qualification or not any(
                member.role == "startup" and member.path == str(api) and member.uid == owner
                for member in live.request.interlocks
            ):
                message = "The actual approved API lifetime interlock must remain held"
                raise _held(message)
            held = {(member.role, member.path, member.uid) for member in live.request.interlocks}
            if any((lock.role, str(lock.path), lock.uid) not in held for lock in root_locks) or (
                operation not in _ROOT_PHASES
                and any(role in {"configuration", "scheduler"} for role, _path, _uid in held)
            ):
                message = (
                    "Root helper lanes require their independently qualified original interlocks; "
                    "service qualification must retain only service authority"
                )
                raise _held(message)
            yield live

    def service_owner(self) -> tuple[int, int]:
        directory = self.server.state_directory
        descriptor = open_directory(directory)
        try:
            facts = os.fstat(descriptor)
            if stat.S_IMODE(facts.st_mode) != _DIRECTORY_MODE or (
                not self.fixture and facts.st_uid == 0
            ):
                message = (
                    "Existing legacy service state must identify the approved "
                    "non-root database owner"
                )
                raise _held(message)
            return facts.st_uid, facts.st_gid
        finally:
            os.close(descriptor)

    def output(self, path: Path, *, owner_uid: int | None = None) -> Path:
        path = _path(path)
        directory = self.server.read_index.directory
        archive = self.bootstrap.storage.archive_root
        roots = [archive, self.server.state_directory]
        if directory is not None:
            roots.append(directory)
        jobs = self.server.authority.jobs
        if jobs is not None:
            roots.extend(
                [
                    jobs.instance_lock_directory,
                    jobs.writer_socket,
                    jobs.verifier_socket,
                    jobs.companion_lock,
                ]
            )
        if any(path.is_relative_to(root) or root.is_relative_to(path) for root in roots):
            message = "Transition output must remain outside archive and database trees"
            raise _held(message)
        parent = _protected_parent(path, os.geteuid() if owner_uid is None else owner_uid)
        os.close(parent)
        return path


def _load(
    args: argparse.Namespace,
    guard_factory: GuardFactory | None,
    authority_selection_file: Path | None,
    checkpoint: Callable[[str], None] | None = None,
) -> _Settings:
    if (guard_factory is None) != (authority_selection_file is None) or (
        checkpoint is not None and guard_factory is None
    ):
        raise _held()
    context = (
        AuthorityContext.production()
        if authority_selection_file is None
        else AuthorityContext.source_fixture(_path(authority_selection_file))
    )
    owner = context.publisher_uid
    raw = _read(_path(args.server_config), owner=owner)
    server = validate_server_config_mapping(
        tomllib.loads(raw.decode()), authority_selection_file=authority_selection_file
    )
    bootstrap_raw = _read(server.archive_config, owner=owner)
    bootstrap = validate_config_mapping(tomllib.loads(bootstrap_raw.decode()))
    if server.read_index.profile != "indexed" or server.read_index.directory is None:
        message = "An explicit local indexed database profile is required"
        raise _held(message)
    return _Settings(
        server, bootstrap, hashlib.sha256(raw).hexdigest(), context, guard_factory, checkpoint
    )


def _summary(captured: ImportInventory) -> dict:
    counts = {}
    for record in captured.records:
        counts[record.family] = counts.get(record.family, 0) + 1
    return {
        "archive_id": captured.archive_id,
        "sources_digest": captured.sources_digest,
        "records": len(captured.records),
        "families": counts,
        "original_bytes": captured.total_bytes,
        "structural_ready": captured.ready,
        "authority_granted": False,
    }


def _root_path(settings: _Settings, transition: str) -> Path:
    path = settings.context.selection_file
    return path.with_name(f".{path.name}.{transition}.proposal")


def _root_proposal(settings: _Settings, path: Path) -> tuple[RootProposal, str]:
    raw = _read(_path(path), owner=settings.root_uid)
    proposal = RootProposal.decode(raw)
    if (
        _root_path(settings, proposal.transition_id) != path
        or proposal.server_config_digest != settings.server_digest
        or proposal.bootstrap_digest != bootstrap_digest(settings.bootstrap)
        or proposal.database_directory != str(settings.server.read_index.directory)
    ):
        raise _held()
    return proposal, hashlib.sha256(raw).hexdigest()


def _same_inventory(proposal: RootProposal, captured: ImportInventory) -> None:
    if (
        captured.sources_digest != proposal.sources_digest
        or captured.file_manifest_json != proposal.source_files_json
        or tuple(r.evidence_digest() for r in captured.records) != proposal.record_digests
        or value_digest(decode_json(captured.configuration_json)) != proposal.configuration_digest
        or captured.total_bytes != proposal.original_bytes
    ):
        message = "Original source set changed; preserve both sources and import provenance"
        raise _held(message)


def _source_members(captured: ImportInventory) -> dict[str, str]:
    manifest = decode_json(captured.file_manifest_json)
    if not isinstance(manifest, dict):
        raise _held()
    members = {}
    for name, facts in manifest.items():
        if not isinstance(facts, dict):
            raise _held()
        digest = facts.get("sha256")
        if digest is not None:
            if not isinstance(digest, str):
                raise _held()
            members[name] = digest
    for record in captured.records:
        if record.family.startswith("host_"):
            metadata = decode_json(record.metadata_json)
            if not isinstance(metadata, dict) or not isinstance(
                metadata.get("attestation_path"), str
            ):
                message = "Current protected host attestation and original backup are required"
                raise _held(message)
            path = _path(metadata["attestation_path"])
            attested = HostAttestation.decode(
                _read(path, owner=0 if os.geteuid() == 0 else os.geteuid())
            )
            for member in (path, _path(attested.source_file), _path(attested.backup_file)):
                raw = _read(member, _MAX_RAW_FILE, owner=member.stat(follow_symlinks=False).st_uid)
                members[str(member)] = hashlib.sha256(raw).hexdigest()
    return members


def _raw_backup(settings: _Settings, captured: ImportInventory, bundle: Path) -> str:
    bundle = settings.output(bundle)
    bundle.mkdir(mode=0o700)
    before = _source_members(captured)
    if len(before) > _MAX_RAW_MEMBERS:
        message = "Source backup exceeds its finite member capacity; preserve original stores"
        raise _held(message)
    members = []
    total = 0
    for number, (name, digest) in enumerate(sorted(before.items())):
        path = _path(name)
        raw = _read(
            path, _MAX_RAW_FILE, owner=path.stat(follow_symlinks=False).st_uid, allow_empty=True
        )
        total += len(raw)
        if total > _MAX_RAW_BACKUP or hashlib.sha256(raw).hexdigest() != digest:
            message = (
                "Source backup changed or exceeds capacity; preserve partial bundle and originals"
            )
            raise _held(message)
        stored = f"source-{number:05d}"
        _new_file(bundle / stored, raw)
        members.append(
            {"original_path": name, "member": stored, "bytes": len(raw), "sha256": digest}
        )
    if _source_members(captured) != before:
        raise _held()
    manifest = SourceBackupManifest(
        schema_version=1,
        sources_digest=captured.sources_digest,
        members=tuple(SourceBackupMember.model_validate(member) for member in members),
        total_bytes=total,
        original_file_manifest_json=captured.file_manifest_json,
    )
    raw = _encoded(manifest)
    _new_file(bundle / "manifest.json", raw)
    directory = open_directory(bundle)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    return hashlib.sha256(raw).hexdigest()


def _verify_raw(proposal: RootProposal, settings: _Settings) -> None:
    if proposal.raw_sources_bundle is None or proposal.raw_sources_manifest_digest is None:
        raise _held()
    bundle = _path(proposal.raw_sources_bundle)
    raw = _read(bundle / "manifest.json", owner=settings.root_uid)
    if hashlib.sha256(raw).hexdigest() != proposal.raw_sources_manifest_digest:
        raise _held()
    manifest = SourceBackupManifest.decode(raw)
    if (
        manifest.sources_digest != proposal.sources_digest
        or manifest.original_file_manifest_json != proposal.source_files_json
    ):
        raise _held()
    expected = {"manifest.json"}
    total = 0
    for member in manifest.members:
        content = _read(
            bundle / member.member, _MAX_RAW_FILE, owner=settings.root_uid, allow_empty=True
        )
        if len(content) != member.bytes or hashlib.sha256(content).hexdigest() != member.sha256:
            raise _held()
        total += len(content)
        expected.add(member.member)
    if total != manifest.total_bytes or {p.name for p in bundle.iterdir()} != expected:
        raise _held()


def _root_bootstrap(  # noqa: PLR0912, PLR0915 - ordered root drain/capture/publication
    args: argparse.Namespace, settings: _Settings
) -> dict:
    settings.role(root=True)
    plan = SourcePlan.decode(_read(_path(args.source_plan), owner=settings.root_uid))
    if plan.api_operations != str(settings.server.state_directory):
        message = "The complete configured legacy public operation namespace must be inventoried"
        raise _held(message)
    AuthorityMarker(
        schema_version=1,
        phase="frozen",
        transition_id=args.transition_id,
        selection=None,
        restore_id=None,
        execution_id=None,
    )
    projection = _projection(settings)
    owner, gid = settings.service_owner()
    outputs = {
        name: str(
            settings.output(
                getattr(args, name),
                owner_uid=owner
                if name in {"pre_backup", "final_backup", "service_proposal"}
                else settings.root_uid,
            )
        )
        for name in ("raw_backup", "pre_backup", "final_backup", "service_proposal", "workspace")
    }
    paths = [_path(value) for value in outputs.values()] + [settings.context.selection_file]
    for ordinal, path in enumerate(paths):
        if any(
            path.is_relative_to(other) or other.is_relative_to(path) for other in paths[:ordinal]
        ):
            message = "Transition output paths must be distinct and must not contain one another"
            raise _held(message)
    binding = value_digest(
        {
            "operation": "freeze_bootstrap",
            "transition_id": args.transition_id,
            "server_config_digest": settings.server_digest,
            "bootstrap_digest": bootstrap_digest(settings.bootstrap),
            "source_plan": plan.model_dump(mode="json"),
            "import_identity": projection.model_dump(mode="json"),
            "outputs": outputs,
        }
    )
    if args.dry_run:
        return {"intent_digest": binding, "authority_granted": False}
    directory = settings.server.read_index.directory
    if not (directory is not None):
        raise _held()
    with settings.hold("freeze_bootstrap", binding, sources=plan) as live:
        if _projection(settings) != projection:
            message = "Current administrator identity changed during drain"
            raise _held(message)
        if read_barrier(settings.context.selection_file) is not None:
            message = "Existing transition barrier requires its exact continuation or repair"
            raise _held(message)
        if directory.exists() and directory.stat(follow_symlinks=False).st_uid != owner:
            raise _held()
        unselected = verify_unselected_replica(
            directory,
            bootstrap=settings.bootstrap,
            guard=live,
            workspace=_path(outputs["workspace"]),
            owner_uid=owner,
        )
        reader = AuthoritySources(approved_source_owner_uid=owner)
        captured = reader.inventory(plan)
        checker = ProtectedHostAttestations(
            live.profile_digest, owned_fixture_uid=os.geteuid() if settings.fixture else None
        )
        proof = live.validate()
        attestations = {}
        for record in captured.records:
            if record.family.startswith("host_"):
                attestation = checker(record, proof)
                if attestation is None:
                    message = "Current protected host export attestation is required"
                    raise _held(message)
                metadata = decode_json(record.metadata_json)
                if not (isinstance(metadata, dict)):
                    raise _held()
                for value in (
                    next(h.path for h in plan.host_exports if h.source_id == record.source_id),
                    metadata["attestation_path"],
                ):
                    facts = _path(value).stat(follow_symlinks=False)
                    if stat.S_IMODE(facts.st_mode) != _ROOT_MODE or facts.st_gid != gid:
                        message = (
                            "Provide separate root-protected nonsecret projection and "
                            "attestation files with approved service-group read access; "
                            "keep original host workspaces private"
                        )
                        raise _held(message)
                attestations[record.evidence_digest()] = attestation
        raw_digest = _raw_backup(settings, captured, _path(outputs["raw_backup"]))
        _same_inventory_check = reader.inventory(plan)
        if _same_inventory_check != captured:
            raise _held()
        for record in captured.records:
            if record.family.startswith("host_") and checker(record, live.validate()) is None:
                raise _held()
        proposal = RootProposal(
            schema_version=1,
            kind="cutover",
            transition_id=args.transition_id,
            intent_digest=binding,
            server_config_digest=settings.server_digest,
            bootstrap_digest=bootstrap_digest(settings.bootstrap),
            database_directory=str(directory),
            database_owner_uid=owner,
            database_owner_gid=gid,
            cutover_proposal=None,
            cutover_proposal_digest=None,
            restore_bundle=None,
            restore_manifest_digest=None,
            history_export=None,
            release_backup=None,
            release_proposal=None,
            initial_selection=None,
            initial_native_identity=unselected.identity,
            initial_logical_digest=unselected.logical_digest,
            initial_source_files_digest=unselected.source_files_digest,
            root_guard_digest=live.digest,
            root_proof_digest=proof,
            qualification_profile_digest=live.profile_digest,
            host_attestations=attestations,
            source_plan=plan,
            sources_digest=captured.sources_digest,
            source_files_json=captured.file_manifest_json,
            record_digests=tuple(r.evidence_digest() for r in captured.records),
            configuration_digest=value_digest(decode_json(captured.configuration_json)),
            original_bytes=captured.total_bytes,
            raw_sources_bundle=outputs["raw_backup"],
            raw_sources_manifest_digest=raw_digest,
            import_identity=projection,
            pre_backup=outputs["pre_backup"],
            final_backup=outputs["final_backup"],
            service_proposal=outputs["service_proposal"],
        )
        target = _root_path(settings, proposal.transition_id)
        _new_file(target, _encoded(proposal), mode=_ROOT_MODE, gid=gid)
        if settings.checkpoint is not None:
            settings.checkpoint("root_proposal_complete")
        marker = AuthorityMarker(
            schema_version=1,
            phase="frozen",
            transition_id=proposal.transition_id,
            selection=None,
            restore_id=None,
            execution_id=None,
        )
        witness = publish_marker(
            settings.context.selection_file,
            marker,
            guard=live,
            context=settings.context,
            mode=_ROOT_MODE,
            gid=gid,
        )
        return {
            "phase": "frozen",
            "root_proposal": str(target),
            "root_proposal_digest": hashlib.sha256(_encoded(proposal)).hexdigest(),
            "marker_digest": witness.digest,
            **_summary(captured),
        }


def _open_index(
    settings: _Settings, *, live: TransitionGuard, existing: bool = True, migrate: bool = False
) -> ReadIndex:
    """Only initial cutover and the explicit upgrade handler admit migrations."""
    settings.role(root=False)
    index = ReadIndex(
        settings.server.read_index,
        archive_root=settings.bootstrap.storage.archive_root,
        archive_id=settings.bootstrap.storage.archive_id,
        require_existing=existing,
        expected_schema_version=None if migrate else len(read_database.MIGRATIONS),
        migration_guard=live,
        checkpoint=settings.checkpoint,
    )
    try:
        if cast("int", index.runtime["schema_version"]) >= STORAGE_PROVIDER_VERSION:
            from hfcache.storage_provider_state import (  # noqa: PLC0415 - private SQL proof
                validate_storage_provider_state,
            )

            validate_storage_provider_state(index)
    except BaseException:
        index.close()
        raise
    return index


def _check_root_marker(settings: _Settings, proposal: RootProposal) -> AuthorityMarker:
    witness = read_barrier(settings.context.selection_file)
    if witness is None:
        raise _held()
    marker = decode_marker(witness)
    if (
        marker.phase != "frozen"
        or marker.transition_id != proposal.transition_id
        or marker.selection != proposal.initial_selection
    ):
        raise _held()
    return marker


class RootAttestedHostProjections:
    """Service reads only nonsecret root evidence, never original host workspaces."""

    def __init__(self, settings: _Settings, proposal: RootProposal, live: TransitionGuard) -> None:
        self.settings, self.proposal, self.live = settings, proposal, live

    def __call__(self, record: LegacyRecord, proof: str) -> str | None:
        with self.live.commit_guard(proof):
            pass
        expected = self.proposal.host_attestations.get(record.evidence_digest())
        if (
            expected is None
            or self.live.profile_digest != self.proposal.qualification_profile_digest
        ):
            return None
        metadata = decode_json(record.metadata_json)
        if not isinstance(metadata, dict) or not isinstance(metadata.get("attestation_path"), str):
            raise _held()
        raw = _read(_path(metadata["attestation_path"]), owner=self.settings.root_uid)
        attestation = HostAttestation.decode(raw)
        if (
            hashlib.sha256(raw).hexdigest() != expected
            or attestation.profile_digest != self.live.profile_digest
            or attestation.source_digest != metadata.get("source_digest")
            or attestation.export_digest != record.source_digest
            or attestation.backup_reference != record.backup_reference
            or attestation.attestation_digest != metadata.get("attestation_digest")
            or value_digest(
                attestation.model_dump(mode="json", exclude={"attestation_digest", "export_digest"})
            )
            != attestation.attestation_digest
        ):
            raise _held()
        return expected


def _prepare(  # noqa: PLR0912, PLR0915 - one service guard spans the complete import
    args: argparse.Namespace, settings: _Settings
) -> dict:
    settings.role(root=False)
    proposal, root_digest = _root_proposal(settings, _path(args.root_proposal))
    if os.geteuid() != proposal.database_owner_uid:
        message = "Service preparation must use the original approved database owner UID"
        raise _held(message)
    if (
        proposal.kind != "cutover"
        or proposal.source_plan is None
        or proposal.import_identity is None
    ):
        raise _held()
    if (
        proposal.pre_backup is None
        or proposal.final_backup is None
        or proposal.service_proposal is None
    ):
        raise _held()
    _check_root_marker(settings, proposal)
    if _projection(settings) != proposal.import_identity:
        message = "Current configured administrator or import delegation changed"
        raise _held(message)
    binding = value_digest({"operation": "prepare", "root_proposal_digest": root_digest})
    if args.dry_run:
        return {"intent_digest": binding, "authority_granted": False}
    with settings.hold("prepare", binding) as live:
        if live.profile_digest != proposal.qualification_profile_digest:
            message = "The protected deployment profile changed; preserve the earlier proposal"
            raise _held(message)
        delegated = ImportDelegation(
            schema_version=1,
            root_proposal_digest=root_digest,
            root_guard_digest=proposal.root_guard_digest,
            subject=proposal.import_identity.subject,
            source_reference=proposal.import_identity.source_reference,
            grant="config-write/import",
            identity_projection_digest=value_digest(
                proposal.import_identity.model_dump(mode="json")
            ),
        )
        directory = _path(proposal.database_directory)
        with _open_index(
            settings, live=live, existing=proposal.initial_native_identity is not None, migrate=True
        ) as index:
            checker = RootAttestedHostProjections(settings, proposal, live)
            service = AuthorityImport(
                index, settings.bootstrap, live, delegation=delegated, attest_host=checker
            )
            with index.snapshot() as view:
                prior = view.query("SELECT generation FROM authority_state")
            if not prior:
                service.freeze()
            pre = _path(proposal.pre_backup)
            if not pre.exists():
                DatabaseBackups(
                    index,
                    bootstrap_digest=bootstrap_digest(settings.bootstrap),
                    bootstrap=settings.bootstrap,
                ).create(pre, guard=live)
            pre_verified = verify_backup(pre, bootstrap=settings.bootstrap)
            captured = inventory(proposal.source_plan)
            _same_inventory(proposal, captured)
            service.begin(
                proposal.transition_id, captured, backup_digest=pre_verified.manifest_digest
            )
            for action in (service.import_configuration, service.import_sources):
                current = _projection(settings)
                if current != proposal.import_identity:
                    raise _held()
                action(proposal.transition_id, captured, _principal(current))
            if _projection(settings) != proposal.import_identity:
                raise _held()
            selection = service.verify(
                proposal.transition_id, captured, backup_digest=pre_verified.manifest_digest
            )
            service.select(selection)
            status = service.status()
            final = _path(proposal.final_backup)
            if not final.exists():
                DatabaseBackups(
                    index,
                    bootstrap_digest=bootstrap_digest(settings.bootstrap),
                    selection=selection,
                    bootstrap=settings.bootstrap,
                ).create(final, guard=live)
        verified = verify_backup(final, expected=selection, bootstrap=settings.bootstrap)
        check = verify_live_replica(
            directory,
            verified,
            bootstrap=settings.bootstrap,
            guard=live,
            workspace=settings.output(args.workspace),
        )
        maintenance_digest = verified.manifest.maintenance_digest
        if maintenance_digest is None:
            raise _held()
        prepared = ServiceProposal(
            schema_version=1,
            kind="cutover",
            root_proposal=str(args.root_proposal),
            root_proposal_digest=root_digest,
            root_transition_id=proposal.transition_id,
            native_transition_id=status.transition_id,
            selection=selection,
            database_directory=str(directory),
            database_owner_uid=os.geteuid(),
            backup_bundle=str(final),
            backup_manifest_digest=verified.manifest_digest,
            native_logical_digest=verified.manifest.logical_digest,
            execution_id=verified.manifest.execution_id,
            restore_id=None,
            service_guard_digest=maintenance_digest,
        )
        destination = settings.output(_path(proposal.service_proposal))
        _new_or_exact(destination, _encoded(prepared))
        return {
            "phase": "native_selected_external_frozen",
            "service_proposal": str(destination),
            "proposal_digest": hashlib.sha256(_encoded(prepared)).hexdigest(),
            "selection": selection.model_dump(mode="json"),
            "replica_digest": check.digest,
        }


def _publish(  # noqa: PLR0912, PLR0915 - one fresh native/replica/marker binding
    args: argparse.Namespace, settings: _Settings
) -> dict:
    settings.role(root=True)
    root, root_digest = _root_proposal(settings, _path(args.root_proposal))
    raw = _read(_path(args.proposal), owner=root.database_owner_uid)
    prepared = ServiceProposal.decode(raw)
    expected_kind = {
        "cutover": {"cutover"},
        "backup": {"backup"},
        "restore": {"restore_hold", "restore_release"},
        "downgrade": {"downgrade"},
    }[root.kind]
    released = prepared.kind == "restore_release"
    expected_bundle = root.release_backup if released else root.final_backup
    expected_proposal = root.release_proposal if released else root.service_proposal
    if (
        prepared.kind not in expected_kind
        or str(args.proposal) != expected_proposal
        or prepared.backup_bundle != expected_bundle
        or prepared.root_proposal_digest != root_digest
        or prepared.root_transition_id != root.transition_id
        or prepared.root_proposal != str(args.root_proposal)
        or prepared.database_directory != root.database_directory
        or prepared.database_owner_uid != root.database_owner_uid
        or (root.initial_selection is not None and prepared.selection != root.initial_selection)
        or (root.kind == "cutover" and prepared.selection.generation != root.transition_id)
    ):
        raise _held()
    binding = value_digest(
        {
            "operation": "publish",
            "proposal_digest": hashlib.sha256(raw).hexdigest(),
            "root_proposal_digest": root_digest,
        }
    )
    if args.dry_run:
        return {"intent_digest": binding, "authority_granted": False}
    with settings.hold("publish", binding, sources=root.source_plan) as live:
        if live.profile_digest != root.qualification_profile_digest:
            raise _held()
        witness = read_barrier(settings.context.selection_file)
        if witness is None:
            raise _held()
        previous = decode_marker(witness)
        target_phase = (
            "restore_hold"
            if prepared.kind == "restore_hold"
            else "downgrade_hold"
            if prepared.kind == "downgrade"
            else "selected"
        )
        completed = (
            previous.phase == target_phase
            and previous.selection == prepared.selection
            and previous.transition_id == prepared.native_transition_id
            and previous.execution_id == prepared.execution_id
            and previous.restore_id
            == (prepared.restore_id if target_phase == "restore_hold" else None)
        )
        if completed:
            pass
        elif released:
            if (
                previous.phase != "restore_hold"
                or previous.selection != prepared.selection
                or previous.restore_id != prepared.restore_id
                or previous.execution_id != prepared.execution_id
            ):
                raise _held()
        elif (
            previous.phase != "frozen"
            or previous.transition_id != root.transition_id
            or previous.selection != root.initial_selection
        ):
            raise _held()
        verified = verify_backup(
            _path(prepared.backup_bundle),
            expected=prepared.selection,
            bootstrap=settings.bootstrap,
            owner_uid=root.database_owner_uid,
        )
        if (
            verified.manifest_digest != prepared.backup_manifest_digest
            or verified.manifest.logical_digest != prepared.native_logical_digest
            or verified.manifest.execution_id != prepared.execution_id
            or verified.manifest.maintenance_digest != prepared.service_guard_digest
        ):
            raise _held()
        authority, image_index = _image_authority(
            verified.bundle / verified.manifest.image_name, settings
        )
        native = authority.status()
        expected_phase = (
            "restore_paused"
            if prepared.kind == "restore_hold"
            else "frozen"
            if prepared.kind == "downgrade"
            else "selected"
        )
        if (
            authority.identity() != prepared.selection
            or native.transition_id != prepared.native_transition_id
            or native.phase != expected_phase
        ):
            raise _held()
        if prepared.restore_id is not None:
            restored = DatabaseRestore.status(image_index, prepared.restore_id)
            if (
                restored.execution_id != prepared.execution_id
                or restored.generation != prepared.selection.generation
                or ((prepared.kind == "restore_release") != (restored.state == "reconciled"))
            ):
                raise _held()
        check = verify_live_replica(
            _path(root.database_directory),
            verified,
            bootstrap=settings.bootstrap,
            guard=live,
            workspace=settings.output(args.workspace),
            owner_uid=root.database_owner_uid,
        )
        if root.kind == "cutover":
            if not (root.source_plan is not None):
                raise _held()
            captured = AuthoritySources(
                approved_source_owner_uid=root.database_owner_uid
            ).inventory(root.source_plan)
            _same_inventory(root, captured)
            _verify_raw(root, settings)
            checker = ProtectedHostAttestations(
                live.profile_digest, owned_fixture_uid=os.geteuid() if settings.fixture else None
            )
            for record in captured.records:
                if record.family.startswith("host_") and checker(
                    record, live.validate()
                ) != root.host_attestations.get(record.evidence_digest()):
                    raise _held()
        elif root.cutover_proposal is not None:
            historical, digest = _historical_cutover(settings, _path(root.cutover_proposal))
            if (
                digest != root.cutover_proposal_digest
                or historical.raw_sources_manifest_digest != root.raw_sources_manifest_digest
            ):
                raise _held()
        phase = (
            "restore_hold"
            if prepared.kind == "restore_hold"
            else "downgrade_hold"
            if prepared.kind == "downgrade"
            else "selected"
        )
        marker = AuthorityMarker(
            schema_version=1,
            phase=phase,
            transition_id=prepared.native_transition_id,
            selection=prepared.selection,
            restore_id=prepared.restore_id if phase == "restore_hold" else None,
            execution_id=prepared.execution_id,
        )
        published = (
            witness
            if completed
            else publish_marker(
                settings.context.selection_file,
                marker,
                guard=live,
                expected=witness,
                context=settings.context,
                mode=_ROOT_MODE,
                gid=root.database_owner_gid,
            )
        )
        return {
            "phase": phase,
            "selection": prepared.selection.model_dump(mode="json"),
            "marker_digest": published.digest,
            "replica_digest": check.digest,
            "whole_database_backup": prepared.backup_bundle,
            "protected_original_sources": root.raw_sources_bundle,
            "private_history_export": root.history_export,
        }


def _historical_cutover(settings: _Settings, path: Path) -> tuple[RootProposal, str]:
    """Historical source custody is evidence; its old credential/config is not a grant."""
    raw = _read(path, owner=settings.root_uid)
    root = RootProposal.decode(raw)
    if (
        root.kind != "cutover"
        or _root_path(settings, root.transition_id) != path
        or root.bootstrap_digest != bootstrap_digest(settings.bootstrap)
        or root.database_directory != str(settings.server.read_index.directory)
    ):
        raise _held()
    _verify_raw(root, settings)
    return root, hashlib.sha256(raw).hexdigest()


def _image_authority(image: Path, settings: _Settings) -> tuple[AuthorityImport, ReadIndex]:
    index = cast("ReadIndex", _ImageIndex(image, time.monotonic() + 900))
    return AuthorityImport(index, settings.bootstrap), index


def _freeze_selected(args: argparse.Namespace, settings: _Settings) -> dict:
    settings.role(root=True)
    original, original_digest = _historical_cutover(settings, _path(args.cutover_proposal))
    owner, gid = settings.service_owner()
    marker_witness = read_barrier(settings.context.selection_file)
    if marker_witness is None:
        raise _held()
    marker = decode_marker(marker_witness)
    if marker.phase != "selected" or marker.selection is None:
        message = "A selected authority must be drained before starting this maintenance transition"
        raise _held(message)
    paths: dict[str, str | None] = {
        name: str(settings.output(getattr(args, name), owner_uid=owner))
        for name in ("final_backup", "service_proposal")
    }
    for name in ("current_backup", "history_export", "release_backup", "release_proposal"):
        value = getattr(args, name)
        paths[name] = None if value is None else str(settings.output(value, owner_uid=owner))
    if (
        (args.kind == "restore")
        != (args.restore_backup is not None and args.current_backup is not None)
        or ((args.kind == "downgrade") != (args.history_export is not None))
        or ((args.kind == "restore") != (args.release_backup is not None))
        or ((args.kind == "restore") != (args.release_proposal is not None))
    ):
        message = (
            "Restore requires its exact backup and fresh-current destination; "
            "downgrade requires a private history export"
        )
        raise _held(message)
    workspace = settings.output(args.workspace)
    outputs = [_path(value) for value in paths.values() if value is not None] + [workspace]
    for n, path in enumerate(outputs):
        if any(path.is_relative_to(other) or other.is_relative_to(path) for other in outputs[:n]):
            message = "Maintenance output paths must be distinct"
            raise _held(message)
    binding = value_digest(
        {
            "operation": "freeze",
            "kind": args.kind,
            "transition_id": args.transition_id,
            "selection": marker.selection.model_dump(mode="json"),
            "cutover_proposal_digest": original_digest,
            "outputs": paths,
            "restore_backup": None
            if args.restore_backup is None
            else str(_path(args.restore_backup)),
        }
    )
    if args.dry_run:
        return {"intent_digest": binding, "authority_granted": False}
    with settings.hold("freeze", binding, sources=original.source_plan) as live:
        if read_barrier(settings.context.selection_file) != marker_witness:
            raise _held()
        directory = _path(original.database_directory)
        replica = inspect_native_replica(
            directory,
            bootstrap=settings.bootstrap,
            guard=live,
            workspace=workspace,
            owner_uid=owner,
        )
        authority, _index = _image_authority(replica.image, settings)
        authority.validate_selection(marker.selection, require_paused=False)
        if authority.status().phase != "selected":
            raise _held()
        _check_maintenance_mode(_index)
        restore = None
        if args.restore_backup is not None:
            restore = verify_backup(
                _path(args.restore_backup),
                expected=marker.selection,
                bootstrap=settings.bootstrap,
                owner_uid=owner,
            )
        root = RootProposal(
            schema_version=1,
            kind=args.kind,
            transition_id=args.transition_id,
            intent_digest=binding,
            server_config_digest=settings.server_digest,
            bootstrap_digest=bootstrap_digest(settings.bootstrap),
            database_directory=str(directory),
            database_owner_uid=owner,
            database_owner_gid=gid,
            initial_selection=marker.selection,
            initial_native_identity=replica.metadata.identity,
            initial_logical_digest=replica.metadata.logical_digest,
            initial_source_files_digest=replica.source_files_digest,
            root_guard_digest=live.digest,
            root_proof_digest=live.validate(),
            qualification_profile_digest=live.profile_digest,
            host_attestations=original.host_attestations,
            source_plan=original.source_plan,
            sources_digest=original.sources_digest,
            source_files_json=original.source_files_json,
            record_digests=original.record_digests,
            configuration_digest=original.configuration_digest,
            original_bytes=original.original_bytes,
            raw_sources_bundle=original.raw_sources_bundle,
            raw_sources_manifest_digest=original.raw_sources_manifest_digest,
            import_identity=None,
            pre_backup=paths["current_backup"],
            final_backup=paths["final_backup"],
            service_proposal=paths["service_proposal"],
            cutover_proposal=str(args.cutover_proposal),
            cutover_proposal_digest=original_digest,
            restore_bundle=None if restore is None else str(restore.bundle),
            restore_manifest_digest=None if restore is None else restore.manifest_digest,
            history_export=paths["history_export"],
            release_backup=paths["release_backup"],
            release_proposal=paths["release_proposal"],
        )
        target = _root_path(settings, root.transition_id)
        _new_file(target, _encoded(root), mode=_ROOT_MODE, gid=gid)
        if settings.checkpoint is not None:
            settings.checkpoint("root_proposal_complete")
        closed = AuthorityMarker(
            schema_version=1,
            phase="frozen",
            transition_id=root.transition_id,
            selection=root.initial_selection,
            restore_id=None,
            execution_id=marker.execution_id,
        )
        witness = publish_marker(
            settings.context.selection_file,
            closed,
            guard=live,
            expected=marker_witness,
            context=settings.context,
            mode=_ROOT_MODE,
            gid=gid,
        )
        return {
            "phase": "frozen",
            "kind": root.kind,
            "root_proposal": str(target),
            "root_proposal_digest": hashlib.sha256(_encoded(root)).hexdigest(),
            "marker_digest": witness.digest,
        }


def _service_root(
    args: argparse.Namespace, settings: _Settings, kinds: set[str]
) -> tuple[RootProposal, str]:
    settings.role(root=False)
    root, digest = _root_proposal(settings, _path(args.root_proposal))
    if (
        root.kind not in kinds
        or root.initial_selection is None
        or root.database_owner_uid != os.geteuid()
    ):
        raise _held()
    _check_root_marker(settings, root)
    return root, digest


def _seal_service(  # noqa: PLR0913, PLR0917 - exact private phase identities
    settings: _Settings,
    root: RootProposal,
    root_path: Path,
    root_digest: str,
    live: TransitionGuard,
    kind: Literal["cutover", "backup", "restore_hold", "restore_release", "downgrade"],
    *,
    workspace: Path,
    restore_id: str | None = None,
) -> dict:
    """SQL owner is already closed. A new complete image precedes the handoff."""
    if not (
        root.initial_selection is not None
        and root.final_backup is not None
        and (root.service_proposal is not None)
    ):
        raise _held()
    final = _path(root.final_backup)
    verified = verify_backup(final, expected=root.initial_selection, bootstrap=settings.bootstrap)
    authority, index = _image_authority(final / verified.manifest.image_name, settings)
    status = authority.status()
    if authority.identity() != root.initial_selection:
        raise _held()
    if kind in {"restore_hold", "restore_release"}:
        if restore_id is None:
            raise _held()
        restored = DatabaseRestore.status(index, restore_id)
        if (kind == "restore_release") != (restored.state == "reconciled"):
            raise _held()
    checked = verify_live_replica(
        _path(root.database_directory),
        verified,
        bootstrap=settings.bootstrap,
        guard=live,
        workspace=settings.output(workspace),
    )
    maintenance_digest = verified.manifest.maintenance_digest
    if maintenance_digest is None:
        raise _held()
    prepared = ServiceProposal(
        schema_version=1,
        kind=kind,
        root_proposal=str(root_path),
        root_proposal_digest=root_digest,
        root_transition_id=root.transition_id,
        native_transition_id=status.transition_id,
        selection=root.initial_selection,
        database_directory=root.database_directory,
        database_owner_uid=os.geteuid(),
        backup_bundle=str(final),
        backup_manifest_digest=verified.manifest_digest,
        native_logical_digest=verified.manifest.logical_digest,
        execution_id=verified.manifest.execution_id,
        restore_id=restore_id,
        service_guard_digest=maintenance_digest,
    )
    destination = settings.output(_path(root.service_proposal))
    if settings.checkpoint is not None:
        settings.checkpoint("maintenance_image_complete")
    _new_or_exact(destination, _encoded(prepared))
    return {
        "phase": kind,
        "service_proposal": str(destination),
        "proposal_digest": hashlib.sha256(_encoded(prepared)).hexdigest(),
        "replica_digest": checked.digest,
        "selection": prepared.selection.model_dump(mode="json"),
        "restore_id": restore_id,
    }


def _check_maintenance_mode(index: ReadIndex) -> tuple:
    with index.snapshot() as view:
        rows = view.query(
            "SELECT mode,current_incarnation_id,execution_id,claim_epoch "
            "FROM execution_control WHERE singleton=1"
        )
    if len(rows) != 1 or rows[0][0] not in {"paused", "draining", "running"}:
        message = (
            "The stopped controller mode must be supported; its mode is not stopped-owner proof"
        )
        raise _held(message)
    return rows[0]


def _pause_stopped(
    index: ReadIndex,
    live: TransitionGuard,
    barrier: ClosedAuthorityBarrier,
    selection: SelectionIdentity,
) -> None:
    """Pause only a freshly fenced closed authority, preserving every claim and outcome."""
    mode, incarnation, execution, epoch = _check_maintenance_mode(index)
    closed = barrier.validate(identity_digest(selection))
    proof = live.validate()
    if mode != "paused":

        @contextmanager
        def commit() -> Generator[None]:
            with barrier.commit_guard(closed), live.commit_guard(proof):
                yield

        index.submit(
            (
                Statement(
                    "UPDATE execution_control SET mode='paused' WHERE singleton=1 "
                    "AND mode=? AND current_incarnation_id=? AND execution_id IS ? "
                    "AND claim_epoch=? "
                    "RETURNING singleton",
                    (mode, incarnation, execution, epoch),
                    require_rows=True,
                ),
            ),
            guard=commit,
        ).result()


def _backup_command(args: argparse.Namespace, settings: _Settings) -> dict:
    root, digest = _service_root(args, settings, {"backup", "downgrade"})
    if root.initial_selection is None or root.final_backup is None:
        raise _held()
    binding = value_digest({"operation": args.command, "root_proposal_digest": digest})
    if args.dry_run:
        return {"intent_digest": binding, "authority_granted": False}
    with settings.hold(args.command.replace("-", "_"), binding) as live:
        _check_root_marker(settings, root)
        if _path(root.final_backup).exists():
            verified = verify_backup(
                _path(root.final_backup),
                expected=root.initial_selection,
                bootstrap=settings.bootstrap,
            )
            authority, replica_index = _image_authority(
                verified.bundle / verified.manifest.image_name, settings
            )
            if (
                authority.identity() != root.initial_selection
                or authority.status().phase != ("selected" if root.kind == "backup" else "frozen")
                or _check_maintenance_mode(replica_index)[0] != "paused"
            ):
                raise _held()
            if root.kind == "downgrade" and (
                root.history_export is None
                or _read(_path(root.history_export)) != _encoded(authority.export())
            ):
                raise _held()
            return _seal_service(
                settings,
                root,
                _path(args.root_proposal),
                digest,
                live,
                "backup" if root.kind == "backup" else "downgrade",
                workspace=args.workspace,
            )
        with _open_index(settings, live=live) as index:
            service = AuthorityImport(index, settings.bootstrap, live)
            service.freeze(root.initial_selection)
            witness = read_barrier(settings.context.selection_file)
            if witness is None:
                raise _held()
            _pause_stopped(
                index, live, ClosedAuthorityBarrier(witness, guard=live), root.initial_selection
            )
            if root.kind == "backup":
                service.select(root.initial_selection)
            else:
                if not (root.history_export is not None):
                    raise _held()
                _new_or_exact(
                    settings.output(_path(root.history_export)), _encoded(service.export())
                )
            DatabaseBackups(
                index,
                bootstrap_digest=root.bootstrap_digest,
                selection=root.initial_selection,
                bootstrap=settings.bootstrap,
            ).create(_path(root.final_backup), guard=live)
        return _seal_service(
            settings,
            root,
            _path(args.root_proposal),
            digest,
            live,
            "backup" if root.kind == "backup" else "downgrade",
            workspace=args.workspace,
        )


def _restore_command(args: argparse.Namespace, settings: _Settings) -> dict:
    root, digest = _service_root(args, settings, {"restore"})
    if not (
        root.initial_selection is not None
        and root.pre_backup is not None
        and (root.final_backup is not None)
    ):
        raise _held()
    binding = value_digest({"operation": "restore", "root_proposal_digest": digest})
    if args.dry_run:
        return {"intent_digest": binding, "authority_granted": False}
    with settings.hold("restore", binding) as live:
        _check_root_marker(settings, root)
        if root.restore_bundle is None:
            raise _held()
        original = verify_backup(
            _path(root.restore_bundle),
            expected=root.initial_selection,
            bootstrap=settings.bootstrap,
        )
        if original.manifest_digest != root.restore_manifest_digest:
            raise _held()
        witness = read_barrier(settings.context.selection_file)
        if not (witness is not None):
            raise _held()
        restore = DatabaseRestore(
            settings.server.read_index,
            settings.bootstrap,
            root.initial_selection,
            guard=live,
            barrier=ClosedAuthorityBarrier(witness, guard=live),
        )
        work = settings.output(args.restore_workspace)
        if work.exists():
            # Finish the exact sealed handoff; retain the original CURRENT image.
            receipt = restore.finish(work)
        else:
            with _open_index(settings, live=live) as index:
                AuthorityImport(index, settings.bootstrap).validate_selection(
                    root.initial_selection, require_paused=False
                )
                _pause_stopped(
                    index, live, ClosedAuthorityBarrier(witness, guard=live), root.initial_selection
                )
                DatabaseBackups(
                    index,
                    bootstrap_digest=root.bootstrap_digest,
                    selection=root.initial_selection,
                    bootstrap=settings.bootstrap,
                ).create(_path(root.pre_backup), guard=live)
            current = verify_backup(
                _path(root.pre_backup),
                expected=root.initial_selection,
                bootstrap=settings.bootstrap,
            )
            receipt = restore.restore(original, current=current, workspace=work)
        with _open_index(settings, live=live) as index:
            DatabaseBackups(
                index,
                bootstrap_digest=root.bootstrap_digest,
                selection=root.initial_selection,
                bootstrap=settings.bootstrap,
            ).create(_path(root.final_backup), guard=live)
        return _seal_service(
            settings,
            root,
            _path(args.root_proposal),
            digest,
            live,
            "restore_hold",
            workspace=args.workspace,
            restore_id=receipt.restore_id,
        )


def _reconcile_command(args: argparse.Namespace, settings: _Settings) -> dict:
    settings.role(root=False)
    root, digest = _root_proposal(settings, _path(args.root_proposal))
    if (
        root.kind != "restore"
        or root.initial_selection is None
        or root.database_owner_uid != os.geteuid()
    ):
        raise _held()
    witness = read_barrier(settings.context.selection_file)
    if witness is None:
        raise _held()
    marker = decode_marker(witness)
    if (
        marker.phase != "restore_hold"
        or marker.selection != root.initial_selection
        or marker.restore_id != args.restore_id
    ):
        raise _held()
    binding = value_digest(
        {"operation": "reconcile", "root_proposal_digest": digest, "restore_id": args.restore_id}
    )
    if args.dry_run:
        return {"intent_digest": binding, "authority_granted": False}
    with settings.hold("reconcile", binding) as live:
        restore = DatabaseRestore(
            settings.server.read_index,
            settings.bootstrap,
            root.initial_selection,
            native_storage_policy=(
                settings.server.storage_targets.policy_file
                if settings.server.storage_targets.execution == "native"
                else None
            ),
            guard=live,
            barrier=ClosedAuthorityBarrier(witness, guard=live),
        )
        with _open_index(settings, live=live) as index:
            status = restore.reconcile(index, args.restore_id)
            if status.state != "reconciled":
                return {
                    "phase": "restore_hold",
                    "restore_id": status.restore_id,
                    "full_authority_preserved": status.full_authority_preserved,
                    "pending_jobs": status.pending_jobs,
                    "attention_jobs": status.attention_jobs,
                    "release_proposal": None,
                }
            # A fresh closed-graph proposal is distinct from the held restore image.
            if not (root.release_backup is not None and root.release_proposal is not None):
                raise _held()
            final = settings.output(_path(root.release_backup))
            DatabaseBackups(
                index,
                bootstrap_digest=root.bootstrap_digest,
                selection=root.initial_selection,
                bootstrap=settings.bootstrap,
            ).create(final, guard=live)
        updated = root.model_copy(
            update={"final_backup": str(final), "service_proposal": root.release_proposal}
        )
        return _seal_service(
            settings,
            updated,
            _path(args.root_proposal),
            digest,
            live,
            "restore_release",
            workspace=args.workspace,
            restore_id=args.restore_id,
        )


def _repair_bootstrap(  # noqa: PLR0915 - exact initial/selected proof shares one live guard
    args: argparse.Namespace, settings: _Settings
) -> dict:
    settings.role(root=True)
    root, digest = _root_proposal(settings, _path(args.root_proposal))
    if root.source_plan is None:
        raise _held()
    broken = interrupted_marker(settings.context.selection_file)
    previous = None
    if broken is not None:
        try:
            previous = decode_marker(broken)
        except HfcacheError:
            previous = None
    if root.kind != "cutover" and (root.initial_selection is None or broken is None):
        raise _held()
    intent_path = settings.context.selection_file.with_name(
        f".{settings.context.selection_file.name}.{root.transition_id}.intent"
    )
    try:
        intent_path.stat(follow_symlinks=False)
    except FileNotFoundError:
        if broken is not None and previous is None:
            raise _held() from None
        marker = AuthorityMarker(
            schema_version=1,
            phase="frozen",
            transition_id=root.transition_id,
            selection=root.initial_selection,
            restore_id=None,
            execution_id=None if previous is None else previous.execution_id,
        )
    else:
        marker = intended_marker(settings.context.selection_file, root.transition_id)
        if (
            marker.phase != "frozen"
            or marker.transition_id != root.transition_id
            or marker.selection != root.initial_selection
            or marker.restore_id is not None
        ):
            raise _held()
    if (
        previous is not None
        and previous != marker
        and (
            previous.phase != "selected"
            or previous.selection != root.initial_selection
            or root.kind == "cutover"
        )
    ):
        raise _held()
    binding = value_digest({"operation": "repair_bootstrap", "root_proposal_digest": digest})
    with settings.hold("repair_bootstrap", binding, sources=root.source_plan) as live:

        def validate(expected: AuthorityMarker) -> SelectionIdentity | None:
            if expected != marker:
                raise _held()
            if root.kind == "cutover":
                proof = verify_unselected_replica(
                    _path(root.database_directory),
                    bootstrap=settings.bootstrap,
                    guard=live,
                    workspace=settings.output(args.workspace),
                    owner_uid=root.database_owner_uid,
                )
                if (
                    proof.identity != root.initial_native_identity
                    or proof.logical_digest != root.initial_logical_digest
                    or proof.source_files_digest != root.initial_source_files_digest
                ):
                    raise _held()
                captured = AuthoritySources(
                    approved_source_owner_uid=root.database_owner_uid
                ).inventory(root.source_plan)
                _same_inventory(root, captured)
                _verify_raw(root, settings)
                checker = ProtectedHostAttestations(
                    live.profile_digest,
                    owned_fixture_uid=os.geteuid() if settings.fixture else None,
                )
                for record in captured.records:
                    if record.family.startswith("host_") and checker(
                        record, live.validate()
                    ) != root.host_attestations.get(record.evidence_digest()):
                        raise _held()
                if _projection(settings) != root.import_identity:
                    raise _held()
                return None
            replica = inspect_native_replica(
                _path(root.database_directory),
                bootstrap=settings.bootstrap,
                guard=live,
                workspace=settings.output(args.workspace),
                owner_uid=root.database_owner_uid,
            )
            if (
                replica.metadata.identity != root.initial_native_identity
                or replica.metadata.logical_digest != root.initial_logical_digest
            ):
                raise _held()
            authority, index = _image_authority(replica.image, settings)
            if (
                authority.identity() != root.initial_selection
                or authority.status().phase != "selected"
            ):
                raise _held()
            _check_maintenance_mode(index)
            if (
                marker.execution_id is not None
                and marker.execution_id != replica.metadata.execution_id
            ):
                raise _held()
            if root.cutover_proposal is None:
                raise _held()
            _original, original_digest = _historical_cutover(settings, _path(root.cutover_proposal))
            if original_digest != root.cutover_proposal_digest:
                raise _held()
            return root.initial_selection

        if live.profile_digest != root.qualification_profile_digest:
            raise _held()
        if previous is not None or broken is None:
            validate(marker)
            result = publish_marker(
                settings.context.selection_file,
                marker,
                guard=live,
                expected=broken,
                context=settings.context,
                mode=_ROOT_MODE,
                gid=root.database_owner_gid,
            )
        else:
            result = repair_marker(
                settings.context.selection_file,
                marker,
                guard=live,
                expected_inode=(broken.metadata[0], broken.metadata[1]),
                expected_digest=broken.digest,
                revalidate=validate,
                context=settings.context,
                mode=_ROOT_MODE,
                gid=root.database_owner_gid,
            )
        return {
            "phase": "frozen",
            "marker_digest": result.digest,
            "preserved_interrupted_evidence": True,
        }


def _inventory_command(args: argparse.Namespace, settings: _Settings) -> dict:
    plan = SourcePlan.decode(_read(_path(args.source_plan), owner=settings.root_uid))
    captured = AuthoritySources(approved_source_owner_uid=settings.service_owner()[0]).inventory(
        plan
    )
    result = _summary(captured)
    if args.output is not None:
        path = settings.output(args.output)
        _new_file(path, _encoded(captured))
        result["private_inventory"] = str(path)
    return result


def _readonly_command(args: argparse.Namespace, settings: _Settings) -> dict:
    directory = settings.server.read_index.directory
    if not (directory is not None):
        raise _held()
    owner = directory.stat(follow_symlinks=False).st_uid
    binding = value_digest(
        {
            "command": args.command,
            "bootstrap": bootstrap_digest(settings.bootstrap),
            "database": str(directory),
        }
    )
    with settings.hold("inspect", binding) as live:
        replica = inspect_native_replica(
            directory,
            bootstrap=settings.bootstrap,
            guard=live,
            workspace=settings.output(args.workspace),
            owner_uid=owner,
        )
        index = cast("ReadIndex", _ImageIndex(replica.image, time.monotonic() + 900))
        service = AuthorityImport(index, settings.bootstrap)
        if args.command == "status":
            with index.snapshot() as view:
                present = view.query("SELECT 1 FROM sqlite_schema WHERE name='authority_state'")
                state = view.query("SELECT 1 FROM authority_state") if present else ()
            return (
                {
                    "phase": "unselected",
                    "native_identity": replica.metadata.identity.model_dump(mode="json"),
                }
                if not state
                else service.status().model_dump(mode="json")
            )
        page = service.history(after=args.after, limit=args.limit, family=args.family)
        result: dict[str, object] = {
            "records": len(page.records),
            "next_after": page.next_after,
            "source_digests": [record.source_digest for record in page.records],
        }
        if args.output is not None:
            path = settings.output(args.output)
            _new_file(path, _encoded(page))
            result["private_history"] = str(path)
        return result


def _parser() -> argparse.ArgumentParser:  # noqa: PLR0915 - one closed private command surface
    parser = argparse.ArgumentParser(
        description="Private fenced database authority maintenance; no host activation"
    )
    parser.add_argument("--server-config", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser(
        "inventory", help="read-only dry-run inventory; raw content only to new private output"
    )
    command.add_argument("--source-plan", type=Path, required=True)
    command.add_argument("--output", type=Path)
    for name in ("status", "history"):
        command = commands.add_parser(name)
        command.add_argument("--workspace", type=Path, required=True)
        if name == "history":
            command.add_argument("--after", type=int, default=0)
            command.add_argument("--limit", type=int, default=_ROW_LIMIT)
            command.add_argument("--family")
            command.add_argument("--output", type=Path)
    command = commands.add_parser(
        "freeze-bootstrap",
        help="root: preserve proposal and exact sources, then close legacy admission",
    )
    command.add_argument("--transition-id", required=True)
    command.add_argument("--source-plan", type=Path, required=True)
    for name in ("raw-backup", "pre-backup", "final-backup", "service-proposal", "workspace"):
        command.add_argument("--" + name, type=Path, required=True)
    command.add_argument("--dry-run", action="store_true")
    command = commands.add_parser(
        "prepare", help="service: freeze/import/verify/native-select and seal a complete proposal"
    )
    command.add_argument("--root-proposal", type=Path, required=True)
    command.add_argument("--workspace", type=Path, required=True)
    command.add_argument("--dry-run", action="store_true")
    command = commands.add_parser(
        "publish",
        help="root: freshly verify the quiesced live replica and publish selected authority",
    )
    command.add_argument("--root-proposal", type=Path, required=True)
    command.add_argument("--proposal", type=Path, required=True)
    command.add_argument("--workspace", type=Path, required=True)
    command.add_argument("--dry-run", action="store_true")
    command = commands.add_parser(
        "repair-bootstrap",
        aliases=["repair-freeze"],
        help="root: resume only the exact protected frozen-publication intent",
    )
    command.add_argument("--root-proposal", type=Path, required=True)
    command.add_argument("--workspace", type=Path, required=True)
    command = commands.add_parser(
        "freeze", help="root: drain selected authority and begin a closed maintenance handoff"
    )
    command.add_argument("--kind", choices=("backup", "restore", "downgrade"), required=True)
    command.add_argument("--transition-id", required=True)
    command.add_argument("--cutover-proposal", type=Path, required=True)
    for name in ("final-backup", "service-proposal", "workspace"):
        command.add_argument("--" + name, type=Path, required=True)
    for name in (
        "current-backup",
        "restore-backup",
        "history-export",
        "release-backup",
        "release-proposal",
    ):
        command.add_argument("--" + name, type=Path)
    command.add_argument("--dry-run", action="store_true")
    for name in ("backup", "downgrade-export", "restore", "reconcile"):
        command = commands.add_parser(
            name, help="service: guarded " + name + "; root publication is separate"
        )
        command.add_argument("--root-proposal", type=Path, required=True)
        command.add_argument("--workspace", type=Path, required=True)
        command.add_argument("--dry-run", action="store_true")
        if name == "restore":
            command.add_argument("--restore-workspace", type=Path, required=True)
        if name == "reconcile":
            command.add_argument("--restore-id", required=True)
    command = commands.add_parser(
        "upgrade-freeze", help="root: retain selected preimage and freeze for a schema upgrade"
    )
    command.add_argument("--transition-id", required=True)
    command.add_argument("--cutover-proposal", type=Path, required=True)
    for name in ("preimage", "final-backup", "service-proposal", "workspace"):
        command.add_argument("--" + name, type=Path, required=True)
    command.add_argument("--dry-run", action="store_true")
    command = commands.add_parser(
        "upgrade-repair-freeze", help="root: finish only the exact retained upgrade freeze intent"
    )
    command.add_argument("--root-proposal", type=Path, required=True)
    command.add_argument("--workspace", type=Path, required=True)
    command = commands.add_parser(
        "upgrade-prepare", help="service: qualified forward migration and complete final image"
    )
    command.add_argument("--root-proposal", type=Path, required=True)
    command.add_argument("--workspace", type=Path, required=True)
    command.add_argument("--verify-workspace", type=Path, required=True)
    command.add_argument("--dry-run", action="store_true")
    command = commands.add_parser(
        "upgrade-publish", help="root: freshly verify and select the upgraded schema"
    )
    command.add_argument("--root-proposal", type=Path, required=True)
    command.add_argument("--proposal", type=Path, required=True)
    command.add_argument("--workspace", type=Path, required=True)
    command.add_argument("--dry-run", action="store_true")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    guard_factory: GuardFactory | None = None,
    authority_selection_file: Path | None = None,
    checkpoint: Callable[[str], None] | None = None,
) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = _load(args, guard_factory, authority_selection_file, checkpoint)
        from hfcache import database_upgrade  # noqa: PLC0415 - private explicit maintenance only

        handlers = {
            "upgrade-freeze": database_upgrade.freeze,
            "upgrade-repair-freeze": database_upgrade.repair_freeze,
            "upgrade-prepare": database_upgrade.prepare,
            "upgrade-publish": database_upgrade.publish,
            "inventory": _inventory_command,
            "status": _readonly_command,
            "history": _readonly_command,
            "freeze-bootstrap": _root_bootstrap,
            "prepare": _prepare,
            "publish": _publish,
            "freeze": _freeze_selected,
            "backup": _backup_command,
            "downgrade-export": _backup_command,
            "restore": _restore_command,
            "reconcile": _reconcile_command,
            "repair-bootstrap": _repair_bootstrap,
            "repair-freeze": _repair_bootstrap,
        }
        result = handlers[args.command](args, settings)
        print(  # noqa: T201 - bounded private CLI JSON protocol
            canonical(
                {
                    "schema_version": 1,
                    "command": args.command,
                    "status": "observed",
                    "source_only": settings.fixture,
                    "data": result,
                }
            )
        )
    except HfcacheError as error:
        print(  # noqa: T201 - bounded private CLI JSON protocol
            canonical(
                {
                    "schema_version": 1,
                    "command": args.command,
                    "status": "held",
                    "code": error.problems[0].code,
                    "message": error.problems[0].message
                    if isinstance(error, MaintenancePrerequisiteError)
                    else (
                        "Transition prerequisite failed; preserve all original and partial evidence"
                    ),
                }
            )
        )
        return int(error.exit_code)
    except OSError, ValueError, TypeError, OverflowError:
        print(  # noqa: T201 - bounded private CLI JSON protocol
            canonical(
                {
                    "schema_version": 1,
                    "command": args.command,
                    "status": "held",
                    "code": "HFAPI023",
                    "message": (
                        "Unsafe, unsupported or over-capacity input; preserve sources "
                        "without truncation"
                    ),
                }
            )
        )
        return 20
    else:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
