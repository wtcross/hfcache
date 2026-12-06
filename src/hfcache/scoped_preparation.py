"""Freeze cold Sync and exact Verify preparation before allocation (decision 184).

The native target supplies the original directory descriptor. The selected
controller receives only the proposal. The full path set, signed storage input
and any credentials remain with the enrolled executor and its specific roles.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from hfcache.identity import (
    CommitSha,
    PublicationId,
    RepositoryIdentity,
    new_transaction_id,
    parse_selector,
)
from hfcache.job_models import TargetLibraryIntent, TargetVerificationIntent
from hfcache.job_protocol import JobProtocolError
from hfcache.manifests import RevisionManifest
from hfcache.metadata import MetadataReader
from hfcache.models import Reference, dump
from hfcache.paths import (
    ArchiveLayout,
    RepositoryLayout,
    find_path_collisions,
    parse_repository_relative,
)
from hfcache.publication_pins import pin_publication_object
from hfcache.storage import effective_reserve
from hfcache.storage_mounts import MAX_MOUNTINFO_BYTES, parse_mountinfo
from hfcache.verification import Resolved, VerificationTarget, estimate_resolved

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from hfcache.config import ApplicationConfig, StorageConfig
    from hfcache.hub import HubClient, TreeEntry
    from hfcache.job_effect_protocol import EffectPlanningTicket, EffectProposal
    from hfcache.publication_pins import PublicationPin


# A larger plan remains on the existing whole-command path. Bound memory,
# frame size and the amount of pre-admission metadata one ticket can own.
_MAX_FILES = 4096
_MAX_TREE_ROWS = 2 * _MAX_FILES
_MAX_MEMBER_PATH = 4096
_MAX_COMPONENT = 255
_MAX_UPSTREAM_ID = 128
_MAX_PLAN_BYTES = 4 * 1024 * 1024
_MAX_SQL_INTEGER = (1 << 63) - 1


class PinnedRoot(Protocol):
    @property
    def descriptor(self) -> int: ...

    @property
    def path(self) -> Path: ...

    def revalidate(self) -> None: ...


@dataclass(frozen=True, slots=True)
class CapacitySample:
    total_bytes: int
    free_bytes: int
    reserve_bytes: int
    allocation_unit: int
    root_device: int
    root_inode: int


def sample_capacity(root: PinnedRoot, policy: StorageConfig) -> CapacitySample:
    """Sample the enrolled target only, outside SQL, preserving its identity."""
    root.revalidate()
    fd = root.descriptor
    info = os.fstat(fd)
    view = root.path.stat(follow_symlinks=False)
    fs = os.fstatvfs(fd)
    unit = fs.f_frsize
    if (
        not stat.S_ISDIR(info.st_mode)
        or (view.st_dev, view.st_ino) != (info.st_dev, info.st_ino)
        or not 0 < unit <= fs.f_bsize
        or not 0 <= fs.f_bavail <= fs.f_blocks
        or not 0 < fs.f_blocks * unit <= _MAX_SQL_INTEGER
    ):
        raise JobProtocolError
    total = fs.f_blocks * unit
    floor = effective_reserve(
        total,
        minimum_gib=policy.minimum_free_space_gib,
        minimum_percent=policy.minimum_free_space_percent,
    )
    root.revalidate()
    return CapacitySample(total, fs.f_bavail * unit, floor, unit, info.st_dev, info.st_ino)


@dataclass(frozen=True, slots=True)
class FrozenScope:
    job_id: str
    run_id: str
    intent_digest: str
    target_id: str
    archive_id: str
    storage_digest: str
    repository_type: str
    repository_id: str
    commit_sha: str
    root_device: int
    root_inode: int
    storage_version: int
    provider_policy_digest: str

    @property
    def identity(self) -> RepositoryIdentity:
        return RepositoryIdentity.of(self.repository_type, self.repository_id)


@dataclass(frozen=True, slots=True)
class ScopedSyncPlan:
    scope: FrozenScope
    desired_revision: str
    endpoint: str
    transaction_id: str
    members: tuple[TreeEntry, ...]
    workspace_bytes: int
    download_bytes: int
    staging_bytes: int
    margin_bytes: int
    publication_enrollment: str | None = None

    def __post_init__(self) -> None:
        if self.publication_enrollment is not None:
            if re.fullmatch(r"[0-9a-f]{64}", self.publication_enrollment) is None:
                raise JobProtocolError
            for member in self.members:
                publication_etag(member)

    @property
    def obligation(self) -> int:
        return self.workspace_bytes + self.download_bytes + self.staging_bytes + self.margin_bytes

    @property
    def logical_bytes(self) -> int:
        return sum(f.size for f in self.members)


def publication_etag(member: TreeEntry) -> str:
    """The strong cache identity from the immutable tree entry used by the Hub SDK."""
    if member.git_oid is None or re.fullmatch(r"[0-9a-f]{40}", member.git_oid) is None:
        raise JobProtocolError
    if member.lfs_sha256 is not None:
        if (
            re.fullmatch(r"[0-9a-f]{64}", member.lfs_sha256) is not None
            and type(member.lfs_pointer_size) is int
            and 0 < member.lfs_pointer_size <= _MAX_SQL_INTEGER
        ):
            return member.lfs_sha256
    elif member.lfs_pointer_size is None:
        return member.git_oid
    raise JobProtocolError


@dataclass(frozen=True, slots=True)
class ScopedVerifyPlan:
    scope: FrozenScope
    publication_id: str
    publication_generation: int
    manifest_sha256: str
    manifest_model_sha256: str
    reference_model_sha256: str
    tree_device: int
    tree_inode: int


type ScopedPlan = ScopedSyncPlan | ScopedVerifyPlan


def encode_plan(plan: ScopedPlan) -> bytes:
    values = asdict(plan)
    if isinstance(plan, ScopedSyncPlan) and plan.publication_enrollment is None:
        del values["publication_enrollment"]
        for row in values["members"]:
            del row["lfs_pointer_size"]
    encoded = json.dumps(
        values, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()
    if len(encoded) > _MAX_PLAN_BYTES:
        raise JobProtocolError
    return encoded


def plan_digest(plan: ScopedPlan) -> str:
    return hashlib.sha256(encode_plan(plan)).hexdigest()


def decode_plan(raw: bytes, *, expected_digest: str) -> ScopedPlan:
    """Only the canonical complete plan accepted by the controller may reach a helper."""
    if len(raw) > _MAX_PLAN_BYTES or hashlib.sha256(raw).hexdigest() != expected_digest:
        raise JobProtocolError
    values = json.loads(raw)
    scope = FrozenScope(**values.pop("scope"))
    if "members" in values:
        from hfcache.hub import TreeEntry  # noqa: PLC0415

        members = _freeze_members(tuple(TreeEntry(**row) for row in values.pop("members")))
        plan: ScopedPlan = ScopedSyncPlan(scope=scope, members=members, **values)
    else:
        plan = ScopedVerifyPlan(scope=scope, **values)
    if encode_plan(plan) != raw:
        raise JobProtocolError
    return plan


def _freeze_members(tree: Iterable[TreeEntry]) -> tuple[TreeEntry, ...]:
    files: list[TreeEntry] = []
    by_path: set[str] = set()
    parents: set[str] = set()
    retained_bytes = 0
    for item in tree:
        if len(files) >= _MAX_FILES or len(item.path) > _MAX_MEMBER_PATH:
            raise JobProtocolError
        path = parse_repository_relative(item.path)
        if (
            path.as_posix() != item.path
            or len(item.path.encode()) > _MAX_MEMBER_PATH
            or any(len(part.encode()) > _MAX_COMPONENT for part in path.parts)
            or any(
                value is not None and (not value.isascii() or len(value) > _MAX_UPSTREAM_ID)
                for value in (item.git_oid, item.lfs_sha256, item.xet_hash)
            )
            or item.path in by_path
            or type(item.size) is not int
            or not 0 <= item.size <= _MAX_SQL_INTEGER
        ):
            raise JobProtocolError
        files.append(item)
        by_path.add(item.path)
        retained_bytes += len(item.path.encode())
        for ancestor in path.parents:
            name = str(ancestor)
            if not ancestor.parts or name in parents:
                break
            parents.add(name)
            retained_bytes += len(name.encode())
            if len(parents) > _MAX_TREE_ROWS or retained_bytes > _MAX_PLAN_BYTES:
                raise JobProtocolError
        if retained_bytes > _MAX_PLAN_BYTES:
            raise JobProtocolError
    if not files or by_path & parents or find_path_collisions(by_path | parents):
        raise JobProtocolError
    return tuple(sorted(files, key=lambda item: item.path))


def _round_up(n: int, unit: int) -> int:
    return ((n + unit - 1) // unit) * unit


def _scope(
    ticket: EffectPlanningTicket, sample: CapacitySample, repo: RepositoryIdentity, sha: str
) -> FrozenScope:
    intent = ticket.intent
    return FrozenScope(
        ticket.job_id,
        ticket.domain_run_id,
        ticket.intent_digest,
        intent.target_id,
        intent.archive_id,
        intent.storage_snapshot_digest,
        repo.type,
        repo.id,
        sha,
        sample.root_device,
        sample.root_inode,
        intent.storage_spec_version,
        ticket.storage.policy.digest,
    )


def _sync_plan(
    ticket: EffectPlanningTicket,
    config: ApplicationConfig,
    root: PinnedRoot,
    client: HubClient,
    sample: CapacitySample,
) -> ScopedSyncPlan:
    from hfcache.scoped_hub import require_direct_members  # noqa: PLC0415

    intent = ticket.intent
    if (
        not isinstance(intent, TargetLibraryIntent)
        or intent.command != "sync"
        or len(intent.entries) != 1
    ):
        raise JobProtocolError
    repository = intent.entries[0].repository
    if not repository.enabled or client.endpoint != config.hub.endpoint:
        raise JobProtocolError
    identity = repository.identity
    facts = client.repository(identity, repository.revision)
    layout = ArchiveLayout(root.path)
    # A retained or damaged original must go through its normal whole-command route.
    ref = RepositoryLayout(archive=layout, identity=identity).revision_ref(facts.commit_sha)
    if ref.exists(follow_symlinks=False):
        raise JobProtocolError
    if ticket.request.publication_enrollment is not None:
        from hfcache.publication import retained_references  # noqa: PLC0415

        if len(retained_references(layout, identity)) >= config.storage.maximum_revisions:
            raise JobProtocolError
    with client.scoped_tree(
        identity,
        facts.commit_sha,
        maximum_rows=_MAX_TREE_ROWS,
        check_current=root.revalidate,
        publication=ticket.request.publication_enrollment is not None,
    ) as listing:
        tree = _freeze_members(listing)
    if not client.cold_members(identity, facts.commit_sha, tree, cache_dir=layout.hub_cache):
        raise JobProtocolError
    unit = sample.allocation_unit
    logical = sum(item.size for item in tree)
    workspace = _round_up(logical, unit)
    download = sum(_round_up(item.size, unit) for item in tree)
    copy = download if config.storage.publication_mode == "copy" else 0
    # The private workspace contains one ordinary spool. Canonical cache,
    # tree entries, journals and manifests can all coexist with it later.
    parents = {p for f in tree for p in parse_repository_relative(f.path).parents}
    margin = (8 + 4 * len(tree) + 2 * len(parents)) * max(unit, 64 * 1024)
    if logical == 0 or workspace + download + copy + margin > _MAX_SQL_INTEGER:
        raise JobProtocolError
    plan = ScopedSyncPlan(
        _scope(ticket, sample, identity, facts.commit_sha),
        repository.revision,
        client.endpoint,
        new_transaction_id(),
        tree,
        workspace,
        download,
        copy,
        margin,
        ticket.request.publication_enrollment,
    )
    require_direct_members(plan, client)
    return plan


def _isolated_tree(root: Path, *paths: Path) -> None:
    """Refuse nested mounts along the metadata paths or inside the verifier's grant."""
    with Path("/proc/thread-self/mountinfo").open("rb") as table:
        mounts = parse_mountinfo(table.read(MAX_MOUNTINFO_BYTES + 1))
    if any(
        row.mount_point != root
        and row.mount_point.is_relative_to(root)
        and any(
            path.is_relative_to(row.mount_point) or row.mount_point.is_relative_to(path)
            for path in paths
        )
        for row in mounts
    ):
        raise JobProtocolError


