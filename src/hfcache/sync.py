"""The per-repository ingestion sequence of docs/cli.md sync contract.

This module holds the steps between "the bytes are in the cache" and "the
revision is published": proving what landed is what was promised, hashing it,
and describing it. The Hub is reached only through `hfcache.hub`, and the
archive only through `hfcache.publication` and `hfcache.storage`, so the
sequence itself stays testable without either.

The rule that shapes the whole module: **upstream metadata is a claim, and local
bytes are the evidence.** The Hub's tree listing says what a revision should
contain and how large each file should be, and that is what makes it useful for
deciding whether a download is complete. It never becomes what the archive
records as true — a manifest's sizes and digests come from reading the bytes
that actually landed (`AD-18`). The two are compared here precisely so that a
disagreement stops the revision rather than being published as fact.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
from contextvars import Context
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Literal, final

from hfcache.dependencies import detect_dependencies, undeclared, undeclared_warnings
from hfcache.errors import (
    ExitCode,
    HfcacheError,
    IntegrityError,
    Problem,
    SynchronizationError,
)
from hfcache.hashing import FileDigest, ObjectIdentity, sha256_file, sha256_identified_file
from hfcache.identity import (
    CommitSha,
    PublicationId,
    RepositoryIdentity,
    TransactionId,
    new_publication_id,
    new_transaction_id,
)
from hfcache.job_execution import (
    ExecutionCheckpoint,
    ExecutionProgress,
    TransferExecution,
    acknowledge,
    acknowledge_resolution,
    current_execution,
    execution_fingerprint,
    record_progress,
    require_download_control,
    transfer_execution,
)
from hfcache.job_target_execution import (
    current_target_check,
    revalidate_target_check,
    transfer_target_check,
)
from hfcache.locking import (
    download_preparation,
    hash_evidence,
    own_preparation,
    require_effect_owner,
)
from hfcache.logging import current_correlation, emit, scoped_context
from hfcache.manifests import (
    FileEntry,
    FileProvenance,
    HashReuse,
    RevisionManifest,
    UpstreamIdentifiers,
    VerificationSummary,
)
from hfcache.paths import RepositoryLayout, find_path_collisions, parse_repository_relative
from hfcache.preflight import require_capacity
from hfcache.publication import (
    PUBLISHED_FILE_MODE,
    create_staging,
    discard_staging,
    next_generation,
    projected_publication_bytes,
    promote_staging,
    publish_catalog,
    publish_current_reference,
    publish_revision_reference,
    read_reference,
    rebuild_catalog,
    retained_references,
    source_problems,
    stage_file,
    staged_path,
)
from hfcache.publication_comparison import PublicationComparison
from hfcache.publication_manifest import PinnedManifest, pin_manifest, promote_manifest
from hfcache.publication_selection import retained_selection
from hfcache.reporting import (
    PrunedRevision,
    RepositoryRunResult,
    RunReport,
    RuntimeVersions,
    RunTotals,
)
from hfcache.retention import apply_prune, plan_prune
from hfcache.storage import fsync_directory, read_model, write_model
from hfcache.taxonomy import aggregate_exit_code
from hfcache.transactions import Transaction, open_transaction

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path
    from typing import Any

    from hfcache.catalog_capture import CatalogCapture
    from hfcache.config import ApplicationConfig, RepositoryConfig
    from hfcache.hub import DownloadEstimate, HubClient, RepositoryFacts, TreeEntry
    from hfcache.identity import RunId
    from hfcache.manifests import DependencyObservation, RepairProvenance
    from hfcache.paths import ArchiveLayout, StagingPaths
    from hfcache.publication_selection import RetainedSelection

__all__ = [
    "HashedFile",
    "HashedSnapshot",
    "KnownDigest",
    "ObjectIdentity",
    "PublicationOutcome",
    "Timeline",
    "build_manifest",
    "completeness_problems",
    "hash_snapshot",
    "publish_revision",
    "published_digests",
    "snapshot_paths",
]


def snapshot_paths(snapshot: Path) -> tuple[str, ...]:
    """Every regular-file path a snapshot directory holds, repository-relative.

    Directories are walked and never reported: what a repository contains is
    files, and the containers are reconstructed by the path grammar.

    `follow_symlinks=False` is load-bearing. The Hub cache reaches every blob
    through a symlink, so a link is an entry in the snapshot whatever it points
    at — including nowhere. Following it would classify a dangling link as
    absent and a link to a directory as a container, and in both cases the entry
    would vanish from this listing while still sitting in the tree that
    publication is about to walk. What each link resolves to is
    `source_problems`' question, asked once, in one place.
    """
    return tuple(
        sorted(
            path.relative_to(snapshot).as_posix()
            for path in snapshot.rglob("*")
            if not path.is_dir(follow_symlinks=False)
        )
    )


def completeness_problems(
    snapshot: Path,
    tree: Sequence[TreeEntry],
    *,
    identity: RepositoryIdentity,
    cache_root: Path,
) -> list[Problem]:
    """Prove the downloaded snapshot is exactly the revision (docs/cli.md sync contract).

    Four questions, three codes, and every one of them answered for the whole
    snapshot before returning — an operator fixing an incomplete download should
    see every missing file at once, not the first one.

    * **Is anything missing or extra?** `HFSYN002`. Missing means the download
      did not deliver what the Hub listed. Extra is reported just as firmly:
      the archive publishes the exact path set upstream declared, and a file
      nobody listed is either a stale artifact of an earlier revision or
      something this application does not understand. Publishing it would put
      content in an immutable revision that its own manifest cannot explain.

    * **Does every size agree?** `HFSYN003`. The Hub's size is a claim, so a
      mismatch does not say which side is wrong — it says they disagree, which
      is enough to stop a publication. `HUB-007` hashes the bytes afterwards and
      the manifest records what was read (`AD-18`); this check exists so a
      truncated file is caught before anything expensive happens to it.

    * **Is every source safe to publish from?** `HFSYN004`, delegated to
      `source_problems`, which is the same proof publication itself performs
      (`FS-15`). Running it here means a snapshot containing a symlink out of
      the cache root fails the completeness step rather than surviving to the
      staging loop.

    * **Would two paths collide on disk?** `HFSYN002`. A case or
      Unicode-normalization collision publishes a tree in which two manifest
      entries resolve to one file, which is silent corruption of the thing being
      archived (`docs/security.md` T-02, decision 15).

    The path *grammar* is checked here too, so a name that could escape is
    refused before it is joined onto anything.
    """
    where = identity.selector
    expected = {entry.path: entry.size for entry in tree}
    problems = [
        *_grammar_problems(expected, where=where),
        *_path_set_problems(expected, snapshot_paths(snapshot), where=where),
    ]
    problems.extend(_collision_problems(expected, where=where))
    problems.extend(_content_problems(snapshot, expected, where=where, cache_root=cache_root))
    return problems


def _grammar_problems(expected: dict[str, int], *, where: str) -> list[Problem]:
    """Refuse an upstream name this application will not join onto a path."""
    problems: list[Problem] = []
    for path in sorted(expected):
        try:
            parse_repository_relative(path, code="HFSYN004")
        except ValueError as exc:
            problems.append(Problem(code="HFSYN004", message=str(exc), repository=where))
    return problems


def _path_set_problems(
    expected: dict[str, int], landed: Sequence[str], *, where: str
) -> list[Problem]:
    """Compare what the Hub listed with what the download produced."""
    problems: list[Problem] = []
    present = set(landed)
    for path in sorted(set(expected) - present):
        message = (
            f"{path} is listed in the Hub tree for {where} but is not in the downloaded "
            f"snapshot; a revision is archived complete or not at all"
        )
        problems.append(Problem(code="HFSYN002", message=message, location=path, repository=where))
    for path in sorted(present - set(expected)):
        message = (
            f"{path} is in the downloaded snapshot for {where} but is not listed in the Hub "
            f"tree; the archive publishes the exact path set upstream declared, and content "
            f"the manifest cannot explain is never published"
        )
        problems.append(Problem(code="HFSYN002", message=message, location=path, repository=where))
    return problems


def _collision_problems(expected: dict[str, int], *, where: str) -> list[Problem]:
    """Refuse two upstream names that would resolve to one published file."""
    problems: list[Problem] = []
    for key, spellings in find_path_collisions(expected):
        message = (
            f"{where} lists {', '.join(spellings)}, which fold to the same on-disk name "
            f"({key}); a consumer copying the tree onto a case-insensitive or normalizing "
            f"filesystem would silently merge them (`docs/security.md` T-02)"
        )
        problems.append(
            Problem(code="HFSYN002", message=message, location=spellings[0], repository=where)
        )
    return problems


def _content_problems(
    snapshot: Path, expected: dict[str, int], *, where: str, cache_root: Path
) -> list[Problem]:
    """Prove each landed file is safe to read and the size the Hub claimed."""
    problems: list[Problem] = []
    for path in sorted(expected):
        source = snapshot / path
        if not source.exists(follow_symlinks=False):
            # Already reported as missing; saying so twice would make one
            # incomplete download look like two problems.
            #
            # Not `exists()`: that follows the link, so a *dangling* symlink
            # would be skipped here as though it were absent, while
            # `snapshot_paths` counted it as present — and the file would pass
            # completeness with nothing behind it.
            continue
        unsafe = source_problems(source, cache_root=cache_root)
        if unsafe:
            problems.extend(
                Problem(
                    code=problem.code,
                    message=problem.message,
                    location=path,
                    repository=where,
                )
                for problem in unsafe
            )
            continue
        landed = source.resolve().stat().st_size
        if landed != expected[path]:
            message = (
                f"{path} landed at {landed} bytes but the Hub tree for {where} lists "
                f"{expected[path]}; the two disagree, which is enough to stop a publication "
                f"without deciding which is wrong"
            )
            problems.append(
                Problem(code="HFSYN003", message=message, location=path, repository=where)
            )
    return problems


# --------------------------------------------------------------------------- #
# Hashing new content (docs/cli.md sync contract, AD-18)
# --------------------------------------------------------------------------- #


@final
@dataclass(frozen=True, slots=True)
class KnownDigest:
    """A digest this archive already computed, and the publication it belongs to."""

    commit_sha: CommitSha
    publication_id: PublicationId
    sha256: str
    size: int


@final
@dataclass(frozen=True, slots=True)
class HashedFile:
    """One repository path, with the digest that will go into its manifest.

    `reused_from` is the retained publication whose inode this object shares.
    `None` means the bytes were read during this run, which is the case the
    manifest records as `hashed = true`.
    """

    path: str
    sha256: str
    size: int
    object_identity: ObjectIdentity
    reused_from: KnownDigest | None = None


@final
@dataclass(frozen=True, slots=True)
class HashedSnapshot:
    """What ingestion verification read, ready for a manifest.

    `files` has one entry per repository path; `hashed_objects` and
    `hashed_bytes` count *physical objects*, so two paths hardlinked to one blob
    contribute one object and one file's worth of bytes while still producing two
    manifest entries. That distinction is what `docs/schemas.md` §3.4 means by
    hashed objects, and it is also why a large repository of deduplicated
    content is cheap to re-ingest.
    """

    files: tuple[HashedFile, ...]
    hashed_bytes: int
    hashed_objects: int

    @property
    def reused_digests(self) -> int:
        """Entries whose digest came from a retained publication, not a read."""
        return sum(1 for entry in self.files if entry.reused_from is not None)

    @property
    def total_bytes(self) -> int:
        """Logical size of the revision: every path, whether or not shared."""
        return sum(entry.size for entry in self.files)


def published_digests(tree: Path, manifest: RevisionManifest) -> dict[ObjectIdentity, KnownDigest]:
    """Index one retained publication's objects by the inode they occupy now.

    This is what makes docs/cli.md verification contract's reuse rule checkable rather than
    aspirational.
    The manifest supplies the digest — a value this archive computed and has
    since verified — and the filesystem supplies the identity, read at the moment
    the index is built. Neither alone would do: a manifest cannot say which inode
    its bytes live on today, and an inode cannot say what it hashes to.

    A path the manifest lists but the tree no longer holds is skipped rather than
    reported. A missing published file is real corruption, but it is `verify`'s
    finding to make and act on (`AD-13`); all it means here is that there is no
    proven inode to reuse a digest from, so the object gets hashed.
    """
    index: dict[ObjectIdentity, KnownDigest] = {}
    for entry in manifest.files:
        source = tree / entry.path
        try:
            identity = ObjectIdentity.of(source)
        except OSError:
            continue
        index[identity] = KnownDigest(
            commit_sha=CommitSha(manifest.commit_sha),
            publication_id=PublicationId(manifest.publication_id),
            sha256=entry.sha256,
            size=entry.size,
        )
    return index


def hash_snapshot(
    snapshot: Path,
    tree: Sequence[TreeEntry],
    *,
    identity: RepositoryIdentity,
    known: Mapping[ObjectIdentity, KnownDigest] | None = None,
    prior_verification_read_bytes: int = 0,
) -> HashedSnapshot:
    """Read every newly introduced unique object once (docs/cli.md sync contract).

    Two kinds of reuse, and the difference between them is the whole of §16.1.

    *Within this run*, two repository paths that resolve to one inode are hashed
    once. Both manifest entries still record `hashed = true`, because the bytes
    genuinely were read during this run — what was avoided is a second read of
    the same object, not a second verification.

    *Across runs*, a digest from a retained publication is reused only when the
    object is proven to be the same inode **and** the same size. Both conditions,
    because an inode number is reused by the filesystem after deletion and a size
    that no longer matches is the cheapest possible evidence that it has been.
    Such an entry records `hashed = false` and names the publication it came
    from, so a manifest never contains a digest whose origin cannot be traced
    back to bytes this archive read.

    Everything else is hashed. An upstream digest is never a substitute
    (`AD-18`), and no path is exempt for being large.
    """
    known = known or {}
    hashed: dict[ObjectIdentity, str] = {}
    files: list[HashedFile] = []
    hashed_bytes = 0

    def measured(delta: int) -> None:
        record_progress(
            ExecutionProgress(
                repository_type=identity.type,
                repository_id=identity.id,
                metric="verification_read_bytes",
                delta=delta,
                total=None,
            )
        )

    for entry in sorted(tree, key=lambda item: item.path):
        source = snapshot / entry.path
        try:
            object_identity = ObjectIdentity.of(source)
            size = object_identity.size
        except OSError as exc:
            message = (
                f"{entry.path} could not be examined before hashing ({exc.strerror}); the "
                f"completeness check passed, so the object was there and is not now"
            )
            raise SynchronizationError.single(
                message, code="HFSYN009", location=entry.path, repository=identity.selector
            ) from exc

        if (digest := hashed.get(object_identity)) is not None:
            files.append(
                HashedFile(
                    path=entry.path,
                    sha256=digest,
                    size=size,
                    object_identity=object_identity,
                )
            )
            continue

        candidate = known.get(object_identity)
        if candidate is not None and candidate.size == size:
            files.append(
                HashedFile(
                    path=entry.path,
                    sha256=candidate.sha256,
                    size=size,
                    object_identity=object_identity,
                    reused_from=candidate,
                )
            )
            continue

        read = sha256_identified_file(
            source, error=SynchronizationError, code="HFSYN009", progress=measured
        )
        if read.identity != object_identity:
            message = (
                f"{entry.path} changed objects between examination and hashing; a digest "
                "is carried into publication only for the exact object read"
            )
            raise SynchronizationError.single(
                message, code="HFSYN009", location=entry.path, repository=identity.selector
            )
        hashed[object_identity] = read.digest
        hashed_bytes += read.size
        files.append(
            HashedFile(
                path=entry.path,
                sha256=read.digest,
                size=read.size,
                object_identity=object_identity,
            )
        )

    record_progress(
        ExecutionProgress(
            repository_type=identity.type,
            repository_id=identity.id,
            metric="verification_read_bytes",
            delta=0,
            total=prior_verification_read_bytes + hashed_bytes,
        )
    )
    return HashedSnapshot(files=tuple(files), hashed_bytes=hashed_bytes, hashed_objects=len(hashed))


# --------------------------------------------------------------------------- #
# Describing the revision (docs/cli.md sync contract, the manifest schema)
# --------------------------------------------------------------------------- #


@final
@dataclass(frozen=True, slots=True)
class Timeline:
    """When each stage of one ingestion happened (`docs/schemas.md` §3.1).

    Carried as a value rather than stamped inside the builder because the
    manifest's own validator checks these are ordered, and the moments it
    describes happened in the caller — `download_started_at` before a download
    this function never saw. Stamping them here would record when the manifest
    was assembled and call it when the work occurred.

    `first_observed_at` is separate from the rest and may predate them by weeks:
    it records when this SHA was first seen for this repository, which for a
    republished or repaired revision is not when this instance was built.
    """

    first_observed_at: datetime
    download_started_at: datetime
    download_completed_at: datetime
    verified_at: datetime
    published_at: datetime


def build_manifest(  # noqa: PLR0913 - the manifest schema fixes the field set; each argument is one of them
    *,
    identity: RepositoryIdentity,
    requested_revision: str,
    commit_sha: CommitSha,
    publication_id: PublicationId,
    publication_generation: int,
    publication_mode: Literal["hardlink", "copy"],
    tree: Sequence[TreeEntry],
    hashed: HashedSnapshot,
    layout: RepositoryLayout,
    hub_endpoint: str,
    timeline: Timeline,
    dependencies: Sequence[DependencyObservation] = (),
    cache_root: Literal["canonical", "repair"] = "canonical",
    repair: RepairProvenance | None = None,
) -> RevisionManifest:
    """Assemble the immutable description of one publication instance.

    Every number in the result comes from what was read rather than from what
    was claimed: sizes and digests are `HashedSnapshot`'s, and the Hub's tree
    contributes only the three upstream identifiers, which are comparison values
    and never a substitute (`AD-18`, docs/schemas.md).

    The model does the checking. `file_count` against `len(files)`, `total_bytes`
    against the sum, `reused_digests` against the entries marked unhashed,
    byte-wise path ordering, collision folding, and the timeline's order are all
    enforced by `RevisionManifest` itself, so a manifest that describes no real
    tree cannot be constructed here and cannot be read back later. This function
    is deliberately thin over that: it arranges inputs, it does not decide
    whether they are consistent.

    Nothing is written. Architecture §7.3 writes a temporary sibling and
    publishes it atomically; both belong to the transaction that owns the
    filesystem — this returns the value they persist.
    """
    upstream = {entry.path: entry for entry in tree}
    files = tuple(
        FileEntry(
            path=entry.path,
            provenance=_provenance(entry, cache_root=cache_root),
            sha256=entry.sha256,
            size=entry.size,
            upstream=_upstream(upstream.get(entry.path)),
        )
        for entry in hashed.files
    )
    versions = RuntimeVersions.measured()
    return RevisionManifest(
        application_version=versions.application,
        commit_sha=commit_sha,
        dependencies=tuple(
            sorted(
                dependencies,
                key=lambda item: (item.source_file, item.source_field, item.detected_id),
            )
        ),
        download_completed_at=timeline.download_completed_at,
        download_started_at=timeline.download_started_at,
        file_count=len(files),
        files=files,
        first_observed_at=timeline.first_observed_at,
        hub_endpoint=hub_endpoint,
        huggingface_hub_version=versions.huggingface_hub,
        publication_generation=publication_generation,
        publication_id=publication_id,
        publication_mode=publication_mode,
        published_at=timeline.published_at,
        python_version=versions.python,
        repair=repair,
        repository_id=identity.id,
        repository_type=identity.type,
        requested_revision=requested_revision,
        total_bytes=hashed.total_bytes,
        tree=str(layout.manifest_tree_field(commit_sha, publication_id)),
        verification=VerificationSummary(
            completeness_checked=True,
            hashed_bytes=hashed.hashed_bytes,
            hashed_objects=hashed.hashed_objects,
            outcome="verified",
            reused_digests=hashed.reused_digests,
            verified_at=timeline.verified_at,
        ),
        verified_at=timeline.verified_at,
    )


def _provenance(entry: HashedFile, *, cache_root: Literal["canonical", "repair"]) -> FileProvenance:
    """How one object's bytes were obtained, in the manifest's own terms.

    The three fields are not independent, and `FileProvenance` refuses the
    combinations that would misdescribe an object: an unhashed entry must name
    the publication whose inode it shares, and a repair download must come from
    the repair cache root (`FS-14`). What is decided here is only which of the
    permitted combinations this entry is.
    """
    if entry.reused_from is not None:
        return FileProvenance(
            cache_root=cache_root,
            hash_reused_from=HashReuse(
                commit_sha=entry.reused_from.commit_sha,
                publication_id=entry.reused_from.publication_id,
            ),
            hashed=False,
            source="cache_reuse",
        )
    return FileProvenance(
        cache_root=cache_root,
        hash_reused_from=None,
        hashed=True,
        source="repair_download" if cache_root == "repair" else "hub_download",
    )


def _upstream(entry: TreeEntry | None) -> UpstreamIdentifiers:
    """What upstream said about an object, or nothing when it said nothing.

    A path that is not in the tree cannot reach here — completeness refused it
    already — but the lookup is written total rather than trusting that, because
    the alternative is a `KeyError` from the middle of manifest construction
    for a condition that has a perfectly good empty answer.
    """
    if entry is None:  # pragma: no cover - completeness refuses this first
        return UpstreamIdentifiers()
    return UpstreamIdentifiers(
        git_oid=entry.git_oid, lfs_sha256=entry.lfs_sha256, xet_hash=entry.xet_hash
    )


# --------------------------------------------------------------------------- #
# Publishing the revision (docs/cli.md sync contract, §7.3)
# --------------------------------------------------------------------------- #


@final
@dataclass(frozen=True, slots=True)
class PublicationOutcome:
    """What one successful ingestion produced."""

    commit_sha: CommitSha
    manifest: RevisionManifest
    publication_generation: int
    publication_id: PublicationId
    tree: Path


@dataclass(frozen=True, slots=True)
class _PreparedPublication:
    transaction: Transaction
    repository: RepositoryLayout
    staging: StagingPaths
    manifest: RevisionManifest
    comparison: PublicationComparison
    pinned_manifest: PinnedManifest


def publish_revision(  # noqa: PLR0913 - the §7.3 sequence's inputs, one argument each
    layout: ArchiveLayout,
    transaction: Transaction,
    *,
    identity: RepositoryIdentity,
    snapshot: Path,
    manifest: RevisionManifest,
    hashed: HashedSnapshot,
    staging: StagingPaths,
    publication_mode: Literal["hardlink", "copy"],
    cache_root: Path,
    configured: Mapping[str, RepositoryConfig] = MappingProxyType({}),
) -> PublicationOutcome:
    """Build, rename, reference, and record one revision (§7.3 checkpoints 4-9).

    Every step is one atomic act followed by the checkpoint that names it, in the
    order §7.3 fixes, and `Transaction.checkpoint` refuses a name that is not
    next — so a journal this function produced can only describe an execution
    that really happened.

    The order is not arbitrary and each adjacency is load-bearing:

    * The manifest is written into **staging** before the rename, so the tree
      that appears at checkpoint 5 can always be validated (see
      `PENDING_MANIFEST`).
    * The tree is renamed before the manifest is published, so a manifest never
      names a tree that is not there.
    * Both are durable before `refs/revisions/<sha>.json`, and that before
      `refs/current.json` — `FS-10`, enforced again at the point of each write by
      `publish_revision_reference` and `publish_current_reference`.
    * `current.json` is replaced by a single rename, so the previous current
      revision is usable on both sides of it and a consumer either sees the old
      tree or the new one, never a mixture (`FS-12`).

    The catalog comes last because it is derived (`FS-16`). Nothing reads it to
    decide anything; it is rebuilt from the manifests and references this
    function just made durable.
    """
    with ExitStack() as pins:
        prepared = _prepare_publication(
            layout,
            transaction,
            identity=identity,
            snapshot=snapshot,
            manifest=manifest,
            hashed=hashed,
            staging=staging,
            publication_mode=publication_mode,
            cache_root=cache_root,
            pins=pins,
        )
        outcome = _commit_publication_references(prepared)
    catalog = rebuild_catalog(layout, configured=configured, generated_at=manifest.published_at)
    catalog_path = publish_catalog(layout, catalog)
    transaction.checkpoint(
        "catalog_rebuilt",
        catalog_path=str(layout.archive_relative(catalog_path)),
        catalog_sha256=sha256_file(catalog_path).digest,
    )
    return outcome


def _prepare_publication(  # noqa: PLR0913 - original repository, hash evidence and staging
    layout: ArchiveLayout,
    transaction: Transaction,
    *,
    identity: RepositoryIdentity,
    snapshot: Path,
    manifest: RevisionManifest,
    hashed: HashedSnapshot,
    staging: StagingPaths,
    publication_mode: Literal["hardlink", "copy"],
    cache_root: Path,
    pins: ExitStack,
) -> _PreparedPublication:
    """Build the entire private tree and checkpoint its manifest before any pointer commit."""
    require_effect_owner()
    # Driven by the manifest, not by the hash result or the Hub tree they both
    # came from: the tree that reaches `published/` then cannot contain a path
    # its own manifest does not list, by construction rather than by agreement
    # between three collections.
    hashed_by_path = {entry.path: entry for entry in hashed.files}
    for entry in manifest.files:
        evidence = hashed_by_path.get(entry.path)
        if evidence is None or evidence.sha256 != entry.sha256 or evidence.size != entry.size:
            message = (
                f"manifest entry {entry.path} does not match this operation's transient "
                "hash evidence; publication was refused"
            )
            raise SynchronizationError.single(
                message,
                code="HFSYN005",
                location=entry.path,
                repository=identity.selector,
            )
        stage_file(
            snapshot / entry.path,
            staged_path(staging, entry.path),
            publication_mode=publication_mode,
            cache_root=cache_root,
            expected=FileDigest(digest=evidence.sha256, size=evidence.size),
            expected_identity=evidence.object_identity,
        )
    # `StagingPaths.manifest` is a sibling of `tree/`, so it does not travel with
    # the rename at checkpoint 5 — which is the point. §7.3 writes it here,
    # *before* the tree moves, because that is what makes a crash between
    # checkpoints 5 and 6 recoverable: the published tree can still be validated
    # against a manifest that already exists. Written after the rename instead,
    # the tree would be one nothing can vouch for, and §7.3's crash matrix
    # quarantines such a tree rather than publishing it.
    pending = staging.manifest
    write_model(
        pending, manifest, mode=PUBLISHED_FILE_MODE, code="HFSYN008", error=SynchronizationError
    )
    repository = layout.repository(identity)
    pinned = pins.enter_context(pin_manifest(layout, pending, manifest))
    comparison = PublicationComparison.capture(repository, manifest, pinned.sha256)
    fsync_directory(staging.tree)
    transaction.checkpoint(
        "staging_built",
        # `staging_tree` carries no `_path` suffix on purpose (decision 53).
        # Checkpoint 5 renames this directory away, so asserting it still exists
        # would make every journal that got past 5 contradict the filesystem —
        # which is exactly the state recovery has to roll *forward* from. The
        # pending manifest is a sibling of `tree/` and does not travel with the
        # rename, so it keeps the suffix and stays checkable.
        staging_tree=str(layout.archive_relative(staging.tree)),
        file_count=manifest.file_count,
        # `pending_manifest` carries no `_path` suffix either, for decision 53's
        # reason: step 10 discards the staging area and its recovery copy.
        pending_manifest=str(layout.archive_relative(pending)),
        reference_comparison_version=1,
        reference_comparison=comparison.model_dump(mode="json"),
    )

    if current_execution() is not None:
        prepared = _publication_checkpoint(
            layout,
            manifest,
            phase="prepared",
            transaction_id=TransactionId(transaction.journal.transaction_id),
            manifest_digest=comparison.manifest_sha256,
        )
        acknowledge(prepared)
        acknowledge(prepared.model_copy(update={"phase": "publishing"}))

    return _PreparedPublication(transaction, repository, staging, manifest, comparison, pinned)


def _commit_publication_references(prepared: _PreparedPublication) -> PublicationOutcome:
    """Apply §7.3 steps 5 through 8 in their original repository under writer ownership."""
    require_effect_owner()
    transaction, repository = prepared.transaction, prepared.repository
    layout, staging = repository.archive, prepared.staging
    comparison, manifest = prepared.comparison, prepared.manifest
    comparison.require_references(repository)
    commit_sha = CommitSha(manifest.commit_sha)
    publication_id = PublicationId(manifest.publication_id)
    instance = repository.instance(commit_sha, publication_id)
    promote_staging(layout, staging, instance)
    transaction.checkpoint(
        "revision_tree_renamed",
        published_tree_path=str(layout.archive_relative(instance)),
        file_count=manifest.file_count,
    )

    published_manifest = repository.manifest(commit_sha, publication_id)
    promote_manifest(layout, prepared.pinned_manifest, published_manifest)
    transaction.checkpoint(
        "manifest_published",
        manifest_path=str(layout.archive_relative(published_manifest)),
        manifest_sha256=comparison.manifest_sha256,
    )

    reference = comparison.proposed
    publish_revision_reference(layout, reference)
    transaction.checkpoint(
        "revision_ref_published",
        revision_ref_path=str(layout.archive_relative(repository.revision_ref(commit_sha))),
        publication_id=publication_id,
    )

    previous = comparison.previous
    publish_current_reference(layout, reference)
    transaction.checkpoint(
        "current_ref_replaced",
        current_ref_path=str(layout.archive_relative(repository.current_ref)),
        new=[commit_sha, publication_id],
        previous=[previous.commit_sha, previous.publication_id] if previous else None,
    )

    return PublicationOutcome(
        commit_sha=commit_sha,
        manifest=manifest,
        publication_generation=manifest.publication_generation,
        publication_id=publication_id,
        tree=instance,
    )


def _current_pair(layout: ArchiveLayout, repository: RepositoryLayout) -> tuple[str, str] | None:
    """The `(commit_sha, publication_id)` `current.json` names, before it moves.

    Recorded as checkpoint 8's evidence so recovery can tell a completed switch
    from one that never happened. `None` is the first publication, which is a
    real answer and not a missing one.
    """
    if not repository.current_ref.exists():
        return None
    reference = read_reference(layout, repository.current_ref)
    return (reference.commit_sha, reference.publication_id)


def _publication_checkpoint(
    layout: ArchiveLayout,
    manifest: RevisionManifest,
    *,
    phase: Literal["prepared", "committed"],
    transaction_id: TransactionId,
    manifest_digest: str | None = None,
) -> ExecutionCheckpoint:
    identity = RepositoryIdentity.of(manifest.repository_type, manifest.repository_id)
    repository = RepositoryLayout(layout, identity)
    sha, publication = CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    manifest_path = repository.manifest(sha, publication)
    return ExecutionCheckpoint(
        phase=phase,
        repository_type=identity.type,
        repository_id=identity.id,
        commit_sha=sha,
        transaction_id=transaction_id,
        publication_id=publication,
        publication_generation=manifest.publication_generation,
        manifest_sha256=manifest_digest or sha256_file(manifest_path).digest,
        manifest_path=str(layout.archive_relative(manifest_path)),
        tree_path=str(layout.archive_relative(repository.instance(sha, publication))),
        revision_ref_path=str(layout.archive_relative(repository.revision_ref(sha))),
        current_ref_path=str(layout.archive_relative(repository.current_ref)),
        previous=_current_pair(layout, repository) if phase == "prepared" else None,
    )


def _reference_checkpoint(selection: RetainedSelection) -> ExecutionCheckpoint:
    repository = selection.repository
    layout, identity = repository.archive, repository.identity
    reference, previous = selection.comparison.proposed, selection.comparison.previous
    sha = CommitSha(reference.commit_sha)
    manifest = layout.published / reference.manifest
    return ExecutionCheckpoint(
        phase="retained_reference",
        repository_type=identity.type,
        repository_id=identity.id,
        commit_sha=sha,
        publication_id=reference.publication_id,
        publication_generation=reference.publication_generation,
        manifest_sha256=selection.comparison.manifest_sha256,
        manifest_path=str(layout.archive_relative(manifest)),
        tree_path=str(layout.archive_relative(layout.published / reference.tree)),
        revision_ref_path=str(layout.archive_relative(repository.revision_ref(sha))),
        current_ref_path=str(layout.archive_relative(repository.current_ref)),
        previous=(previous.commit_sha, previous.publication_id) if previous else None,
    )


# --------------------------------------------------------------------------- #
# Synchronizing one repository (docs/cli.md sync contract)
# --------------------------------------------------------------------------- #


@final
@dataclass(frozen=True, slots=True)
class RepositoryOutcome:
    """One repository's result, plus the manifest when it published one."""

    result: RepositoryRunResult
    manifest: RevisionManifest | None = None


