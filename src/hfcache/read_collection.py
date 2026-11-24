"""Collect and revalidate one bounded read-only archive observation (INV-024)."""

import hashlib
import json
import os
import re
import stat
import time
import tomllib
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from hfcache.catalog_models import (
    MAXIMUM_CARD_RECORD_BYTES,
    MAXIMUM_RECORD_BYTES,
    RepositoryTagSnapshot,
)
from hfcache.catalog_storage import _json_structure, parse_record
from hfcache.config import validate_config_mapping
from hfcache.database_policy import FrozenDatabasePolicy, ProductWitness
from hfcache.errors import ConfigurationError, IntegrityError, SafetyError
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity, TransactionId
from hfcache.metadata import MetadataReader, QueryBounds, QueryLimitError
from hfcache.models import ArchiveSentinel, Reference, RepairRetirementRecord, TransactionJournal
from hfcache.paths import ArchiveLayout, RepositoryLayout
from hfcache.read_projection import (
    MAXIMUM_EVIDENCE_BYTES,
    CardParts,
    ManifestParts,
    ObservationParts,
    ReportKind,
    ReportParts,
    _load_source,
)
from hfcache.read_target import ManagedDatabasePolicy, ManagedReadTarget, hold_managed_root
from hfcache.reporting import VerificationCatalog
from hfcache.server_config import InstalledPolicy, PolicySnapshot
from hfcache.storage import MountEntry, parse_mount_table
from hfcache.transactions import checkpoint_order_problems

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from hfcache.metadata import MetadataEntry
    from hfcache.read_database import Statement


_CONFIG_BYTES = 4 * 1024 * 1024
_MOUNT_TABLE_BYTES = 4 * 1024 * 1024
_FDINFO_BYTES = 4096
_SENTINEL_BYTES = 64 * 1024
_JOURNAL_NAME = re.compile(r"[0-9a-f]{32}\.json\Z")
_REFERENCE_NAME = re.compile(r"([0-9a-f]{40})\.json\Z")
_REFERENCE_TEMP = re.compile(r"[0-9a-f]{40}\.json\.tmp-[0-9a-f]{16}\Z")
_REPORT_NAME = re.compile(r"[0-9]{8}T[0-9]{6}Z-([0-9a-f]{32})\.json\Z")
_REPORT_TEMP = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{32}\.json\.tmp-[0-9a-f]{16}\Z")


@dataclass(frozen=True, slots=True)
class CollectedPublication:
    manifest: ManifestParts
    retained_json: str | None
    current_json: str | None
    observation: ObservationParts | None
    card: CardParts | None
    observation_failed: bool
    card_failed: bool


@dataclass(frozen=True, slots=True)
class CollectedRepository:
    identity: RepositoryIdentity
    tag_snapshot: RepositoryTagSnapshot | None
    publications: tuple[CollectedPublication, ...]
    tag_failed: bool


@dataclass(frozen=True, slots=True)
class CollectedCatalog:
    policy: PolicySnapshot
    observed_at: datetime
    repositories: tuple[CollectedRepository, ...]
    reports: tuple[ReportParts, ...]
    verification: VerificationCatalog | None
    verification_digest: str | None
    metadata_complete: bool
    reports_complete: bool
    verification_complete: bool
    product_witness: ProductWitness | None = None
    managed: ManagedReadTarget | None = None

    @property
    def target_id(self) -> str:
        return self.managed.spec.target_id if self.managed else "default"

    def witnesses(self) -> tuple[Statement, ...]:
        return tuple(
            value.statement() for value in (self.product_witness, self.managed) if value is not None
        )


class CollectionUnavailableError(SafetyError):
    """The authoritative source could not be reached or identified."""


def _incomplete() -> IntegrityError:
    return IntegrityError.single("Archive observation is incomplete or changed", code="HFVER008")


def _unavailable() -> CollectionUnavailableError:
    return CollectionUnavailableError.single(
        "Archive observation source is unavailable", code="HFMNT006"
    )


def _mount_unavailable() -> CollectionUnavailableError:
    return CollectionUnavailableError.single(
        "Archive observation requires the configured NFS mount", code="HFMNT003"
    )


type _Stamp = tuple[int, int, int, int, int, int]