def _metadata(root: PinnedRoot) -> MetadataReader:
    reader = MetadataReader(root.path)
    reader._root_fd = root.descriptor  # noqa: SLF001 - the original grant owns this live directory
    return reader


def _verify_target(
    root: PinnedRoot, identity: RepositoryIdentity, commit: str, publication: str
) -> tuple[VerificationTarget, str, os.stat_result]:
    repo = RepositoryLayout(archive=ArchiveLayout(root.path), identity=identity)
    sha, instance = CommitSha(commit), PublicationId(publication)
    ref, path, tree = (
        repo.revision_ref(sha),
        repo.manifest(sha, instance),
        repo.instance(sha, instance),
    )
    _isolated_tree(root.path, ref, path, tree)
    reader = _metadata(root)
    reference = Reference.model_validate_json(reader.read(ref, maximum_bytes=65536))
    if (
        reference.identity != identity
        or reference.commit_sha != sha
        or reference.publication_id != instance
        or reference.tree != str(repo.tree_reference(sha, instance))
        or reference.manifest != str(repo.manifest_reference(sha, instance))
    ):
        raise JobProtocolError
    raw = reader.read(path, maximum_bytes=16 * _MAX_PLAN_BYTES)
    manifest = RevisionManifest.model_validate_json(raw)
    if (
        manifest.repository_type != identity.type
        or manifest.repository_id != identity.id
        or manifest.commit_sha != sha
        or manifest.publication_id != instance
        or manifest.publication_generation != reference.publication_generation
        or manifest.tree != str(repo.manifest_tree_field(sha, instance))
        or len(manifest.files) > _MAX_FILES
    ):
        raise JobProtocolError
    descriptor = reader.open(tree, directory=True)
    try:
        tree_info = os.fstat(descriptor)
        if tree_info.st_dev != os.fstat(root.descriptor).st_dev:
            raise JobProtocolError
    finally:
        os.close(descriptor)
    return (
        VerificationTarget(identity=identity, reference=reference, manifest=manifest, tree=tree),
        hashlib.sha256(raw).hexdigest(),
        tree_info,
    )