@final
@dataclass(frozen=True, slots=True)
class RepositoryPlan:
    """An immutable revision admitted for download during this run.

    This is deliberately process-local.  Durable recovery remains the normal
    publication journal plus the native Hub cache; a queue entry is intent, not
    a filesystem fact, and therefore does not belong in either durable format.
    """

    estimate: DownloadEstimate
    facts: RepositoryFacts
    identity: RepositoryIdentity
    repository: RepositoryConfig
    started: datetime


@final
@dataclass(frozen=True, slots=True)
class DownloadedRepository:
    """A locally complete snapshot whose publication transaction stays open."""

    download_completed: datetime
    download_started: datetime
    plan: RepositoryPlan
    snapshot: Path
    staging: StagingPaths
    transaction: Transaction
    warnings: tuple[Problem, ...] = ()


def synchronize_repository(  # noqa: PLR0913 - docs/cli.md sync contract needs all of these to run
    client: HubClient,
    layout: ArchiveLayout,
    repository: RepositoryConfig,
    config: ApplicationConfig,
    *,
    run_id: RunId,
    configured: Mapping[str, RepositoryConfig],
) -> RepositoryOutcome:
    """Run docs/cli.md sync contract for one repository, from resolution to publication.

    The sync contract requires this order: resolve to an immutable SHA
    first so nothing below can be about a moving target; skip early if that SHA
    is already held, because re-downloading content the archive already proved is
    the most expensive way to learn nothing; estimate and check capacity before
    downloading rather than after, because discovering the dataset is full
    halfway through a large model wastes the whole transfer.

    A failure raises. Deciding whether one repository's failure ends the run is
    the caller's, because it is a policy question — `sync.continue_on_repository_error`
    — and this function is where the work is, not where the policy is.
    """
    planned = _plan_repository(client, layout, repository, config)
    if isinstance(planned, RepositoryOutcome):
        return planned

    warnings = tuple(
        require_capacity(layout, config.storage, needed_bytes=_required_bytes(planned, config))
    )
    _emit_capacity(planned, config)
    _emit_queued(planned)
    downloaded = _prepare_download(
        client,
        layout,
        planned,
        config,
        run_id=run_id,
        admitted_warnings=warnings,
    )()
    return _finish_repository(
        client,
        layout,
        downloaded,
        config,
        configured=configured,
        run_id=run_id,
    )


