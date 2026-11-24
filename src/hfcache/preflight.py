"""The ordered safety checks, and the gate every mutating command passes.

docs/cli.md doctor contract lists what a mutating command must verify; `docs/cli.md` §2
gives the same list as the named checks `doctor` reports. They are one table, so
they are implemented once, here, and consumed twice:

* `doctor` renders whatever the runner produced, including what it could not
  prove and why, and exits `20` if anything failed.
* a mutating command calls `require_storage_safety`, which raises `SafetyError`
  carrying *every* problem the runner found rather than the first one — an
  operator fixing a deployment should learn everything wrong with it in one run.

The distinction that makes one runner serve both is what a **skipped** check
means. Three things can stop a check from running, and only one of them lets a
mutating command proceed:

* `--read-only` — the operator asked that nothing be written. A mutating command
  never runs in this mode, so the gate never sees these.
* the archive is not initialized — operator state that `archive init` changes.
  `doctor` reports it and still exits `0`; the gate refuses, because a mutating
  command may not assume a check would have passed. The `sentinel` check owns
  this condition and is the only one that reports it, so one missing archive is
  one problem rather than one per check that needed it.
* an earlier check failed — nothing can be said about the filesystem type of a
  path that does not exist. The gate adds nothing for these, because the failure
  that caused them is already in the same report.

A check is **absent** until the package that performs it lands, rather than
being reported as passed or skipped (`docs/adr/decision-024.md`). The order
of those that are present is the table's, taken from `CHECK_ORDER` rather than
from the order this module happens to build them in.
"""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal, Self, final

