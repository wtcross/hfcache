"""Physical reference comparisons for a single publication transaction (§7.3)."""

from __future__ import annotations

import hashlib
import os
from typing import TYPE_CHECKING

from hfcache.errors import SafetyError
from hfcache.identity import CommitSha, PublicationId, TransactionId
from hfcache.manifests import RevisionManifest
from hfcache.metadata import MetadataReader, QueryLimitError
from hfcache.models import DurableModel, Reference, Sha256, dump, load

if TYPE_CHECKING:
    from collections.abc import Collection
    from pathlib import Path

    from hfcache.models import TransactionJournal
    from hfcache.paths import ArchiveLayout, RepositoryLayout


def reference_for(repository: RepositoryLayout, manifest: RevisionManifest) -> Reference:
    """The precise reference written for this manifest, including its original timestamp."""
    if manifest.identity != repository.identity:
        raise _conflict(repository.current_ref, "manifest and reference repository differ")
    sha = CommitSha(manifest.commit_sha)
    publication = PublicationId(manifest.publication_id)
    return Reference(
        commit_sha=sha,
        manifest=str(repository.manifest_reference(sha, publication)),
        publication_generation=manifest.publication_generation,
        publication_id=publication,
        repository_id=manifest.repository_id,
        repository_type=manifest.repository_type,
        tree=str(repository.tree_reference(sha, publication)),
        updated_at=manifest.published_at,
    )


def _conflict(path: Path, message: str) -> SafetyError:
    return SafetyError.single(message, code="HFTXN003", location=str(path))


def _bytes(reader: MetadataReader, path: Path, *, maximum: int | None = None) -> bytes | None:
    try:
        return reader.read(path, maximum_bytes=maximum)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, QueryLimitError) as exc:
        raise _conflict(path, "cannot establish the original publication evidence") from exc


def observe_reference(
    reader: MetadataReader, repo: RepositoryLayout, path: Path
) -> tuple[Reference | None, str | None]:
    raw = _bytes(reader, path, maximum=64 * 1024)
    if raw is None:
        return None, None
    ref = load(Reference, raw, error=SafetyError, code="HFTXN003")
    sha, publication = CommitSha(ref.commit_sha), PublicationId(ref.publication_id)
    if (
        ref.identity != repo.identity
        or ref.tree != str(repo.tree_reference(sha, publication))
        or ref.manifest != str(repo.manifest_reference(sha, publication))
        or path not in (repo.current_ref, repo.revision_ref(sha))
    ):
        raise _conflict(path, "reference conflicts with its repository or publication locator")
    return ref, hashlib.sha256(raw).hexdigest()


class PublicationComparison(DurableModel):
    proposed: Reference
    manifest_sha256: Sha256
    current: Sha256 | None
    previous: Reference | None
    revision: Sha256 | None

    @classmethod
    def capture(
        cls, repo: RepositoryLayout, manifest: RevisionManifest, manifest_sha256: str
    ) -> PublicationComparison:
        reader = MetadataReader(repo.archive.root)
        previous, current = observe_reference(reader, repo, repo.current_ref)
        _, revision = observe_reference(
            reader, repo, repo.revision_ref(CommitSha(manifest.commit_sha))
        )
        return cls(
            proposed=reference_for(repo, manifest),
            manifest_sha256=manifest_sha256,
            current=current,
            previous=previous,
            revision=revision,
        )

    def require_references(
        self, repo: RepositoryLayout, checkpoints: Collection[str] = ()
    ) -> tuple[bool, bool]:
        """Recognize only the recorded sequence, including one write ahead of its checkpoint."""
        reader = MetadataReader(repo.archive.root)
        desired = hashlib.sha256(dump(self.proposed)).hexdigest()

        def applied(path: Path, prior: str | None, ready: str, written: str) -> bool:
            reference, observed = observe_reference(reader, repo, path)
            if ready in checkpoints and observed == desired:
                return True
            if (
                written not in checkpoints
                and observed == prior
                and (path != repo.current_ref or reference == self.previous)
            ):
                return False
            raise _conflict(
                path, "reference differs from the values permitted by the publication checkpoint"
            )

        return (
            applied(
                repo.revision_ref(CommitSha(self.proposed.commit_sha)),
                self.revision,
                "manifest_published",
                "revision_ref_published",
            ),
            applied(
                repo.current_ref, self.current, "revision_ref_published", "current_ref_replaced"
            ),
        )

    def renamed(self, repo: RepositoryLayout, journal: TransactionJournal) -> bool:
        """The rename can be durable even when the writer died before recording step 5."""
        staging = repo.archive.staging_for(TransactionId(journal.transaction_id))
        instance = repo.instance(
            CommitSha(self.proposed.commit_sha), PublicationId(self.proposed.publication_id)
        )
        reader = MetadataReader(repo.archive.root)
        present = []
        for path in (staging.tree, instance):
            try:
                descriptor = reader.open(path, directory=True)
            except FileNotFoundError:
                present.append(False)
            except (OSError, ValueError) as exc:
                raise _conflict(
                    path, "publication tree location is unreadable or redirected"
                ) from exc
            else:
                os.close(descriptor)
                present.append(True)
        recorded = any(c.name == "revision_tree_renamed" for c in journal.checkpoints)
        if present == [False, True]:
            return True
        if not recorded and present == [True, False]:
            return False
        raise _conflict(instance, "staged and published trees disagree with the original rename")

    def manifest(
        self, repo: RepositoryLayout, journal: TransactionJournal
    ) -> RevisionManifest | None:
        """Read only the original immutable instance or the original transaction's staged copy."""
        reader = MetadataReader(repo.archive.root)
        published = repo.manifest(
            CommitSha(self.proposed.commit_sha), PublicationId(self.proposed.publication_id)
        )
        staged = repo.archive.staging_for(TransactionId(journal.transaction_id)).manifest
        for path in (published, staged):
            raw = _bytes(reader, path)
            if raw is None:
                continue
            if hashlib.sha256(raw).hexdigest() != self.manifest_sha256:
                if path == staged:
                    return None
                raise _conflict(path, "published manifest differs from the immutable staged digest")
            manifest = load(RevisionManifest, raw, error=SafetyError, code="HFTXN003")
            if (
                hashlib.sha256(dump(manifest)).hexdigest() != self.manifest_sha256
                or reference_for(repo, manifest) != self.proposed
                or manifest.tree
                != str(
                    repo.manifest_tree_field(
                        CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
                    )
                )
            ):
                raise _conflict(path, "manifest differs from the recorded publication identity")
            return manifest
        return None