def _plan_repository(
    client: HubClient,
    layout: ArchiveLayout,
    repository: RepositoryConfig,
    config: ApplicationConfig,
) -> RepositoryPlan | RepositoryOutcome:
    """Resolve and cost one repository without mutating cache or publication state."""
    identity = RepositoryIdentity.from_config(repository)
    started = _now()
    hooks = current_execution()
    if hooks is not None:
        hooks.require_control()
    reference = (
        hooks.pinned_shas.get(identity.selector, repository.revision)
        if hooks
        else repository.revision
    )
    facts = client.repository(identity, reference)
    acknowledge_resolution(identity, facts.commit_sha)
    emit(
        "repository.resolved",
        repository=identity.selector,
        requested_revision=repository.revision,
        commit_sha=facts.commit_sha,
    )

    with retained_selection(layout.repository(identity), facts.commit_sha) as selection:
        if selection is not None:
            result = _retained_result(repository, selection, started)
            emit(
                "repository.skipped",
                repository=identity.selector,
                commit_sha=facts.commit_sha,
                status=result.status,
            )
            return RepositoryOutcome(result=result)

    estimate = client.estimate(
        identity,
        facts.commit_sha,
        cache_dir=layout.hub_cache,
        max_workers=config.sync.max_workers,
    )
    return RepositoryPlan(
        estimate=estimate,
        facts=facts,
        identity=identity,
        repository=repository,
        started=started,
    )