from hfcache.errors import Problem, SafetyError, SynchronizationError
from hfcache.hub import endpoint_host, endpoint_port, identity_problems, resolve_host, verify_tls
from hfcache.locking import BorrowedExclusiveLock, exclusive_lock, lock_path
from hfcache.logging import emit
from hfcache.services.requests import READ_ONLY, UNPROVABLE_READ_ONLY
from hfcache.storage import (
    BYTES_PER_GIB,
    capacity_problems,
    capacity_warnings,
    describe_capacity,
    describe_mount,
    effective_reserve,
    is_initialized,
    mount_problems,
    probe_directory_rename,
    probe_hardlink,
    probe_reference_replacement,
    probe_writability,
    publication_destinations,
    read_sentinel,
    same_filesystem_problems,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence

    from hfcache.config import HubConfig, StorageConfig
    from hfcache.hub import HubClient
    from hfcache.job_target_execution import JobTargetGuard
    from hfcache.paths import ArchiveLayout
    from hfcache.storage import MountEntry, MountFacts

__all__ = [
    "CHECK_ORDER",
    "NOT_INITIALIZED",
    "OFFLINE",
    "READ_ONLY",
    "UNCONFIGURED_ACCOUNT",
    "UNPROVABLE_READ_ONLY",
    "Check",
    "guarded",
    "hub_checks",
    "order_checks",
    "require_capacity",
    "require_storage_safety",
    "storage_checks",
]

CHECK_ORDER: Final = (
    "configuration",
    "archive_root",
    "mount_point",
    "filesystem_type",
    "mount_writable",
    "sentinel",
    "directory_writability",
    "staging_filesystem",
    "hardlink_capability",
    "atomic_directory_rename",
    "reference_replacement",
    "free_space",
    "credential",
    "hub_endpoint",
    "hub_dns",
    "hub_tls",
    "hub_identity",
)
"""Every check name, in the normative order of the `docs/cli.md` §2 table.

Automation keys on these names and `status` quotes them, so both the spelling
and the sequence are contract. `tests/unit/test_preflight.py` parses the table
out of the document and asserts this tuple against it, in both directions, so
the two cannot drift.
"""

NOT_INITIALIZED: Final = (
    "the archive is not initialized, so the layout this check needs does not exist; "
    "`archive init` is what changes that"
)
_UNPROVEN: Final = (
    "the archive root was not proven to be a read/write NFS mount, so nothing was read "
    "from it or written to it"
)
_UNPROVEN_SENTINEL: Final = (
    "the sentinel was not proven to name the configured archive, so no write probe was run"
)
UNCONFIGURED_ACCOUNT: Final = (
    "hub.expected_account is not set, so there is no identity to verify against; "
    "an anonymous archive of public content is a normal deployment"
)
_COPY_MODE: Final = (
    'publication_mode = "copy" does not hardlink, so the capability is not required; '
    "it is reported rather than passed because it was not exercised"
)


@final
@dataclass(frozen=True, slots=True)
class Check:
    """One check and what it proved (`docs/cli.md` §4.1).

    `problems` is what failed, and is empty for anything but a `fail`.
    `warnings` is what a check noticed while passing — free space above the
    reserve but not by much — and never changes an exit code on its own
    (`docs/cli.md` §5.6).

    `blocking_code` is set only on a skip that a mutating command may not proceed
    past; the gate turns it into a problem under that code, and `doctor` ignores
    it, which is the whole difference between the two consumers.
    """

    name: str
    outcome: Literal["pass", "fail", "skipped"]
    detail: str
    problems: tuple[Problem, ...] = ()
    warnings: tuple[Problem, ...] = ()
    blocking_code: str | None = None

    @classmethod
    def passed(cls, name: str, detail: str, *, warnings: Sequence[Problem] = ()) -> Self:
        """Record a check that ran and proved what it set out to."""
        return cls(name=name, outcome="pass", detail=detail, warnings=tuple(warnings))

    @classmethod
    def failed(cls, name: str, problems: Sequence[Problem]) -> Self:
        """Record a check that ran and did not pass.

        The detail is the problems' own messages, so the human table and the
        envelope's `errors` array say the same thing rather than two things.
        """
        return cls(
            name=name,
            outcome="fail",
            detail="; ".join(problem.message for problem in problems),
            problems=tuple(problems),
        )

    @classmethod
    def skipped(cls, name: str, reason: str, *, blocking_code: str | None = None) -> Self:
        """Record a check that did not run, and say why."""
        return cls(name=name, outcome="skipped", detail=reason, blocking_code=blocking_code)

    def as_entry(self) -> dict[str, Any]:
        """Render in the documented `checks[]` shape."""
        return {"detail": self.detail, "name": self.name, "outcome": self.outcome}


def order_checks(checks: Iterable[Check]) -> tuple[Check, ...]:
    """Put checks into the normative order, whatever order they were produced in.

    Sorting by the table rather than appending in code order is what keeps the
    emitted sequence correct as packages land out of order: `credential` and
    `hub_endpoint` were built first and belong at positions 13 and 14, and
    nothing had to move when the storage checks arrived between them.
    """
    return tuple(sorted(checks, key=lambda check: CHECK_ORDER.index(check.name)))


def storage_checks(  # noqa: PLR0913 - fixed storage settings and trusted provider callback
    layout: ArchiveLayout,
    *,
    storage: StorageConfig,
    needed_bytes: int = 0,
    read_only: bool = False,
    table: Sequence[MountEntry] | None = None,
    revalidate: Callable[[], None] | None = None,
    before_writable_probe: Callable[[], None] | None = None,
    first_writability: Callable[[], list[Problem]] | None = None,
) -> list[Check]:
    """Run every storage check `docs/cli.md` §2 rows 2-12 defines.

    The whole `[storage]` table is taken rather than the individual fields,
    because these checks are the code that reads it: `archive_id` for the
    sentinel, the two free-space minimums for the reserve, and `publication_mode`
    for whether an unavailable hardlink is a failure or an expected answer.

    `table` is the parsed mount table, supplied by tests so a temporary directory
    can stand in for the NFS archive; production reads the kernel's.

    A constructor-only provider callback revalidates live target identity before
    and after each writable probe and each remaining filesystem-read group.
    It grants no custody by itself; the provider retains the actual global guard.
    Failure propagates immediately, so no later probe can run on stale evidence.
    A protected caller can additionally veto a writable probe before invocation.
    This guard leaves the normal storage eligibility and read checks in place.
    """
    facts = describe_mount(layout.root, table=table)
    checks = _mount_checks(facts)
    proven = all(check.outcome == "pass" for check in checks)
    sentinel = _sentinel_check(layout, archive_id=storage.archive_id, proven=proven)
    checks.append(sentinel)
    # FS-03 / INV-026: even temporary probes cannot write to another archive.
    sentinel_proven = sentinel.outcome == "pass"
    writability = _writability_check(
        layout,
        proven=proven,
        sentinel_proven=sentinel_proven,
        read_only=read_only,
        revalidate=revalidate,
        before_writable_probe=before_writable_probe,
        first_writability=first_writability,
    )
    if first_writability is not None and writability.outcome != "pass":
        # A fresh layout observation during a later capability check cannot
        # stand in for the selected original's first, reserved operation.
        message = "Selected first writability probe did not pass"
        raise SafetyError.single(message, code="HFMNT008")
    checks.append(writability)
    checks.append(
        _revalidated(lambda: _staging_check(layout, proven=proven), revalidate)
        if proven
        else _staging_check(layout, proven=proven)
    )
    checks.extend(
        _capability_checks(
            layout,
            storage,
            proven=proven,
            sentinel_proven=sentinel_proven,
            read_only=read_only,
            revalidate=revalidate,
            before_writable_probe=before_writable_probe,
        )
    )
    if proven:
        checks.append(
            _revalidated(
                lambda: _capacity_check(layout, storage, needed_bytes=needed_bytes), revalidate
            )
        )
    else:
        checks.append(Check.skipped("free_space", _UNPROVEN))
    return checks


def _revalidated[ResultT](
    operation: Callable[[], ResultT],
    callback: Callable[[], None] | None,
    *,
    before_writable_probe: Callable[[], None] | None = None,
) -> ResultT:
    if callback is not None:
        callback()
    try:
        if before_writable_probe is not None:
            before_writable_probe()
        return operation()
    finally:
        if callback is not None:
            callback()


def _mount_checks(facts: MountFacts) -> list[Check]:
    """Split docs/cli.md doctor contract's first four requirements into the four checks that
    report them.

    `mount_problems` short-circuits — nothing can be said about the filesystem
    type of a path that is not a mount point — so the checks it could not reach
    are reported as skipped rather than passed. Saying "pass" for a requirement
    that was never evaluated is the one answer that would be wrong.
    """
    problems = mount_problems(facts)
    where = str(facts.path)
    unreached = [
        Check.skipped(name, _UNPROVEN)
        for name in ("mount_point", "filesystem_type", "mount_writable")
    ]

    if not facts.is_directory:
        # `HFMNT001` for absent, `HFMNT015` for a symlink or a non-directory:
        # both are answers to "is there an archive root here", which is what
        # this check asks.
        return [Check.failed("archive_root", problems), *unreached]

    exists = Check.passed("archive_root", f"{where} exists and is a directory")
    entry = facts.entry
    if entry is None:
        return [exists, Check.failed("mount_point", problems), *unreached[1:]]

    is_mount = Check.passed("mount_point", f"{where} is a mount point of {entry.source}")
    kind = [problem for problem in problems if problem.code == "HFMNT003"]
    writable = [problem for problem in problems if problem.code == "HFMNT004"]
    return [
        exists,
        is_mount,
        Check.failed("filesystem_type", kind)
        if kind
        else Check.passed("filesystem_type", f"{entry.filesystem_type} from {entry.source}"),
        Check.failed("mount_writable", writable)
        if writable
        else Check.passed("mount_writable", "mounted read/write"),
    ]


def _sentinel_check(layout: ArchiveLayout, *, archive_id: str, proven: bool) -> Check:
    """`doctor` check 6 — the archive's identity, and whether it is this one.

    This is the check that owns "there is no archive here": it is the sentinel's
    absence, and the sentinel is written last, so nothing below it can be said
    either (`FS-23`). Checks 7 and 8 therefore skip on the same condition without
    reporting it again — one missing archive is one problem, not three.
    """
    name = "sentinel"
    if not proven:
        return Check.skipped(name, _UNPROVEN)
    if not is_initialized(layout):
        return Check.skipped(name, NOT_INITIALIZED, blocking_code="HFMNT005")
    try:
        sentinel, problems = read_sentinel(layout, archive_id=archive_id)
    except SafetyError as error:
        # Unreadable, malformed, or from a release this one does not understand.
        # `read_sentinel` raises rather than returns for these because a caller
        # that wanted the sentinel has nothing to go on; here the answer is the
        # check's own outcome.
        return Check.failed(name, error.problems)
    if problems:
        return Check.failed(name, problems)
    return Check.passed(name, f"{layout.sentinel} names archive {sentinel.archive_id}")


def _writability_check(  # noqa: PLR0913 - common checks and trusted probe guards
    layout: ArchiveLayout,
    *,
    proven: bool,
    sentinel_proven: bool,
    read_only: bool,
    revalidate: Callable[[], None] | None = None,
    before_writable_probe: Callable[[], None] | None = None,
    first_writability: Callable[[], list[Problem]] | None = None,
) -> Check:
    """`doctor` check 7 — the only proof of effective writability there is."""
    name = "directory_writability"
    if read_only:
        return Check.skipped(name, READ_ONLY)
    if not proven:
        return Check.skipped(name, _UNPROVEN)
    if not is_initialized(layout):
        return Check.skipped(name, NOT_INITIALIZED)
    if not sentinel_proven:
        return Check.skipped(name, _UNPROVEN_SENTINEL)
    problems = _revalidated(
        first_writability or (lambda: probe_writability(layout)),
        revalidate,
        before_writable_probe=before_writable_probe,
    )
    if problems:
        return Check.failed(name, problems)
    return Check.passed(name, f"create, fsync, rename, and delete succeeded under {layout.health}")


def _staging_check(layout: ArchiveLayout, *, proven: bool) -> Check:
    """`doctor` check 8 — `FS-04`, proven by `stat(2)` and nothing else."""
    name = "staging_filesystem"
    if not proven:
        return Check.skipped(name, _UNPROVEN)
    if not is_initialized(layout):
        return Check.skipped(name, NOT_INITIALIZED)
    problems = same_filesystem_problems(layout)
    if problems:
        return Check.failed(name, problems)
    destinations = len(publication_destinations(layout))
    return Check.passed(
        name, f"staging and {destinations} publication destinations share one filesystem"
    )


_CAPABILITY_PROBES: Final = (
    ("hardlink_capability", probe_hardlink),
    ("atomic_directory_rename", probe_directory_rename),
    ("reference_replacement", probe_reference_replacement),
)
"""`docs/cli.md` §2 rows 9-11, in table order, with the probe each one runs."""


def _capability_checks(  # noqa: PLR0913 - existing gates plus trusted provider revalidation
    layout: ArchiveLayout,
    storage: StorageConfig,
    *,
    proven: bool,
    sentinel_proven: bool,
    read_only: bool,
    revalidate: Callable[[], None] | None = None,
    before_writable_probe: Callable[[], None] | None = None,
) -> list[Check]:
    """`doctor` checks 9-11 — the three capabilities docs/architecture.md publication contract
    requires proving.

    Each is demonstrated by performing it and by nothing else, which is why
    `--read-only` reports all three as unproven rather than passed.
    """
    checks: list[Check] = []
    for name, probe in _CAPABILITY_PROBES:
        if read_only:
            checks.append(Check.skipped(name, READ_ONLY))
        elif not proven:
            checks.append(Check.skipped(name, _UNPROVEN))
        elif not is_initialized(layout):
            checks.append(Check.skipped(name, NOT_INITIALIZED))
        elif not sentinel_proven:
            checks.append(Check.skipped(name, _UNPROVEN_SENTINEL))
        elif name == "hardlink_capability" and storage.publication_mode != "hardlink":
            checks.append(Check.skipped(name, _COPY_MODE))
        else:
            problems = _revalidated(
                lambda probe=probe: probe(layout),
                revalidate,
                before_writable_probe=before_writable_probe,
            )
            if problems:
                checks.append(Check.failed(name, problems))
            else:
                checks.append(Check.passed(name, f"proven under {layout.health}"))
    return checks


def _capacity_check(layout: ArchiveLayout, storage: StorageConfig, *, needed_bytes: int) -> Check:
    """`doctor` check 12 — free capacity against the need plus the reserve.

    Unlike checks 6-11 this does not need an initialized archive: `statvfs` on a
    proven mount answers whether there is room, and an operator sizing a dataset
    before running `archive init` is exactly who wants the answer
    (`docs/adr/decision-039.md`).
    """
    name = "free_space"
    try:
        facts = describe_capacity(layout.root)
    except SafetyError as error:
        return Check.failed(name, error.problems)
    reserve = effective_reserve(
        facts.total_bytes,
        minimum_gib=storage.minimum_free_space_gib,
        minimum_percent=storage.minimum_free_space_percent,
    )
    problems = capacity_problems(facts, reserve_bytes=reserve, needed_bytes=needed_bytes)
    if problems:
        return Check.failed(name, problems)
    warnings = capacity_warnings(facts, reserve_bytes=reserve, needed_bytes=needed_bytes)
    detail = (
        f"{_gib(facts.available_bytes)} free of {_gib(facts.total_bytes)}, reserve {_gib(reserve)}"
    )
    if warnings:
        detail = f"{detail} — approaching the reserve"
    return Check.passed(name, detail, warnings=warnings)


def require_capacity(
    layout: ArchiveLayout, storage: StorageConfig, *, needed_bytes: int
) -> list[Problem]:
    """Refuse a download the archive does not have room for (docs/cli.md sync contract).

    The whole-run preflight at the sync run contract cannot answer this: it runs before
    any repository has been resolved, so the only need it knows about is zero.
    This is the same measurement against a need that is finally known, taken
    immediately before the download it guards — because the archive can fill up
    between one repository and the next, and the repository that discovers it
    should be the one that would have overflowed.

    Returns warnings rather than raising on them: `HFWRN005` means the run is
    close to the reserve, not over it, and a run that can still complete should
    (`docs/cli.md` §5.6).
    """
    facts = describe_capacity(layout.root)
    reserve = effective_reserve(
        facts.total_bytes,
        minimum_gib=storage.minimum_free_space_gib,
        minimum_percent=storage.minimum_free_space_percent,
    )
    if problems := capacity_problems(facts, reserve_bytes=reserve, needed_bytes=needed_bytes):
        raise SafetyError(problems)
    return capacity_warnings(facts, reserve_bytes=reserve, needed_bytes=needed_bytes)


def _gib(value: int) -> str:
    """Render a byte count the way an operator sizing a dataset thinks about it."""
    return f"{value / BYTES_PER_GIB:.1f} GiB"


@contextmanager
def guarded(  # noqa: PLR0913 - each argument is one thing docs/cli.md sync contract need
    layout: ArchiveLayout,
    *,
    storage: StorageConfig,
    command: str,
    lock_wait_seconds: int,
    needed_bytes: int = 0,
    table: Sequence[MountEntry] | None = None,
    borrowed_lock: BorrowedExclusiveLock | None = None,
    target: JobTargetGuard | None = None,
) -> Iterator[tuple[Check, ...]]:
    """Hold the exclusive lock and prove every the preflight contract requirement, for one command.

    The single entry point a mutating command uses, in the order docs/cli.md sync contract gives:
    acquire the lock (step 2), then run the preflight checks (step 3), then do
    the work, then release. Taking the lock first is what makes the checks
    meaningful — proving the archive is sound and *then* discovering another
    command has been mutating it throughout would prove nothing.
    """
    held = (
        borrowed_lock.hold(lock_path())
        if borrowed_lock is not None
        else exclusive_lock(
            lock_path(),
            command=command,
            wait_seconds=lock_wait_seconds,
            expected_inode=target.native.lock_inode,
        )
        if target is not None
        else exclusive_lock(lock_path(), command=command, wait_seconds=lock_wait_seconds)
    )
    with held, target.hold(layout.root) if target is not None else nullcontext(None) as revalidate:
        try:
            if revalidate is None:
                checks = require_storage_safety(
                    layout, storage=storage, needed_bytes=needed_bytes, table=table
                )
            else:
                checks = require_storage_safety(
                    layout,
                    storage=storage,
                    needed_bytes=needed_bytes,
                    table=table,
                    revalidate=revalidate,
                )
                revalidate()
        except SafetyError as error:
            # docs/cli.md output discipline's `preflight.failed`, emitted here because this is the
            # one
            # place that knows the gate refused rather than that some later step
            # did. A refusal leaves no run report — the run never reached one —
            # so without this line the only durable trace is an exit code.
            emit(
                "preflight.failed",
                command=command,
                archive_root=str(layout.root),
                codes=",".join(sorted({problem.code for problem in error.problems})),
            )
            raise
        for check in checks:
            emit("preflight.check", check=check.name, outcome=check.outcome, detail=check.detail)
        yield checks


def require_storage_safety(
    layout: ArchiveLayout,
    *,
    storage: StorageConfig,
    needed_bytes: int = 0,
    table: Sequence[MountEntry] | None = None,
    revalidate: Callable[[], None] | None = None,
) -> tuple[Check, ...]:
    """Refuse to proceed unless every storage requirement is proven (docs/cli.md doctor contract).

    The hard gate every mutating command runs before it takes a lock or contacts
    the Hub. It raises with every problem at once, and it treats a check that did
    not run as a check that did not pass — the point of a gate is that nothing
    unproven gets through it, and `--read-only` is deliberately not an option
    here, because a command that is about to write has no business asking for it.

    `needed_bytes` is what this particular run intends to consume: the estimated
    download plus, in copy mode, the projected publication bytes. It defaults to
    zero for a caller that is only establishing that the archive is usable.
    """
    checks = order_checks(
        storage_checks(
            layout, storage=storage, needed_bytes=needed_bytes, table=table, revalidate=revalidate
        )
        if revalidate is not None
        else storage_checks(layout, storage=storage, needed_bytes=needed_bytes, table=table)
    )
    problems: list[Problem] = []
    for check in checks:
        problems.extend(check.problems)
        if check.blocking_code is not None:
            message = f"{check.name} was not proven: {check.detail}"
            problems.append(
                Problem(code=check.blocking_code, message=message, location=str(layout.root))
            )
    if problems:
        raise SafetyError(problems)
    return checks


# --------------------------------------------------------------------------- #
# The Hub (`docs/cli.md` §2 rows 15-17)
# --------------------------------------------------------------------------- #

OFFLINE: Final = (
    "the endpoint host did not resolve, so nothing further about the Hub could be established"
)


def hub_checks(hub: HubConfig, client: HubClient) -> list[Check]:
    """Run `doctor` checks 15-17: DNS, TLS, and the configured identity.

    All three read only, so `--read-only` runs them: proving a deployment can
    reach the Hub is exactly the kind of thing an operator wants from a mount
    that must not be touched.

    They are ordered as the table orders them, and each depends on the one
    before: a host that does not resolve cannot be connected to, and an identity
    cannot be asked for over a connection that was never made.
    """
    host = endpoint_host(hub.endpoint)
    try:
        addresses = resolve_host(host)
    except SynchronizationError as error:
        return [
            Check.failed("hub_dns", error.problems),
            Check.skipped("hub_tls", OFFLINE),
            Check.skipped("hub_identity", OFFLINE),
        ]
    checks = [Check.passed("hub_dns", f"{host} resolves to {', '.join(addresses)}")]

    try:
        detail = verify_tls(host, port=endpoint_port(hub.endpoint))
    except SynchronizationError as error:
        checks.append(Check.failed("hub_tls", error.problems))
        checks.append(Check.skipped("hub_identity", OFFLINE))
        return checks
    checks.append(Check.passed("hub_tls", detail))
    checks.append(_identity_check(hub, client))
    return checks


def _identity_check(hub: HubConfig, client: HubClient) -> Check:
    """`doctor` check 17 — who the Hub says this run is, when it was told.

    Skipped rather than passed when `hub.expected_account` is unset: nothing was
    verified, and an archive of public content run anonymously is a perfectly
    normal deployment that has nothing to prove here.
    """
    name = "hub_identity"
    if not hub.expected_account:
        return Check.skipped(name, UNCONFIGURED_ACCOUNT)
    try:
        identity = client.whoami()
    except SynchronizationError as error:
        return Check.failed(name, error.problems)
    if problems := identity_problems(identity, hub.expected_account):
        return Check.failed(name, problems)
    return Check.passed(name, f"the Hub reports this run as {identity.name}")
