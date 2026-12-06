"""What a crashed run left behind, reported rather than cleaned up.

`.store/staging`, `.store/trash`, `.store/quarantine`, and `.store/repair` are
the four areas where work in progress lives, and every entry in them is named by
transaction id (`FS-18`). After a crash some of those entries are outstanding
work and some are rubbish, and telling them apart is the whole job here.

Three rules shape it.

**Nothing is deleted.** This module only ever *reports* (`FS-19`, `AD-16`). docs/cli.md sync
contract allows a stale staging directory to be reclaimed, but only when it matches
the naming contract, **has a journal**, and exceeds the configured age — and the
journal is what says whether the work it holds was finished. Journals arrive at
`STO-010` and the reclamation that reads them at `STO-011`, so what exists today
is the finding and the warning that surfaces it.

**A name that is not ours is not ours.** An entry in one of these areas whose
name is not a 32-hex transaction id was not created by this application. It is
reported under `HFWRN003` and preserved, whatever it is.

**Age is measured, never assumed.** The delay is not the safety mechanism on its
own — reclamation also requires a journal — but it is what stops a concurrent
operator command from having its working directory pulled out from under it
(`docs/adr/decision-005.md`).

The second half of this module plans and applies recovery (docs/architecture.md recovery contract,
`docs/architecture.md` §7.7). Planning reads journals and the filesystem and
proposes a remedy for each unfinished transaction; applying performs only
remedies a plan validated, records one checkpoint per remediation, and writes a
durable report. Recovery is roll-forward oriented and never replaces an expected
digest, chooses a revision by modification time, or removes unknown data
(`AD-16`).

What recovery may *not* resolve on its own it reports as blocked, and a blocked
plan stops a mutating command at exit `20` before Hub contact (§7.9). That is
deliberate: a state two valid executions could both have produced has no single
correct resolution, and guessing at one is how an archive loses data.
"""

import shutil
import stat
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any, Final, Literal, final

from hfcache.errors import (
    ExitCode,
    HfcacheError,
    IntegrityError,
    Problem,
    RetentionError,
    SafetyError,
)
from hfcache.hashing import sha256_file
from hfcache.identity import (
    OPAQUE_ID_LENGTH,
    CommitSha,
    PublicationId,
    RepositoryIdentity,
    TransactionId,
    new_run_id,
    new_transaction_id,
)
from hfcache.locking import require_effect_owner
from hfcache.logging import emit
from hfcache.manifests import RevisionManifest
from hfcache.metadata import MetadataReader
from hfcache.models import PrunedRevisionRecord, PrunePlan, PurgePlan, Reference
from hfcache.paths import RepositoryLayout
from hfcache.prune_comparison import checked_prune_reference
from hfcache.publication import (
    PUBLISHED_DIRECTORY_MODE,
    PUBLISHED_FILE_MODE,
    discard_staging,
    publish_catalog,
    publish_current_reference,
    publish_revision_reference,
    rebuild_catalog,
    retained_references,
)
from hfcache.publication_comparison import (
    PublicationComparison,
    recorded_comparison,
    reference_for,
    require_legacy_publication,
)
from hfcache.purge import complete_purge, rollback_purge
from hfcache.repair import (
    checked_retirement,
    finish_cleanup,
    finish_switched_repair,
)
from hfcache.repair_comparison import RepairSelection, recorded_selection
from hfcache.reporting import RecoveryReport, Remediation
from hfcache.retention import pruned_record, remove_empty_containers, sha256_bytes
from hfcache.storage import (
    BYTES_PER_GIB,
    atomic_write_bytes,
    describe_capacity,
    effective_reserve,
    fsync_directory,
    read_model,
    write_model,
)
from hfcache.transactions import (
    CHECKPOINTS,
    Transaction,
    checkpoint_order_problems,
    evidence_problems,
    open_journals,
    open_transaction,
    read_journal,
)
from hfcache.verification import ReadSet, VerificationTarget, verify_target

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping
    from pathlib import Path

    from hfcache.config import StorageConfig
    from hfcache.identity import RunId
    from hfcache.models import TransactionJournal
    from hfcache.paths import ArchiveLayout
    from hfcache.transactions import JournalFile

__all__ = [
    "APPLICABLE",
    "BLOCKED",
    "COMPLETING",
    "QUARANTINE_MODE",
    "REPORT_DIRECTORY_MODE",
    "REPORT_MODE",
    "SECONDS_PER_HOUR",
    "ArchiveHealth",
    "AreaFinding",
    "JournalReconciliation",
    "PlannedRemediation",
    "Reconciliation",
    "RecoveryPlan",
    "Remedy",
    "apply_recovery",
    "measure_health",
    "plan_recovery",
    "publish_current_if_newest",
    "reconcile",
    "reconcile_storage",
]

SECONDS_PER_HOUR: Final = 3600

QUARANTINE_MODE: Final = 0o700
"""Quarantine and `runs/` are private to the writer (§5.2)."""

REPORT_MODE: Final = 0o600
"""A run report is the writer's record, not consumer data."""

REPORT_DIRECTORY_MODE: Final = 0o700
"""`audit/` outlives the data it describes and is never consumer-visible (§5.2)."""

_TRANSACTION_NAME_LENGTH: Final = OPAQUE_ID_LENGTH
_HEX: Final = frozenset("0123456789abcdef")


@final
@dataclass(frozen=True, slots=True)
class AreaFinding:
    """One entry in a transaction-owned area, and how old it is."""

    area: str
    path: str
    transaction_id: str
    age_hours: float
    stale: bool

    def as_payload(self) -> dict[str, Any]:
        """Render for a `--json` payload."""
        return {
            "age_hours": round(self.age_hours, 3),
            "area": self.area,
            "path": self.path,
            "stale": self.stale,
            "transaction_id": self.transaction_id,
        }


@final
@dataclass(frozen=True, slots=True)
class Reconciliation:
    """Everything the four transaction areas hold right now."""

    findings: tuple[AreaFinding, ...]
    unknown: tuple[str, ...]
    warnings: tuple[Problem, ...]

    @property
    def unfinished(self) -> tuple[AreaFinding, ...]:
        """Staging and repair areas, which are work that did not complete."""
        return tuple(
            finding
            for finding in self.findings
            if finding.area in {".store/staging", ".store/repair"}
        )

    @property
    def deferred_cleanup(self) -> tuple[AreaFinding, ...]:
        """Tombstones a prune committed but did not physically remove."""
        return tuple(finding for finding in self.findings if finding.area == ".store/trash")

    def as_payload(self) -> dict[str, Any]:
        """Render for a `--json` payload."""
        return {
            "deferred_cleanup": len(self.deferred_cleanup),
            "findings": [finding.as_payload() for finding in self.findings],
            "unfinished_transactions": len(self.unfinished),
            "unknown_entries": list(self.unknown),
        }


def _is_transaction_name(name: str) -> bool:
    """Whether a directory name is one this application created (`FS-18`)."""
    return len(name) == _TRANSACTION_NAME_LENGTH and set(name) <= _HEX


