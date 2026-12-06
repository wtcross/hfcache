"""Exact original and replacement evidence for an interrupted repair (§7.5)."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from hfcache.config import RepairConfig  # noqa: TC001 - runtime Pydantic field
from hfcache.errors import SafetyError
from hfcache.identity import CommitSha, PublicationId
from hfcache.manifests import RevisionManifest
from hfcache.metadata import MetadataReader
from hfcache.models import DurableModel, Reference, Sha256, dump, load
from hfcache.publication_comparison import observe_reference, reference_for

if TYPE_CHECKING:
    from hfcache.models import TransactionJournal
    from hfcache.paths import RepositoryLayout


def conflict(repo: RepositoryLayout, message: str) -> SafetyError:
    return SafetyError.single(message, code="HFTXN003", location=str(repo.directory))


class RepairSelection(DurableModel):
    selected: Reference
    revision_digest: Sha256
    current: Reference | None
    current_digest: Sha256 | None
    manifest_digest: Sha256
    grace: RepairConfig

    @classmethod
    def capture(
        cls,
        repo: RepositoryLayout,
        selected: Reference,
        original: RevisionManifest,
        grace: RepairConfig,
    ) -> RepairSelection:
        reader = MetadataReader(repo.archive.root)
        sha, retired = CommitSha(selected.commit_sha), PublicationId(selected.publication_id)
        current, current_digest = observe_reference(reader, repo, repo.current_ref)
        revision, revision_digest = observe_reference(reader, repo, repo.revision_ref(sha))
        old = reader.read(repo.manifest(sha, retired))
        if (
            revision_digest is None
            or revision != selected
            or reference_for(repo, original).model_copy(update={"updated_at": selected.updated_at})
            != selected
            or load(RevisionManifest, old, error=SafetyError, code="HFTXN003") != original
            or (
                current is not None
                and current.commit_sha == sha
                and current.publication_id != retired
            )
        ):
            raise conflict(repo, "the repair selection differs from the original publication")
        return cls(
            selected=selected,
            revision_digest=revision_digest,
            current=current,
            current_digest=current_digest,
            manifest_digest=hashlib.sha256(old).hexdigest(),
            grace=grace,
        )

    def check(
        self, repo: RepositoryLayout, journal: TransactionJournal, replacement: RevisionManifest
    ) -> tuple[bool, bool]:
        """Accept a physical switch at most one step ahead of the original journal."""
        old = self.selected
        sha, retired = CommitSha(old.commit_sha), PublicationId(old.publication_id)
        reader = MetadataReader(repo.archive.root)
        provenance = replacement.repair
        if (
            old.identity != repo.identity
            or old.publication_id != journal.publication_id
            or replacement.publication_id == retired
            or replacement.commit_sha != sha
            or replacement.identity != old.identity
            or replacement.publication_generation != old.publication_generation
            or provenance is None
            or provenance.repair_of != retired
            or provenance.transaction_id != journal.transaction_id
            or hashlib.sha256(reader.read(repo.manifest(sha, retired))).hexdigest()
            != self.manifest_digest
        ):
            raise conflict(repo, "the repair manifest or original selection changed")
        desired = reference_for(repo, replacement)
        new = hashlib.sha256(dump(desired)).hexdigest()
        steps = {c.name for c in journal.checkpoints}
        revision, rev_digest = observe_reference(reader, repo, repo.revision_ref(sha))
        current, cur_digest = observe_reference(reader, repo, repo.current_ref)
        rev_done = rev_digest == new and "replacement_reverified" in steps
        cur_done = cur_digest == new and "revision_ref_switched" in steps
        switch_current = self.current is not None and self.current.commit_sha == sha
        if (
            (
                not rev_done
                and (
                    "revision_ref_switched" in steps
                    or rev_digest != self.revision_digest
                    or revision != old
                )
            )
            or (
                not cur_done
                and (
                    cur_digest != self.current_digest
                    or current != self.current
                    or ("current_ref_switched" in steps and switch_current)
                )
            )
            or (cur_done and (not rev_done or not switch_current))
        ):
            raise conflict(repo, "the repair references differ from the recorded switch")
        return rev_done, cur_done


def recorded_selection(repo: RepositoryLayout, journal: TransactionJournal) -> RepairSelection:
    evidence = journal.checkpoints[0].evidence if journal.checkpoints else {}
    version = evidence.get("repair_selection_version")
    if type(version) is not int or version != 1:
        raise conflict(repo, "the original repair selection version cannot be established")
    try:
        return RepairSelection.model_validate(evidence.get("repair_selection"))
    except ValueError as exc:
        raise conflict(
            repo, "the original repair selection and grace period cannot be established"
        ) from exc