def _required_bytes(plan: RepositoryPlan, config: ApplicationConfig) -> int:
    """Cache plus publication bytes this unresolved revision can consume."""
    return plan.estimate.new_bytes + projected_publication_bytes(
        plan.estimate.logical_bytes, publication_mode=config.storage.publication_mode
    )


def _emit_capacity(plan: RepositoryPlan, config: ApplicationConfig) -> None:
    """Keep the existing one-line capacity evidence for each repository."""
    emit(
        "capacity.evaluated",
        repository=plan.identity.selector,
        needed_bytes=_required_bytes(plan, config),
        new_bytes=plan.estimate.new_bytes,
        cached_bytes=plan.estimate.cached_bytes,
        logical_bytes=plan.estimate.logical_bytes,
    )


def _emit_queued(plan: RepositoryPlan) -> None:
    """Report an admitted immutable revision before its transfer can start."""
    emit(
        "repository.queued",
        repository=plan.identity.selector,
        commit_sha=plan.facts.commit_sha,
        new_bytes=plan.estimate.new_bytes,
        file_count=plan.estimate.file_count,
    )


def _prepare_download(  # noqa: PLR0913 - exact run identity and bounded allocation
    client: HubClient,
    layout: ArchiveLayout,
    plan: RepositoryPlan,
    config: ApplicationConfig,
    *,
    run_id: RunId,
    admitted_warnings: Sequence[Problem],
    allocation: Lock | None = None,
) -> Callable[[], DownloadedRepository]:
    correlation = current_correlation()
    target = current_target_check()
    transfer = TransferExecution(
        identity=plan.identity,
        commit_sha=plan.facts.commit_sha,
        transaction_id=new_transaction_id(),
        run_id=run_id,
        archive_id=config.storage.archive_id,
        archive_root=layout.root,
        cache_dir=layout.hub_cache,
        hooks=current_execution(),
    )

    def prepare() -> DownloadedRepository:
        with (
            scoped_context(
                run_id=correlation.run_id,
                request_id=correlation.request_id,
                operation_id=correlation.operation_id,
            ),
            download_preparation(),
            transfer_execution(transfer),
            transfer_target_check(target),
        ):
            return _download_repository(
                client.for_transfer(),
                layout,
                plan,
                config,
                transfer=transfer,
                admitted_warnings=admitted_warnings,
                allocation=allocation,
            )

    def execute() -> DownloadedRepository:
        with own_preparation() if allocation is None else nullcontext():
            return Context().run(prepare)

    return execute