def recorded_comparison(
    layout: ArchiveLayout, journal: TransactionJournal
) -> PublicationComparison | None:
    checkpoint = next((c for c in journal.checkpoints if c.name == "staging_built"), None)
    if checkpoint is None or not {
        "reference_comparison_version",
        "reference_comparison",
    }.intersection(checkpoint.evidence):
        return None
    version = checkpoint.evidence.get("reference_comparison_version")
    if (
        type(version) is not int
        or version != 1
        or "reference_comparison" not in checkpoint.evidence
    ):
        raise _conflict(
            layout.journal(TransactionId(journal.transaction_id)),
            "incomplete or unsupported publication reference comparison",
        )
    try:
        comparison = PublicationComparison.model_validate(
            checkpoint.evidence["reference_comparison"]
        )
    except ValueError as exc:
        raise _conflict(
            layout.journal(TransactionId(journal.transaction_id)),
            "invalid publication reference comparison",
        ) from exc
    ref = comparison.proposed
    sha, publication = CommitSha(ref.commit_sha), PublicationId(ref.publication_id)
    repo = layout.repository(ref.identity)
    staging = layout.staging_for(TransactionId(journal.transaction_id))
    locators = {
        "staging_tree": staging.tree,
        "pending_manifest": staging.manifest,
        "published_tree_path": repo.instance(sha, publication),
        "manifest_path": repo.manifest(sha, publication),
        "revision_ref_path": repo.revision_ref(sha),
        "current_ref_path": repo.current_ref,
    }
    if (
        journal.repository_type != ref.repository_type
        or journal.repository_id != ref.repository_id
        or (comparison.current is None) != (comparison.previous is None)
        or (comparison.previous is not None and comparison.previous.identity != ref.identity)
        or journal.commit_sha not in (None, sha)
        or journal.publication_id not in (None, publication)
        or ref.tree != str(repo.tree_reference(sha, publication))
        or ref.manifest != str(repo.manifest_reference(sha, publication))
        or any(
            c.evidence[key] != str(layout.archive_relative(path))
            for c in journal.checkpoints
            for key, path in locators.items()
            if key in c.evidence
        )
        or any(
            c.evidence["manifest_sha256"] != comparison.manifest_sha256
            for c in journal.checkpoints
            if "manifest_sha256" in c.evidence
        )
    ):
        raise _conflict(
            staging.directory, "journal and proposed publication identify different evidence"
        )
    return comparison


def require_legacy_publication(
    layout: ArchiveLayout, journal: TransactionJournal, manifest: RevisionManifest
) -> None:
    """An older journal may recover its own instance, including a write ahead of its checkpoint."""
    repo = layout.repository(manifest.identity)
    proposed = reference_for(repo, manifest)
    sha, publication = CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    reader = MetadataReader(layout.root)
    names = {c.name for c in journal.checkpoints}
    ref_path = repo.revision_ref(sha)
    revision, _ = observe_reference(reader, repo, ref_path)
    if (
        journal.repository_type not in (None, manifest.repository_type)
        or journal.repository_id not in (None, manifest.repository_id)
        or journal.commit_sha not in (None, sha)
        or journal.publication_id not in (None, publication)
        or manifest.tree != str(repo.manifest_tree_field(sha, publication))
        or any(
            c.evidence["published_tree_path"]
            != str(layout.archive_relative(repo.instance(sha, publication)))
            for c in journal.checkpoints
            if "published_tree_path" in c.evidence
        )
    ):
        raise _conflict(ref_path, "legacy journal and manifest identify different publications")
    if (revision is not None or "revision_ref_published" in names) and revision != proposed:
        raise _conflict(ref_path, "per-SHA reference no longer names the legacy publication")
    if (
        "current_ref_replaced" in names
        and observe_reference(reader, repo, repo.current_ref)[0] != proposed
    ):
        raise _conflict(
            repo.current_ref, "completed legacy current switch conflicts with the current selection"
        )