def require_clean_coverage(
    root: PinnedRoot, target: VerificationTarget, *, read: int, objects: int
) -> None:
    """Bind a clean receipt to all original objects with the ordinary hardlink/copy rules."""
    estimate = estimate_resolved(
        (Resolved(target=target),), catalog=None, stat_file=_metadata(root).stat
    )
    if estimate.unreadable_objects or (estimate.unique_bytes, estimate.unique_objects) != (
        read,
        objects,
    ):
        raise JobProtocolError


def revalidate_verify(plan: ScopedVerifyPlan, root: PinnedRoot) -> VerificationTarget:
    root.revalidate()
    s = os.fstat(root.descriptor)
    if (s.st_dev, s.st_ino) != (plan.scope.root_device, plan.scope.root_inode):
        raise JobProtocolError
    target, digest, tree = _verify_target(
        root, plan.scope.identity, plan.scope.commit_sha, plan.publication_id
    )
    if (
        digest != plan.manifest_sha256
        or target.reference.publication_generation != plan.publication_generation
        or hashlib.sha256(dump(target.manifest)).hexdigest() != plan.manifest_model_sha256
        or hashlib.sha256(dump(target.reference)).hexdigest() != plan.reference_model_sha256
        or (tree.st_dev, tree.st_ino) != (plan.tree_device, plan.tree_inode)
    ):
        raise JobProtocolError
    root.revalidate()
    return target