class _Witness(MetadataReader):
    """Account for the chosen cut of file, directory and negative-path observations."""

    def __init__(self, root: Path, bounds: QueryBounds, deadline: float) -> None:
        super().__init__(root, bounds)
        self.deadline = deadline
        self._paths: dict[Path, _Stamp | None] = {}
        self.device: int | None = None

    def _stamp(self, info: os.stat_result) -> _Stamp:
        if self.device is not None and info.st_dev != self.device:
            raise _incomplete()
        return (
            info.st_dev,
            info.st_ino,
            info.st_mode,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )

    def check_time(self) -> None:
        if time.monotonic() >= self.deadline:
            message = "Archive observation deadline expired"
            raise QueryLimitError.single(message, code="HFAPI005")

    def _consume(self, count: int = 1) -> None:
        self.check_time()
        super()._consume(count)

    def open(self, path: Path, *, directory: bool = False, metadata_only: bool = False) -> int:
        self.check_time()
        try:
            descriptor = super().open(path, directory=directory, metadata_only=metadata_only)
        except FileNotFoundError:
            if self._paths.get(path) is not None:
                raise _incomplete() from None
            raise
        try:
            if self.device is not None or path in self._paths:
                observed = self._stamp(os.fstat(descriptor))
                if path in self._paths and observed != self._paths[path]:
                    raise _incomplete()  # noqa: TRY301 - close before propagating
            self.check_time()
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor

    @contextmanager
    def _directory(self, path: Path) -> Iterator[int]:
        descriptor = self.open(path, directory=True)
        try:
            yield descriptor
        finally:
            os.close(descriptor)

    def _probe(self, path: Path) -> _Stamp | None:
        self._consume()
        try:
            if path == self.root:
                with self._directory(path) as descriptor:
                    info = os.fstat(descriptor)
            else:
                with self._directory(path.parent) as descriptor:
                    info = os.stat(path.name, dir_fd=descriptor, follow_symlinks=False)
        except FileNotFoundError:
            self.check_time()
            return None
        self.check_time()
        return self._stamp(info)

    def _remember(self, path: Path, observed: _Stamp | None) -> None:
        if path in self._paths and observed != self._paths[path]:
            raise _incomplete()
        self._paths[path] = observed

    def require_directory(self, path: Path) -> None:
        observed = self._probe(path)
        if observed is None or not stat.S_ISDIR(observed[2]):
            raise _incomplete()
        self._remember(path, observed)

    def listing(self, path: Path, *, optional: bool = False) -> tuple[MetadataEntry, ...]:
        observed = self._probe(path)
        self._remember(path, observed)
        if observed is None and optional:
            return ()
        if observed is None or not stat.S_ISDIR(observed[2]):
            raise _incomplete()
        try:
            entries = self._list_entries(path, missing_ok=False, strict=True)
        except FileNotFoundError:
            raise _incomplete() from None
        for entry in entries:
            self._remember(entry.path, self._stamp(entry.info))
        self.check_time()
        return entries

    def raw(self, path: Path, maximum: int, *, optional: bool = False) -> bytes | None:
        observed = self._probe(path)
        self._remember(path, observed)
        if observed is None:
            if optional:
                return None
            raise _incomplete()
        if not stat.S_ISREG(observed[2]) or (optional and observed[3] > maximum):
            # Optional callers qualify this record's coverage. Mandatory callers
            # refuse the scan, even if some other rows were already collected.
            message = "source is not a bounded ordinary metadata file"
            raise ValueError(message)
        raw = self.read(path, maximum_bytes=maximum)
        self.check_time()
        return raw

    def required_raw(self, path: Path, maximum: int = MAXIMUM_EVIDENCE_BYTES) -> bytes:
        try:
            raw = self.raw(path, maximum)
        except ValueError:
            raise _incomplete() from None
        if not raw:
            raise _incomplete()
        return raw

    def stat(self, path: Path) -> os.stat_result:
        """Retain stat-only object evidence for the estimator's final source check."""
        try:
            observed = self._probe(path)
        except OSError:
            raise _unavailable() from None
        except ValueError:
            raise _incomplete() from None
        self._remember(path, observed)
        if observed is None or not stat.S_ISREG(observed[2]):
            message = "Verification object is absent or unsafe"
            raise ValueError(message)
        try:
            return super().stat(path)
        except OSError:
            # A source I/O failure after observing a regular file must not be
            # counted as a stable per-file omission by the estimator.
            raise _unavailable() from None
        except ValueError:
            raise _incomplete() from None

    def verify(self) -> None:
        for path, observed in self._paths.items():
            if self._probe(path) != observed:
                raise _incomplete()

    def mount_identity(self) -> tuple[int, int, int]:
        self.check_time()
        with self._directory(self.root) as descriptor:
            info = os.fstat(descriptor)
            with Path(f"/proc/self/fdinfo/{descriptor}").open("rb") as stream:
                body = stream.read(_FDINFO_BYTES + 1)
        self.check_time()
        identifiers = re.findall(rb"^mnt_id:[\t ]+([0-9]+)$", body, re.MULTILINE)
        if len(body) > _FDINFO_BYTES or len(identifiers) != 1:
            raise _mount_unavailable()
        return info.st_dev, info.st_ino, int(identifiers[0])