def _download_repository(  # noqa: PLR0913 - queue admission and §7.3 identity
    client: HubClient,
    layout: ArchiveLayout,
    plan: RepositoryPlan,
    config: ApplicationConfig,
    *,
    transfer: TransferExecution,
    admitted_warnings: Sequence[Problem],
    allocation: Lock | None,
) -> DownloadedRepository:
    """Download one queue entry; only one producer calls this at a time."""
    warnings = list(admitted_warnings)

    acknowledge(
        ExecutionCheckpoint(
            phase="transferring",
            repository_type=plan.identity.type,
            repository_id=plan.identity.id,
            commit_sha=plan.facts.commit_sha,
        )
    )

    transaction_id = transfer.transaction_id
    transaction = open_transaction(
        layout,
        transaction_id=transaction_id,
        operation="publication",
        run_id=transfer.run_id,
        archive_id=config.storage.archive_id,
        config_fingerprint=execution_fingerprint(config),
        repository_id=plan.identity.id,
        repository_type=plan.identity.type,
        commit_sha=plan.facts.commit_sha,
    )
    staging = None
    try:
        staging = create_staging(layout, transaction_id)
        transaction.checkpoint(
            "staging_created", staging_path=str(layout.archive_relative(staging.directory))
        )
        with allocation if allocation is not None else nullcontext():
            revalidate_target_check()
            if allocation is not None:
                warnings.extend(
                    require_capacity(
                        layout,
                        config.storage,
                        needed_bytes=_required_bytes(plan, config),
                    )
                )
            download_started = _now()
            emit(
                "download.started",
                repository=plan.identity.selector,
                commit_sha=plan.facts.commit_sha,
                new_bytes=plan.estimate.new_bytes,
                file_count=plan.estimate.file_count,
            )
            client.download(
                plan.identity,
                plan.facts.commit_sha,
                cache_dir=layout.hub_cache,
                max_workers=config.sync.max_workers,
            )
            snapshot = client.verify_local(
                plan.identity, plan.facts.commit_sha, cache_dir=layout.hub_cache
            )
            require_download_control()
            revalidate_target_check()
        download_completed = _now()
        transaction.checkpoint(
            "download_completed",
            commit_sha=plan.facts.commit_sha,
            downloaded_bytes=plan.estimate.new_bytes,
        )
        emit(
            "download.completed",
            repository=plan.identity.selector,
            commit_sha=plan.facts.commit_sha,
            downloaded_bytes=plan.estimate.new_bytes,
            seconds=round((download_completed - download_started).total_seconds(), 3),
        )
    except HfcacheError as error:
        require_download_control()
        revalidate_target_check()
        _fail_publication(layout, transaction, error, owns_staging=staging is not None)
        raise

    return DownloadedRepository(
        download_completed=download_completed,
        download_started=download_started,
        plan=plan,
        snapshot=snapshot,
        staging=staging,
        transaction=transaction,
        warnings=tuple(warnings),
    )


def _finish_repository(  # noqa: PLR0913 - the downloaded transaction's collaborators
    client: HubClient,
    layout: ArchiveLayout,
    downloaded: DownloadedRepository,
    config: ApplicationConfig,
    *,
    configured: Mapping[str, RepositoryConfig],
    run_id: RunId,
    defer_retention: bool = False,
    published_sizes: list[int] | None = None,
    allocation: Lock | None = None,
) -> RepositoryOutcome:
    """Hash and publish a complete prefetched snapshot on the main thread."""
    try:
        return _finish_ingest(
            client,
            layout,
            downloaded,
            config,
            configured=configured,
            run_id=run_id,
            defer_retention=defer_retention,
            published_sizes=published_sizes,
            allocation=allocation,
        )
    except HfcacheError as error:
        _fail_publication(layout, downloaded.transaction, error)
        raise


def _fail_publication(
    layout: ArchiveLayout,
    transaction: Transaction,
    error: HfcacheError,
    *,
    owns_staging: bool = True,
) -> None:
    """Close a known failure and discard only safe pre-rename staging."""
    transaction.fail(error.problems[0].code, error.problems[0].message)
    # §7.3's "Before 5 → roll back".  Past checkpoint 5 the staged manifest
    # is recovery evidence for a tree that already became visible.
    if owns_staging and not _tree_was_renamed(transaction):
        discard_staging(layout, TransactionId(transaction.journal.transaction_id))


def _tree_was_renamed(transaction: Transaction) -> bool:
    """Whether this publication got as far as §7.3 checkpoint 5."""
    return any(
        checkpoint.name == "revision_tree_renamed" for checkpoint in transaction.journal.checkpoints
    )