def reconcile_storage(
    layout: ArchiveLayout,
    *,
    stale_staging_age_hours: int,
    now: datetime | None = None,
    reader: MetadataReader | None = None,
) -> Reconciliation:
    """Report what the transaction areas hold, without touching any of it.

    `now` is injectable so a test can age a directory without waiting; production
    passes nothing and gets the clock. Age comes from the directory's `mtime`,
    which is the only timestamp available for work that never got as far as
    writing a journal.
    """
    moment = datetime.now(UTC) if now is None else now
    findings: list[AreaFinding] = []
    unknown: list[str] = []
    warnings: list[Problem] = []

    for area in (layout.staging, layout.trash, layout.quarantine, layout.repair_caches):
        name = str(layout.archive_relative(area))
        try:
            metadata = {entry.path: entry.info for entry in reader.entries(area)} if reader else {}
            children = sorted(metadata) if reader else sorted(area.iterdir())
        except OSError:
            if reader is not None:
                raise
            # An area that is not there is an archive that has not reached this
            # state yet, which is not a finding. An unreadable one is reported by
            # `doctor`'s writability check, not here.
            continue
        for child in children:
            where = str(layout.archive_relative(child))
            if not _is_transaction_name(child.name) or (
                reader is not None and not stat.S_ISDIR(metadata[child].st_mode)
            ):
                unknown.append(where)
                continue
            age = (
                moment.timestamp() - (metadata[child] if reader else child.stat()).st_mtime
            ) / SECONDS_PER_HOUR
            stale = name == ".store/staging" and age >= stale_staging_age_hours
            findings.append(
                AreaFinding(
                    area=name, path=where, transaction_id=child.name, age_hours=age, stale=stale
                )
            )

    warnings.extend(_stale_warnings(findings, stale_staging_age_hours))
    warnings.extend(_deferred_warnings(findings))
    if unknown:
        message = (
            f"{len(unknown)} entries in the archive's transaction areas were not created by "
            f"this application; they are preserved and never removed (`FS-19`)"
        )
        warnings.append(
            Problem(
                code="HFWRN003",
                message=message,
                location=str(layout.store),
                context={"entries": sorted(unknown)},
            )
        )
    return Reconciliation(
        findings=tuple(findings), unknown=tuple(sorted(unknown)), warnings=tuple(warnings)
    )


def _stale_warnings(findings: list[AreaFinding], age_hours: int) -> list[Problem]:
    """`HFWRN004` for each staging area older than the configured age."""
    return [
        Problem(
            code="HFWRN004",
            message=(
                f"staging {finding.path} is {finding.age_hours:.1f} hours old, past the "
                f"configured {age_hours}; it is reported and never removed here, because "
                f"reclamation also requires the transaction journal that says what it holds"
            ),
            location=finding.path,
            context={"age_hours": round(finding.age_hours, 3)},
        )
        for finding in findings
        if finding.stale
    ]


def _deferred_warnings(findings: list[AreaFinding]) -> list[Problem]:
    """`HFWRN002` for each tombstone a prune committed but did not remove."""
    deferred = [finding for finding in findings if finding.area == ".store/trash"]
    for finding in deferred:
        # docs/cli.md output discipline's `retention.deferred`. The tombstone observation is the
        # signal for this state (§7.4): the post-commit steps run inline, a
        # failure there leaves the journal open and the tombstone in place, and
        # this reconciliation is where the state is seen. So the event is
        # emitted here rather than by the prune.
        emit("retention.deferred", tombstone=finding.path, area=finding.area)
    return [
        Problem(
            code="HFWRN002",
            message=(
                f"{finding.path} is a prune tombstone whose physical removal is outstanding; "
                f"the revision is logically pruned and the bytes are still on the dataset"
            ),
            location=finding.path,
        )
        for finding in deferred
    ]


@final
@dataclass(frozen=True, slots=True)
class ArchiveHealth:
    """The archive-level block `status` reports (`docs/cli.md` §2)."""

    available_bytes: int
    total_bytes: int
    reserve_bytes: int
    reconciliation: Reconciliation

    @property
    def headroom_bytes(self) -> int:
        """What is free above the reserve. Negative when the reserve is breached."""
        return self.available_bytes - self.reserve_bytes

    def as_payload(self) -> dict[str, Any]:
        """Render for `status`'s `data.archive` block."""
        return {
            "available_bytes": self.available_bytes,
            "available_gib": round(self.available_bytes / BYTES_PER_GIB, 1),
            "headroom_bytes": self.headroom_bytes,
            "reserve_bytes": self.reserve_bytes,
            "total_bytes": self.total_bytes,
        } | self.reconciliation.as_payload()


def measure_health(
    layout: ArchiveLayout,
    storage: StorageConfig,
    *,
    stale_staging_age_hours: int,
    now: datetime | None = None,
    reader: MetadataReader | None = None,
) -> ArchiveHealth:
    """Free space against the reserve, plus whatever the transaction areas hold.

    `status` is the command an operator runs first, so this reads and never
    writes: no probe, no lock, no Hub request (`docs/cli.md` §2).
    """
    capacity = reader.capacity() if reader else describe_capacity(layout.root)
    return ArchiveHealth(
        available_bytes=capacity.available_bytes,
        total_bytes=capacity.total_bytes,
        reserve_bytes=effective_reserve(
            capacity.total_bytes,
            minimum_gib=storage.minimum_free_space_gib,
            minimum_percent=storage.minimum_free_space_percent,
        ),
        reconciliation=reconcile_storage(
            layout, stale_staging_age_hours=stale_staging_age_hours, now=now, reader=reader
        ),
    )


# --------------------------------------------------------------------------- #
# Planning (docs/architecture.md recovery contract, `docs/architecture.md` §7.7)
# --------------------------------------------------------------------------- #

Remedy = Literal[
    "quarantine_staging",
    "quarantine_tree",
    "complete_publication",
    "rollback_prune",
    "complete_prune",
    "complete_repair",
    "finish_repair_cleanup",
    "close_journal",
    "operator",
    "wait",
]
"""What recovery proposes to do about one unfinished transaction.

`wait` is a real answer, not an absence of one. A staging directory younger than
`sync.stale_staging_age_hours` may belong to work an operator started, and §7.8
requires all three of name, journal, and age before anything is acted on; a
retired repair instance inside its grace period is deliberately waiting, and
finishing early would pull the tree out from under an in-flight consumer copy.
"""

BLOCKED: Final = "operator"

APPLICABLE: Final = frozenset(
    {
        "quarantine_staging",
        "quarantine_tree",
        "complete_publication",
        "rollback_prune",
        "complete_prune",
        "finish_repair_cleanup",
        "close_journal",
    }
)
"""Remedies `recover --apply` performs. `wait` and `operator` are not among them."""


@final
@dataclass(frozen=True, slots=True)
class PlannedRemediation:
    """One unfinished transaction and what recovery proposes to do about it."""

    transaction_id: str
    operation: str
    state: str
    last_checkpoint: str | None
    remedy: Remedy
    reason: str
    problems: tuple[Problem, ...] = ()
    journal_sha256: str | None = None

    def as_payload(self) -> dict[str, Any]:
        """Render for a `--json` payload."""
        return {
            "last_checkpoint": self.last_checkpoint,
            "operation": self.operation,
            "reason": self.reason,
            "remedy": self.remedy,
            "state": self.state,
            "transaction_id": self.transaction_id,
        }


@final
@dataclass(frozen=True, slots=True)
class RecoveryPlan:
    """Everything `recover --apply` would do, and everything it would refuse to."""

    remediations: tuple[PlannedRemediation, ...]

    @property
    def blocked(self) -> tuple[PlannedRemediation, ...]:
        """States recovery may not resolve on its own (§7.9)."""
        return tuple(entry for entry in self.remediations if entry.remedy == BLOCKED)

    @property
    def actionable(self) -> tuple[PlannedRemediation, ...]:
        """What applying would actually perform."""
        return tuple(entry for entry in self.remediations if entry.remedy in APPLICABLE)

    @property
    def problems(self) -> tuple[Problem, ...]:
        """Every problem behind a blocked remediation, for one refusal."""
        return tuple(problem for entry in self.blocked for problem in entry.problems)

    def as_payload(self) -> dict[str, Any]:
        """Render for `recover`'s `data` payload (`docs/cli.md` §4.1)."""
        return {
            "actionable": len(self.actionable),
            "blocked": len(self.blocked),
            "plan": [entry.as_payload() for entry in self.remediations],
        }