@dataclass(frozen=True, slots=True)
class PinnedVerification:
    root: PinnedRoot
    plan: ScopedVerifyPlan
    target: VerificationTarget
    reference: PublicationPin
    manifest: PublicationPin
    tree: PublicationPin

    def revalidate(self) -> None:
        """Observe each original object and its current root-relative directory entry."""
        self.root.revalidate()
        reader = _metadata(self.root)
        for entry in (self.reference, self.manifest, self.tree):
            if not entry.current(reader):
                raise JobProtocolError
        self.root.revalidate()


@contextmanager
def pin_verification(plan: ScopedVerifyPlan, root: PinnedRoot) -> Iterator[PinnedVerification]:
    """Keep the exact physical objects alive until the foreground verifier seals its receipt."""
    root.revalidate()
    repo = RepositoryLayout(archive=ArchiveLayout(root.path), identity=plan.scope.identity)
    sha, instance = CommitSha(plan.scope.commit_sha), PublicationId(plan.publication_id)
    reader = _metadata(root)
    with (
        pin_publication_object(reader, repo.revision_ref(sha)) as reference,
        pin_publication_object(reader, repo.manifest(sha, instance)) as manifest,
        pin_publication_object(reader, repo.instance(sha, instance), directory=True) as tree,
    ):
        target = revalidate_verify(plan, root)
        result = PinnedVerification(root, plan, target, reference, manifest, tree)
        result.revalidate()
        yield result
        result.revalidate()