def _finish_ingest(  # noqa: PLR0913 - the the ingestion contract sequence's inputs, one argument each
    client: HubClient,
    layout: ArchiveLayout,
    downloaded: DownloadedRepository,
    config: ApplicationConfig,
    *,
    configured: Mapping[str, RepositoryConfig],
    run_id: RunId,
    defer_retention: bool,
    published_sizes: list[int] | None,
    allocation: Lock | None,
) -> RepositoryOutcome:
    """docs/cli.md sync contract after download, inside its open publication journal."""
    plan = downloaded.plan
    repository = plan.repository
    identity = plan.identity
    facts = plan.facts
    estimate = plan.estimate
    started = plan.started
    transaction = downloaded.transaction
    transaction_id = TransactionId(transaction.journal.transaction_id)
    staging = downloaded.staging
    snapshot = downloaded.snapshot
    download_started = downloaded.download_started
    download_completed = downloaded.download_completed

    tree = client.tree(identity, facts.commit_sha)
    if problems := completeness_problems(
        snapshot, tree, identity=identity, cache_root=layout.hub_cache
    ):
        raise SynchronizationError(problems)

    emit(
        "hash.started",
        repository=identity.selector,
        commit_sha=facts.commit_sha,
        file_count=len(tree),
    )
    hash_started = _now()
    known = _known_digests(layout, identity)
    with hash_evidence():
        hashed = hash_snapshot(snapshot, tree, identity=identity, known=known)
    verified = _now()
    emit(
        "hash.completed",
        repository=identity.selector,
        commit_sha=facts.commit_sha,
        hashed_objects=hashed.hashed_objects,
        hashed_bytes=hashed.hashed_bytes,
        reused_digests=hashed.reused_digests,
        seconds=round((verified - hash_started).total_seconds(), 3),
    )
    transaction.checkpoint(
        "content_hashed",
        hashed_objects=hashed.hashed_objects,
        hashed_bytes=hashed.hashed_bytes,
        reused_digests=hashed.reused_digests,
    )

    # docs/cli.md sync contract, from the snapshot rather than the Hub: detection reads
    # the same bytes that were hashed and will be published, so it cannot report
    # a dependency the archived revision does not actually declare.
    hooks = current_execution()
    observations = detect_dependencies(
        snapshot,
        declared=repository.declared_dependencies,
        # Bare repository ids, not selectors: docs/architecture.md AD-07 asks whether the detected
        # repository "is independently configured for archive management", and a
        # `base_model` value names a repository without a type prefix. Matching
        # across types is deliberate — a dataset and a model sharing an id is
        # pathological, and reporting it managed is the harmless direction.
        managed=hooks.managed_repositories
        if hooks is not None
        else sorted({entry.id for entry in configured.values()}),
    )
    dependency_warnings = [
        Problem(
            code=code,
            message=(
                f"{identity.selector} declares dependencies its configuration does not: "
                + ", ".join(item.detected_id for item in undeclared(observations))
            ),
            repository=identity.selector,
        )
        for code in undeclared_warnings(observations)
    ]
    for item in undeclared(observations):
        emit(
            "dependency.undeclared",
            repository=identity.selector,
            commit_sha=facts.commit_sha,
            detected=item.detected_id,
            source=item.source_file,
            confidence=item.confidence,
            managed=item.managed,
        )

    manifest = build_manifest(
        dependencies=observations,
        identity=identity,
        requested_revision=repository.revision,
        commit_sha=facts.commit_sha,
        publication_id=new_publication_id(),
        publication_generation=next_generation(layout, identity, facts.commit_sha),
        publication_mode=config.storage.publication_mode,
        tree=tree,
        hashed=hashed,
        layout=RepositoryLayout(archive=layout, identity=identity),
        hub_endpoint=config.hub.endpoint,
        timeline=Timeline(
            first_observed_at=started,
            download_started_at=download_started,
            download_completed_at=download_completed,
            verified_at=verified,
            published_at=_now(),
        ),
    )
    publication_warnings: Sequence[Problem] = ()
    publication_guard = (
        allocation
        if allocation is not None and config.storage.publication_mode == "copy"
        else nullcontext()
    )
    with publication_guard:
        if config.storage.publication_mode == "copy":
            # Aggregate admission is conservative, not a reservation. Recheck
            # after any prefetched cache writes and hold the same allocation
            # guard through the copy so another transfer cannot consume the
            # headroom this check just proved.
            publication_warnings = require_capacity(
                layout,
                config.storage,
                needed_bytes=manifest.total_bytes,
            )
        outcome = publish_revision(
            layout,
            transaction,
            identity=identity,
            snapshot=snapshot,
            manifest=manifest,
            hashed=hashed,
            staging=staging,
            publication_mode=config.storage.publication_mode,
            cache_root=layout.hub_cache,
            configured=configured,
        )
    # INV-005: count logical publication bytes, not transfers or unique-object
    # hashes. A later cleanup/retention failure cannot undo this publication.
    if published_sizes is not None:
        published_sizes.append(manifest.total_bytes)
    # Checkpoint 10's act (decision 56). The staging area held the tree, which
    # checkpoint 5 renamed away, and the pending manifest, which checkpoint 6
    # published — so what is left is a redundant copy of an artifact the archive
    # now owns. Discarded here rather than left behind, because a directory under
    # `.store/staging` is how `reconcile_storage` recognises *unfinished* work:
    # one per published revision would report a finished publication as
    # outstanding, and warn `HFWRN004` about it once it aged past the configured
    # staleness. Inside `FS-19` because the path is derived from the transaction
    # id (`FS-18`), never read off the filesystem.
    discard_staging(layout, transaction_id)
    transaction.checkpoint(
        "publication_committed",
        state="committed",
        staging_absent=str(layout.archive_relative(staging.directory)),
    )
    transaction.commit()
    if current_execution() is not None:
        acknowledge(
            _publication_checkpoint(
                layout,
                manifest,
                phase="committed",
                transaction_id=transaction_id,
            )
        )
    emit(
        "publication.completed",
        repository=identity.selector,
        commit_sha=outcome.commit_sha,
        publication_id=outcome.publication_id,
        publication_generation=outcome.publication_generation,
        file_count=manifest.file_count,
        logical_bytes=manifest.total_bytes,
        hashed_bytes=hashed.hashed_bytes,
        reused_digests=hashed.reused_digests,
        mode=config.storage.publication_mode,
    )

    # Strict runs retain immediately. Queue-ahead runs defer every prune until
    # all snapshots have been consumed and the producer is drained: cache
    # deletion is global by commit SHA, so pruning A must not remove a same-SHA
    # snapshot B downloaded but has not hashed yet.
    pruned = None
    if not defer_retention:
        pruned = _apply_retention(layout, identity, config, run_id=run_id)

    reported = [*downloaded.warnings, *publication_warnings, *dependency_warnings]
    return RepositoryOutcome(
        manifest=manifest,
        result=RepositoryRunResult(
            downloaded_bytes=estimate.new_bytes,
            duration_seconds=(_now() - started).total_seconds(),
            file_count=manifest.file_count,
            hashed_bytes=hashed.hashed_bytes,
            publication_generation=outcome.publication_generation,
            publication_id=outcome.publication_id,
            repository_id=identity.id,
            repository_type=identity.type,
            requested_revision=repository.revision,
            resolved_commit_sha=outcome.commit_sha,
            pruned=pruned,
            reused_bytes=estimate.cached_bytes,
            status="completed_with_warnings" if reported else "published",
            warnings=tuple(sorted({warning.code for warning in reported})),
        ),
    )


def _apply_retention(
    layout: ArchiveLayout,
    identity: RepositoryIdentity,
    config: ApplicationConfig,
    *,
    run_id: RunId,
) -> PrunedRevision | None:
    """Rotate the oldest revision out if this publication exceeded the limit (the prune contract).

    Returns what went, for the run report, or `None` when nothing did — which is
    every run in steady state below the limit.

    A prune failure leaves the newly published revision intact but propagates as
    `HFRET002`, so the run can classify that repository as failed while preferring
    temporary over-retention to losing a revision.
    """
    plan = plan_prune(
        layout,
        identity,
        maximum=config.storage.maximum_revisions,
        generated_at=_now(),
    )
    if plan is None:
        return None
    record = apply_prune(
        layout,
        plan,
        maximum=config.storage.maximum_revisions,
        envelope={
            "archive_id": config.storage.archive_id,
            "config_fingerprint": execution_fingerprint(config),
            "run_id": run_id,
        },
    )
    emit(
        "retention.pruned",
        repository=identity.selector,
        commit_sha=record.commit_sha,
        publication_generation=record.publication_generation,
        publication_id=record.publication_id,
        logical_bytes=record.logical_bytes,
        file_count=record.file_count,
        retained_after=len(record.retained_after),
    )
    return PrunedRevision(
        commit_sha=record.commit_sha,
        logical_bytes=record.logical_bytes,
        publication_generation=record.publication_generation,
    )