def plan_recovery(
    layout: ArchiveLayout,
    *,
    stale_staging_age_hours: int,
    now: datetime | None = None,
    exclude: Collection[str] = (),
) -> RecoveryPlan:
    """Decide what to do about every unfinished journal, without touching anything.

    This is `recover --dry-run` in full, and the analysis a mutating command runs
    before it acts (`TX-07`). Every journal is validated first — schema, then
    checkpoint order, then evidence against the filesystem — because a journal
    that cannot be trusted is not a journal a remedy may be chosen from.

    `exclude` names transactions to leave out. It exists for the one caller that
    has an open journal of its own while it reconciles: a sync run opens its
    §7.6 journal before it may touch anything (`TX-01`), so without this it
    would find itself unfinished and propose a remedy for a run that is still
    executing. A transaction cannot recover itself.
    """
    moment = datetime.now(UTC) if now is None else now
    skip = frozenset(exclude)
    return RecoveryPlan(
        remediations=tuple(
            replace(
                _remediation(
                    layout, file, stale_staging_age_hours=stale_staging_age_hours, now=moment
                ),
                journal_sha256=sha256_bytes(file.to_bytes()),
            )
            for file in open_journals(layout)
            if file.journal.transaction_id not in skip
        )
    )


def _remediation(  # noqa: PLR0911, PLR0912 - one disposition per state in §7
    layout: ArchiveLayout,
    file: JournalFile,
    *,
    stale_staging_age_hours: int,
    now: datetime,
) -> PlannedRemediation:
    """Choose one remedy, or refuse to."""
    journal = file.journal
    names = [checkpoint.name for checkpoint in journal.checkpoints]
    last = names[-1] if names else None
    blocked = partial(
        PlannedRemediation,
        transaction_id=journal.transaction_id,
        operation=journal.operation,
        state=journal.state,
        last_checkpoint=last,
        remedy=BLOCKED,
    )

    problems = [
        *checkpoint_order_problems(journal),
        *evidence_problems(layout, journal),
    ]
    if problems:
        return blocked(
            reason="the journal does not describe a state any valid execution produces",
            problems=tuple(problems),
        )
    if journal.state == "needs_operator":
        message = (
            f"transaction {journal.transaction_id} stopped and asked for an operator; "
            f"recovery never resolves what it was told not to"
        )
        return blocked(
            reason="the transaction asked for an operator",
            problems=(
                Problem(
                    code="HFTXN004",
                    message=message,
                    location=str(journal.transaction_id),
                ),
            ),
        )

    if journal.operation in {"sync", "publication"} and any(
        "publication_enrollment" in checkpoint.evidence for checkpoint in journal.checkpoints
    ):
        message = "the original scoped writer and its allocation require independent reconciliation"
        return blocked(
            reason=message,
            problems=(Problem(code="HFTXN004", message=message, location=journal.transaction_id),),
        )
    complete = journal.operation in CHECKPOINTS and names == list(CHECKPOINTS[journal.operation])
    if complete and journal.operation not in {"publication", "repair"}:
        return PlannedRemediation(
            transaction_id=journal.transaction_id,
            operation=journal.operation,
            state=journal.state,
            last_checkpoint=last,
            remedy="close_journal",
            reason="every documented checkpoint is recorded, so only the journal is open",
        )

    if journal.operation == "publication":
        try:
            comparison = recorded_comparison(layout, journal)
            renamed = not _before_the_tree_was_renamed(names)
            if comparison is not None:
                repository = layout.repository(comparison.proposed.identity)
                comparison.require_references(repository, names)
                renamed = comparison.renamed(repository, journal)
                if complete and comparison.manifest(repository, journal) is None:
                    message = "the completed publication has no validated manifest"
                    raise SafetyError.single(message, code="HFTXN003")
            if complete:
                return PlannedRemediation(
                    transaction_id=journal.transaction_id,
                    operation=journal.operation,
                    state=journal.state,
                    last_checkpoint=last,
                    remedy="close_journal",
                    reason="the publication recorded all checkpoints",
                )
            if renamed:
                return _publication_remediation(layout, journal, last, comparison)
        except SafetyError as exc:
            return blocked(
                reason="publication evidence conflicts with its journal", problems=exc.problems
            )
        return _staging_remediation(
            layout, journal, last, stale_staging_age_hours=stale_staging_age_hours, now=now
        )
    if journal.operation == "prune":
        return _prune_remediation(layout, journal, last)
    if journal.operation == "repair":
        return _repair_remediation(layout, journal, last, now=now)
    if journal.operation == "sync":
        return _sync_remediation(journal, last)

    message = (
        f"transaction {journal.transaction_id} is a {journal.operation} that stopped after "
        f"{last!r}; resolving it needs evidence recovery cannot obtain on its own"
    )
    return blocked(
        reason=f"no unambiguous resolution for a {journal.operation} at {last!r}",
        problems=(Problem(code="HFTXN004", message=message, location=str(journal.transaction_id)),),
    )


def _sync_remediation(journal: TransactionJournal, last: str | None) -> PlannedRemediation:
    """A run journal a crash left open: close it, whatever it got to (§7.6).

    The run transaction owns no filesystem state. Every mutation a run made
    belongs to a publication or a prune journal that has its own remedy, and
    §7.6 says so outright — the per-repository journals are the authority and
    the run journal exists to correlate them and to prove reconciliation
    happened before Hub contact. There is nothing here to roll forward.

    The one whole-run step that does touch the archive is docs/cli.md sync contract's
    catalog rebuild, and recovery deliberately does not perform it: that rebuild
    reads *configuration* to decide which repositories are managed (`AD-06`),
    and recovery takes no configuration. Rebuilding without it would mark every
    configured repository unmanaged — a derived file (`FS-16`) made actively
    wrong rather than merely stale. The next sync rebuilds it correctly.
    """
    return PlannedRemediation(
        transaction_id=journal.transaction_id,
        operation=journal.operation,
        state=journal.state,
        last_checkpoint=last,
        remedy="close_journal",
        reason="a run journal correlates the per-repository journals and holds no state of its own",
    )


def _before_the_tree_was_renamed(names: list[str]) -> bool:
    """Whether a publication crashed before checkpoint 5 (§7.3 crash matrix).

    Before the rename nothing published changed, so rolling back is always
    correct. At or after it a tree exists and the resolution is to roll forward.
    """
    return "revision_tree_renamed" not in names


def _publication_remediation(
    layout: ArchiveLayout,
    journal: TransactionJournal,
    last: str | None,
    comparison: PublicationComparison | None = None,
) -> PlannedRemediation:
    """A publication whose tree was renamed: roll forward, or quarantine it.

    §7.3's crash matrix gives one resolution for each of the four rows from
    "after 5, before 6" onward, and they are the same resolution at different
    depths: validate the published tree against its manifest, then continue from
    wherever the journal stopped. Every remaining step is idempotent, so the
    depth only decides how much is left to do.

    The one branch is the row's own caveat. Between 5 and 6 the manifest lives
    only in staging; if that staged manifest is gone, the tree cannot be
    validated and §7.3 says to quarantine it and report — **never publish an
    unvalidated tree**.
    """
    common = {
        "transaction_id": journal.transaction_id,
        "operation": journal.operation,
        "state": journal.state,
        "last_checkpoint": last,
    }
    manifest = (
        comparison.manifest(layout.repository(comparison.proposed.identity), journal)
        if comparison is not None
        else _publication_manifest(layout, journal)
    )
    if manifest is None:
        return PlannedRemediation(
            **common,
            remedy="quarantine_tree",
            reason=(
                "the tree was renamed but no manifest survives to validate it against, so it "
                "is preserved as evidence rather than published"
            ),
        )
    if comparison is None:
        require_legacy_publication(layout, journal, manifest)
    return PlannedRemediation(
        **common,
        remedy="complete_publication",
        reason=(
            f"the published tree can be validated against its manifest and continued from {last!r}"
        ),
    )