def _mount(root: Path, witness: _Witness, mount_id: int) -> MountEntry:
    witness.check_time()
    with Path("/proc/self/mountinfo").open("rb") as stream:
        raw = stream.read(_MOUNT_TABLE_BYTES + 1)
    witness.check_time()
    if len(raw) > _MOUNT_TABLE_BYTES:
        raise _mount_unavailable()
    prefix = f"{mount_id} ".encode("ascii")
    rows = [line for line in raw.splitlines() if line.startswith(prefix)]
    if len(rows) != 1:
        raise _mount_unavailable()
    mounts = parse_mount_table(rows[0].decode("utf-8", errors="replace"))
    if len(mounts) != 1 or mounts[0].mount_point != root or not mounts[0].is_nfs:
        raise _mount_unavailable()
    if any(
        entry.mount_point != root and entry.mount_point.is_relative_to(root)
        for entry in parse_mount_table(raw.decode("utf-8", errors="replace"))
    ):
        raise _mount_unavailable()
    return mounts[0]


def _config(source: _Witness, installed: InstalledPolicy) -> tuple[bytes, PolicySnapshot]:
    try:
        raw = source.required_raw(installed.path, _CONFIG_BYTES)
        config = validate_config_mapping(tomllib.loads(raw.decode("utf-8")))
    except ValueError, IntegrityError:
        message = "Archive configuration cannot be imported"
        raise ConfigurationError.single(message, code="HFCFG002") from None
    if (
        config.storage.archive_root != installed.root
        or config.storage.archive_id != installed.archive_id
    ):
        message = "Installed archive identity changed"
        raise ConfigurationError.single(message, code="HFCFG005")
    return raw, PolicySnapshot(config, config.fingerprint())


def _optional[ResultT](
    witness: _Witness, path: Path, maximum: int, parse: Callable[[bytes], ResultT]
) -> tuple[ResultT | None, bool]:
    try:
        raw = witness.raw(path, maximum, optional=True)
    except OSError, ValueError:
        return None, True
    if raw is None:
        return None, False
    if not raw:
        return None, True
    try:
        value = parse(raw)
    except IntegrityError:
        return None, True
    witness.check_time()
    return value, False


def _manifest(
    source: _Witness, repository: RepositoryLayout, sha: CommitSha, publication: PublicationId
) -> ManifestParts:
    path = repository.manifest(sha, publication)
    source.require_directory(repository.instance(sha, publication))
    return ManifestParts.parse(
        source.required_raw(path), str(repository.archive.archive_relative(path))
    )


def _committed_repair(
    source: _Witness, layout: ArchiveLayout, journal: TransactionJournal
) -> ManifestParts | None:
    # A normal AD-13 repair remains open during reader grace. The journal alone
    # cannot excuse an incomplete repair: bind the retirement record and replacement.
    names = tuple(checkpoint.name for checkpoint in journal.checkpoints)
    if (
        journal.operation != "repair"
        or journal.state != "open"
        or names[-1:] != ("repair_committed",)
    ):
        return None
    if (
        journal.repository_type is None
        or journal.repository_id is None
        or journal.commit_sha is None
        or journal.publication_id is None
    ):
        raise _incomplete()
    identity = RepositoryIdentity.of(journal.repository_type, journal.repository_id)
    repository = layout.repository(identity)
    sha, retired = CommitSha(journal.commit_sha), PublicationId(journal.publication_id)
    path = repository.retirement_record(sha, retired)
    checkpoints = {cp.name: cp.evidence for cp in journal.checkpoints}
    if checkpoints["retirement_record_written"].get("retirement_record_path") != str(
        layout.archive_relative(path)
    ):
        raise _incomplete()
    record = _load_source(RepairRetirementRecord, source.required_raw(path))
    replacement = PublicationId(record.replacement_publication_id)
    if (
        record.transaction_id != journal.transaction_id
        or (
            record.repository_type,
            record.repository_id,
            record.commit_sha,
            record.retired_publication_id,
        )
        != (identity.type, identity.id, sha, retired)
        or record.cleanup.state != "pending"
        or record.retired_tree != str(repository.manifest_tree_field(sha, retired))
        or record.replacement_tree != str(repository.manifest_tree_field(sha, replacement))
        or checkpoints["evidence_preserved"].get("corrupt_instance") != record.retired_tree
        or checkpoints["evidence_preserved"].get("original_manifest")
        != str(layout.archive_relative(repository.manifest(sha, retired)))
        or checkpoints["revision_ref_switched"].get("publication_id") != replacement
        or checkpoints["revision_ref_switched"].get("revision_ref_path")
        != str(layout.archive_relative(repository.revision_ref(sha)))
    ):
        raise _incomplete()
    successor = _manifest(source, repository, sha, replacement).manifest
    predecessor = _manifest(source, repository, sha, retired)
    if (
        successor.publication_generation != record.publication_generation
        or predecessor.manifest.publication_generation != record.publication_generation
        or successor.repair is None
        or successor.repair.transaction_id != journal.transaction_id
        or successor.repair.repair_of != retired
        or successor.repair.repair_of_manifest != predecessor.manifest_path
    ):
        raise _incomplete()
    return predecessor