def _retained_result(
    repository: RepositoryConfig,
    selection: RetainedSelection,
    started: datetime,
) -> RepositoryRunResult:
    """Report a SHA the archive already holds, moving the current ref if needed.

    Two outcomes look alike from outside and mean different things to an
    operator, which is why `docs/schemas.md` §6 gives them different names.
    `skipped` is upstream not having moved. `ref_moved_to_retained_revision` is
    upstream having moved *back* to something already held — no bytes fetched,
    but consumers are now being pointed somewhere else, which is a change worth
    seeing in a run report.

    Retention order is untouched either way. Re-observing a SHA does not make a
    duplicate or reorder the sequence (AD-05), so the generation stays as it was.
    """
    layout, identity = selection.repository.archive, selection.repository.identity
    held = selection.comparison.proposed
    checkpoint = None
    if current_execution() is not None:
        checkpoint = _reference_checkpoint(selection)
        acknowledge(checkpoint)
        selection.require_current()
    if selection.moved:
        publish_current_reference(layout, held)
    selection.require_current(applied=True)
    if checkpoint is not None:
        acknowledge(checkpoint.model_copy(update={"phase": "committed"}))
    return RepositoryRunResult(
        duration_seconds=(_now() - started).total_seconds(),
        publication_generation=held.publication_generation,
        publication_id=held.publication_id,
        repository_id=identity.id,
        repository_type=identity.type,
        requested_revision=repository.revision,
        resolved_commit_sha=held.commit_sha,
        status="ref_moved_to_retained_revision" if selection.moved else "skipped",
    )


def _known_digests(
    layout: ArchiveLayout, identity: RepositoryIdentity
) -> dict[ObjectIdentity, KnownDigest]:
    """Every digest this repository's retained publications already established.

    Built per repository rather than archive-wide, because AD-18's reuse rule
    needs the digest to come from a *retained verified publication*, and the
    references that define that set are per repository. Sharing across
    repositories would be sound — an inode is an inode — but it would also mean
    a manifest citing a publication of a different repository as its evidence,
    which is far harder to follow during an incident than a second read.
    """
    index: dict[ObjectIdentity, KnownDigest] = {}
    repository = RepositoryLayout(archive=layout, identity=identity)
    for reference in retained_references(layout, identity):
        manifest_path = repository.manifest(
            CommitSha(reference.commit_sha), PublicationId(reference.publication_id)
        )
        manifest = read_model(
            manifest_path, RevisionManifest, error=IntegrityError, code="HFVER007"
        )
        index |= published_digests(layout.published / str(reference.tree), manifest)
    return index


def _now() -> datetime:
    """This moment, in UTC. One reader so a run's timeline is self-consistent."""
    return datetime.now(UTC)


# --------------------------------------------------------------------------- #
# Synchronizing a run (docs/cli.md sync contract)
# --------------------------------------------------------------------------- #


RUN_REPORT_MODE: Final = 0o600
"""Run reports live under `runs/`, which is private to the writer (§5.2).

Not consumer-visible and not meant to be: a run report names transaction ids,
cache paths, and per-repository byte counts, none of which a read-only consumer
has any use for and some of which describe the writer's private areas.
"""


@final
@dataclass(frozen=True, slots=True)
class RunOutcome:
    """What one `sync` run did, and where it recorded it."""

    report: RunReport
    report_path: Path
    exit_code: ExitCode


def synchronize(  # noqa: PLR0913 - docs/cli.md sync contract's inputs, one argument each
    client: HubClient,
    layout: ArchiveLayout,
    config: ApplicationConfig,
    transaction: Transaction,
    *,
    selected: Sequence[RepositoryConfig],
    envelope: Mapping[str, Any],
    run_id: RunId,
    started_at: datetime,
    metadata: CatalogCapture | None = None,
) -> RunOutcome:
    """Process every selected repository and record the run (docs/cli.md sync contract).

    The lock, the storage preflight, and the §7.6 run journal are all the
    caller's, composed at the command boundary in the CLI sync order: lock,
    preflight (step 3), then the journal whose first three checkpoints record
    that the run started, that the preflight passed, and that unfinished
    journals were reconciled before the Hub was contacted (`TX-07`). Holding
    them around this call is what makes every check they performed still true
    while the work happens.

    This function records the remaining four checkpoints, each after the act it
    names is durable (`TX-02`), and closes the journal. A run whose exit code is
    not `0` still commits: the *run transaction* completed, and which
    repositories failed is what the durable report and checkpoint 7's evidence
    are for.

    Deterministic configuration order, always. Not selector order, not
    alphabetical, not "smallest first": two runs naming the same repositories
    must do the same things in the same sequence, because that is what makes a
    partial run's journals interpretable and a failure reproducible.

    A disabled repository is reported rather than omitted. An operator who
    disabled something wants to see that the run knew about it and left it
    alone; silence looks the same as a configuration that never mentioned it.
    """
    configured = {
        RepositoryIdentity.from_config(repository).selector: repository
        for repository in config.repositories
    }
    selected_identities = {
        RepositoryIdentity.from_config(repository).selector for repository in selected
    }
    ordered_selected = tuple(
        repository
        for repository in config.repositories
        if RepositoryIdentity.from_config(repository).selector in selected_identities
    )
    published_sizes: list[int] = []
    if config.sync.continue_on_repository_error:
        results = _synchronize_prefetched(
            client,
            layout,
            config,
            selected=ordered_selected,
            configured=configured,
            run_id=run_id,
            published_sizes=published_sizes,
        )
    else:
        results = _synchronize_serial(
            client,
            layout,
            config,
            selected=ordered_selected,
            configured=configured,
            run_id=run_id,
            published_sizes=published_sizes,
        )
    if metadata is not None:
        results = metadata.sync(results, transaction.journal)
    totals = {
        "downloaded_bytes": sum(result.downloaded_bytes for result in results),
        "hashed_bytes": sum(result.hashed_bytes for result in results),
        "published_bytes": sum(published_sizes),
        "reused_bytes": sum(result.reused_bytes for result in results),
    }

    transaction.checkpoint(
        "repositories_processed",
        statuses={
            f"{result.repository_type}:{result.repository_id}": result.status for result in results
        },
    )

    # docs/cli.md sync contract, a *whole-run* step distinct from §7.3 checkpoint 9.
    # The per-publication rebuild keeps the catalog current with each revision;
    # this keeps it current with each *configuration*, which changes without any
    # revision being published — a repository removed from the file is still
    # archived and must start reading as unmanaged (`AD-06`) on the next run
    # rather than on the next time something happens to publish.
    catalog_path = publish_catalog(
        layout, rebuild_catalog(layout, configured=configured, generated_at=_now())
    )
    transaction.checkpoint(
        "catalog_rebuilt",
        catalog_path=str(layout.archive_relative(catalog_path)),
        catalog_sha256=sha256_file(catalog_path).digest,
    )

    codes = [code for result in results for code in result.errors]
    exit_code = aggregate_exit_code(codes)
    report = RunReport.model_validate(
        {
            **envelope,
            "command": "sync",
            "completed_at": _now(),
            "errors": tuple(sorted(set(codes))),
            "exit_code": int(exit_code),
            "outcome": _outcome(exit_code, results),
            "repositories": tuple(
                sorted(results, key=lambda r: (r.repository_type, r.repository_id))
            ),
            "run_id": run_id,
            "started_at": started_at,
            "totals": RunTotals(**totals),
            "warnings": tuple(sorted({w for result in results for w in result.warnings})),
        }
    )
    # `runs/` is created by `archive init` and proven writable by the preflight
    # this run is holding, so it is written into rather than created here.
    path = layout.run_report(started_at, run_id)
    write_model(path, report, mode=RUN_REPORT_MODE, code="HFSYN008", error=SynchronizationError)
    fsync_directory(path.parent)
    transaction.checkpoint("run_report_written", run_report_path=str(layout.archive_relative(path)))
    transaction.checkpoint("run_completed", exit_code=int(exit_code), outcome=report.outcome)
    transaction.commit()
    emit(
        "run.completed",
        command="sync",
        exit_code=int(exit_code),
        outcome=report.outcome,
        repositories=len(results),
        downloaded_bytes=totals["downloaded_bytes"],
        hashed_bytes=totals["hashed_bytes"],
        reused_bytes=totals["reused_bytes"],
        report=str(layout.archive_relative(path)),
    )
    return RunOutcome(report=report, report_path=path, exit_code=exit_code)