_MANIFEST_EVIDENCE: Final = (
    # A publication's published copy, then a repair's, then either one's staged
    # copy. Order matters: a repaired SHA has *two* manifests on disk, and only
    # the journal knows which one this transaction was publishing.
    "manifest_path",
    "replacement_manifest_path",
    "pending_manifest",
)


def _publication_manifest(
    layout: ArchiveLayout, journal: TransactionJournal
) -> RevisionManifest | None:
    """The manifest describing the instance *this* transaction was publishing.

    Located from the journal's own evidence rather than by looking for manifests
    under the SHA. A repaired revision has an original manifest and a replacement
    manifest filed side by side, and choosing between them by directory order
    would let recovery switch a reference to the instance the transaction was
    replacing — the exact opposite of what it was doing.

    The published copy is preferred over the staged one, because after checkpoint
    6 it is the archive's own artifact; the staged copy is what makes the window
    between the rename and that publication recoverable at all (§7.3).
    """
    for key in _MANIFEST_EVIDENCE:
        for checkpoint in journal.checkpoints:
            value = checkpoint.evidence.get(key)
            if not isinstance(value, str):
                continue
            try:
                return read_model(
                    layout.resolve(value, code="HFTXN003"),
                    RevisionManifest,
                    error=IntegrityError,
                    code="HFVER007",
                )
            except IntegrityError:
                continue
    return None


def _prune_remediation(
    layout: ArchiveLayout, journal: TransactionJournal, last: str | None
) -> PlannedRemediation:
    """A prune, resolved by which side of its commit point it stopped on (§7.4).

    Checkpoint 7 divides the transaction into two opposite regimes, and the
    resolution follows the regime rather than the step. Before it: roll back, so
    all previously retained revisions are published again — over-retention is always preferable
    to a revision that should not have gone (`TX-06`). At or after it: never
    republish, because the remaining revisions are what consumers already see and the
    archive recorded that decision; only the post-commit cleanup is retried.
    """
    names = [checkpoint.name for checkpoint in journal.checkpoints]
    common = {
        "transaction_id": journal.transaction_id,
        "operation": journal.operation,
        "state": journal.state,
        "last_checkpoint": last,
    }
    try:
        committed = "prune_logically_committed" in names
        removal = _prune_plan(journal, committed=committed)
        if isinstance(removal, PrunePlan):
            checked_prune_reference(layout, journal, removal, committed=committed)
            if committed:
                _checked_prune_audit(layout, removal, TransactionId(journal.transaction_id))
    except HfcacheError as exc:
        return PlannedRemediation(
            **common,
            remedy=BLOCKED,
            reason="prune evidence conflicts with its journal",
            problems=exc.problems,
        )
    except KeyError, OSError, ValueError:
        return PlannedRemediation(
            **common,
            remedy=BLOCKED,
            reason="the original prune selection cannot be established",
            problems=(Problem(code="HFTXN003", message="original prune evidence is unavailable"),),
        )
    if "prune_logically_committed" in names:
        return PlannedRemediation(
            **common,
            remedy="complete_prune",
            reason=(
                "the prune passed its commit point, so the remaining consumer-visible revisions "
                "stand and only the deferred cleanup is finished"
            ),
        )
    return PlannedRemediation(
        **common,
        remedy="rollback_prune",
        reason=(
            "the prune stopped before its commit point, so the selected revision is republished; "
            "over-retention is reportable and a deletion is not reversible"
        ),
    )


def _repair_remediation(  # noqa: PLR0911 - distinct original, grace and cleanup outcomes
    layout: ArchiveLayout, journal: TransactionJournal, last: str | None, *, now: datetime
) -> PlannedRemediation:
    """A repair, resolved by whether its references switched and its grace expired.

    Two quite different states share one operation. Before `repair_committed`
    the transaction is genuinely unfinished — §7.5's interesting case is a crash
    between 9 and 10, where the per-SHA reference names the new instance and
    `current.json` still names the old one; both trees exist, so `FS-10` holds
    and recovery completes the second switch.

    After `repair_committed` nothing is unfinished at all: the journal is open
    *by design* for the grace period, so that the post-grace cleanup has a
    durable record to be found from. Inside the grace that is `wait`; past it,
    the cleanup runs.
    """
    names = [checkpoint.name for checkpoint in journal.checkpoints]
    common = {
        "transaction_id": journal.transaction_id,
        "operation": journal.operation,
        "state": journal.state,
        "last_checkpoint": last,
    }
    if "repair_committed" not in names:
        try:
            if "replacement_tree_renamed" not in names:
                if (
                    "staging_built" not in names
                    or layout.staging_for(TransactionId(journal.transaction_id)).tree.is_dir()
                ):
                    return _staging_remediation(
                        layout, journal, last, stale_staging_age_hours=0, now=now
                    )
                message = "repair tree moved before its rename checkpoint"
                raise SafetyError.single(message, code="HFTXN004", location=journal.transaction_id)
            _repair_evidence(layout, journal)
        except (SafetyError, OSError, ValueError) as error:
            problems = (
                error.problems
                if isinstance(error, SafetyError)
                else (
                    Problem(
                        code="HFTXN003",
                        message="repair evidence could not be confirmed",
                        location=journal.transaction_id,
                    ),
                )
            )
            return PlannedRemediation(
                **common, remedy=BLOCKED, reason=problems[0].message, problems=tuple(problems)
            )
        return PlannedRemediation(
            **common,
            remedy="complete_repair",
            reason=f"the replacement and original retirement policy match at {last!r}",
        )
    try:
        pending = checked_retirement(layout, journal)
    except (SafetyError, OSError, ValueError) as error:
        problems = (
            error.problems
            if isinstance(error, SafetyError)
            else (
                Problem(
                    code="HFTXN003",
                    message="retirement evidence could not be confirmed",
                    location=journal.transaction_id,
                ),
            )
        )
        return PlannedRemediation(
            **common, remedy=BLOCKED, reason=problems[0].message, problems=tuple(problems)
        )
    if (
        pending.record.cleanup.state == "completed"
        and journal.last_checkpoint_name == "repair_cleanup_completed"
    ):
        return PlannedRemediation(
            **common,
            remedy="close_journal",
            reason="retired artifacts and their completed cleanup agree",
        )
    if not pending.is_due(now):
        return PlannedRemediation(
            **common,
            remedy="wait",
            reason=(
                f"the retired instance is readable until "
                f"{pending.record.grace_expires_at.isoformat()}, so an in-flight consumer copy "
                f"can still finish"
            ),
        )
    return PlannedRemediation(
        **common,
        remedy="finish_repair_cleanup",
        reason="the grace period expired, so the retired instance is quarantined and archived",
    )


def _staging_remediation(
    layout: ArchiveLayout,
    journal: TransactionJournal,
    last: str | None,
    *,
    stale_staging_age_hours: int,
    now: datetime,
) -> PlannedRemediation:
    """Quarantine abandoned staging, but only once §7.8's three conditions hold."""
    staging = layout.staging_for(TransactionId(journal.transaction_id)).directory
    common = {
        "transaction_id": journal.transaction_id,
        "operation": journal.operation,
        "state": journal.state,
        "last_checkpoint": last,
    }
    if not staging.is_dir():
        return PlannedRemediation(
            **common,
            remedy="close_journal",
            reason="nothing published changed and the staging area is already gone",
        )
    age = (now.timestamp() - staging.stat().st_mtime) / SECONDS_PER_HOUR
    if age < stale_staging_age_hours:
        return PlannedRemediation(
            **common,
            remedy="wait",
            reason=(
                f"staging is {age:.1f} hours old, under the configured "
                f"{stale_staging_age_hours}; it is left alone until it is certainly abandoned"
            ),
        )
    return PlannedRemediation(
        **common,
        remedy="quarantine_staging",
        reason="the publication stopped before anything was published, so it rolls back",
    )


