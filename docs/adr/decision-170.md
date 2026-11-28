# Keep strict writer authorization stable across SQL units

- Decision identity: 170.
- Status: Accepted.
- Date: 2026-11-13.

## Context

The local SQLite owner serves both indexed observations and selected database
intent/jobs. Submitted SQL units must never gain transaction, checkpoint, attach
or extension authority. Credential registration and native admission checks remain
stable through the actual COMMIT.

SQLite's [authorizer](https://www.sqlite.org/c3ref/set_authorizer.html) normally
checks statement preparation. Replacing it expires prepared statements in the
[minimum supported SQLite implementation](https://raw.githubusercontent.com/sqlite/sqlite/version-3.51.3/src/auth.c)
and the [reviewed runtime implementation](https://raw.githubusercontent.com/sqlite/sqlite/version-3.53.1/src/auth.c).
Toggling strict authorization around every unit therefore prevents ordinary
prepared statements from remaining reusable. Permitting cached owner commands
under a temporary policy would let later unit SQL reuse those permissions.

## Decision

Keep one structural strict authorizer installed between ordinary units. Submitted
SQL retains its existing single-statement execution and parameter binding; it
cannot begin, commit or roll back transactions, use savepoints, run PRAGMAs, attach
or detach databases, or load extensions. Reuse remains within the existing native
statement-cache bound and introduces no application authorization-result cache.

The writer explicitly uses `isolation_level=None` and `autocommit=True`. Fixed
literal `BEGIN IMMEDIATE`, `COMMIT` and `ROLLBACK` owner scripts use a separate
uncached preparation path. An operation-specific phase permits only the matching
transaction action and resets on every exit. No submitted SQL enters that phase.
Every owner call must observe its expected authorization.

The reviewed [CPython 3.14.6 implementation](https://raw.githubusercontent.com/python/cpython/v3.14.6/Modules/_sqlite/cursor.c)
prepares, steps and finalizes `executescript` statements outside `execute`'s cache.
Its prior implicit COMMIT occurs only in legacy transaction-control mode, as
specified by the [Python transaction API](https://docs.python.org/3.14/library/sqlite3.html#sqlite3.Cursor.executescript).
Explicit `autocommit=True` is required before using this path. Owner SQL remains
explicit: Python `Connection.commit()` and `rollback()` are ineffective in that
mode. An `executescript` cache bypass is an implementation property that must be
qualified on the actual runtime.

Before readiness, repeat empty `BEGIN`/`ROLLBACK` and `BEGIN`/`COMMIT` pairs under
the original startup deadline, requiring every exact owner action to enter the
strict callback. No application DML occurs. Reinstall strict authorization after
qualification to expire probe state. A failed qualification refuses startup;
per-call observations supplement this check and cannot replace it.

The [checkpoint-role amendment](#checkpoint-role-amendment-2026-11-13) keeps main
strict authorization installed while the same writer thread runs fixed checkpoint
PRAGMAs on its private maintenance handle. Final drain retains its owned TRUNCATE.
Startup and migration retain their separate privileged boundaries. This adds no
unit checkpoint capability.

Keep the original filesystem/owner identity checks, credential checks and native
scope/binding checks, immutable intent validation and pure transaction guards
through actual COMMIT.
Every unit retains its fixed statement ceiling and configured aggregate row/byte
and deadline limits, the 1000-instruction SQLite progress-handler interval and
final deadline check before COMMIT. Custom configurations retain their original ceilings.
Ordinary SQL and budget errors retain rollback and later-unit recovery when
rollback succeeds and control isolation remains established.

## Integrity failure and recovery

Wrong owner-control mode, reentrancy, unexpected controls, missing authorization
observations, and callback installation/removal/restoration failures are fatal
owner-integrity failures. They bypass recoverable unit handling, close the owner
and fail affected or pending volatile SQL futures before another unit executes
DML. Preserve admitted durable jobs and outcomes; retain existing uncertainty holds
and reconcile external effects through the existing recovery procedure. An ordinary
checkpoint BUSY/held refusal remains recoverable while fixed-role authorization
remains established.

An actual COMMIT may have persisted before observation loss is detected. Withhold
the affected pending acknowledgement, preserve that outcome and stop queued SQL units.
Use original-key or resource-version observation after the normal recovery
procedure to resolve uncertainty. Never infer rollback from a missing response.
See [writer troubleshooting](../database-operations.md#diagnose-a-refused-writer).

## Alternatives and consequences

Keeping per-unit authorizer replacement preserves isolation but discards prepared
state. A permissive owner phase using cached `execute` is unsafe because a later
unit can reuse a privileged VM without a fresh callback. Per-call observations
alone discover cache reuse too late to replace startup qualification. Disabling
all statement caching discards allowed unit reuse as well.

Runtime refusal is intentional when the separation cannot be established. This
amends [decision 167](decision-167.md) and [decision 168](decision-168.md), preserving
[credential registration stability](decision-169.md), INV-024 and INV-025. The
twelve accepted migrations/checksums, public schemas, typed worker SQL denial,
read snapshots, backup semantics, schedules, dependencies and resource defaults
remain unchanged. Source qualification does not establish performance acceptance,
installed confinement, deployment, authority selection or schedule activation.

## Enforcement

The [local SQLite owner](../../src/hfcache/read_database.py) enforces the separation.
[Writer authorization tests](../../tests/unit/test_writer_authorization.py) cover
real allowed reuse, denied owner SQL after checkpoints, malformed input, runtime
qualification and fatal failures before and after native COMMIT. Existing
[Library privacy](../../tests/unit/test_library_privacy.py),
[admission](../../tests/unit/test_job_state.py),
[native pressure](../../tests/unit/test_job_native_faults.py) and
[process-fault tests](../../tests/unit/test_database_job_process.py) must retain
their actual native COMMIT cuts and original durable recovery assertions.
The [fixed indexed workload](../read-index-performance.md) and full quality gate
remain separate requirements; a bounded diagnostic does not establish acceptance.

## Read-role amendment (2026-11-13)

- Amendment status: Accepted.

Apply the same preparation separation to pooled read-only leases with a distinct
reader control. The accepted writer policy above remains unchanged. The native
read statement cache keeps its existing bound under one strict read authorizer;
owner deferred `BEGIN`, `ROLLBACK` and empty `COMMIT` scripts use the qualified
uncached path. Public queries retain read-only permissions and cannot inherit an
owner command's transaction permission.

Before granting a handle's first snapshot lease, qualify its exact owner scripts
under that lease's original deadline and 1000-instruction progress handler. Require
each later owner call to observe authorization. When an admitted checkout
must wait, the oldest waiter has first claim on a returned reader or the single
pooled native setup slot. A reader can be returned and borrowed while another
connection is being opened and qualified. Waiting uses the original lease
deadline and reader slot. Closing admission wakes all waiters. The owner checks
its deadline after validating files, before native BEGIN and immediately before
granting the transaction. An idle reader with no older waiter can be borrowed
directly. Reused handles retain fresh file/
owner validation, an exclusive checkout, a new read transaction and the original
statement, aggregate row/byte and time limits. Handles may move between worker
threads; each active view retains its own thread restriction.

The private no-argument health operation executes one fixed SELECT with empty
parameters and the same failure poisoning and accounting as a general query. Its
SQL uses no visibility UDF, so it need not register unused callbacks. It still
reads current health/generation from the current transaction and retains all DTO,
visibility/currentness and late-delivery checks. There is no health-result cache,
SQL-name heuristic or general bypass option. Supplying that same SQL through the
general query API on a cohort-bearing lease still installs that exact cohort
first.

The private fixed storage-qualified health SELECT binds the target, desired
destination and Library intent. Its private row projection uses the same captured
JSON visibility predicate for each storage payload before counting or returning
the row. Only the visibility bit leaves that projection. Its statement, row,
byte and time accounting and failure retirement use the same lease as other
reads. The fixed SQL retains preparation across warm checkouts. General SQL
continues to install the full captured cohort.

An exact publication lookup binds the selected generation, target, repository
type and ID, SHA, publication ID and requested reference membership in a fixed
SELECT. The selected generation and immutable publication keys identify at most
one row. The service constructs the locator with the selected archive identity
and checks its complete JSON against the captured cohort inside the lease.
The SQL requires no visibility callbacks and uses the same strict authorizer,
failure retirement and statement, row, byte and time limits.

Named Files and publication-pinned Detail may select current target health and
the exact locator with one fixed SQL statement. Exact Detail requires retained
membership. Files also accepts an immutable member in repair grace. The target row is preserved when the membership lookup
finds no matching publication in the selected generation. Charge each projected
health row and each present locator separately. The service retains its typed
locator visibility check and derives absence or uncertainty from that observation.

When a lease carries a visibility cohort, install its exact functions and bounded
memos once before its first general query. Check capability, thread and deadline
before installation, and the deadline again before SQL. Partial installation or
reentry latches a failed installation even when an installer catches the nested
error; subsequent fixed or general SQL cannot use that partial cohort. Expire
all view authority/control/cohort references before cleanup callbacks. Remove any
installed functions/memos before idle reuse; healthy idle handles retain no prior
transaction, deadline or sensitive cohort.

Replacing or deleting an existing SQLite function invalidates prepared statements
and refuses changes while a VM is active
([SQLite implementation](https://raw.githubusercontent.com/sqlite/sqlite/version-3.53.1/src/main.c)).
Ordinary cohort-changing queries therefore keep their existing installation and
cleanup; cached preparation is useful only while those changes are unnecessary.
No application authorization-result cache or connection-local visibility lifetime
extension follows from this amendment.

A lost read-control premise or failed setup/query/cleanup retires that exact native
reader. A missing original control record cannot be reconstructed as a fresh idle
handle. Retain control metadata until native close succeeds. If close fails, keep
the native handle and ownership, close new admission and require the normal drain/
close retry. This preserves the existing quarantine rule; it does not mark durable
jobs failed or erase outcomes. The trusted backup connection factory remains a
separate, never-pooled role with its existing fixed BEGIN/PRAGMAs and backup flow.
It receives no snapshot authorizer or generic maintenance bypass.

[Reader lifecycle tests](../../tests/unit/test_reader_lifecycle.py), existing
[pool tests](../../tests/unit/test_read_database_pool.py),
[health tests](../../tests/unit/test_read_health.py) and
[backup/resilience tests](../../tests/unit/test_read_resilience.py) enforce these
rules. [Early benchmark tracing](../../tests/unit/test_indexed_benchmark.py) must
retain the actual fixed health statement and plan as well as general queries.
Public schemas, twelve migrations/checksums, MCP's fourteen tools, worker database
denial, filesystem checks, pool limits, currentness and privacy fences remain.
A private diagnostic or source gate does not establish full-scale or installed
acceptance; adoption requires the matching source, contracts and validation.

## Checkpoint-role amendment (2026-11-13)

- Amendment status: Accepted.

Keep application SQL and checkpoint preparation on distinct native handles under
one owner lock and the same writer thread. The extra handle is one fixed private
maintenance capability, with no application statements, read leases, second write
queue, background checkpoint thread or new controller. The accepted read-role
amendment and all actual-COMMIT application guards remain unchanged.

The prior checkpoint corridor stated:

> Only the existing owner checkpoint path temporarily removes strict authorization
> for fixed PASSIVE/TRUNCATE PRAGMAs. Reinstate strict in `finally`; native authorizer
> replacement expires privileged prepared statements before a later unit can reuse
> them. Final drain retains its owned TRUNCATE. Startup and migration retain their
> separate privileged boundaries. This adds no unit checkpoint capability.

That corridor prevented later unit SQL from reusing privileged PRAGMAs, but each
main authorizer replacement also expired allowed application statements. The
maintenance role keeps the main strict policy and existing cache bound intact.
It introduces no application authorization cache or permission to change schemas.

Open the maintenance handle only after the main schema/migration and ownership
checks, on the existing protected database with [URI `mode=rw`](https://www.sqlite.org/uri.html),
`autocommit=True`, `isolation_level=None` and
[`cached_statements=0`](https://docs.python.org/3.14/library/sqlite3.html#sqlite3.connect).
It must not create, initialize or migrate state. Disable and verify
[close checkpoints](https://www.sqlite.org/c3ref/c_dbconfig_defensive.html) before
reading retained WAL.
Within the original startup deadline, verify the same file/controller/archive/
owner lineage and WAL/FULL synchronous/configured busy timeout, trusted-schema,
foreign-key, memory-temporary and disabled-autocheckpoint settings. Do not change
journal mode or add a startup checkpoint. Clear the startup-only deadline handler
before ordinary checkpoint work.

After trusted setup, a permanent deny-default authorizer allows only the exact
owner operation `PRAGMA main.wal_checkpoint(PASSIVE)` or
`PRAGMA main.wal_checkpoint(TRUNCATE)`. Require the expected native authorization
observation on every call. No caller SQL, arbitrary PRAGMA, data/schema changes,
transaction commands, attach, extension or maintenance bypass is permitted. SQL
runs only on the original writer thread, outside application transactions and
credential guards. Refuse wrong-thread use, reentry, an unexpected main/control
phase or an active transaction on either handle as a control-integrity failure.
The main authorizer is never removed or reinstalled for a checkpoint.

Keep checkpoint cadence and result handling exact. At the configured WAL pressure
threshold, fetch the [actual PASSIVE tuple](https://www.sqlite.org/pragma.html#pragma_wal_checkpoint)
`(busy, wal_frames, checkpointed_frames)` and refuse when `wal_frames != checkpointed_frames`; otherwise issue TRUNCATE.
This preserves the existing comparison without assigning a new meaning to the
busy column. TRUNCATE's result row remains unexamined, including at final drain;
a successful method return does not certify that the WAL was truncated. Any
stronger result policy requires a separate explicit change. Preserve configured
busy handling and the existing absolute-unit deadline checks before and after
checkpoint work. The per-unit SQL deadline retains its original position after
checkpointing, with the same configured bound and absolute-deadline cap. No new
pacing, retry, checkpoint window, queue or time allowance follows.

Store both writable handles in an owner ledger before later setup can fail.
Finalize checkpoint cursors before closing handles and retain original ownership
until every handle is safely closed. An unknown close result closes admission and
retains that exact handle and the owner lock, including when a wrapper raises
after native close already completed. The maintenance handle alone uses
`check_same_thread=False` so the owner's serialized `close()` can retry its close
after the writer has terminated; this never permits SQL on another thread. Main
retains `check_same_thread=True`; [CPython checks that restriction before native
close](https://raw.githubusercontent.com/python/cpython/v3.14.6/Modules/_sqlite/connection.c).
An unknown main close result keeps a strong handle reference and ownership for process recovery; caller-thread `close()` must
refuse, without retrying that handle or releasing the lock. A fatal quarantine
keeps at most one strong registry entry per unresolved owner, retaining its fixed
two writable handles and existing ownership resources. This is a per-owner bound,
not a global entry cap or eviction policy; the selected application has one database
owner. Never evict unresolved entries to meet an arbitrary limit. It is not a
normal cache or pool. Install that hold before a failed constructor or close escapes, even when
construction returns no owner and a maintenance-close retry also failed.
Discarding exceptions, thread cycles or caller references and running garbage
collection cannot release unresolved authority. A proven maintenance close can
resolve only that handle; unknown main close still requires process recovery.
Remove a quarantine entry only after every handle is safely closed and ownership
is safely released. Never replace an unresolved handle or automatically release
main uncertainty. The reader pool and trusted backup role remain separate.

An ordinary native checkpoint error retains its existing mapping and later-unit
recovery only while authorization is known intact. Missing native authorization,
callback/identity/control uncertainty or wrong-role use stops the writer and
fails affected or pending volatile SQL futures. Preserve admitted durable jobs,
committed outcomes and existing uncertainty/reconciliation procedures. The new
handle changes neither credential checks nor native scope/binding/deadline guards
through the application's actual COMMIT.

[Checkpoint-role tests](../../tests/unit/test_checkpoint_role.py),
[writer authorization](../../tests/unit/test_writer_authorization.py),
[database lifecycle](../../tests/unit/test_read_database.py) and
[pool lifecycle tests](../../tests/unit/test_read_database_pool.py) must prove real
threshold checkpoints leave main preparation reusable, submitted owner SQL stays
denied, held-reader refusal and recovery remain, and partial setup/close failures
retain ownership. Fault fixtures must target the actual new maintenance boundary;
obsolete main checkpoint-callback cuts cannot silently stop faulting. Existing
native COMMIT pause/process-death cuts remain on the actual application COMMIT.
No schema/checksum, public wire, reader/default pool, WAL threshold, busy/queue/
row/byte/statement/deadline limit, source/privacy guard or dependency changes.
Normal diagnostic evidence, full-scale workload evidence and the final strict
gate remain separate requirements; this amendment grants no installed or Stage2
acceptance.
