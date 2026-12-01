"""Resolve immutable per-repository generations from original publication evidence (AD-05)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from hfcache.errors import IntegrityError
from hfcache.identity import parse_commit_sha, parse_publication_id
from hfcache.manifests import RevisionManifest
from hfcache.metadata import MetadataReader
from hfcache.models import PrunedRevisionRecord, Reference

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity
    from hfcache.paths import ArchiveLayout, RepositoryLayout


def _names(reader: MetadataReader, directory: Path, *, missing_ok: bool = False) -> list[str]:
    """Enumerate once. An entry that disappears before its read must refuse the allocation."""
    try:
        descriptor = reader.open(directory, directory=True)
    except FileNotFoundError:
        if missing_ok:
            return []
        raise
    try:
        return sorted(os.listdir(descriptor))  # noqa: PTH208 - enumerate the pinned directory
    finally:
        os.close(descriptor)


def _inconsistent(path: Path) -> IntegrityError:
    return IntegrityError.single(
        "publication generation evidence is incomplete or inconsistent",
        code="HFVER007",
        location=str(path),
    )


def _manifest(
    reader: MetadataReader,
    repository: RepositoryLayout,
    path: Path,
    sha: CommitSha,
    publication: PublicationId,
) -> RevisionManifest:
    manifest = reader.model(path, RevisionManifest)
    if (
        manifest.repository_type != repository.identity.type
        or manifest.repository_id != repository.identity.id
        or manifest.commit_sha != sha
        or manifest.publication_id != publication
        or manifest.tree != str(repository.manifest_tree_field(sha, publication))
    ):
        raise _inconsistent(path)
    return manifest


def _published(reader: MetadataReader, repo: RepositoryLayout) -> dict[tuple[str, str], int]:
    instances: dict[tuple[str, str], int] = {}
    for name in _names(reader, repo.manifests, missing_ok=True):
        sha = parse_commit_sha(name)
        directory = repo.revision_manifests(sha)
        for filename in _names(reader, directory):
            publication = parse_publication_id(filename.removesuffix(".json"))
            path = repo.manifest(sha, publication)
            if path.name != filename:
                raise _inconsistent(directory / filename)
            manifest = _manifest(reader, repo, path, sha, publication)
            instances[sha, publication] = manifest.publication_generation
    for filename in _names(reader, repo.refs / "revisions", missing_ok=True):
        sha = parse_commit_sha(filename.removesuffix(".json"))
        ref_path = repo.revision_ref(sha)
        ref = reader.model(ref_path, Reference)
        publication = parse_publication_id(ref.publication_id)
        if (
            ref_path.name != filename
            or ref.commit_sha != sha
            or ref.identity != repo.identity
            or ref.tree != str(repo.tree_reference(sha, publication))
            or ref.manifest != str(repo.manifest_reference(sha, publication))
            or instances.get((sha, publication)) != ref.publication_generation
        ):
            raise _inconsistent(ref_path)
    return instances


def _pruned(reader: MetadataReader, repo: RepositoryLayout) -> Iterator[PrunedRevisionRecord]:
    for name in _names(reader, repo.pruned_audit, missing_ok=True):
        sha = parse_commit_sha(name)
        directory = repo.pruned_records(sha)
        names = set(_names(reader, directory))
        publications = {parse_publication_id(filename.partition(".")[0]) for filename in names}
        if not publications or names != {
            f"{publication}.{suffix}.json"
            for publication in publications
            for suffix in ("manifest", "prune")
        }:
            raise _inconsistent(directory)
        for publication in sorted(publications):
            manifest = _manifest(
                reader, repo, repo.pruned_manifest(sha, publication), sha, publication
            )
            record_path = repo.prune_record(sha, publication)
            record = reader.model(record_path, PrunedRevisionRecord)
            if (
                record.repository_type != manifest.repository_type
                or record.repository_id != manifest.repository_id
                or record.commit_sha != manifest.commit_sha
                or record.publication_id != manifest.publication_id
                or record.publication_generation != manifest.publication_generation
                or record.tree != manifest.tree
                or record.file_count != manifest.file_count
                or record.logical_bytes != manifest.total_bytes
            ):
                raise _inconsistent(record_path)
            yield record


def next_generation(
    layout: ArchiveLayout, identity: RepositoryIdentity, commit_sha: CommitSha | None = None
) -> int:
    """Return a returning SHA's original generation or one above all lifetime assignments.

    The caller owns the repository throughout allocation and publication. This reads
    metadata before the target commit guard. A historical conflict needs reconciliation.
    """
    repo = layout.repository(identity)
    reader = MetadataReader(layout.root)
    try:
        instances = _published(reader, repo)
        assignments = {(sha, generation) for (sha, _), generation in instances.items()}
        retained_after = set()
        for record in _pruned(reader, repo):
            assignments.add((record.commit_sha, record.publication_generation))
            retained_after.update(
                (r.commit_sha, r.publication_generation) for r in record.retained_after
            )
    except (OSError, ValueError) as error:
        raise _inconsistent(repo.directory) from error
    by_sha = dict(assignments)
    generations = {generation for _, generation in assignments}
    if (
        len(by_sha) != len(assignments)
        or len(generations) != len(assignments)
        or not retained_after <= assignments
    ):
        raise _inconsistent(repo.directory)
    if commit_sha is not None and commit_sha in by_sha:
        return by_sha[commit_sha]
    return max(generations, default=0) + 1