# --------------------------------------------------------------------------- #
# Applying
# --------------------------------------------------------------------------- #


def apply_recovery(
    layout: ArchiveLayout,
    plan: RecoveryPlan,
    *,
    envelope: Mapping[str, Any],
    started_at: datetime,
    run_id: RunId | None = None,
) -> tuple[Path, tuple[Remediation, ...]]:
    """Perform a validated plan, journalled, and write the durable report.

    Refuses a plan with anything blocked, before performing any of the rest: a
    partially recovered archive with an unresolved transaction still in it is
    harder to reason about than the state it started in.

    Idempotent (`TX-04`). Each remedy closes the journal it resolved, so a
    second run finds nothing left to do — which is what makes `recover --apply`
    safe to run twice.
    """
    require_effect_owner()
    if plan.blocked:
        raise SafetyError(list(plan.problems))
    for entry in plan.remediations:
        path = layout.journal(TransactionId(entry.transaction_id))
        file = read_journal(layout, path)
        if sha256_bytes(file.to_bytes()) != entry.journal_sha256:
            message = "transaction changed after the recovery preview"
            raise SafetyError.single(
                message,
                code="HFTXN003",
                location=str(layout.archive_relative(path)),
            )
        if entry.operation == "repair" and entry.remedy in APPLICABLE:
            journal = file.journal
            current = _repair_remediation(
                layout, journal, journal.last_checkpoint_name, now=datetime.now(UTC)
            )
            if current.remedy != entry.remedy:
                message = "repair evidence or its retirement deadline changed after preview"
                raise SafetyError.single(message, code="HFTXN003", location=entry.transaction_id)

    run_id = new_run_id() if run_id is None else run_id
    transaction = open_transaction(
        layout,
        transaction_id=new_transaction_id(),
        operation="recovery",
        run_id=run_id,
        archive_id=str(envelope["archive_id"]),
        config_fingerprint=str(envelope["config_fingerprint"]),
    )
    applied = [_perform(layout, entry, transaction) for entry in plan.remediations]

    report_path = layout.run_report(started_at, run_id)
    _write_report(report_path, applied, envelope=envelope, run_id=run_id, started_at=started_at)
    transaction.checkpoint(
        "recovery_report_written", report_path=str(layout.archive_relative(report_path))
    )
    transaction.checkpoint("recovery_completed", remediation_count=len(applied))
    transaction.commit()
    return report_path, tuple(sorted(applied, key=lambda record: record.transaction_id))


@final
@dataclass(frozen=True, slots=True)
class JournalReconciliation:
    """What `TX-07` reconciliation settled before a mutating command acted."""

    resolved: tuple[str, ...]
    pending: tuple[str, ...]
    report: str | None = None

    def as_evidence(self) -> dict[str, Any]:
        """§7.6 checkpoint 3's evidence: the transaction ids, or none found.

        `report` carries no `_path` suffix even though it names one that exists.
        The convention (decision 42) asserts a path *this* transaction must
        still be able to observe, and a recovery report belongs to the recovery
        transaction that wrote it — a later `recover` may legitimately supersede
        it, and a run journal is not the place that should stop the machine.
        """
        evidence: dict[str, Any] = {
            "pending_transaction_ids": list(self.pending),
            "reconciled_transaction_ids": list(self.resolved),
        }
        if self.report is not None:
            evidence["recovery_report"] = self.report
        return evidence


def reconcile(
    layout: ArchiveLayout,
    *,
    stale_staging_age_hours: int,
    envelope: Mapping[str, Any],
    started_at: datetime,
    exclude: Collection[str] = (),
) -> JournalReconciliation:
    """Resolve every unfinished journal before a mutating command acts (`TX-07`).

    Run under the exclusive lock the command already holds and before the Hub is
    contacted, which is the entire point of the rule: an unattended run must not
    download a byte into an archive whose last run stopped somewhere nobody has
    looked at. A blocked plan raises, so the command exits `20` (§7.9) having
    changed nothing — and `status`, `list`, `verify`, and `recover --dry-run`
    still answer, so there is always a way to inspect what stopped it.

    Nothing actionable writes nothing. A `wait` remediation is a real answer and
    not an absence of one: a repair inside its retirement grace is deliberately
    waiting, and a recovery report describing a recovery that recovered nothing
    would be noise in the one directory an operator reads when the archive is
    already suspect.
    """
    require_effect_owner()
    plan = plan_recovery(layout, stale_staging_age_hours=stale_staging_age_hours, exclude=exclude)
    if plan.blocked:
        raise SafetyError(list(plan.problems))
    pending = tuple(
        sorted(entry.transaction_id for entry in plan.remediations if entry.remedy == "wait")
    )
    if not plan.actionable:
        return JournalReconciliation(resolved=(), pending=pending)
    report, applied = apply_recovery(layout, plan, envelope=envelope, started_at=started_at)
    return JournalReconciliation(
        resolved=tuple(
            sorted(record.transaction_id for record in applied if record.outcome == "applied")
        ),
        pending=pending,
        report=str(layout.archive_relative(report)),
    )


def _perform(
    layout: ArchiveLayout, entry: PlannedRemediation, transaction: Transaction
) -> Remediation:
    """Carry out one remedy and checkpoint it, or record that it was left alone.

    Each remedy re-performs the *original* transaction's remaining steps in its
    own journal, then closes that journal. `TX-04` makes that safe to repeat: a
    step whose evidence already holds is a no-op, so a `recover --apply` that
    itself crashes half way leaves work the next one finishes.
    """
    identifier = TransactionId(entry.transaction_id)
    if entry.remedy == "wait":
        return Remediation(
            outcome="pending", reason=entry.reason, remedy=entry.remedy, transaction_id=identifier
        )
    evidence = _REMEDIES.get(entry.remedy, _nothing)(layout, identifier)
    if entry.remedy != "complete_repair":
        _close_resolved(layout, identifier, entry)
    transaction.checkpoint(entry.remedy, resolved_transaction_id=entry.transaction_id, **evidence)
    return Remediation(
        evidence=evidence,
        outcome="applied",
        reason=entry.reason,
        remedy=entry.remedy,
        transaction_id=identifier,
    )


def _nothing(_layout: ArchiveLayout, _transaction_id: TransactionId) -> dict[str, Any]:
    """`close_journal` changes no filesystem state; only the journal closes."""
    return {}


def _quarantine(layout: ArchiveLayout, transaction_id: TransactionId) -> dict[str, Any]:
    """Move abandoned staging into `.store/quarantine/<txn>/`, never delete it.

    A rename rather than a removal, because the staging tree is evidence of what
    a crashed run had built and §7.8 retains it until an operator says otherwise.
    """
    staging = layout.staging_for(transaction_id).directory
    destination = layout.quarantine_for(transaction_id)
    try:
        destination.parent.mkdir(mode=QUARANTINE_MODE, parents=True, exist_ok=True)
        staging.rename(destination)
        fsync_directory(layout.quarantine)
        fsync_directory(layout.staging)
    except OSError as exc:
        message = f"abandoned staging {staging} could not be quarantined: {exc.strerror}"
        raise RetentionError.single(
            message, code="HFRET010", location=str(layout.archive_relative(staging))
        ) from exc
    return {
        "quarantine_path": str(layout.archive_relative(destination)),
        "staging_absent": str(layout.archive_relative(staging)),
    }