def _journals(
    source: _Witness, layout: ArchiveLayout, archive_id: str
) -> dict[RepositoryIdentity, dict[tuple[str, str], ManifestParts]]:
    retired: dict[RepositoryIdentity, dict[tuple[str, str], ManifestParts]] = {}
    for entry in source.listing(layout.transactions):
        if not _JOURNAL_NAME.fullmatch(entry.path.name):
            raise _incomplete()
        journal = _load_source(TransactionJournal, source.required_raw(entry.path))
        if (
            journal.archive_id != archive_id
            or entry.path != layout.journal(TransactionId(journal.transaction_id))
            or checkpoint_order_problems(journal)
        ):
            raise _incomplete()
        if journal.is_resolved:
            continue
        predecessor = _committed_repair(source, layout, journal)
        if predecessor is None:
            raise _incomplete()
        manifest = predecessor.manifest
        key = (manifest.commit_sha, manifest.publication_id)
        retired.setdefault(manifest.identity, {})[key] = predecessor
    return retired


def _publication(
    source: _Witness,
    repository: RepositoryLayout,
    path: Path,
    current: bytes | None,
    archive_id: str,
) -> CollectedPublication:
    retained = source.required_raw(path, MAXIMUM_RECORD_BYTES)
    reference = _load_source(Reference, retained)
    sha = CommitSha(reference.commit_sha)
    if path != repository.revision_ref(sha) or reference.identity != repository.identity:
        raise _incomplete()
    publication_id = PublicationId(reference.publication_id)
    manifest = _manifest(source, repository, sha, publication_id)
    references = manifest.reference_values(retained, current)
    return _publication_evidence(source, repository, manifest, references, archive_id)


def _publication_evidence(
    source: _Witness,
    repository: RepositoryLayout,
    manifest: ManifestParts,
    references: tuple[str | None, str | None],
    archive_id: str,
) -> CollectedPublication:
    sha = CommitSha(manifest.manifest.commit_sha)
    publication_id = PublicationId(manifest.manifest.publication_id)
    observation, observation_failed = _optional(
        source,
        repository.observation(sha, publication_id),
        MAXIMUM_RECORD_BYTES,
        lambda raw: ObservationParts.parse(raw, manifest, archive_id),
    )
    card, card_failed = _optional(
        source,
        repository.card(sha, publication_id),
        MAXIMUM_CARD_RECORD_BYTES,
        lambda raw: CardParts.parse(raw, manifest, archive_id),
    )
    return CollectedPublication(
        manifest, *references, observation, card, observation_failed, card_failed
    )


def _tag(raw: bytes, identity: RepositoryIdentity, archive_id: str) -> RepositoryTagSnapshot:
    result = parse_record(RepositoryTagSnapshot, raw)
    if (result.archive_id, result.repository_type, result.repository_id) != (
        archive_id,
        identity.type,
        identity.id,
    ):
        raise _incomplete()
    return result