def plan_scoped_work(
    ticket: EffectPlanningTicket,
    config: ApplicationConfig,
    *,
    root: PinnedRoot,
    client: HubClient | None,
) -> tuple[EffectProposal, ScopedPlan]:
    """Freeze physical work after a revisioned planning ticket, without writing on target."""
    from hfcache.job_effect_protocol import EffectProposal  # noqa: PLC0415

    spec = ticket.storage.spec
    if (
        config.storage.archive_root != root.path
        or config.storage.archive_id != spec.archive_id
        or (spec.target_id, spec.archive_id) != (ticket.intent.target_id, ticket.intent.archive_id)
    ):
        raise JobProtocolError
    sample = sample_capacity(root, config.storage)
    plan: ScopedPlan
    if isinstance(ticket.intent, TargetVerificationIntent):
        if client is not None:
            raise JobProtocolError
        request = ticket.intent.request
        selector = parse_selector(request.revision)
        if selector.commit_sha is None:
            raise JobProtocolError
        target, manifest, tree = _verify_target(
            root, selector.identity, selector.commit_sha, request.publication_id
        )
        if tree.st_dev != sample.root_device or not stat.S_ISDIR(tree.st_mode):
            raise JobProtocolError
        plan = ScopedVerifyPlan(
            _scope(ticket, sample, selector.identity, selector.commit_sha),
            request.publication_id,
            target.reference.publication_generation,
            manifest,
            hashlib.sha256(dump(target.manifest)).hexdigest(),
            hashlib.sha256(dump(target.reference)).hexdigest(),
            tree.st_dev,
            tree.st_ino,
        )
    else:
        if client is None:
            raise JobProtocolError
        plan = _sync_plan(ticket, config, root, client, sample)
    # Hub planning can take time. Return a fresh original reading after it completes.
    fresh = sample_capacity(root, config.storage)
    if (fresh.root_device, fresh.root_inode, fresh.allocation_unit) != (
        sample.root_device,
        sample.root_inode,
        sample.allocation_unit,
    ):
        raise JobProtocolError
    sync = isinstance(plan, ScopedSyncPlan)
    proposal = EffectProposal(
        phase="transfer" if sync else "verify",
        publication_enrollment=ticket.request.publication_enrollment,
        intent_digest=ticket.intent_digest,
        plan_digest=plan_digest(plan),
        commit_sha=plan.scope.commit_sha,
        transaction_id=plan.transaction_id if isinstance(plan, ScopedSyncPlan) else None,
        publication_id=plan.publication_id if isinstance(plan, ScopedVerifyPlan) else None,
        manifest_sha256=plan.manifest_sha256 if isinstance(plan, ScopedVerifyPlan) else None,
        workspace_bytes=plan.workspace_bytes if isinstance(plan, ScopedSyncPlan) else 0,
        download_bytes=plan.download_bytes if isinstance(plan, ScopedSyncPlan) else 0,
        staging_bytes=plan.staging_bytes if isinstance(plan, ScopedSyncPlan) else 0,
        margin_bytes=plan.margin_bytes if isinstance(plan, ScopedSyncPlan) else 0,
        file_slots=int(sync),
        hash_slots=1,
        capacity_revision=ticket.capacity_revision,
        **asdict(fresh),
    )
    return proposal, plan