def _quarantine_tree(layout: ArchiveLayout, transaction_id: TransactionId) -> dict[str, Any]:
    """Preserve a published tree no surviving manifest can validate (§7.3 row 2).

    The tree is renamed into quarantine, never removed: it may hold the only copy
    of a revision, and the reason it cannot be published is that nothing can
    vouch for it — which is a reason to keep it for an operator, not to destroy
    it (`AD-16`, docs/cli.md verification contract).
    """
    journal = read_journal(layout, layout.journal(transaction_id)).journal
    tree = _published_tree(layout, journal)
    destination = layout.quarantine_for(transaction_id)
    if tree is None or not tree.is_dir():  # pragma: no cover - the plan proved it is there
        return {}
    try:
        destination.parent.mkdir(mode=QUARANTINE_MODE, parents=True, exist_ok=True)
        tree.rename(destination)
        fsync_directory(layout.quarantine)
    except OSError as exc:
        message = f"the unvalidatable tree {tree} could not be quarantined: {exc.strerror}"
        raise RetentionError.single(
            message, code="HFRET010", location=str(layout.archive_relative(tree))
        ) from exc
    return {
        "quarantine_path": str(layout.archive_relative(destination)),
        "unvalidatable_tree_absent": str(layout.archive_relative(tree)),
    }


def _published_tree(layout: ArchiveLayout, journal: TransactionJournal) -> Path | None:
    """Where checkpoint 5 renamed the tree to, from its own evidence."""
    comparison = recorded_comparison(layout, journal)
    if comparison is not None:
        ref = comparison.proposed
        repository = layout.repository(ref.identity)
        comparison.require_references(repository, {c.name for c in journal.checkpoints})
        if (
            not comparison.renamed(repository, journal)
            or comparison.manifest(repository, journal) is not None
        ):
            msg = "publication no longer matches the quarantine plan"
            raise SafetyError.single(msg, code="HFTXN003")
        return repository.instance(CommitSha(ref.commit_sha), PublicationId(ref.publication_id))
    value = next(
        (
            checkpoint.evidence["published_tree_path"]
            for checkpoint in journal.checkpoints
            if isinstance(checkpoint.evidence.get("published_tree_path"), str)
        ),
        None,
    )
    if value is None:  # pragma: no cover - checkpoint 5 is what makes this remedy reachable
        return None
    return layout.resolve(value, code="HFTXN003")


def _complete_publication(layout: ArchiveLayout, transaction_id: TransactionId) -> dict[str, Any]:
    """Finish §7.3 from wherever it stopped, having validated the tree first.

    Validation comes first and is not optional: §7.3's whole reason for writing
    the pending manifest into staging *before* the rename is so that a tree found
    at checkpoint 5 can be checked against something. A tree that does not match
    is never referenced — recovery reports it and changes nothing (`AD-16`).

    Writers that recorded the reference comparison resume from that comparison.
    Older journals follow the serialized generation-based crash matrix.
    """
    file = read_journal(layout, layout.journal(transaction_id))
    journal = file.journal
    comparison = recorded_comparison(layout, journal)
    manifest = (
        comparison.manifest(layout.repository(comparison.proposed.identity), journal)
        if comparison is not None
        else _publication_manifest(layout, journal)
    )
    if manifest is None:
        msg = "the manifest required by the recovery plan is unavailable"
        raise SafetyError.single(msg, code="HFTXN003")
    if comparison is None:
        require_legacy_publication(layout, journal, manifest)
    identity = manifest.identity
    repository = RepositoryLayout(archive=layout, identity=identity)
    commit = CommitSha(manifest.commit_sha)
    publication = PublicationId(manifest.publication_id)
    instance = repository.instance(commit, publication)

    findings = verify_target(
        VerificationTarget(
            identity=identity,
            reference=reference_for(repository, manifest),
            manifest=manifest,
            tree=instance,
        ),
        ReadSet(),
    )
    if findings:
        raise SafetyError(
            [
                Problem(
                    code="HFTXN003",
                    message=(
                        f"the published tree {layout.archive_relative(instance)} does not match "
                        f"its manifest at {finding.path}: {finding.kind}; an unvalidated tree is "
                        f"never referenced"
                    ),
                    location=str(layout.archive_relative(instance)),
                )
                for finding in findings
            ]
        )

    if comparison is not None:
        _resume_compared_publication(Transaction(layout=layout, file=file), comparison, manifest)
    else:
        published_manifest = repository.manifest(commit, publication)
        published_manifest.parent.mkdir(mode=PUBLISHED_DIRECTORY_MODE, parents=True, exist_ok=True)
        write_model(
            published_manifest,
            manifest,
            mode=PUBLISHED_FILE_MODE,
            code="HFRET010",
            error=RetentionError,
        )
        reference = reference_for(repository, manifest)
        publish_revision_reference(layout, reference)
        publish_current_if_newest(layout, identity, reference)
        publish_catalog(layout, rebuild_catalog(layout, generated_at=datetime.now(UTC)))
        discard_staging(layout, transaction_id)
    return {
        "published_tree_path": str(layout.archive_relative(instance)),
        "publication_id": manifest.publication_id,
    }


def _resume_compared_publication(
    transaction: Transaction, comparison: PublicationComparison, manifest: RevisionManifest
) -> None:
    layout = transaction.layout
    ref = comparison.proposed
    repository = layout.repository(ref.identity)
    sha, publication = CommitSha(ref.commit_sha), PublicationId(ref.publication_id)
    if not comparison.renamed(repository, transaction.journal):
        msg = "the verified publication tree is no longer present"
        raise SafetyError.single(msg, code="HFTXN003")
    names = {c.name for c in transaction.journal.checkpoints}
    revised, current = comparison.require_references(repository, names)
    if "revision_tree_renamed" not in names:
        fsync_directory(repository.instance(sha, publication).parent)
        fsync_directory(
            layout.staging_for(TransactionId(transaction.journal.transaction_id)).directory
        )
        transaction.checkpoint(
            "revision_tree_renamed",
            published_tree_path=str(layout.archive_relative(repository.instance(sha, publication))),
            file_count=manifest.file_count,
        )
    if "manifest_published" not in names:
        path = repository.manifest(sha, publication)
        if not path.exists():
            path.parent.mkdir(mode=PUBLISHED_DIRECTORY_MODE, parents=True, exist_ok=True)
            write_model(
                path, manifest, mode=PUBLISHED_FILE_MODE, code="HFRET010", error=RetentionError
            )
        else:
            fsync_directory(path.parent)
        transaction.checkpoint(
            "manifest_published",
            manifest_path=str(layout.archive_relative(path)),
            manifest_sha256=comparison.manifest_sha256,
        )
    if "revision_ref_published" not in names:
        if not revised:
            publish_revision_reference(layout, ref)
        else:
            fsync_directory(repository.revision_ref(sha).parent)
        transaction.checkpoint(
            "revision_ref_published",
            revision_ref_path=str(layout.archive_relative(repository.revision_ref(sha))),
            publication_id=publication,
        )
    if "current_ref_replaced" not in names:
        if not current:
            publish_current_reference(layout, ref)
        else:
            fsync_directory(repository.current_ref.parent)
        old = comparison.previous
        transaction.checkpoint(
            "current_ref_replaced",
            current_ref_path=str(layout.archive_relative(repository.current_ref)),
            new=[sha, publication],
            previous=[old.commit_sha, old.publication_id] if old else None,
        )
    if "catalog_rebuilt" not in names:
        catalog = rebuild_catalog(layout, generated_at=datetime.now(UTC))
        path = publish_catalog(layout, catalog)
        transaction.checkpoint(
            "catalog_rebuilt",
            catalog_path=str(layout.archive_relative(path)),
            catalog_sha256=sha256_file(path).digest,
        )
    txn_id = TransactionId(transaction.journal.transaction_id)
    discard_staging(layout, txn_id)
    transaction.checkpoint(
        "publication_committed",
        state="committed",
        staging_absent=str(layout.archive_relative(layout.staging_for(txn_id).directory)),
    )