def _repository(
    source: _Witness,
    repository: RepositoryLayout,
    archive_id: str,
    retired: dict[tuple[str, str], ManifestParts],
    *,
    configured: bool,
) -> CollectedRepository | None:
    try:
        current_raw = source.raw(repository.current_ref, MAXIMUM_RECORD_BYTES, optional=True)
    except ValueError:
        raise _incomplete() from None
    current_sha = (
        _load_source(Reference, current_raw).commit_sha if current_raw is not None else None
    )
    publications = []
    generations = set()
    found_current = current_sha is None
    for entry in source.listing(repository.refs / "revisions", optional=True):
        if _REFERENCE_TEMP.fullmatch(entry.path.name) and stat.S_ISREG(entry.info.st_mode):
            continue
        match = _REFERENCE_NAME.fullmatch(entry.path.name)
        if match is None:
            raise _incomplete()
        sha = CommitSha(match[1])
        selected = sha == current_sha
        publication = _publication(
            source,
            repository,
            entry.path,
            current_raw if selected else None,
            archive_id,
        )
        generation = publication.manifest.manifest.publication_generation
        key = (sha, publication.manifest.manifest.publication_id)
        if generation in generations or key in retired:
            raise _incomplete()
        generations.add(generation)
        publications.append(publication)
        found_current |= selected
    if not found_current:
        raise _incomplete()
    publications.extend(
        _publication_evidence(source, repository, retired[key], (None, None), archive_id)
        for key in sorted(retired)
    )
    if not configured and not publications:
        return None
    tag, tag_failed = (
        (None, False)
        if configured
        else _optional(
            source,
            repository.tag_snapshot,
            MAXIMUM_RECORD_BYTES,
            lambda raw: _tag(raw, repository.identity, archive_id),
        )
    )
    return CollectedRepository(repository.identity, tag, tuple(publications), tag_failed)


def _repositories(
    source: _Witness,
    layout: ArchiveLayout,
    policy: PolicySnapshot,
    retired: dict[RepositoryIdentity, dict[tuple[str, str], ManifestParts]],
) -> tuple[CollectedRepository, ...]:
    configured = {RepositoryIdentity.from_config(item) for item in policy.config.repositories}
    discovered: set[RepositoryIdentity] = set()
    for kind, directory in (("model", "models"), ("dataset", "datasets")):
        for namespace in source.listing(layout.repos / directory, optional=True):
            if not stat.S_ISDIR(namespace.info.st_mode):
                raise _incomplete()
            for entry in source.listing(namespace.path):
                if not stat.S_ISDIR(entry.info.st_mode):
                    raise _incomplete()
                discovered.add(
                    RepositoryIdentity.of(kind, f"{namespace.path.name}/{entry.path.name}")
                )
    collected = []
    for identity in sorted(
        discovered | configured | retired.keys(), key=lambda item: item.sort_key
    ):
        repository = _repository(
            source,
            layout.repository(identity),
            policy.config.storage.archive_id,
            retired.get(identity, {}),
            configured=identity in configured,
        )
        if repository is not None:
            collected.append(repository)
    return tuple(collected)


def _report(raw: bytes, name: str, archive_id: str) -> ReportParts:
    _json_structure(raw)
    try:
        payload = json.loads(raw)
    except ValueError, RecursionError:
        raise _incomplete() from None
    command = payload.get("command") if isinstance(payload, dict) else None
    if not isinstance(command, str):
        raise _incomplete()
    kind: ReportKind = (
        "verification"
        if command.startswith("verify")
        else ("recovery" if command.startswith("recover") else "run")
    )
    return ReportParts.parse(raw, kind, name, archive_id)


def _reports(
    source: _Witness, layout: ArchiveLayout, archive_id: str
) -> tuple[tuple[ReportParts, ...], bool]:
    reports = []
    seen: set[str] = set()
    duplicate: set[str] = set()
    complete = True
    for entry in reversed(source.listing(layout.runs)):
        name = entry.path.name
        if _REPORT_TEMP.fullmatch(name) and stat.S_ISREG(entry.info.st_mode):
            continue
        match = _REPORT_NAME.fullmatch(name)
        if match is None:
            complete = False
            continue
        run_id = match[1]
        if run_id in seen:
            duplicate.add(run_id)
            complete = False
            continue
        seen.add(run_id)
        report, failed = _optional(
            source,
            entry.path,
            MAXIMUM_EVIDENCE_BYTES,
            lambda raw, name=name: _report(raw, name, archive_id),
        )
        complete &= not failed and report is not None
        if report is not None:
            reports.append(report)
    return tuple(part for part in reports if part.report.run_id not in duplicate), complete


def _verification(raw: bytes) -> tuple[VerificationCatalog, str]:
    catalog = _load_source(VerificationCatalog, raw)
    if len({(item.repository_type, item.repository_id) for item in catalog.repositories}) != len(
        catalog.repositories
    ):
        raise _incomplete()
    return catalog, hashlib.sha256(raw).hexdigest()


