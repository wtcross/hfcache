"""Check the original selection before recovering a single-revision prune (§7.4)."""

from __future__ import annotations

import hashlib
import os
from typing import TYPE_CHECKING

from hfcache.errors import SafetyError
from hfcache.identity import CommitSha, PublicationId, RepositoryIdentity, TransactionId
from hfcache.manifests import RevisionManifest
from hfcache.metadata import MetadataReader
from hfcache.models import dump, load
from hfcache.publication_comparison import PublicationComparison, observe_reference, reference_for

if TYPE_CHECKING:
    from pathlib import Path

    from hfcache.models import PrunePlan, Reference, TransactionJournal
    from hfcache.paths import ArchiveLayout, RepositoryLayout


def _conflict(path: Path) -> SafetyError:
    return SafetyError.single(
        "prune recovery conflicts with the original publication evidence",
        code="HFTXN003",
        location=str(path),
    )


def _present(reader: MetadataReader, path: Path, *, directory: bool = False) -> bool:
    try:
        fd = reader.open(path, directory=directory, metadata_only=True)
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as exc:
        raise _conflict(path) from exc
    os.close(fd)
    return True


def _recorded_comparison(
    journal: TransactionJournal, plan: PrunePlan, selection: Reference, digest: str, source: Path
) -> PublicationComparison | None:
    evidence = journal.checkpoints[0].evidence
    if not {"removal_comparison_version", "removal_comparison"}.intersection(evidence):
        return None
    try:
        version = evidence["removal_comparison_version"]
        comparison = PublicationComparison.model_validate(evidence["removal_comparison"])
    except (ValueError, KeyError) as exc:
        raise _conflict(source) from exc
    if (
        type(version) is not int
        or version != 1
        or comparison.manifest_sha256 != digest
        or comparison.proposed.model_copy(update={"updated_at": selection.updated_at}) != selection
        or comparison.revision is None
        or comparison.current is None
        or comparison.previous is None
        or comparison.previous.identity != selection.identity
        or comparison.previous.commit_sha != plan.current.commit_sha
        or comparison.previous.publication_generation != plan.current.publication_generation
    ):
        raise _conflict(source)
    return comparison


def checked_prune_reference(
    layout: ArchiveLayout, journal: TransactionJournal, plan: PrunePlan, *, committed: bool
) -> tuple[Reference, bool]:
    """Validate the original manifest and each live or tombstoned name before any effect."""
    case = layout.trash_for(TransactionId(journal.transaction_id))
    chosen = plan.selected
    sha, instance = CommitSha(chosen.commit_sha), PublicationId(chosen.publication_id)
    repo = layout.repository(RepositoryIdentity.of(plan.repository_type, plan.repository_id))
    tree, manifest = repo.instance(sha, instance), repo.manifest(sha, instance)
    if (
        journal.repository_type != plan.repository_type
        or journal.repository_id != plan.repository_id
        or journal.commit_sha != sha
        or journal.publication_id != instance
        or chosen.tree != str(layout.archive_relative(tree))
        or chosen.manifest != str(layout.archive_relative(manifest))
    ):
        raise _conflict(case.directory)
    reader = MetadataReader(layout.root)
    if _present(reader, case.directory, directory=True):
        names = {entry.path for entry in reader.entries(case.directory, missing_ok=False)}
        if not names <= {case.tree, case.manifest}:
            raise _conflict(case.directory)
    tombstoned = _present(reader, case.manifest)
    archived = repo.pruned_manifest(sha, instance)
    if committed:
        source = case.manifest if tombstoned else archived
    else:
        if _present(reader, case.tree, directory=True) == _present(
            reader, tree, directory=True
        ) or tombstoned == _present(reader, manifest):
            raise _conflict(case.directory)
        source = case.manifest if tombstoned else manifest
    try:
        raw = reader.read(source)
    except (OSError, ValueError) as exc:
        raise _conflict(source) from exc
    physical = load(RevisionManifest, raw, error=SafetyError, code="HFTXN003")
    if (
        physical.identity != repo.identity
        or physical.commit_sha != sha
        or physical.publication_id != instance
        or physical.tree != chosen.tree
        or physical.publication_generation != chosen.publication_generation
        or physical.file_count != chosen.file_count
        or physical.total_bytes != chosen.logical_bytes
    ):
        raise _conflict(source)
    digest = hashlib.sha256(raw).hexdigest()
    if any(
        cp.evidence.get("manifest_sha256") != digest
        for cp in journal.checkpoints
        if cp.name == "manifest_tombstoned"
    ):
        raise _conflict(source)
    selection = reference_for(repo, physical)
    comparison = _recorded_comparison(journal, plan, selection, digest, source)
    if comparison is not None:
        selection = comparison.proposed
    if committed:
        if tombstoned and _present(reader, archived) and reader.read(archived) != raw:
            raise _conflict(archived)
        return selection, False
    return _rollback_refs(reader, repo, plan, selection, comparison)


def _rollback_refs(
    reader: MetadataReader,
    repo: RepositoryLayout,
    plan: PrunePlan,
    selection: Reference,
    comparison: PublicationComparison | None,
) -> tuple[Reference, bool]:
    current, current_digest = observe_reference(reader, repo, repo.current_ref)
    if (
        current is None
        or current.commit_sha != plan.current.commit_sha
        or current.publication_generation != plan.current.publication_generation
        or (
            comparison is not None
            and (current, current_digest) != (comparison.previous, comparison.current)
        )
    ):
        raise _conflict(repo.current_ref)
    ref_path = repo.revision_ref(CommitSha(selection.commit_sha))
    existing, original = observe_reference(reader, repo, ref_path)
    if existing is not None:
        if existing.model_copy(update={"updated_at": selection.updated_at}) != selection or (
            comparison is not None
            and (
                existing != selection
                or original
                not in (comparison.revision, hashlib.sha256(dump(selection)).hexdigest())
            )
        ):
            raise _conflict(ref_path)
        return existing, True
    return selection, False