def publish_current_if_newest(
    layout: ArchiveLayout, identity: RepositoryIdentity, reference: Reference
) -> bool:
    """Replace `current.json` only when this is the repository's newest revision.

    §7.3 row 4's own condition, and it compares immutable *generations* rather
    than modification times — which §7.7 forbids recovery from using to choose a
    current revision. An older revision rolled forward is retained and
    discoverable without becoming what consumers are pointed at, which is
    exactly what the row says.
    """
    generations = [held.publication_generation for held in retained_references(layout, identity)]
    if generations and reference.publication_generation < max(generations):
        return False
    publish_current_reference(layout, reference)
    return True


def _rollback_prune(layout: ArchiveLayout, transaction_id: TransactionId) -> dict[str, Any]:
    """Put the selected revision back (§7.4, before the commit point).

    Every step is the inverse of one the prune performed, in reverse order, and
    each tolerates not having been needed: a rollback from checkpoint 2 finds the
    tree still published and the reference still there, and does nothing to
    either. Over-retention is reportable; a deletion is not reversible (`TX-06`).
    """
    journal = read_journal(layout, layout.journal(transaction_id)).journal
    plan = _prune_plan(journal, committed=False)
    if isinstance(plan, PurgePlan):
        return rollback_purge(layout, plan, transaction_id)
    reference, already_retained = checked_prune_reference(layout, journal, plan, committed=False)
    identity = RepositoryIdentity.of(plan.repository_type, plan.repository_id)
    repository = RepositoryLayout(archive=layout, identity=identity)
    commit = CommitSha(plan.selected.commit_sha)
    publication = PublicationId(plan.selected.publication_id)
    trash = layout.trash_for(transaction_id)

    _restore(
        trash.manifest, repository.manifest(commit, publication), mode=PUBLISHED_DIRECTORY_MODE
    )
    _restore(trash.tree, repository.instance(commit, publication), mode=PUBLISHED_DIRECTORY_MODE)
    if not already_retained:
        publish_revision_reference(layout, reference)
    publish_catalog(layout, rebuild_catalog(layout, generated_at=datetime.now(UTC)))
    if trash.directory.is_dir() and not any(trash.directory.iterdir()):
        trash.directory.rmdir()
        fsync_directory(layout.trash)
    return {
        "restored_tree_path": str(
            layout.archive_relative(repository.instance(commit, publication))
        ),
        "commit_sha": plan.selected.commit_sha,
    }


def _complete_prune(layout: ArchiveLayout, transaction_id: TransactionId) -> dict[str, Any]:
    """Finish the post-commit cleanup a prune deferred (§7.4, at or after 7).

    Never republishes. The remaining revisions are what consumers already see and the
    archive recorded that decision at checkpoint 7; re-adding the removed revision would
    contradict it. What is left is the audit record and the physical removal of
    the tombstone, and both are idempotent.
    """
    journal = read_journal(layout, layout.journal(transaction_id)).journal
    plan = _prune_plan(journal, committed=True)
    if isinstance(plan, PurgePlan):
        return complete_purge(layout, plan, transaction_id)
    checked_prune_reference(layout, journal, plan, committed=True)
    identity = RepositoryIdentity.of(plan.repository_type, plan.repository_id)
    repository = RepositoryLayout(archive=layout, identity=identity)
    commit = CommitSha(plan.selected.commit_sha)
    publication = PublicationId(plan.selected.publication_id)
    trash = layout.trash_for(transaction_id)

    audit = repository.pruned_records(commit)
    archived = repository.pruned_manifest(commit, publication)
    record = repository.prune_record(commit, publication)
    expected, recorded = _checked_prune_audit(layout, plan, transaction_id)
    audit.mkdir(mode=REPORT_DIRECTORY_MODE, parents=True, exist_ok=True)
    if trash.manifest.is_file() and not archived.is_file():
        atomic_write_bytes(archived, trash.manifest.read_bytes(), mode=REPORT_MODE)
        fsync_directory(audit)
    if not recorded:
        # The timestamps are recovery's own clock, and honestly so: they record
        # when the record was written, which is when this ran (§9.1).
        write_model(
            record,
            expected,
            mode=REPORT_MODE,
            code="HFRET010",
            error=RetentionError,
        )
        fsync_directory(audit)
    if trash.directory.is_dir():
        shutil.rmtree(trash.directory)
        fsync_directory(layout.trash)
    # §7.4 checkpoint 10, and the reason it sits after the commit point: a prune
    # that stopped anywhere between 7 and 10 has already emptied both containers
    # and will never put the revision back, so removing them is exactly the
    # "only post-commit cleanup is retried later" this remedy exists to perform.
    # `remove_empty_containers` is idempotent by construction, which is what lets
    # this run after a prune that already did it (`TX-04`).
    containers = remove_empty_containers(layout, repository, commit)
    return {
        "trash_absent": str(layout.archive_relative(trash.directory)),
        "commit_sha": plan.selected.commit_sha,
        "containers_absent": containers["removed"],
        "containers_retained": containers["retained"],
    }


def _checked_prune_audit(
    layout: ArchiveLayout, plan: PrunePlan, transaction_id: TransactionId
) -> tuple[PrunedRevisionRecord, bool]:
    repository = layout.repository(RepositoryIdentity.of(plan.repository_type, plan.repository_id))
    path = repository.prune_record(
        CommitSha(plan.selected.commit_sha), PublicationId(plan.selected.publication_id)
    )
    expected = pruned_record(plan, transaction_id=transaction_id, now=datetime.now(UTC))
    if not path.exists(follow_symlinks=False):
        return expected, False
    existing = MetadataReader(layout.root).model(path, PrunedRevisionRecord)
    if (
        existing.model_copy(
            update={
                "pruned_at": expected.pruned_at,
                "manifest_archived_at": expected.manifest_archived_at,
            }
        )
        != expected
    ):
        message = "prune audit record conflicts with the original selection"
        raise SafetyError.single(
            message,
            code="HFTXN003",
            location=str(path),
        )
    return existing, True


def _prune_plan(journal: TransactionJournal, *, committed: bool) -> PrunePlan | PurgePlan:
    """Read the original selection and refuse a remedy across its commit point."""
    if committed != any(cp.name == "prune_logically_committed" for cp in journal.checkpoints):
        message = "prune commit point disagrees with the selected recovery action"
        raise SafetyError.single(
            message,
            code="HFTXN003",
            location=journal.transaction_id,
        )
    payload = next(
        (
            checkpoint.evidence["plan"]
            for checkpoint in journal.checkpoints
            if isinstance(checkpoint.evidence.get("plan"), dict)
        ),
        None,
    )
    # Unreachable through the prune itself: checkpoint 1 is the first thing
    # `apply_prune` records, and `checkpoint_order_problems` refuses a journal
    # whose names are not a prefix of the documented sequence. Kept because a
    # `KeyError` from the middle of a rollback is the worst way to learn that.
    if payload is None:  # pragma: no cover - checkpoint 1 is a prune's first act
        message = f"prune journal {journal.transaction_id} records no plan; it cannot be resolved"
        raise SafetyError.single(message, code="HFTXN003", location=str(journal.transaction_id))
    if payload.get("reason") == "operator_requested_repository_purge":
        return PurgePlan.model_validate(payload)
    return PrunePlan.model_validate(payload)


def _restore(source: Path, destination: Path, *, mode: int) -> None:
    """Move a tombstoned artifact back, tolerating it never having gone."""
    try:
        destination.parent.mkdir(mode=mode, parents=True, exist_ok=True)
        if source.exists() and not destination.exists():
            source.rename(destination)
            fsync_directory(source.parent)
        fsync_directory(destination.parent)
    except OSError as exc:
        message = f"{source} could not be restored to {destination}: {exc.strerror}"
        raise RetentionError.single(message, code="HFRET005", location=str(destination)) from exc