@contextmanager
def _observe_source(
    installed: InstalledPolicy | FrozenDatabasePolicy,
    bounds: QueryBounds,
    *,
    deadline: float,
    require_nfs: bool,
    reader_class: type[_Witness] = _Witness,
) -> Iterator[tuple[_Witness, ArchiveLayout, PolicySnapshot]]:
    """Bind a successful observation to one policy, root, mount and sentinel."""
    if (
        bounds.maximum_entries is None
        or bounds.maximum_artifact_bytes is None
        or bounds.maximum_total_bytes is None
    ):
        message = "archive collection requires finite filesystem bounds"
        raise ValueError(message)
    managed = installed.managed if isinstance(installed, ManagedDatabasePolicy) else None
    original_nfs = require_nfs and managed is None
    custody = hold_managed_root(managed, installed.root) if managed else nullcontext(None)
    with custody as root_fd:
        source = reader_class(installed.root, bounds, deadline)
        source._root_fd = root_fd  # noqa: SLF001 - the managed guard owns this pinned FD
        config_source = None
        initial_config = None
        try:
            if isinstance(installed, FrozenDatabasePolicy):
                policy = installed.policy
            else:
                config_source = _Witness(
                    installed.path.parent,
                    QueryBounds(16, _CONFIG_BYTES, 2 * _CONFIG_BYTES),
                    deadline,
                )
                initial_config, policy = _config(config_source, installed)
            layout = ArchiveLayout(installed.root)
            mount_identity = source.mount_identity()
            source.device = mount_identity[0]
            mount = _mount(layout.root, source, mount_identity[2]) if original_nfs else None
            source.require_directory(layout.root)
            sentinel_raw = source.raw(layout.sentinel, _SENTINEL_BYTES, optional=True)
            if sentinel_raw is None:
                raise _unavailable()
            sentinel = _load_source(ArchiveSentinel, sentinel_raw)
            if sentinel.archive_id != installed.archive_id:
                raise _unavailable()
            yield source, layout, policy
            source.verify()
            if (
                source.mount_identity() != mount_identity
                or (original_nfs and _mount(layout.root, source, mount_identity[2]) != mount)
                or (
                    config_source is not None
                    and isinstance(installed, InstalledPolicy)
                    and config_source.required_raw(installed.path, _CONFIG_BYTES) != initial_config
                )
            ):
                raise _incomplete()
            if config_source is not None:
                config_source.verify()
            source.check_time()
        except OSError:
            raise _unavailable() from None
        except ValueError:
            raise _incomplete() from None


def _collect(source: _Witness, layout: ArchiveLayout, policy: PolicySnapshot) -> CollectedCatalog:
    for path in (layout.repos, layout.manifests, layout.catalog):
        source.require_directory(path)
    archive_id = policy.config.storage.archive_id
    retired = _journals(source, layout, archive_id)
    repositories = _repositories(source, layout, policy, retired)
    reports, reports_complete = _reports(source, layout, archive_id)
    verified, verification_failed = _optional(
        source,
        layout.verification_catalog,
        MAXIMUM_EVIDENCE_BYTES,
        _verification,
    )
    observed_at = datetime.now(UTC)
    metadata_complete = all(
        not repository.tag_failed
        and all(
            not publication.observation_failed and not publication.card_failed
            for publication in repository.publications
        )
        for repository in repositories
    )
    verification, verification_digest = verified if verified is not None else (None, None)
    source.check_time()
    return CollectedCatalog(
        policy,
        observed_at,
        repositories,
        reports,
        verification,
        verification_digest,
        metadata_complete,
        reports_complete,
        not verification_failed,
    )


def collect_archive(
    policy: InstalledPolicy | FrozenDatabasePolicy,
    bounds: QueryBounds,
    *,
    deadline: float,
    require_nfs: bool = True,
) -> CollectedCatalog:
    """Observe one complete inventory cut without creating an archive or lock file."""
    with _observe_source(policy, bounds, deadline=deadline, require_nfs=require_nfs) as (
        source,
        layout,
        snapshot,
    ):
        catalog = _collect(source, layout, snapshot)
        return (
            replace(
                catalog,
                product_witness=policy.product_witness,
                managed=policy.managed if isinstance(policy, ManagedDatabasePolicy) else None,
            )
            if isinstance(policy, FrozenDatabasePolicy)
            else catalog
        )