def _synchronize_serial(  # noqa: PLR0913 - the run's immutable collaborators
    client: HubClient,
    layout: ArchiveLayout,
    config: ApplicationConfig,
    *,
    selected: Sequence[RepositoryConfig],
    configured: Mapping[str, RepositoryConfig],
    run_id: RunId,
    published_sizes: list[int],
) -> list[RepositoryRunResult]:
    """Preserve stop-at-first-failure semantics without speculative Hub work."""
    results: list[RepositoryRunResult] = []
    for repository in selected:
        if not repository.enabled:
            results.append(_disabled_result(repository))
            continue
        try:
            planned = _plan_repository(client, layout, repository, config)
        except HfcacheError as error:
            results.append(_record_failure(repository, error, continuing=False))
            break
        if isinstance(planned, RepositoryOutcome):
            results.append(planned.result)
            continue
        try:
            warnings = tuple(
                require_capacity(
                    layout, config.storage, needed_bytes=_required_bytes(planned, config)
                )
            )
            _emit_capacity(planned, config)
            _emit_queued(planned)
            downloaded = _prepare_download(
                client,
                layout,
                planned,
                config,
                run_id=run_id,
                admitted_warnings=warnings,
            )()
        except HfcacheError as error:
            results.append(_record_failure(repository, error, continuing=False, plan=planned))
            break
        try:
            result = _finish_repository(
                client,
                layout,
                downloaded,
                config,
                configured=configured,
                run_id=run_id,
                published_sizes=published_sizes,
            ).result
        except HfcacheError as error:
            results.append(
                _record_failure(
                    repository,
                    error,
                    continuing=False,
                    plan=planned,
                    downloaded=True,
                )
            )
            break
        results.append(result)
    return results


def _synchronize_prefetched(  # noqa: PLR0912, PLR0913 - bounded prefetch orchestration
    client: HubClient,
    layout: ArchiveLayout,
    config: ApplicationConfig,
    *,
    selected: Sequence[RepositoryConfig],
    configured: Mapping[str, RepositoryConfig],
    run_id: RunId,
    published_sizes: list[int],
) -> list[RepositoryRunResult]:
    """Plan the queue, admit it as a whole, then overlap download and hashing.

    The executor has one worker deliberately.  `sync.max_workers` remains the
    global Hub file-worker budget because only one `snapshot_download` can be
    active, while the calling thread is free to hash and publish the preceding
    immutable snapshot.  Every future is consumed before the executor closes,
    so the archive lock can never be released while a producer is still writing.
    """
    slots: list[RepositoryPlan | RepositoryRunResult] = []
    plans: list[RepositoryPlan] = []
    for repository in selected:
        if not repository.enabled:
            slots.append(_disabled_result(repository))
            continue
        try:
            planned = _plan_repository(client, layout, repository, config)
        except HfcacheError as error:
            slots.append(_record_failure(repository, error, continuing=True))
            continue
        if isinstance(planned, RepositoryOutcome):
            slots.append(planned.result)
            continue
        slots.append(planned)
        plans.append(planned)

    if not plans:
        return [slot for slot in slots if isinstance(slot, RepositoryRunResult)]

    total_needed = sum(_required_bytes(plan, config) for plan in plans)
    try:
        admitted_warnings = tuple(
            require_capacity(layout, config.storage, needed_bytes=total_needed)
        )
    except HfcacheError as error:
        # Queue-wide admission is all-or-none: no speculative transfer begins
        # when the archive cannot hold every revision the run just resolved.
        return [
            slot
            if isinstance(slot, RepositoryRunResult)
            else _record_failure(slot.repository, error, continuing=True, plan=slot)
            for slot in slots
        ]

    for plan in plans:
        _emit_capacity(plan, config)
        _emit_queued(plan)

    # The common flock still excludes other commands. This run's only two
    # allocators are its preparation thread and the owner in copy mode.
    allocation = Lock()
    with own_preparation():
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="hfcache-download")
        try:
            downloads = {
                plan.identity.selector: executor.submit(
                    _prepare_download(
                        client,
                        layout,
                        plan,
                        config,
                        run_id=run_id,
                        admitted_warnings=admitted_warnings,
                        allocation=allocation,
                    )
                )
                for plan in plans
            }

            results: list[RepositoryRunResult] = []
            for slot in slots:
                if isinstance(slot, RepositoryRunResult):
                    results.append(slot)
                    continue
                future = downloads[slot.identity.selector]
                try:
                    downloaded = future.result()
                except HfcacheError as error:
                    results.append(
                        _record_failure(slot.repository, error, continuing=True, plan=slot)
                    )
                    continue
                try:
                    result = _finish_repository(
                        client,
                        layout,
                        downloaded,
                        config,
                        configured=configured,
                        run_id=run_id,
                        published_sizes=published_sizes,
                        defer_retention=True,
                        allocation=allocation,
                    ).result
                except HfcacheError as error:
                    results.append(
                        _record_failure(
                            slot.repository,
                            error,
                            continuing=True,
                            plan=slot,
                            downloaded=True,
                        )
                    )
                    continue
                results.append(result)
        except BaseException:
            # A signal or unexpected main-thread failure must wait for the one
            # active cache writer, but should not turn shutdown into a queue-wide
            # download. Pending work has not mutated the archive and is safe to
            # cancel; the active publication journal remains crash-recovery evidence.
            executor.shutdown(wait=True, cancel_futures=True)
            raise
        else:
            # Every future was consumed above. Keep the explicit wait as the lock
            # release invariant if that loop changes later.
            executor.shutdown(wait=True)
    return _apply_deferred_retention(
        results,
        layout,
        config,
        run_id=run_id,
    )


def _apply_deferred_retention(
    results: Sequence[RepositoryRunResult],
    layout: ArchiveLayout,
    config: ApplicationConfig,
    *,
    run_id: RunId,
) -> list[RepositoryRunResult]:
    """Prune successful queue entries only after every snapshot was consumed.

    Results arrive in configuration order and stay in that order. A prune has
    its own transaction, so its failure leaves the publication on disk, but the
    established run-report contract still classifies that repository as failed.
    """
    updated: list[RepositoryRunResult] = []
    for result in results:
        if result.status not in {"published", "completed_with_warnings"}:
            updated.append(result)
            continue
        identity = RepositoryIdentity.of(result.repository_type, result.repository_id)
        try:
            pruned = _apply_retention(layout, identity, config, run_id=run_id)
        except HfcacheError as error:
            failed = RepositoryRunResult.model_validate(
                result.model_copy(
                    update={
                        "errors": tuple(sorted({problem.code for problem in error.problems})),
                        "status": "failed",
                    }
                ).model_dump()
            )
            _emit_repository_failure(failed, error, continuing=True)
            updated.append(failed)
            continue
        if pruned is not None:
            updated_result = result.model_copy(update={"pruned": pruned})
            updated.append(updated_result)
            continue
        updated.append(result)
    return updated


def _record_failure(
    repository: RepositoryConfig,
    error: HfcacheError,
    *,
    continuing: bool,
    plan: RepositoryPlan | None = None,
    downloaded: bool = False,
) -> RepositoryRunResult:
    """Build and emit one repository failure without losing known transfer facts."""
    failed = _failed_result(repository, error, plan=plan, downloaded=downloaded)
    _emit_repository_failure(failed, error, continuing=continuing)
    return failed


def _emit_repository_failure(
    failed: RepositoryRunResult,
    error: HfcacheError,
    *,
    continuing: bool,
) -> None:
    """Emit the stable failure event for either pre- or post-publication errors."""
    emit(
        "repository.failed",
        repository=f"{failed.repository_type}:{failed.repository_id}",
        codes=",".join(failed.errors),
        # The first problem's message, which is the one an operator reads first
        # anyway. `_scrub` still passes over it because free text can carry any
        # path a hostile repository supplied.
        detail=error.problems[0].message,
        continuing=continuing,
    )


def _failed_result(
    repository: RepositoryConfig,
    error: HfcacheError,
    *,
    plan: RepositoryPlan | None = None,
    downloaded: bool = False,
) -> RepositoryRunResult:
    """One repository that failed, recorded so the run can continue past it.

    Every code the failure carried, not just the first: a completeness check
    reports one problem per missing file, and an operator fixing an incomplete
    download should see the shape of the gap rather than its first element.
    """
    known: dict[str, Any] = {}
    if plan is not None:
        known = {
            "duration_seconds": (_now() - plan.started).total_seconds(),
            "file_count": plan.estimate.file_count,
            "resolved_commit_sha": plan.facts.commit_sha,
            "reused_bytes": plan.estimate.cached_bytes,
        }
        if downloaded:
            known["downloaded_bytes"] = plan.estimate.new_bytes
    return RepositoryRunResult(
        errors=tuple(sorted({problem.code for problem in error.problems})),
        repository_id=repository.id,
        repository_type=repository.type,
        requested_revision=repository.revision,
        status="failed",
        **known,
    )


def _disabled_result(repository: RepositoryConfig) -> RepositoryRunResult:
    """A repository configuration turned off, reported rather than omitted."""
    return RepositoryRunResult(
        repository_id=repository.id,
        repository_type=repository.type,
        requested_revision=repository.revision,
        status="disabled",
    )


def _outcome(exit_code: ExitCode, results: Sequence[RepositoryRunResult]) -> str:
    """The envelope's outcome, which must agree with the exit code it carries."""
    if exit_code != ExitCode.SUCCESS:
        return "failed"
    if any(result.warnings for result in results):
        return "success_with_warnings"
    return "success"
