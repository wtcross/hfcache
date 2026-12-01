"""Select an already retained instance under its original repository ownership."""

from __future__ import annotations

import hashlib
import os
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hfcache.errors import SafetyError
from hfcache.identity import CommitSha, PublicationId
from hfcache.manifests import RevisionManifest
from hfcache.metadata import MetadataReader
from hfcache.models import dump, load
from hfcache.publication_comparison import PublicationComparison, observe_reference
from hfcache.publication_pins import pin_publication_object

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from hfcache.paths import RepositoryLayout
    from hfcache.publication_pins import PublicationPin


def _changed(path: Path) -> SafetyError:
    return SafetyError.single(
        "retained publication differs from the original selection",
        code="HFTXN003",
        location=str(path),
    )


@dataclass(frozen=True, slots=True)
class RetainedSelection:
    repository: RepositoryLayout
    comparison: PublicationComparison
    pins: tuple[PublicationPin, ...]

    @property
    def moved(self) -> bool:
        previous, held = self.comparison.previous, self.comparison.proposed
        return previous is None or (previous.commit_sha, previous.publication_id) != (
            held.commit_sha,
            held.publication_id,
        )

    def require_current(self, *, applied: bool = False) -> None:
        repo, comparison = self.repository, self.comparison
        reader = MetadataReader(repo.archive.root)
        for entry in self.pins:
            if not entry.current(reader):
                raise _changed(entry.path)
        revision = repo.revision_ref(CommitSha(comparison.proposed.commit_sha))
        if observe_reference(reader, repo, revision) != (comparison.proposed, comparison.revision):
            raise _changed(revision)
        expected = (
            (comparison.proposed, hashlib.sha256(dump(comparison.proposed)).hexdigest())
            if applied and self.moved
            else (comparison.previous, comparison.current)
        )
        if observe_reference(reader, repo, repo.current_ref) != expected:
            raise _changed(repo.current_ref)


@contextmanager
def retained_selection(
    repo: RepositoryLayout, sha: CommitSha
) -> Iterator[RetainedSelection | None]:
    """Freeze the per-SHA reference, original manifest, tree and previous current selection."""
    reader = MetadataReader(repo.archive.root)
    ref_path = repo.revision_ref(sha)
    held, revision = observe_reference(reader, repo, ref_path)
    if held is None:
        yield None
        return
    previous, current = observe_reference(reader, repo, repo.current_ref)
    if previous is not None:
        active, _ = observe_reference(
            reader, repo, repo.revision_ref(CommitSha(previous.commit_sha))
        )
        if (
            active is None
            or previous.model_copy(update={"updated_at": active.updated_at}) != active
        ):
            raise _changed(repo.current_ref)
    publication = PublicationId(held.publication_id)
    path = repo.manifest(sha, publication)
    with ExitStack() as pins:
        try:
            reference_pin = pins.enter_context(pin_publication_object(reader, ref_path))
            manifest_pin = pins.enter_context(pin_publication_object(reader, path))
            tree_pin = pins.enter_context(
                pin_publication_object(reader, repo.instance(sha, publication), directory=True)
            )
            with os.fdopen(manifest_pin.descriptor, "rb", closefd=False) as stream:
                raw = stream.read()
        except (OSError, ValueError) as exc:
            raise _changed(ref_path) from exc
        manifest = load(RevisionManifest, raw, error=SafetyError, code="HFTXN003")
        if (
            manifest.identity != repo.identity
            or manifest.commit_sha != sha
            or manifest.publication_id != publication
            or manifest.publication_generation != held.publication_generation
            or manifest.tree != str(repo.manifest_tree_field(sha, publication))
        ):
            raise _changed(path)
        comparison = PublicationComparison(
            proposed=held,
            manifest_sha256=hashlib.sha256(raw).hexdigest(),
            previous=previous,
            current=current,
            revision=revision,
        )
        selection = RetainedSelection(repo, comparison, (reference_pin, manifest_pin, tree_pin))
        selection.require_current()
        yield selection