def _repair_evidence(
    layout: ArchiveLayout, journal: TransactionJournal
) -> tuple[RevisionManifest, RepairSelection]:
    manifest = _publication_manifest(layout, journal)
    if manifest is None:
        message = "repair published no replacement manifest that can be checked"
        raise SafetyError.single(message, code="HFTXN004", location=journal.transaction_id)
    repository = layout.repository(manifest.identity)
    selection = recorded_selection(repository, journal)
    selection.check(repository, journal, manifest)
    replacement = repository.manifest(
        CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    )
    expected = journal.checkpoints[4].evidence.get("replacement_manifest_sha256")
    reader = MetadataReader(layout.root)
    try:
        raw = reader.read(replacement)
    except FileNotFoundError:
        # At step 6 the staged manifest is retained and its installation can be replayed.
        if journal.last_checkpoint_name != "replacement_tree_renamed":
            message = "repair lost its immutable replacement manifest"
            raise SafetyError.single(message, code="HFTXN003", location=str(replacement)) from None
        raw = reader.read(layout.staging_for(TransactionId(journal.transaction_id)).manifest)
    if sha256_bytes(raw) != expected or (
        "replacement_manifest_published" in {c.name for c in journal.checkpoints}
        and journal.checkpoints[6].evidence.get("manifest_sha256") != expected
    ):
        message = "repair replacement manifest differs from the staged physical digest"
        raise SafetyError.single(message, code="HFTXN003", location=str(replacement))
    return manifest, selection


def _complete_repair(layout: ArchiveLayout, transaction_id: TransactionId) -> dict[str, Any]:
    """Finish the interrupted original switch and preserve its full post-switch grace."""
    transaction = Transaction(layout, read_journal(layout, layout.journal(transaction_id)))
    journal = transaction.journal
    manifest, selection = _repair_evidence(layout, journal)
    repository = layout.repository(manifest.identity)
    commit, replacement = CommitSha(manifest.commit_sha), PublicationId(manifest.publication_id)
    reference = reference_for(repository, manifest)
    source = repository.manifest(commit, replacement)
    target = VerificationTarget(
        identity=manifest.identity,
        reference=reference,
        manifest=manifest,
        tree=repository.instance(commit, replacement),
    )
    findings = verify_target(target, ReadSet())
    if findings:
        raise SafetyError(
            [
                Problem(
                    code="HFTXN003",
                    message=f"replacement fails verification at {finding.path}: {finding.kind}",
                    location=transaction_id,
                )
                for finding in findings
            ]
        )
    if transaction.journal.last_checkpoint_name == "replacement_tree_renamed":
        if not source.exists():
            source.parent.mkdir(mode=PUBLISHED_DIRECTORY_MODE, parents=True, exist_ok=True)
            write_model(
                source, manifest, mode=PUBLISHED_FILE_MODE, error=SafetyError, code="HFTXN003"
            )
            fsync_directory(source.parent)
        actual = sha256_file(source).digest
        if actual != journal.checkpoints[4].evidence["replacement_manifest_sha256"]:
            message = "the installed repair manifest differs from the staged original"
            raise SafetyError.single(message, code="HFTXN003", location=str(source))
        transaction.checkpoint(
            "replacement_manifest_published",
            replacement_manifest_path=str(layout.archive_relative(source)),
            manifest_sha256=actual,
        )
    if transaction.journal.last_checkpoint_name == "replacement_manifest_published":
        transaction.checkpoint("replacement_reverified", file_count=manifest.file_count)
    if transaction.journal.last_checkpoint_name == "replacement_reverified":
        rev_done, _ = selection.check(repository, transaction.journal, manifest)
        if not rev_done:
            publish_revision_reference(layout, reference)
        transaction.checkpoint(
            "revision_ref_switched",
            revision_ref_path=str(layout.archive_relative(repository.revision_ref(commit))),
            publication_id=replacement,
        )
    if transaction.journal.last_checkpoint_name == "revision_ref_switched":
        _, cur_done = selection.check(repository, transaction.journal, manifest)
        switched = selection.current is not None and selection.current.commit_sha == commit
        if switched and not cur_done:
            publish_current_reference(layout, reference)
        transaction.checkpoint(
            "current_ref_switched",
            current_ref_path=str(layout.archive_relative(repository.current_ref)),
            switched=switched,
            retired_at=datetime.now(UTC).isoformat(),
        )
    outcome = finish_switched_repair(transaction, manifest, selection)
    return {
        "revision_ref_path": str(layout.archive_relative(repository.revision_ref(commit))),
        "publication_id": replacement,
        "retirement_record_path": outcome.retirement_record,
        "grace_expires_at": outcome.grace_expires_at.isoformat(),
    }


def _finish_repair_cleanup(layout: ArchiveLayout, transaction_id: TransactionId) -> dict[str, Any]:
    """Run §7.5's checkpoints 16-18 in this recovery's own journal.

    The checkpoints belong to the repair transaction, and the repair's journal is
    resumed to record them — the same journal `repair_revision` left open for
    exactly this. Recovery's own journal records that it did so, which is how a
    reader of either can reconstruct the sequence.
    """
    resumed = Transaction(layout=layout, file=read_journal(layout, layout.journal(transaction_id)))
    pending = checked_retirement(layout, resumed.journal)
    return finish_cleanup(layout, resumed, pending)


_REMEDIES: Final[Mapping[str, Callable[[ArchiveLayout, TransactionId], dict[str, Any]]]] = {
    "quarantine_staging": _quarantine,
    "quarantine_tree": _quarantine_tree,
    "complete_publication": _complete_publication,
    "rollback_prune": _rollback_prune,
    "complete_prune": _complete_prune,
    "complete_repair": _complete_repair,
    "finish_repair_cleanup": _finish_repair_cleanup,
}
"""Each remedy's implementation, so `_perform` dispatches rather than branches."""


COMPLETING: Final = frozenset(
    {
        "close_journal",
        "complete_publication",
        "complete_prune",
        "finish_repair_cleanup",
    }
)
"""Remedies that carried a transaction to the end it was working towards.

The rest — quarantining staging, quarantining an unvalidatable tree, rolling a
prune back — resolved the transaction by *undoing* it, and a journal that says
`committed` about work that was undone would misdescribe the archive to the next
reader.
"""


def _close_resolved(
    layout: ArchiveLayout, transaction_id: TransactionId, entry: PlannedRemediation
) -> None:
    """Close the journal recovery just resolved, so a second run finds nothing.

    `committed` when the remedy finished what the transaction was doing, and
    `failed` when it undid it. Both are conclusions; the distinction is what an
    operator reading the journal afterwards needs, because "the revision was
    published in the end" and "the revision was never published" are the two
    different things a roll-forward and a roll-back leave behind.
    """
    file = read_journal(layout, layout.journal(transaction_id))
    resumed = Transaction(layout=layout, file=file)
    if entry.remedy in COMPLETING:
        resumed.commit()
    else:
        resumed.fail("HFTXN003", f"resolved by recovery: {entry.reason}")


def _write_report(
    path: Path,
    applied: list[Remediation],
    *,
    envelope: Mapping[str, Any],
    run_id: RunId,
    started_at: datetime,
) -> None:
    """Persist what recovery did, where every other run report lives (§12)."""
    report = RecoveryReport.model_validate(
        dict(envelope)
        | {
            "command": "recover --apply",
            "completed_at": datetime.now(UTC),
            "exit_code": int(ExitCode.SUCCESS),
            "outcome": "success",
            "remediations": sorted(applied, key=lambda record: record.transaction_id),
            "run_id": run_id,
            "started_at": started_at,
        }
    )
    path.parent.mkdir(mode=QUARANTINE_MODE, parents=True, exist_ok=True)
    write_model(path, report, mode=REPORT_MODE, code="HFRET010", error=RetentionError)
